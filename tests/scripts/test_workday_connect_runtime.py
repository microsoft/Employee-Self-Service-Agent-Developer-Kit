from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from copy import deepcopy
import base64
import json
import sys

import pytest
import responses


SCRIPTS = (
    Path(__file__).resolve().parents[2] / "solutions" / "ess-maker-skills" / "scripts"
)
sys.path.insert(0, str(SCRIPTS))

import workday_connect_runtime as runtime  # noqa: E402
from workday_connect_model import default_state  # noqa: E402
from tests.conftest import require_validated_mock  # noqa: E402
from tests.mocks import agentbuilder_connectivity as native  # noqa: E402


require_validated_mock(native)


BOT_ID = "11111111-1111-1111-1111-111111111111"
WORKDAY_CONNECTION = "22222222-2222-2222-2222-222222222222"
DATAVERSE_CONNECTION = "33333333-3333-3333-3333-333333333333"
TENANT_ID = "00000000-0000-0000-0000-000000004444"


def _state():
    state = default_state()
    state["scope"].update(
        {
            "ring": "prod",
            "agent": {"botId": BOT_ID},
        }
    )
    state["operators"]["powerPlatformMaker"] = {"username": "maker@contoso.com"}
    state["phases"]["connections"]["status"] = "complete"
    return state


def _connections():
    return {
        "value": [
            {
                "name": WORKDAY_CONNECTION,
                "properties": {
                    "apiId": "/providers/Microsoft.PowerApps/apis/shared_workdaysoap",
                    "displayName": "Workday",
                    "statuses": [{"status": "Connected"}],
                },
            },
            {
                "name": DATAVERSE_CONNECTION,
                "properties": {
                    "apiId": (
                        "/providers/Microsoft.PowerApps/apis/"
                        "shared_commondataserviceforapps"
                    ),
                    "displayName": "Dataverse",
                    "statuses": [{"status": "Connected"}],
                },
            },
        ]
    }


def _api_state(ring="test"):
    state = _state()
    state["scope"].update(
        {
            "environmentId": native.MOCK_ENV_ID,
            "entraTenantId": TENANT_ID,
            "ring": ring,
        }
    )
    return state


def _api_token(username="maker@contoso.com", tenant_id=TENANT_ID):
    claims = {"preferred_username": username, "tid": tenant_id}
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
    return f"header.{payload.rstrip('=')}.signature"


@pytest.mark.parametrize("ring", ["prod", "preprod", "test"])
@responses.activate
def test_native_workday_connection_needs_no_dataverse_or_package(monkeypatch, ring):
    state = _api_state(ring)
    monkeypatch.setattr(runtime, "authenticate_connections", lambda *_args, **_kwargs: _api_token())
    host = {
        "prod": "https://api.powerplatform.com",
        "preprod": "https://api.preprod.powerplatform.com",
        "test": "https://api.test.powerplatform.com",
    }[ring]
    response = native.list_connections(items=_connections()["value"][:1])
    response["url"] = response["url"].replace(native.MOCK_CONNECTIVITY_BASE, host)
    responses.add(**response)

    evidence = runtime.verify_native_workday_connection(state)

    assert evidence["connectionIds"] == {"workday": WORKDAY_CONNECTION}
    assert evidence["connections"] == [{"connector": "shared_workdaysoap", "displayName": "Workday"}]
    assert len(responses.calls) == 1


@pytest.mark.parametrize(
    ("ring", "host"),
    [
        ("prod", "https://api.powerplatform.com"),
        ("preprod", "https://api.preprod.powerplatform.com"),
        ("test", "https://api.test.powerplatform.com"),
    ],
)
@responses.activate
def test_connection_api_is_primary_and_uses_selected_ring_tenant_and_maker(
    monkeypatch, ring, host,
):
    calls = []

    def authenticate(tenant_id, service_ring, **kwargs):
        calls.append((tenant_id, service_ring, kwargs))
        return _api_token()

    monkeypatch.setattr(runtime, "authenticate_connections", authenticate)
    response = native.list_connections(items=_connections()["value"])
    response["url"] = response["url"].replace(native.MOCK_CONNECTIVITY_BASE, host)
    responses.add(**response)

    evidence = runtime.verify_native_workday_connection(_api_state(ring))

    assert evidence["connectionIds"] == {
        "workday": WORKDAY_CONNECTION,
    }
    assert calls == [
        (
            TENANT_ID,
            ring,
            {
                "account_hint": "maker@contoso.com",
                "scopes": (f"{host}/Connectivity.Connections.Read",),
            },
        )
    ]
    assert all(call.request.method == "GET" for call in responses.calls)


