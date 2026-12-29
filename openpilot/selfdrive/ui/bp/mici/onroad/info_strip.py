"""comma four driving view with an info strip along the bottom: speed, posted limit, set speed, and one line that says
why it is slowing, how long it has been stopped, or the road and hybrid state. Display only: it reads messages and
publishes none. Mid-size and full alerts take the whole screen as they always did."""
import numpy as np
import pyray as rl

from openpilot.cereal import log
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.bp.lib import theme_scene
from openpilot.selfdrive.ui.bp.lib.steering_wheel_style import SteeringWheelIconStyle
from openpilot.selfdrive.ui.bp.mici.onroad.augmented_road_view_bp import MiciAugmentedRoadViewBP
from openpilot.selfdrive.ui.bp.mici.onroad.complication import MiciComplication
from openpilot.selfdrive.ui.bp.mici.onroad.confidence_ball_bp import ConfidenceBallMiciBP
from openpilot.selfdrive.ui.bp.mici.onroad.drive_scene import SceneModelRenderer
from openpilot.selfdrive.ui.bp.mici.onroad.hud_renderer_bp import MiciHudRendererBP
from openpilot.selfdrive.ui.bp.mici.onroad.info_strip_logic import StripInfo, StripLogic
from openpilot.selfdrive.ui.bp.mici.onroad.torque_bar_bp import TorqueBarBP
from openpilot.selfdrive.ui.mici.onroad import SIDE_PANEL_WIDTH
from openpilot.selfdrive.ui.mici.onroad.hud_renderer import SET_SPEED_PERSISTENCE
from openpilot.selfdrive.ui.mici.onroad.long_indicator import LongIndicator
from openpilot.selfdrive.ui.sunnypilot.onroad.blind_spot_indicators import BlindSpotIndicators
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached

AlertSize = log.SelfdriveState.AlertSize

STRIP_HEIGHT = 58
MARGIN = 5
WHEEL_AREA = 58
WHEEL_SIZE = 40  # inside the strip's outline; upstream's is 50

ICONS = "../../../bluepilot/assets/icons_mici/scene/"

WHITE = rl.Color(255, 255, 255, 235)
DIM = rl.Color(255, 255, 255, 150)
# Palette: no meaning rides on red against green. States differ in brightness, thickness, shape or words.
BLACK = rl.Color(0, 0, 0, 255)
YELLOW = rl.Color(255, 214, 60, 255)
ORANGE = rl.Color(255, 150, 20, 255)
BLUE = rl.Color(70, 160, 255, 255)
BACKGROUND = rl.Color(8, 10, 14, 225)
# (color, thickness): openpilot has steering and speed, one of them, or neither
OUTLINES = {
  UIStatus.ENGAGED: (BLUE, 3),
  UIStatus.LAT_ONLY: (WHITE, 2),
  UIStatus.LONG_ONLY: (WHITE, 2),
}
MODES = {UIStatus.LAT_ONLY: "steer", UIStatus.LONG_ONLY: "speed", UIStatus.OVERRIDE: "override", UIStatus.DISENGAGED: "off"}
OUTLINE_IDLE = (rl.Color(120, 126, 136, 255), 1)


def above_strip(rect: rl.Rectangle) -> rl.Rectangle:
  return rl.Rectangle(rect.x, rect.y, rect.width, rect.height - STRIP_HEIGHT)


class ComplicationAboveStrip(MiciComplication):
  def _render(self, rect: rl.Rectangle) -> None:
    super()._render(above_strip(rect))


