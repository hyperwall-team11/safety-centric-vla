# 최종 발표용 물류창고 시연

금속 랙 사이의 자재 공급 구역에서 `amr-01`이 부품 상자와 팔레트를 싣고 출발합니다. 검사 스테이션까지의 8 m 운반 통로에서 AMR의 x 좌표가 −2.4 m를 지나면 작업자가 선반 사이에서 나와 한 번 횡단합니다. CCTV 02에서 나온 실제 RGB 프레임을 RT-DETR에 입력하고, 검출한 작업자의 발 위치를 고정 카메라 보정값으로 바닥에 투영합니다. 두 연속 프레임에서 보행자 진입부를 관측하면 기존 CV 경로로 위험 이벤트를 등록합니다. 보행자 진입부 감시 영역은 AMR 차선 중심에 접근하기 전의 횡단 구역입니다. 기존 경로의 금지구역 판정과 검출 신뢰도 기준을 적용합니다.

## 현재 시연 구성

| 영상 | 발표할 내용 |
|---|---|
| CCTV 01 · 운반 통로 | 적재 AMR 출발과 자동 정지 위치 |
| CCTV 02 · 작업자 횡단 구역 | RT-DETR 작업자 검출과 E-Stop을 일으킨 횡단 |
| CCTV 03 · 출하 도크 | 대기 AMR과 무인 지게차의 팔레트 운반 |
| CCTV 04 · 후방 보관 구역 | 랙 사이에 쏟아진 상자와 후방 작업 통로의 낙상자 점검 |
| CCTV 05 · 부품 공급 구역 | 견인형 AGV와 카트 3대의 공급대 정차·이송 |
| AMR CAM · 로봇 전방 | 운반 통로와 정지 지점의 로봇 시야 |

약 23 × 20 m 창고에 작업자 네 명과 적재 AMR 세 대를 배치했습니다. 지게차와 견인차는 별도 구역에서 지정 경로를 따라 운행합니다.

## 처음 한 번 준비

ROS 2와 MuJoCo는 `control/pixi.toml`의 기존 환경을 사용합니다. Node.js, `uv`, Chromium 및 Three.js 에셋이 필요합니다. 창고는 기존 작업자 에셋과 적재 AMR 제어 코드를 사용하므로 로봇 팔 모델 4종의 별도 다운로드는 필요하지 않습니다.

저장소 루트에서 아래를 실행합니다.

```bash
cd control
pixi install --frozen
uv pip install --python "$PWD/.pixi/envs/default/bin/python" \
  --target "$PWD/outputs/warehouse-deps" -r ../backend/requirements.txt torch 'transformers>=4.57,<5'
cd scripts/threejs_cctv
npm ci
pixi run --manifest-path ../../pixi.toml python fetch_assets.py
npx playwright-core install chromium
cd ../..
```

Chromium을 자동으로 못 찾으면 `CHROMIUM_PATH`에 실행 파일의 절대 경로를 지정합니다. RT-DETR은 첫 실행에 공개 가중치를 받습니다. 발표장 인터넷 연결이 없어도 같은 사용자 계정의 캐시나 `WAREHOUSE_CV_MODEL`에 지정한 로컬 모델 폴더가 있으면 실행할 수 있습니다. 기본 모델은 `PekingU/rtdetr_r18vd`, 기본 추론 장치는 CPU입니다. CPU 부하가 높아 CV 작업자 스냅샷이 2초 안에 갱신되지 않으면 Backend가 이동을 fail-closed로 차단합니다. 여유가 적은 환경에서는 카메라 발행률을 낮추고, NVIDIA 환경에서는 CUDA PyTorch와 `WAREHOUSE_CV_DEVICE=cuda`를 사용합니다.

## 시작과 초기화

`control` 폴더에서 실행합니다.

```bash
PYTHONPATH="$PWD/outputs/warehouse-deps${PYTHONPATH:+:$PYTHONPATH}" pixi run warehouse-demo
```

CPU 추론 모드는 렌더링과의 CPU 경합을 줄이기 위해 카메라당 목표를 2 FPS로 두고 PyTorch 추론에 스레드 2개를 사용합니다. GPU 추론 모드의 카메라 목표는 12 FPS입니다. `WAREHOUSE_CAMERA_HZ`로 카메라 목표를, `WAREHOUSE_CV_CPU_THREADS`로 CPU 추론 스레드 수를 조정할 수 있습니다. 실제 렌더링 속도는 `renderer.log`의 `프레임 … Hz`에서 확인합니다. 이 값은 카메라 프레임 발행률이며, 작업자 추론이 Backend의 최신성 제한을 충족하는지는 실행 화면의 준비 상태와 `backend.log`로 확인합니다.

