"""Grade normalized quota readings at a caller-supplied instant."""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from fractions import Fraction
from typing import NamedTuple, Optional
from zoneinfo import ZoneInfo


_DAY = 86400
_WEEK_MINUTES = 7 * 24 * 60
_SHORT_MINUTES = 300
_DEFAULT_MINUTES = {"weekly": _WEEK_MINUTES, "monthly": 43200}
_MAX_MINUTES = 366 * 24 * 60
_MAX_RESET = 253402214400  # Start of the last UTC day representable by datetime.
_CONFLICT_SECONDS = 60
_RESET_TOLERANCE = 300
_DAILY_BUDGET = 100.0 / 7

_PEAK_WEIGHT = 0.15
_SHORT_WEIGHT = 0.25
_AHEAD_WEIGHT = 0.25
_OVER_DAILY_PENALTY = 50.0
_UNDER_BONUS_WEIGHT = 0.2
_MAX_UNDER_BONUS = 8.0
_UNDER_MARGIN = 10.0
_BONUS_DAYS = 2.0


def _number(value):
    if isinstance(value, str):
        if len(value) > (16 if "." in value else 15):
            return None
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
            return None
    elif isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    if number == 0:
        return 0.0  # Keep the reason identical for ties between -0.0 and 0.
    return number if math.isfinite(number) and number >= 0 else None


class _ActiveTime:
    """Measure time outside a recurring interval on the local clock."""

    def __init__(self, settings):
        zone = settings["timezone"]
        self.zone = timezone.utc if zone == "UTC" else ZoneInfo(zone)
        start, end = settings["quiet_hours"] or (0, 0)
        self.start = start * 3600
        self.end = end * 3600
        self.day = _DAY - (self.end - self.start) if end >= start else self.start - self.end

    def _local_total(self, local_seconds):
        days, second = divmod(local_seconds, _DAY)
        if self.start <= self.end:
            elapsed = second - (min(second, self.end) - min(second, self.start))
        else:
            elapsed = max(0, min(second, self.start) - self.end)
        return days * self.day + elapsed

    def _offset(self, ts):
        return datetime.fromtimestamp(math.floor(ts), self.zone).utcoffset().total_seconds()

    def _transition(self, low, high, offset):
        """Locate the first second with the new offset."""
        low, high = math.floor(low), math.floor(high)
        while high - low > 1:
            middle = (low + high) // 2
            if self._offset(middle) == offset:
                low = middle
            else:
                high = middle
        return high

    def seconds(self, start, end, *, stop_after=None):
        """Count active seconds, optionally stopping once a limit is exceeded."""
        if start >= end or not self.day:
            return 0.0
        if self.day == _DAY:
            return end - start

        # Sum spans with a constant UTC offset. This counts repeated local
        # hours twice and skipped hours zero times, even at a quiet boundary.
        offset = self._offset(start)
        total = 0.0
        cursor = start
        while cursor < end:
            following = min(cursor + _DAY, end)
            next_offset = self._offset(following)
            if next_offset != offset:
                change = self._transition(cursor, following, offset)
                total += self._local_total(change + offset) - self._local_total(start + offset)
                start, offset = change, next_offset
            cursor = following
            if stop_after is not None and cursor < end:
                elapsed = total + (self._local_total(cursor + offset)
                                   - self._local_total(start + offset))
                if elapsed > stop_after:
                    return elapsed
        return total + (self._local_total(end + offset) - self._local_total(start + offset))


class _Reading(NamedTuple):
    observed: float
    reset: Optional[float]
    minutes: Optional[float]
    used: Optional[float]


def _positive(value):
    return _number(value) or None


def _hour_minutes(suffix):
    if suffix.endswith("h"):
        digits = suffix[:-1].lstrip("0")
        if len(digits) <= 4 and digits.isascii() and digits.isdigit():
            hours = int(digits)
            if hours <= 8784:
                return hours * 60
    return None


def _used_percentage(row, limits):
    if "used_pct" in row:
        if "used" in row or "limit" in row:
            return None
        return _number(row["used_pct"])

    used = _number(row.get("used"))
    configured = limits.get(row["window"])
    limit = _number(row.get("limit", configured))
    if used is None or used > 10**15 or limit is None or not 1e-6 <= limit <= 10**15:
        return None
    if configured is not None:
        limit = min(limit, configured)
    # Compare against the decimal amounts before rounding to a float.
    exact = 100 * Fraction(str(used)) / Fraction(str(limit))
    percentage = float(exact)
    return math.nextafter(percentage, math.inf) if percentage < exact else percentage


