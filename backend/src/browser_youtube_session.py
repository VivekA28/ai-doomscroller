"""Run one browser-controlled YouTube session at a time."""

from collections.abc import Callable
from threading import Event, Lock, Thread
from typing import Protocol

from src.agent import Agent
from src.agent_action import ActionType, AgentAction
from src.agent_state import AgentState
from src.executor import ActionExecutor
from src.local_player_bridge import LocalPlayerBridge
from src.observation import Observation
from src.session_state import SessionState


class SessionPlanner(Protocol):
    def decide(self, observation: Observation) -> AgentAction: ...


class RefillPlanner:
    """Load the next page of the current topic when no playable candidates remain."""

    def __init__(self, planner: SessionPlanner, has_next_page: Callable[[str], bool]):
        self.planner = planner
        self.has_next_page = has_next_page
        self.session: SessionState | None = None

    def set_session(self, session: SessionState) -> None:
        self.session = session
        set_session = getattr(self.planner, "set_session", None)
        if set_session is not None:
            set_session(session)

    def decide(self, observation: Observation) -> AgentAction:
        if (
            observation.state == "observe"
            and observation.topic
            and self.session is not None
            and self.has_next_page(observation.topic)
            and all(self.session.is_item_excluded(item) for item in observation.candidates)
        ):
            return AgentAction(ActionType.SEARCH, observation.topic)
        return self.planner.decide(observation)


class BrowserYouTubeSession:
    def __init__(
        self,
        bridge: LocalPlayerBridge,
        make_run: Callable[[], tuple[Agent, SessionPlanner]],
        max_steps: int | None,
    ) -> None:
        self.bridge = bridge
        self.make_run = make_run
        self.max_steps = max_steps
        self._lock = Lock()
        self._stopping = Event()
        self._status = {"state": "idle", "topic": "", "activity": [], "session_id": 0}
        self._pending_topic: str | None = None

    def status(self) -> dict:
        with self._lock:
            return {**self._status, "activity": list(self._status["activity"])}

    def start(self, topic: str) -> None:
        if not isinstance(topic, str) or not topic.strip() or len(topic.strip()) > 200:
            raise ValueError("Enter a topic between 1 and 200 characters.")
        topic = topic.strip()
        with self._lock:
            active = self._status["state"] in ("running", "stopping", "switching")
            self._status = {
                "state": "switching" if active else "running",
                "topic": topic,
                "activity": [],
                "session_id": self._status["session_id"] + 1,
            }
            if active:
                self._pending_topic = topic
                self._stopping.set()
                self.bridge.cancel_session_playback()
            else:
                self._launch_locked(topic)

    def _launch_locked(self, topic: str) -> None:
        self._stopping.clear()
        self.bridge.reset_session_playback(self._status["session_id"])
        self._status["state"] = "running"
        Thread(target=self._run, args=(topic,), daemon=True).start()

    def stop(self) -> None:
        with self._lock:
            self._pending_topic = None
            if self._status["state"] in ("running", "switching"):
                self._status["state"] = "stopping"
                self._stopping.set()
            self.bridge.cancel_session_playback()

    def _run(self, topic: str) -> None:
        state = "completed"
        try:
            agent, planner = self.make_run()

            def publish(event: dict) -> None:
                observation = agent.get_observation()
                entry = {**event, "item": observation.current_item_id if observation else None}
                with self._lock:
                    if self._stopping.is_set():
                        return
                    self._status["activity"] = (self._status["activity"] + [entry])[-8:]
                    if observation:
                        self._status["candidates"] = len(observation.candidates)
                    if agent.session:
                        self._status["opened"] = len(agent.session.seen_item_ids)
                        self._status["unavailable"] = len(agent.session.unavailable_item_ids)

            executor = ActionExecutor(agent, event_sink=publish)
            agent.run(
                planner,
                AgentAction(ActionType.SEARCH, topic),
                max_steps=self.max_steps,
                executor=executor,
                should_stop=self._stopping.is_set,
            )
            if agent.get_state() in (AgentState.ERROR, AgentState.AUTH_REQUIRED, AgentState.RATE_LIMITED):
                state = "failed"
        except Exception:
            state = "failed"
            with self._lock:
                if not self._stopping.is_set():
                    self._status["message"] = "The session failed. Check the runner configuration and retry."
        finally:
            with self._lock:
                topic = self._pending_topic
                self._pending_topic = None
                if topic is not None:
                    self._launch_locked(topic)
                else:
                    self._status["state"] = "stopped" if self._stopping.is_set() else state
