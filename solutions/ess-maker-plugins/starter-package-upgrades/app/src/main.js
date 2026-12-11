import {
  App,
  applyDocumentTheme,
  applyHostFonts,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";
import { defaultKeymap } from "@codemirror/commands";
import { yaml } from "@codemirror/lang-yaml";
import { defineLanguageFacet, Language, LanguageSupport, syntaxHighlighting } from "@codemirror/language";
import { MergeView } from "@codemirror/merge";
import { Compartment, EditorState } from "@codemirror/state";
import { drawSelection, EditorView, highlightSpecialChars, keymap, lineNumbers } from "@codemirror/view";
import { classHighlighter } from "@lezer/highlight";
import { GFM, parser as markdownParser } from "@lezer/markdown";
import { activeDifference, mountResult } from "./merge-workspace.js";

const TOOLS = {
  open: "open_starter_package_upgrade",
  review: "review_starter_package_upgrade",
  apply: "apply_starter_package_upgrade",
  check: "check_starter_package_upgrade",
  dismiss: "dismiss_starter_package_upgrade",
};

const LONG_TIMEOUT = 10 * 60 * 1000;
const SHORT_TIMEOUT = 2 * 60 * 1000;
const LOAD_HINT_DELAY = 90 * 1000;

// Failures that leave the current preview unusable; the maker needs a fresh preview.
const NEW_REVIEW_CODES = new Set([
  "stale_preview",
  "plan_conflict",
  "target_changed",
  "session_unavailable",
  "apply_invalid",
]);

// These require a change outside the review, not another click on Apply or Retry.
const EXTERNAL_ACTION_CODES = new Set([
  "agent_unavailable",
  "permission_denied",
  "upgrade_unavailable",
  "package_limit_exceeded",
]);

// Apply failures that happen before or instead of a write. Anything else is treated as uncertain.
const NOT_APPLIED_CODES = new Set([
  ...NEW_REVIEW_CODES,
  ...EXTERNAL_ACTION_CODES,
  "confirmation_required",
  "review_unavailable",
  "review_invalid",
  "review_expired",
  "storage_unavailable",
  "local_changes",
  "workspace_unavailable",
  "workspace_baseline_missing",
  "workspace_required",
  "attempt_pending",
  "not_sent",
  "apply_rejected",
  "connection_failed",
  "setup_required",
]);

// A remote server answers these while an apply outlasts the host's time limit; it is still running.
const IN_FLIGHT_STATUSES = new Set(["apply_pending", "apply_in_progress"]);
const UNCERTAIN_STATUSES = new Set(["unknown", "unconfirmed", "lost", ...IN_FLIGHT_STATUSES]);

const KIND_LABELS = {
  topic: "Topic",
  instructions: "Instructions",
  connectionReference: "Connection reference",
  environmentVariable: "Environment variable",
  component: "Component",
};

const CONFLICT_LABELS = {
  BothModified: "Changed in both",
  ModifiedInBoth: "Changed in both",
  MakerAdded: "Maker addition",
  DeletedInPackage: "Removed in template",
  DeletesNestedContent: "Removal affects nested content",
};

const CHECK_LABELS = {
  matches: "Matches your choice",
  differs: "Differs from your choice",
  not_checked: "Not checked",
};

const state = {
  screen: "loading",
  view: null,
  entries: [],
  decisions: new Map(),
  pendingChoices: new Map(),
  index: 0,
  group: null,
  collapsed: false,
  review: null,
  expiresAt: 0,
  reviewExpired: false,
  reviewError: null,
  result: null,
  attempt: null,
  error: null,
  errorContext: null,
  actionError: null,
  dismissChecked: false,
  loadHint: false,
  refreshingStale: false,
  busy: false,
  dark: false,
};

const root = document.getElementById("app");
const announcer = document.getElementById("announcer");
const app = new App({ name: "Starter package upgrade review", version: "1.0.0" },
  { availableDisplayModes: ["inline", "fullscreen"] }, { autoResize: false });

let mergeView = null;
let workspace = null;
const editorTheme = new Compartment();
const mergeTheme = dark => EditorView.theme({}, { dark });
let countdownTimer = null;
let loadHintTimer = null;
let renderedScreen = null;

// ----- small helpers ------------------------------------------------------

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
    else if (value === true) node.setAttribute(key, "");
    else node.setAttribute(key, String(value));
  }
  for (const child of children.flat(Infinity)) {
    if (child === undefined || child === null || child === false) continue;
    node.append(child instanceof Node ? child : String(child));
  }
  return node;
}

function button(label, onclick, { kind = "", id, disabled = false, describedBy } = {}) {
  return el(
    "button",
    {
      type: "button",
      class: `btn ${kind}`.trim(),
      id,
      disabled: disabled || state.busy,
      "aria-describedby": describedBy,
      onclick,
    },
    label,
  );
}

function plural(count, singular, pluralForm = `${singular}s`) {
  return `${count} ${count === 1 ? singular : pluralForm}`;
}

function announce(text) {
  announcer.textContent = "";
  window.setTimeout(() => {
    announcer.textContent = text;
  }, 50);
}

function itemName(item) {
  return item?.displayName || item?.schemaName || item?.selectionId || "Item";
}

function kindLabel(kind) {
  return KIND_LABELS[kind] || KIND_LABELS.component;
}

function resolutionLabel(resolution, entry) {
  if (resolution === "KeepMaker") return "Keep yours";
  if (resolution === "TakeTemplate") return entry?.templateDeleted ? "Remove it" : "Take template";
  if (resolution === "UseCustom") return "Merge manually";
  return resolution || "No choice yet";
}

function canCallTools() {
  return Boolean(app.getHostCapabilities()?.serverTools);
}

function textOf(result) {
  return (result?.content || [])
    .filter((part) => part?.type === "text" && typeof part.text === "string")
    .map((part) => part.text)
    .join("\n");
}

function parseResult(result) {
  const structured = result?.structuredContent;
  if (result?.isError) {
    const error = structured?.error;
    if (error && typeof error === "object" && typeof error.code === "string") return { ok: false, error };
    return {
      ok: false,
      error: { code: "tool_error", message: textOf(result) || "The upgrade tool reported an error." },
    };
  }
  if (structured && typeof structured === "object") return { ok: true, data: structured };
  return {
    ok: false,
    error: { code: "unexpected_result", message: "The upgrade tool returned a result this view can't read." },
  };
}

