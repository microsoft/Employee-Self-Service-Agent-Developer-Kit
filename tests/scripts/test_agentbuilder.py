# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

from __future__ import annotations

import base64
import json
import socket
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import requests
import responses

import agentbuilder
import list_environments
from tests.conftest import require_validated_mock
from tests.mocks import agentbuilder_connectivity as native


require_validated_mock(native)


ENVIRONMENT_ID = "00000000-0000-4000-8000-000000001111"
AGENT_ID = "00000000-0000-4000-8000-000000002222"
HOST = (
    "https://0000000000004000800000000000111."
    "1.environment.api.test.powerplatform.com"
)


def test_flightcheck_scopes_are_read_only_and_ring_specific() -> None:
    assert agentbuilder.flightcheck_read_scopes("preprod") == (
        "https://api.preprod.powerplatform.com/CopilotStudio.MinimalBot.Read",
        "https://api.preprod.powerplatform.com/Connectivity.Connections.Read",
    )
    assert all(
        "ReadWrite" not in scope
        for scope in agentbuilder.flightcheck_read_scopes("preprod")
    )


def test_agent_inventory_scopes_are_read_only_and_ring_specific() -> None:
    assert agentbuilder.agent_inventory_read_scopes("test") == (
        "https://api.test.powerplatform.com/"
        "CopilotStudio.MakerOperations.Read",
        "https://api.test.powerplatform.com/CopilotStudio.MinimalBot.Read",
    )
    assert all(
        "ReadWrite" not in scope
        for scope in agentbuilder.agent_inventory_read_scopes("test")
    )


def test_flightcheck_scopes_request_write_only_when_explicitly_enabled() -> None:
    assert agentbuilder.flightcheck_scopes(
        "test",
        allow_write=True,
        include_connectivity=False,
    ) == (
        "https://api.test.powerplatform.com/"
        "CopilotStudio.MinimalBot.ReadWrite",
    )
    assert agentbuilder.flightcheck_scopes(
        "test",
        include_connectivity=False,
    ) == (
        "https://api.test.powerplatform.com/CopilotStudio.MinimalBot.Read",
    )


@responses.activate
def test_native_readiness_clients_follow_validated_contract() -> None:
    responses.add(**native.get_agent())
    responses.add(**native.get_configuration())
    responses.add(**native.get_components())
    responses.add(**native.list_connections())
    agent_client = agentbuilder.AgentBuilderClient(
        native.MOCK_AGENTBUILDER_BASE,
        "token",
        ring="test",
        tenant_id="00000000-0000-0000-0000-000000004444",
    )
    connectivity_client = agentbuilder.ConnectivityClient("token", ring="test")

    assert agent_client.get_agent(native.MOCK_AGENT_ID)["realm"] == "dev"
    assert (
        agent_client.get_dev_configuration(native.MOCK_AGENT_ID)["schemaName"]
        == native.MOCK_SCHEMA_NAME
    )
    assert (
        agent_client.fetch_components(native.MOCK_AGENT_ID)[
            "connectionReferenceChanges"
        ][0]["connectionReference"]["connectionId"]
        == native.MOCK_CONNECTION_ID
    )
    assert (
        connectivity_client.list_connections(native.MOCK_ENV_ID)[0]["name"]
        == native.MOCK_CONNECTION_ID
    )


@pytest.mark.parametrize(
    ("host", "ring"),
    [
        (
            "https://0000000000004000800000000000111."
            "1.environment.api.test.powerplatform.com",
            "test",
        ),
        (
            "https://0000000000004000800000000000111."
            "1.environment.api.preprod.powerplatform.com",
            "preprod",
        ),
        (
            "https://0000000000004000800000000000111."
            "1.environment.api.powerplatform.com",
            "prod",
        ),
    ],
)
def test_ring_from_environment_host(host: str, ring: str) -> None:
    assert agentbuilder.ring_from_environment_host(host) == ring


def test_connectivity_client_lists_environment_connections() -> None:
    expected = {
        "name": "connection-one",
        "properties": {
            "apiId": "/providers/Microsoft.PowerApps/apis/shared_service-now",
            "displayName": "ServiceNow",
            "statuses": [{"status": "Connected"}],
        },
    }
    session = FakeSession([FakeResponse({"value": [expected]})])
    client = agentbuilder.ConnectivityClient(
        "fake-token",
        ring="test",
        session=session,
    )

    assert client.list_connections(ENVIRONMENT_ID) == [expected]
    assert session.calls == [
        {
            "method": "GET",
            "url": (
                "https://api.test.powerplatform.com/connectivity/environments/"
                f"{ENVIRONMENT_ID}/connections"
            ),
            "params": {"api-version": "2024-10-01"},
            "headers": client.headers,
            "timeout": 120,
        }
    ]


def test_connectivity_client_lists_connector_connections() -> None:
    expected = {
        "name": "connection-one",
        "properties": {
            "apiId": "/providers/Microsoft.PowerApps/apis/shared_service-now",
            "displayName": "ServiceNow",
            "statuses": [{"status": "Connected"}],
            "environment": {
                "name": ENVIRONMENT_ID,
            },
        },
    }
    session = FakeSession([FakeResponse({"value": [expected]})])
    environment_host = (
        f"https://{ENVIRONMENT_ID.replace('-', '')}."
        "5.environment.api.test.powerplatform.com"
    )
    client = agentbuilder.ConnectivityClient(
        "fake-token",
        ring="test",
        environment_host=environment_host,
        session=session,
    )

    assert client.list_connector_connections(
        ENVIRONMENT_ID,
        "shared_service-now",
    ) == [expected]
    expected_calls = [
        {
            "method": "GET",
            "url": (
                f"{environment_host}/connectivity/connectors/"
                "shared_service-now/connections"
            ),
            "params": {
                "api-version": "1",
                "$filter": f"environment eq '{ENVIRONMENT_ID}'",
            },
            "headers": {
                "Authorization": "******",
                "Accept": "application/json",
                "x-ms-client-name": "CopilotStudio",
            },
            "timeout": 120,
        }
    ]
    expected_calls[0]["headers"] = client.headers
    assert session.calls == expected_calls


@pytest.mark.parametrize(
    "payload",
    [
        {
            "value": [
                {
                    "properties": {
                        "apiId": (
                            "/providers/Microsoft.PowerApps/apis/"
                            "shared_workday"
                        )
                    }
                }
            ]
        },
        {
            "value": [
                {
                    "properties": {
                        "apiId": (
                            "/providers/Microsoft.PowerApps/apis/"
                            "shared_service-now"
                        ),
                        "environment": {
                            "name": (
                                "00000000-0000-4000-8000-000000009999"
                            )
                        },
                    }
                }
            ]
        },
        {"value": [], "nextLink": "https://example.invalid/next"},
    ],
)
def test_connector_connection_listing_fails_closed_on_mismatch(
    payload: dict,
) -> None:
    session = FakeSession([FakeResponse(payload)])
    client = agentbuilder.ConnectivityClient(
        "fake-token",
        ring="test",
        environment_host=HOST,
        session=session,
    )

    with pytest.raises(agentbuilder.AgentBuilderError):
        client.list_connector_connections(
            ENVIRONMENT_ID,
            "shared_service-now",
        )


def test_connector_connection_listing_follows_short_and_empty_pages() -> None:
    url = f"{HOST}/connectivity/connectors/shared_microsoftcopilotstudio/connections"
    connection = {
        "name": "shared-profile",
        "properties": {
            "apiId": "/providers/Microsoft.PowerApps/apis/shared_microsoftcopilotstudio",
            "environment": {"name": f"Default-{ENVIRONMENT_ID}"},
            "statuses": [{"status": "Connected"}],
        },
    }
    session = FakeSession([
        FakeResponse({"value": [], "nextLink": f"{url}?api-version=1&$skiptoken=first"}),
        FakeResponse({
            "value": [connection],
            "nextLink": f"{url}?api-version=1&$skiptoken=second",
        }),
        FakeResponse({"value": [], "nextLink": None}),
    ])
    client = agentbuilder.ConnectivityClient(
        "fake-token", ring="test", environment_host=HOST, session=session,
    )

    assert client.list_connector_connections(
        f"Default-{ENVIRONMENT_ID}",
        "shared_microsoftcopilotstudio",
        follow_continuations=True,
    ) == [connection]
    assert [call["url"] for call in session.calls] == [
        url, f"{url}?api-version=1&$skiptoken=first",
        f"{url}?api-version=1&$skiptoken=second",
    ]
    assert session.calls[0]["params"] == {
        "api-version": "1", "$filter": f"environment eq 'Default-{ENVIRONMENT_ID}'",
    }
    assert all(call["params"] is None for call in session.calls[1:])
    assert all("x-ms-api-context-type" not in call["headers"] for call in session.calls)


@pytest.mark.parametrize(
    "continuation",
    [
        "https://example.invalid/connections",
        f"http://{HOST.removeprefix('https://')}/connectivity/connectors/shared_test/connections",
        f"{HOST}/connectivity/connectors/shared_other/connections",
        f"{HOST}/connectivity/connectors/shared_test/connections#fragment",
        f"https://user@{HOST.removeprefix('https://')}/connectivity/connectors/shared_test/connections",
        123,
        "",
    ],
)
def test_paginated_connector_listing_rejects_unsafe_continuations(continuation) -> None:
    session = FakeSession([FakeResponse({"value": [], "nextLink": continuation})])
    client = agentbuilder.ConnectivityClient(
        "fake-token", ring="test", environment_host=HOST, session=session,
    )
    with pytest.raises(agentbuilder.AgentBuilderError, match="continuation"):
        client.list_connector_connections(
            ENVIRONMENT_ID, "shared_test", follow_continuations=True,
        )
    assert len(session.calls) == 1