class ClearBlindSpotIndicators(BlindSpotIndicators):
  """A car in the blind spot: a slim orange line down that side of the screen, pulsing and fading inward to nothing, in
  place of the icon and the wide red edges. Shown when either of BluePilot's two blind spot settings is on, so
  removing the red edges never removes the warning."""
  LINE_WIDTH, GLOW_WIDTH = 5, 26
  END_FADE = 34  # the line's ends fade out, clear of the screen's round corners
  PULSE_SECONDS = 1.5
  LINE_ALPHA = (0.7, 1.0)  # at the pulse's lowest and highest: the line itself always stays easy to see
  GLOW_ALPHA = (0.1, 0.75)

  def __init__(self):
    super().__init__()
    self.edges_setting = False  # "Show Blindspot Overlay", kept current by the road view

  @property
  def enabled(self) -> bool:
    return bool(ui_state.blindspot or self.edges_setting)

  @property
  def detected(self) -> bool:
    return False  # upstream makes room for its icon; the line needs none

  def pulse(self) -> float:
    return float(0.5 + 0.5 * np.cos(2 * np.pi * rl.get_time() / self.PULSE_SECONDS))

  def render(self, rect: rl.Rectangle) -> None:
    if not self.enabled:
      return
    area, pulse = above_strip(rect), self.pulse()
    line, glow = float(np.interp(pulse, [0, 1], self.LINE_ALPHA)), float(np.interp(pulse, [0, 1], self.GLOW_ALPHA))
    for alpha_filter, left in ((self._blind_spot_left_alpha_filter, True), (self._blind_spot_right_alpha_filter, False)):
      shown = min(alpha_filter.x, 1.0)
      if shown > 0.01:
        for i in range(self.GLOW_WIDTH):
          alpha = line if i < self.LINE_WIDTH else glow * ((self.GLOW_WIDTH - i) / (self.GLOW_WIDTH - self.LINE_WIDTH)) ** 2
          self._draw_column(area, area.x + i if left else area.x + area.width - 1 - i, shown * alpha)

  def _draw_column(self, area: rl.Rectangle, x: float, alpha: float) -> None:
    """One pixel wide, fading out at both ends."""
    x, y, fade, middle = int(x), int(area.y), self.END_FADE, int(area.height) - 2 * self.END_FADE
    clear, color = (rl.Color(ORANGE.r, ORANGE.g, ORANGE.b, int(255 * a)) for a in (0.0, alpha))
    rl.draw_rectangle_gradient_v(x, y, 1, fade, clear, color)
    rl.draw_rectangle(x, y + fade, 1, middle, color)
    rl.draw_rectangle_gradient_v(x, y + fade + middle, 1, fade, color, clear)


class SlimTorqueBar(TorqueBarBP):
  """BluePilot's steering bar at a tenth of the thickness (14 to 56 px becomes 2 to 6). Same meaning: how much of the
  steering limit is in use and to which side, turning yellow near the limit."""
  WIDTH = 280

  def _render(self, rect: rl.Rectangle) -> None:
    active = self._torque_line_alpha_filter.update(ui_state.status not in (UIStatus.DISENGAGED, UIStatus.LONG_ONLY))
    if active < 1e-2:
      return
    value = self._torque_filter.x
    height = round(float(np.interp(abs(value), [0.5, 1.0], [2, 6])))
    center_x, y = rect.x + rect.width / 2, rect.y + rect.height - 3 - height
    rl.draw_rectangle_rec(rl.Rectangle(center_x - self.WIDTH / 2, y, self.WIDTH, height), rl.Color(255, 255, 255, int(70 * active)))
    length = self.WIDTH / 2 * abs(value)
    if ui_state.status in (UIStatus.ENGAGED, UIStatus.LAT_ONLY):
      heat = float(np.interp(abs(value), [0.75, 1.0], [0.0, 1.0]))
      color = rl.Color(255, int(255 - 41 * heat), int(255 - 195 * heat), int(240 * active))
    else:
      color = rl.Color(255, 255, 255, int(90 * active))
    rl.draw_rectangle_rec(rl.Rectangle(center_x - (length if value < 0 else 0), y, length, height), color)
    rl.draw_rectangle_rec(rl.Rectangle(center_x - 1, y - 2, 2, height + 4), rl.Color(255, 255, 255, int(220 * active)))


