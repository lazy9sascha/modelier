"""Read prepaid balances over HTTPS, using the bearer key of the selected provider.

OpenRouter account credit, current key and access requirements:
https://openrouter.ai/docs/api/api-reference/credits/get-remaining-credits
https://openrouter.ai/docs/api/api-reference/api-keys/get-current-api-key
https://openrouter.ai/docs/api_reference/limits

DeepSeek balance and API key:
https://api-docs.deepseek.com/api/get-user-balance/
https://api-docs.deepseek.com/
"""

import http.client
import json
import os
import re
import threading
import time
from decimal import Decimal

from .grade import _number
from .policy import _reader


_TIMEOUT = 5
_MAX_BYTES = 64 * 1024


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _invalid(value):
    raise ValueError


def _get(host, path, headers, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    # A direct HTTPSConnection has no proxy, cookie or redirect handler.
    connection = http.client.HTTPSConnection(host, timeout=remaining)
    try:
        connection.set_debuglevel(0)
        connection.connect()
        if time.monotonic() >= deadline:
            raise TimeoutError
        connection.request("GET", path, headers=headers)
        with connection.getresponse() as response:
            if response.status != 200:
                raise ValueError
            size = response.length
            if size is not None and size > _MAX_BYTES:
                raise ValueError
            body = response.read(_MAX_BYTES + 1)
            if len(body) > _MAX_BYTES or (size is not None and len(body) != size):
                raise ValueError
    finally:
        connection.close()
    data = json.loads(body.decode("utf-8"), object_pairs_hook=_object,
                      parse_int=Decimal, parse_float=Decimal, parse_constant=_invalid)
    if not isinstance(data, dict) or "error" in data:
        raise ValueError
    return data


def _usd(value):
    if not isinstance(value, Decimal) or not 0 <= value <= 10**15:
        raise ValueError
    return value


def _openrouter(headers, deadline):
    def fetch(path):
        reply = _get("openrouter.ai", path, headers, deadline)
        data = reply["data"]
        if (reply.get("currency", "USD") != "USD" or data.get("currency", "USD") != "USD"
                or "error" in data):
            raise ValueError
        return data

    credits = fetch("/api/v1/credits")
    total, used = _usd(credits["total_credits"]), _usd(credits["total_usage"])
    if used > total:
        raise ValueError
    available = total - used
    key = fetch("/api/v1/key")
    remaining = key["limit_remaining"]
    if remaining is None and key["limit"] is None:
        return float(available)
    remaining = _usd(remaining)
    if "limit" in key and remaining > _usd(key["limit"]):
        raise ValueError
    return float(min(available, remaining))


def _deepseek(headers, deadline, currency):
    reply = _get("api.deepseek.com", "/user/balance", headers, deadline)
    rows = reply["balance_infos"]
    if not isinstance(rows, list) or not isinstance(reply["is_available"], bool):
        raise ValueError
    # Unpacking requires exactly one match. Never sum grants or convert currencies.
    row, = (row for row in rows if row["currency"] == currency)
    value = row["total_balance"]
    amount = _number(value) if isinstance(value, str) else None
    if amount is None or (not reply["is_available"] and amount > 0):
        raise ValueError
    return amount


def read_balance(name, pool):
    """Return one normalized reading for a validated pool, or None on any failure."""
    deadline = time.monotonic() + _TIMEOUT
    reading = None

    def fetch():
        nonlocal reading
        try:
            # Check the provider prefix here too, even for a direct Python call.
            reader = _reader(pool["reader"], "reader")
            key = os.environ[reader["key_env"]]
            if not re.fullmatch(r"[!-~]+", key):
                return
            headers = {"Authorization": "Bearer " + key}
            currency = pool["balance"]["currency"]
            if reader["provider"] == "openrouter" and currency == "USD":
                amount = _openrouter(headers, deadline)
            elif reader["provider"] == "deepseek" and currency in ("CNY", "USD"):
                amount = _deepseek(headers, deadline, currency)
            else:
                return
            reading = dict(pool=name, window="balance", balance=amount, observed_ts=time.time())
        except Exception:
            # Exceptions can contain headers, environment names and raw response bodies.
            return

    # Socket timeouts alone do not bound DNS or a response that keeps trickling in.
    worker = threading.Thread(target=fetch, daemon=True)
    try:
        worker.start()
        worker.join(max(0, deadline - time.monotonic()))
    except RuntimeError:
        return None
    return reading if time.monotonic() <= deadline else None


def child_options(pools):
    """Remove the configured keys from the environment of other usage sources."""
    private = {pool["reader"]["key_env"] for pool in pools.values() if "reader" in pool}
    if not private:
        return {}
    return {"env": {k: v for k, v in os.environ.items() if k not in private}}


def read_live(pools, required, *, orca, max_age):
    """Read each requested pool from its own provider or, if enabled, from Orca."""
    readings, problems = [], []
    other = {}
    for name in sorted(required):
        if "reader" not in pools[name]:
            other[name] = required[name]
            continue
        reading = read_balance(name, pools[name])
        if reading is None:
            problems.append({"pool": name, "reason": "provider_failed"})
        else:
            readings.append(reading)

    withheld = []
    if orca and other:
        usage = orca(list(other), max_age=max_age, required_windows=other, **child_options(pools))
        readings.extend(usage["readings"])
        problems.extend(usage["problems"])
        withheld.extend(usage.get("withheld", ()))
    return {"readings": readings, "problems": problems, "withheld": withheld}
