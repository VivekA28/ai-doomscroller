import unittest
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from unittest.mock import Mock

from run_instagram_explorer import ExplorerServer, fixture_discovery
from src.instagram_adapter import InstagramAdapter
from src.instagram_oembed import ReelEmbed, ReelUnavailableError
from src.platform_adapter import AdapterInfrastructureError


class InstagramExplorerTests(unittest.TestCase):
    def start_explorer(self, using_fixtures):
        self.discover = Mock(side_effect=fixture_discovery)
        self.fetch = Mock(side_effect=self.fetch_embed)
        adapter = InstagramAdapter(self.discover, self.fetch)
        server = ExplorerServer(0, adapter, using_fixtures)
        self.addCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        self.origin = f"http://127.0.0.1:{server.server_port}"

    @staticmethod
    def fetch_embed(url):
        if "C9Mk1snMKCz" in url:
            raise ReelUnavailableError()
        return ReelEmbed(url, "<blockquote>Fixture embed</blockquote>")

    def request(self, **fields):
        data = urlencode(fields).encode() if fields else None
        request = Request(self.origin + "/", data=data, headers={"Origin": self.origin})
        try:
            response = urlopen(request, timeout=2)
        except HTTPError as error:
            response = error
        with response:
            return response.status, response.read().decode()

    def test_live_search_opens_first_eligible_reel_and_next_skips_unavailable(self):
        self.start_explorer(using_fixtures=False)
        _, home = self.request()
        self.assertIn("Start session", home)
        self.fetch.assert_not_called()

        status, page = self.request(action="search", topic="music")
        self.assertEqual(status, 200)
        self.discover.assert_called_once_with("music")
        self.assertIn('sandbox="allow-scripts"', page)
        self.assertIn("C9Mk1snMKCg", page)
        self.assertIn("Next Reel", page)
        self.assertEqual(self.fetch.call_count, 1)

        status, page = self.request(action="scroll")
        self.assertEqual(status, 200)
        self.assertIn("DChQfcys67c", page)
        self.assertIn("Unavailable: C9Mk1snMKCz", page)

    def test_missing_key_requires_explicit_demo_instead_of_fake_search(self):
        self.start_explorer(using_fixtures=True)
        _, home = self.request()
        self.assertIn("BRAVE_SEARCH_API_KEY", home)
        self.assertIn("Try the spaceflight demo", home)
        self.assertNotIn('name="topic"', home)
        self.assertEqual(self.request(action="search", topic="music")[0], 400)
        self.discover.assert_not_called()
        self.fetch.assert_not_called()

        for _ in range(2):
            status, page = self.request(action="demo")
            self.assertEqual(status, 200)
            self.assertIn("Spaceflight</h2>", page)
            self.assertIn("C9Mk1snMKCg", page)

    def test_initial_embed_failure_offers_retry_without_searching_again(self):
        self.start_explorer(using_fixtures=False)
        self.fetch.side_effect = [
            AdapterInfrastructureError("Timed out"),
            ReelEmbed("https://www.instagram.com/reel/C9Mk1snMKCg/", "<blockquote></blockquote>"),
        ]
        status, page = self.request(action="search", topic="music")
        self.assertEqual(status, 502)
        self.assertIn("Retry</button>", page)
        self.assertNotIn('sandbox="allow-scripts"', page)

        status, page = self.request(action="scroll")
        self.assertEqual(status, 200)
        self.assertIn("C9Mk1snMKCg", page)
        self.discover.assert_called_once_with("music")
