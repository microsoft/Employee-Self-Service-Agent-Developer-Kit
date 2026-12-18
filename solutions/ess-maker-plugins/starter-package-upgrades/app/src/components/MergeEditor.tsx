import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { Button } from "@fluentui/react-components";
import { ArrowDown16Regular, ArrowUp16Regular } from "@fluentui/react-icons";
import { defaultKeymap, history, historyKeymap, isolateHistory } from "@codemirror/commands";
import { yaml } from "@codemirror/lang-yaml";
import { defineLanguageFacet, Language, LanguageSupport, syntaxHighlighting } from "@codemirror/language";
import { Chunk, diff, MergeView, unifiedMergeView } from "@codemirror/merge";
import { ChangeSet, Compartment, EditorState, StateEffect, Text, type Extension } from "@codemirror/state";
import { drawSelection, EditorView, highlightSpecialChars, keymap, lineNumbers } from "@codemirror/view";
import { classHighlighter } from "@lezer/highlight";
import { GFM, parser as markdownParser } from "@lezer/markdown";
import { entryName } from "../model/store";
import { mergeSources } from "../model/projection";
import type { Item, Suggestion } from "../model/types";
import {
  activeSpan, conflictsFrom, containedScroll, LEGEND_LABELS, markReviewed, markSuggested, reveal, setActive, showSpan,
  suggestedConflicts, TONE_LABELS, TONES, toneOf, trackConflicts, type Tone,
} from "./conflicts";

const markdownLanguage = new Language(defineLanguageFacet(), markdownParser.configure(GFM), [], "markdown");
const themeFor = (dark: boolean): Extension => EditorView.theme({}, { dark });

function languageFor(language?: string | null): Extension {
  if (language === "yaml") return yaml();
  if (language === "markdown") return new LanguageSupport(markdownLanguage);
  return [];
}

function readonly(label: string): Extension[] {
  return [
    EditorState.readOnly.of(true), EditorView.editable.of(false), keymap.of(defaultKeymap),
    EditorView.contentAttributes.of({ tabindex: "0", role: "textbox", "aria-label": label, "aria-readonly": "true" }),
  ];
}

/**
 * Typed text replaces the range the browser targets. When a selection was set outside the editor and the editor
 * hasn't read it yet, letting the browser edit around the conflict chips would put the text in the wrong place.
 */
const typeOverBrowserSelection = EditorView.domEventHandlers({
  beforeinput(event, view) {
    if (event.inputType !== "insertText" || event.data == null) return false;
    const target = event.getTargetRanges()[0];
    const selection = target ? null : (view.root as Document).getSelection?.() ?? document.getSelection();
    const [startNode, startOffset, endNode, endOffset] = target
      ? [target.startContainer, target.startOffset, target.endContainer, target.endOffset]
      : [selection?.anchorNode, selection?.anchorOffset ?? 0, selection?.focusNode, selection?.focusOffset ?? 0];
    if (!startNode || !endNode || !view.contentDOM.contains(startNode) || !view.contentDOM.contains(endNode)) return false;
    const ends = [view.posAtDOM(startNode, startOffset), view.posAtDOM(endNode, endOffset)];
    const from = Math.min(...ends), to = Math.max(...ends), { main } = view.state.selection;
    if (from === main.from && to === main.to) return false;
    view.dispatch({ changes: { from, to, insert: event.data }, selection: { anchor: from + event.data.length },
      userEvent: "input.type", scrollIntoView: true });
    return true;
  },
});

