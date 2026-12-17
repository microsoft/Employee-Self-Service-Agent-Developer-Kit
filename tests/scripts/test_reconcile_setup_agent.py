# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

from __future__ import annotations

import json
from pathlib import Path

import pytest

import reconcile_setup_agent as reconcile
from agentbuilder import AgentBuilderError, AgentBuilderHTTPError, RING_CONFIG


ENVIRONMENT_ID = "00000000-0000-4000-8000-000000001111"
AGENT_ID = "00000000-0000-4000-8000-000000002222"


def _environment_host(ring: str = "prod") -> str:
    compact = ENVIRONMENT_ID.replace("-", "")
    config = RING_CONFIG[ring]
    split = int(config["primary_split"])
    return (
        f"https://{compact[:split]}.{compact[split:]}."
        f"{config['host_suffix']}"
    )


@pytest.mark.parametrize(
    ("schema_name", "expected"),
    [
        (
            "msdyn_copilotforemployeeselfservice",
            "solution-backed-ess",
        ),
        (
            "msdyn_copilotforemployeeselfservicecore",
            "solution-backed-ess",
        ),
        (
            "msdyn_copilotforemployeeselfservicedahr",
            "solution-backed-ess",
        ),
        (
            "msdyn_copilotforemployeeselfservicecustomsuffix",
            "solution-backed-ess",
        ),
        (
            "gptagent_copilotforemployeeselfservice",
            "da-ga",
        ),
        (
            "gptagent_copilotforemployeeselfservicehr",
            "da-ga",
        ),
        (
            "gptagent_copilotforemployeeselfservicecustomsuffix",
            "da-ga",
        ),
        ("gptagent_employee_self_service", "unknown"),
        (
            "MSDYN_COPILOTFOREMPLOYEESELFSERVICEDAHR",
            "solution-backed-ess",
        ),
        (
            "GPTAGENT_COPILOTFOREMPLOYEESELFSERVICEIT",
            "da-ga",
        ),
        (None, "unknown"),
    ],
)
def test_classifies_supported_schema_prefixes(
    schema_name: str | None,
    expected: str,
) -> None:
    assert reconcile.classify_schema_name(schema_name) == expected


def test_known_native_identity_preserves_product_evidence() -> None:
    result = reconcile.known_native_identity(
        "gptagent_copilotforemployeeselfservicehr"
    )

    assert result == {
        "backend": "native",
        "outcome": "found",
        "evidence": "provided-native",
        "productFamily": "da-ga",
        "identity": {
            "schemaName": "gptagent_copilotforemployeeselfservicehr",
        },
    }


@pytest.mark.parametrize(
    ("agent", "expected_identity", "observation", "cause_type"),
    [
        (
            {"displayName": "Employee Self-Service"},
            {"displayName": "Employee Self-Service"},
            "field-absent",
            "SchemaNameFieldAbsent",
        ),
        (
            {
                "displayName": "Employee Self-Service",
                "schemaName": None,
            },
            {
                "displayName": "Employee Self-Service",
                "schemaName": None,
            },
            "null",
            "SchemaNameNull",
        ),
        (
            {
                "displayName": "Employee Self-Service",
                "schemaName": "  ",
            },
            {
                "displayName": "Employee Self-Service",
                "schemaName": "",
            },
            "empty",
            "SchemaNameEmpty",
        ),
    ],
)
def test_native_identity_summary_preserves_unresolved_schema_observation(
    agent: dict[str, object],
    expected_identity: dict[str, object],
    observation: str,
    cause_type: str,
) -> None:
    result = reconcile._native_identity_summary(
        agent,
        evidence="minimalbot-components",
    )

    assert result["outcome"] == "found"
    assert result["identity"] == expected_identity
    assert "productFamily" not in result
    assert result["productIdentity"] == {
        "outcome": "uncertain",
        "stage": "schema-identity",
        "source": "minimalbot-components",
        "observation": observation,
        "error": {
            "causes": [
                {
                    "type": cause_type,
                    "message": result["productIdentity"]["error"]["causes"][0][
                        "message"
                    ],
                }
            ]
        },
    }


