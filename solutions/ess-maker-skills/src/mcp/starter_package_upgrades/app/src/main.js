import {
  App,
  applyDocumentTheme,
  applyHostFonts,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";
import { defaultKeymap, history, historyKeymap } from "@codemirror/commands";
import { yaml } from "@codemirror/lang-yaml";
import { defineLanguageFacet, Language, LanguageSupport, syntaxHighlighting } from "@codemirror/language";
import { MergeView } from "@codemirror/merge";
import { EditorState } from "@codemirror/state";
import { drawSelection, EditorView, highlightSpecialChars, keymap, lineNumbers } from "@codemirror/view";
import { classHighlighter } from "@lezer/highlight";
import { GFM, parser as markdownParser } from "@lezer/markdown";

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
  "target_changed",
  "agent_unavailable",
  "session_unavailable",
  "apply_invalid",
  "upgrade_unavailable",
]);

// Apply failures that happen before or instead of a write. Anything else is treated as uncertain.
const NOT_APPLIED_CODES = new Set([
  ...NEW_REVIEW_CODES,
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
  "permission_denied",
  "apply_rejected",
  "connection_failed",
  "setup_required",
]);

const UNCERTAIN_STATUSES = new Set(["unknown", "unconfirmed", "lost"]);

const KIND_LABELS = {
  topic: "Topic",
  instructions: "Instructions",
  connectionReference: "Connection reference",
  environmentVariable: "Environment variable",
  component: "Component",
};

const CONFLICT_LABELS = {
  BothModified: "Changed in both",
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
  index: 0,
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
  busy: false,
  dark: false,
};

const root = document.getElementById("app");
const announcer = document.getElementById("announcer");
const app = new App({ name: "Starter package upgrade review", version: "1.0.0" }, {}, { autoResize: true });

let mergeView = null;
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
  try {
    const result = await app.callServerTool({ name, arguments: args }, { timeout });
    return parseResult(result);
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
}

function setBusy(busy) {
  state.busy = busy;
  root.setAttribute("aria-busy", busy ? "true" : "false");
  if (busy) {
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
    templateDeleted: false,
    customAllowed: false,
    reasonMessage: "A side-by-side view isn't available for this item.",
  };
}

