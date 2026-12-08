import os
from collections.abc import Callable
from typing import Any

import requests
from dotenv import load_dotenv

from src.quota import QuotaTracker
from src.topic_relevance import infer_topic_profile

load_dotenv()


class YouTubeAPIError(Exception):
    """Raised when the YouTube Data API returns an unclassified error."""


class YouTubeAuthenticationError(YouTubeAPIError):
    """Raised when the API key or authorization is invalid."""


class YouTubeRateLimitError(YouTubeAPIError):
    """Raised when YouTube rejects a request due to quota/rate limits."""


class YouTubeClient:
    BASE_URL = "https://www.googleapis.com/youtube/v3"

    AUTH_ERROR_REASONS = {
        "keyinvalid", "invalidcredentials", "iprefererblocked",
        "accessnotconfigured", "insufficientpermissions",
    }
    RATE_LIMIT_REASONS = {
        "quotaexceeded", "dailylimitexceeded", "ratelimitexceeded",
        "userratelimitexceeded",
    }

    def __init__(
        self,
        api_key: str | None = None,
        quota_tracker: QuotaTracker | None = None,
        *,
        search_order: Callable[[], str] | None = None,
    ):
        self.api_key = api_key or os.getenv("YOUTUBE_API_KEY")
        if not self.api_key:
            raise ValueError("YOUTUBE_API_KEY is not set")
        self.session = requests.Session()
        self.quota = quota_tracker or QuotaTracker()
        self._search_order = search_order
        self._active_search_order = "relevance"

    @classmethod
    def _raise_api_error(cls, status_code: int, payload: Any) -> None:
        error = payload.get("error", {}) if isinstance(payload, dict) else {}
        details = error.get("errors", []) if isinstance(error, dict) else []
        reasons = {
            str(item.get("reason", "")).casefold()
            for item in details if isinstance(item, dict)
        }
        message = f"YouTube API error ({status_code}): {payload}"
        if status_code == 401 or reasons.intersection(cls.AUTH_ERROR_REASONS):
            raise YouTubeAuthenticationError(message)
        if status_code == 429 or reasons.intersection(cls.RATE_LIMIT_REASONS):
            raise YouTubeRateLimitError(message)
        raise YouTubeAPIError(message)

    def _get(self, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        response = self.session.get(
            f"{self.BASE_URL}/{endpoint}", params=params,
            headers={"X-Goog-Api-Key": self.api_key}, timeout=15, allow_redirects=False,
        )
        if not 200 <= response.status_code < 300:
            try:
                error = response.json()
            except ValueError:
                error = response.text
            self._raise_api_error(response.status_code, error)
        return response.json()

    def search_videos(
        self,
        query: str,
        *,
        max_results: int = 10,
        page_token: str | None = None,
        video_duration: str | None = None,
        video_embeddable: bool | None = None,
        video_category_id: str | None = None,
    ) -> dict[str, Any]:
        """Search public YouTube videos with documented filters."""
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be a non-empty string")
        if not 1 <= max_results <= 50:
            raise ValueError("max_results must be between 1 and 50")
        if video_duration not in {None, "any", "short", "medium", "long"}:
            raise ValueError("invalid video_duration")

        if not page_token and self._search_order is not None:
            self._active_search_order = self._search_order()

        params: dict[str, Any] = {
            "part": "snippet",
            "q": query,
            "type": "video",
            "maxResults": max_results,
            "order": self._active_search_order,
        }
        if page_token:
            params["pageToken"] = page_token
        if video_duration is not None:
            params["videoDuration"] = video_duration
        if video_embeddable:
            params["videoEmbeddable"] = "true"
        if video_category_id is not None:
            params["videoCategoryId"] = str(video_category_id)

        self.quota.spend("search.list")
        return self._get("search", params)

    def search_shorts(
        self,
        query: str,
        *,
        max_results: int = 10,
        page_token: str | None = None,
    ) -> dict[str, Any]:
        """Bias search toward Shorts and add a category filter for known topics.

        API `videoDuration=short` means <4 minutes, not Shorts classification.
        The candidate pipeline applies the <=180-second and relevance checks.
        """
        normalized_query = (query or "").strip()
        if not normalized_query:
            raise ValueError("query must be a non-empty string")

        profile = infer_topic_profile(normalized_query)
        if profile is not None:
            normalized_query = f"{normalized_query} {profile.query_suffix}"
            category_id = profile.video_category_id
        else:
            if "#shorts" not in normalized_query.casefold():
                normalized_query += " #Shorts"
            category_id = None

        return self.search_videos(
            normalized_query,
            max_results=max_results,
            page_token=page_token,
            video_duration="short",
            video_embeddable=True,
            video_category_id=category_id,
        )

    def get_videos(self, video_ids: list[str]) -> dict[str, Any]:
        if not video_ids:
            return {"items": []}
        self.quota.spend("videos.list")
        return self._get(
            "videos",
            {
                "part": "snippet,contentDetails,statistics",
                "id": ",".join(video_ids),
            },
        )
