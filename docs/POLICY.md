# Policy file

The policy file tells Modelier which models you have, which quota they use and when to prefer each one. It is one JSON object in UTF-8. Read [the example](../examples/policy.json) first.

[The contract](CONTRACT.md) is the source for the names and types. This page explains how to write the file.

Modelier rejects the full file if one field is not valid. The error shows the path of the field and the reason, for example `cells.fast.coding[1].route: is an unknown route`. These rules apply to all sections:

- An unknown field or a repeated key is an error.
- `true` and `false` are not numbers.
- A name or a text value must not be empty.
- A list must not be empty, unless the table permits it.
- A time zone is `UTC` or an exact name from the time zone data of the system, for example `Asia/Seoul`. `asia/seoul` is an error.

Choose usage programs with `usage_commands` in [`config.json`](CONTRACT.md#hook), or on the command line with `--usage-command`. A policy cannot start a usage program. Keep keys in environment variables and out of the policy and arguments.

The policy does not show if Orca can run a route. It also does not contain privacy, capabilities or catalog state. The program that calls Modelier checks these items and removes the routes that it cannot use. It also selects advisory reviewers.

## Top level

| Field | Necessary | Meaning |
|---|---|---|
| `schema` | Yes | The version of the format. It must be `1`. |
| `settings` | No | How to grade the quota. |
| `routes` | Yes | The models that you can use. |
| `cells` | Yes | The routes for each type of task. |
| `adjust` | No | Rank changes for a period or for some hours. The default is an empty list. |
| `order` | No | Fixed positions between routes. The default is an empty list. |
| `prefer` | No | Groups of routes to select by quota. The default is an empty list. |
| `leaders` | No | The routes that can lead, in the order of preference. Only the command `leader` and the MCP tool `leader` use it. |

## `settings`

| Field | Default | Meaning |
|---|---|---|
| `timezone` | `"UTC"` | The time zone of `quiet_hours`. |
| `quiet_hours` | `null` | The hours when you do not work, as `[start, end]`. Use whole hours from 0 to 24. `[22, 6]` goes across midnight. The two values must be different hours of the day, so `[0, 24]` is an error. |
| `thresholds` | See below | The limits between the grades. |
| `expiring` | See below | The rules for quota that is near its reset. |
| `pools` | `{}` | One object for each quota. |
| `reservations` | Absent | Estimated percentage points for work that has just started. |

## `settings.reservations`

Use this setting when you start multiple workers before the quota readings update. For example, add this object as `reservations` in `settings`.

```json
{
  "ttl_seconds": 900,
  "tiers": {
    "fast": {"5h": 2, "weekly": 0.5},
    "standard": {"5h": 7.5, "weekly": 2}
  }
}
```

- Give both fields. The time limit is a whole number of elapsed seconds from 1 through 31536000, including quiet hours. Choose a limit long enough for the expected work.
- Give at least one tier from `trivial`, `fast`, `standard` and `frontier`. For each listed tier, give at least one exact normalized window name and a number above 0 and at most 100 for each name. Use the window names of `limits` except `balance`. A value is in percentage points. For example, a 5h reading of 40% and one standard reservation above count as 47.5%.
- Call `modelier route --reserve` with the usual route options or set `reserve` to `true` in the MCP tool `route`. The requested tier and every percentage window of the selected main and extra pools need estimates. A missing estimate gives an error naming the pool and window. Do not combine `--reserve` with `--now`.
- For a pool with percentage readings, Modelier saves all estimates for the tier. If a configured window has no reading yet, a warning names the pool and window. The estimate counts as soon as the reading appears. Such a reservation can end only by release or expiry. Pools without percentage readings keep an empty map.
- The result gives one `reservation_id` for the primary route. Run `modelier reservations` to list open IDs and `modelier release ID` when a worker stops or fails to start. Both commands take `--json`. Read usage again before release and before the next start. Release takes effect even if the provider has yet to record the work. Repeating a release is safe. A reservation expires after the time limit. If every saved window had an initial reading, a trusted usage source can [confirm final usage](CONTRACT.md#reservations) for every reserved window. A newer Orca reading alone cannot confirm it.
- With this setting, a route query counts existing reservations across tiers but saves nothing. Policies that share pool IDs and a state folder share reservations. Without the setting, a query ignores reservations and a reservation request fails. A damaged state file gives a warning on a query and blocks writes.
- Reservations can make a pool less favorable or unavailable. They never enable paid usage, supply missing readings or cause a handoff or failover. `leader`, `failover`, `status` and the hook use only real usage.

## `settings.thresholds`

| Field | Default | Range | Meaning |
|---|---|---|---|
| `amber` | 60 | 0 to 100 | From this used percentage, a pool is `AMBER`. It must be lower than `red`. |
| `red` | 85 | 0 to 100 | Above this used percentage, a pool is `RED`. At 100% or more, a pool is always `RED`, also when `red` is 100. |
| `pace_floor` | 0.75 | 0 to 1 | A `GREEN` window becomes `AMBER` when the percentage left is less than this value multiplied by the percentage of time left. |

## `settings.expiring`

| Field | Default | Range | Meaning |
|---|---|---|---|
| `active_hours` | 16 | 0 to 168 | A weekly window is expiring when it has this number of active hours or less and its usage is not above the maximum. Its grade is then `GREEN`. Quiet hours do not count. |
| `max_pct` | 98 | 0 to 100 | Above this used percentage, a window is not expiring and the usual rules apply. A window at 100% or more is never expiring. |

## `settings.pools.<id>`

A pool is one quota that one or more routes use. You select its ID. Give a pool `{}` if you need only the defaults.

| Field | Default | Meaning |
|---|---|---|
| `blind` | `false` | Permit a subscription as a last choice when the input has no reading for this pool. |
| `unmetered` | `false` | `true` if the pool has no quota. Its grade is then always `GREEN`. |
| `max_age` | `null` | Maximum age in seconds, a finite number of 0 or more. The smaller of this limit and `--max-age` applies. |
| `limits` | `{}` | A JSON number from 0.000001 to 1000000000000000 inclusive for each window you want to limit. Use the exact window names permitted for `required_windows`. |
| `required_windows` | `[]` | A list of distinct window names. An empty list permits any combination. Names must match the normalized readings exactly. |
| `balance` | Absent | A prepaid balance with required `warning` and `minimum` amounts. Use the range of `limits` for each. The minimum can also be 0. The warning must be higher than the minimum. Include `currency` only with a reader. |
| `reader` | Absent | Read a [provider balance](#automatic-balance-reader) for this pool. Requires `balance`. |
| `never_expiring` | `false` | `true` if the `expiring` rules do not apply to this pool. |
| `expiring_max_pct` | `expiring.max_pct` | A different maximum for this pool, from 0 to 100. |
| `vetoed_by` | `null` | The ID of a different pool. When that pool is `RED`, the routes of this pool are not available. Vetoes must not make a cycle. |
| `overflow` | `false` | `true` if the pool can use paid extra usage. The command must also permit it with `--allow-overflow`. |
| `session_penalty` | See below | How much a busy pool moves back. |

For example, this pool needs a monthly reading and has a monthly budget of 30. Each window must have a reading at most six hours old. A shorter command limit still applies.

```json
{"max_age": 21600, "required_windows": ["monthly"], "limits": {"monthly": 30}}
```

If a required window is missing or any reading used as a window base is too old, a metered pool becomes `UNKNOWN`. A `RED` pool stays `RED` and cannot use paid extra usage in either case.

### Subscriptions without readings

For a subscription that shows its usage only on a web page, you can permit this pool as a last choice.

```json
{"blind": true}
```

If the input has no reading for this pool and the source withheld no usage data, the pool stays `UNKNOWN` with the reason `no reading, blind`. An Orca `command_failed` problem alone permits this choice. If any `--usage-command` fails, blind selection is disabled for every pool because the program might have provided readings for any of them. Any reading for this pool disables the exception, even if the reading is old or its usage is invalid or unknown.

With Orca, blind selection requires a provider that supplied no usage data on either attempt. Any non-null window or `buckets` value counts, even an empty list or malformed data with status `error` or `fetching`. Data from `bistro` blocks blind selection for `bistro` and every pool starting with `bistro_`, including `bistro_tea` when only the coffee bucket has a reading. A status alone, an absent provider or data from an unrelated provider still permits blind selection.

If an entry has usage data and a missing or invalid provider name, Modelier blocks blind selection for all requested pools. Pools with final readings use the usual grading rules. Python callers should use `read_usage` with all requested pool IDs and pass its `withheld` list to `select_route` along with the readings. The command does this automatically.

For example, if the only reading has a missing or future `observed_ts`, Modelier ignores it when grading usage. The pool stays `UNKNOWN` with the reason `no reading`. Routes that use it as a main or extra pool are unavailable.

A blind main or extra pool makes the route blind. The command marks it with `blind` in text and `"blind": true` in JSON. All available non-blind routes come first, including paid overflow, emergency routes and alternatives for the same agent. Scores, adjustments and order rules apply within each group. A blind pool adds zero quota penalty. Main pool session penalties still apply. A veto still requires `RED`.

Keep `blind` off for paid usage. Modelier rejects `blind: true` with a `balance`, enabled `overflow` or `unmetered`, or a nonempty `required_windows` list.

### Counts and budgets

Give `used` and `limit` in the same unit. Modelier calculates `100 × used ÷ limit`. For example, this reading uses 120 of 300 requests (40%).

```json
{"pool": "lumen", "window": "monthly", "used": 120, "limit": 300, "observed_ts": 1893456000}
```

For an API key, the pool setting `{"limits": {"monthly": 30}}` is sufficient. Report the amount spent this month in the same currency as the budget. This reading uses 70% of the budget.

```json
{"pool": "invoice", "window": "monthly", "used": 21, "observed_ts": 1893456000}
```

The budget affects route selection. Set a spending cap with the provider to control the bill. Keep API keys out of the policy.

`limits` has no effect on a reading that gives `used_pct`. A reading can omit `limit` when the policy supplies it. If both give a limit, the lower one applies. A limit alone does not require a reading for that window. Use `required_windows` for that.

In readings, `used` must be at least 0 and `limit` must be at least 0.000001. Both have a maximum of 1000000000000000. Both accept decimal strings under the [reading number rules](CONTRACT.md#rules-for-readings). Invalid values, a missing limit from both sources, or mixing `used_pct` with either field make usage unknown. Usage above 100% is valid and grades `RED`.

### Prepaid balance

For a prepaid pool named `meadow`, set both amounts in the same currency as the provider. Leave `overflow` and `unmetered` off. Modelier rejects the policy if either is enabled. An unmetered pool would skip the balance check.

```json
{"balance": {"warning": 12, "minimum": 2}}
```

Supply a normalized reading in a usage file or on standard input.

```json
{"pool": "meadow", "window": "balance", "balance": 12, "observed_ts": 1893456000}
```

This reading gives `GREEN` with the reason `balance 12.00`. An amount above 2 and below 12 gives `AMBER`. An amount of 2 or less gives `RED`. Report debt as a negative JSON number. Modelier treats amounts below -1000000000000000, including negative infinity, as -1000000000000000. NaN and positive infinity give unknown readings. Omit usage, limit, reset and duration fields or give them as `null`. Only the `balance` window accepts a balance field.

The newest known balance sets the time for age checks. The lowest balance from that time back through the previous 60 seconds counts. An invalid update cannot hide a low balance or make an old reading fresh. Without a known amount or without the setting, the balance grade is `UNKNOWN`. The pool can also have other windows. The worst grade counts, and the balance adds no quota penalty or pace and cannot expire. Age limits still apply. You can use the pool in `extra_pools` or as a veto.

### Automatic balance reader

Add a `reader` object to the pool and a `currency` to its `balance`. See [setup steps](QUOTA_TYPES.md#read-a-prepaid-balance-automatically) for examples and key permissions.

| Field | Rule |
|---|---|
| `reader.provider` | Exactly `openrouter` or `deepseek`. |
| `reader.key_env` | Environment variable name beginning with `OPENROUTER_` or `DEEPSEEK_` to match the provider. Use at most 64 uppercase ASCII letters, digits and underscores in total. End with a letter or digit. |
| `balance.currency` | Required with `reader`, forbidden without it. Use `USD` for OpenRouter. Use `USD` or `CNY` for DeepSeek. |

Both reader fields are required. An extra field, including a literal key or URL, is an error. Never put a key in a field value. The reader requires the same explicit `minimum` and `warning` as a manual balance and forbids `blind`, `overflow` and `unmetered` when true. It supplies only the `balance` window. To require a separate quota, use another pool in `extra_pools`.

Each reader owns its pool. No file, standard input or usage command can give another reading for it. Orca skips this pool even if the reader fails. Modelier removes all configured key variables from the environment of usage commands and the Orca quota process. A failed read gives `UNKNOWN` and `provider_failed`. This includes a negative API amount. Manual readings retain the debt rule above. See the [provider rules](CONTRACT.md#provider-balances) for the exact calculation and failure conditions.

## `settings.pools.<id>.session_penalty`

Each value is from 0 to 1000. For no penalty, set `each` and `expiring_each` to 0.

| Field | Default | Meaning |
|---|---|---|
| `each` | 5 | The points for each active session. |
| `max` | 40 | The maximum total. |
| `expiring_each` | 2 | The points for each active session while the pool is expiring. |
| `expiring_max` | 16 | The maximum total while the pool is expiring. |

## `routes.<id>`

A route is one model in one agent. You select its ID. Only `extra_pools` is optional. Two routes must not have the same `agent` and `model`.

| Field | Meaning |
|---|---|
| `agent` | The tool that runs the model. |
| `model` | The model ID that the agent uses. |
| `vendor` | The company that made the model. `--author` and `--exclude-vendor` compare this value without case or surrounding whitespace. |
| `pool` | The main pool ID in `settings.pools`. |
| `extra_pools` | A list of distinct IDs in `settings.pools`, excluding the main pool. The default is `[]`. |

Use `extra_pools` when each request counts against several quotas. For example, define `orchard` and `orchard_large` in `settings.pools`. All models share the weekly orchard limit. The large model also has its own weekly limit.

```json
{
  "sprout": {"agent": "orchard-cli", "model": "sprout", "vendor": "orchard", "pool": "orchard"},
  "crown": {"agent": "orchard-cli", "model": "crown", "vendor": "orchard", "pool": "orchard_large", "extra_pools": ["orchard"]}
}
```

If `orchard_large` is full, the shared quota can still serve `sprout`. If `orchard` is `RED` or is `UNKNOWN` without the blind exception, Modelier rejects `crown` with `limited_by_orchard`, even with paid usage enabled. The first such extra pool in list order gives the reason. Each pool has its own age and required window checks.

The worst grade and the highest quota penalty count, even if they come from different pools. If any pool is `AMBER`, the 100-point penalty applies once, even if a blind pool makes the route `UNKNOWN`. Paid overflow keeps its own score. Only the main pool controls the session penalty, `rank_when_expiring` and paid usage.

Use `vetoed_by` on a pool when a separate pool should block all its routes only at `RED`. A veto takes priority over extra limits. An `UNKNOWN` veto pool does not block a route, and a veto alone never changes the score.

## `cells.<tier>.<domain>`

A cell is a list of routes for one type of task.

- The tiers are `trivial`, `fast`, `standard` and `frontier`.
- The domains are `coding`, `agentic`, `reasoning`, `planning`, `review`, `writing`, `knowledge`, `korean`, `visual`, `classification` and `general`.
- The domain `*` applies when the tier has no cell for the domain. A cell replaces `*`. It does not add to it.

A route can be in a cell only one time.

| Field | Default | Meaning |
|---|---|---|
| `route` | Necessary | A route ID. |
| `rank` | Necessary | The position before quota, from 0 to 1000. A lower number is better. |
| `effort` | `null` | The effort for the model. Omit it if the agent does not take an effort. |
| `rank_when_expiring` | `null` | The rank while the pool is expiring, from 0 to 1000. It replaces `rank` and removes the `emergency` state. With `null`, nothing changes. |
| `emergency` | `false` | `true` if the route is only for a time when too few other routes are available. |

## `adjust[]`

Each item adds a number to the rank of one route.

| Field | Default | Meaning |
|---|---|---|
| `route` | Necessary | A route ID. |
| `add` | Necessary | The change, from -1000 to 1000. A negative number makes the route better. |
| `tiers` | All tiers | The tiers where the item applies. |
| `domains` | All domains | The domains where the item applies. `*` is not permitted. |
| `until` | `null` | The time when the item stops. Refer to the format below. |
| `hours` | `null` | The hours when the item applies. |

`until` has the form `YYYY-MM-DDTHH:MM:SS`, then `Z` or an offset, for example `2030-01-01T00:00:00+09:00`. Offset hours are from 00 to 23 and offset minutes are from 00 to 59. Fractions of a second are an error. A time that Python cannot change to UTC is also an error.

## `adjust[].hours`

All fields are necessary.

| Field | Meaning |
|---|---|
| `timezone` | The time zone of `days` and `ranges`. |
| `days` | The days of the week, from 0 (Monday) to 6 (Sunday). |
| `ranges` | A list of `[start, end]` pairs in whole hours from 0 to 24. The start must be before the end. For a range across midnight, write two pairs, for example `[[22, 24], [0, 2]]`. |

## `order[]`

Each item puts one route in a fixed position relative to other routes.

| Field | Default | Meaning |
|---|---|---|
| `route` | Necessary | The route that moves. |
| `after` | Necessary | The route IDs that stay before it. The list can be empty. |
| `before` | Necessary | The route IDs that it goes before, or `"*"` for each route that is not in `after`. The list can be empty if `after` is not. |
| `when_grade` | Necessary | The item applies only when the route has one of these grades: `GREEN`, `AMBER`, `RED`, `UNKNOWN`. |
| `tiers` | All tiers | The tiers where the item applies. |
| `domains` | All domains | The domains where the item applies. `*` is not permitted. |

`after` and `before` must not contain `route`, and must not have a route in common. If the item cannot obey both of them, `before` wins.

## `prefer[]`

Use `order` for a fixed position that depends on the grade. Use `prefer` to choose among routes by the time until reset and the quota left. Modelier applies `prefer` after all `order` items.

```json
{"tiers": ["standard"], "domains": ["coding"], "groups": [["cook", "sommelier"], ["gardener"]]}
```

Here, Modelier prefers the less used of `cook` and `sommelier` for standard coding. The second group comes next. An expiring main pool takes priority across groups. Only available `GREEN` routes qualify, and none of their main or extra pools can be `OVER_DAILY`. The emergency and one-route-per-agent rules still apply.

- `groups` is a required, nonempty list of nonempty lists. Each route ID can appear once per item.
- `tiers` and `domains` follow the rules of `order`. At most one item can cover a given tier and domain.
- Usage is the highest percentage across the main and extra pools, ignoring expiring windows. An unmetered pool or a pool with only expiring windows counts as zero. A pool with only a balance puts the route after routes with known percentages in the same expiry class and group.

## `leaders[]`

A leader is the route that gives work to the other routes. The command `modelier leader` and the MCP tool `leader` use this list. They tell if the current leader must hand off, and which route can lead next. They only recommend. If you write this list, it must have one item or more.

The order of the list decides only between leaders that are equal in all of these steps:

1. A leader without `emergency` comes before one with `emergency`.
2. A `GREEN` leader comes before an `AMBER` one.
3. A leader on its daily pace comes before one with an `OVER_DAILY` pool.

| Field | Default | Meaning |
|---|---|---|
| `route` | Necessary | A route ID. It occurs one time in the list. |
| `effort` | `null` | The effort for the model. |
| `emergency` | `false` | Use this leader only when no other leader is available. |
| `start_below` | `{}` | For each window name, a new leader starts only below this used percentage. |
| `warn_from` | `{}` | For each window name, a leader that works gets a warning from this used percentage. |
| `stop_from` | `{}` | For each window name, a leader that works must hand off from this used percentage. |

```json
{"route": "chef", "effort": "high", "start_below": {"5h": 78, "weekly": 85}, "warn_from": {"weekly": 85}, "stop_from": {"5h": 80}}
```

- Each limit is a number from 0 to 100. The window names have the same rules as `limits` of a pool. The window `balance` has no percentage, so it is an error here.
- The limits only make the grade of the pool stricter. They also apply to an expiring window, which is `GREEN` up to its maximum. They never make a `RED` pool available.
- A limit applies to each window with this name in the main and extra pools of the route. For the check that the percentage is known, one of these pools is sufficient. If each pool must report the window, add the name to `required_windows` of each pool.
- A new leader must also be below its `stop_from`. If not, it could have to hand off immediately.
- Give a limit only for a window that the subscription always reports. If a window in `warn_from` or `stop_from` has no known percentage, the action for the current leader is `unknown`. If a window in `start_below` or `stop_from` has no known percentage, a new leader cannot start.
- Two leaders that use the same pool cannot replace each other, because one limit would stop the two of them.
- Leaders never use `blind` pools without a reading, and never use paid extra usage.

## Load a policy in Python

`load_policy(path)` reads a file. `path` is a string or a path object. `parse_policy(data)` checks an object that you have. Both return the complete policy, or raise `PolicyError`.
