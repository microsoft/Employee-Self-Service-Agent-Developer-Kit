# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Tests for safe MCP configuration materialization."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

import pytest

import mcp_config
from planner.plan_model import Plan


REPO_ROOT = Path(__file__).resolve().parents[2]
SOLUTION_ROOT = REPO_ROOT / "solutions" / "ess-maker-skills"


def _write_json(path: Path, document: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def _defaults(*names: str) -> dict:
    return {
        "servers": {
            name: {
                "command": "python",
                "args": [f"{name}.py"],
            }
            for name in names
        }
    }


def test_materialize_defaults_is_idempotent_and_adds_new_catalog_servers(
    tmp_path: Path,
) -> None:
    defaults_path = tmp_path / mcp_config.DEFAULTS_PATH
    _write_json(defaults_path, _defaults("first"))

    created = mcp_config.materialize_defaults(tmp_path)
    first_content = (tmp_path / mcp_config.CONFIG_PATH).read_bytes()
    unchanged = mcp_config.materialize_defaults(tmp_path)
    assert (tmp_path / mcp_config.CONFIG_PATH).read_bytes() == first_content

    _write_json(defaults_path, _defaults("first", "second"))
    updated = mcp_config.materialize_defaults(tmp_path)
    config = json.loads((tmp_path / mcp_config.CONFIG_PATH).read_text())

    assert created["action"] == "created"
    assert created["addedServers"] == ["first"]
    assert unchanged["action"] == "unchanged"
    assert (tmp_path / mcp_config.CONFIG_PATH).read_bytes() != first_content
    assert updated["addedServers"] == ["second"]
    assert list(config["servers"]) == ["first", "second"]


def test_materialize_defaults_preserves_unknown_content(tmp_path: Path) -> None:
    _write_json(tmp_path / mcp_config.DEFAULTS_PATH, _defaults("bundled"))
    _write_json(
        tmp_path / mcp_config.CONFIG_PATH,
        {
            "inputs": [
                {
                    "id": "customToken",
                    "type": "promptString",
                    "password": True,
                }
            ],
            "servers": {"custom": {"type": "http", "url": "https://example.com"}},
            "customTopLevelField": {"enabled": True},
        },
    )

    mcp_config.materialize_defaults(tmp_path)
    config = json.loads((tmp_path / mcp_config.CONFIG_PATH).read_text())

    assert config["customTopLevelField"] == {"enabled": True}
    assert config["inputs"][0]["id"] == "customToken"
    assert config["servers"]["custom"]["url"] == "https://example.com"
    assert "bundled" in config["servers"]


def test_materialize_defaults_updates_untouched_managed_definition(
    tmp_path: Path,
) -> None:
    defaults_path = tmp_path / mcp_config.DEFAULTS_PATH
    _write_json(defaults_path, _defaults("bundled"))
    mcp_config.materialize_defaults(tmp_path)

    changed_defaults = _defaults("bundled")
    changed_defaults["servers"]["bundled"]["args"] = ["new.py"]
    _write_json(defaults_path, changed_defaults)

    result = mcp_config.materialize_defaults(tmp_path)
    config = json.loads((tmp_path / mcp_config.CONFIG_PATH).read_text())

    assert result["updatedServers"] == ["bundled"]
    assert config["servers"]["bundled"]["args"] == ["new.py"]


def test_materialize_defaults_preserves_local_override(tmp_path: Path) -> None:
    defaults_path = tmp_path / mcp_config.DEFAULTS_PATH
    config_path = tmp_path / mcp_config.CONFIG_PATH
    _write_json(defaults_path, _defaults("bundled"))
    mcp_config.materialize_defaults(tmp_path)

    config = json.loads(config_path.read_text())
    config["servers"]["bundled"]["args"] = ["local.py"]
    _write_json(config_path, config)
    changed_defaults = _defaults("bundled")
    changed_defaults["servers"]["bundled"]["args"] = ["new.py"]
    _write_json(defaults_path, changed_defaults)

    result = mcp_config.materialize_defaults(tmp_path)
    preserved = json.loads(config_path.read_text())

    assert result["action"] == "unchanged"
    assert result["preservedServerOverrides"] == ["bundled"]
    assert preserved["servers"]["bundled"]["args"] == ["local.py"]


def test_materialize_defaults_resolves_the_active_python_interpreter(
    tmp_path: Path,
) -> None:
    defaults = _defaults("bundled")
    defaults["servers"]["bundled"]["command"] = "{pythonExecutable}"
    _write_json(tmp_path / mcp_config.DEFAULTS_PATH, defaults)

    mcp_config.materialize_defaults(tmp_path)
    config = json.loads((tmp_path / mcp_config.CONFIG_PATH).read_text())

    assert config["servers"]["bundled"]["command"] == os.path.abspath(sys.executable)


def test_configured_environment_override_survives_default_rematerialization(
    tmp_path: Path,
) -> None:
    defaults = _defaults("Example")
    _write_json(tmp_path / mcp_config.DEFAULTS_PATH, defaults)
    _write_json(
        tmp_path / "src/mcp/example/mcp.server.json",
        {
            "id": "example",
            "serverName": "Example",
            "server": defaults["servers"]["Example"],
        },
    )

    mcp_config.materialize_defaults(tmp_path)
    mcp_config.configure_server(
        "example",
        ["--env", "EXAMPLE_MODE=custom"],
        tmp_path,
    )
    result = mcp_config.materialize_defaults(tmp_path)
    config = json.loads((tmp_path / mcp_config.CONFIG_PATH).read_text())

    assert result["preservedServerOverrides"] == ["Example"]
    assert config["servers"]["Example"]["env"] == {"EXAMPLE_MODE": "custom"}


def test_invalid_generated_config_fails_without_writing(tmp_path: Path) -> None:
    _write_json(tmp_path / mcp_config.DEFAULTS_PATH, _defaults("bundled"))
    config_path = tmp_path / mcp_config.CONFIG_PATH
    config_path.parent.mkdir(parents=True, exist_ok=True)
    invalid = '{"servers": {}}\n{"servers": {}}\n'
    config_path.write_text(invalid, encoding="utf-8")

    with pytest.raises(mcp_config.McpConfigError, match="not valid JSON"):
        mcp_config.materialize_defaults(tmp_path)

    assert config_path.read_text(encoding="utf-8") == invalid


def test_duplicate_json_keys_fail_without_writing(tmp_path: Path) -> None:
    _write_json(tmp_path / mcp_config.DEFAULTS_PATH, _defaults("bundled"))
    config_path = tmp_path / mcp_config.CONFIG_PATH
    config_path.parent.mkdir(parents=True, exist_ok=True)
    invalid = (
        '{"servers":{"custom":{"command":"first"},'
        '"custom":{"command":"second"}}}\n'
    )
    config_path.write_text(invalid, encoding="utf-8")

    with pytest.raises(mcp_config.McpConfigError, match="duplicate JSON key"):
        mcp_config.materialize_defaults(tmp_path)

    assert config_path.read_text(encoding="utf-8") == invalid


def test_validate_reports_missing_and_configured_server(tmp_path: Path) -> None:
    assert mcp_config.validate_config("bundled", tmp_path)["status"] == "missing-file"

    _write_json(
        tmp_path / mcp_config.CONFIG_PATH,
        {"servers": {"other": {"command": "python"}}},
    )
    assert (
        mcp_config.validate_config("bundled", tmp_path)["status"]
        == "missing-server"
    )

    _write_json(
        tmp_path / mcp_config.CONFIG_PATH,
        {"servers": {"bundled": {"command": "python"}}},
    )
    assert mcp_config.validate_config("bundled", tmp_path)["status"] == "configured"


def test_configure_contextual_server_preserves_other_servers_and_inputs(
    tmp_path: Path,
) -> None:
    _write_json(
        tmp_path / "src/mcp/example/mcp.server.json",
        {
            "id": "example",
            "serverName": "Example",
            "parameters": {
                "endpoint": {
                    "argument": "--endpoint",
                    "format": "https-url",
                    "stripTrailingSlash": True,
                    "required": True,
                }
            },
            "inputs": [
                {
                    "id": "examplePassword",
                    "type": "promptString",
                    "password": True,
                }
            ],
            "server": {
                "type": "http",
                "url": "{endpoint}/mcp",
            },
        },
    )
    _write_json(
        tmp_path / mcp_config.CONFIG_PATH,
        {
            "inputs": [{"id": "custom", "type": "promptString"}],
            "servers": {"custom": {"command": "custom"}},
        },
    )

    result = mcp_config.configure_server(
        "example",
        ["--endpoint", "https://example.com/"],
        tmp_path,
    )
    config = json.loads((tmp_path / mcp_config.CONFIG_PATH).read_text())

    assert result == {
        "action": "updated",
        "path": ".vscode/mcp.json",
        "server": "Example",
    }
    assert config["servers"]["custom"] == {"command": "custom"}
    assert config["servers"]["Example"]["url"] == "https://example.com/mcp"
    assert [item["id"] for item in config["inputs"]] == [
        "custom",
        "examplePassword",
    ]


def test_shipped_contextual_descriptors_render_complete_servers(
    tmp_path: Path,
) -> None:
    for name in ("dataverse", "servicenow"):
        source = SOLUTION_ROOT / "src" / "mcp" / name / "mcp.server.json"
        destination = tmp_path / "src" / "mcp" / name / "mcp.server.json"
        destination.parent.mkdir(parents=True)
        shutil.copyfile(source, destination)

    mcp_config.configure_server(
        "dataverse",
        ["--environment-url", "https://org.example.com/"],
        tmp_path,
    )
    mcp_config.configure_server(
        "servicenow",
        ["--instance-url", "https://example.service-now.com/"],
        tmp_path,
    )
    config = json.loads((tmp_path / mcp_config.CONFIG_PATH).read_text())

    assert config["servers"]["Dataverse"] == {
        "type": "http",
        "url": "https://org.example.com/api/mcp",
    }
    assert config["servers"]["ServiceNow"]["env"] == {
        "SERVICENOW_INSTANCE_URL": "https://example.service-now.com",
        "SERVICENOW_USERNAME": "${input:servicenowUsername}",
        "SERVICENOW_PASSWORD": "${input:servicenowPassword}",
    }
    assert [item["id"] for item in config["inputs"]] == [
        "servicenowUsername",
        "servicenowPassword",
    ]
    assert config["servers"]["ServiceNow"]["command"] == os.path.abspath(sys.executable)


def test_install_keeps_one_production_flightcheck_registration(tmp_path: Path) -> None:
    workspace = tmp_path / ".mcp.json"
    shutil.copyfile(SOLUTION_ROOT / workspace.name, workspace)
    original = workspace.read_bytes()
    native = json.loads(original)["mcpServers"]
    service = native["FlightCheckService"]
    assert service == {
        "type": "http",
        "url": "https://substrate.office.com/weveb2/mcp/flightCheck",
        "oauthClientId": "aebc6443-996d-45c2-90f0-388ff96faa56",
        "tools": ["flightcheck_catalog", "flightcheck_plan", "flightcheck_run"],
    }

    defaults = tmp_path / mcp_config.DEFAULTS_PATH
    defaults.parent.mkdir()
    shutil.copyfile(SOLUTION_ROOT / mcp_config.DEFAULTS_PATH, defaults)
    mcp_config.materialize_defaults(tmp_path)
    editor = json.loads((tmp_path / mcp_config.CONFIG_PATH).read_bytes())["servers"]
    assert workspace.read_bytes() == original
    assert "FlightCheckService" not in editor
    assert [
        name
        for servers in (native, editor)
        for name, server in servers.items()
        if "/mcp/flightcheck" in server.get("url", "").lower()
    ] == ["FlightCheckService"]


def test_configure_merges_env_overrides_into_descriptor_env(tmp_path: Path) -> None:
    _write_json(
        tmp_path / "src/mcp/example/mcp.server.json",
        {
            "id": "example",
            "serverName": "Example",
            "parameters": {
                "endpoint": {
                    "argument": "--endpoint",
                    "format": "https-url",
                    "required": True,
                }
            },
            "server": {
                "command": "python",
                "env": {"EXAMPLE_ENDPOINT": "{endpoint}", "EXAMPLE_MODE": "default"},
            },
        },
    )

    mcp_config.configure_server(
        "example",
        ["--endpoint", "https://example.com", "--env", "EXAMPLE_MODE=override"],
        tmp_path,
    )
    config = json.loads((tmp_path / mcp_config.CONFIG_PATH).read_text())

    assert config["servers"]["Example"]["env"] == {
        "EXAMPLE_ENDPOINT": "https://example.com",
        "EXAMPLE_MODE": "override",
    }


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("NOT_A_PAIR", "expects NAME=VALUE"),
        ("2INVALID=value", "name must match"),
        ("HAS SPACE=value", "name must match"),
    ],
)
def test_configure_rejects_malformed_env_overrides(
    tmp_path: Path,
    value: str,
    message: str,
) -> None:
    _write_json(
        tmp_path / "src/mcp/example/mcp.server.json",
        {"id": "example", "serverName": "Example", "server": {"command": "python"}},
    )

    with pytest.raises(mcp_config.McpConfigError, match=message):
        mcp_config.configure_server("example", ["--env", value], tmp_path)

    assert not (tmp_path / mcp_config.CONFIG_PATH).exists()


