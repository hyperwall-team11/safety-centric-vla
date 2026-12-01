"""Check fall evaluation scoring on recorded predictions without the VLM."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fall_eval import alarmed_windows, percentile, score, summarize
from fall_vlm import zone_crop

CAMERA = {"width": 640, "height": 480, "pos": [0, 0, 4], "fovy": 60,
          "mat": [1, 0, 0, 0, 1, 0, 0, 0, 1]}
ZONE = [(-1, -1), (1, -1), (1, 1), (-1, 1)]
BOUNDS = list(zone_crop(CAMERA, ZONE))
LEFT, TOP = BOUNDS[:2]
LYING = [250 - LEFT, 190 - TOP, 380 - LEFT, 290 - TOP]  # 가로/세로 1.3
FLAT = [250 - LEFT, 230 - TOP, 400 - LEFT, 260 - TOP]  # 가로/세로 5
UPRIGHT = [309 - LEFT, 188 - TOP, 332 - LEFT, 271 - TOP]


def record(label, boxes, name, model_ms=None):
    return {"image": name, "label": label, "bounds": BOUNDS, "model_ms": model_ms,
            "prediction": {"labels": ["person"] * len(boxes), "bboxes": boxes}}


class WindowTests(unittest.TestCase):
    def test_sliding_windows_need_min_positive_frames(self):
        self.assertEqual(alarmed_windows([1, 0, 0, 0, 1, 0, 0], 5, 2), (1, 3))
        self.assertEqual(alarmed_windows([1, 1, 1], 5, 2), (0, 0))
        self.assertEqual(alarmed_windows([0, 1, 0, 1, 0], 5, 2), (1, 1))

    def test_invalid_rules_are_rejected(self):
        for window, minimum in ((0, 1), (5, 0), (5, 6)):
            with self.subTest(window=window, minimum=minimum), self.assertRaises(ValueError):
                alarmed_windows([1], window, minimum)

    def test_percentile_is_nearest_rank(self):
        self.assertEqual(percentile([30, 10, 20], 95), 30)
        self.assertEqual(percentile(list(range(1, 101)), 95), 95)


class ScoreTests(unittest.TestCase):
    def setUp(self):
        self.records = [
            record("fallen", [LYING], "f1", 100), record("fallen", [FLAT], "f2", 300),
            record("fallen", [], "f3", 200),
            record("normal", [UPRIGHT], "n1", 50), record("normal", [FLAT], "n2"),
        ]

    def test_frame_rates_depend_on_the_aspect_limit(self):
        loose = score(self.records, CAMERA, ZONE, 1.2, window=2, min_positive=1)
        strict = score(self.records, CAMERA, ZONE, 1.35, window=2, min_positive=1)
        self.assertAlmostEqual(loose["frame_recall"], 2 / 3)
        self.assertAlmostEqual(strict["frame_recall"], 1 / 3)
        self.assertEqual(strict["missed_fallen_frames"], ["f1", "f3"])
        self.assertEqual(strict["frame_false_alarm_rate"], 0.5)
        self.assertEqual(strict["flagged_normal_frames"], ["n2"])

    def test_event_rates_use_the_window_per_group(self):
        result = score(self.records, CAMERA, ZONE, 1.35, window=2, min_positive=1)
        self.assertEqual((result["fallen_windows"], result["event_recall"]), (2, 1.0))
        self.assertEqual((result["normal_windows"], result["event_false_alarm_rate"]), (1, 1.0))
        default = score(self.records, CAMERA, ZONE, 1.35)
        self.assertEqual((default["fallen_windows"], default["event_recall"]), (0, None))

    def test_summary_compares_limits_and_reports_model_time(self):
        summary = summarize(self.records, CAMERA, ZONE, aspects=(1.2, 1.35), window=2, min_positive=1)
        self.assertEqual([row["min_aspect"] for row in summary["results"]], [1.2, 1.35])
        self.assertEqual(summary["model_ms"], {"count": 4, "mean": 162.5, "p95": 300})

    def test_empty_groups_have_no_rate(self):
        result = score([record("fallen", [FLAT], "f1")], CAMERA, ZONE, 1.35)
        self.assertEqual((result["frame_recall"], result["frame_false_alarm_rate"]), (1.0, None))


if __name__ == "__main__":
    unittest.main()
