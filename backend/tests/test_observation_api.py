import json
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app import main
from app.auth import TokenAuthenticator, token_sha256
from app.ctl_bridge import MockActionDispatcher
from app.main import app, seed_rules
from app.models import (
    ActionProposal,
    HazardClearanceEvidence,
    HazardStatus,
    Robot,
    TaskOrder,
    utc_now,
)
from app.store import store


def sensor_payload(sensor_id: str) -> dict:
    return {
        "sensor_id": sensor_id,
        "sensor_type": "CCTV",
        "source_uri": f"rtsp://{sensor_id}",
        "frame_id": f"camera-{sensor_id}",
        "pose": {
            "frame_id": "world",
            "position": {"x": 0, "y": 0, "z": 3},
            "orientation": {"x": 0, "y": 0, "z": 0, "w": 1},
        },
        "status": "ONLINE",
        "mounted_robot_id": None,
        "covered_zone_ids": ["keep-out"],
        "last_frame_at": datetime.now(timezone.utc).isoformat(),
        "calibrated": True,
    }


def observation_payload(
    observation_id: str,
    sensor_id: str,
    *,
    timestamp: datetime | None = None,
    x: float = 1,
    confidence: float = 0.9,
) -> dict:
    return {
        "observation_id": observation_id,
        "sensor_id": sensor_id,
        "timestamp": (timestamp or datetime.now(timezone.utc)).isoformat(),
        "detected_type": "WORKER",
        "position": {"x": x, "y": 1, "z": 0},
        "frame_id": "world",
        "confidence": confidence,
        "track_id": "worker-01",
        "position_source": "WORLD",
    }


