"""Where the sun is, from time and place. No drawing here."""
import math


def sun_position(unix_time: float, latitude: float, longitude: float) -> tuple[float, float]:
  """(azimuth clockwise from north, elevation) in degrees. The Astronomical Almanac's low-precision formula, good to well under a degree."""
  n = unix_time / 86400.0 - 10957.5  # days since J2000
  mean_long = math.radians((280.460 + 0.9856474 * n) % 360)
  anomaly = math.radians((357.528 + 0.9856003 * n) % 360)
  ecl_long = mean_long + math.radians(1.915 * math.sin(anomaly) + 0.020 * math.sin(2 * anomaly))
  obliquity = math.radians(23.439 - 4e-7 * n)
  right_asc = math.atan2(math.cos(obliquity) * math.sin(ecl_long), math.cos(ecl_long))
  decl = math.asin(math.sin(obliquity) * math.sin(ecl_long))
  sidereal = math.radians((280.46062 + 360.98564737 * n + longitude) % 360)
  hour_angle = sidereal - right_asc
  lat = math.radians(latitude)
  elevation = math.asin(math.sin(lat) * math.sin(decl) + math.cos(lat) * math.cos(decl) * math.cos(hour_angle))
  azimuth = math.atan2(-math.sin(hour_angle), math.tan(decl) * math.cos(lat) - math.sin(lat) * math.cos(hour_angle))
  return math.degrees(azimuth) % 360, math.degrees(elevation)


def angle_from_heading(azimuth: float, heading: float) -> float:
  """Degrees to the right of straight ahead, -180 to 180."""
  return (azimuth - heading + 180) % 360 - 180
