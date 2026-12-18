# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Serve the upgrade tools to remote apps (preview), from this computer or your own GitHub Codespace.

    uv run --python 3.12 --script <plugin-folder>/server/server.py --serve --tunnel devtunnel

Start it each time you want to work: the terminal shows the address to add as a
custom connector with no authentication. ``--tunnel devtunnel`` publishes it from
this computer through a persistent Microsoft dev tunnel, so the address stays
the same from one start to the next; in a codespace, the codespace's own port
forwarding publishes it instead. The server has no sign-in of its own; each app
connection signs in to Microsoft in the maker's browser and can act only as that
account. Microsoft hands each sign-in back through the sign-in port on
localhost, which a browser on this computer reaches directly (from a codespace,
the maker forwards it from their own computer; VS Code desktop does it when
connected). Keep the terminal open while you work.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
from pathlib import Path
import socket
import sys
from types import ModuleType
from typing import Any, Callable, Mapping

from starter_package_upgrades import suggestions
from starter_package_upgrades.errors import UpgradeError
from starter_package_upgrades.paths import data_root, storage_notice
from starter_package_upgrades.remote import tunnels
from starter_package_upgrades.remote.access_log import LogSink, SelfCheckProbe
from starter_package_upgrades.remote.budget import BudgetedRunner
from starter_package_upgrades.remote.codespaces import (
    forward_command, hints as codespace_hints, in_codespace, visibility_command,
)
from starter_package_upgrades.remote.connections import ConnectionRegistry
from starter_package_upgrades.remote.reachability import self_check
from starter_package_upgrades.remote.settings import RemoteSettings, listen, resolve
from starter_package_upgrades.remote.sign_in_port import SignInListener
from starter_package_upgrades.remote.tunnels import Tunnel, TunnelContext

GRACEFUL_SECONDS = 30
PRUNE_SECONDS = 60
_STORAGE_NOTICES = {
    "state_not_persistent": (
        "Upgrade state is in your home folder, which a Codespace rebuild clears. "
        "Finish or check any upgrade before rebuilding."
    ),
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="server.py --serve",
        description="Serve the upgrade tools to remote apps (preview), from this computer or your Codespace.",
    )
    parser.add_argument("--port", type=int, help="Local port (default 8765, or ESS_UPGRADE_PORT).")
    parser.add_argument("--sign-in-port", type=int,
                        help="Port Microsoft hands sign-ins back to; keep it private (default 8766, or "
                             "ESS_UPGRADE_SIGN_IN_PORT).")
    parser.add_argument("--host", help="Bind address (default 127.0.0.1).")
    parser.add_argument("--tunnel", choices=tunnels.names(),
                        help="Publish the server from this computer through this tunnel: devtunnel (Microsoft Dev "
                             "Tunnels). The URL stays the same from one start to the next.")
    parser.add_argument("--tunnel-account", metavar="LOGIN",
                        help="Require this account for the tunnel's sign-in. For devtunnel, a GitHub username "
                             "(default: any GitHub account you sign in with).")
    parser.add_argument("--public-url", help="HTTPS origin that forwards to the port. Automatic in Codespaces.")
    parser.add_argument("--allow-account", action="append", default=[], metavar="UPN",
                        help="Only this Microsoft account may sign in. Repeat for more accounts.")
    parser.add_argument("--allow-tenant", action="append", default=[], metavar="TENANT_ID",
                        help="Only accounts from this tenant may sign in. Repeat for more tenants.")
    parser.add_argument("--data-dir", type=Path, help="Private state directory, outside the plugin installation.")
    return parser


def ask_in_terminal(question: str) -> bool:
    """A yes-or-no question for the maker; without a terminal to answer it, the answer is no."""
    stdin = sys.stdin
    if stdin is None or not stdin.isatty():
        return False
    print(f"{question} [y/N] ", end="", file=sys.stderr, flush=True)
    try:
        answer = stdin.readline()
    except (OSError, ValueError):
        return False
    return answer.strip().casefold() in ("y", "yes")


