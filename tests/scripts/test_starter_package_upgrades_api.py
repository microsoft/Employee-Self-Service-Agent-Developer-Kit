# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Preview and single-submission apply transport for starter package upgrades."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
import requests
import responses

from starter_package_upgrades.client import DEFAULT_API_VERSION, AgentBuilderHTTPError
from starter_package_upgrades import api

AGENT_ID = "8D2C7A41-3F0E-4B8A-9C55-0F6F3E2B9A10"
BASE = "https://api.example/copilotstudio/minimalBots/8d2c7a41-3f0e-4b8a-9c55-0f6f3e2b9a10/starterPackageUpgrade"
BODY = {"changeToken": "token", "targetTitleVersion": "rev-2"}


def client(api_version: str | None = "2024-10-01") -> Any:
    return SimpleNamespace(
        host="https://api.example",
        session=requests.Session(),
        headers={"Authorization": "Bearer test-token", "x-ms-client": "ess"},
        api_version=api_version,
    )


def test_preview_posts_without_a_body_to_the_canonical_route() -> None:
    with responses.RequestsMock() as http:
        http.add("POST", f"{BASE}/preview", json={"updateAvailable": False})

        assert api.preview(client(None), AGENT_ID) == {"updateAvailable": False}
        request = http.calls[0].request

    assert request.params == {"api-version": DEFAULT_API_VERSION}
    assert request.body is None
    assert request.headers["Authorization"] == "Bearer test-token"


@pytest.mark.parametrize("response", [{"status": 404, "json": {"error": {"code": "NotFound"}}},
                                      {"status": 302, "headers": {"Location": "https://elsewhere.example"}}])
def test_preview_failures_raise_http_errors_without_following_redirects(response: dict[str, Any]) -> None:
    with responses.RequestsMock() as http:
        http.add("POST", f"{BASE}/preview", **response)

        with pytest.raises(AgentBuilderHTTPError) as raised:
            api.preview(client(), AGENT_ID)
        assert len(http.calls) == 1

    assert raised.value.status_code == response["status"]


def test_preview_rejects_a_non_object_response() -> None:
    with responses.RequestsMock() as http:
        http.add("POST", f"{BASE}/preview", json=["not", "an", "object"])

        with pytest.raises(api.AgentBuilderError):
            api.preview(client(), AGENT_ID)


def test_agent_id_must_be_a_guid() -> None:
    with pytest.raises(ValueError):
        api.preview(client(), "../other")


def test_apply_acknowledgement_keeps_the_service_response() -> None:
    with responses.RequestsMock() as http:
        http.add("POST", f"{BASE}/apply", json={"sourcePackage": {"title": {"currentVersion": "rev-2"}}})

        outcome = api.apply_once(client(), AGENT_ID, BODY)
        request = http.calls[0].request

    assert (outcome.status, outcome.http_status) == ("acknowledged", 200)
    assert outcome.body == {"sourcePackage": {"title": {"currentVersion": "rev-2"}}}
    assert json.loads(request.body) == BODY
    assert request.headers["Content-Type"] == "application/json"
    assert request.params == {"api-version": "2024-10-01"}


@pytest.mark.parametrize(
    ("response", "status", "http_status"),
    [
        ({"status": 200, "body": "accepted"}, "uncertain", 200),
        ({"status": 202, "json": {}}, "uncertain", 202),
        ({"status": 412, "json": {"error": {"code": "StaleDraft"}},
          "headers": {"x-ms-service-request-id": "req-1", "x-ms-correlation-request-id": "corr-1"}}, "rejected", 412),
        ({"status": 409, "json": {}}, "rejected", 409),
        ({"status": 413, "json": {}}, "rejected", 413),
        ({"status": 405, "json": {}}, "rejected", 405),
        ({"status": 404, "json": {}}, "rejected", 404),
        ({"status": 403, "json": {}}, "rejected", 403),
        ({"status": 400, "json": {}}, "rejected", 400),
        ({"status": 500, "json": {}}, "uncertain", 500),
        ({"status": 504, "body": ""}, "uncertain", 504),
        ({"status": 429, "json": {}}, "uncertain", 429),
        ({"status": 307, "headers": {"Location": f"{BASE}/apply"}}, "uncertain", 307),
    ],
    ids=["200-not-json", "202", "412", "409", "413", "405", "404", "403", "400", "500", "504", "429", "redirect"],
)
def test_apply_classifies_responses_without_retrying(response: dict[str, Any], status: str, http_status: int) -> None:
    with responses.RequestsMock() as http:
        http.add("POST", f"{BASE}/apply", **response)

        outcome = api.apply_once(client(), AGENT_ID, BODY)
        assert len(http.calls) == 1

    assert (outcome.status, outcome.http_status) == (status, http_status)
    if http_status == 412:
        assert outcome.as_dict()["errorCode"] == "StaleDraft"
        assert (outcome.request_id, outcome.correlation_id) == ("req-1", "corr-1")


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (requests.ConnectTimeout("connect timed out"), "not_sent"),
        (requests.ReadTimeout("read timed out"), "uncertain"),
        (requests.ConnectionError("connection reset"), "uncertain"),
    ],
)
def test_apply_transport_failures_are_never_reported_as_rejections(error: Exception, status: str) -> None:
    with responses.RequestsMock() as http:
        http.add("POST", f"{BASE}/apply", body=error)

        outcome = api.apply_once(client(), AGENT_ID, BODY)
        assert len(http.calls) == 1

    assert outcome.status == status
    assert outcome.body is None
    assert "test-token" not in json.dumps(outcome.as_dict())


def test_apply_requires_an_object_body() -> None:
    with pytest.raises(ValueError):
        api.apply_once(client(), AGENT_ID, ["not", "an", "object"])  # type: ignore[arg-type]
