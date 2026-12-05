import { Link } from "react-router-dom";
import type { Robot, TaskOrder } from "../api/types";
import { Status, time } from "./ui";

export function RobotReport({ robot, tasks }: { robot: Robot; tasks?: TaskOrder[] }) {
  const { x, y, z } = robot.pose.position;
  const speed = Math.hypot(robot.velocity.x, robot.velocity.y, robot.velocity.z);
  const battery = robot.battery_level == null ? undefined : Math.round(robot.battery_level * 100);

  return (
    <section className="robot-report" aria-label={`${robot.robot_id} 상세 상태`}>
      <header className="robot-report-head">
        <h3>{robot.robot_id}</h3>
        <Status value={robot.status} />
      </header>
      <dl className="robot-metrics">
        <div><dt>최근 갱신</dt><dd>{time(robot.updated_at)}</dd></div>
        <div><dt>최근 하트비트</dt><dd>{robot.last_heartbeat_at ? time(robot.last_heartbeat_at) : "미수신"}</dd></div>
        <div>
          <dt>배터리</dt>
          <dd>{battery === undefined ? "미계측" : `${battery}%`}</dd>
        </div>
        <div><dt>이동 속도</dt><dd>{speed.toFixed(2)} m/s</dd></div>
        <div className="robot-position">
          <dt>위치 · {robot.pose.frame_id}</dt>
          <dd>X {x.toFixed(2)} · Y {y.toFixed(2)} · Z {z.toFixed(2)} m</dd>
        </div>
      </dl>
      <div className="robot-report-tasks">
        <h3>현재 작업</h3>
        {tasks === undefined ? <p>작업 상태를 확인할 수 없습니다.</p> : tasks.length === 0 ? <p>진행·보류 작업 없음</p> : (
          <ul>
            {tasks.map((task) => (
              <li key={task.task_id}>
                <div>
                  <Link to={`/proposals/${task.task_id}`}>{task.instruction || task.task_id}</Link>
                  <Status value={task.status} />
                </div>
                <small>목적지 {task.destination.type === "ZONE" ? task.destination.zone_id
                  : `${task.destination.position.x}, ${task.destination.position.y}, ${task.destination.position.z} m`}</small>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
