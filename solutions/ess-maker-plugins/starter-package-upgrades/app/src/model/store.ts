import type { App } from "@modelcontextprotocol/ext-apps";
import { EXTERNAL_ACTION_CODES, NEW_REVIEW_CODES, NOT_APPLIED_CODES, UNCERTAIN_STATUSES } from "./codes";
import { ERROR_MESSAGES, errorMessage } from "./constants";
import { canMerge, plainInstructions, projectDocument } from "./projection";
import { callTool, parseResult, TOOLS } from "./protocol";
import { ComponentType, isSupportedComponentType } from "./types";
import type { Attempt, Item, Resolution, Review, ReviewState, ReviewView, UpgradeError, UpgradeResult } from "./types";

const LONG_TIMEOUT = 10 * 60 * 1000;
const SHORT_TIMEOUT = 2 * 60 * 1000;
const SUGGEST_TIMEOUT = 3 * 60 * 1000;
const COMPONENT_LABELS: Record<ComponentType, string> = {
  [ComponentType.Topic]: "Topics",
  [ComponentType.AgentInstructions]: "Instructions",
  [ComponentType.AgentCapabilities]: "Agent capabilities",
  [ComponentType.ConnectionReference]: "Connection references",
  [ComponentType.EnvironmentVariableValue]: "Environment variables",
};
const RESET_MERGE = { checkingMerge: false, suggestion: null, suggesting: false, suggestionError: null } as const;

function isView(value: unknown): value is ReviewView {
  if (!value || typeof value !== "object" || !("upgrade" in value) ||
      !("documents" in value) || !("sessionId" in value)) return false;
  const { upgrade, documents, sessionId } = value;
  return typeof sessionId === "string" && Array.isArray(documents) &&
    upgrade !== null && typeof upgrade === "object" && "updateAvailable" in upgrade &&
    typeof upgrade.updateAvailable === "boolean" &&
    (!upgrade.updateAvailable || ("conflicts" in upgrade && Array.isArray(upgrade.conflicts)));
}

export function itemName(item?: Partial<Item>): string {
  return item?.displayName || item?.schemaName || item?.selectionId || "Item";
}

export function componentGroup(item: Item): string {
  const prefix = item.selectionId?.split(":")[0];
  const kind = item.kind && item.kind !== "component" ? item.kind : item.componentKind || prefix;
  if (isSupportedComponentType(kind)) return COMPONENT_LABELS[kind];
  const labels: Record<string, string> = {
    DialogComponent: COMPONENT_LABELS[ComponentType.Topic],
    GptComponent: COMPONENT_LABELS[ComponentType.AgentInstructions],
    agentConfiguration: COMPONENT_LABELS[ComponentType.AgentInstructions],
    connection: COMPONENT_LABELS[ComponentType.ConnectionReference], skill: "Skills", fileAttachment: "Files",
    knowledgeSource: "Knowledge sources",
  };
  return labels[kind] || item.componentKind || item.category || "Components";
}

const AGENT_SETTINGS = new Set([
  COMPONENT_LABELS[ComponentType.AgentInstructions], COMPONENT_LABELS[ComponentType.AgentCapabilities],
]);

/** Instructions and capabilities belong to the agent itself, so they're named for what they are, not for the agent. */
export function isAgentSetting(item: Item): boolean {
  return AGENT_SETTINGS.has(componentGroup(item));
}

export function entryName(item: Item): string {
  return isAgentSetting(item) ? componentGroup(item) : itemName(item);
}

/** The entry a group shows in place of its list: its only entry, when that entry is an agent setting. */
export function soleSetting(entries: Item[], group: string): number | null {
  const indices = entries.flatMap((entry, index) => componentGroup(entry) === group ? [index] : []);
  return indices.length === 1 && isAgentSetting(entries[indices[0]]) ? indices[0] : null;
}

