import itertools

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from astral import Astral

from helper import colour_helper
from helper import heater_status
from helper import heating_rules
from helper import history
from helper import json_file
from helper import holiday_store
from helper import session_store
from helper import weather_helper
from helper.bank_holiday_helper import get_is_bank_holiday
from helper.enviro_helper import EnviroWrapper
from helper.kasa_helper import KasaWrapper
from helper.phillips_hue_wrapper import HueWrapper
import colorsys
import datetime
import logging
import os
import platform
import pprint
import threading
import time

import colour
import pytz

at_midnight = CronTrigger(hour=0)
on_the_hour = CronTrigger(minute=0)
on_the_minute = CronTrigger(minute="1-59", second=0)
every_second = CronTrigger(second="*")
before_morning = CronTrigger(hour=5, minute=59)
at_morning = CronTrigger(hour=6)
at_bedtime = CronTrigger(hour=23)
every_fifteen_minutes = CronTrigger(minute="*/15")
every_five_minutes = CronTrigger(minute="*/5")
every_even_minute = CronTrigger(minute="*/2")
every_odd_minute = CronTrigger(minute="1-59/2")
every_minute = CronTrigger(minute="*")
every_thirty_seconds = CronTrigger(second="*/30")
every_fifteen_seconds = CronTrigger(second="*/15")
every_six_hours = CronTrigger(hour="*/6", minute=0)
FORECAST_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'forecast.json')

# Retries while there is no forecast for today, off the six-hourly fetch times
forecast_retry_trigger = CronTrigger(minute="7-59/15")

heater_trigger = every_minute

# A "manual session" is the heater being switched on by hand outside the heating
# window. The scheduler then applies the duty cycle to it, up to this long.
MANUAL_SESSION_MAX = datetime.timedelta(hours=2)

# A "timed session" is asked for in the web UI, for a chosen number of hours
TIMED_SESSION_MAX_HOURS = 12

# A "block" keeps the heater off for a chosen number of hours, whatever the
# schedule says, e.g. while nobody is in. It replaces a timed session.
BLOCK_MAX_HOURS = 24

# The web UI warns if the last heater check is older than this
STATUS_STALE_AFTER = datetime.timedelta(minutes=3)

lights_trigger = every_minute
# Half a minute away from the heater job, as recording noise takes a moment
ambient_trigger = CronTrigger(second=30)

tz = pytz.timezone("Europe/London")
is_linux = platform.platform().startswith('Linux')


def _check_hours(hours, most):
    if isinstance(hours, bool) or not isinstance(hours, (int, float)) or not 0 < hours <= most:
        raise ValueError('Choose up to {} hours'.format(most))


def _get_cron_trigger_for_datetime(dt):
    return CronTrigger(year=dt.year, month=dt.month, day=dt.day, hour=dt.hour, minute=dt.minute, second=dt.second)


class MuteFilter(object):
    def filter(self, record):
        return False