def _check(row, now, limits):
    observed = _positive(row.get("observed_ts"))
    if observed is None or observed > now:
        return None
    reset = _positive(row.get("reset_ts"))
    minutes = _positive(row.get("window_minutes"))
    used = _used_percentage(row, limits)
    if row.get("reset_ts") is not None and (reset is None or reset > _MAX_RESET):
        reset = used = None
    if row.get("window_minutes") is not None and (minutes is None or minutes > _MAX_MINUTES):
        minutes = used = None
    suffix = row["window"].rsplit("-", 1)[-1]
    required = _WEEK_MINUTES if suffix == "weekly" else _hour_minutes(suffix)
    if required is not None and minutes is not None and minutes != required:
        used = None
    length = minutes or required
    if length is None and suffix == "session":
        length = _SHORT_MINUTES
    if reset is None:
        lifetime = length * 60 if length else 31 * _DAY
        if now > observed + lifetime:
            used = None
    elif (length is not None and length <= _WEEK_MINUTES
          and reset > observed + length * 60 + _RESET_TOLERANCE):
        used = None
    return _Reading(observed, reset, minutes, used)


def _join(rows, now):
    """Return the joined reading and whether its peak permits expiry."""
    passed = [r for r in rows if r.reset is not None and r.reset <= now]
    boundary = max((r.reset for r in passed), default=0)
    last_passed = max((r.observed for r in passed), default=0)
    current = [r for r in rows if r.used is not None
               and r.observed >= boundary and r.observed > last_passed]
    if not current:
        # A passed reset remains evidence even when its usage was invalid.
        if passed:
            return _Reading(last_passed, boundary, None, None), False
        latest = max(rows, key=lambda r: (r.observed, r.reset or 0))
        return _Reading(latest.observed, latest.reset, None, None), False

    dated = [r for r in current if r.reset is not None]
    candidates = dated or current
    base = max(candidates, key=lambda r: (r.observed, r.reset or 0))
    lengths = set()
    duration = None
    for reading in candidates:
        if reading.observed == base.observed and reading.minutes is not None:
            lengths.add(reading.minutes)
            if reading.reset == base.reset:
                duration = reading.minutes
    if len(lengths) > 1:
        return _Reading(base.observed, base.reset, None, None), False

    # A newer undated reading can raise the peak but cannot move the base.
    recent = [r for r in current if base.observed - r.observed <= _CONFLICT_SECONDS]
    used = max(r.used for r in recent)
    # For tied dated peaks, one match is enough. An undated peak alone
    # cannot contradict the base reset or its explicit length.
    peaks = [r for r in recent if r.used == used and r.reset is not None]
    compatible = not peaks or any(
        r.reset == base.reset and (duration is None or r.minutes in (None, duration))
        for r in peaks
    )
    return _Reading(base.observed, base.reset, duration, used), compatible


def _window(name, reading, now):
    observed, reset, duration, used = reading
    suffix = name.rsplit("-", 1)[-1]
    minutes = duration or _DEFAULT_MINUTES.get(suffix)
    if minutes is None:
        minutes = _SHORT_MINUTES if suffix == "session" else _hour_minutes(suffix)
    pending = reset is not None and reset <= now
    seconds = None
    if reset is not None:
        seconds = 0 if pending else reset - now
    # The score uses wall time, including quiet hours and a nominal month.
    ahead = 0.0
    if used is not None and seconds is not None and minutes:
        elapsed = 100 * max(0, 1 - seconds / (minutes * 60))
        ahead = max(0.0, used - elapsed)
    window = {
        "used_pct": used, "observed_ts": observed, "reset_ts": reset,
        "pending": pending,
        "window_minutes": minutes, "ahead_pct": round(ahead, 2),
        "seconds_left": round(seconds, 2) if seconds is not None else None,
    }
    if suffix == "monthly":
        window["window_minutes_source"] = "provider" if duration else "synthesized"
    return window


def _merge_readings(pool_id, readings, now, limits):
    groups = {}
    for row in readings:
        if row.get("pool") != pool_id:
            continue
        checked = _check(row, now, limits)
        if checked is not None:
            groups.setdefault(row["window"], []).append(checked)
    for name in sorted(groups):
        reading, compatible = _join(groups[name], now)
        yield name, _window(name, reading, now), compatible


def _usage_grade(used, thresholds):
    if used is None:
        return "UNKNOWN"
    if used > thresholds["red"]:
        return "RED"
    return "AMBER" if used >= thresholds["amber"] else "GREEN"


