"""Serve a single local Instagram Public Reel Explorer session."""

import argparse
import os
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs

from dotenv import load_dotenv

from preview_instagram_reel import preview_frame
from src.instagram_adapter import InstagramAdapter
from src.instagram_discovery import InstagramDiscovery
from src.models import CandidateSignals, VideoCandidate
from src.session_state import SessionState
from src.platform_adapter import PlatformAdapterError, PlaybackOutcome, PlaybackStatus


def fixture_discovery(query: str) -> list[VideoCandidate]:
    """Return the fixed spaceflight demo queue."""
    return [
        VideoCandidate(
            shortcode, title, "", None, CandidateSignals(),
            {
                "canonical_url": f"https://www.instagram.com/reel/{shortcode}/",
                "discovery_query": query,
                "source": "fixture",
            },
        )
        for shortcode, title in (
            ("C9Mk1snMKCg", "Norah Patten’s childhood space art"),
            ("C9Mk1snMKCz", "Unavailable Reel test entry"),
            ("DChQfcys67c", "Spaceflight team training"),
        )
    ]


class ExplorerServer(ThreadingHTTPServer):
    def __init__(self, port: int, adapter: InstagramAdapter, using_fixtures: bool):
        self.adapter = adapter
        self.using_fixtures = using_fixtures
        self.session_lock = Lock()
        super().__init__(("127.0.0.1", port), ExplorerHandler)


