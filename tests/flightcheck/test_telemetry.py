# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""
Unit tests for flightcheck.telemetry — the Aria / 1DS OneCollector emitter.

These are pure-logic helper tests (no real network): the single HTTP POST
is monkeypatched. Per tests/AGENTS.md, the cassette/tier rules apply to
checks that call external data APIs; telemetry emits fire-and-forget events
and produces no CheckResult, so it is exercised here with mocks only.

What we lock down:
  * envelope iKey mapping (full key -> ``o:<32hex>``) and that the FULL key
    goes in the request HEADER.
  * Common Schema 4.0 required fields + millisecond ``Z`` time format.
  * NDJSON body shape (newline-delimited, never a JSON array).
  * privacy: check events carry NO ``result`` / ``remediation`` free text.
  * env/key resolution (default dev, prod, explicit override, disabled).
  * instance_id generate-once persistence.
  * fail-open: a raising POST never propagates out of emit.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from flightcheck import telemetry


DEV_TOKEN = "08e397b2c6c243eeaeb341e111c36167"
PROD_TOKEN = "311254257bbc417e860c76781d4863c8"


# --- Minimal stand-ins for runner.CheckResult / RunResult -----------------
@dataclass
class FakeCheck:
    checkpoint_id: str = "CHK-1"
    category: str = "Authentication"
    priority: str = "Critical"
    status: str = "Passed"
    description: str = "desc"
    result: str = "SECRET finding text with /paths and agent names"
    remediation: str = "SECRET remediation text"
    severity: str = "info"
    automation_type: str = "automated"
    roles: list = field(default_factory=lambda: ["Entra Admin", "ESS Maker / Agent Developer"])
    block_reason: str = ""


@dataclass
class FakeRun:
    scope: str = "full"
    overall: str = "READY"
    duration_secs: float = 12.5
    results: list = field(default_factory=lambda: [FakeCheck(), FakeCheck(checkpoint_id="CHK-2", status="Failed")])
    total: int = 2
    passed: int = 1
    failed: int = 1
    blocked: int = 0
    warnings: int = 0
    not_configured: int = 0
    manual: int = 0
    skipped: int = 0
    errors: int = 0
    profile: str = ""
    validation_context: dict = field(default_factory=dict)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    """Strip telemetry env overrides so each test controls its own config."""
    for var in (
        "ESS_FLIGHTCHECK_TELEMETRY",
        "ESS_FLIGHTCHECK_ARIA_ENV",
        "ESS_FLIGHTCHECK_ARIA_IKEY",
        "ESS_ADK_VERSION",
        "ESS_ADK_GIT_SHA",
        "ESS_ADK_GIT_BRANCH",
    ):
        monkeypatch.delenv(var, raising=False)
    # Toolkit git-sha/branch are ``@lru_cache``d — clear so the env
    # override the individual test sets is picked up.
    telemetry.get_toolkit_git_sha.cache_clear()
    telemetry.get_toolkit_git_branch.cache_clear()
    monkeypatch.setattr(telemetry, "_TOOLKIT_RELEASE_LINE_PATH", str(tmp_path / "toolkit-release.json"))
    # resolve_ikey() now also honors the unified `adk telemetry off` opt-out
    # (adk_telemetry.telemetry_enabled). Pin it ON so these tests don't depend
    # on the developer's real ~/.adk/config; the opt-out test overrides this.
    monkeypatch.setenv("ESS_ADK_TELEMETRY", "on")


# --- envelope iKey mapping ------------------------------------------------
def test_envelope_ikey_uses_tenant_token():
    assert telemetry.envelope_ikey(telemetry.ARIA_IKEYS["dev"]) == f"o:{DEV_TOKEN}"
    assert telemetry.envelope_ikey(telemetry.ARIA_IKEYS["prod"]) == f"o:{PROD_TOKEN}"


def test_time_format_is_iso_ms_z():
    from datetime import datetime, timezone

    ts = telemetry._iso_ms(datetime(2026, 6, 24, 20, 11, 16, 541678, tzinfo=timezone.utc))
    assert ts == "2026-06-24T20:11:16.541Z"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", ts)


# --- event construction ---------------------------------------------------
def test_build_events_shape_and_required_fields(monkeypatch):
    monkeypatch.setenv("ESS_ADK_GIT_BRANCH", "main")
    telemetry.get_toolkit_git_branch.cache_clear()
    events = telemetry.build_events(
        FakeRun(),
        env="dev",
        instance_id="inst-123",
        tenant_id="00000000-0000-0000-0000-0000000000ab",
        tenant_name="Contoso",
        agent_id="bot-xyz",
        agent_count=1,
        scope="full",
        invocation_source="cli",
        ikey_envelope=f"o:{DEV_TOKEN}",
        run_id="run-1",
    )
    # 1 run event + 2 check events.
    assert len(events) == 3
    assert events[0]["name"] == telemetry.EVENT_RUN
    assert all(e["name"] == telemetry.EVENT_CHECK for e in events[1:])

    for e in events:
        assert e["ver"] == "4.0"
        assert e["iKey"] == f"o:{DEV_TOKEN}"
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", e["time"])
        # Same run correlates all events.
        assert e["data"]["runId"] == "run-1"
        assert e["data"]["env"] == "dev"
        assert e["data"]["agentType"] == telemetry.AGENT_TYPE_DECLARATIVE

    run_data = events[0]["data"]
    assert run_data["overall"] == "READY"
    assert run_data["total"] == 2 and run_data["passed"] == 1 and run_data["failed"] == 1
    assert run_data["tenantId"] == "00000000-0000-0000-0000-0000000000ab"
    # tenant_class is derived from tenant_id at emit time (ADO 7558661).
    assert run_data["tenantClass"] == "customer"
    assert events[1]["data"]["tenantClass"] == "customer"
    # tenant_name (org display name) rides on both run + check events (ADO 7590589).
    assert run_data["tenantName"] == "Contoso"
    assert events[1]["data"]["tenantName"] == "Contoso"
    # runOutcome buckets the verdict for the donut; FakeRun has 1 failed / 0 errored.
    assert run_data["runOutcome"] == "Failed"
    assert run_data["agentId"] == "bot-xyz"
    assert run_data["instanceId"] == "inst-123"
    assert run_data["invocationSource"] == "cli"
    assert run_data["blocked"] == 0
    assert run_data["profile"] == ""
    assert run_data["validationRealm"] == ""
    # Precise upgrade-posture + CA/DA-attribution dimensions ride on the
    # run event (ADO #7943642). Best-effort: they resolve to "unknown"
    # outside a git clone. The dedicated tests below cover the resolution
    # code paths.
    assert "toolkitGitSha" in run_data
    assert "toolkitGitBranch" in run_data
    for event in events[1:]:
        assert event["data"]["severity"] == "info"
        assert event["data"]["automationType"] == "automated"


