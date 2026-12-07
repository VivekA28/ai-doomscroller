"""Optional local YouTube account actions using the desktop OAuth flow."""

import base64
import hashlib
import json
import secrets
import time
from pathlib import Path
from threading import Lock
from urllib.parse import urlencode

import requests

_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN_URL = "https://oauth2.googleapis.com/token"
_API_URL = "https://www.googleapis.com/youtube/v3"


class AccountError(Exception):
    pass


class YouTubeAccount:
    def __init__(self, config_path: str):
        try:
            installed = json.loads(Path(config_path).expanduser().read_text())["installed"]
            self.client_id = installed["client_id"]
            self.client_secret = installed["client_secret"]
            if not all(isinstance(value, str) and value for value in (self.client_id, self.client_secret)):
                raise ValueError
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise AccountError("Set YOUTUBE_OAUTH_CLIENT_FILE to a Google Desktop OAuth JSON file.") from error
        self._lock = Lock()
        self._pending = None
        self._access_token = None
        self._expires = 0.0
        self._saved: set[tuple[str, str]] = set()

    def connected(self) -> bool:
        with self._lock:
            return self._access_token is not None and time.monotonic() < self._expires

    def begin(self, redirect_uri: str) -> str:
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
        with self._lock:
            self._pending = (state, verifier, redirect_uri, time.monotonic() + 600)
        return _AUTH_URL + "?" + urlencode({
            "client_id": self.client_id, "redirect_uri": redirect_uri, "response_type": "code",
            "scope": _SCOPE, "state": state, "code_challenge": challenge.decode(),
            "code_challenge_method": "S256", "prompt": "select_account",
        })

    def finish(self, state: str, code: str) -> None:
        with self._lock:
            pending = self._pending
            if pending is None or not secrets.compare_digest(state.encode(), pending[0].encode()) or time.monotonic() >= pending[3]:
                raise AccountError("This connection link is invalid or expired. Try Connect YouTube again.")
            self._pending = None
            if not code:
                raise AccountError("YouTube access wasn’t granted.")
            try:
                response = requests.post(_TOKEN_URL, data={
                    "client_id": self.client_id, "client_secret": self.client_secret,
                    "code": code, "code_verifier": pending[1], "redirect_uri": pending[2],
                    "grant_type": "authorization_code",
                }, timeout=10, allow_redirects=False)
                response.raise_for_status()
                payload = response.json()
                token, expires_in = payload["access_token"], int(payload["expires_in"])
                if not isinstance(token, str) or not token or expires_in <= 0:
                    raise ValueError
            except (requests.RequestException, ValueError, KeyError, TypeError) as error:
                raise AccountError("Google could not finish the connection. Try signing in again.") from error
            self._access_token = token
            self._expires = time.monotonic() + expires_in
            self._saved.clear()

    def disconnect(self) -> None:
        with self._lock:
            self._pending = None
            self._access_token = None
            self._expires = 0
            self._saved.clear()

    def _request(self, method: str, path: str, *, params: dict, body: dict | None = None):
        # All callers hold the account lock while making a request.
        if self._access_token is None or time.monotonic() >= self._expires:
            raise AccountError("Connect YouTube before using account actions.")
        try:
            response = requests.request(method, _API_URL + path, params=params, json=body,
                headers={"Authorization": f"Bearer {self._access_token}"}, timeout=10,
                allow_redirects=False)
            if response.status_code == 401:
                self._access_token = None
                raise AccountError("The YouTube connection expired. Connect YouTube again.")
            if not response.ok:
                raise AccountError(f"YouTube rejected this action (HTTP {response.status_code}).")
            if response.status_code == 204:
                return None
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError
            return payload
        except (requests.RequestException, ValueError) as error:
            raise AccountError("YouTube could not complete the request. Try again.") from error

    def like(self, video_id: str) -> None:
        with self._lock:
            self._request("POST", "/videos/rate", params={"id": video_id, "rating": "like"})

    def playlists(self) -> list[dict]:
        with self._lock:
            payload = self._request("GET", "/playlists", params={"mine": "true", "part": "snippet", "maxResults": 50})
        if payload is None:
            raise AccountError("YouTube returned no playlist data.")
        items = payload.get("items", [])
        try:
            return [{"id": item["id"], "title": item["snippet"]["title"]} for item in items]
        except (KeyError, TypeError) as error:
            raise AccountError("YouTube returned invalid playlist data.") from error

    def save(self, video_id: str, playlist_id: str) -> None:
        with self._lock:
            pair = (playlist_id, video_id)
            if pair in self._saved:
                return
            self._request("POST", "/playlistItems", params={"part": "snippet"}, body={
                "snippet": {"playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": video_id}},
            })
            self._saved.add(pair)
