"""CORE-2201-FLAKES: the shared time scale of tests (tests/time_scale.py)."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import time_scale  # noqa: E402


class TimeScale(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, time_scale, '_cached', time_scale._cached)
        time_scale._cached = None

    def with_env(self, value):
        env = {k: v for k, v in os.environ.items() if k != time_scale.ENV}
        if value is not None:
            env[time_scale.ENV] = value
        return mock.patch.dict(os.environ, env, clear=True)

    def test_the_override_is_used_inside_the_range(self):
        for raw, expected in (('1', 1.0), ('2.5', 2.5), ('3', 3.0), (' 2 ', 2.0)):
            with self.subTest(raw=raw), self.with_env(raw):
                self.assertEqual(time_scale.scale(), expected)
                self.assertEqual(time_scale.scaled(0.25), 0.25 * expected)

    def test_a_value_outside_the_range_or_not_a_number_is_measured_instead(self):
        for raw in ('0.5', '4', '-1', 'x', 'nan', 'inf'):
            with self.subTest(raw=raw), self.with_env(raw), mock.patch.object(time_scale, '_measure', return_value=1.7) as measure:
                time_scale._cached = None
                self.assertEqual(time_scale.scale(), 1.7)
                measure.assert_called_once()

    def test_the_measurement_is_one_per_process_and_inside_the_range(self):
        with self.with_env(None):
            first = time_scale.scale()
            with mock.patch.object(time_scale, '_measure', side_effect=AssertionError('measured twice')):
                self.assertEqual(time_scale.scale(), first)
        self.assertTrue(time_scale.LOW <= first <= time_scale.HIGH)

    def test_a_failed_start_counts_as_the_slowest_machine(self):
        with mock.patch.object(time_scale.subprocess, 'run', side_effect=OSError('no process')):
            self.assertEqual(time_scale._measure(), time_scale.HIGH)

    def test_the_hook_budget_value_is_a_whole_number_the_hook_accepts(self):
        for raw, expected in (('1', '1'), ('1.2', '2'), ('2', '2'), ('3', '3')):
            with self.subTest(raw=raw), self.with_env(raw):
                self.assertEqual(time_scale.hook_budget_scale(), expected)


if __name__ == '__main__':
    unittest.main()
