"""Project AMR detections using the camera and base poses from the rendered frame."""
import math

from observation_export import ROTATION_CONVENTION, ground_position


def ground_observations(people, width, height, intrinsics, camera_position, optical_quaternion, robot_position):
    x, y, z, w = optical_quaternion
    length = math.hypot(x, y, z, w)
    if not math.isfinite(length) or length == 0 or not all(map(math.isfinite, robot_position)):
        return []
    x, y, z, w = (part / length for part in (x, y, z, w))
    optical = (
        (1 - 2 * (y*y + z*z), 2 * (x*y - z*w), 2 * (x*z + y*w)),
        (2 * (x*y + z*w), 1 - 2 * (x*x + z*z), 2 * (y*z - x*w)),
        (2 * (x*z - y*w), 2 * (y*z + x*w), 1 - 2 * (x*x + y*y)),
    )
    calibration = {
        "rotation_convention": ROTATION_CONVENTION,
        "rotation_cam_to_world": [(a, -b, -c) for a, b, c in optical],
        "position_m": camera_position, "intrinsics": intrinsics, "ground_plane_z_m": 0,
    }
    positions = []
    for person in people:
        box = person["bbox_xyxy"]
        if box[3] >= height - 1:
            continue  # 영상 아래로 잘린 발은 바닥 교점으로 쓸 수 없다.
        try:
            point = ground_position(box, width, height, calibration)
        except ValueError:
            continue
        distance = math.hypot(point["x"] - robot_position[0], point["y"] - robot_position[1])
        person["estimated_distance_m"] = distance
        positions.append(point)
    return positions
