"""Single-process, invite-only guest beta for a TLS-terminating host."""

import atexit
import hmac
import os
import secrets
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime
from itertools import cycle
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from flask import Flask, Response, jsonify, redirect, request, send_file

from src.agent import Agent
from src.browser_youtube_session import BrowserYouTubeSession, RefillPlanner
from src.candidate_pipeline import CandidatePipeline
from src.feed_preferences import FeedPreferences
from src.live_youtube_adapter import LiveYouTubeAdapter
from src.local_planner import LocalPlanner
from src.local_player_bridge import LocalPlayerBridge
from src.quota import QuotaExceededError
from src.topic_relevance import is_session_topic_match
from src.youtube_adapter import YouTubeAdapter
from src.youtube_client import YouTubeClient


_PLAYER = Path(__file__).resolve().parent / "player" / "index.html"
_MAX_GUESTS = 8
_IDLE_SECONDS = 600
_SESSION_SECONDS = 4 * 3600
_SEARCHES_PER_GUEST = 10
_PACIFIC = ZoneInfo("America/Los_Angeles")
_GATE = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Doomscroller beta</title>
<style>
  body { color: #f4f0ff; background: #111017; font: 1rem system-ui, sans-serif; margin: 0; }
  main { max-width: 29rem; padding: 4rem 1.5rem; margin: auto; }
  input, button { font: inherit; padding: .65rem; border-radius: .4rem; }
  input { box-sizing: border-box; display: block; width: 100%; margin: .5rem 0 1rem; }
  button { background: #dcc1ff; color: #171224; border: 0; cursor: pointer; }
</style>
<main>
  <h1>Doomscroller beta</h1>
  <p>Use the invite code to try a YouTube Shorts feed based on a topic you pick.</p>
  <p>Your playback and skips personalize this visit. The beta clears your profile when the session expires.</p>
  <form method="post" action="/invite">
    <label for="code">Invite code</label>
    <input id="code" name="code" type="password" required maxlength="128" autofocus>
    <button type="submit">Open Doomscroller</button>
  </form>
  <p role="status">{notice}</p>
</main>
</html>"""


class SearchBudget:
    """Count actual search requests across guests and for each guest."""

    def __init__(self, limit: int):
        self.limit = limit
        self._lock = Lock()
        self._day = None
        self._used = 0
        self._guests: dict[str, int] = {}

    def _roll_day(self) -> None:
        day = datetime.now(_PACIFIC).date()
        if day != self._day:
            self._day = day
            self._used = 0
            self._guests.clear()

    def spend(self, guest_id: str) -> None:
        with self._lock:
            self._roll_day()
            used = self._guests.get(guest_id, 0)
            if self._used >= self.limit or used >= _SEARCHES_PER_GUEST:
                raise QuotaExceededError("The beta search allowance has been reached.")
            self._used += 1
            self._guests[guest_id] = used + 1

    def guest_status(self, guest_id: str) -> dict:
        with self._lock:
            self._roll_day()
            used = self._guests.get(guest_id, 0)
            return {"budget": _SEARCHES_PER_GUEST, "used": used,
                    "remaining": min(_SEARCHES_PER_GUEST - used, self.limit - self._used)}

    def forget_guest(self, guest_id: str) -> None:
        with self._lock:
            self._guests.pop(guest_id, None)


@dataclass
class GuestQuota:
    budget: SearchBudget
    guest_id: str

    def spend(self, operation: str) -> None:
        if operation == "search.list":
            self.budget.spend(self.guest_id)

    def status(self) -> dict:
        return self.budget.guest_status(self.guest_id)


class HostedPlayerBridge(LocalPlayerBridge):
    """Use the existing playback queue through Flask instead of a loopback listener."""

    def __init__(self):
        super().__init__(auto_advance=True)
        self._hosted_open = True

    def _transport_available(self) -> bool:
        return self._hosted_open

    def stop(self) -> None:
        with self._lock:
            self._hosted_open = False
            super().stop()

    def receive(self, event: dict) -> None:
        command_id = event.get("command_id")
        if not isinstance(command_id, str):
            return
        with self._lock:
            if command_id in self._pending and not self._session_cancelled:
                self._record_event(event)


@dataclass
class Guest:
    player: HostedPlayerBridge
    session: BrowserYouTubeSession
    storage: TemporaryDirectory
    created: float
    last_seen: float
    poll: Lock = field(default_factory=Lock)

    def close(self) -> None:
        self.session.stop()
        self.player.stop()
        self.storage.cleanup()


def youtube_run(player, api_key, quota):
    order = cycle(("relevance", "date", "viewCount"))

    def make_run():
        pipeline = CandidatePipeline(
            YouTubeClient(api_key=api_key, quota_tracker=quota, search_order=order.__next__),
            recent_video_ids=player.recent_video_ids,
            paginate=True,
            rank_candidates=player.rank_candidates,
            topic_filter=is_session_topic_match,
        )
        adapter = LiveYouTubeAdapter(
            YouTubeAdapter(pipeline), player,
            rank_upcoming=player.rank_upcoming, prepare_next=player.prepare_next,
        )
        return Agent(adapter), RefillPlanner(LocalPlanner(), pipeline.has_next_page)

    return make_run


class Guests:
    def __init__(self, api_key, budget, run_factory):
        self.api_key = api_key
        self.budget = budget
        self.run_factory = run_factory
        self._lock = Lock()
        self._guests = {}
        self._closing = Event()
        self._reaper = Thread(target=self._reap_periodically, daemon=True)
        self._reaper.start()

    def _reap_periodically(self):
        while not self._closing.wait(60):
            with self._lock:
                self._reap(time.monotonic())

    def _reap(self, now):
        expired = [token for token, guest in self._guests.items()
                   if now - guest.last_seen >= _IDLE_SECONDS or now - guest.created >= _SESSION_SECONDS]
        for token in expired:
            self._guests.pop(token).close()
            self.budget.forget_guest(token)

    def get(self, token):
        if not token:
            return None
        with self._lock:
            now = time.monotonic()
            self._reap(now)
            guest = self._guests.get(token)
            if guest is not None:
                guest.last_seen = now
            return guest

    def admit(self):
        with self._lock:
            now = time.monotonic()
            self._reap(now)
            if len(self._guests) >= _MAX_GUESTS:
                return None
            token = secrets.token_urlsafe(32)
            storage = TemporaryDirectory(prefix="doomscroller-guest-")
            try:
                player = HostedPlayerBridge()
                player.preferences = FeedPreferences(Path(storage.name) / "preferences.sqlite3")
                quota = GuestQuota(self.budget, token)
                session = BrowserYouTubeSession(player, self.run_factory(player, self.api_key, quota), None)
                player.browser_session = session
                self._guests[token] = Guest(player, session, storage, now, now)
            except BaseException:
                storage.cleanup()
                raise
            return token

    def close(self):
        self._closing.set()
        with self._lock:
            for guest in self._guests.values():
                guest.close()
            self._guests.clear()


def create_app(*, run_factory=youtube_run):
    origin = os.environ.get("DOOMSCROLLER_BETA_ORIGIN", "").rstrip("/")
    public = urlsplit(origin)
    if (public.scheme not in ("http", "https") or not public.hostname or public.username or public.password
            or public.path or public.query or public.fragment
            or (public.scheme == "http" and public.hostname not in ("localhost", "127.0.0.1"))):
        raise ValueError("Set DOOMSCROLLER_BETA_ORIGIN to the exact HTTPS origin (HTTP only on loopback).")
    invite = os.environ.get("DOOMSCROLLER_BETA_INVITE", "")
    if (not 24 <= len(invite) <= 128 or not invite.isascii()
            or not all(char.isalnum() or char in "_-" for char in invite)):
        raise ValueError("Set DOOMSCROLLER_BETA_INVITE to a random URL-safe code of at least 24 characters.")
    api_key = os.environ.get("YOUTUBE_API_KEY")
    if not api_key:
        raise ValueError("Set the server-side YOUTUBE_API_KEY.")
    budget = int(os.environ.get("DOOMSCROLLER_BETA_SEARCHES_PER_DAY", "60"))
    if budget < 1:
        raise ValueError("DOOMSCROLLER_BETA_SEARCHES_PER_DAY must be positive.")

    app = Flask(__name__)
    app.config.update(MAX_CONTENT_LENGTH=8192, TRUSTED_HOSTS=[public.hostname])
    guests = Guests(api_key, SearchBudget(budget), run_factory)
    atexit.register(guests.close)
    app.extensions["doomscroller_guests"] = guests
    secure = public.scheme == "https"
    cookie = "__Host-doomscroller_beta" if secure else "doomscroller_beta_dev"

    def current():
        return guests.get(request.cookies.get(cookie))

    def gate(notice="", status=200):
        return Response(_GATE.replace("{notice}", notice), status=status, mimetype="text/html")

    def status(guest, code=200):
        summary = guest.session.status()
        # Provider exception text may include upstream details. Give guests stable messages.
        summary["activity"] = [
            event if event["success"] else {
                **event, "message": "Search could not continue. Try another topic later."
                if event["action"] == "search" else "This action could not finish."
            }
            for event in summary["activity"]
        ]
        return jsonify(**summary, hosted_beta=True, personalized_feed=True), code

    @app.before_request
    def check_request():
        if request.host != public.netloc:
            return jsonify(error="Open the configured beta address."), 400
        if request.method == "POST" and request.headers.get("Origin") != origin:
            return jsonify(error="Open the beta page directly and try again."), 403
        if request.path.startswith("/api/") and request.headers.get("Sec-Fetch-Site") not in (None, "same-origin"):
            return jsonify(error="Open the beta page directly and try again."), 403

    @app.after_request
    def headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.get("/healthz")
    def health():
        return "ok"

    @app.get("/")
    def index():
        return send_file(_PLAYER, conditional=False, etag=False) if current() else gate()

    @app.post("/invite")
    def join():
        code = request.form.get("code", "")
        if not hmac.compare_digest(code.encode(), invite.encode()):
            return gate("That invite code didn’t match.", 403)
        if current() is not None:
            return redirect("/", code=303)
        token = guests.admit()
        if token is None:
            return gate("The beta is full right now. Try again later.", 503)
        response = redirect("/", code=303)
        response.set_cookie(cookie, token, max_age=_SESSION_SECONDS, secure=secure,
                            httponly=True, samesite="Strict", path="/")
        return response

    @app.route("/api/<path:action>", methods=["GET", "POST"])
    def api(action):
        guest = current()
        if guest is None:
            return jsonify(error="Your beta session expired. Reload to enter your invite code."), 401
        player = guest.player
        if request.method == "GET":
            if action == "session":
                return status(guest)
            if action == "status":
                data = player.status()
                return jsonify(connected=data["connected"], player_state=data["player_state"],
                               video_id=data["video_id"], current_time=data["current_time"])
            if action == "next-command":
                if not guest.poll.acquire(blocking=False):
                    return jsonify(error="Use one player tab per browser."), 429
                try:
                    return jsonify(command=player._next_command())
                finally:
                    guest.poll.release()
        elif action in ("session/start", "session/stop", "session/reset-preferences", "events"):
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                return jsonify(error="Expected a JSON object."), 400
            if action == "events":
                if payload.get("type") not in ("command_result", "player_state", "watch_summary"):
                    return jsonify(error="Unknown player event."), 400
                if payload.get("type") == "command_result" and not isinstance(payload.get("success"), bool):
                    return jsonify(error="Expected a playback result."), 400
                player.receive(payload)
                return jsonify(accepted=True), 202
            if action == "session/start":
                try:
                    guest.session.start(payload.get("topic"))
                except ValueError as error:
                    return jsonify(error=str(error)), 400
            elif action == "session/stop":
                guest.session.stop()
            else:
                try:
                    player.preferences.clear()
                except (OSError, sqlite3.Error):
                    return jsonify(error="Could not reset guest preferences."), 503
            return status(guest, 202)
        return jsonify(error="Not available in the guest beta."), 404

    return app