def test_paginated_connector_listing_rejects_repeated_continuation() -> None:
    url = f"{HOST}/connectivity/connectors/shared_test/connections?skiptoken=repeated"
    session = FakeSession([
        FakeResponse({"value": [], "nextLink": url}),
        FakeResponse({"value": [], "nextLink": url}),
    ])
    client = agentbuilder.ConnectivityClient(
        "fake-token", ring="test", environment_host=HOST, session=session,
    )
    with pytest.raises(agentbuilder.AgentBuilderError, match="repeated"):
        client.list_connector_connections(
            ENVIRONMENT_ID, "shared_test", follow_continuations=True,
        )
    assert len(session.calls) == 2


@pytest.mark.parametrize(
    ("body", "status", "error"),
    [
        ({"error": {"code": "Forbidden"}}, 403, "HTTP 403"),
        ({"value": "not-a-list"}, 200, "invalid shape"),
        (
            {"value": [{"properties": {"apiId": "shared_other"}}]}, 200,
            "different connector",
        ),
    ],
)
def test_paginated_connector_listing_never_returns_partial_success(body, status, error) -> None:
    url = f"{HOST}/connectivity/connectors/shared_test/connections?skiptoken=next"
    session = FakeSession([
        FakeResponse({"value": [{"name": "first"}], "nextLink": url}),
        FakeResponse(body, status_code=status),
    ])
    client = agentbuilder.ConnectivityClient(
        "fake-token", ring="test", environment_host=HOST, session=session,
    )
    with pytest.raises(agentbuilder.AgentBuilderError, match=error):
        client.list_connector_connections(
            ENVIRONMENT_ID, "shared_test", follow_continuations=True,
        )
    assert len(session.calls) == 2


def test_connector_error_preserves_safe_diagnostics() -> None:
    response = FakeResponse(
        {"error": {"code": "TooManyRequests"}},
        status_code=429,
        headers={
            "Retry-After": "120",
            "x-ms-request-id": "request-123",
            "x-ms-correlation-id": "correlation-456",
        },
    )
    client = agentbuilder.ConnectivityClient(
        "fake-token",
        ring="test",
        environment_host=HOST,
        session=FakeSession([response]),
    )

    with pytest.raises(agentbuilder.AgentBuilderHTTPError) as exc_info:
        client.list_connector_connections(
            ENVIRONMENT_ID,
            "shared_service-now",
        )

    error = exc_info.value
    assert error.status_code == 429
    assert error.retry_after == "120"
    assert error.request_id == "request-123"
    assert error.correlation_id == "correlation-456"


def test_connectivity_client_rejects_invalid_collection_shape() -> None:
    client = agentbuilder.ConnectivityClient(
        "fake-token",
        ring="test",
        session=FakeSession([FakeResponse({"connections": []})]),
    )

    with pytest.raises(
        agentbuilder.AgentBuilderError,
        match="Connection listing returned an invalid shape",
    ):
        client.list_connections(ENVIRONMENT_ID)


@dataclass
class FakeResponse:
    value: Any
    status_code: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    content: bytes = b""
    closed: bool = False
    close_error: Exception | None = None

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300

    def iter_content(self, chunk_size: int) -> list[bytes]:
        return [
            self.content[index : index + chunk_size]
            for index in range(0, len(self.content), chunk_size)
        ]

    def close(self) -> None:
        self.closed = True
        if self.close_error is not None:
            raise self.close_error

    def json(self) -> Any:
        return self.value


class FakeSession:
    def __init__(
        self,
        responses: list[FakeResponse | requests.RequestException],
    ) -> None:
        self.responses = responses
        self.calls: list[dict[str, Any]] = []
        self.mounts: dict[str, Any] = {}

    def mount(self, prefix: str, adapter: Any) -> None:
        self.mounts[prefix] = adapter

    def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append({"method": method, "url": url, **kwargs})
        response = self.responses.pop(0)
        if isinstance(response, requests.RequestException):
            raise response
        return response


def _non_auth_headers(call: dict[str, Any]) -> dict[str, str]:
    headers = dict(call["headers"])
    assert headers.pop("Authorization")
    return headers


def test_m365_publish_status_is_the_exact_read_only_studio_route() -> None:
    session = FakeSession([FakeResponse({"titleId": "lob-title"})])
    client = agentbuilder.AgentBuilderClient(
        HOST, "fake-token", ring="test",
        tenant_id="00000000-0000-4000-8000-000000003333",
        api_version="unrelated-client-version", session=session,
    )
    assert client.get_m365_publish_status(AGENT_ID.replace("-", "")) == {
        "titleId": "lob-title",
    }
    assert len(session.calls) == 1
    call = session.calls[0]
    assert (call["method"], call["url"]) == (
        "GET", f"{HOST}/copilotstudio/agents/{AGENT_ID}/channels/m365/publish",
    )
    assert call["params"] == {"api-version": "2024-10-01"}
    assert _non_auth_headers(call) == {
        "Accept": "application/json",
        "x-ms-client-name": "CopilotStudio",
        "X-CCI-CdsBotId": AGENT_ID,
    }
    assert call["allow_redirects"] is False
    assert call["timeout"] == 120
    assert "json" not in call and "realm" not in call["params"]


@pytest.mark.parametrize("status", [302, 401, 403, 404, 500])
def test_m365_publish_status_never_turns_http_failure_into_empty_status(status) -> None:
    session = FakeSession([FakeResponse({"titleId": "untrusted-title"}, status)])
    client = agentbuilder.AgentBuilderClient(
        HOST, "fake-token", ring="test",
        tenant_id="00000000-0000-4000-8000-000000003333", session=session,
    )
    with pytest.raises(agentbuilder.AgentBuilderHTTPError) as caught:
        client.get_m365_publish_status(AGENT_ID)
    assert caught.value.status_code == status
    assert len(session.calls) == 1


@pytest.mark.parametrize("body", [None, [], "not-an-object"])
def test_m365_publish_status_requires_an_object(body) -> None:
    client = agentbuilder.AgentBuilderClient(
        HOST, "fake-token", ring="test",
        tenant_id="00000000-0000-4000-8000-000000003333",
        session=FakeSession([FakeResponse(body)]),
    )
    with pytest.raises(agentbuilder.AgentBuilderError, match="invalid shape"):
        client.get_m365_publish_status(AGENT_ID)


def test_native_inventory_scopes_and_environment_identity_helpers() -> None:
    assert agentbuilder.environment_id_from_host(HOST, "test") == ENVIRONMENT_ID
    assert agentbuilder.agent_inventory_read_scopes("preprod") == (
        "https://api.preprod.powerplatform.com/CopilotStudio.MakerOperations.Read",
        "https://api.preprod.powerplatform.com/CopilotStudio.MinimalBot.Read",
    )
    for bad_host in (
        "https://unbound.environment.api.test.powerplatform.com",
        HOST.replace("0111.", "011g."),
        f"{HOST}/unexpected-path",
    ):
        with pytest.raises(ValueError):
            agentbuilder.environment_id_from_host(bad_host, "test")


@pytest.mark.parametrize("environment_id", [ENVIRONMENT_ID, f"Default-{ENVIRONMENT_ID}"])
def test_host_derivation_probes_primary_split_first(environment_id) -> None:
    attempted: list[str] = []

    def resolver(hostname: str, _port: int) -> list[object]:
        attempted.append(hostname)
        if hostname.startswith("0000000000004000800000000000111.1."):
            return [object()]
        raise socket.gaierror

    host = agentbuilder.derive_environment_host(
        environment_id,
        "test",
        resolver=resolver,
    )

    assert host == HOST
    assert len(attempted) == 1


@pytest.mark.parametrize(
    ("ring", "host"),
    [
        (
            "prod",
            "https://000000000000400080000000000011."
            "11.environment.api.powerplatform.com",
        ),
        (
            "test",
            "https://0000000000004000800000000000111."
            "1.environment.api.test.powerplatform.com",
        ),
    ],
)
def test_environment_id_from_host_accepts_real_dns_splits(
    ring: str,
    host: str,
) -> None:
    assert agentbuilder.environment_id_from_host(host, ring) == ENVIRONMENT_ID


def test_explicit_host_rejects_cross_ring_and_paths() -> None:
    with pytest.raises(ValueError, match="environment host"):
        agentbuilder.validate_environment_host(
            "https://example.environment.api.powerplatform.com/path",
            "test",
        )