def test_native_identity_summary_does_not_read_dataverse_aliases() -> None:
    result = reconcile._native_identity_summary(
        {
            "fullBotName": "Alias display name",
            "schemaname": "gptagent_copilotforemployeeselfservicehr",
            "ismanaged": True,
        },
        evidence="minimalbot-components",
    )

    assert result["identity"] == {}
    assert "productFamily" not in result
    assert result["productIdentity"]["observation"] == "field-absent"


def test_native_probe_returns_selected_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        reconcile,
        "_probe_native_agent",
        lambda *_args, **_kwargs: (
            {
                "displayName": "Employee Self-Service HR",
                "schemaName": "gptagent_copilotforemployeeselfservicehr",
                "managedProperties": {"isManaged": True},
            },
            "minimalbot-components",
            None,
        ),
    )
    result = reconcile.reconcile_selected_agent(
        environment_id=ENVIRONMENT_ID,
        agent_id=AGENT_ID,
        ring="prod",
        probe="native",
    )

    assert result == {
        "backend": "native",
        "outcome": "found",
        "evidence": "minimalbot-components",
        "productFamily": "da-ga",
        "identity": {
            "displayName": "Employee Self-Service HR",
            "schemaName": "gptagent_copilotforemployeeselfservicehr",
            "isManaged": True,
        },
    }


@pytest.mark.parametrize(
    ("arguments", "error"),
    [
        (["--probe", "dataverse"], "invalid choice: 'dataverse'"),
        (
            ["--probe", "native", "--dataverse-url", "https://example.crm.dynamics.com"],
            "unrecognized arguments: --dataverse-url",
        ),
    ],
)
def test_setup_rejects_retired_dataverse_arguments_before_lookup(
    arguments: list[str],
    error: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        reconcile,
        "reconcile_selected_agent",
        lambda **_kwargs: pytest.fail("Rejected options must not inspect the agent."),
    )

    with pytest.raises(SystemExit) as exc:
        reconcile.main([
            "--environment-id", ENVIRONMENT_ID,
            "--agent-id", AGENT_ID,
            "--ring", "prod",
            *arguments,
        ])

    assert exc.value.code == 2
    assert error in capsys.readouterr().err


def test_setup_rejects_retired_probe_before_target_validation() -> None:
    with pytest.raises(ValueError, match="Probe must be 'native'"):
        reconcile.reconcile_selected_agent(
            environment_id="invalid-environment",
            agent_id=AGENT_ID,
            ring="prod",
            probe="dataverse",
        )


def test_native_probe_uses_component_identity_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeClient:
        def get_agent(self, agent_id: str) -> dict[str, object]:
            raise AssertionError("Direct agent lookup must not precede components.")

        def fetch_components(self, agent_id: str) -> dict[str, object]:
            assert agent_id == AGENT_ID
            return {
                "bot": {
                    "cdsBotId": AGENT_ID,
                    "displayName": "Employee Self-Service (HR)",
                    "schemaName": (
                        "gptagent_copilotforemployeeselfservicehr"
                    ),
                }
            }

    monkeypatch.setattr(
        reconcile,
        "authenticate_flightcheck",
        lambda *_args, **_kwargs: ("token", "tenant"),
    )
    monkeypatch.setattr(
        reconcile,
        "derive_environment_host",
        lambda *_args, **_kwargs: "https://environment.example.com",
    )
    monkeypatch.setattr(
        reconcile,
        "AgentBuilderClient",
        lambda *_args, **_kwargs: FakeClient(),
    )

    result = reconcile.probe_native_identity(
        environment_id=ENVIRONMENT_ID,
        agent_id=AGENT_ID,
        ring="preprod",
    )

    assert result == {
        "backend": "native",
        "outcome": "found",
        "evidence": "minimalbot-components",
        "productFamily": "da-ga",
        "identity": {
            "displayName": "Employee Self-Service (HR)",
            "schemaName": "gptagent_copilotforemployeeselfservicehr",
        },
    }


