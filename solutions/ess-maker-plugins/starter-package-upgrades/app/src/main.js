import {
  App,
  applyDocumentTheme,
  applyHostFonts,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";
import { defaultKeymap } from "@codemirror/commands";
import { yaml } from "@codemirror/lang-yaml";
import { defineLanguageFacet, Language, LanguageSupport, syntaxHighlighting } from "@codemirror/language";
import { MergeView, unifiedMergeView } from "@codemirror/merge";
import { Compartment, EditorState } from "@codemirror/state";
import { drawSelection, EditorView, highlightSpecialChars, keymap, lineNumbers } from "@codemirror/view";
import { classHighlighter } from "@lezer/highlight";
import { GFM, parser as markdownParser } from "@lezer/markdown";
import { projectDocument } from "./projection.js";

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
// Hosts such as Microsoft 365 Copilot never show an inline view taller than this.
const INLINE_MAX_HEIGHT = 640;
// Screens that need the room of full screen when the host offers it.
const ROOMY_SCREENS = ["review", "editor", "confirm"];
// Below this width the comparison shows one unified diff instead of two side-by-side panes.
const NARROW_WIDTH = 560;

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
  fromSummary: false,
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
let unifiedView = null;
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

function resolutionLabel(resolution, entry) {
  if (resolution === "KeepMaker") return "Your version";
  if (resolution === "TakeTemplate") return entry?.templateDeleted ? "Template version (removes it)" : "Template version";
  return resolution || "No version selected";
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
    reasonMessage: "A side-by-side view isn't available for this item. You can still keep your version or use the template version.",
  };
}