@pytest.mark.parametrize(
    "tenant_id",
    telemetry.KNOWN_NON_CUSTOMER_TEST_TENANT_IDS,
)
def test_build_events_classifies_known_non_customer_tenants_as_internal(
    tenant_id,
):
    events = telemetry.build_events(
        FakeRun(),
        env="prod",
        instance_id="inst-test",
        tenant_id=tenant_id,
        agent_id="bot-test",
        agent_count=1,
        scope="full",
        invocation_source="cli",
        ikey_envelope=f"o:{PROD_TOKEN}",
        run_id="run-test",
    )

    assert {event["data"]["tenantClass"] for event in events} == {
        telemetry.TENANT_CLASS_INTERNAL
    }


def test_get_toolkit_git_sha_prefers_env_override(monkeypatch):
    monkeypatch.setenv("ESS_ADK_GIT_SHA", "1234567")
    telemetry.get_toolkit_git_sha.cache_clear()
    assert telemetry.get_toolkit_git_sha() == "1234567"


def test_get_toolkit_git_sha_override_validates_and_shortens(monkeypatch):
    # Overrides go through the same validation as repo-derived values so
    # a full-length or lowercased override lands in the same telemetry
    # bucket as ``git rev-parse HEAD`` on the same commit.
    monkeypatch.setenv(
        "ESS_ADK_GIT_SHA", "ABCDEF0123456789ABCDEF0123456789ABCDEF01"
    )
    telemetry.get_toolkit_git_sha.cache_clear()
    assert telemetry.get_toolkit_git_sha() == "abcdef0"


def test_get_toolkit_git_sha_override_non_hex_returns_unknown(monkeypatch):
    # A stray non-SHA value ("release-2026-06" etc.) must NOT propagate to
    # the emitted event as a distinct bucket — that would let anything
    # end up in the SHA dimension.
    monkeypatch.setenv("ESS_ADK_GIT_SHA", "release-2026-06")
    telemetry.get_toolkit_git_sha.cache_clear()
    assert telemetry.get_toolkit_git_sha() == "unknown"


def test_get_toolkit_git_branch_override_classifies(monkeypatch):
    # Overrides must go through the bounded classifier, same as
    # repo-derived values, so CI can't sneak a personal name into the
    # emitted dimension.
    monkeypatch.setenv("ESS_ADK_GIT_BRANCH", "main-ca")
    telemetry.get_toolkit_git_branch.cache_clear()
    assert telemetry.get_toolkit_git_branch() == "main-ca"


def test_get_toolkit_git_branch_override_personal_name_becomes_other(monkeypatch):
    monkeypatch.setenv("ESS_ADK_GIT_BRANCH", "amilandin/some-feature")
    telemetry.get_toolkit_git_branch.cache_clear()
    assert telemetry.get_toolkit_git_branch() == "other"


def test_get_toolkit_git_sha_reads_unpacked_ref(tmp_path, monkeypatch):
    """Fabricate a .git dir the sha helper can walk without git installed."""
    git_dir = tmp_path / ".git"
    refs_heads = git_dir / "refs" / "heads"
    refs_heads.mkdir(parents=True)
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (refs_heads / "main").write_text(
        "abcdef0123456789abcdef0123456789abcdef01\n", encoding="utf-8"
    )
    monkeypatch.setattr(telemetry, "_find_git_dir", lambda: str(git_dir))
    telemetry.get_toolkit_git_sha.cache_clear()
    telemetry.get_toolkit_git_branch.cache_clear()
    assert telemetry.get_toolkit_git_sha() == "abcdef0"
    assert telemetry.get_toolkit_git_branch() == "main"


def test_get_toolkit_git_sha_reads_packed_refs(tmp_path, monkeypatch):
    """After ``git gc`` the ref file moves into ``packed-refs``."""
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "HEAD").write_text("ref: refs/heads/main-ca\n", encoding="utf-8")
    (git_dir / "packed-refs").write_text(
        "# pack-refs with: peeled fully-peeled sorted\n"
        "1111111222222223333333344444444555555556 refs/heads/main-ca\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(telemetry, "_find_git_dir", lambda: str(git_dir))
    telemetry.get_toolkit_git_sha.cache_clear()
    telemetry.get_toolkit_git_branch.cache_clear()
    assert telemetry.get_toolkit_git_sha() == "1111111"
    assert telemetry.get_toolkit_git_branch() == "main-ca"


def test_get_toolkit_git_sha_detached_head(tmp_path, monkeypatch):
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "HEAD").write_text(
        "abcdef0123456789abcdef0123456789abcdef01\n", encoding="utf-8"
    )
    monkeypatch.setattr(telemetry, "_find_git_dir", lambda: str(git_dir))
    telemetry.get_toolkit_git_sha.cache_clear()
    telemetry.get_toolkit_git_branch.cache_clear()
    assert telemetry.get_toolkit_git_sha() == "abcdef0"
    # Detached HEAD reports "detached", not the SHA (the SHA already lives
    # in toolkit_git_sha; splitting the concerns keeps dashboards tidy).
    assert telemetry.get_toolkit_git_branch() == "detached"


def test_get_toolkit_git_sha_no_repo_returns_unknown(monkeypatch):
    monkeypatch.setattr(telemetry, "_find_git_dir", lambda: "")
    telemetry.get_toolkit_git_sha.cache_clear()
    telemetry.get_toolkit_git_branch.cache_clear()
    assert telemetry.get_toolkit_git_sha() == "unknown"
    assert telemetry.get_toolkit_git_branch() == "unknown"


