import { ERROR_MESSAGES } from "./constants";
import { ComponentType, isSupportedComponentType, type Item } from "./types";

export function plainInstructions(entry: Item): boolean {
  return entry.kind === ComponentType.AgentInstructions && typeof entry.makerContent === "string" &&
    typeof entry.templateContent === "string";
}

export function projectDocument(document: Item): Pick<Item, "maker" | "template" | "language" | "reasonMessage"> {
  const plain = plainInstructions(document);
  const maker = plain ? document.makerContent : document.maker;
  const template = plain ? document.templateContent : document.template;
  if (!document.comparable || !isSupportedComponentType(document.kind) ||
      typeof maker !== "string" || (!document.templateDeleted && typeof template !== "string")) {
    return { maker: null, template: null, language: null, reasonMessage: document.reasonMessage || ERROR_MESSAGES.content_not_shown };
  }
  return { maker, template: typeof template === "string" ? template : null,
    language: plain ? "markdown" : document.language, reasonMessage: null };
}

export function canMerge(entry: Item): entry is Item & { maker: string; template: string } {
  return entry.mergeable === true && entry.comparable === true && !entry.templateDeleted &&
    isSupportedComponentType(entry.kind) && typeof entry.maker === "string" && typeof entry.template === "string" &&
    entry.makerContent != null && entry.templateContent != null;
}

export function mergeSources(entry: Item) {
  if (!canMerge(entry)) throw new Error(ERROR_MESSAGES.merge_unsupported);
  return { maker: entry.maker, template: entry.template, language: entry.language };
}
