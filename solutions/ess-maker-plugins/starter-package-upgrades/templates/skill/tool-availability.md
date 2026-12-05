## Tool availability

This plugin provides the `ess-starter-package-upgrades` MCP server. Check
whether `open_starter_package_upgrade` is available in this conversation.

When it's available, continue to **Open the review**.

When it isn't:

1. Ask the maker to run `/mcp` and check `ess-starter-package-upgrades`.
2. If the server failed to start, the usual cause is a Python without the
   Maker Kit requirements. The server's error names the missing package and
   the Python it ran with. Ask the maker to install the requirements for that
   Python, as the plugin's README describes, and then start a new session.
3. Otherwise, or when the maker says **use the command line**, continue with
   **Command-line fallback**.

When a tool returns `workspace_required`, the server couldn't find the Maker
Kit folder. Ask the maker to start Copilot in that folder, or to rebuild the
plugin with `--kit-root` as its README describes. Meanwhile the
**Command-line fallback** works with the folder's path.