class TestObservationApi:
    def setup_method(self) -> None:
        store.reset()
        seed_rules()
        self.original_authenticator = app.state.token_authenticator
        self.original_dispatcher = main.action_dispatcher
        self.dispatcher = MockActionDispatcher()
        main.action_dispatcher = self.dispatcher
        app.state.token_authenticator = TokenAuthenticator.disabled()
        self.client = TestClient(app)
        zone = self.client.post(
            "/zones",
            json={
                "zone_id": "keep-out",
                "zone_type": "KEEP_OUT",
                "geometry": {
                    "type": "polygon",
                    "points": [[0, 0], [4, 0], [4, 4], [0, 4]],
                },
                "frame_id": "world",
                "minimum_safety_distance": 1.2,
            },
        )
        assert zone.status_code == 201, zone.text
        for sensor_id in ("cctv-01", "cctv-02"):
            response = self.client.put(
                f"/sensors/{sensor_id}",
                json=sensor_payload(sensor_id),
            )
            assert response.status_code == 200, response.text

    def teardown_method(self) -> None:
        app.state.token_authenticator = self.original_authenticator
        main.action_dispatcher = self.original_dispatcher

    def test_single_camera_observation_opens_critical_hazard(self) -> None:
        response = self.client.post(
            "/observations",
            json=observation_payload("obs-01", "cctv-01"),
        )

        assert response.status_code == 201, response.text
        body = response.json()
        assert body["fusion_status"] == "OPENED"
        assert body["observation"]["ingested_at"] is not None
        assert body["hazard_event"]["severity"] == "CRITICAL"
        assert body["hazard_event"]["source_observation_ids"] == ["obs-01"]
        assert body["missing_sensor_ids"] == ["cctv-02"]
        assert len(store.observations) == 1
        assert len(store.hazards) == 1

    def test_second_camera_merges_into_existing_hazard(self) -> None:
        observed_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        first = self.client.post(
            "/observations",
            json=observation_payload(
                "obs-01",
                "cctv-01",
                timestamp=observed_at,
                confidence=0.7,
            ),
        )
        second = self.client.post(
            "/observations",
            json=observation_payload(
                "obs-02",
                "cctv-02",
                timestamp=observed_at + timedelta(milliseconds=500),
                x=2.4,
                confidence=0.95,
            ),
        )

        assert first.status_code == 201, first.text
        assert second.status_code == 201, second.text
        assert second.json()["fusion_status"] == "MERGED"
        assert second.json()["missing_sensor_ids"] == []
        assert second.json()["hazard_event"]["confidence"] == 0.95
        assert second.json()["hazard_event"]["source_observation_ids"] == [
            "obs-01",
            "obs-02",
        ]
        assert len(store.hazards) == 1

    def test_unknown_sensor_future_time_and_duplicate_are_rejected(self) -> None:
        unknown = self.client.post(
            "/observations",
            json=observation_payload("obs-unknown", "missing"),
        )
        future = self.client.post(
            "/observations",
            json=observation_payload(
                "obs-future",
                "cctv-01",
                timestamp=datetime.now(timezone.utc) + timedelta(minutes=1),
            ),
        )
        payload = observation_payload("obs-duplicate", "cctv-01")
        created = self.client.post("/observations", json=payload)
        duplicate = self.client.post("/observations", json=payload)

        assert unknown.status_code == 422
        assert future.status_code == 422
        assert created.status_code == 201
        assert duplicate.status_code == 409

    def test_image_only_observation_is_stored_without_spatial_hazard(self) -> None:
        payload = observation_payload("obs-image", "cctv-01")
        payload["position_source"] = "IMAGE_ONLY"

        response = self.client.post("/observations", json=payload)

        assert response.status_code == 201, response.text
        assert response.json()["fusion_status"] == "UNMAPPED"
        assert response.json()["hazard_event"] is None
        assert "obs-image" in store.observations
        assert store.hazards == {}

    def test_new_detection_reopens_acknowledged_hazard_and_drops_clearance(self) -> None:
        observed_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        first = self.client.post(
            "/observations",
            json=observation_payload(
                "obs-before-clearance",
                "cctv-01",
                timestamp=observed_at,
            ),
        )
        assert first.status_code == 201, first.text
        hazard_id = first.json()["hazard_event"]["hazard_id"]
        with store.lock:
            store.hazards[hazard_id].status = HazardStatus.ACKNOWLEDGED
            store.hazard_clearances[hazard_id] = HazardClearanceEvidence(
                hazard_id=hazard_id,
                observed_at=utc_now(),
                source_sensor_ids=["cctv-01", "cctv-02"],
                clear_duration_seconds=2,
                reported_by="test",
            )

        reappeared = self.client.post(
            "/observations",
            json=observation_payload(
                "obs-reappeared",
                "cctv-02",
                timestamp=observed_at + timedelta(milliseconds=500),
            ),
        )

        assert reappeared.status_code == 201, reappeared.text
        assert reappeared.json()["fusion_status"] == "MERGED"
        assert reappeared.json()["hazard_event"]["status"] == "OPEN"
        assert hazard_id not in store.hazard_clearances

    def test_only_sensor_or_cv_role_can_submit_observation(self) -> None:
        tokens = {
            "sensor-token": ("camera-node", "SENSOR"),
            "viewer-token": ("viewer", "VIEWER"),
        }
        app.state.token_authenticator = TokenAuthenticator.from_json(
            json.dumps([
                {
                    "token_sha256": token_sha256(token),
                    "subject": subject,
                    "role": role,
                }
                for token, (subject, role) in tokens.items()
            ])
        )
        payload = observation_payload("obs-auth", "cctv-01")

        viewer = self.client.post(
            "/observations",
            json=payload,
            headers={"Authorization": "Bearer viewer-token"},
        )
        sensor = self.client.post(
            "/observations",
            json=payload,
            headers={"Authorization": "Bearer sensor-token"},
        )

        assert viewer.status_code == 403
        assert sensor.status_code == 201, sensor.text

    def test_intrusion_links_robot_in_zone_and_triggers_existing_estop_path(self) -> None:
        robot = Robot.model_validate({
            "robot_id": "robot-01",
            "robot_type": "MOBILE",
            "control_adapter": "mock-mobile-adapter",
            "status": "MOVING",
            "pose": {
                "frame_id": "world",
                "position": {"x": 1, "y": 1, "z": 0},
                "orientation": {"x": 0, "y": 0, "z": 0, "w": 1},
            },
            "velocity": {"x": 0.2, "y": 0, "z": 0},
            "motion_limits": {"max_speed": 1, "max_acceleration": 0.5},
        })
        task = TaskOrder.model_validate({
            "task_id": "task-01",
            "instruction": "robot-01 로봇을 work-zone으로 이동해",
            "target_robot_id": "robot-01",
            "target_object_id": None,
            "destination": {"type": "ZONE", "zone_id": "work-zone"},
            "status": "RUNNING",
        })
        proposal = ActionProposal.model_validate({
            "proposal_id": "proposal-01",
            "task_id": task.task_id,
            "robot_id": robot.robot_id,
            "action_type": "MOVE_TO",
            "parameters": {
                "target_pose": task.destination.model_dump(mode="json"),
                "speed_limit": 0.3,
            },
            "trajectory": None,
            "frame_id": "world",
            "speed_limit": 0.3,
            "model_name": "test",
            "model_version": "1",
            "status": "EXECUTING",
        })
        with store.lock:
            store.robots[robot.robot_id] = robot
            store.tasks[task.task_id] = task
            store.proposals[proposal.proposal_id] = proposal

        response = self.client.post(
            "/observations",
            json=observation_payload("obs-estop", "cctv-01"),
        )

        assert response.status_code == 201, response.text
        assert response.json()["hazard_event"]["related_robot_ids"] == ["robot-01"]
        assert [command["active"] for command in self.dispatcher.estop_commands] == [True]