async function callTool(name, args, timeout) {
  const deadline = Date.now() + timeout;
  for (;;) {
    let parsed;
    try {
      parsed = parseResult(await app.callServerTool({ name, arguments: args }, { timeout }));
    } catch (exc) {
      return {
        ok: false,
        lost: true,
        error: {
          code: "no_response",
          message: `The host didn't return a result: ${exc?.message || exc}`,
        },
      };
    }
    // A remote server answers still_working when a read outlasts the host's time limit.
    // The same call with the same arguments joins that work rather than starting it again.
    if (!parsed.ok || parsed.data.status !== "still_working" || Date.now() >= deadline) return parsed;
    const wait = Number(parsed.data.retryAfterSeconds);
    await new Promise((resolve) => window.setTimeout(resolve, (Number.isFinite(wait) ? wait : 5) * 1000));
  }
}

function setBusy(busy) {
  state.busy = busy;
  root.setAttribute("aria-busy", busy ? "true" : "false");
  if (busy) {
    if (root.contains(document.activeElement)) document.getElementById("screen-heading")?.focus({ preventScroll: true });
    for (const control of root.querySelectorAll("button, input")) control.disabled = true;
  }
}

async function updateModelContext(text) {
  if (!app.getHostCapabilities()?.updateModelContext) return;
  try {
    await app.updateModelContext({ content: [{ type: "text", text }] });
  } catch {
    // Model context is best effort; the view already shows the outcome.
  }
}

// ----- state transitions ---------------------------------------------------

function fallbackEntry(item) {
  return {
    selectionId: item.selectionId,
    kind: "component",
    language: null,
    displayName: itemName(item),
    schemaName: item.schemaName,
    conflictType: item.conflictType,
    message: item.message,
    maker: null,
    template: null,
    templateDeleted: ["DeletedInPackage", "DeletesNestedContent"].includes(item.conflictType),
    customAllowed: false,
    reasonMessage: "A side-by-side view isn't available for this item.",
  };
}

function loadView(data) {
  const documents = new Map((data.documents || []).map((doc) => [String(doc.selectionId).toLowerCase(), doc]));
  state.view = data;
  state.entries = (data.upgrade.conflicts || []).map((item) => ({
    ...item, ...(documents.get(String(item.selectionId).toLowerCase()) || fallbackEntry(item)),
  }));
  state.group = null;
  state.decisions = new Map();
  state.pendingChoices.clear();
  state.index = 0;
  state.review = null;
  state.reviewError = null;
  state.result = null;
  state.attempt = null;
  state.actionError = null;
  state.dismissChecked = false;
}

function handleOpenResult(parsed) {
  window.clearTimeout(loadHintTimer);
  state.loadHint = false;
  if (!parsed.ok) {
    if (parsed.error.code === "attempt_pending") {
      showPending(parsed.error.details?.attempt, parsed.error.message);
      return;
    }
    showError(parsed.error, "open");
    return;
  }
  const data = parsed.data;
  if (typeof data?.upgrade?.updateAvailable !== "boolean" ||
      (data.upgrade.updateAvailable && !Array.isArray(data.upgrade.conflicts)) ||
      !Array.isArray(data.documents) || typeof data.sessionId !== "string") {
    showError({ code: "unexpected_result", message: "The upgrade preview had an unexpected shape." }, "open");
    return;
  }
  loadView(data);
  setScreen(!data.upgrade.updateAvailable ? "empty" : state.refreshingStale ? "review" : "available");
}

function setScreen(screen) {
  state.screen = screen;
  if (screen !== "confirm") stopCountdown();
  render();
}

function showError(error, context) {
  state.error = error;
  state.errorContext = context;
  setScreen("error");
}

function showPending(attempt, message) {
  state.attempt = attempt || null;
  state.result = null;
  state.actionError = message ? { code: "attempt_pending", message, info: true } : null;
  state.dismissChecked = false;
  setScreen("pending");
}

function showResult(result) {
  state.result = result;
  state.actionError = null;
  state.dismissChecked = false;
  setScreen("result");
}

function currentDecision(entry) {
  return state.decisions.get(entry.selectionId);
}

function decidedCount() {
  return state.entries.filter((entry) => currentDecision(entry)?.resolution).length;
}

function pendingChoice(entry) {
  return state.pendingChoices.get(entry.selectionId) || currentDecision(entry);
}

function confirmChoice(entry) {
  const choice = pendingChoice(entry);
  if (!choice) return;
  state.decisions.set(entry.selectionId, choice);
  state.pendingChoices.delete(entry.selectionId);
  state.review = null;
  state.reviewError = null;
  setScreen("review");
  announce(`${itemName(entry)}: ${resolutionLabel(choice.resolution, entry)}.`);
}

function selectEntry(index, focusDetail = true) {
  state.index = index;
  state.group = componentGroup(state.entries[index]);
  setScreen("editor");
  document.getElementById(`conflict-${index}`)?.scrollIntoView({ block: "nearest", container: "nearest" });
  if (focusDetail) document.getElementById("detail-heading")?.focus();
}

function decisionsPayload() {
  return state.entries.map((entry) => {
    const decision = currentDecision(entry);
    const item = { selectionId: entry.selectionId, resolution: decision.resolution };
    if (decision.resolution === "UseCustom") item.mergedText = decision.draft.text;
    return item;
  });
}

// ----- tool actions ----------------------------------------------------------

async function startNewReview({ stale = false } = {}) {
  state.refreshingStale = stale;
  state.error = null;
  state.review = null;
  state.view = null;
  state.entries = [];
  state.decisions.clear();
  state.pendingChoices.clear();
  state.loadHint = false;
  window.clearTimeout(loadHintTimer);
  // Only the result of this open call can populate the new review, not the
  // host's initial tool-result notification arriving again while it loads.
  setScreen("refreshing");
  const parsed = await callTool(TOOLS.open, {}, LONG_TIMEOUT);
  if (!parsed.ok && parsed.lost) {
    showError(parsed.error, "open");
    return;
  }
  handleOpenResult(parsed);
}

async function submitReview() {
  setBusy(true);
  const parsed = await callTool(
    TOOLS.review,
    { sessionId: state.view.sessionId, decisions: decisionsPayload() },
    SHORT_TIMEOUT,
  );
  setBusy(false);
  if (!parsed.ok) {
    state.reviewError = parsed.error;
    const selectionId = parsed.error.details?.selectionId;
    const index = selectionId ? state.entries.findIndex((entry) => entry.selectionId === selectionId) : -1;
    if (index >= 0) {
      state.index = index;
      state.group = componentGroup(state.entries[index]);
    }
    setScreen(index >= 0 ? "editor" : "review");
    announce(parsed.error.message);
    return;
  }
  state.review = parsed.data;
  state.reviewError = null;
  state.expiresAt = Date.now() + Number(parsed.data.expiresInSeconds || 0) * 1000;
  state.reviewExpired = false;
  setScreen("confirm");
}

