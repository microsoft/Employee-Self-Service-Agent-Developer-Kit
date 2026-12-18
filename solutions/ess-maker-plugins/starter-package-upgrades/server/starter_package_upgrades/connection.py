# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Explicit account -> environment -> agent selection, with live target verification."""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import threading
from typing import Any, Iterator
import uuid

from starter_package_upgrades.authentication import STORAGE_MEMORY, Authenticator, Identity
from starter_package_upgrades.client import (
    AgentBuilderClient, DEFAULT_API_VERSION, RING_CONFIG, derive_environment_host, list_environments,
)
from starter_package_upgrades.errors import UpgradeError


def _guid(value: Any, label: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError as exc:
        raise UpgradeError("invalid_selection", f"{label} must be an ID returned by discovery.") from exc


def _dev(card: dict[str, Any]) -> bool:
    realm = card.get("realm")
    return (type(realm) is int and realm == 0) or (isinstance(realm, str) and realm.casefold() == "dev")


def validate_agent(client: Any, agent_id: str, expected_schema: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    card = client.get_agent(agent_id)
    if _guid(card.get("botId"), "Agent") != agent_id:
        raise UpgradeError("target_changed", "The service returned a different agent. Select the agent again.")
    if not _dev(card):
        raise UpgradeError("unsupported_agent", "Select an ALM-enrolled Dev agent. Test and Production are not upgraded here.")
    components = client.fetch_components(agent_id)
    bot = components.get("bot")
    if not isinstance(bot, dict) or _guid(bot.get("cdsBotId") or bot.get("componentIdUnique"), "Component agent") != agent_id:
        raise UpgradeError("target_changed", "The components belong to a different agent. Select the agent again.")
    schema = bot.get("schemaName")
    if not isinstance(schema, str) or not schema.strip() or (
        expected_schema and expected_schema.casefold() != schema.casefold()
    ):
        raise UpgradeError("target_changed", "The agent schema could not be verified. Select the agent again.")
    return {"id": agent_id, "name": card.get("fullBotName") or schema, "schemaName": schema, "realm": "dev"}, components


class SqliteConnectionState:
    """Local mode: one saved connection row in the plugin's private data folder."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.path = root / "connection.sqlite3"

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.execute("CREATE TABLE IF NOT EXISTS connection (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL)")
            with db:
                yield db
        finally:
            db.close()

    def load(self) -> dict[str, Any]:
        try:
            with self._db() as db:
                row = db.execute("SELECT payload FROM connection WHERE id=1").fetchone()
            state = json.loads(row[0]) if row else {}
            if not isinstance(state, dict):
                raise ValueError("Connection state must be an object.")
            return state
        except (OSError, sqlite3.Error, ValueError) as exc:
            raise UpgradeError("storage_unavailable", "The saved connection could not be read.") from exc

    def save(self, state: dict[str, Any], previous: dict[str, Any]) -> None:
        try:
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT payload FROM connection WHERE id=1").fetchone()
                current = json.loads(row[0]) if row else {}
                if current.get("revision") != previous.get("revision"):
                    raise UpgradeError("target_changed", "Another window changed the connection. Read the connection again.")
                state["revision"] = uuid.uuid4().hex
                db.execute("INSERT OR REPLACE INTO connection VALUES (1, ?)", (json.dumps(state, allow_nan=False),))
        except (OSError, sqlite3.Error, ValueError) as exc:
            raise UpgradeError("storage_unavailable", "The connection could not be saved.") from exc


class MemoryConnectionState:
    """Remote mode: one MCP connection's selection, kept in memory with the same revision check."""

    def __init__(self) -> None:
        self._text = "{}"
        self._lock = threading.Lock()

    def load(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(self._text)

    def save(self, state: dict[str, Any], previous: dict[str, Any]) -> None:
        with self._lock:
            if json.loads(self._text).get("revision") != previous.get("revision"):
                raise UpgradeError("target_changed", "The connection changed during this step. Read the connection again.")
            state["revision"] = uuid.uuid4().hex
            self._text = json.dumps(state, allow_nan=False)


class ConnectionManager:
    def __init__(
        self, root: Path, *, auth: Any = None, api: Any = None, environments: Any = None, state: Any = None,
    ) -> None:
        self.root = root
        self.path = root / "connection.sqlite3"
        self.auth = auth or Authenticator(root)
        self.api = api or AgentBuilderClient
        self.environments = environments or list_environments
        self.state = state or SqliteConnectionState(root)

    def _load(self) -> dict[str, Any]:
        return self.state.load()

    def _save(self, state: dict[str, Any], previous: dict[str, Any]) -> None:
        self.state.save(state, previous)

    def status(self) -> dict[str, Any]:
        state = self._load()
        return {
            "status": "agent_selected" if state.get("agent") else "environment_selected" if state.get("environment")
            else "signed_in" if state.get("identity") else "not_connected",
            "identity": state.get("identity"), "ring": state.get("ring"),
            "environment": state.get("environment"), "agent": state.get("agent"),
        }

    def sign_in(self, *, ring: str = "prod", tenant_id: str | None = None, account: str | None = None,
                switch_account: bool = False) -> dict[str, Any]:
        if ring not in RING_CONFIG:
            raise UpgradeError("invalid_selection", "Choose prod, preprod or test.")
        old = self._load()
        previous = old.get("identity") or {}
        selected_tenant = _guid(tenant_id, "Tenant") if tenant_id else None
        identity = self.auth.acquire(
            ring, tenant_id=selected_tenant, account_id=None if switch_account else previous.get("accountId"),
            account_hint=account, interactive=True, switch_account=switch_account,
        )
        self._save({"identity": identity.public(), "ring": ring, "connectionId": uuid.uuid4().hex}, old)
        return self._signed_in_status()

    def adopt_identity(self, identity: Identity, ring: str) -> dict[str, Any]:
        """Remote mode: record a browser sign-in that already passed its identity checks. Clears the target."""
        old = self._load()
        self._save({"identity": identity.public(), "ring": ring, "connectionId": uuid.uuid4().hex}, old)
        return self._signed_in_status()

    def signed_in_as(self, *, ring: str, tenant_id: str | None = None, account: str | None = None) -> bool:
        """True when the saved sign-in matches the request and still works silently. Never prompts."""
        state = self._load()
        saved = state.get("identity") or {}
        if (
            not saved or state.get("ring") != ring
            or (tenant_id and tenant_id != saved.get("tenantId"))
            or (account and account.strip().casefold() != str(saved.get("account", "")).casefold())
        ):
            return False
        try:
            self._identity(state)
        except UpgradeError as error:
            if error.code in ("sign_in_required", "identity_mismatch"):
                return False
            raise
        return True

    def _signed_in_status(self) -> dict[str, Any]:
        result = self.status()
        storage = getattr(self.auth, "storage", None)
        if storage:
            result["credentialStorage"] = storage
        if storage == STORAGE_MEMORY:
            result["credentialNotice"] = (
                "No OS credential store is available, so sign-in is kept in memory only. "
                "Connect again after the plugin restarts."
            )
        return result

    def _identity(self, state: dict[str, Any]) -> Identity:
        saved = state.get("identity")
        if not saved:
            raise UpgradeError("connection_required", "Run connect_upgrade_account before choosing an environment.")
        identity = self.auth.acquire(
            state["ring"], tenant_id=saved["tenantId"], account_id=saved["accountId"], account_hint=saved["account"],
        )
        if identity.public() != saved:
            raise UpgradeError("identity_mismatch", "The signed-in identity changed. Connect again.")
        return identity

    def _environments(self, state: dict[str, Any], identity: Identity) -> list[dict[str, Any]]:
        choices = []
        for row in self.environments(identity.token, state["ring"]):
            raw_id = str(row.get("id") or "")
            # The default environment's service identifier has a Default- prefix.
            value = raw_id[8:] if raw_id.casefold().startswith("default-") else raw_id
            environment_id = _guid(value, "Environment")
            choices.append({"id": environment_id, "displayName": row.get("displayName") or environment_id,
                            "type": row.get("type"), "region": row.get("geo") or row.get("azureRegion")})
        return sorted(choices, key=lambda row: (row["displayName"].casefold(), row["id"]))

    def list_environments(self) -> dict[str, Any]:
        state = self._load()
        choices = self._environments(state, self._identity(state))
        self._save({**state, "environments": choices}, state)
        return {"environments": choices, "selectionRequired": True}

    @staticmethod
    def _listed_environment(state: dict[str, Any], environment_id: str) -> dict[str, Any]:
        wanted = _guid(environment_id, "Environment")
        found = next((row for row in state.get("environments", []) if row["id"] == wanted), None)
        if found is None:
            raise UpgradeError("invalid_selection", "List environments, then choose an ID from that list.")
        return found

    def select_environment(self, environment_id: str) -> dict[str, Any]:
        state = self._load()
        wanted = self._listed_environment(state, environment_id)["id"]
        choices = self._environments(state, self._identity(state))
        selected = next((row for row in choices if row["id"] == wanted), None)
        if selected is None:
            raise UpgradeError("permission_denied", "That environment is no longer accessible. Ask your tenant administrator.")
        self._save({**state, "environment": selected, "agent": None, "agents": [],
                    "connectionId": uuid.uuid4().hex}, state)
        return self.status()

    def _client(self, state: dict[str, Any]) -> Any:
        identity = self._identity(state)
        environment = state.get("environment")
        if not environment:
            raise UpgradeError("environment_required", "List environments and select one before choosing an agent.")
        if not any(row["id"] == environment["id"] for row in self._environments(state, identity)):
            raise UpgradeError("permission_denied", "Environment access was revoked. Ask your tenant administrator.")
        return self.api(derive_environment_host(environment["id"], state["ring"]), identity.token,
                        ring=state["ring"], tenant_id=identity.tenant_id)

    def list_agents(self, environment_id: str | None = None) -> dict[str, Any]:
        state = self._load()
        scope = state if environment_id is None else {**state, "environment": self._listed_environment(state, environment_id)}
        client = self._client(scope)
        environment = scope["environment"]
        choices = [
            {"id": _guid(card.get("botId"), "Agent"), "name": card.get("fullBotName") or card.get("botId"),
             "eligible": _dev(card), "reason": None if _dev(card) else "Only ALM-enrolled Dev agents can be upgraded."}
            for card in client.list_minimal_bots()
        ]
        if environment_id is None:
            self._save({**state, "agents": choices}, state)
        else:
            # Discovery for a single preview must not replace the inventory used by select_agent.
            inventory = {"environmentId": environment["id"], "agents": choices}
            self._save({**state, "previewInventory": inventory}, state)
        return {"environment": environment, "agents": choices, "selectionRequired": True}

    @staticmethod
    def _listed_agent(inventory: dict[str, Any], agent_id: str) -> str:
        wanted = _guid(agent_id, "Agent")
        if not any(row["id"] == wanted and row["eligible"] for row in inventory.get("agents", [])):
            raise UpgradeError("invalid_selection", "List agents, then choose an eligible Dev agent from that list.")
        return wanted

    def select_agent(self, agent_id: str) -> dict[str, Any]:
        state = self._load()
        wanted = self._listed_agent(state, agent_id)
        agent, _ = validate_agent(self._client(state), wanted)
        self._save({**state, "agent": agent, "connectionId": uuid.uuid4().hex}, state)
        return self.status()

    def connect(
        self, *, account: str | None = None, preview_target: tuple[str, str] | None = None,
    ) -> tuple[Any, dict[str, Any], dict[str, Any]]:
        state = self._load()
        if not state.get("identity"):
            raise UpgradeError("connection_required", "Connect your account, then select an environment and an agent.")
        if account and account.casefold() != state["identity"]["account"].casefold():
            raise UpgradeError("identity_mismatch", "Reconnect to select that account; a review cannot switch accounts.")
        if preview_target is not None:
            environment_id, agent_id = preview_target
            environment = self._listed_environment(state, environment_id)
            inventory = state.get("previewInventory", {})
            if inventory.get("environmentId") != environment["id"]:
                raise UpgradeError("invalid_selection", "List agents in the chosen environment before previewing.")
            wanted, schema = self._listed_agent(inventory, agent_id), None
            state = {**state, "environment": environment}
        elif state.get("agent"):
            wanted, schema = state["agent"]["id"], state["agent"]["schemaName"]
        else:
            raise UpgradeError("agent_required", "List environments and agents, then select the agent to upgrade.")
        client = self._client(state)
        agent, components = validate_agent(client, wanted, schema)
        if self._load().get("connectionId") != state["connectionId"]:
            raise UpgradeError("target_changed", "The selected target changed while loading. Start a new review.")
        target = {
            "connectionId": state["connectionId"], "account": state["identity"]["account"],
            "environment": {**state["environment"], "tenantId": state["identity"]["tenantId"],
                            "ring": state["ring"], "powerPlatformApiEndpoint": client.host,
                            "apiVersion": DEFAULT_API_VERSION},
            "agent": agent,
        }
        return client, target, components