def test_client_uses_only_configured_environment_host() -> None:
    session = FakeSession(
        [
            FakeResponse([]),
            FakeResponse({"Entities": [], "ContinuationToken": ""}),
            FakeResponse({"botId": AGENT_ID}),
            FakeResponse({"routeRealm": 0}),
            FakeResponse(
                {
                    "realm": "Dev",
                    "cdsBotId": AGENT_ID,
                    "schemaName": "gptagent_esshr",
                    "grsRepositoryId": "family-1",
                }
            ),
            FakeResponse(
                {
                    "bot": {"cdsBotId": AGENT_ID},
                    "botComponentChanges": [],
                }
            ),
        ]
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    client.list_minimal_bots()
    client.list_agent_pages()
    client.get_agent(AGENT_ID)
    client.get_realms(AGENT_ID)
    client.get_dev_configuration(AGENT_ID)
    client.fetch_components(AGENT_ID)

    assert all(call["url"].startswith(HOST) for call in session.calls)
    assert all("crm.dynamics.com" not in call["url"] for call in session.calls)
    assert session.calls[0]["url"].endswith("/copilotstudio/minimalBots/api")
    assert session.calls[0]["params"] == {
        "api-version": agentbuilder.NATIVE_ALM_API_VERSION,
        "creationSource": ["CopilotStudio", "AgentBuilder"],
    }
    assert session.calls[3]["url"].endswith(f"/alm/{AGENT_ID}/realms")
    assert session.calls[4]["params"]["realm"] == 0
    assert session.calls[5]["method"] == "POST"
    assert session.calls[5]["json"] == {}
    assert session.calls[5]["params"] == {
        "api-version": agentbuilder.NATIVE_ALM_API_VERSION
    }
    assert _non_auth_headers(session.calls[5]) == {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "x-ms-client-name": "CopilotStudio",
    }


def test_update_components_uses_native_change_set_contract() -> None:
    session = FakeSession(
        [
            FakeResponse(
                {
                    "changeToken": "updated-token",
                    "connectionReferenceChanges": [],
                }
            )
        ]
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )
    change_set = {
        "changeToken": "token",
        "connectionReferenceChanges": [],
    }

    result = client.update_components(AGENT_ID, change_set)

    assert result["changeToken"] == "updated-token"
    assert session.calls[0]["method"] == "PUT"
    assert session.calls[0]["json"] == change_set
    assert session.calls[0]["params"] == {
        "api-version": agentbuilder.NATIVE_ALM_API_VERSION
    }


def test_agent_listing_pages_live_and_documented_response_shapes() -> None:
    first_agent = {
        "cdsBotId": AGENT_ID,
        "displayName": "Employee Self-Service",
        "publishedOn": None,
    }
    second_agent = {
        "cdsBotId": "00000000-0000-4000-8000-000000003333",
        "displayName": "Employee Self-Service HR",
        "publishedOn": None,
    }
    session = FakeSession(
        [
            FakeResponse(
                {
                    "Entities": [first_agent],
                    "ContinuationToken": "next-page",
                }
            ),
            FakeResponse(
                {
                    "Entities": [second_agent],
                    "ContinuationToken": "",
                }
            ),
        ]
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    assert client.list_agent_pages() == [
        {
            "Entities": [first_agent],
            "ContinuationToken": "next-page",
        },
        {
            "Entities": [second_agent],
            "ContinuationToken": "",
        },
    ]
    assert session.calls[0]["url"] == f"{HOST}/copilotstudio/agents"
    assert session.calls[0]["params"] == {"api-version": "2024-10-01"}
    assert session.calls[1]["params"] == {
        "api-version": "2024-10-01",
        "continuationToken": "next-page",
    }


    flattened_session = FakeSession(
        [
            FakeResponse(
                {"Entities": [first_agent], "ContinuationToken": "next-page"}
            ),
            FakeResponse({"Entities": [second_agent], "ContinuationToken": ""}),
        ]
    )
    flattened_client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=flattened_session,
    )
    assert flattened_client.list_agents() == [first_agent, second_agent]


@pytest.mark.parametrize(
    "body",
    (
        [],
        {"entities": [], "continuationToken": ""},
        {"Entities": None, "ContinuationToken": ""},
        {"Entities": ["not-an-object"], "ContinuationToken": ""},
        {"Entities": [], "ContinuationToken": None},
        {"Entities": [], "ContinuationToken": 123},
        {"Entities": []},
    ),
)
def test_agent_listing_rejects_invalid_collection_shape(body: Any) -> None:
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=FakeSession([FakeResponse(body)]),
    )

    with pytest.raises(agentbuilder.AgentBuilderError, match="Agent listing"):
        client.list_agent_pages()


def test_agent_listing_rejects_repeated_continuation() -> None:
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=FakeSession(
            [
                FakeResponse(
                    {
                        "Entities": [],
                        "ContinuationToken": "same-page",
                    }
                ),
                FakeResponse(
                    {
                        "Entities": [],
                        "ContinuationToken": "same-page",
                    }
                ),
            ]
        ),
    )

    with pytest.raises(
        agentbuilder.AgentBuilderError,
        match="repeated a continuation token",
    ):
        client.list_agent_pages()


def test_minimal_bot_listing_preserves_service_cards() -> None:
    cards = [
        {
            "botId": AGENT_ID,
            "shortBotName": "Employee Self-Service",
            "realm": "dev",
        }
    ]
    session = FakeSession([FakeResponse(cards)])
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    assert client.list_minimal_bots() == cards
    assert session.calls[0]["url"] == (
        f"{HOST}/copilotstudio/minimalBots/api"
    )
    assert session.calls[0]["params"] == {
        "api-version": agentbuilder.NATIVE_ALM_API_VERSION,
        "creationSource": ["CopilotStudio", "AgentBuilder"],
    }


@pytest.mark.parametrize("body", ({}, {"value": []}, ["not-an-object"]))
def test_minimal_bot_listing_rejects_invalid_shape(body: Any) -> None:
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=FakeSession([FakeResponse(body)]),
    )

    with pytest.raises(
        agentbuilder.AgentBuilderError,
        match="MinimalBot listing",
    ):
        client.list_minimal_bots()


def test_agent_inventory_preserves_each_endpoint_response() -> None:
    cards = [{"botId": AGENT_ID, "shortBotName": "ESS"}]
    maker_page = {
        "Entities": [
            {
                "cdsBotId": AGENT_ID,
                "displayName": "ESS",
                "schemaName": "gptagent_ess",
            }
        ],
        "ContinuationToken": "",
    }
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=FakeSession(
            [FakeResponse(cards), FakeResponse(maker_page)]
        ),
    )

    assert client.list_agent_inventory() == {
        "minimalBots": {"response": cards, "error": None},
        "copilotStudioAgents": {
            "response": [maker_page],
            "error": None,
        },
    }


def test_agent_inventory_attempts_maker_operations_after_minimal_bot_failure() -> None:
    maker_page = {"Entities": [], "ContinuationToken": ""}
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=FakeSession(
            [
                FakeResponse(
                    {"error": {"code": "AccessDenied"}},
                    status_code=403,
                    headers={"request-id": "minimal-request"},
                ),
                FakeResponse(maker_page),
            ]
        ),
    )

    assert client.list_agent_inventory() == {
        "minimalBots": {
            "response": None,
            "error": {
                "type": "AgentBuilderHTTPError",
                "message": (
                    "MinimalBot listing failed with HTTP 403 "
                    "(AccessDenied); the signed-in account is not "
                    "authorized [request minimal-request]"
                ),
                "httpStatus": 403,
                "errorCode": "AccessDenied",
                "requestId": "minimal-request",
            },
        },
        "copilotStudioAgents": {
            "response": [maker_page],
            "error": None,
        },
    }


def test_agent_inventory_keeps_other_source_after_network_failure() -> None:
    maker_page = {"Entities": [], "ContinuationToken": ""}
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=FakeSession(
            [
                requests.ConnectionError("MinimalBot connection failed."),
                FakeResponse(maker_page),
            ]
        ),
    )

    assert client.list_agent_inventory() == {
        "minimalBots": {
            "response": None,
            "error": {
                "type": "ConnectionError",
                "message": "MinimalBot connection failed.",
            },
        },
        "copilotStudioAgents": {
            "response": [maker_page],
            "error": None,
        },
    }


def test_agent_inventory_attempts_minimal_bots_when_maker_operations_fails() -> None:
    cards = [{"botId": AGENT_ID, "shortBotName": "ESS"}]
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=FakeSession(
            [
                FakeResponse(cards),
                FakeResponse(
                    {"error": {"code": "Unavailable"}},
                    status_code=503,
                    headers={"request-id": "agents-request"},
                ),
            ]
        ),
    )

    result = client.list_agent_inventory()

    assert result["minimalBots"] == {
        "response": cards,
        "error": None,
    }
    assert result["copilotStudioAgents"] == {
        "response": None,
        "error": {
            "type": "AgentBuilderHTTPError",
            "message": (
                "Agent listing failed with HTTP 503 (Unavailable) "
                "[request agents-request]"
            ),
            "httpStatus": 503,
            "errorCode": "Unavailable",
            "requestId": "agents-request",
        },
    }


def test_realm_configuration_rejects_unknown_realm() -> None:
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=FakeSession([]),
    )

    with pytest.raises(ValueError, match="numeric Dev, Test, or Prod"):
        client.get_realm_configuration(AGENT_ID, 9)


