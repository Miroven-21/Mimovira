import unittest

from compatibility import inspect_model, recommendation_text


class VisualPolishTests(unittest.TestCase):
    def test_report(self):
        r = inspect_model({"modelLoaded": True, "parameters": [{"name": "ParamMouthPucker"}]})
        self.assertIn("Partial", recommendation_text(r, True)[0])
        self.assertIn("1/1", recommendation_text(r, True, ["MouthPucker"], True)[1])
        self.assertEqual(recommendation_text(r, False)[0], "Offline")
