import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { CctvView } from "../components/CctvView";
import { ApiError, api } from "../api/client";
import { usePolling } from "../hooks/usePolling";
import { Async, Panel, Status, Table, time } from "../components/ui";
import type { HazardEvent } from "../api/types";

function awaitingCv(hazard: HazardEvent) {
  return hazard.severity === "CRITICAL" && hazard.hazard_type === "WORKER_INTRUSION" && hazard.status === "OPEN";
}

/** 흐름: CV가 등록한 위험 확인 → 현장 확인 → [운영자 해제]. CRITICAL은 운영자만 해제할 수 있다. */
export function Hazards() {
  const hazards = usePolling(api.hazards);
  const auth = usePolling(api.authStatus, 5000, false);
  const [filter, setFilter] = useState<"OPEN" | "ALL">("OPEN");
  const [search, setSearch] = useSearchParams();
  const reviewId = search.get("review");
  const selected = hazards.data?.find((hazard) => hazard.hazard_id === reviewId);
  const dialog = useRef<HTMLDialogElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const operator = auth.data?.enabled === false || ["OPERATOR", "ADMIN"].includes(auth.data?.role ?? "");
  const canResolve = operator && selected && selected.status !== "RESOLVED" && !awaitingCv(selected) && !hazards.error;

  useEffect(() => {
    const element = dialog.current;
    if (reviewId && element && !element.open) element.showModal();
    if (!reviewId && element?.open) element.close();
  }, [reviewId]);

  const startReview = (id: string) => {
    setError(undefined);
    setSearch({ review: id }, { replace: true });
  };
  const closeReview = () => {
    setError(undefined);
    setSearch({}, { replace: true });
  };
  const resolve = async () => {
    if (!selected || !canResolve || busy) return;
    setBusy(true);
    setError(undefined);
    try {
      await api.resolveHazard(selected.hazard_id);
      closeReview();
    } catch (e) {
      setError(e instanceof ApiError ? JSON.stringify(e.detail) : String(e));
    } finally {
      setBusy(false);
      hazards.refresh();
    }
  };

  const action = (hazard: HazardEvent) => {
    if (hazard.status === "RESOLVED") return null;
    return (
      <button className="compact-button" onClick={() => startReview(hazard.hazard_id)}>
        {awaitingCv(hazard) || !operator ? "CCTV 확인" : "CCTV 확인 후 해제"}
      </button>
    );
  };

  return (
    <>
      <div className="page-head">
        <div className="page-head-copy"><span className="eyebrow">위험 모니터링</span><h1>CV 확인 뒤, 관리자가 해제합니다.</h1><p>CRITICAL 작업자 침입은 모든 CCTV가 2초간 안전을 확인해도 차단을 유지합니다. 관리자 승인과 RESUME 검증까지 끝나야 로봇이 복귀합니다.</p></div>
        <select value={filter} onChange={(e) => setFilter(e.target.value as "OPEN" | "ALL")} aria-label="상태 필터">
          <option value="OPEN">열린 위험</option>
          <option value="ALL">전체</option>
        </select>
      </div>
      <dialog ref={dialog} className="hazard-review" aria-labelledby="hazard-review-title" onCancel={(event) => {
        event.preventDefault();
        if (!busy) closeReview();
      }}>
        {reviewId && (
          <>
            <header className="hazard-review-head">
              <h2 id="hazard-review-title">위험 해제 전 현장 확인</h2>
              <button type="button" className="compact-button" disabled={busy} onClick={closeReview} autoFocus>닫기</button>
            </header>
            {selected ? (
              <>
                <div className="hazard-review-summary">
                  <Status value={selected.severity} />
                  <strong>{selected.zone_id}</strong>
                  <span>{selected.hazard_type}</span>
                  <span>관련 로봇 {selected.related_robot_ids.join(", ") || "없음"}</span>
                </div>
                <h3>창고 CCTV · 현재 영상</h3>
                <CctvView />
                <footer className="hazard-review-footer">
                  <span role="status">{selected.status === "RESOLVED" ? "이미 해제된 위험입니다."
                    : awaitingCv(selected) ? "CV 안전 확인 대기"
                    : !operator ? "OPERATOR 또는 ADMIN 권한이 필요합니다."
                    : hazards.error ? "최신 위험 상태를 확인할 수 없습니다."
                    : "현장을 확인한 뒤 해제하세요."}</span>
                  <button type="button" className="primary" disabled={!canResolve || busy} onClick={resolve}>
                    {busy ? "해제 중…" : "확인 후 관리자 해제"}
                  </button>
                </footer>
              </>
            ) : <p>{hazards.loading ? "위험 정보를 불러오는 중…" : "위험 정보를 확인할 수 없습니다."}</p>}
            {error && <p className="error" role="alert">{error}</p>}
          </>
        )}
      </dialog>
      {(["CRITICAL", "WARNING"] as const).map((severity) => (
        <Panel key={severity} className={`hazard-panel ${severity.toLowerCase()}`} title={`${severity} 위험`}>
          <Async state={hazards}>
            {(rows) => (
              <Table rows={rows.filter((h) => h.severity === severity && (filter === "ALL" || h.status !== "RESOLVED"))}
                     rowKey={(h) => h.hazard_id} empty="없음" columns={[
                { key: "type", label: "유형", render: (h) => h.hazard_type },
                { key: "zone", label: "구역", render: (h) => h.zone_id },
                { key: "robots", label: "관련 로봇", render: (h) => h.related_robot_ids.join(", ") || "-" },
                { key: "obs", label: "근거 관측", render: (h) => h.source_observation_ids.length },
                { key: "conf", label: "신뢰도", render: (h) => h.confidence.toFixed(2) },
                { key: "at", label: "감지", render: (h) => time(h.detected_at) },
                { key: "status", label: "상태", render: (h) => <Status value={h.status} /> },
                { key: "clear", label: "복귀 게이트", render: (h) => h.status === "OPEN" ? "위험 관측 중" : h.status === "ACKNOWLEDGED" ? "CV 안전 확인 · 승인 대기" : "관리자 해제 완료" },
                { key: "act", label: "", render: action },
              ]} />
            )}
          </Async>
        </Panel>
      ))}
    </>
  );
}
