import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { Button } from "@fluentui/react-components";
import { ArrowDown16Regular, ArrowUp16Regular } from "@fluentui/react-icons";
import { defaultKeymap, history, historyKeymap, isolateHistory } from "@codemirror/commands";
import { yaml } from "@codemirror/lang-yaml";
import { defineLanguageFacet, Language, LanguageSupport, syntaxHighlighting } from "@codemirror/language";
import { Chunk, diff, MergeView, unifiedMergeView } from "@codemirror/merge";
import { ChangeSet, Compartment, EditorState, Text, type Extension } from "@codemirror/state";
import { drawSelection, EditorView, highlightSpecialChars, keymap, lineNumbers } from "@codemirror/view";
import { classHighlighter } from "@lezer/highlight";
import { GFM, parser as markdownParser } from "@lezer/markdown";
import { itemName } from "../model/store";
import { mergeSources } from "../model/projection";
import type { Item } from "../model/types";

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
    const name = itemName(entry);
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

export function CustomMergeEditor({ entry, value, dark, target, onChange, onReady }: {
  entry: Item; value: string; dark: boolean; target: string;
  onChange: (text: string) => void; onReady: (ready: boolean) => void;
}) {
  const sources = useMemo(() => mergeSources(entry), [entry]);
  const chunks = useMemo(() => Chunk.build(Text.of(sources.maker.split("\n")), Text.of(sources.template.split("\n"))), [sources]);
  const sourceParent = useRef<HTMLDivElement>(null), resultParent = useRef<HTMLDivElement>(null);
  const comparison = useRef<MergeView | null>(null), result = useRef<EditorView | null>(null);
  const ranges = useRef<{ from: number; to: number }[]>([]);
  const theme = useRef(new Compartment());
  const current = useRef({ value, dark, onChange, onReady });
  current.current = { value, dark, onChange, onReady };
  const [active, setActive] = useState(0);

  useLayoutEffect(() => {
    if (!sourceParent.current || !resultParent.current) return;
    const extensions = [
      lineNumbers(), highlightSpecialChars(), drawSelection(), syntaxHighlighting(classHighlighter),
      languageFor(sources.language), EditorView.lineWrapping, theme.current.of(themeFor(current.current.dark)),
    ];
    const initial = current.current.value;
    const changes = ChangeSet.of(diff(sources.maker, initial).map(change => ({
      from: change.fromA, to: change.toA, insert: initial.slice(change.fromB, change.toB),
    })), sources.maker.length);
    ranges.current = chunks.map(chunk => ({
      from: changes.mapPos(Math.min(chunk.fromA, sources.maker.length), -1),
      to: changes.mapPos(Math.min(chunk.toA, sources.maker.length), 1),
    }));
    const name = itemName(entry);
    const view = new MergeView({
      a: { doc: sources.maker, extensions: [...extensions, ...readonly(`Your version of ${name}. Read only.`)] },
      b: { doc: sources.template, extensions: [...extensions, ...readonly(`Template version of ${name}. Read only.`)] },
      parent: sourceParent.current, highlightChanges: true, gutter: true,
    });
    const edited = new EditorView({
      parent: resultParent.current,
      doc: initial,
      extensions: [...extensions, history(), keymap.of([...defaultKeymap, ...historyKeymap]),
        EditorView.contentAttributes.of({ role: "textbox", "aria-label": `Your merged version of ${name}. Editable.`,
          "aria-multiline": "true", spellcheck: "false" }),
        EditorView.updateListener.of(update => {
          if (!update.docChanged) return;
          ranges.current = ranges.current.map(range => ({
            from: update.changes.mapPos(range.from, -1), to: update.changes.mapPos(range.to, 1),
          }));
          current.current.onChange(update.state.doc.toString());
        })],
    });
    comparison.current = view;
    result.current = edited;
    navigate(0);
    current.current.onReady(true);
    return () => {
      view.destroy(); edited.destroy(); comparison.current = null; result.current = null;
      current.current.onReady(false);
    };
  }, [entry, sources, chunks]);

  useLayoutEffect(() => {
    const editors = [comparison.current?.a, comparison.current?.b, result.current];
    for (const editor of editors) editor?.dispatch({ effects: theme.current.reconfigure(themeFor(dark)) });
  }, [dark]);

  function navigate(index: number) {
    const chunk = chunks[index], range = ranges.current[index];
    if (!chunk || !range) return;
    setActive(index);
    for (const [editor, position] of [
      [comparison.current?.a, chunk.fromA], [comparison.current?.b, chunk.fromB], [result.current, range.from],
    ] as const) {
      if (editor) editor.dispatch({ effects: EditorView.scrollIntoView(Math.min(position, editor.state.doc.length), { y: "center" }) });
    }
  }

  function choose(choice: "maker" | "template" | "both") {
    const editor = result.current, chunk = chunks[active], range = ranges.current[active];
    if (!editor || !chunk || !range) return;
    const maker = sources.maker.slice(chunk.fromA, chunk.toA);
    const template = sources.template.slice(chunk.fromB, chunk.toB);
    const separator = maker && template && !maker.endsWith("\n") ? "\n" : "";
    const insert = choice === "maker" ? maker : choice === "template" ? template : `${maker}${separator}${template}`;
    editor.dispatch({ changes: { from: range.from, to: range.to, insert },
      userEvent: "input.merge", annotations: isolateHistory.of("full") });
    navigate(active);
  }

  return <div className="custom-merge">
    <div className="merge-toolbar" role="group" aria-label="Resolve highlighted conflicts">
      <Button appearance="subtle" icon={<ArrowUp16Regular />} aria-label="Previous conflict" disabled={!active}
        onClick={() => navigate(active - 1)} />
      <Button appearance="subtle" icon={<ArrowDown16Regular />} aria-label="Next conflict" disabled={active >= chunks.length - 1}
        onClick={() => navigate(active + 1)} />
      <span className="merge-position" aria-live="polite">{chunks.length ? `Conflict ${active + 1} of ${chunks.length}` : "No differing sections"}</span>
      <Button className="chip" disabled={!chunks.length} onClick={() => choose("maker")}>Keep your version</Button>
      <Button className="chip" disabled={!chunks.length} onClick={() => choose("template")}>Use template version</Button>
      <Button className="chip" disabled={!chunks.length} onClick={() => choose("both")}>Keep both</Button>
    </div>
    <div className="merge-editor merge-sources">
      <div className="pane-headers" aria-hidden="true"><div className="pane-header">Your version · Read-only</div>
        <div className="pane-header">Template version{target ? ` · ${target}` : ""} · Read-only</div></div>
      <div className="merge-host" id="merge-host" ref={sourceParent} />
    </div>
    <div className="merge-editor merge-result"><div className="pane-header">Your merged version · Editable</div>
      <div className="merge-host" id="merged-result" ref={resultParent} /></div>
  </div>;
}
