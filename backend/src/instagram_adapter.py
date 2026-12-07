"""Session-scoped navigation over a queue of discovered Instagram Reels."""

from collections.abc import Callable

from src.agent_action import ActionType, AgentAction
from src.instagram_oembed import ReelEmbed, ReelUnavailableError, fetch_reel_embed
from src.models import VideoCandidate
from src.platform_adapter import (
    AdapterCapabilities,
    PlatformAdapter,
    PlatformAdapterError,
    PlaybackOutcome,
    PlaybackStatus,
    UnsupportedOperationError,
)
from src.session_state import SessionState


class InstagramAdapter(PlatformAdapter):
    def __init__(
        self,
        discover: Callable[[str], list[VideoCandidate]],
        fetch_embed: Callable[[str], ReelEmbed] = fetch_reel_embed,
    ):
        self._discover = discover
        self._fetch_embed = fetch_embed
        self.session = SessionState(goal="Explore public Instagram Reels")
        self.queue: tuple[VideoCandidate, ...] = ()
        self.current_item: VideoCandidate | None = None
        self.current_embed: ReelEmbed | None = None
        self._next_index: int | None = None

    @property
    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(can_back=False, can_explore=False, can_wait=False)

    def search(self, query: str) -> list[VideoCandidate]:
        candidates = self._discover(query)
        self.queue = tuple(candidates)
        self.current_item = None
        self.current_embed = None
        self._next_index = None
        self.session.record_search(query)
        self.session.record_action(AgentAction(ActionType.SEARCH, query))
        return candidates

    def open_with_outcome(self, item_id: str) -> PlaybackOutcome:
        for index, candidate in enumerate(self.queue):
            if candidate.video_id == item_id:
                self.session.record_action(AgentAction(ActionType.OPEN, item_id))
                return self._advance(index)
        raise UnsupportedOperationError("Select a Reel from the current search results.")

    @property
    def can_advance(self) -> bool:
        return self._next_index is not None and self._next_index <= len(self.queue)

    def scroll_with_outcome(self) -> PlaybackOutcome:
        if self._next_index is None:
            raise UnsupportedOperationError("Open a Reel from the search results first.")
        self.session.record_action(AgentAction(ActionType.SCROLL))
        return self._advance(self._next_index)

    def _advance(self, start: int) -> PlaybackOutcome:
        unavailable = set()
        for index in range(start, len(self.queue)):
            candidate = self.queue[index]
            item_id = candidate.video_id
            if self.session.is_item_excluded(item_id):
                continue
            self._next_index = index
            try:
                embed = self._fetch_embed(candidate.metadata["canonical_url"])
            except ReelUnavailableError:
                self.session.record_unavailable_item(item_id)
                unavailable.add(item_id)
                continue
            except PlatformAdapterError as error:
                return PlaybackOutcome(
                    PlaybackStatus.PLATFORM_FAILURE,
                    unavailable_item_ids=frozenset(unavailable),
                    error=error,
                    message=str(error),
                )
            self.current_item = candidate
            self.current_embed = embed
            self._next_index = index + 1
            self.session.record_item(item_id)
            return PlaybackOutcome(PlaybackStatus.OPENED, candidate, frozenset(unavailable))

        self._next_index = len(self.queue) + 1
        return PlaybackOutcome(
            PlaybackStatus.QUEUE_EXHAUSTED,
            unavailable_item_ids=frozenset(unavailable),
            message="No more Reels in this queue.",
        )

    def open(self, item_id: str) -> VideoCandidate | None:
        outcome = self.open_with_outcome(item_id)
        if outcome.error is not None:
            raise outcome.error
        return outcome.item

    def scroll(self) -> VideoCandidate | None:
        outcome = self.scroll_with_outcome()
        if outcome.error is not None:
            raise outcome.error
        return outcome.item

    def back(self) -> None:
        raise UnsupportedOperationError("Back is unavailable in the Instagram Explorer.")

    def wait(self) -> None:
        raise UnsupportedOperationError("Wait is unavailable in the Instagram Explorer.")
