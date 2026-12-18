import { Component, createContext, lazy, Suspense, useCallback, useContext, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type ErrorInfo, type ReactNode } from "react";
import {
  Accordion, AccordionHeader, AccordionItem, AccordionPanel, Button, Checkbox, FluentProvider,
  Label, makeStyles, mergeClasses, MessageBar, MessageBarActions, MessageBarBody, MessageBarTitle, Select, Spinner,
  Table, TableBody, TableCell, TableHeader, TableHeaderCell, TableRow, Text, tokens,
} from "@fluentui/react-components";
import { m365DarkTheme, m365LightTheme } from "@fluentui-copilot/tokens";
import {
  ArrowLeft20Regular, ArrowRight20Regular, Checkmark16Regular, ChevronRight20Regular, Dismiss20Regular,
  FullScreenMaximize20Regular, FullScreenMinimize20Regular, Sparkle16Regular,
} from "@fluentui/react-icons";
import type { HostController } from "../host/controller";
import { IN_FLIGHT_STATUSES, NEW_REVIEW_CODES, UNCERTAIN_STATUSES } from "../model/codes";
import { ERROR_MESSAGES, ERROR_TITLES, errorMessage, errorRecovery } from "../model/constants";
import { componentGroup, entryName, itemName, soleSetting, type ReviewStore } from "../model/store";
import type { Item, ItemCheck, Resolution, ReviewState, Suggestion, Upgrade, UpgradeError, UpgradeResult } from "../model/types";
import { useAppStyles } from "../styles";

const MergeEditor = lazy(() => import("./MergeEditor").then(module => ({ default: module.MergeEditor })));
const CustomMergeEditor = lazy(() => import("./MergeEditor").then(module => ({ default: module.CustomMergeEditor })));

class ComparisonBoundary extends Component<{ children: ReactNode; onError?: () => void }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(ERROR_MESSAGES.comparison_failed, error, info);
    this.props.onError?.();
  }
  render() {
    return this.state.failed
      ? <Notice tone="warning" title={ERROR_TITLES.comparison}>
          <p>{ERROR_MESSAGES.comparison_failed}</p>
        </Notice>
      : this.props.children;
  }
}

type Props = { state: ReviewState; store: ReviewStore; host: HostController };
type ActionProps = {
  children: ReactNode; onClick: () => void; primary?: boolean; danger?: boolean;
  id?: string; disabled?: boolean; describedBy?: string;
};
const StoreContext = createContext<ReviewStore | null>(null);
const useReviewStyles = makeStyles({
  selected: {
    backgroundColor: tokens.colorNeutralBackground1Selected,
    color: tokens.colorNeutralForeground1,
    fontWeight: tokens.fontWeightSemibold,
  },
  danger: {
    backgroundColor: tokens.colorPaletteRedBackground3,
    color: tokens.colorNeutralForegroundStaticInverted,
    ":hover": { backgroundColor: tokens.colorPaletteRedBackground2 },
  },
  accordion: {
    border: `1px solid ${tokens.colorNeutralStroke2}`,
    borderRadius: tokens.borderRadiusMedium,
  },
});
const reviewTheme = (theme: typeof m365LightTheme) => ({
  ...theme,
  colorBrandBackground: theme.colorNeutralForeground1,
  colorBrandBackgroundHover: theme.colorNeutralForeground2,
  colorBrandBackgroundPressed: theme.colorNeutralForeground3,
  colorNeutralForegroundOnBrand: theme.colorNeutralBackground1,
});
const lightTheme = reviewTheme(m365LightTheme);
const darkTheme = reviewTheme(m365DarkTheme);

function Action({ children, onClick, primary, danger, id, disabled, describedBy }: ActionProps) {
  const store = useContext(StoreContext);
  const styles = useReviewStyles();
  return <Button id={id} type="button" className={mergeClasses("btn", danger && !disabled && styles.danger)}
    appearance={primary || danger ? "primary" : "secondary"} disabled={disabled} aria-describedby={describedBy}
    onClick={event => {
      onClick();
      if (store?.getSnapshot().busy && document.activeElement === event.currentTarget) {
        document.getElementById("screen-heading")?.focus({ preventScroll: true });
      }
    }}>
    {children}
  </Button>;
}

function Heading({ children }: { children: ReactNode }) {
  return <Text as="h1" size={500} weight="semibold" id="screen-heading" tabIndex={-1}>{children}</Text>;
}

function Header({ title, state, host }: { title: string; state: ReviewState; host: HostController }) {
  const store = useContext(StoreContext);
  if (!store) throw new Error(ERROR_MESSAGES.store_unavailable);
  const view = useSyncExternalStore(host.subscribe, host.getSnapshot);
  const label = view.fullscreen ? "Exit full screen" : "Full screen";
  return <header className="header"><Heading>{title}</Heading><div className="header-actions">
    <Button className="icon-button" appearance="subtle" type="button" id="display-mode"
      hidden={!view.fullscreen && !view.canFullscreen} disabled={state.busy} aria-label={label} title={label}
      icon={view.fullscreen ? <FullScreenMinimize20Regular /> : <FullScreenMaximize20Regular />}
      onClick={() => void host.requestDisplayMode(view.fullscreen ? "inline" : "fullscreen")} />
    <Button className="icon-button" appearance="subtle" type="button" aria-label="Close update dialog"
      title="Close update dialog" disabled={state.busy} icon={<Dismiss20Regular />}
      onClick={() => { store.closeDialog(); void host.requestDisplayMode("inline"); }} />
  </div></header>;
}