def _grade_window(window, now, calendar, settings, pool, compatible):
    """Set the window grade and return weekly pace data when applicable."""
    thresholds = settings["thresholds"]
    expiring = settings["expiring"]
    used = window["used_pct"]
    reset = window["reset_ts"]
    minutes = window["window_minutes"]
    if window.get("window_minutes_source") == "synthesized":
        minutes = None
    base = _usage_grade(used, thresholds)
    window.update(usage_grade=base, grade=base, expiring=False)
    if used is None or not reset or reset <= now or not minutes:
        return None

    if minutes < _WEEK_MINUTES:
        return None
    start = reset - minutes * 60
    full = calendar.seconds(start, reset)
    if not full:
        return None
    expiry_limit = expiring["active_hours"] * 3600
    # A distant reset can be more than a full window away. Once both
    # limits are exceeded, neither pace nor expiry needs the exact time.
    stop_after = max(full, expiry_limit) if now < start else None
    left = calendar.seconds(now, reset, stop_after=stop_after)
    left_pct = min(100.0, 100.0 * left / full)
    if (minutes == _WEEK_MINUTES and compatible and used < 100 and not pool["never_expiring"]
            and left <= expiry_limit and used <= pool.get("expiring_max_pct", expiring["max_pct"])):
        window["expiring"] = True
        window["grade"] = "GREEN"
    elif (base == "GREEN" and minutes >= _WEEK_MINUTES
          and 100 - used < thresholds["pace_floor"] * left_pct):
        window["grade"] = "AMBER"

    if minutes == _WEEK_MINUTES:
        elapsed = round(100.0 - left_pct, 2)
        ahead = round(used - elapsed, 2)
        days = left / calendar.day if calendar.day else 0.0
        return ahead, days
    return None


def _score(windows, peak, usage_grade, expiring, pace):
    short = max((w["used_pct"] or 0 for w in windows.values()
                 if 0 < (w["window_minutes"] or 0) <= _SHORT_MINUTES), default=0)
    ahead = max((w["ahead_pct"] for w in windows.values()), default=0)
    penalty = _SHORT_WEIGHT * short
    if not expiring:
        penalty = _PEAK_WEIGHT * peak + penalty + _AHEAD_WEIGHT * ahead

    state = None
    if pace:
        weekly_ahead, days = pace
        if weekly_ahead <= 0:
            state = "UNDER"
            if (weekly_ahead < -_UNDER_MARGIN and days <= _BONUS_DAYS
                    and (expiring or usage_grade == "GREEN")):
                bonus = min(_MAX_UNDER_BONUS, abs(weekly_ahead) * _UNDER_BONUS_WEIGHT)
                penalty = max(0.0, penalty - bonus)
        elif expiring or weekly_ahead <= _DAILY_BUDGET:
            state = "ON_PACE"
        else:
            state = "OVER_DAILY"
            penalty += _OVER_DAILY_PENALTY + (weekly_ahead - _DAILY_BUDGET)
    return round(penalty, 2), state


def _reason(windows, pace_state):
    parts = []
    for name, window in windows.items():
        used = window["used_pct"]
        label = "reset pending" if window["pending"] else "unknown"
        if used is not None:
            label = f"{used:g}%"
        if window["expiring"]:
            label += " expiring"
        elif window["grade"] != window["usage_grade"]:
            label += " AMBER by pace"
        parts.append(f"{name} {label}")
    if pace_state == "OVER_DAILY":
        parts.append("over daily pace")
    return ", ".join(parts) or "no reading"


def _evidence_problem(pool, windows, now):
    missing = [name for name in pool.get("required_windows", ()) if name not in windows]
    if missing:
        return "missing " + ", ".join(missing)
    limit = pool.get("max_age")
    if limit is not None and any(now - w["observed_ts"] > limit for w in windows.values()):
        return "reading too old"
    return None


def grade_pool(pool_id: str, readings: list, settings: dict, now: float) -> dict:
    """Grade the selected pool without modifying the readings or settings."""
    pool = settings["pools"][pool_id]
    if pool["unmetered"]:
        return dict(grade="GREEN", usage_grade="GREEN", used_pct=None, penalty=0,
                    pace_state=None, expiring=False, windows={}, reason="unmetered")

    windows = {}
    calendar = _ActiveTime(settings)
    pace = None
    for name, window, compatible in _merge_readings(pool_id, readings, now, pool.get("limits", {})):
        windows[name] = window
        candidate = _grade_window(window, now, calendar, settings, pool, compatible)
        if candidate and (pace is None or candidate[0] > pace[0]):
            pace = candidate

    peak = max((w["used_pct"] for w in windows.values() if w["used_pct"] is not None),
               default=None)
    grade = max((w["grade"] for w in windows.values()),
                key=("GREEN", "AMBER", "UNKNOWN", "RED").index, default="UNKNOWN")
    problem = _evidence_problem(pool, windows, now)
    if problem and grade != "RED":
        grade = "UNKNOWN"
    usage_grade = "UNKNOWN" if grade == "UNKNOWN" else _usage_grade(peak, settings["thresholds"])
    expiring = any(w["expiring"] for w in windows.values())
    penalty, state = _score(windows, peak or 0, usage_grade, expiring, pace)
    reason = _reason(windows, state)
    if problem:
        reason += ", " + problem
    return dict(grade=grade, usage_grade=usage_grade, used_pct=peak, penalty=penalty,
                pace_state=state, expiring=expiring, windows=windows, reason=reason)
