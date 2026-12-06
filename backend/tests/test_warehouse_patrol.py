from fastapi.testclient import TestClient

from app import main
from app.store import store
from app.warehouse_patrol import PATROL_ZONE_ID


def test_natural_language_patrol_creates_proposed_closed_route():
    store.reset()
    try:
        client = TestClient(main.app)
        position = {"x": -4.0, "y": -4.0, "z": 0.0}
        assert client.post("/robots", json={
            "robot_id": "amr-01", "robot_type": "MOBILE", "control_adapter": "amr_adapter", "status": "IDLE",
            "pose": {"frame_id": "world", "position": position},
            "velocity": {"x": 0, "y": 0, "z": 0}, "motion_limits": {"max_speed": .4, "max_acceleration": .5},
        }).status_code == 201
        start = {"x": -5.75, "y": -4.5, "z": 0}
        corners = [{"x": -5.75, "y": -3.36, "z": 0}, {"x": -5.2, "y": -3.36, "z": 0},
                   {"x": -5.2, "y": -4.5, "z": 0}]
        assert client.post("/zones", json={
            "zone_id": PATROL_ZONE_ID, "zone_type": "WORK", "frame_id": "world",
            "geometry": {"type": "polygon", "points": [[-6, -5], [-5, -5], [-5, -4], [-6, -4]],
                         "navigation_target": start, "patrol_corners": corners},
            "minimum_safety_distance": .8,
        }).status_code == 201
        request = {"instruction": "통로를 한 바퀴 순찰해", "frame_id": "world"}
        assert client.post("/task-orders/preview", json=request).json()["target_robot_id"] == "amr-01"
        task = client.post("/task-orders/from-natural-language", json=request)
        assert task.status_code == 201, task.text
        candidate = client.post(f"/task-orders/{task.json()['task_id']}/action-proposals", json={})
        assert candidate.status_code == 201, candidate.text
        proposal = candidate.json()
        assert proposal["status"] == "PROPOSED"
        assert proposal["model_name"] == "warehouse-patrol"
        assert [point["position"] for point in proposal["trajectory"]] == [position, start, *corners, start]
        denied = client.post("/task-orders/preview", json={"instruction": "통로를 한 바퀴 순찰하지 마"})
        assert denied.status_code == 422
    finally:
        store.reset()
        main.seed_rules()
