"""comma four driving view with an info strip along the bottom: speed, posted limit, set speed, and one line that says
why it is slowing, how long it has been stopped, or the road and hybrid state. Display only: it reads messages and
publishes none. Mid-size and full alerts take the whole screen as they always did."""
import pyray as rl

from openpilot.cereal import log
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.bp.mici.onroad.augmented_road_view_bp import MiciAugmentedRoadViewBP
from openpilot.selfdrive.ui.bp.mici.onroad.complication import MiciComplication
from openpilot.selfdrive.ui.bp.mici.onroad.hud_renderer_bp import MiciHudRendererBP
from openpilot.selfdrive.ui.bp.mici.onroad.info_strip_logic import StripInfo, StripLogic
from openpilot.selfdrive.ui.mici.onroad.hud_renderer import SET_SPEED_PERSISTENCE
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.system.ui.lib.text_measure import measure_text_cached

AlertSize = log.SelfdriveState.AlertSize

STRIP_HEIGHT = 58
MARGIN = 5
WHEEL_AREA = 62

WHITE = rl.Color(255, 255, 255, 235)
DIM = rl.Color(255, 255, 255, 150)
AMBER = rl.Color(255, 176, 32, 255)
RED = rl.Color(255, 76, 66, 255)
GREEN = rl.Color(72, 224, 112, 255)
BACKGROUND = rl.Color(8, 10, 14, 225)
OUTLINES = {
  UIStatus.ENGAGED: rl.Color(40, 205, 95, 255),
  UIStatus.LAT_ONLY: rl.Color(0, 190, 200, 255),
  UIStatus.LONG_ONLY: rl.Color(150, 110, 240, 255),
}
OUTLINE_IDLE = rl.Color(120, 126, 136, 255)


def above_strip(rect: rl.Rectangle) -> rl.Rectangle:
  return rl.Rectangle(rect.x, rect.y, rect.width, rect.height - STRIP_HEIGHT)


class ComplicationAboveStrip(MiciComplication):
  def _render(self, rect: rl.Rectangle) -> None:
    super()._render(above_strip(rect))


class InfoStripHudRenderer(MiciHudRendererBP):
  def __init__(self):
    super().__init__()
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
        self._info = self._logic.update(ui_state.sm, rl.get_time(), ui_state.is_metric)
    except Exception:
      # a message changed in an update: go back to BluePilot's own screen until the next start
      self._failed = True
      cloudlog.exception("info strip failed, using the standard HUD")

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
    # these are placed from the top of the rect
    self.blind_spot_indicators.render(rl.Rectangle(rect.x, rect.y - STRIP_HEIGHT + 10, rect.width, rect.height))
    try:
      self._draw_strip(rect)
    except Exception:
      self._failed = True
      cloudlog.exception("info strip failed to draw, using the standard HUD")
    # upstream puts the wheel 21 px in and 14 px up: move its rect so it lands at the strip's right end
    wheel_x = rect.x + rect.width - WHEEL_AREA - 21
    self._draw_steering_wheel(rl.Rectangle(wheel_x, rect.y, rect.width, rect.height + 10))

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
    rl.draw_rectangle_rounded_lines_ex(rl.Rectangle(strip.x + 2, strip.y + 2, strip.width - 4, strip.height - 4), 1.0, 16, 2,
                                       OUTLINES.get(ui_state.status, OUTLINE_IDLE))

    self._centered(str(info.speed), strip.x + 48, mid, 48, WHITE, 68)
    x = strip.x + 90
    if info.limit is not None:
      sign = rl.Rectangle(x, strip.y + 5, 38, strip.height - 10)
      rl.draw_rectangle_rounded(sign, 0.2, 8, rl.Color(245, 245, 245, 255))
      self._centered("LIMIT", sign.x + sign.width / 2, sign.y + 10, 12, rl.BLACK, 34)
      self._centered(str(info.limit), sign.x + sign.width / 2, sign.y + 28, 27, rl.BLACK, 34)
      x += 48
    if info.set_speed is not None:
      changed = 0 < rl.get_time() - self._set_speed_changed_time < SET_SPEED_PERSISTENCE and self._engaged
      self._centered("SET", x + 20, strip.y + 13, 14, DIM, 40)
      self._centered(str(info.set_speed), x + 20, strip.y + 33, 30, GREEN if changed else WHITE if self._engaged else DIM, 46)
      x += 50

    right = strip.x + strip.width - WHEEL_AREA
    center, width = (x + right) / 2, right - x - 12
    hybrid_color = GREEN if info.electric else DIM
    if info.note:
      self._centered(info.note, center, mid, 30, AMBER if not info.note.startswith("Stopped") else WHITE, width)
    elif info.road and info.hybrid:
      self._centered(info.road, center, strip.y + 18, 24, WHITE, width)
      self._centered(info.hybrid, center, strip.y + 38, 18, hybrid_color, width)
    elif info.road or info.hybrid:
      self._centered(info.road or info.hybrid, center, mid, 28, WHITE if info.road else hybrid_color, width)

  def draw_gap(self, rect: rl.Rectangle, lead) -> None:
    """The gap in seconds beside the bar behind the lead, or at the right edge when that bar isn't drawn."""
    if self._info.gap is None or not self.strip_visible():
      return
    text = f"{self._info.gap:.1f} s"
    width = measure_text_cached(self._font_bold, text, 34).x
    x, y = rect.x + rect.width - width - 16, rect.y + 120
    if lead.fade_filter.x > 0.2:
      x = min(max(rect.x + float(lead.bar[:, 0].max()) + 14, rect.x + 8), x)
      y = min(max(rect.y + float(lead.bar[:, 1].mean()) - 34, rect.y + 40), rect.y + rect.height - STRIP_HEIGHT - 74)
    self._text(text, x + 2, y + 2, 34, rl.Color(0, 0, 0, 190))
    self._text(text, x, y, 34, RED if self._info.gap_close else AMBER)


class InfoStripRoadView(MiciAugmentedRoadViewBP):
  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self._hud_renderer = InfoStripHudRenderer()
    self._complication = ComplicationAboveStrip()

  def _draw_bottom_fade(self):
    super()._draw_bottom_fade()
    # drawn here so alerts and the driver icon stay on top
    self._hud_renderer.draw_gap(self._content_rect, self._model_renderer._lead_vehicles[0])
