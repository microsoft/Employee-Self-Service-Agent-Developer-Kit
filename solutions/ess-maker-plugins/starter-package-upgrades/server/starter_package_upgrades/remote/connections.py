# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Per-connection Microsoft sign-in for serve mode.

The server has no sign-in of its own: anyone with its URL can open an MCP
connection. Each connection signs in to Microsoft separately in the maker's
browser and keeps its tokens and its selected account, environment and agent in
memory. A connection can therefore act only as the account that signed in on
it, and nothing here is ever written to disk.

Microsoft hands each sign-in back to ``http://localhost:<sign-in port>``, the
ADK app's registered redirect for public clients. That address reaches this
server only from a browser on the computer that runs it, or from a computer
that forwards the port into the codespace that runs it, so only the server's
owner can finish a sign-in. The PKCE verifier never leaves the
server, and the link's ``state`` ties the returned code to the connection that
asked for it.
"""

from __future__ import annotations

from collections import deque
import hashlib
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Mapping

import msal

from starter_package_upgrades.authentication import (
    STORAGE_CONNECTION, Authenticator, Identity, identity_from_result, scopes_for,
)
from starter_package_upgrades.client import RING_CONFIG
from starter_package_upgrades.connection import ConnectionManager, MemoryConnectionState, _guid
from starter_package_upgrades.errors import UpgradeError
from starter_package_upgrades.remote.codespaces import forward_command
from starter_package_upgrades.remote.settings import DEFAULT_SIGN_IN_PORT

IDLE_SECONDS = 30 * 60
MAX_AGE_SECONDS = 8 * 60 * 60
MAX_CONNECTIONS = 10
MAX_WAITING_SIGN_INS = 5
SIGN_IN_STARTS_PER_MINUTE = 10
SIGN_IN_SECONDS = 10 * 60
NEW_LINK = "Call connect_upgrade_account for a new sign-in link. Nothing was applied."
# Microsoft refused the app, not the sign-in: another link fails the same way.
APP_REFUSED = frozenset({"invalid_client", "unauthorized_client"})
_AADSTS = re.compile(r"\bAADSTS(\d{4,7})\b")


def _aadsts(result: Mapping[str, Any]) -> str:
    """Microsoft's error number, from a token error or an error the browser handed back."""
    codes = result.get("error_codes")
    if isinstance(codes, list) and codes and isinstance(codes[0], int):
        return f"AADSTS{codes[0]}"
    match = _AADSTS.search(str(result.get("error_description") or ""))
    return f"AADSTS{match.group(1)}" if match else ""


def connection_key(session_id: str) -> str:
    """A stable, non-secret name for an MCP session. The session ID itself is never stored or logged."""
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]


def label(key: str) -> str:
    return f"c:{key[:8]}"


class BrowserSignIn:
    """One browser sign-in, waiting for Microsoft to hand its code back through the sign-in port."""

    def __init__(
        self, app: Any, flow: dict[str, Any], *, ring: str, tenant_id: str | None, account: str | None,
        cache: Any, port: int, now: float,
    ) -> None:
        self.app = app
        self.flow = flow
        self.ring = ring
        self.tenant_id = tenant_id
        self.account = account
        self.cache = cache
        self.port = port
        self.state = str(flow["state"])
        self.url = str(flow["auth_uri"])
        self.expires_at = now + SIGN_IN_SECONDS
        self.error: UpgradeError | None = None
        self.done = threading.Event()

    def redeem(self, response: dict[str, str]) -> dict[str, Any]:
        """Redeem the code Microsoft handed back. MSAL checks the state and sends the PKCE verifier."""
        try:
            return self.app.acquire_token_by_auth_code_flow(self.flow, response)
        except Exception:
            return {"error": "sign_in_failed"}

    def expired(self, now: float) -> bool:
        return not self.done.is_set() and now >= self.expires_at

    def matches(self, ring: str, tenant_id: str | None, account: str | None) -> bool:
        return (
            self.ring == ring and (tenant_id is None or tenant_id == self.tenant_id)
            and (not account or account.strip().casefold() == (self.account or "").strip().casefold())
        )

    def public(self) -> dict[str, Any]:
        return {
            "signInUrl": self.url, "signInPort": self.port,
            "expiresAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.expires_at)),
        }


