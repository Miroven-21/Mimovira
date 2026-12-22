import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import model_motion as motion
import model_support as rig
from bridge import Bridge, Settings, Storage
from tests.test_bridge import MockVTS, until


class Models(MockVTS):
    key = "a"

    def exchange(self, ws):
        owner = self

        class Proxy:
            def __iter__(self):
                return iter(ws)

            def send(self, raw):
                msg = json.loads(raw)
                if msg.get("messageType") in (
                    "CurrentModelResponse",
                    "Live2DParameterListResponse",
                    "HotkeysInCurrentModelResponse",
                ):
                    msg["data"] = dict(
                        modelID=owner.key,
                        modelName="Same",
                        modelLoaded=True,
                        parameters=[{"name": "ParamAngleX"}],
                        availableHotkeys=[
                            dict(
                                name=owner.key + " Expression ✦", hotkeyID="123", type="ToggleExpression"
                            ),
                            dict(name="Switch", type="ChangeVTSModel", hotkeyID="456"),
                        ],
                    )
                ws.send(json.dumps(msg))

        super().exchange(Proxy())


class UniversalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "model.vtube.json"
        self.storage = Storage(Path(tmp.name) / "data")
        self.doc = dict(
            ModelID="a",
            Name="Other",
            ParameterSettings=[
                dict(
                    Input="FaceAngleY",
                    OutputLive2D="ParamAngleY",
                    InputRangeLower=15,
                    InputRangeUpper=-15,
                    OutputRangeLower=-30,
                    OutputRangeUpper=30,
                ),
                dict(Input="Brows", OutputLive2D="PARAM_BROW_L_Y"),
                dict(Input="ThirdParty", OutputLive2D="ParamBodyAngleX"),
            ],
            FileReferences={"IdleAnimationWhenTrackingLost": "nap.motion3.json"},
        )
        self.path.write_text(json.dumps(self.doc))
        (self.path.parent / "nap.motion3.json").write_text(
            json.dumps(
                dict(
                    Meta=dict(Duration=2),
                    Curves=[
                        dict(Target="Parameter", Id="ParamAngleY", Segments=[0, 0, 0, 1, -10, 0, 2, 0])
                    ],
                )
            )
        )

    def test_partial_link(self):
        original = self.path.read_bytes()
        backup = rig.patch_model(self.path)
        self.assertEqual(original, backup.read_bytes())
        self.assertTrue(backup.name.startswith("Mimovira-"))
        self.assertTrue(self.path.with_name(self.path.name + ".mimovira-links.json").exists())
        rows = json.loads(self.path.read_text())["ParameterSettings"]
        self.assertEqual([x["Input"] for x in rows], ["FaceAngleY", "LLFBrowLeft", "ThirdParty"])
        rig.patch_model(self.path, True)
        self.assertEqual(json.loads(self.path.read_text()), self.doc)

    def test_change_after_preview(self):
        before = self.path.read_bytes()
        self.path.write_bytes(before + b" ")
        with self.assertRaises(ValueError):
            rig.patch_model(self.path, expected=before)

    def test_import(self):
        clip, count = motion.import_motion(self.storage, self.path, "a")
        self.assertEqual(count, 1)
        self.assertAlmostEqual(clip.at(1)["FaceAngleY"], 5, places=4)
        self.assertIs(motion.load(self.storage, "b"), motion.REST)
        with self.assertRaises(ValueError):
            motion.import_motion(self.storage, self.path, "b")
        self.doc["FileReferences"]["IdleAnimationWhenTrackingLost"] = "../outside.motion3.json"
        self.path.write_text(json.dumps(self.doc))
        with self.assertRaises(ValueError):
            motion.import_motion(self.storage, self.path, "a")

    def test_two_models(self):
        motion.import_motion(self.storage, self.path, "a")
        with Models() as m:
            engine = Bridge(Settings(demo=True, vts_port=m.port), self.storage)
            engine.start()
            try:
                until(lambda: engine.snapshot().sent > 5)
                self.assertEqual(engine.snapshot().expressions, ("a Expression ✦",))
                self.assertEqual(engine.snapshot().sleep_kind, "Model")
                m.key = "b"
                until(lambda: engine.snapshot().compatibility.model_id == "b")
                self.assertEqual(engine.snapshot().expressions, ("b Expression ✦",))
                self.assertEqual(engine.snapshot().sleep_kind, "Built-in")
                m.key = "a"
                until(lambda: engine.snapshot().sleep_kind == "Model")
                self.assertEqual(engine.snapshot().expressions, ("a Expression ✦",))
            finally:
                engine.stop()
                until(lambda: not engine.running)

    def test_never_trigger_wrong_model(self):
        c = Mock()
        c.request.return_value = dict(
            modelID="b",
            modelLoaded=True,
            availableHotkeys=[dict(name="Smile", hotkeyID="x", type="ToggleExpression")],
        )
        with self.assertRaises(ValueError):
            rig.toggle(c, "Smile", "a")
        self.assertEqual(c.request.call_count, 1)
