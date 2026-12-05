# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Starter package upgrade CLI: the non-UI path for reviewing and applying upgrades.

Usage (run from the kit root):

    python scripts/starter_package_upgrades/cli.py open
    python scripts/starter_package_upgrades/cli.py show --session-id ID
    python scripts/starter_package_upgrades/cli.py review --session-id ID --decisions decisions.json
    python scripts/starter_package_upgrades/cli.py apply --review-id ID --yes
    python scripts/starter_package_upgrades/cli.py reconcile
    python scripts/starter_package_upgrades/cli.py dismiss --yes

open writes each conflict's maker, template and editable merged text under
.local/starter-package-upgrades/<sessionId>/. The decisions file is a JSON list:

    [{"selectionId": "...", "resolution": "KeepMaker"},
     {"selectionId": "...", "resolution": "UseCustom", "mergedFile": "path/to/merged.yaml"}]

Relative mergedFile paths resolve from the kit root. Every command prints one
JSON object to stdout; failures print {"error": {...}} and exit with code 1.

The kit is --kit-root, else the ESS_MAKER_KIT_ROOT environment variable, else
the kit that contains this file, else the current directory. A plugin bundle
ships this CLI outside the kit, so pass --kit-root there.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import re
import sys
from typing import TYPE_CHECKING, Any

_PACKAGE_DIR = Path(__file__).resolve().parent
if sys.path and Path(sys.path[0] or ".").resolve() == _PACKAGE_DIR:
    sys.path.pop(0)
sys.path.insert(0, str(_PACKAGE_DIR.parent))

from starter_package_upgrades import kit  # noqa: E402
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
    containing = _PACKAGE_DIR.parent.parent
    return kit.resolve_kit_root(
        configured if configured is not None else os.environ.get(kit.KIT_ROOT_ENV),
        preferred=containing if kit.is_kit(containing) else None,
        cwd=Path.cwd(),
    )


def open_service(root: Path, account: str | None) -> UpgradeService:
    kit.use_kit_helpers(root)
    kit.check_kit_helpers()
    from starter_package_upgrades.service import UpgradeService

    return UpgradeService(root, account=account)


def run(args: argparse.Namespace) -> dict[str, Any]:
    root = resolve_root(args.kit_root)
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
    parser.add_argument("--kit-root", type=Path, help="The ESS Maker Kit folder (solutions/ess-maker-skills).")
    parser.add_argument("--account", help="Maker account to use when more than one is signed in.")
    sub = parser.add_subparsers(dest="command", required=True)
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
        with contextlib.redirect_stdout(sys.stderr):
            result = run(args)
    except UpgradeError as exc:
        print(json.dumps({"error": exc.as_dict()}, indent=2))
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
