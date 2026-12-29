# Contract between the policy and the grade

`policy.py` makes the settings object. `grade.py` reads it. This file is the source for the names and types that both modules use. Read [the design](DESIGN.md) for the rules.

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
- `quiet_hours` is `null`, or a start hour and an end hour from 0 to 24. The default is `null`. A start that is later than the end goes across midnight. A full day is not valid.
- A percentage above `red` is `RED`. A percentage from `amber` to `red` is `AMBER`.
- A pool without `expiring_max_pct` gets the value of `expiring.max_pct`.

## Grade function

```python
grade_pool(pool_id: str, readings: list, settings: dict, now: float) -> dict
```

`readings` contains normalized readings from the design. `now` is an epoch time in seconds. The result has these fields:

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

An unmetered pool has the grade `GREEN`, the penalty 0 and no windows.

## Rules for readings

The order of the input never changes the result. If the evidence is not sufficient, the grade is `UNKNOWN`.

**Step 1. Check each reading.**

- Ignore a reading without `pool`, and a reading of a different pool.
- Ignore a reading if `observed_ts` is missing, is not a positive number, or is later than `now`.
- `reset_ts` is `null` or a positive epoch time. Each other value, also 0 and `false`, makes the usage unknown.
- `window_minutes` is `null` or a number above 0 and up to 527040 (366 days). Each other value makes the usage unknown.
- A reading without `reset_ts` that is older than its window has unknown usage. A window without a known length counts as 31 days for this rule.

**Step 2. Find the current cycle.** Let B be the latest `reset_ts` that is not later than `now`. A reading is from the current cycle only if both of these conditions are true:

- `observed_ts` is B or later.
- `observed_ts` is later than that of each reading with a passed reset.

If a reset passed and no known reading is from the current cycle, the window is pending and its usage is unknown.

**Step 3. Join the known readings of the current cycle.** Unknown usage never replaces known usage.

- The base is the newest reading with a reset. The percentage is the highest of all readings with a reset that are 60 seconds or less older than the base.
- If two base readings have the same time and different resets, use the later reset.
- The base also gives `window_minutes`. If readings have the same time as the base, a number wins over `null`. If they have different numbers, the usage of the window is unknown. This rule also applies when no reading has a reset.
- A reading without a reset can increase the percentage. It never decreases it, and it never removes the reset. Ignore it if it is more than 60 seconds older than the base.
- If no reading has a reset, use the newest reading and the same 60-second rule.

If a window has no active time in its full length, do not apply the pace and expiring rules.

## Policy routes

`load_policy(path)` and `parse_policy(data)` return one object with `settings`, `routes`, `cells`, `adjust` and `order`. Both raise `PolicyError` for a policy that is not valid.

```json
{
  "schema": 1,
  "settings": {},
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
  ]
}
```

- The tiers are `trivial`, `fast`, `standard` and `frontier`.
- The domains are `coding`, `agentic`, `reasoning`, `planning`, `review`, `writing`, `knowledge`, `korean`, `visual`, `classification` and `general`.
- The domain `*` applies when a tier has no cell for the domain.
- An `adjust` or `order` item without `tiers` or `domains` applies to all of them.
- `before` is a list of route IDs, or `*` for each route that is not in `after`.
- In `days`, 0 is Monday.
- `effort` is optional. Its default is `null`.
- `after`, `before` and `when_grade` are necessary in each `order` item.
- When a pool is expiring, `rank_when_expiring` replaces the rank and removes the emergency state.
- If an `order` item cannot obey both `after` and `before`, `before` wins.

The caller filters routes for launch support, privacy, capabilities and catalog state before it calls `route.py`. The caller also selects advisory reviewers.
- `until` has the form `YYYY-MM-DDTHH:MM:SS`, then `Z` or an offset such as `+09:00`. Offset hours are from 00 to 23 and offset minutes are from 00 to 59. Fractions of a second are not valid.
- An `until` time that Python cannot change to UTC is not valid.
- A time zone is `UTC` or an exact name from `zoneinfo.available_timezones()`. Upper case and lower case must match.
- `load_policy` accepts a string or a path object. Each other type raises `PolicyError`, and the function does not open or close a file.