def test_get_toolkit_git_sha_gitdir_file_indirection(tmp_path, monkeypatch):
    """A worktree checkout has ``.git`` as a text file pointing at the real dir."""
    real_git = tmp_path / "real-git"
    refs_heads = real_git / "refs" / "heads"
    refs_heads.mkdir(parents=True)
    (real_git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (refs_heads / "main").write_text(
        "cafebabecafebabecafebabecafebabecafebabe\n", encoding="utf-8"
    )
    fake_git_file = tmp_path / "worktree" / ".git"
    fake_git_file.parent.mkdir()
    fake_git_file.write_text(f"gitdir: {real_git}\n", encoding="utf-8")
    monkeypatch.setattr(telemetry, "_find_git_dir", lambda: str(fake_git_file))
    telemetry.get_toolkit_git_sha.cache_clear()
    telemetry.get_toolkit_git_branch.cache_clear()
    assert telemetry.get_toolkit_git_sha() == "cafebab"
    assert telemetry.get_toolkit_git_branch() == "main"


def test_get_toolkit_git_sha_real_linked_worktree_layout(tmp_path, monkeypatch):
    """Real ``git worktree add`` stores per-worktree HEAD in ``.git/worktrees/<name>/``
    while refs and ``packed-refs`` stay in the common directory. The per-worktree
    dir has a ``commondir`` file pointing at the shared admin dir.

    This test models the real linked-worktree layout that the pre-fix code
    missed — searching for refs / packed-refs inside the per-worktree dir
    only resolved SHA correctly because the old test fixture put refs
    there. On a real linked worktree the SHA silently became ``unknown``.
    """
    common = tmp_path / "main-clone" / ".git"
    refs_heads = common / "refs" / "heads"
    refs_heads.mkdir(parents=True)
    (refs_heads / "feature-x").write_text(
        "deadbee0000000000000000000000000000000ff\n", encoding="utf-8"
    )
    # Per-worktree admin dir: has its own HEAD but points at common for refs.
    wt_admin = common / "worktrees" / "feature-x"
    wt_admin.mkdir(parents=True)
    (wt_admin / "HEAD").write_text("ref: refs/heads/feature-x\n", encoding="utf-8")
    (wt_admin / "commondir").write_text("../..\n", encoding="utf-8")
    # And the linked worktree's checkout has a ``.git`` file pointing at wt_admin.
    linked_wt = tmp_path / "wt-feature-x"
    linked_wt.mkdir()
    linked_dot_git = linked_wt / ".git"
    linked_dot_git.write_text(f"gitdir: {wt_admin}\n", encoding="utf-8")
    monkeypatch.setattr(telemetry, "_find_git_dir", lambda: str(linked_dot_git))
    telemetry.get_toolkit_git_sha.cache_clear()
    telemetry.get_toolkit_git_branch.cache_clear()
    assert telemetry.get_toolkit_git_sha() == "deadbee"
    # feature-x is a topic branch, not a shipping branch, so it collapses
    # to "other" — never leaks the actual name.
    assert telemetry.get_toolkit_git_branch() == "other"
    Path(telemetry._TOOLKIT_RELEASE_LINE_PATH).write_text('{"releaseLine":"da"}', encoding="utf-8")
    assert telemetry.classify_agent_type(telemetry.get_toolkit_git_branch()) == "declarative_agent"


def test_get_toolkit_git_sha_real_linked_worktree_packed_refs(tmp_path, monkeypatch):
    """Same as above but the ref lives in the common ``packed-refs`` file
    (after ``git gc`` on the common dir)."""
    common = tmp_path / "main-clone" / ".git"
    common.mkdir(parents=True)
    (common / "packed-refs").write_text(
        "# pack-refs with: peeled fully-peeled sorted\n"
        "12345670000000000000000000000000000000ab refs/heads/main-ca\n",
        encoding="utf-8",
    )
    wt_admin = common / "worktrees" / "ca-branch"
    wt_admin.mkdir(parents=True)
    (wt_admin / "HEAD").write_text("ref: refs/heads/main-ca\n", encoding="utf-8")
    (wt_admin / "commondir").write_text("../..\n", encoding="utf-8")
    linked_wt = tmp_path / "wt-ca"
    linked_wt.mkdir()
    linked_dot_git = linked_wt / ".git"
    linked_dot_git.write_text(f"gitdir: {wt_admin}\n", encoding="utf-8")
    monkeypatch.setattr(telemetry, "_find_git_dir", lambda: str(linked_dot_git))
    telemetry.get_toolkit_git_sha.cache_clear()
    telemetry.get_toolkit_git_branch.cache_clear()
    assert telemetry.get_toolkit_git_sha() == "1234567"
    assert telemetry.get_toolkit_git_branch() == "main-ca"


def test_get_toolkit_git_sha_malformed_head_returns_unknown(tmp_path, monkeypatch):
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "HEAD").write_text("garbage\n", encoding="utf-8")
    monkeypatch.setattr(telemetry, "_find_git_dir", lambda: str(git_dir))
    telemetry.get_toolkit_git_sha.cache_clear()
    telemetry.get_toolkit_git_branch.cache_clear()
    assert telemetry.get_toolkit_git_sha() == "unknown"
    # A malformed HEAD (not a ``ref:`` line, not a valid SHA) must NOT
    # report ``branch=detached`` alongside ``sha=unknown``: that lies
    # about the checkout state. Return unknown for both.
    assert telemetry.get_toolkit_git_branch() == "unknown"


def test_classify_branch_privacy_bounded():
    """The classifier must collapse anything outside the allowed set to
    a fixed vocabulary — raw branch names are not permitted in telemetry.

    Rationale (see CONTRIBUTING.md privacy contract): branch names can
    carry aliases, personal names, customer labels, or free-form tokens.
    Emitting them raw would violate the documented "no developer
    identifier" guarantee.
    """
    # Allowed shipping branches pass through.
    assert telemetry._classify_branch("main") == "main"
    assert telemetry._classify_branch("main-ca") == "main-ca"
    # Special reserved values pass through.
    assert telemetry._classify_branch("detached") == "detached"
    assert telemetry._classify_branch("unknown") == "unknown"
    # Everything else — including anything that could carry identity —
    # collapses to "other".
    for personal in [
        "amilandin/some-feature",
        "nkemms/fix-bug",
        "customer-contoso/pilot",
        "release-2026-06",
        "hotfix",
        "wip",
        "some-random-label",
    ]:
        assert telemetry._classify_branch(personal) == "other", personal
    # Empty is "unknown", not "other" (nothing to classify).
    assert telemetry._classify_branch("") == "unknown"


def test_telemetry_schema_version_bumped_for_check_dimensions():
    """Version-gate the blockReason split on schema 1.5.

    1.4 added the ADO 7955324 check dimensions; 1.5 adds ``blockReason``
    (the admin-API-auth split of the single Blocked wedge). Bumping on any
    new emitted dimension lets a query gate on schema version.
    """
    assert telemetry.TELEMETRY_SCHEMA_VERSION == "1.5"


