export type Point2 = { x: number; y: number };
export type Rect = { left: number; bottom: number; right: number; top: number };

// 적재 상태를 확인할 수 없어 control/mujoco/amr.py의 적재 팔레트 외접 반경을 사용한다.
const LOADED_AMR_RADIUS = Math.hypot(.55, .42);

export function containsPoint(point: Point2, polygon: number[][]) {
  let inside = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const [x, y] = polygon[i];
    const [px, py] = polygon[j];
    if ((y > point.y) !== (py > point.y) && point.x < (px - x) * (point.y - y) / (py - y) + x) {
      inside = !inside;
    }
  }
  return inside;
}

function intersects(a: Point2, b: Point2, rect: Rect) {
  let enter = 0;
  let exit = 1;
  for (const [start, end, min, max] of [
    [a.x, b.x, rect.left, rect.right],
    [a.y, b.y, rect.bottom, rect.top],
  ]) {
    const delta = end - start;
    if (delta === 0) {
      if (start < min || start > max) return false;
      continue;
    }
    const first = (min - start) / delta;
    const last = (max - start) / delta;
    enter = Math.max(enter, Math.min(first, last));
    exit = Math.min(exit, Math.max(first, last));
    if (enter > exit) return false;
  }
  return true;
}

export function previewWarehouseRoute(start: Point2, goal: Point2, bounds: Rect, obstacles: Rect[]) {
  const margin = LOADED_AMR_RADIUS;
  const expanded = obstacles.map(({ left, bottom, right, top }) => ({
    left: left - margin, bottom: bottom - margin, right: right + margin, top: top + margin,
  }));
  const valid = (p: Point2) => p.x >= bounds.left + margin && p.x <= bounds.right - margin
    && p.y >= bounds.bottom + margin && p.y <= bounds.top - margin
    && expanded.every((r) => !intersects(p, p, r));
  if (!valid(start) || !valid(goal)) return undefined;

  const clear = (a: Point2, b: Point2) => expanded.every((r) => !intersects(a, b, r));
  if (clear(start, goal)) return [start, goal];

  // 장애물 외곽 모서리를 연결한 가시 그래프에서 가장 짧은 후보를 찾는다.
  const offset = .01;
  const corners = expanded.flatMap(({ left, bottom, right, top }) =>
    [left - offset, right + offset].flatMap((x) => [bottom - offset, top + offset].map((y) => ({ x, y }))));
  const points = [start, goal, ...corners.filter(valid)];
  const distance = points.map((_, i) => i === 0 ? 0 : Infinity);
  const previous = points.map(() => -1);
  const pending = new Set(points.keys());

  while (pending.size) {
    let best = -1;
    for (const index of pending) {
      if (Number.isFinite(distance[index]) && (best < 0 || distance[index] < distance[best])) best = index;
    }
    if (best < 0) return undefined;
    if (best === 1) {
      const route = [];
      for (let i = best; i >= 0; i = previous[i]) route.unshift(points[i]);
      return route;
    }
    pending.delete(best);
    const a = points[best];
    for (const index of pending) {
      const b = points[index];
      const next = distance[best] + Math.hypot(b.x - a.x, b.y - a.y);
      if (next < distance[index] && clear(a, b)) {
        distance[index] = next;
        previous[index] = best;
      }
    }
  }
  return undefined;
}
