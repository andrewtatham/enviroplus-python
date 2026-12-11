"""Words for what the heater is doing and why, shown in the web UI."""


def describe(on, temperature, on_below, off_above,
             blocked_until=None, timed_until=None, manual_until=None, scheduled=None, forecast_allows_heat=True, forecast_day='today',
             switched_off_by_hand=False, duty_rest=False, ended=None, day_off=None,
             plug_missing=False):
    """Describe the result of a heater check.

    blocked_until: end of a block keeping the heater off.
    timed_until / manual_until: end of the running timed or by-hand session.
    scheduled: None, 'work' or 'preheat' when scheduled heating applies.
    ended: None, 'timed' or 'manual_limit' for a session that has just ended.
    day_off: None, 'holiday', 'bank holiday' or 'weekend'.
    """
    if plug_missing:
        return "Can't find the heater plug, so the heater could not be switched."
    if blocked_until:
        return 'Heater off: kept off until {:%H:%M}.'.format(blocked_until)

    if timed_until:
        context = 'manual session until {:%H:%M}'.format(timed_until)
    elif manual_until:
        context = 'switched on by hand, until {:%H:%M} at the latest'.format(manual_until)
    else:
        context = {'work': 'scheduled work hours', 'preheat': 'warming up before work'}.get(scheduled)

    off_at = 'Goes off above {:.1f} °C.'.format(off_above)
    on_at = 'Comes on below {:.1f} °C.'.format(on_below)

    if on:
        return 'Heater on: {}. {}'.format(context or 'still running after scheduled heating', off_at)

    if ended == 'timed':
        return 'Heater off: manual session finished.'
    if ended == 'manual_limit':
        return 'Heater off: the session started by hand reached its time limit.'

    if not context:
        reason = {'holiday': 'on holiday', 'bank holiday': 'bank holiday',
                  'weekend': 'weekend'}.get(day_off, 'outside scheduled hours')
        return 'Heater off: {}.'.format(reason)

    if not (timed_until or manual_until) and not forecast_allows_heat:
        return "Heater off: {}'s forecast is warm, so no scheduled heating.".format(forecast_day or 'today')
    if switched_off_by_hand:
        return 'Heater off: switched off at the plug. The session ends if it stays off.'
    if temperature > off_above:
        return 'Heater off: warm enough ({}). {}'.format(context, on_at)
    if duty_rest:
        then = 'Back on in a couple of minutes.' if temperature < on_below else on_at
        return 'Heater off: duty cycle rest ({}). {}'.format(context, then)
    if temperature < on_below:
        return 'Heater off: coming on shortly ({}).'.format(context)
    return 'Heater off: reached target temperature ({}). {}'.format(context, on_at)
