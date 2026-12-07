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
from src.platform_adapter import PlatformAdapterError, PlaybackStatus


def fixture_discovery(query: str) -> list[VideoCandidate]:
    """Return a fixed demo queue for any topic when Brave is unconfigured."""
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
            if action == "search":
                topic = fields.get("topic", [""])[0].strip()
                if not topic:
                    self.show_page("Enter a topic.", status=400)
                    return
                try:
                    results = adapter.search(topic)
                except PlatformAdapterError as error:
                    self.show_page(f"Discovery failed. {error}", status=502)
                else:
                    self.show_page(f"{len(results)} Reel candidates found.")
                return

            try:
                if action == "open":
                    outcome = adapter.open_with_outcome(fields.get("item", [""])[0])
                elif action == "scroll":
                    outcome = adapter.scroll_with_outcome()
                else:
                    self.send_error(400)
                    return
            except PlatformAdapterError as error:
                self.show_page(str(error), status=400)
                return

            if outcome.status == PlaybackStatus.PLATFORM_FAILURE:
                self.show_page(f"Embed provider failed. {outcome.message}", status=502)
            else:
                self.show_page(outcome.message)

    def valid_route(self) -> bool:
        if self.path == "/" and self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}":
            return True
        self.send_error(404)
        return False

    def show_page(self, message: str = "", status: int = 200) -> None:
        adapter = self.server.adapter
        topic = escape(adapter.session.current_topic or "")
        mode = (
            "Fixture discovery · Brave key missing. The same demo queue is used for every topic."
            if self.server.using_fixtures else "Brave Web Search"
        )
        feedback = f'<p role="{ "alert" if status >= 400 else "status" }">{escape(message)}</p>' if message else ""
        unavailable = ", ".join(sorted(adapter.session.unavailable_item_ids))
        skipped = f'<p>Unavailable this session: {escape(unavailable)}</p>' if unavailable else ""
        options = "".join(
            f'<option value="{escape(item.video_id)}">{escape(item.title or item.video_id)}</option>'
            for item in adapter.queue
            if not adapter.session.is_item_excluded(item.video_id)
        )
        selection = ""
        if options:
            selection = f"""<form method="post">
<label for="item">Search results</label>
<select id="item" name="item">{options}</select>
<button name="action" value="open">Open</button>
</form>"""
        next_button = (
            '<form method="post"><button name="action" value="scroll">Next</button></form>'
            if adapter.can_advance else ""
        )
        current = ""
        if adapter.current_item and adapter.current_embed:
            title = escape(adapter.current_item.title or adapter.current_item.video_id)
            url = escape(adapter.current_embed.canonical_url)
            current = f"""<section>
<h2>{title}</h2>
<p><a href="{url}" target="_blank" rel="noopener noreferrer">Open on Instagram</a></p>
{preview_frame(adapter.current_embed.html)}
</section>"""
        page = f"""<!doctype html>
<html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Instagram Public Reel Explorer</title>
<style>
body {{ font: 1rem system-ui, sans-serif; max-width: 42rem; margin: 3rem auto; padding: 0 1rem; }}
form {{ display: flex; flex-wrap: wrap; gap: .6rem; margin: 1rem 0; }}
label {{ flex-basis: 100%; }}
input, select {{ flex: 1 1 15rem; min-width: 0; }}
input, select, button {{ padding: .6rem; font: inherit; }}
iframe {{ width: 100%; height: 760px; border: 1px solid #ccc; }}
</style>
<main>
<h1>Instagram Public Reel Explorer</h1>
<p>{mode}</p>
<form method="post">
<label for="topic">Topic</label>
<input id="topic" name="topic" value="{topic}" required>
<button name="action" value="search">Search</button>
</form>
{f"<p>Current topic: {topic}</p>" if topic else ""}
{feedback}{selection}{next_button}{skipped}{current}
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
