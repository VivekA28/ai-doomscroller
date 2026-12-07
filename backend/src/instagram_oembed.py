"""Fetch Meta's official embed HTML for one selected Instagram Reel."""

from dataclasses import dataclass

import requests

from src.instagram_discovery import reel_shortcode
from src.platform_adapter import AdapterInfrastructureError, AdapterRateLimitError

OEMBED_URL = "https://graph.facebook.com/v27.0/instagram_oembed"


class ReelUnavailableError(RuntimeError):
    """Meta reports that the selected Reel cannot be embedded."""


@dataclass(frozen=True)
class ReelEmbed:
    canonical_url: str
    html: str


def fetch_reel_embed(url: str) -> ReelEmbed:
    shortcode = reel_shortcode(url)
    if shortcode is None:
        raise ValueError("Enter a valid HTTPS Instagram Reel URL.")
    canonical_url = f"https://www.instagram.com/reel/{shortcode}/"

    try:
        response = requests.get(
            OEMBED_URL,
            params={"url": canonical_url, "omitscript": "true"},
            headers={"Accept": "application/json"},
            timeout=10,
            allow_redirects=False,
        )
    except requests.Timeout:
        raise AdapterInfrastructureError("Meta oEmbed request timed out.") from None
    except requests.RequestException:
        raise AdapterInfrastructureError("Could not connect to Meta oEmbed.") from None

    status = response.status_code
    if status == 429:
        raise AdapterRateLimitError("Meta oEmbed rate limit reached (HTTP 429).")

    try:
        payload = response.json()
    except ValueError:
        payload = None
    error = payload.get("error") if isinstance(payload, dict) else None
    code = error.get("code") if isinstance(error, dict) else None

    if 400 <= status < 500:
        if code in (4, 17, 32, 613):
            raise AdapterRateLimitError(f"Meta oEmbed rate limit reached (HTTP {status}, code {code}).")
        if code == 24 or (status in (404, 410) and code is None):
            raise ReelUnavailableError("This Reel is unavailable or cannot be embedded.")
    if status != 200:
        detail = f", code {code}" if type(code) is int else ""
        raise AdapterInfrastructureError(f"Meta oEmbed returned HTTP {status}{detail}.")

    markup = payload.get("html") if isinstance(payload, dict) and "error" not in payload else None
    if not isinstance(markup, str) or not markup.strip():
        raise AdapterInfrastructureError("Meta oEmbed returned a malformed embed response.")
    return ReelEmbed(canonical_url, markup)
