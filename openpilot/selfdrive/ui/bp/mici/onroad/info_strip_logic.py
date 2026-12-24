"""What the comma four's info strip says. No drawing here, so a redesign of the UI underneath leaves this file alone."""
from dataclasses import dataclass, field

from openpilot.cereal import custom, log
from openpilot.common.constants import CV

PlanSource = log.LongitudinalPlan.LongitudinalPlanSource
PlanSourceSP = custom.LongitudinalPlanSP.LongitudinalPlanSource

SET_SPEED_NA = 255
SLOWING_ACCEL = -0.4  # m/s^2: gentler braking than this isn't worth explaining
STANDSTILL_NOTE_DELAY = 3.0  # s stopped before the timer shows
NOTE_HOLD = 1.5  # s a slowdown reason stays after it clears, so it can be read
GAP_MIN_SPEED = 5.0  # m/s: below this the gap in seconds means little
GAP_SHOW = 1.8  # s
GAP_CLOSE = 1.0  # s

# Cluster_HEV_Data2's power flow (HEV_POWER_FLOW_MODES in opendbc), shortened for the strip
HYBRID_TEXT = {1: "Hybrid", 2: "Charging", 3: "Idle", 4: "Charging", 5: "Electric", 6: "Engine", 11: "Regen"}
ELECTRIC_MODES = (5, 11)


@dataclass
class StripInfo:
  speed: int = 0
  limit: int | None = None
  set_speed: int | None = None
  note: str = ""  # why it is slowing, or how long it has been stopped; replaces road and hybrid
  road: str = ""
  hybrid: str = ""
  electric: bool = False
  gap: float | None = None  # seconds to the lead, only when close
  gap_close: bool = False


@dataclass
class StripLogic:
  _stopped_since: float | None = None
  _reason: str = ""
  _reason_time: float = field(default=float("-inf"))

  def reset(self) -> None:
    self._stopped_since, self._reason, self._reason_time = None, "", float("-inf")

  @staticmethod
  def slowing_reason(sm, long_active: bool) -> str:
    """Why openpilot is braking, "" when it isn't. The plan can't tell a red light from a stop sign, so neither does this."""
    plan, plan_sp = sm['longitudinalPlan'], sm['longitudinalPlanSP']
    if not long_active or not sm.alive['longitudinalPlan'] or plan.aTarget > SLOWING_ACCEL:
      return ""
    if plan.longitudinalPlanSource == PlanSource.e2e:
      return "Stop ahead" if plan.shouldStop or sm['modelV2'].action.shouldStop else "Slowing"
    if plan.longitudinalPlanSource in (PlanSource.lead0, PlanSource.lead1, PlanSource.lead2):
      return "Car ahead"
    if sm.alive['longitudinalPlanSP']:
      if plan_sp.longitudinalPlanSource in (PlanSourceSP.sccVision, PlanSourceSP.sccMap):
        return "Curve ahead"
      if plan_sp.longitudinalPlanSource == PlanSourceSP.speedLimitAssist:
        return "Lower limit"
    return ""

  def update(self, sm, now: float, is_metric: bool) -> StripInfo:
    cs = sm['carState']
    to_display = CV.MS_TO_KPH if is_metric else CV.MS_TO_MPH
    v_ego = cs.vEgoCluster or cs.vEgo
    info = StripInfo(speed=round(max(0.0, v_ego) * to_display))

    # set speed: kph in the message
    if 0 < cs.vCruiseCluster < SET_SPEED_NA:
      info.set_speed = round(cs.vCruiseCluster * (1.0 if is_metric else CV.KPH_TO_MPH))

    # posted limit: sunnypilot's resolver (sign camera or map), else the sign camera itself
    resolver = sm['longitudinalPlanSP'].speedLimit.resolver
    limit = resolver.speedLimit if sm.alive['longitudinalPlanSP'] and resolver.speedLimitValid else 0.0
    if limit <= 0 and sm.alive['carStateSP']:
      limit = sm['carStateSP'].speedLimit
    if limit > 0:
      info.limit = round(limit * to_display)

    if sm.alive['liveMapDataSP']:
      info.road = sm['liveMapDataSP'].roadName
    if sm.alive['carStateBP'] and sm['carStateBP'].hybridDrive.dataAvailable:
      mode = sm['carStateBP'].hybridDrive.powerFlowModeValue
      info.hybrid, info.electric = HYBRID_TEXT.get(mode, ""), mode in ELECTRIC_MODES

    # stopped: a timer. Moving: the reason for a slowdown, held long enough to read
    if cs.standstill:
      self._reason, self._reason_time = "", float("-inf")
      if self._stopped_since is None:
        self._stopped_since = now
      stopped = now - self._stopped_since
      if stopped >= STANDSTILL_NOTE_DELAY:
        info.note = f"Stopped {int(stopped) // 60}:{int(stopped) % 60:02d}"
    else:
      self._stopped_since = None
      reason = self.slowing_reason(sm, sm['carControl'].longActive)
      if reason:
        self._reason, self._reason_time = reason, now
      if now - self._reason_time < NOTE_HOLD:
        info.note = self._reason

    lead = sm['radarState'].leadOne
    if sm.alive['radarState'] and lead.present and v_ego > GAP_MIN_SPEED:
      gap = lead.dRel / v_ego
      if gap < GAP_SHOW:
        info.gap, info.gap_close = gap, gap < GAP_CLOSE
    return info
