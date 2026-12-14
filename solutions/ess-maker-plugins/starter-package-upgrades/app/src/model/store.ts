import type { App } from "@modelcontextprotocol/ext-apps";
import { EXTERNAL_ACTION_CODES, NEW_REVIEW_CODES, NOT_APPLIED_CODES, UNCERTAIN_STATUSES } from "./codes";
import { ERROR_MESSAGES, errorMessage } from "./constants";
import { canMerge, mergedText, mergeSources, parseMerged, projectDocument } from "./projection";
import { callTool, parseResult, TOOLS } from "./protocol";
import { ComponentType, isSupportedComponentType } from "./types";
import type { Attempt, Item, Resolution, Review, ReviewState, ReviewView, UpgradeError, UpgradeResult } from "./types";

const LONG_TIMEOUT = 10 * 60 * 1000;
const SHORT_TIMEOUT = 2 * 60 * 1000;
const COMPONENT_LABELS: Record<ComponentType, string> = {
  [ComponentType.Topic]: "Topics",
  [ComponentType.AgentInstructions]: "Instructions",
  [ComponentType.ConnectionReference]: "Connection references",
  [ComponentType.EnvironmentVariableValue]: "Environment variables",
};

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
    connection: COMPONENT_LABELS[ComponentType.ConnectionReference], skill: "Skills", fileAttachment: "Files",
    knowledgeSource: "Knowledge sources",
  };
  return labels[kind] || item.componentKind || item.category || "Components";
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
    mergedContents: new Map(), mergeDraft: null, mergeError: null,
    index: 0, group: null, fromSummary: false, collapsed: false, review: null, expiresAt: 0,
    reviewExpired: false, reviewError: null, result: null, attempt: null, error: null,
    errorContext: null, actionError: null, dismissChecked: false, loadHint: false,
    refreshingStale: false, busy: false,
  };
  private listeners = new Set<() => void>();
  private loadHintTimer: number | undefined;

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
      return { ...item, ...(doc ? { ...doc, ...projectDocument(doc) } : fallback), mergeable: doc ? canMerge(doc) : false };
    });
    return {
      view, entries, group: null, fromSummary: false, decisions: new Map(), pendingChoices: new Map(),
      mergedContents: new Map(), mergeDraft: null, mergeError: null,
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
      mergedContents: new Map(), mergeDraft: null, mergeError: null,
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
        ? { mergedContent: this.state.mergedContents.get(entry.selectionId) } : {}),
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
    this.update({ index, fromSummary, group: componentGroup(entry), screen: "editor" });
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
    const content = this.state.mergedContents.get(entry.selectionId);
    this.update({ screen: "merge", mergeError: null,
      mergeDraft: content === undefined ? mergeSources(entry).maker : mergedText(entry, content) });
  }

  editMerge(text: string): void { this.update({ mergeDraft: text, mergeError: null }); }

  cancelMerge(): void { this.update({ screen: "editor", mergeDraft: null, mergeError: null }); }

  async confirmMerged(): Promise<void> {
    const entry = this.state.entries[this.state.index];
    if (!entry || this.state.mergeDraft === null) return;
    let content: unknown;
    try {
      content = parseMerged(entry, this.state.mergeDraft);
    } catch (error) {
      const message = error instanceof Error ? error.message : ERROR_MESSAGES.merge_invalid;
      this.update({ mergeError: message });
      this.announce(message);
      return;
    }
    this.choose("UseCustom");
    await this.confirmChoice(content);
  }

  async confirmChoice(mergedContent?: unknown): Promise<void> {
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
    this.update({ decisions, pendingChoices, mergedContents, mergeDraft: null, mergeError: null,
      reviewError: null, ...(changed ? { review: null } : {}),
      ...(fromSummary && changed ? { screen: "review" } : {}) });
    if (fromSummary && changed) await this.submitReview();
    else this.update({ screen: fromSummary ? "confirm" : "review", ...(fromSummary ? {} : { review: null }) });
    const label = choice === "UseCustom" ? "Merged version" : choice === "KeepMaker" ? "Your version"
      : entry.templateDeleted ? "Template version (removes it)" : "Template version";
    this.announce(`${itemName(entry)}: ${label} selected.`);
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