function loadView(data) {
  const documents = new Map((data.documents || []).map((doc) => [String(doc.selectionId).toLowerCase(), doc]));
  state.view = data;
  state.entries = (data.upgrade.conflicts || []).map((item) => {
    const doc = documents.get(String(item.selectionId).toLowerCase());
    return { ...item, ...(doc ? { ...doc, ...projectDocument(doc) } : fallbackEntry(item)) };
  });
  state.group = null;
  state.fromSummary = false;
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

async function confirmChoice(entry) {
  const choice = pendingChoice(entry);
  if (!choice) return;
  const changed = currentDecision(entry)?.resolution !== choice.resolution;
  state.decisions.set(entry.selectionId, choice);
  state.pendingChoices.delete(entry.selectionId);
  state.reviewError = null;
  const message = `${itemName(entry)}: ${resolutionLabel(choice.resolution, entry)} selected.`;
  if (state.fromSummary && state.review) {
    // A changed choice invalidates the reviewed summary, so check the choices again.
    if (changed) {
      state.review = null;
      await submitReview();
    } else {
      setScreen("confirm");
    }
    announce(message);
    return;
  }
  state.review = null;
  setScreen("review");
  announce(message);
}

function selectEntry(index, { focus = true, fromSummary = state.fromSummary } = {}) {
  state.index = index;
  state.fromSummary = fromSummary;
  state.group = componentGroup(state.entries[index]);
  setScreen("editor");
  if (focus) document.getElementById("detail-heading")?.focus();
}

function decisionsPayload() {
  return state.entries.map((entry) => {
    const decision = currentDecision(entry);
    return { selectionId: entry.selectionId, resolution: decision.resolution };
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
    setScreen("review");
    announce(parsed.error.message);
    return;
  }
  state.review = parsed.data;
  state.reviewError = null;
  state.expiresAt = Date.now() + Number(parsed.data.expiresInSeconds || 0) * 1000;
  state.reviewExpired = false;
  setScreen("confirm");
}

function applyAvailable() {
  return state.review?.applyAvailable === true;
}

async function applyUpgrade() {
  if (!applyAvailable() || !state.review?.reviewId || state.reviewExpired) return;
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

// ----- read-only comparison ---------------------------------------------------

function destroyMerge() {
  mergeView?.destroy();
  unifiedView?.destroy();
  mergeView = null;
  unifiedView = null;
}

function editorViews() {
  if (mergeView) return [mergeView.a, mergeView.b];
  return unifiedView ? [unifiedView] : [];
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
  ];
  const readOnly = (label) => [EditorState.readOnly.of(true), EditorView.editable.of(false), keymap.of(defaultKeymap),
    EditorView.contentAttributes.of({ tabindex: "0", role: "textbox", "aria-label": label, "aria-readonly": "true" })];
  if (root.hasAttribute("data-narrow")) {
    unifiedView = new EditorView({
      parent: host,
      state: EditorState.create({
        doc: entry.template ?? "",
        extensions: [
          ...shared,
          ...readOnly(`Changes from your version to the template version of ${name}. Read only.`),
          unifiedMergeView({
            original: entry.maker ?? "",
            mergeControls: false,
            gutter: true,
            highlightChanges: true,
            collapseUnchanged: { margin: 3, minSize: 6 },
          }),
        ],
      }),
    });
    return;
  }
  const source = (doc, label) => ({ doc, extensions: [...shared, ...readOnly(label)] });
  mergeView = new MergeView({
    a: source(entry.maker ?? "", `Your version of ${name}. Read only.`),
    b: source(entry.template ?? "", `Template version of ${name}. Read only.`),
    parent: host,
    highlightChanges: true,
    gutter: true,
    collapseUnchanged: { margin: 3, minSize: 6 },
  });
}

function enterReview() {
  setScreen("review");
  requestDisplayMode("fullscreen");
}

// ----- display mode -------------------------------------------------------------

let fullscreenRefused = false;
let modeRequestPending = false;

function isFullscreen() {
  return app.getHostContext()?.displayMode === "fullscreen";
}

function canFullscreen() {
  if (!app.getHostCapabilities() || fullscreenRefused) return false;
  const modes = app.getHostContext()?.availableDisplayModes;
  // Ask unless the host lists its modes without full screen; a refusal hides the option.
  return !Array.isArray(modes) || modes.includes("fullscreen");
}

async function requestDisplayMode(mode) {
  if (modeRequestPending || (mode === "fullscreen" ? isFullscreen() || !canFullscreen() : !isFullscreen())) return;
  modeRequestPending = true;
  try {
    const result = await app.requestDisplayMode({ mode });
    if (mode === "fullscreen" && result?.mode && result.mode !== "fullscreen") fullscreenRefused = true;
  } catch (error) {
    if (mode === "fullscreen") fullscreenRefused = true;
    console.warn(`The host didn't switch to ${mode}. Keeping the current layout.`, error);
  } finally {
    modeRequestPending = false;
    syncDisplayModeButton();
  }
}

function displayModeIcon(full) {
  return icon(full ? "M6 2v4H2m8-4v4h4m0 4h-4v4m-4 0v-4H2" : "M2 6V2h4m4 0h4v4m0 4v4h-4m-4 0H2v-4");
}

function syncDisplayModeButton() {
  const control = document.getElementById("display-mode");
  if (!control) return;
  const full = isFullscreen();
  control.hidden = !full && !canFullscreen();
  const label = full ? "Exit full screen" : "Full screen";
  control.setAttribute("aria-label", label);
  control.title = label;
  control.replaceChildren(displayModeIcon(full));
}

function displayModeButton() {
  return el("button", { class: "icon-button", id: "display-mode", type: "button", hidden: true, disabled: state.busy,
    onclick: () => requestDisplayMode(isFullscreen() ? "inline" : "fullscreen") });
}

// ----- rendering --------------------------------------------------------------

const SVG_NS = "http://www.w3.org/2000/svg";
const ICONS = {
  close: "M4 4l8 8M12 4l-8 8",
  back: "M13 8H3m4.5-4.5L3 8l4.5 4.5",
  chevron: "M6 3.5 10.5 8 6 12.5",
  check: "M3 8.5 6.5 12 13 4.5",
};

function icon(path) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "icon");
  const line = document.createElementNS(SVG_NS, "path");
  line.setAttribute("d", path);
  svg.append(line);
  return svg;
}

