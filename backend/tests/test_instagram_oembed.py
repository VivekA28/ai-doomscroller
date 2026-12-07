import unittest
from html.parser import HTMLParser
from unittest.mock import Mock, patch

import requests

from preview_instagram_reel import PreviewHandler, preview_frame
from src.instagram_oembed import ReelUnavailableError, fetch_reel_embed
from src.platform_adapter import AdapterInfrastructureError, AdapterRateLimitError


REEL = "https://www.instagram.com/reel/Ab_9-/"


class InstagramOEmbedTests(unittest.TestCase):
    def setUp(self):
        self.get = self.enterContext(patch("src.instagram_oembed.requests.get"))
        self.response = Mock(status_code=200)
        self.get.return_value = self.response

    def test_requests_one_tokenless_embed_for_canonical_url(self):
        markup = '<blockquote class="instagram-media"></blockquote>'
        self.response.json.return_value = {"html": markup}
        result = fetch_reel_embed("https://instagram.com/reel/Ab_9-?igsh=tag#share")
        self.assertEqual(result.canonical_url, REEL)
        self.assertEqual(result.html, markup)
        self.get.assert_called_once_with(
            "https://graph.facebook.com/v27.0/instagram_oembed",
            params={"url": REEL, "omitscript": "true"},
            headers={"Accept": "application/json"},
            timeout=10,
            allow_redirects=False,
        )

    def test_invalid_url_does_not_reach_provider(self):
        with self.assertRaises(ValueError):
            fetch_reel_embed("https://instagram.com.evil.example/reel/Ab_9-/")
        self.get.assert_not_called()

    def test_provider_and_item_errors_are_distinct(self):
        for status, code, expected in (
            (400, 24, ReelUnavailableError),
            (404, None, ReelUnavailableError),
            (410, None, ReelUnavailableError),
            (429, None, AdapterRateLimitError),
            (400, 4, AdapterRateLimitError),
            (400, 100, AdapterInfrastructureError),
            (401, 190, AdapterInfrastructureError),
            (403, 200, AdapterInfrastructureError),
            (500, 24, AdapterInfrastructureError),
            (302, None, AdapterInfrastructureError),
        ):
            with self.subTest(status=status, code=code):
                self.get.reset_mock()
                self.response.status_code = status
                self.response.json.return_value = {"error": {"code": code}}
                with self.assertRaises(expected):
                    fetch_reel_embed(REEL)
                self.get.assert_called_once()

    def test_timeout_and_connection_error(self):
        for error, message in (
            (requests.Timeout(), "timed out"),
            (requests.ConnectionError(), "Could not connect"),
        ):
            with self.subTest(error=error):
                self.get.side_effect = error
                with self.assertRaisesRegex(AdapterInfrastructureError, message):
                    fetch_reel_embed(REEL)

    def test_missing_or_invalid_html(self):
        for payload in (None, [], {}, {"html": " "}, {"html": []}, {"html": "x", "error": {}}):
            with self.subTest(payload=payload):
                self.response.json.return_value = payload
                with self.assertRaisesRegex(AdapterInfrastructureError, "malformed"):
                    fetch_reel_embed(REEL)

    def test_invalid_json(self):
        self.response.json.side_effect = ValueError
        with self.assertRaisesRegex(AdapterInfrastructureError, "malformed"):
            fetch_reel_embed(REEL)


class PreviewTests(unittest.TestCase):
    def test_embed_html_is_isolated_in_an_opaque_origin(self):
        class FrameParser(HTMLParser):
            def handle_starttag(self, tag, attrs):
                self.tags.append((tag, dict(attrs)))

        parser = FrameParser()
        parser.tags = []
        markup = '"><script src="https://www.instagram.com/embed.js"></script>'
        parser.feed(preview_frame(markup))
        [(tag, attrs)] = parser.tags
        self.assertEqual(tag, "iframe")
        self.assertEqual(attrs["sandbox"], "allow-scripts")
        self.assertIn(markup, attrs["srcdoc"])
        self.assertIn('src="https://www.instagram.com/embed.js"', attrs["srcdoc"])

    @patch("preview_instagram_reel.fetch_reel_embed")
    def test_only_same_origin_valid_selection_calls_provider(self, fetch):
        handler = Mock(host="127.0.0.1:8766", path="/")
        handler.headers = {"Host": handler.host}
        PreviewHandler.do_GET(handler)
        handler.show_page.assert_called_once_with()
        PreviewHandler.do_POST(handler)
        handler.send_error.assert_called_once_with(403)
        handler.headers.update({"Origin": f"http://{handler.host}", "Content-Length": "11"})
        handler.rfile.read.return_value = b"url=invalid"
        PreviewHandler.do_POST(handler)
        handler.show_page.assert_called_with("invalid", "Enter a valid HTTPS Instagram Reel URL.", status=400)
        fetch.assert_not_called()

        body = f"url={REEL}?igsh=tracking".encode()
        handler.headers["Content-Length"] = str(len(body))
        handler.rfile.read.return_value = body
        fetch.return_value = Mock(canonical_url=REEL, html="<blockquote></blockquote>")
        PreviewHandler.do_POST(handler)
        fetch.assert_called_once_with(REEL)
        handler.show_page.assert_called_with(REEL, markup="<blockquote></blockquote>")