def test_native_probe_keeps_found_identity_when_component_schema_is_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeClient:
        def get_agent(self, agent_id: str) -> dict[str, object]:
            raise AssertionError("Direct agent lookup must not precede components.")

        def fetch_components(self, agent_id: str) -> dict[str, object]:
            assert agent_id == AGENT_ID
            return {
                "bot": {
                    "cdsBotId": AGENT_ID,
                    "displayName": "Employee Self-Service",
                }
            }

    monkeypatch.setattr(
        reconcile,
        "authenticate_flightcheck",
        lambda *_args, **_kwargs: ("token", "tenant"),
    )
    monkeypatch.setattr(
        reconcile,
        "derive_environment_host",
        lambda *_args, **_kwargs: "https://environment.example.com",
    )
    monkeypatch.setattr(
        reconcile,
        "AgentBuilderClient",
        lambda *_args, **_kwargs: FakeClient(),
    )

    result = reconcile.probe_native_identity(
        environment_id=ENVIRONMENT_ID,
        agent_id=AGENT_ID,
        ring="preprod",
    )

    assert result["outcome"] == "found"
    assert result["identity"] == {"displayName": "Employee Self-Service"}
    assert "productFamily" not in result
    assert result["productIdentity"]["outcome"] == "uncertain"
    assert result["productIdentity"]["source"] == "minimalbot-components"
    assert result["productIdentity"]["observation"] == "field-absent"


def test_native_probe_rejects_mismatched_component_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeClient:
        def get_agent(self, agent_id: str) -> dict[str, object]:
            raise AssertionError("Direct agent lookup must not precede components.")

        def fetch_components(self, agent_id: str) -> dict[str, object]:
            assert agent_id == AGENT_ID
            return {
                "bot": {
                    "cdsBotId": "00000000-0000-4000-8000-000000009999",
                    "schemaName": (
                        "gptagent_copilotforemployeeselfservicehr"
                    ),
                }
            }

    monkeypatch.setattr(
        reconcile,
        "authenticate_flightcheck",
        lambda *_args, **_kwargs: ("token", "tenant"),
    )
    monkeypatch.setattr(
        reconcile,
        "derive_environment_host",
        lambda *_args, **_kwargs: "https://environment.example.com",
    )
    monkeypatch.setattr(
        reconcile,
        "AgentBuilderClient",
        lambda *_args, **_kwargs: FakeClient(),
    )

    result = reconcile.probe_native_identity(
        environment_id=ENVIRONMENT_ID,
        agent_id=AGENT_ID,
        ring="preprod",
    )

    assert result["backend"] == "native"
    assert result["outcome"] == "uncertain"
    assert result["stage"] == "agent-lookup"
    assert (
        result["error"]["causes"][0]["message"]
        == "Component fetch returned identity for a different agent."
    )


@pytest.mark.parametrize(
    "schema_name",
    [
        "gptagent_copilotforemployeeselfservicehr",
        "gptagent_copilotforemployeeselfserviceit",
    ],
)
def test_native_probe_completes_missing_schema_from_dev_configuration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    schema_name: str,
) -> None:
    observed: list[tuple[str, str]] = []

    class FakeClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def get_agent(self, agent_id: str) -> dict:
            observed.append(("agent", agent_id))
            return {
                "botId": agent_id,
                "fullBotName": "Employee Self-Service",
                "realm": "Dev",
                "managedProperties": {"isManaged": True},
            }

        def get_dev_configuration(self, agent_id: str) -> dict:
            observed.append(("config", agent_id))
            return {
                "cdsBotId": agent_id,
                "realm": "Dev",
                "schemaName": schema_name,
            }

    monkeypatch.setattr(
        reconcile,
        "authenticate_flightcheck",
        lambda *_args, **_kwargs: ("token", "tenant"),
    )
    monkeypatch.setattr(reconcile, "AgentBuilderClient", FakeClient)

    result = reconcile.probe_native_identity(
        environment_id=ENVIRONMENT_ID,
        agent_id=AGENT_ID,
        ring="prod",
        kit_root=tmp_path,
        host=_environment_host(),
    )

    assert observed == [("agent", AGENT_ID), ("config", AGENT_ID)]
    assert result["outcome"] == "found"
    assert result["productFamily"] == "da-ga"
    assert result["identity"]["schemaName"] == schema_name
    assert result["identity"]["displayName"] == "Employee Self-Service"


