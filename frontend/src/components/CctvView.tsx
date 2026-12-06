import { useEffect, useState } from "react";

import { cameraImageUrl, pickLiveCamera } from "./cctvSource";

// 선택한 카메라 한 대는 MJPEG 연속 영상으로, 나머지는 최신 JPEG를 1초마다 조회한다.
// 카메라마다 MJPEG 연결을 열면 여섯 대가 브라우저의 HTTP/1.1 연결을 모두 점유할 수 있다.
// 개발 서버는 /cctv를 cctv_stream(기본 127.0.0.1:8081)으로 프록시한다(vite.config.ts).
const CCTV_BASE = import.meta.env.VITE_CCTV_BASE ?? "/cctv";
const CAMERA_POLL_MS = 1000;
// 마지막 프레임이 이보다 오래되면 "신호 끊김"으로 본다(원본 15Hz 기준 넉넉히).
const STALE_SEC = 3;

type CameraInfo = { sensor_id: string; last_frame_at: number | null };
type State = "connecting" | "live" | "stale" | "offline";

/** 연결이 잠시 끊겨도 마지막으로 확인한 카메라 목록을 유지한다. */
function useCameraStatus(baseUrl: string) {
  const [cameras, setCameras] = useState<CameraInfo[]>([]);
  const [reachable, setReachable] = useState<boolean>();
  useEffect(() => {
    let alive = true;
    const load = () => fetch(`${baseUrl}/cameras`)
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
  }, [baseUrl]);
  return { cameras, reachable };
}

type TileProps = {
  baseUrl: string; sensorId: string; info: CameraInfo; reachable: boolean; live: boolean; onSelect: () => void;
};

function CameraTile({ baseUrl, sensorId, info, reachable, live, onSelect }: TileProps) {
  const [imageState, setImageState] = useState<{ url: string; loaded: boolean }>();
  // 연속 영상 연결이 실패하면 이 타일은 최신 JPEG 조회로 되돌린다.
  const [streamFailed, setStreamFailed] = useState(false);
  useEffect(() => { if (!live) setStreamFailed(false); }, [live]);
  const frameTime = info.last_frame_at;
  const streaming = live && !streamFailed;
  const snapshotUrl = cameraImageUrl(baseUrl, sensorId, frameTime, streaming);
  const age = frameTime === null ? undefined : Date.now() / 1000 - frameTime;
  const failed = imageState?.url === snapshotUrl && imageState?.loaded === false;
  const state: State = !reachable || failed ? "offline"
    : age === undefined ? "connecting"
    : age > STALE_SEC ? "stale"
    : imageState?.loaded ? "live" : "connecting";
  const label = { live: streaming ? "LIVE · 연속" : "LIVE", connecting: "연결 중", stale: "신호 끊김", offline: "영상 없음" }[state];

  return (
    <figure className="cctv-tile" data-state={state} data-streaming={streaming || undefined}
            role="button" tabIndex={0} aria-pressed={live} title={live ? undefined : "클릭하면 연속 영상으로 봅니다"}
            onClick={onSelect} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") onSelect(); }}>
      {reachable && snapshotUrl && (
        <img src={snapshotUrl} alt={`${sensorId} 실시간 영상`}
             onLoad={() => setImageState({ url: snapshotUrl, loaded: true })}
             onError={() => {
               if (streaming) setStreamFailed(true);
               else setImageState({ url: snapshotUrl, loaded: false });
             }} />
      )}
      {state !== "live" && (
        <div className="cctv-empty">
          <span className="camera-reticle" />
          <span>{state === "offline" ? "CCTV 스트림에 연결할 수 없습니다" : state === "stale" ? "최근 영상이 들어오지 않습니다" : "영상을 기다리는 중"}</span>
        </div>
      )}
      <figcaption><span className="cctv-dot" />{sensorId}<em>{label}</em></figcaption>
    </figure>
  );
}

type ViewProps = {
  baseUrl?: string;
  liveSensorId?: string;
  /** featured: 연속 영상 카메라를 크게, 나머지를 아래 썸네일로 둔다(대시보드 메인 화면). */
  layout?: "grid" | "featured";
};

export function CctvView({ baseUrl = CCTV_BASE, liveSensorId, layout = "grid" }: ViewProps) {
  const { cameras, reachable } = useCameraStatus(baseUrl);
  const [selected, setSelected] = useState(liveSensorId);
  useEffect(() => setSelected(liveSensorId), [liveSensorId]);
  const live = pickLiveCamera(cameras.map(({ sensor_id }) => sensor_id), selected);
  if (reachable === undefined) return <p>CCTV 목록을 불러오는 중입니다.</p>;
  if (cameras.length === 0) {
    return reachable
      ? <p>CCTV 서버에 등록된 카메라가 없습니다.</p>
      : <p>CCTV 서버에 연결할 수 없습니다.</p>;
  }

  const tile = (camera: CameraInfo) => (
    <CameraTile key={camera.sensor_id} baseUrl={baseUrl} sensorId={camera.sensor_id} info={camera} reachable={reachable}
                live={camera.sensor_id === live} onSelect={() => setSelected(camera.sensor_id)} />
  );
  if (layout === "featured") {
    const main = cameras.find(({ sensor_id }) => sensor_id === live);
    return (
      <div className="cctv-featured">
        {main && <div className="cctv-main">{tile(main)}</div>}
        <div className="cctv-thumbs">{cameras.filter((camera) => camera !== main).map(tile)}</div>
      </div>
    );
  }
  return <div className="cctv-grid">{cameras.map(tile)}</div>;
}
