# health_care_bot 라인 청사진

본 문서는 본 라인의 목적, 입력/출력, 하드웨어/런타임 결정, 현재 검증 상태, 디렉토리
구조, 문서 지도를 정의합니다. 외부 진입자가 본 라인의 의도와 범위를 30분 안에 파악할
수 있도록 작성합니다.

## 0. 목표

- **입력**: USB UVC 카메라 (640×480, 실측 캡처 ~30 fps)
- **추론**: MoveNet Thunder INT8 TFLite, CPU only (`ai-edge-litert` + XNNPACK, 4 threads)
- **출력**:
  - 17 keypoint (COCO 17점) 좌표 + confidence
  - 관절 각도 — 무릎(hip-knee-ankle) / 어깨 올림(elbow-shoulder-hip)
  - rep 카운트 — **스쿼트 · 숄더프레스 · 사이드 레터럴 레이즈** 3종
  - **경비 모드** — 운동과 분리된 4번째 모드. 사람 감지 시 자동 촬영 + 로그
  - PTZ 서보 목표각 (yaw/pitch 2축) — 사람을 프레임에 유지
  - HTTP: MJPEG 라이브 스트림 + `stats.json` + 조작 API + 모바일 웹앱
- **사용처**: 헬스케어 코치 로봇 — 운동 횟수 카운팅 + 자세 피드백 + 카메라 자동 추적.
  시연 시 관람객이 QR로 접속해 화면을 보고 카메라를 조작한다.
- **실행 형태**: **단일 도커 컨테이너 / 단일 프로세스** (§2-3)

### 0-1. 실측 현황 (2026-09-08 재측정)

| 항목 | 실측 | 참고 기준 (pose 라인 합격선) |
|---|---|---|
| e2e FPS | **11.3** (10.5~11.6) | ≥ 8 → 충족 |
| 루프 지연 | ~90 ms (84.8~129.8) | — |
| RSS | **~101 MB** | ≪ 2.4 GB → 충족 |
| CPU (4코어 합산 100% 기준) | **~84%** (78.4~86.5) | — (여유 16%) |
| SoC 온도 | 60°C (기동 30분 이내) / 과거 최고 73°C | ≤ 70°C → **추론 지속 시 초과 관측** |
| dropped_frames | 0 | 0 → 충족 |

> 30초·15회 폴링 평균. RSS는 과거 문서의 ~215 MB에서 ~101 MB로 정정됐다(재측정값이 맞다).

FPS 천장 ~11.4는 **invoke(추론) 바운드**다. 근거와 개선 레버는
[`09_performance_roadmap.md`](09_performance_roadmap.md).

## 1. 이 라인의 위치

