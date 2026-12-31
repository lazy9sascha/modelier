# modelier for Orca

This plugin shows your quota and the model that modelier selects for each task.

- **Panel `modelier`:** the pools and the tasks. The cells of one tier share a row when they have the same route and effort. `other` is the domain `*`, and `free · name` is a model with the name `name-free`. Select a row, then a domain, to see its other routes.
- **Status bar:** the model for `standard/coding`. Press it to read again.
- **MCP server `modelier`:** for the agents that Orca starts.

The plugin runs `modelier status --json`. It has no selection rule or quota rule of its own, and it saves no data.

Orca can draw only a limited panel. The plugin refuses more than 100 pools, 100 windows in all pools, 48 cells, 100 usage problems, 50 routes in one list of a cell, 20 warnings in a cell or 256 characters in a text. A quote or a backslash counts as two characters.

## Setup

1. In a copy of this repository, run `pip install .`. The version must have the `status` and `mcp` commands.
2. modelier finds your policy in `~/.config/modelier/config.json`, the file that the Claude Code hook also uses. The panel and the MCP server need it.
3. Add this folder in Orca and approve it.
4. Orca can have a shorter `PATH` than your terminal. If the panel cannot find modelier, run `command -v modelier` (Windows: `where modelier`). Put the result in the plugin setting **modelier command**.

The setting does not change the MCP server. That server runs `modelier mcp`, so `modelier` must be in the `PATH` that agents get.

## Check

```sh
orca plugin validate plugins/orca
orca plugin test plugins/orca
orca plugin check plugins/orca
```

The tests use a shell script as a fake command. Tests that need it do not run on Windows.