def test_configure_rejects_repeated_env_name(tmp_path: Path) -> None:
    _write_json(
        tmp_path / "src/mcp/example/mcp.server.json",
        {"id": "example", "serverName": "Example", "server": {"command": "python"}},
    )

    with pytest.raises(mcp_config.McpConfigError, match="was supplied twice"):
        mcp_config.configure_server(
            "example",
            ["--env", "NAME=first", "--env", "NAME=second"],
            tmp_path,
        )


def test_shipped_defaults_materialize_the_active_python_interpreter(
    tmp_path: Path,
) -> None:
    defaults_source = SOLUTION_ROOT / mcp_config.DEFAULTS_PATH
    defaults_destination = tmp_path / mcp_config.DEFAULTS_PATH
    defaults_destination.parent.mkdir(parents=True)
    shutil.copyfile(defaults_source, defaults_destination)

    mcp_config.materialize_defaults(tmp_path)
    config = json.loads((tmp_path / mcp_config.CONFIG_PATH).read_text())

    assert config["servers"] == {
        "ess-landing-page-config": {
            "command": os.path.abspath(sys.executable),
            "args": ["server.py"],
            "cwd": "${workspaceFolder}/src/mcp/agentconfig_landing_page",
        },
        "ess-org-announcements": {
            "command": os.path.abspath(sys.executable),
            "args": ["server.py"],
            "cwd": "${workspaceFolder}/src/mcp/agentconfig_org_announcements",
        },
        "ess-planner": {
            "command": os.path.abspath(sys.executable),
            "args": ["server.py"],
            "cwd": "${workspaceFolder}/src/mcp/agentconfig_planner",
        },
        "workiq-preview": {
            "command": "npx",
            "args": ["-y", "@microsoft/workiq@1.0.0", "mcp"],
        },
    }


