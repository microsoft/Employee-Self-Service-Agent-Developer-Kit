export const NEW_REVIEW_CODES = new Set([
  "stale_preview", "plan_conflict", "target_changed", "session_unavailable", "apply_invalid",
]);

export const EXTERNAL_ACTION_CODES = new Set([
  "agent_unavailable", "permission_denied", "upgrade_unavailable", "package_limit_exceeded",
]);

export const NOT_APPLIED_CODES = new Set([
  ...NEW_REVIEW_CODES, ...EXTERNAL_ACTION_CODES, "confirmation_required", "review_unavailable",
  "review_invalid", "review_expired", "storage_unavailable", "local_changes",
  "workspace_unavailable", "workspace_baseline_missing", "workspace_required", "attempt_pending",
  "not_sent", "apply_rejected", "connection_failed", "setup_required",
]);

export const IN_FLIGHT_STATUSES = new Set(["apply_pending", "apply_in_progress"]);
export const UNCERTAIN_STATUSES = new Set(["unknown", "unconfirmed", "lost", ...IN_FLIGHT_STATUSES]);
