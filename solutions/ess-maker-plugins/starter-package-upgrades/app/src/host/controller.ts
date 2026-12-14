import { App, applyDocumentTheme, applyHostFonts, applyHostStyleVariables } from "@modelcontextprotocol/ext-apps";
import type { ReviewState } from "../model/types";
import type { ReviewStore } from "../model/store";

type HostView = { dark: boolean; narrow: boolean; fullscreen: boolean; canFullscreen: boolean };
type HostContext = ReturnType<App["getHostContext"]>;

const ROOMY_SCREENS = ["review", "editor", "confirm"];

function screenKey(state: ReviewState): string {
  if (state.collapsed) return "collapsed";
  return state.screen === "result" ? `result:${state.result?.status}` : state.screen;
}

export class HostController {
  private readonly systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
  private readonly observer = new ResizeObserver(() => this.syncViewport());
  private readonly listeners = new Set<() => void>();
  private view: HostView = { dark: this.systemTheme.matches, narrow: false, fullscreen: false, canFullscreen: false };
  private lastSize = "";
  private roomyFullscreen = false;
  private openHeight = 0;
  private fullscreenRefused = false;
  private modeRequestPending = false;
  private renderedScreen: string | null = null;

  constructor(
    readonly app: App,
    private readonly root: HTMLElement,
    private readonly store: ReviewStore,
    private readonly teardownView: () => void,
  ) {}

  getSnapshot = (): HostView => this.view;
  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  private updateView(patch: Partial<HostView>): void {
    const next = { ...this.view, ...patch };
    if (Object.keys(next).every(key => next[key as keyof HostView] === this.view[key as keyof HostView])) return;
    this.view = next;
    for (const listener of this.listeners) listener();
  }

  private readonly syncTheme = (): void => this.applyHostContext(this.app.getHostContext());

  private applyHostContext(context: HostContext): void {
    const dimensions = context?.containerDimensions;
    for (const axis of ["Height", "Width"] as const) {
      const limit = axis === "Height"
        ? dimensions && "maxHeight" in dimensions ? dimensions.maxHeight : undefined
        : dimensions && "maxWidth" in dimensions ? dimensions.maxWidth : undefined;
      const variable = `--host-max-${axis.toLowerCase()}`;
      if (limit && limit > 0) this.root.style.setProperty(variable, `${limit}px`);
      else this.root.style.removeProperty(variable);
    }
    if (this.app.getHostCapabilities()) this.syncViewport();
    const fullscreen = context?.displayMode === "fullscreen";
    this.root.dataset.displayMode = context?.displayMode || "inline";
    const theme = context?.theme || (this.systemTheme.matches ? "dark" : "light");
    applyDocumentTheme(theme);
    if (context?.styles?.variables) applyHostStyleVariables(context.styles.variables);
    if (context?.styles?.css?.fonts) applyHostFonts(context.styles.css.fonts);
    this.updateView({ dark: theme === "dark", fullscreen, canFullscreen: this.canFullscreen() });
  }

  private canFullscreen(): boolean {
    if (!this.app.getHostCapabilities() || this.fullscreenRefused) return false;
    const modes = this.app.getHostContext()?.availableDisplayModes;
    return !Array.isArray(modes) || modes.includes("fullscreen");
  }

  async requestDisplayMode(mode: "inline" | "fullscreen"): Promise<void> {
    const fullscreen = this.app.getHostContext()?.displayMode === "fullscreen";
    if (this.modeRequestPending || (mode === "fullscreen" ? fullscreen || !this.canFullscreen() : !fullscreen)) return;
    this.modeRequestPending = true;
    try {
      const result = await this.app.requestDisplayMode({ mode });
      if (mode === "fullscreen" && result?.mode && result.mode !== "fullscreen") this.fullscreenRefused = true;
    } catch (error) {
      if (mode === "fullscreen") this.fullscreenRefused = true;
      console.warn(`The host didn't switch to ${mode}. Keeping the current layout.`, error);
    } finally {
      this.modeRequestPending = false;
      this.updateView({ canFullscreen: this.canFullscreen() });
    }
  }

  private syncViewport(): void {
    const { width, height } = this.root.getBoundingClientRect();
    if (!width || !height) return;
    const state = this.store.getSnapshot();
    const context = this.app.getHostContext();
    const fullscreen = context?.displayMode === "fullscreen";
    const compact = width <= 720 || height <= 480;
    const narrow = width <= 560;
    this.root.toggleAttribute("data-compact", compact);
    this.root.toggleAttribute("data-narrow", narrow);
    this.updateView({ narrow });

    const dimensions = context?.containerDimensions;
    const budget = dimensions && "maxHeight" in dimensions ? dimensions.maxHeight : undefined;
    const opening = !state.collapsed && this.renderedScreen !== screenKey(state) &&
      (this.renderedScreen === "collapsed" || this.renderedScreen === "loading");
    let preferred = height;
    if (!state.collapsed && budget && budget > 0) preferred = budget;
    else if (opening && !(dimensions && "height" in dimensions && dimensions.height)) {
      preferred = Math.max(height, this.openHeight, this.root.scrollHeight);
    }
    if (!fullscreen && !(budget && budget > 0)) preferred = Math.min(preferred, 640);
    const size = { width: Math.ceil(width), height: Math.ceil(preferred) };
    const key = `${size.width}:${Math.ceil(height)}:${budget}:${state.collapsed}`;
    if (key !== this.lastSize || (opening && preferred > height)) {
      this.lastSize = key;
      this.app.sendSizeChanged(size).catch(error => console.warn("Couldn't report update panel size.", error));
    }
    if (!state.collapsed) this.openHeight = height;
    if (!fullscreen || state.collapsed || !ROOMY_SCREENS.includes(state.screen)) this.roomyFullscreen = false;
    else if (width > 752 && height > 512) this.roomyFullscreen = true;
    else if (compact && this.roomyFullscreen && !this.modeRequestPending && context.availableDisplayModes?.includes("inline")) {
      this.roomyFullscreen = false;
      void this.requestDisplayMode("inline");
    }
  }

  onRendered(): void {
    const state = this.store.getSnapshot();
    this.root.dataset.screen = state.collapsed ? "collapsed" : state.screen;
    this.root.setAttribute("role", state.collapsed ? "region" : "dialog");
    this.root.toggleAttribute("data-wide", !state.collapsed &&
      (["review", "editor", "merge"].includes(state.screen) || (state.screen === "confirm" && state.entries.length > 0)));
    this.root.setAttribute("aria-busy", state.busy ? "true" : "false");
    if (this.app.getHostCapabilities()) this.syncViewport();
    this.renderedScreen = screenKey(state);
  }

  async start(): Promise<void> {
    this.app.addEventListener("toolresult", result => this.store.onToolResult(result));
    this.app.addEventListener("toolcancelled", params => this.store.onToolCancelled(params?.reason));
    this.app.addEventListener("hostcontextchanged", this.syncTheme);
    this.systemTheme.addEventListener("change", this.syncTheme);
    this.app.onteardown = async () => {
      this.dispose();
      this.teardownView();
      return {};
    };
    this.applyHostContext(undefined);
    try {
      await this.app.connect();
    } catch (error) {
      this.store.hostUnavailable(error instanceof Error ? error.message : String(error));
      return;
    }
    this.applyHostContext(this.app.getHostContext());
    this.observer.observe(this.root);
    this.onRendered();
    this.store.startLoadHint();
  }

  dispose(): void {
    this.observer.disconnect();
    this.systemTheme.removeEventListener("change", this.syncTheme);
    this.store.dispose();
  }
}
