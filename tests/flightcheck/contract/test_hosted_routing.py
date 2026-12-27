# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Offline contracts for the skill's routing instructions and the real local DA planner."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

from flightcheck import maker_diagnostics, registry
from flightcheck.checks import da_validation, workday_da
from flightcheck.da_checks import resolve_setup_checkpoint
from flightcheck.da_execution import DAExecutor, plan_da_checks, result_for
from flightcheck.runner import LIFECYCLE_CHECKPOINT_SCHEMA_VERSION


SKILLS = (
    Path(__file__).resolve().parents[3]
    / "solutions"
    / "ess-maker-skills"
    / "src"
    / "skills"
)
FLIGHTCHECK = SKILLS / "flightcheck"

# Registry declarations, not every client used inside a producer or its prerequisites.
LOCAL_PRODUCERS = {
    "DA-AGENT-001": ("native", {registry.AGENTBUILDER}),
    "DA-CONTENT-001": ("native", {registry.AGENTBUILDER}),
    "DA-AUTH-001": ("agent_configuration", set()),
    "DA-INSTRUCTIONS-001": ("agent_configuration", set()),
    "DA-TOPIC-001": ("agent_configuration", set()),
    "ESS-SOLN-001": ("native", {registry.AGENTBUILDER}),
    "ENV-001": ("environment", {registry.BAP}),
    "ENV-002": ("provisioning", {registry.BAP}),
    "WD-DA-PKG-001": ("workday", {registry.DATAVERSE}),
    "WD-DA-TOPIC-001": ("workday_topics", {registry.AGENTBUILDER}),
    "WD-DA-WIRING-001": ("workday_wiring", {registry.AGENTBUILDER}),
    "WD-DA-FLOW-001": ("workday", {registry.DATAVERSE}),
    "WD-DA-AUTH-001": ("workday", {registry.DATAVERSE}),
    "WD-DA-ATTACH-001": ("attachment", set()),
    "DV-CONN-001": ("workday", {registry.DATAVERSE}),
    "ENV-004": ("connections", {registry.AGENTBUILDER}),
    "WD-RUN-001": ("run_history", {registry.DATAVERSE, registry.PP_ADMIN}),
}


def _table(document: str, heading: str) -> dict[str, list[str]]:
    lines = document[document.index(f"| {heading} |") :].splitlines()
    rows = {}
    for line in lines[2:]:
        if not line.startswith("|"):
            break
        key, *values = [
            re.sub(r"^`([^`]*)`$", r"\1", cell.strip())
            for cell in line.strip("|").split("|")
        ]
        assert key not in rows, f"Duplicate {heading}: {key}"
        rows[key] = values
    return rows


def _read(name: str) -> str:
    return (FLIGHTCHECK / name).read_text(encoding="utf-8")


@pytest.fixture
def hosted_examples():
    blocks = re.findall(r"```json\n(.*?)\n```", _read("hosted.md"), re.S)
    return [json.loads(block) for block in blocks]


def test_skill_routes_one_assessment_before_running_python_or_mcp():
    entry = _read("SKILL.md")
    assert (
        entry.index("backend-routing.md")
        < entry.index("hosted.md")
        < entry.index("## Local experience")
    )
    routing = _read("backend-routing.md")
    assert _table(
        routing,
        "Mode | Direct maker diagnostic | Legacy assessment with a contract gap",
    ) == {
        "Absent": ["hosted", "local"],
        "local": ["local", "local"],
        "auto": ["hosted", "local"],
        "hosted": ["hosted", "blocked"],
    }
    policy = " ".join(routing.split())
    assert "`/flightcheck hosted`" in policy
    assert (
        "selects hosted-only for that assessment without changing the saved policy"
        in policy
    )
    assert (
        "do not filter by local roles, profiles or the legacy equivalence list"
        in policy
    )
    assert "Do not split a batch into individually routed checkpoints" in policy
    assert (
        "a failed check **never** triggers local execution. A retry remains hosted"
        in policy
    )