async function applyUpgrade() {
  if (!state.review?.reviewId || state.reviewExpired) return;
  if (remainingSeconds() === 0) {
    state.reviewExpired = true;
    stopCountdown();
    render();
    return;
  }
  const reviewId = state.review.reviewId;
  // A review is single-use; forget it before sending so it can't be submitted twice.
  state.review = { ...state.review, reviewId: null };
  setScreen("applying");
  const parsed = await callTool(TOOLS.apply, { reviewId, confirmed: true }, LONG_TIMEOUT);
  if (parsed.ok) {
    showResult(parsed.data);
    await updateModelContext(resultContext(parsed.data));
    return;
  }
  const error = parsed.error;
  if (parsed.lost || !NOT_APPLIED_CODES.has(error.code)) {
    const lost = {
      status: "lost",
      message:
        "The upgrade may or may not have been applied, because its result didn't come back. " +
        "Don't apply it again. Check the result first.",
      detail: error.message,
    };
    showResult(lost);
    await updateModelContext(resultContext(lost));
    return;
  }
  if (error.code === "attempt_pending") {
    showPending(error.details?.attempt, error.message);
    return;
  }
  if (error.code === "stale_preview") {
    await startNewReview({ stale: true });
    return;
  }
  showError(error, "apply");
}

async function checkResult() {
  setBusy(true);
  const parsed = await callTool(TOOLS.check, {}, LONG_TIMEOUT);
  setBusy(false);
  if (!parsed.ok) {
    state.actionError = parsed.error;
    render();
    announce(parsed.error.message);
    return;
  }
  const unchanged = parsed.data.status === state.result?.status;
  showResult(parsed.data);
  if (unchanged) announce(`Still not confirmed. ${parsed.data.message || ""}`.trim());
  await updateModelContext(resultContext(parsed.data));
}

async function dismissAttempt() {
  if (!state.dismissChecked) return;
  setBusy(true);
  const parsed = await callTool(TOOLS.dismiss, { confirmed: true }, SHORT_TIMEOUT);
  setBusy(false);
  if (!parsed.ok) {
    state.actionError = parsed.error;
    render();
    announce(parsed.error.message);
    return;
  }
  showResult(parsed.data);
  await updateModelContext(resultContext(parsed.data));
}

function resultContext(result) {
  const lines = [`Starter package upgrade view: status ${result.status}. ${result.message || ""}`.trim()];
  if (UNCERTAIN_STATUSES.has(result.status)) {
    lines.push("The outcome isn't confirmed. Don't apply again; check the result or dismiss after the maker verifies.");
  }
  for (const step of result.nextSteps || []) lines.push(`Next step: ${step}`);
  return lines.join("\n");
}

// ----- confirmation countdown -------------------------------------------------

function stopCountdown() {
  if (countdownTimer !== null) {
    window.clearInterval(countdownTimer);
    countdownTimer = null;
  }
}

function remainingSeconds() {
  return Math.max(0, Math.ceil((state.expiresAt - Date.now()) / 1000));
}

