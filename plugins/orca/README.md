# modelier for Orca

See the quota you have left, the model to use for each task, your saved settings and the active rules, in a side panel of Orca.

![The Models and Usage tabs of the panel, with example data](media/screenshot.png)

## What you get

- **Models tab:** one compact box for the next leader, and one box with the four task levels (`Hard`, `Normal`, `Quick`, `Tiny`). Open a row to see alternatives, rejections and warnings.
- **Priority:** select `Performance` (the best model first), `Balance` (the model and the quota count together) or `Saving` (free models first) in one horizontal row.
- **Usage tab:** one compact block per subscription with the quota left and reset time, with `RED` pools last and usage problems in one callout at the top.
- **Settings tab:** view and remove preferred models, avoided models, quota limits and notes, and add new preferences, exclusions or limits below them. Removal requires a second press on the same row.
- **Rules tab:** public scores of the models in your policy, from Arena, Epoch AI and Artificial Analysis, with their ranks, sources and time. They are a reference: your policy sets the order. The tab also shows where each pool's quota comes from, what the grades and limits mean and how a model is selected.
- **Status bar:** the model for ordinary code. Press it to read again.
- **Tools for agents (an MCP server):** the agents that Orca starts can ask modelier for a model before they start a worker.

![The Rules tab with the public scores of five models](media/scores.png)

Below each recommended model, the panel shows its main quota pool and the plan name, for example `bistro · Club`. The Usage and Rules tabs use the same title. If Orca or an older modelier gives no plan, you see only the pool name.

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

A row shows the model for `coding`, or for `*` if there is no `coding`. Open a row to see the other routes, the rejections and the warnings.

## Details

- The plugin runs `modelier status`, `modelier leader`, `modelier score` (only when you open the Rules tab) and `modelier choices` (including `priority`, `pin`, `avoid`, `limit` and `remove` when you edit settings). It has no selection rule or quota rule of its own.
- Priority and settings that you change in the panel are saved in your `choices.json` file. The plugin keeps only the active tab and open row in Orca's UI state.
- The leader box shows the next leader, not the agent that leads now. It does not show if your policy has no `leaders`, or if the command fails.
- Orca can draw only a limited panel. The plugin refuses more than 100 pools, 100 windows in all pools, 48 cells (one cell is one difficulty with one type of task), 100 usage problems, 50 routes or choice items in one list, 20 warnings in a cell, 500 characters in a note or 256 characters in a status text (there, a quote or a backslash counts as two). The full answer must not be larger than 1 MiB.

## Check

```sh
orca plugin validate plugins/orca
orca plugin test plugins/orca
orca plugin check plugins/orca
```

The tests use a shell script as a fake command. Tests that need it do not run on Windows.

The panel labels are in `src/words.ts`. Error and status bar texts are in English. `orca plugin check` draws the four tabs only in English, so the tests in `src/panel.test.tsx` draw the panel in Korean and English.