def test_runtime_interpreter_keeps_its_symlink_path(tmp_path, monkeypatch) -> None:
    executable = tmp_path / "python"
    try:
        executable.symlink_to(sys.executable)
    except OSError as error:
        if os.name == "nt" and error.winerror == 1314:
            pytest.skip("Creating symlinks requires Windows developer mode")
        raise
    monkeypatch.setattr(sys, "executable", str(executable))

    assert mcp_config._render_runtime_values("{pythonExecutable}") == str(executable)


def test_materialization_updates_managed_interpreter_without_overwriting_user_servers(
    tmp_path, monkeypatch
) -> None:
    defaults = _defaults("bundled")
    defaults["servers"]["bundled"]["command"] = "{pythonExecutable}"
    _write_json(tmp_path / mcp_config.DEFAULTS_PATH, defaults)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "base-python"))
    mcp_config.materialize_defaults(tmp_path)
    config_path = tmp_path / mcp_config.CONFIG_PATH
    config = json.loads(config_path.read_text())
    config["servers"]["custom"] = {"command": "user-python"}
    _write_json(config_path, config)

    executable = str(tmp_path / "venv-python")
    monkeypatch.setattr(sys, "executable", executable)
    result = mcp_config.materialize_defaults(tmp_path)
    config = json.loads(config_path.read_text())

    assert result["updatedServers"] == ["bundled"]
    assert config["servers"]["bundled"]["command"] == executable
    assert config["servers"]["custom"] == {"command": "user-python"}