def test_native_direct_schema_skips_configuration_lookup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def get_agent(self, agent_id: str) -> dict:
            return {
                "botId": agent_id,
                "fullBotName": "Employee Self-Service (HR)",
                "realm": "Dev",
                "schemaName": "gptagent_copilotforemployeeselfservicehr",
            }

        def get_dev_configuration(self, _agent_id: str) -> dict:
            pytest.fail("Configuration lookup is unnecessary with direct schema.")

    monkeypatch.setattr(
        reconcile,
        "authenticate_flightcheck",
        lambda *_args, **_kwargs: ("token", "tenant"),
    )
    monkeypatch.setattr(reconcile, "AgentBuilderClient", FakeClient)

    result = reconcile.probe_native_identity(
        environment_id=ENVIRONMENT_ID,
        agent_id=AGENT_ID,
        ring="prod",
        kit_root=tmp_path,
        host=_environment_host(),
    )

    assert result["outcome"] == "found"
    assert result["productFamily"] == "da-ga"


@pytest.mark.parametrize("config_result", [{}, {"schemaName": ""}])
def test_native_probe_missing_configuration_schema_is_uncertain(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    config_result: dict,
) -> None:
    class FakeClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def get_agent(self, agent_id: str) -> dict:
            return {
                "botId": agent_id,
                "fullBotName": "Employee Self-Service (HR)",
                "realm": "Dev",
            }

        def get_dev_configuration(self, _agent_id: str) -> dict:
            return {
                "cdsBotId": AGENT_ID,
                "realm": "Dev",
                **config_result,
            }

    monkeypatch.setattr(
        reconcile,
        "authenticate_flightcheck",
        lambda *_args, **_kwargs: ("token", "tenant"),
    )
    monkeypatch.setattr(reconcile, "AgentBuilderClient", FakeClient)

    result = reconcile.probe_native_identity(
        environment_id=ENVIRONMENT_ID,
        agent_id=AGENT_ID,
        ring="prod",
        kit_root=tmp_path,
        host=_environment_host(),
    )

    assert result["outcome"] == "uncertain"
    assert result["stage"] == "identity-completion"
    assert "productFamily" not in result
    assert "identity" not in result


def test_native_probe_configuration_failure_is_uncertain(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def get_agent(self, agent_id: str) -> dict:
            return {
                "botId": agent_id,
                "fullBotName": "Employee Self-Service (HR)",
                "realm": "Dev",
            }

        def get_dev_configuration(self, _agent_id: str) -> dict:
            raise AgentBuilderError("Dev configuration unavailable")

    monkeypatch.setattr(
        reconcile,
        "authenticate_flightcheck",
        lambda *_args, **_kwargs: ("token", "tenant"),
    )
    monkeypatch.setattr(reconcile, "AgentBuilderClient", FakeClient)

    result = reconcile.probe_native_identity(
        environment_id=ENVIRONMENT_ID,
        agent_id=AGENT_ID,
        ring="prod",
        kit_root=tmp_path,
        host=_environment_host(),
    )

    assert result["outcome"] == "uncertain"
    assert result["stage"] == "identity-completion"
    assert result["error"]["causes"][0]["type"] == "NativeIdentityIncomplete"
    assert result["error"]["causes"][1]["type"] == "AgentBuilderError"


@pytest.mark.parametrize(
    "agent",
    [
        {
            "botId": "00000000-0000-4000-8000-000000009999",
            "realm": "Dev",
            "schemaName": "gptagent_copilotforemployeeselfservicehr",
        },
        {
            "botId": AGENT_ID,
            "realm": "Prod",
            "schemaName": "gptagent_copilotforemployeeselfservicehr",
        },
        {
            "realm": "Dev",
            "schemaName": "gptagent_copilotforemployeeselfservicehr",
        },
    ],
)
def test_native_direct_schema_requires_exact_dev_identity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    agent: dict,
) -> None:
    class FakeClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def get_agent(self, _agent_id: str) -> dict:
            return agent

        def get_dev_configuration(self, _agent_id: str) -> dict:
            pytest.fail("Direct schema path must not call Dev configuration.")

    monkeypatch.setattr(
        reconcile,
        "authenticate_flightcheck",
        lambda *_args, **_kwargs: ("token", "tenant"),
    )
    monkeypatch.setattr(reconcile, "AgentBuilderClient", FakeClient)

    result = reconcile.probe_native_identity(
        environment_id=ENVIRONMENT_ID,
        agent_id=AGENT_ID,
        ring="prod",
        kit_root=tmp_path,
        host=_environment_host(),
    )

    assert result["outcome"] == "uncertain"
    assert result["stage"] == "identity-completion"
    assert "productFamily" not in result