@pytest.mark.parametrize("release_line,expected", [
    ("da", "declarative_agent"),
    ("ca", "custom_agent"),
])
@pytest.mark.parametrize("head,branch", [
    ("ref: refs/heads/private-feature\n", "other"),
    ("a" * 40, "detached"),
    (None, "unknown"),
])
def test_distribution_family_survives_feature_branches_detached_and_archives(
    tmp_path, monkeypatch, release_line, expected, head, branch,
):
    Path(telemetry._TOOLKIT_RELEASE_LINE_PATH).write_text(
        json.dumps({"releaseLine": release_line}), encoding="utf-8",
    )
    git_dir = tmp_path / ".git"
    if head is not None:
        git_dir.mkdir()
        (git_dir / "HEAD").write_text(head, encoding="utf-8")
    monkeypatch.setattr(telemetry, "_find_git_dir", lambda: str(git_dir) if head is not None else None)
    assert telemetry.get_toolkit_git_branch() == branch
    assert telemetry.classify_agent_type(branch) == expected
    for source in ("adk", "cli", "connect"):
        events = telemetry.build_events(
            FakeRun(), env="dev", instance_id="i", tenant_id="t", agent_id="a",
            agent_count=1, scope="full", invocation_source=source, ikey_envelope=f"o:{DEV_TOKEN}",
        )
        assert all(event["data"]["agentType"] == expected for event in events)


@pytest.mark.parametrize("contents", [
    "{", "[]", "null", "{}", '{"releaseLine":[]}', '{"releaseLine":"private-label"}',
])
def test_invalid_distribution_marker_is_unknown_not_a_guess(contents):
    Path(telemetry._TOOLKIT_RELEASE_LINE_PATH).write_text(contents, encoding="utf-8")
    assert telemetry.classify_agent_type("main") == "unknown"
    assert telemetry.classify_flightcheck_agent_type("main", "adk") == "unknown"


def test_unreadable_distribution_marker_is_fail_open():
    Path(telemetry._TOOLKIT_RELEASE_LINE_PATH).mkdir()
    assert telemetry.classify_agent_type("main-ca") == "unknown"


@pytest.mark.parametrize("override,expected", [
    ("main", "declarative_agent"), ("main-ca", "custom_agent"), ("other", "unknown"),
])
def test_explicit_branch_override_takes_precedence_over_distribution(monkeypatch, override, expected):
    Path(telemetry._TOOLKIT_RELEASE_LINE_PATH).write_text('{"releaseLine":"da"}', encoding="utf-8")
    monkeypatch.setenv("ESS_ADK_GIT_BRANCH", override)
    assert telemetry.classify_agent_type(telemetry.get_toolkit_git_branch()) == expected


def test_classify_agent_type_maps_shipping_branches():
    assert telemetry.classify_agent_type("main-ca") == telemetry.AGENT_TYPE_CUSTOM
    assert telemetry.classify_agent_type("main") == telemetry.AGENT_TYPE_DECLARATIVE


@pytest.mark.parametrize("branch", [
    "other",
    "detached",
    "unknown",
    "",
    "release/1.0",
])
def test_classify_agent_type_unknown_branches_bucketed(branch):
    assert telemetry.classify_agent_type(branch) == telemetry.AGENT_TYPE_UNKNOWN


@pytest.mark.parametrize("branch", [
    "main",
    "other",
    "detached",
    "unknown",
    "",
])
def test_adk_flightcheck_runs_classify_as_declarative(branch):
    assert (
        telemetry.classify_flightcheck_agent_type(branch, "adk")
        == telemetry.AGENT_TYPE_DECLARATIVE
    )


def test_main_ca_adk_flightcheck_run_remains_custom():
    assert (
        telemetry.classify_flightcheck_agent_type("main-ca", "adk")
        == telemetry.AGENT_TYPE_CUSTOM
    )


def test_non_adk_flightcheck_runs_keep_branch_classification():
    assert (
        telemetry.classify_flightcheck_agent_type("main", "cli")
        == telemetry.AGENT_TYPE_DECLARATIVE
    )
    assert (
        telemetry.classify_flightcheck_agent_type("main-ca", "installer")
        == telemetry.AGENT_TYPE_CUSTOM
    )
    assert (
        telemetry.classify_flightcheck_agent_type("other", "connect")
        == telemetry.AGENT_TYPE_UNKNOWN
    )


def test_build_events_derives_flightcheck_agent_type_once(monkeypatch):
    calls = []

    monkeypatch.setattr(telemetry, "get_toolkit_git_branch", lambda: "other")

    def fake_classify(branch, invocation_source):
        calls.append((branch, invocation_source))
        return telemetry.AGENT_TYPE_DECLARATIVE

    monkeypatch.setattr(telemetry, "classify_flightcheck_agent_type", fake_classify)
    events = telemetry.build_events(
        FakeRun(),
        env="dev",
        instance_id="i",
        tenant_id="t",
        agent_id="a",
        agent_count=1,
        scope="full",
        invocation_source="cli",
        ikey_envelope=f"o:{DEV_TOKEN}",
    )

    assert calls == [("other", "cli")]
    assert all(
        event["data"]["agentType"] == telemetry.AGENT_TYPE_DECLARATIVE
        for event in events
    )


def test_derive_run_outcome_precedence():
    """errored > failed > blocked > warnings > ready (ADO 7590584, 7943641)."""
    # errored wins even when failures/blocked/warnings are also present.
    assert telemetry.derive_run_outcome(
        FakeRun(errors=1, failed=3, blocked=2, warnings=2)) == "Blocked (check errored)"
    # failed wins over blocked/warnings when nothing errored.
    assert telemetry.derive_run_outcome(
        FakeRun(errors=0, failed=1, blocked=2, warnings=5)) == "Failed"
    # blocked wins over warnings when nothing errored/failed. A blocked
    # essential capability is a release gate, not an advisory warning.
    assert telemetry.derive_run_outcome(
        FakeRun(errors=0, failed=0, blocked=1, warnings=5)) == "Blocked (gate)"
    # warnings-only run.
    assert telemetry.derive_run_outcome(
        FakeRun(errors=0, failed=0, warnings=1)) == "Ready with warnings"
    # clean run.
    assert telemetry.derive_run_outcome(
        FakeRun(errors=0, failed=0, warnings=0)) == "Ready"


