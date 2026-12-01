"""로봇 팔 공통 어댑터 상태 로직 (이슈 #95). rclpy 없이 단위 테스트할 수 있도록 노드와 분리한다.

로봇 종류와 무관하게 같은 규약(core.MockRobotCore: ACK·RESULT, 중복 실행 방지, E-Stop·HOLD)을 쓰고,
로봇마다 다른 부분은 궤적 계획기(``planner``) 하나로 넘긴다. 계획기는 아래만 제공하면 된다.

    planner.home                      # 시작 관절각
    planner.joint_names
    planner.plan(manipulation, target, speed, q_now, holding) -> plan
        # plan.points[i].t, .q, .holding / plan.reached / plan.reason
    planner.tcp(q) -> [x, y, z]

지금 계획기는 MuJoCo 운동학 모델(control/mujoco/arms.ArmPlanner)이고, 실제 로봇은 같은 형태로 MoveIt 등을
감싼 계획기를 넣으면 된다. 지원 Action은 MANIPULATE(PICK·PLACE)·STOP·RESUME이며, 고정형 팔이므로 MOVE_TO는
UNSUPPORTED로 응답한다.

출력은 ``outbox``에 쌓는다: ``("joints", [q...])``(관절 위치 목표), ``("gripper", bool)``(닫힘).
"""
from __future__ import annotations

import math

from .core import HW_ERROR, INVALID, NO_HEARTBEAT, ROBOT_BUSY, ROBOT_HELD, MockRobotCore

MANIPULATIONS = ("PICK", "PLACE")
DEFAULT_TCP_SPEED = 0.25  # m/s. ISO/TS 15066 협동 운전 권장 범위 안의 보수적 값 (온톨로지 확정 전 잠정값)
# 그리퍼를 닫은 뒤 브리지의 파지 결과(grasp feedback)를 기다리는 최대 시간. 넘기면 파지 실패로 본다
GRASP_FEEDBACK_TIMEOUT_S = 1.0
# 기본 물리 브리지 50 Hz 기준 10회쯤 놓친 상태에서 검사 수치를 재사용하지 않는다.
JOINT_FEEDBACK_MAX_AGE_S = 0.2


