import numpy as np

from amr import DECK_TOP, PlantAmrs
from warehouse import AMR, CROSS_X, TRIGGER_X, WALK_END_Y, WALK_START_Y, DEMO_WORKERS, WAREHOUSE_AMRS, CrossingWorker, build_warehouse


def test_worker_crosses_once_after_amr_reaches_trigger_while_moving():
    worker = CrossingWorker()
    worker.observe_amr(TRIGGER_X, 0.0, 3.0)
    worker.observe_amr(TRIGGER_X - 0.01, 0.4, 4.0)
    assert worker.position(5.0)[:2] == (CROSS_X, WALK_START_Y)
    worker.observe_amr(TRIGGER_X, 0.4, 6.0)
    assert WALK_END_Y < worker.position(8.0)[1] < WALK_START_Y
    assert worker.position(60.0)[:2] == (CROSS_X, WALK_END_Y)


def test_loaded_pallet_and_front_camera_move_with_amr():
    import mujoco

    model, data = build_warehouse()
    amrs = PlantAmrs(model, data, (AMR,), preloaded=True)
    x, y, *_ = amrs.odom(AMR.robot_id)
    pallet = amrs.pallets[AMR.pallet_id]
    np.testing.assert_allclose(data.mocap_pos[pallet], (x, y, DECK_TOP))
    camera_id = model.camera("amr_camera").id
    before = data.cam_xpos[camera_id].copy()

    amrs.set_velocity(AMR.robot_id, 0.4, 0)
    amrs.step(data, 0.2)
    mujoco.mj_forward(model, data)

    np.testing.assert_allclose(data.mocap_pos[pallet], (x + 0.08, y, DECK_TOP))
    np.testing.assert_allclose(data.cam_xpos[camera_id] - before, (0.08, 0, 0), atol=1e-9)


def test_approved_resume_and_new_move_deliver_loaded_pallet_in_control_core():
    from robot_adapter.amr_core import AmrCore
    from robot_adapter.diff_drive_core import ARRIVAL_TOLERANCE_M

    model, data = build_warehouse()
    amrs = PlantAmrs(model, data, (AMR,), preloaded=True)
    core = AmrCore(AMR.robot_id)
    target = [*AMR.cell_dock[:2], 0.0]
    move = {"proposal_id": "initial", "robot_id": AMR.robot_id, "action_type": "MOVE_TO",
            "status": "APPROVED", "frame_id": "world", "speed_limit": 0.4,
            "parameters": {"target_pose": {"frame_id": "world", "position": target}}}

    core.handle_heartbeat(0.0)
    core.update_odom(*amrs.odom(AMR.robot_id), 0.0)
    assert core.handle_action(move, 0.0)[0]["kind"] == "ACK"
    core.tick(0.02, 0.02)
    amrs.set_velocity(AMR.robot_id, *core.command)
    amrs.step(data, 0.02)

    core.handle_estop({"active": True, "triggered_by": "RULE_ENGINE"}, 0.02)
    amrs.set_velocity(AMR.robot_id, *core.command)
    amrs.step(data, 0.02)
    assert core.status == "ESTOP"
    assert amrs.odom(AMR.robot_id)[3:] == (0.0, 0.0)
    core.handle_estop({"active": False, "triggered_by": "RULE_ENGINE"}, 0.04)
    assert core.status == "ESTOP"

    # CTL 계약에서 정의한 승인 스냅샷을 단위 테스트 입력으로 사용한다.
    resume = {**move, "proposal_id": "resume", "action_type": "RESUME", "parameters": {}}
    assert core.handle_action(resume, 0.04)[-1]["success"]
    assert core.status == "IDLE"
    core.update_odom(*amrs.odom(AMR.robot_id), 0.04)
    assert core.handle_action({**move, "proposal_id": "new-move"}, 0.04)[0]["kind"] == "ACK"
    for tick in range(3, 1500):
        now = tick * 0.02
        core.handle_heartbeat(now)
        core.update_odom(*amrs.odom(AMR.robot_id), now)
        events = core.tick(now, 0.02)
        amrs.set_velocity(AMR.robot_id, *core.command)
        amrs.step(data, 0.02)
        if events:
            assert events[-1]["kind"] == "RESULT" and events[-1]["success"]
            break
    else:
        raise AssertionError("검사 스테이션 도착 결과가 없음")

    x, y, _, speed, _ = amrs.odom(AMR.robot_id)
    assert abs(x - target[0]) <= ARRIVAL_TOLERANCE_M
    assert y == target[1] and speed == 0.0
    np.testing.assert_allclose(data.mocap_pos[amrs.pallets[AMR.pallet_id]], (x, y, DECK_TOP))


