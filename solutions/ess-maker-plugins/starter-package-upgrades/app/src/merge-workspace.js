import { history, historyKeymap, invertedEffects, isolateHistory, defaultKeymap } from "@codemirror/commands";
import { RangeSet, StateEffect, StateField } from "@codemirror/state";
import { Decoration, EditorView, GutterMarker, gutter, keymap } from "@codemirror/view";

const highlight = StateEffect.define();

function lineDecorations(doc, range, flash, number) {
  const classes = ["cm-activeDifferenceLine"];
  if (flash) classes.push(`cm-activeDifferenceFlash-${number}`);
  if (range.from === range.to) classes.push("cm-activeDifferenceEmpty");
  const first = doc.lineAt(range.from).number;
  const last = range.from === range.to ? first : doc.lineAt(Math.max(range.from, range.to - 1)).number;
  const decorations = [];
  for (let number = first; number <= last; number++) {
    const position = doc.line(number).from;
    const edge = [...classes];
    if (number === first) edge.push("cm-activeDifferenceStart");
    if (number === last) edge.push("cm-activeDifferenceEnd");
    decorations.push(Decoration.line({ class: edge.join(" ") }).range(position));
  }
  return Decoration.set(decorations);
}

export const activeDifference = StateField.define({
  create: () => ({ number: null, from: 0, to: 0, empty: false, decorations: Decoration.none }),
  update(value, tr) {
    const next = tr.effects.find(effect => effect.is(highlight))?.value;
    if (next) return { ...next, empty: next.from === next.to,
      decorations: lineDecorations(tr.newDoc, next, next.flash, next.number) };
    if (!tr.docChanged) return value;
    const from = tr.changes.mapPos(value.from, -1), to = tr.changes.mapPos(value.to, 1);
    const range = { ...value, from, to, empty: from === to };
    return { ...range, decorations: lineDecorations(tr.newDoc, range, value.flash, value.number) };
  },
  provide: field => [
    EditorView.decorations.compute([field], state => state.field(field).decorations),
    gutter({
      class: "cm-activeDifferenceGutter",
      markers(view) {
        const active = view.state.field(field);
        if (!active.number) return RangeSet.empty;
        const line = view.state.doc.lineAt(Math.min(active.from, view.state.doc.length));
        return RangeSet.of([new DifferenceMarker(active.number, active.empty, line.number).range(line.from)]);
      },
    }),
  ],
});

class DifferenceMarker extends GutterMarker {
  constructor(number, empty, line) {
    super();
    this.number = number;
    this.empty = empty;
    this.line = line;
  }
  eq(other) { return this.number === other.number && this.empty === other.empty && this.line === other.line; }
  toDOM() {
    const marker = document.createElement("span");
    marker.className = "cm-activeDifferenceMarker";
    marker.textContent = this.empty ? `#${this.number} · insert` : `#${this.number}`;
    marker.setAttribute("aria-label", this.empty ? `Difference ${this.number}, insertion at line ${this.line}` : `Difference ${this.number}`);
    return marker;
  }
}

const restore = StateEffect.define(), accept = StateEffect.define();
const regions = StateField.define({
  create: () => [],
  update(previous, tr) {
    const saved = tr.effects.find(effect => effect.is(restore));
    if (saved) return saved.value;
    const choice = tr.effects.find(effect => effect.is(accept));
    if (!tr.docChanged && !choice) return previous;
    return previous.map((region, index) => {
      const { from, to } = region;
      const next = { ...region, from: tr.changes.mapPos(from, -1), to: tr.changes.mapPos(to, 1) };
      if (choice?.value.index === index) {
        const label = { maker: "Kept your version", template: "Used template version", both: "Kept both" }[choice.value.side];
        return { ...next, reviewed: true, choice: label };
      }
      tr.changes.iterChangedRanges((start, end) => {
        const touches = start === end ? start >= from && start <= to
          : (start < to && end > from) || (from === to && start <= from && end >= to);
        if (touches) {
          next.reviewed = true;
          next.choice = "Edited manually";
          // A free edit across a block boundary no longer has a safe per-block replacement range.
          if (start < from || end > to) next.manualOnly = true;
        }
      });
      return next;
    });
  },
});

