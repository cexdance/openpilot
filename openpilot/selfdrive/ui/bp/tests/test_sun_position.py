import unittest
from datetime import datetime, UTC

from openpilot.selfdrive.ui.bp.mici.onroad.sun_position import angle_from_heading, sun_position


def at(*when) -> float:
  return datetime(*when, tzinfo=UTC).timestamp()


class TestSunPosition(unittest.TestCase):
  def test_new_york_solstice_noon(self):
    azimuth, elevation = sun_position(at(2024, 12, 21, 16, 54), 40.71, -74.0)
    self.assertAlmostEqual(azimuth, 180, delta=1)
    self.assertAlmostEqual(elevation, 90 - 40.71 - 23.44, delta=0.5)

  def test_overhead_at_equator_on_equinox(self):
    self.assertGreater(sun_position(at(2024, 3, 20, 12, 7), 0, 0)[1], 89)

  def test_rises_east_sets_west(self):
    self.assertTrue(45 < sun_position(at(2026, 12, 24, 13, 30), 40.71, -74.0)[0] < 135)
    self.assertTrue(225 < sun_position(at(2026, 12, 24, 21, 0), 40.71, -74.0)[0] < 315)
    self.assertLess(sun_position(at(2026, 12, 25, 2, 0), 40.71, -74.0)[1], 0)

  def test_angle_from_heading(self):
    for azimuth, heading, angle in ((180, 180, 0), (10, 350, 20), (350, 10, -20), (270, 180, 90)):
      self.assertEqual(angle_from_heading(azimuth, heading), angle)


if __name__ == "__main__":
  unittest.main()
