import unittest

from advanced import RANGES, derive, register
from bridge import FaceFrame, Mapper, Settings


class AdvancedTests(unittest.TestCase):
    def test_ranges(self):
        result = derive(
            {"JawOpen": 0.8, "MouthPucker": 1, "MouthRollLower": 1, "MouthRollUpper": 1},
            jaw_range=(0.2, 0.8),
        )
        self.assertAlmostEqual(result["JawOpen"], 1)
        self.assertEqual(result["MouthPucker"], -1)
        self.assertEqual(result["LipPressOpen"], -1.3)
        for k, v in result.items():
            self.assertTrue(RANGES[k][0] <= v <= RANGES[k][1])

    def test_swap(self):
        self.assertEqual(derive({"EyeSquintLeft": 0.8}, True)["EyeSquintR"], 0.8)
        f = FaceFrame("a", "b", {"EyeBlinkLeft": 1}, "test", 1)
        x = Mapper().map(f, Settings(swap_eyes=True), 1)
        self.assertEqual(x["EyeOpenRight"], 0)
        self.assertEqual(x["EyeOpenLeft"], 1)

    def test_opt_in(self):
        f = FaceFrame("a", "b", {"MouthFunnel": 0.8}, "test", 1)
        self.assertNotIn("MouthFunnel", Mapper().map(f, Settings(), 1))
        self.assertEqual(Mapper().map(f, Settings(advanced_mode=True), 1)["MouthFunnel"], 0.8)

    def test_registration(self):
        class Client:
            def __init__(self):
                self.calls = []

            def request(self, k, d):
                self.calls.append(d["parameterName"])

        c = Client()
        logs = []
        r = register(
            c,
            {
                "defaultParameters": [dict(name="MouthX", min=-1, max=1)],
                "customParameters": [
                    dict(name="JawOpen", min=0, max=1, addedBy="Other"),
                    dict(name="MouthFunnel", min=0, max=1, addedBy="Mimovira"),
                ],
            },
            logs.append,
        )
        self.assertNotIn("JawOpen", r)
        self.assertIn("MouthFunnel", r)
        self.assertNotIn("MouthX", c.calls)
        self.assertNotIn("MouthFunnel", c.calls)
        self.assertIn("MouthPucker", c.calls)
