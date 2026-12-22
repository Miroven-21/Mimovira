import unittest

from compatibility import FEATURES, inspect_model


class CompatibilityTests(unittest.TestCase):
    def model(self, *ids):
        return {
            "modelLoaded": True,
            "modelName": "Test",
            "modelID": "abc",
            "parameters": [{"name": i} for i in ids],
        }

    def test_partial(self):
        r = inspect_model(self.model("ParamMouthPucker", "ParamEye_Squint_L", "ParamMouthOpen"))
        self.assertEqual(r.status, "Partial support detected")
        self.assertEqual(sum(bool(v) for _, v in r.matches), 2)

    def test_standard(self):
        self.assertEqual(
            inspect_model(self.model("ParamMouthOpen", "ParamEyeLOpen")).status,
            "Standard / unknown model",
        )

    def test_full(self):
        self.assertEqual(inspect_model(self.model(*FEATURES)).status, "All listed features detected")

    def test_empty(self):
        self.assertEqual(inspect_model({"modelLoaded": False}).status, "No model loaded")
        self.assertEqual(inspect_model({}).status, "Unknown")

    def test_no_duplicate(self):
        r = inspect_model(self.model("ParamMouthPucker", "MouthPucker"))
        self.assertEqual(sum(bool(v) for _, v in r.matches), 1)
