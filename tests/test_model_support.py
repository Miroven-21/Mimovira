import unittest
from dataclasses import replace
from unittest.mock import Mock

from bridge import Settings
from model_support import INPUTS, Motion, register_inputs, toggle


class ModelSupportTests(unittest.TestCase):
    def test_brows_and_follow(self):
        m = Motion()
        s = Settings(independent_inputs=True, body_follow=0.15)
        data = {"BrowLeftY": 0.8, "BrowRightY": 0.3, "FaceAngleX": 0.0}
        v, _ = m.process(data, s, 1, 1)
        self.assertEqual((v["LLFBrowLeft"], v["LLFBrowRight"]), (0.8, 0.3))
        data["FaceAngleX"] = 20
        v, _ = m.process(data, replace(s, swap_brows=True), 1.016, 1.016)
        self.assertEqual(v["LLFBrowLeft"], 0.3)
        self.assertTrue(0 < v["LLFBodyX"] < 12)
        self.assertEqual(v["FaceAngleX"], 20)

    def test_head_angles_unchanged(self):
        v = dict(FaceAngleX=16.0, FaceAngleY=-10.0, FaceAngleZ=8.0, EyeOpenLeft=0.4, MouthOpen=0.6)
        for linked in (False, True):
            out, _ = Motion().process(v, Settings(independent_inputs=linked, pitch_offset=16.28), 1, 1)
            for key in v:
                self.assertEqual(out[key], v[key])

    def test_one_toggle_per_hold(self):
        for v, name in [({"BrowLeftY": 0.9, "BrowRightY": 0.9}, "Blush"), ({"FaceAngleZ": 20}, "Angry")]:
            m = Motion()
            s = Settings(raise_action="Blush", tilt_action="Angry")
            m.gesture({}, s, 0, 0)
            events = [m.gesture(v, s, i / 60, i / 60) for i in range(1, 200)]
            self.assertEqual(list(filter(None, events)), [name])
            m.gesture({}, s, 3.34, 3.34)
            events = [m.gesture(v, s, i / 60, i / 60) for i in range(201, 261)]
            self.assertEqual(list(filter(None, events)), [name])

    def test_no_stale_gesture(self):
        m = Motion()
        s = Settings(tilt_action="Blush")
        m.gesture({}, s, 0, 0)
        for i in range(1, 80):
            self.assertIsNone(m.gesture({"FaceAngleZ": 22}, s, i / 60, 0.01))

    def test_only_expression_actions(self):
        c = Mock()
        hotkey = dict(name="Blush", type="ChangeVTSModel", hotkeyID="id")
        c.request.return_value = dict(
            modelLoaded=True, modelName="Sample", modelID="123", availableHotkeys=[hotkey]
        )
        with self.assertRaises(ValueError):
            toggle(c, "Blush", "123")
        self.assertEqual(c.request.call_count, 1)
        hotkey["type"] = "ToggleExpression"
        toggle(c, "Blush", "123")
        c.request.assert_called_with("HotkeyTriggerRequest", {"hotkeyID": "id"}, timeout=0.6)

    def test_foreign_inputs(self):
        c = Mock()
        names = register_inputs(
            c, {"customParameters": [dict(name="LLFBodyX", addedBy="Other")]}, "Test", Mock()
        )
        self.assertEqual(set(names), set(INPUTS) - {"LLFBodyX"})
        self.assertEqual(c.request.call_count, 4)
