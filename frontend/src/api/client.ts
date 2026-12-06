import type {
  ActionProposal, AuthStatus, ExecutionLog, HazardEvent, Robot, SafetyEstopStatus, TaskOrder,
  TaskOrderPreview, WorkerSnapshot, Zone,
} from "./types";

// 개발 서버는 /api를 Backend로 프록시한다(vite.config.ts).
const BASE = import.meta.env.VITE_API_BASE ?? "/api";
const TOKEN_KEY = "vla-safety-api-token";

export const getApiToken = () => typeof window === "undefined" ? "" : window.sessionStorage.getItem(TOKEN_KEY) ?? "";
export const setApiToken = (token: string) => {
  if (typeof window === "undefined") return;
  if (token.trim()) window.sessionStorage.setItem(TOKEN_KEY, token.trim());
  else window.sessionStorage.removeItem(TOKEN_KEY);
};

export function websocketProtocols(): string[] {
  const token = getApiToken();
  if (!token) return ["state.v1"];
  const bytes = new TextEncoder().encode(token);
  let binary = "";
  bytes.forEach((byte) => { binary += String.fromCharCode(byte); });
  const encoded = window.btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return ["state.v1", `bearer.${encoded}`];
}

export class ApiError extends Error {
  constructor(public status: number, public detail: unknown) {
    super(typeof detail === "string" ? detail : `HTTP ${status}`);
  }
}

export class NetworkError extends Error {
  constructor(public cause: unknown) {
    super("Backend에 연결할 수 없습니다.");
  }
}

/** Backend에 아직 없는 API. 화면은 이 오류를 받으면 "API 대기" 상태를 보여 준다. */
export class MissingApiError extends Error {
  constructor(public endpoint: string) {
    super(`Backend API 미구현: ${endpoint}`);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    const token = getApiToken();
    response = await fetch(`${BASE}${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...init?.headers,
      },
    });
  } catch (error) {
    throw new NetworkError(error);
  }
  const body = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    // 405: 조회 API가 없는 Backend(#75 이전). /workers/snapshot의 404는 "아직 관측 없음"이다.
    if (response.status === 405 && (path === "/hazards" || path === "/workers/snapshot")) {
      throw new MissingApiError(`GET ${path}`);
    }
    throw new ApiError(response.status, body?.detail ?? body);
  }
  return body as T;
}

const post = <T>(path: string, body?: unknown, headers?: Record<string, string>) =>
  request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body), headers });

export const api = {
  health: () => request<{ status: string }>("/health"),
  authStatus: () => request<AuthStatus>("/auth/me"),
  robots: () => request<Robot[]>("/robots"),
  physicalObjects: () => request<{ movable: boolean; pose: Robot["pose"]; updated_at: string }[]>("/physical-objects"),
  zones: () => request<Zone[]>("/zones"),
  tasks: (status?: string) => request<TaskOrder[]>(`/task-orders?order=desc${status ? `&status=${status}` : ""}`),
  task: (taskId: string) => request<TaskOrder>(`/task-orders/${taskId}`),
  taskProposals: (taskId: string) => request<ActionProposal[]>(`/task-orders/${taskId}/action-proposals`),
  executionLogs: () => request<ExecutionLog[]>("/execution-logs"),
  estopStatus: () => request<SafetyEstopStatus>("/safety/estop"),

  // #75로 추가되는 조회 API. 없는 Backend에서는 "API 대기"로 표시한다.
  hazards: () => request<HazardEvent[]>("/hazards"),
  workers: () => request<WorkerSnapshot>("/workers/snapshot").catch((e) => {
    if (e instanceof ApiError && e.status === 404) return { observed_at: "", workers: [] } as WorkerSnapshot;
    throw e;
  }),

  previewTask: (instruction: string, frame_id?: string, target_robot_id?: string) =>
    post<TaskOrderPreview>("/task-orders/preview", { instruction, frame_id, target_robot_id }),
  createTask: (instruction: string, frame_id?: string, target_robot_id?: string) =>
    post<TaskOrder>("/task-orders/from-natural-language", { instruction, frame_id, target_robot_id }, { "Idempotency-Key": crypto.randomUUID() }),
  createProposal: (taskId: string, speedLimit?: number) =>
    post<ActionProposal>(`/task-orders/${taskId}/action-proposals`, speedLimit ? { speed_limit: speedLimit } : {}),
  createMapMoveProposal: (task: TaskOrder, frame: string, speed: number, route: { x: number; y: number }[]) =>
    post<ActionProposal>("/action-proposals", {
      task_id: task.task_id,
      robot_id: task.target_robot_id,
      action_type: "MOVE_TO",
      parameters: { target_pose: task.destination, speed_limit: speed },
      trajectory: route.map(({ x, y }) => ({ frame_id: frame, position: { x, y, z: 0 } })),
      frame_id: frame,
      speed_limit: speed,
      model_name: "warehouse-map",
      model_version: "1",
    }),
  evaluate: (proposalId: string) => post<ActionProposal>(`/action-proposals/${proposalId}/evaluate`),
  execute: (proposalId: string) => post<ActionProposal>(`/action-proposals/${proposalId}/execute`),
  resolveHazard: (hazardId: string) => post<HazardEvent>(`/hazards/${hazardId}/resolve`, { resolved_by: "OPERATOR" }),
  createResumeProposal: (taskId: string) => post<ActionProposal>(`/task-orders/${taskId}/resume-proposal`),
  triggerEstop: (reason: string) => post<SafetyEstopStatus>("/safety/estop", { reason }),
  releaseEstop: () => post<SafetyEstopStatus>("/safety/estop/release"),
};