class RemoteConnection:
    def __init__(self, key: str, root: Path, *, now: float, manager_factory: Callable[..., Any]) -> None:
        self.key = key
        self.root = root
        self.created = now
        self.last_used = now
        self.state = MemoryConnectionState()
        self.cache: Any = msal.SerializableTokenCache()
        self.sign_in: BrowserSignIn | None = None
        self.lock = threading.Lock()
        self._manager_factory = manager_factory

    def manager(self) -> ConnectionManager:
        return self._manager_factory(self.root, Authenticator(self.root, cache=self.cache), self.state)


def _default_manager(root: Path, auth: Authenticator, state: MemoryConnectionState) -> ConnectionManager:
    return ConnectionManager(root, auth=auth, state=state)


class ConnectionRegistry:
    def __init__(
        self,
        root: Path,
        *,
        log: Callable[[str], None] = lambda _line: None,
        allowed_accounts: tuple[str, ...] = (),
        allowed_tenants: tuple[str, ...] = (),
        sign_in_wait: float = 20.0,
        sign_in_port: int = DEFAULT_SIGN_IN_PORT,
        codespace_name: str | None = None,
        in_codespace: bool = True,
        clock: Callable[[], float] = time.time,
        app_factory: Callable[[str | None, Any], Any] | None = None,
        manager_factory: Callable[..., Any] = _default_manager,
        on_end: Callable[[str], None] | None = None,
    ) -> None:
        self.root = root
        self.allowed_accounts = frozenset(account.casefold() for account in allowed_accounts)
        self.allowed_tenants = frozenset(tenant.casefold() for tenant in allowed_tenants)
        self.sign_in_wait = sign_in_wait
        self.sign_in_port = sign_in_port
        self.codespace_name = codespace_name
        self.in_codespace = in_codespace
        self._log = log
        self._clock = clock
        self._app_factory = app_factory or self._public_app
        self._manager_factory = manager_factory
        self._on_end = on_end
        self._connections: dict[str, RemoteConnection] = {}
        # Waiting sign-ins by their link's state, so the sign-in port can find the connection that asked.
        self._sign_ins: dict[str, tuple[str, BrowserSignIn]] = {}
        self._starts: deque[float] = deque()
        self._lock = threading.Lock()

    def _public_app(self, tenant_id: str | None, cache: Any) -> Any:
        return Authenticator(self.root, cache=cache).public_app(tenant_id)

    @property
    def open_count(self) -> int:
        with self._lock:
            return len(self._connections)

    # ----- lifecycle --------------------------------------------------------

    def get(self, session_id: str) -> RemoteConnection:
        self.prune()
        key = connection_key(session_id)
        now = self._clock()
        with self._lock:
            connection = self._connections.get(key)
            opened = connection is None
            if connection is None:
                connection = RemoteConnection(key, self.root, now=now, manager_factory=self._manager_factory)
                self._connections[key] = connection
            connection.last_used = now
        if opened:
            self._log(f"session  opened  {label(key)}")
        return connection

    def touch(self, session_id: str) -> None:
        with self._lock:
            connection = self._connections.get(connection_key(session_id))
            if connection is not None:
                connection.last_used = self._clock()

    def label_for(self, session_id: str) -> str:
        return label(connection_key(session_id))

    def end(self, session_id: str, reason: str = "closed") -> None:
        with self._lock:
            connection = self._connections.pop(connection_key(session_id), None)
        if connection is not None:
            self._close(connection, reason)

    def prune(self) -> None:
        now = self._clock()
        with self._lock:
            stale = [
                (key, "idle" if now - connection.last_used > IDLE_SECONDS else "8-hour limit")
                for key, connection in self._connections.items()
                if now - connection.last_used > IDLE_SECONDS or now - connection.created > MAX_AGE_SECONDS
            ]
            ended = [(self._connections.pop(key), reason) for key, reason in stale]
            for state in [state for state, (_key, pending) in self._sign_ins.items() if pending.expired(now)]:
                del self._sign_ins[state]
        for connection, reason in ended:
            self._close(connection, reason)

    def close_all(self) -> None:
        with self._lock:
            ended = list(self._connections.values())
            self._connections.clear()
        for connection in ended:
            self._close(connection, "server stopped")

    def _close(self, connection: RemoteConnection, reason: str) -> None:
        with connection.lock:
            if connection.sign_in is not None:
                self._discard(connection.sign_in)
                connection.sign_in = None
            connection.cache = msal.SerializableTokenCache()
            connection.state = MemoryConnectionState()
        if self._on_end is not None:
            try:
                self._on_end(connection.key)
            except Exception as error:
                self._log(f"session  cleanup failed ({type(error).__name__})  {label(connection.key)}")
        self._log(f"session  ended ({reason})  {label(connection.key)}")

    # ----- sign-in ----------------------------------------------------------

    def status(self, connection: RemoteConnection) -> dict[str, Any]:
        with connection.lock:
            return self._status(connection)

    def _status(self, connection: RemoteConnection) -> dict[str, Any]:
        """Collect a browser outcome once, without starting a sign-in or changing the account."""
        result = {**connection.manager().status(), "mode": "remote", "credentialStorage": STORAGE_CONNECTION}
        pending = connection.sign_in
        if pending is None:
            return result
        if not pending.done.is_set():
            self._expire(connection, pending)
            result["signIn"] = {**self._pending(pending, waited=True), "status": "pending"}
            return result
        connection.sign_in = None
        if pending.error is not None:
            raise pending.error
        return result

    def connect(
        self, connection: RemoteConnection, *, ring: str = "prod", tenant_id: str | None = None,
        account: str | None = None, switch_account: bool = False,
    ) -> dict[str, Any]:
        """Return a sign-in link or its outcome. Only the browser callback can change the signed-in identity."""
        if ring not in RING_CONFIG:
            raise UpgradeError("invalid_selection", "Choose prod, preprod or test.")
        tenant = _guid(tenant_id, "Tenant") if tenant_id else None
        with connection.lock:
            pending = connection.sign_in
            if pending is not None and not pending.matches(ring, tenant, account):
                self._discard(pending)
                connection.sign_in = pending = None
            if pending is None:
                if not switch_account and connection.manager().signed_in_as(
                    ring=ring, tenant_id=tenant, account=account,
                ):
                    return self._status(connection)
                return self._pending(self._start(connection, ring=ring, tenant_id=tenant, account=account))
            self._expire(connection, pending)
        pending.done.wait(self.sign_in_wait)
        with connection.lock:
            if connection.sign_in is pending and not pending.done.is_set():
                self._expire(connection, pending)
                return self._pending(pending, waited=True)
            return self._status(connection)

    def complete(self, response: Mapping[str, str]) -> str:
        """Hand a sign-in Microsoft returned through the sign-in port to the connection that started it.

        Returns finished, failed, expired or unknown. A link's state works once.
        """
        state = response.get("state")
        with self._lock:
            entry = self._sign_ins.pop(state, None) if isinstance(state, str) and state else None
            connection = self._connections.get(entry[0]) if entry else None
        if entry is None or connection is None:
            self._log("signin   refused a response no sign-in is waiting for")
            return "unknown"
        key, pending = entry
        if pending.expired(self._clock()):
            self._log(f"signin   link expired  {label(key)}")
            return "expired"
        result = pending.redeem(dict(response))
        self._log(f"signin   returned from the browser  {label(key)}")
        with connection.lock:
            # Redemption can outlast a cancelled link or a closed MCP session.
            if connection.sign_in is not pending:
                return "unknown"
            if pending.expired(self._clock()):
                self._log(f"signin   link expired  {label(key)}")
                return "expired"
            try:
                self._finish(connection, pending, result)
            except UpgradeError as error:
                pending.error = error.with_traceback(None)
                return "failed"
            except Exception as error:
                self._log(f"signin   failed to verify browser response ({type(error).__name__})  {label(key)}")
                pending.error = UpgradeError("sign_in_required", f"Couldn't verify the Microsoft sign-in. {NEW_LINK}")
                return "failed"
            finally:
                pending.app = pending.cache = None
                pending.done.set()
        return "finished"

    def _discard(self, pending: BrowserSignIn) -> None:
        with self._lock:
            self._sign_ins.pop(pending.state, None)

    def _expire(self, connection: RemoteConnection, pending: BrowserSignIn) -> None:
        if pending.expired(self._clock()):
            self._discard(pending)
            connection.sign_in = None
            self._log(f"signin   link expired  {label(connection.key)}")
            raise UpgradeError("sign_in_required", f"The sign-in link expired before sign-in finished. {NEW_LINK}")

    def _start(
        self, connection: RemoteConnection, *, ring: str, tenant_id: str | None, account: str | None,
    ) -> BrowserSignIn:
        now = self._clock()
        with self._lock:
            while self._starts and now - self._starts[0] > 60:
                self._starts.popleft()
            waiting = sum(1 for _key, other in self._sign_ins.values() if not other.expired(now))
            if len(self._starts) >= SIGN_IN_STARTS_PER_MINUTE or waiting >= MAX_WAITING_SIGN_INS:
                raise UpgradeError(
                    "rate_limited", "Too many sign-ins were started on this server. Try again in a minute. "
                    "Nothing was applied.", retryable=True,
                )
            self._starts.append(now)
        cache = msal.SerializableTokenCache()
        app = self._app_factory(tenant_id, cache)
        options: dict[str, Any] = {"prompt": "select_account"}
        if account:
            options["login_hint"] = account
        flow = app.initiate_auth_code_flow(
            scopes_for(ring), redirect_uri=f"http://localhost:{self.sign_in_port}", response_mode="form_post",
            **options,
        )
        pending = BrowserSignIn(
            app, flow, ring=ring, tenant_id=tenant_id, account=account, cache=cache, port=self.sign_in_port, now=now,
        )
        with self._lock:
            self._sign_ins[pending.state] = (connection.key, pending)
        connection.sign_in = pending
        self._log(f"signin   pending  {label(connection.key)}")
        return pending

    def _finish(self, connection: RemoteConnection, pending: BrowserSignIn, result: dict[str, Any]) -> None:
        tag = label(connection.key)
        if not isinstance(result.get("access_token"), str):
            error = str(result.get("error") or "")[:64] or "unknown"
            aadsts = _aadsts(result)
            details = {"error": error, **({"aadsts": aadsts} if aadsts else {})}
            self._log(f"signin   not completed ({' '.join(filter(None, (error, aadsts)))})  {tag}")
            if error in APP_REFUSED:
                raise UpgradeError(
                    "sign_in_unavailable",
                    f"Microsoft accepted the sign-in but won't issue this app a token ({aadsts or error}). A new "
                    "link fails the same way: the sign-in app's registration has to change. Nothing was applied.",
                    details=details,
                )
            if error == "access_denied":
                raise UpgradeError(
                    "sign_in_required", f"The sign-in was cancelled or consent was declined. {NEW_LINK}", details=details,
                )
            raise UpgradeError(
                "sign_in_required", f"Sign-in wasn't completed ({aadsts or error}). {NEW_LINK}", details=details,
            )
        try:
            identity = identity_from_result(
                pending.app, result, tenant_id=pending.tenant_id, account_hint=pending.account,
            )
        except UpgradeError as error:
            self._log(f"signin   rejected ({error.code})  {tag}")
            raise
        if not self._allowed(identity):
            self._log(f"signin   rejected: {identity.account} isn't on this server's list  {tag}")
            raise UpgradeError(
                "account_not_allowed",
                "This server only accepts the Microsoft accounts its owner listed when starting it. "
                "Nothing was applied.",
            )
        connection.manager().adopt_identity(identity, pending.ring)
        connection.cache = pending.cache
        self._log(f"signin   {identity.account} (tenant {identity.tenant_id[:8]}…)  {tag}")

    def _allowed(self, identity: Identity) -> bool:
        return (not self.allowed_accounts or identity.account.casefold() in self.allowed_accounts) and (
            not self.allowed_tenants or identity.tenant_id.casefold() in self.allowed_tenants
        )

    def _pending(self, pending: BrowserSignIn, *, waited: bool = False) -> dict[str, Any]:
        until = time.strftime("%H:%M UTC", time.gmtime(pending.expires_at))
        port = pending.port
        if self.in_codespace:
            still = (
                "Microsoft hasn't handed the sign-in back yet. If your browser couldn't reach localhost after you "
                "signed in, the sign-in port isn't forwarded: forward it as described below, then open the link "
                "again. "
            )
            where = (
                f"Microsoft hands the sign-in back to http://localhost:{port} on your computer, so that port must "
                f"reach your codespace: keep VS Code desktop connected to the codespace, or first run "
                f"`{forward_command(port, self.codespace_name)}` on your computer. "
            )
        else:
            still = (
                "Microsoft hasn't handed the sign-in back yet. If your browser couldn't reach localhost after you "
                "signed in, it isn't on the computer that runs the server: open the link there. "
            )
            where = (
                f"Open it on the computer that runs the server: Microsoft hands the sign-in back to "
                f"http://localhost:{port} there. "
            )
        return {
            "status": "sign_in_pending",
            "pending": True,
            **pending.public(),
            "message": (
                f"{still if waited else ''}To sign in, open this link in your browser and sign in with your work "
                f"account:\n{pending.url}\n"
                f"Then tell me you're done. {where}"
                f"The link works until {until}. Only open a sign-in link you asked for yourself."
            ),
        }