Apple Silicon Mac에서 시연 영상을 찍을 때는 아래 명령으로 실행하면 CCTV 04 낙상자 점검에 MPS를 사용합니다.

```bash
PYTHONPATH="$PWD/outputs/warehouse-deps${PYTHONPATH:+:$PYTHONPATH}" pixi run warehouse-demo-mps
```

`pixi run cctv-stream`도 같은 창고 시연을 실행합니다. 운영 콘솔의 `/site`에서도 CCTV 5대와 AMR 전방 카메라를 모두 볼 수 있습니다. 각 영상의 MJPEG 주소는 `http://127.0.0.1:8081/stream/<sensor_id>`입니다.

같은 체크아웃의 다른 ROS 노드와 겹치지 않도록 시연은 기본 도메인 73 및 로컬 주소에서 실행합니다. 화면 `http://127.0.0.1:5181`, Backend `8017`, MJPEG `8081`, 사전 시뮬레이터 `8100`, 렌더 브리지 `8765`를 사용합니다. 터미널에 출력된 로그 폴더와 화면의 **시연 준비 완료**를 확인합니다. 영상이 보이고도 준비가 늦으면 `detector.log`의 모델 로딩과 `backend.log`의 작업자 스냅샷 등록을 확인합니다.

초기화할 때는 실행 터미널에서 `Ctrl-C`를 눌러 종료한 뒤 같은 명령을 실행하고 페이지를 새로고침합니다. 매번 새 메모리 Backend, 신규 시뮬레이션 상태와 로그 폴더를 사용합니다. AMR은 공급 구역의 적재 상태로 돌아가며 작업자 횡단을 다시 시작할 수 있습니다.

설치된 별도 ROS 환경을 재사용하려면 시연 스크립트에 `WAREHOUSE_ROS_PREFIX`를 지정합니다. 이 경우도 코드와 장면은 현재 체크아웃에서 읽습니다.

발표 화면 포트를 바꾸려면 실행할 때 `WAREHOUSE_SCREEN_PORT`를 지정합니다. 별도 로컬 대시보드에서 요청하려면 `WAREHOUSE_DASHBOARD_ORIGIN`에 해당 화면의 origin을 지정합니다.

## AMR 전방 근접 정지

창고 시뮬레이터는 AMR 01 전방 카메라의 깊이를 10Hz로 샘플링합니다. AMR 01이 전진 중이고 카메라 시야 안에서 차체 또는 적재 팔레트가 지나갈 직진 폭에 바닥 위 사람이나 물체가 있고 카메라 거리가 0.6m 이내이면 ROS 2 안전 토픽에 E-Stop을 발행합니다. 이 토픽은 창고 도메인의 어댑터에 공통으로 전달됩니다. 장애물이 사라진 뒤 기존 운영자 해제와 복귀 절차를 사용합니다.

## 여러 AMR에 작업 요청

창고 Backend에 연결한 운영 콘솔의 **현장** 화면(`/site`)에서 AMR과 목적지 구역을 선택합니다.
개발 서버는 `VITE_BACKEND_URL=http://127.0.0.1:8017 npm run dev`로 창고 Backend에 연결합니다.

- `amr-01`의 시연 목적지는 `검사스테이션`입니다.
- `amr-02`와 `amr-03`은 각각 자신의 `출발지`와 `도착지` 구역 사이를 이동할 수 있습니다. 예를 들어 `amr-02 로봇을 "amr-02-도착지"로 이동해`를 입력합니다.
- 명령을 해석한 뒤 제안을 검증하고 승인된 제안을 실행합니다. 출하 도크 구역의 관측은 CCTV 03을 사용합니다.
- 3D 지도 아래 **자연어 명령**에서 이동 명령을 직접 입력하고 같은 화면에서 해석, 안전 검증, 실행을 진행할 수 있습니다.
- 3D 지도의 CCTV 관측 구역 안에서 바닥을 클릭하고 **이 좌표로 이동**을 누르면 선택한 점이 자연어 명령에 들어갑니다. 서쪽 통로의 `(-5.75, -4.32)` 같은 좌표는 별도 정차지 등록 없이 선택할 수 있습니다. 시연 시작 시 작업자 검출에 사용하는 CCTV 02·03·05의 시야를 창고 모델에서 계산해 관측 범위를 등록합니다. 선택한 좌표와 경로가 CCTV 관측 및 MuJoCo 사전 검증을 통과하면 실행됩니다.

## 발표 순서와 멘트

