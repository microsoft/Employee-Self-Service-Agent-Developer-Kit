# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Compatibility import path; the standalone plugin owns the upgrade implementation."""

from pathlib import Path

_plugin_package = (
    Path(__file__).resolve().parents[3] / "ess-maker-plugins" / "starter-package-upgrades"
    / "server" / "starter_package_upgrades"
)
__path__.insert(0, str(_plugin_package))
