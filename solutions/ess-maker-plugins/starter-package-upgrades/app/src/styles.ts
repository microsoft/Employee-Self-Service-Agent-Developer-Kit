import { makeStaticStyles, tokens } from "@fluentui/react-components";

export const useAppStyles = makeStaticStyles([
  {
    ":root": {
      "colorScheme": "light dark",
      "--bg": "var(--color-background-primary, #ffffff)",
      "--bg-subtle": "var(--color-background-secondary, #f5f5f5)",
      "--bg-muted": "var(--color-background-tertiary, #ebebeb)",
      "--text": "var(--color-text-primary, #242424)",
      "--text-muted": "var(--color-text-secondary, #616161)",
      "--border": "var(--color-border-primary, #d1d1d1)",
      "--border-subtle": "var(--color-border-secondary, #e0e0e0)",
      "--ring": "var(--color-ring-primary, #0f6cbd)",
      "--success": "var(--color-text-success, #107c10)",
      "--sans": "var(--font-sans, \"Segoe UI Variable Text\", \"Segoe UI\", system-ui, -apple-system, sans-serif)",
      "--mono": "var(--font-mono, \"Cascadia Mono\", Consolas, ui-monospace, monospace)",
      "--semibold": "var(--font-weight-semibold, 600)",
      "--changed-line": "#fff8d6",
      "--changed-text": "#fbe38a",
      "--changed-mark": "#c19c00",
      "--added-line": "#eaf6ea",
      "--added-text": "#bfe5bf",
      "--added-mark": "#107c10",
      "--removed-line": "#fcf0f1",
      "--removed-text": "#f5c4c8",
      "--removed-mark": "#c50f1f",
      "--pick-maker": "#0f6cbd",
      "--pick-template": "#8250df",
      "--pick-both": "#0a6d7a",
      "--pick-edited": "#da3b01",
      "--pick-suggested": "#b4009e",
      "--suggested-line": "#fbeefa",
      "--tok-key": "#8250df",
      "--tok-string": "#0a6d7a",
      "--tok-number": "#0f6cbd",
      "--tok-keyword": "#b10e1c",
      "--tok-comment": "#616161"
    }
  },
  {
    "[data-theme=\"dark\"]": {
      "--bg": "var(--color-background-primary, #292929)",
      "--bg-subtle": "var(--color-background-secondary, #333333)",
      "--bg-muted": "var(--color-background-tertiary, #3d3d3d)",
      "--text": "var(--color-text-primary, #ffffff)",
      "--text-muted": "var(--color-text-secondary, #d6d6d6)",
      "--border": "var(--color-border-primary, #666666)",
      "--border-subtle": "var(--color-border-secondary, #474747)",
      "--ring": "var(--color-ring-primary, #479ef5)",
      "--success": "var(--color-text-success, #54b054)",
      "--changed-line": "#3d3418",
      "--changed-text": "#6b5a1c",
      "--changed-mark": "#e0c050",
      "--added-line": "#1f3320",
      "--added-text": "#2f5a32",
      "--added-mark": "#54b054",
      "--removed-line": "#3b1d20",
      "--removed-text": "#6e2a31",
      "--removed-mark": "#e37d80",
      "--pick-maker": "#479ef5",
      "--pick-template": "#c8a6ff",
      "--pick-both": "#6fd3e0",
      "--pick-edited": "#f7894a",
      "--pick-suggested": "#ee5fb7",
      "--suggested-line": "#3a2036",
      "--tok-key": "#c8a6ff",
      "--tok-string": "#6fd3e0",
      "--tok-number": "#8cc4ff",
      "--tok-keyword": "#ff9aa8",
      "--tok-comment": "#a8a8a8"
    }
  },
  {
    "*": {
      "boxSizing": "border-box"
    }
  },
  {
    "html, body": {
      "margin": "0",
      "background": "transparent",
      "color": "var(--text)",
      "font": "14px/20px var(--sans)"
    }
  },
  {
    ".app": {
      "--pad": "24px",
      "inlineSize": "min(100%, var(--host-max-width, 100%))",
      "blockSize": "min(100dvh, var(--host-max-height, 100dvh))",
      "overflow": "auto",
      "padding": "var(--pad)",
      "display": "flex",
      "flexDirection": "column",
      "gap": "16px",
      "background": "var(--bg)",
      "border": "1px solid var(--border-subtle)",
      "borderRadius": "16px",
      "overflowWrap": "anywhere"
    }
  },
  {
    ".surface > *": {
      "flexShrink": "0"
    }
  },
  {
    ".surface": {
      "display": "flex",
      "flexDirection": "column",
      "gap": "16px",
      "flex": "1 1 auto",
      "minHeight": "0",
      "minWidth": "0",
      "width": "100%"
    }
  },
  {
    ".app[data-screen=\"collapsed\"]": {
      "blockSize": "auto",
      "flexDirection": "row",
      "alignItems": "center",
      "justifyContent": "space-between",
      "gap": "12px",
      "padding": "0",
      "border": "0",
      "background": "transparent"
    }
  },
  {
    ".app[data-screen=\"collapsed\"] h1": {
      "fontSize": "14px",
      "lineHeight": "20px"
    }
  },
  {
    ".app[data-display-mode=\"fullscreen\"]": {
      "border": "0",
      "borderRadius": "0"
    }
  },
  {
    ".app[data-display-mode=\"fullscreen\"]:not([data-wide])": {
      "background": "var(--bg-subtle)"
    }
  },
  {
    ".app[data-display-mode=\"fullscreen\"]:not([data-wide]) .surface": {
      "flex": "0 1 auto",
      "width": "min(100%, 784px)",
      "minBlockSize": "min(480px, 100%)",
      "maxBlockSize": "100%",
      "margin": "auto",
      "padding": "var(--pad)",
      "background": "var(--bg)",
      "borderRadius": "16px",
      "boxShadow": tokens.shadow16,
      "overflowY": "auto"
    }
  },
  {
    ".surface-hero .header": {
      "position": "relative",
      "paddingTop": "80px"
    }
  },
  {
    ".surface-hero .header h1": {
      "fontSize": "24px",
      "lineHeight": "32px"
    }
  },
  {
    ".surface-hero .header-actions": {
      "position": "absolute",
      "top": "0",
      "right": "0"
    }
  },
  {
    ".status-banner": {
      "width": "100%",
      "minWidth": "0",
      "borderRadius": "12px"
    }
  },
  {
    ".banner-title": {
      "fontSize": "14px",
      "lineHeight": "20px",
      "fontWeight": "var(--semibold)"
    }
  },
  {
    ".status-banner p": {
      "marginTop": "4px"
    }
  },
  {
    "h1, h2, h3": {
      "margin": "0"
    }
  },
  {
    "h1": {
      "fontSize": "20px",
      "lineHeight": "28px",
      "fontWeight": "var(--semibold)",
      "textWrap": "balance"
    }
  },
  {
    "h2": {
      "fontSize": "14px",
      "lineHeight": "20px",
      "fontWeight": "var(--semibold)"
    }
  },
  {
    "p": {
      "margin": "0"
    }
  },
  {
    "ul, ol": {
      "margin": "0",
      "paddingLeft": "20px"
    }
  },
  {
    "li + li": {
      "marginTop": "4px"
    }
  },
  {
    ".muted": {
      "color": "var(--text-muted)"
    }
  },
  {
    ".small": {
      "fontSize": "12px",
      "lineHeight": "16px"
    }
  },
  {
    ".mono": {
      "fontFamily": "var(--mono)",
      "fontSize": "12px"
    }
  },
  {
    ".reference": {
      "fontVariantNumeric": "tabular-nums"
    }
  },
  {
    ".visually-hidden": {
      "position": "absolute",
      "width": "1px",
      "height": "1px",
      "padding": "0",
      "margin": "-1px",
      "overflow": "hidden",
      "clip": "rect(0 0 0 0)",
      "whiteSpace": "nowrap",
      "border": "0"
    }
  },
  {
    ":focus-visible": {
      "outline": "2px solid var(--ring)",
      "outlineOffset": "2px"
    }
  },
  {
    "h1[tabindex=\"-1\"]:focus, h2[tabindex=\"-1\"]:focus": {
      "outline": "none"
    }
  },
  {
    "h1[tabindex=\"-1\"]:focus-visible, h2[tabindex=\"-1\"]:focus-visible": {
      "outline": "2px solid var(--ring)"
    }
  },
  {
    ".header": {
      "display": "flex",
      "alignItems": "flex-start",
      "gap": "12px"
    }
  },
  {
    ".header h1": {
      "flex": "1",
      "minWidth": "0",
      "paddingTop": "2px"
    }
  },
  {
    ".header-actions": {
      "flex": "none",
      "display": "flex",
      "gap": "4px",
      "margin": "-2px -6px 0 0"
    }
  },
  {
    ".icon": {
      "width": "16px",
      "height": "16px",
      "flex": "none"
    }
  },
  {
    ".icon-button": {
      "flex": "none",
      "width": "32px",
      "height": "32px"
    }
  },
  {
    ".icon-button[hidden]": {
      "display": "none"
    }
  },
  {
    ".lead": {
      "maxWidth": "75ch"
    }
  },
  {
    ".dialog-body": {
      "display": "flex",
      "alignItems": "flex-start",
      "padding": "0"
    }
  },
  {
    ".dialog-copy": {
      "flex": "1",
      "minWidth": "0",
      "maxWidth": "72ch",
      "display": "flex",
      "flexDirection": "column",
      "gap": "12px"
    }
  },
  {
    ".dialog-copy h2 + ul, .dialog-copy h2 + ol": {
      "marginTop": "-8px"
    }
  },
  {
    ".actions": {
      "display": "flex",
      "flexWrap": "wrap",
      "gap": "8px",
      "alignItems": "center",
      "justifyContent": "flex-end"
    }
  },
  {
    ".footer": {
      "position": "sticky",
      "bottom": "calc(-1 * var(--pad))",
      "zIndex": "1",
      "marginTop": "auto",
      "marginBottom": "calc(-1 * var(--pad))",
      "padding": "12px 0 var(--pad)",
      "background": "var(--bg)"
    }
  },
  {
    ".countdown": {
      "marginInlineEnd": "auto"
    }
  },
  {
    "button.btn": {
      "minInlineSize": "64px",
      "borderRadius": "16px"
    }
  },
  {
    "button.chip": {
      "borderRadius": "16px"
    }
  },
  {
    ".loading": {
      "display": "flex",
      "alignItems": "center",
      "gap": "8px",
      "color": "var(--text-muted)"
    }
  },
  {
    ".progress-steps": {
      "listStyle": "none",
      "padding": "0",
      "display": "flex",
      "flexDirection": "column",
      "gap": "12px"
    }
  },
  {
    ".progress-steps li": {
      "display": "flex",
      "alignItems": "center",
      "gap": "12px",
      "margin": "0"
    }
  },
  {
    ".step-mark": {
      "flex": "none",
      "width": "20px",
      "height": "20px",
      "display": "grid",
      "placeItems": "center",
      "borderRadius": "50%"
    }
  },
  {
    ".progress-steps [data-status=\"done\"] .step-mark": {
      "color": "var(--text-muted)"
    }
  },
  {
    ".progress-steps [data-status=\"done\"] .step-mark svg": {
      "width": "20px",
      "height": "20px",
      "strokeWidth": "2.25"
    }
  },
  {
    ".progress-steps [data-status=\"waiting\"] .step-mark": {
      "color": "var(--text-muted)"
    }
  },
  {
    ".progress-steps [data-status=\"waiting\"]": {
      "color": "var(--text-muted)"
    }
  },
  {
    ".conflict-browser": {
      "flex": "1 0 10rem",
      "minHeight": "10rem",
      "display": "grid",
      "gridTemplateColumns": "minmax(10rem, 200px) minmax(0, 1fr)",
      "gridTemplateRows": "minmax(0, 1fr)",
      "gap": "16px"
    }
  },
  {
    ".conflict-browser.has-detail": {
      "minHeight": "16rem"
    }
  },
  {
    ".conflict-browser .detail": {
      "minHeight": "0"
    }
  },
  {
    ".detail-header .setting-title": {
      "flex": "1 1 10rem"
    }
  },
  {
    ".detail-header .setting-title h2": {
      "flex": "none"
    }
  },
  {
    ".groups": {
      "display": "flex",
      "flexDirection": "column",
      "gap": "2px",
      "overflowY": "auto",
      "overscrollBehavior": "contain",
      "padding": "2px"
    }
  },
  {
    ".groups button": {
      "width": "100%",
      "minHeight": "36px",
      "padding": "8px 12px",
      "display": "flex",
      "alignItems": "center",
      "justifyContent": "space-between",
      "gap": "8px",
      "textAlign": "start",
      "borderRadius": "16px"
    }
  },
  {
    ".group-count": {
      "color": "var(--text-muted)",
      "fontWeight": "normal",
      "fontVariantNumeric": "tabular-nums"
    }
  },
  {
    ".component-rows": {
      "listStyle": "none",
      "margin": "0",
      "padding": "2px",
      "overflowY": "auto",
      "overscrollBehavior": "contain"
    }
  },
  {
    ".component-rows li": {
      "margin": "0"
    }
  },
  {
    ".component-rows li:last-child": {
      "borderBottom": "0"
    }
  },
  {
    ".component-rows button": {
      "width": "100%",
      "padding": "12px",
      "margin": "2px 0",
      "display": "flex",
      "alignItems": "center",
      "justifyContent": "space-between",
      "gap": "12px",
      "textAlign": "start",
      "borderRadius": "8px"
    }
  },
  {
    ".component-rows button .icon": {
      "color": "var(--text-muted)"
    }
  },
  {
    ".row-text": {
      "display": "flex",
      "flexDirection": "column",
      "gap": "2px",
      "minWidth": "0"
    }
  },
  {
    ".row-status": {
      "fontSize": "12px",
      "lineHeight": "16px",
      "color": "var(--text-muted)"
    }
  },
  {
    ".layout": {
      "flex": "1 0 auto",
      "minHeight": "16rem",
      "display": "grid",
      "gridTemplateColumns": "minmax(10rem, 200px) minmax(0, 1fr)",
      "gap": "16px"
    }
  },
  {
    ".component-rail": {
      "contain": "size",
      "overflowY": "auto",
      "overscrollBehaviorY": "contain",
      "display": "flex",
      "flexDirection": "column",
      "gap": "12px"
    }
  },
  {
    ".component-rail > *": {
      "flex": "none"
    }
  },
  {
    ".component-picker": {
      "display": "none"
    }
  },
  {
    ".component-picker .fui-Select": {
      "minWidth": "0",
      "flex": "1"
    }
  },
  {
    ".detail": {
      "display": "flex",
      "flexDirection": "column",
      "gap": "12px",
      "minWidth": "0"
    }
  },
  {
    ".detail-header": {
      "display": "flex",
      "flexWrap": "wrap",
      "alignItems": "center",
      "gap": "8px 12px",
      "paddingBottom": "12px",
      "borderBottom": "1px solid var(--border-subtle)"
    }
  },
  {
    ".detail-header h2": {
      "flex": "1 1 10rem",
      "minWidth": "0",
      "fontSize": "16px",
      "lineHeight": "22px"
    }
  },
  {
    ".detail-header .icon-button": {
      "marginLeft": "-6px"
    }
  },
  {
    ".choice-actions": {
      "display": "flex",
      "flexWrap": "wrap",
      "gap": "8px"
    }
  },
  {
    ".custom-merge": {
      "display": "flex",
      "flexDirection": "column",
      "flex": "1",
      "gap": "12px",
      "minHeight": "0",
      "minWidth": "0",
      "overflow": "auto"
    }
  },
  {
    ".merge-toolbar": {
      "display": "flex",
      "alignItems": "center",
      "flexWrap": "wrap",
      "gap": "4px 8px",
      "padding": "4px 8px",
      "background": "var(--bg-subtle)"
    }
  },
  {
    ".merge-position": {
      "marginRight": "16px",
      "fontSize": "12px"
    }
  },
  {
    ".custom-merge .merge-editor": {
      "flex": "1 0 170px",
      "minHeight": "170px"
    }
  },
  {
    ".custom-merge .merge-host": {
      "minBlockSize": "0"
    }
  },
  {
    ".merge-progress": {
      "marginLeft": "auto",
      "fontSize": "12px",
      "color": "var(--text-muted)"
    }
  },
  {
    ".merge-result-header": {
      "display": "flex",
      "flexWrap": "wrap",
      "alignItems": "center",
      "justifyContent": "space-between",
      "gap": "4px 16px"
    }
  },
  {
    ".merge-result-header .legend": {
      "fontWeight": "normal",
      "color": "var(--text-muted)"
    }
  },
  {
    ".legend-unreviewed::before": {
      "background": "var(--changed-mark)"
    }
  },
  {
    ".legend-maker::before": {
      "background": "var(--pick-maker)"
    }
  },
  {
    ".legend-template::before": {
      "background": "var(--pick-template)"
    }
  },
  {
    ".legend-both::before": {
      "background": "var(--pick-both)"
    }
  },
  {
    ".legend-edited::before": {
      "background": "var(--pick-edited)"
    }
  },
  {
    ".legend-suggested::before": {
      "background": "var(--pick-suggested)"
    }
  },
  {
    ".suggest": {
      "display": "flex",
      "flexWrap": "wrap",
      "alignItems": "center",
      "gap": "8px 12px"
    }
  },
  {
    ".suggest p": {
      "flex": "1 1 280px",
      "margin": "0"
    }
  },
  {
    ".merge-host .cm-mergeSpacer": {
      "background": "repeating-linear-gradient(135deg, transparent 0 6px, var(--border-subtle) 6px 7px)"
    }
  },
  {
    ".merge-host .cm-line.cm-activeConflict": {
      "boxShadow": "inset 3px 0 0 var(--ring), inset -1px 0 0 var(--ring)"
    }
  },
  {
    ".merge-host .cm-line.cm-activeConflict.cm-activeFirst": {
      "boxShadow": "inset 3px 0 0 var(--ring), inset -1px 0 0 var(--ring), inset 0 1px 0 var(--ring)"
    }
  },
  {
    ".merge-host .cm-line.cm-activeConflict.cm-activeLast": {
      "boxShadow": "inset 3px 0 0 var(--ring), inset -1px 0 0 var(--ring), inset 0 -1px 0 var(--ring)"
    }
  },
  {
    ".merge-host .cm-line.cm-activeConflict.cm-activeFirst.cm-activeLast": {
      "boxShadow": "inset 3px 0 0 var(--ring), inset -1px 0 0 var(--ring), inset 0 1px 0 var(--ring), inset 0 -1px 0 var(--ring)"
    }
  },
  {
    ".merge-host .cm-line.cm-activeConflict.cm-activeGap": {
      "boxShadow": "none",
      "borderTop": "2px dashed var(--ring)"
    }
  },
  {
    ".merge-host .cm-line.cm-activeConflict.cm-activeGapAfter": {
      "boxShadow": "none",
      "borderBottom": "2px dashed var(--ring)"
    }
  },
  {
    ".cm-conflict-unreviewed": {
      "--tone": "var(--changed-mark)"
    }
  },
  {
    ".cm-conflict-maker": {
      "--tone": "var(--pick-maker)"
    }
  },
  {
    ".cm-conflict-template": {
      "--tone": "var(--pick-template)"
    }
  },
  {
    ".cm-conflict-both": {
      "--tone": "var(--pick-both)"
    }
  },
  {
    ".cm-conflict-edited": {
      "--tone": "var(--pick-edited)"
    }
  },
  {
    ".cm-conflict-suggested": {
      "--tone": "var(--pick-suggested)"
    }
  },
  {
    ".merge-host .cm-line.cm-conflictLine.cm-conflict-suggested": {
      "background": "var(--suggested-line)"
    }
  },
  {
    ".merge-host .cm-line.cm-conflictLine": {
      "boxShadow": "inset 3px 0 0 var(--tone)"
    }
  },
  {
    ".merge-host .cm-line.cm-conflictLine.cm-conflict-unreviewed": {
      "background": "var(--changed-line)"
    }
  },
  {
    ".merge-host .cm-line.cm-conflictLine.cm-conflict-active": {
      "boxShadow": "inset 3px 0 0 var(--tone), inset 5px 0 0 var(--ring)"
    }
  },
  {
    ".merge-host .cm-conflictHeader": {
      "padding": "6px 8px 2px 4px",
      "fontFamily": "var(--sans)",
      "fontSize": "12px",
      "lineHeight": "16px",
      "color": "var(--text-muted)"
    }
  },
  {
    ".merge-host .cm-conflictHeader > span": {
      "display": "inline-flex",
      "alignItems": "center",
      "gap": "6px",
      "maxWidth": "100%",
      "padding": "0 8px",
      "border": "1px solid var(--border-subtle)",
      "borderRadius": "999px",
      "background": "var(--bg)",
      "cursor": "pointer"
    }
  },
  {
    ".merge-host .cm-conflictHeader > span::before": {
      "content": "\"\"",
      "flex": "none",
      "width": "8px",
      "height": "8px",
      "borderRadius": "2px",
      "background": "var(--tone)"
    }
  },
  {
    ".merge-host .cm-conflictHeader.cm-conflict-active > span": {
      "color": "var(--text)",
      "borderColor": "var(--ring)",
      "boxShadow": "0 0 0 1px var(--ring)"
    }
  },
  {
    ".merge-editor": {
      "flex": "1",
      "display": "flex",
      "flexDirection": "column",
      "minHeight": "0"
    }
  },
  {
    ".pane-headers": {
      "display": "grid",
      "gridTemplateColumns": "minmax(0, 1fr) minmax(0, 1fr)",
      "gap": "12px"
    }
  },
  {
    ".merge-editor.unified .pane-headers": {
      "gridTemplateColumns": "minmax(0, 1fr)"
    }
  },
  {
    ".pane-header": {
      "padding": "8px 12px",
      "fontSize": "12px",
      "lineHeight": "16px",
      "fontWeight": "var(--semibold)",
      "background": "var(--bg-subtle)",
      "border": "1px solid var(--border-subtle)",
      "borderBottom": "0",
      "borderRadius": "8px 8px 0 0"
    }
  },
  {
    ".legend": {
      "display": "flex",
      "flexWrap": "wrap",
      "gap": "4px 16px"
    }
  },
  {
    ".legend span": {
      "display": "inline-flex",
      "alignItems": "center",
      "gap": "6px"
    }
  },
  {
    ".legend span::before": {
      "content": "\"\"",
      "width": "10px",
      "height": "10px",
      "borderRadius": "2px"
    }
  },
  {
    ".legend-removed::before": {
      "background": "var(--removed-mark)"
    }
  },
  {
    ".legend-added::before": {
      "background": "var(--added-mark)"
    }
  },
  {
    ".merge-host": {
      "flex": "1",
      "minBlockSize": "10lh",
      "contain": "size",
      "display": "grid",
      "gridTemplateRows": "minmax(0, 1fr)"
    }
  },
  {
    ".merge-host .cm-mergeView": {
      "minWidth": "0",
      "overflow": "auto",
      "overscrollBehavior": "contain"
    }
  },
  {
    ".merge-host .cm-mergeViewEditors": {
      "gap": "12px",
      "minHeight": "100%"
    }
  },
  {
    ".merge-host .cm-mergeViewEditor, .merge-host > .cm-editor": {
      "background": "var(--bg)",
      "border": "1px solid var(--border-subtle)",
      "borderTop": "0",
      "borderRadius": "0 0 8px 8px"
    }
  },
  {
    ".merge-host > .cm-editor": {
      "height": "100%",
      "overflow": "hidden"
    }
  },
  {
    ".merge-host > .cm-editor .cm-scroller": {
      "overflow": "auto",
      "overscrollBehavior": "contain"
    }
  },
  {
    ".merge-host .cm-editor": {
      "fontSize": "12px",
      "background": "transparent"
    }
  },
  {
    ".merge-host .cm-editor .cm-content, .merge-host .cm-editor .cm-gutters": {
      "fontFamily": "var(--mono)",
      "lineHeight": "18px"
    }
  },
  {
    ".merge-host .cm-editor.cm-focused": {
      "outline": "2px solid var(--ring)",
      "outlineOffset": "-2px"
    }
  },
  {
    ".merge-host .cm-gutters": {
      "background": "transparent",
      "color": "var(--text-muted)",
      "borderRight": "0"
    }
  },
  {
    ".merge-host .cm-lineNumbers .cm-gutterElement": {
      "padding": "0 8px 0 12px"
    }
  },
  {
    ".merge-host .cm-mergeView .cm-editor.cm-merge-a .cm-changedLine,\r\n.merge-host .cm-mergeView .cm-editor.cm-merge-b .cm-changedLine": {
      "background": "var(--changed-line)"
    }
  },
  {
    ".merge-host .cm-mergeView .cm-editor.cm-merge-a .cm-changedText,\r\n.merge-host .cm-mergeView .cm-editor.cm-merge-b .cm-changedText": {
      "background": "var(--changed-text)",
      "borderRadius": "2px"
    }
  },
  {
    ".merge-host .cm-mergeView .cm-editor.cm-merge-a .cm-changedLineGutter,\r\n.merge-host .cm-mergeView .cm-editor.cm-merge-b .cm-changedLineGutter": {
      "background": "var(--changed-mark)"
    }
  },
  {
    ".merge-host > .cm-editor.cm-merge-b .cm-changedLine": {
      "background": "var(--added-line)"
    }
  },
  {
    ".merge-host > .cm-editor.cm-merge-b .cm-changedText": {
      "background": "var(--added-text)",
      "borderRadius": "2px"
    }
  },
  {
    ".merge-host > .cm-editor.cm-merge-b .cm-changedLineGutter": {
      "background": "var(--added-mark)"
    }
  },
  {
    ".merge-host > .cm-editor.cm-merge-b .cm-deletedChunk": {
      "background": "var(--removed-line)",
      "paddingLeft": "6px"
    }
  },
  {
    ".merge-host > .cm-editor.cm-merge-b .cm-deletedChunk .cm-deletedText": {
      "background": "var(--removed-text)",
      "borderRadius": "2px"
    }
  },
  {
    ".merge-host > .cm-editor.cm-merge-b .cm-deletedLineGutter": {
      "background": "var(--removed-mark)"
    }
  },
  {
    ".merge-host .cm-editor .cm-collapsedLines": {
      "color": "var(--text-muted)",
      "background": "var(--bg-subtle)",
      "fontFamily": "var(--sans)",
      "fontSize": "12px"
    }
  },
  {
    ".tok-propertyName, .tok-definition, .tok-labelName": {
      "color": "var(--tok-key)"
    }
  },
  {
    ".tok-string, .tok-url, .tok-link": {
      "color": "var(--tok-string)"
    }
  },
  {
    ".tok-number": {
      "color": "var(--tok-number)"
    }
  },
  {
    ".tok-keyword, .tok-bool, .tok-atom": {
      "color": "var(--tok-keyword)"
    }
  },
  {
    ".tok-comment, .tok-meta": {
      "color": "var(--tok-comment)",
      "fontStyle": "italic"
    }
  },
  {
    ".tok-heading": {
      "fontWeight": "var(--semibold)"
    }
  },
  {
    ".tok-emphasis": {
      "fontStyle": "italic"
    }
  },
  {
    ".tok-strong": {
      "fontWeight": "var(--semibold)"
    }
  },
  {
    ".app[data-compact]": {
      "--pad": "16px",
      "gap": "12px"
    }
  },
  {
    "[data-compact] .surface": {
      "gap": "12px"
    }
  },
  {
    "[data-compact] .surface-hero .header": {
      "paddingTop": "40px"
    }
  },
  {
    ".app[data-compact] h1": {
      "fontSize": "18px",
      "lineHeight": "24px"
    }
  },
  {
    "[data-compact] .dialog-body": {
      "gap": "16px",
      "padding": "4px 0"
    }
  },
  {
    "[data-compact] .layout": {
      "gridTemplate": "auto minmax(0, 1fr) / minmax(0, 1fr)",
      "gap": "12px",
      "minHeight": "0"
    }
  },
  {
    "[data-compact] .conflict-browser.has-detail": {
      "minHeight": "10rem"
    }
  },
  {
    "[data-compact] .component-rail": {
      "contain": "none",
      "overflow": "visible"
    }
  },
  {
    "[data-compact] .component-rail nav": {
      "display": "none"
    }
  },
  {
    "[data-compact] .component-picker": {
      "display": "flex",
      "alignItems": "center",
      "gap": "8px"
    }
  },
  {
    ".app[data-narrow] .conflict-browser": {
      "gridTemplate": "auto minmax(0, 1fr) / minmax(0, 1fr)",
      "gap": "8px"
    }
  },
  {
    "[data-narrow] .conflict-browser .groups": {
      "flexDirection": "row",
      "overflowX": "auto",
      "overflowY": "hidden",
      "paddingBottom": "4px"
    }
  },
  {
    "[data-narrow] .conflict-browser .groups button": {
      "width": "auto",
      "minHeight": "32px",
      "flex": "none",
      "whiteSpace": "nowrap",
      "border": "1px solid var(--border-subtle)"
    }
  },
  {
    "[data-narrow] .conflict-browser .groups button[aria-pressed=\"true\"]": {
      "borderColor": "var(--bg-muted)"
    }
  },
  "@media (forced-colors: active) {\r\n  .chip[aria-pressed=\"true\"], .groups button[aria-pressed=\"true\"] { outline: 2px solid Highlight; outline-offset: -2px; }\r\n  .progress-steps [data-status=\"done\"] .step-mark { border: 1px solid CanvasText; }\r\n  .legend span::before { border: 1px solid CanvasText; }\r\n}"
]);