function resultContext(result: UpgradeResult): string {
  const lines = [`Starter package upgrade view: status ${result.status}. ${result.message || ""}`.trim()];
  if (result.status && UNCERTAIN_STATUSES.has(result.status)) {
    lines.push("The outcome isn't confirmed. Don't apply again; check the result or dismiss after the maker verifies.");
  }
  for (const step of result.nextSteps || []) lines.push(`Next step: ${step}`);
  return lines.join("\n");
}

export class ReviewStore {
  private state: ReviewState = {
    screen: "loading", view: null, entries: [], decisions: new Map(), pendingChoices: new Map(),
    mergedContents: new Map(), mergeDraft: null, mergeError: null, ...RESET_MERGE,
    index: 0, group: null, fromSummary: false, collapsed: false, review: null, expiresAt: 0,
    reviewExpired: false, reviewError: null, result: null, attempt: null, error: null,
    errorContext: null, actionError: null, dismissChecked: false, loadHint: false,
    refreshingStale: false, busy: false,
  };
  private listeners = new Set<() => void>();
  private loadHintTimer: number | undefined;
  private suggestionCount = 0;
  private mergeCheck = 0;

  constructor(private readonly app: App, private readonly announce: (message: string) => void) {}

  getSnapshot = (): ReviewState => this.state;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  private update(patch: Partial<ReviewState>): void {
    this.state = { ...this.state, ...patch };
    for (const listener of this.listeners) listener();
  }

  canCallTools(): boolean {
    return Boolean(this.app.getHostCapabilities()?.serverTools);
  }

  say(message: string): void { this.announce(message); }

  private loadedState(view: ReviewView): Partial<ReviewState> {
    const docs = new Map((view.documents || []).map(doc => [String(doc.selectionId).toLowerCase(), doc]));
    const entries = (view.upgrade.conflicts || []).map(item => {
      const doc = docs.get(String(item.selectionId).toLowerCase());
      const fallback: Partial<Item> = {
        kind: "component", language: null, displayName: itemName(item), maker: null, template: null,
        templateDeleted: ["DeletedInPackage", "DeletesNestedContent"].includes(item.conflictType || ""),
        reasonMessage: ERROR_MESSAGES.comparison_unavailable,
      };
      const entry = { ...item, ...(doc ? { ...doc, ...projectDocument(doc) } : fallback) };
      return { ...entry, mergeable: canMerge(entry) };
    });
    return {
      view, entries, group: null, fromSummary: false, decisions: new Map(), pendingChoices: new Map(),
      mergedContents: new Map(), mergeDraft: null, mergeError: null, ...RESET_MERGE,
      index: 0, review: null, reviewError: null, result: null, attempt: null, actionError: null,
      dismissChecked: false,
    };
  }

  handleOpen(result: unknown): void {
    window.clearTimeout(this.loadHintTimer);
    const parsed = parseResult(result);
    if (!parsed.ok) {
      const error = parsed.error as UpgradeError;
      if (error.code === "attempt_pending") {
        this.showPending(error.details?.attempt, error.message);
      } else {
        this.showError(error, "open");
      }
      return;
    }
    if (!isView(parsed.data)) {
      this.showError({ code: "unexpected_result", message: ERROR_MESSAGES.invalid_preview }, "open");
      return;
    }
    this.update({
      ...this.loadedState(parsed.data), loadHint: false,
      screen: !parsed.data.upgrade.updateAvailable ? "empty" : this.state.refreshingStale ? "review" : "available",
    });
  }

  onToolResult(result: unknown): void {
    if (this.state.screen !== "loading") return;
    const parsed = parseResult(result);
    const isError = Boolean(result && typeof result === "object" && "isError" in result && result.isError);
    if (parsed.ok && parsed.data.status === "still_working" && this.canCallTools()) {
      void this.startNewReview();
    } else if (!isError && !parsed.ok && parsed.error.code === "unexpected_result" && this.canCallTools()) {
      void this.startNewReview();
    } else {
      this.handleOpen(result);
    }
  }

