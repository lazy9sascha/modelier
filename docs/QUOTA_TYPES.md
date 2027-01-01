# Quota types

Status: complete in version 0.2. [The contract](CONTRACT.md) has the exact rules, and [the policy page](POLICY.md) has the fields.

Version 0.1 knows two types of pool: a pool with a used percentage and a reset, and a pool without a limit. Users of Modelier have more types of subscription and API key. Version 0.2 gives each one a safe result, also when Modelier cannot read its usage.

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
| Prepaid balance | The user sets two amounts: a warning and a minimum. Below the warning the pool is `AMBER`. At or below the minimum it is `RED`. Pace and `expiring` do not apply |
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
| `reader` | Reads a prepaid balance directly from OpenRouter or DeepSeek |
| `command` | Runs a program that the user selected. The program writes normalized readings. Modelier runs it without a shell and with a time limit |

One run can use more than one source, because one user can have subscriptions in Orca and an API key outside it. Two sources must not give readings for the same pool.

## Read a prepaid balance automatically

1. Choose a key. For [OpenRouter](https://openrouter.ai/docs/api_reference/limits), use a personal key created by the owner or an organization admin, or an account-level management key that can read billing. A workspace management key or a non-admin inference key cannot read account credit. Modelier checks the cap of the same key. A management key cannot tell you the cap of a different inference key. For [DeepSeek](https://api-docs.deepseek.com/), use a DeepSeek API key.
2. Set the key in the environment of the process that runs Modelier. Use a secret manager or a private prompt. Put only the variable name in the policy. For the hook or MCP, make the variable available to the host when it starts.
3. Add one of the following examples under `settings.pools`. Choose your own minimum and warning in the currency of that account. OpenRouter uses USD. For DeepSeek, select USD or CNY. Point your route's `pool` at the corresponding ID.

```json
{
  "meadow": {
    "reader": {"provider": "openrouter", "key_env": "OPENROUTER_API_KEY"},
    "balance": {"currency": "USD", "warning": 12, "minimum": 2}
  },
  "grove": {
    "reader": {"provider": "deepseek", "key_env": "DEEPSEEK_API_KEY"},
    "balance": {"currency": "CNY", "warning": 30, "minimum": 5}
  }
}
```

4. Run `modelier status --policy policy.json`. Look for the amount and grade next to your pool. At or below the minimum, Modelier returns `RED`. For OpenRouter, the lowest amount wins among account credit, the key's remaining cap and its [effective budget](https://openrouter.ai/docs/api_reference/limits). A workspace or guardrail budget can block requests even on a key without a cap. An exhausted or overdrawn budget counts as zero. For DeepSeek, only the [matching currency](https://api-docs.deepseek.com/api/get-user-balance/) counts.
5. If the pool shows `UNKNOWN` and `provider_failed`, check the variable, key permissions, currency and connection. Modelier omits the provider's error text to keep the key private. Other pools still work. The readers share a five-second deadline. An OpenRouter response must report the effective budget or explicitly say there is none.

The same reader runs automatically for route, leader, failover, the hook and MCP. You can still supply other pools by file or program. Omit pools that have a reader from those sources. For an offline test with `--now`, remove `reader` and `balance.currency` from a copy of the policy and supply a [balance reading](POLICY.md#prepaid-balance).

## Decisions

- A prepaid balance uses a warning by amount, not by days that remain. An amount needs no history.
- `blind` has no memory of an error at the limit. Failover in version 0.5 can add this.
