# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""What this release offers makers.

Applying from the plugin stays off until the apply request has been verified end to
end. Makers can still preview, compare and choose; nothing changes their agent. Every
maker surface reads this one flag: the MCP tools, remote mode, the CLI and the review app.
"""

from __future__ import annotations

APPLY_AVAILABLE = False

APPLY_UNAVAILABLE_MESSAGE = (
    "Updating the agent from this plugin isn't available yet. Your choices aren't saved, "
    "and nothing in your agent has changed."
)