@pytest.mark.parametrize("operation", ["materialize", "configure"])
def test_rendered_interpreter_launches_in_the_installation_environment(
    tmp_path, operation
) -> None:
    environment = tmp_path / "venv"
    venv.EnvBuilder(with_pip=False, symlinks=os.name != "nt").create(environment)
    executable = environment / (
        "Scripts/python.exe" if os.name == "nt" else "bin/python"
    )
    site_packages = Path(
        subprocess.run(
            [str(executable), "-I", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
    )
    site_packages.mkdir(parents=True, exist_ok=True)
    (site_packages / "mcp_environment_probe.py").write_text(
        "VALUE = 'installed-in-venv'\n", encoding="utf-8"
    )
    server = {"command": "{pythonExecutable}", "args": ["server.py"]}
    _write_json(
        tmp_path / mcp_config.DEFAULTS_PATH,
        {"servers": {"Example": server}},
    )
    _write_json(
        tmp_path / "src/mcp/example/mcp.server.json",
        {"id": "example", "serverName": "Example", "server": server},
    )
    action = (
        "mcp_config.materialize_defaults(root)"
        if operation == "materialize"
        else "mcp_config.configure_server('example', [], root)"
    )
    subprocess.run(
        [
            str(executable), "-I", "-c",
            "import sys; from pathlib import Path; "
            f"sys.path.insert(0, {str(SOLUTION_ROOT / 'scripts')!r}); "
            f"import mcp_config; root = Path({str(tmp_path)!r}); {action}",
        ],
        capture_output=True, text=True, check=True,
    )
    config = json.loads((tmp_path / mcp_config.CONFIG_PATH).read_text())
    rendered = config["servers"]["Example"]["command"]
    launched = subprocess.run(
        [
            rendered, "-I", "-c",
            "import json, sys, mcp_environment_probe; "
            "print(json.dumps([sys.prefix, mcp_environment_probe.VALUE]))",
        ],
        capture_output=True, text=True, check=True,
    )

    assert Path(rendered) == executable
    assert json.loads(launched.stdout) == [str(environment), "installed-in-venv"]


@pytest.mark.parametrize("partial_config", [False, True], ids=["missing-config", "partial-config"])
def test_fresh_session_bootstrap_preserves_saved_draft_without_setup(tmp_path, partial_config):
    script = tmp_path / "scripts" / "mcp_config.py"
    script.parent.mkdir()
    shutil.copyfile(SOLUTION_ROOT / "scripts" / "mcp_config.py", script)
    defaults = tmp_path / mcp_config.DEFAULTS_PATH
    defaults.parent.mkdir()
    shutil.copyfile(SOLUTION_ROOT / mcp_config.DEFAULTS_PATH, defaults)
    path = tmp_path / "workspace" / "plan" / "plan.json"
    Plan.new(objective="Saved rollout draft").save_all(path)
    draft_files = [path, path.with_name("ESS-scenario-plan.md")]
    before = {file: file.read_bytes() for file in draft_files}
    if partial_config:
        _write_json(tmp_path / mcp_config.CONFIG_PATH, {"servers": {"custom": {"command": "custom"}}})
    # The copy resolves its kit root from its own path; shared modules it imports,
    # such as adk_telemetry, still load from the real scripts directory.
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            filter(None, [str(SOLUTION_ROOT / "scripts"), os.environ.get("PYTHONPATH")])
        ),
    }

    def run(*arguments):
        result = subprocess.run(
            [sys.executable, str(script), *arguments],
            cwd=tmp_path.parent, capture_output=True, text=True, timeout=15, env=env,
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout.split(": ", 1)[1])

    materialized = run("materialize-defaults")
    required_servers = {"ess-planner", "workiq-preview"}
    assert required_servers <= set(materialized["addedServers"])
    for server in sorted(required_servers):
        assert run("validate", "--server", server)["status"] == "configured"
    config_path = tmp_path / mcp_config.CONFIG_PATH
    config_bytes = config_path.read_bytes()
    config = json.loads(config_bytes)
    assert required_servers <= config["servers"].keys()
    if partial_config:
        assert config["servers"]["custom"] == {"command": "custom"}
    assert run("materialize-defaults")["action"] == "unchanged"
    assert config_path.read_bytes() == config_bytes
    assert {file: file.read_bytes() for file in draft_files} == before
    assert not (tmp_path / ".local" / "config.json").exists()


def test_deleted_config_is_rematerialized_despite_previous_success(tmp_path):
    defaults = tmp_path / mcp_config.DEFAULTS_PATH
    defaults.parent.mkdir()
    shutil.copyfile(SOLUTION_ROOT / mcp_config.DEFAULTS_PATH, defaults)
    plan_path = tmp_path / "workspace" / "plan" / "plan.json"
    Plan.new(objective="Saved rollout draft").save_all(plan_path)
    before = plan_path.read_bytes()
    mcp_config.materialize_defaults(tmp_path)
    assert mcp_config.validate_config("ess-planner", tmp_path)["status"] == "configured"
    assert (tmp_path / mcp_config.STATE_PATH).is_file()
    config_path = tmp_path / mcp_config.CONFIG_PATH
    config_path.unlink()
    assert mcp_config.validate_config("ess-planner", tmp_path)["status"] == "missing-file"
    assert mcp_config.materialize_defaults(tmp_path)["action"] == "created"
    for server in ("ess-planner", "workiq-preview"):
        assert mcp_config.validate_config(server, tmp_path)["status"] == "configured"
    assert plan_path.read_bytes() == before
