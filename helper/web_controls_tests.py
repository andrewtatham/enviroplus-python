"""Tests for the temperature and power parts of the web API. Nothing is really
restarted: the command runner is replaced."""
import json
import unittest
import urllib.error
import urllib.request

from helper import history
from helper import power
from helper import web_server


class FakeHeating(object):
    def __init__(self, can_stop=True):
        self.can_stop = can_stop
        self.stopped = False

    def stop_heating(self):
        self.stopped = True
        return self.can_stop

    def resume_heating(self):
        self.stopped = False

    until = None

    def start_session(self, hours):
        if type(hours) is not int:
            raise ValueError('Choose up to 12 hours')
        self.until = hours

    def stop_session(self):
        self.until = None

    block_until = None

    def start_block(self, hours):
        if type(hours) is not int:
            raise ValueError('Choose up to 24 hours')
        self.block_until = hours

    def stop_block(self):
        self.block_until = None

    def session_status(self):
        return {'until': self.until, 'block_until': self.block_until, 'on_below': 22.0}

    def today_forecast(self):
        return None

    def heater_status(self):
        return {'on': False, 'text': 'Heater off: weekend.', 'at': 1, 'stale': False}


class WebControlsTestCase(unittest.TestCase):
    def setUp(self):
        self.ran = []
        self.addCleanup(setattr, power, 'run', power.run)
        power.run = self.ran.append

    def serve(self, heating):
        server = web_server.start(0, heating=heating)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = 'http://127.0.0.1:{}'.format(server.server_address[1])

    def request(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data, {'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_history_keeps_the_latest_readings_of_each_series(self):
        history.clear()
        self.addCleanup(history.clear)
        for i in range(history.SIZE + 5):
            history.record('temperature', i)
        history.record('light', 12.5)
        self.serve(None)
        series = self.request('/api/history')[1]
        samples = series['temperature']
        self.assertEqual(len(samples), 160)
        self.assertEqual((samples[0]['v'], samples[-1]['v']), (5, 164))
        self.assertEqual([s['v'] for s in series['light']], [12.5])
        self.assertEqual(series['noise'], [])

    def test_start_and_stop_session(self):
        heating = FakeHeating()
        self.serve(heating)
        status, body = self.request('/api/session', {'hours': 3})
        self.assertEqual((status, body['session']['until']), (200, 3))
        self.assertEqual(self.request('/api/state')[1]['heater']['text'], 'Heater off: weekend.')
        status, body = self.request('/api/session', {'hours': 0})
        self.assertEqual((status, body['session']['until']), (200, None))
        for bad in (None, False, '2'):
            self.assertEqual(self.request('/api/session', {'hours': bad})[0], 400)
        self.serve(None)
        self.assertEqual(self.request('/api/session', {'hours': 1})[0], 503)

    def test_start_and_stop_block(self):
        self.serve(FakeHeating())
        status, body = self.request('/api/block', {'hours': 4})
        self.assertEqual((status, body['session']['block_until']), (200, 4))
        status, body = self.request('/api/block', {'hours': 0})
        self.assertEqual((status, body['session']['block_until']), (200, None))
        for bad in (None, False, '2'):
            self.assertEqual(self.request('/api/block', {'hours': bad})[0], 400)
        self.serve(None)
        self.assertEqual(self.request('/api/block', {'hours': 1})[0], 503)

    def test_restart_and_shutdown_stop_the_heater_first(self):
        for action in ('restart', 'shutdown'):
            heating = FakeHeating()
            self.serve(heating)
            self.assertEqual(self.request('/api/power', {'action': action})[0], 200)
            self.assertTrue(heating.stopped)
        self.assertEqual(self.ran, ['restart', 'shutdown'])

    def test_heater_failure_blocks_unless_forced(self):
        heating = FakeHeating(can_stop=False)
        self.serve(heating)
        self.assertEqual(self.request('/api/power', {'action': 'shutdown'})[0], 409)
        self.assertEqual(self.ran, [])
        self.assertFalse(heating.stopped)
        self.assertEqual(self.request('/api/power', {'action': 'shutdown', 'force': True})[0], 200)
        self.assertEqual(self.ran, ['shutdown'])

    def test_refused_command_resumes_heating(self):
        def refuse(action):
            raise RuntimeError('a password is required')
        power.run = refuse
        heating = FakeHeating()
        self.serve(heating)
        self.assertEqual(self.request('/api/power', {'action': 'restart'})[0], 500)
        self.assertFalse(heating.stopped)

    def test_bad_or_unavailable_requests(self):
        self.serve(FakeHeating())
        self.assertEqual(self.request('/api/power', {'action': 'halt'})[0], 400)
        self.serve(None)
        self.assertEqual(self.request('/api/power', {'action': 'restart'})[0], 503)
        self.assertEqual(self.ran, [])


if __name__ == '__main__':
    unittest.main()