export function MergeEditor({ entry, narrow, dark, target }: {
  entry: Item; narrow: boolean; dark: boolean; target: string;
}) {
  const parent = useRef<HTMLDivElement>(null);
  const compartment = useRef(new Compartment());
  const views = useRef<EditorView[]>([]);
  const currentDark = useRef(dark);
  currentDark.current = dark;

  useLayoutEffect(() => {
    if (!parent.current) return;
    const shared: Extension[] = [
      lineNumbers(), highlightSpecialChars(), drawSelection(), syntaxHighlighting(classHighlighter),
      languageFor(entry.language), EditorView.lineWrapping, compartment.current.of(themeFor(currentDark.current)),
    ];
    const name = entryName(entry);
    if (narrow) {
      const view = new EditorView({
        parent: parent.current,
        state: EditorState.create({
          doc: entry.template ?? "",
          extensions: [...shared, ...readonly(`Changes from your version to the template version of ${name}. Read only.`),
            unifiedMergeView({ original: entry.maker ?? "", mergeControls: false, gutter: true,
              highlightChanges: true, collapseUnchanged: { margin: 3, minSize: 6 } })],
        }),
      });
      views.current = [view];
      return () => { view.destroy(); views.current = []; };
    }

    const source = (doc: string, label: string) => ({ doc, extensions: [...shared, ...readonly(label)] });
    const view = new MergeView({
      a: source(entry.maker ?? "", `Your version of ${name}. Read only.`),
      b: source(entry.template ?? "", `Template version of ${name}. Read only.`),
      parent: parent.current, highlightChanges: true, gutter: true,
      collapseUnchanged: { margin: 3, minSize: 6 },
    });
    views.current = [view.a, view.b];
    return () => { view.destroy(); views.current = []; };
  }, [entry.selectionId, entry.displayName, entry.schemaName, entry.maker, entry.template, entry.language, narrow]);

  useLayoutEffect(() => {
    for (const view of views.current) view.dispatch({ effects: compartment.current.reconfigure(themeFor(dark)) });
  }, [dark]);

  const templateLabel = [entry.templateDeleted ? "Template version (removed)" : "Template version", target]
    .filter(Boolean).join(" · ");
  return <div className={narrow ? "merge-editor unified" : "merge-editor"}>
    {narrow
      ? <div className="pane-headers"><div className="pane-header legend">
        <span className="legend-removed">Your version</span><span className="legend-added">{templateLabel}</span>
      </div></div>
      : <div className="pane-headers" aria-hidden="true">
        <div className="pane-header">Your version</div><div className="pane-header">{templateLabel}</div>
      </div>}
    <div className="merge-host" id="merge-host" ref={parent} />
  </div>;
}

type Pick = "maker" | "template" | "both";
interface Controls {
  show: (index: number, scroll?: { sources?: boolean; result?: boolean }) => void;
  choose: (pick: Pick) => void;
  suggest: (text: string) => { filled: number; ignored: number };
}
interface Progress { active: number; reviewed: number; tone: Tone }