function DialogBody({ children }: { children: ReactNode }) {
  return <div className="dialog-body"><div className="dialog-copy">{children}</div></div>;
}

function Footer({ children }: { children: ReactNode }) {
  return <div className="actions footer">{children}</div>;
}

function Notice({ tone, title, children }: {
  tone: "info" | "warning" | "danger" | "success"; title?: string; children: ReactNode;
}) {
  const intent = tone === "danger" ? "error" : tone;
  return <MessageBar className={`notice ${tone}`} intent={intent} role={tone === "danger" ? "alert" : undefined}>
    <MessageBarBody>{title && <MessageBarTitle>{title}</MessageBarTitle>}{children}</MessageBarBody>
  </MessageBar>;
}

function HostNotice({ store }: { store: ReviewStore }) {
  if (store.canCallTools()) return null;
  return <Notice tone="warning" title="Actions aren't available in this view">
    <p>{ERROR_MESSAGES.host_actions_unavailable}</p>
  </Notice>;
}

function formatVersion(version: string): string {
  return /^\d/.test(version) ? `v${version}` : version;
}

function versionText(upgrade: Partial<Upgrade> | undefined, side: "current" | "target"): string {
  const version = side === "current" ? upgrade?.currentVersion : upgrade?.targetVersion;
  const revision = side === "current" ? upgrade?.currentRevision : upgrade?.targetRevision;
  return version ? formatVersion(version) : revision ? `revision ${revision}` : "";
}

function targetVersion(state: ReviewState): string {
  return versionText(state.review?.summary, "target") || versionText(state.view?.upgrade, "target");
}

function agentName(state: ReviewState): string {
  return state.view?.target?.agentDisplayName || state.view?.target?.agentSchemaName || state.view?.upgrade.packageId || "Agent";
}

function plural(count: number, singular: string, pluralForm = `${singular}s`): string {
  return `${count} ${count === 1 ? singular : pluralForm}`;
}

function ActionRequired({ items, title = "Additional setup required" }: { items?: Item[]; title?: string }) {
  if (!items?.length) return null;
  return <Notice tone="warning" title={`${title} (${items.length})`}><ul>{items.map((item, index) =>
    <li key={item.selectionId || index}>{[item.displayName || item.schemaName, item.actionType, item.message]
      .filter(Boolean).join(" · ") || itemName(item)}</li>)}</ul></Notice>;
}

function CleanItems({ items, open }: { items?: Item[]; open?: boolean }) {
  const styles = useReviewStyles();
  if (!items?.length) return null;
  return <Accordion collapsible defaultOpenItems={open ? ["changes"] : []}>
    <AccordionItem className={styles.accordion} value="changes"><AccordionHeader>Automatic changes ({items.length})</AccordionHeader>
      <AccordionPanel><p className="small muted">These have no conflicts and are applied as the template defines them.</p>
        <Table size="small"><TableHeader><TableRow><TableHeaderCell>Item</TableHeaderCell><TableHeaderCell>Change</TableHeaderCell></TableRow></TableHeader>
          <TableBody>{items.map((item, index) => <TableRow key={item.selectionId || index}><TableCell>{itemName(item)}</TableCell>
            <TableCell>{[item.componentKind, item.category, item.actionType, item.message].filter(Boolean).join(" · ") || "Automatic"}</TableCell></TableRow>)}</TableBody>
        </Table>
      </AccordionPanel></AccordionItem>
  </Accordion>;
}

function Inventory({ upgrade, open, setupTitle }: { upgrade?: Partial<Upgrade>; open?: boolean; setupTitle?: string }) {
  return <><CleanItems items={upgrade?.cleanItems} open={open} />
    <ActionRequired items={upgrade?.actionRequired} title={setupTitle} /></>;
}

function ErrorReference({ error }: { error: UpgradeError }) {
  const requestId = error.details?.requestId ?? error.details?.outcome?.requestId;
  const correlationId = error.details?.correlationId ?? error.details?.outcome?.correlationId;
  const parts = [
    error.code ? `Code: ${error.code}` : null,
    requestId ? `Request ID: ${requestId}` : null,
    correlationId ? `Correlation ID: ${correlationId}` : null,
  ].filter(Boolean);
  return parts.length ? <p className="small muted reference">{parts.join(" · ")}</p> : null;
}

function FileList({ error }: { error: UpgradeError }) {
  const files = error.details?.files;
  const count = error.details?.fileCount;
  if (!Array.isArray(files) || !files.length) return null;
  return <div><ul className="mono">{files.map((file, i) => <li key={i}>{file}</li>)}</ul>
    {typeof count === "number" && count > files.length && <p className="small">…and {plural(count - files.length, "more file")}.</p>}
  </div>;
}

function ErrorNotice({ error, title }: { error: UpgradeError; title: string }) {
  return <Notice tone="danger" title={title}><p>{errorMessage(error)}</p>
    <FileList error={error} /><ErrorReference error={error} /></Notice>;
}

function groupsOf(state: ReviewState): Map<string, number[]> {
  const groups = new Map<string, number[]>();
  state.entries.forEach((entry, index) => {
    const key = componentGroup(entry);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)?.push(index);
  });
  return groups;
}

