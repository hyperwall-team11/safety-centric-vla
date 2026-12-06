"""Translate the warehouse's one-lap patrol into an ordinary validated MOVE_TO."""
import re

from pydantic import ValidationError

from .action_planner import ActionPlanningError
from .instruction_intent import IntentDetectionError, validate_executable_instruction
from .models import (
    ActionProposal, ActionType, NaturalLanguageTaskRequest, ProposalGenerationRequest,
    Robot, TaskOrder, TaskOrderPreview, Vector3, Zone, ZoneDestination,
)
from .task_parser import TaskParseError, TaskParseErrorCode

PATROL_ZONE_ID = "서쪽통로-순찰"
PATROL_COMMAND = re.compile(
    r'(?:(?P<robot>amr-\d+)\s*(?:로봇\s*)?(?:으로|로|을|를|이|가)?\s+)?'
    r'(?:서쪽\s*)?통로(?:를|을)?\s*(?:한\s*바퀴|1\s*바퀴)\s*'
    r'순찰\s*(?:해\s*(?:줘|주세요)?|하세요)[.!]?',
    re.IGNORECASE,
)


def patrol_preview(request: NaturalLanguageTaskRequest, robots: dict[str, Robot],
                   destination: Zone | None) -> TaskOrderPreview | None:
    instruction = request.instruction.strip()
    if "순찰" not in instruction or destination is None:
        return None
    try:
        validate_executable_instruction(instruction)
    except IntentDetectionError as exc:
        raise TaskParseError(str(exc), TaskParseErrorCode.INVALID_INSTRUCTION) from exc
    match = PATROL_COMMAND.fullmatch(instruction)
    if match is None:
        raise TaskParseError('한 바퀴 순찰은 “서쪽 통로를 한 바퀴 순찰해”로 요청하세요.',
                             TaskParseErrorCode.ACTION_UNSUPPORTED)
    mentioned = (match["robot"] or "").lower()
    if mentioned and request.target_robot_id and mentioned != request.target_robot_id:
        raise TaskParseError("선택된 로봇과 명령 속 로봇이 다릅니다.", TaskParseErrorCode.ROBOT_CONFLICT)
    robot_id = mentioned or request.target_robot_id or "amr-01"
    robot = robots.get(robot_id)
    if robot is None or robot.control_adapter != "amr_adapter" or robot.pose.frame_id != destination.frame_id:
        raise TaskParseError("창고 지도에 연결된 AMR을 지정하세요.", TaskParseErrorCode.ROBOT_NOT_FOUND)
    return TaskOrderPreview(instruction=instruction, target_robot_id=robot_id, target_object_id=None,
                            destination=ZoneDestination(zone_id=destination.zone_id), action_type=ActionType.MOVE_TO)


def is_patrol_task(task: TaskOrder) -> bool:
    return (isinstance(task.destination, ZoneDestination) and task.destination.zone_id == PATROL_ZONE_ID
            and PATROL_COMMAND.fullmatch(task.instruction) is not None)


def plan_patrol(task: TaskOrder, robot: Robot, request: ProposalGenerationRequest,
                destination: Zone | None) -> ActionProposal:
    if destination is None or robot.control_adapter != "amr_adapter" or robot.pose.frame_id != destination.frame_id:
        raise ActionPlanningError("순찰 구역과 창고 AMR 연결을 확인하세요.")
    if request.manipulation is not None:
        raise ActionPlanningError("순찰은 이동 작업입니다.")
    try:
        goal = Vector3.model_validate(destination.geometry.get("navigation_target"))
        corners = [Vector3.model_validate(point) for point in destination.geometry["patrol_corners"]]
    except (ValidationError, TypeError, KeyError) as exc:
        raise ActionPlanningError("순찰 경로 설정이 올바르지 않습니다.") from exc
    if len(corners) < 2 or goal.z != 0 or any(point.z != 0 for point in corners):
        raise ActionPlanningError("순찰 경로에는 바닥 경유점이 필요합니다.")
    speed = request.speed_limit if request.speed_limit is not None else min(0.4, robot.motion_limits.max_speed)
    return ActionProposal(
        task_id=task.task_id, robot_id=robot.robot_id, action_type=ActionType.MOVE_TO,
        parameters={"target_pose": task.destination.model_dump(mode="json"), "speed_limit": speed},
        trajectory=[{"frame_id": destination.frame_id, "position": point.model_dump(mode="json")}
                    for point in (robot.pose.position, goal, *corners, goal)],
        frame_id=destination.frame_id, speed_limit=speed,
        model_name="warehouse-patrol", model_version="1",
    )
