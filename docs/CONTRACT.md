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
- `quiet_hours` is `null`, or a start hour and an end hour from 0 to 24. The default is `null`. A start that is later than the end goes across midnight.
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
