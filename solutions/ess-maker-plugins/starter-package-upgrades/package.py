# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Packaging rules for this plugin, read by ../build.py.

Run ``python ../build.py`` to build every ESS maker plugin; running this file does the same.
"""

from __future__ import annotations

from pathlib import Path
import runpy

REQUIRED = (
    "server/server.py",
    "server/ui/merge-review.html",
    "server/object-model/packages.lock.json",
    "skills/connect/SKILL.md",
    "skills/starter-package-upgrades/SKILL.md",
)

# The Microsoft 365 Copilot Cowork package (build.py --cowork-url): the maker's own serve-mode server, no auth.
COWORK = {
    "shortName": "ESS Starter Package Upgrades",
    "fullName": "ESS Starter Package Upgrades",
    "shortDescription": "Review and apply starter package upgrades to an ESS agent.",
    "fullDescription": (
        "Sign in, choose a Copilot Studio environment and Dev agent, then review clean changes and conflicts "
        "before applying a starter package upgrade to the agent's draft. Connects to the upgrade server you run "
        "in your own GitHub Codespace; each connection signs in to Microsoft with its own device code."
    ),
    "accentColor": "#0F6CBD",
    "privacyUrl": "https://go.microsoft.com/fwlink/?LinkId=521839",
    "termsOfUseUrl": "https://github.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/blob/main/LICENSE",
    "connector": {
        "id": "ess-starter-package-upgrades",
        "displayName": "ESS starter package upgrades (your Codespace)",
        "description": (
            "Starter package upgrade tools served from the maker's own GitHub Codespace. The server has no sign-in "
            "of its own; each connection signs in to Microsoft with a device code."
        ),
    },
}


def check(root: Path) -> None:
    html = (root / "server" / "ui" / "merge-review.html").read_text(encoding="utf-8")
    if "source-sha256:" not in html:
        raise ValueError("Build the review app (npm run build in app/) before packaging.")


if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).resolve().parents[1] / "build.py"), run_name="__main__")