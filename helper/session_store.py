"""The end time of the running timed session, so that it survives a restart."""
import datetime
import os

from helper import json_file

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'timed_session.json')


def save(until):
    """until is a local datetime, or None when no session is running."""
    json_file.write(PATH, {'until': None if until is None else until.timestamp()})


def load(now, max_length):
    """The saved end time if it is still ahead of now (and no further ahead than
    a session can be), else None."""
    try:
        until = datetime.datetime.fromtimestamp(json_file.read(PATH)['until'])
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    return until if now < until <= now + max_length else None