def test_warehouse_has_two_loaded_amrs_parked_outside_the_demo_lane():
    model, data = build_warehouse()
    amrs = PlantAmrs(model, data, WAREHOUSE_AMRS, preloaded=True)
    amrs.set_velocity(AMR.robot_id, 0.4, 0)
    amrs.step(data, 0.2)

    assert len(amrs.pose) == 3
    for parked in WAREHOUSE_AMRS[1:]:
        x, y, yaw = parked.warehouse_dock
        assert x > AMR.cell_dock[0]
        assert amrs.odom(parked.robot_id) == (x, y, yaw, 0.0, 0.0)
        pallet = amrs.pallets[parked.pallet_id]
        np.testing.assert_allclose(data.mocap_pos[pallet], (x, y, DECK_TOP))


def test_storage_workers_and_camera_are_outside_the_amr_lane():
    model, data = build_warehouse()
    assert len(DEMO_WORKERS) == 4
    for number, worker in enumerate(DEMO_WORKERS[1:], start=2):
        assert model.body_mocapid[model.body(f"worker_{number}").id] >= 0
        assert all(y >= 3.0 for _, y, _ in worker["waypoints"])
    camera = model.camera("cctv_4").id
    assert model.cam_bodyid[camera] == 0
    assert data.cam_xpos[camera][1] > 3.0


def test_spilled_boxes_block_the_rack_gap_outside_the_transport_lane():
    model, data = build_warehouse()
    boxes = [model.geom(f"spill_box_{index}") for index in range(7)]
    assert all(model.geom_contype[g.id] and model.geom_conaffinity[g.id] for g in boxes)
    assert all(data.geom_xpos[g.id][1] - np.linalg.norm(g.size[:2]) > 6.0 for g in boxes)

    # At box height a person cannot fit between rack ends and the irregular row of boxes.
    samples = np.linspace(0.27, 1.97, 171)
    covered = []
    for x in samples:
        point = np.array([x, 6.98, 0.20])
        occupied = False
        for geom in boxes[:3]:
            delta = point - data.geom_xpos[geom.id]
            local = data.geom_xmat[geom.id].reshape(3, 3).T @ delta
            occupied |= bool(np.all(np.abs(local) <= geom.size))
        covered.append(occupied)
    assert sum(covered) >= 150


def test_warehouse_model_has_no_tiago_workcell():
    import mujoco

    model, _ = build_warehouse()
    assert model.nu == 0 and model.njnt == 0
    body_names = {model.body(index).name for index in range(model.nbody)}
    assert {"base_link", "table_a", "table_b", "part_box"}.isdisjoint(body_names)
    assert model.ncam == 6
    assert mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_CAMERA, "head_camera") == -1


def test_fallen_worker_transitions_from_standing_to_horizontal_pose():
    from scenario import WorkerPoser
    from warehouse import FALL_DURATION_S, FALL_STAND_BEFORE_FALL_S, FallenWorker

    worker = FallenWorker(speed=0.5)
    poser = WorkerPoser()
    standing_at = 100.0
    before, _ = worker.body_pose(poser, standing_at, worker.position(standing_at))
    before = before.copy()
    assert not worker.has_fallen(standing_at + 100.0)
    assert worker.trigger_fall(standing_at)
    before_fall_at = standing_at + FALL_STAND_BEFORE_FALL_S - 0.1
    waiting, _ = worker.body_pose(poser, before_fall_at, worker.position(before_fall_at))
    after_fall_at = standing_at + FALL_STAND_BEFORE_FALL_S + FALL_DURATION_S
    after, _ = worker.body_pose(poser, after_fall_at, worker.position(after_fall_at))
    assert np.ptp(before[:, 2]) > 1.0
    assert np.ptp(waiting[:, 2]) > 1.0
    assert not worker.has_fallen(before_fall_at)
    assert np.ptp(after[:, 0]) > 1.0
    assert np.max(after[:, 2]) < 0.55
    assert worker.has_fallen(after_fall_at)
    assert not worker.trigger_fall(after_fall_at)

    early = FallenWorker(speed=0.5)
    assert early.trigger_fall(0.0, delay=120.0)
    assert not early.has_fallen(122.29)
    assert early.has_fallen(122.3)