  onToolCancelled(reason?: string): void {
    if (this.state.screen !== "loading") return;
    this.showError({ code: "cancelled", message: `${ERROR_MESSAGES.cancelled}${reason ? ` ${reason}` : ""}` }, "open");
  }

  hostUnavailable(message: string): void {
    this.showError({ code: "host_unavailable", message: `${ERROR_MESSAGES.host_unavailable} ${message}` }, null);
  }

  startLoadHint(): void {
    this.loadHintTimer = window.setTimeout(() => {
      if (this.state.screen === "loading") this.update({ loadHint: true });
    }, 90_000);
  }

  dispose(): void {
    window.clearTimeout(this.loadHintTimer);
    this.suggestionCount++;
    this.mergeCheck++;
  }

  private showError(error: UpgradeError, errorContext: string | null): void {
    this.update({ screen: "error", error, errorContext, loadHint: false });
  }

  private showPending(attempt?: Attempt, message?: string): void {
    this.update({
      screen: "pending", attempt: attempt || null, result: null, dismissChecked: false,
      actionError: message ? { code: "attempt_pending", message, info: true } : null,
    });
  }

  private showResult(result: UpgradeResult): void {
    this.update({ screen: "result", result, actionError: null, dismissChecked: false });
  }

  private async updateModelContext(result: UpgradeResult): Promise<void> {
    if (!this.app.getHostCapabilities()?.updateModelContext) return;
    try {
      await this.app.updateModelContext({ content: [{ type: "text", text: resultContext(result) }] });
    } catch (error) {
      console.warn("Could not update model context. The visible upgrade result remains authoritative.", error);
    }
  }

  async startNewReview(stale = false): Promise<void> {
    window.clearTimeout(this.loadHintTimer);
    this.update({
      refreshingStale: stale, error: null, review: null, view: null, entries: [],
      decisions: new Map(), pendingChoices: new Map(), loadHint: false, screen: "refreshing",
      mergedContents: new Map(), mergeDraft: null, mergeError: null, ...RESET_MERGE,
    });
    const parsed = await callTool(this.app, TOOLS.open, {}, LONG_TIMEOUT);
    if (!parsed.ok) {
      const error = parsed.error as UpgradeError;
      if (error.code === "attempt_pending") this.showPending(error.details?.attempt, error.message);
      else this.showError(error, "open");
      return;
    }
    this.handleOpen({ structuredContent: parsed.data });
  }

  async submitReview(): Promise<void> {
    const view = this.state.view;
    if (!view) return;
    const decisions = this.state.entries.map(entry => ({
      selectionId: entry.selectionId, resolution: this.state.decisions.get(entry.selectionId),
      ...(this.state.decisions.get(entry.selectionId) === "UseCustom"
        ? { mergedContent: this.state.mergedContents.get(entry.selectionId)?.content } : {}),
    }));
    this.update({ busy: true });
    const parsed = await callTool(this.app, TOOLS.review, { sessionId: view.sessionId, decisions }, SHORT_TIMEOUT);
    if (!parsed.ok) {
      const error = parsed.error as UpgradeError;
      this.update({ busy: false, reviewError: error, screen: "review" });
      this.announce(errorMessage(error));
      return;
    }
    const review = parsed.data as Review;
    this.update({
      busy: false, review, reviewError: null,
      expiresAt: Date.now() + Number(review.expiresInSeconds || 0) * 1000,
      reviewExpired: false, screen: "confirm",
    });
  }

  remainingSeconds(): number {
    return Math.max(0, Math.ceil((this.state.expiresAt - Date.now()) / 1000));
  }

  expireReview(): void {
    this.update({ reviewExpired: true });
    this.announce(ERROR_MESSAGES.review_expired);
  }

