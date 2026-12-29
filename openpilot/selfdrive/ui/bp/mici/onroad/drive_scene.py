"""The drawn driving scene: the Maverick on a flat road, shown in place of the camera when BluePilot's
"Minimal Driving View" is on. Lane lines, path and cars ahead come from the driving model and radar, so the scene shows only
what openpilot reports. It has its own chase camera, so it doesn't depend on calibration or on upstream's renderer."""
import math

import numpy as np
import pyray as rl

from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.bp.mici.onroad.model_renderer_bp import ModelRendererBP
from openpilot.selfdrive.ui.bp.mici.onroad.night_sky import BRIGHT_STARS, CONSTELLATIONS, POLARIS, Moon, faint_stars, horizontal, moon_position
from openpilot.selfdrive.ui.bp.mici.onroad.sun_position import angle_from_heading, sun_position
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.system.ui.lib.application import gui_app, FontWeight

ASSETS = "../../../bluepilot/assets/icons_mici/scene/"

# chase camera, in the model's frame: x forward and y right of the comma, in meters
TRUCK_REAR_X = -3.0
CAMERA_BACK = 12.0  # behind the truck's rear
TRUCK_WIDTH_M, TRUCK_WIDTH_PX = 1.95, 84
FOCAL = TRUCK_WIDTH_PX / TRUCK_WIDTH_M * CAMERA_BACK
HORIZON = 62  # px from the top
GROUND_AT_TRUCK = 178  # px from the top: where the truck's tires meet the road
CAMERA_HEIGHT = (GROUND_AT_TRUCK - HORIZON) * CAMERA_BACK / FOCAL

ROAD_END = 700.0  # m: the pavement is drawn this far, past what the model sees; lines and path are not

SUN_HALF_VIEW = 90.0  # the sky is drawn wide: the sun shows anywhere in the front half
SUN_TOP_ELEVATION = 60.0
SUN_UPDATE_TIME = 1.0  # s
HEADING_SMOOTHING = 0.4  # s: so the sky glides through a turn between GPS updates
HEADING_MIN_SPEED = 3.0  # m/s: GPS heading is noise when slower

# sky top, sky at the horizon, ground, road, by sun elevation
SKY = ((-12.0, ((5, 8, 20), (14, 20, 40), (12, 15, 18), (30, 32, 37))),
       (-4.0, ((24, 30, 66), (150, 84, 78), (24, 27, 28), (38, 40, 46))),
       (3.0, ((66, 98, 156), (250, 178, 112), (62, 70, 56), (62, 64, 70))),
       (15.0, ((62, 132, 208), (176, 212, 238), (98, 118, 82), (82, 85, 91))))
SKY_NO_GPS = 8.0

STARS = np.vstack((np.array(BRIGHT_STARS), faint_stars()))
CONSTELLATION_SCALE = 1.6  # px per degree, the same both ways to keep their shape
MOON_RADIUS = 11

# blue while openpilot steers and controls speed; white otherwise (no red against green)
LANE_COLORS = {UIStatus.ENGAGED: (70, 160, 255), UIStatus.LAT_ONLY: (150, 205, 255)}


def sky_colors(elevation: float) -> list[rl.Color]:
  stops = [s[0] for s in SKY]
  return [rl.Color(*(int(np.interp(elevation, stops, [s[1][i][ch] for s in SKY])) for ch in range(3)), 255) for i in range(4)]


def project(x, y) -> np.ndarray:
  """Road points to px from the view's top center."""
  dist = np.maximum(np.asarray(x, dtype=np.float32) - TRUCK_REAR_X + CAMERA_BACK, 1.0)
  return np.column_stack((FOCAL * np.asarray(y, dtype=np.float32) / dist, HORIZON + FOCAL * CAMERA_HEIGHT / dist))


