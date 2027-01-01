# Your choices

The file `choices.json` keeps your priority, preferred models, forbidden models, limits and notes. The policy is a different file. Thus a new policy never removes your choices.

[The contract](CONTRACT.md#choices) has the exact rules. This page shows the commands that change the file, and the fields of the file.

## Change the file with commands

```sh
modelier choices                      # show all choices
modelier choices priority VALUE
modelier choices pin ROUTE [--tier T ...] [--domain D ...] [--effort E] [--note TEXT]
modelier choices avoid (--route ROUTE | --vendor NAME | --pool ID) [--tier T ...] [--domain D ...] [--note TEXT]
modelier choices limit POOL --window W --stop-at N [--note TEXT]
modelier choices note TEXT
modelier choices remove ID
```

For example:

```text
$ modelier choices avoid --vendor cafe --tier frontier --note "Slow"
added: a1: avoid vendor cafe, tiers frontier, date 2030-01-01, note: Slow
effect: 11 of 44 cells match
```

- The commands change the file of the hook configuration. To change a different file, give `--policy FILE --choices FILE`.
- Each new item gets an ID and the date of today. Use the ID to remove the item.
- Give `ROUTE` before `--tier` and `--domain`, because these options can take more than one value.
- A command checks the route, vendor or pool against your policy. An error shows similar names, and the file does not change.
- The policy has no list of efforts or of window names. Thus a command cannot check them, and it tells you. A wrong window name makes the pool not available, because no reading has this window.
- A new `pin` for the same route, tiers and domains replaces the old one. A new `limit` for the same pool and window also replaces the old one. The output shows both values.
- If an equal item exists, nothing changes. An `avoid` item with a different note is not equal.
- `effect` shows how many of the 44 tasks (4 tiers and 11 domains) a `pin` or an `avoid` applies to.
- For a `limit`, `effect` shows the percentage that applies and the ID of its limit. After `remove`, it shows the limit that applies now, or that no limit applies.
- A warning names each task that has no route left.
- `--json` gives one object.

## Choose how Modelier orders routes

Run `modelier choices priority saving` to use unmetered pools first. Run `modelier choices` to see the saved priority. If it shows no priority, Modelier uses `balance`.

| Value | Which available route comes first |
|---|---|
| `performance` | The best rank in the policy. Quota and session penalties, `order` and `prefer` have no effect. |
| `balance` | The usual choice, with rank, quota, sessions and the order rules of the policy. |
| `saving` | A route whose main pool and all extra pools have `unmetered: true`. A single metered pool puts the route in the metered group. |

Pins still come first. For all three priorities, Modelier fills the remaining places with non-blind routes before it uses a blind route. Even an emergency route with a good reading comes before a blind route without a reading.

The priority has no ID. Use `modelier choices priority balance` to restore the default. All limits, exclusions and checks for paid usage still apply. The priority does not affect leader selection.

## For a leader

When the user states a lasting preference, save it with one of these commands. Then tell the user the priority or the item and its ID. Read each warning and tell the user.

A preference for only the present task does not go into the file. If you do not know if a preference is lasting, ask the user.

Do not edit the JSON by hand. The MCP server has no tool that changes the file.

## Write the file by hand

The commands make the file and its folder. If you write the file yourself, put `choices.json` in the folder of the hook configuration. The default folder is `~/.config/modelier/`.

```json
{
  "schema": 1,
  "priority": "saving",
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
- `date` is optional and has the form `YYYY-MM-DD`. It cannot be `null`. `pins`, `avoid` and `limits` can also have a `note`. Modelier does not use these two fields.
- A `note` or a `text` has a maximum of 500 characters.
- Use the names of routes, vendors and pools from your policy. A name with an invisible character, for example a line break, is an error. A `note` or a `text` can have line breaks.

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
- A pin gives no new permission, but it uses the permissions that you gave. If the policy has `blind` for the pool, Modelier can select the pinned route without a reading. If the policy has `overflow` and the command has `--allow-overflow` for the pool, Modelier can select the pinned route as paid extra usage. Both are also possible for a task to which the pin added the route.
- A pin does not change the list of leaders.

## Forbid a model: `avoid`

Give exactly one of `route`, `vendor` and `pool`.

- Without `tiers` and `domains`, Modelier never selects the route, also not as a leader.
- If the current leader is a route that you forbid, `modelier leader` gives the action `warn` and the ID of the item. It does not tell the leader to stop immediately. Thus the leader can finish its work first. The limits of this leader in the policy still apply. If it reaches `stop_from`, the action is `handoff`.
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
4. No choice permits paid extra usage. Only the policy and `--allow-overflow` together permit it.

## Which commands use the file

| Use | Choices |
|---|---|
| `choices`, `route`, `status`, `leader` and `failover` without `--policy` | The file of the configuration |
| The hook and all MCP tools | The file of the configuration |
| Each command with `--policy FILE` | None |
| Each command with `--policy FILE --choices FILE` | The file in `--choices` |

The command `choices` does not accept `--policy` without `--choices`.

The hook knows the task of a worker only from `MODELIER_TASK`. Without it, these rules apply:

- If you forbid the route for all tasks, the start is a violation. In `block` mode, the hook stops it. This can be one item, or items that cover all tasks together.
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

If a pool has many limits, its reason shows only some windows and then the number of the others, for example `27 more windows`. The worst windows come first.

## If the file is not valid

Each command stops with an error, because without your choices it could select a forbidden model. The hook reports `not checked: cannot process choices`. To see the field with the error, run this command:

```sh
modelier choices
```

A command never changes a file that is not valid. Correct the field by hand, or copy `choices.json.bak` over the file. This copy is the file before the last change.

## Files next to the choices file

- `choices.json.bak` is the previous file.
- `choices.json.lock` prevents that two commands change the file at the same time. It is empty. Do not remove it while a command runs.

The policy and the configuration must not be one of these files. If they are, or if one of these two files is a link, the command stops and changes nothing. Then use a different name for the choices file, or remove the link.

A new file has the mode `0600`. A change keeps the mode. If the file is a symbolic link, the command changes its target, and these two files are next to the target.
