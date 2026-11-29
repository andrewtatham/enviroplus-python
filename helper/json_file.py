"""Small state files that survive restarts. Neither function raises for a bad or
unwritable file, because heater control matters more than saved state."""
import json
import logging
import os


def read(path):
    """The file's contents, or None if it is missing or unreadable."""
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logging.warning('Unable to read {}: {}'.format(path, exc))
        return None


def write(path, data):
    """Replace the file in one step, so a power cut cannot leave half of it."""
    tmp = path + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except OSError as exc:
        logging.warning('Unable to write {}: {}'.format(path, exc))
