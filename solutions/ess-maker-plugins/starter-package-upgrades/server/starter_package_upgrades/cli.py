# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Starter package upgrade CLI: the non-UI path for reviewing and applying upgrades.

Usage (from any directory, using this plugin's server.py --cli):

    connect
    environments
    select-environment --environment-id ID
    agents
    select-agent --agent-id ID
    open
    review --session-id ID --decisions decisions.json
    apply --review-id ID --yes
    reconcile
    dismiss --yes

Remote mode is started with server.py --serve instead; each app connection
signs in there with its own device code.

open writes each conflict's maker, template and editable merged text under
.local/starter-package-upgrades/<sessionId>/. The decisions file is a JSON list:

    [{"selectionId": "...", "resolution": "KeepMaker"},
     {"selectionId": "...", "resolution": "UseCustom", "mergedFile": "path/to/merged.yaml"}]

Relative mergedFile paths resolve from the private data directory. Every command prints one
JSON object to stdout; failures print {"error": {...}} and exit with code 1.

No workspace or repository is required. Use --data-dir to override the
stable per-user directory (shared by the MCP server and CLI).
"""

from __future__ import annotations

import argparse
import contextlib
import json
from pathlib import Path
import re
import sys
from typing import TYPE_CHECKING, Any

_PACKAGE_DIR = Path(__file__).resolve().parent
if sys.path and Path(sys.path[0] or ".").resolve() == _PACKAGE_DIR:
    sys.path.pop(0)
sys.path.insert(0, str(_PACKAGE_DIR.parent))

from starter_package_upgrades.connection import ConnectionManager  # noqa: E402
from starter_package_upgrades.paths import data_root, using_data_root  # noqa: E402
from starter_package_upgrades.client import AgentBuilderError  # noqa: E402
from requests import RequestException  # noqa: E402
from starter_package_upgrades.errors import UpgradeError  # noqa: E402

if TYPE_CHECKING:
    from starter_package_upgrades.service import UpgradeService

_EXTENSIONS = {"yaml": ".yaml", "markdown": ".md"}


def _safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._") or "item"


def _write_documents(root: Path, view: dict[str, Any]) -> list[dict[str, Any]]:
    folder = root / ".local" / "starter-package-upgrades" / view["sessionId"]
    files = []
    used: set[str] = set()
    for document in view.get("documents", []):
        if not document.get("customAllowed"):
            continue
        stem = _safe_name(f"{document.get('kind')}-{document['schemaName']}")
        while stem.casefold() in used:
            stem += "_"
        used.add(stem.casefold())
        extension = _EXTENSIONS.get(document.get("language"), ".txt")
        folder.mkdir(parents=True, exist_ok=True)
        entry: dict[str, Any] = {"selectionId": document["selectionId"]}
        for role, text in (
            ("maker", document.get("maker")),
            ("template", document.get("template")),
            ("merged", document.get("maker")),
        ):
            if text is None:
                continue
            path = folder / f"{stem}.{role}{extension}"
            path.write_text(text, encoding="utf-8", newline="")
            entry[f"{role}File"] = str(path.relative_to(root))
        files.append(entry)
    return files


def _read_decisions(root: Path, path: Path) -> list[dict[str, Any]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise UpgradeError("invalid_decision", f"The decisions file couldn't be read: {exc}") from exc
    if not isinstance(raw, list):
        raise UpgradeError("invalid_decision", "The decisions file must contain a JSON list.")
    decisions = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise UpgradeError("invalid_decision", "Each decision must be a JSON object.")
        decision = {key: value for key, value in entry.items() if key != "mergedFile"}
        merged_file = entry.get("mergedFile")
        if merged_file is not None:
            if "mergedText" in entry or not isinstance(merged_file, str):
                raise UpgradeError("invalid_decision", "Use either mergedFile or mergedText, not both.")
            merged_path = Path(merged_file)
            if not merged_path.is_absolute():
                merged_path = root / merged_path
            try:
                decision["mergedText"] = merged_path.read_text(encoding="utf-8")
            except OSError as exc:
                raise UpgradeError("invalid_decision", f"{merged_file} couldn't be read.") from exc
        decisions.append(decision)
    return decisions


def resolve_root(configured: Path | None) -> Path:
    return data_root(configured)


def open_service(root: Path, account: str | None) -> UpgradeService:
    from starter_package_upgrades.service import UpgradeService

    return UpgradeService(root, account=account)


def run(args: argparse.Namespace) -> dict[str, Any]:
    root = resolve_root(args.data_dir)
    connection = ConnectionManager(root)
    if args.command == "connection":
        return connection.status()
    if args.command == "connect":
        return connection.sign_in(ring=args.ring, tenant_id=args.tenant_id, account=args.account,
                                  switch_account=args.switch_account,
                                  flow="device-code" if args.device_code else "browser")
    if args.command == "environments":
        return connection.list_environments()
    if args.command == "select-environment":
        return connection.select_environment(args.environment_id)
    if args.command == "agents":
        return connection.list_agents()
    if args.command == "select-agent":
        return connection.select_agent(args.agent_id)
    if args.command == "prepare-merge":
        from starter_package_upgrades.object_model_packages import prepare_merge_tools
        return prepare_merge_tools()
    service = open_service(root, args.account)
    if args.command == "open":
        view = service.open()
        view["files"] = _write_documents(root, view)
        return view
    if args.command == "show":
        return service.get_session(args.session_id)
    if args.command == "review":
        return service.review(args.session_id, _read_decisions(root, args.decisions))
    if args.command == "apply":
        return service.apply(args.review_id, confirmed=args.yes)
    if args.command == "reconcile":
        return service.reconcile()
    if args.command == "dismiss":
        return service.dismiss_attempt(confirmed=args.yes)
    raise AssertionError(args.command)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="starter-package-upgrades", description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, help="Private state directory, outside the plugin installation.")
    parser.add_argument("--account", help="Maker account to use when more than one is signed in.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("connection", help="Show the current connection without sign-in or remote requests.")
    connect = sub.add_parser("connect", help="Sign in using the Microsoft browser flow.")
    connect.add_argument("--ring", choices=("prod", "preprod", "test"), default="prod")
    connect.add_argument("--tenant-id")
    connect.add_argument("--switch-account", action="store_true")
    connect.add_argument("--device-code", action="store_true",
                         help="Sign in with a code on another device, for terminals without a browser.")
    sub.add_parser("environments", help="List environments; nothing is automatically selected.")
    environment = sub.add_parser("select-environment", help="Select the user's chosen environment.")
    environment.add_argument("--environment-id", required=True)
    sub.add_parser("agents", help="List agents and their upgrade eligibility.")
    agent = sub.add_parser("select-agent", help="Select the user's chosen Dev agent.")
    agent.add_argument("--agent-id", required=True)
    sub.add_parser("prepare-merge", help="Restore the locked YAML conversion dependencies; needs the .NET 10 SDK.")
    sub.add_parser("open", help="Read the upgrade preview and write conflict files. Never changes the agent.")
    show = sub.add_parser("show", help="Show an open upgrade review.")
    show.add_argument("--session-id", required=True)
    review = sub.add_parser("review", help="Validate decisions and stage a single-use apply confirmation.")
    review.add_argument("--session-id", required=True)
    review.add_argument("--decisions", type=Path, required=True)
    apply = sub.add_parser("apply", help="Apply a reviewed upgrade once, then read back the result.")
    apply.add_argument("--review-id", required=True)
    apply.add_argument("--yes", action="store_true", help="Confirm the reviewed upgrade.")
    sub.add_parser("reconcile", help="Read back the result of an unconfirmed upgrade.")
    dismiss = sub.add_parser("dismiss", help="Dismiss an unconfirmed upgrade after checking the agent.")
    dismiss.add_argument("--yes", action="store_true", help="Confirm the dismissal.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        # Sign-in may print prompts; keep stdout for the JSON result only.
        with contextlib.redirect_stdout(sys.stderr), using_data_root(resolve_root(args.data_dir)):
            result = run(args)
    except UpgradeError as exc:
        print(json.dumps({"error": exc.as_dict()}, indent=2))
        return 1
    except (AgentBuilderError, RequestException) as exc:
        from starter_package_upgrades.service import _http_error
        error = _http_error(exc, "connection")
        print(json.dumps({"error": error.as_dict()}, indent=2))
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
