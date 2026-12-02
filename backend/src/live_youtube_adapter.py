"""Adapter that connects discovered YouTube candidates to the visible player.

This adapter advances through candidates discovered by the search pipeline. It
uses the official YouTube IFrame Player API and does not control YouTube's
native Shorts feed.
"""
from __future__ import annotations

import re

from src.local_player_bridge import PlayerBridgeError
from src.models import VideoCandidate
from src.platform_adapter import PlatformAdapter, UnsupportedOperationError


_EMBED_UNAVAILABLE_ERROR_RE = re.compile(
    r"\bYouTube player error\s+(100|101|150)\b", re.IGNORECASE
)


class LiveYouTubeAdapter(PlatformAdapter):
    """Wrap a discovery adapter and cue videos in LocalPlayerBridge.

    Known video-level failures (removed/private videos and embeds disallowed
    by the owner) are remembered and skipped. Timeouts, disconnected browsers,
    and other bridge failures still propagate as infrastructure errors.
    """

    def __init__(self, discovery: PlatformAdapter, bridge) -> None:
        self.discovery = discovery
        self.bridge = bridge
        self._known: dict[str, VideoCandidate] = {}
        self._feed_ids: list[str] = []
        self._viewed_ids: set[str] = set()
        self._unavailable_ids: set[str] = set()
        self._back_stack: list[str] = []
        self._current_id: str | None = None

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
        candidates = self.discovery.search(query)
        for candidate in candidates:
            self._known[candidate.video_id] = candidate
            if candidate.video_id not in self._feed_ids:
                self._feed_ids.append(candidate.video_id)
        return candidates

    def open(self, item_id: str) -> VideoCandidate | None:
        """Open the requested item, falling forward to another playable item.

        Returns ``None`` when every candidate in this session is either already
        viewed or explicitly rejected by the embedded player.
        """
        if item_id not in self._known:
            raise ValueError(
                f"Video is not a known candidate in this session: {item_id}"
            )
        return self._try_open_from(item_id)

    def scroll(self) -> VideoCandidate | None:
        """Advance to the next unseen, available candidate in the local feed."""
        if not self._feed_ids:
            raise UnsupportedOperationError(
                "No candidates are available; SEARCH for a topic first."
            )

        if self._current_id in self._feed_ids:
            current_index = self._feed_ids.index(self._current_id)
            next_index = (current_index + 1) % len(self._feed_ids)
            start_id = self._feed_ids[next_index]
        else:
            start_id = self._feed_ids[0]

        opened = self._try_open_from(start_id)
        if opened is None and not self._unavailable_ids:
            raise UnsupportedOperationError(
                "No unseen candidates remain. SEARCH or EXPLORE another topic."
            )
        return opened

    def back(self) -> VideoCandidate:
        """Return to the previous playable video in navigation history."""
        while self._back_stack:
            previous_id = self._back_stack.pop()
            candidate = self._known.get(previous_id)
            if candidate is None or previous_id in self._unavailable_ids:
                continue
            try:
                self.bridge.open_video(previous_id)
            except PlayerBridgeError as exc:
                if self._is_video_unavailable_error(exc):
                    self._unavailable_ids.add(previous_id)
                    continue
                raise
            self._current_id = previous_id
            self._viewed_ids.add(previous_id)
            return candidate
        raise UnsupportedOperationError(
            "There is no previous playable video in this session's history."
        )

    def wait(self) -> None:
        """No platform operation is needed for a planner WAIT action."""
        return None

    def stop_playback(self) -> None:
        """Stop actual playback in the visible player."""
        self.bridge.stop_playback()

    @staticmethod
    def _is_video_unavailable_error(error: BaseException) -> bool:
        """Only classify explicit YouTube player errors 100, 101 and 150.

        Other errors (especially bridge timeouts and browser disconnects) must
        not be hidden as bad candidates.
        """
        return bool(_EMBED_UNAVAILABLE_ERROR_RE.search(str(error)))

    def _try_open_from(self, start_id: str) -> VideoCandidate | None:
        if start_id not in self._feed_ids:
            return None

        start_index = self._feed_ids.index(start_id)
        ordered_ids = self._feed_ids[start_index:] + self._feed_ids[:start_index]

        for candidate_id in ordered_ids:
            if (
                candidate_id in self._viewed_ids
                or candidate_id in self._unavailable_ids
            ):
                continue

            candidate = self._known[candidate_id]
            try:
                self._show(candidate, remember_history=True)
            except PlayerBridgeError as exc:
                if not self._is_video_unavailable_error(exc):
                    raise
                self._unavailable_ids.add(candidate_id)
                continue
            return candidate

        return None

    def _show(self, candidate: VideoCandidate, *, remember_history: bool) -> None:
        previous_id = self._current_id
        # Do not mutate navigation state until the browser acknowledges the item.
        self.bridge.open_video(candidate.video_id)
        if remember_history and previous_id and previous_id != candidate.video_id:
            self._back_stack.append(previous_id)
        self._current_id = candidate.video_id
        self._viewed_ids.add(candidate.video_id)
