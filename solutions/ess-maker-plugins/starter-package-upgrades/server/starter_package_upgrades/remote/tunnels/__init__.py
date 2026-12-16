# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Tunnels: how serve mode makes a server on this computer reachable from the internet.

Serve mode knows only the contract below. Each provider is one module in this
folder that does everything its tunnel needs (finding its tool, signing in,
creating or reusing a tunnel that keeps the same URL, publishing the port and
tearing it down), so another tunnel or reverse proxy can replace one without
changing the server. To add one, write ``<name>.py`` with a ``provider(context)``
factory that returns a ``Tunnel``, and add it to ``PROVIDERS``.

    tunnel = load("devtunnel", context)
    public_url = tunnel.prepare(port)  # may sign in; returns the https origin, with no path
    tunnel.start()                      # forwards the URL to the port; returns once it's live
    ...                                 # serve
    tunnel.stop()                       # stops forwarding and withdraws public access; safe to repeat

The tunnel forwards every path unchanged, so the server's routes, such as
``/starter-package-upgrades/mcp``, follow the origin.
"""

from __future__ import annotations

from dataclasses import dataclass
import importlib
from typing import Callable, Mapping, Protocol

from starter_package_upgrades.errors import UpgradeError

PROVIDERS = {
    "devtunnel": "starter_package_upgrades.remote.tunnels.devtunnel",
}


@dataclass(frozen=True)
class TunnelContext:
    log: Callable[[str], None]
    # Asks the maker a yes-or-no question in the terminal; answers False when nobody can answer.
    ask: Callable[[str], bool]
    # The account the tunnel signs in with, when the maker named one; each provider says what it means.
    account: str | None = None


class Tunnel(Protocol):
    title: str

    @property
    def summary(self) -> str:
        """One line for the startup banner, such as which tunnel and account. Valid after prepare."""

    @property
    def hints(self) -> Mapping[str, str]:
        """What to do when the startup self-check reports unreachable, private or blocked."""

    def prepare(self, port: int) -> str:
        ...

    def start(self) -> None:
        ...

    def stop(self) -> None:
        ...


def names() -> list[str]:
    return sorted(PROVIDERS)


def load(name: str, context: TunnelContext) -> Tunnel:
    module = PROVIDERS.get(name)
    if module is None:
        raise UpgradeError("invalid_setting", f"Unknown tunnel {name!r}. Choose one of: {', '.join(names())}.")
    return importlib.import_module(module).provider(context)