function GroupNav({ state, selected, onSelect, counts = true }: {
  state: ReviewState; selected: string; onSelect: (group: string) => void; counts?: boolean;
}) {
  const styles = useReviewStyles();
  return <nav className="groups" aria-label="Item types">{[...groupsOf(state)].map(([key, indices], index) => {
    const done = indices.filter(i => state.decisions.has(state.entries[i].selectionId)).length;
    return <Button key={key} appearance="subtle" type="button" id={`group-${index}`} aria-pressed={key === selected}
      className={key === selected ? styles.selected : undefined}
      disabled={state.busy} aria-label={`${key}, ${done} of ${indices.length} decided`} onClick={() => onSelect(key)}>
      <span>{key}</span>{counts && <span className="group-count" aria-hidden="true">{indices.length}</span>}
    </Button>;
  })}</nav>;
}

function statusText(state: ReviewState, entry: Item): string {
  const resolution = state.decisions.get(entry.selectionId);
  if (resolution === "UseCustom") return "Merged version selected";
  if (resolution === "KeepMaker") return "Your version selected";
  if (resolution === "TakeTemplate") return entry.templateDeleted ? "Template version selected · removes this item" : "Template version selected";
  return "No version selected";
}

function ConflictBrowser({ state, store, host, fromSummary = false }: Props & { fromSummary?: boolean }) {
  const groups = groupsOf(state);
  const selected = state.group && groups.has(state.group) ? state.group : groups.keys().next().value || "";
  const sole = soleSetting(state.entries, selected);
  return <div className={sole === null ? "conflict-browser" : "conflict-browser has-detail"}>
    <GroupNav state={state} selected={selected} onSelect={group => store.setGroup(group)} />
    {sole !== null ? <SettingDetail state={state} store={store} host={host} index={sole} fromSummary={fromSummary} />
      : <ul className="component-rows" aria-label={selected}>{(groups.get(selected) || []).map(index => {
        const entry = state.entries[index];
        return <li key={entry.selectionId}><Button appearance="subtle" type="button" id={`item-${index}`}
          disabled={state.busy} onClick={() => store.selectEntry(index, fromSummary)}>
          <span className="row-text"><span className="row-title">{entryName(entry)}</span>
            <span className="row-status">{statusText(state, entry)}</span></span><ChevronRight20Regular className="icon" />
        </Button></li>;
      })}</ul>}
  </div>;
}

/** An agent setting has one item, so its group shows the comparison itself and records a choice as it's made. */
function SettingDetail({ state, store, host, index, fromSummary }: Props & { index: number; fromSummary: boolean }) {
  const entry = state.entries[index];
  return <section className="detail" aria-labelledby="setting-heading"><div className="detail-header">
    <span className="row-text setting-title"><Text as="h2" size={400} weight="semibold" id="setting-heading">{entryName(entry)}</Text>
      <span className="row-status" id="setting-status">{statusText(state, entry)}</span></span>
    <Choices state={state} entry={entry} choice={state.decisions.get(entry.selectionId)}
      onPick={resolution => void store.decide(index, resolution, fromSummary)} />
  </div>
    <ComparisonContent state={state} host={host} entry={entry} onMerge={() => store.openMerge(index, fromSummary)} />
  </section>;
}

function Choices({ state, entry, choice, onPick }: {
  state: ReviewState; entry: Item; choice?: Resolution; onPick: (resolution: Resolution) => void;
}) {
  const styles = useReviewStyles();
  const options: [Resolution, string][] = [["KeepMaker", "Keep your version"], ["TakeTemplate", "Use template version"]];
  return <div className="choice-actions" role="group" aria-label={`Version to use for ${entryName(entry)}`}>
    {options.map(([resolution, label]) => <Button key={resolution} appearance="secondary"
      className={mergeClasses("chip", choice === resolution && styles.selected)}
      type="button" id={`pick-${resolution}`} aria-pressed={choice === resolution} disabled={state.busy}
      icon={choice === resolution ? <Checkmark16Regular /> : undefined} onClick={() => onPick(resolution)}>
      {label}</Button>)}
  </div>;
}

function ComparisonContent({ state, host, entry, onMerge, merged = false }: {
  state: ReviewState; host: HostController; entry: Item; onMerge: () => void; merged?: boolean;
}) {
  const view = useSyncExternalStore(host.subscribe, host.getSnapshot);
  return <>
    {entry.mergeable && <div className="actions">
      {merged && state.decisions.get(entry.selectionId) === "UseCustom" && <span className="small">Merged version selected</span>}
      <Action disabled={state.busy} onClick={onMerge}>
        {state.mergedContents.has(entry.selectionId) ? "Edit merged version" : "Open merge editor"}
      </Action>
    </div>}
    {entry.message && <p className="small muted">{entry.message}</p>}
    {entry.templateDeleted && <Notice tone="warning" title="The template removes this item"><p>Using the template version deletes it from your agent, including anything nested under it.</p></Notice>}
    {(entry.maker == null || (entry.template == null && !entry.templateDeleted)) &&
      <Notice tone="info" title={ERROR_TITLES.comparison}><p>{entry.reasonMessage || ERROR_MESSAGES.comparison_unavailable}</p></Notice>}
    {entry.maker != null && (entry.template != null || entry.templateDeleted) &&
      <ComparisonBoundary key={entry.selectionId}>
        <Suspense fallback={<div id="merge-host" className="merge-host"><Spinner label="Loading comparison" /></div>}>
          <MergeEditor entry={entry} narrow={view.narrow} dark={view.dark} target={versionText(state.view?.upgrade, "target")} />
        </Suspense>
      </ComparisonBoundary>}
  </>;
}

