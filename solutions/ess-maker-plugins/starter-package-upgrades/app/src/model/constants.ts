import { EXTERNAL_ACTION_CODES, NEW_REVIEW_CODES } from "./codes";
import type { UpgradeError } from "./types";

export const ERROR_MESSAGES = {
  merge_invalid: "The merged version isn't valid. Fix the content before using it.",
  merge_unsupported: "Custom merging isn't available for this item. Keep your version or use the template.",
  merge_pending: "The server is still checking this version. Select Use merged version again to get the result.",
  suggestion_unreadable: "GitHub Copilot's suggestion couldn't be shown in the merge editor. Merge this item yourself.",
  suggestion_pending: "GitHub Copilot is still drafting this suggestion. Select Suggest with GitHub Copilot again in a minute to get it.",
  generic: "Something went wrong. Close this dialog and check the agent before continuing.",
  apply_invalid: "The update request or a selected component isn't valid. Contact the package owner before trying this update again.",
  sign_in_required: "Your sign-in wasn't accepted. Ask Copilot to reconnect your account before reviewing the update again.",
  permission_denied: "You don't have the access needed to update this agent. Ask your tenant administrator for environment and editor access.",
  agent_unavailable: "The agent, starter package, or selected version couldn't be found. Check that the agent and package are still available.",
  upgrade_unavailable: "Starter package updates aren't enabled for this agent. Ask your administrator to check feature availability.",
  plan_conflict: "The update plan has unresolved conflicts or component information that couldn't be verified. Start a new review and check each choice. If this continues, contact the package owner.",
  stale_preview: "The agent changed after this preview was loaded. Load the latest preview and review the changes again before updating.",
  package_limit_exceeded: "This update exceeds a package or transaction limit. Contact the package owner to reduce the update. Retrying the same package won't help.",
  server_failure: "The service couldn't process the package or encountered an unexpected error. Contact the package owner if this continues.",
  tool_error: "The upgrade tool reported an error.",
  unexpected_result: "The upgrade tool returned a result this view can't read.",
  invalid_preview: "The upgrade preview had an unexpected shape.",
  no_response: "The host didn't return a result.",
  unexpected_pending: "The host returned an unexpected pending response for the upgrade.",
  unconfirmed: "The update may or may not have been applied because its result didn't come back. Don't apply it again. Check the result first.",
  host_unavailable: "The view couldn't connect to the host.",
  host_actions_unavailable: "This host can show the review but can't run its actions. Ask Copilot in the chat to continue the update instead.",
  cancelled: "Opening the update review was cancelled.",
  comparison_unavailable: "This item can't be shown side by side. You can still keep your version or use the template version.",
  comparison_failed: "The comparison couldn't be loaded. You can still keep your version or use the template version.",
  content_not_shown: "This item's content couldn't be shown as text. You can still keep your version or use the template version.",
  host_elements_missing: "The review app is missing its host elements.",
  store_unavailable: "Review store is unavailable.",
  pending: "An earlier upgrade for this agent was sent, but its result wasn't confirmed. Check the result before starting a new review.",
  review_expired: "This confirmation expired. Review your choices again to apply.",
  review_again: "Review your choices again to get a fresh confirmation.",
} as const;

export const ERROR_TITLES = {
  merge: "Check your merged version",
  suggestion: "No suggestion from GitHub Copilot",
  suggestionPending: "GitHub Copilot is still drafting",
  open: "Update couldn't be loaded",
  apply: "Update couldn't be completed",
  review: "These choices couldn't be checked",
  action: "That didn't work",
  comparison: "Side-by-side view not available",
  expired: "This confirmation expired",
  unconfirmed: "Upgrade result not confirmed",
  pending: "An earlier upgrade isn't confirmed",
} as const;

export const API_ERROR_CODES = {
  400: "apply_invalid",
  401: "sign_in_required",
  403: "permission_denied",
  404: "agent_unavailable",
  405: "upgrade_unavailable",
  409: "plan_conflict",
  412: "stale_preview",
  413: "package_limit_exceeded",
  500: "server_failure",
} as const satisfies Record<number, keyof typeof ERROR_MESSAGES>;

type ApiCode = typeof API_ERROR_CODES[keyof typeof API_ERROR_CODES];

function apiCode(error: UpgradeError): ApiCode | undefined {
  if (error.httpStatus !== undefined && Object.hasOwn(API_ERROR_CODES, error.httpStatus)) {
    return API_ERROR_CODES[error.httpStatus as keyof typeof API_ERROR_CODES];
  }
  return Object.values(API_ERROR_CODES).find(code => code === error.code);
}

export function errorMessage(error: UpgradeError): string {
  const code = apiCode(error);
  return code ? ERROR_MESSAGES[code] : error.message || ERROR_MESSAGES.generic;
}

export function errorRecovery(error: UpgradeError, context: string | null): "close" | "refresh" | "review" {
  const code = apiCode(error);
  if (code === "stale_preview" || code === "plan_conflict") return "refresh";
  if (code || EXTERNAL_ACTION_CODES.has(error.code)) return "close";
  if (NEW_REVIEW_CODES.has(error.code)) return "refresh";
  if (context === "apply") return "review";
  return error.retryable || (context === "open" && !error.httpStatus) ? "refresh" : "close";
}
