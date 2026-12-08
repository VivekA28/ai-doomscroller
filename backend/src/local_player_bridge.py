"""Loopback-only HTTP bridge for a visible YouTube IFrame Player page.

Run from the backend directory with:
    python -m src.local_player_bridge

The browser page is a separate UI. Agent code can use ``open_video`` to cue a
known YouTube video and wait for the page to acknowledge the actual player event.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
import uuid
import webbrowser
from collections.abc import Callable
from collections import OrderedDict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

from src.candidate_builder import build_candidate
from src.models import VideoCandidate
from src.platform_adapter import AdapterInfrastructureError, PlatformAdapterError
from src.youtube_account import AccountError, YouTubeAccount
from src.youtube_adapter import call_with_youtube_error_translation
from src.feed_preferences import FeedPreferences
from src.youtube_credentials import CredentialVault

if TYPE_CHECKING:
    from src.browser_youtube_session import BrowserYouTubeSession

logger = logging.getLogger(__name__)
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_MAX_BODY_BYTES = 64 * 1024
_RECENT_VIDEO_LIMIT = 50


class PlayerBridgeError(AdapterInfrastructureError):
    """Raised when the visible player cannot complete a bridge operation."""


class LocalPlayerBridge:
    """Serve the player UI and deliver acknowledged commands to one browser.

    The server binds only to 127.0.0.1. It never accepts arbitrary URLs or
    browser code; commands are a small allow-listed set of player operations.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        *,
        command_timeout: float = 20.0,
        auto_advance: bool = False,
        player_html_path: str | Path | None = None,
    ) -> None:
        if host != "127.0.0.1":
            raise ValueError("LocalPlayerBridge must bind to 127.0.0.1 only")
        if not 0 <= port <= 65535:
            raise ValueError("port must be between 0 and 65535")
        if command_timeout <= 0:
            raise ValueError("command_timeout must be positive")

        self.host = host
        self.port = port
        self.command_timeout = command_timeout
        self.auto_advance = auto_advance
        self.player_html_path = Path(player_html_path) if player_html_path else (
            Path(__file__).resolve().parents[1] / "player" / "index.html"
        )
        self.browser_session: BrowserYouTubeSession | None = None
        self.youtube_account: YouTubeAccount | None = None
        self.youtube_vault: CredentialVault | None = None
        self.preferences: FeedPreferences | None = None
        self.preference_video_lookup: Callable[[list[str]], dict] | None = None
        self._session_cancelled = False
        self._browser_session_id = 0
        self._next_preview: dict[str, str] | None = None
        self._recent_videos: OrderedDict[str, None] = OrderedDict()
        self._pending: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()
        self._commands_cond = threading.Condition(self._lock)
        self._commands: deque[dict[str, Any]] = deque()
        self._max_commands = 100
        self._status: dict[str, Any] = {
            "connected": False,
            "player_state": "not_ready",
            "video_id": None,
            "current_time": 0,
            "updated_at": time.time(),
        }
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/"

    def start(self) -> str:
        """Start serving the UI in a daemon thread and return its local URL."""
        with self._lock:
            if self._server is not None:
                return self.url
            if not self.player_html_path.is_file():
                raise FileNotFoundError(
                    f"Player UI not found: {self.player_html_path}. "
                    "Apply the player slice from the repository root."
                )
            self._server = ThreadingHTTPServer(
                (self.host, self.port), self._make_handler()
            )
            self._server.daemon_threads = True
            self.port = int(self._server.server_address[1])
            self._thread = threading.Thread(
                target=self._server.serve_forever,
                name="doomscroller-player-http",
                daemon=True,
            )
            self._thread.start()
            logger.info("Local YouTube player available at %s", self.url)
            return self.url

    def stop(self) -> None:
        """Stop the local HTTP server and release pending callers."""
        with self._commands_cond:
            server, thread = self._server, self._thread
            self._server = None
            self._thread = None
            self._commands.clear()
            self._commands_cond.notify_all()
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=2)
        with self._commands_cond:
            pending = list(self._pending.values())
            self._pending.clear()
        for item in pending:
            item["result"] = {
                "success": False,
                "message": "Local player bridge stopped",
            }
            item["event"].set()
            item["finished"].set()

    def open_video(self, video_id: str, *, timeout: float | None = None) -> dict[str, Any]:
        """Cue a known video in the visible page and await its player event.

        The page cues by default, preserving the user's control over playback.
        If the user enables playback in the page, subsequent open commands load
        videos for playback. A successful result means the player reported the
        video cued or playing. In auto-advance mode, also wait for the clip
        to finish before returning control to the agent.
        """
        self._validate_video_id(video_id)
        return self._dispatch("open", video_id, timeout=timeout)

    def stop_playback(self, *, timeout: float | None = None) -> dict[str, Any]:
        """Ask the visible player to stop and wait for command acknowledgment."""
        return self._dispatch("stop", None, timeout=timeout)

    def prepare_next(self, candidate: VideoCandidate | None) -> None:
        """Prepare the next candidate's public thumbnail using YouTube metadata."""
        preview = None
        if candidate is not None:
            snippet = candidate.metadata.get("snippet") or {}
            thumbnails = snippet.get("thumbnails") or {}
            thumbnail = thumbnails.get("high") or thumbnails.get("medium") or thumbnails.get("default")
            url = thumbnail.get("url") if isinstance(thumbnail, dict) else None
            if isinstance(url, str):
                try:
                    parts = urlsplit(url)
                except ValueError:
                    parts = None
                if parts and parts.scheme == "https" and parts.netloc in ("i.ytimg.com", "img.youtube.com"):
                    preview = {"video_id": candidate.video_id, "thumbnail_url": url}
        with self._commands_cond:
            self._next_preview = preview

    def reset_session_playback(self, session_id: int) -> None:
        with self._commands_cond:
            self._browser_session_id = session_id
            self._next_preview = None
            self._session_cancelled = False

    def cancel_session_playback(self) -> None:
        with self._commands_cond:
            self._session_cancelled = True
            for command_id, pending in self._pending.items():
                self._discard_queued_command_locked(command_id)
                if not pending["event"].is_set():
                    pending["result"] = {"success": False, "message": "Session stopped"}
                    pending["event"].set()
                if not pending["finished"].is_set():
                    pending["completion"] = {"player_state": "error", "message": "Session stopped"}
                    pending["finished"].set()

    def recent_video_ids(self) -> tuple[str, ...]:
        """Return videos played or explicitly skipped, oldest first."""
        with self._lock:
            return tuple(self._recent_videos)

    def status(self) -> dict[str, Any]:
        """Return the latest player status reported by the browser page."""
        with self._lock:
            return dict(self._status)

    def _transport_available(self) -> bool:
        return self._server is not None

    def _dispatch(
        self, operation: str, video_id: str | None, *, timeout: float | None
    ) -> dict[str, Any]:
        if not self._transport_available():
            raise PlayerBridgeError("Player bridge is not running; call start() first")
        command_id = uuid.uuid4().hex
        wait_for_end = operation == "open" and self.auto_advance
        pending = {
            "event": threading.Event(),
            "result": None,
            "finished": threading.Event(),
            "completion": None,
            "video_id": video_id,
        }
        command = {
            "command_id": command_id,
            "operation": operation,
            "video_id": video_id,
        }
        try:
            with self._commands_cond:
                if self._session_cancelled:
                    raise PlayerBridgeError("Session stopped")
                if self.browser_session is not None:
                    command["session_id"] = self._browser_session_id
                    if operation == "open" and self._next_preview is not None:
                        command["next_preview"] = self._next_preview
                self._pending[command_id] = pending
                self._enqueue_command(command, timeout=1.0)

            wait_for = self.command_timeout if timeout is None else timeout
            if not pending["event"].wait(wait_for):
                raise PlayerBridgeError(
                    "Timed out waiting for the visible YouTube player. "
                    "Open the local player page and check that it is connected."
                )
            result = pending["result"]
            if not result.get("success"):
                raise PlayerBridgeError(str(result.get("message", "Player command failed")))
            if wait_for_end:
                if not pending["finished"].wait(600):
                    raise PlayerBridgeError(
                        "Timed out waiting for the video to finish. Check the visible player."
                    )
                completion = pending["completion"]
                if completion is None:
                    raise PlayerBridgeError("Local player bridge stopped")
                if completion["player_state"] == "error":
                    raise PlayerBridgeError(str(completion.get("message", "Player failed during playback")))
            return dict(result)
        finally:
            with self._commands_cond:
                self._pending.pop(command_id, None)
                self._discard_queued_command_locked(command_id)

    def _enqueue_command(self, command: dict[str, Any], *, timeout: float = 1.0) -> None:
        deadline = time.monotonic() + timeout
        with self._commands_cond:
            while len(self._commands) >= self._max_commands:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise PlayerBridgeError("Player command queue is full")
                self._commands_cond.wait(remaining)
            if self._session_cancelled:
                raise PlayerBridgeError("Session stopped")
            self._commands.append(command)
            self._commands_cond.notify()

    def _discard_queued_command_locked(self, command_id: str) -> None:
        kept = deque(cmd for cmd in self._commands if cmd.get("command_id") != command_id)
        if len(kept) != len(self._commands):
            self._commands = kept
            self._commands_cond.notify_all()

    def _next_command(self, *, timeout: float = 8.0) -> dict[str, Any] | None:
        deadline = time.monotonic() + timeout
        with self._commands_cond:
            while not self._commands:
                if not self._transport_available():
                    return None
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._commands_cond.wait(remaining)
            command = self._commands.popleft()
            self._commands_cond.notify_all()
            return command

    @staticmethod
    def _validate_video_id(video_id: str) -> None:
        if not isinstance(video_id, str) or not _VIDEO_ID_RE.fullmatch(video_id):
            raise ValueError("video_id must be an 11-character YouTube video ID")

    def _queue_manual_open(self, video_id: str) -> str:
        """Queue a UI test command. It is not an agent/store validation path."""
        self._validate_video_id(video_id)
        command_id = uuid.uuid4().hex
        self._enqueue_command(
            {
                "command_id": command_id,
                "operation": "open",
                "video_id": video_id,
            },
            timeout=1.0,
        )
        return command_id

    def rank_candidates(self, candidates, recent, *, explore=True, recent_creators=()):
        if self.preferences is not None:
            try:
                return self.preferences.rank(candidates, recent, explore=explore, recent_creators=recent_creators)
            except (OSError, sqlite3.Error):
                logger.warning("Could not read local feed preferences.")
        return candidates

    def rank_upcoming(self, candidates, recent_creators):
        return self.rank_candidates(
            candidates, set(self.recent_video_ids()), explore=False, recent_creators=recent_creators
        )

    def _learn_preference(self, method: str, *args) -> None:
        if self.preferences is not None:
            try:
                if method == "playback":
                    self.preferences.playback(*args)
                else:
                    self.preferences.learn(*args)
            except (OSError, sqlite3.Error):
                logger.warning("Could not update local feed preferences.")

    def _record_event(self, payload: dict[str, Any]) -> None:
        with self._lock:
            self._status.update(
                {
                    "connected": True,
                    "updated_at": time.time(),
                }
            )
            for key in ("player_state", "video_id", "current_time", "title", "message"):
                if key in payload:
                    self._status[key] = payload[key]
            command_id = payload.get("command_id")
            pending = self._pending.get(command_id) if isinstance(command_id, str) else None
            if pending is None:
                return
            if pending["video_id"] is not None and payload.get("video_id") != pending["video_id"]:
                return

            video_id = pending["video_id"]
            event_type = payload.get("type")
            player_state = payload.get("player_state")
            if self.browser_session is not None and not self._session_cancelled and video_id is not None:
                if (
                    (event_type == "player_state" and player_state in ("playing", "skipped"))
                    or (event_type == "command_result" and payload.get("success") and player_state == "playing")
                ):
                    self._recent_videos[video_id] = None
                    self._recent_videos.move_to_end(video_id)
                    if len(self._recent_videos) > _RECENT_VIDEO_LIMIT:
                        self._recent_videos.popitem(last=False)

            if (video_id and not self._session_cancelled and not pending["finished"].is_set()
                    and event_type == "watch_summary"):
                self._learn_preference("playback", video_id, "left", payload.get("watch_seconds"))

            if event_type == "command_result" and not pending["event"].is_set():
                pending["result"] = dict(payload)
                pending["event"].set()
            elif (
                self.auto_advance
                and payload.get("type") == "player_state"
                and (
                    payload.get("player_state") in ("ended", "error")
                    or (self.browser_session is not None and payload.get("player_state") == "skipped")
                )
                and not pending["finished"].is_set()
            ):
                if video_id and not self._session_cancelled and player_state in ("ended", "skipped"):
                    seconds = payload.get("watch_seconds", payload.get("current_time"))
                    self._learn_preference("playback", video_id, player_state, seconds)
                pending["completion"] = dict(payload)
                pending["finished"].set()

    def _make_handler(self):
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "DoomscrollerLocalPlayer/1.0"

            def log_message(self, fmt: str, *args: Any) -> None:
                if not self.path.startswith("/api/youtube/callback"):
                    logger.debug("Player HTTP: " + fmt, *args)

            def _send_json(self, status: int, body: dict[str, Any]) -> None:
                data = json.dumps(body, separators=(",", ":")).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    logger.debug("Player disconnected before receiving %s", self.path)

            def _read_json(self) -> dict[str, Any]:
                raw_length = self.headers.get("Content-Length", "0")
                try:
                    length = int(raw_length)
                except ValueError as exc:
                    raise ValueError("Invalid Content-Length") from exc
                if length < 0 or length > _MAX_BODY_BYTES:
                    raise ValueError("Request body too large")
                raw = self.rfile.read(length)
                parsed = json.loads(raw.decode("utf-8") or "{}")
                if not isinstance(parsed, dict):
                    raise ValueError("JSON body must be an object")
                return parsed

            def _browser_origin_allowed(self, *, post: bool) -> bool:
                host = f"{bridge.host}:{bridge.port}"
                if self.headers.get("Host") != host:
                    return False
                if post:
                    return self.headers.get("Origin") == f"http://{host}"
                return self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin")

            def _session_status(self, status: int) -> None:
                account = bridge.youtube_account
                self._send_json(status, {
                    **bridge.browser_session.status(),
                    "account_configured": account is not None,
                    "account_connected": account.connected() if account else False,
                    "personalized_feed": bridge.preferences is not None,
                })

            def _oauth_callback(self, query: str) -> None:
                account = bridge.youtube_account
                if account is None or self.headers.get("Host") != f"{bridge.host}:{bridge.port}":
                    self.send_error(404)
                    return
                try:
                    fields = parse_qs(query, max_num_fields=12)
                    account.finish(fields.get("state", [""])[0], fields.get("code", [""])[0])
                    status, message = 200, "YouTube connected. Close this tab and return to Doomscroller."
                except (AccountError, ValueError) as error:
                    status, message = 400, str(error)
                data = message.encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(data)

            def _account_action(self, payload: dict) -> bool:
                if not self.path.startswith("/api/youtube/"):
                    return False
                if self.path == "/api/youtube/connect":
                    with bridge._lock:
                        account = bridge.youtube_account
                        if account is None:
                            config = payload.get("client")
                            if not isinstance(config, dict):
                                raise ValueError("Choose a Google Desktop OAuth client JSON file.")
                            try:
                                account = YouTubeAccount(config, vault=bridge.youtube_vault)
                            except AccountError as error:
                                raise ValueError(str(error)) from error
                            bridge.youtube_account = account
                    self._send_json(200, {"url": account.begin(bridge.url + "api/youtube/callback")})
                    return True
                account = bridge.youtube_account
                if account is None:
                    self._send_json(404, {"error": "Configure a Google Desktop OAuth client first."})
                    return True
                if self.path == "/api/youtube/disconnect":
                    account.disconnect()
                    if bridge.preferences is not None:
                        bridge.preferences.set_like_seeds([])
                    self._send_json(200, {"disconnected": True})
                elif self.path == "/api/youtube/seed-likes":
                    if bridge.preferences is None:
                        raise ValueError("Local feed personalization is off.")
                    count = bridge.preferences.set_like_seeds(account.liked_videos())
                    self._send_json(200, {"count": count})
                elif self.path == "/api/youtube/playlists":
                    self._send_json(200, {"playlists": account.playlists()})
                elif self.path == "/api/youtube/create-playlist":
                    title, privacy = payload.get("title"), payload.get("privacy")
                    if (not isinstance(title, str) or not 1 <= len(title.strip()) <= 150
                            or any(character in title for character in "<>")):
                        raise ValueError("Enter a playlist name from 1 to 150 characters (without < or >).")
                    if privacy not in ("private", "unlisted", "public"):
                        raise ValueError("Choose Private, Unlisted, or Public.")
                    self._send_json(200, {"playlist": account.create_playlist(title.strip(), privacy)})
                elif self.path in ("/api/youtube/rating", "/api/youtube/like", "/api/youtube/save",
                                   "/api/youtube/membership", "/api/youtube/remove"):
                    video_id = payload.get("video_id")
                    bridge._validate_video_id(video_id)
                    if video_id != bridge.status().get("video_id"):
                        raise ValueError("The selected clip changed. Try again on the current clip.")
                    if self.path.endswith("/rating"):
                        self._send_json(200, {"liked": account.rating(video_id) == "like"})
                        return True
                    if self.path.endswith("/like"):
                        liked = payload.get("liked", True)
                        if not isinstance(liked, bool):
                            raise ValueError("Invalid Like state.")
                        account.set_rating(video_id, "like" if liked else "none")
                        bridge._learn_preference("action", video_id, "like", 2.0 if liked else 0.0)
                        if not liked and bridge.preferences is not None:
                            bridge.preferences.forget_like_seed(video_id)
                        self._send_json(200, {"liked": liked})
                        return True
                    playlist_id = payload.get("playlist_id")
                    if not isinstance(playlist_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", playlist_id):
                        raise ValueError("Choose a YouTube playlist.")
                    if self.path.endswith("/membership"):
                        self._send_json(200, {"saved": account.is_saved(video_id, playlist_id)})
                        return True
                    save = self.path.endswith("/save")
                    if save:
                        account.save(video_id, playlist_id)
                    else:
                        account.remove(video_id, playlist_id)
                    bridge._learn_preference("action", video_id, f"save:{playlist_id}", 2.5 if save else 0.0)
                    self._send_json(200, {"saved": save})
                else:
                    self._send_json(404, {"error": "Not found"})
                return True

            def _import_watch_history(self, payload: dict) -> None:
                if bridge.preferences is None or bridge.preference_video_lookup is None:
                    raise ValueError("Local feed personalization is off.")
                ids = payload.get("video_ids")
                if not isinstance(ids, list) or not 1 <= len(ids) <= 50:
                    raise ValueError("Choose a watch history export with YouTube video links.")
                for video_id in ids:
                    bridge._validate_video_id(video_id)
                try:
                    data = call_with_youtube_error_translation(
                        lambda: bridge.preference_video_lookup(list(dict.fromkeys(ids)))
                    )
                except PlatformAdapterError as error:
                    raise AccountError("Could not look up YouTube history videos. Try again.") from error
                candidates = []
                for item in data.get("items", []):
                    try:
                        candidates.append(build_candidate(item))
                    except (ValueError, KeyError, TypeError):
                        continue
                self._send_json(200, {"count": bridge.preferences.set_history_seeds(candidates)})

            def do_GET(self) -> None:  # noqa: N802 - stdlib handler API
                if bridge.browser_session is not None:
                    if self.path.startswith("/api/youtube/callback?"):
                        self._oauth_callback(self.path.partition("?")[2])
                        return
                    if not self._browser_origin_allowed(post=False):
                        self._send_json(403, {"error": "Open the displayed loopback URL."})
                        return
                    if self.path == "/api/session":
                        self._session_status(200)
                        return
                if self.path == "/" or self.path.startswith("/?"):
                    try:
                        data = bridge.player_html_path.read_bytes()
                    except OSError:
                        self._send_json(500, {"error": "Player UI could not be read"})
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if self.path == "/api/status":
                    self._send_json(200, bridge.status())
                    return
                if self.path == "/api/next-command":
                    command = bridge._next_command(timeout=8.0)
                    self._send_json(200, {"command": command})
                    return
                self._send_json(404, {"error": "Not found"})

            def do_POST(self) -> None:  # noqa: N802 - stdlib handler API
                try:
                    session = bridge.browser_session
                    if session is not None and not self._browser_origin_allowed(post=True):
                        self._send_json(403, {"error": "Open the displayed loopback URL."})
                        return
                    payload = self._read_json()
                    if session is not None:
                        if self._account_action(payload):
                            return
                        if self.path == "/api/session/import-watch-history":
                            self._import_watch_history(payload)
                            return
                        if self.path == "/api/session/reset-preferences":
                            if bridge.preferences is not None:
                                try:
                                    bridge.preferences.clear()
                                except (OSError, sqlite3.Error):
                                    self._send_json(503, {"error": "Could not reset local preferences."})
                                    return
                            self._session_status(200)
                            return
                        if self.path == "/api/session/start":
                            session.start(payload.get("topic"))
                            self._session_status(202)
                            return
                        if self.path == "/api/session/stop":
                            session.stop()
                            self._session_status(202)
                            return
                        if self.path == "/api/manual-open":
                            self._send_json(404, {"error": "Start a session to select a video."})
                            return
                    if self.path == "/api/events":
                        bridge._record_event(payload)
                        self._send_json(202, {"accepted": True})
                        return
                    if self.path == "/api/manual-open":
                        video_id = payload.get("video_id")
                        bridge._validate_video_id(video_id)
                        command_id = bridge._queue_manual_open(video_id)
                        self._send_json(202, {"queued": True, "command_id": command_id})
                        return
                    self._send_json(404, {"error": "Not found"})
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"error": str(exc)})
                except PlayerBridgeError as exc:
                    self._send_json(503, {"error": str(exc)})
                except AccountError as exc:
                    self._send_json(502, {"error": str(exc)})

        return Handler


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    bridge = LocalPlayerBridge()
    url = bridge.start()
    print(f"Doomscroller player: {url}")
    print("This server is local-only. Press Ctrl+C to stop it.")
    webbrowser.open(url)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopping local player...")
        bridge.stop()


if __name__ == "__main__":
    main()
