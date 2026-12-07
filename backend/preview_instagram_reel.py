"""Serve a local preview for one selected public Instagram Reel."""

import argparse
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from src.instagram_discovery import reel_shortcode
from src.instagram_oembed import ReelUnavailableError, fetch_reel_embed
from src.platform_adapter import AdapterInfrastructureError, AdapterRateLimitError


def preview_frame(markup: str) -> str:
    frame_document = (
        '<meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="'
        "default-src 'none'; script-src https://www.instagram.com; "
        "style-src 'unsafe-inline'; img-src https: data:; "
        'frame-src https://www.instagram.com; base-uri none; form-action none">'
        '<style>'
        'iframe { min-height: 720px; position: relative !important; }'
        'body:has(iframe) blockquote.instagram-media:not(:has(iframe)) { display: none !important; }'
        '</style>'
        + markup
        + '<script async src="https://www.instagram.com/embed.js"></script>'
    )
    return (
        '<iframe title="Instagram Reel" sandbox="allow-scripts" '
        f'referrerpolicy="no-referrer" srcdoc="{escape(frame_document, quote=True)}"></iframe>'
    )


class PreviewHandler(BaseHTTPRequestHandler):
    @property
    def host(self) -> str:
        return f"127.0.0.1:{self.server.server_port}"

    def do_GET(self) -> None:
        if self.path != "/" or self.headers.get("Host") != self.host:
            self.send_error(404)
            return
        self.show_page()

    def do_POST(self) -> None:
        if self.path != "/" or self.headers.get("Host") != self.host:
            self.send_error(404)
            return
        if self.headers.get("Origin") != f"http://{self.host}":
            self.send_error(403)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError
            fields = parse_qs(self.rfile.read(length).decode(), max_num_fields=1)
        except ValueError:
            self.send_error(400)
            return

        url = fields.get("url", [""])[0].strip()
        shortcode = reel_shortcode(url)
        if shortcode is None:
            self.show_page(url, "Enter a valid HTTPS Instagram Reel URL.", status=400)
            return
        canonical_url = f"https://www.instagram.com/reel/{shortcode}/"
        try:
            embed = fetch_reel_embed(canonical_url)
        except ReelUnavailableError as error:
            self.show_page(canonical_url, str(error), status=404)
        except AdapterRateLimitError as error:
            self.show_page(canonical_url, str(error), status=429)
        except AdapterInfrastructureError as error:
            self.show_page(canonical_url, str(error), status=502)
        else:
            self.show_page(embed.canonical_url, markup=embed.html)

    def show_page(
        self, url: str = "", message: str = "", markup: str = "", status: int = 200
    ) -> None:
        safe_url = escape(url, quote=True)
        link = ""
        if reel_shortcode(url):
            link = (
                f'<p><a href="{safe_url}" target="_blank" rel="noopener noreferrer">'
                "Open on Instagram</a></p>"
            )
        feedback = f'<p role="alert">{escape(message)}</p>' if message else ""
        frame = preview_frame(markup) if markup else ""
        page = f"""<!doctype html>
<html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Instagram Reel preview</title>
<style>
body {{ font: 1rem system-ui, sans-serif; max-width: 42rem; margin: 3rem auto; padding: 0 1rem; }}
form {{ display: flex; flex-wrap: wrap; gap: .6rem; }}
label {{ flex-basis: 100%; }}
input {{ flex: 1 1 18rem; }}
input, button {{ padding: .6rem; font: inherit; }}
iframe {{ width: 100%; height: 760px; border: 1px solid #ccc; }}
</style>
<main>
<h1>Instagram Reel preview</h1>
<form method="post" action="/">
<label for="url">Public Reel URL</label>
<input id="url" name="url" type="url" value="{safe_url}" required>
<button type="submit">Preview Reel</button>
</form>
{link}{feedback}{frame}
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
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), PreviewHandler) as server:
        print(f"Open http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
