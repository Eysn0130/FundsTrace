"""Preview the matching FundsTrace-site.zip on loopback. Python 3.11+, no extraction.

Run from the folder containing the original ZIP. Stop with Ctrl+C.
The viewer only serves static pages, media and samples from this exact archive.
"""

import hashlib
import io
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote
from zipfile import ZipFile


NAME = "FundsTrace-site.zip"
SIZE = 54_113_381
SHA256 = "76fcccf1259d6e814ef809f99323b0f394d774b34f95366fbe712089630b15dd"
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".vtt": "text/vtt; charset=utf-8",
    ".mp4": "video/mp4",
    ".webp": "image/webp",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".md": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".canvas": "application/json",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


def read_package(path):
    if not path.is_file():
        raise SystemExit(f"Place {NAME} in this folder and try again.")
    with path.open("rb") as stream:
        data = stream.read(SIZE + 1)
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise SystemExit(f"Use the original {NAME} that came with this viewer.")
    with ZipFile(io.BytesIO(data)) as archive:
        return {
            name.removeprefix("FundsTrace"): archive.read(name)
            for name in archive.namelist()
            if name.startswith(("FundsTrace/site/", "FundsTrace/assets/", "FundsTrace/samples/"))
            and Path(name).suffix in TYPES
            and (not name.endswith(".md") or name == "FundsTrace/samples/chronology.md")
        }


def interval(header, size):
    """Return a half-open range for a single media request."""
    match = re.fullmatch(r"bytes=([0-9]{0,16})-([0-9]{0,16})", header)
    if not match:
        return None
    start, end = match.groups()
    if not start:
        return (max(0, size - int(end)), size) if end and int(end) else None
    first = int(start)
    stop = min(size, int(end) + 1) if end else size
    return (first, stop) if first < stop else None


class Preview(BaseHTTPRequestHandler):
    server_version = "FundsTrace"
    sys_version = ""

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if self.headers.get("Host") != self.server.authority:
            self.send_error(403)
            return
        key = unquote(self.path.partition("?")[0])
        if key == "/":
            self.send_response(302)
            self.send_header("Location", "/site/index.html")
            self.end_headers()
            return
        body = self.server.pages.get(key)
        if body is None:
            self.send_error(404)
            return

        size = len(body)
        start, stop = 0, size
        header = self.headers.get("Range")
        if header is not None:
            pair = interval(header, size)
            if pair is None:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            start, stop = pair
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{stop - 1}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", TYPES[Path(key).suffix])
        self.send_header("Content-Length", str(stop - start))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        if self.command == "GET":
            try:
                self.wfile.write(memoryview(body)[start:stop])
            except (ConnectionError, TimeoutError):
                pass  # The player can close a request when the viewer seeks.


def main():
    source = Path(NAME)
    if not source.is_file():
        source = Path(__file__).resolve().with_name(NAME)
    pages = read_package(source)
    with ThreadingHTTPServer(("127.0.0.1", 0), Preview) as server:
        host, port = server.server_address
        server.authority = f"{host}:{port}"
        server.pages = pages
        print(f"http://{server.authority}/site/index.html", flush=True)
        print("Press Ctrl+C to stop.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