@pytest.mark.parametrize("schema_name", [{"bad": "shape"}, ["bad"], 42])
def test_native_direct_schema_rejects_non_string_shape(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    schema_name: object,
) -> None:
    class FakeClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def get_agent(self, agent_id: str) -> dict:
            return {
                "botId": agent_id,
                "realm": "Dev",
                "schemaName": schema_name,
            }

    monkeypatch.setattr(
        reconcile,
        "authenticate_flightcheck",
        lambda *_args, **_kwargs: ("token", "tenant"),
    )
    monkeypatch.setattr(reconcile, "AgentBuilderClient", FakeClient)

    result = reconcile.probe_native_identity(
        environment_id=ENVIRONMENT_ID,
        agent_id=AGENT_ID,
        ring="prod",
        kit_root=tmp_path,
        host=_environment_host(),
    )

    assert result["outcome"] == "uncertain"
    assert result["stage"] == "identity-completion"
    assert "invalid schema-name shape" in result["error"]["causes"][0]["message"]


@pytest.mark.parametrize(
    "configuration",
    [
        {
            "cdsBotId": "00000000-0000-4000-8000-000000009999",
            "realm": "Dev",
            "schemaName": "gptagent_copilotforemployeeselfservicehr",
        },
        {
            "cdsBotId": AGENT_ID,
            "realm": "Prod",
            "schemaName": "gptagent_copilotforemployeeselfservicehr",
        },
        {
            "realm": "Dev",
            "schemaName": "gptagent_copilotforemployeeselfservicehr",
        },
        {
            "cdsBotId": "not-a-guid",
            "realm": "Dev",
            "schemaName": "gptagent_copilotforemployeeselfservicehr",
        },
    ],
)
def test_native_configuration_schema_requires_exact_dev_identity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    configuration: dict,
) -> None:
    class FakeClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def get_agent(self, agent_id: str) -> dict:
            return {
                "botId": agent_id,
                "fullBotName": "Employee Self-Service (HR)",
                "realm": "Dev",
            }

        def get_dev_configuration(self, _agent_id: str) -> dict:
            return configuration

    monkeypatch.setattr(
        reconcile,
        "authenticate_flightcheck",
        lambda *_args, **_kwargs: ("token", "tenant"),
    )
    monkeypatch.setattr(reconcile, "AgentBuilderClient", FakeClient)

    result = reconcile.probe_native_identity(
        environment_id=ENVIRONMENT_ID,
        agent_id=AGENT_ID,
        ring="prod",
        kit_root=tmp_path,
        host=_environment_host(),
    )

    assert result["outcome"] == "uncertain"
    assert result["stage"] == "identity-completion"
    assert "productFamily" not in result


