# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Serve the upgrade tools to remote apps from your own GitHub Codespace (preview).

    uv run --python 3.12 --script <plugin-folder>/server/server.py --serve

Start it each time you want to work: the terminal shows the address to add as a
custom connector with no authentication. The server has no sign-in of its own;
each app connection signs in to Microsoft with its own device code and can act
only as that account. Keep the terminal open while you work.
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
from typing import Any, Callable

from starter_package_upgrades.errors import UpgradeError
from starter_package_upgrades.paths import data_root, storage_notice
from starter_package_upgrades.remote.access_log import LogSink, SelfCheckProbe
from starter_package_upgrades.remote.budget import BudgetedRunner
from starter_package_upgrades.remote.codespaces import self_check, visibility_command
from starter_package_upgrades.remote.connections import ConnectionRegistry
from starter_package_upgrades.remote.settings import RemoteSettings, resolve

GRACEFUL_SECONDS = 30
PRUNE_SECONDS = 60
_STORAGE_NOTICES = {
    "state_not_persistent": (
        "Upgrade state is in your home folder, which a Codespace rebuild clears. "
        "Finish or check any upgrade before rebuilding."
    ),
    "legacy_state_ignored": (
        "Older upgrade state was found in your home folder and left there, not merged. "
        "Remove it once nothing is pending."
    ),
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="server.py --serve", description="Serve the upgrade tools to remote apps from your Codespace (preview).",
    )
    parser.add_argument("--port", type=int, help="Local port (default 8765, or ESS_UPGRADE_PORT).")
    parser.add_argument("--host", help="Bind address (default 127.0.0.1).")
    parser.add_argument("--public-url", help="HTTPS origin that forwards to the port. Automatic in Codespaces.")
    parser.add_argument("--allow-account", action="append", default=[], metavar="UPN",
                        help="Only this Microsoft account may sign in. Repeat for more accounts.")
    parser.add_argument("--allow-tenant", action="append", default=[], metavar="TENANT_ID",
                        help="Only accounts from this tenant may sign in. Repeat for more tenants.")
    parser.add_argument("--data-dir", type=Path, help="Private state directory, outside the plugin installation.")
    return parser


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


def banner(settings: RemoteSettings, *, root: Path, notice: str | None, merge_ready: bool, dotnet_found: bool) -> str:
    if merge_ready:
        merge = "Ready"
    elif dotnet_found:
        merge = "Not installed. The app can install them when you agree."
    else:
        merge = "Not installed. YAML merges need the .NET 10 SDK."
    lines = [
        "",
        "ESS starter package upgrades: remote server (preview)",
        "",
        f"  Connector URL    {settings.resource_url}",
        "  Server sign-in   None. Each app connection signs in to Microsoft with its own device code.",
        f"  Who can sign in  {_who_can_sign_in(settings)}",
        f"  State folder     {root}",
        f"  Merge tools      {merge}",
    ]
    if notice in _STORAGE_NOTICES:
        lines += ["", f"  Note: {_STORAGE_NOTICES[notice]}"]
    lines += [
        "",
        "  To connect an app:",
        f"  1. Make port {settings.port} public: {visibility_command(settings.port)}",
        "  2. In your app, add a custom connector with the Connector URL and no authentication.",
        "  3. Ask the app to connect your account, then enter the code it shows at microsoft.com/devicelogin.",
        "",
        "Anyone with the URL can reach this server, but only as the Microsoft account they sign in with.",
        "Every sign-in is listed below. Keep this terminal open while you work.",
        "Ctrl+C stops the server; a running apply finishes first.",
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


def main(argv: list[str], server_module: ModuleType) -> int:
    args = build_parser().parse_args(argv)
    if args.data_dir:
        os.environ["ESS_UPGRADE_DATA_DIR"] = str(args.data_dir)
    # The terminal is the maker's screen: keep SDK info chatter out of it.
    logging.getLogger("mcp").setLevel(logging.WARNING)
    log = LogSink()
    try:
        settings = resolve(
            port=args.port, host=args.host, public_url=args.public_url,
            accounts=args.allow_account, tenants=args.allow_tenant,
        )
        if port_in_use(settings.host, settings.port):
            raise UpgradeError(
                "port_in_use", f"Port {settings.port} is already in use. Stop the other server or pass --port.",
            )
        root = data_root()
        service = server_module._bind_service()
    except UpgradeError as error:
        print(f"{error.code}: {error.message}", file=sys.stderr)
        return 2
    notice = storage_notice()

    from starter_package_upgrades.object_model_packages import assembly_paths, dotnet_executable
    from starter_package_upgrades.remote.app import build_app

    connections = ConnectionRegistry(
        root, log=log, allowed_accounts=settings.allowed_accounts, allowed_tenants=settings.allowed_tenants,
        sign_in_wait=max(1.0, settings.tool_budget - 5), on_end=service.store.purge_owner,
    )
    runner = BudgetedRunner(server_module._operation_lock, budget=settings.tool_budget, log=log)
    server_module.enable_remote(runner, connections)
    probe = SelfCheckProbe()
    app, _ = build_app(server_module, settings, log=log, connections=connections, probe=probe)

    async def report_reachability() -> None:
        try:
            result = await self_check(settings, probe)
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
    print(banner(
        settings, root=root, notice=notice, merge_ready=all(path.is_file() for path in assembly_paths(root)),
        dotnet_found=dotnet_executable() is not None,
    ), file=sys.stderr, flush=True)
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    finally:
        runner.wait_for_applies()
        connections.close_all()
    print("Stopped. Start the server again next time you want to connect an app.", file=sys.stderr, flush=True)
    return 0