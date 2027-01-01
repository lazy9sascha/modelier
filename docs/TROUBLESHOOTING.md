# Troubleshooting

This page explains the output of `modelier route` when you get an error or a result that you did not expect.

An error is one line on the standard error stream. It starts with `modelier: error: `. The tables below show the rest of the line. Exit code 2 means that an option, the policy or the usage file is not valid.

`no route is available` is not an error. It means that every route of the cell was rejected. The exit code is 3. Read the `rejected` lines to see why.

## Reasons in `rejected`

A rejected line ends with its reason in brackets, for example `rejected: cook: bistro-cli bistro-petit (pool_RED)`.

| Reason | Cause | What to do |
|---|---|---|
| `excluded_vendor` | You gave `--exclude-vendor` for the vendor of this route, or `--author` for a route of this vendor. | Remove the option, or pick another vendor. For a review, keep `--author`. |
| `vetoed_by_market_direct` | The pool in `vetoed_by` is `RED`. The name after `vetoed_by_` is that pool. | Wait for that pool to reset. Change the policy only if the veto is wrong. |
| `limited_by_cellar` | An extra pool of the route is `RED` or `UNKNOWN`. The name after `limited_by_` is that pool. | If the pool is `RED`, wait for the reset. If it is `UNKNOWN`, supply a reading. Change `extra_pools` only if the route does not use that quota. |
| `overflow_not_permitted` | The pool is `RED` and has `overflow`, and you did not permit paid extra usage. | Wait for the reset. The option `--allow-overflow <pool>` exists if you want it. |
| `pool_UNKNOWN` | The pool has no valid reading, a required window is missing, or a reading is too old. | Supply a new reading for the pool. If the provider never gives one, read about `blind` in [the policy page](POLICY.md). |
| `pool_RED` | The used percentage is above `red`, or it is 100 or more. The default of `red` is 85. | Wait for the reset, or use less of the pool. The option `--allow-overflow <pool>` exists for a pool with `overflow`, if you want it. |

## Reasons in `usage problem`

A usage problem line has the pool, or the number of a usage program, and then the reason.

| Line | Cause | What to do |
|---|---|---|
| `usage problem: bistro: too_old` | The reading is older than `--max-age`. The default is 1800 seconds. | Refresh the usage. A higher `--max-age` permits older data, which can hide a full quota. |
| `usage problem: bistro: bad_value` | Orca gave a percentage, a length, a reset or a time that is not valid. | Refresh the usage in Orca. |
| `usage problem: cellar: missing` | Orca gave no window for the pool, or its status is `fetching`. | Wait, then run the command again. |
| `usage problem: cellar: unavailable` | The provider status in Orca is not `ok` and not `fetching`. | Check the account in Orca, then run again. |
| `usage problem: bistro: command_failed` | Modelier could not read valid usage from Orca twice. | Check that Orca runs, then run again. |
| `usage problem: command 1: command_failed` | The first program of `usage_commands` or `--usage-command` failed, took more than 30 seconds (10 in the hook), printed more than 1 MiB, or printed invalid JSON. Modelier discards all of its readings. | Fix the program, or remove it from the configuration or the command. |

## Policy file errors

The text names the field with its path, then the reason. For example `cells.standard.coding[1]` is the second item of the `coding` cell of the `standard` tier.

- `policy: cannot read the file: No such file or directory`
  Cause: the path in `--policy` does not exist. Do: give the path of the policy file.
- `policy: is not valid JSON: Expecting property name enclosed in double quotes at line 1 column 2`
  Cause: the file is not JSON. Do: fix the syntax at that line and column.
- `policy: is not valid UTF-8`
  Cause: the file is not UTF-8. Do: save the file as UTF-8.
- `schema: must be 1`
  Cause: `schema` is not the number 1. Do: set `"schema": 1`.
- `settings.pools.bistro.overflw: is an unknown field`
  Cause: the field name is wrong, or it is not permitted there. Do: correct the name, or remove the field.
- `routes.cook.pool: is an unknown pool`
  Cause: the route names a pool that `settings.pools` does not define. Do: add the pool, or correct the name.