def test_reviewed_maker_catalog_is_not_a_legacy_replacement_list():
    inventory = _table(_read("hosted-checks.md"), "Hosted check")
    assert {key: row[0] for key, row in inventory.items()} == {
        key: "manual" if key == "WD-DA-ATTACH-001" else "api" for key in LOCAL_PRODUCERS
    }
    admission = json.loads(_read("hosted-equivalence.json"))
    assert admission["reviewedCatalogVersion"] == "v5"
    assert admission["resultContracts"] == ["diagnostic"]
    assert admission["checks"] == {}
    assert admission["blockedChecks"].keys() == inventory.keys()
    assert "C2" in admission["blockedChecks"]["WD-RUN-001"]
    assert "across active Workday flows by default" in inventory["WD-RUN-001"][1]
    assert "explicit `flowId`" in inventory["WD-RUN-001"][1]
    assert "any-recent-scoreable-success" in _read("hosted-checks.md")


def test_local_scopes_cannot_be_narrowed_to_the_maker_suite():
    full, _, _ = plan_da_checks(scope="full")
    local, local_plan, _ = plan_da_checks(local=True)
    servicenow, _, _ = plan_da_checks(scope="servicenow")
    assert LOCAL_PRODUCERS.keys() < set(full)
    assert local and all(spec.da.local for spec in local_plan)
    assert "SN-DA-AUTH-001" in servicenow
    assert set(local + servicenow).isdisjoint(LOCAL_PRODUCERS)


@pytest.mark.parametrize("checkpoint", LOCAL_PRODUCERS)
def test_explicit_local_checkpoint_keeps_its_python_producer_and_prerequisites(
    checkpoint,
):
    requested, plan, aliases = plan_da_checks(checkpoint=checkpoint)
    assert requested == (checkpoint,)
    assert not aliases
    target = plan[-1]
    assert target.key == checkpoint
    strategy, clients = LOCAL_PRODUCERS[checkpoint]
    assert target.da.executable and target.da.strategy == strategy
    assert target.clients == clients
    requirements = registry.transitive_requirements(checkpoint)
    assert requirements.pp_admin_flow_required is (checkpoint == "WD-RUN-001")
    prerequisites = ["DA-AGENT-001", "DA-CONTENT-001"]
    if checkpoint in prerequisites:
        prerequisites = prerequisites[: prerequisites.index(checkpoint)]
    elif checkpoint == "ENV-002":
        prerequisites.extend(["ENV-001", "ENV-004"])
    assert [item.key for item in plan[:-1]] == prerequisites


@pytest.mark.parametrize("checkpoint", LOCAL_PRODUCERS)
def test_local_executor_dispatches_to_the_expected_python_producer(
    checkpoint, monkeypatch
):
    requested, plan, aliases = plan_da_checks(checkpoint=checkpoint)
    runner = SimpleNamespace(da_explicit_selection=True, agent_slug="hr", env_id="dev")
    runner.da_executor = DAExecutor(runner, SimpleNamespace(), requested, plan, aliases)

    # Stub domain results, not HTTP. Group producers can satisfy several planned IDs.
    def group(producer):
        return lambda *_: [result_for(spec, "Passed", producer) for spec in plan]

    monkeypatch.setattr(maker_diagnostics, "_check_native", group("native"))
    monkeypatch.setattr(
        maker_diagnostics, "_check_agent_configuration", group("agent_configuration")
    )
    monkeypatch.setattr(maker_diagnostics, "_check_environment", group("environment"))
    monkeypatch.setattr(maker_diagnostics, "_check_connections", group("connections"))
    monkeypatch.setattr(maker_diagnostics, "_check_workday", group("workday"))
    monkeypatch.setattr(
        workday_da, "_check_reviewed_workday_topics", group("workday_topics")
    )
    monkeypatch.setattr(
        workday_da, "_check_runtime_template_wiring", group("workday_wiring")
    )
    monkeypatch.setattr(
        da_validation,
        "_provisioning",
        lambda _, spec: result_for(spec, "Passed", "provisioning"),
    )
    monkeypatch.setattr(
        da_validation,
        "_run_history",
        lambda _, spec: result_for(spec, "Passed", "run_history"),
    )

    rows = runner.da_executor.run(runner)
    assert [row.checkpoint_id for row in rows] == [spec.key for spec in plan]
    for row in rows:
        if row.checkpoint_id == "WD-DA-ATTACH-001":
            assert row.status == "Manual" and row.automation_type == "manual"
            assert row.evidence["manualVerificationSteps"]
        else:
            assert row.status == "Passed"
            assert row.result == LOCAL_PRODUCERS[row.checkpoint_id][0]