export function CustomMergeEditor({ entry, value, dark, target, onChange, onReady, suggestion, onSuggestion }: {
  entry: Item; value: string; dark: boolean; target: string;
  onChange: (text: string) => void; onReady: (ready: boolean) => void;
  suggestion?: Suggestion | null; onSuggestion?: (id: number, filled: number, ignored: number) => void;
}) {
  const sources = useMemo(() => mergeSources(entry), [entry]);
  const conflicts = useMemo(() => conflictsFrom(
    Chunk.build(Text.of(sources.maker.split("\n")), Text.of(sources.template.split("\n"))), sources.maker, sources.template,
  ), [sources]);
  const sourceParent = useRef<HTMLDivElement>(null), resultParent = useRef<HTMLDivElement>(null);
  const editors = useRef<EditorView[]>([]);
  const controls = useRef<Controls | null>(null);
  const theme = useRef(new Compartment());
  const applied = useRef(0);
  const current = useRef({ value, dark, onChange, onReady, onSuggestion });
  current.current = { value, dark, onChange, onReady, onSuggestion };
  const [progress, setProgress] = useState<Progress>({ active: 0, reviewed: 0, tone: "unreviewed" });

  useLayoutEffect(() => {
    if (!sourceParent.current || !resultParent.current) return;
    const extensions = [
      lineNumbers(), highlightSpecialChars(), drawSelection(), syntaxHighlighting(classHighlighter),
      languageFor(sources.language), EditorView.lineWrapping, theme.current.of(themeFor(current.current.dark)),
      containedScroll,
    ];
    const initial = current.current.value;
    const changes = ChangeSet.of(diff(sources.maker, initial).map(change => ({
      from: change.fromA, to: change.toA, insert: initial.slice(change.fromB, change.toB),
    })), sources.maker.length);
    const tracked = conflicts.map(conflict => {
      const from = changes.mapPos(Math.min(conflict.fromA, sources.maker.length), -1);
      const to = changes.mapPos(Math.min(conflict.toA, sources.maker.length), 1);
      return { from, to, reviewed: initial.slice(from, to) !== conflict.maker };
    });
    const name = entryName(entry);
    const marks = trackConflicts(conflicts, tracked);
    const pickFrom = (side: "a" | "b") => EditorView.domEventHandlers({
      mousedown(event, view) {
        const pos = view.posAtCoords({ x: event.clientX, y: event.clientY });
        const index = pos === null ? -1 : conflicts.findIndex(conflict => side === "a"
          ? pos >= conflict.fromA && pos < conflict.toA : pos >= conflict.fromB && pos < conflict.toB);
        if (index >= 0) queueMicrotask(() => show(index, { sources: false }));
        return false;
      },
    });
    const comparison = new MergeView({
      a: { doc: sources.maker, extensions: [...extensions, activeSpan, pickFrom("a"), ...readonly(`Your version of ${name}. Read only.`)] },
      b: { doc: sources.template, extensions: [...extensions, activeSpan, pickFrom("b"), ...readonly(`Template version of ${name}. Read only.`)] },
      parent: sourceParent.current, highlightChanges: true, gutter: true,
    });
    const result = new EditorView({
      parent: resultParent.current,
      doc: initial,
      extensions: [...extensions, marks, typeOverBrowserSelection, history(), keymap.of([...defaultKeymap, ...historyKeymap]),
        EditorView.contentAttributes.of({ role: "textbox", "aria-label": `Your merged version of ${name}. Editable.`,
          "aria-multiline": "true", spellcheck: "false" }),
        EditorView.updateListener.of(update => {
          const { tracked: ranges, active } = update.state.field(marks);
          const range = ranges[active];
          const next: Progress = { active, reviewed: ranges.filter(item => item.reviewed).length,
            tone: range ? toneOf(update.state.doc.sliceString(range.from, range.to), conflicts[active], range.reviewed, range.suggested)
              : "unreviewed" };
          setProgress(previous => previous.active === next.active && previous.reviewed === next.reviewed
            && previous.tone === next.tone ? previous : next);
          if (update.docChanged) current.current.onChange(update.state.doc.toString());
          if (!update.selectionSet || !update.transactions.some(tr => tr.isUserEvent("select"))) return;
          const caret = update.state.selection.main;
          if (!caret.empty) return;
          const index = ranges.findIndex(item => caret.head >= item.from && caret.head <= item.to);
          if (index >= 0 && index !== active) queueMicrotask(() => show(index, { result: false }));
        })],
    });

    function show(index: number, scroll: { sources?: boolean; result?: boolean } = {}) {
      const conflict = conflicts[index], range = result.state.field(marks).tracked[index];
      if (!conflict || !range) return;
      const wide = conflict.toA - conflict.fromA >= conflict.toB - conflict.fromB;
      const sourceEffects: StateEffect<unknown>[][] = [[showSpan.of({ from: conflict.fromA, to: conflict.toA })], [showSpan.of({ from: conflict.fromB, to: conflict.toB })]];
      if (scroll.sources !== false) {
        const side = wide ? comparison.a : comparison.b;
        sourceEffects[wide ? 0 : 1].push(reveal(side, comparison.dom, wide ? conflict.fromA : conflict.fromB, wide ? conflict.toA : conflict.toB));
      }
      comparison.a.dispatch({ effects: sourceEffects[0] });
      comparison.b.dispatch({ effects: sourceEffects[1] });
      result.dispatch({ effects: [setActive.of(index),
        ...(scroll.result === false ? [] : [reveal(result, result.scrollDOM, range.from, range.to)])] });
    }

    function choose(pick: Pick) {
      const { tracked: ranges, active } = result.state.field(marks);
      const conflict = conflicts[active], range = ranges[active];
      if (!conflict || !range) return;
      result.dispatch({ changes: { from: range.from, to: range.to, insert: conflict[pick] }, effects: markReviewed.of(active),
        userEvent: "input.merge", annotations: isolateHistory.of("full") });
      show(active);
    }

    /** Fill each conflict the maker hasn't reviewed with the draft's text there, as one undoable step. */
    function suggest(text: string) {
      const { texts, ignored } = suggestedConflicts(sources.maker, text, conflicts);
      const { tracked: ranges, active } = result.state.field(marks);
      const filled = ranges.map((range, index) => index)
        .filter(index => !ranges[index].reviewed && result.state.doc.sliceString(ranges[index].from, ranges[index].to) !== texts[index]);
      if (filled.length) {
        result.dispatch({ changes: filled.map(index => ({ from: ranges[index].from, to: ranges[index].to, insert: texts[index] })),
          effects: markSuggested.of(filled), userEvent: "input.merge.suggest", annotations: isolateHistory.of("full") });
        show(filled.includes(active) ? active : filled[0]);
      }
      return { filled: filled.length, ignored };
    }

    editors.current = [comparison.a, comparison.b, result];
    controls.current = { show, choose, suggest };
    show(0);
    current.current.onReady(true);
    return () => {
      comparison.destroy(); result.destroy(); editors.current = []; controls.current = null;
      current.current.onReady(false);
    };
  }, [entry, sources, conflicts]);

  useLayoutEffect(() => {
    for (const editor of editors.current) editor.dispatch({ effects: theme.current.reconfigure(themeFor(dark)) });
  }, [dark]);

  useLayoutEffect(() => {
    if (!suggestion || suggestion.id === applied.current || suggestion.selectionId !== entry.selectionId || !controls.current) return;
    applied.current = suggestion.id;
    const { filled, ignored } = controls.current.suggest(suggestion.text);
    current.current.onSuggestion?.(suggestion.id, filled, ignored);
  }, [suggestion, entry.selectionId]);

  const { active, reviewed, tone } = progress, count = conflicts.length;
  return <div className="custom-merge">
    <div className="merge-toolbar" role="group" aria-label="Resolve highlighted conflicts">
      <Button appearance="subtle" icon={<ArrowUp16Regular />} aria-label="Previous conflict" disabled={!active}
        onClick={() => controls.current?.show(active - 1)} />
      <Button appearance="subtle" icon={<ArrowDown16Regular />} aria-label="Next conflict" disabled={active >= count - 1}
        onClick={() => controls.current?.show(active + 1)} />
      <span className="merge-position" aria-live="polite">{count ? `Conflict ${active + 1} of ${count}` : "No differing sections"}</span>
      <Button className="chip" disabled={!count} onClick={() => controls.current?.choose("maker")}>Keep your version</Button>
      <Button className="chip" disabled={!count} onClick={() => controls.current?.choose("template")}>Use template version</Button>
      <Button className="chip" disabled={!count} onClick={() => controls.current?.choose("both")}>Keep both</Button>
      {count > 0 && <span className="merge-progress" aria-live="polite">
        {`${TONE_LABELS[tone]} · ${reviewed} of ${count} reviewed`}</span>}
    </div>
    <div className="merge-editor merge-sources">
      <div className="pane-headers" aria-hidden="true"><div className="pane-header">Your version · Read-only</div>
        <div className="pane-header">Template version{target ? ` · ${target}` : ""} · Read-only</div></div>
      <div className="merge-host" id="merge-host" ref={sourceParent} />
    </div>
    <div className="merge-editor merge-result">
      <div className="pane-header merge-result-header"><span>Your merged version · Editable</span>
        {count > 0 && <span className="legend" aria-hidden="true">
          {TONES.map(item => <span key={item} className={`legend-${item}`}>{LEGEND_LABELS[item]}</span>)}</span>}</div>
      <div className="merge-host" id="merged-result" ref={resultParent} /></div>
  </div>;
}
