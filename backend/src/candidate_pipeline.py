from src.candidate_builder import build_candidate
from src.candidate_store import CandidateStore
from src.short_detector import is_short_candidate
from src.topic_relevance import is_topic_relevant
from src.youtube_client import YouTubeClient


class CandidatePipeline:
    """Search, enrich, screen for short-form signals and check topic relevance."""

    def __init__(self, youtube: YouTubeClient, *, shorts_only: bool = True):
        self.youtube = youtube
        self.store = CandidateStore()
        self.shorts_only = shorts_only
        self.last_search_report: dict = {}

    def search(self, query: str, max_results: int = 10) -> list:
        """Return only new candidates that pass format and topic checks."""
        if self.shorts_only:
            results = self.youtube.search_shorts(query, max_results=max_results)
        else:
            results = self.youtube.search_videos(query, max_results=max_results)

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
            if not is_topic_relevant(video, query):
                continue
            relevant_candidates.append(candidate)
            if self.store.add(candidate):
                new_candidates.append(candidate)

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

    def all_candidates(self) -> list:
        return self.store.all()

    def quota_status(self) -> dict:
        return self.youtube.quota.status()