def test_derive_run_outcome_blocked_only_is_not_ready():
    """Regression (ADO 7943641): a blocked-only run must NOT bucket as Ready.

    Before the fix ``derive_run_outcome`` had no blocked branch, so a run
    whose only non-passing rows were BLOCKED fell through to
    RUN_OUTCOME_READY — the donut said "Ready" for a run the runner scores
    NOT_READY with exit code 1.
    """
    assert telemetry.derive_run_outcome(
        FakeRun(errors=0, failed=0, blocked=1, warnings=0)
    ) == telemetry.RUN_OUTCOME_BLOCKED
    assert telemetry.RUN_OUTCOME_BLOCKED != telemetry.RUN_OUTCOME_READY


@pytest.mark.parametrize("section", ["5) TIME-TO-GREEN", "6) PER-TENANT"])
def test_readiness_queries_exclude_diagnostic_and_unknown_verdicts(section):
    query_pack = (
        Path(__file__).parents[2] / "solutions" / "ess-maker-skills"
        / "scripts" / "telemetry_queries.kql"
    ).read_text(encoding="utf-8")
    query = re.split(r"// -+\n", query_pack.split(section, 1)[1], maxsplit=2)[1]
    cohort_filter = re.search(r"\| where overall in \(([^)]+)\)", query)
    assert cohort_filter is not None, "Readiness denominators must exclude diagnostic-only runs"
    cohort = set(re.findall(r'"([^"]+)"', cohort_filter.group(1)))
    assert cohort == {"READY", "READY_WITH_WARNINGS", "NOT_READY"}
    green_filter = re.search(r"(?:ready =|countif\()\s*overall in \(([^)]+)\)", query)
    assert green_filter is not None, "Only explicit ready verdicts may count as green"
    green = set(re.findall(r'"([^"]+)"', green_filter.group(1)))
    assert green == {"READY", "READY_WITH_WARNINGS"}


# --- blockReason: splitting the Blocked wedge by cause (schema 1.5) --------
def test_derive_check_block_reason_only_for_blocked_checks():
    """``block_reason`` is meaningful only on a Blocked check; every other
    status emits "" so a passed/failed row never carries a cause."""
    for status in ("Passed", "Failed", "Error", "Warning", "Skipped"):
        assert telemetry.derive_check_block_reason(
            FakeCheck(status=status, block_reason="adminApiAuthorization")
        ) == ""
    # A blocked check surfaces its classified reason.
    assert telemetry.derive_check_block_reason(
        FakeCheck(status="Blocked", block_reason="adminApiAuthorization")
    ) == "adminApiAuthorization"


def test_derive_check_block_reason_bounds_to_allowed_enum():
    """A blocked check with an out-of-vocabulary or empty reason collapses to
    ``other`` — no free-form string is ever emitted (privacy contract), and
    pre-1.5 blocked rows (empty reason) bucket as ``other`` too."""
    assert telemetry.derive_check_block_reason(
        FakeCheck(status="Blocked", block_reason="totally-made-up")
    ) == "other"
    assert telemetry.derive_check_block_reason(
        FakeCheck(status="Blocked", block_reason="")
    ) == "other"


def test_derive_run_block_reason_precedence_auth_wins():
    """Run roll-up picks the highest-precedence cause among blocked checks:
    adminApiAuthorization > adminApiUnavailable > checkpointContract >
    profileCardinality > evidenceAmbiguous > other."""
    run = FakeRun(
        results=[
            FakeCheck(status="Blocked", block_reason="evidenceAmbiguous"),
            FakeCheck(status="Blocked", block_reason="adminApiAuthorization"),
            FakeCheck(status="Blocked", block_reason="adminApiUnavailable"),
        ],
        blocked=3,
    )
    assert telemetry.derive_run_block_reason(run) == "adminApiAuthorization"


def test_derive_run_block_reason_auth_countable_even_when_run_failed():
    """A run can have a blocked auth check but an overall Failed/Errored
    verdict (failed/errored rank above blocked in the donut). The run-level
    blockReason must still report the auth block so it stays countable
    independent of the final donut slice."""
    run = FakeRun(
        results=[
            FakeCheck(status="Failed", block_reason=""),
            FakeCheck(status="Blocked", block_reason="adminApiAuthorization"),
        ],
        failed=1,
        blocked=1,
    )
    # Overall verdict is Failed (failed outranks blocked)...
    assert telemetry.derive_run_outcome(run) == "Failed"
    # ...yet the auth block is still reported at run level.
    assert telemetry.derive_run_block_reason(run) == "adminApiAuthorization"


def test_derive_run_block_reason_empty_when_no_blocked_checks():
    """No blocked check anywhere -> "" (nothing to attribute)."""
    run = FakeRun(
        results=[
            FakeCheck(status="Passed"),
            FakeCheck(status="Failed", block_reason=""),
        ],
        failed=1,
        blocked=0,
    )
    assert telemetry.derive_run_block_reason(run) == ""


def test_build_events_emits_bounded_block_reason():
    """End to end: a blocked auth check produces a bounded ``blockReason`` on
    both its check event and the run event, and non-blocked rows emit ""."""
    run = FakeRun(
        results=[
            FakeCheck(checkpoint_id="CHK-1", status="Passed"),
            FakeCheck(
                checkpoint_id="CHK-2",
                status="Blocked",
                block_reason="adminApiAuthorization",
            ),
        ],
        passed=1,
        failed=0,
        blocked=1,
    )
    events = telemetry.build_events(
        run,
        env="dev",
        instance_id="i",
        tenant_id="t",
        agent_id="a",
        agent_count=1,
        scope="full",
        invocation_source="cli",
        ikey_envelope=f"o:{DEV_TOKEN}",
    )
    run_event = events[0]
    assert run_event["data"]["blockReason"] == "adminApiAuthorization"
    check_events = {e["data"]["checkpointId"]: e["data"] for e in events[1:]}
    assert check_events["CHK-1"]["blockReason"] == ""
    assert check_events["CHK-2"]["blockReason"] == "adminApiAuthorization"
    # Still a bounded enum value, never free text.
    for data in check_events.values():
        assert data["blockReason"] in telemetry._ALLOWED_BLOCK_REASONS or data["blockReason"] == ""