class InfoStripHudRenderer(MiciHudRendererBP):
  def __init__(self, confidence_ball):
    super().__init__()
    self._confidence_ball = confidence_ball
    self._torque_bar = SlimTorqueBar()
    self.blind_spot_indicators = ClearBlindSpotIndicators()
    self._logic = StripLogic()
    self._info = StripInfo()
    self._failed = False

  def _update_state(self) -> None:
    super()._update_state()
    if self._failed:
      return
    try:
      if ui_state.sm.recv_frame["carState"] < ui_state.started_frame:
        self._logic.reset()
        self._info = StripInfo()
      else:
        self._info = self._logic.update(ui_state.sm, rl.get_time(), ui_state.is_metric, MODES.get(ui_state.status, "on"))
    except Exception:
      # a message changed in an update: go back to BluePilot's own screen until the next start
      self._failed = True
      cloudlog.exception("info strip failed, using the standard HUD")

  @property
  def failed(self) -> bool:
    return self._failed

  def strip_visible(self) -> bool:
    return not self._failed and ui_state.sm['selfdriveState'].alertSize not in (AlertSize.mid, AlertSize.full)

  def _render(self, rect: rl.Rectangle) -> None:
    if not self.strip_visible():
      super()._render(rect)
      return

    # the strip holds the set speed, so the large overlay stays away and stops hiding the driver icon
    self._set_speed_alpha_filter.update(False)
    upper = above_strip(rect)
    self._torque_bar.render(upper)
    self._draw_model_source(upper)
    self.blind_spot_indicators.render(rect)
    try:
      self._draw_strip(rect)
    except Exception:
      self._failed = True
      cloudlog.exception("info strip failed to draw, using the standard HUD")
    self._draw_steering_wheel(rect)

  def _draw_steering_wheel(self, rect: rl.Rectangle) -> None:
    """The wheel also carries openpilot's confidence: blue is high, yellow is medium, and a solid yellow disc with
    a "!" in place of the wheel is low. White means the driver is overriding. It stays up beside blind spot warnings."""
    if self._failed or self._show_wheel_critical:
      super()._draw_steering_wheel(rect)
      return

    wheel = self._txt_wheel_comma_3x if self._wheel_icon_style == SteeringWheelIconStyle.COMMA_3X else self._txt_wheel
    if self._theme_pack is not None:
      wheel = self._theme_pack.wheel_texture(self._txt_wheel.width) or wheel
    shown = ui_state.status != UIStatus.DISENGAGED
    alpha = int(self._wheel_alpha_filter.update(255 if shown else 0))
    slide = self._wheel_y_filter.update(0 if shown else wheel.height / 2)
    if self.strip_visible():  # at the strip's right end
      size = WHEEL_SIZE
      x = int(rect.x + rect.width - MARGIN - 9 - size / 2)
      y = int(rect.y + rect.height - (STRIP_HEIGHT + MARGIN) / 2 + slide)
    else:  # beside a large alert, where upstream has it
      size = wheel.width
      x, y = int(rect.x + 21 + size / 2), int(rect.y + rect.height - 14 - size / 2 + slide)

    margin = 25
    self._turn_intent.render(rl.Rectangle(x - size / 2 - margin, y - size / 2 - margin, size + margin * 2, size + margin * 2))

    level = self._confidence_ball.level() if self.strip_visible() else None  # plain white beside a large alert
    color = {"high": BLUE, "medium": YELLOW}.get(level, WHITE)
    if level == "low":
      rl.draw_circle(x, y, size / 2 + 1, rl.Color(YELLOW.r, YELLOW.g, YELLOW.b, alpha))
      self._text("!", x - measure_text_cached(self._font_bold, "!", 38).x / 2, y, 38, rl.Color(0, 0, 0, alpha))
    else:
      rotation = -ui_state.sm['carState'].steeringAngleDeg if self._animate_steering_wheel else 0.0
      rl.draw_texture_pro(wheel, rl.Rectangle(0, 0, wheel.width, wheel.height), rl.Rectangle(x, y, size, size),
                          (size / 2, size / 2), rotation, rl.Color(color.r, color.g, color.b, alpha))
    if shown and level != "low":
      self._draw_lateral_control_overlay(x, y, size)

    radius = self._power_flow.RADIUS
    self._power_flow.set_wheel_rect(rl.Rectangle(x - size / 2 - radius, y - size / 2 - radius, size + radius * 2, size + radius * 2))
    self._power_flow.render(rect)

  def _text(self, text: str, x: float, center_y: float, size: int, color: rl.Color, font=None) -> float:
    font = font or self._font_bold
    dims = measure_text_cached(font, text, size)
    rl.draw_text_ex(font, text, rl.Vector2(round(x), round(center_y - dims.y / 2)), size, 0, color)
    return dims.x

  def _centered(self, text: str, center_x: float, center_y: float, size: int, color: rl.Color, max_width: float,
                font=None) -> None:
    font = font or self._font_bold
    width = measure_text_cached(font, text, size).x
    while width > max_width and size > 16:
      size -= 2
      width = measure_text_cached(font, text, size).x
    if width > max_width:
      while text and measure_text_cached(font, text + "...", size).x > max_width:
        text = text[:-1]
      text = text.rstrip() + "..."
      width = measure_text_cached(font, text, size).x
    self._text(text, center_x - width / 2, center_y, size, color, font)

  def _draw_strip(self, rect: rl.Rectangle) -> None:
    info = self._info
    strip = rl.Rectangle(rect.x + MARGIN, rect.y + rect.height - STRIP_HEIGHT, rect.width - 2 * MARGIN, STRIP_HEIGHT - MARGIN)
    mid = strip.y + strip.height / 2
    rl.draw_rectangle_rounded(strip, 1.0, 16, BACKGROUND)
    outline, thickness = OUTLINES.get(ui_state.status, OUTLINE_IDLE)
    rl.draw_rectangle_rounded_lines_ex(rl.Rectangle(strip.x + 3, strip.y + 3, strip.width - 6, strip.height - 6), 1.0, 16, thickness, outline)

    self._centered(str(info.speed), strip.x + 48, mid, 48, WHITE, 68)
    x = strip.x + 90
    if info.limit is not None:
      sign = rl.Rectangle(x, strip.y + 5, 38, strip.height - 10)
      rl.draw_rectangle_rounded(sign, 0.2, 8, rl.Color(245, 245, 245, 255))
      self._centered("LIMIT", sign.x + sign.width / 2, sign.y + 10, 12, BLACK, 34)
      self._centered(str(info.limit), sign.x + sign.width / 2, sign.y + 28, 27, BLACK, 34)
      x += 48
    if info.set_speed is not None:
      # a change shows as black on white for a moment
      changed = 0 < rl.get_time() - self._set_speed_changed_time < SET_SPEED_PERSISTENCE and self._engaged
      self._centered("SET", x + 20, strip.y + 13, 14, DIM, 40)
      if changed:
        rl.draw_rectangle_rounded(rl.Rectangle(x - 3, strip.y + 20, 46, 28), 0.3, 8, rl.Color(245, 245, 245, 255))
      self._centered(str(info.set_speed), x + 20, strip.y + 34, 28, BLACK if changed else WHITE if self._engaged else DIM, 42)
      x += 50

    right = strip.x + strip.width - WHEEL_AREA
    center, width = (x + right) / 2, right - x - 12
    hybrid_color = WHITE if info.electric else DIM
    if info.note:
      self._centered(info.note, center, mid, 30, YELLOW if info.caution else WHITE, width)
    elif self._brakes_on:  # BluePilot turns the wheel red for this; the wheel's color is taken, so say it
      self._centered("Braking", center, mid, 30, WHITE, width)
    else:  # the road's name when maps are downloaded, then what openpilot and the hybrid system are doing
      top = info.road or info.status
      bottom = ", ".join(t for t in (info.status if info.road else "", info.hybrid) if t)
      if bottom:
        self._centered(top, center, strip.y + 18, 24, WHITE, width)
        self._centered(bottom[0] + bottom[1:].lower() if info.road else bottom, center, strip.y + 38, 18, hybrid_color, width)
      else:
        self._centered(top, center, mid, 28, WHITE, width)

  def draw_gap(self, rect: rl.Rectangle, lead, scene_pos: tuple[float, float] | None = None) -> None:
    """The gap in seconds beside the bar behind the lead, or at the right edge when that bar isn't drawn."""
    if self._info.gap is None or not self.strip_visible():
      return
    text = f"{self._info.gap:.1f} s"
    width = measure_text_cached(self._font_bold, text, 30).x
    x, y = rect.x + rect.width - width - 16, rect.y + 120
    if scene_pos is not None:
      x, y = scene_pos
    elif lead.fade_filter.x > 0.2:
      left, right = float(lead.bar[:, 0].min()), float(lead.bar[:, 0].max())
      clear = 14 + 0.15 * (right - left)  # the car is wider than its bar
      x = min(max(rect.x + right + clear, rect.x + 8), x)
      y = min(max(rect.y + float(lead.bar[:, 1].mean()) - 34, rect.y + 40), rect.y + rect.height - STRIP_HEIGHT - 74)
    # a filled label either way: yellow when too close
    rl.draw_rectangle_rounded(rl.Rectangle(x - 8, y - 17, width + 16, 34), 0.35, 8, YELLOW if self._info.gap_close else BACKGROUND)
    self._text(text, x, y, 30, BLACK if self._info.gap_close else WHITE)


