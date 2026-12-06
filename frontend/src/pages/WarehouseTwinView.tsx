import { useEffect, useMemo, useRef, useState, type PointerEvent } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { api, ApiError } from "../api/client";
import { SiteWork } from "./SiteWork";
import type { HazardEvent, Robot, TaskOrderPreview } from "../api/types";
import type { FallInspection } from "../components/FallWarning";
import { usePolling } from "../hooks/usePolling";
import { containsPoint, previewWarehouseRoute } from "./warehouseRoute";
import facility from "../assets/warehouseFacility.json";

const simulatedPoint = (x: number, y: number, z: number) => new THREE.Vector3(x, z, -y);

const [left, bottom, right, top] = facility.bounds;
const previewBounds = { left, bottom, right, top };
// 랙 선반과 작업대의 바닥 투영을 사용한다. 바닥 표식은 장애물이 아니다.
const fixedObstacles = facility.fixed.filter(({ kind, size }) => kind === "wall" || (kind === "rack" && size[0] > .2))
  .filter(({ position: [, , z] }) => z < 1.1)
  .map(({ position: [x, y], size: [w, d] }) => ({ left: x - w / 2, right: x + w / 2, bottom: y - d / 2, top: y + d / 2 }));
function zoneRing(geometry: Record<string, unknown>) {
  const shape = geometry as { points?: number[][]; coordinates?: number[][][] };
  return shape.points ?? shape.coordinates?.[0] ?? [];
}

function box(width: number, depth: number, height: number, color: number) {
  return new THREE.Mesh(new THREE.BoxGeometry(width, height, depth), new THREE.MeshStandardMaterial({ color }));
}

function clear(group: THREE.Group) {
  group.traverse((object) => {
    if (object instanceof THREE.Mesh || object instanceof THREE.Line) {
      object.geometry.dispose();
      object.material.dispose();
    }
  });
  group.clear();
}

function addFacility(group: THREE.Group) {
  const [left, bottom, right, top] = facility.bounds;
  const floor = box(right - left, top - bottom, .22, 0xf4f8ff);
  floor.position.copy(simulatedPoint((left + right) / 2, (bottom + top) / 2, -.12));
  group.add(floor);
  for (const { position: [x, y, z], size: [w, d, height], kind } of facility.fixed) {
    const wall = kind === "wall";
    const h = wall ? 1.1 : height;
    const item = box(w, d, h, wall ? 0xdbe4f3 : kind === "marking" ? 0xc3d5eb : 0xa9bdd9);
    item.position.copy(simulatedPoint(x, y, wall ? h / 2 : z));
    group.add(item);
  }
}

function addPin(group: THREE.Group, x: number, y: number, z: number, color: number, size: number) {
  const pin = new THREE.Mesh(new THREE.SphereGeometry(size, 16, 12), new THREE.MeshStandardMaterial({ color }));
  pin.position.copy(simulatedPoint(x, y, z));
  group.add(pin);
}

function fresh(timestamp: string, now: number, seconds: number) {
  const age = now - Date.parse(timestamp);
  return age >= 0 && age <= seconds * 1000;
}

type Props = {
  robots?: Robot[];
  hazards: HazardEvent[];
  fall?: FallInspection | null;
  selectedRobotId?: string;
  selectedZoneId?: string;
};

