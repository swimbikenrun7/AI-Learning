"""Read a roast from a file saved by Artisan, the roast-logging program (its .alog files).

Pure functions: bytes in, a plain dict out; no Flask and no I/O. An .alog file is a Python
dictionary written out as text, so ast.literal_eval reads it without running anything in it.

In the file, `timex` is the list of reading times in seconds, `temp1` the air (ET) and `temp2`
the bean (BT) temperatures at those times. `timeindex` holds, for each moment the user marks,
its position in `timex`, and the special events are the control changes (burner, air, drum...).
Everything read here is timed from the charge, the moment the beans went in.
"""

import ast
import codecs
import hashlib
import math
import warnings
from datetime import date
from itertools import pairwise

MAX_FILE_BYTES = 2_000_000  # reading a file takes up to 100 times its size in memory
MIN_ROAST_SECONDS = 60
MAX_ROAST_SECONDS = 2 * 60 * 60
CURVE_INTERVAL_S = (
    5  # Artisan reads about once a second; one in five draws the same curve
)

# Positions in `timeindex`. The charge is -1 when it wasn't marked and the others are 0.
CHARGE, DRY_END, FIRST_CRACK, DROP = 0, 1, 2, 6
MISSING_READING = -1  # what Artisan stores when a probe gave no reading
UNTITLED = "Roaster Scope"  # the title Artisan gives a roast nobody named
GRAMS_PER_UNIT = {"g": 1, "kg": 1000, "lb": 453.59237, "oz": 28.349523125}
CONTROL_COUNT = 4  # event types 0-3 are controls; the fifth, "--", is a plain note


class ArtisanFileError(ValueError):
    """The file can't be imported; the message says why, in words for the user."""


def read_artisan_roast(content):
    """The roast in an .alog file's bytes, as plain values that can be stored as JSON.

    Raises ArtisanFileError when the file can't be read or lacks the charge or drop. A value
    the user can supply instead (first crack, a weight, the date) is None when it is missing.
    """
    data = _parse(content)
    times, air, bean = _readings(data)
    marks = _marks(data, times)
    start, end = marks[CHARGE], marks[DROP]
    if start is None:
        raise ArtisanFileError(
            "This roast has no CHARGE mark, so there is no start to time it from. "
            "Mark CHARGE in Artisan, save the roast, and import it again."
        )
    if end is None or times[end] <= times[start]:
        raise ArtisanFileError(
            "This roast has no DROP mark, so there is no end to time it to. "
            "Mark DROP in Artisan, save the roast, and import it again."
        )
    total = round(times[end] - times[start])
    if not MIN_ROAST_SECONDS <= total <= MAX_ROAST_SECONDS:
        raise ArtisanFileError(
            "This roast runs less than a minute or more than two hours from CHARGE to "
            "DROP, so one of those marks is probably in the wrong place."
        )
    if sum(bean[i] is not None for i in range(start, end + 1)) < 2:
        raise ArtisanFileError("This file has no bean temperatures for the roast.")

    green, finished = _weights(data)
    first_crack = _seconds_into_roast(times, start, marks[FIRST_CRACK], total)
    return {
        "id": _text(data, "roastUUID")
        or "sha256:" + hashlib.sha256(content).hexdigest(),
        "date": _roast_date(data),
        "title": _title(data),
        "beans": _text(data, "beans"),
        "roaster": _text(data, "roastertype"),
        "notes": _text(data, "roastingnotes"),
        "temp_unit": "F" if data.get("mode") == "F" else "C",
        "ambient_temp": _number(data.get("ambientTemp"))
        or None,  # 0 means not recorded
        "green_weight": green,
        "finished_weight": finished,
        "total_roast_time": total,
        "time_of_first_crack": first_crack,
        "dry_end": _seconds_into_roast(times, start, marks[DRY_END], total),
        "minute_temps": _minute_temps(times, bean, start, end, total),
        "curve": _curve(times, bean, air, start, end),
        "controls": _controls(data, times, start, end),
    }


def _parse(content):
    if len(content) > MAX_FILE_BYTES:
        raise ArtisanFileError(
            "This file is too big to be a single roast "
            f"(the limit is {MAX_FILE_BYTES // 1_000_000} MB)."
        )
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            data = ast.literal_eval(content.decode("utf-8-sig").strip())
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        data = None
    if not isinstance(data, dict) or "timex" not in data or "timeindex" not in data:
        raise ArtisanFileError(
            "This isn't a roast saved by Artisan, or the file is damaged. "
            "Choose the .alog file that Artisan saved."
        )
    return data


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def _list(data, key):
    value = data.get(key)
    return list(value) if isinstance(value, (list, tuple)) else []


def _text(data, key):
    return _decode(data.get(key))


def _decode(value):
    """Artisan escapes accents and line breaks in its texts ("Para\\xedso"); undo that."""
    if not isinstance(value, str):
        return ""
    if value.isascii():
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                value = codecs.decode(value, "unicode_escape")
            # Half of a character pair can be escaped but not stored.
            value = value.encode("utf-8", "replace").decode("utf-8")
        except ValueError:
            pass
    return value.strip()


