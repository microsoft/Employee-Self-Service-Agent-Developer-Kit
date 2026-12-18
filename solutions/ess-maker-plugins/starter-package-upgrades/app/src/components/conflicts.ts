import { Chunk } from "@codemirror/merge";
import { EditorSelection, StateEffect, StateField, Text, type Range } from "@codemirror/state";
import { Decoration, EditorView, WidgetType, type DecorationSet } from "@codemirror/view";

export type Tone = "unreviewed" | "suggested" | "maker" | "template" | "both" | "edited";

export const TONES: readonly Tone[] = ["unreviewed", "suggested", "maker", "template", "both", "edited"];

export const TONE_LABELS: Record<Tone, string> = {
  unreviewed: "Not reviewed · your version",
  suggested: "Suggested by GitHub Copilot · not reviewed",
  maker: "Your version",
  template: "Template version",
  both: "Both · yours, then template",
  edited: "Edited by hand",
};

export const LEGEND_LABELS: Record<Tone, string> = {
  unreviewed: "Not reviewed", suggested: "Suggested", maker: "Your version", template: "Template version", both: "Both",
  edited: "Edited by hand",
};

export interface Conflict {
  fromA: number; toA: number; fromB: number; toB: number;
  maker: string; template: string; both: string;
}

/** Where a conflict sits in the merged result. A suggested conflict holds GitHub Copilot's text until the maker reviews it. */
export interface Tracked { from: number; to: number; reviewed: boolean; suggested?: boolean }

export interface MergeMarks { tracked: readonly Tracked[]; active: number; decorations: DecorationSet }

export function conflictsFrom(chunks: readonly Chunk[], maker: string, template: string): Conflict[] {
  return chunks.map(chunk => {
    const mine = maker.slice(chunk.fromA, chunk.toA), theirs = template.slice(chunk.fromB, chunk.toB);
    const separator = mine && theirs && !mine.endsWith("\n") ? "\n" : "";
    return { fromA: chunk.fromA, toA: chunk.toA, fromB: chunk.fromB, toB: chunk.toB,
      maker: mine, template: theirs, both: `${mine}${separator}${theirs}` };
  });
}

export function toneOf(text: string, conflict: Conflict, reviewed: boolean, suggested = false): Tone {
  if (!reviewed) return suggested && text !== conflict.maker ? "suggested" : "unreviewed";
  if (text === conflict.maker) return "maker";
  if (text === conflict.template) return "template";
  return text === conflict.both ? "both" : "edited";
}

/**
 * GitHub Copilot's text for each conflict: the draft's line changes that fall inside a conflict, applied to the
 * maker's text there. Changes anywhere else are counted and dropped, so a draft can't change what isn't highlighted.
 */
export function suggestedConflicts(maker: string, draft: string, conflicts: readonly Conflict[]):
  { texts: string[]; ignored: number } {
  const changes = Chunk.build(Text.of(maker.split("\n")), Text.of(draft.split("\n")));
  const end = (position: number) => Math.min(position, maker.length);
  const owned = changes.map(change => conflicts.findIndex(conflict => change.fromA === change.toA
    ? change.fromA >= conflict.fromA && change.fromA <= conflict.toA
    : change.fromA >= conflict.fromA && change.toA <= conflict.toA));
  const texts = conflicts.map((conflict, index) => {
    let text = "", position = conflict.fromA;
    changes.forEach((change, at) => {
      if (owned[at] !== index) return;
      text += maker.slice(position, end(change.fromA)) + draft.slice(change.fromB, Math.min(change.toB, draft.length));
      position = end(change.toA);
    });
    return text + maker.slice(position, end(conflict.toA));
  });
  return { texts, ignored: owned.filter(index => index < 0).length };
}

// ----- scrolling -------------------------------------------------------------

const MARGIN = 48;
const scrollContainers = new WeakMap<EditorView, HTMLElement>();

/** Scrolls a requested range inside its own pane instead of every scrollable ancestor. */
export const containedScroll = EditorView.scrollHandler.of((view, range) => {
  const container = scrollContainers.get(view);
  if (!container) return false;
  scrollContainers.delete(view);
  const length = view.state.doc.length;
  const start = view.lineBlockAt(Math.min(range.from, length));
  const end = view.lineBlockAt(Math.min(Math.max(range.from, range.to - 1), length));
  const top = view.documentTop + start.top - container.getBoundingClientRect().top - container.clientTop;
  const room = container.clientHeight, height = end.bottom - start.top;
  container.scrollTop += top - (height + 2 * MARGIN <= room ? (room - height) / 2 : MARGIN);
  return true;
});

/** An effect that brings from..to into view within container. Dispatch it right away. */
export function reveal(view: EditorView, container: HTMLElement, from: number, to: number): StateEffect<unknown> {
  const length = view.state.doc.length;
  scrollContainers.set(view, container);
  return EditorView.scrollIntoView(EditorSelection.range(Math.min(to, length), Math.min(from, length)));
}

// ----- the active conflict in a read-only source ---------------------------

export const showSpan = StateEffect.define<{ from: number; to: number } | null>();

