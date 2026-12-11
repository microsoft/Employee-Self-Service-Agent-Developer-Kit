# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Per-connection Microsoft sign-in for serve mode.

The server has no sign-in of its own: anyone with its URL can open an MCP
connection. Each connection signs in to Microsoft separately with a device code
and keeps its tokens and its selected account, environment and agent in
memory. A connection can therefore act only as the account that signed in on
it, and nothing here is ever written to disk.
"""

from __future__ import annotations

from collections import deque
import hashlib
from pathlib import Path
import threading
import time
from typing import Any, Callable

import msal

from starter_package_upgrades.authentication import (
    STORAGE_CONNECTION, Authenticator, Identity, identity_from_result, scopes_for,
)
from starter_package_upgrades.client import RING_CONFIG
from starter_package_upgrades.connection import ConnectionManager, MemoryConnectionState, _guid
from starter_package_upgrades.errors import UpgradeError

IDLE_SECONDS = 30 * 60
MAX_AGE_SECONDS = 8 * 60 * 60
MAX_CONNECTIONS = 10
MAX_DEVICE_SIGN_INS = 5
DEVICE_STARTS_PER_MINUTE = 10
VERIFICATION_URI = "https://microsoft.com/devicelogin"
NEW_CODE = "Call connect_upgrade_account for a new code. Nothing was applied."
# Microsoft refused the app, not the sign-in: another code fails the same way.
APP_REFUSED = frozenset({"invalid_client", "unauthorized_client"})


def connection_key(session_id: str) -> str:
    """A stable, non-secret name for an MCP session. The session ID itself is never stored or logged."""
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]


def label(key: str) -> str:
    return f"c:{key[:8]}"


class DeviceSignIn:
    """One device-code sign-in. A background thread polls Microsoft until the maker finishes or the code expires."""

    def __init__(
        self, app: Any, flow: dict[str, Any], *, ring: str, tenant_id: str | None, account: str | None,
        cache: Any, now: float,
    ) -> None:
        self.app = app
        self.flow = flow
        self.ring = ring
        self.tenant_id = tenant_id
        self.account = account
        self.cache = cache
        self.code = str(flow["user_code"])
        uri = str(flow.get("verification_uri") or "")
        self.uri = uri if uri.startswith("https://") else VERIFICATION_URI
        expires_at = flow.get("expires_at")
        self.expires_at = float(expires_at) if isinstance(expires_at, (int, float)) else now + 900
        self.result: dict[str, Any] | None = None
        self.done = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._poll, name="device-sign-in", daemon=True).start()

    def _poll(self) -> None:
        try:
            self.result = self.app.acquire_token_by_device_flow(self.flow)
        except Exception:
            self.result = {"error": "sign_in_failed"}
        finally:
            self.done.set()

    def cancel(self) -> None:
        # MSAL stops polling once the flow's expires_at is in the past.
        self.flow["expires_at"] = 0

    def matches(self, ring: str, tenant_id: str | None) -> bool:
        return self.ring == ring and (tenant_id is None or tenant_id == self.tenant_id)

    def public(self) -> dict[str, Any]:
        return {
            "verificationUri": self.uri, "userCode": self.code,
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
        self.sign_in: DeviceSignIn | None = None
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
        clock: Callable[[], float] = time.time,
        app_factory: Callable[[str | None, Any], Any] | None = None,
        manager_factory: Callable[..., Any] = _default_manager,
        on_end: Callable[[str], None] | None = None,
    ) -> None:
        self.root = root
        self.allowed_accounts = frozenset(account.casefold() for account in allowed_accounts)
        self.allowed_tenants = frozenset(tenant.casefold() for tenant in allowed_tenants)
        self.sign_in_wait = sign_in_wait
        self._log = log
        self._clock = clock
        self._app_factory = app_factory or self._public_app
        self._manager_factory = manager_factory
        self._on_end = on_end
        self._connections: dict[str, RemoteConnection] = {}
        self._starts: deque[float] = deque()
        self._lock = threading.Lock()

    def _public_app(self, tenant_id: str | None, cache: Any) -> Any:
        return Authenticator(self.root, cache=cache).public_app(tenant_id)[0]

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
                connection.sign_in.cancel()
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
        result = {**connection.manager().status(), "mode": "remote", "credentialStorage": STORAGE_CONNECTION}
        pending = connection.sign_in
        if pending is not None and not pending.done.is_set():
            result["signIn"] = {"status": "pending", **pending.public()}
        elif pending is not None:
            result["signIn"] = {"status": "finished", "next": "Call connect_upgrade_account to complete the sign-in."}
        return result

    def connect(
        self, connection: RemoteConnection, *, ring: str = "prod", tenant_id: str | None = None,
        account: str | None = None, switch_account: bool = False,
    ) -> dict[str, Any]:
        """Start, continue or finish this connection's device sign-in. Never blocks past sign_in_wait."""
        if ring not in RING_CONFIG:
            raise UpgradeError("invalid_selection", "Choose prod, preprod or test.")
        tenant = _guid(tenant_id, "Tenant") if tenant_id else None
        with connection.lock:
            pending = connection.sign_in
            if pending is not None and not pending.matches(ring, tenant):
                pending.cancel()
                connection.sign_in = pending = None
            if pending is None:
                if not switch_account and connection.manager().signed_in_as(
                    ring=ring, tenant_id=tenant, account=account,
                ):
                    return self.status(connection)
                return self._pending(self._start(connection, ring=ring, tenant_id=tenant, account=account))
        if not pending.done.wait(self.sign_in_wait):
            return self._pending(pending)
        with connection.lock:
            if connection.sign_in is not pending:
                # Another call already finished or replaced this sign-in.
                return self.status(connection)
            connection.sign_in = None
            return self._finish(connection, pending)

    def _start(
        self, connection: RemoteConnection, *, ring: str, tenant_id: str | None, account: str | None,
    ) -> DeviceSignIn:
        now = self._clock()
        with self._lock:
            while self._starts and now - self._starts[0] > 60:
                self._starts.popleft()
            active = sum(
                1 for other in self._connections.values()
                if other.sign_in is not None and not other.sign_in.done.is_set()
            )
            if len(self._starts) >= DEVICE_STARTS_PER_MINUTE or active >= MAX_DEVICE_SIGN_INS:
                raise UpgradeError(
                    "rate_limited", "Too many sign-ins were started on this server. Try again in a minute. "
                    "Nothing was applied.", retryable=True,
                )
            self._starts.append(now)
        cache = msal.SerializableTokenCache()
        app = self._app_factory(tenant_id, cache)
        flow = app.initiate_device_flow(scopes=scopes_for(ring))
        if not isinstance(flow, dict) or "user_code" not in flow:
            error = str((flow or {}).get("error") or "unknown")[:64] if isinstance(flow, dict) else "unknown"
            self._log(f"signin   device code refused ({error})  {label(connection.key)}")
            raise UpgradeError(
                "device_code_unavailable",
                "Microsoft didn't offer a device code for this sign-in. Your organization may block device-code "
                "sign-in; ask your administrator. Nothing was applied.",
                details={"error": error},
            )
        pending = DeviceSignIn(app, flow, ring=ring, tenant_id=tenant_id, account=account, cache=cache, now=now)
        connection.sign_in = pending
        pending.start()
        self._log(f"signin   pending  {label(connection.key)}")
        return pending

    def _finish(self, connection: RemoteConnection, pending: DeviceSignIn) -> dict[str, Any]:
        result = pending.result or {}
        tag = label(connection.key)
        if not isinstance(result.get("access_token"), str):
            error = str(result.get("error") or "")
            codes = result.get("error_codes")
            aadsts = f"AADSTS{codes[0]}" if isinstance(codes, list) and codes and isinstance(codes[0], int) else ""
            self._log(f"signin   not completed ({' '.join(filter(None, (error[:64] or 'unknown', aadsts)))})  {tag}")
            if error in APP_REFUSED:
                raise UpgradeError(
                    "device_code_unavailable",
                    f"Microsoft accepted the sign-in but won't issue this app a token through a device code "
                    f"({aadsts or error}). A new code fails the same way: the app's registration must allow public "
                    "client flows. Nothing was applied.",
                    details={"error": error, **({"aadsts": aadsts} if aadsts else {})},
                )
            if error == "authorization_declined":
                raise UpgradeError("sign_in_required", f"The sign-in was declined. {NEW_CODE}")
            if error == "expired_token" or self._clock() >= pending.expires_at:
                raise UpgradeError("sign_in_required", f"The sign-in code expired before sign-in finished. {NEW_CODE}")
            raise UpgradeError("sign_in_required", f"Sign-in wasn't completed. {NEW_CODE}")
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
        connection.cache = pending.cache
        status = connection.manager().adopt_identity(identity, pending.ring)
        self._log(f"signin   {identity.account} (tenant {identity.tenant_id[:8]}…)  {tag}")
        return {**status, "mode": "remote", "credentialStorage": STORAGE_CONNECTION}

    def _allowed(self, identity: Identity) -> bool:
        return (not self.allowed_accounts or identity.account.casefold() in self.allowed_accounts) and (
            not self.allowed_tenants or identity.tenant_id.casefold() in self.allowed_tenants
        )

    @staticmethod
    def _pending(pending: DeviceSignIn) -> dict[str, Any]:
        until = time.strftime("%H:%M UTC", time.gmtime(pending.expires_at))
        return {
            "status": "sign_in_pending",
            "pending": True,
            **pending.public(),
            "message": (
                f"To sign in, open {pending.uri} in your browser, enter the code {pending.code} and sign in with "
                f"your work account. Then tell me you're done. The code works until {until}. "
                "Only enter a code you asked for yourself."
            ),
        }
