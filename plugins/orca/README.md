# modelier for Orca

This plugin shows your quota and the model that modelier selects for each task.

- **Panel `modelier`:** the pools and the task cells. Select a cell to see its other routes.
- **Status bar:** the model for `standard/coding`. Press it to read again.
- **MCP server `modelier`:** for the agents that Orca starts.

The plugin runs `modelier status --json`. It has no selection rule or quota rule of its own, and it saves no data.

## Setup

1. In a copy of this repository, run `pip install .`.
2. Add this folder in Orca and approve it.
3. Orca can have a shorter `PATH` than your terminal. If the panel cannot find modelier, run `command -v modelier` (Windows: `where modelier`). Put the result in the plugin setting **modelier command**.

The setting does not change the MCP server. That server runs `modelier mcp`, so `modelier` must be in the `PATH` that agents get.

## Check

```sh
orca plugin validate plugins/orca
orca plugin test plugins/orca
orca plugin check plugins/orca
```

The tests use a shell script as a fake command. Tests that need it do not run on Windows.
