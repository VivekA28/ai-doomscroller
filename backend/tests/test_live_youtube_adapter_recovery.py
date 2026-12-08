import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.agent import Agent
from src.agent_action import ActionType, AgentAction
from src.local_player_bridge import PlayerBridgeError
from src.live_youtube_adapter import LiveYouTubeAdapter
from src.models import CandidateSignals, VideoCandidate
from src.platform_adapter import PlatformAdapter
from src.session_state import SessionState


def make_candidate(video_id: str, title: str) -> VideoCandidate:
    return VideoCandidate(
        video_id=video_id,
        title=title,
        channel="Test Channel",
        duration_seconds=25,
        signals=CandidateSignals(duration_score=1.0, text_score=0.0),
        metadata={"title": title},
    )


class FakeDiscovery(PlatformAdapter):
    def __init__(self, candidates):
        self.candidates = list(candidates)

    def search(self, query):
        return list(self.candidates)

    def open(self, item_id):
        return next(item for item in self.candidates if item.video_id == item_id)

    def scroll(self):
        return None

    def back(self):
        return None

    def wait(self):
        return None


class FakeBridge:
    def __init__(self, failures=None):
        self.failures = dict(failures or {})
        self.attempted = []
        self.opened = []

    def open_video(self, video_id):
        self.attempted.append(video_id)
        error = self.failures.get(video_id)
        if error is not None:
            raise PlayerBridgeError(error)
        self.opened.append(video_id)
        return {"success": True, "video_id": video_id, "player_state": "cued"}

    def stop_playback(self):
        return {"success": True}


class LiveYouTubeAdapterRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.first = make_candidate("aaaaaaaaaaa", "First")
        self.second = make_candidate("bbbbbbbbbbb", "Second")
        self.third = make_candidate("ccccccccccc", "Third")

    def make_adapter(self, failures=None):
        discovery = FakeDiscovery([self.first, self.second, self.third])
        bridge = FakeBridge(failures)
        return LiveYouTubeAdapter(discovery, bridge), bridge

    def test_recent_feedback_reranks_after_the_prepared_clip(self):
        clips = [make_candidate(str(index) * 11, str(index)) for index in range(1, 6)]
        prepared = []
        prefer_later_clip = False

        def rank(candidates, recent_creators):
            if prefer_later_clip:
                return sorted(candidates, key=lambda candidate: candidate.video_id == "44444444444", reverse=True)
            return candidates

        adapter = LiveYouTubeAdapter(FakeDiscovery(clips), FakeBridge(),
                                     prepare_next=prepared.append, rank_upcoming=rank)
        adapter.search("clips")
        self.assertEqual(adapter.open(clips[0].video_id), clips[0])
        self.assertEqual(prepared[-1], clips[1])
        prefer_later_clip = True
        self.assertEqual(adapter.scroll(), clips[1])
        self.assertEqual(prepared[-1], clips[3])
        self.assertEqual(adapter.scroll(), clips[3])

    def test_open_skips_error_150_and_returns_actual_playable_candidate(self):
        adapter, bridge = self.make_adapter({
            self.first.video_id: "YouTube player error 150: owner blocks embedded playback"
        })
        adapter.search("topic")

        opened = adapter.open(self.first.video_id)

        self.assertEqual(opened.video_id, self.second.video_id)
        self.assertEqual(bridge.attempted, [self.first.video_id, self.second.video_id])
        self.assertEqual(adapter.current_item_id, self.second.video_id)
        self.assertEqual(adapter.unavailable_item_ids, {self.first.video_id})

    def test_open_skips_multiple_known_unavailable_candidates(self):
        adapter, bridge = self.make_adapter({
            self.first.video_id: "YouTube player error 100: video unavailable",
            self.second.video_id: "YouTube player error 101: embedded playback blocked",
        })
        adapter.search("topic")

        opened = adapter.open(self.first.video_id)

        self.assertEqual(opened.video_id, self.third.video_id)
        self.assertEqual(
            bridge.attempted,
            [self.first.video_id, self.second.video_id, self.third.video_id],
        )
        self.assertEqual(
            adapter.unavailable_item_ids,
            {self.first.video_id, self.second.video_id},
        )

    def test_non_video_level_player_error_is_not_silently_skipped(self):
        adapter, bridge = self.make_adapter({
            self.first.video_id: "Timed out waiting for the visible YouTube player"
        })
        adapter.search("topic")

        with self.assertRaises(PlayerBridgeError):
            adapter.open(self.first.video_id)

        self.assertEqual(bridge.attempted, [self.first.video_id])
        self.assertEqual(adapter.unavailable_item_ids, frozenset())
        self.assertIsNone(adapter.current_item_id)

    def test_scroll_skips_unavailable_candidate_and_opens_next(self):
        adapter, bridge = self.make_adapter({
            self.second.video_id: "YouTube player error 150: owner blocks embedded playback"
        })
        adapter.search("topic")
        adapter.open(self.first.video_id)

        opened = adapter.scroll()

        self.assertEqual(opened.video_id, self.third.video_id)
        self.assertEqual(adapter.unavailable_item_ids, {self.second.video_id})
        self.assertEqual(adapter.current_item_id, self.third.video_id)

    def test_open_returns_none_when_all_remaining_candidates_are_unavailable(self):
        adapter, _ = self.make_adapter({
            self.first.video_id: "YouTube player error 150: blocked",
            self.second.video_id: "YouTube player error 101: blocked",
            self.third.video_id: "YouTube player error 100: unavailable",
        })
        adapter.search("topic")

        opened = adapter.open(self.first.video_id)

        self.assertIsNone(opened)
        self.assertIsNone(adapter.current_item_id)
        self.assertEqual(
            adapter.unavailable_item_ids,
            {self.first.video_id, self.second.video_id, self.third.video_id},
        )

    def test_agent_records_skipped_id_and_actual_opened_id(self):
        adapter, _ = self.make_adapter({
            self.first.video_id: "YouTube player error 150: blocked"
        })
        agent = Agent(adapter)
        agent.execute(AgentAction(ActionType.SEARCH, "topic"))

        agent.execute(AgentAction(ActionType.OPEN, self.first.video_id))

        self.assertEqual(agent.get_observation().current_item_id, self.second.video_id)
        self.assertTrue(agent.session.is_item_excluded(self.first.video_id))
        self.assertTrue(agent.session.has_seen_item(self.second.video_id))
        self.assertFalse(agent.session.has_seen_item(self.first.video_id))

    def test_agent_keeps_real_current_item_none_if_every_open_fails(self):
        adapter, _ = self.make_adapter({
            self.first.video_id: "YouTube player error 150: blocked",
            self.second.video_id: "YouTube player error 150: blocked",
            self.third.video_id: "YouTube player error 150: blocked",
        })
        agent = Agent(adapter)
        agent.execute(AgentAction(ActionType.SEARCH, "topic"))

        agent.execute(AgentAction(ActionType.OPEN, self.first.video_id))

        self.assertIsNone(agent.get_observation().current_item_id)
        self.assertEqual(
            agent.session.unavailable_item_ids,
            {self.first.video_id, self.second.video_id, self.third.video_id},
        )


if __name__ == "__main__":
    unittest.main()