def test_classify_client_block_auth_vs_unavailable():
    """cli._classify_client_block: only HTTP 401/403 or AADSTS* count as an
    admin-API authorization block; everything else is adminApiUnavailable so
    the known test-ring 404-wrong-host case never inflates the auth metric."""
    from flightcheck import cli

    class _Resp:
        def __init__(self, status_code):
            self.status_code = status_code

    class _HttpError(Exception):
        def __init__(self, status_code):
            super().__init__(f"HTTP {status_code}")
            self.response = _Resp(status_code)

    # Authorization denials.
    assert cli._classify_client_block(_HttpError(401)) == "adminApiAuthorization"
    assert cli._classify_client_block(_HttpError(403)) == "adminApiAuthorization"
    assert cli._classify_client_block("AADSTS65001 consent required") == "adminApiAuthorization"
    assert cli._classify_client_block(Exception("AADSTS700016")) == "adminApiAuthorization"
    # Reach / availability failures — NOT auth.
    assert cli._classify_client_block(_HttpError(404)) == "adminApiUnavailable"
    assert cli._classify_client_block(_HttpError(500)) == "adminApiUnavailable"
    assert cli._classify_client_block("connection timed out") == "adminApiUnavailable"
    assert cli._classify_client_block(Exception("DNS failure")) == "adminApiUnavailable"


# --- End-to-end wiring: client failure -> CheckResult.block_reason -> payload
# These tests close the gap the pure-derivation tests leave open: they drive a
# real client error through cli._classify_client_block, attach the result to a
# real runner.CheckResult, and assert the derived blockReason lands on BOTH the
# run event and the check event payload. (Avery / PR #405 review.)
class _BlockWiringResp:
    def __init__(self, status_code):
        self.status_code = status_code


class _BlockWiringHttpError(Exception):
    def __init__(self, status_code):
        super().__init__(f"HTTP {status_code}")
        self.response = _BlockWiringResp(status_code)


def _blocked_check_from_error(error, checkpoint_id="DV-CONN-001"):
    """Mimic the production path: a required-client failure is classified and
    recorded on a Blocked CheckResult via block_reason."""
    from flightcheck import cli, runner

    return runner.CheckResult(
        checkpoint_id=checkpoint_id,
        category="Dataverse",
        priority="Critical",
        status="Blocked",
        description="admin client authorization",
        result="client failure (text redacted at emit time)",
        block_reason=cli._classify_client_block(error),
    )


def _run_from_checks(checks):
    from flightcheck import runner

    blocked = sum(1 for c in checks if c.status == "Blocked")
    return runner.RunResult(
        scope="full",
        started=telemetry._now().isoformat(),
        duration_secs=1.0,
        results=checks,
        total=len(checks),
        blocked=blocked,
        overall="NOT_READY",
        profile="full",
    )


def _events_for(run):
    return telemetry.build_events(
        run,
        env="dev",
        instance_id="i",
        tenant_id="t",
        agent_id="a",
        agent_count=1,
        scope="full",
        invocation_source="cli",
        ikey_envelope=f"o:{DEV_TOKEN}",
    )


@pytest.mark.parametrize(
    "error, expected",
    [
        (_BlockWiringHttpError(401), "adminApiAuthorization"),
        (_BlockWiringHttpError(403), "adminApiAuthorization"),
        ("AADSTS65001: consent required", "adminApiAuthorization"),
        (Exception("AADSTS700016 app not found"), "adminApiAuthorization"),
        (_BlockWiringHttpError(404), "adminApiUnavailable"),
        (_BlockWiringHttpError(500), "adminApiUnavailable"),
        ("connection timed out", "adminApiUnavailable"),
        (Exception("DNS failure"), "adminApiUnavailable"),
    ],
)
def test_client_failure_wires_block_reason_to_run_and_check_payloads(error, expected):
    """401/403/AADSTS* must surface as adminApiAuthorization on both events;
    404/timeout/5xx must surface as adminApiUnavailable (never auth)."""
    run = _run_from_checks([_blocked_check_from_error(error)])
    events = _events_for(run)

    run_event = events[0]
    assert run_event["data"]["blockReason"] == expected

    check_event = events[1]
    assert check_event["data"]["checkpointId"] == "DV-CONN-001"
    assert check_event["data"]["blockReason"] == expected
    # Bounded enum, never free text.
    assert check_event["data"]["blockReason"] in telemetry._ALLOWED_BLOCK_REASONS


def test_mixed_client_failures_run_reason_follows_precedence():
    """When one run carries both an auth denial (403) and a reach failure
    (timeout), the run-level blockReason reports the higher-precedence auth
    cause while each check keeps its own classified reason."""
    auth_check = _blocked_check_from_error(
        _BlockWiringHttpError(403), checkpoint_id="DV-CONN-001"
    )
    unavailable_check = _blocked_check_from_error(
        "connection timed out", checkpoint_id="DV-CONN-002"
    )
    run = _run_from_checks([unavailable_check, auth_check])
    events = _events_for(run)

    assert events[0]["data"]["blockReason"] == "adminApiAuthorization"
    by_id = {e["data"]["checkpointId"]: e["data"]["blockReason"] for e in events[1:]}
    assert by_id["DV-CONN-001"] == "adminApiAuthorization"
    assert by_id["DV-CONN-002"] == "adminApiUnavailable"


def test_non_blocked_client_check_emits_empty_block_reason():
    """A classified reason only counts when the check actually blocks; a
    Passed/Failed check must emit an empty blockReason even if a reason
    string is present on the record."""
    from flightcheck import runner

    passed = runner.CheckResult(
        checkpoint_id="DV-CONN-001",
        category="Dataverse",
        priority="Critical",
        status="Passed",
        description="admin client ok",
        result="ok",
        block_reason="adminApiAuthorization",
    )
    run = _run_from_checks([passed])
    events = _events_for(run)

    assert events[0]["data"]["blockReason"] == ""
    assert events[1]["data"]["blockReason"] == ""


def test_check_events_never_leak_free_text():
    events = telemetry.build_events(
        FakeRun(),
        env="dev",
        instance_id="i",
        tenant_id="t",
        agent_id="a",
        agent_count=1,
        scope="full",
        invocation_source="cli",
        ikey_envelope=f"o:{DEV_TOKEN}",
    )
    blob = json.dumps(events)
    assert "SECRET finding text" not in blob
    assert "SECRET remediation" not in blob
    for e in events[1:]:
        assert "result" not in e["data"]
        assert "remediation" not in e["data"]
        assert "description" not in e["data"]
        # enums/ids that ARE allowed:
        assert e["data"]["checkpointId"]
        assert e["data"]["status"] in ("Passed", "Failed")
        assert e["data"]["severity"] == "info"
        assert e["data"]["automationType"] == "automated"
        assert e["data"]["roles"] == "Entra Admin, ESS Maker / Agent Developer"