def test_import_package_sends_multipart_create_without_json_content_type(
    tmp_path: Path,
) -> None:
    package = tmp_path / "agent.zip"
    package.write_bytes(b"PK\x03\x04package")
    session = FakeSession(
        [
            FakeResponse(
                {
                    "cdsBotId": AGENT_ID,
                    "schemaName": "gptagent_esshr",
                }
            )
        ]
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    result = client.import_package(package)

    assert result == {
        "responseStatus": "valid",
        "result": {
            "cdsBotId": AGENT_ID,
            "schemaName": "gptagent_esshr",
        },
    }
    call = session.calls[0]
    assert call["method"] == "POST"
    assert call["params"] == {
        "api-version": agentbuilder.NATIVE_ALM_API_VERSION
    }
    assert _non_auth_headers(call) == {
        "x-ms-client-name": "CopilotStudio",
    }
    assert call["data"] == {}
    filename, stream, content_type = call["files"]["package"]
    assert filename == "package.zip"
    assert stream.closed
    assert content_type == "application/zip"
    assert "json" not in call
    assert call["allow_redirects"] is False


def test_realm_discovery_configuration_and_export_use_native_alm_requests(
    tmp_path: Path,
) -> None:
    package = tmp_path / "agent.zip"
    export_response = FakeResponse({}, content=b"PK\x03\x04package")
    session = FakeSession(
        [
            FakeResponse(
                {
                    "routeRealm": agentbuilder.PROD_REALM,
                    "siblingRealms": [],
                }
            ),
            FakeResponse(
                {
                    "realm": "Prod",
                    "cdsBotId": AGENT_ID,
                    "grsRepositoryId": "family-1",
                }
            ),
            export_response,
        ]
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    realms = client.get_realms(AGENT_ID)
    configuration = client.get_realm_configuration(
        AGENT_ID,
        agentbuilder.PROD_REALM,
    )
    client.export_package(AGENT_ID, package)

    assert realms["routeRealm"] == agentbuilder.PROD_REALM
    assert configuration["realm"] == "Prod"
    assert session.calls[0]["url"].endswith(
        f"/copilotstudio/minimalBots/alm/{AGENT_ID}/realms"
    )
    assert session.calls[1]["params"] == {
        "api-version": agentbuilder.DEFAULT_API_VERSION,
        "realm": agentbuilder.PROD_REALM,
    }
    export = session.calls[2]
    assert export["method"] == "POST"
    assert export["url"].endswith(
        f"/copilotstudio/minimalBots/alm/{AGENT_ID}/export"
    )
    assert export["params"] == {
        "api-version": agentbuilder.NATIVE_ALM_API_VERSION
    }
    assert export["allow_redirects"] is False
    assert export["stream"] is True
    assert _non_auth_headers(export) == {
        "x-ms-client-name": "CopilotStudio",
    }
    assert "POST" not in session.mounts[
        "https://"
    ].max_retries.allowed_methods
    assert package.read_bytes() == b"PK\x03\x04package"
    assert export_response.closed is True


def test_export_preserves_request_error_when_response_close_fails(
    tmp_path: Path,
) -> None:
    response = FakeResponse(
        {"error": {"code": "ExportFailed", "message": "request failed"}},
        status_code=500,
        close_error=OSError("close failed"),
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=FakeSession([response]),
    )

    with pytest.raises(
        agentbuilder.AgentBuilderHTTPError,
        match="Native ALM export failed",
    ) as raised:
        client.export_package(AGENT_ID, tmp_path / "agent.zip")

    assert raised.value.__notes__ == [
        "Native ALM export response cleanup also failed: "
        "OSError: close failed"
    ]


def test_import_package_sends_explicit_replacement_schema(
    tmp_path: Path,
) -> None:
    package = tmp_path / "agent.zip"
    package.write_bytes(b"PK\x03\x04package")
    session = FakeSession(
        [
            FakeResponse(
                {
                    "cdsBotId": AGENT_ID.upper(),
                    "schemaName": "gptagent_existing",
                }
            )
        ]
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    result = client.import_package(
        package,
        replacement_schema_name="gptagent_existing",
    )

    assert result["result"]["cdsBotId"] == AGENT_ID
    assert session.calls[0]["data"] == {
        "schemaName": "gptagent_existing"
    }


def test_import_package_does_not_follow_redirects(
    tmp_path: Path,
) -> None:
    package = tmp_path / "agent.zip"
    package.write_bytes(b"PK\x03\x04package")
    session = FakeSession(
        [
            FakeResponse(
                {},
                status_code=307,
                headers={"Location": "https://attacker.example/import"},
            )
        ]
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    with pytest.raises(
        agentbuilder.AgentBuilderHTTPError,
        match="HTTP 307",
    ):
        client.import_package(package)

    assert len(session.calls) == 1
    assert session.calls[0]["allow_redirects"] is False


@pytest.mark.parametrize(
    "response",
    [
        {},
        {"cdsBotId": "not-a-guid", "schemaName": "gptagent_esshr"},
        {"cdsBotId": AGENT_ID, "schemaName": ""},
    ],
)
def test_import_package_classifies_invalid_success_shape(
    tmp_path: Path,
    response: dict[str, Any],
) -> None:
    package = tmp_path / "agent.zip"
    package.write_bytes(b"PK\x03\x04package")
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=FakeSession([FakeResponse(response)]),
    )

    outcome = client.import_package(package)

    assert outcome == {
        "responseStatus": "invalid",
        "reason": "invalid-agent-identity",
    }


def test_delete_agent_issues_native_minimalbots_delete() -> None:
    session = FakeSession([FakeResponse({}, status_code=204)])
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    client.delete_agent(AGENT_ID)

    call = session.calls[0]
    assert call["method"] == "DELETE"
    assert call["url"] == f"{HOST}/copilotstudio/minimalBots/api/{AGENT_ID}"
    assert call["params"] == {"api-version": agentbuilder.DEFAULT_API_VERSION}
    assert call["allow_redirects"] is False


def test_delete_agent_treats_missing_agent_as_idempotent_success() -> None:
    session = FakeSession([FakeResponse({}, status_code=404)])
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    client.delete_agent(AGENT_ID)

    assert len(session.calls) == 1


def test_delete_agent_raises_on_unexpected_status() -> None:
    session = FakeSession([FakeResponse({}, status_code=403)])
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    with pytest.raises(agentbuilder.AgentBuilderHTTPError, match="HTTP 403"):
        client.delete_agent(AGENT_ID)


def test_lists_ring_environments_with_agentbuilder_token() -> None:
    next_url = (
        "https://api.test.powerplatform.com/"
        "environmentmanagement/environments"
        "?api-version=2024-10-01&$skip=1"
    )
    session = FakeSession(
        [
            FakeResponse(
                {
                    "value": [
                        {
                            "id": ENVIRONMENT_ID,
                            "displayName": "First Environment",
                        }
                    ],
                    "@odata.nextlink": next_url,
                }
            ),
            FakeResponse(
                {
                    "value": [
                        {
                            "id": "00000000-0000-4000-8000-000000006666",
                            "displayName": "Second Environment",
                        }
                    ]
                }
            ),
        ]
    )

    environments = agentbuilder.list_environments(
        "fake-token",
        "test",
        session=session,
    )

    assert [environment["displayName"] for environment in environments] == [
        "First Environment",
        "Second Environment",
    ]
    assert [call["url"] for call in session.calls] == [
        (
            "https://api.test.powerplatform.com/"
            "environmentmanagement/environments"
        ),
        next_url,
    ]
    assert all(
        call["headers"]["Authorization"] == "Bearer fake-token"
        for call in session.calls
    )
    assert all(
        _non_auth_headers(call)
        == {
            "Accept": "application/json",
            "x-ms-client-name": "CopilotStudio",
        }
        for call in session.calls
    )


def test_ring_environment_listing_rejects_unsafe_next_link() -> None:
    session = FakeSession(
        [
            FakeResponse(
                {
                    "value": [],
                    "@odata.nextLink": (
                        "https://attacker.example/environmentmanagement/"
                        "environments"
                    ),
                }
            )
        ]
    )

    with pytest.raises(
        agentbuilder.AgentBuilderError,
        match="unsafe continuation URL",
    ):
        agentbuilder.list_environments(
            "fake-token",
            "test",
            session=session,
        )


def test_list_starter_packages_paginates_and_validates_shape() -> None:
    session = FakeSession(
        [
            FakeResponse(
                {
                    "packages": [{"packageId": "pkg-1", "name": "First"}],
                    "continuationToken": "page-2",
                }
            ),
            FakeResponse({"packages": [{"packageId": "pkg-2", "name": "Second"}]}),
        ]
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    packages = client.list_starter_packages()

    assert [package["packageId"] for package in packages] == ["pkg-1", "pkg-2"]
    assert session.calls[0]["url"].endswith(
        "/copilotstudio/minimalBots/agentStarterPackages"
    )
    assert session.calls[0]["params"] == {
        "api-version": agentbuilder.DEFAULT_API_VERSION,
        "pageSize": 200,
    }
    assert session.calls[1]["params"]["continuationToken"] == "page-2"


@pytest.mark.parametrize(
    "body",
    [
        {"packages": "not-a-list"},
        {"packages": [{"packageId": "ok"}, "not-a-dict"]},
        {"notPackages": []},
        ["not", "a", "dict"],
    ],
)
def test_list_starter_packages_rejects_malformed_shape(body: Any) -> None:
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=FakeSession([FakeResponse(body)]),
    )

    with pytest.raises(agentbuilder.AgentBuilderError, match="invalid shape"):
        client.list_starter_packages()


def test_list_starter_packages_rejects_non_string_continuation_token() -> None:
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=FakeSession(
            [FakeResponse({"packages": [], "continuationToken": 123})]
        ),
    )

    with pytest.raises(agentbuilder.AgentBuilderError, match="continuation token"):
        client.list_starter_packages()


def test_list_starter_packages_bounds_page_count() -> None:
    session = FakeSession(
        [
            FakeResponse({"packages": [], "continuationToken": "next"})
            for _ in range(3)
        ]
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    with pytest.raises(agentbuilder.AgentBuilderError, match="exceeded 3 pages"):
        client.list_starter_packages(max_pages=3)


def test_create_agent_from_starter_package_sends_live_proven_post() -> None:
    session = FakeSession(
        [
            FakeResponse(
                {
                    "botId": AGENT_ID,
                    "sourcePackage": {
                        "packageId": "pkg-1",
                        "schemaName": "gptagent_esshr",
                        "version": "1.0.0",
                    },
                },
                status_code=201,
            )
        ]
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    response = client.create_agent_from_starter_package("pkg-1")

    assert len(session.calls) == 1
    call = session.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith(
        "/copilotstudio/minimalBots/createFromStarterPackage"
    )
    assert call["params"] == {
        "api-version": agentbuilder.DEFAULT_API_VERSION
    }
    assert _non_auth_headers(call) == {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "x-ms-client-name": "CopilotStudio",
    }
    assert call["json"] == {"packageId": "pkg-1"}
    assert call["allow_redirects"] is False
    assert "POST" not in session.mounts["https://"].max_retries.allowed_methods
    # The client returns the raw response untouched -- no parsing, no
    # raising on a non-2xx status -- so the wrapper owns evidence
    # rendering and fuse disposition.
    assert response.json() == {
        "botId": AGENT_ID,
        "sourcePackage": {
            "packageId": "pkg-1",
            "schemaName": "gptagent_esshr",
            "version": "1.0.0",
        },
    }


def test_create_agent_from_starter_package_keeps_opaque_id_in_json_body() -> None:
    session = FakeSession(
        [FakeResponse({"botId": AGENT_ID, "sourcePackage": {}})]
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    client.create_agent_from_starter_package("pkg/weird?id#1 two")

    assert len(session.calls) == 1
    call = session.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith(
        "/copilotstudio/minimalBots/createFromStarterPackage"
    )
    assert call["json"] == {"packageId": "pkg/weird?id#1 two"}
    assert call["allow_redirects"] is False
    assert "POST" not in session.mounts["https://"].max_retries.allowed_methods


def test_create_agent_from_starter_package_does_not_raise_on_error_status() -> None:
    session = FakeSession(
        [FakeResponse({"error": {"code": "Conflict"}}, status_code=409)]
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    response = client.create_agent_from_starter_package("pkg-1")

    assert response.status_code == 409
    assert len(session.calls) == 1


def test_create_agent_from_starter_package_rejects_blank_package_id() -> None:
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=FakeSession([]),
    )

    with pytest.raises(ValueError, match="non-empty string"):
        client.create_agent_from_starter_package("   ")


def test_update_bot_entity_preserves_bot_and_requests_no_component_changes() -> None:
    response = FakeResponse({"botComponentChanges": []})
    session = FakeSession([response])
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )
    bot = {
        "$kind": "BotEntity",
        "cdsBotId": AGENT_ID,
        "configuration": {
            "gPTSettings": {"defaultSchemaName": "gptagent_ess"},
            "settings": {"alm.isAlmEnabled": True},
        },
        "unknownFutureField": {"preserve": True},
    }

    result = client.update_bot_entity(AGENT_ID, bot)

    assert result is response
    assert len(session.calls) == 1
    call = session.calls[0]
    assert call["method"] == "PUT"
    assert call["url"].endswith(
        f"/copilotstudio/minimalBots/api/{AGENT_ID}/components"
    )
    assert call["json"] == {"bot": bot, "botComponentChanges": []}
    assert call["params"] == {
        "api-version": agentbuilder.NATIVE_ALM_API_VERSION
    }
    assert _non_auth_headers(call) == {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "x-ms-client-name": "CopilotStudio",
    }
    assert call["allow_redirects"] is False
    assert "PUT" not in session.mounts["https://"].max_retries.allowed_methods


def test_publish_agent_uses_minimalbot_route_and_empty_json_body() -> None:
    session = FakeSession([FakeResponse({"validationPending": False})])
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    result = client.publish_agent(AGENT_ID)

    assert result == {"validationPending": False}
    assert len(session.calls) == 1
    call = session.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith(
        f"/copilotstudio/minimalBots/api/{AGENT_ID}/publish"
    )
    assert call["params"] == {
        "api-version": agentbuilder.NATIVE_ALM_API_VERSION
    }
    assert _non_auth_headers(call) == {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "x-ms-client-name": "CopilotStudio",
    }
    assert call["json"] == {}
    assert call["allow_redirects"] is False
    assert "POST" not in session.mounts["https://"].max_retries.allowed_methods


def test_publish_agent_normalizes_uppercase_validation_pending() -> None:
    session = FakeSession([FakeResponse({"ValidationPending": False})])
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    result = client.publish_agent(AGENT_ID)

    assert result["ValidationPending"] is False
    assert result["validationPending"] is False


def test_publish_agent_rejects_conflicting_validation_pending() -> None:
    session = FakeSession(
        [
            FakeResponse(
                {
                    "ValidationPending": False,
                    "validationPending": True,
                }
            )
        ]
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    with pytest.raises(
        agentbuilder.AgentBuilderError,
        match="conflicting ValidationPending",
    ):
        client.publish_agent(AGENT_ID)


def test_publish_agent_preserves_validation_response_on_http_error() -> None:
    raw_response = FakeResponse(
        {
            "Error": {
                "Code": "PublishValidationFailure",
                "Message": "Validation for the bot failed",
            }
        },
        status_code=400,
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=FakeSession([raw_response]),
    )

    with pytest.raises(agentbuilder.AgentBuilderHTTPError) as error:
        client.publish_agent(AGENT_ID)

    assert error.value.response is raw_response
    assert error.value.error_code == "PublishValidationFailure"


def test_http_403_is_explicit_without_echoing_response_body() -> None:
    session = FakeSession(
        [
            FakeResponse(
                {
                    "error": {
                        "code": "Forbidden",
                        "message": "sensitive platform detail",
                    }
                },
                status_code=403,
            )
        ]
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=session,
    )

    with pytest.raises(
        agentbuilder.AgentBuilderHTTPError,
        match="not authorized",
    ) as error:
        client.list_agent_pages()

    assert "sensitive platform detail" not in str(error.value)
    assert error.value.response is not None
    assert error.value.response.json()["error"]["message"] == (
        "sensitive platform detail"
    )


def test_http_error_carries_raw_response_without_leaking_it_into_str() -> None:
    raw_response = FakeResponse(
        {
            "error": {
                "code": "Forbidden",
                "message": "sensitive platform detail",
            }
        },
        status_code=403,
    )
    client = agentbuilder.AgentBuilderClient(
        HOST,
        "fake-token",
        ring="test",
        tenant_id="00000000-0000-4000-8000-000000009999",
        session=FakeSession([raw_response]),
    )

    with pytest.raises(agentbuilder.AgentBuilderHTTPError) as error:
        client.list_agent_pages()

    assert error.value.response is raw_response
    assert "sensitive platform detail" not in str(error.value)


def test_http_error_response_defaults_to_none_for_existing_callers() -> None:
    error = agentbuilder.AgentBuilderHTTPError("Agent listing", 500)

    assert error.response is None


def test_extracts_guid_from_default_and_regular_environment_names() -> None:
    assert list_environments.extract_environment_guid(
        f"Default-{ENVIRONMENT_ID}"
    ) == ENVIRONMENT_ID
    assert list_environments.extract_environment_guid(
        ENVIRONMENT_ID
    ) == ENVIRONMENT_ID
    assert list_environments.extract_environment_guid("legacy-name") is None


def test_reads_tenant_id_from_authenticated_access_token() -> None:
    tenant_id = "00000000-0000-4000-8000-000000009999"
    payload = base64.urlsafe_b64encode(
        json.dumps({"tid": tenant_id}).encode("utf-8")
    ).decode("ascii").rstrip("=")

    assert list_environments.tenant_id_from_access_token(
        f"header.{payload}.signature"
    ) == tenant_id


def test_agentbuilder_reads_tenant_id_from_authenticated_access_token() -> None:
    tenant_id = "00000000-0000-4000-8000-000000009999"
    payload = base64.urlsafe_b64encode(
        json.dumps({"tid": tenant_id}).encode("utf-8")
    ).decode("ascii").rstrip("=")

    assert agentbuilder.tenant_id_from_access_token(
        f"header.{payload}.signature"
    ) == tenant_id


def test_agentbuilder_rejects_unreadable_token_tenant() -> None:
    with pytest.raises(agentbuilder.AgentBuilderError, match="tenant identity"):
        agentbuilder.tenant_id_from_access_token("opaque-token")


@pytest.mark.parametrize("account,other_tenant", [
    ("maker@example.com", False),
    ("other@example.com", False),
    (None, False),
    ("maker@example.com", True),
])
@pytest.mark.parametrize("scope", [
    "read-scope",
    "https://service.powerapps.com//.default",
])
def test_dependency_auth_is_pinned_to_selected_account_and_tenant(
    monkeypatch, tmp_path, account, other_tenant, scope,
):
    from unittest.mock import Mock

    tenant = "00000000-0000-0000-0000-000000001111"
    token_tenant = ENVIRONMENT_ID if other_tenant else tenant
    payload = base64.urlsafe_b64encode(
        json.dumps({"tid": token_tenant}).encode()
    ).decode().rstrip("=")
    token = f"header.{payload}.signature"
    acquire = Mock(return_value=(token, account))
    monkeypatch.setattr(agentbuilder, "_acquire_token", acquire)
    kwargs = {
        "tenant_id": tenant, "ring": "prod", "account_hint": "maker@example.com",
        "cache_path": tmp_path / "original-cache.bin",
    }

    if account != "maker@example.com" or other_tenant:
        with pytest.raises(agentbuilder.AgentBuilderError, match="different"):
            agentbuilder.authenticate_flightcheck_dependency(scope, **kwargs)
    else:
        assert agentbuilder.authenticate_flightcheck_dependency(scope, **kwargs) == token
    assert acquire.call_args.kwargs["authority"].endswith(tenant)
    assert acquire.call_args.kwargs["cache_path"] == kwargs["cache_path"]
    assert acquire.call_args.kwargs["scopes"] == (scope,)


@pytest.mark.parametrize("cached", [False, True])
@pytest.mark.parametrize("scope,powerapps", [
    ("https://service.powerapps.com//.default", True),
    ("https://service.flow.microsoft.com//.default", False),
    ("https://orgmocktenant.crm.dynamics.com/user_impersonation", False),
    ("https://api.powerplatform.com/CopilotStudio.MinimalBot.Read", False),
])
def test_dependency_auth_selects_client_for_resource(
    monkeypatch, tmp_path, cached, scope, powerapps,
):
    from unittest.mock import ANY, Mock

    from flightcheck.pp_admin_client import CLIENT_ID as POWER_PLATFORM_CLIENT_ID

    account = {"username": "maker@example.test"}
    payload = base64.urlsafe_b64encode(
        json.dumps({"tid": ENVIRONMENT_ID}).encode()
    ).decode().rstrip("=")
    token = f"header.{payload}.signature"
    app = Mock()
    app.get_accounts.return_value = [account] if cached else []
    app.acquire_token_silent.return_value = {"access_token": token}
    app.acquire_token_interactive.return_value = {
        "access_token": token,
        "id_token_claims": {"preferred_username": account["username"]},
    }
    factory = Mock(return_value=app)
    monkeypatch.setattr(agentbuilder.msal, "PublicClientApplication", factory)

    assert agentbuilder.authenticate_flightcheck_dependency(
        scope, tenant_id=ENVIRONMENT_ID, ring="prod",
        account_hint=account["username"], cache_path=tmp_path / "cache.bin",
    ) == token

    factory.assert_called_once_with(
        POWER_PLATFORM_CLIENT_ID if powerapps else agentbuilder.CLIENT_ID,
        authority=f"https://login.microsoftonline.com/{ENVIRONMENT_ID}",
        token_cache=ANY,
    )
    if cached:
        app.acquire_token_silent.assert_called_once_with([scope], account=account)
        app.acquire_token_interactive.assert_not_called()
    else:
        app.acquire_token_silent.assert_not_called()
        app.acquire_token_interactive.assert_called_once_with(
            scopes=[scope], login_hint=account["username"],
        )


def test_dependency_auth_requires_known_account_before_login(monkeypatch):
    from unittest.mock import Mock

    acquire = Mock()
    monkeypatch.setattr(agentbuilder, "_acquire_token", acquire)

    with pytest.raises(ValueError, match="verified account"):
        agentbuilder.authenticate_flightcheck_dependency(
            "read-scope", tenant_id=ENVIRONMENT_ID, ring="prod", account_hint="",
        )

    acquire.assert_not_called()


def test_first_run_authentication_returns_selected_token_tenant(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    tenant_id = "00000000-0000-4000-8000-000000009999"
    payload = base64.urlsafe_b64encode(
        json.dumps({"tid": tenant_id}).encode("utf-8")
    ).decode("ascii").rstrip("=")
    token = f"header.{payload}.signature"
    observed: dict[str, Any] = {}

    class FakeApp:
        def __init__(self, client_id, *, authority, token_cache) -> None:
            observed["client_id"] = client_id
            observed["authority"] = authority
            observed["cache"] = token_cache

        def get_accounts(self):
            return []

        def acquire_token_interactive(self, *, scopes, prompt):
            observed["scopes"] = scopes
            observed["prompt"] = prompt
            return {
                "access_token": token,
                "id_token_claims": {
                    "preferred_username": "maker@example.test",
                },
            }

    monkeypatch.setattr(
        agentbuilder.msal,
        "PublicClientApplication",
        FakeApp,
    )

    result = agentbuilder.authenticate_selected_tenant(
        "prod",
        cache_path=tmp_path / "token-cache.bin",
    )

    assert result == (token, tenant_id)
    assert observed["authority"].endswith("/organizations")
    assert observed["prompt"] == "select_account"
    assert observed["scopes"] == [
        "https://api.powerplatform.com/"
        "CopilotStudio.MinimalBot.ReadWrite"
    ]
    assert (
        "DA_AGENTBUILDER_AUTH_JSON:"
        '{"account": "maker@example.test"}'
        in capsys.readouterr().out
    )


def test_selected_tenant_authentication_reuses_one_cached_account(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    tenant_id = "00000000-0000-4000-8000-000000009999"
    payload = base64.urlsafe_b64encode(
        json.dumps({"tid": tenant_id}).encode("utf-8")
    ).decode("ascii").rstrip("=")
    token = f"header.{payload}.signature"
    account = {"username": "maker@example.test"}
    observed: dict[str, Any] = {}

    class FakeApp:
        def __init__(self, _client_id, *, authority, token_cache) -> None:
            observed["authority"] = authority
            observed["cache"] = token_cache

        def get_accounts(self):
            return [account]

        def acquire_token_silent(self, scopes, *, account):
            observed["scopes"] = scopes
            observed["account"] = account
            return {"access_token": token}

        def acquire_token_interactive(self, **_kwargs):
            raise AssertionError("one cached account should be reused")

    monkeypatch.setattr(
        agentbuilder.msal,
        "PublicClientApplication",
        FakeApp,
    )

    result = agentbuilder.authenticate_selected_tenant(
        "prod",
        cache_path=tmp_path / "token-cache.bin",
    )

    assert result == (token, tenant_id)
    assert observed["account"] is account
    assert (
        "DA_AGENTBUILDER_AUTH_JSON:"
        '{"account": "maker@example.test"}'
        in capsys.readouterr().out
    )


def test_flightcheck_authentication_returns_identity_without_emitting_it(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    tenant_id = "00000000-0000-4000-8000-000000009999"
    payload = base64.urlsafe_b64encode(
        json.dumps({"tid": tenant_id}).encode("utf-8")
    ).decode("ascii").rstrip("=")
    token = f"header.{payload}.signature"

    class FakeApp:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def get_accounts(self):
            return []

        def acquire_token_interactive(self, **_kwargs):
            return {
                "access_token": token,
                "id_token_claims": {
                    "preferred_username": "maker@example.test",
                },
            }

    monkeypatch.setattr(
        agentbuilder.msal,
        "PublicClientApplication",
        FakeApp,
    )

    result = agentbuilder.authenticate_flightcheck(
        "prod",
        cache_path=tmp_path / "token-cache.bin",
        emit_account_identity=False,
        return_account_identity=True,
    )

    assert result == (token, tenant_id, "maker@example.test")
    assert "maker@example.test" not in capsys.readouterr().out


def test_cached_account_names_are_distinct_and_sorted(
    tmp_path,
    monkeypatch,
) -> None:
    class FakeCache:
        def find(self, credential_type):
            assert credential_type == agentbuilder.msal.TokenCache.CredentialType.ACCOUNT
            return [
                {"username": "test.user@example.test"},
                {"username": "Corp.User@example.com"},
                {"username": "corp.user@example.com"},
                {"local_account_id": "identifier-only"},
            ]

    monkeypatch.setattr(
        agentbuilder,
        "_load_token_cache",
        lambda path: FakeCache(),
    )

    assert agentbuilder.cached_account_names(
        tmp_path / "token-cache.bin"
    ) == [
        "Corp.User@example.com",
        "test.user@example.test",
    ]


def _seed_cache_source(tmp_path: Path) -> tuple[Path, Path]:
    source = tmp_path / ".agentbuilder_token_cache.bin"
    destination = tmp_path / ".token_cache.bin"
    cache = agentbuilder.msal.SerializableTokenCache()
    account = {
        "home_account_id": "local-account",
        "environment": "login.microsoftonline.com",
        "realm": "test-tenant",
        "username": "maker@example.test",
    }
    cache.modify(
        agentbuilder.msal.TokenCache.CredentialType.ACCOUNT,
        account,
        account,
    )
    content = json.loads(cache.serialize())
    content["RefreshToken"] = {"synthetic": {"secret": "synthetic-test-token"}}
    content["UnknownMetadata"] = {"preserve": True}
    source.write_text(json.dumps(content), encoding="utf-8")
    return source, destination


def test_seed_shared_token_cache_copies_complete_cache_without_authenticating(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, destination = _seed_cache_source(tmp_path)

    def reject_auth(*args, **kwargs):
        pytest.fail("Local cache seeding must not instantiate an auth client.")

    monkeypatch.setattr(agentbuilder.msal, "PublicClientApplication", reject_auth)

    result = agentbuilder.seed_shared_token_cache(
        "MAKER@example.test",
        cache_path=source,
        shared_cache_path=destination,
    )

    assert result == {
        "outcome": "copied",
        "account": "maker@example.test",
        "sourceCache": str(source),
        "sharedCache": str(destination),
    }
    assert destination.read_bytes() == source.read_bytes()
    assert agentbuilder.cached_account_names(destination) == ["maker@example.test"]
    snapshot = destination.read_bytes()
    source.write_bytes(snapshot + b"\n")
    assert destination.read_bytes() == snapshot
    destination.write_text("independent shared cache", encoding="utf-8")
    assert json.loads(source.read_text())["UnknownMetadata"] == {"preserve": True}
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        ".agentbuilder_token_cache.bin",
        ".token_cache.bin",
    ]


def test_seed_shared_token_cache_preserves_existing_destination_without_source(
    tmp_path: Path,
) -> None:
    source = tmp_path / "missing-cache.bin"
    destination = tmp_path / ".token_cache.bin"
    destination.write_bytes(b"existing cache must not be read or overwritten")

    result = agentbuilder.seed_shared_token_cache(
        "maker@example.test",
        cache_path=source,
        shared_cache_path=destination,
    )

    assert result == {
        "outcome": "already-exists",
        "sharedCache": str(destination),
    }
    assert destination.read_bytes() == b"existing cache must not be read or overwritten"


@pytest.mark.parametrize("account", ["", "   ", "other@example.test"])
def test_seed_shared_token_cache_requires_selected_cached_account(
    tmp_path: Path,
    account: str,
) -> None:
    source, destination = _seed_cache_source(tmp_path)

    with pytest.raises(ValueError, match="[Aa]ccount"):
        agentbuilder.seed_shared_token_cache(
            account,
            cache_path=source,
            shared_cache_path=destination,
        )

    assert not destination.exists()
    assert list(tmp_path.iterdir()) == [source]


@pytest.mark.parametrize("content", [None, b"not-json"])
def test_seed_shared_token_cache_reports_missing_or_unreadable_source(
    tmp_path: Path,
    content: bytes | None,
) -> None:
    source = tmp_path / "source.bin"
    destination = tmp_path / "destination.bin"
    if content is not None:
        source.write_bytes(content)

    with pytest.raises((OSError, ValueError)):
        agentbuilder.seed_shared_token_cache(
            "maker@example.test",
            cache_path=source,
            shared_cache_path=destination,
        )

    assert not destination.exists()


def test_seed_shared_token_cache_never_overwrites_concurrently_created_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, destination = _seed_cache_source(tmp_path)
    real_link = agentbuilder.os.link

    def competing_link(temporary: Path, target: Path) -> None:
        assert temporary.read_bytes() == source.read_bytes()
        assert not target.exists()
        target.write_bytes(b"concurrent cache")
        real_link(temporary, target)

    monkeypatch.setattr(agentbuilder.os, "link", competing_link)

    result = agentbuilder.seed_shared_token_cache(
        "maker@example.test",
        cache_path=source,
        shared_cache_path=destination,
    )

    assert result["outcome"] == "already-exists"
    assert destination.read_bytes() == b"concurrent cache"
    assert len(list(tmp_path.iterdir())) == 2


def test_seed_shared_token_cache_preserves_publication_failure_and_cleans_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, destination = _seed_cache_source(tmp_path)
    failure = PermissionError("cache publication denied")

    def reject_link(*args, **kwargs):
        raise failure

    monkeypatch.setattr(agentbuilder.os, "link", reject_link)

    with pytest.raises(PermissionError) as caught:
        agentbuilder.seed_shared_token_cache(
            "maker@example.test",
            cache_path=source,
            shared_cache_path=destination,
        )

    assert caught.value is failure
    assert list(tmp_path.iterdir()) == [source]


def test_seed_shared_token_cache_never_publishes_incomplete_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, destination = _seed_cache_source(tmp_path)
    failure = OSError("cache flush failed")

    def reject_flush(*args):
        assert not destination.exists()
        raise failure

    monkeypatch.setattr(agentbuilder.os, "fsync", reject_flush)

    with pytest.raises(OSError) as caught:
        agentbuilder.seed_shared_token_cache(
            "maker@example.test",
            cache_path=source,
            shared_cache_path=destination,
        )

    assert caught.value is failure
    assert list(tmp_path.iterdir()) == [source]


@pytest.mark.parametrize("publication_fails", [True, False])
def test_seed_shared_token_cache_keeps_cleanup_failure_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    publication_fails: bool,
) -> None:
    source, destination = _seed_cache_source(tmp_path)
    real_unlink = Path.unlink
    primary = PermissionError("cache publication denied")

    def reject_link(*args, **kwargs):
        raise primary

    def reject_cleanup(path: Path, *args, **kwargs):
        if path.suffix == ".tmp":
            raise PermissionError("temporary cache cleanup denied")
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", reject_cleanup)
    if publication_fails:
        monkeypatch.setattr(agentbuilder.os, "link", reject_link)

    with pytest.raises(PermissionError) as caught:
        agentbuilder.seed_shared_token_cache(
            "maker@example.test",
            cache_path=source,
            shared_cache_path=destination,
        )

    if publication_fails:
        assert caught.value is primary
        assert "temporary cache cleanup denied" in caught.value.__notes__[0]
        assert not destination.exists()
    else:
        assert "temporary cache cleanup denied" in str(caught.value)
        assert "Shared cache was copied" in caught.value.__notes__[0]
        assert destination.read_bytes() == source.read_bytes()
    for path in tmp_path.iterdir():
        if path.suffix == ".tmp":
            real_unlink(path)


def test_selected_tenant_authentication_prompts_for_multiple_cached_accounts(
    tmp_path,
    monkeypatch,
) -> None:
    tenant_id = "00000000-0000-4000-8000-000000009999"
    payload = base64.urlsafe_b64encode(
        json.dumps({"tid": tenant_id}).encode("utf-8")
    ).decode("ascii").rstrip("=")
    token = f"header.{payload}.signature"
    observed: dict[str, Any] = {}

    class FakeApp:
        def __init__(self, _client_id, *, authority, token_cache) -> None:
            observed["authority"] = authority
            observed["cache"] = token_cache

        def get_accounts(self):
            return [
                {"username": "corp.user@example.com"},
                {"username": "test.user@example.test"},
            ]

        def acquire_token_silent(self, *_args, **_kwargs):
            raise AssertionError("ambiguous cache must not be reused")

        def acquire_token_interactive(self, **kwargs):
            observed["interactive"] = kwargs
            return {"access_token": token}

    monkeypatch.setattr(
        agentbuilder.msal,
        "PublicClientApplication",
        FakeApp,
    )

    result = agentbuilder.authenticate_selected_tenant(
        "prod",
        cache_path=tmp_path / "token-cache.bin",
    )

    assert result == (token, tenant_id)
    assert observed["interactive"]["prompt"] == "select_account"


@pytest.mark.parametrize("read_connectivity", [False, True])
def test_account_hint_selects_matching_cached_test_tenant_user(
    tmp_path,
    monkeypatch,
    read_connectivity,
) -> None:
    selected = {
        "username": "test.user@example.test",
        "local_account_id": "test-user-id",
    }
    other = {"username": "corp.user@example.com"}
    observed: dict[str, Any] = {}

    class FakeApp:
        def __init__(self, _client_id, *, authority, token_cache) -> None:
            observed["authority"] = authority
            observed["cache"] = token_cache

        def get_accounts(self):
            return [other, selected]

        def acquire_token_silent(self, scopes, *, account):
            observed["scopes"] = scopes
            observed["account"] = account
            return {"access_token": "test-token"}

        def acquire_token_interactive(self, **_kwargs):
            raise AssertionError("the matching cached account should be reused")

    monkeypatch.setattr(
        agentbuilder.msal,
        "PublicClientApplication",
        FakeApp,
    )

    result = agentbuilder.authenticate(
        "00000000-0000-4000-8000-000000009999",
        "prod",
        cache_path=tmp_path / "token-cache.bin",
        account_hint="test.user@example.test",
        scopes=(
            agentbuilder.connectivity_read_scopes("prod")
            if read_connectivity
            else None
        ),
    )

    assert result == "test-token"
    assert observed["account"] is selected
    assert observed["scopes"] == [
        (
            "https://api.powerplatform.com/Connectivity.Connections.Read"
            if read_connectivity
            else "https://api.powerplatform.com/CopilotStudio.MinimalBot.ReadWrite"
        )
    ]


def test_account_hint_prepopulates_interactive_selection(
    tmp_path,
    monkeypatch,
) -> None:
    observed: dict[str, Any] = {}

    class FakeApp:
        def __init__(self, _client_id, *, authority, token_cache) -> None:
            observed["authority"] = authority
            observed["cache"] = token_cache

        def get_accounts(self):
            return []

        def acquire_token_interactive(self, **kwargs):
            observed["interactive"] = kwargs
            return {
                "access_token": "test-token",
                "id_token_claims": {
                    "preferred_username": "test.user@example.test",
                },
            }

    monkeypatch.setattr(
        agentbuilder.msal,
        "PublicClientApplication",
        FakeApp,
    )

    result = agentbuilder.authenticate(
        "00000000-0000-4000-8000-000000009999",
        "prod",
        cache_path=tmp_path / "token-cache.bin",
        account_hint="test.user@example.test",
    )

    assert result == "test-token"
    assert observed["interactive"]["login_hint"] == "test.user@example.test"
    assert "prompt" not in observed["interactive"]


def test_account_hint_rejects_different_interactive_account(
    tmp_path,
    monkeypatch,
) -> None:
    class FakeApp:
        def __init__(self, *_args, **_kwargs):
            pass

        def get_accounts(self):
            return []

        def acquire_token_interactive(self, **_kwargs):
            return {
                "access_token": "test-token",
                "id_token_claims": {
                    "preferred_username": "other.user@example.test",
                },
            }

    monkeypatch.setattr(
        agentbuilder.msal,
        "PublicClientApplication",
        FakeApp,
    )

    with pytest.raises(
        agentbuilder.AgentBuilderError,
        match="different account",
    ):
        agentbuilder.authenticate(
            "00000000-0000-4000-8000-000000009999",
            "prod",
            cache_path=tmp_path / "token-cache.bin",
            account_hint="test.user@example.test",
            require_account_identity=True,
        )


def test_account_hint_rejects_unverifiable_interactive_account(
    tmp_path,
    monkeypatch,
) -> None:
    class FakeApp:
        def __init__(self, *_args, **_kwargs):
            pass

        def get_accounts(self):
            return []

        def acquire_token_interactive(self, **_kwargs):
            return {"access_token": "test-token"}

    monkeypatch.setattr(
        agentbuilder.msal,
        "PublicClientApplication",
        FakeApp,
    )

    with pytest.raises(
        agentbuilder.AgentBuilderError,
        match="could not verify",
    ):
        agentbuilder.authenticate(
            "00000000-0000-4000-8000-000000009999",
            "prod",
            cache_path=tmp_path / "token-cache.bin",
            account_hint="test.user@example.test",
            require_account_identity=True,
        )


def test_required_account_identity_fails_before_cache_persistence(
    tmp_path,
    monkeypatch,
) -> None:
    persisted = False

    class FakeCache:
        has_state_changed = True

    class FakeApp:
        def __init__(self, *_args, **_kwargs):
            pass

        def get_accounts(self):
            return []

        def acquire_token_interactive(self, **_kwargs):
            return {"access_token": "test-token"}

    def persist(*_args, **_kwargs):
        nonlocal persisted
        persisted = True

    monkeypatch.setattr(agentbuilder, "_load_token_cache", lambda _path: FakeCache())
    monkeypatch.setattr(agentbuilder, "_persist_token_cache", persist)
    monkeypatch.setattr(
        agentbuilder.msal,
        "PublicClientApplication",
        FakeApp,
    )

    with pytest.raises(
        agentbuilder.AgentBuilderError,
        match="could not verify the actual signed-in account",
    ):
        agentbuilder.authenticate(
            "00000000-0000-4000-8000-000000009999",
            "prod",
            cache_path=tmp_path / "token-cache.bin",
            return_account_identity=True,
            require_account_identity=True,
        )

    assert persisted is False


def _interactive_app(monkeypatch, result):
    class FakeApp:
        def __init__(self, *_args, **_kwargs):
            pass

        def get_accounts(self):
            return []

        def acquire_token_interactive(self, **_kwargs):
            return dict(result)

    monkeypatch.setattr(
        agentbuilder.msal,
        "PublicClientApplication",
        FakeApp,
    )


_OTHER_ACCOUNT = {
    "access_token": "test-token",
    "id_token_claims": {"preferred_username": "other.user@example.test"},
}
_NO_IDENTITY = {"access_token": "test-token"}


@pytest.mark.parametrize("result", [_OTHER_ACCOUNT, _NO_IDENTITY])
def test_account_hint_stays_a_preference_by_default(
    tmp_path,
    monkeypatch,
    result,
) -> None:
    _interactive_app(monkeypatch, result)

    token = agentbuilder.authenticate(
        "00000000-0000-4000-8000-000000009999",
        "prod",
        cache_path=tmp_path / "token-cache.bin",
        account_hint="test.user@example.test",
    )

    assert token == "test-token"


@pytest.mark.parametrize(
    ("result", "message"),
    [
        (_OTHER_ACCOUNT, "different account"),
        (_NO_IDENTITY, "could not verify"),
    ],
)
def test_opt_in_account_verification_rejects_mismatch_or_unverifiable(
    tmp_path,
    monkeypatch,
    result,
    message,
) -> None:
    _interactive_app(monkeypatch, result)

    with pytest.raises(agentbuilder.AgentBuilderError, match=message):
        agentbuilder.authenticate_flightcheck(
            "prod",
            cache_path=tmp_path / "token-cache.bin",
            account_hint="test.user@example.test",
            require_account_identity=True,
        )


@pytest.mark.parametrize("result", [_OTHER_ACCOUNT, _NO_IDENTITY])
def test_non_opt_in_callers_keep_lenient_account_hint(
    tmp_path,
    monkeypatch,
    result,
) -> None:
    _interactive_app(monkeypatch, result)

    for call in (
        lambda: agentbuilder.authenticate_flightcheck(
            "prod",
            cache_path=tmp_path / "token-cache.bin",
            account_hint="test.user@example.test",
        ),
        lambda: agentbuilder.authenticate_selected_tenant(
            "prod",
            cache_path=tmp_path / "token-cache.bin",
            account_hint="test.user@example.test",
        ),
        lambda: agentbuilder.authenticate_agent_inventory(
            "prod",
            cache_path=tmp_path / "token-cache.bin",
            account_hint="test.user@example.test",
        ),
    ):
        try:
            call()
        except agentbuilder.AgentBuilderError as exc:
            # The test tokens are not JWTs, so tenant extraction may fail; the
            # account check itself must not be what rejects them.
            assert "account" not in str(exc).lower()


def test_interactive_fallback_reports_interactive_account_not_stale_cache(
    tmp_path,
    monkeypatch,
) -> None:
    cached = {"username": "cached@example.test"}

    class FakeApp:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def get_accounts(self):
            return [cached]

        def acquire_token_silent(self, _scopes, *, account):
            assert account is cached
            return {"error": "interaction_required"}

        def acquire_token_interactive(self, **_kwargs):
            return {
                "access_token": "interactive-token",
                "id_token_claims": {
                    "preferred_username": "interactive@example.test",
                },
            }

    monkeypatch.setattr(
        agentbuilder.msal,
        "PublicClientApplication",
        FakeApp,
    )

    with pytest.raises(
        agentbuilder.AgentBuilderError,
        match="different account",
    ):
        agentbuilder._acquire_token(
            authority=(
                "https://login.microsoftonline.com/"
                "00000000-0000-4000-8000-000000009999"
            ),
            ring="prod",
            cache_path=tmp_path / "token-cache.bin",
            force_account_selection=False,
            account_hint="cached@example.test",
            emit_account_identity=False,
            return_account_identity=True,
            require_account_identity=True,
        )


def test_interactive_fallback_without_identity_does_not_use_stale_cache(
    tmp_path,
    monkeypatch,
) -> None:
    cached = {"username": "cached@example.test"}

    class FakeApp:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def get_accounts(self):
            return [cached]

        def acquire_token_silent(self, _scopes, *, account):
            assert account is cached
            return {"error": "interaction_required"}

        def acquire_token_interactive(self, **_kwargs):
            return {"access_token": "interactive-token"}

    monkeypatch.setattr(
        agentbuilder.msal,
        "PublicClientApplication",
        FakeApp,
    )

    with pytest.raises(
        agentbuilder.AgentBuilderError,
        match="could not verify",
    ):
        agentbuilder._acquire_token(
            authority=(
                "https://login.microsoftonline.com/"
                "00000000-0000-4000-8000-000000009999"
            ),
            ring="prod",
            cache_path=tmp_path / "token-cache.bin",
            force_account_selection=False,
            account_hint="cached@example.test",
            emit_account_identity=False,
            return_account_identity=True,
            require_account_identity=True,
        )


def test_account_hint_preserves_interactive_authentication_error(
    tmp_path,
    monkeypatch,
) -> None:
    class FakeApp:
        def __init__(self, _client_id, *, authority, token_cache) -> None:
            pass

        def get_accounts(self):
            return []

        def acquire_token_interactive(self, **_kwargs):
            return {
                "error": "access_denied",
            }

    monkeypatch.setattr(
        agentbuilder.msal,
        "PublicClientApplication",
        FakeApp,
    )

    with pytest.raises(agentbuilder.AgentBuilderError, match="access_denied"):
        agentbuilder.authenticate(
            "00000000-0000-4000-8000-000000009999",
            "prod",
            cache_path=tmp_path / "token-cache.bin",
            account_hint="test.user@example.test",
        )


def test_targeted_authentication_can_force_account_selection(
    tmp_path,
    monkeypatch,
) -> None:
    observed: dict[str, Any] = {}

    class FakeApp:
        def __init__(self, client_id, *, authority, token_cache) -> None:
            observed["client_id"] = client_id
            observed["authority"] = authority
            observed["cache"] = token_cache

        def get_accounts(self):
            return [{"username": "cached@example.com"}]

        def acquire_token_silent(self, *_args, **_kwargs):
            raise AssertionError("forced selection must not use cached account")

        def acquire_token_interactive(self, *, scopes, prompt):
            observed["scopes"] = scopes
            observed["prompt"] = prompt
            return {"access_token": "selected-token"}

    monkeypatch.setattr(
        agentbuilder.msal,
        "PublicClientApplication",
        FakeApp,
    )

    result = agentbuilder.authenticate(
        "00000000-0000-4000-8000-000000009999",
        "prod",
        cache_path=tmp_path / "token-cache.bin",
        force_account_selection=True,
    )

    assert result == "selected-token"
    assert observed["authority"].endswith(
        "/00000000-0000-4000-8000-000000009999"
    )
    assert observed["prompt"] == "select_account"
