import json
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.agent_action import ActionType, AgentAction
from src.observation import Observation
from src.planner import Planner, PlannerError
from src.session_state import SessionState


class FakeLLM:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def complete(self, instructions, input_data):
        self.calls.append((instructions, input_data))
        return self.response


class UnavailableSessionItemTests(unittest.TestCase):
    def test_unavailable_ids_are_distinct_from_successfully_seen_ids(self):
        session = SessionState(goal="cars")
        session.record_unavailable_item("blocked-video")

        self.assertFalse(session.has_seen_item("blocked-video"))
        self.assertTrue(session.is_item_excluded("blocked-video"))
        self.assertEqual(session.unavailable_item_ids, {"blocked-video"})

    def test_successfully_recording_item_removes_unavailable_marker(self):
        session = SessionState(goal="cars")
        session.record_unavailable_item("video")
        session.record_item("video")

        self.assertTrue(session.has_seen_item("video"))
        self.assertNotIn("video", session.unavailable_item_ids)

    def test_snapshot_includes_unavailable_ids_and_is_json_safe(self):
        session = SessionState(goal="cars")
        session.record_unavailable_item("blocked")
        snapshot = session.to_dict()

        json.dumps(snapshot)
        self.assertEqual(snapshot["unavailable_item_ids"], ["blocked"])

    def test_planner_filters_seen_and_unavailable_candidates(self):
        session = SessionState(goal="cars")
        session.record_item("viewed")
        session.record_unavailable_item("blocked")
        llm = FakeLLM('{"action":"stop","value":null}')
        planner = Planner(llm, session=session)
        observation = Observation(
            state="observe",
            topic="cars",
            current_item_id=None,
            candidates=["viewed", "blocked", "playable"],
            metadata={},
        )

        planner.decide(observation)

        input_data = llm.calls[0][1]
        self.assertEqual(input_data["observation"]["candidates"], ["playable"])

    def test_planner_rejects_explicit_open_of_unavailable_candidate(self):
        session = SessionState(goal="cars")
        session.record_unavailable_item("blocked")
        planner = Planner(FakeLLM('{"action":"open","value":"blocked"}'), session=session)
        observation = Observation(
            state="observe", topic="cars", current_item_id=None,
            candidates=["blocked"], metadata={}
        )

        with self.assertRaises(PlannerError):
            planner.decide(observation)

    def test_local_planner_stops_when_all_candidates_are_unavailable(self):
        from src.local_planner import LocalPlanner
        session = SessionState(goal="cars")
        session.record_unavailable_item("blocked")
        planner = LocalPlanner(session)
        observation = Observation(
            state="observe", topic="cars", current_item_id=None,
            candidates=["blocked"], metadata={}
        )

        action = planner.decide(observation)

        self.assertEqual(action.type, ActionType.STOP)


if __name__ == "__main__":
    unittest.main()