def port_in_use(host: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        if os.name != "nt":
            # Matches uvicorn, so a closed port in TIME_WAIT isn't reported as busy.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
        except OSError:
            return True
    return False


def _who_can_sign_in(settings: RemoteSettings) -> str:
    if not settings.allowed_accounts and not settings.allowed_tenants:
        return "Any Microsoft account. To limit it, restart with --allow-account you@contoso.com"
    parts = []
    if settings.allowed_accounts:
        parts.append(", ".join(settings.allowed_accounts))
    if settings.allowed_tenants:
        parts.append("accounts in tenant " + ", ".join(settings.allowed_tenants))
    return " and ".join(parts)


def _numbered(steps: list[list[str]]) -> list[str]:
    lines = []
    for number, (first, *rest) in enumerate(steps, 1):
        lines.append(f"  {number}. {first}")
        lines += [f"     {line}" for line in rest]
    return lines


def banner(
    settings: RemoteSettings, *, root: Path, notice: str | None, codespace_name: str | None = None,
    codespace: bool = True, tunnel: str | None = None,
) -> str:
    sign_in_port = settings.sign_in_port
    lines = [
        "",
        "ESS starter package upgrades: remote server (preview)",
        "",
        f"  Connector URL    {settings.resource_url}",
        f"  Tools page       {settings.public_url}/",
    ]
    if tunnel:
        lines.append(f"  Tunnel           {tunnel}")
    lines += [
        "  Server sign-in   None. Each app connection signs in to Microsoft in your browser.",
        f"  Sign-in port     {sign_in_port}. Keep it private; forward it to the same port on your computer."
        if codespace else f"  Sign-in port     {sign_in_port}, on this computer only.",
        f"  Who can sign in  {_who_can_sign_in(settings)}",
        "  AI suggestions   " + (
            "On, as this computer's GitHub Copilot sign-in. ESS_UPGRADE_AI_SUGGESTIONS=0 turns them off."
            if suggestions.enabled() else "Off (ESS_UPGRADE_AI_SUGGESTIONS=0)."
        ),
        f"  State folder     {root}",
    ]
    if notice in _STORAGE_NOTICES:
        lines += ["", f"  Note: {_STORAGE_NOTICES[notice]}"]
    connect = [
        "In your app, add a custom connector with the Connector URL and no authentication. For Copilot Cowork,",
        "build a package in the ADK repository instead:",
        f"python solutions/ess-maker-plugins/scripts/build.py --cowork-mcp-url {settings.resource_url}",
    ]
    steps: list[list[str]] = []
    if codespace and not tunnel:
        steps.append([f"Make port {settings.port} public: {visibility_command(settings.port)}"])
    if codespace:
        steps.append([
            f"Forward port {sign_in_port} to your computer: keep VS Code desktop connected to this codespace,",
            f"or run this on your computer: {forward_command(sign_in_port, codespace_name)}",
        ])
        steps += [connect, ["Ask the app to connect your account, then open the sign-in link it shows on that computer."]]
        reach = f"a browser whose localhost:{sign_in_port} reaches this codespace"
    else:
        steps += [connect, ["Ask the app to connect your account, then open the sign-in link it shows in a browser",
                            "on this computer."]]
        reach = "a browser on this computer"
    lines += [
        "",
        "  To connect an app:",
        *_numbered(steps),
        "",
        f"Anyone with the URL can reach this server while it runs, but a sign-in finishes only in {reach}.",
        "Every sign-in is listed below. Keep this terminal open while you work. Ctrl+C stops the server; a running",
        "apply finishes first.",
        "",
    ]
    return "\n".join(lines)


def _server_class() -> type:
    import uvicorn

    class UpgradeServer(uvicorn.Server):
        def __init__(
            self, config: uvicorn.Config, *, runner: BudgetedRunner, connections: ConnectionRegistry,
            on_started: Callable[[], Any] | None,
        ) -> None:
            super().__init__(config)
            self._runner = runner
            self._connections = connections
            self._on_started = on_started
            self._background: set[asyncio.Task[Any]] = set()

        def _spawn(self, coroutine: Any) -> None:
            task = asyncio.ensure_future(coroutine)
            self._background.add(task)
            task.add_done_callback(self._background.discard)

        async def _prune_forever(self) -> None:
            while not self.should_exit:
                await asyncio.sleep(PRUNE_SECONDS)
                await asyncio.to_thread(self._connections.prune)

        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            await super().startup(sockets=sockets)
            if self.started:
                self._spawn(self._prune_forever())
                if self._on_started is not None:
                    self._spawn(self._on_started())

        def handle_exit(self, sig: int, frame: Any) -> None:
            if self._runner.apply_in_flight():
                print("Waiting for the upgrade apply to finish before stopping. Don't close this terminal.",
                      file=sys.stderr, flush=True)
            super().handle_exit(sig, frame)

    return UpgradeServer


def _check_ports(settings: RemoteSettings) -> None:
    if port_in_use(settings.host, settings.port):
        raise UpgradeError(
            "port_in_use", f"Port {settings.port} is already in use. Stop the other server or pass --port.",
        )
    if port_in_use("127.0.0.1", settings.sign_in_port):
        raise UpgradeError(
            "port_in_use",
            f"Sign-in port {settings.sign_in_port} is already in use. Stop the other server or pass --sign-in-port.",
        )


def _settings(args: argparse.Namespace, public_url: str | None) -> RemoteSettings:
    return resolve(
        port=args.port, host=args.host, public_url=public_url,
        accounts=args.allow_account, tenants=args.allow_tenant, sign_in_port=args.sign_in_port,
    )


def main(argv: list[str], server_module: ModuleType) -> int:
    args = build_parser().parse_args(argv)
    if args.data_dir:
        os.environ["ESS_UPGRADE_DATA_DIR"] = str(args.data_dir)
    # The terminal is the maker's screen: keep SDK and HTTP client info chatter out of it.
    for name in ("mcp", "httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    log = LogSink()
    codespace = in_codespace(os.environ)
    tunnel: Tunnel | None = None
    try:
        if args.tunnel and (args.public_url or os.environ.get("ESS_UPGRADE_PUBLIC_URL")):
            raise UpgradeError("invalid_setting", "Pass --tunnel or --public-url (ESS_UPGRADE_PUBLIC_URL), not both.")
        if args.tunnel_account and not args.tunnel:
            raise UpgradeError("invalid_setting", "--tunnel-account works only with --tunnel.")
        if args.tunnel:
            # Check every setting before the tunnel signs in; the tunnel's URL replaces this local one.
            port = listen(port=args.port, host=args.host, sign_in_port=args.sign_in_port)[0]
            settings = _settings(args, f"http://127.0.0.1:{port}")
        else:
            settings = _settings(args, args.public_url)
        _check_ports(settings)
        root = data_root()
        service = server_module._bind_service()
        if args.tunnel:
            tunnel = tunnels.load(
                args.tunnel, TunnelContext(log=log, ask=ask_in_terminal, account=args.tunnel_account),
            )
            settings = _settings(args, tunnel.prepare(settings.port))
    except UpgradeError as error:
        print(f"{error.code}: {error.message}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Stopped before serving. Nothing is published.", file=sys.stderr)
        return 130
    notice = storage_notice()
    codespace_name = (os.environ.get("CODESPACE_NAME", "").strip() or None) if codespace else None
    hints: Mapping[str, str] = (
        tunnel.hints if tunnel is not None else codespace_hints(settings.port) if codespace else {}
    )

    from starter_package_upgrades.remote.app import build_app

    connections = ConnectionRegistry(
        root, log=log, allowed_accounts=settings.allowed_accounts, allowed_tenants=settings.allowed_tenants,
        sign_in_wait=max(1.0, settings.tool_budget - 5), sign_in_port=settings.sign_in_port,
        codespace_name=codespace_name, in_codespace=codespace, on_end=service.store.purge_owner,
    )
    runner = BudgetedRunner(server_module._operation_lock, budget=settings.tool_budget, log=log)
    server_module.enable_remote(runner, connections)
    probe = SelfCheckProbe()
    app, _ = build_app(server_module, settings, log=log, connections=connections, probe=probe)

    async def report_reachability() -> None:
        try:
            result = await self_check(settings, probe, hints=hints)
        except Exception as error:  # The check is advisory; serving continues.
            log(f"check    couldn't run ({type(error).__name__})")
            return
        if result.status != "skipped":
            log(f"check    {result.message}")

    import uvicorn

    config = uvicorn.Config(
        app, host=settings.host, port=settings.port, log_level="warning", access_log=False,
        server_header=False, proxy_headers=False, lifespan="on", timeout_graceful_shutdown=GRACEFUL_SECONDS,
    )
    server = _server_class()(config, runner=runner, connections=connections, on_started=report_reachability)
    listener = SignInListener(connections.complete, port=settings.sign_in_port, log=log)
    try:
        listener.start()
    except OSError:
        print(f"port_in_use: Sign-in port {settings.sign_in_port} couldn't be opened. Pass --sign-in-port.",
              file=sys.stderr)
        return 2
    print(banner(settings, root=root, notice=notice, codespace_name=codespace_name, codespace=codespace,
                 tunnel=tunnel.summary if tunnel is not None else None), file=sys.stderr, flush=True)
    status = 0
    try:
        if tunnel is not None:
            tunnel.start()
        server.run()
    except KeyboardInterrupt:
        pass
    except UpgradeError as error:
        print(f"{error.code}: {error.message}", file=sys.stderr)
        status = 2
    finally:
        runner.wait_for_applies()
        listener.stop()
        connections.close_all()
        # Last, so an app still gets the answer to a call that was finishing.
        if tunnel is not None:
            tunnel.stop()
    if status == 0:
        print("Stopped. Start the server again next time you want to connect an app.", file=sys.stderr, flush=True)
    return status