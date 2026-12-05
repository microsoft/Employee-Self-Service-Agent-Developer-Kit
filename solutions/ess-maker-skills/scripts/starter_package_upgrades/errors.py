# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""The maker-facing error every starter package upgrade adapter reports."""

from __future__ import annotations

from typing import Any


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