def test_dock_amrs_move_independently_within_cctv_3_view():
    from robot_adapter.amr_core import AmrCore
    from robot_adapter.diff_drive_core import ARRIVAL_TOLERANCE_M

    model, data = build_warehouse()
    amrs = PlantAmrs(model, data, WAREHOUSE_AMRS, preloaded=True)
    camera = model.camera("cctv_3")
    camera_position = data.cam_xpos[camera.id].copy()
    camera_rotation = data.cam_xmat[camera.id].reshape(3, 3).copy()
    vertical_extent = np.tan(np.radians(camera.fovy.item() / 2))

    for amr in WAREHOUSE_AMRS[1:]:
        for dock in (amr.warehouse_dock, amr.cell_dock):
            for dx in (-0.5, 0.5):
                for dy in (-0.5, 0.5):
                    point = np.array([dock[0] + dx, dock[1] + dy, 0.0])
                    x, y, z = (point - camera_position) @ camera_rotation
                    assert z < 0
                    assert abs(x) < -z * vertical_extent * (4 / 3)
                    assert abs(y) < -z * vertical_extent

        stopped = {other.robot_id: amrs.odom(other.robot_id)
                   for other in WAREHOUSE_AMRS if other != amr}
        core = AmrCore(amr.robot_id)
        target = [*amr.cell_dock[:2], 0.0]
        core.handle_heartbeat(0.0)
        core.update_odom(*amrs.odom(amr.robot_id), 0.0)
        move = {"proposal_id": f"move-{amr.robot_id}", "robot_id": amr.robot_id,
                "action_type": "MOVE_TO", "status": "APPROVED", "frame_id": "world",
                "speed_limit": 0.4, "parameters": {"target_pose": {"frame_id": "world", "position": target}}}
        assert core.handle_action(move, 0.0)[0]["kind"] == "ACK"
        for tick in range(1, 1000):
            now = tick * 0.02
            core.handle_heartbeat(now)
            core.update_odom(*amrs.odom(amr.robot_id), now)
            events = core.tick(now, 0.02)
            amrs.set_velocity(amr.robot_id, *core.command)
            amrs.step(data, 0.02)
            if events:
                assert events[-1]["kind"] == "RESULT" and events[-1]["success"]
                break
        else:
            raise AssertionError(f"{amr.robot_id} 도착 결과가 없음")

        np.testing.assert_allclose(amrs.odom(amr.robot_id)[:2], target[:2], atol=ARRIVAL_TOLERANCE_M)
        assert {robot_id: amrs.odom(robot_id) for robot_id in stopped} == stopped


def test_amr_follows_approved_waypoint_in_mujoco():
    from robot_adapter.amr_core import AmrCore
    from robot_adapter.diff_drive_core import ARRIVAL_TOLERANCE_M

    model, data = build_warehouse()
    amrs = PlantAmrs(model, data, WAREHOUSE_AMRS, preloaded=True)
    core = AmrCore(AMR.robot_id)
    start = (*AMR.warehouse_dock[:2], 0.0)
    corner = (start[0] + 0.7, start[1], 0.0)
    goal = (corner[0], corner[1] + 0.5, 0.0)
    move = {
        "proposal_id": "waypoint-move", "robot_id": AMR.robot_id, "status": "APPROVED",
        "action_type": "MOVE_TO", "frame_id": "world", "speed_limit": 0.4,
        "parameters": {"target_pose": {"frame_id": "world", "position": goal}},
        "trajectory": [{"position": dict(zip(("x", "y", "z"), point))}
                       for point in (start, corner, goal)],
    }
    core.handle_heartbeat(0.0)
    core.update_odom(*amrs.odom(AMR.robot_id), 0.0)
    assert core.handle_action(move, 0.0)[0]["kind"] == "ACK"

    passed_corner = False
    for tick in range(1, 1000):
        now = tick * 0.02
        core.handle_heartbeat(now)
        odom = amrs.odom(AMR.robot_id)
        core.update_odom(*odom, now)
        if np.linalg.norm(np.subtract(odom[:2], corner[:2])) <= ARRIVAL_TOLERANCE_M:
            passed_corner = True
        events = core.tick(now, 0.02)
        amrs.set_velocity(AMR.robot_id, *core.command)
        amrs.step(data, 0.02)
        if events:
            assert events[-1]["kind"] == "RESULT" and events[-1]["success"]
            break
    else:
        raise AssertionError("최종 목적지 도착 결과가 없음")

    assert passed_corner
    assert np.linalg.norm(np.subtract(amrs.odom(AMR.robot_id)[:2], goal[:2])) <= ARRIVAL_TOLERANCE_M


def test_cctv_coverage_includes_transport_and_west_coordinate_goals():
    from warehouse_coverage import camera_coverage

    regions = list(camera_coverage((-11.0, -10.55, 11.8, 9.85)))
    for expected, (x, y) in (("cctv_2", (-1.97, -4.28)), ("cctv_5", (-5.75, -4.32))):
        assert any(camera == expected and left <= x <= right and bottom <= y <= top
                   for camera, (left, bottom, right, top) in regions)
