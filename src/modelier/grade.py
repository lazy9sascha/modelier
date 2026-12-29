"""Grade normalized quota readings at a caller-supplied instant."""

from __future__ import annotations

import math
from datetime import datetime
from zoneinfo import ZoneInfo


_DAY = 86400
_WEEK_MINUTES = 7 * 24 * 60
_SHORT_MINUTES = 300
_DEFAULT_MINUTES = {"5h": _SHORT_MINUTES, "weekly": _WEEK_MINUTES, "monthly": 43200}
_MAX_RESET = 253402214400  # Start of the last UTC day representable by datetime.
_CONFLICT_SECONDS = 60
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
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


class _ActiveTime:
    """Measure time outside a recurring interval on the local clock."""

    def __init__(self, settings):
        self.zone = ZoneInfo(settings["timezone"])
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

    def seconds(self, start, end):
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
        return total + (self._local_total(end + offset) - self._local_total(start + offset))


def _observed(row):
    return _number(row.get("observed_ts")) or 0


def _merge_readings(rows, now):
    windows = {}
    for row in sorted(rows, key=_observed):
        name = row["window"]
        observed = _observed(row)
        reset = _number(row.get("reset_ts"))
        used = _number(row.get("used_pct"))
        if row.get("reset_ts") and (reset is None or reset > _MAX_RESET):
            reset = used = None

        previous = windows.get(name)
        if previous:
            boundary = previous["reset_ts"]
            prior = previous["used_pct"]
            if previous["pending"] and observed < boundary:
                continue
            if (not reset and boundary and boundary > now and prior is not None
                    and (used is None or used < prior)):
                continue
            if (boundary == reset and observed - previous["observed_ts"] <= _CONFLICT_SECONDS
                    and prior is not None and used is not None):
                used = max(prior, used)

        pending = bool(reset and reset <= now)
        if pending:
            used = None
        duration = _number(row.get("window_minutes"))
        minutes = duration or _DEFAULT_MINUTES.get(name)
        seconds = max(0, reset - now) if reset else None
        # The score uses wall time, including quiet hours and a nominal month.
        ahead = 0.0
        if used is not None and seconds is not None and minutes:
            elapsed = 100 * max(0, 1 - seconds / (minutes * 60))
            ahead = max(0.0, used - elapsed)
        windows[name] = {
            "used_pct": used, "observed_ts": observed, "reset_ts": reset,
            "pending": pending, "window_minutes": minutes, "ahead_pct": round(ahead, 2),
            "seconds_left": round(seconds, 2) if seconds is not None else None,
        }
        if name == "monthly":
            windows[name]["window_minutes_source"] = "provider" if duration else "synthesized"
    return windows


def _usage_grade(used, thresholds):
    if used is None:
        return "UNKNOWN"
    if used > thresholds["red"]:
        return "RED"
    return "AMBER" if used >= thresholds["amber"] else "GREEN"


def _grade_window(name, window, now, calendar, settings, pool):
    """Set the window grade and return weekly pace data when applicable."""
    thresholds = settings["thresholds"]
    expiring = settings["expiring"]
    used = window["used_pct"]
    reset = window["reset_ts"]
    minutes = window["window_minutes"]
    if window.get("window_minutes_source") == "synthesized":
        minutes = None
    if not minutes and name.rsplit("-", 1)[-1] == "weekly":
        minutes = _WEEK_MINUTES
    base = _usage_grade(used, thresholds)
    window.update(usage_grade=base, grade=base, expiring=False)
    if used is None or not reset or reset <= now or not minutes:
        return None

    weekly = name == "weekly" or window["window_minutes"] == _WEEK_MINUTES
    if minutes < _WEEK_MINUTES and not weekly:
        return None
    start = reset - minutes * 60
    full = calendar.seconds(start, reset)
    # A short, mislabeled week can fit entirely inside quiet hours. The
    # discount still depends on actual active time until its reset.
    if full and now <= start:
        left, left_pct = full, 100.0
    else:
        left = calendar.seconds(now, reset)
        left_pct = min(100.0, 100.0 * left / full) if full else 0.0
    if (minutes == _WEEK_MINUTES and not pool["never_expiring"]
            and left <= expiring["active_hours"] * 3600 and used < 100 - left_pct):
        window["expiring"] = True
        if base == "AMBER":
            window["grade"] = "GREEN"
        elif base == "RED" and used <= pool.get("expiring_max_pct", expiring["max_pct"]):
            window["grade"] = "AMBER"
    elif (base == "GREEN" and minutes >= _WEEK_MINUTES
          and 100 - used < thresholds["pace_floor"] * left_pct):
        window["grade"] = "AMBER"

    if weekly:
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
        elif weekly_ahead <= _DAILY_BUDGET:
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


def grade_pool(pool_id: str, readings: list, settings: dict, now: float) -> dict:
    """Grade the selected pool without modifying the readings or settings."""
    pool = settings["pools"][pool_id]
    if pool["unmetered"]:
        return dict(grade="GREEN", usage_grade="GREEN", used_pct=None, penalty=0,
                    pace_state=None, expiring=False, windows={}, reason="unmetered")

    rows = (row for row in readings if row.get("pool", pool_id) == pool_id)
    windows = _merge_readings(rows, now)
    calendar = _ActiveTime(settings)
    pace = None
    for name, window in windows.items():
        candidate = _grade_window(name, window, now, calendar, settings, pool)
        if candidate and (pace is None or candidate[0] > pace[0]):
            pace = candidate

    peak = max((w["used_pct"] for w in windows.values() if w["used_pct"] is not None),
               default=None)
    grade = max((w["grade"] for w in windows.values()),
                key=("GREEN", "AMBER", "UNKNOWN", "RED").index, default="UNKNOWN")
    usage_grade = "UNKNOWN" if grade == "UNKNOWN" else _usage_grade(peak, settings["thresholds"])
    expiring = any(w["expiring"] for w in windows.values())
    penalty, state = _score(windows, peak or 0, usage_grade, expiring, pace)
    return dict(grade=grade, usage_grade=usage_grade, used_pct=peak, penalty=penalty,
                pace_state=state, expiring=expiring, windows=windows, reason=_reason(windows, state))
