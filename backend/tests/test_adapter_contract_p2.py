import sys
from pathlib import Path
import unittest

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.agent import Agent
from src.agent_action import ActionType, AgentAction
from src.agent_state import AgentState
from src.executor import (
    ActionExecutor,
    AuthenticationRequiredError,
    InfrastructureError,
    RateLimitedError,
)
from src.live_youtube_adapter import LiveYouTubeAdapter
from src.local_planner import LocalPlanner
from src.local_player_bridge import PlayerBridgeError
from src.platform_adapter import (
    AdapterAuthenticationError,
    AdapterCapabilities,
    AdapterInfrastructureError,
    AdapterRateLimitError,
    PlaybackStatus,
)
from src.planner import Planner, PlannerError
from src.quota import QuotaExceededError
from src.youtube_adapter import YouTubeAdapter
from src.youtube_client import (
    YouTubeAPIError,
    YouTubeAuthenticationError,
    YouTubeRateLimitError,
)
from tests.test_live_youtube_adapter_recovery import FakeBridge, FakeDiscovery, make_candidate


class FakeLLM:
    def __init__(self, response: str):
        self.response = response
        self.calls = []

    def complete(self, instructions, input_data):
        self.calls.append((instructions, input_data))
        return self.response


class FailingPipeline:
    def __init__(self, error: Exception):
        self.error = error

        class _Store:
            def get(self, _item_id):
                return None

        self.store = _Store()

    def search(self, query: str):
        raise self.error


