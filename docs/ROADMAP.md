# Roadmap

Modelier is an early version. This page shows what works now and what comes next.

## Works now

| Function | Commands |
|---|---|
| Select a model from your policy and the quota that is left | `route`, `status` |
| Find installed models, read public scores and write a policy | `scan`, `score`, `plan` |
| Keep your preferred models, limits and priority | `choices` |
| Recommend the next leader, or a new model for a stopped worker | `leader`, `failover` |
| Count the quota of work that started a short time ago | `route --reserve`, `reservations`, `release` |
| Show quota and models in Orca, and change the priority | The Orca plugin |
| Warn about a worker start that does not agree with the policy, or stop it | The Claude Code plugin |

## Needs more tests

- `modelier handoff` moves a leader in Orca. The automatic tests use a fake Orca. Read its plan before you use `--apply`.
- The automatic tests run on macOS and Linux. Nobody tested Windows.
- Gemini CLI, Kimi and Cursor have no test with a real account.

## Next

1. Pin or avoid a model in the Orca panel.
2. Add a service in the panel: a subscription, a prepaid balance or a monthly budget.
3. Names for tasks that a person knows, for example new feature, bug fix and review.
4. A budget that moves the effort of all tasks up or down.

To ask for a function, [open an issue](https://github.com/lazy9sascha/modelier/issues).
