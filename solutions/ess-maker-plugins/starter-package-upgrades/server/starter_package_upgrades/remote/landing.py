# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""The page at the root of the public address: the MCP servers it serves and their tools.

It shows only what any app already gets from ``tools/list``: each server's
connector URL and its tools. It never shows accounts, connections or sign-in
links. It takes a list of servers, so a host that serves several routes from
one address can list them all.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Iterable, Sequence

TITLE = "ESS Agent Developer Kit MCP servers"
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
}
_SUMMARY_LIMIT = 240
_STYLE = (
    "body{font:15px/1.5 system-ui,sans-serif;max-width:52rem;margin:3rem auto;padding:0 1rem;color:#1f2328}"
    "h1{font-size:1.5rem}h2{font-size:1.15rem;margin-top:2rem}code{font:13px ui-monospace,monospace;"
    "background:#f6f8fa;padding:.1rem .3rem;border-radius:4px;overflow-wrap:anywhere}"
    "li{margin:.35rem 0}.muted{color:#59636e}"
)


@dataclass(frozen=True)
class ListedServer:
    title: str
    connector_url: str
    tools: tuple[tuple[str, str], ...]


def summary(description: str | None) -> str:
    """A tool description's first paragraph, on one line."""
    first = (description or "").strip().split("\n\n", 1)[0]
    text = " ".join(first.split())
    return text if len(text) <= _SUMMARY_LIMIT else f"{text[:_SUMMARY_LIMIT - 1].rstrip()}…"


def listed(title: str, connector_url: str, tools: Iterable[object]) -> ListedServer:
    return ListedServer(title, connector_url, tuple(
        (str(getattr(tool, "name", "")), summary(getattr(tool, "description", None))) for tool in tools
    ))


def render(servers: Sequence[ListedServer]) -> str:
    sections = []
    for server in servers:
        items = "".join(
            f"<li><code>{escape(name)}</code> {escape(text)}</li>" for name, text in server.tools
        )
        sections.append(
            f"<h2>{escape(server.title)}</h2>"
            f"<p>Connector URL: <code>{escape(server.connector_url)}</code></p>"
            f"<p class=\"muted\">{len(server.tools)} tools</p><ul>{items}</ul>"
        )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(TITLE)}</title><style>{_STYLE}</style></head><body>"
        f"<h1>{escape(TITLE)}</h1>"
        "<p>Add a server to your app as a custom connector, with its connector URL and no authentication. "
        "The server has no sign-in of its own: each app connection signs in to Microsoft separately, "
        "and can act only as that account.</p>"
        f"{''.join(sections)}</body></html>"
    )
