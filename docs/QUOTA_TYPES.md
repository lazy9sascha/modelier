# Quota types

Status: proposal for version 0.2. The public release needs it.

Version 0.1 knows two types of pool: a pool with a used percentage and a reset, and a pool without a limit. Users of Modelier have more types of subscription and API key. Each one must have a safe result, also when Modelier cannot read its usage.

## The types

| Type | Examples | What the user knows | Version 0.1 |
|---|---|---|---|
| Time window | Subscriptions with a five-hour, weekly or monthly limit | Used percentage and reset | Yes |
| Several limits together | One weekly limit for all models and one more for a large model | One reading for each limit | Only with `vetoed_by` |
| Count | A number of requests for each day or month, also on free plans | Used number and limit | Only as a percentage |
| Prepaid balance | API credit that the user buys first | Money that is left. No reset | No |
| Pay as you go | An API key with an invoice at the end of the month | Money that was spent. No limit | No |
| No reading | A subscription that shows its usage only on a web page | Only an error when the limit is reached | No. The pool is `UNKNOWN` |
| No limit | A local model | Nothing is necessary | Yes, `unmetered` |

A team or enterprise plan is not a different type. It has one or more of these types. Two accounts of one vendor are two pools with the same `vendor`.

## The main idea

`grade.py` keeps one format: a window with a used percentage. Each other type changes to this format before the grade.

| Type | Change |
|---|---|
| Count | `100 × used ÷ limit`. The limit comes from the reading, or from the policy |
| Pay as you go | The user sets a budget for a period. The percentage is `100 × spent ÷ budget` |
| Prepaid balance | The user sets two amounts: a warning and a minimum. Below the warning the pool is `AMBER`. Below the minimum it is `RED`. Pace and `expiring` do not apply |
| Several limits together | A route can name more than one pool. The worst grade counts |
| No reading | The user can permit the pool with `blind`. Refer to the next section |

## Rules for safety

1. **Money needs a decision.** A pool that costs money for each request is not available until the user sets a budget or a minimum balance. There is no default amount.
2. **A budget is a limit for the selection, not for the bill.** Modelier does not see a request before it starts. The user also sets a limit at the provider.
3. **No reading is not `GREEN`.** Without `blind`, the pool is not available. With `blind`, it comes after each pool with a reading. It is never the first choice for a long job.
4. **No secrets.** The policy never contains an API key. An adapter gets the name of an environment variable and never writes its value.
5. **One currency for each pool.** Modelier does not change currencies.
6. **A limit for each minute is not a quota.** The program that starts the agent waits and tries again.

## Sources of the usage

Version 0.1 reads Orca, a file and standard input. A user without Orca must have the same result.

| Source | Use |
|---|---|
| `orca` | Reads the subscriptions that Orca knows |
| File or standard input | Any program can write normalized readings |
| `command` (new) | Runs a program that the user selected. The program writes normalized readings. Modelier runs it without a shell and with a time limit |

One run can use more than one source, because one user can have subscriptions in Orca and an API key outside it. Two sources must not give readings for the same pool.

Small adapters for providers can come later as separate files. An adapter needs an official usage API. It does not read a web page or the login of a different program.

## Work

1. Add the types to the contract and the policy, with one example for each type.
2. Add more than one pool for a route.
3. Add budgets, balances, counts and `blind`.
4. Add the source `command`, and more than one source in one run.
5. Test each type with no reading, an old reading, a bad reading and a full pool.

## Open decisions

- Does a pool with a prepaid balance use a warning by amount, or by days that are left at the present speed? The proposal is the amount, because it needs no history.
- Does `blind` have a time after an error of the limit? The proposal is yes, with the failover in version 0.4.