@pytest.mark.parametrize("schema_name", [{"bad": "shape"}, ["bad"], 42])
def test_native_configuration_rejects_non_string_schema(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    schema_name: object,
) -> None:
    class FakeClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def get_agent(self, agent_id: str) -> dict:
            return {
                "botId": agent_id,
                "realm": "Dev",
                "fullBotName": "Employee Self-Service",
            }

        def get_dev_configuration(self, agent_id: str) -> dict:
            return {
                "cdsBotId": agent_id,
                "realm": "Dev",
                "schemaName": schema_name,
            }

    monkeypatch.setattr(
        reconcile,
        "authenticate_flightcheck",
        lambda *_args, **_kwargs: ("token", "tenant"),
    )
    monkeypatch.setattr(reconcile, "AgentBuilderClient", FakeClient)

    result = reconcile.probe_native_identity(
        environment_id=ENVIRONMENT_ID,
        agent_id=AGENT_ID,
        ring="prod",
        kit_root=tmp_path,
        host=_environment_host(),
    )

    assert result["outcome"] == "uncertain"
    assert result["stage"] == "identity-completion"
    assert "invalid schema-name shape" in result["error"]["causes"][0]["message"]


def test_native_probe_rejects_host_for_different_environment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    other_environment = "00000000-0000-4000-8000-000000009999"
    compact = other_environment.replace("-", "")
    config = RING_CONFIG["prod"]
    split = int(config["primary_split"])
    wrong_host = (
        f"https://{compact[:split]}.{compact[split:]}."
        f"{config['host_suffix']}"
    )

    monkeypatch.setattr(
        reconcile,
        "authenticate_flightcheck",
        lambda *_args, **_kwargs: ("token", "tenant"),
    )
    monkeypatch.setattr(
        reconcile,
        "AgentBuilderClient",
        lambda *_args, **_kwargs: pytest.fail(
            "Mismatched environment host must be rejected before probing."
        ),
    )

    result = reconcile.probe_native_identity(
        environment_id=ENVIRONMENT_ID,
        agent_id=AGENT_ID,
        ring="prod",
        kit_root=tmp_path,
        host=wrong_host,
    )

    assert result["outcome"] == "uncertain"
    assert result["stage"] == "identity-completion"
    assert "does not match" in result["error"]["causes"][0]["message"]


@pytest.mark.parametrize(
    ("status_code", "outcome"),
    [
        (401, "authentication-required"),
        (403, "access-denied"),
        (404, "not-found"),
        (500, "uncertain"),
    ],
)
def test_native_probe_preserves_http_failure_class(
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    outcome: str,
) -> None:
    def fail_native(*_args, **_kwargs):
        raise AgentBuilderHTTPError(
            "Direct agent lookup",
            status_code,
            error_code="ObjectNotFound" if status_code == 404 else "Failure",
            request_id="request-123",
        )

    monkeypatch.setattr(reconcile, "_probe_native_agent", fail_native)

    result = reconcile.probe_native_identity(
        environment_id=ENVIRONMENT_ID,
        agent_id=AGENT_ID,
        ring="prod",
    )

    assert result["backend"] == "native"
    assert result["outcome"] == outcome
    assert result["stage"] == "agent-lookup"
    assert result["error"]["statusCode"] == status_code
    assert result["error"]["errorCode"]
    assert result["error"]["requestId"] == "request-123"
    assert result["error"]["causes"][0]["type"] == "AgentBuilderHTTPError"


def test_native_transport_failure_is_uncertain_and_keeps_cause_chain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    try:
        raise OSError("socket closed")
    except OSError as cause:
        failure = AgentBuilderError("native lookup unavailable")
        failure.__cause__ = cause

    monkeypatch.setattr(
        reconcile,
        "_probe_native_agent",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(failure),
    )

    result = reconcile.probe_native_identity(
        environment_id=ENVIRONMENT_ID,
        agent_id=AGENT_ID,
        ring="prod",
    )

    assert result["outcome"] == "uncertain"
    assert [item["type"] for item in result["error"]["causes"]] == [
        "AgentBuilderError",
        "OSError",
    ]


