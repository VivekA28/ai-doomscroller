# Doomscroller

Doomscroller runs a local, topic-based YouTube session. It searches for short-form
candidates, embeds eligible videos, and advances when each clip ends. Enable
playback in your browser if it blocks the first automatic play attempt.

## Run locally

Install the backend dependencies in your Python virtual environment.

```sh
python -m pip install -r backend/requirements.txt
```

Add a YouTube Data API key to `backend/.env` as `YOUTUBE_API_KEY`. The local
planner runs without LLM credentials.

```sh
python backend/run_live_agent.py --browser-session --planner local
```

Open the printed loopback URL in one browser tab, enter a topic, and select
**Start session**. To switch while a clip is playing, type a new topic and
press **Enter** or click **Change topic**. The feed scrolls to the next
matching clip at the end of playback or when you press **Skip**. With the
local planner, it prepares the next thumbnail while the current clip plays.
Use **Pause**, **Play**, or **Stop** as needed. The browser shows the queue count, completed actions,
and unavailable items. Stop the runner with Ctrl+C.

While the runner stays open, a new session prefers clips you have not played
or skipped recently. It asks YouTube for up to 50 results per search and
rotates between relevance, newest, and most viewed. All fresh clips that pass
the Shorts and topic filters are shuffled. Previously played clips can return
when the fresh candidates run out. Restarting the runner clears this history.

Browser sessions continue across YouTube result pages until you press
**Stop**, no more eligible videos are available, or the provider cannot
continue. An optional positive `--max-steps` caps agent actions, including
searches. The terminal workflow still defaults to 8 actions.

The browser session screens candidates before playback. YouTube metadata is
used to check both short-form eligibility and topical evidence in the title,
description, tags, or a supported category. Clips without enough evidence
are skipped. Sparse metadata can cause relevant clips to be missed. The
vertical viewer may also display short landscape videos.

## Optional YouTube account

Create a **Desktop app** OAuth client in the Google Cloud project that has
the YouTube Data API enabled. If your consent screen is in testing, add your
Google account as a test user. Keep the downloaded OAuth JSON outside the
repository and set `YOUTUBE_OAUTH_CLIENT_FILE` in `backend/.env` to its path.
Restart the runner and choose **Connect YouTube** in browser mode. Google
handles sign-in and consent. The access token is held in memory, so you may
need to reconnect when it expires or when the runner restarts.

**Like** rates the current video. **Save to playlist** lets you choose from
the first 50 playlists on the connected account. The app sends either write
only when you click its corresponding control.

## Tests

From `backend/` with the virtual environment active:

```sh
python -m unittest discover -s . -p 'test_*.py' -v
```