  async applyUpgrade(): Promise<void> {
    const review = this.state.review;
    if (review?.applyAvailable !== true || !review.reviewId || this.state.reviewExpired) return;
    if (this.remainingSeconds() === 0) {
      this.expireReview();
      return;
    }
    const reviewId = review.reviewId;
    this.update({ review: { ...review, reviewId: null }, screen: "applying" });
    const parsed = await callTool(this.app, TOOLS.apply, { reviewId, confirmed: true }, LONG_TIMEOUT);
    if (parsed.ok) {
      const result = parsed.data as UpgradeResult;
      this.showResult(result);
      await this.updateModelContext(result);
      return;
    }
    const error = parsed.error as UpgradeError;
    if (parsed.lost || !NOT_APPLIED_CODES.has(error.code)) {
      const result: UpgradeResult = {
        status: "lost",
        message: ERROR_MESSAGES.unconfirmed,
        detail: errorMessage(error),
      };
      this.showResult(result);
      await this.updateModelContext(result);
    } else if (error.code === "attempt_pending") {
      this.showPending(error.details?.attempt, error.message);
    } else if (error.code === "stale_preview") {
      await this.startNewReview(true);
    } else {
      this.showError(error, "apply");
    }
  }

  async checkResult(): Promise<void> {
    this.update({ busy: true });
    const parsed = await callTool(this.app, TOOLS.check, {}, LONG_TIMEOUT);
    if (!parsed.ok) {
      const error = parsed.error as UpgradeError;
      this.update({ busy: false, actionError: error });
      this.announce(errorMessage(error));
      return;
    }
    const result = parsed.data as UpgradeResult;
    const unchanged = result.status === this.state.result?.status;
    this.update({ busy: false });
    this.showResult(result);
    if (unchanged) this.announce(`Still not confirmed. ${result.message || ""}`.trim());
    await this.updateModelContext(result);
  }

  async dismissAttempt(): Promise<void> {
    if (!this.state.dismissChecked) return;
    this.update({ busy: true });
    const parsed = await callTool(this.app, TOOLS.dismiss, { confirmed: true }, SHORT_TIMEOUT);
    if (!parsed.ok) {
      const error = parsed.error as UpgradeError;
      this.update({ busy: false, actionError: error });
      this.announce(errorMessage(error));
      return;
    }
    const result = parsed.data as UpgradeResult;
    this.update({ busy: false });
    this.showResult(result);
    await this.updateModelContext(result);
  }

  setScreen(screen: ReviewState["screen"]): void { this.update({ screen }); }
  setGroup(group: string): void { this.update({ group }); }
  setDismissChecked(dismissChecked: boolean): void { this.update({ dismissChecked }); }
  setCollapsed(collapsed: boolean): void { this.update({ collapsed }); }

  closeDialog(): void {
    if (this.state.busy) return;
    if (["available", "conflicts-found", "review", "editor", "merge", "confirm"].includes(this.state.screen)) {
      this.postpone();
    } else {
      this.setCollapsed(true);
    }
  }

  postpone(): void {
    if (!this.state.view) return;
    this.update({ ...this.loadedState(this.state.view), refreshingStale: false, collapsed: true, screen: "available" });
  }

  selectEntry(index: number, fromSummary = this.state.fromSummary): void {
    const entry = this.state.entries[index];
    if (!entry) return;
    const group = componentGroup(entry);
    const inline = soleSetting(this.state.entries, group) === index;
    this.update({ index, fromSummary, group, screen: inline ? this.listScreen(fromSummary) : "editor" });
  }

  /** Records a choice made where the list would be; that view has no separate confirm step. */
  async decide(index: number, resolution: Resolution, fromSummary: boolean): Promise<void> {
    const entry = this.state.entries[index];
    if (!entry || this.state.busy) return;
    const pendingChoices = new Map(this.state.pendingChoices).set(entry.selectionId, resolution);
    this.update({ index, fromSummary, group: componentGroup(entry), pendingChoices });
    await this.confirmChoice();
  }

  openMerge(index: number, fromSummary: boolean): void {
    const entry = this.state.entries[index];
    if (!entry) return;
    this.update({ index, fromSummary, group: componentGroup(entry) });
    this.beginMerge();
  }

