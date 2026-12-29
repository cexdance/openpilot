"""Where the moon and stars are, from time and place. No drawing here. Short formulas from the Astronomical Almanac: the moon
is good to about half a degree, the stars to better than that."""
import math
from typing import NamedTuple

import numpy as np

from openpilot.selfdrive.ui.bp.mici.onroad.sun_position import sun_position


class Moon(NamedTuple):
  azimuth: float  # degrees clockwise from north
  elevation: float  # degrees
  lit: float  # 0 new to 1 full
  lit_side: float  # degrees clockwise from straight up, toward the sun


def horizontal(right_asc, decl, unix_time: float, latitude: float, longitude: float):
  """(azimuth, elevation) in degrees, from degrees. Takes numbers or arrays."""
  days = unix_time / 86400.0 - 10957.5  # since J2000
  hour_angle = np.radians((280.46062 + 360.98564737 * days + longitude - np.asarray(right_asc)) % 360)
  dec, lat = np.radians(decl), math.radians(latitude)
  elevation = np.arcsin(np.sin(lat) * np.sin(dec) + np.cos(lat) * np.cos(dec) * np.cos(hour_angle))
  azimuth = np.arctan2(-np.sin(hour_angle) * np.cos(dec), np.sin(dec) * np.cos(lat) - np.cos(dec) * np.sin(lat) * np.cos(hour_angle))
  return np.degrees(azimuth) % 360, np.degrees(elevation)


def moon_position(unix_time: float, latitude: float, longitude: float) -> Moon:
  days = unix_time / 86400.0 - 10957.5
  t = days / 36525.0

  def wave(size, phase, rate):
    return size * math.sin(math.radians(phase + rate * t))

  ecl_long = (218.32 + 481267.881 * t + wave(6.29, 135.0, 477198.87) - wave(1.27, 259.3, -413335.36) + wave(0.66, 235.7, 890534.22)
              + wave(0.21, 269.9, 954397.74) - wave(0.19, 357.5, 35999.05) - wave(0.11, 186.5, 966404.03))
  ecl_lat = math.radians(wave(5.13, 93.3, 483202.02) + wave(0.28, 228.2, 960400.89) - wave(0.28, 318.3, 6003.15) - wave(0.17, 217.6, -407332.21))
  lam, tilt = math.radians(ecl_long), math.radians(23.439)
  right_asc = math.atan2(math.sin(lam) * math.cos(tilt) - math.tan(ecl_lat) * math.sin(tilt), math.cos(lam))
  decl = math.asin(math.sin(ecl_lat) * math.cos(tilt) + math.cos(ecl_lat) * math.sin(tilt) * math.sin(lam))
  azimuth, elevation = (float(v) for v in horizontal(math.degrees(right_asc), math.degrees(decl), unix_time, latitude, longitude))
  elevation -= 0.95 * math.cos(math.radians(elevation))  # the moon is near enough that standing on the surface matters

  sun_azimuth, sun_elevation = sun_position(unix_time, latitude, longitude)
  turn, sun_el, moon_el = (math.radians(v) for v in (sun_azimuth - azimuth, sun_elevation, elevation))
  apart = math.sin(sun_el) * math.sin(moon_el) + math.cos(sun_el) * math.cos(moon_el) * math.cos(turn)
  lit_side = math.atan2(math.sin(turn) * math.cos(sun_el), math.sin(sun_el) * math.cos(moon_el) - math.cos(sun_el) * math.sin(moon_el) * math.cos(turn))
  return Moon(azimuth, elevation, (1 - apart) / 2, math.degrees(lit_side) % 360)


POLARIS = (37.95, 89.26)  # right ascension, declination in degrees (J2000), as below

# the brightest stars seen from North America: right ascension, declination, magnitude
BRIGHT_STARS = (
  (101.29, -16.72, -1.5), (213.92, 19.18, -0.1), (279.23, 38.78, 0.0), (79.17, 46.00, 0.1), (114.83, 5.22, 0.4), (297.70, 8.87, 0.8),
  (68.98, 16.51, 0.9), (247.35, -26.43, 1.0), (201.30, -11.16, 1.0), (116.33, 28.03, 1.1), (344.41, -29.62, 1.2), (310.36, 45.28, 1.3),
  (152.09, 11.97, 1.4), (104.66, -28.97, 1.5), (113.65, 31.89, 1.6), (81.57, 28.61, 1.7), (51.08, 49.86, 1.8), (107.10, -26.39, 1.8),
  (89.88, 44.95, 1.9), (99.43, 16.40, 1.9), (31.79, 23.46, 2.0), (17.43, 35.62, 2.1), (2.10, 29.09, 2.1), (10.90, -17.99, 2.0),
  (222.68, 74.16, 2.1), (47.04, 40.96, 2.1), (263.73, 12.56, 2.1), (177.26, 14.57, 2.1), (305.56, 40.26, 2.2), (233.67, 26.71, 2.2),
  (269.15, 51.49, 2.2), (346.19, 15.21, 2.5), (345.94, 28.08, 2.4), (326.05, 9.88, 2.4), (319.64, 62.59, 2.5), (292.68, 27.96, 3.1),
)

# drawn in their true shape around their true place: (stars, lines between them)
CONSTELLATIONS = (
  # the Big Dipper: its last two stars point at Polaris
  (((206.89, 49.31, 1.9), (200.98, 54.93, 2.2), (193.51, 55.96, 1.8), (183.86, 57.03, 3.3), (178.46, 53.69, 2.4), (165.46, 56.38, 2.3),
    (165.93, 61.75, 1.8)), ((0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6), (6, 3))),
  # Cassiopeia
  (((2.29, 59.15, 2.3), (10.13, 56.54, 2.2), (14.18, 60.72, 2.2), (21.45, 60.24, 2.7), (28.60, 63.67, 3.4)), ((0, 1), (1, 2), (2, 3), (3, 4))),
  # Orion
  (((88.79, 7.41, 0.5), (81.28, 6.35, 1.6), (83.00, -0.30, 2.2), (84.05, -1.20, 1.7), (85.19, -1.94, 1.8), (78.63, -8.20, 0.1), (86.94, -9.67, 2.1)),
   ((0, 1), (1, 2), (2, 3), (3, 4), (4, 0), (2, 5), (4, 6))),
)


def faint_stars(count: int = 170) -> np.ndarray:
  """Made-up faint stars, spread evenly and fixed to the turning sky like the real ones."""
  rng = np.random.default_rng(7)
  return np.column_stack((rng.uniform(0, 360, count), np.degrees(np.arcsin(rng.uniform(-0.75, 1, count))), rng.uniform(3.4, 5.2, count)))