| 라인 | 폴더 | 관계 |
|---|---|---|
| Vision / ASR / Pose / KWS | [`unoq-edge-ai-lines`](https://github.com/donghee-ai/unoq-edge-ai-lines) | 1차 PoC 통과한 라인들. 라이센스·지연 문제로 vision/asr는 본 라인에서 제외 |
| **health_care_bot (본 라인)** | `health_care_bot/` | **pose 라인 자산(MoveNet Thunder INT8)만 재사용**해 신설한 별도 라인 |

본 라인의 변경은 메인 라인에 영향을 주지 않는다. 모델은
`models/`에 커밋되어 있다.

## 2. 런타임 / 아키텍처 결정

### 2-1. 채택 — MoveNet Thunder INT8

| 항목 | 값 |
|---|---|
| 파일 | `models/movenet_thunder_int8.tflite` (6.80 MB, 7,126,768 B) |
| 입력 | `[1, 256, 256, 3]` uint8 (letterbox, pad 114) |
| 출력 | `[1, 1, 17, 3]` float32 — 1인 × 17 keypoint × `(y_norm, x_norm, conf)` |
| 런타임 | `ai-edge-litert` + XNNPACK (chipset 비종속) |
| 라이선스 | Apache-2.0 (code) + CC BY 4.0 (model) |

모델 교체(Thunder → Lightning)는 **사용자 지시로 제외**됐다. 정확도를 유지한 채 FPS를
올리는 경로만 검토한다.

### 2-2. 서보는 Linux가 직접 구동한다 (MCU 경유 아님)

UNO Q는 듀얼브레인(A53 Linux + STM32U585 MCU)이지만 **MCU를 런타임에 쓰지 않는다.**
카메라도 서보도 그냥 **USB로 붙인다** — 어차피 카메라 때문에 셀프파워 USB 허브를
UNO Q에 물려 쓰고 있어서, 서보 버스 어댑터도 같은 허브에 꽂아 Linux가 pyserial로
직접 구동한다. MCU 경유가 왜 이 용도로 더 나쁜 선택인지(Router Bridge와 UART가
겹침)는 [`09_performance_roadmap.md`](09_performance_roadmap.md) §6 참고.
`ptz/sketch/health_care_ptz.ino`는 그 시절(MCU 경유 설계) 유물로 런타임 경로에 없다.

### 2-3. 단일 컨테이너 / 단일 프로세스

카메라·추론·서보·웹서버를 쪼개지 않았다. 프로세스 간 통신도 오케스트레이션도 없고,
죽으면 전부 같이 죽는다 — 시연 장비에서 "일부만 살아 있어 원인을 못 찾는" 상태를
만들지 않으려는 선택이다. 웹 프론트엔드에는 런타임이 없다(정적 파일만 읽는다).

상세: [`01_architecture.md`](01_architecture.md)

## 3. 하드웨어 구성 (요약)

```
[셀프파워 USB 허브] ─┬─ [USB 카메라]
                     └─ [Bus Servo Adapter CH343] ─ [yaw ST3215 ID=1] ─ [pitch ID=2]
        │
   [UNO Q: QRB2210, Cortex-A53 x4, 4GB RAM]
```

| 항목 | 값 |
|---|---|
| 중앙 기준 | tick 2047 = **180°** (EEPROM Homing_Offset 캘리브레이션 완료) |
| 실측 가동범위 | yaw 90~270° (±90) / pitch 150~210° (±30) |
| 회전 속도 | 569 tick/s ≈ 50 deg/s (옛 PWM 20ms/° 등가) — 안전상 고정 |
| 서보 버스 | `/dev/ttyACM0` (PC는 `COM9`), 1,000,000 baud |

> **셀프파워 허브가 필수다.** UNO Q는 USB 호스트 VBUS를 공급하지 않아
> (`usb_vbus=disabled`) 버스파워 장치는 enumeration 자체가 안 된다.

상세·캘리브레이션 절차: [`06_hardware_calibration.md`](06_hardware_calibration.md)

## 4. 현재 검증 상태

### 4-1. 실기에서 검증된 것

- 통합 파이프라인 — 웹서버 + 카메라 + MoveNet + 카운터 3종 + PTZ가 `main.py` 하나로
  동시 구동, 크래시 없음
- **PTZ 추적 v3** — 사람의 방위각과 속도를 추정해 연속 추적. 한 사람이 크게 움직이며
  숄더프레스를 하는 동안 98% 추적 (2026-12-24, 1회)
- **손실 복구(관성)** — 놓치기 직전 속도로 관성 추적, 못 찾으면 대기→복귀→중앙 순으로 물러남
- 시작 시 서보 자동 중앙 정렬 / 서보 없을 때 graceful degrade
- 웹 `:8080/app` 단일화 + 종목 3버튼 + 실기 카메라 연동 + 모바일 접속
- **경비 모드** — 홈 정렬 → 5초 무장 → 사람 감지 자동 촬영 → 10초 미검출 홈 복귀.
  수동 촬영·사진 갤러리 포함 (2026-09-08 실기 재확인)
- **원격 접속(Tailscale Funnel)** — 같은 Wi-Fi가 아니어도 `/app` 접속 가능
- `--idle-skip-draw` 게이팅 (뷰어 0명 시 인코딩 skip, 이득 ~0.1~0.3 fps)

### 4-2. 아직 신뢰할 수 없는 것 / 미측정

| 항목 | 상태 |
|---|---|
| **스쿼트 rep 신뢰성** | 2027-01-01 실제 동작 7회를 모두 셌다. **한 사람, 카메라 위치 1곳뿐** ([`04`](04_algorithm_exercise.md) §6) |
| 빠른 이동 추적 | 45°/s 이상은 시뮬레이션에서 놓침 ([`03`](03_algorithm_ptz_tracking.md) §5-1) |
| 여러 사람이 있을 때 | 모델이 한 명만 추정한다. 미검증 |
| 3종 임계 실측 튜닝 | 현재 값은 합리적 기본값일 뿐 — 실제 사람으로 검증 필요 |
| 상체 운동 | 2027-01-01 시험에서 숄더프레스와 레터럴에 **놓친 동작이 있었다** ([`04`](04_algorithm_exercise.md) §6) |
| 사람 찾기 | 놓친 뒤 10초가 지나면 좌우를 한 번 둘러본다. **실물 확인 전** ([`03`](03_algorithm_ptz_tracking.md) §9) |
| 검출 안정성 | `ptz=lost`가 90프레임(~8초) 연속 나온 구간 있었음 — 거리/화각/조명 미규명 |
| 다중 동시 접속 | `/stream.mjpg`가 커넥션당 스레드 1개 점유. 부하 미검증 |
| 추론 가속 | 이 칩에는 NPU(HTP)가 없음. 내장 GPU와 Lightning 비교가 후보이며 미측정 |

우선순위: [`09_performance_roadmap.md`](09_performance_roadmap.md) §2

## 5. 디렉토리 구조

```
health_care_bot/
├── README.md              진입점 (요약 + 빠른 실행)
├── src/                   런타임 — 컨테이너가 실행하는 전부
│   ├── main.py            통합 진입점: 루프 + CLI + 텔레메트리
│   ├── pose_utils.py      keypoint 상수 / letterbox / 중심점 헬퍼 / draw
│   ├── angles.py          SquatDepth, knee_angle, shoulder_elev_angle, pick_angle
│   ├── exercise_counter.py  RepCounter + Squat/OverheadPress/LateralRaise
│   ├── ptz_controller.py  PTZ 추적 + 손실 복구 + 서보 직결
│   ├── st3215_bus.py      ST3215 프로토콜 저수준 드라이버
│   ├── http_server.py     MJPEG + stats.json + /api/* + /app + /captures 서빙
│   ├── app_state.py       세션 상태 + 운영자 PIN 제어권 lock + 경비 모드 상태
│   └── guard_capture.py   경비 모드: 사람 감지 판정 + JPEG 저장 + 로그
├── web/app/index.html     ★ /app으로 서빙되는 애플 "Fluid" 정적 페이지 — **확정 UI**(커밋됨)
├── web/src/               Vite+React 시안 6종 — **보관 계층, 서빙 안 함**
├── web/dist/              Vite 빌드 산출물 — gitignore, 없어도 /app은 뜬다
├── design_demos/          독립 HTML 시안 2종 (Fluid 원본 / Field Optics)
├── docker/                Dockerfile · requirements.txt · run.sh
├── models/                movenet_thunder_int8.tflite (7.1 MB, git 포함)
├── scripts/               벤치·도구 (런타임 아님)
├── ptz/sketch/            MCU 스케치 — 현재 미사용
├── 3d_model/              짐벌 하우징 3D 모델 (STEP/STL + 생성 스크립트)
├── captures/              경비 모드 촬영 산출물 (jpg + guard_log.jsonl) — gitignore
├── tests/                 추적·카운터 가상 시험 + 실기 기록 재생
└── docs/                  §6
```

## 6. 문서 지도

### 6-1. 상설 문서 (docs/00~09) — "지금 어떻게 동작하는가"

| # | 문서 | 담는 것 |
|---|---|---|
| 00 | **본 문서** | 청사진 · 실측 현황 · 검증 상태 · 문서 지도 |
| 01 | [`01_architecture.md`](01_architecture.md) | 프로세스/스레드, 모듈 경계, 상태 소유권, degrade 경로 |
| 02 | [`02_http_api_and_stats.md`](02_http_api_and_stats.md) | HTTP API 계약 + `stats.json` 전체 스키마 |
| 03 | [`03_algorithm_ptz_tracking.md`](03_algorithm_ptz_tracking.md) | PTZ 제어 법칙 + 관성 손실 복구 + 튜닝 |
| 04 | [`04_algorithm_exercise.md`](04_algorithm_exercise.md) | 종목별 각도·카운팅 상태기계 + 실패 모드 |
| 05 | [`05_web_ui_fluid.md`](05_web_ui_fluid.md) | 웹 UI (Fluid) — 화면·조작·배포 |
| 06 | [`06_hardware_calibration.md`](06_hardware_calibration.md) | 하드웨어 값 + 캘리브레이션/재조립 절차 |
| 07 | [`07_runbook.md`](07_runbook.md) | 실행·배포 런북 (디바이스/PC, 환경 확인) |
| 08 | [`08_troubleshooting.md`](08_troubleshooting.md) | 함정 색인 — 증상에서 원인으로 |
| 09 | [`09_performance_roadmap.md`](09_performance_roadmap.md) | 성능 실측 + 다음 할 일 우선순위 |

### 6-2. 기록 (append-only) — "언제 무엇이 있었나"

| 폴더 | 규칙 |
|---|---|
| [`history/`](history/) | 의사결정·작업 경위. **한 사건 한 파일**, `YYYY-MM-DD_NN_주제.md` |
| [`issues/`](issues/) | 문제와 재발 방지. 증상 → 원인 → 해결 → 재발 방지 |

추적·카운팅의 가장 최신 변경은
[`history/2026-12-30_01`](history/2026-12-30_01_tracking_v3_and_rep_counting.md)이다.

세션 인수인계는 history의 `*_session_handoff.md`가 담당한다. 가장 최신:
[`history/2026-08-08_01_session_handoff.md`](history/2026-08-08_01_session_handoff.md).
리포 구조/배포 경로가 바뀐 최신 건은
[`history/2026-09-09_01`](history/2026-09-09_01_repo_clonability_fixed_deploy_ui_committed.md).

### 6-3. 웹 프론트 부속 문서

| 문서 | 상태 |
|---|---|
| [`../web/ARCHITECTURE.md`](../web/ARCHITECTURE.md) | 웹 설계 근거(왜 PWA·왜 폴링·왜 PIN). 유효 |
| [`../web/DESIGN.md`](../web/DESIGN.md) | 보관된 React 계층의 시안·서체·색 근거. **07-21 기준, 갱신 안 함** |
| [`archive/`](archive/) | 초기 기획서 2개와 React 시절 실행 가이드. `--mode auto`·푸시업 등 **낡은 서술 있음. 갱신 안 함** |

두 문서 모두 **보관물**이다. 현재 UI 기준은 [`05_web_ui_fluid.md`](05_web_ui_fluid.md) 하나다.

## 7. 문서 규칙

- **상설 문서(00~09)는 갱신한다.** 현재 동작과 어긋나면 고치는 것이 원칙이다.
- **history/issues는 고치지 않는다.** 그 시점의 기록이므로 나중에 틀렸다고 판명되면
  새 파일로 정정하고, 옛 파일은 그대로 둔다(파일 경로 변경에 따른 링크 수정은 예외).
- **작업 즉시 기록한다** — 커밋 전에 history를 먼저 쓴다(프로젝트 관례).
- **수치는 코드에서 확인해 적는다.** 문서를 문서로부터 베끼지 않는다.

### 7-1. 이 리포는 공개다 — 문서에 적지 않는 것

GitHub 공개 저장소이므로 아래는 **값을 적지 말고 "확인하는 방법"만 적는다.**

| 적지 않는 것 | 대신 |
|---|---|
| Tailscale Funnel 주소 · Tailscale IP | `tailscale status` / `tailscale ip -4`로 확인 |
| adb serial 등 기기 고유 식별자 | `adb devices`로 확인 |
| 실제 운영자 PIN | `src/app_state.py::_operator_pin` 위치만 언급 |
| Wi-Fi SSID·비밀번호, MAC 주소 | 적지 않는다 |
| 사람이 찍힌 사진 (`captures/`) | `.gitignore` 대상. 커밋 금지 |

사설 IP(`192.168.x.x`)는 외부에서 라우팅되지 않아 예외로 둔다 — 런북에서 실용성이 크다.

> **이미 커밋한 뒤에 발견하면 파일만 지워서는 안 된다.** 공개 리포는 과거 커밋에서 그대로
> 받아갈 수 있으므로 `git filter-repo`로 히스토리에서 지우고 force push해야 한다. 이때
> **파일이 이동한 적이 있으면 옛 경로도 함께 지워야 한다** — 경로 하나만 지우면 이전
> 경로의 사본이 그대로 남는다(2026-09-08 실제로 밟음).
   