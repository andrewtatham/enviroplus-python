"""Forecast-driven heating rules.

Pure functions (no I/O, no clock) so the thresholds are easy to read, tune and
test. The scheduler keeps the room-temperature feedback loop and the duty cycle;
this module only decides, from today's forecast, whether to heat at all, what
temperatures to aim for, and how early to start before work.

Everything returns None when there is no usable forecast, and the caller must
then fall back to the month-based rules. choose_forecast lets yesterday's
forecast stand in for today's when today's could not be fetched.
"""
import datetime

# (forecast high must be below this, name, on_below, off_above), checked in order.
# A forecast high at or above NO_HEAT_HIGH_C means the day will be warm: no heating.
NO_HEAT_HIGH_C = 16.0
SETPOINTS_BY_HIGH = [
    (3.0, "Very cold", 23.0, 25.0),
    (8.0, "Cold", 22.0, 24.0),
    (12.0, "Cool", 21.5, 23.0),
    (NO_HEAT_HIGH_C, "Mild", 20.0, 22.0),
]
WARM_NAME = "Warm"

# From this hour the heater comes on below at least AFTERNOON_MIN_ON_BELOW. The
# room feels colder in the afternoon than its air temperature suggests.
AFTERNOON_FROM_HOUR = 12
AFTERNOON_MIN_ON_BELOW = 22.5
# Keep the heater from switching straight back off after a raised start point
AFTERNOON_MIN_GAP = 1.0

# (forecast low must be below this, name, minutes to start before work), checked
# in order. A low at or above the last threshold means no pre-heat.
PREHEAT_BY_LOW = [
    (0.0, "Freezing", 45),
    (3.0, "Frosty", 30),
    (8.0, "Chilly", 15),
]
NO_PREHEAT_NAME = "Mild"


def _is_usable(forecast, today):
    if not forecast:
        return False
    if today is not None and forecast.get("date") != today.isoformat():
        return False  # stale: not today's forecast
    return forecast.get("high_c") is not None and forecast.get("low_c") is not None


def _bands(rows, last):
    """Add the lower bound to (upper limit, name, ...values) rows, and the open
    ended last band. A band includes "from" and stops just short of "to"."""
    bands, lower = [], None
    for row in rows + [(None,) + last]:
        bands.append({"from": lower, "to": row[0], "name": row[1], "values": row[2:], "today": False})
        lower = row[0]
    return bands


def _mark(bands, temperature):
    for band in bands:
        if band["to"] is None or temperature < band["to"]:
            band["today"] = True
            return


def afternoon_targets(on_below, off_above, hour):
    """Raise the targets from AFTERNOON_FROM_HOUR; earlier they are unchanged."""
    if hour < AFTERNOON_FROM_HOUR:
        return on_below, off_above
    on_below = max(on_below, AFTERNOON_MIN_ON_BELOW)
    return on_below, max(off_above, on_below + AFTERNOON_MIN_GAP)


def choose_forecast(forecast, today):
    """Return (forecast, "today") or, if only yesterday's is available,
    (forecast, "yesterday"), else (None, None)."""
    if _is_usable(forecast, today):
        return forecast, "today"
    if today is not None and _is_usable(forecast, today - datetime.timedelta(days=1)):
        return forecast, "yesterday"
    return None, None


def tables(forecast=None, today=None):
    """The rules as rows for display, marking the bands today's forecast is in.

    No pre-heat band is marked on a warm day, as there is no heating to bring
    forward. "forecast" in the result is None if there is no usable forecast;
    its "day" says whether it is today's or yesterday's.
    """
    by_high = _bands(SETPOINTS_BY_HIGH, (WARM_NAME, None, None))
    by_low = _bands(PREHEAT_BY_LOW, (NO_PREHEAT_NAME, 0))
    used = None
    forecast, day = choose_forecast(forecast, today)
    if forecast:
        high, low = float(forecast["high_c"]), float(forecast["low_c"])
        used = {"high_c": high, "low_c": low, "day": day}
        _mark(by_high, high)
        if high < NO_HEAT_HIGH_C:
            _mark(by_low, low)
    for band in by_high:
        band["on_below"], band["off_above"] = band.pop("values")
        band["afternoon"] = None if band["on_below"] is None else afternoon_targets(
            band["on_below"], band["off_above"], AFTERNOON_FROM_HOUR)
    for band in by_low:
        band["minutes"], = band.pop("values")
    return {"by_high": by_high, "by_low": by_low, "forecast": used,
            "afternoon": {"from_hour": AFTERNOON_FROM_HOUR, "on_below": AFTERNOON_MIN_ON_BELOW,
                          "gap": AFTERNOON_MIN_GAP}}


def plan_for(forecast, today=None):
    """Return a plan dict for today's forecast, or None if there is no usable one.

    Plan keys: heat (bool), on_below, off_above (deg C, None when heat is False),
    preheat_minutes (int), reason (str).
    """
    if not _is_usable(forecast, today):
        return None

    high = float(forecast["high_c"])
    low = float(forecast["low_c"])

    if high >= NO_HEAT_HIGH_C:
        return {
            "heat": False,
            "on_below": None,
            "off_above": None,
            "preheat_minutes": 0,
            "reason": "forecast high {:.1f}C >= {:.1f}C: warm day".format(high, NO_HEAT_HIGH_C),
        }

    on_below, off_above = None, None
    for limit, _name, on, off in SETPOINTS_BY_HIGH:
        if high < limit:
            on_below, off_above = on, off
            break

    preheat = 0
    for limit, _name, minutes in PREHEAT_BY_LOW:
        if low < limit:
            preheat = minutes
            break

    return {
        "heat": True,
        "on_below": on_below,
        "off_above": off_above,
        "preheat_minutes": preheat,
        "reason": "forecast high {:.1f}C low {:.1f}C".format(high, low),
    }
