import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { ApiError, NetworkError, api } from "../api/client";
import { trajectoryPoints, type Point } from "../api/explain";
import { explainTaskError, type TaskErrorView } from "../api/taskError";
import type { TaskOrderPreview } from "../api/types";
import { usePolling } from "../hooks/usePolling";
import { ProposalReview, latestLog, planOverlay } from "../components/ProposalReview";
import { Panel } from "../components/ui";
import { CctvView } from "../components/CctvView";
import { SiteMap } from "./SiteMap";

const destination = (p: TaskOrderPreview) =>
  p.destination.type === "ZONE"
    ? `구역 ${p.destination.zone_id}`
    : `좌표 (${p.destination.position.x}, ${p.destination.position.y}, ${p.destination.position.z})`;

// task_parser.py가 읽는 형식: "<robot_id> 로봇을" + 따옴표 구역명 "<zone_id>"으로
const compose = (robotId?: string, zoneId?: string) =>
  `${robotId ? `${robotId} 로봇을 ` : ""}${zoneId ? `"${zoneId}"으로 ` : ""}이동해`;

const noop = () => Promise.resolve(undefined);

async function waitForWarehouseObservation() {
  const deadline = performance.now() + 12000;
  while (performance.now() < deadline) {
    const { observed_at } = await api.workers();
    const age = Date.now() - Date.parse(observed_at);
    // Leave time for the request to reach the backend before its two-second cutoff.
    if (age >= 0 && age < 1850) return;
    await new Promise((resolve) => window.setTimeout(resolve, 100));
  }
  throw new ApiError(503, "최신 CCTV 작업자 관측을 받지 못했습니다. 잠시 뒤 다시 시도하세요.");
}

/**
 * 현장 화면: 지도·CCTV 아래에서 바로 작업을 요청한다.
 * 흐름: (현장 지도에서 로봇·구역 선택 또는) 자연어 입력 → 해석 미리보기 → 작업 생성 + 행동 제안
 * → 같은 화면에서 안전 검증(위반 위치를 지도에 표시) → 승인 시 실행.
 */
type MapDraft = { mapInstruction?: unknown; mapFrame?: unknown; mapRoute?: { x: number; y: number }[] };
type MovePlan = { frame: string; speed: number; route: { x: number; y: number }[] };

