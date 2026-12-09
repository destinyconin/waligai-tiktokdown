"""Localhost-only HTTP range-streaming server for WebView2 video/audio preview."""
from __future__ import annotations

import hashlib
import mimetypes
import os
import re
import secrets
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")

EXTRA_MIME = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".aac": "audio/aac",
}


class LocalMediaServer:
    """Serves allowlisted local media files over 127.0.0.1 with HTTP 206 Range seeking."""

    def __init__(self) -> None:
        self._token = secrets.token_urlsafe(18)
        self._lock = threading.Lock()
        self._files: dict[str, Path] = {}
        self._path_to_id: dict[str, str] = {}
        self._server: ThreadingHTTPServer | None = None
        self._port = 0

    def start(self) -> None:
        if self._server is not None:
            return
        parent = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                pass

            def _resolve(self) -> Path | None:
                parsed = urlparse(self.path)
                qs = parse_qs(parsed.query)
                tok = (qs.get("token") or [""])[0]
                if not secrets.compare_digest(tok, parent._token):
                    self.send_error(HTTPStatus.FORBIDDEN, "Forbidden")
                    return None
                parts = parsed.path.strip("/").split("/")
                if len(parts) != 2 or parts[0] != "media":
                    self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                    return None
                fid = parts[1]
                p = parent._get_path(fid)
                if not p or not p.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND, "File Not Found")
                    return None
                return p

            def do_OPTIONS(self) -> None:
                self.send_response(HTTPStatus.NO_CONTENT)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Range")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_HEAD(self) -> None:
                self._serve(send_body=False)

            def do_GET(self) -> None:
                self._serve(send_body=True)

            def _serve(self, send_body: bool) -> None:
                p = self._resolve()
                if p is None:
                    return
                try:
                    size = p.stat().st_size
                except OSError:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return

                ctype = EXTRA_MIME.get(p.suffix.lower()) or mimetypes.guess_type(str(p))[0] or "application/octet-stream"
                range_hdr = self.headers.get("Range")
                start = 0
                end = size - 1
                status = HTTPStatus.OK

                if range_hdr:
                    m = RANGE_RE.match(range_hdr.strip())
                    if m:
                        s_str, e_str = m.group(1), m.group(2)
                        if s_str:
                            start = int(s_str)
                            end = int(e_str) if e_str else size - 1
                        elif e_str:
                            suffix = int(e_str)
                            start = max(0, size - suffix)
                            end = size - 1
                        if start >= size or start > end:
                            self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                            self.send_header("Content-Range", f"bytes */{size}")
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                        end = min(end, size - 1)
                        status = HTTPStatus.PARTIAL_CONTENT

                length = max(0, end - start + 1)
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(length))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                if status == HTTPStatus.PARTIAL_CONTENT:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()

                if not send_body or length == 0:
                    return

                try:
                    with open(p, "rb") as f:
                        f.seek(start)
                        remaining = length
                        while remaining > 0:
                            chunk = f.read(min(256 * 1024, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._port = int(self._server.server_address[1])
        threading.Thread(target=self._server.serve_forever, daemon=True, name="LocalMediaServer").start()

    def _get_path(self, fid: str) -> Path | None:
        with self._lock:
            return self._files.get(fid)

    def register(self, filepath: str | Path) -> str:
        """Register a local file and return its localhost streaming URL."""
        self.start()
        p = Path(filepath).resolve()
        norm = str(p)
        with self._lock:
            fid = self._path_to_id.get(norm)
            if not fid:
                fid = hashlib.sha1(norm.encode("utf-8", errors="ignore")).hexdigest()[:16]
                self._files[fid] = p
                self._path_to_id[norm] = fid
        try:
            mtime = int(p.stat().st_mtime * 1000)
        except OSError:
            mtime = 0
        return f"http://127.0.0.1:{self._port}/media/{fid}?token={self._token}&v={mtime}"

    def shutdown(self) -> None:
        srv = self._server
        self._server = None
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass
