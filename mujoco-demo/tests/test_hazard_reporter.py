"""Check KEEP_OUT intrusion logic and the HazardEvent payload without ROS, MuJoCo or a backend."""

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hazard_reporter import (IntrusionTracker, build_hazard, camera_from_pose, keep_out_ring,
                             new_run_id, observation_id, point_in_ring, workers_in_zone)

SQUARE = [[-1, -1], [1, -1], [1, 1], [-1, 1], [-1, -1]]


def zone(**override):
    return {"zone_id": "keep-out", "zone_type": "KEEP_OUT", "frame_id": "world",
            "geometry": {"type": "Polygon", "coordinates": [SQUARE]}} | override


class HazardReporterTests(unittest.TestCase):
    def test_point_in_ring_counts_edges_as_inside(self):
        ring = keep_out_ring(zone())
        self.assertTrue(point_in_ring(0, 0, ring))
        self.assertTrue(point_in_ring(1, 0, ring))
        self.assertFalse(point_in_ring(1.01, 0, ring))

    def test_invalid_keep_out_zones_are_rejected(self):
        for override in ({"zone_type": "WORK"}, {"frame_id": "map"},
                         {"geometry": {"type": "Point", "coordinates": [0, 0]}},
                         {"geometry": {"type": "Polygon", "coordinates": [SQUARE[:-1]]}},
                         {"geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [0, 0], [0, 0]]]}}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                keep_out_ring(zone(**override))

    def test_contract_polygon_points_match_geojson(self):
        points = zone(geometry={"type": "polygon", "points": SQUARE[:-1]})
        self.assertEqual(keep_out_ring(points), keep_out_ring(zone()))
        closed = zone(geometry={"type": "polygon", "points": SQUARE})
        self.assertEqual(keep_out_ring(closed), keep_out_ring(zone()))
        with self.assertRaises(ValueError):
            keep_out_ring(zone(geometry={"type": "polygon", "points": []}))

    def test_worker_below_a_downward_camera_is_inside(self):
        # MuJoCo camera looks along its -z axis, so the identity rotation points at the floor.
        camera = camera_from_pose([0, 0, 3], [[1, 0, 0], [0, 1, 0], [0, 0, 1]], 60)
        centre = {"bbox_xyxy": [300, 200, 340, 240], "confidence": None}
        corner = {"bbox_xyxy": [0, 0, 20, 20], "confidence": None}
        positions, inside = workers_in_zone([centre, corner], 640, 480, camera, keep_out_ring(zone()))
        self.assertTrue(inside)
        self.assertEqual([p["in_zone"] for p in positions], [True, False])
        self.assertAlmostEqual(positions[0]["x"], 0.0)
        self.assertAlmostEqual(positions[0]["y"], 0.0)

    def test_one_camera_needs_two_consecutive_frames(self):
        tracker = IntrusionTracker()
        self.assertIsNone(tracker.update("cctv_1", True, 0.0, ["o1"]))
        self.assertIsNone(tracker.update("cctv_1", False, 0.1))
        self.assertIsNone(tracker.update("cctv_1", True, 0.2, ["o2"]))
        trigger = tracker.update("cctv_1", True, 0.3, ["o3"])
        self.assertEqual(trigger["sensor_id"], "cctv_1")
        self.assertEqual(trigger["observation_ids"], ["o2", "o3"])
        self.assertAlmostEqual(trigger["confidence"], 3 / 4)

    def test_confidence_uses_latest_five_frames_from_triggering_camera(self):
        tracker = IntrusionTracker()
        for index, detected in enumerate([True, False, True, False, True, True]):
            tracker.update("cctv_2", False, index)
            trigger = tracker.update("cctv_1", detected, index)

        self.assertEqual(trigger["sensor_id"], "cctv_1")
        self.assertAlmostEqual(trigger["confidence"], 3 / 5)

    def test_other_camera_missing_the_worker_does_not_block_trigger(self):
        tracker = IntrusionTracker()
        tracker.update("cctv_2", False, 0.0)
        tracker.update("cctv_1", True, 0.1, ["a"])
        tracker.update("cctv_2", False, 0.2)
        self.assertIsNotNone(tracker.update("cctv_1", True, 0.3, ["b"]))

    def test_one_event_per_entry_until_zone_is_clear(self):
        tracker = IntrusionTracker(["cctv_1"])
        tracker.update("cctv_1", True, 0.0)
        first = tracker.update("cctv_1", True, 0.1)
        tracker.mark_reported()
        self.assertIsNone(tracker.update("cctv_1", True, 0.2))
        self.assertIsNone(tracker.update("cctv_1", False, 1.0))  # 2초가 지나지 않음
        self.assertIsNone(tracker.update("cctv_1", True, 1.5))
        self.assertIsNone(tracker.update("cctv_1", False, 3.6))  # 1.5초 이후 2초 넘게 비어 진입 종료
        tracker.mark_clearance_reported()
        tracker.update("cctv_1", True, 4.0)
        second = tracker.update("cctv_1", True, 4.1)
        self.assertNotEqual(first["hazard_id"], second["hazard_id"])

    def test_clear_entry_emits_operator_pending_evidence(self):
        tracker = IntrusionTracker(["cctv_1", "cctv_2"])
        tracker.update("cctv_1", True, 0.0)
        trigger = tracker.update("cctv_1", True, 0.1)
        tracker.mark_reported()
        tracker.update("cctv_1", False, 2.2)
        observed_at = datetime(2026, 11, 25, tzinfo=timezone.utc)
        tracker.update("cctv_2", False, 2.3, detected_at=observed_at)

        clearance = tracker.clearance()

        self.assertEqual(clearance["hazard_id"], trigger["hazard_id"])
        self.assertEqual(clearance["source_sensor_ids"], ["cctv_1", "cctv_2"])
        self.assertEqual(clearance["clear_duration_seconds"], 2.0)
        self.assertEqual(clearance["observed_at"], observed_at.isoformat())
        tracker.mark_clearance_reported()
        self.assertIsNone(tracker.clearance())

    def test_pending_clearance_uses_new_clear_frames_and_is_cancelled_on_reentry(self):
        tracker = IntrusionTracker(["cctv_1"])
        tracker.update("cctv_1", True, 0.0)
        hazard = tracker.update("cctv_1", True, 0.1)
        tracker.mark_reported()
        first = datetime(2026, 11, 30, 7, 0, 2, tzinfo=timezone.utc)
        tracker.update("cctv_1", False, 2.2, detected_at=first)

        newer = first.replace(second=3)
        tracker.update("cctv_1", False, 3.2, detected_at=newer)
        self.assertEqual(tracker.clearance()["observed_at"], newer.isoformat())
        self.assertEqual(tracker.clearance()["hazard_id"], hazard["hazard_id"])

        self.assertIsNone(tracker.update("cctv_1", True, 3.3))
        self.assertIsNone(tracker.clearance())
        tracker.update("cctv_1", False, 5.4, detected_at=newer.replace(second=5))
        self.assertEqual(tracker.clearance()["hazard_id"], hazard["hazard_id"])

    def test_failed_report_is_retried_with_the_same_hazard_id(self):
        tracker = IntrusionTracker(["cctv_1"])
        tracker.update("cctv_1", True, 0.0)
        first = tracker.update("cctv_1", True, 0.1)
        retry = tracker.update("cctv_1", True, 0.2)
        self.assertTrue(first["hazard_id"].startswith("hazard-"))
        self.assertEqual(first["hazard_id"], retry["hazard_id"])

    def test_retry_resends_the_first_trigger_evidence(self):
        # PR #41 리뷰: cctv_1 두 프레임으로 트리거 → 등록 실패 → cctv_2 미탐지 프레임에서 재시도
        tracker = IntrusionTracker(["cctv_1", "cctv_2"])
        at = datetime(2026, 11, 5, tzinfo=timezone.utc)
        tracker.update("cctv_1", True, 0.0, ["a"], detected_at=at)
        first = tracker.update("cctv_1", True, 0.1, ["b"], detected_at=at)
        retry = tracker.update("cctv_2", False, 0.2, detected_at=datetime(2026, 11, 6, tzinfo=timezone.utc))
        self.assertEqual(retry, first)
        hazard = build_hazard("keep-out", ["robot-01"], retry)
        self.assertEqual(hazard["source_observation_ids"], ["a", "b"])
        self.assertEqual(hazard["confidence"], 1.0)
        self.assertEqual(hazard["detected_at"], "2026-11-05T00:00:00+00:00")

    def test_unreported_entry_is_kept_until_registered(self):
        tracker = IntrusionTracker(["cctv_1"])
        tracker.update("cctv_1", True, 0.0)
        first = tracker.update("cctv_1", True, 0.1)
        # 등록 실패가 이어지는 동안 작업자가 나가도 같은 사건을 계속 재시도한다
        retry = tracker.update("cctv_1", False, 5.0)
        self.assertEqual(retry["hazard_id"], first["hazard_id"])
        tracker.mark_reported()
        self.assertIsNone(tracker.update("cctv_1", False, 5.1))

    def test_stalled_camera_does_not_end_the_entry(self):
        tracker = IntrusionTracker(["cctv_1", "cctv_2"])
        tracker.update("cctv_1", True, 0.0)
        first = tracker.update("cctv_1", True, 0.1)
        tracker.mark_reported()
        # cctv_2는 한 번도 결과를 내지 않음: cctv_1이 계속 비어 있어도 관측 불가로 보고 진입을 유지
        self.assertIsNone(tracker.update("cctv_1", False, 5.0))
        tracker.update("cctv_1", True, 5.1)
        self.assertIsNone(tracker.update("cctv_1", True, 5.2))
        # cctv_2가 마지막 목격 뒤 프레임을 내고 2초가 지나야 진입이 끝남
        tracker.update("cctv_2", False, 5.3)
        self.assertIsNone(tracker.update("cctv_1", False, 7.0))
        tracker.update("cctv_1", False, 7.2)
        tracker.mark_clearance_reported()
        tracker.update("cctv_1", True, 7.3)
        second = tracker.update("cctv_1", True, 7.4)
        self.assertNotEqual(first["hazard_id"], second["hazard_id"])

    def test_hazard_payload_matches_team_decision(self):
        trigger = {"hazard_id": "hazard-fixed", "sensor_id": "cctv_1", "confidence": 0.6666,
                   "observation_ids": ["o1"]}
        at = datetime(2026, 11, 5, tzinfo=timezone.utc)
        hazard = build_hazard("keep-out", ["robot-01"], trigger, at)
        self.assertEqual(hazard["hazard_id"], "hazard-fixed")
        self.assertEqual(hazard["hazard_type"], "WORKER_INTRUSION")
        self.assertEqual(hazard["severity"], "CRITICAL")
        self.assertEqual(hazard["related_robot_ids"], ["robot-01"])
        self.assertEqual(hazard["zone_id"], "keep-out")
        self.assertEqual(hazard["confidence"], 0.667)
        self.assertEqual(hazard["detected_at"], "2026-11-05T00:00:00+00:00")
        self.assertNotIn("status", hazard)

    def test_observation_id_is_stable(self):
        self.assertEqual(observation_id("run-a", "cctv_1", 1, 2, 0), observation_id("run-a", "cctv_1", 1, 2, 0))
        self.assertNotEqual(observation_id("run-a", "cctv_1", 1, 2, 0), observation_id("run-a", "cctv_2", 1, 2, 0))

    def test_observation_id_differs_between_runs_with_the_same_stamp(self):
        # 시뮬레이션 시각은 실행마다 0부터 다시 시작한다.
        self.assertNotEqual(observation_id("run-a", "cctv_1", 0, 0, 0), observation_id("run-b", "cctv_1", 0, 0, 0))

    def test_run_id_is_unique_per_start_and_shows_the_start_time(self):
        now = datetime(2026, 11, 25, 1, 2, 3, tzinfo=timezone.utc)
        first, second = new_run_id(now), new_run_id(now)
        self.assertTrue(first.startswith("run-20261125T010203Z-"))
        self.assertNotEqual(first, second)

if __name__ == "__main__":
    unittest.main()
