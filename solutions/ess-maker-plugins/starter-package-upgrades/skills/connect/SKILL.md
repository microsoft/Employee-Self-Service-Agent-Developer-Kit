---
name: connect
description: >-
  Connect the standalone starter-package upgrade plugin: sign in to Microsoft,
  list environments, and select the user's Dev agent. Use before an upgrade
  when no target is selected, when sign-in expires, or when switching accounts,
  tenants, environments or agents. Not for Workday or ServiceNow integrations.
---

# Connect for starter package upgrades

This plugin is self-contained. Do not look for a repository, ADK setup files,
workspace roots, or other skills. Never run `/setup` or ask for a password,
access token, client secret, or credentials pasted into chat.

1. Call `get_upgrade_connection`. Show any selected account, tenant,
   environment and agent. Reuse only the target the user intends; never
   infer a new target from another workspace or conversation. If
   `signIn.status` is `pending`, show `signIn.message` and wait for the
   browser sign-in, even if the previous account is still shown.
2. When disconnected, the user asks to change accounts, or sign-in expired,
   call `connect_upgrade_account`. Microsoft handles account selection and
   consent in the browser. Do not ask for a username first. Omit `tenantId`
   unless the user selected a specific tenant. Use `switchAccount: true`
   for an explicit account change. The default service ring is `prod`;
   change it only when the user explicitly requests another service ring.
   Service ring and agent Dev/Test/Prod realm are different concepts.
   If the result includes `credentialNotice`, show it to the user.
   In a remote connection (such as Copilot Cowork), the result is
   `sign_in_pending` with a sign-in link. Show its message, with the link
   exactly as returned, ask the user to open the link in their own browser,
   and check `get_upgrade_connection` when they say they're done. Never
   open the link yourself. If `signIn.status` is `pending`, show
   `signIn.message` and wait. On failure, show the error and stop; never
   continue with a previous account. A new link won't fix `sign_in_unavailable`.
3. Call `list_upgrade_environments`. Present the returned names, IDs and
   regions as a host-native choice. Ask the user to choose; do not silently
   pick the first or only environment.
4. For **a remote preview**, when `list_upgrade_agents` accepts
   `environmentId`, pass the exact environment ID they chose to that tool.
   Don't call either `select_` tool: this preview doesn't set the saved target.
   For a local connection, an explicit request to set the target, or recovery
   of a previous upgrade, call `select_upgrade_environment` with the chosen
   `environmentId`, then `list_upgrade_agents` without arguments.
5. Present names and IDs, explaining any ineligible entries. Ask the user
   to choose an eligible Dev agent, even when there is only one. Distinguish
   duplicate names by ID. Show the chosen account, environment and agent.
   For a remote preview, pass both `environmentId` and `agentId` to
   `open_starter_package_upgrade` using the exact IDs they chose. For the
   saved-target flow, call `select_upgrade_agent` with the chosen `agentId`
   and resume the original request using that target.

Selection changes invalidate previous preview/confirmation bindings. Do not
reuse decisions from the previous target. Permission errors
are not an empty inventory: for 403, ask the tenant administrator for
environment and agent editor access. For an expired session, reconnect;
never silently switch accounts or start a sign-in partway through a review.

In a remote host such as Copilot Cowork, the tools come from the server the
user runs on their own computer or in their own codespace. If they're missing,
ask the user to start that server (`server.py --serve`) and check the
connector; the CLI below isn't available there.

If a local host does not expose these MCP tools, use the plugin's CLI:

```text
uv run --python 3.12 --script <plugin-folder>/server/server.py --cli connection
uv run --python 3.12 --script <plugin-folder>/server/server.py --cli connect
uv run --python 3.12 --script <plugin-folder>/server/server.py --cli environments
uv run --python 3.12 --script <plugin-folder>/server/server.py --cli select-environment --environment-id <returned-id>
uv run --python 3.12 --script <plugin-folder>/server/server.py --cli agents
uv run --python 3.12 --script <plugin-folder>/server/server.py --cli select-agent --agent-id <returned-id>
```

Resolve `<plugin-folder>` from this skill's installed location, never from
the current workspace. The commands print JSON and use the same private
state as the MCP tools. Missing `uv` is a runtime prerequisite: report it;
do not substitute an ADK installation or another workspace's Python.