function spanLines(doc: Text, span: { from: number; to: number } | null): DecorationSet {
  if (!span) return Decoration.none;
  if (span.to <= span.from) {
    const gap = span.from > doc.length ? "cm-activeGapAfter" : "cm-activeGap";
    return Decoration.set(Decoration.line({ class: `cm-activeConflict ${gap}` }).range(doc.lineAt(Math.min(span.from, doc.length)).from));
  }
  const first = doc.lineAt(Math.min(span.from, doc.length)).number;
  const last = doc.lineAt(Math.min(span.to - 1, doc.length)).number;
  const lines: Range<Decoration>[] = [];
  for (let number = first; number <= last; number++) {
    const edges = `${number === first ? " cm-activeFirst" : ""}${number === last ? " cm-activeLast" : ""}`;
    lines.push(Decoration.line({ class: `cm-activeConflict${edges}` }).range(doc.line(number).from));
  }
  return Decoration.set(lines);
}

export const activeSpan = StateField.define<DecorationSet>({
  create: () => Decoration.none,
  update(lines, tr) {
    for (const effect of tr.effects) if (effect.is(showSpan)) return spanLines(tr.state.doc, effect.value);
    return lines.map(tr.changes);
  },
  provide: field => EditorView.decorations.from(field),
});

// ----- conflict state in the editable result ---------------------------------

export const setActive = StateEffect.define<number>();
export const markReviewed = StateEffect.define<number>();
/** The conflicts a GitHub Copilot draft just filled. */
export const markSuggested = StateEffect.define<readonly number[]>();

/** A chip above each conflict in the merged result. Selecting it places the caret in that conflict. */
class ConflictHeader extends WidgetType {
  constructor(readonly index: number, readonly tone: Tone, readonly active: boolean, readonly empty: boolean) {
    super();
  }

  eq(other: ConflictHeader) {
    return other.index === this.index && other.tone === this.tone && other.active === this.active && other.empty === this.empty;
  }

  toDOM() {
    const row = document.createElement("div");
    row.setAttribute("aria-hidden", "true");
    row.appendChild(document.createElement("span"));
    this.updateDOM(row);
    return row;
  }

  /** Updates the chip in place, so a selection next to it survives a change of tone or active conflict. */
  updateDOM(row: HTMLElement) {
    row.className = `cm-conflictHeader cm-conflict-${this.tone}${this.active ? " cm-conflict-active" : ""}`;
    row.firstChild!.textContent = `Conflict ${this.index + 1} · ${TONE_LABELS[this.tone]}${this.empty ? " · nothing here" : ""}`;
    return true;
  }

  get estimatedHeight() {
    return 26;
  }

  ignoreEvent() {
    return false;
  }
}

function marksFor(doc: Text, conflicts: readonly Conflict[], tracked: readonly Tracked[], active: number): MergeMarks {
  const decorations: Range<Decoration>[] = [];
  tracked.forEach((range, index) => {
    const tone = toneOf(doc.sliceString(range.from, range.to), conflicts[index], range.reviewed, range.suggested);
    const current = index === active ? " cm-conflict-active" : "";
    const empty = range.to <= range.from;
    const first = doc.lineAt(range.from);
    const after = empty && range.from === doc.length && first.from !== range.from;
    decorations.push(Decoration.widget({ widget: new ConflictHeader(index, tone, index === active, empty),
      block: true, side: after ? 1 : -1 }).range(after ? range.from : first.from));
    if (empty) return;
    const last = doc.lineAt(Math.max(range.from, range.to - 1));
    for (let number = first.number; number <= last.number; number++) {
      decorations.push(Decoration.line({ class: `cm-conflictLine cm-conflict-${tone}${current}` }).range(doc.line(number).from));
    }
  });
  return { tracked, active, decorations: Decoration.set(decorations, true) };
}
/** Tracks where each conflict sits in the merged result, whether the maker has dealt with it, and which is active. */
export function trackConflicts(conflicts: readonly Conflict[], initial: readonly Tracked[]) {
  return StateField.define<MergeMarks>({
    create: state => marksFor(state.doc, conflicts, initial, 0),
    update(value, tr) {
      let { tracked, active } = value;
      if (tr.docChanged) {
        const edited = new Set<number>();
        if (!tr.isUserEvent("input.merge") && !tr.isUserEvent("undo") && !tr.isUserEvent("redo")) {
          tr.changes.iterChangedRanges((from, to) => tracked.forEach((range, index) => {
            if (from <= range.to && to >= range.from) edited.add(index);
          }));
        }
        tracked = tracked.map((range, index) => ({ from: tr.changes.mapPos(range.from, -1),
          to: tr.changes.mapPos(range.to, 1), reviewed: range.reviewed || edited.has(index), suggested: range.suggested }));
      }
      for (const effect of tr.effects) {
        if (effect.is(setActive)) active = effect.value;
        if (effect.is(markReviewed)) tracked = tracked.map((range, index) => index === effect.value ? { ...range, reviewed: true } : range);
        if (effect.is(markSuggested)) {
          tracked = tracked.map((range, index) => effect.value.includes(index) ? { ...range, suggested: true } : range);
        }
      }
      return tracked === value.tracked && active === value.active ? value : marksFor(tr.state.doc, conflicts, tracked, active);
    },
    provide: field => EditorView.decorations.from(field, value => value.decorations),
  });
}
