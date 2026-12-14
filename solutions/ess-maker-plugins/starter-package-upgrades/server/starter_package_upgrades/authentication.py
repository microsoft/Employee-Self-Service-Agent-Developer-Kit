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

import base64
from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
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

SIGN_IN_AGAIN = "Sign in again with connect_upgrade_account. Nothing was applied."

_memory_caches: dict[str, msal.SerializableTokenCache] = {}
_memory_lock = threading.Lock()
LOGGER = logging.getLogger(__name__)


def in_github_codespaces() -> bool:
    return os.environ.get("CODESPACES", "").strip().casefold() == "true"


def sign_in_required(message: str = SIGN_IN_AGAIN) -> UpgradeError:
    return UpgradeError("sign_in_required", message)


def scopes_for(ring: str) -> list[str]:
    return [minimal_bot_read_scope(ring), minimal_bot_scope(ring), maker_operations_read_scope(ring)]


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
        except Exception as error:
            LOGGER.info("OS credential persistence is unavailable (%s); using the documented host fallback.",
                        type(error).__name__)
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

    def public_app(self, tenant_id: str | None) -> Any:
        """The MSAL app for the ADK public client, signing in to the tenant given or the account's own."""
        tenant = str(uuid.UUID(tenant_id)) if tenant_id else "organizations"
        try:
            cache, self.storage = self._token_cache()
        except OSError as exc:
            raise UpgradeError(
                "credential_store_unavailable",
                "The sign-in cache couldn't be prepared in the plugin's private data folder. Nothing was saved.",
            ) from exc
        return msal.PublicClientApplication(
            CLIENT_ID, authority=f"https://login.microsoftonline.com/{tenant}", token_cache=cache,
        )

    def acquire(
        self, ring: str, *, tenant_id: str | None = None, account_id: str | None = None,
        account_hint: str | None = None, interactive: bool = False, switch_account: bool = False,
    ) -> Identity:
        app = self.public_app(tenant_id)
        scopes = scopes_for(ring)
        # The app's authority picks the tenant, and identity_from_result checks the token's. A cached
        # account's realm can't: it's whatever authority last stored it, such as "organizations".
        matches = [a for a in app.get_accounts() if a.get("home_account_id") == account_id] if account_id else []
        selected = matches[0] if len(matches) == 1 and not switch_account else None
        result = app.acquire_token_silent(scopes, account=selected) if selected else None
        if not result or not result.get("access_token"):
            if not interactive or self._connection_cache is not None:
                raise sign_in_required()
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


def _home_account_id(result: dict[str, Any]) -> str | None:
    """MSAL's key for the signed-in account ("uid.utid"), from the client_info Microsoft returns with the token."""
    raw = result.get("client_info")
    if not isinstance(raw, str):
        return None
    try:
        info = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    except ValueError:
        return None
    uid, utid = (info.get("uid"), info.get("utid")) if isinstance(info, dict) else (None, None)
    return f"{uid}.{utid}" if isinstance(uid, str) and isinstance(utid, str) and uid and utid else None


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
        home_account_id = _home_account_id(result)
        candidates = [a for a in app.get_accounts() if home_account_id and a.get("home_account_id") == home_account_id]
        if len(candidates) != 1:
            raise UpgradeError(
                "identity_mismatch",
                "Microsoft's sign-in response didn't match exactly one signed-in account, so the account couldn't "
                "be confirmed. Nothing was applied. A new sign-in fails the same way: report it instead of retrying.",
            )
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