# Aster Control

React 18 + Vite + TypeScript로 만든 안전 중심 운영 콘솔입니다. 얇은 상단 내비게이션, 넓은 작업면, 대형 상태 시각화, 상태별 색 체계와 반응형 레이아웃으로 로봇·작업·위험·판단 이력을 빠르게 구분합니다. Backend(FastAPI) API 계약과 기존 `backend/app/static/console`(`/console`)은 그대로 유지합니다.

```bash
cd frontend
npm install
npm run dev          # http://localhost:5173, /api → http://127.0.0.1:8000 프록시
npm run build        # 타입 검사 + 빌드
```

창고 CCTV 영상은 `control`에서 `pixi run cctv-stream`을 실행하면 현장 화면에 나옵니다. [창고 시연 사전 준비](../docs/warehouse-presentation.md)를 먼저 완료하세요. 프론트는 `/cctv/cameras`에 등록된 카메라를 전부 표시합니다. 선택한 카메라 한 대(기본은 목록의 첫 카메라)는 `/cctv/stream/<sensor_id>` MJPEG 연속 영상으로, 나머지는 최신 프레임을 1초마다 확인합니다. 다른 카메라 타일을 클릭하면 그 카메라가 연속 영상으로 바뀝니다. 연속 영상 연결이 실패하면 그 카메라도 1초 조회로 돌아갑니다. 여러 대를 연속 영상으로 열면 브라우저의 동시 연결(호스트당 6개)을 모두 쓸 수 있어 한 대만 엽니다. 개발 서버는 `/cctv`를 `127.0.0.1:8081`로 프록시합니다. CCTV 서버 주소가 다르면 `VITE_CCTV_URL`을 지정하세요. 창고 Backend와 함께 보려면 `VITE_BACKEND_URL=http://127.0.0.1:8017 npm run dev`를 실행하세요.

현장 지도는 Backend의 Robot·Zone·Worker(온톨로지 상태) 위에, 같은 노드의 `GET /cctv/scene`으로 받은 **시뮬레이션 정답** 레이어(작업대, 주변 설비, CCTV 위치·시야, 로봇 실제 위치, 작업자 전원)를 겹쳐 그립니다. 범례의 체크박스로 끌 수 있고, Backend에 없는 구역은 "(미등록)" 점선으로 표시하고, 좌표계(`frame_id`)가 시뮬레이션(`world`)과 다른 항목은 비교하지 않고 범례에 한 줄로 알립니다. 지도 범위는 표시할 대상에 맞춰 자동으로 정합니다.

창고 대시보드의 3D 지도는 `control/mujoco/warehouse.py`에서 추출한 고정 시설 지도(`src/assets/warehouseFacility.json`)를 Three.js로 렌더링합니다. 창고 구조가 바뀌면 이 지도도 갱신해야 합니다. 로봇·작업자·이동 물체는 Backend의 위치 정보를 사용하고, 낙상 위치는 CCTV 04 점검에서 바닥 좌표가 제공된 경우 표시합니다. 2D 버튼으로 기존 현장 지도를 열 수 있습니다. 3D 지도에서 좌표를 클릭하면 고정 장애물과 차단 구역을 피하는 후보 경로를 표시합니다. 후보 경로는 브라우저 미리보기입니다. 실제 이동 요청은 기존 백엔드 검증과 직선 이동 어댑터가 처리하는 등록 목적지를 사용합니다.

Backend 주소가 다르면 `VITE_BACKEND_URL=http://host:8000 npm run dev`. Backend에 CORS 설정이 없어 개발 서버 프록시(`/api`)로 호출합니다.


## 발표용 창고 화면

운영 콘솔은 위 개발 서버에서 실행합니다. 창고 발표는 `control`에서 `pixi run warehouse-demo`를 실행해 `http://127.0.0.1:5181`을 엽니다. 발표 화면은 CCTV 5대와 AMR 전방 카메라 확대, 자연어 운반 지시, 정지 기록, CCTV 04 낙상자 점검을 제공합니다. [발표 화면 실행 안내](../docs/warehouse-presentation.md)

상단 현장 선택에서 공장 CCTV를 볼 수 있습니다. 개발 서버는 `/plant-cctv`를 공장 스트림 서버 `127.0.0.1:8082`로 프록시합니다. 대상 주소는 `VITE_PLANT_CCTV_URL`로 지정할 수 있습니다.

발표 화면의 CCTV 04 낙상자 점검 결과는 대시보드에도 표시됩니다. 개발 서버는 `/warehouse-fall-status`를 발표 서버의 `/status`로 프록시합니다. 대상 주소는 `VITE_WAREHOUSE_DEMO_URL`로 지정할 수 있습니다.

