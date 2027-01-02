# modelier for Orca

This plugin shows your quota and the model that modelier selects for each task.

- **Panel `modelier`:** two tabs of cards, in Korean when the language of Orca is Korean, or else in English.
  - **Models:** a priority selection (`Performance`, `Balance` or `Saving`), one card for the next leader, and one card for each tier: `Hard` (`frontier`), `Normal` (`standard`), `Quick` (`fast`) and `Tiny` (`trivial`). A card shows the model for `coding`, or for `*` without it, and the next route. **Details** has the other routes, rejections and warnings of each cell of the tier. `other` is the domain `*`.
  - **Usage:** one card for each pool, with the percentage that is left in each window. `RED` pools are last.
  - Models and known pools show with readable names, for example `Claude`, `OpenCode Go` or `Antigravity · Gemini`. A free model has `(free)` after its name, and the ID `auto` has its agent. Other IDs stay as they are.
  - The grades show as `Plenty` (`GREEN`), `Go easy` (`AMBER`), `Stop` (`RED`), `Problem` (`DEGRADED`) and `Unknown` (`UNKNOWN`).
- **Status bar:** the model for `standard/coding`. Press it to read again.
- **MCP server `modelier`:** for the agents that Orca starts.

The plugin runs `modelier status --json`, `modelier leader --json` and `modelier choices --json` at the same time. When you select a priority, it runs `modelier choices priority VALUE --json`, which saves the priority in your `choices.json` file. The plugin has no selection rule or quota rule of its own, stores nothing else, and does not know which agent leads now.

The status shows as soon as its command ends, and the leader card follows. The panel has no leader card while the leader command runs, after it fails (for example with an older modelier or with a policy without `leaders`), or if the leaders make the answer to the panel too large.

Orca can draw only a limited panel. The plugin refuses more than 100 pools, 100 windows in all pools, 48 cells, 100 usage problems, 50 routes in one list of a cell or of the leader object, 20 warnings in a cell or 256 characters in a text. A quote or a backslash counts as two characters. The answer of the worker to the panel must also stay below 1 MiB, as Orca counts it. The plugin refuses a status that is too large for this, and it leaves out leaders that do not fit. For the same reason, the details of only one tier are open at a time.

## Setup

1. Run `pip install git+https://github.com/lazy9sascha/modelier`. The version must have the `status` and `mcp` commands. The leader card also needs the `leader` command, and the priority selection needs the `choices` command.
2. modelier finds your policy in `~/.config/modelier/config.json`, the file that the Claude Code hook also uses. The panel and the MCP server need it.
3. Run `git clone https://github.com/lazy9sascha/modelier`, then `orca plugin install ./modelier/plugins/orca`. Orca shows the access and the command that approves it.
4. Orca can have a shorter `PATH` than your terminal. If the panel cannot find modelier, run `command -v modelier` (Windows: `where modelier`). Put the result in the plugin setting **modelier command**.

The setting does not change the MCP server. That server runs `modelier mcp`, so `modelier` must be in the `PATH` that agents get.

## Check

```sh
orca plugin validate plugins/orca
orca plugin test plugins/orca
orca plugin check plugins/orca
```

The tests use a shell script as a fake command. Tests that need it do not run on Windows.

All panel text is in `src/words.ts`. `orca plugin check` draws the panel only in English, so the tests in `src/panel.test.tsx` draw the Korean panel.
