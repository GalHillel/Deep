"""
deep.web.dashboard
~~~~~~~~~~~~~~~~~~

The local HTTP server of Deep Studio.

The API can change files, so it must not be usable by other web sites open in
the same browser. Requests are answered only when their ``Host`` is the address
the server runs at (this stops DNS rebinding) and their ``Origin``, if any, is
Studio itself (this stops cross-site requests). No CORS headers are sent.
"""

from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from typing import Any, Callable, ClassVar, Dict, Set
from urllib.parse import parse_qsl, urlsplit

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException, DeepError
from deep.web import services
from deep.web.services import DashboardService

STATIC_DIR = Path(__file__).parent / "static"
STATIC_FILES = {"/": ("index.html", "text/html"), "/index.html": ("index.html", "text/html"),
                "/app.js": ("app.js", "text/javascript")}
MAX_BODY = 16 * 1024 * 1024

# The user interface loads these libraries from public CDNs.
_CDN = "https://cdn.tailwindcss.com https://unpkg.com https://cdnjs.cloudflare.com"
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        f"default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' {_CDN}; "
        f"style-src 'self' 'unsafe-inline' {_CDN} https://fonts.googleapis.com; "
        "font-src 'self' data: https://cdnjs.cloudflare.com https://fonts.gstatic.com; img-src 'self' data:; "
        "connect-src 'self' https://cdnjs.cloudflare.com; worker-src 'self' blob: data:; object-src 'none'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}

Args = Dict[str, Any]
Route = Callable[[DashboardService, Args], Any]

GET: Dict[str, Route] = {
    "/api/health": lambda s, q: {"status": "healthy", "pid": os.getpid()},
    "/api/status": lambda s, q: s.get_status(),
    "/api/tree": lambda s, q: s.get_tree(),
    "/api/file": lambda s, q: s.get_file(q.get("path", "")),
    "/api/graph": lambda s, q: s.get_graph(),
    "/api/branches": lambda s, q: s.get_branches(),
    "/api/diff": lambda s, q: s.get_diff(q.get("sha"), q.get("path")),
    "/api/commit/details": lambda s, q: s.get_commit(q.get("sha", "")),
    "/api/prs/local": lambda s, q: s.get_prs(),
    "/api/issues/local": lambda s, q: s.get_issues(),
    "/api/ai/suggest": lambda s, q: s.suggest_message(),
}

POST: Dict[str, Route] = {
    "/api/file/save": lambda s, b: s.save_file(b.get("filepath") or b.get("path"), b.get("content")),
    "/api/item/create": lambda s, b: s.create_item(b.get("path"), b.get("type")),
    "/api/item/rename": lambda s, b: s.rename_item(b.get("path"), b.get("new_name")),
    "/api/item/delete": lambda s, b: s.delete_item(b.get("path")),
    "/api/stage": lambda s, b: s.stage(b.get("filepath") or b.get("file")),
    "/api/unstage": lambda s, b: s.unstage(b.get("filepath") or b.get("file")),
    "/api/unstage_all": lambda s, b: s.unstage_all(),
    "/api/discard": lambda s, b: s.discard(b.get("filepath")),
    "/api/discard_all": lambda s, b: s.discard_all(),
    "/api/commit": lambda s, b: s.commit(b.get("message"), b.get("amend", False), b.get("filepath"),
                                         b.get("content")),
    "/api/reset": lambda s, b: s.reset(b.get("sha"), hard=bool(b.get("hard"))),
    "/api/stash/push": lambda s, b: s.stash_push(b.get("message") or ""),
    "/api/stash/pop": lambda s, b: s.stash_pop(),
    "/api/branch/checkout": lambda s, b: s.checkout(b.get("branch") or b.get("name")),
    "/api/branch/create": lambda s, b: s.create_branch(b.get("name")),
    "/api/merge": lambda s, b: s.merge(b.get("branch")),
    "/api/pr/create": lambda s, b: s.create_pr(b),
    "/api/pr/review": lambda s, b: s.review_pr(b),
    "/api/pr/merge": lambda s, b: s.merge_pr(b),
    "/api/pr/comment": lambda s, b: s.comment_pr(b),
    "/api/pr/reply": lambda s, b: s.reply_pr(b),
    "/api/pr/resolve": lambda s, b: s.resolve_pr(b),
    "/api/issue/create": lambda s, b: s.create_issue(b),
    "/api/issue/manage": lambda s, b: s.manage_issue(b),
    "/api/language/format": lambda s, b: services.format_code(b.get("code") or "", b.get("language") or ""),
    "/api/language/analyze": lambda s, b: services.analyze_code(b.get("code") or "", b.get("language") or ""),
    "/api/language/complete": lambda s, b: services.complete_code(b),
    "/api/language/definition": lambda s, b: services.find_definition(b),
}


