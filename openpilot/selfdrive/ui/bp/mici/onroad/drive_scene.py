"""The drawn driving scene: the Maverick on a flat road, shown in place of the camera when BluePilot's
"Minimal Driving View" is on. Lane lines, path and cars ahead come from the driving model and radar, so the scene shows only
what openpilot reports. It has its own chase camera, so it doesn't depend on calibration or on upstream's renderer."""
import math

import numpy as np
import pyray as rl

from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.bp.mici.onroad.model_renderer_bp import ModelRendererBP
from openpilot.selfdrive.ui.bp.mici.onroad.sun_position import angle_from_heading, sun_position
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.system.ui.lib.application import gui_app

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
HEADING_MIN_SPEED = 3.0  # m/s: GPS heading is noise when slower

# sky top, sky at the horizon, ground, road, by sun elevation
SKY = ((-12.0, ((5, 8, 20), (14, 20, 40), (12, 15, 18), (30, 32, 37))),
       (-4.0, ((24, 30, 66), (150, 84, 78), (24, 27, 28), (38, 40, 46))),
       (3.0, ((66, 98, 156), (250, 178, 112), (62, 70, 56), (62, 64, 70))),
       (15.0, ((62, 132, 208), (176, 212, 238), (98, 118, 82), (82, 85, 91))))
SKY_NO_GPS = 8.0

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
    self._lead_dist = [FirstOrderFilter(0.0, 0.2, 1 / gui_app.target_fps, initialized=False) for _ in range(2)]
    self._lead_side = [FirstOrderFilter(0.0, 0.2, 1 / gui_app.target_fps, initialized=False) for _ in range(2)]
    self.gap_pos: tuple[float, float] | None = None  # beside the car ahead, for the gap text

  def _update_sun(self) -> None:
    sm = ui_state.sm
    now = rl.get_time()
    if now - self._sun_time < SUN_UPDATE_TIME:
      return
    self._sun_time = now
    gps = next((sm[s] for s in ("gpsLocationExternal", "gpsLocation") if sm.valid[s] and sm.alive[s] and sm[s].hasFix), None)
    if gps is None or gps.unixTimestampMillis <= 0:
      return  # keep the last one: tunnels and garages
    self._sun = sun_position(gps.unixTimestampMillis / 1000, gps.latitude, gps.longitude)
    if gps.speed > HEADING_MIN_SPEED or self._heading is None:
      self._heading = gps.bearingDeg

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
    if elevation < -6:
      for i in range(26):  # stars, the same ones every night
        x, y = (i * 197 + 31) % int(rect.width), (i * 83 + 7) % (HORIZON - 8)
        rl.draw_circle(int(rect.x + x), int(rect.y + y), 1.0, rl.Color(255, 255, 255, 90 + (i * 37) % 120))
    if elevation < -2 or self._heading is None:
      return
    angle = angle_from_heading(azimuth, self._heading)
    if abs(angle) > SUN_HALF_VIEW:
      return
    x = int(rect.x + rect.width / 2 + angle / SUN_HALF_VIEW * (rect.width / 2 - 20))
    y = int(rect.y + HORIZON - min(elevation, SUN_TOP_ELEVATION) / SUN_TOP_ELEVATION * (HORIZON - 14))
    warm = float(np.interp(elevation, [0, 15], [1.0, 0.0]))
    r, g, b = 255, int(236 - 66 * warm), int(170 - 100 * warm)
    rl.begin_scissor_mode(int(rect.x), int(rect.y), int(rect.width), HORIZON)
    rl.draw_circle_gradient(rl.Vector2(x, y), 42, rl.Color(r, g, b, 130), rl.Color(r, g, b, 0))
    rl.draw_circle(x, y, 12, rl.Color(r, g, b, 255))
    # back to the road view's own clip, which this one replaced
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
