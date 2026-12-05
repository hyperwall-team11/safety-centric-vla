import { Link } from "react-router-dom";
import type { HazardEvent } from "../api/types";
import { usePolling } from "../hooks/usePolling";
import { Icon } from "./Icon";
import { time } from "./ui";

const FALL_STATUS = import.meta.env.VITE_FALL_STATUS_URL ?? "/warehouse-fall-status";

type FallInspection = {
  hazard_id: string | null;
  sensor_id: string;
  positive_frames: number;
  frame_count: number;
  detected_at: string;
};

async function latestFallInspection(): Promise<FallInspection | null> {
  const response = await fetch(FALL_STATUS, { cache: "no-store", signal: AbortSignal.timeout(4500) });
  if (!response.ok) throw new Error("낙상 점검 결과를 불러올 수 없습니다.");
  const status: { fall: FallInspection | null } = await response.json();
  return status.fall;
}

export function FallWarning({ hazards }: { hazards?: HazardEvent[] }) {
  const inspection = usePolling(latestFallInspection, 3000, false);
  const fall = inspection.data;
  if (!fall || fall.positive_frames < 1) return null;

  const hazard = hazards?.find((item) => item.hazard_id === fall.hazard_id);
  // 같은 위험 ID로 재점검할 수 있으므로 이번 감지 이후에 해제된 기록만 적용한다.
  if (hazard?.status === "RESOLVED" && hazard.resolved_at
      && Date.parse(hazard.resolved_at) >= Date.parse(fall.detected_at)) return null;

  const destination = fall.hazard_id
    ? `/hazards?${new URLSearchParams({ review: fall.hazard_id })}`
    : "/site";
  return (
    <aside className="banner fall-warning" role="alert" aria-atomic="true">
      <Icon name="hazard" />
      <span>
        <strong>{fall.hazard_id ? "작업자 낙상 감지" : "작업자 낙상 의심"}</strong>
        <small>{hazard?.zone_id ?? "후방작업통로"} · {fall.sensor_id} · {time(fall.detected_at)} · {fall.positive_frames}/{fall.frame_count} 프레임
          {fall.hazard_id ? "" : " · 위험 등록 기준 미달"}</small>
      </span>
      <Link to={destination}>{fall.hazard_id ? "위험·CCTV 확인" : "현장 CCTV 보기"} <Icon name="arrow" /></Link>
    </aside>
  );
}
