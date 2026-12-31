# Your choices

The file `choices.json` keeps your preferred models, forbidden models, limits and notes. The policy is a different file. Thus a new policy never removes your choices.

[The contract](CONTRACT.md#choices) has the exact rules. This page shows how to write the file.

## Make the file

Put `choices.json` in the folder of the hook configuration. The default folder is `~/.config/modelier/`.

```json
{
  "schema": 1,
  "pins": [
    {"id": "p1", "route": "bistro/petit", "tiers": ["standard"], "domains": ["coding"], "effort": "high", "note": "Good results", "date": "2030-01-01"}
  ],
  "avoid": [
    {"id": "a1", "vendor": "cafe", "note": "Slow", "date": "2030-01-01"}
  ],
  "limits": [
    {"id": "l1", "pool": "bistro", "window": "weekly", "stop_at": 80}
  ],
  "notes": [
    {"id": "n1", "text": "Ask before a change of the database", "date": "2030-01-01"}
  ]
}
```

- `schema` must be `1`. Each list is optional and has a maximum of 50 items.
- Each item needs an `id`. Use each ID one time in the file. An ID has 1 to 64 letters, digits, `_` or `-`.
- `date` is optional and has the form `YYYY-MM-DD`. `pins`, `avoid` and `limits` can also have a `note`. Modelier does not use these two fields.
- A `note` or a `text` has a maximum of 500 characters.
- Use the names of routes, vendors and pools from your policy.

To use a different file, add its path to `config.json`. This file must then exist.

```json
{"schema": 1, "policy": "policy.json", "choices": "my-choices.json"}
```

## Prefer a model: `pins`

A pinned route is the first choice for its tasks while it is available. This is also true when its pool is `AMBER`.

- `tiers` and `domains` select the tasks. Without them, the pin applies to all tasks of the policy.
- `effort` is optional. Without it, the effort of the policy applies.
- If the policy does not use the route for the task, the pin adds it. A pin does not make a task that the policy does not have.
- If two pins apply to one task, the first pin in the file is first. The second pin comes next.
- If the pinned route is not available, Modelier selects a route in the usual way.
- A pin does not change the list of leaders.

## Forbid a model: `avoid`

Give exactly one of `route`, `vendor` and `pool`.

- Without `tiers` and `domains`, Modelier never selects the route, also not as a leader.
- If the current leader is a route that you forbid, `modelier leader` gives the action `warn` and the ID of the item. It does not tell the leader to stop immediately. Thus the leader can finish its work first.
- With `tiers` or `domains`, the item applies only to these tasks. It does not apply to leaders.
- `pool` forbids each route that uses the pool, also as an extra pool.
- If you forbid all routes of a task, no route is available for it.

## Keep some quota: `limits`

From `stop_at` percent of the window, the pool is `RED`. Its routes are then not available for tasks or for leaders.

- `window` is the name that `modelier status` shows, for example `weekly` or `5h`.
- A limit also applies near the reset, when Modelier normally uses the remaining quota.
- If Modelier cannot read the percentage of this window, the pool is `UNKNOWN` and is not available.
- After a limit, `--allow-overflow` does not permit paid extra usage for this pool.

## Tell something to the agent: `notes`

Modelier cannot calculate a note. It only shows the text in each result. The MCP server tells agents to read and obey your notes. Do not write secrets in a note.

## Which choice is stronger

1. `avoid` is stronger than `pins`.
2. A limit and a full quota are stronger than `pins`.
3. For a review, the vendor of the author stays excluded, also with a pin.
4. No choice permits paid extra usage.

## Which commands use the file

| Use | Choices |
|---|---|
| `status`, `leader` and `failover` without `--policy` | The file of the configuration |
| The hook and all MCP tools | The file of the configuration |
| Each command with `--policy FILE` | None |
| Each command with `--policy FILE --choices FILE` | The file in `--choices` |

The command `route` always needs `--policy`. Thus give it `--choices` too, or use the MCP tool `route`.

The hook knows the task of a worker only from `MODELIER_TASK`. Without it, these rules apply:

- If you forbid the route for all tasks, the start is a violation. In `block` mode, the hook stops it.
- If you forbid the route only for some tasks, the hook gives a warning with the IDs. It does not stop the start.

## Read the result

The text output has one line for the choices and one line for each note.

```text
choices: applied p1, l1; unused a1
note: n1: Ask before a change of the database
```

- `applied` has the choices that match this result.
- `unused` has the choices that have no effect with this policy. Usually a name is wrong, or a new policy does not have the route. Correct the name or remove the item.

With `--json`, the field `choices` has the same data.

## If the file is not valid

Each command stops with an error, because without your choices it could select a forbidden model. The hook reports `not checked: cannot process choices`. To see the field with the error, run this command:

```sh
modelier route --policy policy.json --choices choices.json --tier standard --domain coding
```
