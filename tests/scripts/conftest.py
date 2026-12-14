# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Import the standalone upgrade plugin's package from its own folder.

Only the ``starter_package_upgrades`` package is registered, by explicit path,
so these tests never depend on the Maker Kit and the plugin's flat
``server.py`` never shadows the kit's MCP servers.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

_PACKAGE = (
    Path(__file__).resolve().parents[2] / "solutions" / "ess-maker-plugins"
    / "starter-package-upgrades" / "server" / "starter_package_upgrades"
)

if "starter_package_upgrades" not in sys.modules:
    _spec = importlib.util.spec_from_file_location(
        "starter_package_upgrades",
        _PACKAGE / "__init__.py",
        submodule_search_locations=[str(_PACKAGE)],
    )
    if _spec is None or _spec.loader is None:
        raise ImportError(f"cannot load {_PACKAGE}")
    _module = importlib.util.module_from_spec(_spec)
    sys.modules[_spec.name] = _module
    _spec.loader.exec_module(_module)
