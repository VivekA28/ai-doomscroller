from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum

from src.agent_action import ActionType
from src.models import VideoCandidate


class PlatformAdapterError(RuntimeError):
    """Base error raised at the platform adapter boundary."""


class UnsupportedOperationError(PlatformAdapterError):
    """Raised when an adapter cannot perform a requested operation."""


class AdapterAuthenticationError(PlatformAdapterError):
    """Raised when a platform rejects or lacks valid credentials."""


class AdapterRateLimitError(PlatformAdapterError):
    """Raised when a platform or local safety budget rejects requests."""


class AdapterInfrastructureError(PlatformAdapterError):
    """Raised when a transport, player bridge, or upstream service fails."""


@dataclass(frozen=True)
class AdapterCapabilities:
    """Explicit actions and playback semantics supported by an adapter."""

    can_search: bool = True
    can_open: bool = True
    can_scroll: bool = True
    can_back: bool = True
    can_explore: bool = True
    can_wait: bool = True
    has_live_playback: bool = False

    def supported_actions(self) -> tuple[ActionType, ...]:
        """Return the ActionTypes permitted by these capabilities."""
        actions: list[ActionType] = []
        if self.can_search:
            actions.append(ActionType.SEARCH)
        if self.can_scroll:
            actions.append(ActionType.SCROLL)
        if self.can_open:
            actions.append(ActionType.OPEN)
        if self.can_back:
            actions.append(ActionType.BACK)
        if self.can_explore:
            actions.append(ActionType.EXPLORE)
        if self.can_wait:
            actions.append(ActionType.WAIT)
        actions.append(ActionType.STOP)
        return tuple(actions)

    def available_action_names(self) -> list[str]:
        """Return permitted action names for planner input/validation."""
        return [action.value for action in self.supported_actions()]

    def supports(self, action_type: ActionType) -> bool:
        """Return whether the adapter supports the given ActionType."""
        return action_type in self.supported_actions()


class PlaybackStatus(str, Enum):
    """Explicit outcome categories for adapter navigation/playback attempts."""

    OPENED = "opened"
    QUEUE_EXHAUSTED = "queue_exhausted"
    PLATFORM_FAILURE = "platform_failure"


@dataclass(frozen=True)
class PlaybackOutcome:
    """Typed outcome reporting what happened during open, scroll, or back."""

    status: PlaybackStatus
    item: VideoCandidate | None = None
    unavailable_item_ids: frozenset[str] = frozenset()
    error: Exception | None = None
    message: str = ""


class PlatformAdapter(ABC):
    """
    Abstract interface between the agent and a content platform.

    The agent should only interact with this interface.
    Platform-specific implementation belongs in subclasses.
    """

    @property
    def capabilities(self) -> AdapterCapabilities:
        """Declare operations supported by this adapter."""
        return AdapterCapabilities()

    @abstractmethod
    def search(self, query: str) -> list[VideoCandidate]:
        """Search for content and return discovered candidates."""
        raise NotImplementedError

    @abstractmethod
    def scroll(self) -> VideoCandidate | None:
        """Move to the next content position when supported."""
        raise NotImplementedError

    @abstractmethod
    def open(self, item_id: str) -> VideoCandidate | None:
        """Open a content item and return its normalized item data, if available."""
        raise NotImplementedError

    @abstractmethod
    def back(self) -> VideoCandidate | None:
        """Return to the previous view when supported."""
        raise NotImplementedError

    @abstractmethod
    def wait(self) -> None:
        """Wait without taking another navigation action."""
        raise NotImplementedError

    def open_with_outcome(self, item_id: str) -> PlaybackOutcome:
        """Open a content item and return a typed PlaybackOutcome."""
        return self._outcome_from_legacy_call(lambda: self.open(item_id))

    def scroll_with_outcome(self) -> PlaybackOutcome:
        """Advance to the next item and return a typed PlaybackOutcome."""
        return self._outcome_from_legacy_call(self.scroll)

    def back_with_outcome(self) -> PlaybackOutcome:
        """Return to the previous item and return a typed PlaybackOutcome."""
        return self._outcome_from_legacy_call(self.back)

    def _outcome_from_legacy_call(self, call) -> PlaybackOutcome:
        result = call()
        if result is not None:
            return PlaybackOutcome(status=PlaybackStatus.OPENED, item=result)
        if self.capabilities.has_live_playback:
            return PlaybackOutcome(
                status=PlaybackStatus.QUEUE_EXHAUSTED,
                message="No playable candidates remain in this session.",
            )
        return PlaybackOutcome(status=PlaybackStatus.OPENED, item=None)

    def stop_playback(self) -> None:
        """Stop live playback if the adapter owns a playback surface.

        Metadata-only adapters intentionally inherit this no-op implementation.
        """
        return None