class Highlighted:
  def __init__(self, texture: rl.Texture):
    self.texture = texture


class ClearLongIndicator(LongIndicator):
  """Upstream's car and following distance icons, highlighted in blue where upstream uses green. Upstream hides both unless
  openpilot controls the speed. The car also shows here with Ford's cruise control or steering only: bright when openpilot
  sees one ahead. The bars don't, because they are openpilot's own setting and Ford's isn't reported."""

  def __init__(self):
    super().__init__()
    car, bars = self._txt_lead_car[0], [white for white, _ in self._txt_distance]
    self._txt_lead_car = (car, Highlighted(car))
    self._txt_distance = [(bar, Highlighted(bar)) for bar in bars]

  @staticmethod
  def _texture(name: str, width: int, height: int) -> rl.Texture:
    # our own drawings, in the repo itself: upstream's come from a separate download
    return gui_app.texture(ICONS + name.removesuffix("_green") + ".png", width, height, keep_aspect_ratio=False)

  def _render(self, rect: rl.Rectangle) -> None:
    sm = ui_state.sm
    state = sm['selfdriveState']
    if (ui_state.has_longitudinal_control and state.enabled) or ui_state.status == UIStatus.DISENGAGED or \
       sm.recv_frame['selfdriveState'] < ui_state.started_frame:
      super()._render(rect)
      return
    self._personality = None
    alpha = self._alpha_filter.update(self._should_draw and state.alertSize == AlertSize.none)
    white, highlighted = self._lead_car_filters
    highlighted.x = 0.0
    lead = sm.alive['radarState'] and sm['radarState'].leadOne.present
    self._draw_centered(self._txt_lead_car[0], rect, 100, white.update(0.9 if lead else 0.35) * alpha)

  @staticmethod
  def _draw_centered(texture, rect: rl.Rectangle, y: float, alpha: float) -> None:
    r, g, b = 255, 255, 255
    if isinstance(texture, Highlighted):
      texture, (r, g, b) = texture.texture, (BLUE.r, BLUE.g, BLUE.b)
    pos = rl.Vector2(rect.x + 46 - texture.width / 2, rect.y + y - texture.height / 2)
    rl.draw_texture_ex(texture, pos, 0.0, 1.0, rl.Color(r, g, b, round(255 * alpha)))


