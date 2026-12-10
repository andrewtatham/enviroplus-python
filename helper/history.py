"""Recent sensor readings for the web charts.

Like the LCD graph, each series holds the last 160 readings (one per screen
column). save() keeps a copy in history.json so that load() can carry the charts
over a restart.
"""
import collections
import math
import os
import threading
import time

from helper import json_file

SIZE = 160
SERIES = ('temperature', 'humidity', 'light', 'noise')
# Older readings are not restored: the charts have no way to show a long gap.
MAX_AGE_SECONDS = 3 * 60 * 60

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'history.json')

_lock = threading.Lock()
_save_lock = threading.Lock()
_samples = {name: collections.deque(maxlen=SIZE) for name in SERIES}


def record(name, value):
    with _lock:
        _samples[name].append({'t': int(time.time()), 'v': round(float(value), 2)})


def samples():
    """{series name: readings, oldest first}."""
    with _lock:
        return {name: list(readings) for name, readings in _samples.items()}


def clear():
    with _lock:
        for readings in _samples.values():
            readings.clear()


def save():
    with _save_lock:
        json_file.write(PATH, samples())


def _valid(sample, oldest):
    try:
        return sample['t'] >= oldest and math.isfinite(sample['v'])
    except (KeyError, TypeError):
        return False


def load():
    """Restore recent readings. Call before any are recorded."""
    saved = json_file.read(PATH)
    if not isinstance(saved, dict):
        return
    oldest = time.time() - MAX_AGE_SECONDS
    with _lock:
        for name, readings in _samples.items():
            stored = saved.get(name)
            if isinstance(stored, list):
                readings.extend({'t': s['t'], 'v': s['v']} for s in stored if _valid(s, oldest))