class AdapterContractP2Tests(unittest.TestCase):
    def test_youtube_adapter_capabilities_omit_scroll_and_back(self):
        adapter = YouTubeAdapter(FailingPipeline(RuntimeError("unused")))
        names = adapter.capabilities.available_action_names()

        self.assertNotIn("scroll", names)
        self.assertNotIn("back", names)
        self.assertEqual(names, ["search", "open", "explore", "wait", "stop"])
        self.assertFalse(adapter.capabilities.has_live_playback)

    def test_planner_constrains_available_actions_from_adapter_capabilities(self):
        class MetadataOnlyDiscovery(FakeDiscovery):
            @property
            def capabilities(self):
                return AdapterCapabilities(
                    can_search=True,
                    can_open=True,
                    can_scroll=False,
                    can_back=False,
                    can_explore=True,
                    can_wait=True,
                    has_live_playback=False,
                )

        first = make_candidate("aaaaaaaaaaa", "First")
        second = make_candidate("bbbbbbbbbbb", "Second")
        agent = Agent(MetadataOnlyDiscovery([first, second]))
        agent.execute(AgentAction(ActionType.SEARCH, "cars"))
        observation = agent.get_observation()

        self.assertEqual(
            observation.available_actions,
            ["search", "open", "explore", "wait", "stop"],
        )

        llm = FakeLLM('{"action":"scroll","value":null}')
        planner = Planner(llm, session=agent.session)
        with self.assertRaises(PlannerError):
            planner.decide(observation)

        _, input_data = llm.calls[0]
        self.assertEqual(
            input_data["available_actions"],
            ["search", "open", "explore", "wait", "stop"],
        )

        local_planner = LocalPlanner(agent.session)
        first_decision = local_planner.decide(observation)
        self.assertEqual(first_decision.type, ActionType.OPEN)
        agent.execute(first_decision)
        next_decision = local_planner.decide(agent.get_observation())
        self.assertEqual(next_decision.type, ActionType.OPEN)
        self.assertEqual(next_decision.value, second.video_id)

    def test_youtube_errors_are_translated_at_adapter_boundary(self):
        cases = [
            (
                QuotaExceededError("budget exhausted"),
                AdapterRateLimitError,
                RateLimitedError,
                AgentState.RATE_LIMITED,
            ),
            (
                YouTubeRateLimitError("429 rate limited"),
                AdapterRateLimitError,
                RateLimitedError,
                AgentState.RATE_LIMITED,
            ),
            (
                YouTubeAuthenticationError("401 bad key"),
                AdapterAuthenticationError,
                AuthenticationRequiredError,
                AgentState.AUTH_REQUIRED,
            ),
            (
                YouTubeAPIError("500 upstream"),
                AdapterInfrastructureError,
                InfrastructureError,
                AgentState.ERROR,
            ),
            (
                requests.Timeout("network timeout"),
                AdapterInfrastructureError,
                InfrastructureError,
                AgentState.ERROR,
            ),
        ]

        for raw_error, adapter_error, executor_error, expected_state in cases:
            with self.subTest(raw_error=type(raw_error).__name__):
                yt_adapter = YouTubeAdapter(FailingPipeline(raw_error))
                with self.assertRaises(adapter_error):
                    yt_adapter.search("jdm")

                live_adapter = LiveYouTubeAdapter(yt_adapter, FakeBridge())
                agent = Agent(live_adapter)
                result = ActionExecutor(agent).execute(
                    AgentAction(ActionType.SEARCH, "jdm")
                )
                self.assertFalse(result.success)
                self.assertEqual(result.error_type, executor_error.__name__)
                self.assertEqual(result.state, expected_state)

    def test_rejected_embed_followed_by_infrastructure_failure_preserves_unavailable_id(self):
        rejected = make_candidate("aaaaaaaaaaa", "Blocked")
        timed_out = make_candidate("bbbbbbbbbbb", "Timed out")
        discovery = FakeDiscovery([rejected, timed_out])
        bridge = FakeBridge({
            rejected.video_id: "YouTube player error 150: owner blocks embedded playback",
            timed_out.video_id: "Timed out waiting for the visible YouTube player",
        })
        adapter = LiveYouTubeAdapter(discovery, bridge)

        adapter.search("jdm")
        outcome = adapter.open_with_outcome(rejected.video_id)

        self.assertEqual(outcome.status, PlaybackStatus.PLATFORM_FAILURE)
        self.assertEqual(outcome.unavailable_item_ids, frozenset({rejected.video_id}))
        self.assertIsInstance(outcome.error, PlayerBridgeError)
        self.assertIsInstance(outcome.error, AdapterInfrastructureError)

        # Verify Agent + ActionExecutor retain the rejected ID in session memory
        # even when the subsequent attempt fails with an infrastructure error.
        agent = Agent(
            LiveYouTubeAdapter(
                FakeDiscovery([rejected, timed_out]),
                FakeBridge({
                    rejected.video_id: "YouTube player error 150: blocked",
                    timed_out.video_id: "Timed out waiting for the visible YouTube player",
                }),
            )
        )
        executor = ActionExecutor(agent)
        self.assertTrue(executor.execute(AgentAction(ActionType.SEARCH, "jdm")).success)

        result = executor.execute(AgentAction(ActionType.OPEN, rejected.video_id))

        self.assertFalse(result.success)
        self.assertEqual(result.error_type, InfrastructureError.__name__)
        self.assertEqual(result.state, AgentState.ERROR)
        self.assertEqual(agent.session.unavailable_item_ids, {rejected.video_id})
        self.assertEqual(agent.session.seen_item_ids, set())
        self.assertIsNone(agent.get_observation().current_item_id)

    def test_scroll_rejected_embed_then_infrastructure_failure_preserves_unavailable_id(self):
        playable = make_candidate("aaaaaaaaaaa", "Playable")
        rejected = make_candidate("bbbbbbbbbbb", "Blocked")
        timed_out = make_candidate("ccccccccccc", "Timed out")
        adapter = LiveYouTubeAdapter(
            FakeDiscovery([playable, rejected, timed_out]),
            FakeBridge({
                rejected.video_id: "YouTube player error 101: embed disabled",
                timed_out.video_id: "Timed out waiting for the visible YouTube player",
            }),
        )
        agent = Agent(adapter)
        executor = ActionExecutor(agent)

        self.assertTrue(executor.execute(AgentAction(ActionType.SEARCH, "jdm")).success)
        self.assertTrue(executor.execute(AgentAction(ActionType.OPEN, playable.video_id)).success)

        result = executor.execute(AgentAction(ActionType.SCROLL))

        self.assertFalse(result.success)
        self.assertEqual(result.error_type, InfrastructureError.__name__)
        self.assertEqual(result.state, AgentState.ERROR)
        self.assertEqual(agent.session.seen_item_ids, {playable.video_id})
        self.assertEqual(agent.session.unavailable_item_ids, {rejected.video_id})
        self.assertEqual(agent.get_observation().current_item_id, playable.video_id)

    def test_queue_exhausted_outcome_distinguished_from_opened_item(self):
        first = make_candidate("aaaaaaaaaaa", "Blocked 1")
        second = make_candidate("bbbbbbbbbbb", "Blocked 2")
        adapter = LiveYouTubeAdapter(
            FakeDiscovery([first, second]),
            FakeBridge({
                first.video_id: "YouTube player error 150: blocked",
                second.video_id: "YouTube player error 100: unavailable",
            }),
        )
        agent = Agent(adapter)
        executor = ActionExecutor(agent)

        executor.execute(AgentAction(ActionType.SEARCH, "jdm"))
        result = executor.execute(AgentAction(ActionType.OPEN, first.video_id))

        self.assertTrue(result.success)
        self.assertEqual(result.state, AgentState.OBSERVE)
        self.assertIsNone(result.observation.current_item_id)
        self.assertEqual(
            result.observation.metadata.get("playback_status"),
            PlaybackStatus.QUEUE_EXHAUSTED.value,
        )
        self.assertEqual(
            agent.session.unavailable_item_ids,
            {first.video_id, second.video_id},
        )
        self.assertEqual(agent.session.seen_item_ids, set())


if __name__ == "__main__":
    unittest.main()
