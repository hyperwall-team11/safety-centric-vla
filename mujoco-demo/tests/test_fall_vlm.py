"""Check the fallen-worker filter and crop geometry without the VLM or a GPU."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image

from fall_vlm import LYING_ASPECT_RATIO, analyze, fallen_workers, is_person_label, project_point, zone_crop

# 4 m 위에서 바닥을 내려다보는 카메라. 영상 중심이 월드 원점이다.
CAMERA = {"width": 640, "height": 480, "pos": [0, 0, 4], "fovy": 60,
          "mat": [1, 0, 0, 0, 1, 0, 0, 0, 1]}
ZONE = [(-1, -1), (1, -1), (1, 1), (-1, 1)]
BOUNDS = zone_crop(CAMERA, ZONE)


def crop_box(x1, y1, x2, y2):
    """Full-image pixel box in the crop's coordinates, as Florence-2 returns it."""
    left, top, _, _ = BOUNDS
    return [x1 - left, y1 - top, x2 - left, y2 - top]


def found(labels, boxes, **kwargs):
    return fallen_workers({"labels": labels, "bboxes": [crop_box(*box) for box in boxes]},
                          CAMERA, ZONE, BOUNDS, **kwargs)


class FakeDetector:
    def __init__(self, prediction):
        self.prediction = prediction
        self.sizes = []

    def detect(self, image):
        self.sizes.append(image.size)
        return self.prediction


class FallenWorkerTests(unittest.TestCase):
    def test_upright_person_and_cardboard_do_not_count_as_fallen_workers(self):
        self.assertEqual(project_point((0, 0, 0), CAMERA), (320, 240))
        lying, upright = (275, 227, 360, 251), (309, 188, 332, 271)
        result = found(["person", "worker", "cardboard box"], [lying, upright, lying])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["bbox_xyxy"], [275, 227, 360, 251])

    def test_aspect_ratio_boundary(self):
        self.assertEqual(LYING_ASPECT_RATIO, 1.35)
        self.assertEqual(len(found(["person"], [(250, 190, 385, 290)])), 1)  # 135/100
        self.assertEqual(found(["person"], [(250, 190, 384, 290)]), [])  # 134/100
        self.assertEqual(len(found(["person"], [(250, 190, 370, 290)], min_aspect=1.2)), 1)

    def test_person_labels_are_matched_case_insensitively(self):
        lying = (275, 227, 360, 251)
        result = found(["A Worker", "HUMAN", "forklift"], [lying, lying, lying])
        self.assertEqual([item["label"] for item in result], ["A Worker", "HUMAN"])

    def test_robot_arm_and_other_words_containing_man_are_not_people(self):
        lying = (275, 227, 360, 251)
        labels = ["robot manipulator", "Mannequin", "manual cart", "A woman", "two men"]
        result = found(labels, [lying] * len(labels))
        self.assertEqual([item["label"] for item in result], ["A woman", "two men"])

    def test_person_label_matches_whole_words_only(self):
        for label in ("A person", "a worker in a vest", "HUMAN", "a man lying on the floor"):
            with self.subTest(label=label):
                self.assertTrue(is_person_label(label))
        for label in ("manipulator", "humanoid robot", "workstation", "an orange safety vest", ""):
            with self.subTest(label=label):
                self.assertFalse(is_person_label(label))

    def test_lying_person_outside_the_floor_zone_is_ignored(self):
        # 상자 하단 중앙이 x≈1.03 m로 구역(|x| ≤ 1 m) 밖이다.
        self.assertEqual(found(["person"], [(400, 230, 455, 250)]), [])
        inside = found(["person"], [(300, 230, 355, 250)])
        self.assertTrue(-1 <= inside[0]["ground"]["x"] <= 1 and -1 <= inside[0]["ground"]["y"] <= 1)

    def test_boxes_outside_the_crop_or_malformed_are_dropped(self):
        _, _, right, _ = BOUNDS
        outside = {"labels": ["person", "person"],
                   "bboxes": [[0, 0, right + 50, 20], [1, 2, 3]]}
        self.assertEqual(fallen_workers(outside, CAMERA, ZONE, BOUNDS), [])


class GeometryTests(unittest.TestCase):
    def test_point_behind_the_camera_is_rejected(self):
        with self.assertRaises(ValueError):
            project_point((0, 0, 5), CAMERA)

    def test_zone_outside_the_image_is_rejected(self):
        with self.assertRaises(ValueError):
            zone_crop(CAMERA, [(100, 100), (101, 100), (101, 101), (100, 101)])

    def test_crop_covers_the_zone_up_to_worker_height(self):
        left, top, right, bottom = BOUNDS
        for x, y in ZONE:
            u, v = project_point((x, y, 0.0), CAMERA)
            self.assertTrue(left <= u <= right and top <= v <= bottom)
        self.assertTrue(0 <= left < right <= 640 and 0 <= top < bottom <= 480)


class AnalyzeTests(unittest.TestCase):
    def frames(self, directory, size, count=2):
        paths = []
        for index in range(count):
            path = Path(directory) / f"frame-{index}.png"
            Image.new("RGB", size).save(path)
            paths.append(path)
        return paths

    def test_each_frame_gets_the_cropped_view_and_full_image_boxes(self):
        detector = FakeDetector({"labels": ["person"], "bboxes": [crop_box(275, 227, 360, 251)]})
        with tempfile.TemporaryDirectory() as directory:
            result = analyze(self.frames(directory, (640, 480)), CAMERA, ZONE, detector)
        left, top, right, bottom = BOUNDS
        self.assertEqual(detector.sizes, [(right - left, bottom - top)] * 2)
        self.assertEqual([[box["bbox_xyxy"] for box in frame] for frame in result],
                         [[[275, 227, 360, 251]]] * 2)

    def test_frame_size_must_match_the_calibration(self):
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(ValueError):
            analyze(self.frames(directory, (320, 240), 1), CAMERA, ZONE, FakeDetector({}))


if __name__ == "__main__":
    unittest.main()