function Available({ state, store, host }: Props) {
  const upgrade = state.view!.upgrade;
  const current = versionText(upgrade, "current"), target = versionText(upgrade, "target");
  const conflicts = upgrade.conflicts.length, clean = upgrade.cleanItems?.length || 0, setup = upgrade.actionRequired?.length || 0;
  const intro = target ? current ? `This agent is running ${current}. Here's what's new in ${target}.` : `Here's what's new in ${target}.`
    : "A starter package update is available for this agent.";
  const highlights = [
    clean ? `${plural(clean, "change")} ${clean === 1 ? "applies" : "apply"} automatically.` : null,
    conflicts ? `${plural(conflicts, "change")} ${conflicts === 1 ? "conflicts" : "conflict"} with your customizations and ${conflicts === 1 ? "needs" : "need"} your choice.`
      : "No changes conflict with your customizations.",
    setup ? `${plural(setup, "item")} ${setup === 1 ? "needs" : "need"} setup after updating.` : null,
  ].filter(Boolean);
  return <><Header state={state} host={host} title={target ? `${agentName(state)} ${target} is available` : `An update for ${agentName(state)} is available`} />
    <DialogBody><p>{intro}</p><Text as="h2" weight="semibold">Update highlights:</Text>
      <ul className="highlights">{highlights.map(text => <li key={text}>{text}</li>)}</ul>
      <Inventory upgrade={upgrade} setupTitle="Setup needed after updating" />
    </DialogBody><HostNotice store={store} /><Footer><Action primary disabled={state.busy || !store.canCallTools()}
      onClick={() => conflicts ? store.setScreen("conflicts-found") : void store.submitReview()}>Next</Action></Footer></>;
}

function ConflictIntro({ state, store, host }: Props) {
  const target = versionText(state.view?.upgrade, "target");
  return <><Header state={state} host={host} title="Review conflicts before updating" />
    <DialogBody><p>Some changes{target ? ` in ${target}` : ""} conflict with your agent's customizations. Review each item and choose your version, the template version, or a merged version where available.</p>
      <p>Your choices won't be saved if you leave before updating your agent.</p></DialogBody>
    <Footer><Action disabled={state.busy} onClick={() => { store.postpone(); void host.requestDisplayMode("inline"); }}>Not now</Action>
      <Action primary disabled={state.busy} onClick={() => { store.setScreen("review"); void host.requestDisplayMode("fullscreen"); }}>Review conflicts</Action></Footer></>;
}

