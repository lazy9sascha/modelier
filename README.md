# modelier

[한국어](README.ko.md)

The right model for the task, from the quota you have left.

## What it does

- Grades each quota window of each AI subscription as `GREEN`, `AMBER`, `RED` or `UNKNOWN`.
- Selects one route for a task type, and up to two alternatives.
- Explains why each other route was rejected.
- Reads quota from Orca, or from a JSON usage file.
- Reads your policy file, which holds your models, your ranks and your limits.

## What it does not do

- It does not start agents or workers. You get an answer, not a running task.
- It does not ask a provider for its quota directly.
- It does not move a leader, sync a model catalog or run guard hooks.
- It does not check privacy, capabilities or catalog state. The program that calls it does that.

## Requirements

- Python 3.9 or newer.
- No other package. Modelier uses only the Python standard library.
- Orca is optional. A JSON usage file works too.

## Installation

Install from a local copy of this repository:

```sh
pip install .
```

## First run

The example policy uses fictional models. Save this file as `usage.json`:

```json
[
  {"pool": "bistro", "window": "weekly", "used_pct": 20, "window_minutes": 10080,
   "reset_ts": 1893726000, "observed_ts": 1893466200},
  {"pool": "cellar", "window": "weekly", "used_pct": 70, "window_minutes": 10080,
   "reset_ts": 1893639600, "observed_ts": 1893466200}
]
```

Run this from the repository root:

```sh
modelier route --policy examples/policy.json --tier standard --domain coding \
  --usage usage.json --now 2030-01-01T12:00:00+09:00
```

```
primary: gardener: garden-cli garden-sprout, vendor garden, pool garden GREEN, score 8.0 (unmetered)
alternative: cook: bistro-cli bistro-petit, effort high, vendor bistro, pool bistro GREEN, score 13.0 (weekly 20%)
alternative: sommelier: cellar-cli cellar-reserve, effort medium, vendor cellar, pool cellar AMBER, score 131.5 (weekly 70%)
```

`--now` sets the clock, so this example gives the same output every time.

To write your own policy, start from [one subscription](examples/one-subscription.json), [two subscriptions](examples/two-subscriptions.json) or [many subscriptions](examples/many-subscriptions.json). [The policy page](docs/POLICY.md) explains each field.

## How it decides

- Each quota window gets a grade from its used percentage. Your policy file sets the limits.
- Above `red` (85 by default) a window is `RED`. From `amber` (60) to `red` it is `AMBER`. Below `amber` it is `GREEN`.
- The worst window sets the grade of its pool.
- A `RED` pool is not available. Only `--allow-overflow` changes this, and only for a pool that permits paid extra usage.
- A pool with a missing or unknown reading is not available. It is never `GREEN` by default.
- Daily limit: the budget is 14.3% for each day, and only your active hours count. A pool that runs ahead of it gets a penalty.
- Pace can change `GREEN` to `AMBER`. Pace never causes `RED`.
- Quota that resets soon: a weekly window with 16 active hours or less left is expiring if its use is not above a maximum (98% by default). It is `GREEN`, and its weekly use adds no penalty.

## Options

`modelier route` takes these options.

| Option | Meaning |
|---|---|
| `--policy <file>` | The policy file. Necessary. |
| `--tier <tier>` | `trivial`, `fast`, `standard` or `frontier`. Necessary. |
| `--domain <domain>` | The kind of work, for example `coding`. Necessary. |
| `--exclude-vendor <name>` | A vendor to exclude. Can be given more than one time. |
| `--allow-overflow <pool>` | Permits paid extra usage for one pool. Can be given more than one time. |
| `--usage <source>` | `orca` (the default), a file, or `-` for standard input. |
| `--max-age <seconds>` | The maximum age of a reading. The default is 1800. |
| `--now <time>` | The clock for tests. Not valid with `--usage orca`. |
| `--json` | One JSON object. Without it, the output is text for a person. |

## Exit codes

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
- An error message never contains a value from the usage data.

## Status and roadmap

Version 0.1 has one command, `route`. Later versions add `scan` and `plan`, then `handoff` and `failover`. Read [the roadmap](docs/ROADMAP.md) and [the design](docs/DESIGN.md).

## License

[MIT](LICENSE)
