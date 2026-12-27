# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Connect-owned policy for accepting Workday DA readiness results."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from flightcheck.da_checks import resolve_setup_checkpoint


PHASE_ORDER = (
    "preflight",
    "entra",
    "workday-admin",
    "connections",
    "runtime",
    "maker-validation",
)


@dataclass(frozen=True)
class CheckpointPolicy:
    phase_id: str
    manual_evidence: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ProfilePolicy:
    phase_id: str
    checkpoints: tuple[str, ...]
    families: Mapping[str, int]
    clients: tuple[str, ...]


CHECKPOINT_POLICIES: dict[str, CheckpointPolicy] = {
    "ENV-001": CheckpointPolicy("preflight"),
    "ENV-002": CheckpointPolicy("preflight"),
    "ENV-009": CheckpointPolicy("runtime"),
    "ENV-CAPACITY-001": CheckpointPolicy("preflight"),
    resolve_setup_checkpoint("agent-access"): CheckpointPolicy("preflight"),
    resolve_setup_checkpoint("agent-content"): CheckpointPolicy("preflight"),
    "WD-DA-PKG-001": CheckpointPolicy("connections"),
    "WD-DA-FLOW-001": CheckpointPolicy("runtime"),
    "WD-ENTRA-SCOPE-001": CheckpointPolicy("entra"),
    "WD-ENTRA-CONSENT-001": CheckpointPolicy("entra"),
    "WD-ASSIGN-001": CheckpointPolicy("entra"),
    "WD-ENTRA-NAMEID-001": CheckpointPolicy("entra"),
    "WD-ENTRA-SIGNOPT-001": CheckpointPolicy(
        "entra",
        (("entra", "administrator-configuration-verified"),),
    ),
    "WD-CONN-010": CheckpointPolicy(
        "entra",
        (
            ("entra", "administrator-configuration-verified"),
            ("workday-admin", "administrator-response-validated"),
        ),
    ),
    "WD-CONN-102": CheckpointPolicy("entra"),
    "WD-API-CLIENT-001": CheckpointPolicy(
        "workday-admin",
        (("workday-admin", "administrator-response-validated"),),
    ),
    "WD-TENANT-001": CheckpointPolicy(
        "workday-admin",
        (("workday-admin", "administrator-response-validated"),),
    ),
    "WD-SEC-003": CheckpointPolicy(
        "workday-admin",
        (("workday-admin", "administrator-response-validated"),),
    ),
    "WD-NET-001": CheckpointPolicy(
        "workday-admin",
        (("workday-admin", "administrator-response-validated"),),
    ),
    "WD-CONN-AUTH-001": CheckpointPolicy(
        "connections",
        (("connections", "physical-connections-verified"),),
    ),
    "DV-CONN-001": CheckpointPolicy("runtime"),
    "DA-CONN": CheckpointPolicy("runtime"),
    "WD-CONN-012": CheckpointPolicy("runtime"),
    "WD-CONN-013": CheckpointPolicy("runtime"),
    "WD-DA-AUTH-001": CheckpointPolicy("runtime"),
    "WD-REST-001": CheckpointPolicy(
        "connections",
        (
            ("workday-admin", "administrator-response-validated"),
            ("connections", "physical-connections-verified"),
        ),
    ),
    "WD-REST-002": CheckpointPolicy("runtime"),
    "WD-DA-TOPIC-001": CheckpointPolicy("runtime"),
    "WD-DA-WIRING-001": CheckpointPolicy("runtime"),
    "WD-DA-ATTACH-001": CheckpointPolicy(
        "runtime",
        (("runtime", "flow-attachment-confirmed"),),
    ),
}


