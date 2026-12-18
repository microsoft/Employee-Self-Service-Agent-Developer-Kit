import { ERROR_MESSAGES } from "./constants";

export const TOOLS = {
  open: "open_starter_package_upgrade",
  review: "review_starter_package_upgrade",
  apply: "apply_starter_package_upgrade",
  check: "check_starter_package_upgrade",
  dismiss: "dismiss_starter_package_upgrade",
  suggest: "suggest_starter_package_merge",
  parse: "parse_starter_package_merge",
} as const;

type ToolError = Record<string, unknown> & { code: string };
type ParsedResult =
  | { ok: true; data: Record<string, unknown> }
  | { ok: false; error: ToolError; lost?: boolean };

type ToolClient = {
  callServerTool(
    params: { name: string; arguments: Record<string, unknown> },
    options: { timeout: number },
  ): Promise<unknown>;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export function parseResult(result: unknown): ParsedResult {
  const response = isRecord(result) ? result : {};
  const structured = response.structuredContent;
  if (response.isError) {
    const error = isRecord(structured) ? structured.error : undefined;
    if (isRecord(error) && typeof error.code === "string") {
      return { ok: false, error: { ...error, code: error.code } };
    }
    const text = Array.isArray(response.content)
      ? response.content
          .filter(isRecord)
          .filter(part => part.type === "text" && typeof part.text === "string")
          .map(part => part.text)
          .join("\n")
      : "";
    return { ok: false, error: { code: "tool_error", message: text || ERROR_MESSAGES.tool_error } };
  }
  if (isRecord(structured)) return { ok: true, data: structured };
  return {
    ok: false,
    error: { code: "unexpected_result", message: ERROR_MESSAGES.unexpected_result },
  };
}

export async function callTool(
  app: ToolClient,
  name: string,
  args: Record<string, unknown>,
  timeout: number,
  shouldPoll: () => boolean = () => true,
): Promise<ParsedResult> {
  const deadline = Date.now() + timeout;
  for (;;) {
    let parsed: ParsedResult;
    try {
      parsed = parseResult(await app.callServerTool({ name, arguments: args }, { timeout }));
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      return {
        ok: false,
        lost: true,
        error: { code: "no_response", message: `${ERROR_MESSAGES.no_response} ${message}` },
      };
    }
    if (!parsed.ok || parsed.data.status !== "still_working") return parsed;
    if (name === TOOLS.apply) {
      return {
        ok: false,
        lost: true,
        error: {
          code: "no_response",
          message: ERROR_MESSAGES.unexpected_pending,
        },
      };
    }
    const wait = Number(parsed.data.retryAfterSeconds);
    const delay = (Number.isFinite(wait) ? wait : 5) * 1000;
    if (Date.now() + delay >= deadline || !shouldPoll()) return parsed;
    await new Promise(resolve => window.setTimeout(resolve, delay));
    if (Date.now() >= deadline || !shouldPoll()) return parsed;
  }
}
