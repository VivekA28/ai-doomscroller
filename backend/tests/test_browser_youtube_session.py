import json
import time
import unittest
from threading import Event
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from src.agent import Agent
from src.browser_youtube_session import BrowserYouTubeSession, RefillPlanner
from src.candidate_pipeline import CandidatePipeline
from src.live_youtube_adapter import LiveYouTubeAdapter
from src.local_planner import LocalPlanner
from src.local_player_bridge import LocalPlayerBridge
from src.topic_relevance import is_session_topic_match
from src.youtube_adapter import YouTubeAdapter
from tests.test_live_youtube_adapter_recovery import FakeDiscovery, make_candidate


class BrowserYouTubeSessionTests(unittest.TestCase):
    def setUp(self):
        self.first = "aaaaaaaaaaa"
        self.second = "bbbbbbbbbbb"
        self.bridge = LocalPlayerBridge(port=0, command_timeout=1, auto_advance=True)

        def make_run():
            discovery = FakeDiscovery(
                [make_candidate(self.first, "First"), make_candidate(self.second, "Second")]
            )
            return Agent(LiveYouTubeAdapter(discovery, self.bridge)), LocalPlanner()

        self.session = BrowserYouTubeSession(self.bridge, make_run, max_steps=3)
        self.bridge.browser_session = self.session
        self.origin = self.bridge.start().rstrip("/")
        self.addCleanup(self.bridge.stop)
        self.addCleanup(self.session.stop)

    def request(self, path, payload=None, *, origin=None):
        headers = {} if payload is None else {
            "Content-Type": "application/json", "Origin": origin or self.origin,
        }
        request = Request(
            self.origin + path,
            data=None if payload is None else json.dumps(payload).encode(),
            headers=headers,
        )
        with urlopen(request, timeout=2) as response:
            return response.status, json.load(response)

    def next_open(self, expected_id):
        _, response = self.request("/api/next-command")
        command = response["command"]
        self.assertEqual(command["operation"], "open")
        self.assertEqual(command["video_id"], expected_id)
        self.request("/api/events", {
            "type": "command_result", "command_id": command["command_id"],
            "video_id": expected_id, "player_state": "playing", "success": True,
        })
        return command

    def finish(self, command, state):
        self.request("/api/events", {
            "type": "player_state", "command_id": command["command_id"],
            "video_id": command["video_id"], "player_state": state,
        })

    def await_state(self, expected):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            _, status = self.request("/api/session")
            if status["state"] == expected:
                return status
            time.sleep(0.02)
        self.fail(f"Session did not reach {expected}: {status}")

    def test_history_import_resolves_only_validated_video_ids(self):
        preferences = Mock()
        preferences.set_history_seeds.return_value = 1
        self.bridge.preferences = preferences
        lookup = Mock(return_value={"items": [{
            "id": self.first,
            "snippet": {"title": "A Short", "channelTitle": "A creator"},
            "contentDetails": {"duration": "PT20S"},
        }]})
        self.bridge.preference_video_lookup = lookup

        endpoint = "/api/session/import-watch-history"
        with self.assertRaises(HTTPError) as invalid:
            self.request(endpoint, {"video_ids": ["invalid"]})
        self.assertEqual(invalid.exception.code, 400)
        lookup.assert_not_called()
        self.assertEqual(self.request(endpoint, {"video_ids": [self.first, self.first]}),
                         (200, {"count": 1}))
        lookup.assert_called_once_with([self.first])
        self.assertEqual(preferences.set_history_seeds.call_args.args[0][0].video_id, self.first)

    def test_connect_can_load_desktop_oauth_client_from_local_browser(self):
        connect = "/api/youtube/connect"
        client = {"installed": {"client_id": "test-client", "client_secret": "test-secret"}}
        payload = {"client": client}

        with self.assertRaises(HTTPError) as cross_origin:
            self.request(connect, payload, origin="https://unrelated.example")
        self.assertEqual(cross_origin.exception.code, 403)
        with self.assertRaises(HTTPError) as wrong_client_type:
            self.request(connect, {"client": {"web": client["installed"]}})
        self.assertEqual(wrong_client_type.exception.code, 400)
        self.assertFalse(self.request("/api/session")[1]["account_configured"])

        status, response = self.request(connect, payload)
        self.assertEqual(status, 200)
        self.assertEqual(set(response), {"url"})
        auth = urlsplit(response["url"])
        self.assertEqual(auth.hostname, "accounts.google.com")
        self.assertEqual(parse_qs(auth.query)["redirect_uri"], [self.origin + "/api/youtube/callback"])
        self.assertNotIn("test-secret", response["url"])
        self.assertTrue(self.request("/api/session")[1]["account_configured"])
        self.assertFalse(self.request("/api/session")[1]["account_connected"])
        _, next_response = self.request(connect, {})
        self.assertEqual(parse_qs(urlsplit(next_response["url"]).query)["client_id"], ["test-client"])

    def test_browser_starts_skips_and_finishes_session(self):
        status, _ = self.request("/api/session/start", {"topic": "JDM cars"})
        self.assertEqual(status, 202)
        first = self.next_open(self.first)
        self.finish(first, "skipped")
        self.finish(self.next_open(self.second), "ended")
        result = self.await_state("completed")
        self.assertEqual(result["topic"], "JDM cars")
        self.assertEqual(result["candidates"], 2)
        self.assertEqual(result["activity"][-1]["item"], self.second)

    def test_stop_cancels_inflight_playback_and_allows_new_topic(self):
        self.request("/api/session/start", {"topic": "First topic"})
        self.next_open(self.first)
        self.request("/api/session/stop", {})
        self.await_state("stopped")
        self.request("/api/session/start", {"topic": "Second topic"})
        self.next_open(self.first)
        self.assertEqual(self.session.status()["topic"], "Second topic")

    def test_new_topic_replaces_an_active_clip_without_stopping_first(self):
        class TopicDiscovery(FakeDiscovery):
            def search(self, query):
                return [self.candidates[0 if query == "cars" else 1]]

        def make_run():
            discovery = TopicDiscovery([
                make_candidate(self.first, "Cars"), make_candidate(self.second, "Space"),
            ])
            return Agent(LiveYouTubeAdapter(discovery, self.bridge)), LocalPlanner()

        self.session.make_run = make_run
        self.request("/api/session/start", {"topic": "cars"})
        old = self.next_open(self.first)
        status, changed = self.request("/api/session/start", {"topic": "space"})
        self.assertEqual(status, 202)
        self.assertEqual(changed["topic"], "space")
        self.assertGreater(changed["session_id"], old["session_id"])

        self.finish(old, "ended")
        current = self.next_open(self.second)
        self.assertEqual(current["session_id"], changed["session_id"])
        self.finish(current, "ended")
        _, response = self.request("/api/next-command")
        stop = response["command"]
        self.assertEqual(stop["session_id"], changed["session_id"])
        self.assertEqual(stop["operation"], "stop")
        self.request("/api/events", {
            "type": "command_result", "command_id": stop["command_id"],
            "success": True, "player_state": "stopped",
        })
        result = self.await_state("completed")
        self.assertEqual(result["topic"], "space")
        self.assertEqual(result["opened"], 1)
        self.assertFalse(any(event["item"] == self.first for event in result["activity"]))

    def test_latest_topic_wins_when_a_search_is_in_flight(self):
        entered = Event()
        release = Event()
        queried = []

        class SlowDiscovery(FakeDiscovery):
            def search(self, query):
                queried.append(query)
                if query == "cars":
                    entered.set()
                    release.wait(2)
                return super().search(query)

        def make_run():
            discovery = SlowDiscovery([make_candidate(self.first, "Clip")])
            return Agent(LiveYouTubeAdapter(discovery, self.bridge)), LocalPlanner()

        self.session.make_run = make_run
        self.request("/api/session/start", {"topic": "cars"})
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(1))
        self.request("/api/session/start", {"topic": "music"})
        _, latest = self.request("/api/session/start", {"topic": "space"})
        self.assertEqual(latest["state"], "switching")
        release.set()
        candidate = self.next_open(self.first)
        self.assertEqual(candidate["session_id"], latest["session_id"])
        self.assertEqual(queried, ["cars", "space"])

    def test_cross_origin_post_cannot_start_session(self):
        with self.assertRaises(HTTPError) as error:
            self.request("/api/session/start", {"topic": "JDM"}, origin="https://example.com")
        self.assertEqual(error.exception.code, 403)
        error.exception.close()
        self.assertEqual(self.session.status()["state"], "idle")

    def test_repeated_topic_prefers_fresh_clips_even_if_previous_playback_was_stopped(self):
        ids = (self.first, self.second)
        youtube = Mock()
        youtube.search_shorts.return_value = {
            "items": [{"id": {"videoId": video_id}} for video_id in ids],
        }
        youtube.get_videos.return_value = {
            "items": [
                {
                    "id": video_id,
                    "snippet": {"title": "A short music video", "channelTitle": "Example"},
                    "contentDetails": {"duration": "PT30S"},
                }
                for video_id in ids
            ],
        }

        def make_run():
            pipeline = CandidatePipeline(youtube, recent_video_ids=self.bridge.recent_video_ids)
            adapter = LiveYouTubeAdapter(YouTubeAdapter(pipeline), self.bridge)
            return Agent(adapter), LocalPlanner()

        self.session.make_run = make_run
        # Control the random first pick. The repeat order must come from history.
        with patch("src.candidate_pipeline.shuffle"):
            self.request("/api/session/start", {"topic": "music"})
            self.next_open(self.first)
            self.request("/api/session/stop", {})
            self.await_state("stopped")
            self.request("/api/session/start", {"topic": "music"})
            self.next_open(self.second)

        self.assertEqual(self.bridge.recent_video_ids(), ids)
        self.assertEqual(youtube.search_shorts.call_count, 2)
        youtube.search_shorts.assert_called_with("music", max_results=50)

    def test_full_fresh_pool_is_shuffled_before_oldest_repeats(self):
        ids = tuple(str(index) for index in range(9))
        candidates = [make_candidate(video_id, video_id) for video_id in ids]
        with patch("src.candidate_pipeline.shuffle", side_effect=lambda group: group.reverse()):
            ordered = CandidatePipeline._vary_order(candidates, ("1", "0"))
        self.assertEqual(
            [candidate.video_id for candidate in ordered],
            ["8", "7", "6", "5", "4", "3", "2", "1", "0"],
        )

    def test_continuous_session_refills_past_eight_actions_and_stops_at_exhaustion(self):
        first_page = tuple(f"{index:011d}" for index in range(9))
        last_id = "00000000009"
        youtube = Mock()
        youtube.search_shorts.side_effect = [
            {"items": [{"id": {"videoId": item}} for item in first_page], "nextPageToken": "p2"},
            {"items": [{"id": {"videoId": first_page[0]}}], "nextPageToken": "p3"},
            {"items": [{"id": {"videoId": last_id}}], "nextPageToken": "p3"},
        ]
        youtube.get_videos.side_effect = lambda ids: {
            "items": [
                {
                    "id": item,
                    "snippet": {"title": "Music Short", "channelTitle": "Example"},
                    "contentDetails": {"duration": "PT30S"},
                }
                for item in ids
            ],
        }

        def make_run():
            pipeline = CandidatePipeline(youtube, paginate=True)
            adapter = LiveYouTubeAdapter(YouTubeAdapter(pipeline), self.bridge)
            return Agent(adapter), RefillPlanner(LocalPlanner(), pipeline.has_next_page)

        self.session.make_run = make_run
        self.session.max_steps = None
        self.request("/api/session/start", {"topic": "music"})
        for item in first_page:
            self.finish(self.next_open(item), "skipped")
        self.finish(self.next_open(last_id), "ended")

        _, response = self.request("/api/next-command")
        stop = response["command"]
        self.assertEqual(stop["operation"], "stop")
        self.request("/api/events", {
            "type": "command_result", "command_id": stop["command_id"],
            "success": True, "player_state": "stopped",
        })
        result = self.await_state("completed")
        self.assertEqual(result["opened"], 10)
        self.assertEqual(youtube.search_shorts.call_count, 3)
        youtube.search_shorts.assert_called_with("music", max_results=10, page_token="p3")

    def test_browser_skips_an_off_topic_page_and_opens_only_a_topic_match(self):
        youtube = Mock()
        youtube.search_shorts.side_effect = [
            {"items": [{"id": {"videoId": self.first}}], "nextPageToken": "more"},
            {"items": [{"id": {"videoId": self.second}}]},
        ]
        youtube.get_videos.side_effect = [
            {"items": [{
                "id": self.first,
                "snippet": {"title": "Developer conference", "channelTitle": "Example"},
                "contentDetails": {"duration": "PT30S"},
            }]},
            {"items": [{
                "id": self.second,
                "snippet": {"title": "Jazz guitar lesson", "channelTitle": "Example"},
                "contentDetails": {"duration": "PT30S"},
            }]},
        ]

        def make_run():
            pipeline = CandidatePipeline(youtube, paginate=True, topic_filter=is_session_topic_match)
            adapter = LiveYouTubeAdapter(YouTubeAdapter(pipeline), self.bridge)
            return Agent(adapter), RefillPlanner(LocalPlanner(), pipeline.has_next_page)

        self.session.make_run = make_run
        self.request("/api/session/start", {"topic": "jazz guitar"})
        self.next_open(self.second)
        youtube.search_shorts.assert_called_with("jazz guitar", max_results=10, page_token="more")
        self.assertNotIn(self.first, self.bridge.recent_video_ids())

    def test_open_command_includes_the_next_candidate_thumbnail(self):
        thumbnail = f"https://i.ytimg.com/vi/{self.second}/hqdefault.jpg"

        def make_run():
            first = make_candidate(self.first, "First")
            second = make_candidate(self.second, "Second")
            second.metadata["snippet"] = {"thumbnails": {"high": {"url": thumbnail}}}
            discovery = FakeDiscovery([first, second])
            adapter = LiveYouTubeAdapter(discovery, self.bridge, prepare_next=self.bridge.prepare_next)
            return Agent(adapter), LocalPlanner()

        self.session.make_run = make_run
        self.request("/api/session/start", {"topic": "music"})
        first = self.next_open(self.first)
        self.assertEqual(
            first["next_preview"],
            {"video_id": self.second, "thumbnail_url": thumbnail},
        )
        self.finish(first, "ended")
        second = self.next_open(self.second)
        self.assertNotIn("next_preview", second)
