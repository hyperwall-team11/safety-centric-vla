"""Optional OpenAI interpretation of one supported warehouse TaskOrder."""
from functools import lru_cache
import logging
from os import getenv

from pydantic import ValidationError

from .instruction_intent import IntentDetectionError, detect_control_action
from .models import ActionType, NaturalLanguageTaskRequest, TaskOrderPreview, ZoneDestination
from .openai_action_provider import OpenAIActionProviderError, OpenAIResponsesActionProvider
from .task_parser import TaskParseError, TaskParseErrorCode, parse_task_order_preview

LOGGER = logging.getLogger("uvicorn.error")


class OpenAIWarehouseInterpreter:
    def __init__(self, provider: OpenAIResponsesActionProvider):
        # Reuse the preview interpretation when the operator confirms the same text.
        self._interpret = lru_cache(maxsize=128)(provider.interpret_task)

    def preview(self, request: NaturalLanguageTaskRequest, robot_ids: tuple[str, ...],
                zone_ids: tuple[str, ...], objects: tuple[tuple[str, str], ...] = ()) -> TaskOrderPreview:
        try:
            control = detect_control_action(request.instruction)
        except IntentDetectionError as exc:
            raise TaskParseError(str(exc), TaskParseErrorCode.INVALID_INSTRUCTION) from exc
        if control is not None:
            return parse_task_order_preview(request, list(robot_ids))

        literal = None
        try:
            literal = parse_task_order_preview(request, list(robot_ids))
        except TaskParseError as exc:
            if exc.code in {TaskParseErrorCode.ROBOT_NOT_FOUND, TaskParseErrorCode.ROBOT_AMBIGUOUS,
                            TaskParseErrorCode.ROBOT_CONFLICT,
                            TaskParseErrorCode.DESTINATION_AMBIGUOUS, TaskParseErrorCode.OBJECT_AMBIGUOUS}:
                raise
        known_object_ids = {item[0] for item in objects}
        if literal is not None and literal.action_type != ActionType.MOVE_TO:
            if literal.target_object_id not in known_object_ids:
                raise TaskParseError("등록된 이동 가능 물체를 지정해 주세요.", TaskParseErrorCode.OBJECT_AMBIGUOUS)
            return literal

        try:
            normalized = self._interpret(
                request.instruction, robot_ids, zone_ids, objects, request.frame_id, request.target_robot_id
            )
        except OpenAIActionProviderError:
            LOGGER.warning("창고 LLM 해석 서비스를 사용할 수 없어 입력 명령을 규칙 기반으로 확인합니다.")
            if literal is not None:
                return literal
            return parse_task_order_preview(request, list(robot_ids))

        if not isinstance(normalized, str):
            raise TaskParseError(
                "지원 가능한 단일 이동·물체 운반 작업인지 확인할 수 없습니다. 로봇, 대상, 목적지와 동작을 하나씩 지정해 주세요.",
                TaskParseErrorCode.INVALID_INSTRUCTION,
            )
        try:
            confirmed_request = NaturalLanguageTaskRequest(
                instruction=normalized, target_robot_id=request.target_robot_id, frame_id=request.frame_id)
            preview = parse_task_order_preview(confirmed_request, list(robot_ids))
        except ValidationError as exc:
            raise TaskParseError("LLM 해석 결과가 작업 명령 형식과 다릅니다.",
                                 TaskParseErrorCode.INVALID_INSTRUCTION) from exc
        if (
            preview.action_type not in {ActionType.MOVE_TO, ActionType.MANIPULATE}
            or (isinstance(preview.destination, ZoneDestination) and preview.destination.zone_id not in zone_ids)
            or (preview.target_object_id is not None and preview.target_object_id not in known_object_ids)
            or (literal is not None and (literal.target_robot_id != preview.target_robot_id
                                        or literal.destination != preview.destination
                                        or literal.target_object_id != preview.target_object_id
                                        or literal.action_type != preview.action_type))
        ):
            raise TaskParseError("입력과 해석 결과가 등록된 로봇·물체·목적지 또는 단일 동작과 일치하지 않습니다.",
                                 TaskParseErrorCode.INVALID_INSTRUCTION)
        return preview


def task_interpreter_from_environment() -> OpenAIWarehouseInterpreter | None:
    if getenv("BACKEND_TASK_INTERPRETER", "rule-based") == "openai":
        return OpenAIWarehouseInterpreter(OpenAIResponsesActionProvider.from_environment())
    return None
