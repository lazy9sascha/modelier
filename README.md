# modelier

[한국어](README.ko.md)

The right model for the task, from the quota you have left.

![The modelier panel in Orca: the selected model for each task, and the quota left](plugins/orca/media/screenshot.png)

The panel in [Orca](#see-your-quota-and-models-in-orca), with example data. Modelier also works from the command line, without Orca.

## What it does

- Supports subscriptions with time limits, request counts, monthly budgets, prepaid balances and pools without a limit.
- Grades each quota window of each AI subscription as `GREEN`, `AMBER`, `RED` or `UNKNOWN`.
- Selects one route for a task type, and up to two alternatives.
- Explains why each other route was rejected.
- Reads quota from Orca, JSON files, standard input and programs you choose.
- Reads your policy file, which holds your models, your ranks and your limits.

## What it does not do

- It does not start agents or workers. You get an answer, not a running task.
- It asks only OpenRouter and DeepSeek for a balance directly, and only if your policy tells it to. It reads other quota from Orca, a file or your program.
- It does not move a leader by itself. `modelier handoff` shows a plan, and it moves the leader only with `--apply`.
- It does not check if a service protects your data or if a model can do the task. Decide that before you permit a model.

## Requirements

- Python 3.9 or newer.
- No other package. Modelier uses only the Python standard library.
- The scan requires Orca. For routing, a JSON usage file works too.

## Installation

```sh
git clone https://github.com/lazy9sascha/modelier
cd modelier
pip install .
```

Run the other commands on this page in this folder too, because the examples are there. Without the examples, `pip install git+https://github.com/lazy9sascha/modelier` is sufficient.

## Which services work

[Orca](https://orca.dev) is an app that runs coding agents with your own subscriptions, and it shows the quota of each one. Modelier reads quota through Orca, from a file or from your own program. Without Orca, a subscription such as Claude or Codex needs a file or a program that gives its quota.

| Service | Quota |
|---|---|
| Claude, Codex, Antigravity, Grok, OpenCode Go, MiniMax, Copilot | Through Orca. Tested with real accounts |
| Other services that Orca shows, for example Gemini CLI, Kimi and Cursor | Through Orca, when it has a value. Not tested |
| OpenRouter and DeepSeek API keys | Modelier can read the balance itself |
| Other API keys with a prepaid balance or a monthly budget | With a file or [your own program](#use-your-own-program-without-orca) |
| Local models | No quota is necessary |

[The quota types page](docs/QUOTA_TYPES.md) explains each type.

## First run

The examples use fictional models. `examples/policy.json` lists the models, and `examples/usage.json` shows how much of each subscription is used.

```sh
modelier route --policy examples/policy.json --tier standard --domain coding \
  --usage examples/usage.json --now 2030-01-01T12:00:00+09:00
```

```
primary: gardener: garden-cli garden-sprout, vendor garden, pool garden GREEN, score 8.0 (unmetered)
alternative: cook: bistro-cli bistro-petit, effort high, vendor bistro, pool bistro GREEN, score 13.0 (weekly 20%)
alternative: sommelier: cellar-cli cellar-reserve, effort medium, vendor cellar, pool cellar AMBER, score 131.5 (weekly 70%)
```

`primary` is the model to use, and `alternative` is the next one. A lower score is better. `--now` sets the clock, so this example gives the same output every time. Do not use it with real quota.

| Word | Meaning |
|---|---|
| route | One agent and one model that you permit, for example `cook` |
| pool | One quota. Two models of the same subscription can share it |
| window | The period of a limit, for example 5 hours or a week |
| tier | The difficulty of the task: `trivial`, `fast`, `standard` or `frontier`. The panel shows `Tiny`, `Quick`, `Normal` and `Hard` |
| domain | The kind of work, for example `coding` or `review` |
| `GREEN`, `AMBER`, `RED` | Enough quota, go easy, full. The panel shows `Plenty`, `Go easy` and `Stop` |
| `UNKNOWN` | No reliable reading, so the pool is not used |
| unmetered | A pool without a limit |

## Your own settings

This example is for a person with Claude and Codex in Orca. Write the models that you permit in `my-models.json`:

```json
{"schema": 1, "models": [
  {"agent": "claude", "model": "claude-opus-5-6", "vendor": "anthropic", "pool": "claude", "tier": "leader"},
  {"agent": "claude", "model": "claude-sonnet-5-6", "vendor": "anthropic", "pool": "claude", "tier": "middle"},
  {"agent": "codex", "model": "gpt-6.3-astra", "vendor": "openai", "pool": "codex", "tier": "leader"}
]}
```

`modelier scan --agent claude` shows the exact model names. Use `leader` for your best models, `middle` for ordinary code and `lower` for small work. Then run these commands:

```sh
mkdir -p ~/.config/modelier
modelier scan --out my-scan.json
modelier score --models my-models.json --scan my-scan.json --out my-scores.json
modelier plan --models my-models.json --scores my-scores.json --out ~/.config/modelier/policy.json
echo '{"schema": 1, "policy": "policy.json"}' > ~/.config/modelier/config.json
modelier route --tier standard --domain coding
```

Now `route` uses your real quota, and you do not have to give `--policy`. The path in `config.json` starts at the folder of that file. `score` downloads public benchmark scores. If it prints `missing from the scan`, the model name is wrong: correct it before you run `plan`. If `plan` warns that high-risk changes do not have two reviewers, you can continue, or add a model of a third vendor. `plan` never replaces a file, so remove or rename the old policy before you make a new one.

The `pool` is the quota that a model uses. With Orca, these are the names:

| Subscription | `pool` | Windows |
|---|---|---|
| Claude | `claude` | `5h`, `weekly` |
| Codex | `codex` | `5h`, `weekly` |
| Antigravity | `antigravity_gemini`, `antigravity_3p` | `5h`, `weekly` |
| Grok | `grok` | `weekly` |
| OpenCode Go | `opencode_go` | `5h`, `weekly`, `monthly` |
| MiniMax | `minimax` | `5h`, `weekly` |
| Copilot | `copilot` | `chat`, `completions` |

To write your own policy, start from [one subscription](examples/one-subscription.json), [two subscriptions](examples/two-subscriptions.json) or [many subscriptions](examples/many-subscriptions.json). [The policy page](docs/POLICY.md) explains each field. If you get an error or no route, read [the troubleshooting page](docs/TROUBLESHOOTING.md).

## Scan installed agents

Run `modelier scan` to see how many models Orca lists for each installed agent.
Use an agent ID from that list to see its models and the effort levels (how much a model thinks) you can select.
This example saves the result for Claude as JSON.

```sh
modelier scan --agent claude --out claude-scan.json
```

A listed model is not always permitted or free. Check the provider's terms and prices before use.

## Look up benchmark scores

Copy [the fictional models file](examples/models.json) to `models.json`. List only the agent
and model pairs you approve. If you have Orca, save a scan first.

```sh
modelier scan --out scan.json
modelier score --models models.json --scan scan.json --out scores.json
```

The command matches names on your machine. It shows Arena scores, the Epoch Capabilities
Index, CursorBench results and three Artificial Analysis indexes: coding agent, intelligence,
and strategy and operations. Arena and CursorBench keep each effort separate. CursorBench also
shows the cost per task in US dollars when available.

The Artificial Analysis indexes come from [Artificial Analysis](https://artificialanalysis.ai)
through the public model list of OpenRouter. It needs no key. Each index is the best result of
all agents and efforts, not the result of one effort.

Use `--scan` to check versions. A mismatch leaves out scores from that source only.
After you check the version yourself, you can give the exact names in `models.json`. For example,
the second model in the sample file uses these names.

```json
{"agent": "orchard-cli", "model": "press/sprout-free",
 "names": {"arena": "Sprout-20300101", "epoch": "Sprout 0101", "openrouter": "sprout-0101"}}
```

Without `--models`, the command uses the models of your active policy.

Without Orca, skip the scan and omit `--scan`. Use `--refresh` to update the
[cached scores](docs/CONTRACT.md#score) before 24 hours pass. If a download fails,
the command warns you and uses the last copy of that source when available.

## Plan your tiers

`modelier plan` puts each approved model in a tier and writes a policy file for `route`.

| Tier | Work |
|---|---|
| Leader | Plans, high-risk code and reviews |
| Middle | Ordinary code |
| Lower | Small edits, sorting and short text |

First give each model in `models.json` a `vendor` (the company that made it) and a `pool`
(the quota that it uses). Then run these commands.

```sh
modelier plan --models models.json --scores scores.json
modelier plan --models models.json --scores scores.json --out policy.json
```

The first command only shows the result. Read it, then save the policy under a new name with
`--out`. The command never replaces a file. It does not use the network or read your quota.

The scores only suggest a tier. To decide yourself, add `"tier": "leader"`, `"middle"` or
`"lower"` to a model. You can also set its `effort`. The plan needs at least one leader. If the
scores give none, give one model the tier `leader`. Add `--scan scan.json` to use only the
efforts that your agent lists. [The contract](docs/CONTRACT.md#plan) has all the rules.

The plan does not select `xhigh` or `max` by itself, because they cost much more. When the score
comes from one of them, the plan shows this and uses `high` from your scan, or no effort. To use
`xhigh` or `max`, set the `effort` of the model.

## When a leader or a worker reaches its limit

The leader is the agent that divides the work. Give your leaders in the policy field [`leaders`](docs/POLICY.md). Then ask if the present leader must hand off:

```sh
modelier leader --policy examples/policy.json --current chef --usage examples/usage.json \
  --now 2030-01-01T12:00:00+09:00
```

When a worker stops at its limit, ask for a new route without that quota:

```sh
modelier failover --policy examples/policy.json --tier standard --domain coding \
  --failed cook --limit-reached --usage examples/usage.json --now 2030-01-01T12:00:00+09:00
```

The two commands only recommend. They never start or stop an agent.

## Save your own choices

`modelier` keeps your preferred models, forbidden models, limits and notes in `~/.config/modelier/choices.json`. A new policy never removes them.

```sh
modelier choices pin codex/gpt-6.3-astra --tier standard --domain coding
modelier choices avoid --vendor openai --tier trivial --note "Too slow"
modelier choices limit claude --window weekly --stop-at 80
modelier choices priority saving
modelier choices
```

The priority is `performance` (the best model first), `balance` (the default) or `saving` (free models first).

These commands need [your own settings](#your-own-settings). `--stop-at 80` uses that quota only up to 80%. [The choices page](docs/CHOICES.md) has the details.

## See your quota and models in Orca

The Orca plugin adds a side panel with your quota and the model that `modelier` selects for each task. The status bar shows the model for ordinary code. The plugin also gives the tools `route`, `status`, `leader` and `failover` to the agents that Orca starts, so a leader can ask for a model before it starts a worker. It never blocks a start.

1. Install the `modelier` command, so that Orca and your agents can find it in `PATH`.
2. Save [your own settings](#your-own-settings).
3. Run `orca plugin install lazy9sascha.modelier`, or search for modelier in the plugin settings of Orca. Orca shows the access that the plugin needs and the command that approves it.

[The plugin guide](plugins/orca/README.md) has the details.

## Check each worker start in Claude Code

The plugin checks each `orca orchestration worker-start` before Claude Code runs it. It compares the start with your policy and the quota you have left. All other commands pass without a check.

1. Install the `modelier` command, so that Claude Code can find it in `PATH`.
2. Save the path of your policy in `~/.config/modelier/config.json`:

   ```json
   {"schema": 1, "policy": "policy.json", "mode": "warn"}
   ```

3. Run these commands from a local copy of this repository:

   ```sh
   claude plugin marketplace add .
   claude plugin install modelier@modelier
   ```

With `warn`, the leader gets a warning and the command runs. With `block`, Claude Code refuses a start that does not agree with the policy, for example a model with a full quota. If the hook cannot read a command with certainty, it says `not checked` and never refuses it.

The plugin also has a skill that tells the leader to run `modelier route` first and to name the task:

```sh
MODELIER_TASK=standard/coding orca orchestration worker-start --agent bistro-cli --model bistro-petit --effort high --spec-file task.md
```

The hook reads quota from the same sources as `modelier route`. It is a help for a leader that follows the rules, not a security limit. [The contract](docs/CONTRACT.md#hook) has the details.

## Use your own program without Orca

Save this example as `usage.py`. Replace the fictional service URL and adapt the response fields to your service. Set `BISTRO_KEY` in your environment. Keep its value out of the policy and command line.

```python
import json
import os
from urllib.request import Request, urlopen

request = Request("https://bistro.invalid/usage",
                  headers={"Authorization": "Bearer " + os.environ["BISTRO_KEY"]})
with urlopen(request, timeout=10) as response:
    data = json.load(response)
print(json.dumps([{"pool": "bistro", "window": "weekly",
                   "used_pct": data["percent"], "observed_ts": data["updated_seconds"]}]))
```

```sh
modelier route --policy examples/policy.json --tier standard --domain coding \
  --usage-command 'python3 usage.py'
```

To use the program in each command, the hook and the panel, name it one time in `~/.config/modelier/config.json`:

```json
{"schema": 1, "policy": "policy.json", "usage_commands": [["~/bin/usage.py"]]}
```

Make the file executable and give it a `#!` line.

Run only programs you trust. A usage program must not leave processes running in the background. Modelier stops the process group when the program exits. This option requires POSIX process groups, available on macOS and Linux. Each program runs without a shell and gets 30 seconds to print up to 1 MiB of usage JSON. A failed program gives a numbered `command_failed` problem and disables blind selection for this run.

Combine sources by repeating the options. Give each pool in only one file or program. Add `--usage orca` to read the remaining pools from Orca.

## How it decides

- Each quota window gets a grade from its used percentage. Your policy file sets the limits.
- Above `red` (85 by default) a window is `RED`. From `amber` (60) to `red` it is `AMBER`. Below `amber` it is `GREEN`.
- The worst window sets the grade of its pool.
- A `RED` pool is not available. Only `--allow-overflow` changes this, and only for a pool that permits paid extra usage.
- A pool with a missing or unknown reading is not available. It is never `GREEN` by default.
- Daily limit: the budget is 14.3% for each day, and only your active hours count (all hours, without the `quiet_hours` in your policy). A pool that runs ahead of it gets a penalty.
- Pace can change `GREEN` to `AMBER`. Pace never causes `RED`.
- Quota that resets soon: a weekly window with 16 active hours or less left is expiring if its use is not above a maximum (98% by default). It is `GREEN`, and its weekly use adds no penalty.

## Options

`modelier route` takes these options.

| Option | Meaning |
|---|---|
| `--policy <file>` | The policy file. Without it, `route` uses `~/.config/modelier/config.json`. |
| `--tier <tier>` | `trivial`, `fast`, `standard` or `frontier`. Necessary. |
| `--domain <domain>` | The kind of work, for example `coding`. Necessary. |
| `--author <route>` | Exclude the vendor of the route that wrote the work under review. Repeat for each author. You can also use `--exclude-vendor`. |
| `--exclude-vendor <name>` | A vendor to exclude. Can be given more than one time. |
| `--allow-overflow <pool>` | Permits paid extra usage for one pool. Can be given more than one time. |
| `--usage <source>` | `orca`, a file, or `-` for standard input. Repeatable. Orca is the default when neither source option is given. |
| `--usage-command <text>` | A program and arguments that supply usage JSON. Repeatable. |
| `--max-age <seconds>` | The maximum age of a reading. The default is 1800. |
| `--now <time>` | The clock for tests. Requires file or standard input sources only. |
| `--json` | One JSON object. Without it, the output is text for a person. |

## Route exit codes

| Code | Meaning |
|---|---|
| 0 | A route is available. |
| 3 | No route is available. |
| 2 | An option, the policy or the usage file is not valid. |

## Privacy

- It reads only `result.rateLimits` from `orca account list --json`.
- It copies only the used percentage, the window length, the reset time and the update time.
- It never copies an email, an account ID, a plan, an error text or a description.
- It never writes the raw Orca output to a file, a log or an error message.
- Errors omit command text and program output. A duplicate pool error names only pools in the policy.

## Status and roadmap

This is an early version, and its commands can change. The present commands are `route`, `status`, `leader`, `failover`, `scan`, `score`, `plan`, `choices`, `handoff`, `reservations`, `release`, `hook` and `mcp`. [The roadmap](docs/ROADMAP.md) has the next steps.

## License

[MIT](LICENSE)