def _title(data):
    title = _text(data, "title")
    return "" if title == UNTITLED else title


def _roast_date(data):
    try:
        return date.fromisoformat(data.get("roastisodate")).strftime("%m/%d/%Y")
    except (TypeError, ValueError):
        return None


def _readings(data):
    """The reading times, and the air and bean temperatures with None where a probe missed."""
    times = [_number(value) for value in _list(data, "timex")]
    air, bean = (
        [
            None if value is None or value == MISSING_READING else value
            for value in map(_number, _list(data, key))
        ]
        for key in ("temp1", "temp2")
    )
    air += [None] * (len(times) - len(air))
    if (
        not times
        or None in times
        or any(later < earlier for earlier, later in pairwise(times))
        or len(bean) != len(times)
        or len(air) != len(times)
    ):
        raise ArtisanFileError("This file's readings are damaged, so it can't be read.")
    return times, air, bean


def _marks(data, times):
    """Where each marked moment falls in the readings, or None for one that wasn't marked."""
    marks = {}
    timeindex = _list(data, "timeindex")
    for moment in (CHARGE, DRY_END, FIRST_CRACK, DROP):
        index = timeindex[moment] if moment < len(timeindex) else None
        lowest = 0 if moment == CHARGE else 1
        is_mark = isinstance(index, int) and lowest <= index < len(times)
        marks[moment] = index if is_mark else None
    return marks


def _seconds_into_roast(times, start, index, total):
    if index is None:
        return None
    seconds = round(times[index] - times[start])
    return seconds if 0 < seconds < total else None


def _weights(data):
    weight = _list(data, "weight")
    if len(weight) < 3 or not isinstance(weight[2], str):
        return None, None
    grams = GRAMS_PER_UNIT.get(weight[2].lower())
    if grams is None:
        return None, None
    green, finished = (
        round(value * grams, 1) if value and value > 0 else None
        for value in (_number(weight[0]), _number(weight[1]))
    )
    return green, finished


def _minute_temps(times, bean, start, end, total):
    """The bean temperature at each whole minute, as the rest of the app records a roast."""
    known = [
        (times[i] - times[start], bean[i])
        for i in range(start, end + 1)
        if bean[i] is not None
    ]
    temps = []
    position = 0
    for minute in range(1, total // 60 + 1):
        second = minute * 60
        while position + 1 < len(known) and known[position + 1][0] < second:
            position += 1
        before = known[position]
        after = known[min(position + 1, len(known) - 1)]
        if after[0] <= before[0] or second >= after[0]:
            temp = after[1]
        elif second <= before[0]:
            temp = before[1]
        else:
            share = (second - before[0]) / (after[0] - before[0])
            temp = before[1] + (after[1] - before[1]) * share
        temps.append(round(temp, 1))
    return temps


def _curve(times, bean, air, start, end):
    """The roast's readings about CURVE_INTERVAL_S apart, always with the first and last."""
    kept = []
    due = 0
    for i in range(start, end + 1):
        second = times[i] - times[start]
        # Half a second of slack, since Artisan's readings land a little early or late.
        if second >= due - 0.5 or i == end:
            kept.append(i)
            due = second + CURVE_INTERVAL_S

    def temps(readings):
        return [None if readings[i] is None else round(readings[i], 1) for i in kept]

    return {
        "times": [round(times[i] - times[start], 1) for i in kept],
        "bean": temps(bean),
        "air": temps(air),
    }


def _controls(data, times, start, end):
    """Each control's changes as [second, value], from its setting at the charge to the drop."""
    names = [_decode(name) for name in _list(data, "etypes")]
    units = [_decode(unit) for unit in _list(data, "eventsliderunits")]
    changes = {}
    events = zip(
        _list(data, "specialevents"),
        _list(data, "specialeventstype"),
        _list(data, "specialeventsvalue"),
    )
    in_order = sorted(
        (
            (index, position, kind, value)
            for position, (index, kind, value) in enumerate(events)
            if isinstance(index, int) and 0 <= index < len(times)
        ),
    )
    for index, _position, kind, value in in_order:
        value = _number(value)
        if (
            not isinstance(kind, int)
            or not 0 <= kind < min(CONTROL_COUNT, len(names))
            or value is None
            or index >= end
        ):
            continue
        # A change made before the charge is the setting the roast began with.
        second = max(0, round(times[index] - times[start]))
        steps = changes.setdefault(kind, [])
        if steps and steps[-1][0] == second:
            steps.pop()
        setting = _control_setting(value)
        if not steps or steps[-1][1] != setting:
            steps.append([second, setting])
    return [
        {
            "name": names[kind] or f"Control {kind + 1}",
            "unit": units[kind] if kind < len(units) else "",
            "changes": changes[kind],
        }
        for kind in sorted(changes)
    ]


def _control_setting(value):
    """The setting the user saw. Artisan stores 0 to 100 as 1.0 to 11.0, and 0 as 0 too."""
    return max(0, round(value * 10) - 10)
