# Action: Activate all Workday topics

**Development only.** Require controller status `activeTargetRealm: dev` before
previewing changes or asking either activation question. For Test or Production,
do not run this action, change topic enabled/disabled states, or show the
**Enable Workday topics** or **Confirm Workday topics** questions. Return to
the Runtime guide's read-only verification of the promoted state instead.
Stop if the active realm is unresolved; never assume Development.

Run this action only after the native Workday connection is verified and
bound to the selected agent with end-user authentication.

Every **Message** block is the exact text to show the user. Copy it verbatim.

---

## B.1 — Resolve the complete Workday topic set

Read `workspace/agents/{AGENT_SLUG}/.component-map.json`. This map is the
materialized workspace projection of the source `agent.yml`.

Use `reviewed_workday_topic_schemas` in `scripts/minimalbot_evaluation.py` as
the authoritative inventory for `{AGENT_SCHEMA}`. Resolve every returned
schema against the selected agent's component map.

For every reviewed entry:

- `componentKind` must be `DialogComponent`;
- the exact schema name must be in the authoritative inventory;
- `displayName` must start with `Workday`;
- the mapped path starts with `topics/` and ends with `.mcs.yml`;
- the mapped file exists beneath the selected agent directory.

Reject unsafe paths, duplicate component IDs, missing schema names, any missing
reviewed schema, or an empty result. `push.py --activate` independently
enforces the same exact mapped set and rejects omitted Workday topics or any
selected non-Workday dialog; these instructions are not the only safety
boundary. Select the complete authoritative inventory rather than deriving
the set from a broad display-name search.

Set `{WORKDAY_TOPIC_COUNT}` to the inventory size. Sort the mapped paths and
build `{WORKDAY_TOPIC_ARGS}` as one exact `--only "{path}"` argument per
selected topic.

---

## B.2 — Preview activation

Run from the solution root containing `.local/config.json`:

```powershell
python scripts/push.py {WORKDAY_TOPIC_ARGS} --activate --dry-run --preferred-username "{POWER_PLATFORM_MAKER}"
```

The preview count must equal the selected component-map count. Every previewed
component must be one of the resolved Workday dialog topics. Stop if the count
differs, any non-Workday topic appears, or the command reports pending local
content changes. Content changes require their own scoped review and push;
activation approval never approves topic-content edits.

**Message:**

The Workday connections are ready. I can enable the
**{WORKDAY_TOPIC_COUNT}** Workday topics included with this agent.

**End message.**

Use the `vscode_askQuestions` tool:

```json
[
  {
    "header": "Enable Workday topics",
    "question": "Enable all Workday topics in the active ESS HR agent?",
    "options": [{ "label": "Enable" }, { "label": "Not now" }],
    "allowFreeformInput": false
  }
]
```

Leave the selection unset. Enabling topics is an explicit mutation approval,
not a recommended answer.

If the user selects **Not now**, set `ACTION_RESULT = "cancelled"` and leave
the runtime phase active.

---

## B.3 — Activate and verify

If the user selects **Enable**, run:

```powershell
python scripts/push.py {WORKDAY_TOPIC_ARGS} --activate --yes --preferred-username "{POWER_PLATFORM_MAKER}"
```

`push.py` sends a full `BotComponentUpdate` for each selected topic through the
native MinimalBot components endpoint, preserves the dialog body, sets both
`state` and `status` to `Active`, and rereads every component. Continue when the
command reports that all `{WORKDAY_TOPIC_COUNT}` topics were verified Active.
Retain any returned dependency diagnostics with the live verification evidence,
following the diagnostic-handling contract in `SKILL.md`.

**Message:**

I enabled the Workday topics and verified the change.

1. Refresh the Copilot Studio page.
2. Open `Topics`.
3. Check that all **{WORKDAY_TOPIC_COUNT}** Workday topics show as `On`.

**End message.**

Use the `vscode_askQuestions` tool:

```json
[
  {
    "header": "Confirm Workday topics",
    "question": "After refreshing Copilot Studio, do all Workday topics show as On?",
    "options": [
      { "label": "Yes, all Workday topics show as On" },
      { "label": "No, one or more topics do not show as On" }
    ],
    "allowFreeformInput": false
  }
]
```

Leave the selection unset. This confirmation checks that the maker's refreshed
Copilot Studio page reflects the verified activation; it does not replace the
controller's live reread.

If the maker selects **No**, stop before recording topic activation. Keep the
runtime phase active, preserve the live diagnostics, and repeat the scoped
activation verification before asking the maker to refresh and confirm again.
Do not accept a generic `done` response or continue to runtime-template wiring.

If the maker selects **Yes**, record the live activation evidence:

```powershell
python scripts/workday_connect.py record-topic-activation
```

This controller command resolves the same complete mapped Workday topic set,
authenticates as the recorded maker, and rereads `state` and `status` for every
topic. It accepts no manual boolean evidence. The command records activation as
complete when all mapped topics are Active; topic metadata diagnostics do not
create a runtime blocker by themselves.

Set `ACTION_RESULT = "applied"` and
`WORKDAY_TOPICS_ACTIVATED = true`. On any error or count mismatch, stop and
leave the runtime phase active.