function Review({ state, store, host }: Props) {
  const total = state.entries.length, decided = state.entries.filter(entry => state.decisions.has(entry.selectionId)).length;
  return <><Header state={state} host={host} title={total ? "Review conflicts" : "Review the updated preview"} />
    {state.refreshingStale && <Notice tone="info" title="The preview has changed"><p>Nothing was applied. Review the latest items below. Previous choices haven't been carried over.</p></Notice>}
    <p className="lead">{total ? "Select an item to compare versions and choose what to use. Your agent won't change until you apply the update."
      : "No conflicts were found. Review the changes before updating your draft."}</p>
    <HostNotice store={store} />
    {state.reviewError && <><ErrorNotice error={state.reviewError} title={ERROR_TITLES.review} />
      {NEW_REVIEW_CODES.has(state.reviewError.code) && <div className="actions"><Action primary disabled={state.busy} onClick={() => void store.startNewReview()}>Start a new review</Action></div>}</>}
    {total > 0 && <ConflictBrowser state={state} store={store} host={host} />}
    {(!total || state.refreshingStale) && <Inventory upgrade={state.view?.upgrade} open setupTitle="Setup needed after updating" />}
    <Footer>{total > 0 && <span id="decision-progress" className="visually-hidden">{decided} of {total} decided</span>}
      <Action disabled={state.busy} onClick={() => { store.postpone(); void host.requestDisplayMode("inline"); }}>Cancel</Action>
      <Action primary disabled={state.busy || decided < total || !store.canCallTools()} describedBy={total ? "decision-progress" : undefined}
        onClick={() => void store.submitReview()}>Review changes</Action></Footer></>;
}

function Comparison({ state, store, host }: Props) {
  const entry = state.entries[state.index];
  if (!entry) return null;
  const choice = state.pendingChoices.get(entry.selectionId) || state.decisions.get(entry.selectionId);
  return <><Header state={state} host={host} title="Review conflicts before updating" />
    <p className="lead">Compare both versions, then choose which to use.</p>
    <div className="layout"><aside className="component-rail" aria-label="Upgrade components">
      <GroupNav state={state} selected={componentGroup(entry)} onSelect={group => store.leaveComparison(group)} counts={false} />
      <div className="component-picker"><Label htmlFor="pick-component">Component</Label>
        <Select id="pick-component" disabled={state.busy} value={String(state.index)}
          onChange={event => store.selectEntry(Number(event.target.value))}>
          {state.entries.map((item, index) => <option key={item.selectionId} value={index}>{entryName(item)} · {statusText(state, item)}</option>)}
        </Select></div></aside>
      <section className="detail" aria-labelledby="detail-heading"><div className="detail-header">
        <Button className="icon-button" appearance="subtle" type="button" id="back-to-list" aria-label="Back to the list"
          title="Back to the list" disabled={state.busy} icon={<ArrowLeft20Regular />} onClick={() => store.leaveComparison()} />
        <Text as="h2" size={400} weight="semibold" id="detail-heading" tabIndex={-1}>{entryName(entry)}</Text>
        <Choices state={state} entry={entry} choice={choice} onPick={resolution => store.choose(resolution)} />
      </div>
        <ComparisonContent state={state} host={host} entry={entry} merged onMerge={() => store.beginMerge()} />
      </section></div>
    <Footer><Action disabled={state.busy} onClick={() => store.leaveComparison()}>Cancel</Action>
      <Action primary disabled={state.busy || !choice} onClick={() => void store.confirmChoice()}>Confirm choice</Action></Footer></>;
}

function CustomMerge({ state, store, host }: Props) {
  const entry = state.entries[state.index];
  const view = useSyncExternalStore(host.subscribe, host.getSnapshot);
  const [ready, setReady] = useState(false);
  if (!entry || state.mergeDraft === null) return null;
  const suggestion = state.suggestion?.selectionId === entry.selectionId ? state.suggestion : null;
  return <><Header state={state} host={host} title={`Merge ${entryName(entry)}`} />
    <p className="lead">For each highlighted conflict, keep your version, use the template version, or keep both. Edit the merged result below as needed.</p>
    {state.view?.suggestionsAvailable === true && <SuggestPanel state={state} store={store} ready={ready} />}
    {state.suggestionError && <Notice tone={state.suggestionError.info ? "info" : "danger"}
      title={state.suggestionError.info ? ERROR_TITLES.suggestionPending : ERROR_TITLES.suggestion}>
      <p>{errorMessage(state.suggestionError)}</p></Notice>}
    {suggestion?.filled !== undefined && <SuggestionNotice suggestion={suggestion} />}
    {state.mergeError && <Notice tone="danger" title={ERROR_TITLES.merge}><p>{state.mergeError}</p></Notice>}
    <ComparisonBoundary key={entry.selectionId} onError={() => setReady(false)}><Suspense fallback={<Spinner label="Loading merge editor" />}>
      <CustomMergeEditor entry={entry} value={state.mergeDraft} dark={view.dark}
        target={versionText(state.view?.upgrade, "target")} onChange={text => store.editMerge(text)} onReady={setReady}
        suggestion={suggestion} onSuggestion={(id, filled, ignored) => store.suggestionApplied(id, filled, ignored)} />
    </Suspense></ComparisonBoundary>
    <Footer><Action disabled={state.busy} onClick={() => store.cancelMerge()}>Cancel</Action>
      <Action primary disabled={state.busy || state.checkingMerge || state.suggesting || !ready}
        onClick={() => void store.confirmMerged()}>{state.checkingMerge ? "Checking merged version…" : "Use merged version"}</Action></Footer></>;
}

function SuggestPanel({ state, store, ready }: { state: ReviewState; store: ReviewStore; ready: boolean }) {
  return <div className="suggest" role="group" aria-labelledby="suggest-note">
    <Button appearance="secondary" type="button" id="suggest-merge" icon={state.suggesting ? <Spinner size="extra-tiny" /> : <Sparkle16Regular />}
      disabled={state.busy || state.suggesting || !ready || !store.canSuggest()} aria-describedby="suggest-note"
      onClick={() => void store.suggestMerge()}>
      {state.suggesting ? "GitHub Copilot is drafting…" : "Suggest with GitHub Copilot"}</Button>
    <p className="small muted" id="suggest-note">Sends both versions of this item to GitHub Copilot. Usage counts toward the account signed in to Copilot CLI on the server. Only unreviewed conflicts are filled. Review the draft before using it.</p>
  </div>;
}

function SuggestionNotice({ suggestion }: { suggestion: Suggestion }) {
  const filled = suggestion.filled || 0, ignored = suggestion.ignored || 0;
  const title = filled ? `GitHub Copilot filled ${plural(filled, "conflict")}` : "GitHub Copilot didn't change any unreviewed conflict";
  return <Notice tone="info" title={title}>
    {suggestion.rationale && <p>{suggestion.rationale}</p>}
    {suggestion.unresolved.length > 0 && <><p>Needs your judgment:</p><ul>{suggestion.unresolved.map((item, index) => <li key={index}>{item}</li>)}</ul></>}
    {ignored > 0 && <p>{`It also suggested ${plural(ignored, "change")} outside the conflicts. ${ignored === 1 ? "That change wasn't" : "Those changes weren't"} applied.`}</p>}
    <p className="small muted">{`Suggested conflicts stay marked until you review them. Undo removes the suggestion.${suggestion.account ? ` Drafted with GitHub account ${suggestion.account}.` : ""}`}</p>
  </Notice>;
}

function formatRemaining(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function Confirmation({ state, store, host }: Props) {
  const [seconds, setSeconds] = useState(() => store.remainingSeconds());
  const live = state.review?.applyAvailable === true;
  useEffect(() => {
    if (!live || state.reviewExpired) return;
    setSeconds(store.remainingSeconds());
    const timer = window.setInterval(() => {
      const remaining = store.remainingSeconds();
      setSeconds(remaining);
      if (remaining === 60) store.say("This confirmation expires in one minute.");
      if (!remaining) { window.clearInterval(timer); store.expireReview(); }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [live, state.reviewExpired, state.expiresAt, store]);
  const expired = live && (state.reviewExpired || seconds === 0);
  const conflicts = state.entries.length > 0, target = targetVersion(state);
  return <>{conflicts ? <>
    <Header state={state} host={host} title="Review conflicts" />
    <p className="lead">Review your selections. Select any item to change your choice before continuing.</p>
    <ConflictBrowser state={state} store={store} host={host} fromSummary /><Inventory upgrade={state.review?.summary} />
  </> : <>
    <Header state={state} host={host} title="Ready to update your agent" />
    <DialogBody><p>No conflicts were found between {target || "this update"} and your agent's customizations. Your customizations will be preserved.</p>
      <p>You can close this dialog while the update runs. Don't edit or publish this agent until it finishes.</p>
      <p>Updating changes your agent's draft in Copilot Studio. It doesn't publish the agent.</p><Inventory upgrade={state.review?.summary} /></DialogBody>
  </>}
    {!live ? <Notice tone="info" title="Updating from here isn't available yet"><p id="apply-unavailable">Your choices aren't saved, and nothing in your agent has changed.</p></Notice>
      : expired ? <Notice tone="warning" title={ERROR_TITLES.expired}><p>{ERROR_MESSAGES.review_again}</p></Notice> : null}
    <Footer>{live && !expired && <p className="small muted countdown">This confirmation expires in <span id="countdown">{formatRemaining(seconds)}</span>.</p>}
      <Action disabled={state.busy} onClick={() => { store.postpone(); void host.requestDisplayMode("inline"); }}>{conflicts ? "Cancel" : "Not now"}</Action>
      {expired ? <Action primary id="review-again" disabled={state.busy || !store.canCallTools()} onClick={() => void store.submitReview()}>Review again</Action>
        : <Action primary id="apply-upgrade" disabled={state.busy || !live || !store.canCallTools()} describedBy={live ? undefined : "apply-unavailable"}
          onClick={() => void store.applyUpgrade()}>Update agent</Action>}</Footer></>;
}

const STEPS = ["Update prepared", "Applying changes to your agent", "Finishing the update"];
function ProgressSteps({ finished }: { finished: boolean }) {
  return <ol className="progress-steps" aria-label="Update progress">{STEPS.map((label, index) => {
    const status = finished || index === 0 ? "done" : index === 1 ? "active" : "waiting";
    return <li key={label} data-status={status}><span className="step-mark" aria-hidden="true">
      {status === "done" && <Checkmark16Regular />}{status === "active" && <Spinner size="extra-tiny" />}
      {status === "waiting" && <ArrowRight20Regular />}</span>
      <span>{label}<span className="visually-hidden"> ({status === "active" ? "in progress" : status === "waiting" ? "not started" : "done"})</span></span></li>;
  })}</ol>;
}

function DismissSection({ state, store }: { state: ReviewState; store: ReviewStore }) {
  return <section className="detail" aria-labelledby="dismiss-heading"><Text as="h2" weight="semibold" id="dismiss-heading">Already checked the agent?</Text>
    <p className="small muted">If you confirmed the agent's state in Copilot Studio, you can dismiss this attempt so a new review can start. Dismissing doesn't change the agent.</p>
    <Checkbox id="dismiss-check" checked={state.dismissChecked} disabled={state.busy}
      label="I checked the agent in Copilot Studio and understand the upgrade may or may not be applied."
      onChange={(_, data) => store.setDismissChecked(data.checked === true)} />
    <div className="actions"><Action danger id="dismiss-attempt" disabled={state.busy || !state.dismissChecked || !store.canCallTools()}
      onClick={() => void store.dismissAttempt()}>Dismiss this attempt</Action></div></section>;
}

const CHECK_LABELS: Record<string, string> = { matches: "Matches your choice", differs: "Differs from your choice", not_checked: "Not checked" };
function ItemChecks({ result, state }: { result: UpgradeResult; state: ReviewState }) {
  if (!result.itemChecks?.length) return null;
  const names = new Map(state.entries.map(entry => [entry.selectionId, entry]));
  const resolution = (item: ItemCheck) => item.resolution === "KeepMaker" ? "Your version"
    : item.resolution === "UseCustom" ? "Merged version"
    : item.resolution === "TakeTemplate" ? names.get(item.selectionId)?.templateDeleted ? "Template version (removes it)" : "Template version"
      : item.resolution || "No version selected";
  return <section className="detail"><Text as="h2" weight="semibold">Item checks</Text><Table size="small"><TableHeader><TableRow>
    <TableHeaderCell>Item</TableHeaderCell><TableHeaderCell>Choice</TableHeaderCell><TableHeaderCell>Check</TableHeaderCell></TableRow></TableHeader>
    <TableBody>{result.itemChecks.map((item, i) => <TableRow key={item.selectionId || i}><TableCell>{itemName(names.get(item.selectionId) || item)}</TableCell>
      <TableCell>{resolution(item)}</TableCell><TableCell>{CHECK_LABELS[item.check || ""] || item.check}</TableCell></TableRow>)}</TableBody></Table>
    {result.itemChecksNote && <p className="small muted">{result.itemChecksNote}</p>}</section>;
}

function ActionError({ error }: { error: UpgradeError | null }) {
  if (!error) return null;
  return error.info ? <Notice tone="info"><p>{errorMessage(error)}</p></Notice> : <ErrorNotice error={error} title={ERROR_TITLES.action} />;
}

function Result({ state, store, host }: Props) {
  const result = state.result || {}, status = result.status || "";
  if (status === "applied") {
    const target = targetVersion(state) || (result.targetRevision ? `revision ${result.targetRevision}` : "");
    const setup = new Set((result.actionRequired || []).map(item => item.message || `Finish setting up ${itemName(item)}.`));
    const next = (result.nextSteps || []).filter(step => !setup.has(step));
    return <><Header state={state} host={host} title={`${agentName(state)} updated${target ? ` to ${target}` : ""}`} />
      <DialogBody><p>{result.message || "Your agent's draft is on the reviewed version."}</p>
        <p>Review and test the updated draft in Copilot Studio, then publish it to make the changes available to users.</p>
        <Text as="h2" weight="semibold">Progress steps:</Text><ProgressSteps finished /><ActionRequired items={result.actionRequired} />
        {next.length > 0 && <><Text as="h2" weight="semibold">Next steps</Text><ol>{next.map(step => <li key={step}>{step}</li>)}</ol></>}</DialogBody>
      <ItemChecks result={result} state={state} /><Footer><Action primary onClick={() => { store.setCollapsed(true); void host.requestDisplayMode("inline"); }}>Close</Action></Footer></>;
  }
  if (UNCERTAIN_STATUSES.has(status)) {
    const running = IN_FLIGHT_STATUSES.has(status);
    return <><Header state={state} host={host} title={running ? "The upgrade is still being applied" : ERROR_TITLES.unconfirmed} />
      <Notice tone="danger" title="Don't apply this upgrade again">
        <p>{running ? "It's taking longer than this app waits for a single step. Check the result in a minute." : result.message || ERROR_MESSAGES.unconfirmed}</p>
        {result.detail && <p className="small">{result.detail}</p>}{result.readbackError?.message && <p className="small">{result.readbackError.message}</p>}
      </Notice><ItemChecks result={result} state={state} /><ActionError error={state.actionError} /><HostNotice store={store} />
      <div className="actions"><Action primary id="check-result" disabled={state.busy || !store.canCallTools()} onClick={() => void store.checkResult()}>Check result</Action></div>
      <DismissSection state={state} store={store} /></>;
  }
  const titles: Record<string, string> = { not_applied: "Upgrade not recorded", nothing_pending: "Nothing to check", dismissed: "Attempt dismissed" };
  return <><Header state={state} host={host} title={titles[status] || "Upgrade status"} />
    <Notice tone={status === "not_applied" ? "warning" : "info"}><p>{result.message || ""}</p></Notice>
    <ItemChecks result={result} state={state} /><ActionError error={state.actionError} /><Footer>
      <Action primary id="new-review" disabled={state.busy || !store.canCallTools()} onClick={() => void store.startNewReview()}>Start a new review</Action></Footer></>;
}

function Pending({ state, store, host }: Props) {
  const attempt = state.attempt;
  return <><Header state={state} host={host} title={ERROR_TITLES.pending} />
    <Notice tone="warning" title="Don't apply again yet"><p>{ERROR_MESSAGES.pending}</p>
      {(attempt?.targetVersion || (attempt?.startedAt && attempt.startedAt > 0)) && <ul>
        {attempt.targetVersion && <li>Target version: {attempt.targetVersion}</li>}
        {attempt.startedAt && attempt.startedAt > 0 && <li>Started: {new Date(attempt.startedAt * 1000).toLocaleString()}</li>}</ul>}
    </Notice><ActionError error={state.actionError} /><HostNotice store={store} />
    <div className="actions"><Action primary id="check-result" disabled={state.busy || !store.canCallTools()} onClick={() => void store.checkResult()}>Check result</Action></div>
    <DismissSection state={state} store={store} /></>;
}

function ErrorScreen({ state, store, host }: Props) {
  const error = state.error || { code: "" }, context = state.errorContext;
  const recovery = errorRecovery(error, context);
  const retry = recovery === "refresh", back = recovery === "review" && state.view;
  return <><Header state={state} host={host} title={context === "apply" ? ERROR_TITLES.apply : ERROR_TITLES.open} />
    <DialogBody><p role="alert">{errorMessage(error)}</p><FileList error={error} /><ErrorReference error={error} /></DialogBody>
    <HostNotice store={store} /><Footer>{back && <Action id="back-to-choices" disabled={state.busy} onClick={() => store.setScreen("review")}>Back to choices</Action>}
      <Action id="close-error" primary={!retry} disabled={state.busy} onClick={() => { store.setCollapsed(true); void host.requestDisplayMode("inline"); }}>Close</Action>
      {retry && <Action primary id="new-review" disabled={state.busy || !store.canCallTools()} onClick={() => void store.startNewReview()}>Try again</Action>}</Footer></>;
}

function Collapsed({ state, store }: Props) {
  const status = state.result?.status;
  const target = targetVersion(state);
  const loading = state.screen === "loading" || state.screen === "refreshing";
  const applied = state.screen === "result" && status === "applied";
  const running = state.screen === "applying" || Boolean(status && IN_FLIGHT_STATUSES.has(status));
  const uncertain = state.screen === "pending" || Boolean(status && UNCERTAIN_STATUSES.has(status));
  const failed = state.screen === "error" || (state.screen === "result" && status === "not_applied");
  const intent = applied ? "success" : failed ? "error" : uncertain && !running ? "warning" : "info";
  const title = loading ? "Checking for updates"
    : applied ? `${agentName(state)} updated${target ? ` to ${target}` : ""}`
    : running ? `Updating ${agentName(state)}${target ? ` to ${target}` : ""}`
      : failed ? state.screen === "error" && state.errorContext !== "apply" ? ERROR_TITLES.open : ERROR_TITLES.apply
        : uncertain ? "Update result not confirmed"
          : state.screen === "empty" ? "Your agent is up to date"
            : state.screen === "result" ? "Starter package update status"
              : `An update${target ? ` to ${target}` : ""} is available`;
  const detail = state.screen === "error" && state.error ? errorMessage(state.error)
    : applied ? "Review and publish the updated draft in Copilot Studio."
      : uncertain && !running ? "Don't apply again. Open the dialog to check the result." : undefined;
  return <MessageBar className="status-banner" intent={intent} layout="multiline"
    role={failed ? "alert" : "status"} aria-labelledby="screen-heading"
    icon={loading || running ? <Spinner size="extra-tiny" aria-hidden="true" /> : undefined}>
    <MessageBarBody><Text as="h1" id="screen-heading" tabIndex={-1} className="banner-title">{title}</Text>
      {detail && <p>{detail}</p>}</MessageBarBody>
    <MessageBarActions><Button id="show-dialog" appearance="transparent" disabled={state.busy}
      onClick={() => store.setCollapsed(false)}>Show update dialog</Button></MessageBarActions>
  </MessageBar>;
}

export function ReviewApp({ store, host, announcer }: { store: ReviewStore; host: HostController; announcer: HTMLElement }) {
  useAppStyles();
  const focus = useRef<{ hadFocus: boolean; id: string | null }>({ hadFocus: false, id: null });
  const subscribe = useCallback((listener: () => void) => store.subscribe(() => {
    const root = document.getElementById("app");
    const active = document.activeElement;
    focus.current = { hadFocus: Boolean(root?.contains(active)), id: active instanceof HTMLElement ? active.id : null };
    listener();
  }), [store]);
  const state = useSyncExternalStore(subscribe, store.getSnapshot);
  const hostView = useSyncExternalStore(host.subscribe, host.getSnapshot);
  const rendered = useRef<string | null>(null);
  const key = state.collapsed ? "collapsed" : state.screen === "result" ? `result:${state.result?.status}` : state.screen;
  useEffect(() => {
    const dismiss = (event: KeyboardEvent) => {
      const current = store.getSnapshot();
      if (event.key !== "Escape" || event.defaultPrevented || current.collapsed || current.busy) return;
      event.preventDefault();
      store.closeDialog();
      void host.requestDisplayMode("inline");
    };
    document.addEventListener("keydown", dismiss);
    return () => document.removeEventListener("keydown", dismiss);
  }, [host, store]);
  function announce(message: string): void {
    announcer.textContent = "";
    window.setTimeout(() => { announcer.textContent = message; }, 50);
  }
  useLayoutEffect(() => {
    host.onRendered();
    const heading = document.getElementById("screen-heading");
    if (rendered.current !== key) {
      if (heading) {
        announce(heading.textContent || "");
        if (focus.current.hadFocus) heading.focus();
      }
    } else if (focus.current.hadFocus && focus.current.id) {
      const target = document.getElementById(focus.current.id);
      if (target && !(target instanceof HTMLButtonElement && target.disabled)) target.focus();
      else heading?.focus();
    }
    if (state.screen === "editor" && rendered.current !== "editor" && focus.current.hadFocus) {
      document.getElementById("detail-heading")?.focus();
    }
    rendered.current = key;
  }, [state, host, announcer, key]);
  const props = { state, store, host };
  let content: ReactNode;
  if (state.collapsed) {
    content = <Collapsed {...props} />;
  } else switch (state.screen) {
    case "available": content = <Available {...props} />; break;
    case "conflicts-found": content = <ConflictIntro {...props} />; break;
    case "empty": content = <><Header state={state} host={host} title="Your agent is up to date" />
      <DialogBody><p>{state.view?.message || "This agent already uses the latest starter package version."}</p></DialogBody>
      <Footer><Action primary onClick={() => { store.setCollapsed(true); void host.requestDisplayMode("inline"); }}>Close</Action></Footer></>; break;
    case "review": content = <Review {...props} />; break;
    case "editor": content = <Comparison {...props} />; break;
    case "merge": content = <CustomMerge {...props} />; break;
    case "confirm": content = <Confirmation {...props} />; break;
    case "applying": content = <><Header state={state} host={host} title={`Updating ${agentName(state)}${targetVersion(state) ? ` to ${targetVersion(state)}` : ""}`} />
      <DialogBody><p>You can close this dialog while the update runs. Don't edit or publish this agent until it finishes.</p>
        <Text as="h2" weight="semibold">Progress steps:</Text><ProgressSteps finished={false} /></DialogBody>
      <Footer><Action primary onClick={() => { store.setCollapsed(true); void host.requestDisplayMode("inline"); }}>Close</Action></Footer></>; break;
    case "result": content = <Result {...props} />; break;
    case "pending": content = <Pending {...props} />; break;
    case "error": content = <ErrorScreen {...props} />; break;
    default: content = <><Heading>Loading the update</Heading><p className="loading"><Spinner size="tiny" aria-hidden="true" />
      {state.refreshingStale ? "The previous preview expired. Nothing was applied. Loading the latest items…" : "Reading the update preview. Nothing is applied yet."}</p>
      {state.loadHint && <><p className="muted">The update is taking a while to arrive.</p>
        <div className="actions"><Action primary disabled={state.busy || !store.canCallTools()} onClick={() => void store.startNewReview()}>Load the update here</Action></div></>}</>;
  }
  const hero = ["available", "conflicts-found", "empty", "applying", "error"].includes(state.screen)
    || (state.screen === "confirm" && !state.entries.length)
    || (state.screen === "result" && state.result?.status === "applied");
  return <StoreContext.Provider value={store}>
    <FluentProvider theme={hostView.dark ? darkTheme : lightTheme} style={{ display: "contents" }}>
      {state.collapsed ? content : <div className={mergeClasses("surface", hero && "surface-hero")}>{content}</div>}
    </FluentProvider>
  </StoreContext.Provider>;
}
