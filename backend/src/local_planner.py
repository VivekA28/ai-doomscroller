"""A no-LLM fallback planner for local Doomscroller development."""
from __future__ import annotations

from src.agent_action import ActionType, AgentAction
from src.observation import Observation
from src.session_state import SessionState


class LocalPlanner:
    """Choose safe high-level actions without an external LLM."""

    def __init__(self, session: SessionState | None = None) -> None:
        self.session = session

    def set_session(self, session: SessionState) -> None:
        self.session = session

    def decide(self, observation: Observation) -> AgentAction:
        if observation.state != "observe":
            return AgentAction(ActionType.STOP)

        allowed = (
            set(observation.available_actions)
            if observation.available_actions is not None
            else {action.value for action in ActionType}
        )

        if self.session is None:
            unseen = list(observation.candidates)
        else:
            unseen = [
                item_id for item_id in observation.candidates
                if not self.session.is_item_excluded(item_id)
            ]

        if observation.current_item_id is None:
            if unseen and ActionType.OPEN.value in allowed:
                return AgentAction(ActionType.OPEN, unseen[0])
            return AgentAction(ActionType.STOP)

        if unseen and ActionType.SCROLL.value in allowed:
            return AgentAction(ActionType.SCROLL)

        if unseen and ActionType.OPEN.value in allowed:
            return AgentAction(ActionType.OPEN, unseen[0])

        return AgentAction(ActionType.STOP)
