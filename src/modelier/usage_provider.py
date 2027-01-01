"""Read prepaid balances over HTTPS, using the bearer key of the selected provider.

OpenRouter account credit, current key and access requirements:
https://openrouter.ai/docs/api/api-reference/credits/get-remaining-credits
https://openrouter.ai/docs/api/api-reference/api-keys/get-current-api-key
https://openrouter.ai/docs/api_reference/limits
https://openrouter.ai/openapi.json

DeepSeek balance and API key:
https://api-docs.deepseek.com/api/get-user-balance/
https://api-docs.deepseek.com/
"""

import http.client
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import Future
from decimal import Decimal

from .grade import _number
from .policy import _reader


_TIMEOUT = 5
_CLEANUP = 0.25
_MAX_BYTES = 64 * 1024
_MAX_WORKERS = 32

# getaddrinfo has no cancellation API. Only this isolated interpreter can
# block in the resolver. It receives a fixed provider hostname and no keys.
_RESOLVER = """
import json, socket, sys
rows = socket.getaddrinfo(sys.argv[1], 443, type=socket.SOCK_STREAM)
print(json.dumps([(family, address) for family, _, _, _, address in rows
                  if family in (socket.AF_INET, socket.AF_INET6)]))
"""


def _resolve(host, batch):
    if batch.remaining() <= 0:
        return []
    command = [sys.executable, "-I", "-S", "-c", _RESOLVER, host]
    # Popen.__exit__ waits indefinitely, even after kill(). Let the batch
    # reap timed-out resolvers after their reader threads have finished.
    process = subprocess.Popen(command, env={}, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        output, _ = process.communicate(timeout=max(0, batch.remaining()))
        return json.loads(output) if process.returncode == 0 else []
    finally:
        process.stdout.close()
        if process.returncode is None:
            with batch.lock:
                batch.unreaped.append(process)
            process.kill()


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _invalid(value):
    raise ValueError


class _Batch:
    """One deadline for the entire set of balances, including both OpenRouter requests."""

    def __init__(self):
        self.deadline = time.monotonic() + _TIMEOUT
        self.lock = threading.Lock()
        self.lookups = {}
        self.unreaped = []
        self.connections = {}
        self.readings = {}

    def remaining(self):
        return self.deadline - time.monotonic()

    def addresses(self, host):
        # At most one resolver per host per batch, including failed lookups.
        with self.lock:
            first = host not in self.lookups
            if first:
                self.lookups[host] = Future()
            lookup = self.lookups[host]
        if first:
            try:
                lookup.set_result(_resolve(host, self))
            except Exception:
                lookup.set_result([])
        return lookup.result(timeout=max(0, self.remaining()))

    def connect(self, address, _timeout, _source_address):
        """Connect to a numeric address. HTTPSConnection keeps the hostname for TLS."""
        for family, endpoint in self.addresses(address[0]):
            if self.remaining() <= 0:
                break
            # A hostname here would start another lookup inside socket.connect.
            try:
                socket.inet_pton(family, endpoint[0])
                sock = socket.socket(family, socket.SOCK_STREAM)
            except OSError:
                continue  # An address family may be unavailable on this machine.
            try:
                sock.settimeout(max(0, self.remaining()))
                sock.connect((endpoint[0], address[1], *endpoint[2:]))
                # Bound the subsequent TLS handshake by the same deadline.
                sock.settimeout(max(0, self.remaining()))
                return sock
            except OSError:
                sock.close()
        raise OSError

    def interrupt(self):
        with self.lock:
            active = list(self.connections.values())
        for connection, sock in active:
            try:
                if not isinstance(sock, socket.socket):
                    connection.close()  # No connected socket yet.
                else:
                    # Interrupt TCP without changing the TLS state of the reader.
                    # close() alone can block on the buffered response.
                    socket.socket.shutdown(sock, socket.SHUT_RDWR)
            except OSError:
                pass  # The peer or the reading thread already closed it.


def _get(host, path, headers, batch):
    remaining = batch.remaining()
    if remaining <= 0:
        raise TimeoutError
    # A direct HTTPSConnection has no proxy, cookie or redirect handler.
    connection = http.client.HTTPSConnection(host, timeout=remaining)
    # Use the per-instance connection factory so TLS still verifies host.
    connection._create_connection = batch.connect
    worker = threading.current_thread()
    try:
        connection.set_debuglevel(0)
        with batch.lock:
            if batch.remaining() <= 0:
                raise TimeoutError
            batch.connections[worker] = (connection, None)
        connection.connect()
        with batch.lock:
            if batch.remaining() <= 0:
                raise TimeoutError
            # HTTPResponse can take ownership and clear connection.sock.
            batch.connections[worker] = (connection, getattr(connection, "sock", None))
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
        with batch.lock:
            batch.connections.pop(worker, None)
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


def _openrouter(headers, batch):
    def fetch(path):
        reply = _get("openrouter.ai", path, headers, batch)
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
    if remaining is None:
        if key["limit"] is not None:
            raise ValueError
    else:
        remaining = _usd(remaining)
        if "limit" in key and remaining > _usd(key["limit"]):
            raise ValueError
        available = min(available, remaining)

    # The response schema requires this field even when no budget applies.
    budget = key["effective_budget"]
    if budget is not None:
        left = budget["remaining_usd"]
        if not isinstance(left, Decimal):
            raise ValueError
        available = min(available, _usd(max(Decimal(0), left)))
    return float(available)


def _deepseek(headers, batch, currency):
    reply = _get("api.deepseek.com", "/user/balance", headers, batch)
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


def _balance(name, pool, batch):
    # Check the provider prefix here too, even for a direct Python call.
    reader = _reader(pool["reader"], "reader")
    key = os.environ[reader["key_env"]]
    if not re.fullmatch(r"[!-~]+", key):
        raise ValueError
    headers = {"Authorization": "Bearer " + key}
    currency = pool["balance"]["currency"]
    if reader["provider"] == "openrouter" and currency == "USD":
        amount = _openrouter(headers, batch)
    elif reader["provider"] == "deepseek" and currency in ("CNY", "USD"):
        amount = _deepseek(headers, batch, currency)
    else:
        raise ValueError
    return dict(pool=name, window="balance", balance=amount, observed_ts=time.time())


def _read_balances(pools, names):
    if not names:
        return {}
    batch = _Batch()
    pending = iter(names)

    def fetch():
        while True:
            with batch.lock:
                name = next(pending, None)
                if name is None or batch.remaining() <= 0:
                    return
            try:
                reading = _balance(name, pools[name], batch)
            except Exception:
                # Never expose headers, environment names or raw response bodies.
                continue
            with batch.lock:
                if batch.remaining() > 0:
                    batch.readings[name] = reading

    workers = []
    for _ in range(min(len(names), _MAX_WORKERS)):
        if batch.remaining() <= 0:
            break
        worker = threading.Thread(target=fetch, daemon=False)
        try:
            worker.start()
        except RuntimeError:
            break
        workers.append(worker)
    for worker in workers:
        worker.join(max(0, batch.remaining()))
    # One cleanup allowance for the whole batch, never one per wait.
    stop = min(batch.deadline, time.monotonic()) + _CLEANUP
    if any(worker.is_alive() for worker in workers):
        batch.interrupt()
        for worker in workers:
            worker.join(max(0, stop - time.monotonic()))
    for process in batch.unreaped:
        try:
            process.wait(timeout=max(0, stop - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass  # The kernel has not finished terminating this child.
    return batch.readings


def read_balance(name, pool):
    """Return one normalized reading for a validated pool, or None on any failure."""
    return _read_balances({name: pool}, [name]).get(name)


def child_options(pools):
    """Remove the configured keys from the environment of other usage sources."""
    private = {pool["reader"]["key_env"] for pool in pools.values() if "reader" in pool}
    if not private:
        return {}
    return {"env": {k: v for k, v in os.environ.items() if k not in private}}


def read_live(pools, required, *, orca, max_age):
    """Read each requested pool from its own provider or, if enabled, from Orca."""
    readings, problems = [], []
    names = sorted(name for name in required if "reader" in pools[name])
    balances = _read_balances(pools, names)
    for name in names:
        reading = balances.get(name)
        if reading is None:
            problems.append({"pool": name, "reason": "provider_failed"})
        else:
            readings.append(reading)

    withheld = []
    other = {name: required[name] for name in sorted(required) if "reader" not in pools[name]}
    if orca and other:
        usage = orca(list(other), max_age=max_age, required_windows=other, **child_options(pools))
        readings.extend(usage["readings"])
        problems.extend(usage["problems"])
        withheld.extend(usage.get("withheld", ()))
    return {"readings": readings, "problems": problems, "withheld": withheld}