function formatRemaining(seconds) {
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${String(seconds % 60).padStart(2, "0")}`;
}

function startCountdown() {
  stopCountdown();
  countdownTimer = window.setInterval(() => {
    const seconds = remainingSeconds();
    const node = document.getElementById("countdown");
    if (node) node.textContent = formatRemaining(seconds);
    if (seconds === 60) announce("This confirmation expires in one minute.");
    if (seconds === 0) {
      stopCountdown();
      state.reviewExpired = true;
      render();
      announce("This confirmation expired. Review your choices again to apply.");
    }
  }, 1000);
}

// ----- merge editor -----------------------------------------------------------

function destroyMerge() {
  workspace?.editor.destroy();
  workspace = null;
  if (mergeView) {
    mergeView.destroy();
    mergeView = null;
  }
}

// Highlighting only: @codemirror/lang-markdown would also bundle the HTML, CSS and JavaScript grammars.
const markdownLanguage = new Language(defineLanguageFacet(), markdownParser.configure(GFM), [], "markdown");

function languageFor(entry) {
  if (entry.language === "yaml") return yaml();
  if (entry.language === "markdown") return new LanguageSupport(markdownLanguage);
  return [];
}

function mountMerge(host, entry) {
  const name = itemName(entry);
  const shared = [
    lineNumbers(),
    highlightSpecialChars(),
    drawSelection(),
    syntaxHighlighting(classHighlighter),
    languageFor(entry),
    EditorView.lineWrapping,
    editorTheme.of(mergeTheme(state.dark)),
    activeDifference,
  ];
  const source = (doc, label) => ({ doc, extensions: [...shared, EditorState.readOnly.of(true),
    EditorView.editable.of(false), keymap.of(defaultKeymap), EditorView.contentAttributes.of({
      tabindex: "0", role: "textbox", "aria-label": label, "aria-readonly": "true",
    })] });
  mergeView = new MergeView({
    a: source(entry.maker ?? "", `Your version of ${name}. Read only.`),
    b: source(entry.template ?? "", `Template version of ${name}. Read only.`),
    parent: host,
    highlightChanges: true,
    gutter: true,
    collapseUnchanged: state.screen === "merge" ? undefined : { margin: 3, minSize: 6 },
  });
  if (state.screen === "merge") {
    workspace = mountResult({ sources: mergeView, parent: document.getElementById("result-editor"),
      extensions: shared, label: `Merged result for ${name}. Editable.`, draft: pendingChoice(entry)?.draft,
      onProgress: updateMergeProgress });
  }
}

function openMerge() {
  setScreen("merge");
  const ctx = app.getHostContext();
  if (ctx?.displayMode !== "fullscreen" && ctx?.availableDisplayModes?.includes("fullscreen")) {
    app.requestDisplayMode({ mode: "fullscreen" }).catch(error => console.warn("Using the available merge viewport.", error));
  }
}

// ----- rendering --------------------------------------------------------------

function heading(text) {
  return el("h1", { id: "screen-heading", tabindex: "-1" }, text);
}

function header(title, onClose = closePanel, closeLabel = "Close update dialog") {
  return el(
    "header",
    { class: "header" },
    heading(title),
    el("button", { class: "close", type: "button", "aria-label": closeLabel, disabled: state.busy, onclick: onClose }, "×"),
  );
}

function closePanel() {
  state.collapsed = true;
  render();
}

function postponeUpdate() {
  loadView(state.view);
  state.refreshingStale = false;
  state.collapsed = true;
  setScreen("available");
}

function agentName() {
  return state.view?.target?.agentDisplayName || state.view?.target?.agentSchemaName || state.view?.upgrade?.packageId || "Agent";
}

function versionText(upgrade, side) {
  return upgrade?.[`${side}Version`] || (upgrade?.[`${side}Revision`] ? `revision ${upgrade[`${side}Revision`]}` : "");
}

function componentGroup(item) {
  const prefix = item.selectionId?.split(":")[0];
  const kind = item.kind && item.kind !== "component" ? item.kind : item.componentKind || prefix;
  const labels = {
    topic: "Topics", DialogComponent: "Topics", instructions: "Instructions", GptComponent: "Instructions",
    connection: "Connection references", connectionReference: "Connection references",
    environmentVariable: "Environment variables", skill: "Skills", fileAttachment: "Files", knowledgeSource: "Knowledge sources",
  };
  return Object.hasOwn(labels, kind) ? labels[kind] : item.componentKind || item.category || "Components";
}

function panelFooter(...actions) {
  return el("div", { class: "actions footer" }, actions);
}

function packageBody(...content) {
  const ns = "http://www.w3.org/2000/svg";
  const icon = document.createElementNS(ns, "svg");
  icon.setAttribute("viewBox", "0 0 32 32");
  const box = document.createElementNS(ns, "path");
  box.setAttribute("d", "m3 13 13 6 13-6v10l-13 6-13-6Zm0 0 6-3m20 3-6-3m-7 9v10m0-26v11m-4-4 4 4 4-4");
  icon.append(box);
  return el("div", { class: "package-body" },
    el("span", { class: "package-mark", "aria-hidden": "true" }, icon),
    el("div", { class: "package-copy" }, content));
}

function updateInventory(upgrade, expanded = false) {
  return [
    cleanItemsBlock(upgrade.cleanItems, expanded),
    actionRequiredBlock(upgrade.actionRequired),
  ];
}

function renderAvailable() {
  const u = state.view.upgrade;
  const current = versionText(u, "current"), target = versionText(u, "target");
  return [
    header(`${agentName()}${target ? ` · ${target}` : ""} update available`),
    packageBody(
      el("p", {}, current ? `Your agent currently uses ${current}.` : "A starter package update is available for this agent."),
      el("h2", {}, "Update highlights"),
      el("ul", { class: "highlights" },
        el("li", {}, plural(u.cleanItems?.length || 0, "automatic change")),
        el("li", {}, plural(u.conflicts.length, "conflict")),
        u.actionRequired?.length ? el("li", {}, plural(u.actionRequired.length, "setup step after updating", "setup steps after updating")) : null),
      updateInventory(u),
    ),
    hostToolsNotice(),
    panelFooter(button("Next", () => u.conflicts.length ? setScreen("conflicts-found") : submitReview(),
      { kind: "primary", disabled: !canCallTools() })),
  ];
}

function renderConflictsFound() {
  return [
    header("Review conflicts before updating"),
    packageBody(el("p", {}, `The preview found ${plural(state.entries.length, "conflict")} between your agent and the incoming template.`),
      el("p", {}, "Choose which version to keep for each component. Nothing changes until you confirm the update.")),
    panelFooter(button("Not now", postponeUpdate), button("Review conflicts", () => setScreen("review"), { kind: "primary" })),
  ];
}

function notice(tone, title, ...body) {
  return el(
    "div",
    { class: `notice ${tone}`, role: tone === "danger" ? "alert" : null },
    title ? el("p", { class: "notice-title" }, title) : null,
    ...body,
  );
}

function errorNotice(error, title) {
  const files = error?.details?.files;
  const count = error?.details?.fileCount;
  return notice(
    "danger",
    title,
    el("p", {}, error?.message || "Something went wrong."),
    Array.isArray(files) && files.length
      ? el(
          "div",
          {},
          el("ul", { class: "mono" }, files.map((file) => el("li", {}, file))),
          typeof count === "number" && count > files.length
            ? el("p", { class: "small" }, `…and ${plural(count - files.length, "more file")}.`)
            : null,
        )
      : null,
    error?.code ? el("p", { class: "small muted" }, `Code: ${error.code}`) : null,
  );
}

function hostToolsNotice() {
  if (canCallTools()) return null;
  return notice(
    "warning",
    "Actions aren't available in this view",
    el(
      "p",
      {},
      "This host can show the review but can't run its actions. Ask Copilot in the chat to continue the upgrade instead.",
    ),
  );
}

function itemTable(items, columns) {
  return el(
    "table",
    {},
    el("thead", {}, el("tr", {}, columns.map((column) => el("th", { scope: "col" }, column.label)))),
    el("tbody", {}, items.map((item) => el("tr", {}, columns.map((column) => el("td", {}, column.value(item)))))),
  );
}

function cleanItemsBlock(items, open = false) {
  if (!items?.length) return null;
  return el(
    "details",
    { open },
    el("summary", {}, `Automatic changes (${items.length})`),
    el("p", { class: "small muted" }, "These have no conflicts and are applied as the template defines them."),
    itemTable(items, [
      { label: "Item", value: (item) => itemName(item) },
      { label: "Change", value: (item) => [item.componentKind, item.category, item.actionType, item.message].filter(Boolean).join(" · ") || "Automatic" },
    ]),
  );
}

function actionRequiredBlock(items) {
  if (!items?.length) return null;
  return notice(
    "warning",
    `After the upgrade (${items.length})`,
    el("ul", {}, items.map((item) => el("li", {}, [item.displayName || item.schemaName, item.actionType, item.message].filter(Boolean).join(" · ") || itemName(item)))),
  );
}

function renderLoading() {
  const children = [heading("Loading the upgrade review"), el("p", { class: "loading" }, state.refreshingStale
    ? "The previous preview expired. Nothing was applied. Loading the latest components…"
    : "Reading the upgrade preview. Nothing is applied yet.")];
  if (state.loadHint) {
    children.push(
      el("p", { class: "muted" }, "The review is taking a while to arrive."),
      el("div", { class: "actions" }, button("Load the review here", startNewReview, { kind: "primary", disabled: !canCallTools() })),
    );
  }
  return children;
}

function renderEmpty() {
  return [
    header("No upgrade needed"),
    notice("success", null, el("p", {}, state.view?.message || "This agent already uses the latest starter package version.")),
  ];
}

function renderChoices(entry) {
  const choice = pendingChoice(entry);
  const options = [["KeepMaker", "Keep your version"], ["TakeTemplate", "Use template version"]];
  const controls = options.map(([resolution, label]) => el("button", {
    class: "btn", type: "button", id: `pick-${resolution}`, "aria-pressed": String(choice?.resolution === resolution),
    onclick: () => { state.pendingChoices.set(entry.selectionId, { resolution }); render(); },
  }, label));
  if (entry.customAllowed && entry.maker != null && (entry.template != null || entry.templateDeleted)) {
    controls.push(button("Open merge editor", openMerge, { id: "open-merge" }));
  }
  return el("div", { class: "actions choice-actions", role: "group", "aria-label": "Component resolution" }, controls);
}

function renderEditor(entry) {
  const hasTemplate = entry.template != null || entry.templateDeleted;
  if (entry.maker == null || !hasTemplate) return null;
  const host = el("div", { class: "merge-host", id: "merge-host" });
  const parts = [
    el(
      "div",
      { class: "pane-headers", "aria-hidden": "true" },
      el("div", { class: "pane-header" }, "Your version · Read-only"),
      el("div", { class: "pane-header" }, [entry.templateDeleted ? "Template (removed)" : "Template version",
        versionText(state.view.upgrade, "target"), "Read-only"].filter(Boolean).join(" · ")),
    ),
    host,
  ];
  return { node: el("div", { class: "merge-editor" }, parts), host };
}

function renderDetail(entry) {
  const children = [
    el("h2", { id: "detail-heading", tabindex: "-1" }, itemName(entry)),
    el(
      "div",
      { class: "detail-meta" },
      el("span", { class: "badge" }, kindLabel(entry.kind)),
      entry.conflictType ? el("span", { class: "badge" }, CONFLICT_LABELS[entry.conflictType] || entry.conflictType) : null,
      entry.schemaName ? el("span", { class: "mono muted" }, entry.schemaName) : null,
    ),
  ];
  if (entry.message) children.push(el("p", { class: "muted" }, entry.message));
  if (state.reviewError?.details?.selectionId === entry.selectionId) {
    children.push(errorNotice(state.reviewError, "Fix this merged result"));
  }
  if (entry.templateDeleted) {
    children.push(notice("warning", "The template removes this item", el("p", {}, "Taking the template deletes it from your agent, including anything nested under it.")));
  }
  if (entry.maker == null || (entry.template == null && !entry.templateDeleted)) {
    children.push(
      notice(
        "info",
        "Side-by-side view not available",
        el("p", {}, entry.reasonMessage || "This item can't be shown side by side."),
        el("p", {}, "You can still keep your version or take the template's."),
      ),
    );
  } else if (!entry.customAllowed && entry.reasonMessage) {
    children.push(el("p", { class: "small muted" }, `Manual merge isn't available: ${entry.reasonMessage}`));
  }
  children.push(renderChoices(entry));
  if (pendingChoice(entry)?.resolution === "UseCustom") {
    children.push(el("p", { class: "small" }, "Merged version selected. Confirm this choice to keep it."));
  }
  const editor = renderEditor(entry);
  if (editor) children.push(editor.node);
  return { node: el("section", { class: "detail", "aria-labelledby": "detail-heading" }, children), host: editor?.host };
}