- `cells.standard.coding[1].route: is an unknown route`
  Cause: the cell names a route that `routes` does not define. Do: add the route, or correct the name.
- `settings.timezone: is an unknown time zone`
  Cause: the name is not in the time zone data of the system, or the case does not match. Do: use `UTC` or an exact name from that data.
- `settings.thresholds.amber: must be lower than settings.thresholds.red`
  Cause: `amber` is not lower than `red`. Do: make `amber` the smaller number.
- `settings.pools.bistro.blind: cannot be true with overflow`
  Cause: `blind` is not valid with `overflow`, `unmetered`, a nonempty `required_windows` or a `balance`. Do: turn one of them off.
- `adjust[0].until: must have the form YYYY-MM-DDTHH:MM:SS, then Z or an offset such as +09:00`
  Cause: the time has a wrong form. Do: write it in that form.
- `order[0]: after and before must not both be empty`
  Cause: the `order` item has no relation to another route. Do: give `after` or `before` at least one route.

## Usage file errors

A usage file is a JSON list of readings, or an object with this list in `readings`. The number in `readings[0]` is the position in that list.

- `--usage: cannot read the source: No such file or directory`
  Cause: the path does not exist. Do: give the path of the usage file.
- `--usage: is not valid JSON at line 1 column 2`
  Cause: the file is not JSON. Do: fix the syntax at that line and column.
- `--usage: is not valid JSON: NaN and Infinity are not permitted`
  Cause: the file has `NaN` or `Infinity`. Do: write a number or `null`.
- `--usage: is not valid UTF-8`
  Cause: the file is not UTF-8. Do: save the file as UTF-8.
- `--usage: must be a list of readings, or an object with this list in readings`
  Cause: the top level is not a list, and it has no `readings` list. Do: use a list, or put the list in `readings`.
- `--usage: readings[0] must be an object`
  Cause: an item of the list is not an object. Do: make that item an object.
- `--usage: readings[0].window must have 1 to 64 ASCII letters, digits, spaces, - or _, and not only spaces`
  Cause: `window` is missing, or it is not a permitted name. Do: give a name such as `weekly`, `monthly` or `5h`.
- `--usage: multiple sources for pool 'bistro'`
  Cause: two sources give readings for the same pool. Do: give each pool in only one source.

## Option errors

- `unknown option or extra argument`
  Cause: an option name is wrong, or a word is left over. Modelier does not repeat the text. Do: check the option names in the README.
- `the following arguments are required: --policy`
  Cause: a necessary option is missing. Do: give `--policy`, `--tier` and `--domain`.
- `argument --usage: expected one argument`
  Cause: the option has no value. Do: give the value after the option.
- `argument --tier: invalid choice: 'big' (choose from 'trivial', 'fast', 'standard', 'frontier')`
  Cause: the tier is not one of the four. Do: use a name from the list.
- `argument --domain: invalid choice: 'xyz' (choose from 'coding', 'agentic', 'reasoning', 'planning', 'review', 'writing', 'knowledge', 'korean', 'visual', 'classification', 'general')`
  Cause: the domain is not one of the listed names. Do: use a name from the list.
- `argument --max-age: must be a finite number of 0 or more`
  Cause: the value is not a number of 0 or more. Do: give seconds, for example `3600`.
- `--allow-overflow: 'attic' is an unknown pool`
  Cause: the pool is not in `settings.pools`. Do: use a pool ID from the policy.
- `--usage: repeated source`
  Cause: the same `--usage` source is given twice. Do: give each source one time.
- `--usage-command: repeated source`
  Cause: the same `--usage-command` text is given twice. Do: give each program one time.
- `--now: must have the form YYYY-MM-DDTHH:MM:SS, then Z or an offset such as +09:00`
  Cause: the time has a wrong form. Do: write it in that form.
- `--now: is not valid with --usage orca`
  Cause: `--now` does not work with Orca. Do: read the usage from a file or from standard input.
- `--now: is not valid with --usage-command`
  Cause: `--now` does not work with a usage program. Do: read the usage from a file or from standard input.
- `--now: is out of range in a time zone of the policy`
  Cause: the time is outside the calendar of a time zone in the policy. Do: use a time closer to today.