function loadView(data) {
  const documents = new Map((data.documents || []).map((doc) => [String(doc.selectionId).toLowerCase(), doc]));
  state.view = data;
  state.entries = (data.upgrade.conflicts || []).map(
    (item) => documents.get(String(item.selectionId).toLowerCase()) || fallbackEntry(item),
  );
  state.decisions = new Map();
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
  if (!data?.upgrade || !Array.isArray(data.documents) || typeof data.sessionId !== "string") {
    showError({ code: "unexpected_result", message: "The upgrade preview had an unexpected shape." }, "open");
    return;
  }
  loadView(data);
  setScreen(data.upgrade.updateAvailable ? "review" : "empty");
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

function setDecision(entry, resolution) {
  const previous = currentDecision(entry) || {};
  const next = { ...previous, resolution };
  if (resolution === "UseCustom" && typeof next.customText !== "string") next.customText = entry.maker ?? "";
  state.decisions.set(entry.selectionId, next);
  state.review = null;
  state.reviewError = null;
  render();
  announce(`${itemName(entry)}: ${resolutionLabel(resolution, entry)}.`);
}

function selectEntry(index) {
  state.index = index;
  render();
  document.getElementById("detail-heading")?.focus();
}

function nextUndecided() {
  const count = state.entries.length;
  for (let step = 1; step <= count; step += 1) {
    const index = (state.index + step) % count;
    if (!currentDecision(state.entries[index])?.resolution) {
      selectEntry(index);
      return;
    }
  }
}

function decisionsPayload() {
  return state.entries.map((entry) => {
    const decision = currentDecision(entry);
    const item = { selectionId: entry.selectionId, resolution: decision.resolution };
    if (decision.resolution === "UseCustom") item.mergedText = decision.customText ?? "";
    return item;
  });
}

// ----- tool actions ----------------------------------------------------------

async function startNewReview() {
  state.error = null;
  state.loadHint = false;
  window.clearTimeout(loadHintTimer);
  setScreen("loading");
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
    if (index >= 0) state.index = index;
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

async function applyUpgrade() {
  if (!state.review || state.reviewExpired) return;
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

function renderRevertControl() {
  const label = "Copy the template's version of this change into the merged result";
  const control = el("button", { type: "button", class: "revert-btn", title: label, "aria-label": label }, "←");
  // The merge view only reacts to mousedown; forward keyboard activation to it.
  control.addEventListener("click", (event) => {
    if (event.detail === 0) control.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
  });
  return control;
}

function mountMerge(host, entry) {
  const decision = currentDecision(entry);
  const custom = decision?.resolution === "UseCustom";
  const name = itemName(entry);
  const shared = [
    lineNumbers(),
    highlightSpecialChars(),
    drawSelection(),
    syntaxHighlighting(classHighlighter),
    languageFor(entry),
    EditorView.lineWrapping,
    EditorView.theme({}, { dark: state.dark }),
  ];
  const left = [
    ...shared,
    EditorState.readOnly.of(!custom),
    EditorView.contentAttributes.of(
      custom
        ? { "aria-label": `Merged result for ${name}. Editable.` }
        : { "aria-label": `Your agent's version of ${name}. Read only.`, "aria-readonly": "true" },
    ),
  ];
  if (custom) {
    left.push(
      history(),
      keymap.of([...defaultKeymap, ...historyKeymap]),
      EditorView.updateListener.of((update) => {
        if (!update.docChanged) return;
        const current = currentDecision(entry);
        if (current) current.customText = update.state.doc.toString();
        state.review = null;
      }),
    );
  } else {
    left.push(keymap.of(defaultKeymap));
  }
  const right = [
    ...shared,
    EditorState.readOnly.of(true),
    keymap.of(defaultKeymap),
    EditorView.contentAttributes.of({
      "aria-label": entry.templateDeleted
        ? `The template removes ${name}. Read only.`
        : `Incoming template version of ${name}. Read only.`,
      "aria-readonly": "true",
    }),
  ];
  const config = {
    a: { doc: custom ? (decision.customText ?? "") : (entry.maker ?? ""), extensions: left },
    b: { doc: entry.templateDeleted ? "" : (entry.template ?? ""), extensions: right },
    parent: host,
    highlightChanges: true,
    gutter: true,
  };
  if (custom) {
    config.revertControls = "b-to-a";
    config.renderRevertControl = renderRevertControl;
  } else {
    config.collapseUnchanged = { margin: 3, minSize: 6 };
  }
  mergeView = new MergeView(config);
}

function replaceMerged(text, message) {
  if (!mergeView) return;
  const view = mergeView.a;
  view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: text } });
  announce(message);
}

// ----- rendering --------------------------------------------------------------

function heading(text) {
  return el("h1", { id: "screen-heading", tabindex: "-1" }, text);
}

function header(title) {
  const upgrade = state.view?.upgrade;
  const target = state.view?.target;
  return el(
    "header",
    { class: "header" },
    heading(title),
    upgrade
      ? el(
          "div",
          { class: "header-meta muted small" },
          target?.agentSchemaName ? el("span", {}, "Agent ", el("span", { class: "mono" }, target.agentSchemaName)) : null,
          el(
            "span",
            { class: "versions", "aria-label": `From ${upgrade.currentVersion ?? "unknown"} to ${upgrade.targetVersion ?? "unknown"}` },
            `${upgrade.currentVersion ?? "?"} → ${upgrade.targetVersion ?? "?"}`,
          ),
        )
      : null,
  );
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
      { label: "Type", value: (item) => item.componentKind || item.category || "" },
    ]),
  );
}

function actionRequiredBlock(items) {
  if (!items?.length) return null;
  return notice(
    "warning",
    `After the upgrade (${items.length})`,
    el("ul", {}, items.map((item) => el("li", {}, item.message || `Finish setting up ${itemName(item)}.`))),
  );
}

