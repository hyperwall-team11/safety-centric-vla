import assert from "node:assert/strict";
import { test } from "node:test";

import { cameraImageUrl, pickLiveCamera } from "../src/components/cctvSource.ts";

test("선택한 카메라는 MJPEG 연속 영상 주소를 쓴다", () => {
  assert.equal(cameraImageUrl("/cctv", "cctv_2", 12.5, true), "/cctv/stream/cctv_2");
  assert.equal(cameraImageUrl("/cctv", "cctv_2", null, true), "/cctv/stream/cctv_2");
});

test("나머지 카메라는 프레임 시각을 붙인 최신 JPEG를 쓴다", () => {
  assert.equal(cameraImageUrl("/cctv", "cctv_3", 12.5, false), "/cctv/snapshot/cctv_3?frame=12.5");
  assert.equal(cameraImageUrl("/cctv", "cctv_3", null, false), undefined);
});

test("요청한 카메라가 없으면 첫 카메라를 고른다", () => {
  assert.equal(pickLiveCamera(["cctv_1", "cctv_2"], "cctv_2"), "cctv_2");
  assert.equal(pickLiveCamera(["cctv_1", "cctv_2"], "cctv_9"), "cctv_1");
  assert.equal(pickLiveCamera(["cctv_1", "cctv_2"]), "cctv_1");
  assert.equal(pickLiveCamera([]), undefined);
});