class ExplorerHandler(BaseHTTPRequestHandler):
    server: ExplorerServer

    def do_GET(self) -> None:
        if not self.valid_route():
            return
        with self.server.session_lock:
            self.show_page()

    def do_POST(self) -> None:
        if not self.valid_route():
            return
        if self.headers.get("Origin") != f"http://{self.headers['Host']}":
            self.send_error(403)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError
            fields = parse_qs(self.rfile.read(length).decode(), max_num_fields=2)
        except ValueError:
            self.send_error(400)
            return

        action = fields.get("action", [""])[0]
        adapter = self.server.adapter
        with self.server.session_lock:
            if action in ("search", "demo"):
                if self.server.using_fixtures != (action == "demo"):
                    self.show_page("Choose an available discovery mode.", status=400)
                    return
                topic = "Spaceflight" if action == "demo" else fields.get("topic", [""])[0].strip()
                if not topic:
                    self.show_page("Enter a topic.", status=400)
                    return
                if action == "demo":
                    adapter.session = SessionState(goal="Explore the spaceflight demo")
                try:
                    results = adapter.search(topic)
                except PlatformAdapterError as error:
                    self.show_page(f"Discovery failed. {error}", status=502)
                    return
                first_item = next(
                    (item for item in results if not adapter.session.is_item_excluded(item.video_id)),
                    None,
                )
                if first_item is None:
                    self.show_page("No new Reels found. Try a different topic.")
                    return
                self.show_outcome(adapter.open_with_outcome(first_item.video_id))
                return

            try:
                if action == "scroll":
                    outcome = adapter.scroll_with_outcome()
                else:
                    self.send_error(400)
                    return
            except PlatformAdapterError as error:
                self.show_page(str(error), status=400)
                return

            self.show_outcome(outcome)

    def show_outcome(self, outcome: PlaybackOutcome) -> None:
        if outcome.status == PlaybackStatus.PLATFORM_FAILURE:
            self.show_page(f"Embed provider failed. {outcome.message}", status=502, retry=True)
        else:
            self.show_page(outcome.message)

    def valid_route(self) -> bool:
        if self.path == "/" and self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}":
            return True
        self.send_error(404)
        return False

    def show_page(self, message: str = "", status: int = 200, *, retry: bool = False) -> None:
        adapter = self.server.adapter
        topic = escape(adapter.session.current_topic or "")
        if self.server.using_fixtures:
            controls = """<p>Live search needs <code>BRAVE_SEARCH_API_KEY</code> in
<code>backend/.env</code>. Restart the explorer after adding it.</p>
<form method="post"><button name="action" value="demo">Try the spaceflight demo</button></form>"""
        else:
            controls = f"""<form method="post">
<label for="topic">What do you want to explore?</label>
<div class="search"><input id="topic" name="topic" value="{topic}" required
placeholder="JDM cars, music, spaceflight…">
<button name="action" value="search">Start session</button></div>
</form>"""

        feedback = ""
        if message:
            role = "alert" if status >= 400 else "status"
            feedback = f'<p class="feedback" role="{role}">{escape(message)}</p>'

        next_button = ""
        if adapter.can_advance:
            label = "Retry" if retry else "Next Reel"
            next_button = f'<form method="post"><button name="action" value="scroll">{label}</button></form>'

        current = ""
        if adapter.current_item and adapter.current_embed:
            title = escape(adapter.current_item.title or adapter.current_item.video_id)
            url = escape(adapter.current_embed.canonical_url)
            current = f"""<article class="player">
<h2>{title}</h2>
{preview_frame(adapter.current_embed.html)}
<a href="{url}" target="_blank" rel="noopener noreferrer">Open on Instagram ↗</a>
</article>"""

        session = ""
        if topic:
            unavailable = ", ".join(sorted(adapter.session.unavailable_item_ids))
            skipped = f'<p>Unavailable: {escape(unavailable)}</p>' if unavailable else ""
            session = f"""<section class="session">
<h2>{topic}</h2>
<p>{len(adapter.queue)} candidates in this search</p>
{feedback}{next_button}{skipped}
</section>"""
            feedback = ""

        page = f"""<!doctype html>
<html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Doomscroller · Instagram</title>
<style>
:root {{ color-scheme: dark; font: 1rem system-ui, sans-serif; background: #151516; color: #f6f3ee; }}
body {{ margin: 0; }}
main {{ width: min(68rem, calc(100% - 2rem)); margin: 3rem auto; }}
header {{ display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: .5rem; }}
h1 {{ font-size: clamp(2rem, 6vw, 3.75rem); line-height: 1; margin: 0 0 .5rem; letter-spacing: -.05em; }}
h2 {{ margin: 0 0 .75rem; overflow-wrap: anywhere; }}
p {{ color: #c6c0ba; line-height: 1.45; }}
.controls, .session, .player {{
  background: #212123; border: 1px solid #454147; border-radius: 1rem; padding: 1.25rem;
}}
.controls {{ margin: 1.5rem 0 1rem; }}
.controls p {{ margin-top: 0; }}
label {{ display: block; margin-bottom: .6rem; font-weight: 600; }}
.search {{ display: flex; flex-wrap: wrap; gap: .65rem; }}
input, button {{ min-height: 2.8rem; box-sizing: border-box; border-radius: .6rem; padding: .5rem .9rem; font: inherit; }}
input {{ flex: 1 1 14rem; min-width: 0; background: #171719; color: inherit; border: 1px solid #756d79; }}
button {{ background: #efb393; color: #211513; border: 0; font-weight: 700; cursor: pointer; }}
:focus-visible {{ outline: 3px solid #efb393; outline-offset: 3px; }}
.layout {{ display: grid; grid-template-columns: minmax(0, 1fr); gap: 1rem; align-items: start; }}
.layout:has(.player):has(.session) {{ grid-template-columns: minmax(0, 2fr) minmax(0, 1fr); }}
.player iframe {{ display: block; width: 100%; height: 760px; border: 0; border-radius: .5rem; background: #171719; }}
.player a {{ display: inline-block; color: #efb393; margin-top: .75rem; }}
.feedback {{ overflow-wrap: anywhere; }}
.feedback[role="alert"] {{ color: #ffb6ac; }}
@media (max-width: 44rem) {{
  main {{ margin: 1.25rem auto; }}
  .layout:has(.player):has(.session) {{ grid-template-columns: minmax(0, 1fr); }}
  .session {{ grid-row: 1; }}
}}
</style>
<main>
<header><h1>Doomscroller</h1><span>Instagram Reel Explorer</span></header>
<section class="controls">{controls}</section>
{feedback}
<div class="layout">{current}{session}</div>
</main></html>""".encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(page)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8767)
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().with_name(".env"))
    using_fixtures = not os.environ.get("BRAVE_SEARCH_API_KEY", "").strip()
    discover = fixture_discovery if using_fixtures else InstagramDiscovery().search
    with ExplorerServer(args.port, InstagramAdapter(discover), using_fixtures) as server:
        print(f"Open http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
