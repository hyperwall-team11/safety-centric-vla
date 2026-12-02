from datetime import datetime, timedelta, timezone

from app.models import Observation, Robot, Sensor, Zone
from app.observation_fusion import (
    FusionStatus,
    fuse_observation,
    point_is_in_zone,
    resolve_observation_zone,
)


NOW = datetime(2026, 11, 29, 9, 0, tzinfo=timezone.utc)


def sensor(
    *,
    sensor_id: str = "cctv-01",
    covered_zone_ids: list[str],
) -> Sensor:
    return Sensor.model_validate({
        "sensor_id": sensor_id,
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


def observation(
    *,
    observation_id: str = "obs-01",
    sensor_id: str = "cctv-01",
    source: str = "WORLD",
    x: float = 1,
    y: float = 1,
    timestamp: datetime = NOW,
    confidence: float = 0.9,
) -> Observation:
    return Observation.model_validate({
        "observation_id": observation_id,
        "sensor_id": sensor_id,
        "timestamp": timestamp,
        "detected_type": "WORKER",
        "position": {"x": x, "y": y, "z": 0},
        "frame_id": "world",
        "confidence": confidence,
        "track_id": "worker-01",
        "position_source": source,
    })


def robot(*, x: float = 1, y: float = 1) -> Robot:
    return Robot.model_validate({
        "robot_id": "robot-01",
        "robot_type": "MOBILE",
        "control_adapter": "mock-mobile-adapter",
        "status": "IDLE",
        "pose": {
            "frame_id": "world",
            "position": {"x": x, "y": y, "z": 0},
            "orientation": {"x": 0, "y": 0, "z": 0, "w": 1},
        },
        "velocity": {"x": 0, "y": 0, "z": 0},
        "motion_limits": {"max_speed": 1, "max_acceleration": 0.5},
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


def test_one_cctv_opens_critical_intrusion_without_waiting_for_second() -> None:
    keep_out = zone("keep-out", "KEEP_OUT", [[0, 0], [2, 0], [2, 2], [0, 2]])
    first_sensor = sensor(sensor_id="cctv-01", covered_zone_ids=["keep-out"])
    second_sensor = sensor(sensor_id="cctv-02", covered_zone_ids=["keep-out"])
    detected = observation()
    observations = {detected.observation_id: detected}
    hazards = {}

    result = fuse_observation(
        detected,
        first_sensor,
        sensors=[first_sensor, second_sensor],
        robots=[robot()],
        zones=[keep_out],
        observations=observations,
        hazards=hazards,
    )

    assert result.status == FusionStatus.OPENED
    assert result.hazard is not None
    assert result.hazard.severity == "CRITICAL"
    assert result.hazard.hazard_type == "WORKER_INTRUSION"
    assert result.hazard.related_robot_ids == ["robot-01"]
    assert result.missing_sensor_ids == ("cctv-02",)
    assert list(hazards) == [result.hazard.hazard_id]


def test_second_cctv_merges_within_schema_time_and_distance() -> None:
    keep_out = zone("keep-out", "KEEP_OUT", [[0, 0], [4, 0], [4, 4], [0, 4]])
    first_sensor = sensor(sensor_id="cctv-01", covered_zone_ids=["keep-out"])
    second_sensor = sensor(sensor_id="cctv-02", covered_zone_ids=["keep-out"])
    first = observation(confidence=0.7)
    second = observation(
        observation_id="obs-02",
        sensor_id="cctv-02",
        x=2.5,
        timestamp=NOW + timedelta(seconds=1),
        confidence=0.95,
    )
    observations = {first.observation_id: first}
    hazards = {}
    opened = fuse_observation(
        first,
        first_sensor,
        sensors=[first_sensor, second_sensor],
        zones=[keep_out],
        observations=observations,
        hazards=hazards,
    )
    observations[second.observation_id] = second

    merged = fuse_observation(
        second,
        second_sensor,
        sensors=[first_sensor, second_sensor],
        zones=[keep_out],
        observations=observations,
        hazards=hazards,
    )

    assert merged.status == FusionStatus.MERGED
    assert merged.hazard is opened.hazard
    assert merged.hazard is not None
    assert merged.hazard.source_observation_ids == ["obs-01", "obs-02"]
    assert merged.hazard.confidence == 0.95
    assert merged.hazard.last_observed_at == second.timestamp
    assert merged.missing_sensor_ids == ()


def test_camera_evidence_expires_without_suppressing_the_active_hazard() -> None:
    keep_out = zone("keep-out", "KEEP_OUT", [[0, 0], [3, 0], [3, 3], [0, 3]])
    cameras = {
        sensor_id: sensor(sensor_id=sensor_id, covered_zone_ids=["keep-out"])
        for sensor_id in ("cctv-01", "cctv-02")
    }
    detections = (
        observation(),
        observation(observation_id="obs-02", sensor_id="cctv-02",
                    timestamp=NOW + timedelta(seconds=1)),
        observation(observation_id="obs-03", sensor_id="cctv-02",
                    timestamp=NOW + timedelta(seconds=1, microseconds=1)),
    )
    observations = {}
    hazards = {}
    results = []
    for detected in detections:
        observations[detected.observation_id] = detected
        results.append(fuse_observation(
            detected,
            cameras[detected.sensor_id],
            sensors=cameras.values(),
            robots=[],
            zones=[keep_out],
            observations=observations,
            hazards=hazards,
        ))

    assert results[0].missing_sensor_ids == ("cctv-02",)
    assert results[1].missing_sensor_ids == ()
    assert results[2].missing_sensor_ids == ("cctv-01",)
    assert results[2].status == FusionStatus.MERGED
    assert len(hazards) == 1
    hazard = results[2].hazard
    assert hazard is not None
    assert hazard.severity == "CRITICAL"
    assert hazard.source_observation_ids == ["obs-01", "obs-02", "obs-03"]


def test_world_detections_outside_distance_create_separate_hazards() -> None:
    keep_out = zone("keep-out", "KEEP_OUT", [[0, 0], [5, 0], [5, 5], [0, 5]])
    camera = sensor(covered_zone_ids=["keep-out"])
    first = observation(x=0.5)
    far = observation(observation_id="obs-far", x=3.0)
    observations = {first.observation_id: first}
    hazards = {}
    fuse_observation(
        first,
        camera,
        sensors=[camera],
        zones=[keep_out],
        observations=observations,
        hazards=hazards,
    )
    observations[far.observation_id] = far

    result = fuse_observation(
        far,
        camera,
        sensors=[camera],
        zones=[keep_out],
        observations=observations,
        hazards=hazards,
    )

    assert result.status == FusionStatus.OPENED
    assert len(hazards) == 2


def test_detections_outside_time_window_create_separate_hazards() -> None:
    keep_out = zone("keep-out", "KEEP_OUT", [[0, 0], [3, 0], [3, 3], [0, 3]])
    camera = sensor(covered_zone_ids=["keep-out"])
    first = observation()
    late = observation(
        observation_id="obs-late",
        timestamp=NOW + timedelta(seconds=1, microseconds=1),
    )
    observations = {first.observation_id: first}
    hazards = {}
    fuse_observation(
        first,
        camera,
        sensors=[camera],
        zones=[keep_out],
        observations=observations,
        hazards=hazards,
    )
    observations[late.observation_id] = late

    result = fuse_observation(
        late,
        camera,
        sensors=[camera],
        zones=[keep_out],
        observations=observations,
        hazards=hazards,
    )

    assert result.status == FusionStatus.OPENED
    assert len(hazards) == 2


def test_worker_in_work_zone_does_not_create_intrusion_hazard() -> None:
    work = zone("work", "WORK", [[0, 0], [2, 0], [2, 2], [0, 2]])
    camera = sensor(covered_zone_ids=["work"])
    detected = observation()
    hazards = {}

    result = fuse_observation(
        detected,
        camera,
        sensors=[camera],
        zones=[work],
        observations={detected.observation_id: detected},
        hazards=hazards,
    )

    assert result.status == FusionStatus.NO_HAZARD
    assert result.hazard is None
    assert hazards == {}
