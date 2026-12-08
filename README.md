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

In the Google Cloud project with **YouTube Data API v3** enabled, open
[Google Auth Platform clients](https://console.cloud.google.com/auth/clients).
Create a **Desktop app** OAuth client and download its JSON. If your app is in
Testing, add your Google account under **Audience → Test users**.

Choose **Sign in to YouTube**, select the downloaded client JSON if needed,
and continue to Google. With a supported system keyring, sign in once after
installing the updated requirements. Doomscroller remembers the OAuth client
and refresh token in the keyring and restores the connection after restart.
**Disconnect YouTube** removes the saved credentials. If no supported keyring
is available, sign-in lasts for the current run. To reuse just the app client,
point `YOUTUBE_OAUTH_CLIENT_FILE` in `backend/.env` to a JSON file outside the repo.

**Like** shows your current YouTube rating. Select it again to remove the like.
**Save** lets you add or remove a Short from one of your YouTube playlists.
Use **New playlist** to choose a name and visibility, then create the playlist
and save the Short. New playlists default to Private.

## Personalized feed

Doomscroller measures how many seconds a Short actually plays in view and
compares that with the clip's length. It learns from quick skips, partial
watches, full watches, likes, and saves. A seek does not count as watch time.
The local planner reranks the upcoming queue after feedback while keeping the
already prepared clip. Discovery slots favor creators you have seen less.
Removing a like or save clears that signal.

Signed-in users can select **Use YouTube likes for this run** to seed the feed
with up to 50 previously liked videos from their connected account. For
YouTube viewing history, export YouTube activity as JSON using Google Takeout
and choose `watch-history.json` under **Import YouTube watch history**. The
browser reads the file and sends up to 50 video IDs to the local backend for
metadata lookup. Imports seed the feed for this run and are cleared on reset
or restart. Disconnecting YouTube also clears the imported likes.

Preferences belong to the local Doomscroller installation, including guest
playback. They are stored separately from YouTube credentials, expire after
30 days, and come from activity in Doomscroller. Use **Reset feed preferences**
in the browser to clear them, or set `DOOMSCROLLER_PERSONALIZE=0` in
`backend/.env` and restart to turn learning and ranking off.

## Tests

From `backend/` with the virtual environment active:

```sh
python -m unittest discover -s . -p 'test_*.py' -v
```

## Hosted friends beta

The Docker build serves an invite-only guest preview. Each browser gets its
own queue and temporary profile, including when several friends use the
same host. The preview uses guest playback and skips to personalize the feed.
Google sign-in, likes, playlists, and account imports are unavailable in
this mode. Closing a tab does not delete its session immediately. Guest
profiles expire after 10 minutes of inactivity or four hours total, and
a process restart clears all current sessions. Use one player tab per browser.

Deploy the root `Dockerfile` as **one instance** on a Docker web host with TLS,
such as [Render](https://render.com/docs/web-services). Use one Gunicorn
worker because the guest queues live in that process. Set these variables
in the host dashboard:

| Variable | Value |
| --- | --- |
| `DOOMSCROLLER_BETA_ORIGIN` | The exact HTTPS address friends will open, without a path |
| `DOOMSCROLLER_BETA_INVITE` | A random shared invite code generated with the command below |
| `YOUTUBE_API_KEY` | Your server-side YouTube Data API key |
| `DOOMSCROLLER_BETA_SEARCHES_PER_DAY` | Optional. Defaults to 60 search requests per process day across all guests |

```bash
python -c 'import secrets; print(secrets.token_urlsafe(24))'
```

The container uses the host's `PORT` environment variable and defaults to
`8080`. A status-only endpoint is available at `/healthz` on the configured
host. The preview admits eight active browsers at a time and limits each guest
session to ten search requests per Pacific day. A search for another page
counts as a request. The local counters reset on a process restart. Google's
project quota also applies.

Once deployed, send the HTTPS link and invite code to friends. Verify with two
browser profiles and two different topics. Switch or stop one feed and check
that the other continues independently.

To try the same server locally, first install `backend/beta-requirements.txt`
and set the three required environment variables in your shell. Use
`http://127.0.0.1:8080` as the origin for this loopback run:

```bash
cd backend
python -m gunicorn --bind 127.0.0.1:8080 --workers 1 --threads 32 --no-control-socket 'hosted_beta:create_app()'
```