function renderConflictList() {
  return el(
    "nav",
    { "aria-label": "Conflicts" },
    el(
      "ol",
      { class: "conflict-list" },
      state.entries.map((entry, index) => {
        const decision = currentDecision(entry);
        const badge = decision?.resolution
          ? el(
              "span",
              { class: decision.resolution === "UseCustom" ? "badge custom" : "badge done" },
              resolutionLabel(decision.resolution, entry),
            )
          : el("span", { class: "badge" }, "Needs a choice");
        return el(
          "li",
          {},
          el(
            "button",
            {
              type: "button",
              id: `conflict-${index}`,
              "aria-current": index === state.index ? "true" : null,
              onclick: () => selectEntry(index),
            },
            el("span", { class: "conflict-name" }, itemName(entry)),
            el("span", { class: "small muted" }, kindLabel(entry.kind)),
            badge,
          ),
        );
      }),
    ),
  );
}

function renderReview() {
  const upgrade = state.view.upgrade;
  const total = state.entries.length;
  const decided = decidedCount();
  const children = [
    header(total ? "Review conflicts" : "Review the updated preview"),
    state.refreshingStale
      ? notice("info", "The preview has changed", el("p", {}, "Nothing was applied. Review the latest components below. Previous choices haven't been carried over."))
      : null,
    el("p", {}, total ? "Select an item to compare versions and choose what to use. Your agent won't change until you apply the update."
      : "No conflicts were found. Review the changes before updating your draft."),
    hostToolsNotice(),
  ];
  const reviewError = state.reviewError;
  if (reviewError && reviewError.details?.selectionId === undefined) {
    children.push(errorNotice(reviewError, "These choices couldn't be staged"));
    if (NEW_REVIEW_CODES.has(reviewError.code)) {
      children.push(el("div", { class: "actions" }, button("Start a new review", startNewReview, { kind: "primary" })));
    }
  }
  if (total) {
    const groups = new Map();
    state.entries.forEach((entry, index) => {
      const key = componentGroup(entry);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(index);
    });
    const selected = state.group || groups.keys().next().value;
    children.push(el("div", { class: "conflict-browser" },
      el("nav", { class: "groups", "aria-label": "Component types" }, [...groups].map(([key, indices], i) =>
        el("button", { type: "button", id: `group-${i}`, "aria-pressed": String(key === selected),
          onclick: () => { state.group = key; render(); } }, key, el("span", {}, String(indices.length))))),
      el("ul", { class: "component-rows", "aria-label": selected }, groups.get(selected).map(index => {
        const entry = state.entries[index];
        const choice = currentDecision(entry)?.resolution;
        return el("li", {}, el("button", { type: "button", id: `item-${index}`, onclick: () => selectEntry(index) },
          el("span", {}, el("strong", {}, itemName(entry)), el("span", { class: "small muted" },
            choice ? resolutionLabel(choice, entry) : "No version selected")),
          el("span", { "aria-hidden": "true" }, "›")));
      }))));
  }
  children.push(...updateInventory(upgrade, !total || state.refreshingStale), panelFooter(
    total ? el("span", { id: "decision-progress", class: "small muted" }, `${decided} of ${total} decided`) : null,
    el("span", { class: "spacer" }), button("Cancel", postponeUpdate),
    button("Review changes", submitReview, { kind: "primary", disabled: decided < total || !canCallTools(),
      describedBy: total ? "decision-progress" : undefined })));
  return children;
}

function renderComparison() {
  const entry = state.entries[state.index];
  const detail = renderDetail(entry);
  const cancel = () => { state.pendingChoices.delete(entry.selectionId); setScreen("review"); };
  const rail = el("aside", { class: "component-rail", "aria-label": "Upgrade components" },
    renderConflictList(),
    el("div", { class: "component-picker" }, el("label", { for: "pick-component" }, "Component"),
      el("select", { id: "pick-component", onchange: e => selectEntry(e.target.selectedIndex, false) },
        state.entries.map((item, i) => el("option", { selected: i === state.index },
          `${itemName(item)} · ${resolutionLabel(currentDecision(item)?.resolution, item)}`)))));
  return { children: [
    header("Review conflicts before updating", cancel, "Cancel choice and return to conflicts"),
    el("p", {}, "Compare both versions, then choose which to use. To combine them, open the merge editor."),
    el("div", { class: "layout" }, rail, detail.node),
    panelFooter(el("span", { class: "small muted" }, `${decidedCount()} of ${state.entries.length} decided`),
      el("span", { class: "spacer" }),
      button("Cancel", cancel),
      button("Confirm choice", () => confirmChoice(entry), { kind: "primary", disabled: !pendingChoice(entry) })),
  ], host: detail.host };
}

