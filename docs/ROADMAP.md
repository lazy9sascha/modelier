# Roadmap

Goal: Modelier finds the models that Orca can start on this machine. It puts them in three tiers and gives each task to a model. When a model reaches its limit, Modelier moves the work.

[The design](DESIGN.md) is the source for version 0.1. The later versions are proposals.

| Version | Result |
|---|---|
| 0.1 | `route`: select a model from a policy file and the remaining quota |
| 0.2 | [Quota types](QUOTA_TYPES.md): each type of subscription and API key has a safe result, also without Orca |
| 0.3 | `scan` and `plan`: list the models, join the scores, and write a policy file |
| 0.4 | Plugin: leaders in Orca, Claude Code and other agents use `modelier` without a manual command |
| 0.5 | `handoff` and `failover`: move a leader or a task to a different model |
| 0.6 | Reservation: `route` counts the quota of work that started a short time ago |

The repository becomes public after version 0.5, when the owner approves it.

## Version 0.3: scan and plan

1. `modelier scan` runs `orca agent installed --json` and `orca agent models --agent <id> --json`. It saves the model IDs and efforts only.
2. A score file gives each model its benchmark scores, the source and the date.
3. `modelier plan` puts each model in one tier and writes a policy file. The user reads this file and approves it. `plan` never replaces an approved file without a question.

| Tier | Work |
|---|---|
| Leader | Plans, high-risk code, approval reviews |
| Middle | Ordinary code |
| Lower | Small edits, sorting, short text |

Rules for `plan`:

