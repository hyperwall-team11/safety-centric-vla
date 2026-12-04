from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from math import dist, isfinite
from typing import Iterable, Mapping, MutableMapping

from .models import (
    DetectedType,
    HazardEvent,
    HazardSeverity,
    HazardStatus,
    HazardType,
    Observation,
    PositionSource,
    Robot,
    Sensor,
    Zone,
    ZoneType,
)


# docs/ontology-schema-v1.1.md §6의 Observation 병합 기준.
FUSION_TIME_WINDOW_SECONDS = 1.0
FUSION_DISTANCE_METERS = 1.5
_GEOMETRY_EPSILON = 1e-9


class FusionStatus(str, Enum):
    NO_HAZARD = "NO_HAZARD"
    UNMAPPED = "UNMAPPED"
    OPENED = "OPENED"
    MERGED = "MERGED"


@dataclass(frozen=True)
class ObservationFusionResult:
    status: FusionStatus
    hazard: HazardEvent | None
    missing_sensor_ids: tuple[str, ...] = ()


def _xy(value: object) -> tuple[float, float]:
    if (
        not isinstance(value, (list, tuple))
        or len(value) < 2
        or isinstance(value[0], bool)
        or isinstance(value[1], bool)
        or not isinstance(value[0], (int, float))
        or not isinstance(value[1], (int, float))
        or not isfinite(value[0])
        or not isfinite(value[1])
    ):
        raise ValueError("유효한 2차원 좌표가 아닙니다.")
    return float(value[0]), float(value[1])


def _cross(
    start: tuple[float, float],
    end: tuple[float, float],
    point: tuple[float, float],
) -> float:
    return (
        (end[0] - start[0]) * (point[1] - start[1])
        - (end[1] - start[1]) * (point[0] - start[0])
    )


def _on_segment(
    point: tuple[float, float],
    start: tuple[float, float],
    end: tuple[float, float],
) -> bool:
    return (
        abs(_cross(start, end, point)) <= _GEOMETRY_EPSILON
        and min(start[0], end[0]) - _GEOMETRY_EPSILON
        <= point[0]
        <= max(start[0], end[0]) + _GEOMETRY_EPSILON
        and min(start[1], end[1]) - _GEOMETRY_EPSILON
        <= point[1]
        <= max(start[1], end[1]) + _GEOMETRY_EPSILON
    )


def _polygon_ring(zone: Zone) -> list[tuple[float, float]] | None:
    geometry = zone.geometry
    try:
        if geometry.get("type") == "polygon":
            raw_points = geometry.get("points")
        elif geometry.get("type") == "Polygon":
            coordinates = geometry.get("coordinates")
            if not isinstance(coordinates, list) or len(coordinates) != 1:
                return None
            raw_points = coordinates[0]
        else:
            return None
        if not isinstance(raw_points, list):
            return None
        ring = [_xy(point) for point in raw_points]
    except (TypeError, ValueError):
        return None
    if ring and ring[0] != ring[-1]:
        ring.append(ring[0])
    if len(ring) < 4 or len(set(ring[:-1])) < 3:
        return None
    area_twice = sum(
        _cross((0.0, 0.0), ring[index], ring[index + 1])
        for index in range(len(ring) - 1)
    )
    return ring if abs(area_twice) > _GEOMETRY_EPSILON else None


def position_is_in_zone(
    *,
    frame_id: str,
    x: float,
    y: float,
    zone: Zone,
) -> bool:
    if frame_id != zone.frame_id:
        return False
    ring = _polygon_ring(zone)
    if ring is None:
        return False
    point = (x, y)
    inside = False
    for start, end in zip(ring, ring[1:]):
        if _on_segment(point, start, end):
            return True
        if (start[1] > point[1]) != (end[1] > point[1]):
            intersection_x = start[0] + (
                (point[1] - start[1])
                * (end[0] - start[0])
                / (end[1] - start[1])
            )
            if point[0] < intersection_x:
                inside = not inside
    return inside


def point_is_in_zone(observation: Observation, zone: Zone) -> bool:
    return position_is_in_zone(
        frame_id=observation.frame_id,
        x=observation.position.x,
        y=observation.position.y,
        zone=zone,
    )


def resolve_observation_zone(
    observation: Observation,
    sensor: Sensor,
    zones: Iterable[Zone],
) -> Zone | None:
    """Resolve an Observation conservatively to one registered Zone.

    WORLD observations use polygon containment. If zones overlap, KEEP_OUT is
    selected first so a broader work-zone polygon cannot hide an intrusion.
    ZONE_MAPPED observations are usable only when the sensor covers exactly one
    registered zone. IMAGE_ONLY data remains stored but cannot create a spatial
    HazardEvent.
    """

    zone_list = list(zones)
    if observation.position_source == PositionSource.WORLD:
        candidates = [
            zone for zone in zone_list if point_is_in_zone(observation, zone)
        ]
        candidates.sort(
            key=lambda zone: (
                0 if zone.zone_type == ZoneType.KEEP_OUT else 1,
                zone.zone_id,
            )
        )
        return candidates[0] if candidates else None
    if observation.position_source == PositionSource.ZONE_MAPPED:
        covered = [
            zone for zone in zone_list if zone.zone_id in sensor.covered_zone_ids
        ]
        return covered[0] if len(covered) == 1 else None
    return None