function updateMergeProgress({ index, total, reviewed, manualOnly, hasText, choice, lines, flash }) {
  const target = document.getElementById("merge-target");
  const selected = choice || "";
  target.setAttribute("aria-label", `For difference ${index + 1}${selected ? `, ${selected}` : ""}`);
  const heading = document.getElementById("block-number");
  heading.textContent = total ? `Difference ${index + 1} of ${total}${selected ? ` · ${selected}` : ""}` : "No text differences";
  target.classList.remove("is-flashing");
  if (flash) requestAnimationFrame(() => target.classList.add("is-flashing"));
  document.getElementById("block-progress").textContent = manualOnly
    ? `${lines} · Edited across block boundaries. Continue in the merged version or undo.`
    : `${lines} · ${reviewed} of ${total} reviewed`;
  for (const id of ["block-prev", "block-next"]) document.getElementById(id).disabled = total < 2;
  for (const id of ["maker", "template", "both"]) {
    const button = document.getElementById(`block-${id}`);
    button.disabled = !total || !!manualOnly;
    button.setAttribute("aria-pressed", String(selected === ({ maker: "Kept your version", template: "Used template version", both: "Kept both" })[id]));
  }
  document.getElementById("use-merged").disabled = reviewed !== total || !hasText;
}

function renderMergeWorkspace() {
  const entry = state.entries[state.index];
  const sources = renderEditor(entry);
  const back = () => { setScreen("editor"); document.getElementById("open-merge")?.focus(); };
  const arrow = (label, glyph, id, step) => el("button", {
    type: "button", class: "btn", id, title: label, "aria-label": label, onclick: () => workspace.move(step),
  }, glyph);
  const toolbar = el("div", { class: "merge-target", id: "merge-target", role: "group", "aria-label": "For active difference" },
    arrow("Previous difference", "↑", "block-prev", -1), arrow("Next unreviewed difference", "↓", "block-next", 1),
    el("strong", { id: "block-number", "aria-live": "polite" }),
    [["maker", "Keep your version"], ["template", "Use template version"], ["both", "Keep both"]].map(([side, label]) =>
      button(label, () => workspace.choose(side), { id: `block-${side}`, describedBy: "block-progress" })));
  return { host: sources.host, children: [
    header(`Merge ${itemName(entry)}`, back, "Cancel merge and return to comparison"),
    el("p", {}, "Review each highlighted difference. Keep your version, use the template, or keep both. You can edit the merged result below."),
    toolbar,
    el("div", { class: "merge-stack" }, sources.node,
      el("section", { class: "result-pane", "aria-label": "Merged version" },
        el("div", { class: "pane-header" }, "Your merged version · Editable"), el("div", { id: "result-editor" }))),
    panelFooter(el("span", { class: "small muted", id: "block-progress", "aria-live": "polite" }),
      el("span", { class: "spacer" }), button("Cancel", back),
      button("Use merged version", () => {
        state.pendingChoices.set(entry.selectionId, { resolution: "UseCustom", draft: workspace.snapshot() });
        back();
      }, { id: "use-merged", kind: "primary", disabled: true })),
  ] };
}

function renderConfirm() {
  const review = state.review;
  const summary = review?.summary || {};
  const entriesById = new Map(state.entries.map((entry) => [entry.selectionId, entry]));
  const expired = state.reviewExpired || remainingSeconds() === 0;
  const children = [
    header(state.entries.length ? "Review your changes" : "Ready to update your agent"),
    packageBody(el("p", {}, state.entries.length ? "Check your selections before applying the update."
      : "No conflicts were found between this update and your agent's customizations."),
      el("p", {}, [agentName(), [versionText(summary, "current"), versionText(summary, "target")].filter(Boolean).join(" → ")].filter(Boolean).join(" · ")),
      el("p", {}, "Updating changes the draft in Copilot Studio. It does not publish the agent.")),
  ];
  if (summary.conflicts?.length) {
    children.push(
      el("h2", {}, `Your choices (${summary.conflicts.length})`),
      itemTable(summary.conflicts, [
        { label: "Item", value: (item) => itemName(item) },
        { label: "Type", value: (item) => kindLabel(item.kind) },
        { label: "Choice", value: (item) => {
          const entry = entriesById.get(item.selectionId) || item;
          return entry.templateDeleted && item.resolution === "TakeTemplate"
            ? "Remove this item and its nested content" : resolutionLabel(item.resolution, entry);
        } },
      ]),
    );
  }
  children.push(cleanItemsBlock(summary.cleanItems), actionRequiredBlock(summary.actionRequired));
  if (expired) {
    children.push(
      notice("warning", "This confirmation expired", el("p", {}, "Review your choices again to get a fresh confirmation.")),
    );
  } else {
    children.push(
      el("p", { class: "small muted" }, "This confirmation expires in ", el("span", { id: "countdown" }, formatRemaining(remainingSeconds())), "."),
    );
  }
  children.push(
    el(
      "div",
      { class: "actions footer" },
      state.entries.length ? button("Back", () => setScreen("review"), { id: "back-to-choices" }) : null,
      el("span", { class: "spacer" }),
      button("Not now", postponeUpdate),
      expired
        ? button("Review again", submitReview, { kind: "primary", id: "review-again", disabled: !canCallTools() })
        : button("Update agent", applyUpgrade, { kind: "primary", id: "apply-upgrade", disabled: !canCallTools() }),
    ),
  );
  return children;
}

function renderApplying() {
  const target = versionText(state.view.upgrade, "target");
  return [
    header(`Updating ${agentName()}${target ? ` to ${target}` : ""}`),
    packageBody(el("p", {}, "Sending the reviewed update once and checking the draft. This can take a few minutes."),
      progressSteps(false)),
    panelFooter(button("Close", closePanel)),
  ];
}

