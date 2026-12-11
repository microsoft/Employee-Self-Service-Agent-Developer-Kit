# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""The maker-facing error every starter package upgrade adapter reports."""

from __future__ import annotations

from typing import Any


# A response from the upgrade endpoint with one of these statuses rejects the
# request. A transport failure or HTTP 500 does not prove a write was rejected.
UPGRADE_REJECTIONS = {
    400: ("apply_invalid", "The request payload, selection mode, or component reference is invalid. "
          "Start a new review and check the components and choices."),
    401: ("permission_denied", "Your sign-in wasn't accepted. Sign in again with connect_upgrade_account."),
    403: ("permission_denied", "You need access to the environment and permission to edit this agent. "
          "Ask your tenant administrator for access, or ask a maker who has editor access to run the upgrade."),
    404: ("agent_unavailable", "The agent, starter package, or selected package revision couldn't be found. "
          "Check the selected agent and confirm the package is still available before starting a new review."),
    405: ("upgrade_unavailable", "Starter package upgrades are disabled. "
          "Contact your administrator to check feature availability."),
    409: ("plan_conflict", "The recomputed upgrade plan has unresolved conflicts or the service couldn't "
          "verify where a component came from. Start a new review and check the affected components. "
          "If the conflict persists, contact the package owner."),
    412: ("stale_preview", "The agent changed since the preview. Load the latest preview and review "
          "all components again before confirming."),
    413: ("package_limit_exceeded", "This upgrade exceeds the package size or atomic transaction limit. "
          "Contact the package owner to reduce the update; retrying the same package won't help."),
}

SERVER_FAILURE = "The service encountered malformed package content or an unexpected server error."


class UpgradeError(Exception):
    """A maker-facing failure with a stable code."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        http_status: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.http_status = http_status
        self.details = details or {}

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"code": self.code, "message": self.message, "retryable": self.retryable}
        if self.http_status is not None:
            result["httpStatus"] = self.http_status
        if self.details:
            result["details"] = self.details
        return result