def test_compatible_kit_result_is_release_pinned_and_side_by_side() -> None:
    windows = reconcile.compatible_kit_result("Windows")
    posix = reconcile.compatible_kit_result("Darwin")

    assert windows["outcome"] == "available"
    assert windows["releaseTag"] == "cea-v1.0.0-rc.1"
    assert "/cea-v1.0.0-rc.1/setup/bootstrap.ps1" in windows[
        "recoveryCommand"
    ]
    assert "-Branch cea-v1.0.0-rc.1" in windows["recoveryCommand"]
    assert (
        "-InstallRoot (Join-Path $env:USERPROFILE 'source-cea')"
        in windows["recoveryCommand"]
    )
    assert posix["recoveryShell"] == "bash"
    assert 'ESS_ADK_INSTALL_ROOT="$HOME/source-cea"' in posix[
        "recoveryCommand"
    ]


def test_release_manifest_rejects_a_moving_branch(tmp_path: Path) -> None:
    manifest = tmp_path / "releases.json"
    manifest.write_text(
        json.dumps(
            {
                "products": {
                    "cea": {
                        "repository": (
                            "microsoft/Employee-Self-Service-Agent-Developer-Kit"
                        ),
                        "releaseTag": "main-ca",
                        "installRoot": "source-cea",
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="safe pinned release"):
        reconcile.build_recovery_command("Windows", manifest)


def test_cli_emits_one_bounded_known_native_result(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = reconcile.main(
        [
            "--known-native-schema",
            "gptagent_copilotforemployeeselfservicehr",
        ]
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert output.startswith(reconcile.RESULT_PREFIX)
    result = json.loads(output.removeprefix(reconcile.RESULT_PREFIX))
    assert result["backend"] == "native"
    assert result["outcome"] == "found"
    assert result["productFamily"] == "da-ga"


def test_cli_accepts_native_probe(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fake_probe(*args: object) -> tuple[dict[str, str], str, None]:
        assert args[:4] == (ENVIRONMENT_ID, AGENT_ID, "prod", "maker@example.com")
        return (
            {"schemaName": "gptagent_copilotforemployeeselfservicehr"},
            "minimalbot-components",
            None,
        )

    monkeypatch.setattr(reconcile, "_probe_native_agent", fake_probe)

    exit_code = reconcile.main(
        [
            "--probe", "native",
            "--environment-id", ENVIRONMENT_ID,
            "--agent-id", AGENT_ID,
            "--ring", "prod",
            "--account", "maker@example.com",
        ]
    )

    result = json.loads(capsys.readouterr().out.removeprefix(reconcile.RESULT_PREFIX))
    assert exit_code == 0
    assert result["backend"] == "native"
    assert result["outcome"] == "found"
    assert result["productFamily"] == "da-ga"


def test_cli_rejects_partial_native_probe(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        reconcile,
        "reconcile_selected_agent",
        lambda **_kwargs: pytest.fail("Invalid probe options must not inspect the agent."),
    )

    with pytest.raises(SystemExit) as exc:
        reconcile.main(
            [
                "--probe", "n",
                "--environment-id", ENVIRONMENT_ID,
                "--agent-id", AGENT_ID,
                "--ring", "prod",
            ]
        )

    assert exc.value.code == 2
    assert "invalid choice: 'n'" in capsys.readouterr().err


def test_cli_rejects_probe_without_exact_identity(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = reconcile.main(["--probe", "native", "--ring", "prod"])

    assert exit_code == 2
    assert "Environment ID and agent ID are required" in capsys.readouterr().out


def test_compatible_kit_failure_is_not_success_shaped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        reconcile,
        "build_recovery_command",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            ValueError("manifest unavailable")
        ),
    )

    result = reconcile.compatible_kit_result("Windows")

    assert result["outcome"] == "unavailable"
    assert "recoveryCommand" not in result
    assert result["error"]["causes"][0]["type"] == "ValueError"