  private listScreen(fromSummary = this.state.fromSummary): ReviewState["screen"] {
    return fromSummary && this.state.review ? "confirm" : "review";
  }

  choose(resolution: Resolution): void {
    const entry = this.state.entries[this.state.index];
    if (!entry) return;
    const pendingChoices = new Map(this.state.pendingChoices);
    pendingChoices.set(entry.selectionId, resolution);
    this.update({ pendingChoices });
  }

  beginMerge(): void {
    const entry = this.state.entries[this.state.index];
    if (!entry || !canMerge(entry)) {
      this.announce(ERROR_MESSAGES.merge_unsupported);
      return;
    }
    this.update({ screen: "merge", mergeError: null, ...RESET_MERGE,
      mergeDraft: this.state.mergedContents.get(entry.selectionId)?.text ?? entry.maker });
  }

  editMerge(text: string): void { this.update({ mergeDraft: text, mergeError: null, checkingMerge: false }); }

  cancelMerge(): void {
    const entry = this.state.entries[this.state.index];
    const inline = Boolean(entry) && soleSetting(this.state.entries, componentGroup(entry)) === this.state.index;
    this.update({ screen: inline ? this.listScreen() : "editor", mergeDraft: null, mergeError: null, ...RESET_MERGE });
  }

  canSuggest(): boolean {
    const entry = this.state.entries[this.state.index];
    if (!entry || !canMerge(entry) || this.state.view?.suggestionsAvailable !== true || !this.canCallTools()) return false;
    return !this.state.checkingMerge && entry.maker !== entry.template;
  }

  /** Ask GitHub Copilot for a draft. The merge editor fills only conflicts the maker hasn't reviewed. */
  async suggestMerge(): Promise<void> {
    const entry = this.state.entries[this.state.index], view = this.state.view;
    if (!entry || !view || this.state.suggesting || !this.canSuggest()) return;
    // Closing and reopening the same conflict can leave an older call in flight.
    const id = ++this.suggestionCount;
    const current = () => this.state.suggesting && this.suggestionCount === id &&
      this.state.screen === "merge" && this.state.entries[this.state.index] === entry;
    this.update({ suggesting: true, suggestionError: null, mergeError: null });
    this.announce("GitHub Copilot is drafting a merged version.");
    const parsed = await callTool(this.app, TOOLS.suggest,
      { sessionId: view.sessionId, selectionId: entry.selectionId }, SUGGEST_TIMEOUT, current);
    if (!current()) return;
    if (!parsed.ok) {
      const error = parsed.error as UpgradeError;
      this.update({ suggesting: false, suggestionError: error });
      this.announce(errorMessage(error));
      return;
    }
    const data = parsed.data;
    if (data.status === "still_working") {
      // Serve mode keeps drafting; the same request picks the suggestion up once it's ready.
      const error = { code: "suggestion_pending", message: ERROR_MESSAGES.suggestion_pending, info: true };
      this.update({ suggesting: false, suggestionError: error });
      this.announce(error.message);
      return;
    }
    const text = data.mergedText;
    if (typeof text !== "string" || data.selectionId !== entry.selectionId) {
      const error = { code: "suggestion_unreadable", message: ERROR_MESSAGES.suggestion_unreadable };
      this.update({ suggesting: false, suggestionError: error });
      this.announce(error.message);
      return;
    }
    const strings = (value: unknown) => Array.isArray(value) ? value.filter(item => typeof item === "string") : [];
    this.update({ suggesting: false, suggestion: {
      id, selectionId: entry.selectionId, text,
      rationale: typeof data.rationale === "string" ? data.rationale : "", unresolved: strings(data.unresolved),
      account: typeof data.account === "string" ? data.account : null,
    } });
  }