PROFILE_POLICIES: dict[str, ProfilePolicy] = {
    "workday-da:setup-readiness": ProfilePolicy(
        phase_id="preflight",
        checkpoints=(
            resolve_setup_checkpoint("agent-access"),
            resolve_setup_checkpoint("agent-content"),
        ),
        families={},
        clients=("agentbuilder",),
    ),
    "workday-da:external-prerequisites": ProfilePolicy(
        phase_id="workday-admin",
        checkpoints=(
            # Privileged Entra checks remain in the independent registry until
            # role-aware execution can invoke them with the correct account.
            "WD-ENTRA-SIGNOPT-001",
            "WD-API-CLIENT-001",
            "WD-TENANT-001",
        ),
        families={},
        clients=(),
    ),
    "workday-da:package-ready": ProfilePolicy(
        phase_id="connections",
        checkpoints=("WD-DA-PKG-001",),
        families={},
        clients=("dataverse",),
    ),
    "workday-da:dataverse-ready": ProfilePolicy(
        phase_id="runtime",
        checkpoints=(
            "WD-DA-PKG-001",
            "WD-DA-FLOW-001",
            "DV-CONN-001",
        ),
        families={},
        clients=("dataverse",),
    ),
    "workday-da:post-connection": ProfilePolicy(
        phase_id="runtime",
        checkpoints=(
            "WD-DA-PKG-001",
            "WD-DA-FLOW-001",
            "WD-CONN-012",
            "WD-DA-AUTH-001",
            "DV-CONN-001",
            "WD-REST-001",
        ),
        families={},
        clients=("dataverse",),
    ),
    "workday-da:post-agent-wiring": ProfilePolicy(
        phase_id="runtime",
        checkpoints=(
            "WD-DA-TOPIC-001",
            "WD-DA-WIRING-001",
            "WD-DA-ATTACH-001",
            "WD-REST-002",
        ),
        families={},
        clients=("agentbuilder",),
    ),
    "workday-da:post-runtime": ProfilePolicy(
        phase_id="maker-validation",
        checkpoints=("WD-DA-FLOW-001",),
        families={},
        clients=("dataverse",),
    ),
    "workday-da:final": ProfilePolicy(
        phase_id="maker-validation",
        checkpoints=(
            resolve_setup_checkpoint("agent-access"),
            resolve_setup_checkpoint("agent-content"),
            "WD-DA-PKG-001",
            "WD-DA-FLOW-001",
            "WD-ENTRA-SIGNOPT-001",
            "WD-API-CLIENT-001",
            "WD-TENANT-001",
            "WD-CONN-012",
            "WD-DA-AUTH-001",
            "DV-CONN-001",
            "WD-REST-001",
            "WD-REST-002",
            "WD-DA-TOPIC-001",
            "WD-DA-WIRING-001",
            "WD-DA-ATTACH-001",
        ),
        families={},
        clients=("agentbuilder", "dataverse"),
    ),
}


PHASE_REQUIRED_PROFILES: dict[str, tuple[str, ...]] = {
    phase_id: tuple(
        profile_name
        for profile_name, policy in PROFILE_POLICIES.items()
        if policy.phase_id == phase_id
    )
    for phase_id in PHASE_ORDER
}

CHECKPOINT_PHASES = {
    checkpoint_id: policy.phase_id
    for checkpoint_id, policy in CHECKPOINT_POLICIES.items()
}

MANUAL_EVIDENCE = {
    checkpoint_id: policy.manual_evidence
    for checkpoint_id, policy in CHECKPOINT_POLICIES.items()
    if policy.manual_evidence
}


def checkpoint_phase(checkpoint_id: str, fallback: str) -> str:
    if checkpoint_id.startswith("DA-CONN-"):
        return "runtime"
    policy = CHECKPOINT_POLICIES.get(checkpoint_id)
    return policy.phase_id if policy is not None else fallback


def manual_evidence_for(
    checkpoint_id: str,
) -> tuple[tuple[str, str], ...]:
    policy = CHECKPOINT_POLICIES.get(checkpoint_id)
    return policy.manual_evidence if policy is not None else ()


def required_profiles(state: Mapping, phase_id: str) -> tuple[str, ...]:
    from workday_connect_mode import is_non_hybrid

    if not is_non_hybrid(state):
        return PHASE_REQUIRED_PROFILES[phase_id]
    return {
        "preflight": ("workday-da:setup-readiness",),
        "entra": (),
        "workday-admin": ("workday-da:external-prerequisites",),
        "connections": (),
        "runtime": ("workday-da:post-agent-wiring",),
        "maker-validation": ("workday-da:final",),
    }[phase_id]


def profile_policy(profile_name: str, state: Mapping) -> ProfilePolicy:
    from workday_connect_mode import is_non_hybrid

    policy = PROFILE_POLICIES[profile_name]
    if not is_non_hybrid(state):
        return policy
    applicable = {name for phase in PHASE_ORDER for name in required_profiles(state, phase)}
    if profile_name not in applicable:
        raise ValueError(f"{profile_name} is not applicable to non-hybrid Workday Connect.")
    if profile_name != "workday-da:final":
        return policy
    native_checkpoints = {"WD-REST-001"}
    for name in applicable - {profile_name}:
        native_checkpoints.update(PROFILE_POLICIES[name].checkpoints)
    return ProfilePolicy(
        phase_id=policy.phase_id,
        checkpoints=tuple(key for key in policy.checkpoints if key in native_checkpoints),
        families=policy.families,
        clients=tuple(client for client in policy.clients if client != "dataverse"),
    )
