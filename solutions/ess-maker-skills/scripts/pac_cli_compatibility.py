# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Shared, read-only PAC capability probes for installation and Workday Connect."""

from __future__ import annotations

from pathlib import Path
import subprocess


PAC_AUTH_COMMANDS = (
    (("auth", "create"), ("--cloud", "--environment", "--deviceCode")),
    (("auth", "select"), ("--index",)),
    (("auth", "list"), ()),
)
PAC_INSTALL_COMMANDS = (
    (("application", "install"), ("--environment", "--application-name")),
    *PAC_AUTH_COMMANDS,
)
PAC_DISCOVERY_COMMANDS = (
    (("connectivity", "list-connections"), ("--environment", "--json")),
    *PAC_AUTH_COMMANDS,
)


class PacCapabilityError(RuntimeError):
    """A selected PAC executable cannot provide one required command."""

    def __init__(self, message, command, flags):
        super().__init__(message)
        self.command = command
        self.flags = flags


def probe_pac_commands(
    pac: Path, commands, *, cwd: Path, runner=None,
) -> None:
    """Check help only; never sign in, select profiles, or install packages."""
    runner = runner or subprocess.run
    for command, flags in commands:
        try:
            completed = runner(
                [str(pac), *command, "help"],
                cwd=cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PacCapabilityError(
                f"Could not complete the local compatibility check ({type(exc).__name__}).",
                command, flags,
            ) from exc
        if completed.returncode != 0:
            raise PacCapabilityError(
                (completed.stderr or completed.stdout or "The local check failed.")[:2000],
                command, flags,
            )
        if any(flag not in (completed.stdout or "") for flag in flags):
            raise PacCapabilityError(
                f"PAC does not advertise required options for {' '.join(command)}.",
                command, flags,
            )