## 화면과 사용자 흐름

| 경로 | 화면 | 흐름 | 사용 API |
|---|---|---|---|
| `/` | 대시보드 | 운영 지표, 지도, 로봇 상태와 현재 작업, CCTV, 조치 대기열을 한 화면에서 확인. 위험은 CCTV 확인 화면으로 연결 | `GET /robots`, `/zones`, `/task-orders`, `/task-orders/{id}/action-proposals`, `/execution-logs`, `/hazards` |
| `/proposals`, `/proposals/:taskId` | 행동 제안 | 제안별 규칙 결과(위반 먼저, 해결 방법·속도 낮춰 재제안) → 승인 시 [실행]. 고른 제안의 경로·위반 위치를 지도에 표시 | `POST /action-proposals/{id}/evaluate`, `/execute`, `GET /execution-logs` |
| `/hazards` | 위험 모니터링 | CRITICAL·WARNING 목록 → CV 안전 확인 상태와 현재 CCTV → 관리자 해제 | `GET /hazards`, `POST /hazards/{id}/resolve` |
| `/site` | 현장·작업 요청 | 현장 지도·CCTV(서버에 등록된 전체 카메라) 아래에서 바로 작업 요청: 지도에서 로봇·구역 클릭(명령 자동 작성) 또는 자연어 입력 → 해석 미리보기 → 작업·행동 제안 생성 → 같은 화면에서 안전 검증·실행. 계획 경로와 위반 구역·작업자를 지도에 표시. `/tasks/new`는 여기로 이동 | `POST /task-orders/preview`, `/task-orders/from-natural-language`, `/task-orders/{id}/action-proposals`, `GET /zones`, `/robots`, `/workers/snapshot`, CCTV `GET /cctv/cameras`, `GET /cctv/snapshot/{sensor_id}` |
| `/estop` | 비상정지·복귀 | 전체 비상정지 → CV 안전 확인 → 관리자 위험·정지 신호 해제 → RESUME 제안 → 검증·실행 | `GET/POST /safety/estop`, `POST /safety/estop/release`, `POST /task-orders/{id}/resume-proposal`, `GET /robots`, `/task-orders?status=HELD`, `/execution-logs` |
| `/logs` | 판단 이력 | ExecutionLog 타임라인 | `GET /execution-logs` |

미해제 CRITICAL 위험이 있으면 모든 화면 위에 경보 배너를 고정합니다. 인증이 켜진 Backend에서는 상단에서 API 토큰을 입력하며, OPERATOR·ADMIN만 관리자 해제와 RESUME 제안 버튼을 사용할 수 있습니다.

## 아직 없는 Backend API (* 표시)

화면은 미리 만들어 두었고, API가 없으면 "API 대기"로 표시하며 반복 조회하지 않습니다.

- `GET /hazards`: 위험 목록·경보 배너·위험 모니터링
- `GET /workers/snapshot`: 현장 지도의 작업자 위치

## 실시간 갱신

`StateStreamProvider`가 WebSocket `/ws/state`(#76, #142)를 구독합니다. 스냅샷의 `revision`이 바뀌면 각 화면이 쓰던 조회 API를 한 번 다시 부르고, 15초 heartbeat(같은 `revision`)에는 조회하지 않습니다. 연결이 끊기거나 20초간 수신이 없으면 1~15초 간격으로 재연결하며 마지막 서버 revision과 스트림 식별자를 `since_revision`, `since_stream_id`로 전달합니다. Backend가 `RESUMED`를 반환하면 같은 상태를 중복 조회하지 않고, revision 또는 스트림 식별자 차이로 `FULL_RESYNC`를 반환하면 전체 화면 상태를 다시 읽습니다. 연결이 없는 동안에는 기존 주기 조회(`usePolling`)로 동작하며 상단 바에 `실시간`/`주기 조회`로 표시합니다.

## 구조

```text
src/
├── api/types.ts       # backend/app/models.py와 같은 이름·상태값
├── api/explain.ts      # 규칙 결과 → 운영자용 설명·해결 방법·위반 위치(safety.py 사유 문구 기준)
├── api/client.ts      # fetch 래퍼, 미구현 API는 MissingApiError
├── hooks/usePolling.ts      # 스트림 연결 시 revision 기반, 아니면 주기 조회
├── hooks/useStateStream.tsx # /ws/state 구독·revision 재연결
├── hooks/stateStreamProtocol.ts # 재연결 URL·복구 모드 판정
├── components/        # Layout, 아이콘, CriticalBanner, ui(Panel·Table·Stat·Status·Async)
└── pages/             # 화면 6개
```
