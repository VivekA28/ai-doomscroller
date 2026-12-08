import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch

from hosted_beta import SearchBudget, create_app
from src.agent import Agent
from src.live_youtube_adapter import LiveYouTubeAdapter
from src.local_planner import LocalPlanner
from src.quota import QuotaExceededError
from tests.test_live_youtube_adapter_recovery import FakeDiscovery, make_candidate

ORIGIN = "https://beta.example.test"
INVITE = "local-test-invite-012345678900"
FIRST = "aaaaaaaaaaa"
SECOND = "bbbbbbbbbbb"


def fake_run(player, api_key, quota):
    class Discovery(FakeDiscovery):
        def search(self, topic):
            quota.spend("search.list")
            pairs = [(FIRST, "Drift", "Drift garage"), (SECOND, "Jazz", "Jazz Stage")]
            candidates = [make_candidate(video_id, title) for video_id, key, title in pairs if key == topic]
            return player.rank_candidates(candidates, set())

    def run():
        return Agent(LiveYouTubeAdapter(Discovery([]), player)), LocalPlanner()

    return run


class HostedBetaTests(unittest.TestCase):
    def setUp(self):
        env = {
            "DOOMSCROLLER_BETA_ORIGIN": ORIGIN,
            "DOOMSCROLLER_BETA_INVITE": INVITE,
            "YOUTUBE_API_KEY": "test-server-secret",
        }
        with patch.dict("os.environ", env):
            self.app = create_app(run_factory=fake_run)
        self.registry = self.app.extensions["doomscroller_guests"]
        self.addCleanup(self.registry.close)
        self.left = self.app.test_client()
        self.right = self.app.test_client()

    def get(self, client, path):
        return client.get(path, base_url=ORIGIN)

    def post(self, client, path, data):
        return client.post(path, base_url=ORIGIN, json=data, headers={"Origin": ORIGIN})

    def admit(self, client):
        response = client.post("/invite", base_url=ORIGIN, data={"code": INVITE}, headers={"Origin": ORIGIN})
        self.assertEqual(response.status_code, 303)
        self.assertIn("Secure", response.headers["Set-Cookie"])
        self.assertIn("HttpOnly", response.headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", response.headers["Set-Cookie"])
        return client.get_cookie("__Host-doomscroller_beta", domain="beta.example.test").value

    def test_invite_and_host_checks(self):
        gate = self.get(self.left, "/")
        self.assertIn(b"Invite code", gate.data)
        self.assertNotIn(b"test-server-secret", gate.data)
        self.assertEqual(self.get(self.left, "/api/session").status_code, 401)
        wrong = self.left.post("/invite", base_url=ORIGIN, data={"code": "wrong"}, headers={"Origin": ORIGIN})
        self.assertEqual(wrong.status_code, 403)
        self.assertEqual(self.left.post("/invite", base_url=ORIGIN, data={"code": INVITE}).status_code, 403)
        self.admit(self.left)
        page = self.get(self.left, "/")
        with closing(page):
            self.assertNotIn(b"test-server-secret", page.data)
        self.assertEqual(self.get(self.right, "/api/session").status_code, 401)
        self.assertEqual(self.post(self.left, "/api/youtube/connect", {}).status_code, 404)
        self.assertEqual(self.post(self.left, "/api/session/import-watch-history", {}).status_code, 404)
        self.assertEqual(self.left.post("/api/session/start", base_url=ORIGIN, json={},
                                        headers={"Origin": "https://other.test"}).status_code, 403)
        self.assertEqual(self.left.get("/healthz", base_url="https://other.test").status_code, 400)

    def test_concurrent_topics_commands_and_profiles_are_isolated(self):
        left_token = self.admit(self.left)
        right_token = self.admit(self.right)
        self.assertNotEqual(left_token, right_token)
        self.assertEqual(self.post(self.left, "/api/session/start", {"topic": "Drift"}).status_code, 202)
        self.assertEqual(self.post(self.right, "/api/session/start", {"topic": "Jazz"}).status_code, 202)

        # Poll and receive different commands through the same app and host.
        left = self.get(self.left, "/api/next-command").json["command"]
        right = self.get(self.right, "/api/next-command").json["command"]
        self.assertEqual(left["video_id"], FIRST)
        self.assertEqual(right["video_id"], SECOND)
        for client, command in ((self.left, left), (self.right, right)):
            report = {**command, "type": "command_result", "player_state": "playing", "success": True}
            self.assertEqual(self.post(client, "/api/events", report).status_code, 202)

        ended = {**left, "type": "player_state", "player_state": "ended", "watch_seconds": 20}
        self.post(self.right, "/api/events", ended)
        self.assertEqual(self.get(self.right, "/api/status").json["video_id"], SECOND)
        self.post(self.left, "/api/events", ended)

        left_db = self.registry.get(left_token).player.preferences.path
        right_db = self.registry.get(right_token).player.preferences.path
        self.assertNotEqual(left_db, right_db)
        with closing(sqlite3.connect(left_db)) as left_conn, closing(sqlite3.connect(right_db)) as right_conn:
            self.assertEqual(left_conn.execute("SELECT video FROM watch_time").fetchall(), [(FIRST,)])
            self.assertEqual(right_conn.execute("SELECT video FROM watch_time").fetchall(), [])
        self.post(self.left, "/api/session/stop", {})
        self.assertEqual(self.get(self.right, "/api/session").json["state"], "running")
        self.assertEqual(self.get(self.right, "/api/session").json["topic"], "Jazz")

    def test_expired_invite_session_removes_guest_profile(self):
        token = self.admit(self.left)
        profile = self.registry.get(token).player.preferences.path
        with patch("hosted_beta._IDLE_SECONDS", 0):
            self.assertEqual(self.get(self.left, "/api/session").status_code, 401)
        self.assertFalse(profile.exists())

    def test_global_search_limit_is_atomic(self):
        budget = SearchBudget(3)

        def search(guest_id):
            try:
                budget.spend(guest_id)
            except QuotaExceededError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=10) as pool:
            self.assertEqual(sum(pool.map(search, [str(i) for i in range(10)])), 3)
        per_guest = SearchBudget(100)
        for _ in range(10):
            per_guest.spend("guest")
        with self.assertRaises(QuotaExceededError):
            per_guest.spend("guest")
        per_guest.spend("other")
