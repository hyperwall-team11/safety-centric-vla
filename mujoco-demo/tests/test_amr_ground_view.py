from datetime import datetime, timedelta, timezone

import pytest

from amr_ground_view import ground_observations
from perception_feed import WorkerFusion


def test_projects_feet_and_measures_from_the_base():
    person = {"bbox_xyxy": [40, 30, 60, 50]}
    # Optics point downward, with world +x aligned to the image's right axis.
    observed = ground_observations([person], 100, 100,
                                   {"fx": 100, "fy": 100, "cx": 50, "cy": 50},
                                   (3, 4, 2), (1, 0, 0, 0), (0, 0, 0))
    assert observed[0] == pytest.approx({"x": 3, "y": 4, "z": 0})
    assert person["estimated_distance_m"] == pytest.approx(5)


def test_excludes_people_whose_feet_are_cut_off():
    person = {"bbox_xyxy": [40, 30, 60, 100]}
    assert ground_observations([person], 100, 100, {},
                               (3, 4, 2), (1, 0, 0, 0), (0, 0, 0)) == []
    assert "estimated_distance_m" not in person


def test_diagnostic_merge_exposes_sources_and_expires_old_observations():
    fusion = WorkerFusion([])
    now = datetime.now(timezone.utc)
    fusion.update("cctv_2", now, [{"x": 3.1, "y": 4, "z": 0}])
    fusion.update("amr_camera", now, [{"x": 3, "y": 4, "z": 0}])
    workers = fusion.snapshot(now, only_new=False)["workers"]
    assert len(workers) == 1
    assert workers[0]["source_sensor_ids"] == ["amr_camera", "cctv_2"]
    assert fusion.snapshot(now, only_new=False)["workers"] == workers
    assert fusion.snapshot(now + timedelta(seconds=2), only_new=False) is None
