# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""What's specific to serving from a GitHub Codespace: port commands and fixes."""

from __future__ import annotations

from typing import Mapping


def in_codespace(env: Mapping[str, str]) -> bool:
    return env.get("CODESPACES", "").strip().casefold() == "true" and bool(env.get("CODESPACE_NAME", "").strip())


def visibility_command(port: int) -> str:
    return f"gh codespace ports visibility {port}:public -c $CODESPACE_NAME"


def forward_command(port: int, codespace_name: str | None) -> str:
    """Run on the maker's own computer, where $CODESPACE_NAME isn't set, so the name is spelled out."""
    return f"gh codespace ports forward {port}:{port} -c {codespace_name or '<codespace-name>'}"


def hints(port: int) -> dict[str, str]:
    """What to do when the startup self-check fails in a codespace."""
    return {
        "unreachable": f"Check that port {port} is listed in the Codespaces Ports panel.",
        "private": (
            f"Port {port} is private. Make it public: {visibility_command(port)} "
            "(or Ports panel > Port Visibility > Public)."
        ),
        "blocked": "Your organization may not allow public Codespaces ports; ask your GitHub administrator.",
    }
