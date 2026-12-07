import os
import unittest
from unittest.mock import Mock, patch

import requests

from src.instagram_discovery import InstagramDiscovery, reel_shortcode
from src.platform_adapter import (
    AdapterAuthenticationError,
    AdapterInfrastructureError,
    AdapterRateLimitError,
)


class ReelURLTests(unittest.TestCase):
    def test_valid_hosts_and_paths(self):
        for url in (
            "https://instagram.com/reel/Ab_9-",
            "https://WWW.instagram.com/reel/Ab_9-/?igsh=tracking#share",
        ):
            with self.subTest(url=url):
                self.assertEqual(reel_shortcode(url), "Ab_9-")

    def test_rejects_invalid_urls(self):
        for url in (
            None,
            "http://instagram.com/reel/abc/",
            "//instagram.com/reel/abc/",
            "https://instagram.com.example.org/reel/abc/",
            "https://example.org@instagram.com/reel/abc/",
            "https://login.instagram.com/reel/abc/",
            "https://instagram.com:443/reel/abc/",
            "https://instagram.com./reel/abc/",
            "https://[instagram.com/reel/abc/",
            "https://instagram.com/reel/a\tbc/",
            "https://instagram.com/reel/a%2Fb/",
            "https://instagram.com/reel/abc/embed/",
            "https://instagram.com/alice/reel/abc/",
            "https://instagram.com/reel//",
            "https://instagram.com/reels/abc/",
            "https://instagram.com/p/abc/",
        ):
            with self.subTest(url=url):
                self.assertIsNone(reel_shortcode(url))


class InstagramDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": "test-secret"}))
        self.get = self.enterContext(patch("src.instagram_discovery.requests.get"))
        self.response = Mock(status_code=200)
        self.get.return_value = self.response
        self.discovery = InstagramDiscovery()

    def test_deduplicates_and_preserves_first_result_metadata(self):
        self.response.json.return_value = {
            "web": {"results": [
                {"url": "https://instagram.com/p/other/"},
                {
                    "url": "https://instagram.com/reel/AbC/?igsh=tracking#share",
                    "title": "JDM car reel",
                    "description": "A result snippet",
                },
                {"url": "https://www.instagram.com/reel/AbC", "title": "Duplicate"},
                {"url": "https://www.instagram.com/reel/abc/"},
            ]},
        }
        candidates = self.discovery.search("JDM cars")
        self.assertEqual([item.video_id for item in candidates], ["AbC", "abc"])
        self.assertEqual(candidates[0].title, "JDM car reel")
        self.assertEqual(candidates[0].metadata, {
            "platform": "instagram",
            "content_id": "AbC",
            "canonical_url": "https://www.instagram.com/reel/AbC/",
            "media_type": "reel",
            "source": "brave_web_search",
            "discovery_query": 'site:instagram.com/reel/ "JDM cars"',
            "title": "JDM car reel",
            "snippet": "A result snippet",
        })
        self.get.assert_called_once_with(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": 'site:instagram.com/reel/ "JDM cars"', "count": 20, "result_filter": "web"},
            headers={"Accept": "application/json", "X-Subscription-Token": "test-secret"},
            timeout=10,
            allow_redirects=False,
        )

    def test_empty_results(self):
        for payload in ({}, {"web": {"results": []}}):
            with self.subTest(payload=payload):
                self.response.json.return_value = payload
                self.assertEqual(self.discovery.search("JDM cars"), [])

    def test_blank_topic_sends_no_request(self):
        self.assertEqual(self.discovery.search("  "), [])
        self.get.assert_not_called()

    def test_missing_credentials_send_no_request(self):
        del os.environ["BRAVE_SEARCH_API_KEY"]
        with self.assertRaises(AdapterAuthenticationError):
            self.discovery.search("JDM cars")
        self.get.assert_not_called()

    def test_http_errors_use_shared_types_without_retry(self):
        for status, error_type in (
            (301, AdapterInfrastructureError),
            (401, AdapterAuthenticationError),
            (403, AdapterAuthenticationError),
            (429, AdapterRateLimitError),
            (500, AdapterInfrastructureError),
        ):
            with self.subTest(status=status):
                self.get.reset_mock()
                self.response.status_code = status
                with self.assertRaises(error_type):
                    self.discovery.search("JDM cars")
                self.get.assert_called_once()
        self.response.json.assert_not_called()

    def test_transport_failure_hides_exception_details(self):
        self.get.side_effect = requests.Timeout("test-secret")
        with self.assertRaises(AdapterInfrastructureError) as raised:
            self.discovery.search("JDM cars")
        self.assertNotIn("test-secret", str(raised.exception))
        self.assertTrue(raised.exception.__suppress_context__)
        self.get.assert_called_once()

    def test_invalid_json_uses_shared_error_type(self):
        self.response.json.side_effect = ValueError("test-secret")
        with self.assertRaisesRegex(AdapterInfrastructureError, "invalid JSON"):
            self.discovery.search("JDM cars")

    def test_malformed_results_use_shared_error_type(self):
        for payload in ([], {"web": None}, {"web": {"results": "invalid"}}):
            with self.subTest(payload=payload):
                self.response.json.return_value = payload
                with self.assertRaises(AdapterInfrastructureError):
                    self.discovery.search("JDM cars")