function progressSteps(confirmed) {
  return el("ol", { class: "progress-steps", "aria-label": "Update progress" },
    ["Update prepared", confirmed ? "Update complete" : "Submitting and checking the update",
      confirmed ? "Draft revision confirmed" : "Awaiting draft confirmation"].map((label, i) =>
      el("li", {}, el("span", { class: confirmed || !i ? "step-done" : "muted", "aria-hidden": "true" }, confirmed || !i ? "✓" : i === 1 ? "◌" : "○"), label)));
}
function dismissSection() {
  return el(
    "section",
    { class: "detail", "aria-labelledby": "dismiss-heading" },
    el("h2", { id: "dismiss-heading" }, "Already checked the agent?"),
    el(
      "p",
      { class: "small muted" },
      "If you confirmed the agent's state in Copilot Studio, you can dismiss this attempt so a new review can start. Dismissing doesn't change the agent.",
    ),
    el(
      "label",
      { class: "check-row", for: "dismiss-check" },
      el("input", {
        type: "checkbox",
        id: "dismiss-check",
        checked: state.dismissChecked,
        disabled: state.busy,
        onchange: (event) => {
          state.dismissChecked = event.target.checked;
          render();
        },
      }),
      el("span", {}, "I checked the agent in Copilot Studio and understand the upgrade may or may not be applied."),
    ),
    el(
      "div",
      { class: "actions" },
      button("Dismiss this attempt", dismissAttempt, {
        kind: "danger",
        id: "dismiss-attempt",
        disabled: !state.dismissChecked || !canCallTools(),
      }),
    ),
  );
}

function actionErrorBlock() {
  const error = state.actionError;
  if (!error) return null;
  if (error.info) return notice("info", null, el("p", {}, error.message));
  return errorNotice(error, "That didn't work");
}

function itemChecksBlock(result) {
  if (!result.itemChecks?.length) return null;
  const names = new Map(state.entries.map((entry) => [entry.selectionId, entry]));
  return el(
    "section",
    { class: "detail" },
    el("h2", {}, "Item checks"),
    itemTable(result.itemChecks, [
      { label: "Item", value: (item) => itemName(names.get(item.selectionId) || item) },
      { label: "Choice", value: (item) => resolutionLabel(item.resolution, names.get(item.selectionId)) },
      { label: "Check", value: (item) => CHECK_LABELS[item.check] || item.check },
    ]),
    result.itemChecksNote ? el("p", { class: "small muted" }, result.itemChecksNote) : null,
  );
}

function renderResult() {
  const result = state.result || {};
  const status = result.status;
  const children = [];
  if (status === "applied") {
    const target = versionText(state.view?.upgrade, "target") || (result.targetRevision ? `revision ${result.targetRevision}` : "");
    children.push(header(`${agentName()} updated${target ? ` to ${target}` : ""}`),
      packageBody(el("p", {}, result.message || "The draft is on the reviewed revision."), progressSteps(true)),
      actionRequiredBlock(result.actionRequired));
    const setupSteps = new Set((result.actionRequired || []).map(item => item.message || `Finish setting up ${itemName(item)}.`));
    const nextSteps = (result.nextSteps || []).filter(step => !setupSteps.has(step));
    if (nextSteps.length) {
      children.push(el("h2", {}, "Next steps"), el("ol", {}, nextSteps.map((step) => el("li", {}, step))));
    }
    children.push(itemChecksBlock(result), panelFooter(button("Close", closePanel, { kind: "primary" })));
    return children;
  }
  if (UNCERTAIN_STATUSES.has(status)) {
    const running = IN_FLIGHT_STATUSES.has(status);
    children.push(
      header(running ? "The upgrade is still being applied" : "Upgrade result not confirmed"),
      notice(
        "danger",
        "Don't apply this upgrade again",
        el("p", {}, running
          ? "It's taking longer than this app waits for a single step. Check the result in a minute."
          : result.message || "The upgrade result couldn't be confirmed."),
        result.detail ? el("p", { class: "small" }, result.detail) : null,
        result.readbackError?.message ? el("p", { class: "small" }, result.readbackError.message) : null,
      ),
      itemChecksBlock(result),
      actionErrorBlock(),
      hostToolsNotice(),
      el("div", { class: "actions" }, button("Check result", checkResult, { kind: "primary", id: "check-result", disabled: !canCallTools() })),
      dismissSection(),
    );
    return children;
  }
  const titles = {
    not_applied: "Upgrade not recorded",
    nothing_pending: "Nothing to check",
    dismissed: "Attempt dismissed",
  };
  children.push(
    header(titles[status] || "Upgrade status"),
    notice(status === "not_applied" ? "warning" : "info", null, el("p", {}, result.message || "")),
    itemChecksBlock(result),
    actionErrorBlock(),
    el("div", { class: "actions" }, button("Start a new review", startNewReview, { kind: "primary", id: "new-review", disabled: !canCallTools() })),
  );
  return children;
}

function renderPending() {
  const attempt = state.attempt || {};
  const started = Number(attempt.startedAt);
  const rows = [];
  if (attempt.targetVersion) rows.push(["Target version", attempt.targetVersion]);
  if (Number.isFinite(started) && started > 0) rows.push(["Started", new Date(started * 1000).toLocaleString()]);
  return [
    header("An earlier upgrade isn't confirmed"),
    notice(
      "warning",
      "Don't apply again yet",
      el("p", {}, "An earlier upgrade for this agent was sent, but its result wasn't confirmed. Check the result before starting a new review."),
      rows.length ? el("ul", {}, rows.map(([label, value]) => el("li", {}, `${label}: ${value}`))) : null,
    ),
    actionErrorBlock(),
    hostToolsNotice(),
    el("div", { class: "actions" }, button("Check result", checkResult, { kind: "primary", id: "check-result", disabled: !canCallTools() })),
    dismissSection(),
  ];
}

function renderError() {
  const error = state.error || {};
  const context = state.errorContext;
  const title = context === "apply" ? "The upgrade wasn't applied" : "The upgrade review couldn't be loaded";
  const children = [header(title), errorNotice(error, null), hostToolsNotice()];
  const actions = [];
  if (EXTERNAL_ACTION_CODES.has(error.code)) return children;
  if (context === "apply" && !NEW_REVIEW_CODES.has(error.code) && state.view) {
    actions.push(button("Back to choices", () => setScreen("review"), { id: "back-to-choices" }));
  }
  if (NEW_REVIEW_CODES.has(error.code) || error.retryable || (context === "open" && !error.httpStatus)) {
    actions.push(
      button(context === "open" ? "Reload preview" : "Start a new review", startNewReview, {
        kind: "primary",
        id: "new-review",
        disabled: !canCallTools(),
      }),
    );
  }
  if (actions.length) children.push(el("div", { class: "actions" }, actions));
  return children;
}

function screenKey() {
  if (state.collapsed) return "collapsed";
  return state.screen === "result" ? `result:${state.result?.status}` : state.screen;
}

