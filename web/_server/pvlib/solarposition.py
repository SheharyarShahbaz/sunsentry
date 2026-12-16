"""Spencer (1971) equation of time and declination, matching pvlib.solarposition (BSD-3)."""
import numpy as np


def _day_angle(dayofyear, offset=1):
    return (2.0 * np.pi / 365.0) * (dayofyear - offset)


def equation_of_time_spencer71(dayofyear):
    a = _day_angle(dayofyear)
    return (1440.0 / 2 / np.pi) * (
        0.0000075 + 0.001868 * np.cos(a) - 0.032077 * np.sin(a) - 0.014615 * np.cos(2.0 * a) - 0.040849 * np.sin(2.0 * a)
    )


def declination_spencer71(dayofyear):
    a = _day_angle(dayofyear)
    return (
        0.006918 - 0.399912 * np.cos(a) + 0.070257 * np.sin(a) - 0.006758 * np.cos(2.0 * a)
        + 0.000907 * np.sin(2.0 * a) - 0.002697 * np.cos(3.0 * a) + 0.00148 * np.sin(3.0 * a)
    )