function renderLoading() {
  const children = [heading("Loading the upgrade review"), el("p", { class: "loading" }, "Reading the upgrade preview. Nothing is applied yet.")];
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

function renderChoices(entry, index) {
  const decision = currentDecision(entry);
  const refused = entry.maker == null;
  const options = ["KeepMaker", "TakeTemplate"];
  if (entry.customAllowed && !refused) options.push("UseCustom");
  const descriptions = {
    KeepMaker: "Keep your current version. The template's change is skipped.",
    TakeTemplate: entry.templateDeleted
      ? "Remove this item, as the template does. Anything nested under it is removed too."
      : "Replace your version with the template's.",
    UseCustom: "Combine both: edit the merged result on the left, then review.",
  };
  return el(
    "fieldset",
    {},
    el("legend", {}, "Choose a resolution"),
    el(
      "div",
      { class: "choices" },
      options.map((resolution) => {
        const id = `res-${index}-${resolution}`;
        return el(
          "label",
          { class: "choice", for: id },
          el("input", {
            type: "radio",
            id,
            name: `resolution-${index}`,
            value: resolution,
            checked: decision?.resolution === resolution,
            disabled: state.busy,
            onchange: () => setDecision(entry, resolution),
          }),
          el(
            "span",
            { class: "choice-text" },
            el("strong", {}, resolutionLabel(resolution, entry)),
            el("span", { class: "small muted" }, descriptions[resolution]),
          ),
        );
      }),
    ),
  );
}

function renderEditor(entry) {
  const decision = currentDecision(entry);
  const custom = decision?.resolution === "UseCustom";
  const hasTemplate = entry.template != null || entry.templateDeleted;
  if (entry.maker == null || !hasTemplate) return null;
  const host = el("div", { class: "merge-host", id: "merge-host" });
  const parts = [
    el(
      "div",
      { class: "pane-headers", "aria-hidden": "true" },
      el("div", { class: "pane-header" }, custom ? "Merged result (editable)" : "Your agent"),
      el("div", { class: "pane-header" }, entry.templateDeleted ? "Incoming template (removed)" : "Incoming template"),
    ),
    host,
  ];
  if (custom) {
    parts.push(
      el(
        "div",
        { class: "editor-tools" },
        el("span", { class: "small muted" }, "Use ← between the panes to copy a template change into the merged result."),
        el("span", { class: "spacer" }),
        button("Reset to your version", () => replaceMerged(entry.maker ?? "", "Merged result reset to your version.")),
        entry.template != null
          ? button("Start from the template", () => replaceMerged(entry.template, "Merged result replaced with the template's version."))
          : null,
      ),
    );
  }
  return { node: el("div", {}, parts), host };
}

function renderDetail(entry, index) {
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
  children.push(renderChoices(entry, index));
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
    header("Review the starter package upgrade"),
    el(
      "div",
      { class: "summary" },
      el("div", { class: "summary-card" }, el("strong", {}, String(upgrade.cleanItems?.length || 0)), "Automatic changes"),
      el("div", { class: "summary-card" }, el("strong", {}, String(total)), "Conflicts to decide"),
      el("div", { class: "summary-card" }, el("strong", {}, String(upgrade.actionRequired?.length || 0)), "Follow-up steps"),
    ),
    hostToolsNotice(),
  ];
  const reviewError = state.reviewError;
  if (reviewError && reviewError.details?.selectionId === undefined) {
    children.push(errorNotice(reviewError, "These choices couldn't be staged"));
    if (NEW_REVIEW_CODES.has(reviewError.code)) {
      children.push(el("div", { class: "actions" }, button("Start a new review", startNewReview, { kind: "primary" })));
    }
  }
  let host = null;
  if (total) {
    const detail = renderDetail(state.entries[state.index], state.index);
    host = detail.host;
    children.push(el("div", { class: "layout" }, renderConflictList(), detail.node));
  } else {
    children.push(notice("info", null, el("p", {}, "There are no conflicts. The automatic changes below are all that will change.")));
  }
  children.push(cleanItemsBlock(upgrade.cleanItems, !total), actionRequiredBlock(upgrade.actionRequired));
  const progressId = "decision-progress";
  children.push(
    el(
      "div",
      { class: "actions footer" },
      total ? el("span", { id: progressId, class: "small muted" }, `${decided} of ${total} decided`) : null,
      el("span", { class: "spacer" }),
      total && decided < total ? button("Next undecided", nextUndecided, { id: "next-undecided" }) : null,
      button("Review choices", submitReview, {
        kind: "primary",
        id: "review-choices",
        disabled: decided < total || !canCallTools(),
        describedBy: total ? progressId : undefined,
      }),
    ),
  );
  return { children, host };
}

