import json
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.local_player_bridge import LocalPlayerBridge, PlayerBridgeError


class LocalPlayerBridgeTests(unittest.TestCase):
    def setUp(self):
        self.bridge = LocalPlayerBridge(port=0, command_timeout=2)
        self.bridge.start()

    def tearDown(self):
        self.bridge.stop()

    def get_json(self, path):
        with urllib.request.urlopen(self.bridge.url.rstrip("/") + path, timeout=2) as response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def post_json(self, path, payload):
        request = urllib.request.Request(
            self.bridge.url.rstrip("/") + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=2) as response:
            data = response.read()
            return response.status, (json.loads(data.decode("utf-8")) if data else {})

    def test_player_page_is_served(self):
        with urllib.request.urlopen(self.bridge.url, timeout=2) as response:
            html = response.read().decode("utf-8")
        self.assertEqual(response.status, 200)
        self.assertIn("https://www.youtube.com/iframe_api", html)
        self.assertIn("/api/next-command", html)

    def test_rejects_non_loopback_bind(self):
        with self.assertRaises(ValueError):
            LocalPlayerBridge(host="0.0.0.0")

    def test_open_video_requires_valid_youtube_id(self):
        with self.assertRaises(ValueError):
            self.bridge.open_video("not-an-id")

    def test_status_endpoint_reports_unconnected_initial_state(self):
        status, body = self.get_json("/api/status")
        self.assertEqual(status, 200)
        self.assertFalse(body["connected"])

    def test_open_video_dispatch_and_browser_acknowledgment(self):
        result_box = {}

        def open_in_agent_thread():
            try:
                result_box["result"] = self.bridge.open_video("abcdefghijk")
            except Exception as exc:  # result inspected by test thread
                result_box["error"] = exc

        caller = threading.Thread(target=open_in_agent_thread)
        caller.start()

        deadline = time.monotonic() + 1
        command = None
        while time.monotonic() < deadline and command is None:
            _, body = self.get_json("/api/next-command")
            command = body["command"]
            if command is None:
                time.sleep(0.01)

        self.assertIsNotNone(command)
        self.assertEqual(command["operation"], "open")
        self.assertEqual(command["video_id"], "abcdefghijk")

        status, _ = self.post_json(
            "/api/events",
            {
                "type": "command_result",
                "command_id": command["command_id"],
                "success": True,
                "video_id": "abcdefghijk",
                "player_state": "cued",
                "message": "Video loaded and cued",
            },
        )
        self.assertEqual(status, 202)
        caller.join(timeout=1)
        self.assertFalse(caller.is_alive())
        self.assertNotIn("error", result_box)
        self.assertTrue(result_box["result"]["success"])
        self.assertEqual(self.bridge.status()["video_id"], "abcdefghijk")

    def test_auto_advance_waits_for_matching_end_before_opening_next_video(self):
        from concurrent.futures import ThreadPoolExecutor

        from src.agent import Agent
        from src.agent_action import ActionType, AgentAction
        from src.live_youtube_adapter import LiveYouTubeAdapter
        from src.local_planner import LocalPlanner
        from tests.test_live_youtube_adapter_recovery import FakeDiscovery, make_candidate

        self.bridge.auto_advance = True
        rejected, first, second = "aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"
        discovery = FakeDiscovery([make_candidate(video_id, video_id) for video_id in (rejected, first, second)])
        agent = Agent(LiveYouTubeAdapter(discovery, self.bridge))

        def next_open(video_id):
            _, body = self.get_json("/api/next-command")
            command = body["command"]
            self.assertEqual(command["operation"], "open")
            self.assertEqual(command["video_id"], video_id)
            return command["command_id"]

        def event(command_id, video_id, state, **details):
            status, _ = self.post_json("/api/events", {
                "command_id": command_id,
                "video_id": video_id,
                "player_state": state,
                "type": "player_state",
                **details,
            })
            self.assertEqual(status, 202)

        with ThreadPoolExecutor() as pool:
            run = pool.submit(
                agent.run, LocalPlanner(), AgentAction(ActionType.SEARCH, "topic"), 3
            )
            try:
                event(next_open(rejected), rejected, "error", type="command_result",
                      success=False, message="YouTube player error 150: blocked")
                first_command = next_open(first)
                event(first_command, first, "cued", type="command_result", success=True)
                event(first_command, first, "paused")
                event("stale-command", first, "ended")
                event(first_command, rejected, "ended")
                self.assertNotIn(first, agent.session.seen_item_ids)

                event(first_command, first, "ended")
                second_command = next_open(second)
                # Completion can arrive before the cue acknowledgment.
                event(second_command, second, "ended")
                event(second_command, second, "playing", type="command_result", success=True)
                run.result(timeout=2)
                self.assertEqual(agent.session.seen_item_ids, {first, second})
                self.assertEqual(agent.session.unavailable_item_ids, {rejected})
                self.assertEqual(agent.get_observation().current_item_id, second)
            finally:
                self.bridge.stop()

    def test_manual_open_endpoint_queues_command(self):
        status, body = self.post_json("/api/manual-open", {"video_id": "abcdefghijk"})
        self.assertEqual(status, 202)
        self.assertTrue(body["queued"])
        _, command_body = self.get_json("/api/next-command")
        self.assertEqual(command_body["command"]["video_id"], "abcdefghijk")

    def test_command_times_out_if_browser_does_not_acknowledge(self):
        with self.assertRaises(PlayerBridgeError):
            self.bridge.open_video("abcdefghijk", timeout=0.01)

    def test_timed_out_command_is_discarded_before_late_browser_poll(self):
        with self.assertRaises(PlayerBridgeError):
            self.bridge.open_video("timedout111", timeout=0.01)

        self.assertIsNone(self.bridge._next_command(timeout=0.01))

        # Subsequent valid agent and manual commands remain deliverable.
        result_box = {}

        def open_valid():
            try:
                result_box["result"] = self.bridge.open_video("validnext22")
            except Exception as exc:
                result_box["error"] = exc

        caller = threading.Thread(target=open_valid)
        caller.start()

        deadline = time.monotonic() + 1
        command = None
        while time.monotonic() < deadline and command is None:
            _, body = self.get_json("/api/next-command")
            command = body["command"]
            if command is None:
                time.sleep(0.01)

        self.assertIsNotNone(command)
        self.assertEqual(command["video_id"], "validnext22")

        status, _ = self.post_json(
            "/api/events",
            {
                "type": "command_result",
                "command_id": command["command_id"],
                "success": True,
                "video_id": "validnext22",
                "player_state": "cued",
            },
        )
        self.assertEqual(status, 202)
        caller.join(timeout=1)
        self.assertFalse(caller.is_alive())
        self.assertNotIn("error", result_box)
        self.assertTrue(result_box["result"]["success"])

        manual_status, _ = self.post_json("/api/manual-open", {"video_id": "manualchk33"})
        self.assertEqual(manual_status, 202)
        _, manual_body = self.get_json("/api/next-command")
        self.assertEqual(manual_body["command"]["video_id"], "manualchk33")


if __name__ == "__main__":
    unittest.main()
