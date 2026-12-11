"""Scenario tests for MyScheduler._manage_heater with a fake clock, sensor and plug.

The hardware wrappers are stubbed out, so this never touches the Hue bridge,
the Kasa plug or the sensors.
"""
import datetime
import sys
import types
import unittest

# Stub the hardware/network wrappers before importing the scheduler.
for name, cls in (("helper.enviro_helper", "EnviroWrapper"),
                  ("helper.kasa_helper", "KasaWrapper"),
                  ("helper.phillips_hue_wrapper", "HueWrapper")):
    mod = types.ModuleType(name)
    setattr(mod, cls, object)
    sys.modules[name] = mod

from helper import scheduler as sched  # noqa: E402


class FakeEnviro(object):
    def __init__(self, temperature):
        self.temperature = temperature

    def get_temperature(self):
        return self.temperature


class FakeKasa(object):
    def __init__(self, is_on=False):
        self._on = is_on
        self.calls = []

    def is_on(self):
        return self._on

    def switch_on(self):
        self.calls.append("on")
        self._on = True

    def switch_off(self):
        self.calls.append("off")
        self._on = False


class FakeDatetimeModule(object):
    """Stands in for the `datetime` module inside helper.scheduler."""
    date = datetime.date
    timedelta = datetime.timedelta

    def __init__(self, now):
        outer = self

        class _DT(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return outer._now

        self._now = now
        self.datetime = _DT


def forecast(high, low, date):
    return {"date": date.isoformat(), "high_c": high, "low_c": low}


class HeaterScenarioTestCase(unittest.TestCase):
    def setUp(self):
        self._orig_dt = sched.datetime
        self._orig_bh = sched.get_is_bank_holiday
        sched.get_is_bank_holiday = lambda now: False
        self._orig_holiday = sched.holiday_store.is_holiday
        self.holidays = set()
        sched.holiday_store.is_holiday = lambda now: now.date() in self.holidays
        self._orig_save = sched.session_store.save
        self.saved_sessions = []
        sched.session_store.save = self.saved_sessions.append
        self._orig_save_block = sched.session_store.save_block
        self.saved_blocks = []
        sched.session_store.save_block = self.saved_blocks.append
        self._orig_forecast_write = sched.json_file.write
        sched.json_file.write = lambda path, data: None

    def tearDown(self):
        sched.datetime = self._orig_dt
        sched.get_is_bank_holiday = self._orig_bh
        sched.holiday_store.is_holiday = self._orig_holiday
        sched.session_store.save = self._orig_save
        sched.session_store.save_block = self._orig_save_block
        sched.json_file.write = self._orig_forecast_write

    def make(self, fc, heater_on=False, on_for=0):
        s = sched.MyScheduler.__new__(sched.MyScheduler)
        s._enviro = FakeEnviro(20.0)
        s._kasa = FakeKasa(heater_on)
        s._today_forecast = fc
        s.heater_on_for = on_for
        s.heater_off_for = 5
        s.switch_on = False
        return s

    def tick(self, s, now, temperature):
        """Run one scheduler minute on an existing scheduler; return the plug calls it made."""
        sched.datetime = FakeDatetimeModule(now)
        s._enviro.temperature = temperature
        s._kasa.calls = []
        s._manage_heater()
        return s._kasa.calls

    def run_once(self, now, temperature, fc, heater_on=False, on_for=0):
        return self.tick(self.make(fc, heater_on, on_for), now, temperature)

    # Friday 13 Nov 2026
    FRI_0930 = datetime.datetime(2026, 11, 13, 9, 30)
    FRI_0730 = datetime.datetime(2026, 11, 13, 7, 30)   # 30 min before 8:00
    FRI_0710 = datetime.datetime(2026, 11, 13, 7, 10)   # 50 min before
    TUE_0640 = datetime.datetime(2026, 11, 10, 6, 40)   # 20 min before 7:00
    SAT_0930 = datetime.datetime(2026, 11, 14, 9, 30)
    TODAY = datetime.date(2026, 11, 13)

    def test_cold_day_in_work_hours_heats(self):
        self.assertEqual(self.run_once(self.FRI_0930, 20.0, forecast(5.6, -1.9, self.TODAY)), ["on"])

    def test_warm_day_does_not_heat(self):
        self.assertEqual(self.run_once(self.FRI_0930, 17.0, forecast(18.0, 9.0, self.TODAY)), [])

    def test_cold_day_uses_higher_setpoint(self):
        # high < 3 -> on below 23; 22.5 heats. high 5.6 -> on below 22; 22.5 does not.
        self.assertEqual(self.run_once(self.FRI_0930, 22.5, forecast(1.0, -3.0, self.TODAY)), ["on"])
        self.assertEqual(self.run_once(self.FRI_0930, 22.5, forecast(5.6, -1.9, self.TODAY)), [])

    def test_preheat_starts_early_when_cold(self):
        # low -1.9 -> 45 min pre-heat: 7:30 is inside the window, 7:10 is not.
        self.assertEqual(self.run_once(self.FRI_0730, 18.0, forecast(5.6, -1.9, self.TODAY)), ["on"])
        self.assertEqual(self.run_once(self.FRI_0710, 18.0, forecast(5.6, -1.9, self.TODAY)), [])

    def test_no_preheat_when_mild_overnight(self):
        self.assertEqual(self.run_once(self.FRI_0730, 18.0, forecast(9.0, 9.0, self.TODAY)), [])

    def test_preheat_tuesday_is_before_7(self):
        # 6:40 Tuesday, low -1.9 (45 min) -> window opens 6:15
        self.assertEqual(self.run_once(self.TUE_0640, 18.0, forecast(5.6, -1.9, datetime.date(2026, 11, 10))), ["on"])

    def test_no_heating_at_weekend(self):
        self.assertEqual(self.run_once(self.SAT_0930, 15.0, forecast(2.0, -4.0, datetime.date(2026, 11, 14))), [])

    def test_duty_cycle_still_forces_off(self):
        calls = self.run_once(self.FRI_0930, 20.0, forecast(5.6, -1.9, self.TODAY), heater_on=True, on_for=10)
        self.assertEqual(calls, ["off"])   # on_for becomes 11 > duty cycle of 10

    def test_duty_cycle_applies_during_preheat(self):
        calls = self.run_once(self.FRI_0730, 18.0, forecast(5.6, -1.9, self.TODAY), heater_on=True, on_for=10)
        self.assertEqual(calls, ["off"])

    def test_off_when_above_target(self):
        calls = self.run_once(self.FRI_0930, 24.5, forecast(5.6, -1.9, self.TODAY), heater_on=True)
        self.assertEqual(calls, ["off"])

    def test_fallback_when_no_forecast(self):
        # November (winter): month-based on_below is 22, so 20 degrees heats.
        self.assertEqual(self.run_once(self.FRI_0930, 20.0, None), ["on"])

    def test_fallback_when_forecast_is_stale(self):
        stale = forecast(18.0, 9.0, datetime.date(2026, 11, 11))      # two days old
        self.assertEqual(self.run_once(self.FRI_0930, 20.0, stale), ["on"])

    def test_yesterdays_forecast_stands_in_for_todays(self):
        warm = forecast(18.0, 9.0, datetime.date(2026, 11, 12))
        self.assertEqual(self.run_once(self.FRI_0930, 20.0, warm), [])
        cold = forecast(1.0, -3.0, datetime.date(2026, 11, 12))      # on below 23
        self.assertEqual(self.run_once(self.FRI_0930, 22.5, cold), ["on"])
        self.assertEqual(self.run_once(self.FRI_0730, 18.0, cold), ["on"])   # pre-heat too

    def test_status_names_yesterdays_forecast(self):
        s = self.make(forecast(18.0, 9.0, datetime.date(2026, 11, 12)))
        self.tick(s, self.FRI_0930, 17.0)
        self.assertEqual(s.heater_status()['text'],
                         "Heater off: yesterday's forecast is warm, so no scheduled heating.")

    def test_fallback_has_no_preheat(self):
        self.assertEqual(self.run_once(self.FRI_0730, 18.0, None), [])


    def test_no_heating_on_holiday(self):
        self.holidays = {self.TODAY}
        fc = forecast(2.0, -4.0, self.TODAY)
        self.assertEqual(self.run_once(self.FRI_0930, 15.0, fc), [])
        self.assertEqual(self.run_once(self.FRI_0730, 15.0, fc), [])    # nor pre-heat

    def test_holiday_added_during_a_run_switches_heater_off(self):
        s = self.make(forecast(5.6, -1.9, self.TODAY))
        self.assertEqual(self.tick(s, self.FRI_0930, 20.0), ["on"])
        self.holidays = {self.TODAY}
        self.assertEqual(self.tick(s, datetime.datetime(2026, 11, 13, 9, 31), 20.0), ["off"])

    def test_manual_use_still_works_on_holiday(self):
        self.holidays = {self.TODAY}
        s = self.make(forecast(5.6, -1.9, self.TODAY), heater_on=True)
        self.assertEqual(self.tick(s, self.FRI_0930, 20.0), [])
        self.assertIsNotNone(s._manual_started)

    def test_stop_heating_switches_off_and_blocks_control_until_resumed(self):
        s = self.make(forecast(5.6, -1.9, self.TODAY), heater_on=True)
        s._kasa.switch_off = lambda: s._kasa.calls.append("off") or True
        self.assertTrue(s.stop_heating())
        self.assertEqual(self.tick(s, self.FRI_0930, 15.0), [])
        s.resume_heating()
        s._kasa._on = False
        self.assertEqual(self.tick(s, self.FRI_0930, 15.0), ["on"])

    def test_stop_heating_reports_failure(self):
        s = self.make(None)

        def unreachable():
            raise OSError("no route")
        s._kasa.switch_off = unreachable
        self.assertFalse(s.stop_heating())

    # ---- forecast retries ----

    def test_forecast_retried_only_when_missing_for_today(self):
        fetched = []
        orig = sched.weather_helper.get_today_forecast
        self.addCleanup(setattr, sched.weather_helper, 'get_today_forecast', orig)
        sched.weather_helper.get_today_forecast = lambda: fetched.append(1) or forecast(11.3, 3.3, self.TODAY)
        orig_date = sched.datetime
        self.addCleanup(setattr, sched, 'datetime', orig_date)

        class Today(datetime.date):
            @classmethod
            def today(cls):
                return HeaterScenarioTestCase.TODAY

        fake = FakeDatetimeModule(self.FRI_0930)
        fake.date = Today
        sched.datetime = fake
        s = self.make(forecast(10.0, 2.0, datetime.date(2026, 11, 12)))   # yesterday's
        s._retry_weather_forecast()
        self.assertEqual(len(fetched), 1)
        self.assertEqual(s._today_forecast['high_c'], 11.3)
        s._retry_weather_forecast()                   # now current: no fetch
        self.assertEqual(len(fetched), 1)

    # ---- status message ----

    def status(self, s):
        return s.heater_status()['text']

    def test_status_before_first_check(self):
        self.assertIn('Waiting', self.status(self.make(None)))

    def test_status_follows_duty_cycle(self):
        s = self.make(forecast(5.6, -1.9, self.TODAY), heater_on=True, on_for=9)
        at = lambda m: datetime.datetime(2026, 11, 13, 9, m)
        self.tick(s, at(30), 20.0)
        self.assertEqual(self.status(s), 'Heater on: scheduled work hours. Goes off above 24.0 °C.')
        self.assertIs(s.heater_status()['on'], True)
        for minute in (31, 32):                       # forced off, then resting
            self.tick(s, at(minute), 20.0)
            self.assertIn('duty cycle rest', self.status(s))
            self.assertIs(s.heater_status()['on'], False)
        self.tick(s, at(33), 20.0)
        self.assertIn('Heater on', self.status(s))

    def test_status_warm_enough(self):
        s = self.make(forecast(5.6, -1.9, self.TODAY), heater_on=True, on_for=10)
        self.tick(s, self.FRI_0930, 24.5)
        self.assertEqual(self.status(s),
                         'Heater off: warm enough (scheduled work hours). Comes on below 22.0 °C.')

    def test_status_reasons_for_no_heating(self):
        for now, fc, text in (
                (self.SAT_0930, None, 'Heater off: weekend.'),
                (datetime.datetime(2026, 11, 13, 20, 0), None, 'Heater off: outside scheduled hours.'),
                (self.FRI_0930, forecast(18.0, 9.0, self.TODAY),
                 "Heater off: today's forecast is warm, so no scheduled heating.")):
            s = self.make(fc)
            self.tick(s, now, 17.0)
            self.assertEqual(self.status(s), text)
        self.holidays = {self.TODAY}
        s = self.make(None)
        self.tick(s, self.FRI_0930, 17.0)
        self.assertEqual(self.status(s), 'Heater off: on holiday.')

    def test_status_through_a_timed_session(self):
        s = self.timed(1)
        self.assertIn('requested', self.status(s))
        self.tick(s, self.sat(10, 1), 18.0)
        self.assertIn('Heater on: manual session until 11:00.', self.status(s))
        s._kasa._on = False
        self.tick(s, self.sat(10, 2), 18.0)
        self.assertIn('switched off at the plug', self.status(s))
        s = self.timed(1)
        self.tick(s, self.sat(10, 1), 18.0)
        self.tick(s, self.sat(11), 18.0)
        self.assertEqual(self.status(s), 'Heater off: manual session finished.')

    def test_status_session_started_by_hand(self):
        s = self.make(self.SAT_FC, heater_on=True)
        self.tick(s, self.sat(19), 20.0)
        self.assertIn('switched on by hand, until 21:00', self.status(s))

    def test_status_when_plug_is_missing(self):
        s = self.make(forecast(5.6, -1.9, self.TODAY))
        s._kasa.switch_on = lambda: False
        self.tick(s, self.FRI_0930, 18.0)
        self.assertIn("Can't find the heater plug", self.status(s))
        self.assertIsNone(s.heater_status()['on'])

    def test_status_goes_stale(self):
        s = self.make(None)
        self.tick(s, self.SAT_0930, 20.0)
        self.assertFalse(s.heater_status()['stale'])
        sched.datetime = FakeDatetimeModule(self.sat(9, 34))
        self.assertTrue(s.heater_status()['stale'])

    # ---- timed sessions (asked for in the web UI) ----

    def timed(self, hours, now=None, **kwargs):
        s = self.make(self.SAT_FC, **kwargs)
        sched.datetime = FakeDatetimeModule(now or self.sat(10))
        s.start_session(hours)
        return s

    def test_timed_session_heats_outside_window_and_on_holiday(self):
        self.holidays = {datetime.date(2026, 11, 14)}
        s = self.timed(3)
        self.assertEqual(self.tick(s, self.sat(10, 1), 18.0), ["on"])

    def test_timed_session_holds_temperature_instead_of_ending(self):
        s = self.timed(3)
        self.tick(s, self.sat(10, 1), 18.0)
        self.assertEqual(self.tick(s, self.sat(10, 2), 24.5), ["off"])
        self.assertEqual(self.tick(s, self.sat(10, 3), 20.0), [])
        self.assertEqual(self.tick(s, self.sat(10, 4), 20.0), ["on"])

    def test_timed_session_applies_duty_cycle(self):
        s = self.timed(3, heater_on=True, on_for=10)
        self.assertEqual(self.tick(s, self.sat(10, 1), 20.0), ["off"])
        self.assertEqual(self.tick(s, self.sat(10, 2), 20.0), [])
        self.assertEqual(self.tick(s, self.sat(10, 3), 20.0), ["on"])

    def test_timed_session_lasts_longer_than_manual_cap_then_switches_off(self):
        s = self.timed(3)
        self.tick(s, self.sat(10, 1), 18.0)
        s.heater_on_for = 0
        self.assertEqual(self.tick(s, self.sat(12, 59), 18.0), ["on"])
        self.assertEqual(self.tick(s, self.sat(13), 18.0), ["off"])
        self.assertIsNone(s.session_status()['until'])
        self.assertEqual(self.tick(s, self.sat(13, 1), 18.0), [])
        self.assertEqual(self.tick(s, self.sat(13, 2), 18.0), [])

    def test_timed_session_stop_switches_off(self):
        s = self.timed(3)
        self.tick(s, self.sat(10, 1), 18.0)
        s.stop_session()
        self.assertEqual(self.tick(s, self.sat(10, 2), 18.0), ["off"])
        self.assertEqual(self.tick(s, self.sat(10, 4), 18.0), [])

    def test_timed_session_ends_when_user_switches_off(self):
        for on_ticks in (1, 3):
            s = self.timed(3)
            for minute in range(1, 1 + on_ticks):
                self.tick(s, self.sat(10, minute), 18.0)
            s._kasa._on = False                       # user presses the switch
            self.assertEqual(self.tick(s, self.sat(10, 10), 18.0), [])
            self.assertEqual(self.tick(s, self.sat(10, 11), 18.0), [])
            self.assertIsNone(s.session_status()['until'])
            self.assertEqual(self.tick(s, self.sat(10, 12), 18.0), [])

    def test_timed_session_survives_one_missed_reading(self):
        s = self.timed(3)
        self.tick(s, self.sat(10, 1), 18.0)
        s._kasa._on = False                           # plug not found for one check
        self.tick(s, self.sat(10, 2), 18.0)
        s._kasa._on = True
        self.tick(s, self.sat(10, 3), 18.0)
        self.assertIsNotNone(s.session_status()['until'])

    def test_timed_session_continues_past_end_of_workday(self):
        fri = datetime.date(2026, 11, 13)
        s = self.make(forecast(5.6, -1.9, fri))
        sched.datetime = FakeDatetimeModule(datetime.datetime(2026, 11, 13, 16, 0))
        s.start_session(2)
        self.tick(s, datetime.datetime(2026, 11, 13, 16, 40), 18.0)
        s.heater_on_for = 0
        self.assertEqual(self.tick(s, datetime.datetime(2026, 11, 13, 17, 30), 18.0), ["on"])
        self.assertEqual(self.tick(s, datetime.datetime(2026, 11, 13, 18, 0), 18.0), ["off"])

    def test_timed_session_ending_in_window_leaves_normal_heating(self):
        s = self.make(forecast(5.6, -1.9, self.TODAY))
        sched.datetime = FakeDatetimeModule(datetime.datetime(2026, 11, 13, 8, 30))
        s.start_session(1)
        self.tick(s, self.FRI_0930 - datetime.timedelta(minutes=1), 18.0)
        self.assertEqual(self.tick(s, self.FRI_0930, 18.0), ["on"])

    def test_timed_session_is_saved_and_cleared(self):
        s = self.timed(1)
        self.tick(s, self.sat(11), 18.0)
        self.assertEqual(self.saved_sessions, [self.sat(11), None])

    def test_power_off_keeps_the_saved_session(self):
        s = self.timed(1)
        s._kasa.switch_off = lambda: True
        s.stop_heating()
        self.assertEqual(self.saved_sessions, [self.sat(11)])
        self.assertEqual(s._timed_until, self.sat(11))

    def test_timed_session_rejects_bad_hours(self):
        s = self.make(None)
        for hours in (0, -1, 13, None, "2", True, float("nan")):
            with self.assertRaises(ValueError):
                s.start_session(hours)

    # ---- keeping the heater off ----

    def blocked(self, hours, now, **kwargs):
        s = self.make(forecast(5.6, -1.9, now.date()), **kwargs)
        sched.datetime = FakeDatetimeModule(now)
        s.start_block(hours)
        return s

    def test_block_keeps_heater_off_in_work_hours_then_lets_go(self):
        s = self.blocked(2, self.FRI_0930 - datetime.timedelta(minutes=1), heater_on=True)
        self.assertEqual(self.tick(s, self.FRI_0930, 18.0), ["off"])
        self.assertEqual(self.status(s), 'Heater off: kept off until 11:29.')
        self.assertEqual(s.session_status()['block_until'], int(datetime.datetime(2026, 11, 13, 11, 29).timestamp()))
        self.assertEqual(self.tick(s, datetime.datetime(2026, 11, 13, 11, 28), 18.0), ["off"])
        self.assertEqual(self.tick(s, datetime.datetime(2026, 11, 13, 11, 29), 18.0), ["on"])
        self.assertIsNone(s.session_status()['block_until'])
        self.assertEqual(self.saved_blocks, [datetime.datetime(2026, 11, 13, 11, 29), None])

    def test_block_switches_off_a_heater_turned_on_by_hand(self):
        s = self.blocked(3, self.sat(10), heater_on=True)
        self.assertEqual(self.tick(s, self.sat(10, 1), 18.0), ["off"])
        self.assertIsNone(s._manual_started)

    def test_block_and_timed_session_replace_each_other(self):
        s = self.timed(3)
        s.start_block(2)
        self.assertIsNone(s.session_status()['until'])
        self.assertEqual(self.tick(s, self.sat(10, 1), 18.0), ["off"])
        s.start_session(1)
        self.assertIsNone(s.session_status()['block_until'])
        s.heater_off_for = 5
        self.assertEqual(self.tick(s, self.sat(10, 5), 18.0), ["on"])

    def test_stopping_a_block_lets_the_schedule_heat(self):
        s = self.blocked(3, self.FRI_0930)
        self.tick(s, self.FRI_0930, 18.0)
        s.stop_block()
        self.assertIn('Heating allowed', self.status(s))
        s.heater_off_for = 5
        self.assertEqual(self.tick(s, self.FRI_0930 + datetime.timedelta(minutes=1), 18.0), ["on"])

    def test_block_rejects_bad_hours(self):
        s = self.make(None)
        for hours in (0, -1, 25, None, "2", True, float("nan")):
            with self.assertRaises(ValueError):
                s.start_block(hours)

    # ---- manual sessions (heater switched on by hand outside the heating window) ----

    def sat(self, h, m=0):
        return datetime.datetime(2026, 11, 14, h, m)

    SAT_FC = forecast(5.6, -1.9, datetime.date(2026, 11, 14))

    def test_manual_session_starts_when_user_switches_on_outside_window(self):
        s = self.make(self.SAT_FC, heater_on=True)
        self.assertEqual(self.tick(s, self.sat(19), 20.0), [])
        self.assertIsNotNone(s._manual_started)

    def test_manual_session_applies_duty_cycle(self):
        s = self.make(self.SAT_FC, heater_on=True, on_for=10)
        self.assertEqual(self.tick(s, self.sat(19), 20.0), ["off"])
        self.assertIsNotNone(s._manual_started)      # still a session
        self.assertTrue(s._manual_resting)

    def test_manual_session_resumes_after_rest(self):
        s = self.make(self.SAT_FC, heater_on=True, on_for=10)
        self.tick(s, self.sat(19), 20.0)              # forced off
        s._kasa.calls = []
        self.assertEqual(self.tick(s, self.sat(19, 1), 20.0), [])       # resting
        self.assertEqual(self.tick(s, self.sat(19, 2), 20.0), ["on"])   # rest over
        self.assertFalse(s._manual_resting)

    def test_manual_session_does_not_resume_if_room_warm_enough(self):
        s = self.make(self.SAT_FC, heater_on=True, on_for=10)
        self.tick(s, self.sat(19), 20.0)
        self.tick(s, self.sat(19, 1), 22.5)
        self.assertEqual(self.tick(s, self.sat(19, 2), 22.5), [])       # 22.5 >= on_below 22

    def test_manual_session_ignores_warm_forecast(self):
        warm = forecast(18.0, 9.0, datetime.date(2026, 11, 14))
        s = self.make(warm, heater_on=True, on_for=10)
        self.tick(s, self.sat(19), 20.0)
        self.tick(s, self.sat(19, 1), 20.0)
        self.assertEqual(self.tick(s, self.sat(19, 2), 20.0), ["on"])

    def test_manual_session_ends_on_temperature(self):
        s = self.make(self.SAT_FC, heater_on=True)
        self.tick(s, self.sat(19), 20.0)
        self.assertEqual(self.tick(s, self.sat(19, 1), 24.5), ["off"])
        self.assertIsNone(s._manual_started)

    def test_manual_session_ends_when_user_switches_off(self):
        s = self.make(self.SAT_FC, heater_on=True)
        self.tick(s, self.sat(19), 20.0)
        s._kasa._on = False                           # user presses the switch
        self.assertEqual(self.tick(s, self.sat(19, 1), 20.0), [])
        self.assertIsNone(s._manual_started)

    def test_manual_session_two_hour_cap(self):
        s = self.make(self.SAT_FC, heater_on=True)
        self.tick(s, self.sat(19), 20.0)
        s.heater_on_for = 0
        self.assertEqual(self.tick(s, self.sat(20, 59), 20.0), [])      # 1h59
        s.heater_on_for = 0
        self.assertEqual(self.tick(s, self.sat(21, 0), 20.0), ["off"])  # 2h00
        self.assertIsNone(s._manual_started)

    def test_manual_session_ends_when_heating_window_opens(self):
        fri = datetime.date(2026, 11, 13)
        s = self.make(forecast(5.6, -1.9, fri), heater_on=True)
        self.tick(s, datetime.datetime(2026, 11, 13, 7, 10), 20.0)      # before pre-heat window
        self.assertIsNotNone(s._manual_started)
        self.tick(s, datetime.datetime(2026, 11, 13, 7, 20), 20.0)      # inside pre-heat window
        self.assertIsNone(s._manual_started)

    def test_end_of_workday_run_is_not_a_manual_session(self):
        # The scheduler starts the heater at 16:30; at 16:46 the window has closed and the
        # heater is still on. That is the scheduler's own run, not a manual session.
        fri = datetime.date(2026, 11, 13)
        s = self.make(forecast(5.6, -1.9, fri), heater_on=False)
        self.assertEqual(self.tick(s, datetime.datetime(2026, 11, 13, 16, 30), 20.0), ["on"])
        self.assertTrue(s._kasa.is_on())
        self.assertEqual(self.tick(s, datetime.datetime(2026, 11, 13, 16, 31), 20.0), ["on"])
        self.assertEqual(self.tick(s, datetime.datetime(2026, 11, 13, 16, 46), 20.0), [])
        self.assertIsNone(s._manual_started)
        # and it still ends by temperature only, as before
        self.assertEqual(self.tick(s, datetime.datetime(2026, 11, 13, 17, 30), 24.5), ["off"])

    def test_end_of_workday_run_is_not_a_manual_session_after_duty_cycle(self):
        fri = datetime.date(2026, 11, 13)
        s = self.make(forecast(5.6, -1.9, fri), heater_on=False)
        self.tick(s, datetime.datetime(2026, 11, 13, 16, 30), 20.0)
        for minute in range(31, 46):
            self.tick(s, datetime.datetime(2026, 11, 13, 16, minute), 20.0)
        self.tick(s, datetime.datetime(2026, 11, 13, 16, 50), 20.0)
        self.assertIsNone(s._manual_started)


if __name__ == "__main__":
    unittest.main()
