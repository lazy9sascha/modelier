# Contract between the policy and the grade

`policy.py` makes the settings object. `grade.py` reads it. This file is the source for the names and types that both modules use.

## Settings object

`policy.py` adds every default. Thus `grade.py` always gets all of these fields.

```json
{
  "timezone": "Asia/Seoul",
  "quiet_hours": [0, 8],
  "thresholds": {"amber": 60, "red": 85, "pace_floor": 0.75},
  "expiring": {"active_hours": 16, "max_pct": 98},
  "pools": {
    "example": {
      "unmetered": false,
      "blind": false,
      "max_age": null,
      "required_windows": [],
      "limits": {},
      "never_expiring": false,
      "expiring_max_pct": 98,
      "vetoed_by": null,
      "overflow": false,
      "session_penalty": {"each": 5, "max": 40, "expiring_each": 2, "expiring_max": 16}
    }
  }
}
```

- `timezone` is an IANA name. The default is `UTC`.
- `quiet_hours` is `null`, or a start hour and an end hour from 0 to 24. The default is `null`. A start that is later than the end goes across midnight. A full day is not valid. An equal start and end is not valid. Use `null` for no quiet hours.
- A percentage above `red` is `RED`. A percentage of 100 or more is always `RED`, also when `red` is 100, because no quota is left. Each other percentage from `amber` to `red` is `AMBER`.
- `blind` is a boolean and defaults to `false`. A value of `true` is invalid with `balance`, enabled `overflow` or `unmetered`, or a nonempty `required_windows` list.
- A pool's `max_age` is `null` by default or a finite number of seconds of 0 or more. Apply the lower of the pool and caller limits. If only one limit is set, use it.
- `required_windows` defaults to `[]`. Each entry must be a distinct permitted bucket name from `Orca usage`. Compare the full normalized window names exactly.
- `limits` defaults to `{}`. Each key is a permitted bucket name and must match the full normalized window name exactly. Each value is a JSON number from 0.000001 to 1000000000000000 inclusive. A limit does not make a window required.
- The optional pool setting `balance` requires `warning` and `minimum`. Both use the range and type of a `limits` value. The minimum can also be zero. The warning must exceed the minimum. There is no default setting or amount. A pool with `balance` must have both `overflow` and `unmetered` set to `false` or omitted. Either flag set to `true` makes the policy invalid.
- A pool can also have a `reader` with exactly `provider` and `key_env`. For `openrouter`, the variable name must start with `OPENROUTER_`. For `deepseek`, it must start with `DEEPSEEK_`. No other provider is valid. The whole name must have at most 64 uppercase ASCII letters, digits and underscores and end in a letter or digit. Errors never repeat reader input.
- A reader requires `balance`. Only with a reader, `balance` has a third required field, `currency`. Its permitted values are `USD` for OpenRouter and `USD` or `CNY` for DeepSeek. No other balance fields are valid.
- Optional [`reservations`](#reservations) has no default. Omit the key in the parsed settings when absent.
- A pool without `expiring_max_pct` gets the value of `expiring.max_pct`.

## Grade function

```python
grade_pool(pool_id: str, readings: Iterable, settings: dict, now: float, *, reserved=None) -> dict
```

`readings` contains normalized readings from the design. Both `grade_pool` and `select_route` accept an iterable and materialize it once so a generator works across checks and pools. `now` is an epoch time in seconds. The result has these fields:

| Field | Value |
|---|---|
| `grade` | `GREEN`, `AMBER`, `RED` or `UNKNOWN` |
| `usage_grade` | The grade before the pace and expiring rules |
| `used_pct` | The highest known percentage, or `null` |
| `penalty` | The quota penalty for the score |
| `pace_state` | `UNDER`, `ON_PACE`, `OVER_DAILY` or `null` |
| `expiring` | `true` or `false` |
| `windows` | One object for each window |
| `reason` | Short text for a person |

If a metered pool lacks a required window after joining readings or any window base exceeds the pool age limit, the grade is `UNKNOWN` unless it is already `RED`. Neither case permits overflow.

With `blind: true`, the exception applies only when no input reading names this pool in `pool`. The pool then stays `UNKNOWN` with penalty 0 and reason `no reading, blind`. The grade function sees only readings. The caller passes withheld pools to `select_route` to block the exception when necessary.

Any reading for the pool disables the exception, even if Step 1 ignores it. If Step 1 ignores all readings for the pool, its grade is `UNKNOWN` and its reason is `no reading`. The route is unavailable whether this is the main pool or an extra pool.

An unmetered pool has the grade `GREEN`, the penalty 0 and no windows.

## Rules for readings

The order of the input never changes the result. If the evidence is not sufficient, the grade is `UNKNOWN`.

**Step 1. Check each reading.**

- Ignore a reading without `pool`, and a reading of a different pool.
- Ignore a reading if `observed_ts` is missing, is not a positive number, or is later than `now`.
- A decimal string counts as a number in each number field of a reading. It has only the digits 0 to 9 and a maximum of one decimal point between digits, for example `"42.5"`. It has a maximum of 15 digits, because a longer text can change its value in a float and go below a limit. Other text, bytes, a boolean, NaN and infinity do not count.
- `used_pct` is a number of 0 or more. A value above 100 is valid and is `RED`. Each other value is unknown usage.
- In place of `used_pct`, a reading can give `used` (0 to 1000000000000000) and `limit` (0.000001 to 1000000000000000). Both ranges include their endpoints. Both follow the reading number rules. If `used_pct` occurs with either field, usage is unknown, even if a field is `null`.
- Use the lower of the reading limit and the pool's `limits` entry for this window. If only one is present, use it. A missing `used`, no limit from either source, or an invalid reading value makes usage unknown. An invalid reading limit cannot fall back to the policy.
- Calculate `100 × used ÷ limit` before joining readings. Use the smallest float greater than or equal to the exact percentage of the decimal amounts. If conversion rounds down, take the next larger float. Exact percentages such as 60, 85, 98 and 100 stay unchanged. The same percentage rules apply above 100. For example, `{"used": 120, "limit": 300}` gives 40% for a request count. For an API key with `{"limits": {"monthly": 30}}`, a monthly reading with `"used": 21` gives 70%. The amounts use the same currency.
- `reset_ts` is `null` or a positive epoch time up to 253402214400. Each other value, also 0 and `false`, makes the usage unknown.
- `window_minutes` is `null` or a number above 0 and up to 527040 (366 days). Each other value makes the usage unknown.
- If the window name gives a length and `window_minutes` is a different number, the usage is unknown. The last rule of this step tells which names give a length. The name `session` is an exception: its length of 5 hours is only a default, and `window_minutes` can have a different number.
- For a known length of 7 days or less, `reset_ts` can be a maximum of that length plus 300 seconds after `observed_ts`. If it is later, the usage is unknown. The length comes from `window_minutes` or from the window name. Longer windows do not have this rule, because a month can have 31 days.
- A reading without `reset_ts` that is older than its window has unknown usage. If `window_minutes` is `null`, the last part of the window name gives the length: `weekly` is 7 days, `session` is 5 hours, and `<number>h` is that number of hours. A number of hours that is 0 or above 8784 does not count. Each other window counts as 31 days for this rule.

**Prepaid balance.** For the exact window name `balance`, use these rules in place of the percentage, cycle and join rules. The pool, observation time and 31-day lifetime checks still apply.

- The field `balance` gives the remaining amount from 0 to 1000000000000000 inclusive. The reading number rules apply. A negative number represents debt and is always `RED` for a configured balance. Store the amount as a float. Before conversion, clamp any amount below -1000000000000000, including negative infinity, to -1000000000000000. NaN, positive infinity and signed strings remain invalid.
- Each of `used_pct`, `used`, `limit`, `reset_ts` and `window_minutes` must be absent or `null`. Any other value makes the balance unknown. In any other window, the presence of a `balance` field makes usage unknown, even with `null`.
- Ignore unknown readings if any amount is known. Use the lowest amount among the newest known reading and all known readings at most 60 seconds older. Use the time of the newest known reading for age checks. If no amount is known, use an unknown balance and the newest observation time.
- At or below `minimum` the grade is `RED`. Above it and below `warning` the grade is `AMBER`. At or above `warning` the grade is `GREEN`. A metered pool with the setting requires a balance reading. A balance window without the setting is `UNKNOWN`.
- The window has numeric `balance` or `null` and `used_pct: null`. Its reason gives the amount to two decimal places, for example `balance 12.00`, or `balance unknown`. Copy no reading text. The balance contributes no pace, expiry or quota penalty. The worst window grade counts. The usual age, required window, veto and extra pool rules apply.

**Step 2. Find the current cycle.** Let B be the latest `reset_ts` that is not later than `now`. A reading is from the current cycle only if both of these conditions are true:

- `observed_ts` is B or later.
- `observed_ts` is later than that of each reading with a passed reset.

If a reset passed and no known reading is from the current cycle, the window is pending and its usage is unknown.

**Step 3. Join the known readings of the current cycle.** Unknown usage never replaces known usage.

- The base is the newest reading with a reset. The percentage is the highest of all readings with a reset that are 60 seconds or less older than the base.
- If two base readings have the same time and different resets, use the later reset.
- The base also gives `window_minutes`. Compare the readings of the same type (with a reset, or without a reset) that have the same time as the base. If they have different numbers, the usage of the window is unknown. If the base has `null`, it can take the number only from a reading with the same reset.
- A reading without a reset can increase the percentage. It never decreases it, and it never removes the reset. Ignore it if it is more than 60 seconds older than the base.
- If no reading has a reset, use the newest reading and the same 60-second rule.

After joining, if `window_minutes` is `null`, use the last part of the name to set the length in `windows`. For the penalty and pace, `session` gives five hours, `<number>h` gives the stated hours and `weekly` gives seven days. For `monthly`, use 43200 minutes for the penalty only and set `window_minutes_source` to `synthesized`. An explicit monthly length has the source `provider` and also applies to pace.

If a window has no active time in its full length, do not apply the pace and expiring rules.

**Expiring window.** A weekly window is expiring only if all of these conditions are true:

- The pool does not have `never_expiring`.
- The reset is later than `now`, and `expiring.active_hours` or less of active time is left.
- The usage is not above `expiring_max_pct` of the pool, and it is below 100%.
- No reading with a reset that gives the percentage has a different reset or a different explicit length than the base. If one of two equal highest readings agrees with the base, this condition is true.

An expiring window is `GREEN`. While a pool has an expiring window, only the usage of its windows of five hours or less adds a penalty, and `pace_state` is never `OVER_DAILY`. The other windows keep their grades, and the worst window sets the grade of the pool.

Three results of these rules are intentional:

- A newer reading with unknown usage does not remove an older known reading. `usage_orca.py` must report the age of each reading, and `route.py` must not use a reading that is too old.
- A newer reading with a reset can decrease the percentage, also when its reset is different. A provider can reset a quota early.
- `observed_ts` in `windows` is the time of the base, not the time of a later reading without a reset.

The time zone `UTC` works without time zone data on the system. This applies to each module.

## Policy routes

`load_policy(path)` and `parse_policy(data)` return one object with `settings`, `routes`, `cells`, `adjust`, `order`, `prefer` and `leaders`. Both raise `PolicyError` for a policy that is not valid.

```json
{
  "schema": 1,
  "settings": {"pools": {"example": {}}},
  "routes": {
    "cook": {"agent": "claude", "model": "example-large", "vendor": "example-vendor", "pool": "example"}
  },
  "cells": {
    "standard": {
      "*": [{"route": "cook", "rank": 10, "effort": "medium"}],
      "coding": [{"route": "cook", "rank": 5, "effort": "high", "rank_when_expiring": 2, "emergency": false}]
    }
  },
  "adjust": [
    {"route": "cook", "tiers": ["frontier"], "domains": ["coding"], "add": -12, "until": "2030-01-01T00:00:00+00:00"},
    {"route": "cook", "add": 20, "hours": {"timezone": "UTC", "days": [0, 1, 2, 3, 4], "ranges": [[1, 4]]}}
  ],
  "order": [
    {"route": "cook", "tiers": ["fast"], "domains": ["coding"], "after": [], "before": "*", "when_grade": ["GREEN"]}
  ],
  "prefer": [
    {"tiers": ["standard"], "domains": ["coding"], "groups": [["cook"]]}
  ],
  "leaders": [
    {"route": "cook", "effort": "high", "emergency": false,
     "start_below": {"weekly": 85}, "warn_from": {"weekly": 85}, "stop_from": {"5h": 80}}
  ]
}
```

- Each route has a main `pool`. Its optional `extra_pools` defaults to `[]`. It is an ordered list of distinct IDs in `settings.pools` and cannot contain the main pool.
- The tiers are `trivial`, `fast`, `standard` and `frontier`.
- The domains are `coding`, `agentic`, `reasoning`, `planning`, `review`, `writing`, `knowledge`, `korean`, `visual`, `classification` and `general`.
- The domain `*` applies when a tier has no cell for the domain.
- An `adjust`, `order` or `prefer` item without `tiers` or `domains` applies to all of them.
- `prefer` defaults to `[]`. Each item requires `groups`, a nonempty list of nonempty lists of route IDs. An ID can appear once per item. The optional `tiers` and `domains` follow the rules of `order`. If two items cover the same tier and domain, the error names the second item.
- `leaders` is optional. Without it, the object has an empty list. An empty list in the policy is an error. Each item needs a `route` that occurs one time in the list. `effort` defaults to `null`, `emergency` to `false`, and `start_below`, `warn_from` and `stop_from` to `{}`. Each of these three is an object from a permitted window name to a number from 0 to 100. The name `balance` is an error, because a balance has no percentage. `select_route` and `status` ignore `leaders`.
- `before` is a list of route IDs, or `*` for each route that is not in `after`.
- In `days`, 0 is Monday.
- `effort` is optional. Its default is `null`.
- `after`, `before` and `when_grade` are necessary in each `order` item.
- When the main pool is expiring, `rank_when_expiring` replaces the rank and removes the emergency state.
- If an `order` item cannot obey both `after` and `before`, `before` wins.

The caller filters routes for availability, privacy, capabilities and catalog state before it calls `route.py`. The caller also selects advisory reviewers.
- `until` has the form `YYYY-MM-DDTHH:MM:SS`, then `Z` or an offset such as `+09:00`. Offset hours are from 00 to 23 and offset minutes are from 00 to 59. Fractions of a second are not valid.
- An `until` time that Python cannot change to UTC is not valid.
- A time zone is `UTC` or an exact name from `zoneinfo.available_timezones()`. Upper case and lower case must match.
- `load_policy` accepts a string or a path object. Each other type raises `PolicyError`, and the function does not open or close a file.

## Route function

```python
select_route(policy: dict, tier: str, domain: str, readings: Iterable, now: float, *,
             exclude_vendors=(), allow_overflow=(), sessions=None, max_age=None,
             withheld=(), authors=(), blocked=None, reserved=None) -> dict
```

`policy` is the object from `parse_policy`. `readings` has the readings of all pools. The function is pure and does not change its arguments. An older policy without `prefer` behaves as if it had `prefer: []`.

- `exclude_vendors` contains vendor names. Vendor comparisons ignore case and surrounding whitespace.
- `authors` contains route IDs from anywhere in the policy, including outside the selected cell. Each author excludes its vendor in addition to `exclude_vendors`. An unknown route ID raises `ValueError`.
- `allow_overflow` contains the pool IDs for which the caller permits paid extra usage.
- `sessions` is `null`, or an object with the number of active sessions for each pool ID. A missing or bad number counts as 0. An integer that is too large for a float is a bad number. A number can have a fraction.
- `max_age` is `null`, or the maximum age of a reading in seconds: a finite number of 0 or more. A boolean or each other value raises `ValueError`. If not, a bad value could stop the age check.
- `now` is a number from 86400 to 253402214400. Each other value raises `ValueError`, because a local time outside this range can be impossible.
- An unknown tier, domain or pool ID in `allow_overflow` raises `ValueError`.
- `withheld` contains pool IDs for which the source withheld usage data. A listed pool cannot use the blind exception. Without a reading its grade is `UNKNOWN` and its reason is `no reading`. If it has a reading, the usual rules apply.
- `reserved` is the optional map of [open percentage points](#reservations) per pool and window.
- `blocked` is `null`, or an object from a route ID to a rejection reason. Each of these routes in the cell is rejected with this reason, before the checks of step 3. It has no effect by default. [`select_failover`](#failover-function) uses it.
- `authors`, `exclude_vendors`, `allow_overflow` and `withheld` are a list, a tuple or a set of strings. One string, or an item that is not a string, raises `ValueError`. If not, the function could ignore an exclusion.

### Result

```json
{
  "schema": 1, "tier": "standard", "domain": "coding",
  "primary": {"route": "cook", "agent": "bistro-cli", "model": "bistro-petit", "effort": "high",
              "vendor": "bistro", "pool": "bistro", "grade": "GREEN", "score": 12.5,
              "overflow": false, "blind": false, "reason": "weekly 14%"},
  "alternatives": [],
  "rejected": [{"route": "grocer", "agent": "market-cli", "model": "market-basket", "reason": "pool_UNKNOWN"}],
  "warnings": []
}
```

- `primary` is `null` if no route is available. `alternatives` has a maximum of two routes. A score of zero has no sign.
- Each selected route has `blind: true` if the blind exception applies to its main pool or any extra pool. Otherwise it has `blind: false`. A veto pool alone never sets this flag.
- `reason` of a selected route starts with the main pool reason. Append the ID and reason of each extra pool that is blind, has the worst grade or has the highest quota penalty, including ties, in list order.
- `rejected` has the routes of the cell that are not available, in the order of the cell.
- `warnings` has one text for each excluded vendor that has no route in the policy. Sort the original names in ascending Unicode order before ignoring case and surrounding whitespace for matching and removing duplicates. A wrong name must not stay hidden.

### Steps

These steps describe the default priority, `balance`. See [Priority](#priority) for the two other orders.

1. **Cell.** Take the cell of the domain. If the tier has no such cell, take `*`. If neither exists, no route is available.
2. **Pool grade.** Use `grade_pool` for the main pool and each extra pool. If a required window is missing or the age from a window's `observed_ts` exceeds either `max_age` limit, the pool is `UNKNOWN`. A pool that is `RED` stays `RED`.
3. **Rejection.** A route in `blocked` has its reason from this object. For the other routes, skip the `UNKNOWN` rejection for each main or extra pool that qualifies for the blind exception. Use the first reason that applies:
   - `excluded_vendor` if the vendor matches an explicit exclusion or any author vendor
   - `vetoed_by_<pool>`: the pool in `vetoed_by` is `RED`. Only the grade of that one pool counts. This reason also applies when the caller permits overflow.
   - `limited_by_<pool>` for the first extra pool that is `RED` or `UNKNOWN`, even with permission for paid usage. Only the main pool can use overflow. Only its direct `vetoed_by` applies.
   - `overflow_not_permitted`: the pool is `RED` and has `overflow`, but the caller does not permit it.
   - `pool_UNKNOWN` for a `RED` pool with permitted overflow, if a required window is missing or any window has unknown usage or exceeds either age limit. Paid usage needs a full and new reading.
   - `pool_RED` or `pool_UNKNOWN`
4. **Rank.** If the main pool is expiring and `rank_when_expiring` is set, use it, and the route is not an emergency route. If not, use `rank`. Then add each `adjust` item that applies, and round the result to six decimals. An item applies before its `until` time, and in its `hours` if it has them. A range does not include its end. The time zone `UTC` works without time zone data on the system.
5. **Score.** The worst grade of the main and extra pools sets the route grade. From best to worst the grades are `GREEN`, `AMBER`, `UNKNOWN` and `RED`. A blind main pool still has a session penalty. Add these values and round the result to two decimals:
   - the rank
   - 100 once if any main or extra pool is `AMBER`, even when a blind pool makes the route grade `UNKNOWN`
   - the highest `penalty` of the main and extra pools
   - the session penalty of the main pool: `each` multiplied by the number of sessions, up to `max`. While the main pool is expiring, use `expiring_each` and `expiring_max`.

   A route that uses permitted overflow gets the rank, 200, `0.15 ×` the main pool used percentage (1000 as a maximum) and the session penalty. Its result has `overflow: true` and the grade `RED`.
6. **Order items.** Apply the items in the order of the policy. An item applies when its route is available and its route grade is in `when_grade`. Compare only with available routes that have the same `blind` flag. If the score is above each `after` route and below each `before` route, change nothing. If not, the new score is `0.01` below the lowest `before` route. Without an available `before` route, it is `0.01` above the highest `after` route.
7. **Preferred routes.** Apply the `prefer` item for the requested tier and domain, if any. A route in its groups qualifies only if available, graded `GREEN` and free of `OVER_DAILY` in every main and extra pool. Blind routes and paid overflow never qualify.
   - Sort qualifying routes first by expiring main pool (expiring first across all groups), then by group in policy order, lower used percentage, lower score, lower adjusted rank and finally cell order.
   - Use the highest percentage across the main and extra pools. Ignore expiring windows. Unmetered pools and pools with only expiring windows count as zero. A pool with only a balance puts the route after those with a known percentage for every pool within the same expiry class and group.
   - Keep all other available scores unchanged. Start with their lowest score as the limit, or no limit if all qualify. Visit qualifying routes from last to first. If a score is at or above the limit, set it to `0.01` below the limit. Round to two decimals and use the resulting score as the next limit.
8. **Selection.** Complete both passes for non-blind routes before using blind routes for any remaining positions. This applies to the primary and alternatives, including paid overflow and emergency routes. Within each group, sort by the score. If two scores are the same, the lower rank from step 4 comes first, and then the order of the cell. The first pass takes one route for each agent and ignores emergency routes. The second pass fills the free positions from all available routes, in the same order.

## Reservations

```sh
modelier route --policy policy.json --tier standard --domain coding --reserve --json
modelier reservations [--json]
modelier release ID [--json]
```

**Policy.** The optional `settings.reservations` object needs both fields below and accepts no others.

| Field | Value |
|---|---|
| `ttl_seconds` | Integer from 1 to 31536000 inclusive. Use elapsed seconds, including quiet hours. |
| `tiers` | Nonempty object keyed by policy tier. Each value is a nonempty object from exact window name to percentage points above 0 and at most 100. Use the names of `limits` except `balance`. |

Without this object, ordinary route calls skip the state file and keep their original output. A reservation request requires the object and an entry for the requested tier. Each known percentage window in the primary route needs a value, including windows of extra pools. A missing percentage gives exit 2 or an MCP tool error naming the pool and window and leaves the state file unchanged. There is no estimate for an absent value.

**Selection.** The CLI and MCP tool `route` use open reservations when the policy enables them, even on a query without `--reserve` or for a tier without its own estimate. Use the stored amounts across tiers and policies with the same pool IDs. The pure `select_route` takes these totals in `reserved`, a map from pool ID to a map from window name to positive percentage points. The pure `grade_pool` takes the inner map. Neither function reads the state file.

1. Read usage once as usual. For a reservation request, lock the state before reading it. Take the live time inside the lock. Combining `--reserve` and `--now` is an error because a test clock could expire live reservations. Ignore expired and fully accounted reservations as described below.
2. Sum the remaining amounts per pool and window. Join real readings and convert counts as usual. Add each total once to its known percentage before grading, pace, expiry, choice limits and scoring. Keep timestamps, reset evidence and unknown usage unchanged. Never synthesize a window. A pool graded `UNKNOWN` on real evidence stays unknown in selection. The blind exception and withheld checks still apply. An unmetered pool, a balance window and a blind pool without readings have no percentage to change.
3. Apply these grades to main, extra and veto pools. A pool that becomes `RED` only because of a reservation has rejection `pool_RED` as a main pool, even with permission for overflow. Paid usage still needs a real `RED` reading, explicit permission and every usual check. Neither `leader` nor `failover` reads reservations for any decision. The hook and `status` also use real readings alone.
4. Select using existing reservations. Only then, for a request with a primary, save one new ID covering its main and extra pools. For each pool with percentage readings, save **all** amounts of the tier. For each configured window without a reading, give one warning naming the pool and window. Its amount starts counting when the window has a known percentage. Never invent a reading. An unmetered pool, a pool with only a balance or a blind pool without readings keeps an empty map. An alternative or a veto alone gets no reservation. Return the top-level field `reservation_id` and show the ID in text. A query or a null primary gives no ID and never writes reservation data. The MCP input `reserve` is strictly boolean and defaults to `false`. Only `route` has `readOnlyHint: false`. The server instructions tell the agent to set `reserve` to `true` for a real start when the policy has reservations.

**End of a reservation.** The leader reads usage again before releasing a stopped worker’s ID. Release takes effect immediately, even if the next provider reading has yet to arrive. Until that update, a route can select the same pool again using the earlier percentage. Read usage again before starting another worker. If a worker fails to start, release its ID immediately. Otherwise the time limit ends the reservation at `now >= expires_ts`.

A window without a reading at creation can end only by release or expiry. Because one ID covers all its windows, the entire reservation then stays open until release or expiry, even if every window later gives a confirmation.

For reservations with an initial reading for every saved window, a usage source that can confirm final accounting may also put `"included_reservations": ["0123456789abcdef01234567"]` on a normalized reading. This asserts that the named workers have finished and this window includes all their use. The array must contain only well-formed reservation IDs. An absent or malformed array gives no evidence.

- Require this confirmation in the same input snapshot for **every** saved percentage window in every pool. Require at least one such window. Each confirming row must have known usage and match the joined observation time, reset and percentage for that window. The observation must be strictly later than creation. The pool must have complete, current evidence under both age limits.
- Time, an increase in aggregate use and a reset alone cannot identify finished work. Another worker can cause the increase. Ordinary Orca readings have no confirmation, so these reservations need release or expiry. This can temporarily count some use twice.
- A query ignores confirmed items only for that snapshot. The next successful reservation write with this evidence removes them permanently. Keep reporting the IDs until then, or release them. A list or release reads no usage and cannot infer completion.

**State and commands.** Use `$XDG_STATE_HOME/modelier/reservations.json`, or `~/.local/state/modelier/reservations.json` when the variable is unset, empty or a relative path. The UTF-8 file contains only a JSON array. An example entry follows.

```json
{"id": "0123456789abcdef01234567", "tier": "standard",
 "created_ts": 1893456000, "expires_ts": 1893456600,
 "pools": {"orchard": {"weekly": 2, "5h": 7.5}, "orchard_large": {"weekly": 2, "5h": 7.5}},
 "unobserved": {"orchard_large": ["5h"]}}
```

Use a unique random ID of 24 lowercase hexadecimal characters, a policy tier, epoch seconds and a nonempty object of pool IDs with the saved percentages. The optional `unobserved` object maps each affected pool to a nonempty list of distinct saved window names that lacked an initial reading. Store no agent, model, prompt, account or raw usage data. Create the Modelier state directory with mode `0700` and the file and lock with `0600`. Use the separate `.lock` file and the locking and atomic replacement procedure of the choices command, without a backup. Keep the lock through selection and save, or through the release. Remove expired items on every write. Readers see a complete snapshot and create no files.

A missing file means no reservations. Reject a symbolic link, nonregular file, invalid JSON, duplicate key or ID, unknown field or invalid entry. Validate even expired entries. On damage, a query adds a fixed warning to `warnings` and uses real readings only. A reservation request, list or release fails without replacing the file. A lock or write failure also gives an error.

- `reservations --json` gives `{"schema": 1, "reservations": []}` with the unexpired entries in file order.
- `release ID --json` gives `{"schema": 1, "reservation_id": "0123456789abcdef01234567", "released": true}`. A well-formed ID that is already absent or expired gives `false`.
- List and release use the system clock and need no policy or configuration. Both exit 0 on success and 2 on error. Route exit codes are unchanged.

## Leader function

```python
select_leader(policy: dict, current: str | None, readings: Iterable, now: float, *,
              exclude=(), max_age=None, withheld=()) -> dict
```

`leader.py` has this function. It is pure. It only recommends and never starts, stops or renames an agent. It uses the pool grades and the rejection reasons of `select_route`.

- `current` is the route ID of the current leader, or `null`. It can be a route that is not in `leaders`. It then has no limits, and only its pool grades count. A leader that a [choice](#choices) avoids keeps its `stop_from` and `warn_from`, and the windows that they need.
- `exclude` contains route IDs that must not lead next.
- `readings`, `now`, `max_age` and `withheld` have the same meaning and checks as in `select_route`. `withheld` changes nothing, because the blind exception never applies to a leader. A pool without a reading is `UNKNOWN`.
- An unknown route ID in `current` or `exclude` raises `ValueError`. A policy without `leaders` raises `PolicyError`, and the message names this field.

### State of the current leader

Use the first line that applies. The windows are those of the main and extra pools.

| Condition | `action` |
|---|---|
| No current leader | `null` |
| The main pool or an extra pool is `RED`, the pool in `vetoed_by` of the main pool is `RED`, or a window is at or above `stop_from` | `handoff` |
| The main pool or an extra pool is `UNKNOWN`, or a window in `stop_from` or `warn_from` has no known percentage | `unknown` |
| The main pool or an extra pool is `AMBER`, a window is at or above `warn_from`, or a [choice](#choices) without `tiers` and `domains` avoids the route | `warn` |
| All other cases | `continue` |

- A choice alone is never a reason to hand off, because the user can have a reason to finish the work first. A choice also never makes the action weaker.
- An unknown reading is never a reason to hand off. A veto pool that is `UNKNOWN` or `AMBER` changes nothing.
- An old reading can cause `handoff` if its percentage is known, because usage does not decrease before the reset. This agrees with the rule that a `RED` pool stays `RED`. After the reset, the percentage is unknown.
- A window has a known percentage if one or more of the main and extra pools have a known percentage for this name.

### Selection of the next leader

The function calculates this for each action, also for `continue`.

1. **Rejection.** Use the first reason that applies:
   - `current_leader` for the current route
   - `excluded_route` for a route in `exclude`
   - `shares_pool_<pool>` for the first main or extra pool that is also a main or extra pool of the current route. One limit must not stop the two leaders. This applies also to an unmetered pool.
   - `vetoed_by_<pool>`, `limited_by_<pool>`, `overflow_not_permitted`, `pool_RED` or `pool_UNKNOWN`, with the rules of `select_route`. Paid extra usage is never permitted.
   - `above_start_limit` if a window is at or above `start_below` or `stop_from`. Without the check of `stop_from`, a new leader could have to hand off immediately.
   - `window_UNKNOWN` if a window in `start_below` or `stop_from` has no known percentage
2. **Order.** First the routes without `emergency`, then `GREEN` before `AMBER`, then the routes without an `OVER_DAILY` main or extra pool, then the order of the list. The grade is the worst grade of the main and extra pools. Quota scores do not change this order.

### Result

```json
{
  "schema": 1,
  "current": {"route": "chef", "grade": "RED", "action": "handoff", "reason": "weekly 91%"},
  "next": {"route": "sommelier", "agent": "cellar-cli", "model": "cellar-reserve", "effort": "high",
           "vendor": "cellar", "pool": "cellar", "grade": "GREEN", "emergency": false,
           "reason": "weekly 20%"},
  "alternatives": [],
  "rejected": [{"route": "chef", "agent": "bistro-cli", "model": "bistro-grand", "reason": "current_leader"}]
}
```

- `next` is `null` if no leader is available. `alternatives` has all other available leaders, in order. `rejected` is in the order of the list.
- Without a current leader, the four fields of `current` are `null`.
- The reason of `current` starts with the reason of its pools, as in `select_route`. Then it can have these parts, with `; ` between them: `vetoed_by_<pool>: <reason>`, `<pool> <window> <used>% is at or above stop_from <limit>%`, `window_UNKNOWN: <windows>` and the same text with `warn_from`. Each window that reached a limit has its own part, for example `root weekly 50% is at or above stop_from 40%`. The last parts are `avoided by choice <id>` for each choice that avoids the current leader, with each action.

## Failover function

```python
select_failover(policy: dict, tier: str, domain: str, failed: str, readings: Iterable, now: float, *,
                limit_reached=False, authors=(), exclude_vendors=(), max_age=None,
                withheld=()) -> dict
```

`failover.py` has this function. It is pure. It tells if quota stopped a worker, and which route can continue its task. It only recommends and never starts or stops an agent.

- `failed` is the route ID of the stopped worker. It can be a route that is not in the cell. An unknown route ID raises `ValueError`.
- `limit_reached` means that the caller saw a clear usage limit message from the provider. A 429 response, a timeout, a login error or a lost process is not such a message. A value that is not a boolean raises `ValueError`.
- `tier`, `domain`, `readings`, `now`, `authors`, `exclude_vendors`, `max_age` and `withheld` have the same meaning and checks as in `select_route`.

### State of the stopped route

Use the first line that applies.

| Condition | `action` |
|---|---|
| `limit_reached` is true, or a main, extra or veto pool of the failed route is `RED` | `replace` |
| A main or extra pool of the failed route is `UNKNOWN` | `unknown` |
| All other cases | `not_quota` |

- The veto pool is the pool in `vetoed_by` of the main pool.
- `not_quota` means that quota did not stop the worker. The caller must find the cause first. A different model does not help.
- `unknown` means that the function cannot tell if quota stopped the worker. It is not proof of a limit.
- The blind exception never applies here. A pool without a reading is `UNKNOWN`.
- An unmetered pool is `GREEN`. Only `limit_reached` can give `replace` for a route that has only unmetered pools and no `RED` veto pool.

### Selection of the new route

The function calculates this for each action.

1. **Failed route.** The failed route has the rejection `failed_route`.
2. **Shared pools.** A different route that shares a main or extra pool with the failed route has the rejection `shares_pool_<pool>`, for the first such pool of this route. An unmetered pool has no quota that ends, so it rejects a route only if `limit_reached` is true. A route that uses only other pools stays available, also with the same vendor. With `limit_reached`, a route whose veto pool is a main or extra pool of the failed route has the rejection `vetoed_by_<pool>`, because the message is newer than the reading.
3. **Usual selection.** Apply the [route function](#route-function) for the same tier and domain to the other routes. Its order, preferences, authors and vendor rules do not change. Paid extra usage is never permitted.

### Result

```json
{
  "schema": 1, "tier": "standard", "domain": "coding",
  "failed": {"route": "cook", "grade": "RED", "action": "replace", "reason": "weekly 91%",
             "resets_at": "2030-01-05T00:00:00Z"},
  "primary": null,
  "alternatives": [],
  "rejected": [{"route": "cook", "agent": "bistro-cli", "model": "bistro-petit", "reason": "failed_route"}],
  "warnings": []
}
```

- `primary`, `alternatives`, `rejected` and `warnings` have the shapes of the [route result](#result). The failed route occurs in `rejected` only if it is in the cell.
- `grade` is the worst grade of the main and extra pools of the failed route. A veto pool does not change it.
- `reason` starts with the reason of these pools, as in `select_route`. Then it can have `vetoed_by_<pool>: <reason>` and `limit_reached`, with `; ` between them.
- `resets_at` is the latest reset time of the `RED` windows in the `RED` main, extra and veto pools, in UTC to the second. It is `null` without such a window, or if one of these windows has no reset time, for example a balance. Thus it is also `null` when only `limit_reached` gives `replace`.

## Choices

[The user page](CHOICES.md) explains the file. `choices.py` has these functions:

```python
load_choices(path, *, optional=False) -> dict | None
parse_choices(data) -> dict
apply_choices(policy: dict, choices: dict | None) -> dict
```

`load_choices` reads the file, and `parse_choices` checks its data. Both raise `PolicyError`, with paths that start with `choices`. With `optional`, `load_choices` returns `null` if the path does not exist. A broken link is an error. `apply_choices` is pure. It returns a new policy and does not change its arguments. With `null`, it returns the same policy.

### Fields

The file is a UTF-8 JSON object with integer `schema` 1, the optional string `priority` and the optional lists `pins`, `avoid`, `limits` and `notes`. A list can be empty and has a maximum of 50 items. An unknown field, a duplicate key and a wrong type are errors, as in a policy.

| List | Necessary fields | Optional fields |
|---|---|---|
| `pins` | `id`, `route` | `tiers`, `domains`, `effort`, `note`, `date` |
| `avoid` | `id` and exactly one of `route`, `vendor` and `pool` | `tiers`, `domains`, `note`, `date` |
| `limits` | `id`, `pool`, `window`, `stop_at` | `note`, `date` |
| `notes` | `id`, `text` | `date` |

- An `id` is unique in the file. It has 1 to 64 ASCII letters, digits, `_` or `-`.
- `tiers` and `domains` follow the rules of `order`. Without one of them, the item applies to all of its values.
- `window` is a permitted window name, but not `balance`. `stop_at` is a number from 0 to 100.
- `date` is a real date in the form `YYYY-MM-DD`, and not `null`. No rule uses `date` or `note`.
- A route, vendor, pool or effort with a character that is not printable is an error, as in the commands. A tier, domain or window with such a character is not a permitted value. A `note` or `text` can have such characters.
- `note` and `text` have a maximum of 500 characters. With the maximum of 50 notes, the field `choices` of a result stays far below 1 MiB, the limit of the Orca plugin.
- An unknown route, vendor or pool is not an error. See `unused`.

### Priority

The hook, status, MCP tools, `route` and `failover` use the same priority for task routes. It has no effect on leader selection. Only these values are valid.

- `balance` is the default. Use all [selection steps](#steps) as written.
- `performance` uses the rank from step 4 as the score, rounded to two decimals. The full rank still breaks ties. Omit quota and session penalties and skip `order` and `prefer`. Permitted paid overflow keeps its extra cost from step 5.
- `saving` puts unmetered routes first in the sort of step 8. A route qualifies only if its main pool and all extra pools have `unmetered: true`. Within each group use the usual order and scores.

All priorities keep the same checks for availability, paid use, pins and excluded vendors. Pins keep their positions as described below. For all other routes, complete both passes for non-blind routes before selecting any blind route. With `performance` and `saving`, sort emergency routes after usual routes within each of these two groups, even in the second pass.

### Effect

1. **Avoid.** An item matches its route, each route of its vendor, or each route with its pool as the main pool or an extra pool. Compare vendors as `select_route` does. Remove the matching routes from the cells of its tiers and domains. They do not occur in `rejected`. If the item has no `tiers` and no `domains`, also remove them from `leaders`. An empty cell gives no route and never uses `*`. An empty list of leaders gives `next: null`. A policy that never had `leaders` still gives its error. An avoided route can still be an author, the current leader or the failed route. As the current leader, it keeps its limits and gets [at least `warn`](#state-of-the-current-leader).
2. **Pin.** Apply the pins in the order of the file, after the avoid items. In each cell of its tiers and domains, the pin gives its route the next pin position. A second pin for the same route in one cell has no effect. The effort of the pin replaces the effort of the slot. If the cell does not have the route, add a slot at its end. This slot has the highest rank of the cell, and its effort is `null` if the pin has none. A pin never adds a tier or a cell that has no routes in the policy, also not from `*`. A pin has no effect on leaders.
3. **Limit.** If the percentage of the window is at or above `stop_at`, the window is `RED` and not expiring. This is the last rule for a window, so no other rule changes it. The reason shows it, for example `weekly 82% RED by limit 80%`. If two limits have the same pool and window, the lower one applies. The window is also a required window of the pool, and the pool cannot use the blind exception. Thus an unknown percentage gives `UNKNOWN`. A pool that reached a limit has the rejection `pool_RED` and never uses overflow, also with permission.

**Cells from `*`.** A choice for some domains can make a difference between domains that use the same `*` cell. Each domain with a different result gets its own cell after the cells of the policy, in the order of the domains. `status` shows these cells too. If each of these domains gets its own cell, remove `*`.

**Pin positions.** A score cannot keep a route first, because `order`, `prefer` and the session penalty change it. Thus a slot has the internal field `pin` with its position. `select_route` applies the usual rejections to a pinned route. Then these rules apply:

- `order` and `prefer` ignore pinned routes. They do not move them or compare other routes with them.
- The available pinned routes come first, in the order of their positions, also if the slot is an emergency slot or the pool is blind. The other routes follow in the usual order. The first pass takes no other route of an agent that has a pinned route with the same `blind` flag.
- The `score` of a pinned route does not change. Thus the primary route can have a higher score than an alternative.
- A pinned route that uses permitted overflow has no pin position. Its score decides, so a pin never prefers paid usage.

**Blind and paid use of a pinned route.** A pin can add a route to a cell that does not have it. The blind exception and permitted overflow then apply to this route as to each other route of the cell. Thus a pin can change the primary from `null` to this route. This is correct, because the user selected the route. The pin itself gives no permission: the policy permits `blind`, and paid usage needs `overflow` in the policy and `allow_overflow` from the caller.

A policy file cannot contain the internal fields `pin`, `stop_at`, `leaders_avoided` and `choices`.

### Field `choices` of a result

If there is a file, the JSON results of `status`, `route`, `leader` and `failover` have one more field at the end. Without a file, this field is absent and the output does not change.

```json
{"choices": {"applied": ["p1", "l1"], "unused": ["a1"],
             "notes": [{"id": "n1", "text": "Ask before a change of the database"}]}}
```

- `applied` has the IDs that match this result, in the order `pins`, `avoid`, `limits` and then of the file. A pin matches if it has a position in the cell. An avoid item matches if it removed a route from the cell or stopped a pin. For `leader`, it matches if it removed a leader or avoids the current leader. A limit matches if its pool is a main, extra or veto pool of the result, also below `stop_at`. `status` has the IDs of all cells.
- `unused` has the IDs of the choices that cannot have an effect with this policy. These are a pin without a position in any cell and an avoid item with an unknown name. A limit of an unknown or unmetered pool is also unused.
- `notes` has the ID and text of each note.
- Each `reason` of a result with this field has a maximum of 256 characters, because Orca refuses a complete result with a longer text. Count UTF-16 units after JSON writes its escapes, so a quote or a backslash counts as two. A longer reason of a pool shows the windows with the worst grade first, and then the number of the others, for example `weekly 82% RED by limit 80%, 27 more windows`. The names of missing windows have their own number. A reason of more than one pool can end a part with `12 more`. For more than one choice that avoids the leader, a longer reason has `avoided by 50 choices`.
- The text output ends with the line `choices: applied p1, l1; unused a1`, then one line `note: <id>: <text>` for each note. Without a match it has `applied none`. Without unused choices it does not have that part.

### Files

- The configuration gives the file: the path in its field `choices`, or `choices.json` in its folder. Only the default file can be absent.
- With `--policy FILE`, use only the file in `--choices FILE`. `--choices` without `--policy` is an error.
- A file that is not valid gives exit 2, or an MCP result with `isError: true`. For the file of the configuration, and always for `status`, the error is a fixed text. For `--choices` in the other commands, it names the field. The command `choices` always names the field.

### Choices command

```sh
modelier choices
modelier choices priority VALUE
modelier choices pin ROUTE [--tier T]... [--domain D]... [--effort E] [--note TEXT]
modelier choices avoid (--route ROUTE | --vendor NAME | --pool ID) [--tier T]... [--domain D]... [--note TEXT]
modelier choices limit POOL --window W --stop-at N [--note TEXT]
modelier choices note TEXT
modelier choices remove ID
```

Each form also takes `[--policy FILE --choices FILE]` and `[--json]`, before or after the name of the action. `--tier` and `--domain` also take more than one value. `choice_commands.py` does the work of this command. Only the command line changes the file. The MCP server and the hook never do. No action reads quota, or changes the policy, the configuration or the usage.

**Files.** Without `--policy`, use the policy and the choices file of the [hook configuration](#hook). `--policy` and `--choices` must occur together. `choices` without an action does not read the policy. It shows no choices if the default file does not exist. A different file that does not exist is an error, as in other commands. `priority`, `pin`, `avoid`, `limit` and `note` make the file and its folder. `remove` does not.

**Checks.** An action that changes the file needs a valid policy, and a present file that is valid. It does not change a file that is not valid, and the error names the field. The route, vendor or pool of a new item must be in the policy. Compare vendors as `select_route` does. The error has a maximum of five similar names of the policy, and never the text of the user. An effort and a window name are not checked, and a warning says this. A route, vendor, pool, window, effort or ID with a character that is not printable is an error. A note or a text can have such a character. The file keeps it, and the text output shows it as an escape.

**Different files.** The choices file, `<file>.bak`, `<file>.lock`, the policy and the configuration that the command uses must be different files. If two of them are the same file, by path, through a symbolic link or through a hard link, the command gives an error. `<file>.bak` and `<file>.lock` must not be symbolic links. The command checks this before it makes the folder, the lock or a different file.

**Items.** A new item gets the date of today in local time, and the ID `p`, `a`, `l` or `n` with the lowest number from 1 that no item has. The file keeps `tiers` and `domains` only if the user gives them, because an `avoid` without them also applies to leaders.

| New item | Present item | Result |
|---|---|---|
| `pin` | Same route, tiers and domains, also the same effort and note | `unchanged` |
| `pin` | Same route, tiers and domains, a different effort or note | `replaced`. The item keeps its ID. |
| `limit` | Same pool and window, and the limit that applies has the same `stop_at` and note | `unchanged` |
| `limit` | Same pool and window, a different `stop_at` or note | `replaced`. All limits of this pool and window become one, with the ID of the first. |
| `avoid` | Same target, tiers, domains, effect on leaders and note | `unchanged` |
| `note` | Same text | `unchanged` |

An item that is not in this table is `added`. Two sets of tiers or domains are the same if they have the same values. No field `tiers` or `domains` means all values. Of two pins of one place, only the first one can change. A list with 50 items cannot get one more.

**Writing.** Lock `<file>.lock` with `flock`, or on Windows with `msvcrt.locking`. The lock must be a regular file with one name. Make it with `O_EXCL`, or open the present file with `O_NOFOLLOW` where the system has it. Then compare the open file with `lstat` of the path, so that a link is an error on each system. Only after this check, set the mode `0600` through the open file. Windows has no such mode. The system releases the lock of a process that stops. Wait a maximum of 30 seconds for it. A system without these locks gets an error. In the lock, read the file, write a temporary file in the same folder, call `fsync` and then `os.replace`. Before the file changes, write its previous content to `<file>.bak` in the same way. A new file has the mode `0600`. A change keeps the mode, and `<file>.bak` gets it too. For a symbolic link, use the target and its folder. A link without a target is an error. A path that is not a regular file is an error.

**Output.** The JSON output of `choices` without an action is:

```json
{"schema": 1, "action": "show", "file": "choices.json", "pins": [], "avoid": [], "limits": [], "notes": []}
```

If the file has a priority, the output also has `priority`. The text shows it just after the file name. The command `choices priority VALUE` writes only that field, even for an explicit `balance`. It skips the write if the field already has that value. It prints `priority: saving` for `saving`, or the following JSON with `--json`.

```json
{"schema": 1, "action": "priority", "file": "choices.json", "priority": "saving"}
```

The items are as the file has them. The other actions give:

```json
{"schema": 1, "action": "added", "file": "choices.json", "list": "avoid",
 "item": {"id": "a1", "vendor": "cafe", "date": "2030-01-01"}, "old": [],
 "effect": {"cells": 44, "leaders": 1}, "warnings": []}
```

- `action` is `added`, `replaced`, `unchanged` or `removed`. With `removed`, `item` is the removed item.
- `old` has the items that a `replaced` item had before.
- For a pin, `effect` is `{"cells": N}`. N is the number of pairs of tier and domain, from 44, that the item matches, as in `applied`. An avoid item also has `leaders`, the number of leaders that it removes. A limit has `{"stop_at": N, "id": ID}`: the percentage that applies to its pool and window after `apply_choices`, and the ID of the limit that gives it. A file that a person wrote can have two limits of one window, so this can be a different item. Both values are `null` if no limit applies, also for a pool that is unmetered or not in the policy. A note has `null`. For a removed pin or avoid item, this is the effect before the removal. For a removed limit, it is the limit that applies now.
- After a change, `warnings` names each pair of tier and domain that has a route in the policy and none with the choices. Each tier has its own warning. It also tells if no leader is left.

Exit 0: the command did its work, also with `unchanged`. Exit 2: an option, the configuration, the policy or the choices file is not valid, or the file cannot change.

## Orca usage

```python
parse_usage(data) -> dict
read_usage(pools, *, max_age=1800, required_windows=None, run=None, clock=time.time,
           wait=time.sleep, env=None) -> dict
```

Both functions return `{"readings": [], "problems": [], "withheld": []}`. A problem is `{"pool": "claude", "reason": "too_old"}`.

`parse_usage` is pure. It gets the decoded output of `orca account list --json` and reads only `result.rateLimits`. If this object does not exist, the function raises `ValueError` with a fixed text and without a cause. An empty object is valid.

- **Pools.** Use each value that is an object with a text in `provider`. The pool ID is this text with `-` changed to `_`, for example `opencode_go`.
- **Permitted names.** A provider and a bucket ID have only ASCII letters, digits, `-` and `_`. A bucket name can also have spaces. The maximum is 64 characters. A missing or invalid provider name produces no reading or problem. Its usage data still counts for withheld usage.
- **Windows.** Read `session`, `weekly` and `monthly`. If `buckets` is a list with items, read only the buckets.
- **Bucket names.** A bucket with the ID `<group>-<window>` goes to the pool `<provider>_<group>`, for example `gemini-weekly` to `antigravity_gemini`. The last `-` divides the ID, and `-` in the group becomes `_`. A bucket without such an ID uses its `name` in small letters as the window of the provider pool.
- **Window names.** A `session` window with a length of full hours below one day gets the name `<number>h`. It keeps the name `session` if Orca gives no length.
- **Values.** Copy `usedPercent`, `windowMinutes`, `resetsAt` and `updatedAt`. Orca gives the times in milliseconds. The readings have seconds.
- **Bad values.** If the percentage, the length, the reset or the time is not valid, `used_pct` is `null` and the pool has the problem `bad_value`. A `null` reset or length is valid, and a missing one is the same as `null`. The number rules of `Rules for readings` apply. A bad field is `null` in the reading.
- **Bad windows.** A window that is not `null` and not an object gives one reading with `used_pct` of `null`, and `bad_value`. If `buckets` is not `null` and not a list, the provider pool has `bad_value`, and the function reads the three windows.
- **Bad buckets.** The pool of a bucket is not known if the bucket is not an object or has no permitted name. It is also not known if some buckets of the provider have an ID with a group and a window, and this bucket does not. The buckets of a provider are the buckets of all values with the same pool ID of the provider. Then the provider pool and each bucket pool of the provider have `bad_value` and no readings. If not, the good windows could hide an empty one.
- **Withheld usage.** `withheld` is a sorted list of distinct pool IDs without a final reading whose provider supplied usage data. Any non-null `session`, `weekly`, `monthly` or `buckets` value counts, including malformed values and empty lists, regardless of status. A status alone or an absent provider supplies no usage data.
- **Provider scope.** A pool belongs to a provider if its ID equals the normalized provider ID or starts with that ID followed by `_`. For example, data for `bistro` covers `bistro_tea` even if only a different bucket has a reading. If any entry with usage data has a missing or invalid provider name, all pools without a final reading are withheld. Standalone `parse_usage` can check only the provider and bucket pool IDs identifiable in the input.
- **Status.** If `status` is not `ok`, the pool has no readings and the problem `unavailable`. The status `fetching` gives the problem `missing`, because a second run can help. A provider with the status `ok` and without a window also has the problem `missing`.
- **Plans.** Read only `planType` on the provider entry for the plan. Accept 1 to 24 ASCII letters, digits, spaces, `+`, `-` and `_`, with no initial or final space. Ignore other values without a usage problem. The optional `plans` object maps pool IDs to plan names. Each bucket pool inherits its provider's plan. If valid values for a pool differ, including across attempts, use `null`.
- **Privacy.** Return only the readings, withheld pool IDs, problems and permitted plans in this section. Never copy an email, an account ID, an error text or a description. An exception that these functions make does not contain a part of the output, and has no cause. Python adds an exception that the caller handles at that time. That exception belongs to the caller. `read_usage` never lets an exception of the decoder out.

`read_usage` runs the command and calls `parse_usage`. `pools` contains the pool IDs that the policy uses and that have quota. The result has only these pools. `pools` is a list, a tuple or a set of strings. Each other type raises `ValueError`.

`required_windows` is `null`, or a dictionary from a pool ID to a list, a tuple or a set of window names. Each other type raises `ValueError`. The callers give the `required_windows` setting of each requested pool. The function ignores pools that are not in `pools`.

- The command is the value of `ORCA_CLI_COMMAND`. Use the value as one argument, because a path can have spaces. If it is not set or is empty, the command is `orca-ide` on Linux and `orca` on other systems. On Linux, `orca` can be a screen reader.
- `run` gets the list of arguments and returns the standard output. The default runs the command without a shell and stops it after 20 seconds. It uses the supplied `env` when present and inherits the environment otherwise.
- If the command fails or a pool has a problem that is not `unavailable`, wait 5 seconds and run the command one more time. Thus an absent required window also causes the second run. Never run it a third time.
- A valid output is one that `parse_usage` accepts. `readings` has the readings of all valid outputs together. A reading of the second output that is equal in all fields to a reading of the first output occurs one time. Thus one pool and window can have more than one reading. `read_usage` does not choose between them. [Rules for readings](#rules-for-readings) join them in `select_route`.
- If no output is valid, `readings` is empty and each pool has the problem `command_failed`.
- If the last valid output has a bucket without a known pool, the pools of that provider have no readings from any output, and they have `bad_value`. These are all provider and bucket pools that either output names. If only the first output has this defect, the readings of the second output count.
- Read `clock()` after the last run. Find the problems from the readings of the result. A reading is good if its `used_pct` is known, its time is not later than `clock()` and it is not too old. A reading is too old if its time is more than `max_age` seconds before `clock()`. Round this age to milliseconds first. The rules for `max_age` are the same as in `select_route`. If it is `null`, no reading is too old.
- A window with a good reading gives no `bad_value` and no `too_old`. A window without a good reading gives `bad_value` if a reading has `used_pct` of `null` or a later time, and `too_old` if a reading is too old.
- A pool with readings has the problem `missing` if a required window has no reading with this exact window name and a known `used_pct`.
- A pool with readings keeps a `bad_value` for a `buckets` value that is not a list, or a `missing` for a value without a window, only if each output with readings of this pool has the same problem.
- A pool without readings has the problems of the last valid output. If it has none, the problem is `missing`. But if its ID starts with the pool ID of an unavailable provider and `_`, the problem is `unavailable`.
- A pool has each reason one time at most.
- Apply the provider scope to every requested pool, including IDs absent from the output. Count data from either successful parse, including readings that the result does not have. Exclude pools with a final reading from `withheld`. If both attempts fail, `withheld` is empty.
- Keep an old reading in `readings`. `select_route` applies `max_age`, and a `RED` pool must stay `RED`.

`orca account list` returns stored readings and has no option to refresh them. Thus the second run helps only if Orca refreshed the usage in this time.

The caller of `select_route` takes `now` after `read_usage` returns. If Orca gives `null` for an optional window of a pool, the other windows alone set the grade.

## Provider balances

All quota commands, the hook and MCP read each requested pool with a `reader` once, before Orca. Files, standard input and usage commands run first where supported. A reading from any of them for any pool with a reader is a duplicate source error, even outside the requested set. Orca receives only remaining pools without a reader. The child environment for both Orca and usage commands omits every configured `key_env` variable in the policy.

`usage_provider.read_balance(name, pool)` takes a pool ID and its validated pool settings. It returns `{"pool": name, "window": "balance", "balance": amount, "observed_ts": time}` on success. The amount is a float and the observation time is the system time in epoch seconds after the response. It returns `None` on failure. The caller then adds `{"pool": name, "reason": "provider_failed"}` to the usage problems and gives no reading for that pool. Its grade is `UNKNOWN`. Continue with other pools. Never use a partial answer, retry, or substitute a different source.

- Read only the named environment variable for authentication. A missing or empty value or a character outside printable ASCII without spaces is an error. Send it only as the bearer token in the `Authorization` header of a direct HTTPS GET to the fixed addresses below. Follow no redirects. Never include a key, response text or exception details in a result, log, error or command argument.
- Read up to 32 pools in parallel. All provider requests share one five-second deadline, including both OpenRouter calls. Keep only results completed by the deadline. Resolve each provider hostname once per batch in an isolated Python process with an empty environment. Connect to the numeric addresses and verify TLS against the original hostname. At the deadline, interrupt open sockets and send a kill signal to any blocked resolver. Share one additional 250-millisecond allowance across all reader joins and resolver waits. Reap children that exit. If the kernel has not terminated a child by then, return without waiting longer. A surviving resolver does not keep a reader thread alive. Pools still waiting for a worker also fail. Each answer must have status 200 and at most 65,536 body bytes. Require a complete UTF-8 JSON object. Reject duplicate fields, NaN, infinity and an `error` field. Ignore unrelated metadata. Values above 1000000000000000 fail. Negative amounts fail except for the OpenRouter budget below. No currency conversion is permitted.
- [OpenRouter](https://openrouter.ai/docs/api_reference/limits) requires one key with access to both endpoints. At `https://openrouter.ai/api/v1/credits`, subtract `data.total_usage` from `data.total_credits` in decimal before conversion to a float. At `https://openrouter.ai/api/v1/key`, take the minimum of this credit, the remaining key cap (`data.limit_remaining`) and the effective budget (`data.effective_budget.remaining_usd`), including zero. A numeric `data.limit`, if present, must be at least the remaining amount. Only explicit nulls for both limit fields mean no key cap. The [OpenRouter response schema](https://openrouter.ai/openapi.json) requires `data.effective_budget`. An explicit `null` means no budget. Otherwise it must be an object with numeric `remaining_usd`. Count a negative remaining budget as zero because OpenRouter blocks requests. A missing field or wrong type gives no reading. All non-null amounts must be JSON numbers in USD. Reject an explicit different currency at the top level or in `data`. Do not infer a remaining limit from lifetime usage.
- [DeepSeek](https://api-docs.deepseek.com/api/get-user-balance/) at `https://api.deepseek.com/user/balance` must return a boolean `is_available` and a `balance_infos` array. Require exactly one entry matching the pool currency. Use only its `total_balance`, a decimal string under the reading number rules. Do not add grants or other currencies. If `is_available` is false, accept only a zero balance, which grades `RED`.

## Command

`cli.py` has `main(argv=None) -> int`. The installed command `modelier` and `python -m modelier` call it.

```sh
modelier route [--policy FILE [--choices FILE]] --tier standard --domain coding [--usage orca] [--json]
```

| Option | Meaning |
|---|---|
| `--policy <file>` | Read this policy directly and skip the [hook configuration](#hook). By default, use that configuration. |
| `--choices <file>` | Use these [choices](#choices) with `--policy`. Without `--policy`, the configuration gives the choices. |
| `--tier`, `--domain` | The type of the task. Necessary. |
| `--author <route>` | Exclude the vendor of this author route. Repeatable with other authors and `--exclude-vendor`. An unknown route gives exit 2 and an error naming only the option, without its value. |
| `--exclude-vendor <name>` | A vendor to exclude. The caller can give it more than one time. |
| `--reserve` | Save a [reservation](#reservations) for the selected primary route. Off by default. |
| `--allow-overflow <pool>` | Permits paid extra usage for one pool. The caller can give it more than one time. |
| `--usage <source>` | `orca`, a file, or `-` for standard input. Repeatable. |
| `--usage-command <text>` | A program and its arguments. Repeatable. |
| `--max-age <seconds>` | The maximum age of a reading. The default is 1800. |
| `--now <time>` | The clock for tests, in the form of `until` in a policy. It is invalid with `--reserve`, explicit or default `orca`, any `--usage-command` or a requested pool with a `reader`. |
| `--json` | One JSON object. Without it, the output is text for a person. |

- A usage file is a JSON list of normalized readings, or an object with this list in `readings`. An item that is not an object is an error. Each `window` must be a permitted bucket name from `Orca usage`, because its text goes into the output. A missing or different `window` is an error. These rules apply to all readings in the file.
- With no source options, use the configured programs and then Orca. Any `--usage` or `--usage-command` replaces this entire default. Repeating the same source under one option is an error. Neither the policy nor the choices file can specify a program.
- Read files, standard input and programs before Orca. Two of these sources naming the same pool are an error (exit 2), even for old readings or pools outside the cell. Name the pool in the error only if the policy defines it. A single source can give several readings for a pool.
- Split each `--usage-command` with `shlex.split`. Use configured argument lists directly. Run the programs in parallel under one 30-second deadline (10 seconds for the hook), without a shell, with standard input at EOF and standard error discarded. Apply all usage file rules to its standard output. Stop the process group immediately after the program exits, on success or error. Also stop the group when the deadline expires or the program writes more than 1 MiB (1,048,576 bytes) to standard output.
- A usage program must not leave processes running in the background. A child that starts its own session leaves the process group. Modelier does not search for or stop processes outside the group.
- If splitting or starting fails, the program exits unsuccessfully, a limit is exceeded or output is invalid, discard all its readings and continue. Add `{"source": "command 1", "reason": "command_failed"}` to `usage_problems`, numbering programs from 1 in configuration or option order. Never include the command text or either output stream in an error. A failed program can cover any pool, so pass all policy pools as `withheld` to disable blind selection for this run.
- With `orca`, request only the metered main and extra pools of the cell and direct metered `vetoed_by` pools of main pools that still need readings. Any reading for a pool from another source excludes that pool. Skip Orca if none remain. Take the current time after all reads.
- Include Orca's `withheld` pools in the set passed to `select_route`. Orca failure alone does not disable blind selection. Omit `withheld` from the output.
- The JSON output is the result of `select_route` with one more field, `usage_problems`. It lists program failures, [provider failures](#provider-balances) in pool ID order and then the problems of `read_usage`, which keep their `pool` field. With no problems it is an empty list.
- The text output has one line for each selected route, each rejected route, each warning and each usage problem. It marks each blind route with `blind`. With exit 3, it also has the line `no route is available`.
- Exit 0: a route is available. Exit 3: no route is available. Exit 2: an option, the policy or the usage file is not valid.
- With exit 3, the output has the same form, and `primary` is `null`.
- An error goes to the standard error stream as one line, without a traceback. For an unknown option, an unknown command or an extra argument, the full line is `modelier: error: unknown option or extra argument`. It never repeats the unrecognized text. Other errors name the option or field. An error never copies usage data except for a duplicate pool ID already in the policy.

### Leader command

```sh
modelier leader [--policy FILE [--choices FILE]] [--current ROUTE] [--exclude ROUTE]... [--json]
```

- The options `--usage`, `--usage-command`, `--max-age` and `--now` have the same rules as in `route`. Without `--policy`, read the default [hook configuration](#hook) as `status` does. If this configuration is missing or not valid, the error tells the user to give `--policy`.
- An unknown route in `--current` or `--exclude` is an error that names only the option.
- Read the quota one time, for the metered main, extra and direct veto pools of all leaders and of the current route. For pools read through Orca, give `read_usage` their `required_windows`. For the main and extra pools of each leader, also give the window names in its `start_below`, `warn_from` and `stop_from`. Thus an absent window causes the second attempt and the problem `missing`. If only one of the pools of a leader has this window, the others also get this problem. It does not change the result.
- The JSON output is the result of `select_leader` with `usage_problems`. The text output has one line for the current leader, the next leader, each alternative, each rejected leader and each usage problem.
- Exit 0: the result is complete, also when the action is `handoff`. Exit 3: no next leader is available, and the text has the line `no next leader is available`. Exit 2: an option, the policy or the usage file is not valid, or the policy has no `leaders`.

### Handoff command

```sh
modelier handoff --run R --current ROUTE --brief-file F [--exclude ROUTE]... [--owner-request] [--apply] [--json]
modelier handoff --accept K [--apply] [--json]
modelier handoff --rescue --run R --current ROUTE [--limit-reached] [--apply] [--json]
modelier handoff --cancel K [--json]
```

Run the first three forms from the project Git worktree or a subdirectory in a live Orca chat.
The current directory selects the project. Without `--apply` these forms only read.
A plan reserves nothing. The fourth form closes an open journal immediately and makes no Orca call.
Only this CLI command can transfer a Run. The MCP server, panel, hook and timers cannot start it.
Workers continue throughout. Never create a Run or start, stop or repeat a worker during a transfer.

**Invite.** Give the full Run ID and the route of the current leader. Use the default hook configuration,
policy, choices and quota as in [leader](#leader-command). Use the same local host and state directory
in both chats. The current leader's chat can belong to any folder, including one outside Git.
Check its session identity and route. The caller of `run-current` must hold R.
For `continue`, `warn` or `unknown`, stop.
Use `--owner-request` only when the owner directly requested the handoff. This flag bypasses only
that action check. Use the first eligible leader. No form permits paid overflow.

F must be a regular file inside this worktree, at most 65536 bytes. Its final component cannot be a
symbolic link. Its resolved relative path can contain up to 512 letters, digits, underscores, spaces,
dots, slashes and hyphens. A file outside the worktree gives exit 2 with a specific message that
omits the path. Modelier checks no content. Keep the file available until the new leader reads it.

For both a plan and an invitation, use the full worktree ID from the leader's `agent show` reply
when the chat is in the current Git worktree. Keep any folder workspace suffix. Skip
`orca worktree current` in this case because several workspaces can share a Git root.
If the leader's chat is elsewhere, use `orca worktree current --environment local --json`.
If the path is ambiguous, stop before launch with exit 3 and tell the user to set `ORCA_WORKTREE_ID`
to the full workspace ID and run the command again. Also stop with exit 3 if Orca cannot identify
the Git worktree or the returned path or ID does not match its root.
One `agent launch` asks for the selected agent and model, effort if specified, `--surface chat` and
`--worktree id:<worktreeId>`. The new chat and any worktree ID in the launch reply must match
the full destination ID.
The fixed prompt gives the relative brief path and the accept command with K. It permits coordination
only after `moved`. The result must identify a new structured chat and give `journaled` for prompt
delivery. If neither the launch reply nor `agent show` gives the model, return `invited` with a
`warning`. Check the model in the invited chat. A reported agent, model or specified effort that
conflicts with the plan leaves the journal `uncertain` and prevents acceptance. When invited, the
outgoing chat must stop coordinating.

**Accept.** K identifies one invitation. Only its recipient can take R. The chat must be in the
current Git worktree and its full Orca worktree ID must match the hash in the journal.
An invitation without this hash cannot be accepted. The caller must be an unbound
chat, because `run-use` can release its other Runs. Check the old generation and any visible owner
with `run-show`. Check that the original route, agent, model and effort are still eligible. An omitted
model permits acceptance. A conflict reported by the invited chat during `--accept K --apply` marks
the journal `uncertain` before any change to the Run.
Use `run-use --id R` and then `run-current`. Require the old address and generation in
`previousCoordinator`, the same Run and a matching higher generation in both replies, and no other
visible owner. Show open task IDs and statuses, active dispatches and the Git branch and changes.
Include connected workers and follow the pages. Use the dispatch status, because a finished worker
can still have an active terminal.

**Rescue.** The old chat can belong to any folder. Use a different, unbound non-worker chat in the
current Git worktree for the first eligible leader. Use `--current`
for the old route and leader selection for the new route, even when an agent has several models.
Check each chat's agent and any reported model against its route. Do not substitute another route
based on the chat fields.
Require a RED main, extra or direct veto pool of the old route, or `--limit-reached` with the same
meaning as in [failover](#failover-command). A 429 response, timeout, login error or lost process
does not qualify. A leader threshold alone cannot authorize rescue. With the flag, exclude candidates
whose veto pool belongs to the old route. Check the old chat with `agent show`. Its state and any
main agent state must be `idle` or `done`. Use the same transfer and checks as in accept.
**Stop the old chat.** It can resume after its reset. Modelier never cancels its turn.

**Journal and recovery.** Each Run has one JSON file and a separate lock in
`$XDG_STATE_HOME/modelier/handoff`, by default `~/.local/state/modelier/handoff`. Use directory mode
0700 and file mode 0600. K has 64 lowercase hexadecimal digits. Its first half selects the file by
Run ID and its second half is random. Keep only the key, Run and session IDs, generation, policy
route names and launch settings, the SHA-256 hash of the destination worktree ID, state, step and any
retry ID. Do not save paths, account data, prompts, briefs or Orca receipts.
Hold the lock during changes. Atomically write `uncertain` before each Orca
change. The states `invited` and `uncertain` block a second handoff, including rescue.

On a lost reply with an Orca recovery ID, retry the identical command once using only
`--retry-launch` with the operation ID or `--retry-request` with the orchestration request ID.
Respect a refusal to retry. Without an ID, after interruption, or if confirmation fails, inspect
the workspace, both chats and the actual Run owner. A transfer can have taken effect even on error.
Never launch again or bind back to resolve uncertainty. Use `--cancel K` only after inspection.
It closes only the journal. It leaves the chats, workers and actual Run binding unchanged.

**Results.** With `--json`, standard output has one object, including on error. Each object has
`schema` 1, `result` and `message`. As available, it adds the leader `action`, `next` with
`route`, `agent`, `model` and `effort`, the journal `key` and a `warning` for rescue or an invitation
with an unreported model. A successful cancellation can give the chat address in `inspect`.
Errors omit session and Run IDs.
Only `moved` gives `tasks` (id and status), `workers` (dispatch, task and state) and `git`
(the short Git status with the branch). Text output shows the same fields.

| Exit | Result | Meaning |
|---|---|---|
| 0 | `plan`, `invited`, `moved`, `cancelled` | The requested step succeeded. Only `moved` permits the new chat to coordinate. |
| 2 | `invalid` | Check options, configuration, brief, local files or required response fields. |
| 3 | `stopped`, `blocked` | The leader action or a prerequisite stopped the command before an Orca change. |
| 4 | `invited`, `uncertain` | A handoff is already open or an Orca change lacks confirmation. Inspect before proceeding. |

**Orca integration limits.** Tests use a false program. The following behaviors have no real transfer test.

- Caller identification by `status` and `ORCA_AGENT_SESSION_ID`, worker detection by the structured worker
  handle or caller flag, chat state, worktree identity and the presence of model and effort fields.
  Orca 1.4.329 can omit the model from both the launch and chat replies. In that case, the invitation
  warns that Modelier cannot verify the actual model. Folder workspace selection by full ID also
  needs a live launch test.
- A chat Run can have a null `coordinator_handle`. For rescue, use a previous `moved` record of this
  generation or a single consistent root dispatch creator from active tasks created in this generation.
  Without such evidence, stop. The interpretation of these fields and generation changes needs a live test.
- Structured launch, terminal fallback, prompt delivery, the exact model, provider billing, error IDs,
  replay and receipt fields, and the timing of early acceptance.
- Transfer from a live or stopped chat, the previous address, preservation of assignments and mailbox,
  and completeness of task and worker pages. The lock covers Modelier callers sharing its state.
  Orca offers no conditional owner check on `run-use`. Another client can change the owner or a turn
  can resume between checks. A mismatch after the call leaves the journal open.

### Failover command

```sh
modelier failover --tier T --domain D --failed ROUTE [--limit-reached] [--author ROUTE]...
                  [--policy FILE [--choices FILE]] [--json]
```

- Use `--limit-reached` only if the provider showed a clear usage limit message. A 429 response, a timeout, a login error or a lost process is not such a message.
- The options `--author`, `--exclude-vendor`, `--usage`, `--usage-command`, `--max-age` and `--now` have the same rules as in `route`. `--allow-overflow` does not exist here. Without `--policy`, read the default [hook configuration](#hook) as `leader` does.
- An unknown route in `--failed` or `--author` is an error that names only the option.
- Read the quota one time, for the metered main, extra and direct veto pools of all routes of the cell and of the failed route. For pools read through Orca, give `read_usage` their `required_windows`. Thus the usual second attempt applies.
- The JSON output is the result of `select_failover` with `usage_problems`. The text output starts with the line of the failed route. With `not_quota`, the next line says to find the cause first. The other lines are those of `route`.
- Exit 0: a new route is available. Exit 3: no new route is available. Exit 2: an option, the policy or the usage file is not valid. The action does not change the exit code. Read the action before you use the new route.

### Failover procedure for a leader in Orca

1. Make sure that the worker stopped. `orca orchestration worker-list --run <run> --include-remote` shows this and the next action. Examine its files, so that you know which work is complete.
2. Never retry work that the user cancelled.
3. Run `modelier failover`. With `not_quota` or `unknown`, do not start the task again for quota reasons. Find the cause first.
4. With `replace` and a `primary` route, start the same task again. Add the agent, model and effort of this route:

   ```sh
   orca orchestration worker-start --environment local --task <task> --retry-of <dispatch> \
     --agent <agent> --model <model> --effort <effort>
   ```

   `<dispatch>` is the newest failed attempt. This command keeps the workspace on this computer. If the worker ran on a paired server, use `--on <server>` in place of `--environment local`. Do not add `--effort` if the effort of the route is `null`.
5. If `primary` is `null`, do not start a worker. Tell the user, with `resets_at` if it is not `null`.

## Scan

```sh
modelier scan [--agent ID]... [--out FILE] [--json]
```

A listed model is not always permitted or free. Check the provider's terms and prices before use.
The scan needs Orca. It does not need a policy file or start a model.

1. Read `result.agents[].id` from `orca agent installed --json`. Keep distinct valid IDs.
   With one or more `--agent` options, keep only those agents. Each must be installed.
2. Read the catalogs from `orca agent models --json`. For each selected agent without a usable
   catalog, run `orca agent models --agent ID --json`. If the bulk command fails, query every
   selected agent. Run up to four individual queries at once.
3. Use the same command path as for Orca usage. Each command has 120 seconds. Discard standard
   error. Never include command output in an error.

With `--json`, write one object to standard output.

```json
{
  "schema": 1, "kind": "scan", "scanned_at": "2030-01-01T00:00:00Z",
  "agents": [
    {"agent": "orchard-cli", "status": "ok", "fetched_at": "2030-01-01T00:00:00Z",
     "ignored": 0, "models": [{"id": "crown", "label": "Crown 2.1", "default": true,
                              "efforts": ["low", "high"]}]}
  ]
}
```

- Sort agents by ID. A catalog with a model list has status `ok`, even if the list is empty.
  An individual query with error code `capability_unsupported` gives `no_model_choice`.
  Other query failures give `failed`. Both have no models, zero ignored models and a null fetch time.
- Times are in UTC to the second. Convert `fetchedAt` from milliseconds. Use `null` for a missing
  or invalid time.
- IDs and effort names must have 1 to 200 printable characters without spaces. Count each model
  without a valid ID in `ignored`. Keep the first model for each valid ID in Orca order.
  Keep the model's `label` if it is a printable string of 1 to 200 characters with at least
  one non-space character. For an invalid or absent label, keep the model and set `label` to `null`.
  Set `default` from `isDefault`. Keep valid effort values in order. An empty list means no
  effort options. If `effortsKnown` is false, use `null` for unknown options.
- Text output gives one line per agent with status, model count, ignored count and counts by
  prefix before the first slash. With `--agent`, it also lists each model and its efforts.
- `--out` saves the JSON object even with text output. Write a temporary file in the same
  directory and replace the target only if it is absent or contains a valid scan.
- Exit 0 if any agent has a model. Exit 3 if none has a model. Exit 2 for an invalid option,
  an uninstalled agent, a file error or a failure to read the installed agents.

## Score

```sh
modelier score [--models FILE] [--scan FILE] [--out FILE] [--refresh] [--json]
```

Each entry in [the models file](../examples/models.json) approves one agent and model pair.
Without `--models`, `score` finds the active policy the same way as [`status`](#status) and uses
each distinct `agent` and `model` pair from `routes` in policy order.
Use a JSON object with integer `schema` 1 and a `models` list. Each entry has an `agent` and
a `model` with the same ID rules as a scan. The optional `names` object accepts `arena`, `epoch`
and `openrouter`.
Each name must be a nonblank printable string of up to 200 characters. Unknown fields,
repeated keys, repeated pairs and invalid types give a field path in the error.
With `--scan`, a missing pair gives a warning on standard error. It stays in the result.
No command starts a model.

The file has optional fields for [`plan`](#plan). `score` checks them and does not use them.

- Each entry can have `vendor`, `pool`, `tier` and `effort`. `tier` is `leader`, `middle` or
  `lower`. The others are nonblank printable strings of up to 200 characters, without white
  space at the start or end. A name can have spaces inside it.
- The file can have `settings`, with the same form and checks as `settings` in a policy.
  A pool of an entry that is not in `settings.pools` gets the default settings.

### Sources and cache

Arena and Epoch AI use [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The indexes
from OpenRouter are under the Artificial Analysis terms, and a credit is required.
The command uses HTTPS, refuses redirects, needs no key and sends no model IDs or user data.
Each request has a 30 second timeout. The command skips invalid rows.
An answer is complete only with status 200 and, if it has the header `Content-Length`, with that
number of bytes. An answer that is not complete is a failed request, for all sources.

- [Arena (LMArena)](https://huggingface.co/datasets/lmarena-ai/leaderboard-dataset)
  supplies three tables from `datasets-server.huggingface.co`. Each table has a limit of
  20 pages of up to 100 rows. Each response has a 5 MiB limit.
- [Epoch AI, Capabilities & benchmarking](https://epoch.ai/benchmarks) supplies a
  [ZIP file](https://epoch.ai/data/benchmark_data.zip) of up to 20 MiB. The command reads
  `epoch_capabilities_index/eci_scores.csv` and `cursorbench_external.csv` in memory.
  Each file has a 10 MiB limit after decompression.
- [Artificial Analysis](https://artificialanalysis.ai) indexes come from the public
  [list of models](https://openrouter.ai/api/v1/models) of OpenRouter. The response has a
  10 MiB limit. The source key is `openrouter`. The credit is
  `Artificial Analysis (https://artificialanalysis.ai) through OpenRouter` and the license text is
  `Artificial Analysis terms, credit required`.

The command reads the list `data` of OpenRouter. Each model has an `id` and can have the object
`benchmarks.artificial_analysis`.

| Field of the object | Metric | Category |
|---|---|---|
| `coding_agent_index` | `coding_agent_index` | `code` |
| `intelligence_index` | `intelligence_index` | `overall` |
| `strategy_and_ops_index` | `strategy_and_ops_index` | `work` |

- The response fails if `links.next` has a value, or if `total_count` is not equal to the number
  of models in `data`. Without these fields, the command accepts the response.
- A valid value is a number from 0 to 100. `null` means that there is no measurement. It gives
  no score and is not zero.
- An ID that starts with `~` or contains `:` is another name or a price variant. The command
  skips it.
- The name of a score is the part of the ID after the last slash. If two companies have the same
  name, also with a different case or punctuation, no score has this name.
- The source gives the best result of all agents and efforts. It is not the result of one
  effort, so `effort` is `null`.
- `openrouter.json` also has `names`: the name of each model that is not another name or a price
  variant, also without an index. The command uses them to find dated builds. A cache file
  without `names` is not valid, and the command requests the data again.

The command saves accepted rows in `arena.json`, `epoch.json` and `openrouter.json` under
`$XDG_CACHE_HOME/modelier/` or `~/.cache/modelier/`. Data less than 24 hours old
needs no request. Use `--refresh` to fetch all sources again. A missing table or
required column, or a table without a valid row, fails the whole source. An OpenRouter response
that is not complete, or has no valid row for one of the three metrics, fails that source.
If a request fails, the command warns on standard error. It uses that source's last
complete snapshot and reports its age, or skips the source if no copy is available.

### Matching

Check each source separately. One `names.epoch` applies to both Epoch tables. A
`names.openrouter` is the part of an OpenRouter ID after the last slash.

- Known efforts are `none`, `minimal`, `low`, `medium`, `high`, `xhigh` and `max`,
  regardless of case. Remove a final known effort in parentheses for Arena or after
  an underscore for CursorBench. Remove CursorBench's `_unknown` and use `null` for
  effort. Keep other suffixes. Without a known effort, use `null`.
- Compare names in lower case. Replace each space, period and underscore with a hyphen.
  Thus `Crown 2.1` matches `crown-2-1`. For a model ID, keep only the part after the last
  slash. Keep suffixes such as `-free`.
- With a name for the source, look for that name only. Otherwise a build ending in
  `-YYYYMMDD` or `-MMDD` after the requested name makes the match `ambiguous`, even with
  an exact match. List all possible names and give no scores from that source.
  Otherwise an equal name is `rated` and a missing name is `unrated`. For OpenRouter, a build
  without an index also counts, and it gets no score.
- Prefer `--scan` because an ID can match the wrong version. For an automatic match,
  compare the numbers in the scan label after the last ` / ` with those in each matching
  name. Read each group of digits with its decimal parts as one number, such as `2.1`.
  Keep the numbers in order, including build dates. If the lists differ, try again with
  hyphens between digits in the source name read as periods. If they still differ, the
  match is `ambiguous`. List the names in `candidates` and omit that source's scores.
  Skip the check if the label is absent or has no numbers, or you gave the source name.

### Result

With `--json`, the result has `schema` 1, `kind` set to `scores`, `scored_at`, `sources`,
`versions_checked` and `models` in input order. The required boolean `versions_checked`
is true when a scan was supplied. Only sources with data appear in `sources`. Each has
`url`, `license`, `credit` and `fetched_at`. Both timestamps use UTC to the second.

Each entry has `agent`, `model`, `status`, `scores` and `matches`. Each of `matches.arena`,
`matches.epoch` and `matches.openrouter` has `status` and a list of `candidates`. A skipped
source is `unrated`. The entry is `rated` if one match or more is rated. Otherwise it is
`ambiguous` if one match or more is ambiguous, and `unrated` in all other cases. A scores file
without `matches.openrouter`, from an earlier version, is not valid. Delete it and run `score`
again.

Each score gives `source`, `name`, `effort`, `metric`, `category`, `value`, `low`, `high`,
`rank`, `published` and `cost_usd`. Missing limits, score publication dates and costs
are `null`. Both Epoch tables give model release dates, so `published` is `null`. The
OpenRouter list gives no date of a score, so `published` is also `null`.
The command never compares or averages scores across sources.

- Arena gives `capability` and `task_outcome` for `code`, `work` and `overall`,
  and `steerability` for `overall`.
- The Epoch Capabilities Index gives `capabilities_index` for `overall`, with a range
  and no effort.
- CursorBench gives `cursorbench` for `code`, from 0 to 1, with no range.
  Cost is in US dollars per task.
- In both Epoch tables, rank is one plus the number of valid rows with a higher value.
  Rows with equal values share a rank.
- OpenRouter gives `coding_agent_index` for `code`, `intelligence_index` for `overall` and
  `strategy_and_ops_index` for `work`, from 0 to 100, with no range, effort or cost. The rank
  of each metric follows the same rule as in the Epoch tables.

Text shows status and possible names, then Arena code and work capability scores and
ranks per effort. Next come the Epoch index with its range and rank, then CursorBench
percentages, ranks and costs per effort. Then one line for each model shows the three
Artificial Analysis indexes and their ranks. A dash means missing data. Each available
source gets a line with credit, URL, fetch time and license. Without a scan, the final
line is `versions not checked: use --scan`.

`--out` saves JSON through a temporary file in the same directory. The target must be
absent or a valid regular scores file. Exit 0 for at least one rated entry, 3 for none
and 2 for errors, including no data from all sources.

## Plan

```sh
modelier plan --models FILE --scores FILE [--scan FILE] [--out FILE] [--json]
```

`plan` puts each entry of the models file in one of three tiers and makes a
[policy](POLICY.md). It makes no network request, starts no program and reads no quota.
Each entry needs `vendor` and `pool`. `--scores` is a file from `score --out`, with the same
full check that `score` applies before it replaces such a file. An entry that is not in this
file gets a warning and has no scores.

### Tier

For the tier, `plan` reads the Arena metric `capability` only. It does not calculate a mean and does not
mix efforts.

| Tier | Rule of the score |
|---|---|
| `leader` | One effort has a rank of 10 or better in `code` and also in `work`. |
| `middle` | Not a leader, and one effort has a `code` value of 1200 or more. |
| `lower` | All other models. |

A model without an Arena `code` score is `lower` and has the mark `unrated`. This includes a
model with an ambiguous Arena name. The `tier` of the models file always wins. The result also
gives the tier that the score suggests. The reason of an unrated model says why it is unrated,
also when the models file gives its tier.

Two Arena rows can have the same effort and category. The best rank of these rows decides the
leader rule, and the best value decides the middle rule. Their order has no effect.

The order in one tier is first the models with a `tier` in the file, in the order of the file.
The other leaders follow by the worse of their two ranks, lower first. The other middle and
lower models follow by their `code` value, higher first. Unrated models come last. The order of
the file decides a tie. Each comparison uses the best effort that is available.

Each vendor has one leader, also when its models are in different agents or pools. Two leaders
must not use the same pool. In the order above, a leader from the score whose vendor or pool has
an earlier leader goes to `middle`, with a reason. The suggested tier is then also `middle`. A leader from the models file stays, and
the result has a warning. A plan without a leader is an error, because `route` would use the
`*` cell for a review and a middle model could then approve.

### Effort

- The `effort` of the models file always wins.
- In `frontier` and `review` cells, a leader gets the lowest effort that obeys the leader rule.
- In the other cells, a model gets the lowest effort with a `code` value of 1200 or more.
- The order is `none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`, then no effort.
  If no effort obeys the rule, the cell has no effort.
- `plan` never selects `xhigh` or `max`, because they cost much more. If the lowest effort that
  obeys a rule is one of them, the cell gets `high` when the list of the scan contains it, and
  no effort in all other cases. The score still gives the tier. The result shows that the score
  is from a different effort.

With `--scan`, a known list of efforts limits the efforts. `plan` ignores an Arena row with an
effort that is not in the list. A row without an effort stays. If the list is empty, `plan` uses
all rows and writes no effort. An effort of the models file that is not in the list gives a
warning. A model that is not in the scan gets a warning and stays in the plan.

### Policy

A route has the name `agent/model`. Two entries with the same name are an error.

| Cell | Models |
|---|---|
| `trivial` and `fast`, domain `*` | `lower`, then the next tier above that has models |
| `standard`, domain `*` | `middle`, then `leader` |
| `frontier`, domain `*` | `leader` |
| Each tier, domain `review` | `leader` |

The first group has the ranks 10, 20, 30 and so on. The second group starts 60 after the last
rank of the first group, or at 10 if the first group is empty. The maximum is 1000. No cell is
empty. The policy passes `parse_policy` before the command writes or shows it. It has the
`settings` of the models file, with `{}` for each other pool of an entry. It has no quota
reading and no score.

### Reviewers, pools and warnings

A reviewer is a leader with a different vendor than the author. Vendors compare without case or surrounding whitespace,
as in `route`. The agent and the pool make no difference. A pool with models in two or more
tiers is shared, because their use counts against one quota.

`plan` warns about:

- scores without Arena data, which `score` must get again later
- a model without a reviewer, or with reviewers from fewer than two vendors
- a tier with two or more models that all have one vendor
- a leader from the score with an Epoch Capabilities Index rank or a coding agent index rank
  worse than 20
- a model with one of these ranks of 10 or better whose vendor has no leader
- scores with `versions_checked` set to `false`

The warnings about an index never change a tier.

### Result

With `--json`, the result has `schema` 1, `kind` set to `plan`, `planned_at`, `models`, `pools`,
`warnings`, `sources` from the scores file and `policy`.

- `models` is in the order of the tiers. Each has `route`, `agent`, `model`, `vendor`, `pool`,
  `tier`, `decided_by` (`user` or `score`), `suggested`, `reason`, `unrated`, `effort`,
  `score_effort`, `other_effort`, `other_score_effort`, `arena`, `epoch`, `coding_agent` and
  `reviewers`. For a
  leader, `effort` is for leader work and `other_effort` is for other work. For other models they
  are equal.
- `score_effort` and `other_score_effort` are `null`, or `xhigh` or `max`. A value says that the
  score is from this effort and that `effort` or `other_effort` is different.
- `arena` is `null` without a `code` score. Otherwise it has `effort`, `code_rank`, `work_rank`
  and `code` of the effort that the order compares. These numbers are the best of its rows.
  `epoch` and `coding_agent` are `null`, or have `value` and `rank`. `epoch` is from the Epoch
  Capabilities Index and `coding_agent` is from the coding agent index. The text shows them in
  this order.
- `pools` has one object for each pool ID, with `shared` and the `route` and `tier` of each model.

The text shows the tiers, the reviewers, the shared pools, the warnings and one credit line for
each source. It does not show the policy.

If the scores file has no Arena data and no model is a leader, the error gives the missing data
first.

`--out` saves the policy only, as a new file. It never replaces a file or a symbolic link, also
when two commands run at the same time, and a failure leaves no partial file. It needs a file
system with hard links. Exit 0: the policy is ready. Exit 2: an option or a file is not valid,
the target exists, the models file has no model, or no model is a leader. An error or a warning
can contain an ID or a field path of the models file, but no other text of a file.

## Hook

`modelier hook claude-code [--config FILE]` reads one Claude Code event as JSON on standard input. It always exits 0. Only `tool_name` and `tool_input.command` are used. For a tool other than `Bash` or a command without a worker start to check, it writes nothing and reads neither configuration nor quota.

The default file is `$XDG_CONFIG_HOME/modelier/config.json`. If the variable is empty or absent, use `~/.config/modelier/config.json`. The file is a UTF-8 JSON object.

```json
{"schema": 1, "policy": "policy.json", "mode": "warn", "usage_commands": [["~/bin/trees", "--json"]]}
```

Require integer schema 1 and a policy path. Expand a leading `~` and resolve relative policy paths from the configuration directory. The optional mode is `warn` (default) or `block`. The optional field `choices` is the path of the [choices](#choices), with the rules of `policy`. Reject unknown and duplicate keys. A missing or invalid configuration or policy always gives a warning.

The optional `usage_commands` field lists 1 to 8 distinct programs with their arguments. Each item is a nonempty list of strings. The first string must be an absolute program path or start with `~/`. Only this path expands `~`. All other strings are literal arguments. Use a trusted configuration. The hook, status, handoff, MCP tools and the default route, leader and failover commands use the same [usage rules](#command). A program error identifies the program by number and omits its text and output. [Rules for readings](#rules-for-readings) gives the fields that a program must print.

### Shell input

```sh
MODELIER_TASK=standard/coding orca orchestration worker-start --agent bistro-cli --model bistro-petit --effort high --spec-file t.md
```

- Read shell words with quotes, backslashes, line continuations and comments. Separate commands at `;`, `&`, `&&`, `|`, `||`, a newline or parentheses. Skip here-document bodies. Read commands inside `$(...)` and backquotes, including in double quotes. Never execute or expand the input. The reader does not inspect code passed as a string to `bash -c` or `eval`, or the contents of a script file.
- Remove redirections and their targets anywhere in a command. Read `<`, `>`, `>>`, `>|`, `<>`, `>&`, `<&`, `&>` and `&>>` with optional space before the target. All except the last two can have a leading descriptor. Also skip here-string arguments. Check command substitutions in targets.
- Skip leading assignments, shell keywords such as `then` and `do`, and wrappers `env`, `command`, `exec`, `time` and `nohup`. The next word is the program. Its next two words must be `orchestration worker-start`. Ignore mentions in commands run by `echo`, `printf`, `grep`, `rg` and `git`.
- If a simple command has the unquoted word `orchestration` and later the unquoted word `worker-start` but the reader cannot identify the start, warn with `not checked`. This includes unfamiliar wrappers and intervening flags. Check other starts in the event as usual.
- The reader does not support `$'...'`, a `case` statement, arithmetic with `<<`, a double quote in `${...}` or an escaped quote, dollar sign, backquote or backslash in backquotes. For these forms or a shell read error, stop checking the whole event. If the raw command contains `orchestration` followed by `worker-start`, emit only `not checked: cannot read shell command`. Otherwise write nothing.
- Read `--agent`, `--model` and `--effort` with a separate value or `=`. Skip starts with `--terminal` or `--help`. Consume the argument of each value option from `orca orchestration worker-start --help`, even when that argument looks like a flag. For an unknown option without `=`, consume the next word only if it does not start with `--`. A missing agent or model or an unresolved dollar sign or backquote in a checked value gives a `not checked` warning naming the option or variable.
- Only assignments on this start count. An earlier `export` has no effect. `MODELIER_TASK` takes a tier and domain separated by `/`. `MODELIER_AUTHOR` takes one or more route IDs separated by commas. Each author excludes its vendor. A review without an author gives a warning. Without a task, show how to set it and check quota and author exclusions in a cell containing the requested route alone.

### Decision

Use the route with the given agent and model. Read the union of metered pools for all relevant cells once, including extra and direct veto pools. Run configured programs first when the union is nonempty. Use [provider readers](#provider-balances) where configured. Give `read_usage` only the remaining pools and their required windows. Apply the usual retry, withheld and missing reading rules, with a maximum age of 1800 seconds. Take the time after the read. Never permit paid extra usage. The hook warns about a failed program and does not read usage files. The usual blind exception still applies.

An invalid task or author, an unknown route, a route outside its cell or a route in `select_route`'s `rejected` list is a violation. Include the rejection reason and the relevant pool grade reason. A route that the [choices](#choices) avoid is also a violation. Without a task, this applies only if the items for the route together cover all tiers and domains. If they cover only some of these tasks, the hook gives a warning with the IDs of the items. A long list of IDs ends with the number of the others. The warning tells the caller to set `MODELIER_TASK`. It never denies the start, because the choice possibly does not apply to the task. If the choices are not valid, the only message is `not checked: cannot process choices`. The hook does not show notes or unused choices. An available route other than the primary gives a warning with the primary agent, model and effort, even if the requested route is outside the first three. A missing or different effort gives a warning with the slot effort. Omit the option for a null effort. The primary recommendation says `no effort` for null and `effort none` for the literal value `none`.

If all starts agree, write nothing. Otherwise combine the results in one JSON object on standard output. In `warn` mode all violations are warnings. In `block` mode any violation denies the entire command. Warnings and errors alone never deny it. An invalid event or a processing error gives a warning. Never emit an `allow` decision.

```json
{"hookSpecificOutput":{"hookEventName":"PreToolUse","additionalContext":"modelier: missing MODELIER_AUTHOR for review"}}
```

```json
{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"modelier: pool_UNKNOWN (no reading)"}}
```

Escape nonprintable characters as in the command line output. Limit the message including `modelier: ` to 2000 characters. Never copy the input command, a prompt, a user path, exception text or usage data other than the route reason.

## Status

`modelier status [--config FILE | --policy FILE [--choices FILE]] [--json]` reads the [hook configuration](#hook). The mode is for display only. With `--policy`, skip the configuration and read the named policy directly.

Read the union of the metered main pools, their direct metered veto pools and the metered extra pools once. Include a metered veto even if its main pool is unmetered. Skip the read if the union is empty. Take one time after the read. Run configured programs first when the union is nonempty. Use [provider readers](#provider-balances) where configured. Give `read_usage` only the remaining pools and their required windows. Apply the usual retry, age and withheld rules, with a maximum age of 1800 seconds. Use `select_route` for each cell. Status and MCP never permit paid extra usage or start an agent. Only MCP `route` with `reserve: true` can write reservation state.

Text output has one line per pool with its grade and reason, then one line per cell with the primary route or `no route is available`. Append one `usage problem: <pool>: <reason>` line for each usage problem, in the same order and format as `route`. With `--json`, write one object.

```json
{
  "schema": 1,
  "time": "2030-01-01T00:00:00Z",
  "rules": {"amber": 60, "red": 85, "daily_pct": 14.3, "expiring_hours": 16,
            "expiring_max_pct": 98, "quiet_hours": [0, 8], "timezone": "UTC", "mode": "block"},
  "pools": [
    {"pool": "bistro", "plan": "club", "source": "orca", "grade": "GREEN", "expiring": false, "pace": null,
     "unmetered": false, "reason": "5h 8%",
     "windows": [{"window": "5h", "used_pct": 8.0, "resets_at": null}]}
  ],
  "cells": [
    {"tier": "standard", "domain": "coding",
     "primary": {"route": "cook", "agent": "bistro-cli", "model": "bistro-petit",
                 "effort": "high", "vendor": "bistro", "pool": "bistro", "grade": "GREEN",
                 "score": 10.0, "overflow": false, "blind": false, "reason": "5h 8%"},
     "alternatives": [], "rejected": [], "warnings": []}
  ],
  "usage_problems": []
}
```

- `pools` lists all referenced pools, including unmetered pools, in ascending order by ID. Use the same grade as the router. `pace` is the pool's `pace_state` or `null`. A window has `used_pct` and `resets_at`, each of which can be `null`. Times are UTC to whole seconds.
- `rules` shows the general grade thresholds, daily percentage rounded to one decimal place, active hours and maximum percentage for expiring quota, quiet hours (a pair of hours or `null`) and timezone. Omit pool overrides. The configuration gives `mode` as `warn` or `block`. With `--policy`, `mode` is `null`.
- Each pool has a `source` for its readings. Use `orca`, `program`, `openrouter` or `deepseek`. Use `null` for an unmetered pool or a pool without a reading. Never include a program name, arguments, a path or account details.
- Each pool in `status --json` has a `plan` string or `null` if unavailable or conflicting. Plans are for display only. They have no effect on grades, scores, routing or exit status. Omit them from text output, CLI `route` and MCP `route`.
- `cells` lists each policy cell once in policy order. Each entry has the fields of the [route result](#route-function) except `schema`. The whole response has one `schema` and one `usage_problems` list.
- A fallback cell keeps the label `*`. Evaluate it for `general` if that domain uses the fallback. Otherwise use the first domain in the policy module's domain list that uses the fallback. If every domain has its own cell, evaluate the fallback alone for `general`. To apply the rules for a specific domain, request a route for that domain.
- Exit 0 if any cell has a primary route. Exit 3 if all primary routes are `null`. An input error gives exit 2 and one line on standard error.
- Both commands show policy labels as `route` does. They omit configuration paths, all other Orca account data and exception details from errors and results.

## MCP

`modelier mcp [--config FILE]` serves [MCP over standard streams](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports#stdio). It uses the [initialize handshake](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle) and [ping](https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/ping). It accepts `2025-11-25` and `2025-06-18` and proposes `2025-11-25` for other versions. Clients that probe for newer versions can [fall back to this handshake](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio#backward-compatibility).

Send one UTF-8 JSON-RPC 2.0 message per line. The maximum input line is 1 MiB (1,048,576 bytes), including its line ending. The server discards an overlong line in bounded chunks and resumes at the next line. It flushes each reply and writes only replies to standard output. Notifications get no reply. End of input, an interrupt or a closed output ends the server quietly.

`ping` returns an empty object before and after initialization. A ping does not initialize the session. After initialization, `tools/list` returns four [tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) in one page. For `tools/call`, set `params.name` to the tool name and `params.arguments` to the input object.

The server treats `null` as an omitted field for `params`, the `tools/list` cursor and the `tools/call` arguments. Required fields still apply. For example, `route` needs a tier and domain even if `arguments` is `null`.

| Tool | Input | Result |
|---|---|---|
| `route` | Required `tier` and `domain`, optional `author` array of policy route IDs and optional boolean `reserve` (default `false`) | The `route --json` object, including `usage_problems`. Read only the pools for that cell. Exclude the vendors of all authors. |
| `status` | Empty object or omitted arguments | The `status --json` object |
| `leader` | Optional `current` route ID and optional `exclude` array of route IDs | The `leader --json` object, including `usage_problems`. Read quota from provider readers and Orca, with a maximum age of 1800 seconds. |
| `failover` | Required `tier`, `domain` and `failed` route ID, optional `limit_reached` boolean and `author` array of policy route IDs | The `failover --json` object, including `usage_problems`. Read only the pools for that cell and the failed route, from provider readers and Orca, with a maximum age of 1800 seconds. |

Each call reads the hook configuration, the policy and the [choices](#choices) again. A success gives the same object in `structuredContent` and as JSON text in `content`. A null primary or a null next leader is a successful result. The server instructions tell the agent to read and obey `choices.notes`, because Modelier cannot calculate them. The tool `leader` recommends only, and its action `unknown` is not a reason to hand off. The tool `failover` also recommends only. Set `limit_reached` only for a clear usage limit message from the provider. A 429 response, a timeout, a login error or a lost process is not such a message. An invalid argument, configuration or policy gives an actionable text result with `isError: true`. The next call can succeed in the same session.

Use integer or string request IDs. A malformed or overlong JSON line gives error `-32700`. An invalid request gives `-32600`, an unknown method gives `-32601` and invalid protocol parameters or an unknown tool give `-32602`. Before initialization, requests other than `initialize` and `ping` give `-32002`.