class ArmCore(MockRobotCore):
    adapter_name = "arm"
    supported = {"MANIPULATE", "STOP", "RESUME"}

    def __init__(self, robot_id, planner, robot_model, robot_type="MANIPULATOR", frame_id="world",
                 max_speed=DEFAULT_TCP_SPEED, base_position=(0.0, 0.0, 0.0), *,
                 max_joint_speed_rad_s=0.0, max_joint_effort_nm=0.0):
        super().__init__(robot_id, robot_type=robot_type, frame_id=frame_id, max_speed=max_speed,
                         position=base_position)
        self.planner = planner
        self.robot_model = robot_model
        self.q = list(planner.home)  # 명령한 관절각 (피드백이 오면 그 값)
        self.q_measured = None
        self.dq_measured = None  # 관절 속도 rad/s (#96, 관측 보고용)
        self.tau_measured = None  # 관절 토크 N·m (#96, 관측 보고용)
        self.joint_feedback_at = None
        self.joint_limits = (max_joint_speed_rad_s, max_joint_effort_nm)
        if any(not math.isfinite(limit) or limit < 0 for limit in self.joint_limits):
            raise ValueError("joint limits must be finite and nonnegative")
        self.gripper_closed = False
        self.holding = None  # 들고 있는 object_id
        self.plan = None
        self.plan_started = None
        self.grasp_object = None  # 마지막으로 그리퍼를 닫은 대상 object_id (정지 뒤 늦게 온 파지 결과 반영용)
        self.grasp_wait_since = None  # 그리퍼를 닫고 파지 결과를 기다리기 시작한 시각 (그동안 궤적을 멈춘다)
        self.outbox = [("joints", list(self.q)), ("gripper", False)]

    # ---- 피드백 ----
    def update_joints(self, positions, velocities=None, efforts=None, *, names=None, now=None):
        """관절 이름을 기준으로 피드백을 정렬하고 불완전한 값을 미확인으로 둔다."""
        self.joint_feedback_at = now
        expected = self.planner.joint_names
        if names is None:
            names = expected
        if len(names) != len(expected) or set(names) != set(expected):
            self.q_measured = self.dq_measured = self.tau_measured = None
            return
        indices = [names.index(name) for name in expected]

        def ordered(values):
            if values is None or len(values) != len(expected) or not all(map(math.isfinite, values)):
                return None
            return [float(values[i]) for i in indices]

        self.q_measured = ordered(positions)
        self.dq_measured = ordered(velocities) if self.q_measured is not None else None
        self.tau_measured = ordered(efforts) if self.q_measured is not None else None

    def _joint_limit_blocker(self, now):
        if not any(self.joint_limits):
            return None
        if self.joint_feedback_at is None or not 0 <= now - self.joint_feedback_at <= JOINT_FEEDBACK_MAX_AGE_S:
            return "최신 관절 피드백 없음"
        measurements = (("속도", self.dq_measured), ("토크", self.tau_measured))
        for (label, values), limit in zip(measurements, self.joint_limits):
            if not limit:
                continue
            if values is None:
                return f"관절 {label} 피드백 없음"
            for name, value in zip(self.planner.joint_names, values):
                if abs(value) > limit:
                    return f"{name} 관절 {label} 한계 초과"
        return None

    def _on_resume(self, msg, now):
        if self.status in ("HOLD", "ESTOP"):
            blocker = self._joint_limit_blocker(now)
            if blocker:
                return [self._result(msg.get("proposal_id"), False, ROBOT_HELD, blocker, now)]
        return super()._on_resume(msg, now)

    def check_joint_safety(self, now):
        if self.status != "MOVING" or not self._joint_limit_blocker(now):
            return []
        self.updated_at = now
        return self._remember(self._halt("HOLD", "RULE_ENGINE", now, None))

    def tick(self, now, dt):
        return self.check_joint_safety(now) or super().tick(now, dt)

    def handle_grasp_feedback(self, held, now):
        """브리지가 알려 준 실제 파지 결과(held: 잡은 물체 이름 또는 None). 적재 상태는 이 값이 기준이다.

        그리퍼를 닫았다고 바로 들고 있다고 보지 않는다. 파지에 성공해야 궤적을 이어 가고,
        실패하면 그 자리에서 멈추고 실패 RESULT를 보낸다 (PR #92 리뷰 P1)."""
        if self.grasp_wait_since is None:
            if not held:
                self.holding = None  # 정지 뒤 늦게 온 결과도 실제 상태로 맞춘다
            elif self.holding is None:
                self.holding = self.grasp_object
            return []
        waited = now - self.grasp_wait_since
        self.grasp_wait_since = None
        if not held:
            return self._fail_grasp(now, "그리퍼를 닫았지만 물체를 잡지 못함")
        self.holding = (self.current.get("parameters") or {}).get("object_id")
        self.plan_started += waited  # 기다린 시간만큼 궤적을 뒤로 민다
        return []

    def _fail_grasp(self, now, message):
        pid = self.current["proposal_id"]
        self.holding = None
        self.gripper_closed = False
        self.outbox.append(("gripper", False))
        self._clear_motion()
        self.status = "IDLE"
        return [self._result(pid, False, HW_ERROR, message, now)]

    # ---- Action ----
    def _on_manipulate(self, msg, now):
        pid = msg.get("proposal_id")
        if self.status in ("HOLD", "ESTOP", "ERROR"):
            return [self._result(pid, False, ROBOT_HELD, f"로봇 상태 {self.status}", now)]
        if self.gate.heartbeat_lost(now):
            return [self._result(pid, False, NO_HEARTBEAT, "검증 서버 하트비트 없음", now)]
        if self.status == "MOVING":
            return [self._result(pid, False, ROBOT_BUSY, "다른 제안 실행 중", now)]
        blocker = self._joint_limit_blocker(now)
        if blocker:
            return [self._result(pid, False, ROBOT_HELD, blocker, now)]
        params = msg.get("parameters") or {}
        manipulation = str(params.get("manipulation", "")).upper()
        object_id = params.get("object_id")
        target_pose = params.get("target_pose") or {}
        position = target_pose.get("position")
        frame = target_pose.get("frame_id", msg.get("frame_id", self.frame_id))
        if manipulation not in MANIPULATIONS:
            return [self._result(pid, False, INVALID, "parameters.manipulation은 PICK 또는 PLACE", now)]
        if not isinstance(object_id, str) or not object_id:
            return [self._result(pid, False, INVALID, "parameters.object_id 필요", now)]
        if not (isinstance(position, (list, tuple)) and len(position) == 3):
            return [self._result(pid, False, INVALID, "target_pose.position [x, y, z] 필요", now)]
        if frame != self.frame_id:
            return [self._result(pid, False, INVALID, f"frame_id {frame} != {self.frame_id}", now)]
        if manipulation == "PICK" and self.holding is not None:
            return [self._result(pid, False, INVALID, f"이미 {self.holding}을(를) 들고 있음", now)]
        if manipulation == "PLACE" and self.holding != object_id:
            return [self._result(pid, False, INVALID, f"{object_id}을(를) 들고 있지 않음", now)]
        limits = [self.max_speed] + [v for v in (msg.get("speed_limit"), params.get("speed_limit")) if v]
        speed = min(limits)
        if speed <= 0:
            return [self._result(pid, False, INVALID, "speed_limit은 0보다 커야 함", now)]

        start = self.q_measured or self.q
        plan = self.planner.plan(manipulation, [float(v) for v in position], speed, start,
                                 holding=self.holding is not None)
        if not plan.reached:
            return [self._result(pid, False, INVALID, f"목표에 닿을 수 없음: {plan.reason}", now)]
        self.current, self.plan, self.plan_started = msg, plan, now
        self.target = [float(v) for v in position]
        self.speed = speed
        self.status = "MOVING"
        return [self._event("STATUS", pid, now, status="MOVING", manipulation=manipulation)]

    # ---- 주기 갱신 ----
    def _step(self, now, dt):
        if self.grasp_wait_since is not None:
            # 파지 결과를 기다리는 동안은 팔을 그 자리에 둔다
            if now - self.grasp_wait_since > GRASP_FEEDBACK_TIMEOUT_S:
                self.grasp_wait_since = None
                return self._fail_grasp(now, "파지 결과가 오지 않음")
            self.velocity = 0.0
            return []
        points = self.plan.points
        elapsed = now - self.plan_started
        # 이미 도달한 마지막 점을 고른다. 미래의 첫 점을 고르면 DESCEND 끝의 정지(dwell) 동안 GRASP 점이 먼저 선택돼
        # 팔이 내려가기 전에 그리퍼를 닫는다 (PR #92 리뷰 P1)
        point = points[0]
        for p in points:
            if p.t > elapsed:
                break
            point = p
        self.q = [float(v) for v in point.q]
        self.outbox.append(("joints", list(self.q)))
        if point.holding != self.gripper_closed:
            self.gripper_closed = point.holding
            self.outbox.append(("gripper", self.gripper_closed))
            if self.gripper_closed:
                # 닫았다고 바로 들고 있다고 보지 않는다. 브리지의 파지 결과를 기다린다
                self.grasp_wait_since = now
                self.grasp_object = (self.current.get("parameters") or {}).get("object_id")
                self.velocity = 0.0
                return []
            self.holding = None
        self.velocity = self.speed if point.phase in ("APPROACH", "DESCEND", "LIFT") else 0.0
        if elapsed < points[-1].t:
            return []
        params = self.current.get("parameters") or {}
        manipulation = str(params.get("manipulation")).upper()
        pid = self.current["proposal_id"]
        self._clear_motion()
        self.status = "IDLE"
        return [self._result(pid, True, None, f"{manipulation} 완료", now)]

    def _clear_motion(self):
        self.grasp_wait_since = None
        if self.plan is not None:
            # 정지·취소: 마지막으로 보낸 관절각을 그대로 유지한다(그리퍼 상태도 유지해 물체를 떨어뜨리지 않음)
            self.outbox.append(("joints", list(self.q)))
        self.plan, self.plan_started = None, None
        super()._clear_motion()

    def state(self, now):
        out = super().state(now)
        out["robot_model"] = self.robot_model
        dq, tau = self.dq_measured, self.tau_measured
        out["joints"] = {"names": list(self.planner.joint_names),
                         "positions": [round(v, 4) for v in (self.q_measured or self.q)],
                         "velocities": None if dq is None else [round(v, 4) for v in dq],
                         "efforts": None if tau is None else [round(v, 3) for v in tau]}
        out["tcp_position"] = [round(float(v), 4) for v in self.planner.tcp(self.q_measured or self.q)]
        out["gripper_closed"] = self.gripper_closed
        out["holding_object_id"] = self.holding
        return out
