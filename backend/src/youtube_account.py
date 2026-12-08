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

from src.candidate_builder import build_candidate
from src.models import VideoCandidate

_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN_URL = "https://oauth2.googleapis.com/token"
_API_URL = "https://www.googleapis.com/youtube/v3"


class AccountError(Exception):
    pass


class YouTubeAccount:
    def __init__(self, config: str | dict, *, vault=None, remembered: dict | None = None):
        try:
            if isinstance(config, str):
                config = json.loads(Path(config).expanduser().read_text())
            installed = config["installed"]
            self.client_id = installed["client_id"]
            self.client_secret = installed["client_secret"]
            if not all(isinstance(value, str) and value for value in (self.client_id, self.client_secret)):
                raise ValueError
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise AccountError("Choose a valid Google Desktop OAuth client JSON file.") from error
        self._lock = Lock()
        self._pending = None
        self._access_token = None
        self._expires = 0.0
        self._vault = vault
        self._refresh_token = None
        self._retry_at = 0.0
        if remembered and remembered.get("client_id") == self.client_id:
            token = remembered.get("refresh_token")
            if isinstance(token, str) and token:
                self._refresh_token = token

    def connected(self) -> bool:
        with self._lock:
            return self._ensure_access()

    def begin(self, redirect_uri: str) -> str:
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
        with self._lock:
            self._pending = (state, verifier, redirect_uri, time.monotonic() + 600)
        params = {
            "client_id": self.client_id, "redirect_uri": redirect_uri, "response_type": "code",
            "scope": _SCOPE, "state": state, "code_challenge": challenge.decode(),
            "code_challenge_method": "S256", "prompt": "select_account",
        }
        if self._vault is not None:
            params.update(access_type="offline", prompt="consent select_account")
        return _AUTH_URL + "?" + urlencode(params)

    def finish(self, state: str, code: str) -> None:
        with self._lock:
            pending = self._pending
            if pending is None or not secrets.compare_digest(state.encode(), pending[0].encode()) or time.monotonic() >= pending[3]:
                raise AccountError("This connection link is invalid or expired. Try Connect YouTube again.")
            self._pending = None
            if not code:
                raise AccountError("YouTube access wasn’t granted.")
            try:
                self._exchange({
                    "code": code, "code_verifier": pending[1], "redirect_uri": pending[2],
                    "grant_type": "authorization_code",
                }, new_login=True)
            except (requests.RequestException, ValueError, KeyError, TypeError) as error:
                raise AccountError("Google could not finish the connection. Try signing in again.") from error

    def _exchange(self, data: dict, *, new_login: bool = False) -> bool:
        response = requests.post(_TOKEN_URL, data={
            "client_id": self.client_id, "client_secret": self.client_secret, **data,
        }, timeout=8, allow_redirects=False)
        if not new_login and response.status_code == 400 and response.json().get("error") == "invalid_grant":
            self._refresh_token = None
            if self._vault is not None:
                try:
                    self._vault.clear()
                except Exception:
                    pass
            return False
        response.raise_for_status()
        payload = response.json()
        token, expires_in = payload["access_token"], int(payload["expires_in"])
        if not isinstance(token, str) or not token or expires_in <= 0:
            raise ValueError
        self._access_token = token
        self._expires = time.monotonic() + expires_in
        self._retry_at = 0.0
        new_refresh = payload.get("refresh_token")
        if self._vault is not None and isinstance(new_refresh, str) and new_refresh:
            self._refresh_token = new_refresh
            try:
                self._vault.save({
                    "client_id": self.client_id, "client_secret": self.client_secret,
                    "refresh_token": new_refresh,
                })
            except Exception:
                self._vault = None
        elif new_login:
            # A fresh consent may be for a different Google account.
            self._refresh_token = None
            if self._vault is not None:
                try:
                    self._vault.clear()
                except Exception:
                    self._vault = None
        return True

    def _ensure_access(self) -> bool:
        now = time.monotonic()
        if self._access_token is not None and now < self._expires:
            return True
        if not self._refresh_token or now < self._retry_at:
            return False
        try:
            return self._exchange({"grant_type": "refresh_token", "refresh_token": self._refresh_token})
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
            self._retry_at = time.monotonic() + 30
            return False

    def disconnect(self) -> None:
        with self._lock:
            if self._vault is not None:
                try:
                    self._vault.clear()
                except Exception as error:
                    raise AccountError("Could not remove saved sign-in from your system keyring.") from error
            self._pending = None
            self._access_token = None
            self._refresh_token = None
            self._expires = 0.0

    def _request(self, method: str, path: str, *, params: dict, body: dict | None = None):
        # All callers hold the account lock while making a request.
        if not self._ensure_access():
            raise AccountError("Connect YouTube before using account actions.")
        try:
            response = requests.request(method, _API_URL + path, params=params, json=body,
                headers={"Authorization": f"Bearer {self._access_token}"}, timeout=10,
                allow_redirects=False)
            if response.status_code == 401:
                self._access_token = None
                raise AccountError("YouTube rejected the access token. Try again or reconnect YouTube.")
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

    def liked_videos(self) -> list[VideoCandidate]:
        with self._lock:
            payload = self._request("GET", "/videos", params={
                "part": "snippet,contentDetails", "myRating": "like", "maxResults": 50,
            })
        if payload is None or not isinstance(payload.get("items"), list):
            raise AccountError("YouTube returned no usable liked-video data.")
        candidates = []
        for item in payload["items"]:
            try:
                candidates.append(build_candidate(item))
            except (KeyError, TypeError, ValueError):
                continue
        return candidates

    def rating(self, video_id: str) -> str:
        with self._lock:
            payload = self._request("GET", "/videos/getRating", params={"id": video_id})
        try:
            rating = next(item["rating"] for item in payload["items"] if item["videoId"] == video_id)
        except (KeyError, TypeError, StopIteration) as error:
            raise AccountError("YouTube did not return a rating for this Short.") from error
        if rating not in ("like", "dislike", "none"):
            raise AccountError("YouTube did not return a rating for this Short.")
        return rating

    def set_rating(self, video_id: str, rating: str) -> None:
        with self._lock:
            self._request("POST", "/videos/rate", params={"id": video_id, "rating": rating})

    def _list_items(self, path: str, params: dict):
        # All callers hold the account lock.
        while True:
            payload = self._request("GET", path, params={**params, "maxResults": 50})
            if payload is None or not isinstance(payload.get("items"), list):
                raise AccountError("YouTube returned invalid playlist data.")
            yield from payload["items"]
            page_token = payload.get("nextPageToken")
            if not page_token:
                return
            params = {**params, "pageToken": page_token}

    def playlists(self) -> list[dict]:
        with self._lock:
            try:
                return [{"id": item["id"], "title": item["snippet"]["title"]}
                        for item in self._list_items("/playlists", {"mine": "true", "part": "snippet"})]
            except (KeyError, TypeError) as error:
                raise AccountError("YouTube returned invalid playlist data.") from error

    def create_playlist(self, title: str, privacy: str) -> dict:
        with self._lock:
            payload = self._request("POST", "/playlists", params={"part": "snippet,status"}, body={
                "snippet": {"title": title},
                "status": {"privacyStatus": privacy},
            })
        if payload is None or not isinstance(payload.get("id"), str) or not payload["id"]:
            raise AccountError("YouTube did not return the new playlist ID.")
        return {"id": payload["id"], "title": title}

    def _playlist_items(self, video_id: str, playlist_id: str):
        return self._list_items("/playlistItems", {"part": "id", "playlistId": playlist_id, "videoId": video_id})

    def is_saved(self, video_id: str, playlist_id: str) -> bool:
        with self._lock:
            return next(self._playlist_items(video_id, playlist_id), None) is not None

    def save(self, video_id: str, playlist_id: str) -> None:
        with self._lock:
            if next(self._playlist_items(video_id, playlist_id), None) is not None:
                return
            self._request("POST", "/playlistItems", params={"part": "snippet"}, body={
                "snippet": {"playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": video_id}},
            })

    def remove(self, video_id: str, playlist_id: str) -> None:
        with self._lock:
            try:
                item_ids = [item["id"] for item in self._playlist_items(video_id, playlist_id)]
            except (KeyError, TypeError) as error:
                raise AccountError("YouTube returned invalid playlist item data.") from error
            if not all(isinstance(item_id, str) and item_id for item_id in item_ids):
                raise AccountError("YouTube returned invalid playlist item data.")
            for item_id in item_ids:
                self._request("DELETE", "/playlistItems", params={"id": item_id})
