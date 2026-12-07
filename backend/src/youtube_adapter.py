from typing import Callable, TypeVar

import requests

from src.candidate_pipeline import CandidatePipeline
from src.models import VideoCandidate
from src.platform_adapter import (
    AdapterAuthenticationError,
    AdapterCapabilities,
    AdapterInfrastructureError,
    AdapterRateLimitError,
    PlatformAdapter,
    PlatformAdapterError,
    UnsupportedOperationError,
)
from src.quota import QuotaExceededError
from src.youtube_client import (
    YouTubeAPIError,
    YouTubeAuthenticationError,
    YouTubeRateLimitError,
)

_T = TypeVar("_T")

_YOUTUBE_API_CAPABILITIES = AdapterCapabilities(
    can_search=True,
    can_open=True,
    can_scroll=False,
    can_back=False,
    can_explore=True,
    can_wait=True,
    has_live_playback=False,
)


def call_with_youtube_error_translation(operation: Callable[[], _T]) -> _T:
    """Translate YouTube/transport failures into shared adapter exceptions."""
    try:
        return operation()
    except PlatformAdapterError:
        raise
    except QuotaExceededError as exc:
        raise AdapterRateLimitError(str(exc)) from exc
    except YouTubeAuthenticationError as exc:
        raise AdapterAuthenticationError(str(exc)) from exc
    except YouTubeRateLimitError as exc:
        raise AdapterRateLimitError(str(exc)) from exc
    except YouTubeAPIError as exc:
        raise AdapterInfrastructureError(str(exc)) from exc
    except (requests.RequestException, TimeoutError, ConnectionError) as exc:
        raise AdapterInfrastructureError(str(exc)) from exc


class YouTubeAdapter(PlatformAdapter):
    """
    YouTube platform adapter.

    Current implementation supports API-based content discovery.
    UI navigation will be added through a separate permitted interface.
    """

    def __init__(self, pipeline: CandidatePipeline):
        self.pipeline = pipeline

    @property
    def capabilities(self) -> AdapterCapabilities:
        """Declare operations supported by the metadata-only YouTube adapter."""
        return _YOUTUBE_API_CAPABILITIES

    def search(self, query: str) -> list[VideoCandidate]:
        """Search YouTube and return newly discovered candidates."""
        return call_with_youtube_error_translation(lambda: self.pipeline.search(query))

    def scroll(self) -> None:
        raise UnsupportedOperationError(
            "YouTube Data API does not provide feed/Shorts scrolling."
        )

    def open(self, item_id: str) -> VideoCandidate:
        """
        Return a candidate already discovered by the pipeline.

        This operation exposes candidate metadata; it does not open a live
        browser page or start playback.
        """
        candidate = self.pipeline.store.get(item_id)
        if candidate is None:
            raise ValueError(
                f"YouTube video is not in the candidate store: {item_id}"
            )
        return candidate

    def back(self) -> None:
        raise UnsupportedOperationError(
            "YouTube Data API does not provide browser-style back navigation."
        )

    def wait(self) -> None:
        """No API operation is required for waiting."""
        return None