function renderConfirm() {
  const review = state.review;
  const summary = review?.summary || {};
  const entriesById = new Map(state.entries.map((entry) => [entry.selectionId, entry]));
  const expired = state.reviewExpired || remainingSeconds() === 0;
  const children = [
    header("Confirm the upgrade"),
    el(
      "p",
      {},
      `Apply the starter package upgrade from ${summary.currentVersion ?? "?"} to ${summary.targetVersion ?? "?"} with these choices?`,
    ),
    notice(
      "info",
      null,
      el(
        "ul",
        {},
        el("li", {}, "Only the agent's draft in Copilot Studio changes. Nothing is published."),
        el("li", {}, "The upgrade is sent once. If its result can't be confirmed, it won't be sent again."),
        el("li", {}, "Applying stops if your local workspace has unsaved changes."),
      ),
    ),
  ];
  if (summary.conflicts?.length) {
    children.push(
      el("h2", {}, `Your choices (${summary.conflicts.length})`),
      itemTable(summary.conflicts, [
        { label: "Item", value: (item) => itemName(item) },
        { label: "Type", value: (item) => kindLabel(item.kind) },
        { label: "Choice", value: (item) => resolutionLabel(item.resolution, entriesById.get(item.selectionId) || item) },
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
      button("Back to choices", () => setScreen("review"), { id: "back-to-choices" }),
      el("span", { class: "spacer" }),
      expired
        ? button("Review again", submitReview, { kind: "primary", id: "review-again", disabled: !canCallTools() })
        : button("Apply upgrade", applyUpgrade, { kind: "primary", id: "apply-upgrade", disabled: !canCallTools() }),
    ),
  );
  return children;
}

function renderApplying() {
  return [
    header("Applying the upgrade"),
    el("p", { class: "loading" }, "Sending the upgrade once and reading back the result. This can take a few minutes."),
    el("p", { class: "muted" }, "Keep this view open. The upgrade won't be sent again automatically."),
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
    children.push(header("Upgrade applied"), notice("success", null, el("p", {}, result.message || "The upgrade was applied.")));
    if (result.nextSteps?.length) {
      children.push(el("h2", {}, "Next steps"), el("ol", {}, result.nextSteps.map((step) => el("li", {}, step))));
    }
    children.push(itemChecksBlock(result));
    return children;
  }
  if (UNCERTAIN_STATUSES.has(status)) {
    children.push(
      header("Upgrade result not confirmed"),
      notice(
        "danger",
        "Don't apply this upgrade again",
        el("p", {}, result.message || "The upgrade result couldn't be confirmed."),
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
  if (context === "apply" && !NEW_REVIEW_CODES.has(error.code) && state.view) {
    actions.push(button("Back to choices", () => setScreen("review"), { id: "back-to-choices" }));
  }
  if (context === "open" || NEW_REVIEW_CODES.has(error.code) || !state.view) {
    actions.push(
      button(context === "open" ? "Try again" : "Start a new review", startNewReview, {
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
  return state.screen === "result" ? `result:${state.result?.status}` : state.screen;
}

function render() {
  const hadFocus = root.contains(document.activeElement);
  const focusId = hadFocus ? document.activeElement?.id : null;
  const screenChanged = renderedScreen !== screenKey();
  destroyMerge();
  let children;
  let host = null;
  switch (state.screen) {
    case "empty":
      children = renderEmpty();
      break;
    case "review": {
      const review = renderReview();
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
  root.setAttribute("aria-busy", state.busy ? "true" : "false");
  if (host) mountMerge(host, state.entries[state.index]);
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

function applyHostContext(context) {
  const prefersDark = window.matchMedia?.("(prefers-color-scheme: dark)").matches;
  const theme = context?.theme || (prefersDark ? "dark" : "light");
  applyDocumentTheme(theme);
  if (context?.styles?.variables) applyHostStyleVariables(context.styles.variables);
  if (context?.styles?.css?.fonts) applyHostFonts(context.styles.css.fonts);
  const dark = theme === "dark";
  if (dark !== state.dark) {
    state.dark = dark;
    if (state.screen === "review") render();
  }
}

function teardown() {
  stopCountdown();
  window.clearTimeout(loadHintTimer);
  destroyMerge();
}

async function start() {
  app.addEventListener("toolresult", (result) => {
    if (state.screen === "loading") handleOpenResult(parseResult(result));
  });
  app.addEventListener("toolcancelled", (params) => {
    if (state.screen !== "loading") return;
    const reason = params?.reason ? `: ${params.reason}` : ".";
    showError({ code: "cancelled", message: `Opening the upgrade review was cancelled${reason}` }, "open");
  });
  app.addEventListener("hostcontextchanged", () => applyHostContext(app.getHostContext()));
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
  render();
  loadHintTimer = window.setTimeout(() => {
    if (state.screen === "loading") {
      state.loadHint = true;
      render();
    }
  }, LOAD_HINT_DELAY);
}

start();