1. **CCTV 01 · 운반 통로**를 크게 둡니다. “자재 공급 구역의 AMR에는 부품 상자가 실려 있습니다. 검증을 통과한 뒤 검사 스테이션으로 출발합니다.” 입력 `"검사스테이션"으로 이동해`를 제출합니다. 창고 화면은 제안을 만들고 안전 규칙과 사전 시뮬레이션을 통과한 경우에만 실행합니다. 거부되면 제안 검토에 위반 규칙과 사유가 표시됩니다.
2. **CCTV 02 · 작업자 횡단 구역**을 크게 전환합니다. “작업자는 AMR이 지정 위치에 도달하면 선반 사이에서 나옵니다. 화면의 상자는 해당 프레임에서 RT-DETR이 검출한 작업자입니다.” 화면의 이름과 `T+` 경과 시각을 보며 운반 통로의 사건을 따라갈 수 있습니다. **CCTV 03 · 출하 도크**에서 랙과 도크를, **CCTV 04 · 후방 보관 구역**에서 추가 작업자 3명을 보여줍니다.
3. **CCTV 01**에서 정지 위치를 가리킨 뒤 **AMR CAM**을 확대합니다. “검출, 위험 판정, E-Stop 신호와 정지 확인은 실제 로그 순서입니다. 시뮬레이터의 선속도와 각속도가 정지 범위에 들고 어댑터가 `ESTOP`으로 바뀐 것을 확인했습니다.”
4. 아래 리허설에서 확인한 CV·RESUME 수정이 반영된 환경에서, 작업자가 통로를 벗어나고 CV 안전 확인이 들어오면 React 운영 콘솔의 **위험 모니터링**에서 운영자 권한으로 위험을 해제합니다. **비상정지 · 복귀**에서 보류 작업의 `RESUME`을 생성해 검증하고 실행합니다. 로봇이 `IDLE`로 돌아오면 같은 작업에 새 이동 제안을 만들고 최신 작업자 관측으로 다시 검증한 뒤 실행합니다. 창고 전용 화면은 카메라와 정지 기록 표시에 사용합니다.

## 검증 기록

