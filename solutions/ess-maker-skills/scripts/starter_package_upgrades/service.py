# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Host-neutral starter package upgrade workflow.

The CLI and the MCP server are thin adapters over UpgradeService. Every
operation returns plain JSON-compatible dictionaries or raises UpgradeError
with a stable code and a maker-facing message.

Safety rules enforced here:
- apply needs an explicit confirmation and a single-use, short-lived review;
- an attempt marker is written before any submission, and an unsettled marker
  blocks a new review or apply until a readback settles it;
- an apply is never retried automatically;
- local, unpushed agent edits block the upgrade, so a later refresh can't
  silently replace them.
"""

from __future__ import annotations

import functools
from pathlib import Path
from typing import Any, Callable, TypeVar

from starter_package_upgrades import api as upgrade_api
from starter_package_upgrades.contract import (
    Decision,
    Preview,
    Resolution,
    UpgradeContractError,
    build_apply_body,
    custom_content,
    parse_preview,
)
from starter_package_upgrades.documents import (
    ConverterUnavailable,
    Converters,
    build_custom_change_set,
    build_documents,
    default_converters,
    fingerprint,
    live_rows,
    public_document,
    row_key,
)
from starter_package_upgrades.errors import UpgradeError
from starter_package_upgrades.review_store import UpgradeStateError, UpgradeStateStore


CHECKED_KINDS = frozenset({"topic", "instructions", "connectionReference", "environmentVariable"})
LOCAL_CHANGE_LIMIT = 50

REFRESH_STEP = (
    "Refresh your local workspace: run /setup for this agent and choose "
    "Checkpoint and refresh when it reports that the agent changed."
)
DRAFT_STEP = "The upgrade changed the agent's draft only. Test it in Copilot Studio and publish when ready."


_REJECTIONS = {
    409: (
        "stale_preview",
        "The agent or its template changed after this review, so nothing was applied. "
        "Start a new upgrade review.",
    ),
    405: (
        "upgrade_unavailable",
        "Starter package upgrades, or this kind of resolution, aren't available for this agent right now. "
        "Nothing was applied.",
    ),
    404: (
        "agent_unavailable",
        "The agent or the template version is no longer available. Nothing was applied. "
        "Start a new upgrade review.",
    ),
    401: (
        "permission_denied",
        "Your sign-in wasn't accepted. Nothing was applied. Sign in again with /setup and retry the review.",
    ),
    403: (
        "permission_denied",
        "Your account can't change this agent. Upgrading needs editor access with read-write permission. "
        "Nothing was applied.",
    ),
    400: (
        "apply_invalid",
        "The service rejected the upgrade request. Nothing was applied. Start a new upgrade review.",
    ),
}


_Operation = TypeVar("_Operation", bound=Callable[..., dict[str, Any]])


def _maker_errors(operation: _Operation) -> _Operation:
    """Report local state failures as UpgradeError, so adapters never see a raw storage error."""

    @functools.wraps(operation)
    def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return operation(*args, **kwargs)
        except UpgradeStateError as exc:
            raise UpgradeError(exc.code, str(exc)) from exc

    return wrapper  # type: ignore[return-value]


def _http_error(exc: Exception, operation: str) -> UpgradeError:
    status = getattr(exc, "status_code", None)
    details = {
        key: value
        for key, value in (
            ("errorCode", getattr(exc, "error_code", None)),
            ("requestId", getattr(exc, "request_id", None)),
            ("correlationId", getattr(exc, "correlation_id", None)),
        )
        if value
    }
    if status in (401, 403, 404, 405):
        code, message = _REJECTIONS[status]
        message = message.replace(" Nothing was applied.", "")
        return UpgradeError(code, message, http_status=status, details=details)
    retryable = status is None or status == 429 or status >= 500
    return UpgradeError(
        f"{operation}_failed",
        f"The upgrade {operation} couldn't be loaded. Try again in a moment.",
        retryable=retryable,
        http_status=status,
        details=details,
    )


class _UnavailableConverters:
    def __getattr__(self, name: str) -> Callable[..., Any]:
        def unavailable(*_args: Any) -> Any:
            raise ConverterUnavailable("The local YAML converter isn't available.")

        return unavailable


def _default_connect(root: Path, account: str | None) -> tuple[Any, dict[str, Any], dict[str, Any]]:
    from setup_existing_da import connect_selected_dev_workspace

    return connect_selected_dev_workspace(root, account)


def _default_agent_folder(root: Path) -> Path:
    from agent_instructions import _active_agent_folder

    return _active_agent_folder(root)


def _default_pending_changes(folder: Path) -> dict[str, list[str]]:
    from workspace_state import inspect_pending_changes

    return inspect_pending_changes(folder)


def _target_matches(expected: dict[str, Any], target: dict[str, Any]) -> bool:
    return all(
        expected.get(section, {}).get(field) == target.get(section, {}).get(field)
        for section, fields in (
            ("environment", ("id", "tenantId", "ring", "powerPlatformApiEndpoint")),
            ("agent", ("id", "schemaName", "realm")),
        )
        for field in fields
    )


def _target_summary(target: dict[str, Any]) -> dict[str, Any]:
    agent = target.get("agent", {})
    return {
        "environmentId": target.get("environment", {}).get("id"),
        "agentId": agent.get("id"),
        "agentSchemaName": agent.get("schemaName"),
    }


def _public_attempt(attempt: dict[str, Any]) -> dict[str, Any]:
    return {
        "attemptId": attempt.get("attemptId"),
        "startedAt": attempt.get("startedAt"),
        "previousRevision": attempt.get("previousVersion"),
        "targetRevision": attempt.get("targetVersion"),
        "targetVersion": attempt.get("templateTargetVersion"),
        "outcome": attempt.get("outcome"),
    }


class UpgradeService:
    def __init__(
        self,
        root: Path,
        *,
        account: str | None = None,
        connect: Callable[[Path, str | None], tuple[Any, dict[str, Any], dict[str, Any]]] = _default_connect,
        converters_factory: Callable[[], Converters] = default_converters,
        store: UpgradeStateStore | None = None,
        api: Any = upgrade_api,
        agent_folder: Callable[[Path], Path] = _default_agent_folder,
        pending_changes: Callable[[Path], dict[str, list[str]]] = _default_pending_changes,
    ) -> None:
        self.root = Path(root).resolve()
        self.account = account
        self._connect_fn = connect
        self._converters_factory = converters_factory
        self._converters: Any = None
        self.store = store or UpgradeStateStore(self.root)
        self.api = api
        self._agent_folder = agent_folder
        self._pending_changes = pending_changes

    # ----- shared helpers -------------------------------------------------

    def _connect(self) -> tuple[Any, dict[str, Any], dict[str, Any]]:
        try:
            return self._connect_fn(self.root, self.account)
        except UpgradeError:
            raise
        except Exception as exc:
            if type(exc).__name__ == "ExistingDASetupError":
                raise UpgradeError("setup_required", str(exc)) from exc
            if hasattr(exc, "status_code"):
                raise _http_error(exc, "connection") from exc
            raise UpgradeError(
                "connection_failed",
                f"Couldn't connect to the selected agent: {exc}",
                retryable=True,
            ) from exc

    def _converters_or_unavailable(self) -> Any:
        if self._converters is None:
            try:
                self._converters = self._converters_factory()
            except Exception:
                self._converters = _UnavailableConverters()
        return self._converters

    def _require_clean_workspace(self) -> None:
        try:
            folder = self._agent_folder(self.root)
        except (OSError, ValueError) as exc:
            raise UpgradeError(
                "workspace_unavailable",
                "The selected agent's local folder couldn't be found. Run /setup for this agent first.",
            ) from exc
        if not folder.exists():
            return
        try:
            pending = self._pending_changes(folder)
        except FileNotFoundError as exc:
            raise UpgradeError(
                "workspace_baseline_missing",
                "The local agent folder has no baseline, so local edits can't be checked. "
                "Refresh it with /setup before upgrading.",
            ) from exc
        files = sorted({path for paths in pending.values() for path in paths})
        if files:
            raise UpgradeError(
                "local_changes",
                "Your local agent files have changes that aren't pushed. Push them or set them aside first: "
                "after an upgrade, refreshing the workspace replaces local agent files.",
                details={"files": files[:LOCAL_CHANGE_LIMIT], "fileCount": len(files)},
            )

    def _preview(self, client: Any, target: dict[str, Any]) -> tuple[dict[str, Any], Preview]:
        try:
            raw = self.api.preview(client, target["agent"]["id"])
        except Exception as exc:
            if hasattr(exc, "status_code"):
                raise _http_error(exc, "preview") from exc
            raise UpgradeError(
                "preview_failed", f"The upgrade preview couldn't be loaded: {exc}", retryable=True
            ) from exc
        try:
            return raw, parse_preview(raw)
        except UpgradeContractError as exc:
            raise UpgradeError(exc.code, str(exc)) from exc

    def _refuse_pending(self, target: dict[str, Any]) -> None:
        attempt = self.store.pending_attempt(target)
        if attempt is not None:
            raise UpgradeError(
                "attempt_pending",
                UpgradeStateError.MESSAGES["attempt_pending"],
                details={"attempt": _public_attempt(attempt)},
            )

    def _view(self, session_id: str, target: dict[str, Any], preview: Preview, documents: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "sessionId": session_id,
            "target": _target_summary(target),
            "upgrade": preview.summary(),
            "documents": [public_document(document) for document in documents],
            "resolutions": [resolution.value for resolution in Resolution],
        }

    # ----- operations -----------------------------------------------------

    @_maker_errors
    def open(self) -> dict[str, Any]:
        """Read the upgrade preview and the maker's live rows. Never writes to the agent."""
        client, target, components = self._connect()
        self._refuse_pending(target)
        self._require_clean_workspace()
        raw, preview = self._preview(client, target)
        documents = (
            build_documents(preview, components, self._converters_or_unavailable())
            if preview.update_available
            else []
        )
        session_id = self.store.save_session({"target": target, "preview": raw, "documents": documents})
        view = self._view(session_id, target, preview, documents)
        if not preview.update_available:
            view["message"] = "This agent already uses the latest starter package version."
        return view

    @_maker_errors
    def get_session(self, session_id: str) -> dict[str, Any]:
        session = self._load_session(session_id)
        return self._view(session_id, session["target"], parse_preview(session["preview"]), session["documents"])

    def _load_session(self, session_id: str) -> dict[str, Any]:
        try:
            return self.store.load_session(session_id)
        except UpgradeStateError as exc:
            raise UpgradeError(exc.code, str(exc)) from exc

    @_maker_errors
    def review(self, session_id: str, decisions: Any) -> dict[str, Any]:
        """Validate the maker's decisions and stage a single-use apply confirmation."""
        session = self._load_session(session_id)
        preview = parse_preview(session["preview"])
        documents = {document["selectionId"].casefold(): document for document in session["documents"]}
        if not isinstance(decisions, list):
            raise UpgradeError("invalid_decision", "Decisions must be a list.")

        resolved: dict[str, Decision] = {}
        expected_items: dict[str, dict[str, Any]] = {}
        try:
            for entry in decisions:
                if not isinstance(entry, dict) or not isinstance(entry.get("selectionId"), str):
                    raise UpgradeContractError("invalid_decision", "Each decision needs a selectionId.")
                selection_id = entry["selectionId"]
                try:
                    resolution = Resolution(entry.get("resolution"))
                except ValueError:
                    raise UpgradeContractError(
                        "invalid_decision",
                        f"{selection_id!r} needs KeepMaker, TakeTemplate or UseCustom.",
                    ) from None
                merged_text = entry.get("mergedText")
                document = documents.get(selection_id.casefold())
                if selection_id in resolved:
                    raise UpgradeContractError("duplicate_selection", f"{selection_id!r} is decided more than once.")
                change_set = None
                if resolution is Resolution.USE_CUSTOM:
                    if document is None:
                        raise UpgradeContractError(
                            "unknown_selection", f"{selection_id!r} is not a conflict in this preview."
                        )
                    try:
                        change_set = build_custom_change_set(
                            document, merged_text, self._converters_or_unavailable()
                        )
                    except UpgradeContractError as exc:
                        raise UpgradeError(
                            exc.code,
                            f"{document['displayName']}: {exc}",
                            details={"selectionId": document["selectionId"]},
                        ) from exc
                elif merged_text is not None:
                    raise UpgradeContractError(
                        "invalid_decision", "Only a custom resolution can carry merged text."
                    )
                resolved[selection_id] = Decision(resolution, change_set)
                if document is not None:
                    expected_items[document["selectionId"]] = self._expected(document, resolution, change_set)
            body = build_apply_body(preview, resolved)
        except UpgradeContractError as exc:
            raise UpgradeError(exc.code, str(exc)) from exc

        conflicts = []
        for item in preview.conflict_items:
            document = documents.get(item.selection_id.casefold()) or {}
            decision = next(
                value for key, value in resolved.items() if key.casefold() == item.selection_id.casefold()
            )
            conflicts.append(
                {
                    "selectionId": item.selection_id,
                    "displayName": document.get("displayName") or item.display_name or item.schema_name,
                    "kind": document.get("kind"),
                    "resolution": decision.resolution.value,
                    "templateDeleted": bool(document.get("templateDeleted")),
                }
            )
        summary = {
            "target": _target_summary(session["target"]),
            "currentVersion": preview.template_current_version,
            "targetVersion": preview.template_target_version,
            "currentRevision": preview.current_version,
            "targetRevision": preview.target_version,
            "cleanItems": [item.as_dict() for item in preview.clean_items],
            "conflicts": conflicts,
            "actionRequired": [item.as_dict() for item in preview.action_items],
        }
        expected = {
            "previousVersion": preview.current_version,
            "targetVersion": preview.target_version,
            "templateTargetVersion": preview.template_target_version,
            "items": expected_items,
        }
        try:
            review = self.store.create_review(
                session_id=session_id,
                target=session["target"],
                body=body,
                expected=expected,
                summary=summary,
            )
        except UpgradeStateError as exc:
            raise UpgradeError(exc.code, str(exc)) from exc
        return {**review, "summary": summary, "confirmationRequired": True}

    @staticmethod
    def _expected(document: dict[str, Any], resolution: Resolution, change_set: dict[str, Any] | None) -> dict[str, Any]:
        kind = document["kind"]
        family, name = row_key(document)
        value: str | None = None
        if kind in CHECKED_KINDS:
            if resolution is Resolution.KEEP_MAKER:
                value = fingerprint(kind, document.get("_live"))
            elif resolution is Resolution.TAKE_TEMPLATE:
                template = document.get("_template")
                value = "absent" if document.get("templateDeleted") else (
                    fingerprint(kind, template) if template is not None else None
                )
            else:
                value = fingerprint(kind, custom_content(change_set)[1])
        return {"kind": kind, "family": family, "name": name, "resolution": resolution.value, "fingerprint": value}

    @_maker_errors
    def apply(self, review_id: str, *, confirmed: bool) -> dict[str, Any]:
        """Submit one reviewed upgrade, then read back the result. Never retries."""
        if confirmed is not True:
            raise UpgradeError(
                "confirmation_required",
                "Applying the upgrade needs your explicit confirmation.",
            )
        try:
            review = self.store.consume_review(review_id)
        except UpgradeStateError as exc:
            raise UpgradeError(exc.code, str(exc)) from exc
        client, target, _components = self._connect()
        if not _target_matches(review["target"], target):
            raise UpgradeError(
                "target_changed",
                "The selected agent changed after this review. Start a new upgrade review.",
            )
        self._require_clean_workspace()
        expected = review["expected"]
        try:
            attempt = self.store.begin_attempt(
                target,
                {
                    "sessionId": review["sessionId"],
                    "binding": review["binding"],
                    "previousVersion": expected["previousVersion"],
                    "targetVersion": expected["targetVersion"],
                    "templateTargetVersion": expected["templateTargetVersion"],
                    "expected": expected["items"],
                    "summary": review["summary"],
                },
            )
        except UpgradeStateError as exc:
            pending = self.store.pending_attempt(target) if exc.code == "attempt_pending" else None
            raise UpgradeError(
                exc.code, str(exc), details={"attempt": _public_attempt(pending)} if pending else None
            ) from exc

        outcome = self.api.apply_once(client, target["agent"]["id"], review["body"])
        if outcome.status in ("rejected", "not_sent"):
            self.store.clear_attempt(target, attempt["attemptId"])
            if outcome.http_status == 409:
                self._discard(review["sessionId"])
            if outcome.status == "not_sent":
                raise UpgradeError(
                    "not_sent",
                    "The upgrade request couldn't reach the service, so nothing was applied. "
                    "Review the upgrade again when the connection is back.",
                    details={"outcome": outcome.as_dict()},
                )
            code, message = _REJECTIONS.get(
                outcome.http_status or 0,
                ("apply_rejected", "The service rejected the upgrade. Nothing was applied."),
            )
            raise UpgradeError(code, message, http_status=outcome.http_status, details={"outcome": outcome.as_dict()})

        result: dict[str, Any] = {"submission": outcome.as_dict()}
        if outcome.body is not None:
            result["appliedVersions"] = outcome.body.get("sourcePackage")
        # The request was sent: from here on, failures must report an unconfirmed result, never an error.
        try:
            self.store.record_outcome(target, attempt["attemptId"], outcome.as_dict())
            readback = self._reconcile(
                client, target, {**attempt, "outcome": outcome.as_dict()}, None, immediate=True
            )
        except (UpgradeError, UpgradeStateError) as exc:
            error = exc.as_dict() if isinstance(exc, UpgradeError) else {"code": exc.code, "message": str(exc)}
            return {
                **result,
                "status": "unconfirmed",
                "message": (
                    "The upgrade was submitted, but its result couldn't be read back. "
                    "Don't apply it again. Check the result later; this agent stays locked until then."
                ),
                "readbackError": error,
            }
        return {**result, **readback}

    @_maker_errors
    def reconcile(self) -> dict[str, Any]:
        """Read back the agent after an unconfirmed attempt and settle the marker when possible."""
        client, target, components = self._connect()
        attempt = self.store.pending_attempt(target)
        if attempt is None:
            return {"status": "nothing_pending", "message": "There's no unconfirmed upgrade for this agent."}
        return self._reconcile(client, target, attempt, components)

    def _reconcile(
        self,
        client: Any,
        target: dict[str, Any],
        attempt: dict[str, Any],
        components: dict[str, Any] | None,
        *,
        immediate: bool = False,
    ) -> dict[str, Any]:
        _raw, preview = self._preview(client, target)
        if components is None:
            try:
                components = client.fetch_components(target["agent"]["id"])
            except Exception as exc:
                if hasattr(exc, "status_code"):
                    raise _http_error(exc, "readback") from exc
                raise UpgradeError(
                    "readback_failed", f"The agent couldn't be read back: {exc}", retryable=True
                ) from exc
        current = preview.current_version
        submitted = (attempt.get("outcome") or {}).get("status")
        if current is not None and current == attempt.get("targetVersion"):
            status = "applied"
            message = "The upgrade was applied."
            next_steps = [REFRESH_STEP, DRAFT_STEP] + [
                item.message or f"Finish setting up {item.display_name or item.schema_name}."
                for item in preview.action_items
            ]
        elif (
            current is not None
            and current == attempt.get("previousVersion")
            # A 2xx acknowledgement contradicts an unchanged revision, and right after an
            # uncertain submission the write may still be in progress; leave both locked.
            and submitted != "acknowledged"
            and not (immediate and submitted == "uncertain")
        ):
            status = "not_applied"
            message = (
                "The agent's template version didn't change, so the upgrade wasn't recorded. "
                "Check the agent in Copilot Studio, then start a new upgrade review if you still want it."
            )
            next_steps = []
        else:
            status = "unknown"
            message = (
                "The upgrade result couldn't be determined. Don't apply it again. "
                "Check the agent in Copilot Studio, then dismiss this attempt."
            )
            next_steps = []

        rows = live_rows(components or {})
        checks = []
        for selection_id, item in (attempt.get("expected") or {}).items():
            expected_value = item.get("fingerprint")
            if expected_value is None:
                result = "not_checked"
            else:
                actual = fingerprint(item["kind"], rows.get((item["family"], item["name"])))
                result = "matches" if actual == expected_value else "differs"
            checks.append({"selectionId": selection_id, "resolution": item.get("resolution"), "check": result})

        if status in ("applied", "not_applied"):
            self.store.clear_attempt(target, attempt["attemptId"])
        if status == "applied":
            self._discard(attempt.get("sessionId"))
        return {
            "status": status,
            "message": message,
            "currentRevision": current,
            "previousRevision": attempt.get("previousVersion"),
            "targetRevision": attempt.get("targetVersion"),
            "itemChecks": checks,
            "itemChecksNote": (
                "Item checks compare content and are advisory; the service may normalize content it saves."
            ),
            "nextSteps": next_steps,
            "attemptSettled": status != "unknown",
        }

    @_maker_errors
    def dismiss_attempt(self, *, confirmed: bool) -> dict[str, Any]:
        """Clear an unsettled attempt after the maker checked the agent themselves."""
        _client, target, _components = self._connect()
        attempt = self.store.pending_attempt(target)
        if attempt is None:
            return {"status": "nothing_pending", "message": "There's no unconfirmed upgrade for this agent."}
        if confirmed is not True:
            raise UpgradeError(
                "confirmation_required",
                "Dismissing the unconfirmed upgrade needs your explicit confirmation.",
                details={"attempt": _public_attempt(attempt)},
            )
        self.store.clear_attempt(target, attempt["attemptId"])
        return {"status": "dismissed", "message": "The unconfirmed upgrade was dismissed. You can start a new review."}

    def _discard(self, session_id: Any) -> None:
        if isinstance(session_id, str):
            try:
                self.store.discard_session(session_id)
            except UpgradeStateError:
                pass
