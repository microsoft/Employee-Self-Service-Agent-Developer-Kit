## Command-line fallback

Use this when the MCP tools aren't available or the maker prefers it. The
command-line tool ships with this plugin: `<cli>` below is
`server/starter_package_upgrades/cli.py`, two folders above this skill's folder.
`<kit>` is the Maker Kit folder. Each command prints one JSON object with the
same fields as the tools.

1. `python <cli> --kit-root <kit> open` reads the review and writes each
   mergeable conflict's `maker`, `template` and editable `merged` files under
   `<kit>/.local/starter-package-upgrades/<sessionId>/`.
2. The maker edits the `merged` files they want to use. Write a decisions JSON
   list in that same folder, one entry per conflict:
   `{"selectionId": "...", "resolution": "KeepMaker"}`, or
   `{"selectionId": "...", "resolution": "UseCustom", "mergedFile": "<path from the kit folder>"}`.
3. `python <cli> --kit-root <kit> review --session-id <id> --decisions <file>`
   returns the summary. Show it and get explicit confirmation.
4. `python <cli> --kit-root <kit> apply --review-id <id> --yes` applies it
   once, only after confirmation.
5. For an uncertain result, run `python <cli> --kit-root <kit> reconcile`. Only
   after the maker checks the agent and asks to dismiss, run
   `python <cli> --kit-root <kit> dismiss --yes`.
