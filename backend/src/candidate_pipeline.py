from collections.abc import Callable
from random import shuffle

from src.candidate_builder import build_candidate
from src.candidate_store import CandidateStore
from src.models import VideoCandidate
from src.short_detector import is_short_candidate
from src.topic_relevance import is_topic_relevant
from src.youtube_client import YouTubeClient


class CandidatePipeline:
    """Search, enrich, screen for short-form signals and check topic relevance."""

    def __init__(
        self,
        youtube: YouTubeClient,
        *,
        shorts_only: bool = True,
        recent_video_ids: Callable[[], tuple[str, ...]] | None = None,
        paginate: bool = False,
        rank_candidates: Callable[[list[VideoCandidate], set[str]], list[VideoCandidate]] | None = None,
        topic_filter: Callable[[dict, str], bool] = is_topic_relevant,
    ):
        self.youtube = youtube
        self.store = CandidateStore()
        self.shorts_only = shorts_only
        self.recent_video_ids = recent_video_ids
        self.last_search_report: dict = {}
        self.paginate = paginate
        self.rank_candidates = rank_candidates
        self.topic_filter = topic_filter
        self._active_query: str | None = None
        self._next_page: str | None = None
        self._used_page_tokens: set[str] = set()

    def has_next_page(self, query: str) -> bool:
        return self.paginate and query == self._active_query and self._next_page is not None

    def search(self, query: str, max_results: int | None = None) -> list[VideoCandidate]:
        """Return new candidates that pass format and topic checks."""
        if max_results is None:
            max_results = 50 if self.recent_video_ids is not None else 10
        search = self.youtube.search_shorts if self.shorts_only else self.youtube.search_videos
        if self.has_next_page(query):
            results = search(query, max_results=max_results, page_token=self._next_page)
        else:
            results = search(query, max_results=max_results)

        if self.paginate:
            if query != self._active_query or self._next_page is None:
                self._used_page_tokens.clear()
            self._active_query = query
            next_page = results.get("nextPageToken")
            if isinstance(next_page, str) and next_page and next_page not in self._used_page_tokens:
                self._next_page = next_page
                self._used_page_tokens.add(next_page)
            else:
                self._next_page = None

        video_ids = [
            item["id"]["videoId"]
            for item in results.get("items", [])
            if isinstance(item.get("id"), dict) and item["id"].get("videoId")
        ]
        if not video_ids:
            self.last_search_report = {
                "query": query, "search_results": 0, "short_candidates": 0,
                "topic_relevant": 0, "new_candidates": 0,
            }
            return []

        details = self.youtube.get_videos(video_ids)
        raw_videos = details.get("items", [])
        short_candidates = []
        relevant_candidates = []
        new_candidates = []

        for video in raw_videos:
            candidate = build_candidate(video)
            if self.shorts_only and not is_short_candidate(candidate):
                continue
            short_candidates.append(candidate)
            if not self.topic_filter(video, query):
                continue
            relevant_candidates.append(candidate)
            if self.store.add(candidate):
                new_candidates.append(candidate)

        if self.recent_video_ids is not None:
            recent = self.recent_video_ids()
            new_candidates = self._vary_order(new_candidates, recent)
            if self.rank_candidates is not None:
                new_candidates = self.rank_candidates(new_candidates, set(recent))

        self.last_search_report = {
            "query": query,
            "search_results": len(video_ids),
            "metadata_results": len(raw_videos),
            "short_candidates": len(short_candidates),
            "topic_relevant": len(relevant_candidates),
            "new_candidates": len(new_candidates),
            "accepted_titles": [c.title for c in new_candidates],
        }
        return new_candidates

    @staticmethod
    def _vary_order(
        candidates: list[VideoCandidate], recent_ids: tuple[str, ...],
    ) -> list[VideoCandidate]:
        recent_order = {video_id: index for index, video_id in enumerate(recent_ids)}
        fresh = [item for item in candidates if item.video_id not in recent_order]
        repeats = [item for item in candidates if item.video_id in recent_order]

        shuffle(fresh)
        repeats.sort(key=lambda item: recent_order[item.video_id])
        return fresh + repeats

    def all_candidates(self) -> list:
        return self.store.all()

    def quota_status(self) -> dict:
        return self.youtube.quota.status()
