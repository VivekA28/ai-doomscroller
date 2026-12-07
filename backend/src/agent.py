from collections.abc import Callable
from itertools import count

from src.agent_action import ActionType, AgentAction
from src.agent_state import AgentState
from src.executor import ActionExecutor
from src.observation import Observation
from src.platform_adapter import (
    AdapterInfrastructureError,
    PlatformAdapter,
    PlaybackOutcome,
    PlaybackStatus,
)
from src.planner import PlannerError
from src.session_state import SessionState


class InvalidTransitionError(Exception):
    """Raised when the agent attempts an invalid state transition."""


class Agent:
    """Controls state, executes permitted actions, and owns session memory."""

    VALID_TRANSITIONS = {
        AgentState.IDLE: {AgentState.SEARCH, AgentState.STOPPED},
        AgentState.SEARCH: {
            AgentState.OBSERVE, AgentState.ERROR, AgentState.RATE_LIMITED,
            AgentState.AUTH_REQUIRED, AgentState.STOPPED,
        },
        AgentState.OBSERVE: {
            AgentState.DECIDE, AgentState.ERROR, AgentState.STOPPED,
        },
        AgentState.DECIDE: {
            AgentState.SEARCH, AgentState.SCROLL, AgentState.OPEN,
            AgentState.EXPLORE, AgentState.WAIT, AgentState.OBSERVE,
            AgentState.ERROR, AgentState.AUTH_REQUIRED, AgentState.RATE_LIMITED,
            AgentState.STOPPED, AgentState.SESSION_COMPLETE,
        },
        AgentState.SCROLL: {
            AgentState.OBSERVE, AgentState.ERROR, AgentState.AUTH_REQUIRED,
            AgentState.RATE_LIMITED, AgentState.STOPPED,
        },
        AgentState.OPEN: {
            AgentState.OBSERVE, AgentState.ERROR, AgentState.AUTH_REQUIRED,
            AgentState.RATE_LIMITED, AgentState.STOPPED,
        },
        AgentState.EXPLORE: {
            AgentState.OBSERVE, AgentState.ERROR, AgentState.RATE_LIMITED,
            AgentState.AUTH_REQUIRED, AgentState.STOPPED,
        },
        AgentState.WAIT: {
            AgentState.OBSERVE, AgentState.ERROR, AgentState.AUTH_REQUIRED,
            AgentState.RATE_LIMITED, AgentState.STOPPED,
        },
        AgentState.PAUSED: {AgentState.OBSERVE, AgentState.STOPPED},
        AgentState.ERROR: {AgentState.IDLE, AgentState.STOPPED},
        AgentState.AUTH_REQUIRED: {AgentState.IDLE, AgentState.STOPPED},
        AgentState.RATE_LIMITED: {AgentState.WAIT, AgentState.STOPPED},
        AgentState.STOPPED: set(),
        AgentState.SESSION_COMPLETE: set(),
    }

    def __init__(self, adapter: PlatformAdapter, session: SessionState | None = None):
        self.state = AgentState.IDLE
        self.adapter = adapter
        self.session = session
        self.last_observation: Observation | None = None

    def transition(self, new_state: AgentState) -> None:
        allowed = self.VALID_TRANSITIONS[self.state]
        if new_state not in allowed:
            raise InvalidTransitionError(
                f"Invalid transition: {self.state.value} -> {new_state.value}"
            )
        self.state = new_state

    def get_state(self) -> AgentState:
        return self.state

    def get_observation(self) -> Observation | None:
        return self.last_observation

    _UNSET = object()

    def _create_observation(
        self,
        *,
        topic: str | None | object = _UNSET,
        current_item_id: str | None | object = _UNSET,
        candidates: list[str] | None | object = _UNSET,
        metadata: dict | None | object = _UNSET,
        preserve: bool = False,
    ) -> Observation:
        previous = self.last_observation
        if preserve and previous is not None:
            if topic is self._UNSET:
                topic = previous.topic
            if current_item_id is self._UNSET:
                current_item_id = previous.current_item_id
            if candidates is self._UNSET:
                candidates = list(previous.candidates)
            if metadata is self._UNSET:
                metadata = dict(previous.metadata)
            elif isinstance(metadata, dict):
                merged_metadata = dict(previous.metadata)
                merged_metadata.update(metadata)
                metadata = merged_metadata

        if topic is self._UNSET:
            topic = None
        if current_item_id is self._UNSET:
            current_item_id = None
        if candidates is self._UNSET:
            candidates = []
        if metadata is self._UNSET:
            metadata = {}

        observation = Observation(
            state=self.state.value,
            topic=topic,
            current_item_id=current_item_id,
            candidates=candidates,
            metadata=metadata,
            available_actions=self._available_actions(),
        )
        self.last_observation = observation
        return observation

    def _available_actions(self) -> list[str]:
        capabilities = getattr(self.adapter, "capabilities", None)
        if capabilities is not None:
            return capabilities.available_action_names()
        return [action.value for action in ActionType]

    def _ensure_session(self, goal: str) -> None:
        if self.session is None:
            self.session = SessionState(goal=goal)

    def _sync_unavailable_items(
        self, extra_ids: tuple[str, ...] | frozenset[str] = ()
    ) -> None:
        """Copy live-adapter rejects into session memory for planner filtering."""
        if self.session is None:
            return
        unavailable = set(getattr(self.adapter, "unavailable_item_ids", ()))
        unavailable.update(extra_ids)
        for item_id in unavailable:
            self.session.record_unavailable_item(item_id)

    def _apply_playback_outcome(
        self,
        outcome: PlaybackOutcome,
        *,
        fallback_item_id: str | None | object = _UNSET,
        empty_metadata: dict | None | object = _UNSET,
    ) -> tuple[str | None | object, dict | None | object]:
        """Record newly unavailable/opened items and propagate platform failures."""
        self._sync_unavailable_items(outcome.unavailable_item_ids)
        if outcome.status == PlaybackStatus.PLATFORM_FAILURE:
            if outcome.error is not None:
                raise outcome.error
            raise AdapterInfrastructureError(
                outcome.message or "Platform playback failure"
            )
        if outcome.status == PlaybackStatus.OPENED:
            if outcome.item is not None:
                actual_item_id = outcome.item.video_id
                if self.session is not None:
                    self.session.record_item(actual_item_id)
                return actual_item_id, {
                    "item": self._candidate_metadata(outcome.item),
                    "playback_status": outcome.status.value,
                }
            if (
                fallback_item_id is not self._UNSET
                and isinstance(fallback_item_id, str)
                and self.session is not None
            ):
                self.session.record_item(fallback_item_id)
            return fallback_item_id, empty_metadata

        # QUEUE_EXHAUSTED: preserve the adapter's real current item without
        # marking the requested target as seen.
        current_item_id = getattr(self.adapter, "current_item_id", None)
        return current_item_id, {"playback_status": outcome.status.value}

    @staticmethod
    def _candidate_metadata(candidate) -> dict:
        """Convert a normalized candidate to the planner/UI-safe item payload."""
        return {
            "video_id": candidate.video_id,
            "title": candidate.title,
            "channel": candidate.channel,
            "duration_seconds": candidate.duration_seconds,
            "signals": {
                "duration_score": candidate.signals.duration_score,
                "text_score": candidate.signals.text_score,
                "visual_score": candidate.signals.visual_score,
            },
            "metadata": dict(candidate.metadata),
        }

    def execute(self, action: AgentAction) -> None:
        transitions = {
            ActionType.SEARCH: AgentState.SEARCH,
            ActionType.SCROLL: AgentState.SCROLL,
            ActionType.OPEN: AgentState.OPEN,
            ActionType.EXPLORE: AgentState.EXPLORE,
            ActionType.WAIT: AgentState.WAIT,
            ActionType.STOP: AgentState.STOPPED,
        }

        if action.type == ActionType.BACK:
            if self.state == AgentState.OBSERVE:
                self.transition(AgentState.DECIDE)
            elif self.state != AgentState.DECIDE:
                raise InvalidTransitionError(
                    f"Invalid transition for BACK: {self.state.value} -> back"
                )
            try:
                outcome = self.adapter.back_with_outcome()
                current_id, metadata = self._apply_playback_outcome(
                    outcome,
                    fallback_item_id=getattr(self.adapter, "current_item_id", None),
                )
            except Exception:
                self._sync_unavailable_items()
                raise
            if self.session is not None:
                self.session.record_action(action)
            self.transition(AgentState.OBSERVE)
            if metadata is self._UNSET:
                self._create_observation(current_item_id=current_id, preserve=True)
            else:
                self._create_observation(
                    current_item_id=current_id,
                    metadata=metadata,
                    preserve=True,
                )
            return

        if action.type == ActionType.SEARCH and action.value is None:
            raise ValueError("SEARCH action requires a query")
        if action.type == ActionType.OPEN and action.value is None:
            raise ValueError("OPEN action requires an item ID")
        if action.type == ActionType.EXPLORE and action.value is None:
            raise ValueError("EXPLORE action requires a topic")

        if action.type == ActionType.SEARCH:
            self._ensure_session(action.value)
        elif action.type != ActionType.STOP and self.session is None:
            raise RuntimeError("SessionState must exist before this action")

        if action.type == ActionType.OPEN and self.session.is_item_excluded(action.value):
            raise ValueError(
                f"OPEN target has already been viewed or is unavailable: {action.value}"
            )

        # Stop the actual player before making STOPPED terminal.
        if action.type == ActionType.STOP:
            self.adapter.stop_playback()

        if self.state == AgentState.OBSERVE:
            self.transition(AgentState.DECIDE)
        self.transition(transitions[action.type])

        if self.session is not None:
            self.session.record_action(action)

        if action.type == ActionType.SEARCH:
            candidates = self.adapter.search(action.value)
            self.session.record_search(action.value)
            candidate_ids = [candidate.video_id for candidate in candidates]
            self.transition(AgentState.OBSERVE)
            self._create_observation(
                topic=action.value,
                candidates=candidate_ids,
                metadata={"candidate_count": len(candidates)},
            )

        elif action.type == ActionType.OPEN:
            try:
                outcome = self.adapter.open_with_outcome(action.value)
                current_item_id, metadata = self._apply_playback_outcome(
                    outcome,
                    fallback_item_id=action.value,
                    empty_metadata=None,
                )
            except Exception:
                self._sync_unavailable_items()
                raise

            self.transition(AgentState.OBSERVE)
            if metadata is self._UNSET:
                self._create_observation(
                    current_item_id=current_item_id,
                    preserve=True,
                )
            else:
                self._create_observation(
                    current_item_id=current_item_id,
                    metadata=metadata,
                    preserve=True,
                )

        elif action.type == ActionType.SCROLL:
            try:
                outcome = self.adapter.scroll_with_outcome()
                current_item_id, metadata = self._apply_playback_outcome(
                    outcome,
                    fallback_item_id=self._UNSET,
                    empty_metadata=self._UNSET,
                )
            except Exception:
                self._sync_unavailable_items()
                raise
            self.transition(AgentState.OBSERVE)
            if metadata is self._UNSET:
                self._create_observation(
                    current_item_id=current_item_id,
                    preserve=True,
                )
            else:
                self._create_observation(
                    current_item_id=current_item_id,
                    metadata=metadata,
                    preserve=True,
                )

        elif action.type == ActionType.EXPLORE:
            candidates = self.adapter.search(action.value)
            self.session.record_search(action.value)
            self.session.record_discovered_topic(action.value)
            candidate_ids = [candidate.video_id for candidate in candidates]
            self.transition(AgentState.OBSERVE)
            self._create_observation(
                topic=action.value,
                candidates=candidate_ids,
                metadata={"candidate_count": len(candidates), "exploration": True},
            )

        elif action.type == ActionType.WAIT:
            self.adapter.wait()
            self.transition(AgentState.OBSERVE)
            self._create_observation(preserve=True)

        elif action.type == ActionType.STOP:
            return

    def run(
        self,
        planner,
        initial_action: AgentAction,
        max_steps: int | None = 10,
        *,
        executor: ActionExecutor | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> None:
        """Run until a terminal outcome or an optional action limit is reached."""
        executor = executor or ActionExecutor(self)
        action = initial_action
        steps = count() if max_steps is None else range(max_steps)
        for _ in steps:
            if should_stop is not None and should_stop():
                return
            outcome = executor.execute(action)
            if not outcome.success or (should_stop is not None and should_stop()):
                return
            if self.state in {
                AgentState.STOPPED,
                AgentState.SESSION_COMPLETE,
                AgentState.ERROR,
                AgentState.AUTH_REQUIRED,
                AgentState.RATE_LIMITED,
            }:
                return
            observation = self.get_observation()
            if observation is None:
                raise RuntimeError("Agent has no observation after executing an action")
            if hasattr(planner, "set_session") and self.session is not None:
                planner.set_session(self.session)
            try:
                action = planner.decide(observation)
            except PlannerError:
                self.transition(AgentState.ERROR)
                return
