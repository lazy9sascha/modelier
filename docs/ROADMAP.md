# Roadmap

Goal: Modelier finds the models that Orca can start on this machine. It puts them in three tiers and gives each task to a model. When a model reaches its limit, Modelier moves the work.

[The design](DESIGN.md) is the source for version 0.1. The later versions are proposals.

| Version | Result |
|---|---|
| 0.1 | `route`: select a model from a policy file and the remaining quota |
| 0.2 | `scan` and `plan`: list the models, join the scores, and write a policy file |
| 0.3 | `handoff` and `failover`: move a leader or a task to a different model |

## Version 0.2: scan and plan

1. `modelier scan` runs `orca agent installed --json` and `orca agent models --agent <id> --json`. It saves the model IDs and efforts only.
2. A score file gives each model its benchmark scores, the source and the date.
3. `modelier plan` puts each model in one tier and writes a policy file. The user reads this file and approves it. `plan` never replaces an approved file without a question.

| Tier | Work |
|---|---|
| Leader | Plans, high-risk code, approval reviews |
| Middle | Ordinary code |
| Lower | Small edits, sorting, short text |

Rules for `plan`:

- A model in the catalog is not always permitted. The user approves each provider, because a catalog can contain paid models and models that train on user data.
- A model without a score goes to `unrated`. `plan` never makes a score.
- A score belongs to a model, an effort and a harness. A different harness can give a different result.
- The score suggests a tier. The user makes the decision.
- An agent that cannot start with a selected model gets a mark. In Orca 1.4.326, Devin is one of these agents.

**Score source.** The coding agent index of Artificial Analysis is available through two official APIs. This information is from 2026-12-29.

| API | Data | Access |
|---|---|---|
| OpenRouter `GET /api/v1/models` | `benchmarks.artificial_analysis.coding_agent_index`: the best score of each model | No key |
| Artificial Analysis `GET /api/v2/language/agents/coding` | One row for each agent, model and effort, with cost and time | Key. The list of the free tier does not include it |

- Version 0.2 uses the OpenRouter API as the default. The second API is an option for a user with a key.
- `plan` shows the source, the date and a credit to Artificial Analysis. Both APIs ask for this credit.
- The package and the repository contain no score data. Each user gets the scores on their machine. Read the terms of both services again before the release.
- The OpenRouter score is the best of all agents and efforts. It is not the score of one effort.
- Orca and OpenRouter use different model IDs. A reviewed table joins them. An ID without a sure match goes to `unrated`.
- Some IDs do not show the model build. For example, `deepseek-v4.1-flash` has two builds with different scores. Such an ID also goes to `unrated`.
- If the API is not available, `plan` uses the last saved scores and shows their age.

## Version 0.3: handoff and failover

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
