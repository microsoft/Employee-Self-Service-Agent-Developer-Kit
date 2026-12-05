# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Starter package upgrade preview and single-submission apply transport."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
import uuid

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from agentbuilder import (
    DEFAULT_API_VERSION,
    AgentBuilderError,
    AgentBuilderHTTPError,
    _response_error,
)


TIMEOUT_SECONDS = 180

# Responses that prove the service refused the request without applying it.
DEFINITIVE_REJECTIONS = frozenset({400, 401, 403, 404, 405, 409})


def _params(client: Any) -> dict[str, str]:
    return {"api-version": getattr(client, "api_version", None) or DEFAULT_API_VERSION}


def _route(client: Any, agent_id: str, operation: str) -> str:
    agent_id = str(uuid.UUID(agent_id))
    return f"{client.host}/copilotstudio/minimalBots/{agent_id}/starterPackageUpgrade/{operation}"


def _json_object(response: requests.Response, operation: str) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        raise AgentBuilderError(f"{operation} returned a non-JSON response.") from None
    if not isinstance(body, dict):
        raise AgentBuilderError(f"{operation} returned an invalid shape.")
    return body


def preview(client: Any, agent_id: str) -> dict[str, Any]:
    """Compute the upgrade preview. The service does not write during preview."""
    response = client.session.request(
        "POST",
        _route(client, agent_id, "preview"),
        params=_params(client),
        headers=dict(client.headers),
        timeout=TIMEOUT_SECONDS,
        allow_redirects=False,
    )
    if not 200 <= response.status_code < 300:
        _response_error(response, "Starter package upgrade preview")
    return _json_object(response, "Starter package upgrade preview")


@dataclass(frozen=True)
class ApplyOutcome:
    """How a single apply submission ended.

    status is one of:
    - acknowledged: the service returned a successful JSON object;
    - rejected: the service refused the request, so nothing was applied;
    - not_sent: the connection was never established;
    - uncertain: the request may or may not have been applied.
    """

    status: str
    http_status: int | None = None
    error_code: str | None = None
    request_id: str | None = None
    correlation_id: str | None = None
    detail: str | None = None
    body: dict[str, Any] | None = field(default=None, repr=False)

    def as_dict(self) -> dict[str, Any]:
        result = {
            "status": self.status,
            "httpStatus": self.http_status,
            "errorCode": self.error_code,
            "requestId": self.request_id,
            "correlationId": self.correlation_id,
            "detail": self.detail,
        }
        return {key: value for key, value in result.items() if value is not None}


def apply_once(client: Any, agent_id: str, body: dict[str, Any]) -> ApplyOutcome:
    """Submit one reviewed apply request without redirects or transport replay."""
    url = _route(client, agent_id, "apply")
    if not isinstance(body, dict):
        raise ValueError("The apply request must be a JSON object.")
    with requests.Session() as session:
        session.mount("https://", HTTPAdapter(max_retries=Retry(total=0)))
        session.trust_env = client.session.trust_env
        session.verify = client.session.verify
        session.cert = client.session.cert
        session.proxies.update(client.session.proxies)
        try:
            response = session.request(
                "POST",
                url,
                params=_params(client),
                headers={**client.headers, "Content-Type": "application/json"},
                json=body,
                timeout=TIMEOUT_SECONDS,
                allow_redirects=False,
            )
        except requests.ConnectTimeout as exc:
            return ApplyOutcome("not_sent", detail=f"The connection timed out: {type(exc).__name__}.")
        except requests.RequestException as exc:
            return ApplyOutcome("uncertain", detail=f"The request didn't complete: {type(exc).__name__}.")

        if 200 <= response.status_code < 300:
            try:
                acknowledgement = _json_object(response, "Starter package upgrade apply")
            except AgentBuilderError as exc:
                return ApplyOutcome("uncertain", http_status=response.status_code, detail=str(exc))
            return ApplyOutcome("acknowledged", http_status=response.status_code, body=acknowledgement)
        try:
            _response_error(response, "Starter package upgrade apply")
        except AgentBuilderHTTPError as exc:
            status = "rejected" if exc.status_code in DEFINITIVE_REJECTIONS else "uncertain"
            return ApplyOutcome(
                status,
                http_status=exc.status_code,
                error_code=exc.error_code,
                request_id=exc.request_id,
                correlation_id=exc.correlation_id,
                detail=str(exc),
            )
    raise AssertionError("unreachable")