  /** The merge editor reports how much of the draft it used. */
  suggestionApplied(id: number, filled: number, ignored: number): void {
    const suggestion = this.state.suggestion;
    if (!suggestion || suggestion.id !== id) return;
    this.update({ suggestion: { ...suggestion, filled, ignored } });
    this.announce(filled
      ? `GitHub Copilot filled ${filled} ${filled === 1 ? "conflict" : "conflicts"}. Review each one before using the merged version.`
      : "GitHub Copilot's suggestion didn't change any conflict you haven't reviewed.");
  }

  async confirmMerged(): Promise<void> {
    const entry = this.state.entries[this.state.index];
    const { view, mergeDraft: text } = this.state;
    if (!view || !entry || !canMerge(entry) || text === null || this.state.checkingMerge || this.state.suggesting) return;
    let content: unknown = text;
    if (!plainInstructions(entry)) {
      const id = ++this.mergeCheck;
      const current = () => this.state.checkingMerge && this.mergeCheck === id && this.state.screen === "merge" &&
        this.state.entries[this.state.index] === entry && this.state.mergeDraft === text;
      this.update({ checkingMerge: true, mergeError: null });
      const parsed = await callTool(this.app, TOOLS.parse,
        { sessionId: view.sessionId, selectionId: entry.selectionId, text }, SHORT_TIMEOUT, current);
      if (!current()) return;
      content = parsed.ok ? parsed.data.mergedContent : null;
      if (!parsed.ok || parsed.data.selectionId !== entry.selectionId ||
          !content || typeof content !== "object" || Array.isArray(content)) {
        const message = !parsed.ok ? errorMessage(parsed.error) :
          parsed.data.status === "still_working" ? ERROR_MESSAGES.merge_pending : ERROR_MESSAGES.merge_invalid;
        this.update({ checkingMerge: false, mergeError: message });
        this.announce(message);
        return;
      }
    }
    this.choose("UseCustom");
    await this.confirmChoice({ text, content });
  }

  async confirmChoice(mergedContent?: { text: string; content: unknown }): Promise<void> {
    const entry = this.state.entries[this.state.index];
    if (!entry) return;
    const choice = this.state.pendingChoices.get(entry.selectionId) || this.state.decisions.get(entry.selectionId);
    if (!choice) return;
    const changed = this.state.decisions.get(entry.selectionId) !== choice || mergedContent !== undefined;
    const decisions = new Map(this.state.decisions).set(entry.selectionId, choice);
    const mergedContents = new Map(this.state.mergedContents);
    if (choice === "UseCustom" && mergedContent !== undefined) mergedContents.set(entry.selectionId, mergedContent);
    if (choice !== "UseCustom") mergedContents.delete(entry.selectionId);
    const pendingChoices = new Map(this.state.pendingChoices);
    pendingChoices.delete(entry.selectionId);
    const fromSummary = this.state.fromSummary && Boolean(this.state.review);
    this.update({ decisions, pendingChoices, mergedContents, mergeDraft: null, mergeError: null, ...RESET_MERGE,
      reviewError: null, ...(changed ? { review: null } : {}),
      ...(fromSummary && changed ? { screen: "review" } : {}) });
    if (fromSummary && changed) await this.submitReview();
    else this.update({ screen: fromSummary ? "confirm" : "review", ...(fromSummary ? {} : { review: null }) });
    const label = choice === "UseCustom" ? "Merged version" : choice === "KeepMaker" ? "Your version"
      : entry.templateDeleted ? "Template version (removes it)" : "Template version";
    this.announce(`${entryName(entry)}: ${label} selected.`);
  }

  leaveComparison(group?: string): void {
    const entry = this.state.entries[this.state.index];
    const pendingChoices = new Map(this.state.pendingChoices);
    if (entry) pendingChoices.delete(entry.selectionId);
    this.update({
      pendingChoices, group: group || this.state.group,
      screen: this.state.fromSummary && this.state.review ? "confirm" : "review",
    });
  }

  isExternalError(): boolean { return EXTERNAL_ACTION_CODES.has(this.state.error?.code || ""); }
  needsNewReview(): boolean { return NEW_REVIEW_CODES.has(this.state.error?.code || ""); }
}