// Two package layers with an incoming arrow. Drawn here, so the bundle loads no image.
function illustration() {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 96 96");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "illustration");
  svg.innerHTML =
    '<defs><linearGradient id="update-arrow" x1="0" y1="0" x2="0" y2="1">' +
    '<stop offset="0" stop-color="#f59f45"/><stop offset=".55" stop-color="#e2487d"/><stop offset="1" stop-color="#7656ec"/>' +
    "</linearGradient></defs>" +
    '<path class="layer-left" d="M14 58 48 73v9L14 67Z"/><path class="layer-right" d="M48 73 82 58v9L48 82Z"/>' +
    '<path class="layer-face" d="M48 43 82 58 48 73 14 58Z"/>' +
    '<path class="layer-left" d="M14 36 48 51v7L14 43Z"/><path class="layer-right" d="M48 51 82 36v7L48 58Z"/>' +
    '<path class="layer-face top" d="M48 21 82 36 48 51 14 36Z"/>' +
    '<path class="arrow" stroke="url(#update-arrow)" d="M48 8v32M37 29l11 11 11-11"/>';
  return svg;
}

function heading(text) {
  return el("h1", { id: "screen-heading", tabindex: "-1" }, text);
}

function header(title) {
  return el(
    "header",
    { class: "header" },
    heading(title),
    el("div", { class: "header-actions" },
      displayModeButton(),
      el("button", { class: "icon-button", type: "button", "aria-label": "Close update dialog", title: "Close update dialog",
        disabled: state.busy, onclick: closePanel }, icon(ICONS.close))),
  );
}

function lead(text, id) {
  return el("p", { class: "lead", id }, text);
}

function closePanel() {
  state.collapsed = true;
  render();
  requestDisplayMode("inline");
}

function postponeUpdate() {
  loadView(state.view);
  state.refreshingStale = false;
  state.collapsed = true;
  setScreen("available");
  requestDisplayMode("inline");
}

function agentName() {
  return state.view?.target?.agentDisplayName || state.view?.target?.agentSchemaName || state.view?.upgrade?.packageId || "Agent";
}

function formatVersion(version) {
  return /^\d/.test(version) ? `v${version}` : version;
}

function versionText(upgrade, side) {
  const version = upgrade?.[`${side}Version`];
  if (version) return formatVersion(version);
  const revision = upgrade?.[`${side}Revision`];
  return revision ? `revision ${revision}` : "";
}