export function SiteWork({ embedded = false, prefill, planMove, onPatrolRoute, defaultRobotId }: {
  embedded?: boolean;
  prefill?: MapDraft;
  planMove?: (preview: TaskOrderPreview) => MovePlan;
  onPatrolRoute?: (route: Point[] | undefined) => void;
  defaultRobotId?: string;
} = {}) {
  const location = useLocation();
  const mapDraft = embedded ? prefill : location.state as MapDraft | null;
  const requestId = embedded ? "warehouse-map-request" : "request";
  const mapInstruction = mapDraft?.mapInstruction;
  const [draftFrame, setDraftFrame] = useState(typeof mapDraft?.mapFrame === "string" ? mapDraft.mapFrame : undefined);
  const [instruction, setInstruction] = useState(typeof mapInstruction === "string" ? mapInstruction : "");
  useEffect(() => {
    if (typeof mapInstruction === "string") {
      document.getElementById(requestId)?.scrollIntoView({ block: "nearest" });
    }
  }, [mapInstruction, requestId]);
  const [preview, setPreview] = useState<TaskOrderPreview>();
  const [error, setError] = useState<TaskErrorView>();
  const [busy, setBusy] = useState(false);
  const [pickedRobot, setPickedRobot] = useState<string>();
  const [pickedZone, setPickedZone] = useState<string>();
  const [taskId, setTaskId] = useState<string>();
  const lastPrefill = useRef<MapDraft>();
  useEffect(() => {
    if (!embedded || !prefill || lastPrefill.current === prefill) return;
    lastPrefill.current = prefill;
    if (taskId || busy) return;
    setInstruction(typeof prefill.mapInstruction === "string" ? prefill.mapInstruction : "");
    setDraftFrame(typeof prefill.mapFrame === "string" ? prefill.mapFrame : undefined);
    setPreview(undefined);
    setError(undefined);
    document.querySelector<HTMLInputElement>("#warehouse-map-request input")?.focus({ preventScroll: true });
  }, [embedded, prefill, taskId, busy]);

  const task = usePolling(() => (taskId ? api.task(taskId) : noop()), 2000);
  const proposals = usePolling(() => (taskId ? api.taskProposals(taskId) : noop()), 2000);
  const logs = usePolling(() => (taskId ? api.executionLogs() : noop()), 2000);
  const robots = usePolling(api.robots, 5000);
  const zones = usePolling(api.zones, 5000);
  const warehouse = zones.data?.some((zone) => zone.zone_id === "횡단진입구역");
  // 실시간 모드에서는 상태 변경 때만 다시 조회하므로, 작업이 바뀌면 직접 한 번 조회한다
  // (작업 생성 직후의 변경 알림이 taskId 반영보다 먼저 올 수 있다).
  const { refresh: refreshTask } = task;
  const { refresh: refreshProposals } = proposals;
  const { refresh: refreshLogs } = logs;
  useEffect(() => { refreshTask(); refreshProposals(); refreshLogs(); }, [taskId, refreshTask, refreshProposals, refreshLogs]);
  const proposal = [...(proposals.data ?? [])].sort((a, b) => b.proposed_at.localeCompare(a.proposed_at))[0];
  const log = latestLog(logs.data, proposal?.proposal_id);
  useEffect(() => {
    onPatrolRoute?.(taskId && proposal?.model_name === "warehouse-patrol" ? trajectoryPoints(proposal) : undefined);
  }, [onPatrolRoute, proposal, taskId]);
  const overlay = planOverlay(task.data, proposal, log);
  const presetRobot = robots.data?.find((robot) => robot.status === "IDLE") ?? robots.data?.[0];
  const navigableZones = (zones.data ?? []).filter((zone) =>
    zone.zone_type !== "KEEP_OUT" && "navigation_target" in zone.geometry
  ).slice(0, 2);
  const commandPresets = presetRobot
    ? [
        ...navigableZones.map((zone) => ({
          label: `${zone.zone_id} 이동`,
          instruction: `${presetRobot.robot_id} 로봇을 "${zone.zone_id}"으로 이동해`,
          rejected: false,
        })),
        ...(navigableZones[0]
          ? [{
              label: "해석 거부 예시",
              instruction: `${presetRobot.robot_id} 로봇을 "${navigableZones[0].zone_id}"으로 이동하면 알려줘`,
              rejected: true,
            }]
          : []),
      ]
    : [];

  const pick = (robotId?: string, zoneId?: string) => {
    if (taskId) return; // 진행 중인 작업이 있으면 지도 선택으로 명령을 바꾸지 않는다.
    setPickedRobot(robotId);
    setPickedZone(zoneId);
    setDraftFrame(undefined);
    setInstruction(compose(robotId, zoneId));
    setPreview(undefined);
  };
  const applyPreset = (instruction: string) => {
    if (taskId) return;
    setDraftFrame(undefined);
    setInstruction(instruction);
    setPickedRobot(undefined);
    setPickedZone(undefined);
    setPreview(undefined);
    setError(undefined);
  };
  const destZone = preview?.destination.type === "ZONE" ? preview.destination.zone_id : undefined;
  const targetRobotId = pickedRobot ?? defaultRobotId;
  const isPatrol = destZone === "서쪽통로-순찰" && instruction.includes("순찰");

  const run = async (fn: () => Promise<unknown>, taskParsing = false) => {
    setBusy(true);
    setError(undefined);
    try { await fn(); } catch (e) {
      if (taskParsing && e instanceof ApiError) {
        setError(explainTaskError(e.detail));
      } else if (e instanceof ApiError) {
        setError({
          title: "요청을 완료하지 못했습니다",
          message: typeof e.detail === "string" ? e.detail : `Backend 응답 오류(HTTP ${e.status})`,
        });
      } else if (e instanceof NetworkError) {
        setError({ title: "연결을 확인해 주세요", message: e.message });
      } else {
        setError({
          title: "예상하지 못한 오류가 발생했습니다",
          message: "화면을 새로고침한 뒤 다시 시도해 주세요.",
        });
      }
    } finally {
      setBusy(false);
      task.refresh(); proposals.refresh(); logs.refresh();
    }
  };
  const reset = () => {
    setDraftFrame(undefined);
    setTaskId(undefined); setPreview(undefined); setInstruction(""); setPickedRobot(undefined); setPickedZone(undefined); setError(undefined);
  };

  const step = taskId ? 3 : preview ? 2 : 1;

  return (
    <>
      {!embedded && <><div className="page-head"><div className="page-head-copy"><span className="eyebrow">현장 · 작업 요청</span><h1>현장을 보며 작업을 요청합니다.</h1><p>지도에서 로봇과 구역을 고르거나 지시를 입력하면, 안전 규칙으로 검증한 뒤 실행합니다.</p></div></div>
      <div className="columns site-top">
        <Panel title="현장 지도" className="map-panel">
          <SiteMap
                   selectedRobotId={proposal?.robot_id ?? preview?.target_robot_id ?? pickedRobot}
                   selectedZoneId={destZone ?? pickedZone}
                   onRobotClick={taskId ? undefined : (id) => pick(id, pickedZone)}
                   onZoneClick={taskId ? undefined : (id) => pick(pickedRobot, id)}
                   plan={overlay.plan} violation={overlay.violation} />
          <p className="map-hint">
            {taskId ? "선은 제안된 이동, 빨간 구역·작업자는 안전 검증에서 위반 원인으로 지목된 곳입니다."
                    : "로봇과 구역을 누르면 아래 명령이 채워집니다."}
          </p>
        </Panel>
        <Panel title="CCTV" className="camera-panel">
          <CctvView />
        </Panel>
      </div></>}

      <section id={requestId} className={embedded ? "request-card request-card-compact" : "request-card"} aria-label={embedded ? "자연어 명령" : "작업 요청"}>
        {!embedded && <header className="request-card-head">
          <h2>작업 요청</h2>
          <ol className="request-steps" aria-label="진행 단계">
            <li className={step === 1 ? "current" : "done"}>명령</li>
            <li className={step === 2 ? "current" : step > 2 ? "done" : ""}>해석 확인</li>
            <li className={step === 3 ? "current" : ""}>안전 검증·실행</li>
          </ol>
        </header>}

        <form className="command-bar" onSubmit={(e) => { e.preventDefault(); if (instruction.trim()) run(async () => setPreview(await api.previewTask(instruction, draftFrame ?? (embedded ? "world" : undefined), targetRobotId)), true); }}>
          <input value={instruction} disabled={Boolean(taskId)} onChange={(e) => { setInstruction(e.target.value); setDraftFrame(undefined); setPreview(undefined); }}
                 placeholder={embedded ? '예: amr-01 로봇을 "서쪽통로-정차지"로 이동해' : "지도에서 로봇과 구역을 누르거나, 예: robot-01 로봇을 A구역으로 이동해"} aria-label="자연어 명령" />
          {taskId
            ? <button type="button" onClick={reset}>새 요청</button>
            : <button className="primary" disabled={busy || !instruction.trim()}>{embedded ? "해석" : "명령 해석"}</button>}
        </form>
        {!embedded && !taskId && (
          <div className="command-presets" aria-label="명령 예시">
            <span>예시 명령</span>
            {commandPresets.length === 0 && <small>등록된 로봇과 이동 가능 구역을 불러오면 예시가 표시됩니다.</small>}
            {commandPresets.map((preset) => (
              <button key={preset.label} type="button" className="preset-chip"
                      data-rejected={preset.rejected || undefined}
                      onClick={() => applyPreset(preset.instruction)}>
                {preset.label}
              </button>
            ))}
          </div>
        )}
        {error && (
          <div className="error task-error" role="alert">
            <strong>{error.title}</strong>
            <p>{error.message}</p>
            {error.hint && <small>{error.hint}</small>}
          </div>
        )}

        {preview && (
          <div className="request-block">
            <h3>해석 결과</h3>
            <dl className="chips">
              <div><dt>로봇</dt><dd>{preview.target_robot_id}</dd></div>
              <div><dt>행동</dt><dd>{isPatrol ? "한 바퀴 순찰" : preview.action_type}</dd></div>
              <div><dt>목적지</dt><dd>{destination(preview)}</dd></div>
              {preview.target_object_id && <div><dt>대상 물체</dt><dd>{preview.target_object_id}</dd></div>}
            </dl>
            {!taskId && (
              <button className="primary" disabled={busy} onClick={() => run(async () => {
                const plan = preview.action_type === "MOVE_TO" && !isPatrol ? planMove?.(preview) : undefined;
                const created = await api.createTask(instruction, plan?.frame ?? draftFrame ?? (embedded ? "world" : undefined), targetRobotId);
                const mapRobot = robots.data?.find((robot) => robot.robot_id === created.target_robot_id);
                if (plan && plan.route.length > 2) {
                  await api.createMapMoveProposal(created, plan.frame, plan.speed, plan.route);
                } else if (draftFrame && instruction === mapInstruction && mapDraft?.mapRoute) {
                  if (!mapRobot) throw new ApiError(409, "AMR 상태를 불러온 뒤 다시 시도하세요.");
                  await api.createMapMoveProposal(created, draftFrame, mapRobot.motion_limits.max_speed, mapDraft.mapRoute);
                } else {
                  await api.createProposal(created.task_id, plan?.speed);
                }
                setTaskId(created.task_id);
              })}>이대로 작업 만들고 안전 검증 받기</button>
            )}
          </div>
        )}

        {taskId && (
          <div className="request-block">
            <h3>안전 검증·실행 <Link to={`/proposals/${taskId}`}>제안 이력</Link></h3>
            {proposal
              ? <ProposalReview proposal={proposal} log={log} busy={busy} act={run}
                  waitForObservation={warehouse && proposal.action_type === "MOVE_TO" ? waitForWarehouseObservation : undefined} />
              : <p className="empty-state loading-state">행동 제안을 불러오는 중…</p>}
          </div>
        )}
      </section>
    </>
  );
}
