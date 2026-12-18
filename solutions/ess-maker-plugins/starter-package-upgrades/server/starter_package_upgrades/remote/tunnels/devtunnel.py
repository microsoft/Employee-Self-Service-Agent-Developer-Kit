# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Microsoft Dev Tunnels: publish the serve-mode port from this computer (preview).

Everything Dev Tunnels needs is in this module, behind the contract in
``__init__.py``:

- The ``devtunnel`` CLI, which the ESS ADK installer (``setup/``) provides on
  Windows and macOS, or the maker installs. This module never installs,
  downloads or bundles it.
- Sign-in with the maker's GitHub account, in their browser. The CLI keeps the
  sign-in for several days, so later starts don't ask again. Any GitHub account
  the maker signs in with is used, unless they named one (``--tunnel-account``):
  then it must be that account, and a browser sign-in with a different account
  is signed out again. A sign-in that isn't the required GitHub account (such as
  a Microsoft account) is replaced only if the maker agrees.
- One persistent tunnel, found by its label, so the URL stays the same from one
  start to the next. Its URL is ``https://<name>-<port>.<cluster>.devtunnels.ms``.
- One port on that tunnel, which passes the Host and Origin headers through
  unchanged, so the server's own host checks see the public address.
- Anonymous access to that port while the server runs. The server has no
  sign-in of its own (each app connection signs in to Microsoft separately), so
  apps reach it without a tunnel sign-in. Stopping turns anonymous access off.

