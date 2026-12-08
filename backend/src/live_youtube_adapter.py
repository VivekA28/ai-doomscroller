"""Adapter that connects discovered YouTube candidates to the visible player.

This adapter advances through candidates discovered by the search pipeline. It
uses the official YouTube IFrame Player API and does not control YouTube's
native Shorts feed.
"""
from __future__ import annotations

import re
from collections.abc import Callable

from src.local_player_bridge import PlayerBridgeError
from src.models import VideoCandidate
from src.platform_adapter import (
    AdapterCapabilities,
    AdapterInfrastructureError,
    PlatformAdapter,
    PlatformAdapterError,
    PlaybackOutcome,
    PlaybackStatus,
    UnsupportedOperationError,
)
from src.youtube_adapter import call_with_youtube_error_translation


_EMBED_UNAVAILABLE_ERROR_RE = re.compile(
    r"\bYouTube player error\s+(100|101|150)\b", re.IGNORECASE
)

_LIVE_YOUTUBE_CAPABILITIES = AdapterCapabilities(
    can_search=True,
    can_open=True,
    can_scroll=True,
    can_back=True,
    can_explore=True,
    can_wait=True,
    has_live_playback=True,
)


class LiveYouTubeAdapter(PlatformAdapter):
    """Wrap a discovery adapter and cue videos in LocalPlayerBridge.

    Known video-level failures (removed/private videos and embeds disallowed
    by the owner) are remembered and skipped. Timeouts, disconnected browsers,
    and other bridge failures are surfaced as shared infrastructure failures
    while preserving any newly discovered unavailable IDs.
    """

    def __init__(
        self,
        discovery: PlatformAdapter,
        bridge,
        *,
        prepare_next: Callable[[VideoCandidate | None], None] | None = None,
        rank_upcoming: Callable[[list[VideoCandidate], tuple[str, ...]], list[VideoCandidate]] | None = None,
    ) -> None:
        self.discovery = discovery
        self.bridge = bridge
        self.prepare_next = prepare_next
        self.rank_upcoming = rank_upcoming
        self._prepared_id: str | None = None
        self._known: dict[str, VideoCandidate] = {}
        self._feed_ids: list[str] = []
        self._viewed_ids: set[str] = set()
        self._unavailable_ids: set[str] = set()
        self._back_stack: list[str] = []
        self._current_id: str | None = None

    @property
    def capabilities(self) -> AdapterCapabilities:
        """Declare operations supported by the live YouTube player adapter."""
        return _LIVE_YOUTUBE_CAPABILITIES

    @property
    def current_item_id(self) -> str | None:
        """The last candidate acknowledged by the visible player."""
        return self._current_id

    @property
    def unavailable_item_ids(self) -> frozenset[str]:
        """IDs rejected by YouTube's player with a known video-level error."""
        return frozenset(self._unavailable_ids)

    def search(self, query: str) -> list[VideoCandidate]:
        """Delegate search and cache candidates for validated navigation."""
        candidates = call_with_youtube_error_translation(
            lambda: self.discovery.search(query)
        )
        for candidate in candidates:
            self._known[candidate.video_id] = candidate
            if candidate.video_id not in self._feed_ids:
                self._feed_ids.append(candidate.video_id)
        return candidates

    def open_with_outcome(self, item_id: str) -> PlaybackOutcome:
        """Open the requested item and return a typed PlaybackOutcome."""
        if item_id not in self._known:
            raise ValueError(
                f"Video is not a known candidate in this session: {item_id}"
            )
        return self._try_open_outcome_from(item_id)

    def open(self, item_id: str) -> VideoCandidate | None:
        """Open the requested item, falling forward to another playable item.

        Returns ``None`` when every candidate in this session is either already
        viewed or explicitly rejected by the embedded player.
        """
        return self._unwrap_outcome(self.open_with_outcome(item_id))

    def scroll_with_outcome(self) -> PlaybackOutcome:
        """Advance to the next unseen, available candidate and report outcome."""
        if not self._feed_ids:
            raise UnsupportedOperationError(
                "No candidates are available; SEARCH for a topic first."
            )

        if self._prepared_id is not None:
            start_id = self._prepared_id
        elif self._current_id in self._feed_ids:
            current_index = self._feed_ids.index(self._current_id)
            next_index = (current_index + 1) % len(self._feed_ids)
            start_id = self._feed_ids[next_index]
        else:
            start_id = self._feed_ids[0]

        outcome = self._try_open_outcome_from(start_id)
        if outcome.status == PlaybackStatus.QUEUE_EXHAUSTED and not self._unavailable_ids:
            raise UnsupportedOperationError(
                "No unseen candidates remain. SEARCH or EXPLORE another topic."
            )
        return outcome

    def scroll(self) -> VideoCandidate | None:
        """Advance to the next unseen, available candidate in the local feed."""
        return self._unwrap_outcome(self.scroll_with_outcome())

    def back_with_outcome(self) -> PlaybackOutcome:
        """Return to the previous playable video and report a typed outcome."""
        self._prepared_id = None
        newly_unavailable: set[str] = set()
        while self._back_stack:
            previous_id = self._back_stack.pop()
            candidate = self._known.get(previous_id)
            if candidate is None or previous_id in self._unavailable_ids:
                continue
            try:
                if self.prepare_next is not None:
                    self.prepare_next(None)
                self.bridge.open_video(previous_id)
            except Exception as exc:
                if self._is_video_unavailable_error(exc):
                    self._unavailable_ids.add(previous_id)
                    newly_unavailable.add(previous_id)
                    continue
                translated = self._translate_bridge_error(exc)
                return PlaybackOutcome(
                    status=PlaybackStatus.PLATFORM_FAILURE,
                    unavailable_item_ids=frozenset(newly_unavailable),
                    error=translated,
                    message=str(translated),
                )
            self._current_id = previous_id
            self._viewed_ids.add(previous_id)
            return PlaybackOutcome(
                status=PlaybackStatus.OPENED,
                item=candidate,
                unavailable_item_ids=frozenset(newly_unavailable),
            )
        error = UnsupportedOperationError(
            "There is no previous playable video in this session's history."
        )
        return PlaybackOutcome(
            status=PlaybackStatus.PLATFORM_FAILURE,
            unavailable_item_ids=frozenset(newly_unavailable),
            error=error,
            message=str(error),
        )

    def back(self) -> VideoCandidate:
        """Return to the previous playable video in navigation history."""
        outcome = self.back_with_outcome()
        if outcome.status == PlaybackStatus.PLATFORM_FAILURE:
            assert outcome.error is not None
            raise outcome.error
        assert outcome.item is not None
        return outcome.item

    def wait(self) -> None:
        """No platform operation is needed for a planner WAIT action."""
        return None

    def stop_playback(self) -> None:
        """Stop actual playback in the visible player."""
        try:
            self.bridge.stop_playback()
        except Exception as exc:
            raise self._translate_bridge_error(exc) from exc

    @staticmethod
    def _is_video_unavailable_error(error: BaseException) -> bool:
        """Only classify explicit YouTube player errors 100, 101 and 150.

        Other errors (especially bridge timeouts and browser disconnects) must
        not be hidden as bad candidates.
        """
        return bool(_EMBED_UNAVAILABLE_ERROR_RE.search(str(error)))

    @staticmethod
    def _translate_bridge_error(error: Exception) -> PlatformAdapterError:
        """Translate bridge/runtime exceptions to shared adapter categories."""
        if isinstance(error, PlatformAdapterError):
            return error
        translated = AdapterInfrastructureError(str(error))
        translated.__cause__ = error
        return translated

    @staticmethod
    def _unwrap_outcome(outcome: PlaybackOutcome) -> VideoCandidate | None:
        if outcome.status == PlaybackStatus.PLATFORM_FAILURE:
            assert outcome.error is not None
            raise outcome.error
        if outcome.status == PlaybackStatus.QUEUE_EXHAUSTED:
            return None
        return outcome.item

    def _try_open_outcome_from(self, start_id: str) -> PlaybackOutcome:
        if start_id not in self._feed_ids:
            return PlaybackOutcome(
                status=PlaybackStatus.QUEUE_EXHAUSTED,
                message="Requested candidate is not in this session's feed.",
            )

        start_index = self._feed_ids.index(start_id)
        ordered_ids = self._feed_ids[start_index:] + self._feed_ids[:start_index]
        newly_unavailable: set[str] = set()

        eligible = [
            candidate_id for candidate_id in ordered_ids
            if candidate_id not in self._viewed_ids and candidate_id not in self._unavailable_ids
        ]
        while eligible:
            candidate_id, *eligible = eligible
            candidate = self._known[candidate_id]
            # The already prepared clip plays first. Rerank its successors using the latest feedback.
            if self.rank_upcoming is not None and eligible:
                recent_creators = ()
                if len(self._viewed_ids) % 4 == 2:
                    recent_ids = [*self._back_stack[-3:], self._current_id, candidate_id]
                    recent_creators = tuple(
                        self._known[item_id].channel.casefold() for item_id in recent_ids if item_id in self._known
                    )
                ranked = self.rank_upcoming([self._known[item_id] for item_id in eligible], recent_creators)
                eligible = [item.video_id for item in ranked]
            following_id = eligible[0] if eligible else None
            if self.prepare_next is not None:
                self.prepare_next(self._known[following_id] if following_id is not None else None)
            try:
                self._show(candidate, remember_history=True)
            except Exception as exc:
                if self._is_video_unavailable_error(exc):
                    self._unavailable_ids.add(candidate_id)
                    newly_unavailable.add(candidate_id)
                    continue
                translated = self._translate_bridge_error(exc)
                return PlaybackOutcome(
                    status=PlaybackStatus.PLATFORM_FAILURE,
                    unavailable_item_ids=frozenset(newly_unavailable),
                    error=translated,
                    message=str(translated),
                )
            self._prepared_id = following_id if self.rank_upcoming is not None else None
            return PlaybackOutcome(
                status=PlaybackStatus.OPENED,
                item=candidate,
                unavailable_item_ids=frozenset(newly_unavailable),
            )

        return PlaybackOutcome(
            status=PlaybackStatus.QUEUE_EXHAUSTED,
            unavailable_item_ids=frozenset(newly_unavailable),
            message="No playable candidates remain in this session.",
        )

    def _show(self, candidate: VideoCandidate, *, remember_history: bool) -> None:
        previous_id = self._current_id
        # Do not mutate navigation state until the browser acknowledges the item.
        self.bridge.open_video(candidate.video_id)
        if remember_history and previous_id and previous_id != candidate.video_id:
            self._back_stack.append(previous_id)
        self._current_id = candidate.video_id
        self._viewed_ids.add(candidate.video_id)