export default function WarehouseTwinView({ robots, hazards, fall, selectedRobotId, selectedZoneId }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<{ camera: THREE.OrthographicCamera; controls: OrbitControls; objects: THREE.Group; draw: () => void }>();
  const [unavailable, setUnavailable] = useState(false);
  const pointerStart = useRef<{ id: number; x: number; y: number }>();
  const [target, setTarget] = useState<{ x: number; y: number }>();
  const [commandRobotId, setCommandRobotId] = useState<string>();
  const [patrolRoute, setPatrolRoute] = useState<{ x: number; y: number }[]>();
  const [prefill, setPrefill] = useState<{ mapInstruction: string; mapFrame: string }>();
  const routeRobot = robots?.find((robot) => robot.robot_id === commandRobotId)
    ?? robots?.find((robot) => robot.robot_id === selectedRobotId)
    ?? robots?.find((robot) => robot.status === "IDLE") ?? robots?.[0];
  const commandRobot = routeRobot?.robot_id;
  const [cameraId, setCameraId] = useState("");
  const [now, setNow] = useState(Date.now);
  const zones = usePolling(api.zones, 5000);
  const workers = usePolling(api.workers, 1000);
  const observedObjects = usePolling(api.physicalObjects, 3000);
  const activeFall = fall?.hazard_id && hazards.some((hazard) => hazard.hazard_id === fall.hazard_id);
  const fallBox = activeFall ? [...(fall?.observations ?? [])].reverse().find((frame) => frame.boxes.length)?.boxes[0]?.ground : undefined;

  const closedZones = useMemo(() => (zones.data ?? []).filter((zone) =>
    zone.frame_id === facility.frame_id && (zone.zone_type === "KEEP_OUT" || hazards.some((item) => item.zone_id === zone.zone_id))),
    [hazards, zones.data]);
  const barriers = useMemo(() => [
    ...fixedObstacles,
    ...closedZones.flatMap(({ geometry }) => {
      const ring = zoneRing(geometry);
      if (ring.length < 3) return [];
      const xs = ring.map(([x]) => x);
      const ys = ring.map(([, y]) => y);
      return [{ left: Math.min(...xs), right: Math.max(...xs), bottom: Math.min(...ys), top: Math.max(...ys) }];
    }),
  ], [closedZones]);
  const origin = routeRobot?.pose.frame_id === facility.frame_id ? routeRobot.pose.position : undefined;
  const zoneAt = (point: { x: number; y: number }) => (zones.data ?? []).find((zone) =>
    zone.frame_id === facility.frame_id && zone.zone_type !== "KEEP_OUT" && !closedZones.includes(zone)
    && containsPoint(point, zoneRing(zone.geometry)));
  const destinationZone = target ? zoneAt(target) : undefined;
  const goalX = target?.x;
  const goalY = target?.y;
  const route = useMemo(() => origin && target ? previewWarehouseRoute(origin, target, previewBounds, barriers) : undefined,
    [origin, target, barriers]);

  const planMove = (preview: TaskOrderPreview) => {
    const robot = robots?.find((value) => value.robot_id === preview.target_robot_id);
    const destination = preview.destination;
    const zone = destination.type === "ZONE"
      ? zones.data?.find((value) => value.zone_id === destination.zone_id && value.frame_id === facility.frame_id)
      : zoneAt(destination.position);
    const goal = destination.type === "COORDINATE" ? destination.position
      : zone?.geometry.navigation_target as { x?: number; y?: number } | undefined;
    if (!zone || zone.zone_type === "KEEP_OUT" || closedZones.includes(zone)
        || typeof goal?.x !== "number" || typeof goal.y !== "number"
        || (destination.type === "COORDINATE" && (destination.frame_id !== facility.frame_id || destination.position.z !== 0))) {
      throw new ApiError(422, "CCTV 관측 구역 안의 바닥 좌표나 등록 이동 구역을 지정하세요.");
    }
    if (!robot || robot.pose.frame_id !== facility.frame_id) {
      throw new ApiError(409, "선택한 로봇의 지도 좌표를 확인할 수 없습니다.");
    }
    const path = previewWarehouseRoute(robot.pose.position, { x: goal.x, y: goal.y }, previewBounds, barriers);
    if (!path) throw new ApiError(422, "목적지까지의 후보 경로를 찾지 못했습니다.");
    setCommandRobotId(robot.robot_id);
    setTarget({ x: goal.x, y: goal.y });
    return { frame: facility.frame_id, speed: robot.motion_limits.max_speed, route: path };
  };

  useEffect(() => {
    const element = host.current;
    if (!element) return;
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true });
    } catch {
      setUnavailable(true);
      return;
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    element.appendChild(renderer.domElement);
    renderer.domElement.setAttribute("aria-label", "창고 시설과 관측 위치의 3D 지도");
    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0xe9f0fa);
    scene.add(new THREE.HemisphereLight(0xffffff, 0xa3b8d5, 2));
    const light = new THREE.DirectionalLight(0xffffff, 2.1);
    light.position.set(-9, 16, 8);
    scene.add(light);

    const camera = new THREE.OrthographicCamera(-16, 16, 12, -12, .1, 120);
    camera.position.set(-25, 25, 27);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.minZoom = .55;
    controls.maxZoom = 3;
    controls.maxPolarAngle = Math.PI * .47;
    controls.target.set(.4, .2, .35);
    controls.update();
    const structure = new THREE.Group();
    addFacility(structure);
    const objects = new THREE.Group();
    scene.add(structure, objects);
    const draw = () => renderer.render(scene, camera);
    view.current = { camera, controls, objects, draw };
    const resize = new ResizeObserver(() => {
      const { width, height } = element.getBoundingClientRect();
      if (!width || !height) return;
      const aspect = width / height;
      const halfHeight = Math.max(10, 16 / aspect);
      camera.left = -halfHeight * aspect;
      camera.right = halfHeight * aspect;
      camera.top = halfHeight;
      camera.bottom = -halfHeight;
      camera.updateProjectionMatrix();
      renderer.setSize(width, height);
      draw();
    });
    resize.observe(element);
    controls.addEventListener("change", draw);
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => {
      window.clearInterval(timer);
      resize.disconnect();
      controls.dispose();
      clear(objects);
      clear(structure);
      renderer.dispose();
      renderer.domElement.remove();
      view.current = undefined;
    };
  }, []);

  useEffect(() => {
    const current = view.current;
    if (!current) return;
    const { objects, draw } = current;
    clear(objects);
    for (const camera of facility.cameras) {
      const [x, y] = camera.position;
      const highlighted = cameraId === camera.id;
      addPin(objects, x, y, 1.0, highlighted ? 0x1674ec : 0x526784, highlighted ? .50 : .29);
      if (highlighted) {
        const angle = camera.yaw;
        const shape = new THREE.Shape();
        shape.moveTo(x, y);
        for (const edge of [angle - .45, angle + .45]) shape.lineTo(x + Math.cos(edge) * 5, y + Math.sin(edge) * 5);
        const sector = new THREE.Mesh(new THREE.ShapeGeometry(shape), new THREE.MeshBasicMaterial({
          color: 0x4a98f0, transparent: true, opacity: .24, side: THREE.DoubleSide,
        }));
        sector.rotation.x = -Math.PI / 2;
        sector.position.y = .035;
        objects.add(sector);
      }
    }
    for (const zone of zones.data ?? []) {
      if (zone.frame_id !== facility.frame_id) continue;
      const hazard = hazards.find((item) => item.zone_id === zone.zone_id);
      if (!hazard && zone.zone_id.startsWith("cctv-coverage-")) continue;
      const color = hazard ? 0xf75c62 : zone.zone_id === selectedZoneId ? 0x3788ee : 0xb9d9fa;
      const geometry = zone.geometry as { points?: number[][]; coordinates?: number[][][] };
      const points = geometry.points ?? geometry.coordinates?.[0];
      if (!points || points.length < 3) continue;
      const shape = new THREE.Shape(points.map(([x, y]) => new THREE.Vector2(x, y)));
      const surface = new THREE.Mesh(new THREE.ShapeGeometry(shape), new THREE.MeshBasicMaterial({ color, side: THREE.DoubleSide }));
      surface.rotation.x = -Math.PI / 2;
      surface.position.y = .022;
      objects.add(surface);
    }
    for (const robot of robots ?? []) {
      if (robot.pose.frame_id !== facility.frame_id) continue;
      const { x, y, z } = robot.pose.position;
      const color = robot.status === "ESTOP" || robot.status === "HOLD" ? 0xe74a55
        : fresh(robot.updated_at, now, 5) ? 0x2378de : 0x7e98b8;
      const vehicle = box(.95, .64, .30, color);
      vehicle.position.copy(simulatedPoint(x, y, z + .15));
      objects.add(vehicle);
      if (robot.robot_id === selectedRobotId) addPin(objects, x, y, z + .64, 0x0d4a9d, .18);
    }
    for (const worker of workers.data?.workers ?? []) {
      if (worker.pose.frame_id !== facility.frame_id || !fresh(worker.last_seen_at, now, 2)) continue;
      const { x, y, z } = worker.pose.position;
      addPin(objects, x, y, z + .75, 0x21a783, .28);
    }
    for (const object of observedObjects.data ?? []) {
      if (!object.movable || object.pose.frame_id !== facility.frame_id || !fresh(object.updated_at, now, 5)) continue;
      const { x, y, z } = object.pose.position;
      const marker = box(.32, .32, .32, 0xe1a35d);
      marker.position.copy(simulatedPoint(x, y, z + .16));
      objects.add(marker);
    }
    const visibleRoute = patrolRoute ?? route;
    if (visibleRoute) {
      const line = new THREE.Line(
        new THREE.BufferGeometry().setFromPoints(visibleRoute.map(({ x, y }) => simulatedPoint(x, y, .17))),
        new THREE.LineBasicMaterial({ color: 0x174dd6, depthTest: false }),
      );
      line.renderOrder = 2;
      objects.add(line);
    }
    if (goalX !== undefined && goalY !== undefined) addPin(objects, goalX, goalY, .35, 0x3156d8, .23);
    if (fallBox) addPin(objects, fallBox.x, fallBox.y, fallBox.z + .28, 0xf04454, .36);
    draw();
  }, [cameraId, fallBox, hazards, now, observedObjects.data, robots, selectedRobotId, selectedZoneId, goalX, goalY, route, patrolRoute, workers.data, zones.data]);

  function pickDestination(event: PointerEvent<HTMLDivElement>) {
    const start = pointerStart.current;
    pointerStart.current = undefined;
    const current = view.current;
    if (!current || !start || start.id !== event.pointerId || event.button !== 0
      || Math.hypot(start.x - event.clientX, start.y - event.clientY) > 5) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const ndc = new THREE.Vector2(2 * (event.clientX - rect.left) / rect.width - 1,
      1 - 2 * (event.clientY - rect.top) / rect.height);
    const raycaster = new THREE.Raycaster();
    raycaster.setFromCamera(ndc, current.camera);
    const hit = raycaster.ray.intersectPlane(new THREE.Plane(new THREE.Vector3(0, 1, 0), 0), new THREE.Vector3());
    if (!hit) return;
    const [left, bottom, right, top] = facility.bounds;
    if (hit.x < left || hit.x > right || -hit.z < bottom || -hit.z > top) return;
    setTarget({ x: Math.round(hit.x * 100) / 100, y: Math.round(-hit.z * 100) / 100 });
  }

  function zoom(multiplier: number) {
    const current = view.current;
    if (!current) return;
    current.camera.zoom = THREE.MathUtils.clamp(current.camera.zoom * multiplier, current.controls.minZoom, current.controls.maxZoom);
    current.camera.updateProjectionMatrix();
    current.draw();
  }

  if (unavailable) return <p className="empty-state">이 브라우저에서 WebGL을 열 수 없습니다. 2D 지도로 전환할 수 있어요.</p>;

  return (
    <div className="warehouse-twin">
      <div className="warehouse-twin-map">
        <div ref={host} className="warehouse-twin-canvas"
             onPointerDown={(event) => {
               if (event.isPrimary && event.button === 0) pointerStart.current = { id: event.pointerId, x: event.clientX, y: event.clientY };
               else pointerStart.current = undefined;
             }}
             onPointerUp={pickDestination}
             onPointerCancel={() => { pointerStart.current = undefined; }} />
        <label className="warehouse-twin-camera">
          <span>고정 CCTV 방향</span>
          <select value={cameraId} onChange={(event) => setCameraId(event.target.value)}>
            <option value="">전체</option>
            {facility.cameras.map(({ id }) => <option key={id} value={id}>{id.toUpperCase().replace("_", " ")}</option>)}
          </select>
        </label>
        <div className="warehouse-twin-zoom">
          <button type="button" aria-label="3D 지도 확대" onClick={() => zoom(1.25)}>+</button>
          <button type="button" aria-label="3D 지도 축소" onClick={() => zoom(.8)}>−</button>
        </div>
      </div>
      <div className="warehouse-twin-command">
        {target ? (
          <>
            <label>이동 로봇 <select value={commandRobot ?? ""} onChange={(event) => setCommandRobotId(event.target.value)}>
              {!commandRobot && <option value="">등록된 로봇 없음</option>}
              {robots?.map((robot) => <option key={robot.robot_id} value={robot.robot_id}>{robot.robot_id}</option>)}
            </select></label>
            <span>목적지 ({goalX?.toFixed(2)}, {goalY?.toFixed(2)}) m</span>
            <span role="status">{!origin ? "로봇 위치를 확인할 수 없습니다."
              : !route ? "선반·벽·차단 구역을 피하는 경로를 찾지 못했습니다."
              : route.length > 2 ? "선반과 벽을 피하는 후보 경로 · 미리보기"
              : "직선 후보 경로 · 미리보기"}</span>
            {commandRobot && destinationZone && route && target ? (
              <button type="button" className="compact-button primary" onClick={() => setPrefill({
                mapFrame: facility.frame_id, mapInstruction: `${commandRobot} 로봇을 좌표 (${target.x.toFixed(2)}, ${target.y.toFixed(2)})로 이동해`,
              })}>
                이 좌표로 이동
              </button>
            ) : route && <small>CCTV 관측 구역 밖은 경로 미리보기만 지원합니다.</small>}
          </>
        ) : <span>{patrolRoute ? "서쪽 통로 · 한 바퀴 순찰 경로" : "지도에서 이동할 위치를 클릭하세요."}</span>}
      </div>
      <SiteWork embedded prefill={prefill} planMove={planMove} onPatrolRoute={setPatrolRoute} />
      <div className="warehouse-twin-legend">
        <span>시설 지도</span><span>파랑 · 로봇</span><span>초록 · 관측 작업자</span><span>주황 · 관측 물체</span><span>빨강 · 위험</span>
      </div>
    </div>
  );
}
