# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Delegated sign-in with a plugin-owned MSAL cache.

The OS credential store is always preferred. Without one, GitHub Codespaces
uses an owner-only file in the single-user container; every other host keeps
tokens in process memory only.

In remote (serve) mode each MCP connection gets its own in-memory cache and
signs in in the maker's browser (see ``remote/connections.py``); nothing is saved.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import sys
import threading
from typing import Any
import uuid

import msal
from msal_extensions import FilePersistence, PersistedTokenCache, build_encrypted_persistence

from starter_package_upgrades.client import (
    CLIENT_ID, maker_operations_read_scope, minimal_bot_read_scope, minimal_bot_scope, tenant_id_from_access_token,
)
from starter_package_upgrades.errors import UpgradeError


@dataclass(frozen=True)
class Identity:
    token: str = field(repr=False)
    tenant_id: str
    account_id: str
    account: str

    def public(self) -> dict[str, str]:
        return {"tenantId": self.tenant_id, "accountId": self.account_id, "account": self.account}


STORAGE_OS = "os-credential-store"
STORAGE_CODESPACES_FILE = "codespaces-owner-only-file"
STORAGE_MEMORY = "memory"
STORAGE_CONNECTION = "memory, this connection only"
CODESPACES_TOKEN_FILE = "tokens.codespaces.json"

SIGN_IN_FLOWS = ("browser", "device-code")
SIGN_IN_AGAIN = "Sign in again with connect_upgrade_account. Nothing was applied."

_memory_caches: dict[str, msal.SerializableTokenCache] = {}
_memory_lock = threading.Lock()


def in_github_codespaces() -> bool:
    return os.environ.get("CODESPACES", "").strip().casefold() == "true"


def sign_in_required(message: str = SIGN_IN_AGAIN) -> UpgradeError:
    return UpgradeError("sign_in_required", message)


def scopes_for(ring: str) -> list[str]:
    return [minimal_bot_read_scope(ring), minimal_bot_scope(ring), maker_operations_read_scope(ring)]


def _device_code_sign_in(app: Any, scopes: list[str]) -> dict[str, Any] | None:
    flow = app.initiate_device_flow(scopes=scopes)
    if "user_code" not in flow:
        raise UpgradeError(
            "sign_in_required",
            "Device code sign-in isn't available for this account or tenant. Use the browser sign-in instead.",
        )
    print(flow["message"], file=sys.stderr, flush=True)
    return app.acquire_token_by_device_flow(flow)


class _OwnerOnlyFilePersistence(FilePersistence):
    def save(self, content: str) -> None:
        super().save(content)
        os.chmod(self.get_location(), 0o600)


class Authenticator:
    """Silent and interactive sign-in against one token cache.

    ``cache`` gives a remote connection its own in-memory cache; such an
    authenticator never opens a sign-in prompt.
    """

    def __init__(self, root: Path, *, cache: Any = None) -> None:
        self.root = root
        self.storage: str | None = None
        self._connection_cache = cache

    def _token_cache(self) -> tuple[Any, str]:
        if self._connection_cache is not None:
            return self._connection_cache, STORAGE_CONNECTION
        try:
            return PersistedTokenCache(build_encrypted_persistence(str(self.root / "tokens.bin"))), STORAGE_OS
        except Exception:
            pass
        if in_github_codespaces():
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(self.root, 0o700)
            path = self.root / CODESPACES_TOKEN_FILE
            if path.exists():
                os.chmod(path, 0o600)
            return PersistedTokenCache(_OwnerOnlyFilePersistence(str(path))), STORAGE_CODESPACES_FILE
        key = os.path.normcase(str(self.root.resolve()))
        with _memory_lock:
            return _memory_caches.setdefault(key, msal.SerializableTokenCache()), STORAGE_MEMORY

    def public_app(self, tenant_id: str | None) -> tuple[Any, str]:
        """The MSAL app for the ADK public client and the authority tenant it uses."""
        tenant = str(uuid.UUID(tenant_id)) if tenant_id else "organizations"
        try:
            cache, self.storage = self._token_cache()
        except OSError as exc:
            raise UpgradeError(
                "credential_store_unavailable",
                "The sign-in cache couldn't be prepared in the plugin's private data folder. Nothing was saved.",
            ) from exc
        app = msal.PublicClientApplication(
            CLIENT_ID, authority=f"https://login.microsoftonline.com/{tenant}", token_cache=cache,
        )
        return app, tenant

    def acquire(
        self, ring: str, *, tenant_id: str | None = None, account_id: str | None = None,
        account_hint: str | None = None, interactive: bool = False, switch_account: bool = False,
        flow: str = "browser",
    ) -> Identity:
        if flow not in SIGN_IN_FLOWS:
            raise UpgradeError("invalid_selection", "Choose the browser or device-code sign-in.")
        app, tenant = self.public_app(tenant_id)
        scopes = scopes_for(ring)
        accounts = app.get_accounts()
        matches = [
            a for a in accounts if a.get("home_account_id") == account_id
            and (not tenant_id or a.get("realm", "").casefold() == tenant.casefold())
        ] if account_id else []
        selected = matches[0] if len(matches) == 1 and not switch_account else None
        result = app.acquire_token_silent(scopes, account=selected) if selected else None
        if not result or not result.get("access_token"):
            if not interactive or self._connection_cache is not None:
                raise sign_in_required()
            if flow == "device-code":
                result = _device_code_sign_in(app, scopes)
            else:
                options: dict[str, Any] = {"scopes": scopes, "timeout": 180}
                if account_hint and not switch_account:
                    options["login_hint"] = account_hint
                else:
                    options["prompt"] = "select_account"
                result = app.acquire_token_interactive(**options)
            selected = None
        return identity_from_result(
            app, result, tenant_id=tenant_id, selected=selected, account_id=None if switch_account else account_id,
            account_hint=account_hint,
        )


def identity_from_result(
    app: Any, result: dict[str, Any] | None, *, tenant_id: str | None = None, selected: dict[str, Any] | None = None,
    account_id: str | None = None, account_hint: str | None = None,
) -> Identity:
    """Check a token result against the requested tenant and account and name the signed-in identity."""
    if not result or not isinstance(result.get("access_token"), str):
        raise UpgradeError(
            "sign_in_required",
            "Sign-in wasn't completed. Connect again and finish the Microsoft sign-in and consent prompts.",
        )
    token = result["access_token"]
    actual_tenant = tenant_id_from_access_token(token)
    if tenant_id and actual_tenant.casefold() != str(uuid.UUID(tenant_id)).casefold():
        raise UpgradeError("identity_mismatch", "Sign-in returned a different tenant. Select the intended tenant.")
    if selected is None:
        claims = result.get("id_token_claims") or {}
        candidates = [
            a for a in app.get_accounts()
            if a.get("local_account_id") == claims.get("oid")
            and a.get("realm", "").casefold() == actual_tenant.casefold()
        ]
        if len(candidates) != 1:
            raise UpgradeError("identity_mismatch", "The signed-in account could not be identified unambiguously.")
        selected = candidates[0]
    actual_id = selected.get("home_account_id")
    name = selected.get("username")
    if not actual_id or not name:
        raise UpgradeError("identity_mismatch", "Sign-in did not return a usable account identity.")
    if (account_id and actual_id != account_id) or (
        account_hint and name.casefold() != account_hint.strip().casefold()
    ):
        raise UpgradeError("identity_mismatch", "A different account signed in. Reconnect with the intended account.")
    return Identity(token, actual_tenant, actual_id, name)