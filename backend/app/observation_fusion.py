from __future__ import annotations

from math import isfinite
from typing import Iterable

from .models import Observation, PositionSource, Sensor, Zone, ZoneType


# docs/ontology-schema-v1.1.md §6의 Observation 병합 기준.
FUSION_TIME_WINDOW_SECONDS = 1.0
FUSION_DISTANCE_METERS = 1.5
_GEOMETRY_EPSILON = 1e-9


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


def point_is_in_zone(observation: Observation, zone: Zone) -> bool:
    if observation.frame_id != zone.frame_id:
        return False
    ring = _polygon_ring(zone)
    if ring is None:
        return False
    point = (observation.position.x, observation.position.y)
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
