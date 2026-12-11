// Shows each conflict's JSON as read-only text for the side-by-side comparison. Topics, connection
// references and environment variables appear as YAML, the way Copilot Studio's code view shows a
// topic. Instructions appear as their text, with expressions in braces. Nothing here turns text back
// into JSON: the maker keeps their version or takes the template, and the service sends those choices.
import { stringify } from "yaml";

const TO_TEXT = { lineWidth: 0, minContentWidth: 0, blockQuote: "literal", aliasDuplicateObjects: false };

export const NOT_SHOWN =
  "This item's content couldn't be shown as text. You can still keep your version or use the template version.";

function isMapping(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function hasKey(value, key) {
  if (Array.isArray(value)) return value.some((child) => hasKey(child, key));
  if (!isMapping(value)) return false;
  return Object.hasOwn(value, key) || Object.values(value).some((child) => hasKey(child, key));
}

function define(target, key, value) {
  Object.defineProperty(target, key, { value, enumerable: true, writable: true, configurable: true });
}

// Copilot Studio writes the object model's "$kind" as "kind", first in each mapping.
function kindFirst(value) {
  if (Array.isArray(value)) return value.map(kindFirst);
  if (!isMapping(value)) return value;
  const renamed = {};
  if (Object.hasOwn(value, "$kind")) define(renamed, "kind", kindFirst(value.$kind));
  for (const [key, child] of Object.entries(value)) {
    if (key !== "$kind") define(renamed, key, kindFirst(child));
  }
  return renamed;
}

function expressionText(segment) {
  const expression = segment?.expression;
  const text = expression?.variableReference ?? expression?.expressionText;
  if (typeof text !== "string") throw new TypeError("This expression can't be shown as text.");
  return `{${text}}`;
}

function instructionsText(line) {
  if (typeof line === "string") return line;
  if (!isMapping(line) || line.$kind !== "TemplateLine" || !Array.isArray(line.segments)) {
    throw new TypeError("These instructions can't be shown as text.");
  }
  return line.segments.map((segment) => {
    if (segment?.$kind === "TextSegment" && typeof segment.value === "string") return segment.value;
    if (segment?.$kind === "ExpressionSegment") return expressionText(segment);
    throw new TypeError("These instructions can't be shown as text.");
  }).join("");
}

function viewFor(document) {
  if (document.kind === "topic") {
    // A topic that already uses a "kind" key keeps "$kind", so two different keys never look alike.
    const rename = !hasKey(document.makerContent, "kind") && !hasKey(document.templateContent, "kind");
    return { language: "yaml", toText: (value) => stringify(rename ? kindFirst(value) : value, TO_TEXT) };
  }
  if (document.kind === "instructions") return { language: "markdown", toText: instructionsText };
  if (document.kind === "connectionReference" || document.kind === "environmentVariable") {
    return { language: "yaml", toText: (value) => stringify(value, TO_TEXT) };
  }
  return null;
}

/** Read-only text for both sides of one conflict, or the reason there is none. */
export function projectDocument(document) {
  const none = (reasonMessage) => ({ maker: null, template: null, language: null, reasonMessage });
  if (!document?.comparable || document.makerContent == null) return none(document?.reasonMessage || NOT_SHOWN);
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