@pytest.mark.parametrize("configured_version", [None, "2022-03-01-preview"])
@responses.activate
def test_controller_discovery_preserves_foundation_api_version(
    tmp_path, monkeypatch, configured_version,
):
    from urllib.parse import parse_qs, urlsplit

    import workday_connect as controller

    foundation = tmp_path / ".local" / "config.json"
    foundation.parent.mkdir()
    foundation.write_text(json.dumps(
        {} if configured_version is None else {
            "agentBuilderApiVersion": configured_version,
        }
    ), encoding="utf-8")
    original_config = foundation.read_bytes()
    state = _api_state()
    state["phases"]["workday-admin"]["status"] = "complete"
    original_state = deepcopy(state)
    store = SimpleNamespace(
        workspace_root=tmp_path,
        load=lambda: state,
        status=lambda: {},
        record_lifecycle_event=lambda *_a, **_k: None,
        complete_action=lambda *_a, **_k: None,
    )
    args = SimpleNamespace(
        root=str(tmp_path), workday_connection_id=None,
        confirm_workday_target=False,
    )
    monkeypatch.setattr(controller, "revalidate_active_realm_target", lambda *_a: None)
    monkeypatch.setattr(runtime, "authenticate_connections", lambda *_a, **_k: _api_token())

    expected_version = configured_version or runtime.DEFAULT_API_VERSION
    response = native.list_connections(items=_connections()["value"])
    response["url"] = response["url"].split("?")[0]
    responses.add(**response)

    controller._record_connections(args, store)

    assert len(responses.calls) == 1
    request = responses.calls[0].request
    assert request.method == "GET"
    assert parse_qs(urlsplit(request.url).query)["api-version"] == [expected_version]
    assert foundation.read_bytes() == original_config
    assert state == original_state


@pytest.mark.parametrize("content", [
    "{bad", "[]", '{"agentBuilderApiVersion": null}', '{"agentBuilderApiVersion": ""}',
])
def test_discovery_rejects_unreadable_or_invalid_foundation_config(tmp_path, content):
    foundation = tmp_path / ".local" / "config.json"
    foundation.parent.mkdir()
    foundation.write_text(content, encoding="utf-8")

    with pytest.raises(runtime.WorkdayConnectRuntimeError):
        runtime.configured_connection_api_version(tmp_path)


@pytest.mark.parametrize(
    ("token", "message"),
    [
        (_api_token(username="other@contoso.com"), "different account"),
        (
            _api_token(tenant_id="00000000-0000-0000-0000-000000005555"),
            "different Microsoft Entra tenant",
        ),
        ("unreadable-token", "readable identity claims"),
    ],
)
def test_connection_api_identity_failure_does_not_fall_back(
    monkeypatch, token, message,
):
    monkeypatch.setattr(
        runtime, "authenticate_connections", lambda *_args, **_kwargs: token,
    )
    with pytest.raises(runtime.WorkdayConnectRuntimeError, match=message):
        runtime.verify_native_workday_connection(_api_state())


@pytest.mark.parametrize("inventory", ["empty", "disconnected", "ambiguous"])
@responses.activate
def test_valid_api_inventory_with_unresolved_connections_does_not_use_pac(
    monkeypatch, inventory,
):
    monkeypatch.setattr(
        runtime, "authenticate_connections", lambda *_args, **_kwargs: _api_token(),
    )
    connections = _connections()["value"]
    if inventory == "empty":
        connections = []
    elif inventory == "disconnected":
        connections[0]["properties"]["statuses"] = [{"status": "Error"}]
    else:
        duplicate = native.connection(
            connection_id="alternate-workday",
            connector="shared_workdaysoap",
        )
        connections.append(duplicate)
    responses.add(**native.list_connections(items=connections))

    with pytest.raises(runtime.WorkdayConnectRuntimeError) as raised:
        runtime.verify_native_workday_connection(_api_state())

    assert raised.value.details["connector"] == "shared_workdaysoap"


@responses.activate
def test_api_inventory_reuses_recorded_connection_ids(monkeypatch):
    monkeypatch.setattr(
        runtime, "authenticate_connections", lambda *_args, **_kwargs: _api_token(),
    )
    state = _api_state()
    state["phases"]["connections"]["evidence"] = [
        {
            "action": "physical-connections-verified",
            "outcome": "verified",
            "connectionIds": {
                "workday": WORKDAY_CONNECTION,
            },
        }
    ]
    connections = _connections()["value"]
    connections.append(
        native.connection(connection_id="other-workday", connector="shared_workdaysoap")
    )
    responses.add(**native.list_connections(items=connections))

    evidence = runtime.verify_native_workday_connection(state)

    assert evidence["connectionIds"]["workday"] == WORKDAY_CONNECTION


@responses.activate
def test_native_connection_rejects_recorded_id_drift_before_discovery(monkeypatch):
    state = _api_state()
    state["phases"]["connections"]["evidence"] = [{
        "action": "physical-connections-verified",
        "connectionIds": {"workday": WORKDAY_CONNECTION},
    }]
    monkeypatch.setattr(
        runtime, "authenticate_connections",
        lambda *_a, **_k: pytest.fail("Do not discover after connection selection changes."),
    )

    with pytest.raises(runtime.WorkdayConnectRuntimeError, match="differs from"):
        runtime.verify_native_workday_connection(state, workday_connection_id="other-workday")
