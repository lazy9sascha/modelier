# Modelier: design for version 0.1

Status: approved for work. `policy.py` and `grade.py` are complete.

## Purpose

Modelier selects the agent, model and effort for one task. It uses the remaining quota of each subscription. It gives one JSON answer and the reason for it. It does not start workers.

Two public projects do similar work: `alexfengrui/agent-quota-router` (Python, MIT) and `UberMetroid/agy-router` (Go, Apache-2.0). The READMEs of these projects show these differences:

- It reads live quota from Orca. `agent-quota-router` gets its readings from the caller.
- It is a selector only. `agy-router` also runs workers, worktrees and reviews.
- It counts active hours, so a night does not look like time to spend quota. The two READMEs do not describe this function.

## Scope

| In version 0.1 | Not in version 0.1 |
|---|---|
| Grade each quota window | Leader handoff |
| Select a route by tier, domain and exclusions | Guard hooks |
| Read a policy file | Model catalog sync |
| Read quota from Orca, or from a JSON file | OpenCode Go cap estimates |
| Explain each rejected route | Direct probes of Devin, MiniMax and Vercel |

The items on the right stay in the private `.agents` repository.

## Command

```sh
modelier route --policy policy.json --tier standard --domain coding \
  --exclude-vendor anthropic --usage orca --json
```

- `--usage orca` runs `orca account list --json`. `--usage <file>` reads a normalized file. `-` reads standard input.
- `--now <ISO time>` sets the clock for tests.
- `--allow-overflow <pool>` permits paid extra usage for one pool. The default is no permission.
- Exit 0: a route is available. Exit 3: no route is available. Exit 2: the input or the policy is not valid.

```json
{
  "schema": 1,
  "primary": {
    "agent": "codex", "model": "example-model", "effort": "medium",
    "vendor": "openai", "pool": "codex", "grade": "GREEN", "score": 41.5,
    "reason": "weekly 14%, on pace"
  },
  "alternatives": [],
  "rejected": [{"agent": "claude", "model": "example", "reason": "excluded_vendor"}]
}
```

`agent`, `model`, `effort` and `reason` have the same names as in the hook proposal of `stablyai/orca#21747`. The final hook can be different.

## Structure

| Module | Work | Source today |
|---|---|---|
| `grade.py` | Grade, pace, active hours, expiring windows | `quota_grade.py`, `classify_usage`, `weekly_pace`, `metered_pool` |
| `route.py` | Filter, score, sort, select three routes | Core of `compute_route_plan` |
| `policy.py` | Load and check the policy file | Data from `tier_map.py` |
| `usage_orca.py` | Change Orca output to normalized readings | Part of `load_orca_quotas` |
| `cli.py` | Arguments and output | Part of `run_route` |

`grade.py` and `route.py` are pure. They get the time, the readings and the policy as arguments. They do not read files or start commands. The package uses only the Python standard library and supports Python 3.9, because the guards run with `/usr/bin/python3`.

## Normalized reading

```json
{"pool": "codex", "window": "weekly", "used_pct": 14.0, "window_minutes": 10080,
 "reset_ts": 1893456000, "observed_ts": 1893000000}
```

Orca output contains account emails and IDs. `usage_orca.py` copies only the fields above. It never writes the raw output to a file, a log or an error message.

If the newest reading of a window is missing, too old or not a valid number, `usage_orca.py` asks Orca for a new reading one time. If the new reading is also bad, the output tells the caller which pool has no valid new reading. The caller does not ask again in the same run. `grade.py` does no input or output, so it never asks for a reading.

## Policy file

The format is JSON, because Python 3.9 has no TOML reader. These fields replace constants in the code:

| Field | Replaces |
|---|---|
| `timezone`, `quiet_hours` | The fixed KST offset and the hours 00:00 to 08:00 |
| `thresholds.amber`, `thresholds.red`, `pace_floor` | 60, 85 and 0.75 |
| `expiring.active_hours`, `expiring.max_pct` | 16 and 98 |
| `pools.<id>.expiring_max_pct` | The Codex limit of 90 |
| `pools.<id>.never_expiring` | The MiniMax list |
| `pools.<id>.vetoed_by` | The check of the native MiniMax pool |
| `pools.<id>.overflow` | The guard for Codex Extra Credits |
| `pools.<id>.session_penalty` | 5 for each session, maximum 40. Devin has none |
| `routes.<id>` | Agent, model, vendor and pool of each `ModelPolicy` |
| `cells.<tier>.<domain>` | Ordered slots with rank and effort |
| `slot.rank_when_expiring`, `slot.emergency` | The special Grok ranks |
| `adjust[]` with `until` or `hours` | The Opus promotion and the DeepSeek peak hours |
| `order[]` with `after`, `before`, `when_grade` | The special positions of MiniMax M4 and Token Pass |

