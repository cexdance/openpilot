import unittest
from datetime import datetime, UTC

from openpilot.selfdrive.ui.bp.mici.onroad.night_sky import POLARIS, horizontal, moon_position

NEW_YORK = (40.71, -74.0)


class TestNightSky(unittest.TestCase):
  def test_moon(self):
    # azimuth, elevation and percent lit from PyEphem
    for when, azimuth, elevation, lit in (((2024, 3, 25, 4), 158.3, 46.1, 100.0), ((2026, 12, 29, 4), 91.8, 5.6, 67.3), ((2028, 8, 10, 2), 82.2, 3.2, 80.8)):
      with self.subTest(when):
        moon = moon_position(datetime(*when, tzinfo=UTC).timestamp(), *NEW_YORK)
        self.assertAlmostEqual(moon.azimuth, azimuth, delta=0.6)
        self.assertAlmostEqual(moon.elevation, elevation, delta=0.4)
        self.assertAlmostEqual(moon.lit * 100, lit, delta=1.5)

  def test_evening_crescent_is_lit_on_the_sunset_side(self):
    moon = moon_position(datetime(2026, 12, 13, 22, 30, tzinfo=UTC).timestamp(), *NEW_YORK)
    self.assertLess(moon.lit, 0.5)
    self.assertTrue(0 < moon.lit_side < 180)  # to the right

  def test_polaris_stays_north_at_the_latitudes_height(self):
    for hour in range(0, 24, 3):
      azimuth, elevation = horizontal(*POLARIS, datetime(2026, 12, 29, hour, tzinfo=UTC).timestamp(), *NEW_YORK)
      self.assertLess(abs((azimuth + 180) % 360 - 180), 1.2)
      self.assertAlmostEqual(elevation, NEW_YORK[0], delta=1)


if __name__ == "__main__":
  unittest.main()