class ClearConfidenceBall(ConfidenceBallMiciBP):
  """BluePilot's confidence value, shown by the wheel. The dot itself only comes back if the strip has failed, in colors
  that don't depend on red and green: blue, yellow, then white with an "!"."""
  hidden = True
  _was_in_control = False

  def level(self) -> str | None:
    """high, medium or low with BluePilot's limits, or None while openpilot isn't in control."""
    if ui_state.status not in (UIStatus.ENGAGED, UIStatus.LAT_ONLY, UIStatus.LONG_ONLY):
      return None
    confidence = self._confidence_filter.x
    return "high" if confidence > 0.5 else "medium" if confidence > 0.2 else "low"

  def track(self) -> None:
    # the view calls this every frame: the navigation panel stops the dot from being rendered
    in_control = self.level() is not None
    if in_control and not self._was_in_control:
      self._confidence_filter.initialized = False  # start at the real value: no false "low" while the filter climbs
    self._was_in_control = in_control
    super()._update_state()

  def _update_state(self) -> None:
    pass

  def _render(self, rect) -> None:
    if not self.hidden:
      super()._render(rect)

  def _draw_circle(self, cx: float, cy: float, radius: float, top: rl.Color, bottom: rl.Color) -> None:
    level = self.level()
    if level is None:
      super()._draw_circle(cx, cy, radius, top, bottom)
    elif level == "high":
      super()._draw_circle(cx, cy, radius, rl.Color(120, 195, 255, 255), rl.Color(30, 115, 235, 255))
    elif level == "medium":
      super()._draw_circle(cx, cy, radius, YELLOW, rl.Color(255, 190, 0, 255))
    else:
      super()._draw_circle(cx, cy, radius, WHITE, WHITE)
      center_y = min(cy, self.rect.y + self.rect.height - radius)  # low confidence sits at the bottom edge
      font = gui_app.font(FontWeight.BOLD)
      size = measure_text_cached(font, "!", 42)
      rl.draw_text_ex(font, "!", rl.Vector2(round(cx - size.x / 2), round(center_y - size.y / 2)), 42, 0, BLACK)


