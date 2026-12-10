"""Relative humidity corrected from the sensor's temperature to the room's.

The BME280 sits above the Pi's CPU, so it is warmer than the room and reads a
lower relative humidity. The amount of water in the air is the same, so the
humidity at room temperature follows from the saturation vapour pressure at
each temperature (Magnus formula).
"""
import math


def saturation_vapour_pressure(celsius):
    """In hPa, over water."""
    return 6.112 * math.exp(17.62 * celsius / (243.12 + celsius))


def at_temperature(relative_humidity, sensor_celsius, room_celsius):
    """The sensor's relative humidity (%) restated at the room temperature, capped at 100."""
    corrected = relative_humidity * saturation_vapour_pressure(sensor_celsius) \
        / saturation_vapour_pressure(room_celsius)
    return min(corrected, 100.0)