function render() {
  const hadFocus = root.contains(document.activeElement);
  const focusId = hadFocus ? document.activeElement?.id : null;
  const screenChanged = renderedScreen !== screenKey();
  const railScroll = !screenChanged && root.querySelector(".component-rail")?.scrollTop;
  destroyMerge();
  let children;
  let host = null;
  switch (state.collapsed ? "collapsed" : state.screen) {
    case "collapsed":
      children = [heading("Starter package update"),
        button("Show update dialog", () => { state.collapsed = false; render(); }, { id: "show-dialog" })];
      break;
    case "available":
      children = renderAvailable();
      break;
    case "conflicts-found":
      children = renderConflictsFound();
      break;
    case "empty":
      children = renderEmpty();
      break;
    case "review":
      children = renderReview();
      break;
    case "merge":
    case "editor": {
      const review = state.screen === "merge" ? renderMergeWorkspace() : renderComparison();
      children = review.children;
      host = review.host;
      break;
    }
    case "confirm":
      children = renderConfirm();
      break;
    case "applying":
      children = renderApplying();
      break;
    case "result":
      children = renderResult();
      break;
    case "pending":
      children = renderPending();
      break;
    case "error":
      children = renderError();
      break;
    default:
      children = renderLoading();
  }
  root.replaceChildren(...children.flat().filter(Boolean));
  root.dataset.screen = state.collapsed ? "collapsed" : state.screen;
  if (railScroll) root.querySelector(".component-rail")?.scrollTo(0, railScroll);
  root.setAttribute("aria-busy", state.busy ? "true" : "false");
  if (host) mountMerge(host, state.entries[state.index]);
  if (app.getHostCapabilities()) syncViewport();
  if (state.screen === "confirm" && !state.reviewExpired && countdownTimer === null) startCountdown();
  renderedScreen = screenKey();

  if (screenChanged) {
    const title = document.getElementById("screen-heading");
    if (title) {
      announce(title.textContent);
      if (hadFocus) title.focus();
    }
  } else if (focusId) {
    const target = document.getElementById(focusId);
    if (target && !target.disabled) target.focus();
    else if (hadFocus) document.getElementById("screen-heading")?.focus();
  }
}

// ----- host wiring ------------------------------------------------------------

let lastSize = "";
let roomyFullscreen = false;
let modeRequestPending = false;
let openHeight = 0;
const viewportObserver = new ResizeObserver(syncViewport);

function syncViewport() {
  const { width, height } = root.getBoundingClientRect();
  if (!width || !height) return;
  const ctx = app.getHostContext();
  const compact = width <= 720 || height <= 480;
  root.toggleAttribute("data-compact", compact);

  // Report the offered inline budget, but lay out against the actual iframe even if the host grants less.
  const budget = ctx?.containerDimensions?.maxHeight;
  const opening = !state.collapsed && renderedScreen !== screenKey() &&
    (renderedScreen === "collapsed" || renderedScreen === "loading");
  let preferred = height;
  if (!state.collapsed && budget > 0) preferred = budget;
  else if (opening && !ctx?.containerDimensions?.height) preferred = Math.max(height, openHeight, root.scrollHeight);
  const size = { width: Math.ceil(width), height: Math.ceil(preferred) };
  const key = `${size.width}:${Math.ceil(height)}:${budget}:${state.collapsed}`;
  if (key !== lastSize || (opening && preferred > height)) {
    lastSize = key;
    app.sendSizeChanged(size).catch(error => console.warn("Couldn't report update panel size.", error));
  }
  if (!state.collapsed) openHeight = height;
  if (ctx?.displayMode !== "fullscreen" || state.collapsed || !["review", "editor", "merge"].includes(state.screen)) {
    roomyFullscreen = false;
  } else if (width > 752 && height > 512) {
    roomyFullscreen = true;
  } else if (compact && roomyFullscreen && !modeRequestPending && ctx.availableDisplayModes?.includes("inline")) {
    roomyFullscreen = false;
    modeRequestPending = true;
    app.requestDisplayMode({ mode: "inline" }).catch(error => {
      console.warn("The host couldn't switch to inline. Keeping the compact layout.", error);
    }).finally(() => { modeRequestPending = false; });
  }
}

function applyHostContext(context) {
  for (const axis of ["Height", "Width"]) {
    const limit = context?.containerDimensions?.[`max${axis}`];
    const variable = `--host-max-${axis.toLowerCase()}`;
    if (limit > 0) root.style.setProperty(variable, `${limit}px`);
    else root.style.removeProperty(variable);
  }
  if (app.getHostCapabilities()) syncViewport();
  const prefersDark = systemTheme.matches;
  const theme = context?.theme || (prefersDark ? "dark" : "light");
  applyDocumentTheme(theme);
  if (context?.styles?.variables) applyHostStyleVariables(context.styles.variables);
  if (context?.styles?.css?.fonts) applyHostFonts(context.styles.css.fonts);
  const dark = theme === "dark";
  if (dark !== state.dark) {
    state.dark = dark;
    if (mergeView) {
      for (const pane of [mergeView.a, mergeView.b, workspace?.editor].filter(Boolean)) {
        pane.dispatch({ effects: editorTheme.reconfigure(mergeTheme(dark)) });
      }
    }
  }
}

function teardown() {
  viewportObserver.disconnect();
  systemTheme.removeEventListener("change", syncTheme);
  stopCountdown();
  window.clearTimeout(loadHintTimer);
  destroyMerge();
}

async function start() {
  app.addEventListener("toolresult", (result) => {
    if (state.screen !== "loading") return;
    // A host can withhold a large result from the view (Cowork pushes at most 64 KiB), and a
    // remote server answers still_working when the preview outlasts the host's time limit.
    // Opening only reads the preview, so the view loads the review with its own call.
    const data = result?.structuredContent;
    if (!result?.isError && (!data || data.status === "still_working") && canCallTools()) {
      startNewReview();
      return;
    }
    handleOpenResult(parseResult(result));
  });
  app.addEventListener("toolcancelled", (params) => {
    if (state.screen !== "loading") return;
    const reason = params?.reason ? `: ${params.reason}` : ".";
    showError({ code: "cancelled", message: `Opening the upgrade review was cancelled${reason}` }, "open");
  });
  app.addEventListener("hostcontextchanged", syncTheme);
  systemTheme.addEventListener("change", syncTheme);
  app.onteardown = async () => {
    teardown();
    return {};
  };

  applyHostContext(undefined);
  render();
  try {
    await app.connect();
  } catch (exc) {
    showError({ code: "host_unavailable", message: `The view couldn't connect to the host: ${exc?.message || exc}` }, null);
    return;
  }
  applyHostContext(app.getHostContext());
  viewportObserver.observe(root);
  render();
  loadHintTimer = window.setTimeout(() => {
    if (state.screen === "loading") {
      state.loadHint = true;
      render();
    }
  }, LOAD_HINT_DELAY);
}

const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
function syncTheme() { applyHostContext(app.getHostContext()); }
start();
