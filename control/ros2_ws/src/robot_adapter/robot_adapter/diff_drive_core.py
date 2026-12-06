"""차동 구동 모바일 로봇(TIAGo) 어댑터 로직.

Mock 어댑터와 같은 규약(APPROVED만 실행, ACK·RESULT, E-Stop·HOLD, 2단계 복귀)을 그대로 쓰고,
위치는 /odom에서 받고 이동은 (선속도, 각속도) 명령으로 낸다. rclpy에 의존하지 않는다.

MOVE_TO 제어기 (CT-07 경로 추종의 첫 단계):
- 목표 방향과 5°(HEADING_TOLERANCE) 넘게 어긋나 있으면 제자리 회전
- 그 안이면 목표를 향해 전진하면서 방향 오차에 비례해 회전. 먼저 방향을 맞추므로 실제 궤적은
  현재 위치 → 목표 직선에서 ARRIVAL_TOLERANCE(0.05 m) 안에 머문다 (Backend 경로 검사·사전 시뮬레이션과 같은 경로)
- 목표 0.05 m 안에 들어오면 정지하고 성공 보고
- AMR은 경유점이 포함된 승인 경로를 직선 구간별로 추종한다. 장애물 회피 경로는 제어기가 생성하지 않는다.

MANIPULATE (PICK·PLACE): 브리지의 /arm/command로 넘기고 /arm/result를 RESULT로 바꿔 보고한다.
정지(E-Stop·HOLD·STOP·TIMEOUT)되면 CANCEL을 보내 브리지가 팔·베이스를 그 자리에서 멈추게 한다.
"""
from __future__ import annotations

from collections import deque
import math

from .core import (HW_ERROR, INVALID, NO_HEARTBEAT, ROBOT_BUSY, ROBOT_HELD, TIMEOUT, UNSUPPORTED,
                   MockRobotCore)

ARRIVAL_TOLERANCE_M = 0.05
# 이 각도 안으로 방향을 맞춘 뒤에만 전진한다. 50°처럼 크면 회전하며 전진하는 궤적이 직선에서
# 0.4 m/s에 약 0.2 m 벗어나 Backend의 직선 경로 KEEP_OUT 검사를 빠져나간다(PR #92 리뷰 P1).
# 5°면 0.4 m/s에서 약 0.016 m, 1.0 m/s에서도 약 0.038 m로 ARRIVAL_TOLERANCE_M 안이다(tests/test_diff_drive_core.py).
HEADING_TOLERANCE_RAD = math.radians(5)
K_ANGULAR = 2.0          # 방향 오차(rad) → 각속도(rad/s)
K_LINEAR = 1.0           # 남은 거리(m) → 선속도(m/s), 도착 직전 감속
MAX_ANGULAR = 0.8        # rad/s
ODOM_TIMEOUT_S = 0.5     # odom이 이보다 오래 끊기면 이동 거부·정지
TIMEOUT_MARGIN_S = 10.0  # 예상 이동 시간의 2배 + 여유
MANIPULATE_TIMEOUT_S = 90.0  # 집기·놓기 한 번 (베이스 이동 포함) 제한 시간


def wrap_angle(a: float) -> float:
    return math.atan2(math.sin(a), math.cos(a))


def yaw_from_quat(x, y, z, w) -> float:
    return math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))