function sourceRange(chunk, side, pane) {
  const limit = pane.state.doc.length;
  return { from: Math.min(chunk[`from${side}`], limit), to: Math.min(chunk[`to${side}`], limit) };
}

function lineDescription(label, doc, range) {
  const first = doc.lineAt(range.from).number;
  if (range.from === range.to) return `${label}: insert at line ${first}`;
  const last = doc.lineAt(Math.max(range.from, range.to - 1)).number;
  return `${label}: line${last === first ? "" : "s"} ${first}${last === first ? "" : `–${last}`}`;
}

export function mountResult({ sources, parent, extensions, label, draft, onProgress }) {
  const blocks = sources.chunks.map(chunk => {
    const maker = sourceRange(chunk, "A", sources.a), template = sourceRange(chunk, "B", sources.b);
    return { maker, template, left: sources.a.state.sliceDoc(maker.from, maker.to),
      right: sources.b.state.sliceDoc(template.from, template.to) };
  });
  const initial = draft?.regions ?? blocks.map(block => ({ ...block.maker, reviewed: false }));
  let index = Math.max(0, initial.findIndex(region => !region.reviewed));
  const editor = new EditorView({
    parent, doc: draft?.text ?? sources.a.state.doc.toString(),
    extensions: [...extensions, history(), keymap.of([...defaultKeymap, ...historyKeymap]),
      EditorView.contentAttributes.of({ "aria-label": label }), regions.init(() => initial),
      invertedEffects.of(tr => tr.docChanged || tr.effects.some(e => e.is(accept) || e.is(restore))
        ? [restore.of(tr.startState.field(regions))] : []),
      EditorView.updateListener.of(update => {
        if (update.startState.field(regions) !== update.state.field(regions)) progress(update.state);
      })],
  });

  function progress(state, flash = false) {
    const ranges = state.field(regions);
    onProgress({
      index, total: ranges.length, reviewed: ranges.filter(r => r.reviewed).length, flash,
      manualOnly: ranges[index]?.manualOnly, choice: ranges[index]?.choice,
      hasText: !!state.doc.toString().trim(),
      lines: ranges[index] && blocks[index] ? [
        lineDescription("Your version", sources.a.state.doc, blocks[index].maker),
        lineDescription("Template", sources.b.state.doc, blocks[index].template),
        lineDescription("Merged result", state.doc, ranges[index]),
      ].join(" · ") : "No text differences",
    });
  }
  function reveal(flash = false) {
    const block = blocks[index];
    if (block) {
      const result = editor.state.field(regions)[index];
      for (const [view, range] of [[sources.a, block.maker], [sources.b, block.template], [editor, result]]) {
        view.dispatch({ effects: [highlight.of({ ...range, number: index + 1, flash }),
          EditorView.scrollIntoView(range.from, { y: "center" })] });
      }
    }
    progress(editor.state, flash);
  }
  reveal();
  return {
    editor,
    move(direction) {
      const ranges = editor.state.field(regions), n = ranges.length;
      if (!n) return;
      let next = (index + direction + n) % n;
      if (direction > 0) {
        for (let step = 1; step <= n; step++) {
          const candidate = (index + step) % n;
          if (!ranges[candidate].reviewed) { next = candidate; break; }
        }
      }
      index = next;
      reveal(true);
    },
    choose(side) {
      const range = editor.state.field(regions)[index];
      if (!range || range.manualOnly) return;
      const { left, right } = blocks[index];
      const both = left && right && !left.endsWith("\n") ? `${left}\n${right}` : left + right;
      const insert = side === "maker" ? left : side === "template" ? right : both;
      editor.dispatch({ changes: { from: range.from, to: range.to, insert }, effects: accept.of({ index, side }),
        annotations: isolateHistory.of("full"), userEvent: "input.merge" });
      reveal();
    },
    snapshot() { return { text: editor.state.doc.toString(), regions: editor.state.field(regions) }; },
  };
}