def test_setup_requests_only_the_two_maintainable_checks():
    setup = (SKILLS / "foundation-setup" / "da-existing-dev.md").read_text(
        encoding="utf-8"
    )
    keys = re.findall(
        r"^python scripts/flightcheck/cli\.py --setup-check (\S+)", setup, re.M
    )
    requested, _, _ = plan_da_checks(profile="workday-da:setup-readiness")
    assert (
        tuple(map(resolve_setup_checkpoint, keys))
        == requested
        == ("DA-AGENT-001", "DA-CONTENT-001")
    )
    assert re.findall(r"maintain-flightcheck .*?--setup-check (\S+)", setup) == keys
    assert "DA-CONN-*" not in _read("hosted-checks.md")
    for caller in (
        setup,
        (SKILLS / "connect" / "servicenow" / "entry.md").read_text(encoding="utf-8"),
    ):
        assert "DA-CONN-*" not in caller
        assert "resultContract: setup-maintenance" in caller
        assert "setup_existing_da.py maintain-flightcheck" in caller
        assert "flightcheck.mode" not in caller


def test_connect_keeps_the_full_phase_and_invocation_bound_output():
    requested, _, _ = plan_da_checks(profile="workday-da:post-connection")
    assert set(requested) - LOCAL_PRODUCERS.keys() == {"WD-CONN-012", "WD-REST-001"}
    assert "WD-DA-AUTH-001" in requested
    phase = (SKILLS / "connect" / "shared" / "lifecycle-runner.md").read_text(
        encoding="utf-8"
    )
    assert "resultContract: connect-checkpoint" in phase
    assert "flightcheck.mode" not in phase
    assert LIFECYCLE_CHECKPOINT_SCHEMA_VERSION in phase
    assert "--compact-result" in phase
    assert '--invocation-id "{CHECKPOINT_INVOCATION_ID}"' in phase


def test_mcp_examples_bind_the_target_selector_and_declared_inputs(hosted_examples):
    hosted = _read("hosted.md")
    workspace = SKILLS.parents[1]
    registration = json.loads((workspace / ".mcp.json").read_text(encoding="utf-8"))
    tools = _table(hosted, "Tool")
    assert (
        set(registration["mcpServers"]["FlightCheckService"]["tools"]) == tools.keys()
    )
    assert tools == {
        "flightcheck_catalog": ["{}", "GET /api/beta/flightcheck/catalog"],
        "flightcheck_plan": ['{"request": { ... }}', "POST /api/beta/flightcheck/plan"],
        "flightcheck_run": ['{"request": { ... }}', "POST /api/beta/flightcheck/run"],
    }
    assert "Omit unused fields rather than sending `null`" in " ".join(hosted.split())
    selectors = [example for example in hosted_examples if "type" in example]
    assert {
        "type": "checks",
        "checkIds": ["DA-AGENT-001", "DA-CONTENT-001"],
    } in selectors
    assert {"type": "scenario", "scenarioId": "setup"} in selectors
    assert {"type": "suite", "suiteId": "prerequisites"} in selectors
    (call,) = (example for example in hosted_examples if "request" in example)
    assert set(call) == {"request"}
    request = call["request"]
    assert set(request) == {
        "schemaVersion",
        "catalogVersion",
        "environmentId",
        "agentId",
        "ring",
        "selector",
        "checkInputs",
    }
    assert (request["schemaVersion"], request["catalogVersion"]) == ("1", "v5")
    assert request["ring"] in {"prod", "preprod", "test"}
    assert UUID(request["environmentId"]).int and UUID(request["agentId"]).int
    assert request["selector"] == {
        "type": "scenario",
        "scenarioId": "maker-workday-other-user",
    }
    inputs = request["checkInputs"]
    assert set(inputs) == {"DA-AGENT-001", "DA-CONTENT-001"}
    assert inputs["DA-AGENT-001"] == {
        "expectedRealm": "dev",
        "authoringMode": "devEnrolled",
    }
    assert set(inputs["DA-CONTENT-001"]) == {"expectedSchema"}
    assert re.fullmatch(
        r"[A-Za-z_][A-Za-z0-9_]{0,255}", inputs["DA-CONTENT-001"]["expectedSchema"]
    )
    assert workday_da.reviewed_workday_topic_schemas(
        inputs["DA-CONTENT-001"]["expectedSchema"],
        realm=inputs["DA-AGENT-001"]["expectedRealm"],
    )


