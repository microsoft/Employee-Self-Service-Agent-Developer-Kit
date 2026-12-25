# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Planner CLI bookkeeping must not masquerade as requested Planner usage."""

from __future__ import annotations

import adk_telemetry
import pytest

from planner import cli


@pytest.fixture
def emits(monkeypatch, tmp_path):
    calls = []

    def _record(capability, **kwargs):
        calls.append((capability, kwargs))
        return {"sent": True}

    monkeypatch.setattr(adk_telemetry, "emit_capability_use", _record)
    monkeypatch.chdir(tmp_path)
    return calls


def _init(tmp_path) -> int:
    return cli.main(["--plan", str(tmp_path / "plan.json"), "init"])


def test_planner_is_canonical_so_it_cannot_bucket_to_unknown():
    # The bug this guards is silent: an out-of-taxonomy value still emits,
    # but lands in the "unknown" slice instead of its own.
    assert "planner" in adk_telemetry.ADK_CAPABILITIES
    assert adk_telemetry.normalize_capability("planner") == "planner"


def test_a_cli_command_does_not_count_as_a_planner_operation(tmp_path, emits):
    assert _init(tmp_path) == 0
    assert emits == []


@pytest.mark.parametrize("command", ["setup-status", "snapshot-config", "capture-setup", "capture-discover"])
def test_bookkeeping_preserves_dispatch_without_emitting(command, monkeypatch, emits):
    observed = []

    def run(args):
        observed.append(args.command)
        return 7

    monkeypatch.setattr(cli, "cmd_" + command.replace("-", "_"), run)
    assert cli.main([command]) == 7
    assert observed == [command]
    assert emits == []


def test_bad_arguments_do_not_count_as_usage(emits):
    # argparse exits before the emit, so --help and typos stay off the donut.
    with pytest.raises(SystemExit):
        cli.main(["nonexistent-cmd"])
    assert emits == []
