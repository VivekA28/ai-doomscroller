"""Discover indexed Instagram Reel URLs through Brave Web Search."""

import os
import re
from urllib.parse import urlsplit

import requests

from src.models import CandidateSignals, VideoCandidate
from src.platform_adapter import (
    AdapterAuthenticationError,
    AdapterInfrastructureError,
    AdapterRateLimitError,
)

BRAVE_SEARCH_URL = "https://api.search.brave.com/res/v1/web/search"
INSTAGRAM_HOSTS = {"instagram.com", "www.instagram.com"}
REEL_PATH = re.compile(r"/reel/([A-Za-z0-9_-]+)/?")


def reel_shortcode(url: object) -> str | None:
    """Return the case-sensitive shortcode of an accepted Reel URL."""
    if not isinstance(url, str) or re.search(r"[\x00-\x20\x7f]", url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != "https" or parts.netloc.lower() not in INSTAGRAM_HOSTS:
        return None
    match = REEL_PATH.fullmatch(parts.path)
    return match.group(1) if match else None


class InstagramDiscovery:
    def search(self, query: str) -> list[VideoCandidate]:
        """Return unique Reel candidates from one page of Brave results."""
        topic = query.strip().replace('"', " ").strip()
        if not topic:
            return []
        discovery_query = f'site:instagram.com/reel/ "{topic}"'
        api_key = os.environ.get("BRAVE_SEARCH_API_KEY", "").strip()
        if not api_key:
            raise AdapterAuthenticationError("BRAVE_SEARCH_API_KEY is not configured.")

        try:
            response = requests.get(
                BRAVE_SEARCH_URL,
                params={"q": discovery_query, "count": 20, "result_filter": "web"},
                headers={"Accept": "application/json", "X-Subscription-Token": api_key},
                timeout=10,
                allow_redirects=False,
            )
        except requests.RequestException:
            raise AdapterInfrastructureError("Brave Search request failed.") from None

        status = response.status_code
        if status in (401, 403):
            raise AdapterAuthenticationError("Brave Search rejected the credentials.")
        if status == 429:
            raise AdapterRateLimitError("Brave Search rate limit reached.")
        if status != 200:
            raise AdapterInfrastructureError(f"Brave Search returned HTTP {status}.")

        try:
            payload = response.json()
        except ValueError:
            raise AdapterInfrastructureError("Brave Search returned invalid JSON.") from None
        web = payload.get("web", {}) if isinstance(payload, dict) else None
        results = web.get("results", []) if isinstance(web, dict) else None
        if not isinstance(results, list):
            raise AdapterInfrastructureError("Brave Search returned an invalid results payload.")

        candidates = []
        seen = set()
        for result in results:
            if not isinstance(result, dict):
                continue
            shortcode = reel_shortcode(result.get("url"))
            if shortcode is None or shortcode in seen:
                continue
            seen.add(shortcode)
            title = result.get("title")
            snippet = result.get("description")
            title = title if isinstance(title, str) else ""
            candidates.append(
                VideoCandidate(
                    video_id=shortcode,
                    title=title,
                    channel="",
                    duration_seconds=None,
                    signals=CandidateSignals(),
                    metadata={
                        "platform": "instagram",
                        "content_id": shortcode,
                        "canonical_url": f"https://www.instagram.com/reel/{shortcode}/",
                        "media_type": "reel",
                        "source": "brave_web_search",
                        "discovery_query": discovery_query,
                        "title": title,
                        "snippet": snippet if isinstance(snippet, str) else "",
                    },
                )
            )
        return candidates
