import unittest

from openpilot.cereal import messaging
from openpilot.common.constants import CV
from openpilot.selfdrive.ui.bp.mici.onroad.info_strip_logic import NOTE_HOLD, StripLogic

SERVICES = ("carState", "carControl", "longitudinalPlan", "longitudinalPlanSP", "modelV2", "radarState", "carStateSP", "carStateBP",
            "liveMapDataSP", "selfdriveState")


class FakeSubMaster(dict):
  def __init__(self):
    super().__init__({s: getattr(messaging.new_message(s), s) for s in SERVICES})
    self.alive = dict.fromkeys(SERVICES, True)


class TestStripLogic(unittest.TestCase):
  def setUp(self):
    self.sm = FakeSubMaster()
    self.logic = StripLogic()
    self.sm["carState"].vEgo = self.sm["carState"].vEgoCluster = 60 * CV.MPH_TO_MS
    self.sm["carControl"].longActive = True

  def info(self, now=0.0, metric=False):
    return self.logic.update(self.sm, now, metric)

  def braking(self, source, stop=False):
    plan = self.sm["longitudinalPlan"]
    plan.longitudinalPlanSource, plan.aTarget, plan.shouldStop = source, -1.0, stop

  def test_units(self):
    self.sm["carState"].vCruiseCluster = 65 * CV.MPH_TO_KPH
    self.sm["carStateSP"].speedLimit = 55 * CV.MPH_TO_MS
    info = self.info()
    self.assertEqual((info.speed, info.limit, info.set_speed), (60, 55, 65))
    info = self.info(metric=True)
    self.assertEqual((info.speed, info.limit, info.set_speed), (97, 89, 105))

  def test_missing_values_are_left_out(self):
    self.sm["carState"].vCruiseCluster = 255
    info = self.info()
    self.assertEqual((info.limit, info.set_speed, info.gap, info.note), (None, None, None, ""))

  def test_slowdown_reasons(self):
    for source, stop, text in (("e2e", True, "Stop ahead"), ("e2e", False, "Slowing"), ("lead0", False, "Car ahead")):
      with self.subTest(text):
        self.logic.reset()
        self.braking(source, stop)
        self.assertEqual(self.info().note, text)

  def test_reason_needs_openpilot_speed_control_and_clears(self):
    self.braking("lead0")
    self.assertEqual(self.info(0.0).note, "Car ahead")
    self.sm["carControl"].longActive = False
    self.assertEqual(self.info(NOTE_HOLD / 2).note, "Car ahead")
    self.assertEqual(self.info(NOTE_HOLD + 0.1).note, "")

  def test_reason_with_fords_cruise_control(self):
    self.sm["carControl"].longActive = False
    cs, lead = self.sm["carState"], self.sm["radarState"].leadOne
    cs.cruiseState.enabled, cs.aEgo = True, -1.0
    self.assertEqual(self.info().note, "Slowing")
    lead.present, lead.dRel = True, 40.0
    self.assertEqual(self.info().note, "Car ahead")
    self.logic.reset()
    cs.brakePressed = True  # the driver knows why
    self.assertEqual(self.info().note, "")

  def test_messages(self):
    state = self.sm["selfdriveState"]
    state.alertSize, state.alertText1, state.alertType = "small", "Steer Left to Start Lane Change Once Safe", "preLaneChangeLeft/warning"
    self.braking("lead0")
    self.assertEqual((self.info().note, self.info().caution), ("Steer left", False))
    state.alertText1, state.alertType, state.alertStatus = "Something New", "somethingNew/warning", "userPrompt"
    self.assertEqual((self.info().note, self.info().caution), ("Something New", True))
    state.alertSize = "mid"  # covers the strip
    self.assertEqual(self.info().note, "Car ahead")

  def test_there_is_always_a_status(self):
    self.sm.alive = {s: s == "carState" for s in SERVICES}  # nothing else arrives
    for mode, text in (("on", "Cruising"), ("steer", "Steering only"), ("speed", "Speed only"), ("override", "You're driving"), ("off", "openpilot off")):
      self.assertEqual(self.logic.update(self.sm, 0.0, False, mode).status, text)
    self.sm.alive["radarState"] = True
    lead = self.sm["radarState"].leadOne
    lead.present, lead.dRel = True, 60.0
    self.assertEqual(self.info().status, "Following car")
    lead.dRel = 120.0
    self.assertEqual(self.info().status, "Cruising")

  def test_stop_timer(self):
    cs = self.sm["carState"]
    cs.standstill = True
    self.assertEqual(self.info(10.0).note, "")
    self.assertEqual(self.info(75.0).note, "Stopped 1:05")
    cs.standstill = False
    self.assertEqual(self.info(76.0).note, "")
    cs.standstill = True
    self.assertEqual(self.info(80.0).note, "")

  def test_gap(self):
    lead = self.sm["radarState"].leadOne
    lead.present, v = True, self.sm["carState"].vEgo
    for seconds, shown, close in ((2.5, False, False), (1.4, True, False), (0.8, True, True)):
      with self.subTest(seconds):
        lead.dRel = seconds * v
        info = self.info()
        self.assertEqual((info.gap is not None, info.gap_close), (shown, close))


if __name__ == "__main__":
  unittest.main()
