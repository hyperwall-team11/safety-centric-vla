from unittest.mock import Mock

import pytest

from app.models import NaturalLanguageTaskRequest
from app.openai_action_provider import OpenAIActionProviderError
from app.task_interpreter import OpenAIWarehouseInterpreter
from app.task_parser import TaskParseError

ROBOTS = ("amr-01", "amr-03")
ZONES = ("검사스테이션", "amr-03-도착지")


def test_interprets_alias_and_reuses_preview():
    provider = Mock()
    provider.interpret_task.return_value = 'amr-03 로봇을 "amr-03-도착지"로 이동해'
    interpreter = OpenAIWarehouseInterpreter(provider)
    request = NaturalLanguageTaskRequest(instruction="3번 AMR을 3번 AMR 도착지로 보내줘", frame_id="world")
    preview = interpreter.preview(request, ROBOTS, ZONES)
    assert preview.target_robot_id == "amr-03"
    assert preview.destination.zone_id == "amr-03-도착지"
    assert interpreter.preview(request, ROBOTS, ZONES) == preview
    provider.interpret_task.assert_called_once()


def test_rejects_changed_destination_and_does_not_send_negative_commands():
    provider = Mock()
    provider.interpret_task.return_value = 'amr-03 로봇을 "amr-03-도착지"로 이동해'
    interpreter = OpenAIWarehouseInterpreter(provider)
    with pytest.raises(TaskParseError):
        interpreter.preview(NaturalLanguageTaskRequest(instruction='amr-03 로봇을 "검사스테이션"으로 이동해'), ROBOTS, ZONES)
    with pytest.raises(TaskParseError):
        interpreter.preview(NaturalLanguageTaskRequest(instruction="amr-03 로봇을 이동하지 마"), ROBOTS, ZONES)
    provider.interpret_task.assert_called_once()


def test_provider_outage_keeps_explicit_commands_available():
    provider = Mock()
    provider.interpret_task.side_effect = OpenAIActionProviderError("offline")
    interpreter = OpenAIWarehouseInterpreter(provider)
    request = NaturalLanguageTaskRequest(instruction='amr-03 로봇을 "amr-03-도착지"로 이동해')
    assert interpreter.preview(request, ROBOTS, ZONES).target_robot_id == "amr-03"


def test_interprets_unfamiliar_object_transfer_as_registered_task():
    provider = Mock()
    provider.interpret_task.return_value = (
        'amr-03 로봇이 box-pallet-17를 "amr-03-도착지"로 운반해'
    )
    interpreter = OpenAIWarehouseInterpreter(provider)
    request = NaturalLanguageTaskRequest(
        instruction="3번 AMR이 팔레트 17을 도착지 쪽으로 옮겨 줘", frame_id="world"
    )

    preview = interpreter.preview(request, ROBOTS, ZONES, (("box-pallet-17", "팔레트"),))

    assert preview.target_robot_id == "amr-03"
    assert preview.target_object_id == "box-pallet-17"
    assert preview.destination.zone_id == "amr-03-도착지"
    assert preview.action_type == "MANIPULATE"


def test_rejects_object_not_in_registered_movable_objects():
    provider = Mock()
    provider.interpret_task.return_value = 'amr-03 로봇이 box-pallet-17를 "amr-03-도착지"로 운반해'
    interpreter = OpenAIWarehouseInterpreter(provider)
    request = NaturalLanguageTaskRequest(instruction="팔레트 17을 도착지로 옮겨", frame_id="world")

    with pytest.raises(TaskParseError, match="등록된 로봇·물체·목적지"):
        interpreter.preview(request, ROBOTS, ZONES)


def test_preview_task_and_llm_proposal_use_same_interpretation(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    from app.action_planner import VlaActionPlanner
    from app.store import store

    provider = Mock(model_name="openai-responses-action-provider", model_version="demo-model")
    provider.interpret_task.return_value = 'amr-03 로봇을 "amr-03-도착지"로 이동해'
    provider.generate.return_value = {
        "action_type": "MOVE_TO",
        "parameters": {"target_pose": {"type": "ZONE", "zone_id": "amr-03-도착지"}, "speed_limit": 0.4},
        "trajectory": None,
        "frame_id": "world",
        "speed_limit": 0.4,
    }
    monkeypatch.setattr(main, "task_interpreter", OpenAIWarehouseInterpreter(provider))
    monkeypatch.setattr(main, "planner", VlaActionPlanner(provider))
    store.reset()
    try:
        client = TestClient(main.app)
        assert client.post("/robots", json={
            "robot_id": "amr-03", "robot_type": "MOBILE", "control_adapter": "amr_adapter",
            "status": "IDLE", "pose": {"frame_id": "world", "position": {"x": 0, "y": 0, "z": 0}},
            "velocity": {"x": 0, "y": 0, "z": 0},
            "motion_limits": {"max_speed": 0.4, "max_acceleration": 0.5},
        }).status_code == 201
        assert client.post("/zones", json={
            "zone_id": "amr-03-도착지", "zone_type": "WORK", "frame_id": "world",
            "geometry": {"type": "polygon", "points": [[1, 0], [2, 0], [2, 2], [1, 2]],
                         "navigation_target": {"x": 1.5, "y": 1.0, "z": 0}},
            "minimum_safety_distance": 0.8,
        }).status_code == 201
        request = {"instruction": "3번 AMR을 3번 AMR 도착지로 보내줘", "frame_id": "world"}
        preview = client.post("/task-orders/preview", json=request)
        assert preview.status_code == 200, preview.text
        task = client.post("/task-orders/from-natural-language", json=request)
        assert task.status_code == 201, task.text
        assert task.json()["destination"] == preview.json()["destination"]
        response = client.post(f"/task-orders/{task.json()['task_id']}/action-proposals", json={"speed_limit": 0.4})
        assert response.status_code == 201, response.text
        assert response.json()["status"] == "PROPOSED"
        assert response.json()["model_name"] == "openai-responses-action-provider"
        provider.interpret_task.assert_called_once()
        provider.generate.assert_called_once()
    finally:
        store.reset()
        main.seed_rules()
