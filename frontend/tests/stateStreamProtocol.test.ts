import { test } from "node:test";
import assert from "node:assert/strict";
import {
  buildStateStreamUrl,
  shouldRefreshFromSnapshot,
  type StateSnapshotMessage,
} from "../src/hooks/stateStreamProtocol.ts";


test("재연결 URL에 마지막 server revision을 넣는다", () => {
  assert.equal(
    buildStateStreamUrl("/api", "http://localhost:5173/site", 12),
    "ws://localhost:5173/api/ws/state?since_revision=12",
  );
  assert.equal(
    buildStateStreamUrl("https://backend.example/api", "https://console.example/", 7),
    "wss://backend.example/api/ws/state?since_revision=7",
  );
});


test("첫 연결과 FULL_RESYNC는 화면 상태를 다시 조회한다", () => {
  const initial: StateSnapshotMessage = {
    type: "STATE_SNAPSHOT",
    revision: 3,
    recovery_mode: "INITIAL",
  };
  const resync: StateSnapshotMessage = {
    type: "STATE_SNAPSHOT",
    revision: 3,
    recovery_mode: "FULL_RESYNC",
    resume_from_revision: 10,
  };

  assert.equal(shouldRefreshFromSnapshot(undefined, initial), true);
  assert.equal(shouldRefreshFromSnapshot(3, resync), true);
});


test("같은 revision의 RESUMED와 HEARTBEAT는 중복 조회하지 않는다", () => {
  for (const recovery_mode of ["RESUMED", "HEARTBEAT"] as const) {
    assert.equal(
      shouldRefreshFromSnapshot(5, {
        type: "STATE_SNAPSHOT",
        revision: 5,
        recovery_mode,
      }),
      false,
    );
  }
});


test("LIVE revision 변경만 화면 상태를 다시 조회한다", () => {
  assert.equal(
    shouldRefreshFromSnapshot(5, {
      type: "STATE_SNAPSHOT",
      revision: 6,
      recovery_mode: "LIVE",
    }),
    true,
  );
  assert.equal(
    shouldRefreshFromSnapshot(6, {
      type: "STATE_SNAPSHOT",
      revision: 6,
      recovery_mode: "LIVE",
    }),
    false,
  );
});


test("잘못된 메시지와 revision은 무시한다", () => {
  assert.equal(shouldRefreshFromSnapshot(1, { type: "OTHER", revision: 2 }), false);
  assert.equal(
    shouldRefreshFromSnapshot(1, { type: "STATE_SNAPSHOT", revision: -1 }),
    false,
  );
  assert.equal(
    shouldRefreshFromSnapshot(1, { type: "STATE_SNAPSHOT", revision: 1.5 }),
    false,
  );
});

test("reconnect sends the stream ID with the revision", () => {
  const url = new URL(buildStateStreamUrl("/api", "https://console.example/", 5, "stream-a"));
  assert.equal(url.searchParams.get("since_revision"), "5");
  assert.equal(url.searchParams.get("since_stream_id"), "stream-a");
});

test("a different stream invalidates the same revision", () => {
  const snapshot = { type: "STATE_SNAPSHOT", revision: 5, stream_id: "stream-b" };
  assert.equal(shouldRefreshFromSnapshot(5, snapshot, "stream-a"), true);
  assert.equal(shouldRefreshFromSnapshot(5, snapshot, "stream-b"), false);
});
