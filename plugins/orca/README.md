# modelier for Orca

See the quota you have left and the model to use for each task, in a side panel of Orca.

![The Models and Usage tabs of the panel, with example data](media/screenshot.png)

## What you get

- **Models tab:** the next leader (the agent that gives work to the others), and the model for hard, normal, quick and tiny tasks. Each card also shows what to use if that model is blocked.
- **Priority:** select `Performance` (the best model first), `Balance` (the model and the quota count together) or `Saving` (free models first).
- **Usage tab:** how much is left in each subscription, and when it resets, if Orca or your program gives these values.
- **Status bar:** the model for ordinary code. Press it to read again.
- **Tools for agents (an MCP server):** the agents that Orca starts can ask modelier for a model before they start a worker.

Below each recommended model, the panel shows its main quota pool and the plan name, for example `bistro · Club`. The Usage tab uses the same title. If Orca or an older modelier gives no plan, you see only the pool name.

The panel is in Korean when the language of Orca is Korean, or else in English. The plugin never blocks or starts an agent.

## Setup

1. Install modelier:

   ```sh
   git clone https://github.com/lazy9sascha/modelier
   cd modelier
   pip install .
   ```

2. Save [your own settings](../../README.md#your-own-settings). The panel needs them.
3. Run `orca plugin install lazy9sascha.modelier`, or search for modelier in the plugin settings of Orca. Orca shows the access that the plugin needs and the command that approves it.

**If the panel cannot find modelier:** Orca can have a shorter `PATH` than your terminal. Run `command -v modelier` (Windows: `where modelier`) and put the result in the plugin setting **modelier command**. This setting does not change the tools for agents. For those, `modelier` must be in the `PATH` that agents get.

## What the words mean

| Panel | In modelier | Meaning |
| --- | --- | --- |
| `Hard`, `Normal`, `Quick`, `Tiny` | `frontier`, `standard`, `fast`, `trivial` | The difficulty of the task |
| `Plenty` | `GREEN` | Use it |
| `Go easy` | `AMBER` | Use it less |
| `Stop` | `RED` | The limit is reached |
| `Unknown` | `UNKNOWN` | The quota is not known |
| `other` | the domain `*` | Each type of task without its own line in your policy |

A card shows the model for `coding`, or for `*` if there is no `coding`. Open a card to see the other routes, the rejections and the warnings.

## Details

- The plugin runs `modelier status`, `modelier leader` and `modelier choices`. It has no selection rule or quota rule of its own.
- A priority that you select is saved in your `choices.json` file. The plugin stores nothing else.
- The leader card shows the next leader, not the agent that leads now. It does not show if your policy has no `leaders`, or if the command fails.
- Orca can draw only a limited panel. The plugin refuses more than 100 pools, 100 windows in all pools, 48 cells (one cell is one difficulty with one type of task), 100 usage problems, 50 routes in one list, 20 warnings in a cell or 256 characters in a text (a quote or a backslash counts as two). The full answer must not be larger than 1 MiB.

## Check

```sh
orca plugin validate plugins/orca
orca plugin test plugins/orca
orca plugin check plugins/orca
```

The tests use a shell script as a fake command. Tests that need it do not run on Windows.

The panel labels are in `src/words.ts`. Error and status bar texts are in English. `orca plugin check` draws the panel only in English, so the tests in `src/panel.test.tsx` draw the Korean panel.
