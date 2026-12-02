import { useEffect, useState } from "react";

// CCTV 서버의 최신 JPEG를 조회한다. 카메라마다 MJPEG 연결을 열면
// 여섯 대가 브라우저의 HTTP/1.1 연결을 모두 점유할 수 있다.
// 개발 서버는 /cctv를 cctv_stream(기본 127.0.0.1:8081)으로 프록시한다(vite.config.ts).
const CCTV_BASE = import.meta.env.VITE_CCTV_BASE ?? "/cctv";
const CAMERA_POLL_MS = 1000;
// 마지막 프레임이 이보다 오래되면 "신호 끊김"으로 본다(원본 15Hz 기준 넉넉히).
const STALE_SEC = 3;

type CameraInfo = { sensor_id: string; last_frame_at: number | null };
type State = "connecting" | "live" | "stale" | "offline";

/** 연결이 잠시 끊겨도 마지막으로 확인한 카메라 목록을 유지한다. */
function useCameraStatus() {
  const [cameras, setCameras] = useState<CameraInfo[]>([]);
  const [reachable, setReachable] = useState<boolean>();
  useEffect(() => {
    let alive = true;
    const load = () => fetch(`${CCTV_BASE}/cameras`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((cameras: CameraInfo[]) => {
        if (!alive) return;
        setCameras(cameras);
        setReachable(true);
      })
      .catch(() => alive && setReachable(false));
    load();
    const t = window.setInterval(load, CAMERA_POLL_MS);
    return () => { alive = false; window.clearInterval(t); };
  }, []);
  return { cameras, reachable };
}

function CameraTile({ sensorId, info, reachable }: { sensorId: string; info: CameraInfo; reachable: boolean }) {
  const [imageState, setImageState] = useState<{ url: string; loaded: boolean }>();
  const frameTime = info.last_frame_at;
  const snapshotUrl = frameTime === null ? undefined
    : `${CCTV_BASE}/snapshot/${encodeURIComponent(sensorId)}?frame=${frameTime}`;
  const age = frameTime === null ? undefined : Date.now() / 1000 - frameTime;
  const failed = imageState?.url === snapshotUrl && imageState?.loaded === false;
  const state: State = !reachable || failed ? "offline"
    : age === undefined ? "connecting"
    : age > STALE_SEC ? "stale"
    : imageState?.loaded ? "live" : "connecting";
  const label = { live: "LIVE", connecting: "연결 중", stale: "신호 끊김", offline: "영상 없음" }[state];

  return (
    <figure className="cctv-tile" data-state={state}>
      {reachable && snapshotUrl && (
        <img src={snapshotUrl} alt={`${sensorId} 실시간 영상`}
             onLoad={() => setImageState({ url: snapshotUrl, loaded: true })}
             onError={() => setImageState({ url: snapshotUrl, loaded: false })} />
      )}
      {state !== "live" && (
        <div className="cctv-empty">
          <span className="camera-reticle" />
          <span>{state === "offline" ? "CCTV 스트림에 연결할 수 없습니다" : state === "stale" ? "최근 영상이 들어오지 않습니다" : "영상을 기다리는 중"}</span>
          {state === "offline" && <small><code>pixi run cctv-stream</code></small>}
        </div>
      )}
      <figcaption><span className="cctv-dot" />{sensorId}<em>{label}</em></figcaption>
    </figure>
  );
}

export function CctvView() {
  const { cameras, reachable } = useCameraStatus();
  if (reachable === undefined) return <p>CCTV 목록을 불러오는 중입니다.</p>;
  if (cameras.length === 0) {
    return reachable
      ? <p>CCTV 서버에 등록된 카메라가 없습니다.</p>
      : <p>CCTV 목록을 불러올 수 없습니다. <code>pixi run cctv-stream</code></p>;
  }

  return (
    <div className="cctv-grid">
      {cameras.map((camera) => (
        <CameraTile key={camera.sensor_id} sensorId={camera.sensor_id} info={camera} reachable={reachable} />
      ))}
    </div>
  );
}