class DiffDriveCore(MockRobotCore):
    adapter_name = "mujoco_diff_drive"
    supported = {"MOVE_TO", "MANIPULATE", "STOP", "RESUME"}
    follow_trajectory = False

    def __init__(self, robot_id, robot_type="MOBILE", frame_id="world", max_speed=0.4,
                 max_angular=MAX_ANGULAR):
        super().__init__(robot_id, robot_type=robot_type, frame_id=frame_id, max_speed=max_speed)
        self.max_angular = max_angular
        self.yaw = 0.0
        self.angular_velocity = 0.0
        self.odom_at = None
        self.command = (0.0, 0.0)  # 노드가 /cmd_vel로 내보낼 (선속도, 각속도)
        self.deadline = None
        self.mode = None            # "move" | "manipulate"
        self.remaining_waypoints = deque()
        self.arm_outbox = []        # 노드가 /arm/command로 내보낼 명령

    # ---- odom 입력 ----
    def update_odom(self, x, y, yaw, v, w, now):
        self.position = [x, y, 0.0]
        self.yaw, self.velocity, self.angular_velocity = yaw, v, w
        self.odom_at = now

    def odom_lost(self, now) -> bool:
        return self.odom_at is None or now - self.odom_at > ODOM_TIMEOUT_S

    def orientation(self):
        return [0.0, 0.0, math.sin(self.yaw / 2), math.cos(self.yaw / 2)]

    # ---- Action ----
    def _route_waypoints(self, msg):
        trajectory = msg.get("trajectory")
        if trajectory is None or (isinstance(trajectory, list) and len(trajectory) <= 2):
            return []
        if not isinstance(trajectory, list):
            raise ValueError("trajectory는 좌표 목록이어야 합니다.")
        points = []
        for waypoint in trajectory:
            if not isinstance(waypoint, dict) or waypoint.get("frame_id", msg.get("frame_id")) != self.frame_id:
                raise ValueError("trajectory 좌표계가 로봇과 다릅니다.")
            position = waypoint.get("position")
            if not isinstance(position, dict):
                raise ValueError("trajectory.position에 x, y, z 좌표가 필요합니다.")
            point = tuple(position.get(axis) for axis in ("x", "y", "z"))
            if any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) for v in point):
                raise ValueError("trajectory 좌표는 유한한 숫자여야 합니다.")
            if not math.isclose(point[2], 0.0, abs_tol=1e-6):
                raise ValueError("AMR 경유점은 바닥 평면에 있어야 합니다.")
            points.append(point)
        if math.dist(points[0], self.position) > ARRIVAL_TOLERANCE_M:
            raise ValueError("현재 AMR 위치가 trajectory 시작점과 다릅니다.")
        target = ((msg.get("parameters") or {}).get("target_pose") or {}).get("position")
        if not isinstance(target, (list, tuple)) or len(target) != 3:
            raise ValueError("target_pose.position [x, y, z] 필요")
        if not math.isclose(math.dist(points[-1], target), 0.0, abs_tol=1e-6):
            raise ValueError("trajectory 끝점이 이동 목표와 다릅니다.")
        return points[1:-1]

    def _on_move_to(self, msg, now):
        if self.odom_lost(now):
            return [self._result(msg.get("proposal_id"), False, HW_ERROR, "로봇 위치(/odom) 수신 없음", now)]
        waypoints = []
        if self.follow_trajectory and self.status == "IDLE" and not self.gate.heartbeat_lost(now):
            try:
                waypoints = self._route_waypoints(msg)
            except (TypeError, ValueError, OverflowError) as exc:
                return [self._result(msg.get("proposal_id"), False, INVALID, str(exc), now)]
        events = super()._on_move_to(msg, now)
        if self.status == "MOVING" and self.current is msg:
            self.mode = "move"
            route = [self.position, *waypoints, self.target]
            distance = sum(math.dist(start[:2], end[:2]) for start, end in zip(route, route[1:]))
            turn = (len(route) - 1) * math.pi / self.max_angular
            self.deadline = now + 2 * (distance / self.speed + turn) + TIMEOUT_MARGIN_S
            self.remaining_waypoints.extend(route[2:])
            self.target = route[1]
        return events

    def _on_manipulate(self, msg, now):
        pid = msg.get("proposal_id")
        if self.status in ("HOLD", "ESTOP", "ERROR"):
            return [self._result(pid, False, ROBOT_HELD, f"로봇 상태 {self.status}", now)]
        if self.gate.heartbeat_lost(now):
            return [self._result(pid, False, NO_HEARTBEAT, "검증 서버 하트비트 없음", now)]
        if self.status == "MOVING":
            return [self._result(pid, False, ROBOT_BUSY, "다른 제안 실행 중", now)]
        if self.odom_lost(now):
            return [self._result(pid, False, HW_ERROR, "로봇 위치(/odom) 수신 없음", now)]
        params = msg.get("parameters") or {}
        kind = params.get("manipulation")
        if kind not in ("PICK", "PLACE"):
            # 스키마 v1.1 7장: 지원하지 않는 parameters 조합은 거부가 아니라 UNSUPPORTED로 알린다
            return [self._result(pid, False, UNSUPPORTED, f"지원하지 않는 manipulation: {kind!r} (PICK·PLACE만)", now)]
        if not params.get("object_id"):
            return [self._result(pid, False, INVALID, "parameters.object_id 필요", now)]
        position = (params.get("target_pose") or {}).get("position")
        if kind == "PLACE" and not (isinstance(position, (list, tuple)) and len(position) == 3):
            return [self._result(pid, False, INVALID, "PLACE에는 target_pose.position [x, y, z] 필요", now)]
        self.arm_outbox.append({"command_id": pid, "manipulation": kind, "object_id": params["object_id"],
                                "target_pose": params.get("target_pose"),
                                "approach_yaw": params.get("approach_yaw"),
                                "ee_delta": params.get("ee_delta"),
                                "frame_id": msg.get("frame_id", self.frame_id)})
        self.current, self.status, self.mode = msg, "MOVING", "manipulate"
        self.deadline = now + MANIPULATE_TIMEOUT_S
        return [self._event("STATUS", pid, now, status="MOVING")]

    def handle_arm_result(self, result: dict, now: float) -> list[dict]:
        """브리지의 /arm/result를 실행 중인 MANIPULATE 제안의 RESULT로 바꾼다."""
        if self.mode != "manipulate" or not self.current:
            return []
        pid = self.current["proposal_id"]
        if result.get("command_id") != pid or result.get("reason_code") == "CANCELLED":
            return []  # 다른 명령의 결과이거나, 이쪽에서 취소한 결과 (이미 보고함)
        self._clear_motion(cancel_arm=False)
        self.status = "IDLE"
        return self._remember([
            self._result(pid, bool(result.get("success")), result.get("reason_code"),
                         result.get("message"), now)
        ])

    def _on_resume(self, msg, now):
        # /odom이 끊겨 ERROR가 된 경우, 위치가 다시 들어오면 HOLD와 같은 절차로 복귀를 허용한다
        if self.status == "ERROR":
            if self.odom_lost(now):
                return [self._result(msg.get("proposal_id"), False, HW_ERROR, "/odom 복구 전", now)]
            self.status = "HOLD"
        return super()._on_resume(msg, now)

    def _step(self, now, dt):
        pid = self.current["proposal_id"]
        if self.odom_lost(now):
            self._clear_motion()
            self.status = "ERROR"
            return [self._result(pid, False, HW_ERROR, "이동 중 /odom 끊김", now)]
        if now > self.deadline:
            self._clear_motion()
            self.status = "IDLE"
            return [self._result(pid, False, TIMEOUT, "제한 시간 안에 끝나지 않음", now)]
        if self.mode == "manipulate":
            return []  # 브리지가 팔·베이스를 움직이고 /arm/result로 끝을 알린다

        dx, dy = self.target[0] - self.position[0], self.target[1] - self.position[1]
        dist = math.hypot(dx, dy)
        if dist <= ARRIVAL_TOLERANCE_M:
            if self.remaining_waypoints:
                self.target = self.remaining_waypoints.popleft()
                self.command = (0.0, 0.0)
                return []
            self._clear_motion()
            self.status = "IDLE"
            return [self._result(pid, True, None, f"목표 도달 (오차 {dist * 100:.1f} cm)", now)]

        heading_error = wrap_angle(math.atan2(dy, dx) - self.yaw)
        angular = max(-self.max_angular, min(self.max_angular, K_ANGULAR * heading_error))
        linear = 0.0 if abs(heading_error) > HEADING_TOLERANCE_RAD else min(self.speed, K_LINEAR * dist)
        self.command = (linear, angular)
        return []

    def _clear_motion(self, cancel_arm=True):
        if cancel_arm and self.mode == "manipulate" and self.current:
            self.arm_outbox.append({"command_id": self.current["proposal_id"], "manipulation": "CANCEL"})
        super()._clear_motion()
        self.command = (0.0, 0.0)
        self.deadline = None
        self.mode = None
        self.remaining_waypoints.clear()