class MyScheduler:
    # Manual-session state (see _update_manual_session)
    _manual_started = None      # when the current manual session began, else None
    _manual_resting = False     # True while the scheduler has forced a duty-cycle rest
    _scheduler_on = False       # True if the scheduler itself last switched the heater on

    # Timed-session state (see _update_timed_session)
    _timed_until = None         # when the timed session ends, else None
    _timed_stopped = False      # True when it has been stopped but the heater not yet dealt with
    _timed_expect_on = False    # True while the session believes the heater is on
    _timed_off_ticks = 0        # minutes running that it has unexpectedly been off

    _block_until = None         # when the heater block ends, else None
    _on_below = None            # the latest target, for the web UI

    # What the web UI says is happening (see heater_status)
    _status = None              # {'on', 'text', 'at'}
    _duty_resting = False       # True after the duty cycle forced the heater off

    # Set while the Pi is restarting or shutting down (see stop_heating)
    _powering_off = False
    _heater_lock = threading.Lock()

    def __init__(self):
        self._scheduler = BlockingScheduler()
        self._hue = HueWrapper()
        self._enviro = EnviroWrapper()
        self._kasa = KasaWrapper()
        self._bright = 0
        # The last forecast fetched, kept over restarts (see heating_rules.choose_forecast)
        saved = json_file.read(FORECAST_PATH)
        self._today_forecast = saved if isinstance(saved, dict) else None
        self._timed_until = session_store.load(
            datetime.datetime.now(), datetime.timedelta(hours=TIMED_SESSION_MAX_HOURS))
        self._block_until = session_store.load_block(
            datetime.datetime.now(), datetime.timedelta(hours=BLOCK_MAX_HOURS))
        self._init()

        self.heater_on_for = 0
        self.heater_off_for = 0

        self.switch_on = False

    def _init(self):
        logging.basicConfig(level=logging.INFO)
        logging.getLogger("apscheduler.scheduler").addFilter(MuteFilter())

        self._hue.connect()

        self._scheduler.add_job(func=self._get_sunset_sunrise, trigger=at_midnight)
        self._scheduler.add_job(func=self._get_sunset_sunrise)
        self._scheduler.add_job(func=self._update_weather_forecast)
        self._scheduler.add_job(func=self._update_weather_forecast, trigger=every_six_hours)
        self._scheduler.add_job(func=self._retry_weather_forecast, trigger=forecast_retry_trigger)

        self._scheduler.add_job(self._manage_heater)
        self._scheduler.add_job(self._manage_lights)
        self._scheduler.add_job(self._manage_heater, trigger=heater_trigger)
        self._scheduler.add_job(self._manage_lights, trigger=lights_trigger)
        self._scheduler.add_job(self._record_ambient)
        self._scheduler.add_job(self._record_ambient, trigger=ambient_trigger)

    def _update_weather_forecast(self):
        forecast = weather_helper.get_today_forecast()
        if forecast:
            self._today_forecast = forecast
            json_file.write(FORECAST_PATH, forecast)
            logging.info('forecast: {}'.format(forecast))
        else:
            logging.warning('Unable to update weather forecast')

    def _retry_weather_forecast(self):
        """Fetch again if there is no forecast for today, e.g. when the weather
        service was down at the last six-hourly fetch."""
        if heating_rules.plan_for(self._today_forecast, datetime.date.today()) is None:
            logging.info('No forecast for today yet, trying again')
            self._update_weather_forecast()

    def start(self):
        self._scheduler.print_jobs()
        self._scheduler.start()

    def stop(self):
        self._scheduler.shutdown()
        # if self._hue:
        #     self._hue.off()

    def _record_ambient(self):
        self._enviro.record_ambient()
        history.save()

    def _manage_lights(self):
        if self._hue.is_on:
            self._hue.do_whatever()

    def stop_heating(self):
        """Switch the heater off and stop controlling it, ahead of a restart or
        shutdown. Returns False if the heater could not be switched off."""
        with self._heater_lock:
            self._powering_off = True
            try:
                switched_off = bool(self._kasa.switch_off())
            except Exception as exc:
                logging.warning('Unable to switch the heater off: {}'.format(exc))
                switched_off = False
            if switched_off:
                self._set_status(False, 'Heater off: the Pi is restarting or shutting down.')
            return switched_off

    def resume_heating(self):
        self._powering_off = False

    def start_session(self, hours):
        """Heat for the given number of hours from now, replacing any timed
        session already running. Takes effect at the next heater check."""
        _check_hours(hours, TIMED_SESSION_MAX_HOURS)
        with self._heater_lock:
            self._end_block('manual session started')
            self._timed_until = datetime.datetime.now() + datetime.timedelta(hours=hours)
            self._timed_stopped = False
            self._timed_expect_on = False
            self._timed_off_ticks = 0
            session_store.save(self._timed_until)
            self._set_status(None, 'Manual session requested. The heater updates within a minute.')
            logging.info('Timed session until {}'.format(self._timed_until))

    def stop_session(self):
        with self._heater_lock:
            if self._timed_until is not None:
                self._timed_stopped = True
                self._end_timed_session('stopped')
                self._set_status(None, 'Stopping the manual session. The heater updates within a minute.')

    def start_block(self, hours):
        """Keep the heater off for the given number of hours from now, ending any
        timed session. Takes effect at the next heater check."""
        _check_hours(hours, BLOCK_MAX_HOURS)
        with self._heater_lock:
            if self._timed_until is not None:
                self._end_timed_session('heater kept off')
            self._block_until = datetime.datetime.now() + datetime.timedelta(hours=hours)
            session_store.save_block(self._block_until)
            self._set_status(None, 'Keeping the heater off. The heater updates within a minute.')
            logging.info('Heater kept off until {}'.format(self._block_until))

    def stop_block(self):
        with self._heater_lock:
            if self._block_until is not None:
                self._end_block('stopped')
                self._set_status(None, 'Heating allowed again. The heater updates within a minute.')

    def _end_block(self, reason):
        if self._block_until is not None:
            logging.info('Heater block ended: {}'.format(reason))
            self._block_until = None
            session_store.save_block(None)

    def today_forecast(self):
        """The latest forecast (it may be out of date), or None."""
        return self._today_forecast

    def session_status(self):
        """For the web UI. Does not wait for a heater check in progress."""
        now = datetime.datetime.now()

        def ahead(until):
            return None if until is None or until <= now else int(until.timestamp())
        return {'until': ahead(self._timed_until), 'block_until': ahead(self._block_until),
                'on_below': self._on_below}

    def _set_status(self, on, text):
        self._status = {'on': on, 'text': text, 'at': datetime.datetime.now()}

    def heater_status(self):
        """For the web UI. 'on' is None when not known; 'stale' means the heater
        checks (one a minute) seem to have stopped."""
        status = self._status
        if status is None:
            return {'on': None, 'text': 'Waiting for the first heater check.', 'at': None, 'stale': False}
        age = datetime.datetime.now() - status['at']
        return {'on': status['on'], 'text': status['text'], 'at': int(status['at'].timestamp()),
                'stale': age > STATUS_STALE_AFTER}

    def _manage_heater(self):
        with self._heater_lock:
            if self._powering_off:
                logging.info('Powering off, leaving the heater alone')
                return
            self._control_heater()

    def _control_heater(self):
        now = datetime.datetime.now()
        weekday = now.weekday()
        hour = now.hour
        mins = now.minute
        month = now.month

        logging.info('month: {}'.format(month))
        logging.info('weekday: {}'.format(weekday))
        logging.info('hour: {}'.format(hour))
        logging.info('mins: {}'.format(mins))

        monday = 0
        tuesday = 1
        wednesday = 2
        thursday = 3
        friday = 4

        is_monday_or_tuesday = weekday == monday or weekday == tuesday

        on_holiday = holiday_store.is_holiday(now)
        logging.info('on_holiday: {}'.format(on_holiday))

        is_spring = 3 <= month <= 5
        is_summer = 6 <= month <= 8
        is_autumn = 9 <= month <= 10
        is_winter = month >= 11 or month <= 2
        is_very_winter = month == 12 or month == 1

        is_bank_holiday = get_is_bank_holiday(now)
        logging.info('is_bank_holiday: {}'.format(is_bank_holiday))


        logging.info('is_spring: {}'.format(is_spring))
        logging.info('is_summer: {}'.format(is_summer))
        logging.info('is_autumn: {}'.format(is_autumn))
        logging.info('is_winter: {}'.format(is_winter))
        logging.info('is_very_winter: {}'.format(is_very_winter))

        # Mon to Fri 8:00 to 16:45
        # in mon/tue 7:00

        in_work_hours = not on_holiday \
                        and not is_bank_holiday \
                        and monday <= weekday <= friday \
                        and (8 <= hour or is_monday_or_tuesday and hour == 7) \
                        and (hour < 16 or hour == 16 and mins <= 45)

        is_morning = 0 <= hour <= 12
        is_early_morning = 0 <= hour <= 10

        logging.info('weekday: {} hour: {}'.format(weekday, hour))
        logging.info('in_work_hours: {}'.format(in_work_hours))

        temperature = self._enviro.get_temperature()
        logging.info('temperature: {}'.format(temperature))

        duty_cycle = 10
        if is_spring:
            duty_cycle = 20

        if is_spring:
            on_below = 20.0
            off_above = 22.0
        elif is_summer:
            on_below = 10.0
            off_above = 15.0
        elif is_autumn:
            on_below = 20.0
            off_above = 22.0
        elif is_winter:
            on_below = 22.0
            off_above = 24.0
        else:
            on_below = 10.0
            off_above = 15.0

        if is_very_winter:
            if is_early_morning:
                off_above += 1
            if is_morning:
                off_above += 1

        # The month-based values above are the fallback. When there is a usable
        # forecast for today, the forecast decides whether to heat, the targets,
        # and how early to start before work.
        forecast, forecast_day = heating_rules.choose_forecast(self._today_forecast, now.date())
        plan = heating_rules.plan_for(forecast) if forecast else None
        if plan:
            if forecast_day == 'yesterday':
                logging.warning("No forecast for today, using yesterday's")
            logging.info('forecast plan: {}'.format(plan))
            forecast_allows_heat = plan['heat']
            preheat_minutes = plan['preheat_minutes']
            if plan['heat']:
                on_below = plan['on_below']
                off_above = plan['off_above']
        else:
            logging.warning('No usable forecast for today or yesterday, using month-based fallback rules')
            forecast_allows_heat = True
            preheat_minutes = 0

        on_below, off_above = heating_rules.afternoon_targets(on_below, off_above, hour)

        is_workday = not on_holiday and not is_bank_holiday and monday <= weekday <= friday
        work_start = now.replace(hour=7 if is_monday_or_tuesday else 8, minute=0, second=0, microsecond=0)
        in_preheat = (is_workday and preheat_minutes > 0 and
                      work_start - datetime.timedelta(minutes=preheat_minutes) <= now < work_start)
        heating_window = in_work_hours or in_preheat
        logging.info('in_preheat: {} ({} min)'.format(in_preheat, preheat_minutes))
        logging.info('heating_window: {}'.format(heating_window))

        logging.info('on_below: {}'.format(on_below))
        logging.info('off_above: {}'.format(off_above))

        is_on = self._kasa.is_on()
        logging.info('is_on: {0}'.format(is_on))
        if is_on:
            self.heater_on_for += 1
            self.heater_off_for = 0
        else:
            self.heater_on_for = 0
            self.heater_off_for += 1

        logging.info('heater_on_for: {0}'.format(self.heater_on_for))
        logging.info('heater_off_for: {0}'.format(self.heater_off_for))

        logging.info('forecast allows heat: {}'.format(forecast_allows_heat))

        self._on_below = on_below
        if self._block_until is not None and now >= self._block_until:
            self._end_block('time is up')
        blocked = self._block_until is not None
        timed_active, timed_force_off = False, False
        manual_active, manual_force_off = False, False
        if blocked:
            # Nothing else gets a say while the heater is kept off.
            self._end_manual_session('heater kept off')
        else:
            timed_active, timed_force_off = self._update_timed_session(now, is_on, heating_window)
            if timed_active or timed_force_off:
                # The timed session replaces any session started by hand.
                self._end_manual_session('timed session')
            else:
                manual_active, manual_force_off = self._update_manual_session(
                    now, is_on, heating_window, temperature, off_above)

        # A holiday added while the scheduler's own run is on stops that run.
        holiday_stop = on_holiday and is_on and self._scheduler_on \
            and not manual_active and not timed_active

        # In either kind of session the user asked for heat, so the forecast gate does not apply.
        controlling = (heating_window or manual_active or timed_active) and not blocked
        cooler_thx = blocked or temperature > off_above \
            or (controlling and self.heater_on_for > duty_cycle) \
            or manual_force_off or timed_force_off or holiday_stop
        warmer_plz = not blocked and (
            (heating_window and temperature < on_below and forecast_allows_heat)
            or ((manual_active or timed_active) and temperature < on_below))
        # Wait a minute before overriding what may be someone switching the heater off.
        if timed_active and self._timed_off_ticks:
            warmer_plz = False

        if cooler_thx:
            logging.info('cooler_thx')
            self.switch_on = False
        elif warmer_plz:
            logging.info('warmer_plz')
            if self.heater_off_for > 1:
                logging.info('Duty cycle on')
                self.switch_on = True

        logging.info('switch_on: {0}'.format(self.switch_on))

        heater_on = is_on
        plug_missing = False
        if cooler_thx and controlling and self.heater_on_for > duty_cycle and temperature <= off_above:
            self._duty_resting = True
        elif not controlling or temperature > off_above or self.heater_off_for > 1:
            self._duty_resting = False

        if warmer_plz and self.switch_on:
            logging.info('Switching heater on')
            plug_missing = self._kasa.switch_on() is False
            heater_on = True
            self._scheduler_on = True
            self._manual_resting = False
            self._timed_expect_on = True
        elif cooler_thx:
            logging.info('Switching heater off')
            plug_missing = self._kasa.switch_off() is False
            heater_on = False
            self._scheduler_on = False
            self._timed_expect_on = False
            # A duty-cycle rest inside a manual session is expected to be followed by
            # the heater being off, which must not look like the user switching it off.
            self._manual_resting = manual_active and not manual_force_off and temperature <= off_above

        if on_holiday:
            day_off = 'holiday'
        elif is_bank_holiday:
            day_off = 'bank holiday'
        elif weekday > friday:
            day_off = 'weekend'
        else:
            day_off = None
        self._set_status(None if plug_missing else heater_on, heater_status.describe(
            heater_on, temperature, on_below, off_above,
            blocked_until=self._block_until,
            timed_until=self._timed_until if timed_active else None,
            manual_until=self._manual_started + MANUAL_SESSION_MAX if manual_active else None,
            scheduled='preheat' if in_preheat else 'work' if in_work_hours else None,
            forecast_allows_heat=forecast_allows_heat,
            forecast_day=forecast_day,
            switched_off_by_hand=timed_active and self._timed_off_ticks > 0,
            duty_rest=self._duty_resting,
            ended='timed' if timed_force_off else 'manual_limit' if manual_force_off else None,
            day_off=day_off,
            plug_missing=plug_missing))

    def _update_timed_session(self, now, is_on, heating_window):
        """Track a timed session. Returns (active, force_off).

        Unlike a session started by hand it keeps holding the temperature until
        its time is up, including outside the heating window and on holidays. It
        also ends if it is stopped, or the heater is found switched off two checks
        running when the session left it on. When it ends the heater is switched
        off, unless the heating window is open (the normal logic takes over).
        """
        if self._timed_stopped:
            self._timed_stopped = False
            return False, not heating_window
        if self._timed_until is None:
            return False, False
        if now >= self._timed_until:
            self._end_timed_session('time is up')
            return False, not heating_window
        if is_on:
            self._timed_expect_on = True
            self._timed_off_ticks = 0
        elif self._timed_expect_on:
            self._timed_off_ticks += 1
            self.switch_on = False
            if self._timed_off_ticks >= 2:
                self._end_timed_session('heater switched off by user')
                return False, False
        return True, False

    def _end_timed_session(self, reason):
        logging.info('Timed session ended: {}'.format(reason))
        self._timed_until = None
        session_store.save(None)

    def _update_manual_session(self, now, is_on, heating_window, temperature, off_above):
        """Track a manual session. Returns (active, force_off).

        A session starts when the heater is on outside the heating window and the
        scheduler did not switch it on (so a run the scheduler started that is still
        going when work ends is NOT a manual session). It ends when the room passes
        off_above, the user switches the heater off, MANUAL_SESSION_MAX passes, or the
        heating window opens (the normal logic takes over).
        """
        if not is_on:
            self._scheduler_on = False

        if heating_window:
            self._end_manual_session('heating window is open')
            return False, False

        if self._manual_started is None:
            if is_on and not self._scheduler_on:
                self._manual_started = now
                self._manual_resting = False
                logging.info('Manual session started')
                return True, False
            return False, False

        if now - self._manual_started >= MANUAL_SESSION_MAX:
            self._end_manual_session('time cap reached')
            return False, True
        if temperature > off_above:
            self._end_manual_session('target temperature reached')
            return False, False
        if not is_on and not self._manual_resting:
            self._end_manual_session('heater switched off by user')
            return False, False
        return True, False

    def _end_manual_session(self, reason):
        if self._manual_started is not None:
            logging.info('Manual session ended: {}'.format(reason))
        self._manual_started = None
        self._manual_resting = False

    def _get_sunset_sunrise(self):
        a = Astral()
        leeds = a['Leeds']
        today = datetime.date.today()
        self._today_sun_data = leeds.sun(date=today, local=True)
        self.timezone = leeds.timezone
        logging.info(pprint.pformat(self._today_sun_data))

        self.dawn = self._today_sun_data['dawn']
        self.sunrise = self._today_sun_data['sunrise']
        self.sunset = self._today_sun_data['sunset']
        self.dusk = self._today_sun_data['dusk']

        at_dawn = _get_cron_trigger_for_datetime(self.dawn)
        at_sunrise = _get_cron_trigger_for_datetime(self.sunrise)
        at_sunset = _get_cron_trigger_for_datetime(self.sunset)
        at_dusk = _get_cron_trigger_for_datetime(self.dusk)

        during_sunrise = IntervalTrigger(seconds=5, start_date=self.dawn, end_date=self.sunrise)
        during_sunset = IntervalTrigger(seconds=5, start_date=self.sunset, end_date=self.dusk)

        self._scheduler.add_job(func=self._at_dawn, trigger=at_dawn)
        self._scheduler.add_job(func=self._during_sunrise, trigger=during_sunrise)
        self._scheduler.add_job(func=self._at_sunrise, trigger=at_sunrise)

        self._scheduler.add_job(func=self._at_sunset, trigger=at_sunset)
        self._scheduler.add_job(func=self._during_sunset, trigger=during_sunset)
        self._scheduler.add_job(func=self._at_dusk, trigger=at_dusk)

        now = datetime.datetime.now(tz)
        if now <= self.dawn:
            day_factor = 0.0
        elif self.dawn < now <= self.sunrise:
            day_factor = colour_helper.get_day_factor(self.dawn, now, self.sunrise, True)
        elif self.sunrise < now <= self.sunset:
            day_factor = 1.0
        elif self.sunset < now <= self.dusk:
            day_factor = colour_helper.get_day_factor(self.sunset, now, self.dusk, False)
        elif now < self.dusk:
            day_factor = 0.0
        else:
            day_factor = 0.25

        self._set_day_factor(day_factor)

    def _at_dawn(self):
        day_factor = 0.0
        self._set_day_factor(day_factor)
        logging.info('dawn')

    def _at_sunrise(self):
        day_factor = 1.0
        self._set_day_factor(day_factor)
        logging.info('sunrise')

    def _at_sunset(self):
        day_factor = 1.0
        self._set_day_factor(day_factor)
        logging.info('sunset')

    def _at_dusk(self):
        day_factor = 0.0
        self._set_day_factor(day_factor)
        logging.info('dusk')

    def _during_sunrise(self):
        day_factor = colour_helper.get_day_factor(self.dawn, datetime.datetime.now(tz), self.sunrise, True)
        self._set_day_factor(day_factor)

    def _during_sunset(self):
        day_factor = colour_helper.get_day_factor(self.sunset, datetime.datetime.now(tz), self.dusk, False)
        self._set_day_factor(day_factor)

    def _set_day_factor(self, day_factor):
        logging.info('day factor: {}'.format(day_factor))
        colour_helper.set_day_factor(day_factor)