# --- NDJSON serialization -------------------------------------------------
def test_serialize_ndjson_is_newline_delimited_not_array():
    events = [{"a": 1}, {"b": 2}, {"c": 3}]
    body = telemetry.serialize_ndjson(events).decode("utf-8")
    assert not body.lstrip().startswith("[")
    lines = body.splitlines()
    assert len(lines) == 3
    assert [json.loads(line) for line in lines] == events
    assert body.endswith("\n")


# --- env / key resolution -------------------------------------------------
def test_resolve_ikey_defaults_to_prod():
    ikey, env = telemetry.resolve_ikey()
    assert env == "prod"
    assert ikey == telemetry.ARIA_IKEYS["prod"]


def test_resolve_ikey_prod(monkeypatch):
    monkeypatch.setenv("ESS_FLIGHTCHECK_ARIA_ENV", "prod")
    ikey, env = telemetry.resolve_ikey()
    assert env == "prod"
    assert ikey == telemetry.ARIA_IKEYS["prod"]


def test_resolve_ikey_explicit_override(monkeypatch):
    monkeypatch.setenv("ESS_FLIGHTCHECK_ARIA_IKEY", "custom-key-123")
    ikey, _ = telemetry.resolve_ikey()
    assert ikey == "custom-key-123"


def test_resolve_ikey_disabled(monkeypatch):
    monkeypatch.setenv("ESS_FLIGHTCHECK_TELEMETRY", "off")
    ikey, env = telemetry.resolve_ikey()
    assert ikey is None
    assert env == "prod"


def test_resolve_ikey_disabled_via_unified_adk_optout(monkeypatch):
    # `adk telemetry off` (ESS_ADK_TELEMETRY=off / ~/.adk/config) must silence
    # the legacy FlightCheck emitter too, matching the documented opt-out
    # (README / CONTRIBUTING.md).
    monkeypatch.setenv("ESS_ADK_TELEMETRY", "off")
    ikey, env = telemetry.resolve_ikey()
    assert ikey is None
    assert env == "prod"


# --- instance_id persistence ----------------------------------------------
def test_instance_id_generated_once_and_stable(tmp_path):
    local = str(tmp_path / ".local")
    first = telemetry.get_instance_id(local)
    second = telemetry.get_instance_id(local)
    assert first == second
    # Looks like a GUID and is persisted to disk.
    assert re.fullmatch(r"[0-9a-f-]{36}", first)
    assert (tmp_path / ".local" / ".instance_id").read_text().strip() == first


# --- emit: happy path + fail-open -----------------------------------------
def test_emit_posts_full_key_in_header_and_succeeds(monkeypatch, tmp_path):
    monkeypatch.setenv("ESS_FLIGHTCHECK_ARIA_ENV", "dev")
    captured = {}

    class FakeResp:
        status_code = 200

    def fake_post(url, data=None, headers=None, timeout=None):
        captured["url"] = url
        captured["data"] = data
        captured["headers"] = headers
        return FakeResp()

    monkeypatch.setattr(telemetry.requests, "post", fake_post)

    out = telemetry.emit_flightcheck_telemetry(
        FakeRun(),
        tenant_id="t",
        agent_id="a",
        scope="full",
        agent_count=1,
        local_dir=str(tmp_path / ".local"),
    )
    assert out["sent"] is True
    assert out["status"] == 200
    assert out["events"] == 3
    # FULL key in the header, tenant-token form in each envelope.
    assert captured["headers"]["apikey"] == telemetry.ARIA_IKEYS["dev"]
    assert captured["headers"]["Client-Id"] == "NO_AUTH"
    assert captured["headers"]["content-type"] == "application/x-json-stream"
    first_line = captured["data"].decode("utf-8").splitlines()[0]
    assert json.loads(first_line)["iKey"] == f"o:{DEV_TOKEN}"


def test_emit_tenant_id_is_raw(monkeypatch, tmp_path):
    """tenant_id is emitted RAW (Entra tenant GUID), never hashed/transformed.

    Per the approved Data Profile it is OII with "No Data Transformation"; a
    raw value is what makes per-tenant dashboard filtering usable.
    """
    captured = {}

    class FakeResp:
        status_code = 200

    def fake_post(url, data=None, headers=None, timeout=None):
        captured["data"] = data
        return FakeResp()

    monkeypatch.setattr(telemetry.requests, "post", fake_post)

    telemetry.emit_flightcheck_telemetry(
        FakeRun(),
        tenant_id="DEMO-TENANT-0001",
        agent_id="a",
        local_dir=str(tmp_path / ".local"),
    )
    for line in captured["data"].decode("utf-8").splitlines():
        assert json.loads(line)["data"]["tenantId"] == "DEMO-TENANT-0001"


