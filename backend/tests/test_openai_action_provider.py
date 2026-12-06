import json
import os
import unittest
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError

from app.action_planner import ActionPlanningError, RuleBasedActionPlanner, VlaActionPlanner
from app.models import ProposalGenerationRequest, Robot, TaskOrder
from app.openai_action_provider import (
    OpenAIActionProviderError,
    OpenAIResponsesActionProvider,
)
from app.planner_factory import action_planner_from_environment
from app.safety import default_rules, evaluate_proposal


ROBOT = Robot.model_validate({
    "robot_id": "robot-01",
    "robot_type": "MOBILE",
    "control_adapter": "tiago-adapter",
    "status": "IDLE",
    "pose": {
        "frame_id": "world",
        "position": {"x": 0, "y": 0, "z": 0},
        "orientation": {"x": 0, "y": 0, "z": 0, "w": 1},
    },
    "velocity": {"x": 0, "y": 0, "z": 0},
    "motion_limits": {"max_speed": 0.5, "max_acceleration": 0.5},
})

TASK = TaskOrder.model_validate({
    "task_id": "task-openai",
    "instruction": "robot-01 로봇을 좌표 (1, 0, 0)로 이동해",
    "target_robot_id": "robot-01",
    "target_object_id": None,
    "destination": {
        "type": "COORDINATE",
        "frame_id": "world",
        "position": {"x": 1, "y": 0, "z": 0},
    },
})


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


class RawResponse:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self) -> bytes:
        return self.payload


class RecordingUrlopen:
    def __init__(self, output: dict | None = None, *, refusal: bool = False) -> None:
        self.requests = []
        content = (
            {"type": "refusal", "refusal": "no"}
            if refusal
            else {"type": "output_text", "text": json.dumps(output)}
        )
        self.response = {
            "id": "resp_test_123",
            "status": "completed",
            "output": [{"type": "message", "content": [content]}],
            "usage": {
                "input_tokens": 120,
                "output_tokens": 30,
                "total_tokens": 150,
            },
        }

    def __call__(self, req, *, timeout):
        self.requests.append((req, timeout))
        return FakeResponse(self.response)


