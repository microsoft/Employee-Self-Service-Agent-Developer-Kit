# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""The sign-in port: where Microsoft hands a browser sign-in back to the server.

After the maker signs in, Microsoft's page makes their browser post the result
(``response_mode=form_post``) to ``http://localhost:<port>`` on their own
computer. That reaches this listener when the server runs on that computer, or
when the computer forwards the port into the codespace that runs it. The
listener binds to 127.0.0.1 and accepts only a localhost Host header, so a
public URL for the port is refused even if someone publishes it. Pages and log
lines never include codes, tokens, state or connection IDs.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import threading
from typing import Any, Callable, Mapping
from urllib.parse import parse_qsl

MAX_BODY = 16 * 1024
MAX_FIELDS = 32
_PAGE = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1"><title>{title}</title>'
    "<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:36rem;margin:4rem auto;padding:0 1rem}}"
    "h1{{font-size:1.4rem}}</style></head><body><h1>{title}</h1><p>{text}</p></body></html>"
)
_AGAIN = "Return to your chat and ask it to connect again for a new link."
PAGES: dict[str, tuple[int, str, str]] = {
    "finished": (200, "You're signed in", "Return to your chat and tell it you're done. You can close this tab."),
    "failed": (200, "Sign-in didn't finish", "Return to your chat and tell it you're done. It explains what happened."),
    "expired": (400, "This sign-in link expired", _AGAIN),
    "unknown": (400, "This sign-in isn't waiting here", f"It was already used or replaced by a newer link. {_AGAIN}"),
    "info": (200, "ESS upgrade sign-in", "This address receives Microsoft sign-ins for your ESS starter package "
             "upgrade server. Open the sign-in link your chat showed you."),
    "wrong_host": (421, "Wrong address", "Sign-ins are accepted only at http://localhost on your own computer."),
    "not_found": (404, "Nothing here", "There's nothing at this address."),
    "bad_request": (400, "Not a sign-in", "This doesn't look like a Microsoft sign-in response."),
    "too_large": (413, "Not a sign-in", "This doesn't look like a Microsoft sign-in response."),
    "unsupported": (415, "Not a sign-in", "This doesn't look like a Microsoft sign-in response."),
}


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # Windows lets a second process bind a port marked for reuse, so only reuse it elsewhere.
    allow_reuse_address = os.name != "nt"
    complete: Callable[[Mapping[str, str]], str]
    log: Callable[[str], None]
    allowed_hosts: frozenset[str]


class _Handler(BaseHTTPRequestHandler):
    server: _Server
    timeout = 10

    def version_string(self) -> str:
        return "ess-upgrade-sign-in"

    def log_message(self, format: str, *args: Any) -> None:
        """The registry logs each sign-in; the default request log would add noise."""

    def _send(self, page: str) -> None:
        status, title, text = PAGES[page]
        body = _PAGE.format(title=title, text=text).encode("utf-8")
        self.send_response(status)
        for name, value in (
            ("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"),
        ):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _route(self) -> str | None:
        if (self.headers.get("Host") or "").casefold() not in self.server.allowed_hosts:
            self.server.log("signin   refused a request for another address")
            return "wrong_host"
        return None if self.path.split("?", 1)[0] == "/" else "not_found"

    def do_GET(self) -> None:
        self._send(self._route() or "info")

    def do_POST(self) -> None:
        refused = self._route()
        if refused:
            self._send(refused)
            return
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().casefold()
        if content_type != "application/x-www-form-urlencoded":
            self._send("unsupported")
            return
        try:
            length = int(self.headers.get("Content-Length") or "-1")
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self._send("too_large" if length > MAX_BODY else "bad_request")
            return
        try:
            pairs = parse_qsl(self.rfile.read(length).decode("utf-8"), keep_blank_values=True,
                              max_num_fields=MAX_FIELDS)
        except (UnicodeDecodeError, ValueError):
            self._send("bad_request")
            return
        form = dict(pairs)
        if len(form) != len(pairs) or "state" not in form or not ("code" in form or "error" in form):
            self._send("bad_request")
            return
        self._send(self.server.complete(form))


class SignInListener:
    """Serves the sign-in port on 127.0.0.1 in a background thread."""

    def __init__(self, complete: Callable[[Mapping[str, str]], str], *, port: int,
                 log: Callable[[str], None] = lambda _line: None, host: str = "127.0.0.1") -> None:
        self._complete = complete
        self._log = log
        self._address = (host, port)
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        if self._server is None:
            raise RuntimeError("The sign-in port isn't open.")
        return int(self._server.server_address[1])

    def start(self) -> None:
        """Raises OSError when the port can't be opened."""
        server = _Server(self._address, _Handler)
        server.complete = self._complete
        server.log = self._log
        port = int(server.server_address[1])
        server.allowed_hosts = frozenset({f"localhost:{port}", f"127.0.0.1:{port}"})
        self._server = server
        self._thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.5},
                                        name="sign-in-port", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