class DashboardHandler(BaseHTTPRequestHandler):
    """Serves the page and the JSON API."""

    repo_root: ClassVar[Path]
    hosts: ClassVar[Set[str]] = set()
    server_version = "DeepStudio"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:
        """No request log: it would hide the messages that matter."""

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except ConnectionError:
            pass  # the browser went away

    def _json(self, data: Any, status: int = 200) -> None:
        self._send(status, json.dumps(data, default=str).encode("utf-8"), "application/json")

    def _error(self, status: int, message: str) -> None:
        self._json({"success": False, "error": message}, status)

    def _trusted(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        origin = self.headers.get("Origin")
        if host in self.hosts and (origin is None or origin.lower() == f"http://{host}"):
            return True
        self._error(403, "Request refused: it did not come from Deep Studio")
        return False

    def _call(self, route: Route, args: Args) -> None:
        try:
            self._json({"success": True, "data": route(DashboardService(self.repo_root / DEEP_DIR, self.repo_root),
                                                       args)})
        except PermissionError as exc:
            self._error(403, str(exc))
        except (DeepError, ValueError, OSError) as exc:
            self._json({"success": False, "error": str(exc)})
        except (Exception, DeepCLIException) as exc:
            print(f"Deep Studio: internal error at {self.path}: {exc!r}", file=sys.stderr)
            self._error(500, "Internal error; see the terminal that runs Deep Studio")

    def do_GET(self) -> None:
        if not self._trusted():
            return
        url = urlsplit(self.path)
        if url.path in STATIC_FILES:
            name, content_type = STATIC_FILES[url.path]
            self._send(200, (STATIC_DIR / name).read_bytes(), content_type)
        elif url.path in GET:
            self._call(GET[url.path], dict(parse_qsl(url.query)))
        else:
            self._error(404, f"Not found: {url.path}")

    def do_POST(self) -> None:
        if not self._trusted():
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            self.close_connection = True
            return self._error(413, "The request is too large")
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._error(400, "Invalid JSON")
        path = urlsplit(self.path).path
        if path not in POST:
            return self._error(404, f"Not found: {path}")
        self._call(POST[path], body)


class StudioServer(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self) -> None:
        """Bind without looking up the host name, which takes seconds on some systems."""
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def create_server(repo_root: Path, host: str = "127.0.0.1", port: int = 9000) -> ThreadingHTTPServer:
    """Bind the server; ``port`` 0 picks a free one."""
    handler = type("Handler", (DashboardHandler,), {"repo_root": repo_root.resolve()})
    server = StudioServer((host, port), handler)
    bound = server.server_address[1]
    handler.hosts = {f"{name}:{bound}" for name in {host, "127.0.0.1", "localhost"}}  # type: ignore[attr-defined]
    return server


def start_dashboard(repo_root: Path, host: str = "127.0.0.1", port: int = 9000) -> None:
    """Run Deep Studio until Ctrl+C."""
    os.chdir(repo_root)  # the commands behind the buttons look for the repository from here
    with create_server(repo_root, host, port) as server:
        print(f"Deep Studio running at http://{host}:{server.server_address[1]}  (Ctrl+C stops it)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
