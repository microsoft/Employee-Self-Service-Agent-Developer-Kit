import { parseDocument, stringify } from "yaml";
import { ERROR_MESSAGES } from "./constants";
import { ComponentType, isSupportedComponentType, type Item } from "./types";

const TO_TEXT = { lineWidth: 0, minContentWidth: 0, blockQuote: "literal", aliasDuplicateObjects: false } as const;
export const NOT_SHOWN = ERROR_MESSAGES.content_not_shown;

export function canMerge(entry: Item): boolean {
  return entry.mergeable === true && entry.comparable === true && !entry.templateDeleted &&
    isSupportedComponentType(entry.kind) && entry.makerContent != null && entry.templateContent != null;
}

export function mergeSources(entry: Item): { maker: string; template: string; language: string } {
  const plain = typeof entry.makerContent === "string" && typeof entry.templateContent === "string";
  const format = (value: unknown) => plain ? String(value) : stringify(value, TO_TEXT);
  return { maker: format(entry.makerContent), template: format(entry.templateContent), language: plain ? "markdown" : "yaml" };
}

export function mergedText(entry: Item, content: unknown): string {
  return mergeSources(entry).language === "markdown" ? String(content) : stringify(content, TO_TEXT);
}

export function parseMerged(entry: Item, text: string): unknown {
  if (!canMerge(entry)) throw new Error(ERROR_MESSAGES.merge_unsupported);
  if (mergeSources(entry).language === "markdown") return text;
  const document = parseDocument(text, { uniqueKeys: true });
  if (document.errors.length) throw new Error(document.errors[0].message);
  const content: unknown = document.toJS({ maxAliasCount: 0 });
  if (!isMapping(content)) throw new Error(ERROR_MESSAGES.merge_object);
  JSON.stringify(content, (_key, value: unknown) => {
    if (typeof value === "number" && !Number.isFinite(value)) throw new Error(ERROR_MESSAGES.merge_finite);
    return value;
  });
  if (entry.kind === ComponentType.Topic && isMapping(entry.makerContent) && content.$kind !== entry.makerContent.$kind) {
    throw new Error(ERROR_MESSAGES.merge_kind);
  }
  if (entry.kind === ComponentType.ConnectionReference || entry.kind === ComponentType.EnvironmentVariableValue) {
    const original = entry.makerContent;
    if (!isMapping(original)) throw new Error(ERROR_MESSAGES.merge_invalid);
    const editable = entry.kind === ComponentType.ConnectionReference ? ["displayName"] : ["displayName", "defaultValue"];
    if (Object.keys(original).length !== Object.keys(content).length ||
        Object.keys(original).some(key => !Object.hasOwn(content, key) || (!editable.includes(key) && content[key] !== original[key]))) {
      throw new Error(ERROR_MESSAGES.merge_identity);
    }
  }
  return content;
}

function isMapping(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function hasKey(value: unknown, key: string): boolean {
  if (Array.isArray(value)) return value.some(child => hasKey(child, key));
  if (!isMapping(value)) return false;
  return Object.hasOwn(value, key) || Object.values(value).some(child => hasKey(child, key));
}

function define(target: Record<string, unknown>, key: string, value: unknown): void {
  Object.defineProperty(target, key, { value, enumerable: true, writable: true, configurable: true });
}

function kindFirst(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(kindFirst);
  if (!isMapping(value)) return value;
  const renamed: Record<string, unknown> = {};
  if (Object.hasOwn(value, "$kind")) define(renamed, "kind", kindFirst(value.$kind));
  for (const [key, child] of Object.entries(value)) {
    if (key !== "$kind") define(renamed, key, kindFirst(child));
  }
  return renamed;
}

function expressionText(segment: Record<string, unknown>): string {
  const expression = segment.expression;
  const text = isMapping(expression) ? expression.variableReference ?? expression.expressionText : undefined;
  if (typeof text !== "string") throw new TypeError(ERROR_MESSAGES.expression_not_shown);
  return `{${text}}`;
}

function instructionsText(line: unknown): string {
  if (typeof line === "string") return line;
  if (!isMapping(line) || line.$kind !== "TemplateLine" || !Array.isArray(line.segments)) {
    throw new TypeError(ERROR_MESSAGES.instructions_not_shown);
  }
  return line.segments.map((segment: unknown) => {
    if (isMapping(segment) && segment.$kind === "TextSegment" && typeof segment.value === "string") return segment.value;
    if (isMapping(segment) && segment.$kind === "ExpressionSegment") return expressionText(segment);
    throw new TypeError(ERROR_MESSAGES.instructions_not_shown);
  }).join("");
}

function viewFor(document: Item): { language: string; toText: (value: unknown) => string } | null {
  if (document.kind === ComponentType.Topic) {
    const rename = !hasKey(document.makerContent, "kind") && !hasKey(document.templateContent, "kind");
    return { language: "yaml", toText: value => stringify(rename ? kindFirst(value) : value, TO_TEXT) };
  }
  if (document.kind === ComponentType.AgentInstructions) return { language: "markdown", toText: instructionsText };
  if (document.kind === ComponentType.ConnectionReference || document.kind === ComponentType.EnvironmentVariableValue) {
    return { language: "yaml", toText: value => stringify(value, TO_TEXT) };
  }
  return null;
}

export function projectDocument(document: Item): Pick<Item, "maker" | "template" | "language" | "reasonMessage"> {
  const none = (reasonMessage: string) => ({ maker: null, template: null, language: null, reasonMessage });
  if (!document.comparable || document.makerContent == null) return none(document.reasonMessage || NOT_SHOWN);
  const view = viewFor(document);
  if (!view) return none(NOT_SHOWN);
  try {
    return {
      maker: view.toText(document.makerContent),
      template: document.templateContent == null ? null : view.toText(document.templateContent),
      language: view.language,
      reasonMessage: null,
    };
  } catch {
    return none(NOT_SHOWN);
  }
}