[이슈 #46](https://github.com/hyperwall-team11/safety-centric-vla/issues/46)의 MOVE_TO 전달과 실행 중 E-Stop은 각각 [PR #117](https://github.com/hyperwall-team11/safety-centric-vla/pull/117), [PR #119](https://github.com/hyperwall-team11/safety-centric-vla/pull/119)에서 확인했습니다. 실제 ROS 2 CCTV 프레임과 RT-DETR까지 연결한 결과는 아래 11월 25일 시각 개선 후 재검증과 11월 30일 리허설에 기록했습니다. 창고 리허설은 기존 CV 직접 HazardEvent 등록 경로로 실행했으며, Observation 융합 연동은 [PR #150](https://github.com/hyperwall-team11/safety-centric-vla/pull/150)에서 별도로 진행 중입니다.

`control/outputs/warehouse.*` 아래의 `detections.jsonl`은 프레임 시각·좌표·신뢰도·위험 ID를, `telemetry.jsonl`은 실제 ROS 정지 신호·어댑터 상태·시뮬레이터 오도메트리를 기록합니다. 검출 프레임의 `T+`는 브리지의 시뮬레이션 시각이며, 이벤트 목록은 각 수신·판정 시각을 UTC에서 화면의 로컬 시각으로 변환해 정렬합니다. 위험 이벤트를 생성한 프레임은 `hazard-*.jpg`로 남깁니다.

2026-11-25 Apple Silicon 환경에서 세 카메라 RGB 영상, 실제 CV 모델과 ROS 2 경로를 사용했습니다.

| 회차 | 최초 검출 KST | 위험 판정 KST | E-Stop 수신 KST | 정지 확인 KST | 정지 x / 선속도 |
|---|---|---|---|---|---|
| 1 | 19:51:49.597 | 19:51:50.992 | 19:51:50.994 | 19:51:51.011 | −1.395 m / 0.000 m/s |
| 2 | 19:52:53.275 | 19:52:54.085 | 19:52:54.086 | 19:52:54.111 | −1.561 m / 0.000 m/s |

두 회차 모두 출발 전 사전 시뮬레이션을 통과했고, 주행 중 선속도가 0.400 m/s에서 E-Stop 후 0.000 m/s로 바뀌었습니다. 시뮬레이터 각속도도 0.000 rad/s였고 작업자가 통로를 벗어난 뒤 운영자 위험 해제가 성공했습니다. 회차별 로그는 `control/outputs/warehouse.vZ1fcR/`과 `control/outputs/warehouse.wKP0Ak/`에 있습니다. 브라우저에서 세 영상과 카메라 전환도 확인했습니다.

### 2026-11-30 창고 통합 리허설

`develop`의 `7b87b4e`에 CV 안전 확인 시각과 재시도, 정지 위치에서의 `RESUME` 안전 검사 수정을 적용해 로컬에서 실행했습니다. 결과는 당시 로컬 수정본 기준입니다. 원격 기본 브랜치에서 재현하려면 해당 수정이 필요합니다. 실제 RT-DETR, Backend API, ROS 2와 MuJoCo를 사용했습니다. 정상 운반에서는 횡단 작업자가 시작 위치에 머물렀고, 복귀 회차에서는 CCTV 01·02를 렌더링했습니다.

| 시나리오 | 실제 결과 |
|---|---|
| 정상 운반 | 적재 AMR이 검사스테이션 x=3.952 m, y=−4.000 m에서 정지했습니다. MOVE_TO `SUCCEEDED`, 작업 `COMPLETED`를 확인했습니다. |
| 횡단 후 복귀 | CCTV 02가 작업자를 검출해 x=−1.029 m, y=−4.000 m에서 자동 정지했습니다. 선속도·각속도는 0이었고 작업은 `HELD`였습니다. CV 확인 → 운영자 위험 해제 → 승인된 `RESUME` 뒤 같은 작업을 재검증해 x=3.955 m, y=−4.000 m에서 정지했으며 작업이 `COMPLETED`가 됐습니다. |

정상과 복귀 회차의 원본 로그는 각각 `control/outputs/warehouse.MrSkjM/`과 `control/outputs/warehouse.6EwQUi/`에 있습니다. 운용 화면과 같은 API로 연동을 검증했습니다. React 브라우저에서 전체 버튼 조작 순서를 리허설하는 것은 별도입니다.

자동 테스트는 CTL 213개, CV 78개, Backend 278개가 통과했습니다. Backend 4개는 테스트 환경 조건으로 건너뛰었습니다.

### 시각 개선 후 재검증

랙 가새와 번호판, 상자 테이프와 물류 라벨, 천장 보와 조명, 셔터, 콘크리트 이음매를 추가했습니다. CCTV 01에서 천장과 출발 지점이 함께 보이도록 조정했습니다. 영상 크기는 640×480이며 Apple Silicon에서 카메라당 약 3–4 fps로 렌더했습니다.

최종 개선본은 2026-11-25 20:01:50.196 KST에 작업자를 검출했고, 20:01:51.794에 위험을 판정했습니다. 20:01:51.799에 ROS E-Stop을 수신하고 20:01:51.809에 x=−1.412 m, 선속도 0.000 m/s를 확인했습니다. 작업자가 통로를 벗어난 뒤 운영자 위험 해제도 성공했습니다. 로그와 검출 프레임은 `control/outputs/warehouse.imZNcl/`에 있습니다.


### 창고 확장과 출하 도크 카메라

창고 실내를 약 23 × 15 m로 넓혔습니다. 랙은 3열 12개 구획으로 배치했고, 끝 벽에 셔터 3개와 출하 대기 구획을, 도크 옆에 검수대를 추가했습니다. CCTV 01은 입구 쪽에서 운반 통로와 도크를 넓게 보고, CCTV 03은 도크 쪽에서 반대 방향을 봅니다. 작업자 검출 입력은 CCTV 02입니다. 도크 대기 구획에는 부품 상자를 실은 `amr-02`와 `amr-03`이 정차해 있습니다. 자연어 운반 명령과 자동 정지 시연은 `amr-01`을 대상으로 합니다.


### 후방 보관 구역과 추가 작업자

창고를 약 23 × 20 m로 확장하고 보관 랙 4개 구획을 추가했습니다. 작업자 4명 중 한 명은 AMR 위치에 맞춰 기존 횡단을 시작하고, 나머지 세 명은 후방 보관 통로를 순찰합니다. CCTV 04와 기존 영상 4개를 발표 화면에서 재생하고 클릭해 확대할 수 있습니다. 자동 정지에 사용하는 검출 영상은 CCTV 02입니다.

후방 랙 사이 연결 통로에는 빈 팔레트와 쏟아진 상자 7개가 놓여 있습니다. CCTV 04에서 적재물로 연결 통로가 막힌 모습을 볼 수 있습니다. 주 운반 통로의 작업자 횡단 및 CCTV 02 자동 정지 절차는 이전과 같습니다.


창고 시연 모델에는 적재 AMR 세 대와 별도 구역에서 운행하는 무인 지게차·견인형 AGV가 있습니다. 기존 공장 씬에서 작업자와 카메라 구성을 가져올 때 TIAGo, 작업대, 소형 상자는 제거합니다.


### 무인 지게차와 견인형 AGV

- **CCTV 03 · 출하 도크**에서 무인 지게차가 팔레트 밑으로 포크를 넣고, 들어 올린 뒤 도크까지 운반해 내리는 모습을 볼 수 있습니다.
- **CCTV 05 · 부품 공급 구역**에서 견인형 AGV가 부품 카트 3대를 연결해 원형 동선을 따라 움직입니다. 첫 순회에서 공급대 두 곳에 정차해 차례대로 상자를 내리고, 다음 순회 때 회수합니다.
- 두 장비는 별도 구역에서 시뮬레이션 시각에 따라 반복 구동합니다. 자연어 승인·CCTV 감지·ROS E-Stop 시연은 기존 `amr-01`에 연결되어 있습니다.

### ROS 2에서 물류 장비 조작

시연과 같은 ROS 도메인(기본 `73`)에서 실행합니다. 서비스의 `data: false`로 장비를 멈추고 `data: true`로 지정 경로 운행을 재개합니다. 포크 높이는 지게차가 정지한 상태에서 0.03~0.28 m 범위 내로 지시합니다.

```bash
export ROS_DOMAIN_ID=73 ROS_LOCALHOST_ONLY=1
ros2 service call /warehouse/forklift/set_running std_srvs/srv/SetBool '{data: false}'
ros2 topic pub --once /warehouse/forklift/fork_height_command std_msgs/msg/Float64 '{data: 0.28}'
ros2 topic echo --once /warehouse/forklift/fork_height
ros2 service call /warehouse/forklift/set_running std_srvs/srv/SetBool '{data: true}'
ros2 service call /warehouse/tug/set_running std_srvs/srv/SetBool '{data: false}'
ros2 service call /warehouse/tug/set_running std_srvs/srv/SetBool '{data: true}'
ros2 topic echo --once /warehouse/tug/odom
```

두 장비 모두 `/warehouse/<장비>/odom`에 실제 시뮬레이터 자세와 속도를 발행합니다. E-Stop에 정지하며, 해제 이후 명시적으로 운행 서비스를 호출해야 움직입니다. 이동은 정의된 시연 경로를 이용합니다. 지게차와 견인차의 외형에는 tevy의 CC0 3D 모델을 사용합니다.

### CCTV 04 낙상자 발견과 위험 경고

1. CCTV 04에서 후방 통로 작업자가 걸음을 멈추고 쓰러지는 모습을 확인합니다. 시뮬레이션 시작 약 8초 후입니다.
2. **CCTV 04 낙상자 점검**을 누릅니다. CV가 Florence-2 VLM으로 촬영 시각이 서로 다른 최신 프레임 5장을 분석합니다. 조건을 충족하면 CV가 위험 이벤트를 등록하고 Backend가 저장합니다. 영상에서 인식한 사람의 가로로 누운 자세 및 바닥 구역 위치를 확인하며, 2장 이상에서 확인되면 위험 경고를 등록합니다.
3. **낙상자 발견 · CCTV 04**와 **위험 발견 · 후방 통로 작업자 낙상 · 경고**를 시간순으로 보여주고, **검출 프레임**을 열어 “후방 작업 통로의 바닥에 누워 있는 작업자를 VLM으로 확인했습니다. 이 구역의 작업자 위험을 경고로 등록했습니다”라고 설명합니다.
4. CCTV 02 횡단 시연을 이어가고, 그 경로에서 작업자 침입에 따른 AMR 자동 정지를 확인합니다.

낙상 시나리오는 기존 스키마의 `UNKNOWN / WARNING`을 사용합니다. 최초 점검 전에 `florence-community/Florence-2-base`를 로컬 캐시에 준비해 두고, 점검 시간은 발표 순서에 반영합니다. 작업자 동작과 검출 결과는 화면의 별도 단계입니다. `fall/<점검 ID>/`에 원본 프레임, `preview.jpg`, 실행 ID, ROS 시각과 관측·위험 ID가 있는 `report.json`이 남습니다.

2026-11-25 Apple Silicon CPU에서 실제 CCTV 04 프레임 **4/5**에 누운 작업자를 검출하고 Backend에 낙상 위험 경고를 등록했습니다. 프레임 수집부터 위험 등록까지 약 **85초**가 걸렸습니다. 같은 회차의 기존 AMR 안전 흐름은 CCTV 02에서 확인했습니다. 로그는 `control/outputs/warehouse.LUiJoO/`에 있습니다.
