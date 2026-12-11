"""Tests for the state that survives a restart, using temporary files."""
import datetime
import os
import tempfile
import time
import unittest

from helper import history
from helper import session_store


class TempFilesTestCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for module in (history, session_store):
            self.addCleanup(setattr, module, 'PATH', module.PATH)
            module.PATH = os.path.join(directory.name, module.__name__ + '.json')
        self.addCleanup(setattr, session_store, 'BLOCK_PATH', session_store.BLOCK_PATH)
        session_store.BLOCK_PATH = os.path.join(directory.name, 'block.json')
        history.clear()
        self.addCleanup(history.clear)

    def restart(self):
        history.clear()
        history.load()
        return history.samples()

    def write(self, path, text):
        with open(path, 'w') as f:
            f.write(text)


class HistoryTestCase(TempFilesTestCase):
    def test_readings_survive_a_restart(self):
        history.record('temperature', 20.5)
        history.record('noise', -70)
        before = history.samples()
        history.save()
        self.assertEqual(self.restart(), before)

    def test_old_and_broken_readings_are_dropped(self):
        now = int(time.time())
        old = now - history.MAX_AGE_SECONDS - 60
        self.write(history.PATH, '{{"temperature": [{{"t": {}, "v": 1}}, {{"t": {}, "v": 2}}, '
                                 '{{"t": "x"}}, 7, {{"t": {}, "v": NaN}}], "light": 3}}'.format(old, now, now))
        restored = self.restart()
        self.assertEqual(restored['temperature'], [{'t': now, 'v': 2}])
        self.assertEqual(restored['light'], [])

    def test_missing_or_damaged_file_starts_empty(self):
        self.assertEqual(self.restart()['temperature'], [])
        for text in ('{half', '[1]'):
            self.write(history.PATH, text)
            self.assertEqual(self.restart()['temperature'], [])

    def test_unwritable_file_does_not_raise(self):
        history.PATH = os.path.join(history.PATH, 'no', 'such', 'folder')
        history.save()


class SessionStoreTestCase(TempFilesTestCase):
    NOW = datetime.datetime(2026, 11, 29, 10, 0)
    MAX = datetime.timedelta(hours=12)

    def test_running_session_is_restored(self):
        until = self.NOW + datetime.timedelta(hours=6)
        session_store.save(until)
        self.assertEqual(session_store.load(self.NOW, self.MAX), until)

    def test_finished_stopped_or_implausible_sessions_are_not(self):
        for until in (self.NOW - datetime.timedelta(minutes=1), None,
                      self.NOW + datetime.timedelta(days=2)):
            session_store.save(until)
            self.assertIsNone(session_store.load(self.NOW, self.MAX))

    def test_block_is_kept_separately(self):
        until = self.NOW + datetime.timedelta(hours=20)
        session_store.save_block(until)
        self.assertEqual(session_store.load_block(self.NOW, datetime.timedelta(hours=24)), until)
        self.assertIsNone(session_store.load(self.NOW, self.MAX))
        session_store.save_block(None)
        self.assertIsNone(session_store.load_block(self.NOW, datetime.timedelta(hours=24)))

    def test_missing_or_damaged_file(self):
        self.assertIsNone(session_store.load(self.NOW, self.MAX))
        for text in ('{half', '[1]', '{"until": "soon"}', '{"until": 1e30}'):
            self.write(session_store.PATH, text)
            self.assertIsNone(session_store.load(self.NOW, self.MAX))


if __name__ == '__main__':
    unittest.main()