class OpenAIActionProviderTest(unittest.TestCase):
    def test_interprets_unfamiliar_task_using_only_registered_entities(self):
        normalized = 'amr-03 로봇이 box-pallet-17를 "amr-03-도착지"로 운반해'
        transport = RecordingUrlopen({"instruction": normalized})
        provider = OpenAIResponsesActionProvider("test-key", urlopen=transport)

        result = provider.interpret_task(
            "3번 AMR이 팔레트 17을 도착지로 옮겨 줘",
            ("amr-01", "amr-03"),
            ("amr-03-도착지",),
            (("box-pallet-17", "팔레트"),),
            "world",
            "amr-03",
        )

        self.assertEqual(result, normalized)
        payload = json.loads(transport.requests[0][0].data)
        self.assertFalse(payload["store"])
        context = json.loads(payload["input"])
        self.assertEqual(context["objects"], [{"object_id": "box-pallet-17", "object_type": "팔레트"}])
        self.assertEqual(context["selected_robot_id"], "amr-03")
        self.assertIn("one direct Korean warehouse robot task", payload["instructions"])

    def test_calls_responses_api_with_strict_schema_and_returns_action(self):
        output = {
            "action_type": "MOVE_TO",
            "parameters": {
                "target_pose": TASK.destination.model_dump(mode="json"),
                "speed_limit": 0.2,
            },
            "trajectory": None,
            "frame_id": "world",
            "speed_limit": 0.2,
        }
        transport = RecordingUrlopen(output)
        provider = OpenAIResponsesActionProvider(
            "test-key",
            model="gpt-test",
            timeout_seconds=7,
            urlopen=transport,
        )

        result = provider.generate(
            TASK,
            ROBOT,
            ProposalGenerationRequest(speed_limit=0.2),
        )

        self.assertEqual(result, output)
        req, timeout = transport.requests[0]
        payload = json.loads(req.data)
        self.assertEqual(req.full_url, "https://api.openai.com/v1/responses")
        self.assertEqual(timeout, 7)
        self.assertFalse(payload["store"])
        self.assertTrue(payload["text"]["format"]["strict"])
        self.assertEqual(
            payload["text"]["format"]["schema"]["properties"]["action_type"]["enum"],
            ["MOVE_TO"],
        )
        schema = payload["text"]["format"]["schema"]
        self.assertEqual(
            schema["properties"]["speed_limit"],
            {"type": "number", "exclusiveMinimum": 0},
        )
        self.assertNotIn(
            "enum",
            schema["properties"]["parameters"]["properties"]["target_pose"]
            ["properties"]["position"]["properties"]["x"],
        )
        context = json.loads(payload["input"])
        self.assertEqual(context["requested_speed_limit"], 0.2)
        self.assertNotIn("maximum_safe_speed", context)
        self.assertNotIn("test-key", json.dumps(payload))

    def test_unsafe_requested_speed_reaches_safety_gate_without_provider_clamp(self):
        output = {
            "action_type": "MOVE_TO",
            "parameters": {
                "target_pose": TASK.destination.model_dump(mode="json"),
                "speed_limit": 0.6,
            },
            "trajectory": None,
            "frame_id": "world",
            "speed_limit": 0.6,
        }
        transport = RecordingUrlopen(output)
        provider = OpenAIResponsesActionProvider("test-key", urlopen=transport)
        proposal = VlaActionPlanner(provider).plan(
            TASK,
            ROBOT,
            ProposalGenerationRequest(speed_limit=0.6),
        )

        self.assertEqual(proposal.speed_limit, 0.6)
        payload = json.loads(transport.requests[0][0].data)
        context = json.loads(payload["input"])
        self.assertEqual(context["requested_speed_limit"], 0.6)
        self.assertEqual(context["robot_motion_limits"]["max_speed"], 0.5)
        rule_results, _, _ = evaluate_proposal(
            proposal,
            TASK,
            ROBOT,
            [],
            default_rules(),
            [],
        )
        speed_result = next(
            result for result in rule_results if result.rule_id == "rule-speed-limit"
        )
        self.assertFalse(speed_result.passed)
        self.assertIn("0.6m/s > 허용 속도 0.4m/s", speed_result.reason)

    def test_changed_requested_speed_is_rejected_before_safety_gate(self):
        output = {
            "action_type": "MOVE_TO",
            "parameters": {
                "target_pose": TASK.destination.model_dump(mode="json"),
                "speed_limit": 0.4,
            },
            "trajectory": None,
            "frame_id": "world",
            "speed_limit": 0.4,
        }
        provider = OpenAIResponsesActionProvider(
            "test-key",
            urlopen=RecordingUrlopen(output),
        )

        with self.assertRaisesRegex(
            OpenAIActionProviderError,
            "speed_limit이 생성 요청과 다릅니다",
        ):
            provider.generate(
                TASK,
                ROBOT,
                ProposalGenerationRequest(speed_limit=0.6),
            )

    def test_model_selected_target_is_checked_against_trusted_task_context(self):
        changed_target = TASK.destination.model_dump(mode="json")
        changed_target["position"]["x"] = 9
        transport = RecordingUrlopen({
            "action_type": "MOVE_TO",
            "parameters": {
                "target_pose": changed_target,
                "speed_limit": 0.2,
            },
            "trajectory": None,
            "frame_id": "world",
            "speed_limit": 0.2,
        })
        planner = VlaActionPlanner(
            OpenAIResponsesActionProvider("test-key", urlopen=transport)
        )

        with self.assertRaisesRegex(ActionPlanningError, "목적지와 다릅니다"):
            planner.plan(
                TASK,
                ROBOT,
                ProposalGenerationRequest(speed_limit=0.2),
            )

    def test_refusal_fails_closed(self):
        provider = OpenAIResponsesActionProvider(
            "test-key",
            urlopen=RecordingUrlopen(refusal=True),
        )

        with self.assertRaisesRegex(OpenAIActionProviderError, "거부"):
            provider.generate(TASK, ROBOT, ProposalGenerationRequest())

    def test_logs_response_id_and_usage_without_key_or_prompt(self):
        transport = RecordingUrlopen({
            "action_type": "MOVE_TO",
            "parameters": {
                "target_pose": TASK.destination.model_dump(mode="json"),
                "speed_limit": 0.4,
            },
            "trajectory": None,
            "frame_id": "world",
            "speed_limit": 0.4,
        })
        provider = OpenAIResponsesActionProvider(
            "secret-test-key",
            model="gpt-test",
            urlopen=transport,
        )

        with self.assertLogs("uvicorn.error", level="INFO") as captured:
            provider.generate(TASK, ROBOT, ProposalGenerationRequest())

        log = "\n".join(captured.output)
        self.assertIn("response_id=resp_test_123", log)
        self.assertIn("model=gpt-test", log)
        self.assertIn("input_tokens=120", log)
        self.assertIn("output_tokens=30", log)
        self.assertIn("total_tokens=150", log)
        self.assertNotIn("secret-test-key", log)
        self.assertNotIn(TASK.instruction, log)

    def test_incomplete_response_fails_closed(self):
        transport = RecordingUrlopen()
        transport.response = {"status": "incomplete", "output": []}
        provider = OpenAIResponsesActionProvider("test-key", urlopen=transport)

        with self.assertRaisesRegex(OpenAIActionProviderError, "완료되지 않았습니다"):
            provider.generate(TASK, ROBOT, ProposalGenerationRequest())

    def test_http_error_is_normalized(self):
        def raise_http_error(*_args, **_kwargs):
            raise HTTPError(
                "https://api.openai.com/v1/responses",
                429,
                "Too Many Requests",
                {},
                BytesIO(b'{"error":{"code":"rate_limit_exceeded"}}'),
            )

        provider = OpenAIResponsesActionProvider("test-key", urlopen=raise_http_error)

        with self.assertRaisesRegex(OpenAIActionProviderError, "HTTP 429"):
            provider.generate(TASK, ROBOT, ProposalGenerationRequest())

    def test_timeout_is_normalized(self):
        def raise_timeout(*_args, **_kwargs):
            raise TimeoutError

        provider = OpenAIResponsesActionProvider("test-key", urlopen=raise_timeout)

        with self.assertRaisesRegex(OpenAIActionProviderError, "연결에 실패했습니다"):
            provider.generate(TASK, ROBOT, ProposalGenerationRequest())

    def test_malformed_response_json_fails_closed(self):
        provider = OpenAIResponsesActionProvider(
            "test-key",
            urlopen=lambda *_args, **_kwargs: RawResponse(b"not-json"),
        )

        with self.assertRaisesRegex(OpenAIActionProviderError, "응답 JSON"):
            provider.generate(TASK, ROBOT, ProposalGenerationRequest())

    def test_malformed_structured_output_fails_closed(self):
        transport = RecordingUrlopen()
        transport.response = {
            "status": "completed",
            "output": [{
                "type": "message",
                "content": [{"type": "output_text", "text": "not-json"}],
            }],
        }
        provider = OpenAIResponsesActionProvider("test-key", urlopen=transport)

        with self.assertRaisesRegex(OpenAIActionProviderError, "구조화 출력"):
            provider.generate(TASK, ROBOT, ProposalGenerationRequest())

    def test_factory_defaults_to_rule_based(self):
        with patch.dict(os.environ, {}, clear=True):
            planner = action_planner_from_environment()
        self.assertIsInstance(planner, RuleBasedActionPlanner)

    def test_factory_selects_openai_and_requires_key(self):
        with patch.dict(
            os.environ,
            {"BACKEND_ACTION_PLANNER": "openai", "OPENAI_API_KEY": "test-key"},
            clear=True,
        ):
            planner = action_planner_from_environment()
        self.assertIsInstance(planner, VlaActionPlanner)
        self.assertEqual(planner.model_name, "openai-responses-action-provider")

    def test_factory_rejects_unknown_provider(self):
        with patch.dict(os.environ, {"BACKEND_ACTION_PLANNER": "unknown"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "rule-based, openai 또는 openai-with-fallback"):
                action_planner_from_environment()


if __name__ == "__main__":
    unittest.main()