function targetVersion() {
  return versionText(state.review?.summary, "target") || versionText(state.view?.upgrade, "target");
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

function dialogBody(...content) {
  return el("div", { class: "dialog-body" }, illustration(), el("div", { class: "dialog-copy" }, content));
}

function updateInventory(upgrade, { expanded = false, setupTitle } = {}) {
  return [
    cleanItemsBlock(upgrade?.cleanItems, expanded),
    actionRequiredBlock(upgrade?.actionRequired, setupTitle),
  ];
}

function highlights(upgrade) {
  const clean = upgrade.cleanItems?.length || 0;
  const conflicts = upgrade.conflicts.length;
  const setup = upgrade.actionRequired?.length || 0;
  return [
    clean ? `${plural(clean, "change")} ${clean === 1 ? "applies" : "apply"} automatically.` : null,
    conflicts
      ? `${plural(conflicts, "change")} ${conflicts === 1 ? "conflicts" : "conflict"} with your customizations and ${conflicts === 1 ? "needs" : "need"} your choice.`
      : "No changes conflict with your customizations.",
    setup ? `${plural(setup, "item")} ${setup === 1 ? "needs" : "need"} setup after updating.` : null,
  ].filter(Boolean);
}

function renderAvailable() {
  const u = state.view.upgrade;
  const current = versionText(u, "current"), target = versionText(u, "target");
  let intro = "A starter package update is available for this agent.";
  if (target) intro = current ? `This agent is running ${current}. Here's what's new in ${target}.` : `Here's what's new in ${target}.`;
  return [
    header(target ? `${agentName()} ${target} is available` : `An update for ${agentName()} is available`),
    dialogBody(
      el("p", {}, intro),
      el("h2", {}, "Update highlights:"),
      el("ul", { class: "highlights" }, highlights(u).map((text) => el("li", {}, text))),
      updateInventory(u, { setupTitle: "Setup needed after updating" }),
    ),
    hostToolsNotice(),
    panelFooter(button("Next", () => u.conflicts.length ? setScreen("conflicts-found") : submitReview(),
      { kind: "primary", disabled: !canCallTools() })),
  ];
}

function renderConflictsFound() {
  const target = versionText(state.view.upgrade, "target");
  return [
    header("Review conflicts before updating"),
    dialogBody(
      el("p", {}, `Some changes${target ? ` in ${target}` : ""} conflict with your agent's customizations. ` +
        "Review each item and choose your version or the template version."),
      el("p", {}, "Your choices won't be saved if you leave before updating your agent."),
    ),
    panelFooter(button("Not now", postponeUpdate), button("Review conflicts", enterReview, { kind: "primary" })),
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

function fileList(error) {
  const files = error?.details?.files;
  const count = error?.details?.fileCount;
  if (!Array.isArray(files) || !files.length) return null;
  return el(
    "div",
    {},
    el("ul", { class: "mono" }, files.map((file) => el("li", {}, file))),
    typeof count === "number" && count > files.length
      ? el("p", { class: "small" }, `…and ${plural(count - files.length, "more file")}.`)
      : null,
  );
}

function errorReference(error) {
  const parts = [
    error?.code ? `Code: ${error.code}` : null,
    error?.details?.requestId ? `Request ID: ${error.details.requestId}` : null,
    error?.details?.correlationId ? `Correlation ID: ${error.details.correlationId}` : null,
  ].filter(Boolean);
  return parts.length ? el("p", { class: "small muted reference" }, parts.join(" · ")) : null;
}

function errorNotice(error, title) {
  return notice("danger", title, el("p", {}, error?.message || "Something went wrong."), fileList(error), errorReference(error));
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

function actionRequiredBlock(items, title = "Additional setup required") {
  if (!items?.length) return null;
  return notice(
    "warning",
    `${title} (${items.length})`,
    el("ul", {}, items.map((item) => el("li", {}, [item.displayName || item.schemaName, item.actionType, item.message].filter(Boolean).join(" · ") || itemName(item)))),
  );
}

function renderLoading() {
  const children = [heading("Loading the update"), el("p", { class: "loading" }, el("span", { class: "spinner", "aria-hidden": "true" }),
    state.refreshingStale
      ? "The previous preview expired. Nothing was applied. Loading the latest items…"
      : "Reading the update preview. Nothing is applied yet.")];
  if (state.loadHint) {
    children.push(
      el("p", { class: "muted" }, "The update is taking a while to arrive."),
      el("div", { class: "actions" }, button("Load the update here", startNewReview, { kind: "primary", disabled: !canCallTools() })),
    );
  }
  return children;
}

function renderEmpty() {
  return [
    header("Your agent is up to date"),
    dialogBody(el("p", {}, state.view?.message || "This agent already uses the latest starter package version.")),
    panelFooter(button("Close", closePanel, { kind: "primary" })),
  ];
}

function statusText(entry) {
  const resolution = currentDecision(entry)?.resolution;
  if (resolution === "KeepMaker") return "Your version selected";
  if (resolution === "TakeTemplate") return entry.templateDeleted ? "Template version selected · removes this item" : "Template version selected";
  return "No version selected";
}

function groupsOf() {
  const groups = new Map();
  state.entries.forEach((entry, index) => {
    const key = componentGroup(entry);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(index);
  });
  return groups;
}

function groupNav(groups, selected, onSelect, { counts = true } = {}) {
  return el("nav", { class: "groups", "aria-label": "Item types" }, [...groups].map(([key, indices], i) => {
    const done = indices.filter((index) => currentDecision(state.entries[index])?.resolution).length;
    return el("button", {
      type: "button", id: `group-${i}`, "aria-pressed": String(key === selected), disabled: state.busy,
      "aria-label": `${key}, ${done} of ${indices.length} decided`, onclick: () => onSelect(key),
    }, el("span", {}, key), counts ? el("span", { class: "group-count", "aria-hidden": "true" }, String(indices.length)) : null);
  }));
}

function conflictBrowser({ fromSummary = false } = {}) {
  const groups = groupsOf();
  const selected = groups.has(state.group) ? state.group : groups.keys().next().value;
  return el("div", { class: "conflict-browser" },
    groupNav(groups, selected, (key) => { state.group = key; render(); }),
    el("ul", { class: "component-rows", "aria-label": selected }, groups.get(selected).map((index) => {
      const entry = state.entries[index];
      return el("li", {}, el("button", { type: "button", id: `item-${index}`, disabled: state.busy,
        onclick: () => selectEntry(index, { fromSummary }) },
      el("span", { class: "row-text" }, el("span", { class: "row-title" }, itemName(entry)),
        el("span", { class: "row-status" }, statusText(entry))),
      icon(ICONS.chevron)));
    })));
}

function renderChoices(entry) {
  const choice = pendingChoice(entry);
  const options = [["KeepMaker", "Keep your version"], ["TakeTemplate", "Use template version"]];
  return el("div", { class: "choice-actions", role: "group", "aria-label": `Version to use for ${itemName(entry)}` },
    options.map(([resolution, label]) => {
      const pressed = choice?.resolution === resolution;
      return el("button", {
        class: "chip", type: "button", id: `pick-${resolution}`, "aria-pressed": String(pressed), disabled: state.busy,
        onclick: () => { state.pendingChoices.set(entry.selectionId, { resolution }); render(); },
      }, pressed ? icon(ICONS.check) : null, label);
    }));
}

function renderEditor(entry) {
  const hasTemplate = entry.template != null || entry.templateDeleted;
  if (entry.maker == null || !hasTemplate) return null;
  const target = versionText(state.view.upgrade, "target");
  const templateLabel = [entry.templateDeleted ? "Template version (removed)" : "Template version", target].filter(Boolean).join(" · ");
  const unified = root.hasAttribute("data-narrow");
  const host = el("div", { class: "merge-host", id: "merge-host" });
  const headers = unified
    ? el("div", { class: "pane-headers" }, el("div", { class: "pane-header legend" },
      el("span", { class: "legend-removed" }, "Your version"), el("span", { class: "legend-added" }, templateLabel)))
    : el("div", { class: "pane-headers", "aria-hidden": "true" },
      el("div", { class: "pane-header" }, "Your version"), el("div", { class: "pane-header" }, templateLabel));
  return { node: el("div", { class: unified ? "merge-editor unified" : "merge-editor" }, headers, host), host };
}

function leaveComparison(group) {
  const entry = state.entries[state.index];
  state.pendingChoices.delete(entry.selectionId);
  if (group) state.group = group;
  setScreen(state.fromSummary && state.review ? "confirm" : "review");
}

function renderDetail(entry) {
  const children = [
    el("div", { class: "detail-header" },
      el("button", { class: "icon-button", type: "button", id: "back-to-list", "aria-label": "Back to the list",
        title: "Back to the list", disabled: state.busy, onclick: () => leaveComparison() }, icon(ICONS.back)),
      el("h2", { id: "detail-heading", tabindex: "-1" }, itemName(entry)),
      renderChoices(entry)),
  ];
  if (entry.message) children.push(el("p", { class: "small muted" }, entry.message));
  if (entry.templateDeleted) {
    children.push(notice("warning", "The template removes this item", el("p", {}, "Using the template version deletes it from your agent, including anything nested under it.")));
  }
  if (entry.maker == null || (entry.template == null && !entry.templateDeleted)) {
    children.push(
      notice(
        "info",
        "Side-by-side view not available",
        el("p", {}, entry.reasonMessage || "This item can't be shown side by side. You can still keep your version or use the template version."),
      ),
    );
  }
  const editor = renderEditor(entry);
  if (editor) children.push(editor.node);
  return { node: el("section", { class: "detail", "aria-labelledby": "detail-heading" }, children), host: editor?.host };
}

function renderComparison() {
  const entry = state.entries[state.index];
  const detail = renderDetail(entry);
  const rail = el("aside", { class: "component-rail", "aria-label": "Upgrade components" },
    groupNav(groupsOf(), componentGroup(entry), (key) => leaveComparison(key), { counts: false }),
    el("div", { class: "component-picker" }, el("label", { for: "pick-component" }, "Component"),
      el("select", { id: "pick-component", disabled: state.busy, onchange: (e) => selectEntry(e.target.selectedIndex, { focus: false }) },
        state.entries.map((item, i) => el("option", { selected: i === state.index }, `${itemName(item)} · ${statusText(item)}`)))));
  return { children: [
    header("Review conflicts before updating"),
    lead("Compare both versions, then choose which to use."),
    el("div", { class: "layout" }, rail, detail.node),
    panelFooter(button("Cancel", () => leaveComparison()),
      button("Confirm choice", () => confirmChoice(entry), { kind: "primary", disabled: !pendingChoice(entry) })),
  ], host: detail.host };
}

function renderReview() {
  const upgrade = state.view.upgrade;
  const total = state.entries.length;
  const decided = decidedCount();
  const children = [
    header(total ? "Review conflicts" : "Review the updated preview"),
    state.refreshingStale
      ? notice("info", "The preview has changed", el("p", {}, "Nothing was applied. Review the latest items below. Previous choices haven't been carried over."))
      : null,
    lead(total ? "Select an item to compare versions and choose what to use. Your agent won't change until you apply the update."
      : "No conflicts were found. Review the changes before updating your draft."),
    hostToolsNotice(),
  ];
  const reviewError = state.reviewError;
  if (reviewError) {
    children.push(errorNotice(reviewError, "These choices couldn't be checked"));
    if (NEW_REVIEW_CODES.has(reviewError.code)) {
      children.push(el("div", { class: "actions" }, button("Start a new review", startNewReview, { kind: "primary" })));
    }
  }
  if (total) children.push(conflictBrowser());
  if (!total || state.refreshingStale) children.push(...updateInventory(upgrade, { expanded: true, setupTitle: "Setup needed after updating" }));
  children.push(panelFooter(
    total ? el("span", { id: "decision-progress", class: "visually-hidden" }, `${decided} of ${total} decided`) : null,
    button("Cancel", postponeUpdate),
    button("Review changes", submitReview, { kind: "primary", disabled: decided < total || !canCallTools(),
      describedBy: total ? "decision-progress" : undefined })));
  return children;
}

function renderConfirm() {
  const summary = state.review?.summary || {};
  const live = applyAvailable();
  const expired = live && (state.reviewExpired || remainingSeconds() === 0);
  const conflicts = state.entries.length > 0;
  const target = targetVersion();
  const children = [];
  if (conflicts) {
    children.push(
      header("Review conflicts"),
      lead("Review your selections. Select any item to change your choice before continuing."),
      conflictBrowser({ fromSummary: true }),
      updateInventory(summary),
    );
  } else {
    children.push(
      header("Ready to update your agent"),
      dialogBody(
        el("p", {}, `No conflicts were found between ${target || "this update"} and your agent's customizations. Your customizations will be preserved.`),
        el("p", {}, "Updating changes your agent's draft in Copilot Studio. It doesn't publish the agent."),
        updateInventory(summary),
      ),
    );
  }
  if (!live) {
    children.push(notice("info", "Updating from here isn't available yet",
      el("p", { id: "apply-unavailable" }, "Your choices aren't saved, and nothing in your agent has changed.")));
  } else if (expired) {
    children.push(notice("warning", "This confirmation expired", el("p", {}, "Review your choices again to get a fresh confirmation.")));
  }
  children.push(panelFooter(
    live && !expired
      ? el("p", { class: "small muted countdown" }, "This confirmation expires in ", el("span", { id: "countdown" }, formatRemaining(remainingSeconds())), ".")
      : null,
    button(conflicts ? "Cancel" : "Not now", postponeUpdate),
    expired
      ? button("Review again", submitReview, { kind: "primary", id: "review-again", disabled: !canCallTools() })
      : button("Update agent", applyUpgrade, { kind: "primary", id: "apply-upgrade", disabled: !live || !canCallTools(),
        describedBy: live ? undefined : "apply-unavailable" }),
  ));
  return children;
}

const PROGRESS_STEPS = ["Update prepared", "Applying changes to your agent", "Finishing the update"];
const STEP_STATUS = { done: "done", active: "in progress", waiting: "not started" };

function progressSteps(finished) {
  return el("ol", { class: "progress-steps", "aria-label": "Update progress" }, PROGRESS_STEPS.map((label, i) => {
    const status = finished || i === 0 ? "done" : i === 1 ? "active" : "waiting";
    return el("li", { "data-status": status },
      el("span", { class: "step-mark", "aria-hidden": "true" }, status === "done" ? icon(ICONS.check) : null),
      el("span", {}, label, el("span", { class: "visually-hidden" }, ` (${STEP_STATUS[status]})`)));
  }));
}

function renderApplying() {
  const target = targetVersion();
  return [
    header(`Updating ${agentName()}${target ? ` to ${target}` : ""}`),
    dialogBody(
      el("p", {}, "You can close this dialog while the update runs. Don't edit or publish this agent until it finishes."),
      el("h2", {}, "Progress steps:"),
      progressSteps(false),
    ),
    panelFooter(button("Close", closePanel, { kind: "primary" })),
  ];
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
    const target = targetVersion() || (result.targetRevision ? `revision ${result.targetRevision}` : "");
    const setupSteps = new Set((result.actionRequired || []).map((item) => item.message || `Finish setting up ${itemName(item)}.`));
    const nextSteps = (result.nextSteps || []).filter((step) => !setupSteps.has(step));
    children.push(
      header(`${agentName()} updated${target ? ` to ${target}` : ""}`),
      dialogBody(
        el("p", {}, result.message || "Your agent's draft is on the reviewed version."),
        el("h2", {}, "Progress steps:"),
        progressSteps(true),
        actionRequiredBlock(result.actionRequired),
        nextSteps.length ? [el("h2", {}, "Next steps"), el("ol", {}, nextSteps.map((step) => el("li", {}, step)))] : null,
      ),
      itemChecksBlock(result),
      panelFooter(button("Close", closePanel, { kind: "primary" })),
    );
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
    panelFooter(button("Start a new review", startNewReview, { kind: "primary", id: "new-review", disabled: !canCallTools() })),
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
  const external = EXTERNAL_ACTION_CODES.has(error.code);
  const retry = !external && (NEW_REVIEW_CODES.has(error.code) || error.retryable || (context === "open" && !error.httpStatus));
  const back = !external && context === "apply" && !NEW_REVIEW_CODES.has(error.code) && state.view;
  return [
    header(context === "apply" ? "Update couldn't be completed" : "Update couldn't be loaded"),
    dialogBody(el("p", { role: "alert" }, error.message || "Something went wrong."), fileList(error), errorReference(error)),
    hostToolsNotice(),
    panelFooter(
      back ? button("Back to choices", () => setScreen("review"), { id: "back-to-choices" }) : null,
      button("Close", closePanel, { kind: retry ? "" : "primary", id: "close-error" }),
      retry ? button("Try again", startNewReview, { kind: "primary", id: "new-review", disabled: !canCallTools() }) : null,
    ),
  ];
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
  updateLayoutFlags();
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
    case "editor": {
      const review = renderComparison();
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
  root.toggleAttribute("data-wide", !state.collapsed &&
    (["review", "editor"].includes(state.screen) || (state.screen === "confirm" && state.entries.length > 0)));
  if (railScroll) root.querySelector(".component-rail")?.scrollTo(0, railScroll);
  root.setAttribute("aria-busy", state.busy ? "true" : "false");
  if (host) mountMerge(host, state.entries[state.index]);
  syncDisplayModeButton();
  if (app.getHostCapabilities()) syncViewport();
  if (state.screen === "confirm" && applyAvailable() && !state.reviewExpired && countdownTimer === null) startCountdown();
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
let openHeight = 0;
const viewportObserver = new ResizeObserver(syncViewport);

// Returns whether the narrow flag changed, which switches the comparison between split and unified diffs.
function updateLayoutFlags() {
  const rect = root.getBoundingClientRect();
  const width = rect.width || window.innerWidth;
  const height = rect.height || window.innerHeight;
  root.toggleAttribute("data-compact", width <= 720 || height <= 480);
  const narrow = width <= NARROW_WIDTH;
  const changed = narrow !== root.hasAttribute("data-narrow");
  root.toggleAttribute("data-narrow", narrow);
  return changed;
}

function syncViewport() {
  const { width, height } = root.getBoundingClientRect();
  if (!width || !height) return;
  const ctx = app.getHostContext();
  const fullscreen = ctx?.displayMode === "fullscreen";
  if (updateLayoutFlags() && state.screen === "editor" && !state.collapsed) queueMicrotask(render);
  const compact = root.hasAttribute("data-compact");

  // Report the offered inline budget, but lay out against the actual iframe even if the host grants less.
  const budget = ctx?.containerDimensions?.maxHeight;
  const opening = !state.collapsed && renderedScreen !== screenKey() &&
    (renderedScreen === "collapsed" || renderedScreen === "loading");
  let preferred = height;
  if (!state.collapsed && budget > 0) preferred = budget;
  else if (opening && !ctx?.containerDimensions?.height) preferred = Math.max(height, openHeight, root.scrollHeight);
  if (!fullscreen && !(budget > 0)) preferred = Math.min(preferred, INLINE_MAX_HEIGHT);
  const size = { width: Math.ceil(width), height: Math.ceil(preferred) };
  const key = `${size.width}:${Math.ceil(height)}:${budget}:${state.collapsed}`;
  if (key !== lastSize || (opening && preferred > height)) {
    lastSize = key;
    app.sendSizeChanged(size).catch(error => console.warn("Couldn't report update panel size.", error));
  }
  if (!state.collapsed) openHeight = height;
  if (!fullscreen || state.collapsed || !ROOMY_SCREENS.includes(state.screen)) {
    roomyFullscreen = false;
  } else if (width > 752 && height > 512) {
    roomyFullscreen = true;
  } else if (compact && roomyFullscreen && !modeRequestPending && ctx.availableDisplayModes?.includes("inline")) {
    roomyFullscreen = false;
    requestDisplayMode("inline");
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
  root.dataset.displayMode = context?.displayMode || "inline";
  syncDisplayModeButton();
  const prefersDark = systemTheme.matches;
  const theme = context?.theme || (prefersDark ? "dark" : "light");
  applyDocumentTheme(theme);
  if (context?.styles?.variables) applyHostStyleVariables(context.styles.variables);
  if (context?.styles?.css?.fonts) applyHostFonts(context.styles.css.fonts);
  const dark = theme === "dark";
  if (dark !== state.dark) {
    state.dark = dark;
    for (const view of editorViews()) view.dispatch({ effects: editorTheme.reconfigure(mergeTheme(dark)) });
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