class SceneModelRenderer(ModelRendererBP):
  def __init__(self):
    super().__init__()
    self.scene_on = False
    self._failed = False
    self._truck = gui_app.texture(ASSETS + "maverick_rear.png", TRUCK_WIDTH_PX, round(TRUCK_WIDTH_PX * 184 / 200))
    self._brake = gui_app.texture(ASSETS + "maverick_brake.png", TRUCK_WIDTH_PX, round(TRUCK_WIDTH_PX * 184 / 200))
    self._car = gui_app.texture(ASSETS + "other_car.png", 160, 131)
    self._sun: tuple[float, float] | None = None  # azimuth, elevation
    self._sun_time = -math.inf
    self._heading: float | None = None
    self._place: tuple[float, float, float] | None = None  # time, latitude, longitude
    self._moon: Moon | None = None
    self._stars = np.zeros((len(STARS), 2))  # azimuth, elevation
    self._font = gui_app.font(FontWeight.MEDIUM)
    self._lead_dist = [FirstOrderFilter(0.0, 0.2, 1 / gui_app.target_fps, initialized=False) for _ in range(2)]
    self._lead_side = [FirstOrderFilter(0.0, 0.2, 1 / gui_app.target_fps, initialized=False) for _ in range(2)]
    self.gap_pos: tuple[float, float] | None = None  # beside the car ahead, for the gap text

  def _update_sun(self) -> None:
    sm = ui_state.sm
    now = rl.get_time()
    self._update_heading(sm)
    if now - self._sun_time < SUN_UPDATE_TIME:
      return
    self._sun_time = now
    gps = self._gps(sm)
    if gps is None or gps.unixTimestampMillis <= 0:
      return  # keep the last one: tunnels and garages
    self._place = (gps.unixTimestampMillis / 1000, gps.latitude, gps.longitude)
    self._sun = sun_position(*self._place)
    self._moon = moon_position(*self._place)
    self._stars = np.column_stack(horizontal(STARS[:, 0], STARS[:, 1], *self._place))

  @staticmethod
  def _gps(sm):
    return next((sm[s] for s in ("gpsLocationExternal", "gpsLocation") if sm.valid[s] and sm.alive[s] and sm[s].hasFix), None)

  def _update_heading(self, sm) -> None:
    gps = self._gps(sm)
    if gps is None:
      return
    if self._heading is None:
      self._heading = gps.bearingDeg
    elif gps.speed > HEADING_MIN_SPEED:
      step = 1 / (1 + HEADING_SMOOTHING * gui_app.target_fps)
      self._heading = (self._heading + step * angle_from_heading(gps.bearingDeg, self._heading)) % 360

  def _render(self, rect: rl.Rectangle) -> None:
    if not self.scene_on or self._failed:
      self.gap_pos = None
      super()._render(rect)
      return
    try:
      self._render_scene(rect)
    except Exception:
      # a message changed in an update: BluePilot's own minimal view until the next start
      self._failed = True
      cloudlog.exception("drive scene failed, using the standard view")

  def _render_scene(self, rect: rl.Rectangle) -> None:
    self._update_sun()
    self.gap_pos = None
    sky_top, sky_low, ground, road = sky_colors(self._sun[1] if self._sun else SKY_NO_GPS)
    self._draw_sky(rect, sky_top, sky_low)
    rl.draw_rectangle(int(rect.x), int(rect.y + HORIZON), int(rect.width), int(rect.height - HORIZON), ground)

    sm = ui_state.sm
    if sm.recv_frame["modelV2"] >= ui_state.started_frame:
      self._draw_road(rect, sm['modelV2'], road)
      self._draw_leads(rect, sm)
    self._draw_truck(rect, sm)

  def _draw_sky(self, rect: rl.Rectangle, top: rl.Color, low: rl.Color) -> None:
    rl.draw_rectangle_gradient_v(int(rect.x), int(rect.y), int(rect.width), HORIZON, top, low)
    if self._sun is None:
      return
    azimuth, elevation = self._sun
    self._draw_stars(rect, elevation)
    self._draw_moon(rect, elevation)
    if elevation < -2 or self._heading is None:
      return
    angle = angle_from_heading(azimuth, self._heading)
    if abs(angle) > SUN_HALF_VIEW:
      return
    x, y = self._sky_point(rect, angle, min(elevation, SUN_TOP_ELEVATION))
    warm = float(np.interp(elevation, [0, 15], [1.0, 0.0]))
    r, g, b = 255, int(236 - 66 * warm), int(170 - 100 * warm)
    rl.begin_scissor_mode(int(rect.x), int(rect.y), int(rect.width), HORIZON)
    rl.draw_circle_gradient(rl.Vector2(x, y), 42, rl.Color(r, g, b, 130), rl.Color(r, g, b, 0))
    rl.draw_circle_v(rl.Vector2(x, y), 12, rl.Color(r, g, b, 255))
    # back to the road view's own clip, which this one replaced
    rl.begin_scissor_mode(int(rect.x), int(rect.y), int(rect.width), int(rect.height))

  @staticmethod
  def _sky_point(rect: rl.Rectangle, angle, elevation):
    return rect.x + rect.width / 2 + angle / SUN_HALF_VIEW * (rect.width / 2 - 20), rect.y + HORIZON - elevation / SUN_TOP_ELEVATION * (HORIZON - 14)

  @staticmethod
  def _draw_star(x: float, y: float, magnitude: float, fade: float) -> None:
    radius = float(np.interp(magnitude, [0, 5], [1.7, 0.6]))
    alpha = float(np.interp(magnitude, [0, 5], [255, 90])) * fade
    if magnitude < 1.0:
      rl.draw_circle_v(rl.Vector2(x, y), radius * 2.2, rl.Color(190, 215, 255, int(alpha * 0.25)))
    rl.draw_circle_v(rl.Vector2(x, y), radius, rl.Color(240, 245, 255, int(alpha)))

  def _draw_stars(self, rect: rl.Rectangle, sun_elevation: float) -> None:
    """The real sky ahead: the brightest stars, three constellations and Polaris, which sits due north all night."""
    fade = float(np.interp(sun_elevation, [-12, -5], [1.0, 0.0]))
    if fade <= 0 or self._heading is None or self._place is None:
      return
    rl.begin_scissor_mode(int(rect.x), int(rect.y), int(rect.width), HORIZON)
    angle = (self._stars[:, 0] - self._heading + 180) % 360 - 180
    seen = (np.abs(angle) < SUN_HALF_VIEW + 8) & (self._stars[:, 1] > 0) & (self._stars[:, 1] < 80)
    xs, ys = self._sky_point(rect, angle, self._stars[:, 1])
    for i in np.flatnonzero(seen):
      self._draw_star(float(xs[i]), float(ys[i]), STARS[i, 2], fade)
    for stars, lines in CONSTELLATIONS:
      self._draw_constellation(rect, np.array(stars), lines, fade)

    azimuth, elevation = (float(v) for v in horizontal(*POLARIS, *self._place))
    angle = angle_from_heading(azimuth, self._heading)
    if elevation > 0 and abs(angle) < SUN_HALF_VIEW:
      x, y = self._sky_point(rect, angle, min(elevation, SUN_TOP_ELEVATION))
      glow = 0.85 + 0.15 * math.sin(rl.get_time() * 2)
      rl.draw_circle_gradient(rl.Vector2(x, y), 11, rl.Color(170, 205, 255, int(130 * fade * glow)), rl.Color(170, 205, 255, 0))
      white = rl.Color(255, 255, 255, int(255 * fade))
      for dx, dy in ((8 * glow, 0), (0, 8 * glow)):  # four points
        across = 1.3 if dx else 0
        down = 1.3 if dy else 0
        a, b = rl.Vector2(x - dx, y - dy), rl.Vector2(x + dx, y + dy)
        side1, side2 = rl.Vector2(x + down, y - across), rl.Vector2(x - down, y + across)
        rl.draw_triangle_strip([a, side2, side1, b], 4, white)
        rl.draw_triangle_strip([a, side1, side2, b], 4, white)
      rl.draw_circle_v(rl.Vector2(x, y), 2.2, white)
      rl.draw_text_ex(self._font, "Polaris", rl.Vector2(round(x + 11), round(y - 7)), 14, 0, rl.Color(215, 228, 255, int(210 * fade)))
    rl.begin_scissor_mode(int(rect.x), int(rect.y), int(rect.width), int(rect.height))

  def _draw_constellation(self, rect: rl.Rectangle, stars: np.ndarray, lines, fade: float) -> None:
    azimuth, elevation = horizontal(stars[:, 0], stars[:, 1], *self._place)
    # the middle goes where it really is; the stars around it keep their true shape, which the wide sky would flatten
    az, el = np.radians(azimuth), np.radians(elevation)
    middle = np.array([np.mean(np.cos(el) * np.sin(az)), np.mean(np.cos(el) * np.cos(az)), np.mean(np.sin(el))])
    mid_az, mid_el = math.atan2(middle[0], middle[1]), math.atan2(middle[2], math.hypot(middle[0], middle[1]))
    angle = angle_from_heading(math.degrees(mid_az), self._heading)
    if abs(angle) > SUN_HALF_VIEW + 12 or not 0 < math.degrees(mid_el) < 75:
      return
    x, y = self._sky_point(rect, angle, math.degrees(mid_el))
    ahead = np.sin(mid_el) * np.sin(el) + np.cos(mid_el) * np.cos(el) * np.cos(az - mid_az)
    px = x + CONSTELLATION_SCALE * np.degrees(np.cos(el) * np.sin(az - mid_az) / ahead)
    py = y - CONSTELLATION_SCALE * np.degrees((np.cos(mid_el) * np.sin(el) - np.sin(mid_el) * np.cos(el) * np.cos(az - mid_az)) / ahead)
    for i, j in lines:
      rl.draw_line_ex(rl.Vector2(float(px[i]), float(py[i])), rl.Vector2(float(px[j]), float(py[j])), 1.0, rl.Color(150, 185, 235, int(85 * fade)))
    for sx, sy, magnitude in zip(px, py, stars[:, 2], strict=True):
      self._draw_star(float(sx), float(sy), min(float(magnitude), 2.0), fade)

  def _draw_moon(self, rect: rl.Rectangle, sun_elevation: float) -> None:
    """In its real place and phase, with the lit side toward the sun. Pale by day."""
    if self._moon is None or self._heading is None or self._moon.elevation < -2:
      return
    angle = angle_from_heading(self._moon.azimuth, self._heading)
    if abs(angle) > SUN_HALF_VIEW:
      return
    x, y = self._sky_point(rect, angle, min(self._moon.elevation, SUN_TOP_ELEVATION))
    night = float(np.interp(sun_elevation, [-8, 2], [1.0, 0.0]))
    lit, radius = self._moon.lit, MOON_RADIUS
    rl.begin_scissor_mode(int(rect.x), int(rect.y), int(rect.width), HORIZON)
    if night > 0:
      rl.draw_circle_gradient(rl.Vector2(x, y), 34, rl.Color(200, 215, 245, int(100 * night * lit)), rl.Color(200, 215, 245, 0))
      rl.draw_circle_v(rl.Vector2(x, y), radius, rl.Color(46, 54, 76, int(255 * night)))  # the dark part

    # the lit part, from the edge facing the sun to the shadow line
    side = math.radians(self._moon.lit_side)
    toward, along = (math.sin(side), -math.cos(side)), (math.cos(side), math.sin(side))
    shade = 1 - 2 * lit  # where the shadow line crosses the middle: 1 new, 0 half, -1 full

    def point(across: float, up: float) -> rl.Vector2:
      return rl.Vector2(x + radius * (across * toward[0] + up * along[0]), y + radius * (across * toward[1] + up * along[1]))

    points = []
    for turn in np.linspace(-math.pi / 2, math.pi / 2, 25):
      points += [point(math.cos(turn), math.sin(turn)), point(shade * math.cos(turn), math.sin(turn))]
    color = rl.Color(247, 243, 226, int(np.interp(night, [0, 1], [165, 255])))
    rl.draw_triangle_strip(points, len(points), color)
    for i in range(0, len(points), 2):  # the same strip, wound the other way
      points[i], points[i + 1] = points[i + 1], points[i]
    rl.draw_triangle_strip(points, len(points), color)
    for across, up, size in ((0.35, -0.35, 0.24), (0.5, 0.25, 0.18), (-0.2, 0.1, 0.27), (-0.45, -0.4, 0.15)):  # the gray seas
      if across - size > shade * math.sqrt(1 - up * up):
        rl.draw_circle_v(point(across, up), radius * size, rl.Color(196, 194, 188, int(150 * max(night, 0.4))))
    rl.begin_scissor_mode(int(rect.x), int(rect.y), int(rect.width), int(rect.height))

  @staticmethod
  def _line_points(line) -> tuple[np.ndarray, np.ndarray]:
    """The line's points, extended back under the truck."""
    x, y = np.array(line.x, dtype=np.float32), np.array(line.y, dtype=np.float32)
    keep = x <= 200
    return np.concatenate(([TRUCK_REAR_X - 3.0], x[keep])), np.concatenate((y[:1], y[keep]))

  def _strip(self, rect: rl.Rectangle, left: np.ndarray, right: np.ndarray, color: rl.Color, soft: bool = True) -> None:
    """Fill between two projected edges, near to far, with a faint pixel outside each edge to soften it."""
    if soft:
      center, half = (left + right) / 2, (right - left) / 2
      half[:, 0] = np.maximum(half[:, 0], 0.5)  # thinner than a pixel breaks up into dots
      left, right = center - half, center + half
      edge = np.array([0.6, 0.0], dtype=np.float32)
      self._strip(rect, left - edge, right + edge, rl.Color(color.r, color.g, color.b, color.a // 3), soft=False)
    ox, oy = rect.x + rect.width / 2, rect.y
    points = np.empty((2 * len(left), 2), dtype=np.float32)
    points[0::2], points[1::2] = left, right
    rl.draw_triangle_strip([rl.Vector2(float(px + ox), float(py + oy)) for px, py in points], len(points), color)

  def _draw_road(self, rect: rl.Rectangle, model, road: rl.Color) -> None:
    if len(model.position.x) == 0 or len(model.laneLines) < 4 or len(model.roadEdges) < 2:
      return
    lines = [self._line_points(line) for line in model.laneLines]
    probs, edge_stds = list(model.laneLineProbs), list(model.roadEdgeStds)

    # pavement: out to each road edge the model is sure of, else just past the outer lane line
    sides = []
    for edge, std, outer, sign in ((model.roadEdges[0], edge_stds[0], lines[0], -1), (model.roadEdges[1], edge_stds[1], lines[3], 1)):
      x, y = self._line_points(edge) if std < 0.7 else (outer[0], outer[1] + 0.4 * sign)
      if len(x) > 2:  # on toward the horizon in the direction it last had
        x, y = np.append(x, ROAD_END), np.append(y, y[-1] + (y[-1] - y[-2]) / max(x[-1] - x[-2], 0.1) * (ROAD_END - x[-1]))
      sides.append(project(x, y))
    n = min(len(sides[0]), len(sides[1]))
    self._strip(rect, sides[0][:n], sides[1][:n], road)

    engaged = ui_state.status != UIStatus.DISENGAGED
    if engaged:
      x, y = self._line_points(model.position)
      r, g, b = LANE_COLORS.get(ui_state.status, (255, 255, 255))
      self._strip(rect, project(x, y - 0.75), project(x, y + 0.75), rl.Color(r, g, b, 80))

    for i, (x, y) in enumerate(lines):
      r, g, b = LANE_COLORS.get(ui_state.status, (255, 255, 255)) if i in (1, 2) else (255, 255, 255)
      width = 0.09 if i in (1, 2) else 0.06
      self._strip(rect, project(x, y - width), project(x, y + width), rl.Color(r, g, b, int(255 * min(max(probs[i], 0.0), 0.9))))

  def _draw_leads(self, rect: rl.Rectangle, sm) -> None:
    if not sm.valid['radarState']:
      return
    radar = sm['radarState']
    leads = [(lead.present, lead.dRel, -lead.yRel) for lead in (radar.leadOne, radar.leadTwo)]
    if leads[0][0] and abs(leads[1][1] - leads[0][1]) < 3.0:
      leads[1] = (False, 0.0, 0.0)  # both can be the same car
    for i, (present, dist, side) in reversed(list(enumerate(leads))):
      if not present:
        self._lead_dist[i].initialized = self._lead_side[i].initialized = False
        continue
      dist, side = self._lead_dist[i].update(dist), self._lead_side[i].update(side)
      px, py = project([dist], [side])[0]
      width = FOCAL * 1.85 / (dist - TRUCK_REAR_X + CAMERA_BACK)
      height = width * self._car.height / self._car.width
      x, y = rect.x + rect.width / 2 + px, rect.y + py
      rl.draw_texture_pro(self._car, rl.Rectangle(0, 0, self._car.width, self._car.height),
                          rl.Rectangle(x - width / 2, y - height, width, height), rl.Vector2(0, 0), 0.0, rl.WHITE)
      if i == 0:
        self.gap_pos = (x + width / 2 + 12, y - height / 2)

  def _draw_truck(self, rect: rl.Rectangle, sm) -> None:
    x = int(rect.x + rect.width / 2 - self._truck.width / 2)
    y = int(rect.y + GROUND_AT_TRUCK - self._truck.height)
    rl.draw_ellipse(int(rect.x + rect.width / 2), int(rect.y + GROUND_AT_TRUCK - 2), TRUCK_WIDTH_PX * 0.5, 5, rl.Color(0, 0, 0, 110))
    rl.draw_texture_ex(self._truck, rl.Vector2(x, y), 0.0, 1.0, rl.WHITE)
    cs = sm['carState']
    lights = sm['carStateBP'].brakeLightStatus
    if (sm.alive['carStateBP'] and lights.dataAvailable and lights.brakeLightsOn) or cs.brakePressed:
      rl.draw_texture_ex(self._brake, rl.Vector2(x, y), 0.0, 1.0, rl.WHITE)
    if rl.get_time() % 0.75 < 0.375:
      scale = TRUCK_WIDTH_PX / 200
      for on, light_x in ((cs.leftBlinker, 17), (cs.rightBlinker, 163)):
        if on:
          rl.draw_rectangle_rounded(rl.Rectangle(x + light_x * scale, y + 84 * scale, 20 * scale, 32 * scale), 0.3, 4, rl.Color(255, 170, 20, 255))