def test_emit_is_fail_open_on_post_exception(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(telemetry.requests, "post", boom)

    out = telemetry.emit_flightcheck_telemetry(
        FakeRun(),
        tenant_id="t",
        agent_id="a",
        scope="full",
        local_dir=str(tmp_path / ".local"),
    )
    assert out["sent"] is False
    assert "RuntimeError" in out["reason"]


def test_emit_noop_when_disabled(monkeypatch, tmp_path):
    monkeypatch.setenv("ESS_FLIGHTCHECK_TELEMETRY", "off")
    called = {"n": 0}

    def fake_post(*a, **k):
        called["n"] += 1

    monkeypatch.setattr(telemetry.requests, "post", fake_post)
    out = telemetry.emit_flightcheck_telemetry(
        FakeRun(), tenant_id="t", local_dir=str(tmp_path / ".local")
    )
    assert out["sent"] is False
    assert out["reason"] == "disabled"
    assert called["n"] == 0


# --- connector derivation (ADO 7943641) -----------------------------------
@pytest.mark.parametrize("scope,expected", [
    ("workday", "workday"),
    ("workdaytenant", "workday"),
    ("workdayextension", "workday"),
    # ADO 7943641 review — SCOPE_MAP also defines these Workday-only scopes;
    # earlier revisions left them attributing to "" which under-counted real
    # Workday runs on the connector-adoption rollups.
    ("workdayda", "workday"),
    ("topics", "workday"),          # SCOPE_MAP label: "Workday Topics"
    ("Workday", "workday"),
    (" workday ", "workday"),
    ("WORKDAYDA", "workday"),       # case-insensitive
    (" topics ", "workday"),        # whitespace-tolerant
    ("servicenow", "servicenow"),
    ("ServiceNow", "servicenow"),
    # ADO 7943641 carry-over — profile and single-checkpoint runs pass a
    # wrapped scope ("profile:<name>" / "checkpoint:<id>"). Before the fix
    # these unwrapped to nothing and every DA profile run emitted "".
    ("profile:workday-da:final", "workday"),
    ("profile:workday-da:setup-readiness", "workday"),
    ("profile:workday-legacy:diagnostic", "workday"),
    ("PROFILE:Workday-DA:Final", "workday"),   # case-insensitive
    ("checkpoint:WD-CONN-012", "workday"),
    ("checkpoint:wd-wf-001", "workday"),
    ("checkpoint:SN-CONN-001", "servicenow"),
    ("profile:workday-da:post-connection", "workday"),
    ("profile:servicenow-hrsd:preflight", "servicenow"),
])
def test_derive_connector_from_scope_known(scope, expected):
    assert telemetry.derive_connector_from_scope(scope) == expected


@pytest.mark.parametrize("scope", [
    "full",                    # cross-connector run: per-check attribution wins
    "authentication",
    "environment",
    "external",
    "local",
    "publishing",
    "entraapp",
    # Wrapped non-connector scopes must stay "" too: a Dataverse or
    # environment checkpoint/profile is not connector-scoped.
    "checkpoint:DV-CONN-001",
    "checkpoint:ENV-001",
    "profile:dataverse-ready",
    "",
    None,
])
def test_derive_connector_from_scope_non_connector_is_empty(scope):
    assert telemetry.derive_connector_from_scope(scope) == ""


@pytest.mark.parametrize("category,expected", [
    ("Workday", "workday"),
    ("Workday Tenant", "workday"),
    ("Workday Extension", "workday"),
    ("Workday Workflows", "workday"),
    ("workday", "workday"),
    ("ServiceNow", "servicenow"),
    ("ServiceNow HRSD", "servicenow"),
    ("servicenow", "servicenow"),
])
def test_derive_connector_from_category_known(category, expected):
    assert telemetry.derive_connector_from_category(category) == expected


@pytest.mark.parametrize("category", [
    "Environment", "Authentication", "Prerequisites", "Local Files",
    "Publishing", "External Systems", "Licensing", "Solution", "Topics",
    "Configuration", "", None,
])
def test_derive_connector_from_category_cross_cutting_is_empty(category):
    # Cross-cutting checks intentionally do not attribute to a connector so
    # per-connector rollups aren't inflated by shared prerequisites.
    assert telemetry.derive_connector_from_category(category) == ""


def test_run_event_carries_connector_from_scope():
    events = telemetry.build_events(
        FakeRun(),
        env="dev",
        instance_id="i",
        tenant_id="00000000-0000-0000-0000-0000000000ab",
        tenant_name="Contoso",
        agent_id="a",
        agent_count=1,
        scope="workday",
        invocation_source="cli",
        ikey_envelope=f"o:{DEV_TOKEN}",
        run_id="r",
    )
    assert events[0]["data"]["connector"] == "workday"


def test_run_event_connector_empty_for_full_scope():
    events = telemetry.build_events(
        FakeRun(),
        env="dev",
        instance_id="i",
        tenant_id="00000000-0000-0000-0000-0000000000ab",
        tenant_name="Contoso",
        agent_id="a",
        agent_count=1,
        scope="full",
        invocation_source="cli",
        ikey_envelope=f"o:{DEV_TOKEN}",
        run_id="r",
    )
    # "full" scope leaves the run-level connector empty — per-check
    # categories give the finer split downstream.
    assert events[0]["data"]["connector"] == ""


def test_check_events_carry_connector_from_category():
    run = FakeRun(results=[
        FakeCheck(checkpoint_id="WD-1", category="Workday Tenant"),
        FakeCheck(checkpoint_id="SN-1", category="ServiceNow HRSD"),
        FakeCheck(checkpoint_id="AUTH-1", category="Authentication"),
    ], total=3, passed=3, failed=0)
    events = telemetry.build_events(
        run,
        env="dev",
        instance_id="i",
        tenant_id="00000000-0000-0000-0000-0000000000ab",
        tenant_name="Contoso",
        agent_id="a",
        agent_count=1,
        scope="full",
        invocation_source="cli",
        ikey_envelope=f"o:{DEV_TOKEN}",
        run_id="r",
    )
    check_events = [e for e in events if e["name"] == telemetry.EVENT_CHECK]
    connectors = [e["data"]["connector"] for e in check_events]
    assert connectors == ["workday", "servicenow", ""]


def test_profile_run_emits_profile_realm_and_check_contract_fields():
    run = FakeRun(
        results=[
            FakeCheck(
                severity="blocking",
                automation_type="active_probe",
            )
        ],
        total=1,
        passed=0,
        failed=0,
        blocked=1,
        profile="workday-da:post-connection",
        validation_context={"realm": "prod"},
    )
    events = telemetry.build_events(
        run,
        env="prod",
        instance_id="i",
        tenant_id="00000000-0000-0000-0000-0000000000ab",
        agent_id="a",
        agent_count=1,
        scope="profile:workday-da:post-connection",
        invocation_source="connect",
        ikey_envelope=f"o:{PROD_TOKEN}",
        run_id="r",
    )

    run_data = events[0]["data"]
    check_data = events[1]["data"]
    assert run_data["profile"] == "workday-da:post-connection"
    assert run_data["validationRealm"] == "prod"
    assert run_data["blocked"] == 1
    assert run_data["runOutcome"] == "Blocked (gate)"
    assert run_data["connector"] == "workday"
    assert check_data["severity"] == "blocking"
    assert check_data["automationType"] == "active_probe"


def test_schema_version_bump_records_ado_7955324_dimensions():
    # 1.4 recorded the ADO 7955324 check dimensions; 1.5 adds the blockReason
    # split (admin-API-auth cause of the Blocked wedge).
    assert telemetry.TELEMETRY_SCHEMA_VERSION == "1.5"