class InfoStripRoadView(MiciAugmentedRoadViewBP):
  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self._confidence_ball = ClearConfidenceBall()
    self._hud_renderer = InfoStripHudRenderer(self._confidence_ball)
    self._complication = ComplicationAboveStrip()
    self._long_indicator = ClearLongIndicator()
    self._model_renderer = SceneModelRenderer()

  def _update_state(self):
    super()._update_state()
    self._confidence_ball.track()
    # the wheel shows confidence, so the road takes the dot's space
    self._confidence_ball.hidden = not self._hud_renderer.failed
    self.side_panel_width = 0 if self._confidence_ball.hidden else SIDE_PANEL_WIDTH
    # a theme that draws its own scene keeps it
    self._model_renderer.scene_on = self._should_hide_camera_view() and theme_scene.active_scene() is None

  def _draw_blindspot_screen_edges(self, rect: rl.Rectangle, blind_spot_width: int = 250) -> None:
    """No wide red edges: the slim orange line says it."""
    self._blindspot_param_counter += 1
    if self._blindspot_param_counter >= 60:
      self._blindspot_param_counter = 0
      self._show_blindspot_overlay = self._blindspot_params.get_bool("ShowBlindspotOverlay")
    self._hud_renderer.blind_spot_indicators.edges_setting = self._show_blindspot_overlay

  def _draw_bottom_fade(self):
    scene_on = self._model_renderer.scene_on
    if not scene_on:
      fade_alpha = self._fade_alpha_filter.update(ui_state.status != UIStatus.DISENGAGED)
      if fade_alpha > 1e-2 and not self._hide_onroad_fade:  # stretched: the image is as wide as the road view with the dot
        fade = self._fade_texture
        rl.draw_texture_pro(fade, rl.Rectangle(0, 0, fade.width, fade.height),
                            rl.Rectangle(self._content_rect.x, self._content_rect.y, self._content_rect.width, fade.height),
                            rl.Vector2(0, 0), 0.0, rl.Color(255, 255, 255, int(255 * fade_alpha)))
    # drawn here so alerts and the driver icon stay on top
    self._hud_renderer.draw_gap(self._content_rect, self._model_renderer._lead_vehicles[0], self._model_renderer.gap_pos if scene_on else None)
