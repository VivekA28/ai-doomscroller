import base64
import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from src.youtube_account import AccountError, YouTubeAccount


class YouTubeAccountTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        config = Path(directory.name) / "oauth.json"
        config.write_text(json.dumps({"installed": {
            "client_id": "client-example", "client_secret": "secret-example",
        }}))
        self.account = YouTubeAccount(str(config))

    @patch("src.youtube_account.requests.post")
    def test_callback_requires_matching_state_and_uses_pkce(self, post):
        redirect = "http://127.0.0.1:8765/api/youtube/callback"
        url = self.account.begin(redirect)
        params = parse_qs(urlsplit(url).query)
        self.assertEqual(params["redirect_uri"], [redirect])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        with self.assertRaises(AccountError):
            self.account.finish("incorrect", "code")
        post.assert_not_called()
        post.return_value.json.return_value = {"access_token": "token", "expires_in": 60}
        self.account.finish(params["state"][0], "code")
        self.assertTrue(self.account.connected())
        verifier = post.call_args.kwargs["data"]["code_verifier"]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
        self.assertEqual(params["code_challenge"], [challenge.decode()])
        with self.assertRaises(AccountError):
            self.account.finish(params["state"][0], "code")
        post.assert_called_once()

    @patch("src.youtube_account.requests.post")
    def test_keyring_sign_in_refreshes_after_restart_and_disconnect_clears_it(self, post):
        vault = Mock()
        config = {"installed": {"client_id": "client-example", "client_secret": "secret-example"}}
        account = YouTubeAccount(config, vault=vault)
        url = account.begin("http://127.0.0.1:8765/callback")
        params = parse_qs(urlsplit(url).query)
        self.assertEqual(params["access_type"], ["offline"])
        post.return_value.json.return_value = {
            "access_token": "access", "expires_in": 60, "refresh_token": "refresh",
        }
        account.finish(params["state"][0], "code")
        remembered = vault.save.call_args.args[0]
        self.assertEqual(remembered["refresh_token"], "refresh")
        self.assertNotIn("access_token", remembered)

        restored = YouTubeAccount({"installed": remembered}, vault=vault, remembered=remembered)
        post.return_value.json.return_value = {"access_token": "new-access", "expires_in": 60}
        self.assertTrue(restored.connected())
        self.assertEqual(post.call_args.kwargs["data"]["grant_type"], "refresh_token")
        self.assertEqual(post.call_args.kwargs["data"]["refresh_token"], "refresh")
        restored.disconnect()
        vault.clear.assert_called_once()
        self.assertFalse(restored.connected())

    @patch("src.youtube_account.requests.request")
    @patch("src.youtube_account.requests.post")
    def test_connect_and_list_playlists_never_write_ratings_or_playlist_items(self, post, request):
        with self.assertRaises(AccountError):
            self.account.set_rating("aaaaaaaaaaa", "like")
        request.assert_not_called()
        params = parse_qs(urlsplit(self.account.begin("http://127.0.0.1:8765/callback")).query)
        post.return_value.json.return_value = {"access_token": "token", "expires_in": 60}
        self.account.finish(params["state"][0], "code")
        request.assert_not_called()

        playlists = Mock(status_code=200, ok=True)
        playlists.json.return_value = {"items": [{"id": "PLexample", "snippet": {"title": "Example"}}]}
        def response(payload):
            result = Mock(status_code=200, ok=True)
            result.json.return_value = payload
            return result

        empty = response({"items": []})
        existing = response({"items": [{"id": "item-1"}]})
        no_content = Mock(status_code=204, ok=True)
        request.side_effect = [
            playlists, response({"items": [{"videoId": "aaaaaaaaaaa", "rating": "like"}]}),
            no_content, no_content, empty, response({"id": "item-1"}), existing,
            existing, no_content, empty, response({"id": "PLcreated"}),
        ]
        self.assertEqual(self.account.playlists(), [{"id": "PLexample", "title": "Example"}])
        self.assertEqual(self.account.rating("aaaaaaaaaaa"), "like")
        self.account.set_rating("aaaaaaaaaaa", "like")
        self.assertEqual(request.call_args.kwargs["params"]["rating"], "like")
        self.account.set_rating("aaaaaaaaaaa", "none")
        self.assertEqual(request.call_args.kwargs["params"]["rating"], "none")

        self.account.save("aaaaaaaaaaa", "PLexample")
        self.assertEqual(request.call_args.kwargs["json"]["snippet"]["playlistId"], "PLexample")
        self.account.save("aaaaaaaaaaa", "PLexample")
        self.assertEqual(request.call_args.args[0], "GET")
        self.account.remove("aaaaaaaaaaa", "PLexample")
        self.assertEqual(request.call_args.args[0], "DELETE")
        self.assertEqual(request.call_args.kwargs["params"], {"id": "item-1"})
        self.assertFalse(self.account.is_saved("aaaaaaaaaaa", "PLexample"))
        self.assertEqual(self.account.create_playlist("Clips", "private"), {"id": "PLcreated", "title": "Clips"})
        self.assertEqual(request.call_args.kwargs["json"]["status"], {"privacyStatus": "private"})

        self.account.disconnect()
        self.assertFalse(self.account.connected())