Dev Tunnels is a preview service for development and testing; see its license
terms (https://aka.ms/devtunnels/tos).
"""

from __future__ import annotations

from collections import deque
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from typing import Any, Callable, Mapping, Sequence

from starter_package_upgrades.errors import UpgradeError
from starter_package_upgrades.remote.tunnels import TunnelContext

LABEL = "ess-adk-mcp"
DESCRIPTION = "ESS Agent Developer Kit MCP servers"
EXPIRATION = "30d"
READY_TEXT = "Ready to accept connections"
READY_SECONDS = 60.0
CLI_SECONDS = 120.0
STOP_SECONDS = 10.0
INSTALL = {
    "win32": "winget install Microsoft.devtunnel",
    "darwin": "brew install --cask devtunnel",
    "linux": "curl -sL https://aka.ms/DevTunnelCliInstall | bash",
}
_GITHUB_LOGIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$")
_TUNNEL_ID = re.compile(r"^[a-z0-9][a-z0-9-]*\.[a-z0-9]+$", re.IGNORECASE)
_PROVIDERS = {"github": "GitHub", "microsoft": "Microsoft"}

Runner = Callable[..., Any]


def public_url(tunnel_id: str, port: int) -> str:
    name, _, cluster = tunnel_id.casefold().partition(".")
    return f"https://{name}-{port}.{cluster}.devtunnels.ms"


def _printable(value: str, limit: int = 200) -> str:
    text = "".join(ch if ch.isprintable() else " " for ch in value).strip()
    return text if len(text) <= limit else f"{text[:limit]}…"


def _run(args: Sequence[str], *, interactive: bool = False, timeout: float | None = CLI_SECONDS) -> Any:
    if interactive:
        # The maker's terminal: the CLI shows its own sign-in prompts.
        return subprocess.run(list(args), check=False)
    return subprocess.run(
        list(args), capture_output=True, text=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL, timeout=timeout, check=False,
    )


def _spawn(args: Sequence[str]) -> subprocess.Popen[str]:
    # Its own process group, so Ctrl+C reaches the server first and the server stops the tunnel.
    group: dict[str, Any] = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    )
    return subprocess.Popen(
        list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True,
        encoding="utf-8", errors="replace", **group,
    )


def _describe(who: tuple[str, str] | None) -> str:
    if who is None:
        return "no account"
    provider, username = who
    return f"{username} ({_PROVIDERS.get(provider.casefold(), provider or 'unknown provider')})"


def _matches(who: tuple[str, str] | None, login: str | None) -> bool:
    """A GitHub sign-in, as ``login`` when one is required (any GitHub account when it's None)."""
    if who is None or who[0].casefold() != "github" or not who[1].strip():
        return False
    return login is None or who[1].casefold() == login.casefold()


def _anonymous_allowed(entry: Any) -> bool:
    return (
        isinstance(entry, dict) and str(entry.get("type", "")).casefold() == "anonymous"
        and not entry.get("isDeny") and "connect" in (entry.get("scopes") or ["connect"])
    )


class DevTunnel:
    title = "Microsoft Dev Tunnels"

    def __init__(
        self,
        context: TunnelContext,
        *,
        run: Runner = _run,
        spawn: Callable[[Sequence[str]], Any] = _spawn,
        which: Callable[[str], str | None] = shutil.which,
        label: str = LABEL,
        platform: str = sys.platform,
        ready_seconds: float = READY_SECONDS,
    ) -> None:
        self.context = context
        self._run = run
        self._spawn = spawn
        self._which = which
        self.label = label
        self.platform = platform
        self.ready_seconds = ready_seconds
        self.tunnel_id: str | None = None
        self.port: int | None = None
        self.account: str | None = None
        self._cli: str | None = None
        self._host: Any = None
        self._stopping = False
        self._anonymous = False

    # ----- contract -----------------------------------------------------------------

    @property
    def summary(self) -> str:
        return (
            f"{self.title} (preview, for development and testing): tunnel {self.tunnel_id}, "
            f"signed in as {self.account} on GitHub"
        )

    @property
    def hints(self) -> Mapping[str, str]:
        return {
            "unreachable": "Check that the tunnel line above says it's forwarding, and that your network allows "
                           "*.devtunnels.ms.",
            "private": f"Anonymous access to tunnel port {self.port} isn't on. Restart the server; if this happens "
                       "again, your organization may block anonymous dev tunnels.",
            "blocked": "Your organization may block anonymous dev tunnels; ask your administrator.",
        }

    def prepare(self, port: int) -> str:
        self._cli = self._find_cli()
        self.account = self._sign_in()
        self.tunnel_id = self._tunnel()
        self.port = port
        self._only_port(port)
        return public_url(self.tunnel_id, port)

    def start(self) -> None:
        if self._cli is None or self.tunnel_id is None or self.port is None:
            raise RuntimeError("prepare() must run before start().")
        self._stopping = False
        self._allow_anonymous()
        process = self._spawn([self._cli, "host", self.tunnel_id])
        self._host = process
        tail: deque[str] = deque(maxlen=4)
        state = {"ready": False}
        wake = threading.Event()

        def pump() -> None:
            try:
                for line in process.stdout:
                    text = _printable(line)
                    if text:
                        tail.append(text)
                    if READY_TEXT in line and not state["ready"]:
                        state["ready"] = True
                        wake.set()
            finally:
                code = process.wait()
                if state["ready"] and not self._stopping:
                    self.context.log(
                        f"tunnel   stopped forwarding (devtunnel exited with code {code}). Apps can't reach the "
                        "server until you restart it."
                    )
                wake.set()

        threading.Thread(target=pump, name="devtunnel-host", daemon=True).start()
        wake.wait(self.ready_seconds)
        if not state["ready"] or process.poll() is not None:
            detail = "; ".join(tail) or f"no answer within {self.ready_seconds:g} seconds"
            self.stop()
            raise UpgradeError("tunnel_failed", f"Dev Tunnels didn't start forwarding: {detail}. Nothing is published.")
        self.context.log(f"tunnel   forwarding {public_url(self.tunnel_id, self.port)} to port {self.port}")

    def stop(self) -> None:
        self._stopping = True
        process, self._host = self._host, None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(STOP_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(STOP_SECONDS)
        if self._anonymous and self.tunnel_id and self.port:
            try:
                self._check("access", "reset", self.tunnel_id, "--port-number", str(self.port))
            except UpgradeError as error:
                self.context.log(
                    f"tunnel   couldn't turn off anonymous access to port {self.port}: {error.message} Nothing is "
                    "forwarded while the server is stopped; the next start turns it off again when it stops."
                )
            else:
                self._anonymous = False
                self.context.log(f"tunnel   stopped; anonymous access to port {self.port} is off")

    # ----- the CLI ------------------------------------------------------------------

    def _find_cli(self) -> str:
        found = self._which("devtunnel")
        if found:
            return found
        install = INSTALL.get(self.platform) or INSTALL["linux"]
        raise UpgradeError(
            "tunnel_cli_missing",
            f"Microsoft Dev Tunnels isn't installed. Install its CLI with `{install}`, open a new terminal, and start "
            "the server again. See https://learn.microsoft.com/azure/developer/dev-tunnels/get-started.",
        )

    def _call(self, *args: str) -> Any:
        assert self._cli is not None
        try:
            return self._run([self._cli, *args, "--json"])
        except subprocess.TimeoutExpired as exc:
            raise UpgradeError(
                "tunnel_failed", f"devtunnel {' '.join(args[:2])} didn't answer within {int(CLI_SECONDS)} seconds.",
            ) from exc
        except OSError as exc:
            raise UpgradeError("tunnel_failed", f"devtunnel couldn't run ({type(exc).__name__}).") from exc

    def _check(self, *args: str) -> None:
        """Runs a CLI command whose output isn't needed; fails on a non-zero exit."""
        result = self._call(*args)
        if result.returncode != 0:
            self._failed(args, result)

    def _failed(self, args: Sequence[str], result: Any) -> None:
        lines = [line for line in ((result.stdout or "") + "\n" + (result.stderr or "")).splitlines() if line.strip()]
        detail = _printable(lines[0]) if lines else f"exit code {result.returncode}"
        raise UpgradeError("tunnel_failed", f"devtunnel {' '.join(args[:2])} failed: {detail}")

    def _json(self, *args: str) -> dict[str, Any]:
        result = self._call(*args)
        if result.returncode != 0:
            self._failed(args, result)
        output = result.stdout or ""
        start = output.find("{")
        try:
            value, _ = json.JSONDecoder().raw_decode(output[start:]) if start >= 0 else (None, 0)
        except ValueError:
            value = None
        if not isinstance(value, dict):
            raise UpgradeError("tunnel_failed", f"devtunnel {' '.join(args[:2])} returned output it couldn't read.")
        return value

    # ----- sign-in ------------------------------------------------------------------

    def _required_account(self) -> str | None:
        """The GitHub account the maker named, or None to use whichever GitHub account they sign in with.

        Nothing else on this computer says reliably which GitHub account the maker works with: GitHub CLI's
        active account, for example, is often a personal account while GitHub Copilot uses another one.
        """
        named = (self.context.account or "").strip().removeprefix("@")
        if not named:
            return None
        if not _GITHUB_LOGIN.match(named):
            raise UpgradeError("invalid_setting", f"{named!r} isn't a GitHub username.")
        return named

    def _who(self) -> tuple[str, str] | None:
        """The Dev Tunnels sign-in, or None when signed out (or when the CLI can't say)."""
        try:
            data = self._json("user", "show")
        except UpgradeError:
            return None
        if str(data.get("status", "")).strip().casefold() != "logged in":
            return None
        return str(data.get("provider") or ""), str(data.get("username") or "")

    def _sign_out(self) -> None:
        try:
            self._check("user", "logout")
        except UpgradeError as error:
            self.context.log(f"tunnel   couldn't sign Dev Tunnels out: {error.message}")

    def _sign_in(self) -> str:
        want = self._required_account()
        wanted = f"GitHub account {want}" if want else "a GitHub account"
        who = self._who()
        if _matches(who, want):
            return self._signed_in(who, want)
        if who is not None:
            if not self.context.ask(
                f"Dev Tunnels is signed in as {_describe(who)}, not {wanted}. "
                f"Sign it out and sign in {f'as {want}' if want else 'with GitHub'}?"
            ):
                retry = (f"as GitHub account {want}, or pass --tunnel-account with the GitHub account to use"
                         if want else "with GitHub")
                raise UpgradeError(
                    "tunnel_account_mismatch",
                    f"Dev Tunnels is signed in as {_describe(who)}. Start the server again and answer yes to sign in "
                    f"{retry}. Nothing is published.",
                )
            self._sign_out()
        if want:
            self.context.log(
                f"tunnel   sign in to Dev Tunnels as GitHub account {want} in the browser that opens. If GitHub "
                f"shows another account, switch to {want} there first."
            )
        else:
            self.context.log(
                "tunnel   sign in to Dev Tunnels with GitHub in the browser that opens, using the GitHub account you "
                "work with (for example, the one you use for GitHub Copilot). If GitHub shows another account, "
                "switch there first."
            )
        try:
            finished = self._run([self._cli, "user", "login", "--github"], interactive=True, timeout=None)
        except OSError as exc:
            raise UpgradeError("tunnel_sign_in_failed", f"devtunnel couldn't run ({type(exc).__name__}).") from exc
        if finished.returncode != 0:
            raise UpgradeError(
                "tunnel_sign_in_failed",
                "The Dev Tunnels sign-in didn't finish. Start the server again to retry. Nothing is published.",
            )
        who = self._who()
        if not _matches(who, want):
            if who is not None:
                self._sign_out()
            if not want:
                raise UpgradeError(
                    "tunnel_sign_in_failed",
                    f"Dev Tunnels reports {_describe(who)} instead of a GitHub sign-in, so nothing is published. "
                    "Start the server again to retry.",
                )
            other = f" If {who[1]} is the account you meant, pass --tunnel-account {who[1]}." if who else ""
            raise UpgradeError(
                "tunnel_account_mismatch",
                f"Dev Tunnels signed in as {_describe(who)}, not GitHub account {want}, so it was signed out again "
                f"and nothing is published. In your browser, sign in to GitHub as {want}, then start the server "
                f"again.{other}",
            )
        return self._signed_in(who, want)

    def _signed_in(self, who: tuple[str, str], want: str | None) -> str:
        account = _printable(want or who[1])
        change = "" if want else " To use another GitHub account, start the server with --tunnel-account <username>."
        self.context.log(f"tunnel   Dev Tunnels is signed in as {account} (GitHub).{change}")
        return account

    # ----- the tunnel and its port --------------------------------------------------------

    def _tunnel(self) -> str:
        listed = self._json("list", "--labels", self.label)
        found = sorted(
            str(item["tunnelId"]) for item in listed.get("tunnels") or []
            if isinstance(item, dict) and _TUNNEL_ID.match(str(item.get("tunnelId") or ""))
        )
        if found:
            if len(found) > 1:
                self.context.log(f"tunnel   {len(found)} tunnels are labelled {self.label}; using {found[0]}")
            self.context.log(f"tunnel   using persistent tunnel {found[0]}")
            return found[0]
        created = self._json(
            "create", "--labels", self.label, "--description", DESCRIPTION, "--expiration", EXPIRATION,
        )
        tunnel_id = str((created.get("tunnel") or {}).get("tunnelId") or "")
        if not _TUNNEL_ID.match(tunnel_id):
            raise UpgradeError("tunnel_failed", "devtunnel create didn't return a tunnel ID.")
        self.context.log(
            f"tunnel   created persistent tunnel {tunnel_id}. Its URL stays the same as long as you use it at least "
            "once every 30 days."
        )
        return tunnel_id

    def _only_port(self, port: int) -> None:
        """Keep exactly this server's port on the tunnel, passing Host and Origin through."""
        assert self.tunnel_id is not None
        tunnel_id = self.tunnel_id
        listed = self._json("port", "list", tunnel_id).get("ports") or []
        numbers = {int(item["portNumber"]) for item in listed
                   if isinstance(item, dict) and str(item.get("portNumber", "")).isdigit()}
        for other in sorted(numbers - {port}):
            self._check("port", "delete", tunnel_id, "--port-number", str(other))
            self.context.log(f"tunnel   removed port {other} from the tunnel")
        if port in numbers:
            shown = self._json("port", "show", tunnel_id, "--port-number", str(port)).get("port") or {}
            if (shown.get("protocol"), shown.get("hostRequestHeader"), shown.get("originRequestHeader")) == (
                "http", "unchanged", "unchanged",
            ):
                return
            self._check("port", "delete", tunnel_id, "--port-number", str(port))
        self._check(
            "port", "create", tunnel_id, "--port-number", str(port), "--protocol", "http",
            "--host-header", "unchanged", "--origin-header", "unchanged",
        )

    def _allow_anonymous(self) -> None:
        assert self.tunnel_id is not None and self.port is not None
        port = str(self.port)
        entries = self._json("access", "list", self.tunnel_id, "--port-number", port).get("accessControlEntries")
        if any(_anonymous_allowed(entry) for entry in entries or []):
            self._anonymous = True
            return
        try:
            self._check("access", "create", self.tunnel_id, "--port-number", port, "--anonymous")
        except UpgradeError as error:
            raise UpgradeError(
                "tunnel_access_refused",
                f"Dev Tunnels didn't allow anonymous access to port {port}: {error.message} Your organization may "
                "block anonymous dev tunnels. Nothing is published.",
            ) from error
        self._anonymous = True


def provider(context: TunnelContext) -> DevTunnel:
    return DevTunnel(context)