- A model in the catalog is not always permitted. The user approves each pair of an agent and a model in a file. The same model can be free with a subscription in one agent and paid with an API key in a different agent. A catalog can also contain models that train on user data.
- A model without a score goes to the lower tier with the mark `unrated`. `plan` never makes a score.
- `plan` never selects the efforts `xhigh` and `max` automatically. The user can select them.
- `plan` uses only Arena for the tier. [The contract](CONTRACT.md#plan) has the limits. Epoch AI and the coding agent index give only warnings.
- Before the release, read the terms of OpenRouter and Artificial Analysis again.
- A score belongs to a model, an effort and a harness. A different harness can give a different result.
- The score suggests a tier. The user makes the decision.
- An agent that cannot start with a selected model gets a mark. In Orca 1.4.326, Devin is one of these agents.

### Score sources

Each source is an official API or dataset. This information is from 2026-12-29.

| Source | Data | Access |
|---|---|---|
| Arena dataset `lmarena-ai/leaderboard-dataset` | Ratings from real use. Separate `code` and `work` categories, with the effort of many models | No key, CC BY 4.0 |
| OpenRouter `GET /api/v1/models` | Artificial Analysis indexes: coding agent, intelligence, strategy and operations | No key, credit to Artificial Analysis |
| Epoch AI `benchmark_data.zip` | Epoch Capabilities Index, with a confidence range. It also has CursorBench, with a score and a cost for each effort | No key, CC BY |
| Terminal-Bench 4.1 | Success rate for each pair of an agent and a model, with the effort and the cost | So far, only the web page is known. Find an official file and its terms first |
| Vals AI | Vals Index and other indexes for professional work | So far, only the web page is known. Read the terms first |
| Artificial Analysis `GET /api/v2/language/agents/coding` | One row for each agent, model and effort | Key. The list of the free tier does not include it |

- Arena is the default. Epoch AI comes next. The other sources are a second opinion. CursorBench is only for a comparison of efforts, because Cursor makes this test and runs it in its own agent. `plan` shows the sources side by side and never makes an average of them.
- If two sources disagree much about a model, `plan` marks it for a decision by the user.
- `plan` shows the source, the date, the effort and the necessary credit.
- The package and the repository contain no score data. Each user gets the scores on their machine. Read all terms again before the release.
- The OpenRouter score is the best of all agents and efforts. It is not the score of one effort.
- Orca and the sources use different model names. Only equal names join automatically, after the same change of case and punctuation. The user can give the name of a source in the file. If a source has more than one build of a model, the model stays `unrated` until the user selects a build.
- If a source is not available, `plan` uses the last saved scores and shows their age.

### Scores for each tier

| Tier | Scores to read |
|---|---|
| Leader | Arena `agent_capability` in `work`, Arena `agent_steerability`, intelligence index, strategy and operations index, Epoch Capabilities Index |
| Middle | Arena `agent_capability` and `agent_task_outcome` in `code`, coding agent index |
| Lower | A minimum Arena `code` score, then cost and time |

- No source measures how well a model leads other agents. The leader scores are only indirect evidence.
- Two leaders in the order must not use the same quota. If they do, one limit stops the two of them.
- Quota has the same importance as score. A leader with a good score and little quota is not the first choice.

### Vendors and quota in a plan

A vendor is the company that made the model. A pool is one quota. The two are different: one vendor can have models in more than one pool.

- The reviewer never has the same vendor as the author. The agent or the pool makes no difference. Claude in a different agent is still the same vendor.
- For each author in the plan, a reviewer from a different vendor must be available. If there is none, `plan` shows an error for that author.
- A high-risk change needs two reviewers from two vendors. The vendor of the author is not one of them.
- Each vendor has one leader, its best model. The other models of this vendor go to the middle tier or lower. The leaders also use different pools. The user can make an exception in the models file.
- When possible, each tier has models from two or more vendors. If one vendor has a failure, the work continues.
- One pool is one budget. If a model has more than one role, such as leader, worker and reviewer, `plan` counts the sum against its pool.
- `plan` shows the pools that many roles use. The user can then move a role to a different pool.
- `route` calculates the remaining quota again at each call. `plan` never writes a quota reading into the policy.
- `route` has `--exclude-vendor` for the reviewer. `--author` accepts the route of the author and excludes its vendor automatically.

### Order by quota

[`prefer`](POLICY.md#prefer) in the policy does this:

- A route over its daily pace is not preferred.
- A route with an expiring pool goes first.
- In one group, the route with more quota left goes first.

`plan` does not write `prefer`. The user adds it to the policy.

## Version 0.4: plugin

- The plugin is thin. It calls the `modelier` command and contains no selection rules.
- It tells the leader to run `modelier route` before the leader starts a worker.
- An optional hook in the agent can stop a worker start that does not agree with the policy. The default is a warning only.
- The Orca plugin in `plugins/orca/` is the main plugin. It shows the quota and the selected models. It also gives the MCP tools `route` and `status` to the agents that Orca starts, so each agent does not need its own plugin.
- The Orca plugin does not refuse a worker start. Orca has the hook `agent.launch.before`, but its documentation names it only for agents in a terminal. Nobody tested it with a worker that starts as a chat.
- The plugin for Claude Code is optional. It can refuse a worker start in Claude Code.
- The command continues to work without the plugin.
- The two plugins are complete. A test of the MCP tools in a live leader chat comes next.

## Version 0.5: handoff and failover

This version has three steps:

1. `modelier leader` tells if a leader must hand off, and to which route. It only reads and recommends. [The contract](CONTRACT.md#leader-function) has the rules. This step is complete.
2. For a worker that stopped at its limit, `modelier failover` selects a new route without that pool. It only reads and recommends. A clear usage limit message or a `RED` pool shows a limit. [The contract](CONTRACT.md#failover-function) has the rules and the [procedure for a leader](CONTRACT.md#failover-procedure-for-a-leader-in-orca). This step is complete.
3. Modelier does the handoff in Orca. The rules below apply to this step.

| Event | Action |
|---|---|
| The pool of a leader is `AMBER` | Give one warning |
| The pool of a leader is `RED` | Prepare a handoff to the next leader |
| A worker reaches its limit | Select a new route without that pool, then start the task again |
| A leader stopped before the handoff | Do a read-only check, then let a new leader take the same Run |

Rules:

- One Run has one leader. A new leader never makes a second Run for the same work.
- If the result of a send is unknown, stop. Do not start a second leader.
- Failover never spends paid extra usage without permission in the policy.
- A 429 response, a timeout or a login error is not proof of a used quota.
- The default is a plan only. An option starts the action.

## Before the release: the panel

The panel of the Orca plugin must be clear for a person who never reads the policy file. The work has three steps:

1. The tabs `Models` and `Usage` replace the tables. Each task level and each service has a card. The panel uses the language of Orca. This step only shows data.
2. The user can pin a model to a task level and select a mode. Modelier saves these selections in a separate file, so a new policy does not remove them.
3. The user can add a service in the panel: a subscription, a prepaid credit or a monthly budget. OpenRouter and DeepSeek come first. The API key stays in the encrypted storage of Orca.

| Mode | Selection |
|---|---|
| Performance | The model with the best score for the task. Pace has no effect |
| Balance | The default. Score and quota count together, as they do now |
| Saving | Free and low-cost models first. The best models stay available for difficult tasks |

Rules for the modes:

- No mode uses a `RED` pool or paid extra use that the policy does not permit.
- No mode changes the rule that a reviewer has a different vendor.
- A minimum score for each task level applies in all modes.
- A pinned model that is not available gives its place to the next model. The panel shows this.
- The panel shows which model each mode selects before the user changes the mode.

### Personal rules

Each user already has instructions for agents, for example in `CLAUDE.md` or `AGENTS.md`. A mode is only the start. Personal rules come before the mode.

| Rule | Example |
|---|---|
| Never use | A model that trains on user data |
| Only for | One vendor for high-risk code |
| Order | A given model first for ordinary code |
| Limit | Stop at 85% of the weekly quota of one service |
| Time | Do not use a service in its expensive hours |

- The user selects these rules in the panel. The policy already has fields for many of them.
- An agent can read the instructions of the user and suggest rules. The user approves each rule. Modelier never changes the instructions.
- Modelier cannot calculate each instruction. The panel lists the instructions that did not become a rule, so the leader must continue to obey them.
- If two rules disagree, the stricter rule applies, and the panel shows the conflict.

### Ideas from pstack

The skills `poteto-mode` and `setup-pstack` give a model to each role. Modelier uses these ideas and adds the quota:

- **Role names that a person knows.** The panel uses names such as new feature, bug fix, performance, text, small edit and review. Each name refers to a tier and a domain of the policy.
- **Effort is a separate selection.** The mode selects the model. The budget (large, medium or small) moves the effort of all roles by zero, one or two steps. It never goes above the limit of the policy.
- **Defaults for each role.** The file contains only the changes of the user. If the user removes a change, the role uses the default again.
- **Setup in one pass.** Modelier finds the models and asks for the mode and the budget. It then shows the full table. The user accepts it or changes one role.
- **One step at a time.** A difficult task gets one more step of effort. A routine task gets less. A more expensive model comes only after two failed attempts, and only if the user permits it.
- **More than one reviewer.** A review role can have a list of models from different vendors.

## Version 0.6: reservation

A quota reading does not show the work that started a moment ago. If a leader starts four workers together, `route` can give all four the same pool. A reservation prevents this.

1. The leader selects a route and asks for a reservation. `modelier` saves a small percentage for each quota window of that pool.
2. `route` adds the open reservations to the used percentage. It then calculates the grade.
3. A reservation ends when the worker stops, when a newer reading includes its use, or after a time limit.

Rules:

- `route` without the reservation option saves nothing. A question about a route never uses quota.
- The user sets the percentage for each tier in the policy. `modelier` never makes an estimate without this value.
- A reservation can only make a grade worse. It never makes a pool available.
- A reservation never causes a leader handoff or a failover. Only a real reading can do that.
- Two calls at the same time must not lose a reservation. The file needs a lock.
- If the file is damaged, `route` gives a warning and uses only the readings.
- The file contains no account IDs, emails or prompts.

OrcaCompass has a similar function. Read its documentation before the design, but do not copy its code.