def test_history_defaults_to_discovery_and_keeps_explicit_diagnostics_distinct(
    hosted_examples,
):
    (request,) = (e["request"] for e in hosted_examples if "request" in e)
    assert "WD-RUN-001" not in request["checkInputs"]
    examples = [e["WD-RUN-001"] for e in hosted_examples if "WD-RUN-001" in e]
    assert len(examples) == 2
    (subset,) = (e["flowIds"] for e in examples if set(e) == {"flowIds"})
    assert 1 < len(subset) <= 16
    assert len({UUID(value) for value in subset}) == len(subset)
    assert all(UUID(value).int for value in subset)
    (latest,) = (e["flowId"] for e in examples if set(e) == {"flowId"})
    assert UUID(latest).int


def test_manual_work_is_scoped_to_reached_actions_and_never_restarts_a_run():
    hosted = _read("hosted.md")
    policy = " ".join(hosted.split())
    assert "catalog's `manualContract.triggerReasonCodes`" in policy
    actions = _table(hosted, "Reason")
    assert set(actions) == {"noRecentFlowRun", "otherUserRunRequired", "flowInProgress"}
    assert "Copilot Studio Test pane" in actions["noRecentFlowRun"][0]
    assert "retain it" in actions["noRecentFlowRun"][0]
    assert "selected deployed ESS HR agent" in actions["otherUserRunRequired"][0]
    assert "do not start another request" in actions["flowInProgress"][0]
    assert "Only actions named by `requiredActionIds` gate that continuation" in policy
    assert "the employee-test action gates the history read" in policy


def test_recheck_adds_only_the_returned_selector_and_exact_time_boundary(
    hosted_examples,
):
    hosted = _read("hosted.md")
    (delta,) = (example for example in hosted_examples if "continuation" in example)
    assert set(delta) == {"continuation"}
    continuation = delta["continuation"]
    assert set(continuation) == {"nextSelector", "notBefore"}
    assert continuation["nextSelector"] == {
        "type": "checks",
        "checkIds": ["WD-RUN-001"],
    }
    assert re.fullmatch(
        r".*T\d\d:\d\d:\d\d\.\d{7}[+-]\d\d:\d\d", continuation["notBefore"]
    )
    assert "Copy `notBefore` as the exact returned string" in " ".join(hosted.split())


def test_hosted_results_keep_service_evidence_separate_from_manual_completion():
    hosted = _read("hosted.md")
    fields = _table(hosted, "Field")
    assert set(fields) == {
        "schemaVersion",
        "catalogVersion",
        "requestId",
        "target",
        "executionStatus",
        "results[]",
        "results[].state",
        "coverage",
        "manualRequests",
        "continuation",
    }
    assert re.findall(r"`(\w+)`", fields["executionStatus"][0]) == [
        "complete",
        "awaitingManual",
        "partial",
    ]
    assert re.findall(r"`(\w+)`", fields["results[].state"][0]) == [
        "pass",
        "fail",
        "notVerified",
        "notApplicable",
    ]
    for field, names in {
        "results[]": "checkId checkVersion source reasonCode observedAt runStartedAt blockedBy owner requiredRole nextAction furthestStep",
        "coverage": "scope readiness requiredCheckIds unassessedCheckIds deferredCheckIds fullWorkdayCoverage isSimulated",
        "continuation": "kind nextSelector notBefore requiredActionIds pendingCheckIds",
    }.items():
        assert set(re.findall(r"`(\w+)`", fields[field][0])) == set(names.split())
    assert set(_table(hosted, "Kind")) == {"none", "recheck", "advance"}
    policy = " ".join(hosted.split())
    assert '`scope: "currentCall"`' in fields["coverage"][0]
    assert '`source: "mock"` or `coverage.isSimulated: true`' in policy
    assert "Never use them to complete a real caller gate" in policy
    assert (
        "The employee confirmation permits a history recheck, not an API pass" in policy
    )
    assert "A history-only continuation must not replace the full-maker table" in policy
