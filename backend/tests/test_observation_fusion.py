from datetime import datetime, timezone

from app.models import Observation, Sensor, Zone
from app.observation_fusion import point_is_in_zone, resolve_observation_zone


NOW = datetime(2026, 11, 29, 9, 0, tzinfo=timezone.utc)


def sensor(*, covered_zone_ids: list[str]) -> Sensor:
    return Sensor.model_validate({
        "sensor_id": "cctv-01",
        "sensor_type": "CCTV",
        "source_uri": "rtsp://cctv-01",
        "frame_id": "camera-01",
        "pose": {
            "frame_id": "world",
            "position": {"x": 0, "y": 0, "z": 3},
            "orientation": {"x": 0, "y": 0, "z": 0, "w": 1},
        },
        "status": "ONLINE",
        "mounted_robot_id": None,
        "covered_zone_ids": covered_zone_ids,
        "calibrated": True,
    })


def zone(zone_id: str, zone_type: str, points: list[list[float]]) -> Zone:
    return Zone.model_validate({
        "zone_id": zone_id,
        "zone_type": zone_type,
        "geometry": {"type": "polygon", "points": points},
        "frame_id": "world",
        "minimum_safety_distance": 1.2,
    })


def observation(*, source: str = "WORLD", x: float = 1, y: float = 1) -> Observation:
    return Observation.model_validate({
        "observation_id": "obs-01",
        "sensor_id": "cctv-01",
        "timestamp": NOW,
        "detected_type": "WORKER",
        "position": {"x": x, "y": y, "z": 0},
        "frame_id": "world",
        "confidence": 0.9,
        "track_id": "worker-01",
        "position_source": source,
    })


def test_world_position_resolves_polygon_boundary_and_interior() -> None:
    target = zone("keep-out", "KEEP_OUT", [[0, 0], [2, 0], [2, 2], [0, 2]])

    assert point_is_in_zone(observation(x=1, y=1), target)
    assert point_is_in_zone(observation(x=0, y=1), target)
    assert not point_is_in_zone(observation(x=3, y=1), target)


def test_keep_out_zone_wins_when_registered_polygons_overlap() -> None:
    work = zone("work", "WORK", [[-2, -2], [3, -2], [3, 3], [-2, 3]])
    keep_out = zone("keep-out", "KEEP_OUT", [[0, 0], [2, 0], [2, 2], [0, 2]])

    resolved = resolve_observation_zone(
        observation(),
        sensor(covered_zone_ids=["work", "keep-out"]),
        [work, keep_out],
    )

    assert resolved is not None
    assert resolved.zone_id == "keep-out"


def test_zone_mapped_requires_one_unambiguous_covered_zone() -> None:
    first = zone("zone-a", "WORK", [[0, 0], [2, 0], [2, 2], [0, 2]])
    second = zone("zone-b", "WORK", [[3, 0], [5, 0], [5, 2], [3, 2]])
    mapped = observation(source="ZONE_MAPPED")

    assert resolve_observation_zone(
        mapped,
        sensor(covered_zone_ids=["zone-a"]),
        [first, second],
    ) == first
    assert resolve_observation_zone(
        mapped,
        sensor(covered_zone_ids=["zone-a", "zone-b"]),
        [first, second],
    ) is None


def test_image_only_observation_is_not_spatially_resolved() -> None:
    target = zone("zone-a", "WORK", [[0, 0], [2, 0], [2, 2], [0, 2]])

    assert resolve_observation_zone(
        observation(source="IMAGE_ONLY"),
        sensor(covered_zone_ids=["zone-a"]),
        [target],
    ) is None
