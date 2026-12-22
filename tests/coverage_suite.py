"""Coverage entry point. Keep real-time budgets in a separate, untraced process."""

import unittest
from tests.test_live_pipeline import PipelineTests

TIMED = {"test_delayed_ack_keeps_cadence", "test_ack_just_past_two_frames"}


class CoverageLoader(unittest.TestLoader):
    def getTestCaseNames(self, testCaseClass):
        names = super().getTestCaseNames(testCaseClass)
        if testCaseClass is PipelineTests:
            return [name for name in names if name not in TIMED]
        return names


def load_tests(loader, tests, pattern):
    return CoverageLoader().discover("tests", top_level_dir=".")
