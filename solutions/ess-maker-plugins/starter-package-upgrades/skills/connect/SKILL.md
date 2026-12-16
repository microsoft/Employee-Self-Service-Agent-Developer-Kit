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
   infer a new target from another workspace or conversation.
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
   and call `connect_upgrade_account` again with the same arguments when
   they say they're done. Never open the link yourself. If the result is
   still pending, show the message again: it explains how to forward the
   sign-in port. If it returns `sign_in_unavailable`, show its message and
   stop; another link fails the same way.
3. Call `list_upgrade_environments`. Present the returned names, IDs and
   regions as a host-native choice. Ask the user to choose; do not silently
   pick the first or only environment. Call `select_upgrade_environment`
   with `environmentId` set to the exact returned `id` they chose.
4. Call `list_upgrade_agents`. Present names and IDs, explaining any
   ineligible entries. Ask the user to choose an eligible agent, even when
   there is only one. Call `select_upgrade_agent` with `agentId` set to its exact `id`.
   Duplicate names must be distinguished by ID. Only ALM-enrolled Dev
   agents are supported; the service determines upgrade availability.
5. Show the confirmed account, environment and agent, then continue the
   original upgrade request with `open_starter_package_upgrade`.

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