def _observations_are_close(
    first: Observation,
    second: Observation,
) -> bool:
    if abs((first.timestamp - second.timestamp).total_seconds()) > FUSION_TIME_WINDOW_SECONDS:
        return False
    if (
        first.position_source == PositionSource.WORLD
        and second.position_source == PositionSource.WORLD
    ):
        return dist(
            (first.position.x, first.position.y, first.position.z),
            (second.position.x, second.position.y, second.position.z),
        ) <= FUSION_DISTANCE_METERS
    return True


def _matching_hazard(
    observation: Observation,
    zone: Zone,
    observations: Mapping[str, Observation],
    hazards: Iterable[HazardEvent],
) -> HazardEvent | None:
    candidates: list[tuple[object, HazardEvent]] = []
    for hazard in hazards:
        if (
            hazard.hazard_type != HazardType.WORKER_INTRUSION
            or hazard.status == HazardStatus.RESOLVED
            or hazard.zone_id != zone.zone_id
        ):
            continue
        source_observations = [
            observations[source_id]
            for source_id in hazard.source_observation_ids
            if source_id in observations
        ]
        matching_sources = [
            source
            for source in source_observations
            if _observations_are_close(observation, source)
        ]
        if matching_sources:
            candidates.append(
                (max(source.timestamp for source in matching_sources), hazard)
            )
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def _missing_covering_sensors(
    hazard: HazardEvent,
    zone: Zone,
    sensors: Iterable[Sensor],
    observations: Mapping[str, Observation],
) -> tuple[str, ...]:
    covering_ids = {
        candidate.sensor_id
        for candidate in sensors
        if zone.zone_id in candidate.covered_zone_ids
    }
    latest_observed_at = hazard.last_observed_at or hazard.detected_at
    confirming_ids = {
        source.sensor_id
        for source_id in hazard.source_observation_ids
        if (source := observations.get(source_id)) is not None
        and (latest_observed_at - source.timestamp).total_seconds() <= FUSION_TIME_WINDOW_SECONDS
    }
    return tuple(sorted(covering_ids - confirming_ids))


def fuse_observation(
    observation: Observation,
    sensor: Sensor,
    *,
    sensors: Iterable[Sensor],
    robots: Iterable[Robot] = (),
    zones: Iterable[Zone],
    observations: Mapping[str, Observation],
    hazards: MutableMapping[str, HazardEvent],
) -> ObservationFusionResult:
    """Fuse one raw Observation into a conservative worker-intrusion event.

    A single CCTV detection in a KEEP_OUT Zone opens CRITICAL immediately.
    Other covering cameras are reported as missing evidence but never downgrade
    or suppress that event. This implements OR fusion and keeps camera gaps
    fail-closed instead of interpreting missing detections as a clear scene.
    """

    zone = resolve_observation_zone(observation, sensor, zones)
    if zone is None:
        return ObservationFusionResult(status=FusionStatus.UNMAPPED, hazard=None)
    if (
        observation.detected_type != DetectedType.WORKER
        or zone.zone_type != ZoneType.KEEP_OUT
    ):
        return ObservationFusionResult(status=FusionStatus.NO_HAZARD, hazard=None)

    related_robot_ids = sorted(
        robot.robot_id
        for robot in robots
        if position_is_in_zone(
            frame_id=robot.pose.frame_id,
            x=robot.pose.position.x,
            y=robot.pose.position.y,
            zone=zone,
        )
    )
    hazard = _matching_hazard(
        observation,
        zone,
        observations,
        hazards.values(),
    )
    if hazard is None:
        hazard = HazardEvent(
            hazard_type=HazardType.WORKER_INTRUSION,
            severity=HazardSeverity.CRITICAL,
            source_observation_ids=[observation.observation_id],
            related_robot_ids=related_robot_ids,
            related_worker_ids=(
                [] if observation.track_id is None else [observation.track_id]
            ),
            zone_id=zone.zone_id,
            status=HazardStatus.OPEN,
            confidence=observation.confidence,
            detected_at=observation.timestamp,
            last_observed_at=observation.timestamp,
        )
        hazards[hazard.hazard_id] = hazard
        fusion_status = FusionStatus.OPENED
    else:
        if observation.observation_id not in hazard.source_observation_ids:
            hazard.source_observation_ids.append(observation.observation_id)
        if (
            observation.track_id is not None
            and observation.track_id not in hazard.related_worker_ids
        ):
            hazard.related_worker_ids.append(observation.track_id)
        hazard.related_robot_ids = sorted(
            set(hazard.related_robot_ids) | set(related_robot_ids)
        )
        hazard.confidence = max(hazard.confidence, observation.confidence)
        hazard.last_observed_at = max(
            hazard.last_observed_at or observation.timestamp,
            observation.timestamp,
        )
        hazard.status = HazardStatus.OPEN
        hazard.resolved_at = None
        hazard.resolved_by = None
        fusion_status = FusionStatus.MERGED

    return ObservationFusionResult(
        status=fusion_status,
        hazard=hazard,
        missing_sensor_ids=_missing_covering_sensors(
            hazard,
            zone,
            sensors,
            observations,
        ),
    )