A policy that has an unknown field, a duplicate route or an unknown pool is not valid. The example policy uses fictional models.

## Rules that must stay the same

1. A `RED` pool is not available. Only `--allow-overflow` can change this, and only for a pool with `overflow` in the policy.
2. A pool with a missing or unknown reading is not available. It is never `GREEN` by default.
3. The worst window sets the grade of its pool.
4. Pace can change `GREEN` to `AMBER`. Pace never causes `RED`.
5. An old reading is not proof of a new quota cycle after a reset.
6. A session count is only a hint. If it fails, the route continues.
7. The first pass takes one route for each agent. The second pass fills the free positions.

## Weekly quota: daily limit and use before the reset

These two rules work together. The first rule prevents early use of the full week. The second rule prevents quota that nobody uses.

1. **Daily limit.** The budget is 100% divided by 7, thus 14.3% for each day. Only active hours count as time. When a pool is more than one day ahead of this budget, the router adds a penalty of 50 or more. If all other penalties are equal and the ranks differ by less than 50, it thus comes after each `GREEN` pool that is on pace. The penalty of `AMBER` is 100 and works in the same way. An `order` item of the policy can change this position. The pool stays available if no better pool is free.
2. **Use before the reset.** When a weekly window has 16 active hours or less left, do not save it. The window is expiring if its use is not above the maximum of the pool.
   - The weekly use adds no penalty, and the daily limit does not apply.
   - The grade of an expiring window is `GREEN`. The maximum is 98%, or a different value that the policy gives for the pool.
   - Above the maximum, the window is not expiring and the usual rules apply.
   - The five-hour window keeps its limits. This rule never permits paid extra usage.
   - Example: a weekly window at 95% resets in 10 active hours. The router prefers this pool and does not hold it back.

The answer of `route` gives the reason, for example `weekly 95% expiring`.

## Use from the private router

Two copies of the rules are not permitted. After the parity check, `.agents` imports `grade.py` and `route.py` from an installed, fixed version. It keeps its own policy file, direct probes, catalog checks, handoff and guards.

The private router sends its checked routes and readings to `route.py`. The guards need the package without a network or a virtual environment. Thus the switch ticket must define a local install path and a fallback before it changes a guard.

## Parity check

1. Compare all 44 cells (4 tiers and 11 domains).
2. For each cell, use fixed times and synthetic pools: `GREEN`, `AMBER`, `RED`, unknown, over pace, expiring, and reset pending.
3. Compare the three selected routes, scores and rejection reasons.
4. Test time zones with daylight saving time separately. The current code does not support them, so parity cannot show an error there.
5. Any difference stops the switch. The owner must approve an intentional difference.

The 603 tests of the private router must also pass after the switch.

## Work order

| Ticket | Result | Needs |
|---|---|---|
| 1 | `grade.py` with tests | Nothing |
| 2 | `policy.py`, the schema and a fictional example | Nothing |
| 3 | `route.py` with tests | 1 and 2 |
| 4 | `usage_orca.py` with a redaction test | 1 |
| 5 | `cli.py` | 3 and 4 |
| 6 | Private policy file and parity report | 5 |
| 7 | Switch of the private router | 6 is `PASS` |
| 8 | README, license, personal data scan, public release | 6 is `PASS`, and owner approval |

This is quota code, so it is high-risk code. Claude or Codex writes it. A different vendor reviews it. Tickets 1 and 2 can run in parallel. The new repository starts private and without the old Git history.

## Decisions

The owner made these decisions on 2026-12-29:

1. **Name:** `modelier`, from "model" and "sommelier". On that date, PyPI and Homebrew had no package with this name. npm had one. Nobody did a trademark check.
2. **License:** MIT.

## Checked facts

Checked on 2026-12-29 with Orca 1.4.326: `orca account list --json` returns stored readings. The CLI has no command to refresh them. Orca refreshes them in the background. Thus the output must show old readings as a problem.

Checked on 2026-12-29 with Orca 1.4.326: this command has no Devin quota. A policy must mark such a pool as unmetered, or the caller must supply its reading. Add `pools.<id>.unmetered` to the policy for this case. Rule 2 does not apply to an unmetered pool.
