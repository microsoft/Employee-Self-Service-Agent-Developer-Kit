# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Topic-set preview, explicit approval, single-attempt writes and readback."""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys
import time
from typing import Any
import uuid

import requests

from agentbuilder import (
    DEFAULT_TOKEN_CACHE,
    AgentBuilderClient,
    AgentBuilderError,
    AgentBuilderHTTPError,
    authenticate_flightcheck,
    environment_id_from_host,
    validate_environment_host,
)
from flightcheck.agent_scope import active_agent
from manage_topics_client import ManageTopicsClient
from manage_topics_presentation import result_text


RESULT_MARKER = "MANAGE_TOPICS_RESULT_JSON:"
REVIEW_MARKER = "MANAGE_TOPICS_REVIEW_JSON:"
TARGET_FIELDS = frozenset({"tenantId", "environmentId", "agentId"})
REQUEST_FIELDS = frozenset(
    {"contractVersion", "target", "action", "setKeys", "entry", "callerContext"}
)


class ManageTopicsError(ValueError):
    """A safe, structured entry failure without raw input or service bodies."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


def _entry_message(reason: str, message: str) -> str:
    if reason == "cancelled":
        return "Canceled. No topics were changed."
    if reason == "invalid_request":
        message = "Provide a valid add, enable or disable request with explicit whole topic-set keys. Restore is not supported."
    elif reason == "setup_not_run":
        message = (
            "ADK setup has not established the account, agent and environment "
            "in this workspace. Run /setup here, then return to this conversation "
            "and start a new topic-change request."
        )
    elif reason == "setup_incomplete":
        message += (
            " Run /setup in this workspace to continue setup for the same agent, "
            "keeping completed steps. Then return to this conversation and "
            "start a new topic-change request."
        )
    elif reason in ("setup_broken", "workspace_missing", "target_unverified", "target_not_found"):
        if reason == "target_not_found":
            message = (
                "The selected agent could not be accessed. Its availability "
                "could not be established; do not assume it was deleted."
            )
        message += (
            " Keep the existing target and completed setup steps. A supported "
            "recovery route for this problem has not been confirmed; do not "
            "create or select a replacement agent to continue this request."
        )
    elif reason == "access_denied":
        message = (
            "The signed-in account was denied read access to the selected agent "
            "or environment. Ask the administrator responsible for that agent "
            "and environment to check read access, then return here with a new "
            "request. Topic-edit permission is still unverified."
        )
    elif reason == "authentication_failed":
        message = (
            "I couldn't verify the signed-in account. This does not establish "
            "that the account lacks topic-edit permission. Return here with a "
            "new request after account access can be verified."
        )
    elif reason in ("authentication_or_evidence_failed", "evidence_read_failed"):
        message = (
            "I couldn't complete the topic review because account or topic "
            "evidence was unavailable. This does not establish an access denial, "
            "missing packages or already-correct topic states. Any new request "
            "will check the evidence again."
        )
    return message if "No topics were changed." in message else message + " No topics were changed."


def _entry_feedback(result: dict[str, Any]) -> dict[str, Any]:
    if result["writeStatus"] != "not_attempted":
        return result
    result["message"] = _entry_message(result["reason"], result["message"])
    if result["status"] == "blocked":
        blockers = result.get("blockers", ())
        if any(reason.startswith("installed_package_unverified:") for reason in blockers):
            result["message"] += (
                " Selected package installation could not be verified; this "
                "does not establish that a package is missing."
            )
        if any(reason.startswith("unresolved_member:") for reason in blockers):
            result["message"] += (
                " Some topic identities could not be resolved exactly; they "
                "may be missing or ambiguous. The selected scope was not narrowed."
            )
    return result


def _guid(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("An identity must be a GUID string.")
    return str(uuid.UUID(value))


def validate_request(value: Any, *, list_sets: bool = False) -> dict[str, Any]:
    """Validate provisional logical inputs, not topic-set membership."""
    if not isinstance(value, dict) or set(value) - REQUEST_FIELDS:
        raise ManageTopicsError("invalid_request", "Unsupported request shape.")
    version = value.get("contractVersion", 1)
    if type(version) is not int or version != 1:
        raise ManageTopicsError("invalid_request", "Unsupported request contract version.")
    target = value.get("target")
    try:
        if not isinstance(target, dict) or set(target) != TARGET_FIELDS:
            raise ValueError("Incomplete target.")
        target = {key: _guid(target[key]) for key in sorted(TARGET_FIELDS)}
    except ValueError as exc:
        raise ManageTopicsError(
            "invalid_request", "Provide one tenant, environment and agent ID."
        ) from exc
    action = value.get("action", "list" if list_sets else None)
    if action not in (
        ("list", "enable", "disable", "add") if list_sets else ("enable", "disable", "add")
    ):
        raise ManageTopicsError(
            "invalid_request", "Choose one action: add, enable or disable. Restore is not supported."
        )
    keys = value.get("setKeys", [] if list_sets else None)
    if (
        not isinstance(keys, list)
        or (bool(keys) if list_sets else not keys)
        or any(
            not isinstance(key, str)
            or not key
            or key != key.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in key)
            for key in keys
        )
        or len(set(keys)) != len(keys)
    ):
        raise ManageTopicsError(
            "invalid_request", "Provide distinct, nonempty topic-set keys."
        )
    if action == "add":
        from manage_topics_catalog import load_catalog
        from manage_topics_discovery import DiscoveryError

        try:
            catalog = load_catalog()
        except DiscoveryError as error:
            raise ManageTopicsError(error.reason, str(error)) from None
        supported = {item["key"] for item in catalog.document()["sets"] if "contentFolder" in item}
        if any(key not in supported for key in keys):
            raise ManageTopicsError("content_required", "Add requires sets with shipped topic content.")
    entry = value.get("entry")
    context = value.get("callerContext", {})
    if (
        entry not in ("direct", "caller")
        or not isinstance(context, dict)
        or (entry == "caller" and not context)
    ):
        raise ManageTopicsError(
            "invalid_request", "Provide a valid entry and retained caller context."
        )
    try:
        json.dumps(context, allow_nan=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise ManageTopicsError(
            "invalid_request", "Caller context must be a JSON object."
        ) from exc
    return {
        "contractVersion": version,
        "target": target,
        "action": action,
        "setKeys": list(keys),
        "entry": entry,
        "callerContext": deepcopy(context),
    }


def _read_object(path: Path, missing_reason: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise ManageTopicsError(
            missing_reason, "The active agent's workspace information is missing."
        ) from exc
    except (OSError, ValueError) as exc:
        raise ManageTopicsError(
            "setup_broken", "The existing setup information could not be read."
        ) from exc
    if not isinstance(value, dict):
        raise ManageTopicsError(
            "setup_broken", "The existing setup information is malformed."
        )
    return value


def _workspace_target(
    root: Path, target: dict[str, str], *, require_connect_ready: bool = True,
) -> dict[str, str]:
    setup = _read_object(root / ".local" / "setup" / "config.json", "setup_not_run")
    config = _read_object(root / ".local" / "config.json", "workspace_missing")
    slug = config.get("activeAgent")
    agents = config.get("agents", [])
    if (
        setup.get("schema_version") != 4
        or not isinstance(slug, str)
        or not slug.strip()
        or not isinstance(agents, list)
        or any(not isinstance(agent, dict) for agent in agents)
        or not isinstance(setup.get("agents"), dict)
    ):
        raise ManageTopicsError(
            "setup_broken", "The selected agent's saved setup information cannot be validated."
        )
    selected = active_agent(config, slug)
    matches = [
        (key, record)
        for key, record in setup["agents"].items()
        if isinstance(record, dict)
        and isinstance(record.get("agent"), dict)
        and record["agent"].get("workspace_slug") == slug
    ]
    if not selected or len(matches) != 1:
        raise ManageTopicsError(
            "target_unverified", "One active agent could not be established."
        )
    key, record = matches[0]
    environment = setup.get("environment")
    try:
        if not isinstance(environment, dict):
            raise ValueError("Missing canonical environment.")
        observed = {
            "tenantId": _guid(environment.get("tenant_id")),
            "environmentId": _guid(environment.get("id")),
            "agentId": _guid(record["agent"].get("id")),
        }
        if (
            observed != target
            or _guid(key) != target["agentId"]
            or _guid(selected.get("botId")) != target["agentId"]
            or selected.get("releaseLine", config.get("releaseLine")) != "da"
            or any(
                source.get("environmentId") is not None
                and _guid(source["environmentId"]) != target["environmentId"]
                for source in (config, selected)
            )
        ):
            raise ValueError("Conflicting target.")
        ring = environment.get("ring")
        host = validate_environment_host(
            environment.get("power_platform_api_endpoint", ""), ring
        )
        if environment_id_from_host(host, ring) != target["environmentId"]:
            raise ValueError("Conflicting environment host.")
        api_version = environment.get("api_version")
        if not isinstance(api_version, str) or not api_version.strip():
            raise ValueError("Missing API version.")
    except (TypeError, ValueError, AttributeError) as exc:
        raise ManageTopicsError(
            "target_unverified", "The request does not match verified workspace identity."
        ) from exc
    workspace = record.get("workspace", {})
    steps = record.get("steps", {})
    if not isinstance(workspace, dict) or not isinstance(steps, dict):
        raise ManageTopicsError(
            "setup_broken", "The selected agent's workspace preparation record is malformed.",
        )
    local_step = steps.get("SETUP-07", {})
    if not isinstance(local_step, dict):
        raise ManageTopicsError(
            "setup_broken", "The selected agent's local workspace setup step is malformed.",
        )
    workspace_recorded = (
        isinstance(workspace.get("folder"), str) and bool(workspace["folder"].strip())
        and isinstance(workspace.get("agent_path"), str) and bool(workspace["agent_path"].strip())
    )
    if not require_connect_ready and local_step.get("state") == "done" and not workspace_recorded:
        raise ManageTopicsError(
            "setup_broken",
            "Local workspace setup is recorded as complete, but its workspace information is missing.",
        )
    prepared = workspace_recorded and local_step.get("state") == "done"
    if (require_connect_ready and record.get("connect_ready") is not True) or (
        not require_connect_ready and not prepared
    ):
        raise ManageTopicsError(
            "setup_incomplete",
            "Selected-agent setup is incomplete." if require_connect_ready else
            "Setup has not finished preparing the selected agent's local workspace.",
        )
    return {"host": host, "ring": ring, "api_version": api_version}


def _result(
    reason: str,
    message: str,
    context: dict[str, Any],
    *,
    target: dict[str, str] | None = None,
    verified: bool = False,
    action: str | None = None,
) -> dict[str, Any]:
    result = {
        "contractVersion": 1,
        "contractStatus": "provisional",
        "status": (
            "cancelled" if reason == "cancelled" else
            "inspected" if reason == "inspection_only" else "blocked"
        ),
        "reason": reason,
        "message": _entry_message(reason, message),
        "completed": False,
        "writeStatus": "not_attempted",
        "target": target,
        "checks": {
            "account": "verified" if verified else "unverified",
            "targetReadAccess": "verified" if verified else "unverified",
            "writeAuthority": "unverified",
            "topicSets": "unverified",
        },
        "callerContext": deepcopy(context),
    }
    result["userMessage"] = result_text(result, action=action)
    return result


def inspect_request(
    value: Any,
    *,
    workspace_root: Path,
    account_hint: str | None = None,
    cancelled: bool = False,
) -> dict[str, Any]:
    """Inspect one target without changing topics, setup or caller progress.

    callerContext is private, in-memory return data; the CLI never emits it.
    """
    context = value.get("callerContext", {}) if isinstance(value, dict) else {}
    context = deepcopy(context) if isinstance(context, dict) else {}
    if cancelled:
        return _result(
            "cancelled", "Cancelled. No topic changes were attempted.", context
        )
    target = None
    stage = "authentication_failed"
    try:
        request = validate_request(value)
        context = request["callerContext"]
        target = request["target"]
        connection = _workspace_target(workspace_root, target, require_connect_ready=False)
        token, tenant_id, account = authenticate_flightcheck(
            connection["ring"],
            cache_path=workspace_root / DEFAULT_TOKEN_CACHE,
            account_hint=account_hint,
            include_connectivity=False,
            allow_write=False,
            emit_account_identity=False,
            return_account_identity=True,
        )
        if (
            _guid(tenant_id) != target["tenantId"]
            or not isinstance(account, str)
            or not account.strip()
            or (
                account_hint is not None
                and account.casefold() != account_hint.strip().casefold()
            )
        ):
            raise ManageTopicsError(
                "account_mismatch", "The authenticated account or tenant could not be verified."
            )
        stage = "target_unverified"
        client = AgentBuilderClient(
            connection["host"],
            token,
            ring=connection["ring"],
            tenant_id=tenant_id,
            api_version=connection["api_version"],
        )
        try:
            remote = client.get_agent(target["agentId"])
        finally:
            client.session.close()
        if _guid(remote.get("botId")) != target["agentId"]:
            raise ManageTopicsError(
                "target_unverified", "Direct lookup returned a different agent identity."
            )
    except ManageTopicsError as exc:
        return _result(exc.reason, str(exc), context, target=target)
    except AgentBuilderHTTPError as exc:
        reason = "authentication_failed" if stage == "authentication_failed" else {
            401: "authentication_failed",
            403: "access_denied",
            404: "target_not_found",
        }.get(exc.status_code, "target_unverified")
        return _result(
            reason, "The selected agent could not be accessed.",
            context, target=target,
        )
    except (AgentBuilderError, requests.RequestException, OSError, ValueError):
        # Service exception text may contain tokens or full response bodies.
        return _result(
            stage, "The read-only target check could not complete. No changes were attempted.",
            context, target=target,
        )
    return _result(
        "inspection_only",
        "Account and selected-agent read access verified. This read-only inspection "
        "does not run Manage topics; write authority and topic-set readiness "
        "remain unverified. Use --preview or --execute for the topic-set flow.",
        context, target=target, verified=True,
    )


def run_manage_topics(
    value: Any, *, workspace_root: Path, confirm,
    account_hint: str | None = None, cancelled: bool = False, preview: bool = False,
    review_only: bool = False, approved_binding: str | None = None,
    approval_deadline: float | None = None,
    list_sets: bool = False,
) -> dict[str, Any]:
    """Shared selected-agent entry; every write uses freshly verified evidence."""
    from manage_topics_catalog import load_catalog
    from manage_topics_discovery import DiscoveryError, DiscoveryTarget
    from manage_topics_execution import ManageTopicsSession, agent_set_overview
    from manage_topics_native import NativeActionBackend

    context = value.get("callerContext", {}) if isinstance(value, dict) else {}
    context = deepcopy(context) if isinstance(context, dict) else {}
    if cancelled:
        return _result("cancelled", "Cancelled. No changes were attempted.", context)
    target = None
    stage = "authentication_failed"
    try:
        request = validate_request(value, list_sets=list_sets)
        target = request["target"]
        connection = _workspace_target(workspace_root, target, require_connect_ready=False)
        discovery_target = DiscoveryTarget(target["tenantId"], target["environmentId"], target["agentId"])
        catalog = load_catalog()
        selected_keys = (
            tuple(item["key"] for item in catalog.document()["sets"])
            if list_sets else tuple(request["setKeys"])
        )
        read_only = preview or review_only or list_sets
        token, tenant, account = authenticate_flightcheck(
            connection["ring"],
            cache_path=workspace_root / DEFAULT_TOKEN_CACHE,
            account_hint=account_hint,
            include_connectivity=False,
            allow_write=not read_only,
            emit_account_identity=False,
            return_account_identity=True,
        )
        if (
            _guid(tenant) != target["tenantId"]
            or not isinstance(account, str) or not account.strip()
            or (account_hint is not None and account.casefold() != account_hint.strip().casefold())
        ):
            raise ManageTopicsError("account_mismatch", "The authenticated account or tenant could not be verified.")
        components = ManageTopicsClient(
            target["environmentId"], target["agentId"], target["tenantId"],
            ring=connection["ring"], host=connection["host"],
            token=token, account=account, read_only=read_only,
        )
        stage = "target_unverified"
        client = AgentBuilderClient(
            connection["host"], token, ring=connection["ring"],
            tenant_id=tenant, api_version=connection["api_version"],
        )
        try:
            backend = NativeActionBackend(
                client, discovery_target, selected_keys, catalog, account, components,
            )
            if list_sets and request["action"] == "add":
                from manage_topics_content_actions import content_set_overview
                result = content_set_overview(backend.read(), catalog, request["action"])
                result["callerContext"] = deepcopy(request["callerContext"])
                return result
            if list_sets:
                result = agent_set_overview(backend.read(), catalog, action=request["action"])
                result["callerContext"] = deepcopy(request["callerContext"])
                return result
            if request["action"] == "add":
                backend.action = "add"
            result = ManageTopicsSession(
                backend, request["action"], caller_context=request["callerContext"],
            ).run(
                confirm, preview=preview, review_only=review_only,
                approved_binding=approved_binding, approval_deadline=approval_deadline,
            )
            result["reason"] = next(iter(result["blockers"]), result["status"])
            return _entry_feedback(result)
        finally:
            client.session.close()
    except (ManageTopicsError, DiscoveryError) as error:
        return _result(error.reason, str(error), context, target=target)
    except AgentBuilderHTTPError as error:
        reason = "authentication_failed" if stage == "authentication_failed" else {
            401: "authentication_failed",
            403: "access_denied",
            404: "target_not_found",
        }.get(error.status_code, "evidence_read_failed")
        return _result(
            reason, "The selected agent could not be accessed.", context, target=target,
        )
    except (AgentBuilderError, requests.RequestException, OSError, ValueError):
        return _result(
            "authentication_or_evidence_failed",
            "The account or topic-set evidence could not be verified. No changes were attempted.",
            context, target=target,
        )


def review_manage_topics(value: Any, *, workspace_root: Path, account_hint=None) -> dict:
    from manage_topics_approval import TopicReviewError, TopicReviewStore

    try:
        request = validate_request(value)
        result = run_manage_topics(
            request, workspace_root=workspace_root, account_hint=account_hint,
            confirm=None, review_only=True,
        )
        binding = result.pop("_reviewBinding", None)
        if result["status"] == "review_ready":
            result.update(TopicReviewStore(workspace_root).create(request, binding))
        return result
    except (ManageTopicsError, TopicReviewError) as error:
        return _result(error.reason, str(error), {})


def apply_topic_review(
    review_id: str, decision: str, *, workspace_root: Path, account_hint=None,
) -> dict:
    from manage_topics_approval import TopicReviewError, TopicReviewStore

    try:
        pending = TopicReviewStore(workspace_root).consume(review_id)
        if decision in ("deny", "cancel"):
            action = pending["request"]["action"]
            result = _result("cancelled", "Canceled. No topics were changed.", {}, action=action)
            if decision == "deny":
                result.update(status="denied", reason="denied", message="Not approved. No topics were changed.")
                result["userMessage"] = result_text(result, action=action)
            return result
        if decision != "approve":
            raise TopicReviewError("explicit_approval_required")
        # Authentication and discovery must not extend the original review window.
        deadline = min(
            pending["createdMonotonic"] + 300, time.monotonic() + pending["remainingSeconds"],
        )
        return run_manage_topics(
            pending["request"], workspace_root=workspace_root, account_hint=account_hint,
            confirm=lambda _: decision, approved_binding=pending["binding"],
            approval_deadline=deadline,
        )
    except TopicReviewError as error:
        result = _result(error.reason, str(error), {})
        result.update(status="review_required")
        result["userMessage"] = result_text(result)
        return result


def _confirm_stdin(plan: dict[str, Any]) -> str:
    print(REVIEW_MARKER + json.dumps(plan, sort_keys=True), flush=True)
    print(plan["userMessage"], file=sys.stderr, flush=True)
    print(
        "Review the topic changes above. Enter approve, deny or cancel:",
        file=sys.stderr, flush=True,
    )
    answer = sys.stdin.readline()
    return answer.strip().casefold() if answer else "cancel"


def _print_result(result: dict[str, Any], *, chat_output: bool) -> None:
    if chat_output:
        public = {key: result[key] for key in (
            "contractVersion", "status", "completed", "writeStatus", "userMessage",
            "reviewId", "expiresAt", "expiresInSeconds", "setCount", "discoveryComplete",
            "selectionQuestion", "approvalQuestion", "allAlreadyCorrect",
        ) if key in result}
        if "sets" in result:
            public["sets"] = [
                {"key": item["key"], "name": item["name"]} for item in result["sets"]
            ]
    else:
        public = {key: item for key, item in result.items() if key != "callerContext"}
    print(RESULT_MARKER + json.dumps(public, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace-root", type=Path, default=Path.cwd())
    parser.add_argument("--account", help="Verify this Microsoft work account.")
    parser.add_argument("--cancel", action="store_true")
    parser.add_argument(
        "--chat-output", action="store_true",
        help="Emit only the rendered message and chat-flow metadata, without raw diagnostics.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true", help="Read and plan without write scopes or executable approval.")
    mode.add_argument("--execute", action="store_true", help="Read one JSON request line, then collect explicit approval on standard input.")
    mode.add_argument("--review", action="store_true", help="Prepare a five-minute, single-use review for chat approval.")
    mode.add_argument("--apply-review", metavar="REVIEW_ID", help="Consume a pending review using the maker's explicit decision.")
    mode.add_argument("--list-sets", action="store_true", help="List provisional source definitions, not installed availability.")
    mode.add_argument("--list-agent-sets", action="store_true", help="Read the selected agent's available topic sets and aggregate states.")
    parser.add_argument("--decision", choices=("approve", "deny", "cancel"), help="Actual maker decision for --apply-review; never preselected.")
    args = parser.parse_args(argv)
    if args.chat_output and args.execute:
        parser.error("--chat-output is for structured chat, not interactive --execute.")
    if bool(args.apply_review) != bool(args.decision) or (args.apply_review and args.cancel):
        parser.error("--apply-review requires --decision and cannot be combined with --cancel.")
    if args.list_sets:
        from manage_topics_catalog import load_catalog
        from manage_topics_discovery import DiscoveryError

        try:
            document = load_catalog().document()
            result = {
                "contractVersion": 1, "status": "source_catalog_only",
                "authorityStatus": document["authorityStatus"],
                "completed": False, "writeStatus": "not_attempted",
                "sets": [{"key": item["key"], "name": item["name"]} for item in document["sets"]],
            }
            result["userMessage"] = result_text(result)
        except DiscoveryError as error:
            result = _result(error.reason, str(error), {})
        _print_result(result, chat_output=args.chat_output)
        return 0 if result["status"] == "source_catalog_only" else 1
    if args.execute and not args.cancel:
        print(
            "Enter one JSON request line. Approval follows the live topic review.",
            file=sys.stderr, flush=True,
        )
    try:
        value = {} if args.apply_review or (args.cancel and sys.stdin.isatty()) else (
            json.loads(sys.stdin.readline()) if args.execute else json.load(sys.stdin)
        )
    except (OSError, ValueError):
        result = _result(
            "cancelled" if args.cancel else "invalid_request",
            "Cancelled. No topic changes were attempted." if args.cancel
            else "Provide one JSON request on standard input.",
            {},
        )
    else:
        if args.cancel:
            result = inspect_request(
                value, workspace_root=args.workspace_root,
                account_hint=args.account, cancelled=True,
            )
        elif args.apply_review:
            result = apply_topic_review(
                args.apply_review, args.decision, workspace_root=args.workspace_root,
                account_hint=args.account,
            )
        elif args.review:
            result = review_manage_topics(
                value, workspace_root=args.workspace_root, account_hint=args.account,
            )
        elif args.list_agent_sets:
            result = run_manage_topics(
                value, workspace_root=args.workspace_root, confirm=None,
                account_hint=args.account, list_sets=True,
            )
        elif args.preview or args.execute:
            result = run_manage_topics(
                value, workspace_root=args.workspace_root, confirm=_confirm_stdin,
                account_hint=args.account, cancelled=args.cancel, preview=args.preview,
            )
        else:
            result = inspect_request(
                value, workspace_root=args.workspace_root,
                account_hint=args.account, cancelled=args.cancel,
            )
    _print_result(result, chat_output=args.chat_output)
    return 0 if (
        result["status"] in (
            "inspected", "preview", "review_ready", "sets_listed",
            "cancelled", "denied",
        )
        or result.get("completed") is True
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
