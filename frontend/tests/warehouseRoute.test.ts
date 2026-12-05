import assert from "node:assert/strict";
import test from "node:test";
import { previewWarehouseRoute } from "../src/pages/warehouseRoute.ts";

const floor = { left: 0, right: 12, bottom: 0, top: 8 };
const shelf = { left: 5, right: 7, bottom: 2, top: 6 };

test("선반을 가로지르는 직선 대신 코너를 경유한다", () => {
  const start = { x: 2, y: 4 };
  const target = { x: 10, y: 4 };
  const route = previewWarehouseRoute(start, target, floor, [shelf]);
  assert.ok(route && route.length > 2);
  assert.deepEqual(route[0], start);
  assert.deepEqual(route.at(-1), target);
  assert.ok(route.some((p) => p.y < 1.31 || p.y > 6.69));
});

test("선반 내부와 바닥 밖 좌표는 후보를 반환하지 않는다", () => {
  const start = { x: 2, y: 4 };
  assert.equal(previewWarehouseRoute(start, { x: 6, y: 4 }, floor, [shelf]), undefined);
  assert.equal(previewWarehouseRoute(start, { x: 11.8, y: 4 }, floor, [shelf]), undefined);
});

test("직선이 비어 있으면 시작점과 목적지만 반환한다", () => {
  const start = { x: 2, y: 4 };
  const target = { x: 3, y: 4 };
  assert.deepEqual(previewWarehouseRoute(start, target, floor, [shelf]), [start, target]);
});
