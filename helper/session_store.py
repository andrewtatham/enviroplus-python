"""The end times of the running timed session and heater block, so that they
survive a restart."""
import datetime
import os

from helper import json_file

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(_ROOT, 'timed_session.json')
BLOCK_PATH = os.path.join(_ROOT, 'heater_block.json')


def save(until):
    """until is a local datetime, or None when no session is running."""
    _save(PATH, until)


def load(now, max_length):
    """The saved end time if it is still ahead of now (and no further ahead than
    a session can be), else None."""
    return _load(PATH, now, max_length)


def save_block(until):
    """Like save, for the time until which the heater is kept off."""
    _save(BLOCK_PATH, until)


def load_block(now, max_length):
    return _load(BLOCK_PATH, now, max_length)


def _save(path, until):
    json_file.write(path, {'until': None if until is None else until.timestamp()})


def _load(path, now, max_length):
    try:
        until = datetime.datetime.fromtimestamp(json_file.read(path)['until'])
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    return until if now < until <= now + max_length else None
