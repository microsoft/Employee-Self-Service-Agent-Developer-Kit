## Setup check

Upgrades run against an ESS Maker Kit folder (`solutions/ess-maker-skills` in
the ESS Agent Developer Kit) where `/setup` selected a Dev agent. When that
folder's `.github/copilot-instructions.md` is available, apply its shared
completed-setup gate before any upgrade tool or command. If setup isn't ready,
show:

> Before using `/starter-package-upgrades`, open the ESS Maker Kit folder and
> type `/setup` to set up your environment.

and STOP. Questions about what upgrades do don't need setup; answer them
directly.
