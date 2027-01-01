# HTTP API 계약 · `stats.json` 스키마

본 문서는 로봇이 노출하는 HTTP 인터페이스 전체와 `stats.json`의 모든 필드를 정의합니다.
프론트엔드(또는 외부 도구)를 만들 때의 계약 문서이며, 필드를 읽을 때의 함정도 함께
적습니다.

구현: [`src/http_server.py`](../src/http_server.py) · [`src/app_state.py`](../src/app_state.py)
소비자: [`05_web_ui_fluid.md`](05_web_ui_fluid.md)

## 0. 한 눈에

```
GET  /                → 디버그 index (스트림 + stats 원본)
GET  /stream.mjpg     → multipart MJPEG 라이브 스트림
GET  /stats.json      → 전체 상태 (§3)
GET  /app, /app/*     → web/dist 정적 서빙 (SPA 폴백)
GET  /api/guard/captures  → 최근 촬영 목록      GET /captures/<file> → JPEG

POST /api/control/claim | heartbeat | release     제어권
POST /api/ptz                                     카메라 조작
POST /api/mode                                    운동 종목 + 경비 모드
POST /api/guard/capture-now                       즉시 촬영
POST /api/session/start | pause | resume | reset | finish
```

- 서버: `http.server` + `ThreadingMixIn`, `0.0.0.0:8080`, 백그라운드 스레드.
- **누구나**: 화면, 영상, `stats.json`, 운동 3종 사이의 종목 변경, 횟수 초기화.
- **제어권 필요** (기본은 PIN 없이 `claim`만 하면 받음): 경비 모드 켜고 끄기, 카메라 조작, 촬영, 사진 보기, 세션 시작·정지·종료.
- CORS 헤더를 보내지 않는다. `POST`는 `Content-Type: application/json`이 아니면 `415`다. 그래서
  다른 사이트의 화면이 관람객 브라우저를 시켜 요청을 보낼 수 없다.

## 1. 엔드포인트

| Method | 경로 | 본문 | 보호 |
|---|---|---|---|
| GET | `/` | — | 없음 |
| GET | `/stream.mjpg` | — | 없음 |
| GET | `/stats.json` | — | 없음 |
| GET | `/app`, `/app/*` | — | 없음 |
| POST | `/api/control/claim` | `{client_id, pin?}` | PIN을 켰을 때만 PIN |
| POST | `/api/control/heartbeat` | `{client_id}` | 보유자만 |
| POST | `/api/control/release` | `{client_id}` | 보유자만 |
| POST | `/api/ptz` | `{client_id, command, delta_deg?, enabled?}` | 제어권 |
| POST | `/api/mode` | `{client_id?, mode}` | 운동 3종은 없음. `guard`로 가거나 `guard`에서 나올 때 제어권 |
| POST | `/api/guard/capture-now` | `{client_id}` | 제어권 |
| GET | `/api/guard/captures` | — | 제어권 (`X-Client-Id` 헤더) |
| GET | `/captures/<file>` | — | 제어권 (`X-Client-Id` 헤더) |
| POST | `/api/session/start` | `{client_id, target_reps?}` | 제어권 |
| POST | `/api/session/pause`\|`resume`\|`finish` | `{client_id}` | 제어권 |
| POST | `/api/session/reset` | `{}` | 없음 |

### 1-0. 경비 모드 전용

- `/api/guard/capture-now` — 무장 상태·사람 감지·쿨다운 전부 무시하고 다음 프레임에서
  즉시 촬영(`app_state.guard_register_manual_capture`). 자동 감지 쿨다운과는 분리돼
  있어 항상 즉시 반응한다.
- `/api/guard/captures` — 최근 촬영 목록(최신순, 기본 12개). 각 항목
  `{time, ts_ms, file, manual?}`.
- `/captures/<file>` — 실제 JPEG 서빙 (`captures/` 디렉토리, 경로 탈출 차단).

제어권이 필요한 요청은 POST면 body의 `client_id`, 사진 GET이면 `X-Client-Id` 헤더로 확인한다.
없거나 보유자가 아니면
`403 {"ok": false, "error": "control_not_claimed"}`.

### 1-1. `/api/ptz` 명령

| `command` | 추가 필드 | 동작 |
|---|---|---|
| `pan` | `delta_deg` | yaw 상대 이동. **±10°로 클램프**. `auto_track`을 끈다 |
| `tilt` | `delta_deg` | pitch 상대 이동. 동일 |
| `center` | — | 중앙(180/180) 복귀. **auto 상태는 건드리지 않음** |
| `auto_track` | `enabled` | 자동 추적 on/off |
| `stop` | — | 자동 추적 off (정지) |

수동 조작이 자동 추적을 끄는 이유: 조작하는 동안 카메라가 계속 되돌아가면 조작 자체가
불가능해진다. 응답은 `{"ok": true, "ptz": <snapshot>}`.

### 1-2. `/api/mode`

`{"mode": "squat" | "overhead" | "lateral" | "guard"}`. 그 외 값은
`{"ok": false, "error": "invalid_mode"}`.

**즉시 반영된다** — 추론 루프가 매 프레임 `app_state.get_mode()`를 읽기 때문이다.
카운터 3개는 항상 살아 있어 모드를 바꿔도 각자 횟수를 유지한다.

**`guard`(경비 모드)는 운동이 아니다** — rep 카운터가 없고, 전환 시점부터
`GUARD_ARM_DELAY_MS`(기본 5,000ms) 뒤에 "무장"된다. 무장 후 사람이 감지되면
원본 프레임을 `captures/guard_<타임스탬프>.jpg`로 저장하고
`captures/guard_log.jsonl`에 한 줄(`time`, `ts_ms`, `file`) 추가한다.
연속 촬영은 `GUARD_CAPTURE_COOLDOWN_MS`(기본 5,000ms)로 제한한다. `guard` 이외
모드로 전환하면 즉시 비무장 상태로 리셋된다. 구현: `src/guard_capture.py` +
`app_state.py`의 `guard_*` 함수. `captures/`는 `.gitignore` 대상(사람 사진 +
로그이므로 리포에 커밋하지 않는다).

### 1-3. 세션 전이

```
idle ──start──> running ──pause──> paused ──resume──> running ──finish──> finished
  ^                                                                          │
  └──────────────────────── reset ───────────────────────────────────────────┘
```

- `start`·`reset`은 **카운터 3개와 스쿼트 몸 기준을 모두 지운다.** HTTP 스레드는 요청만 남기고
  메인 루프가 다음 프레임에서 지운다. 끝나면 `last_reset.id`가 1 늘어난다.
- `pause`는 `running`이 아니면 `not_running`, `resume`은 `paused`가 아니면 `not_paused`.
- `finish`는 활성 세션이 없으면 `no_active_session`. 성공 시 요약을 반환하고
  `session.last_finished`에 저장한다(결과 화면용).
- 경과 시간은 일시정지 구간을 빼고 계산한다(`paused_elapsed_ms`).

## 2. 제어권 모델

- **기본은 PIN 없음**(2027-01-01 결정). `HCB_OPERATOR_PIN` 환경변수를 주면 PIN을 묻는다. 4자 미만이거나
  예전 공개값 `1234`면 운영자 기능이 잠기고 `claim`은 `pin_not_set`을 돌려준다.
- `claim(client_id, pin?)`: 60초 제어권을 준다. 다른 기기가 쥐고 있어도 **나중에 요청한 쪽이 넘겨받는다.**
  PIN을 켰는데 비워 보내면 `pin_required`를 돌려주고 실패로 세지 않는다. `client_id`는 16자 이상이어야 한다(`bad_client_id`).
- 같은 주소에서 연속 5번 틀리면 60초 동안 맞는 PIN도 받지 않는다(`too_many_attempts`, `retry_after_s`).
- `heartbeat(client_id)`: 보유자면 60초 연장. 아니면 `not_holder`. `release(client_id)`: 해제.
- 제어권은 프로세스 메모리에만 있어 재시작하면 사라진다.

`client_id`는 제어권을 증명하는 열쇠다. 브라우저가 무작위로 만들고, `stats.json`에는 내보내지 않는다.

## 3. `stats.json` 스키마

추론 루프가 매 프레임 채우고, 핸들러가 앱 상태를 덧붙여 응답한다.

```jsonc
{
  "frame": 1234,                  // 누적 프레임
  "fps": 11.3,                    // 최근 30 루프 평균 기준
  "loop_ms": 88.4,
  "mode": "squat",                 // 선택된 종목 (app_state)
  "exercise_active": "squat",       // 실제로 돌고 있는 카운터
  "orientation": "vertical",        // 표시용 (분류에는 미사용)
  "angle_deg": { "left": 168.2, "right": 171.0, "used": 169.6 },
  "person_center_norm": [0.51, 0.62],   // (x, y) 정규화 — 추적점과 별개
  "squat":    { "name": "squat", "state": "UP", "reps": 7,
                "aborted": 0,              // 끊김 등으로 무효가 된 rep
                "too_fast": 0,             // 너무 빨리 이어져 세지 않은 rep
                "stand_deg": 158.0,        // 추정한 선 자세 (스쿼트만, 나머지는 null)
                "deepest_overall_deg": 88.1, "last_rep_min_deg": 92.4,
                "current_down_min_deg": null,
                "thresholds_deg": { "down": 110.0, "up": 140.0 } },
  "overhead": { ... }, "lateral": { ... },   // 같은 형태, 항상 셋 다 존재
  "person": { "present": true, "score": 0.78,  // 사람 확인 결과. present일 때만 센다 (04 §3-3)
              "absent_s": 0.0,             // 사람이 안 보인 시간
              "auto_reset_in_s": null },   // 자동 초기화까지 남은 초. 지울 횟수가 없으면 null
  "last_reset": { "id": 3, "reason": "button|auto|null" },
  "camera": { "state": "ok|starting|stale", "frame_age_ms": 90 },   // 3초 넘게 새 프레임이 없으면 stale
  "camera_opens": 1, "frame_errors": 0,    // 카메라를 연 횟수, 처리 중 오류가 난 프레임 수
  "ptz": {
    "enabled": true, "state": "in_frame|edge|lost", "locked": false,
    "track_mode": "lower|upper|guard",     // 현재 추적 프레이밍 (03 §2)
    "tracking": true, "person_score": 0.78, // 채택 상태와 사람 점수 (03 §4)
    "bearing_deg": 184.0, "bearing_vel": 2.1, // 사람의 방위각과 속도(deg/s) 추정
    "actual_pan_deg": 183.1, "read_errors": 0, // 서보 실제 yaw각, 읽기 실패 누적
    "miss_frames": 0,
    "guard_at_home": null,                 // guard 모드일 때만 bool, 아니면 null
    "target_norm": [0.49, 0.61],
    "pan_cmds_total": 812, "tilt_cmds_total": 64,
    "sector_side": 0.1667, "grace_frames": 15, "auto_track_enabled": true,
    "pan_deg": 183.4, "tilt_deg": 178.9,
    "pan_offset_deg": 3.4, "tilt_offset_deg": -1.1
  },
  "last_ptz_cmd": "YAW 183.4",
  "last_event": { "exercise": "squat", "type": "REP", "rep_total": 7,
                  "min_angle_deg": 92.4, "frame": 1230 },   // rep 순간에만
  "dropped_frames": 0,
  "rss_mb": 100.9,               // 실측 ~101 MB (2026-09-08)
  "cpu_temp_c": 63.1,             // /sys/class/thermal/thermal_zone0/temp, 없으면 null
  "cpu_percent": 83.2,            // /proc/stat 차분 — 첫 호출은 항상 null
  "frame_ts_ms": 1753849123456.7,
  "app": {
    "session": { "session_id": "20260726-183000-a1b2", "mode": "squat",
                 "status": "idle|running|paused|finished", "target_reps": 20,
                 "started_at_ms": null, "paused_elapsed_ms": 0.0,
                 "pause_started_ms": null, "last_finished": null,
                 "elapsed_ms": 0 },
    "control": { "locked": true, "pin_set": true, "lock_remaining_ms": 42000 },
    "guard": { "active": false, "armed": false, "arm_remaining_ms": 0,
               "capture_count": 0, "last_capture_ms": null },
    "viewer_count": 1,
    "boot_id": "9f2c11ab"          // 프로그램을 켤 때마다 바뀜. 앱이 영상을 다시 연결하는 데 쓴다
  }
}
```

`app.guard`는 `mode`와 무관하게 항상 존재한다(`active`가 현재 guard 모드인지를
가리킨다). `guard` 모드에서 촬영이 발생한 프레임의 `last_event`는
`{"exercise": "guard", "type": "GUARD_CAPTURE", "file": "...", "time": "...", "frame": N}`
형태다(§1-2 참고).

### 3-1. 세션 요약 (`session/finish` 응답 · `last_finished`)

```jsonc
{
  "session_id": "...", "mode": "squat", "elapsed_ms": 184000,
  "reps":     { "squat": 12, "overhead": 0, "lateral": 0 },
  "best_deg": { "squat": 88.1, "overhead": null, "lateral": null },
  "avg_fps": 11.3, "finished_at_ms": 1753849123456
}
```

## 4. 필드를 읽을 때의 함정

- **카메라가 멈추면 마지막 값이 그대로 남는다.** `camera.state`가 `stale`이면 나머지 값은 옛것이다.
- **`angle_deg.used`는 사람이 없어도 나올 수 있다.** 원인을 찾으려고 남겨 둔 값이며, 세는 데는
  `person.present`일 때만 쓴다.

- **`cpu_percent`의 첫 응답은 항상 `null`이다** — `/proc/stat`은 부팅 이후 누적값이라
  직전 샘플과의 차분이 필요하다. 프론트는 이때 `—`를 표시해야 한다.
- **`cpu_percent`는 디바이스 전체 부하다.** 컨테이너 안에서도 `/proc/stat`은 호스트
  전체를 보여준다(procfs는 네임스페이스 분리 안 됨). 이 프로세스만의 사용률이 아니다.
- **`ptz.pan_deg`는 우리가 명령한 목표각이다.** 실제 위치는 `ptz.actual_pan_deg`다.
  중앙 기준 상대각이 필요하면 `pan_offset_deg`를 쓴다.
- **`person_center_norm` ≠ `ptz.target_norm`.** 전자는 표시용 중심점(스쿼트는 무릎 가중
  평균), 후자가 실제 추적점이다. 레티클을 그릴 때 어느 쪽을 쓸지 의도적으로 골라야 한다.
- **PC/Windows에서 돌리면** `cpu_temp_c`·`rss_mb`·`cpu_percent`가 전부 `null`일 수 있다
  (`/proc`·`/sys` 없음). 정상 동작이다.
- **`squat`/`overhead`/`lateral` 세 블록은 항상 존재한다.** 활성 종목만 값이 변한다 —
  화면에 표시할 종목을 `mode`로 골라 `d[mode].reps`를 읽는 식이 안전하다.
- 스트림에 첫 JPEG가 오기 전에는 `/stream.mjpg`가 데이터를 안 보낸다. `--idle-skip-draw`로
  실행 중이고 뷰어가 0명이었다면 첫 프레임이 늦게 뜬다.

## 5. `/app` 정적 서빙

```
/app/<rel>  →  web/app/<rel>        (1순위 - 커밋된 배포본)
            →  web/dist/<rel>       (2순위 - Vite 빌드 산출물, 있을 때만)
            →  index.html 폴백 = SPA
```

- **`web/app`이 먼저다.** 배포 UI(`web/app/index.html`)는 리포에 커밋되어 있으므로
  clone 직후 빌드 없이 `/app`이 뜬다. `npm run build`가 `web/dist/index.html`을
  stock React로 덮어써도 `/app`이 보여주는 화면은 바뀌지 않는다.
- `web/dist`는 React 시안 자산(`/app/assets/*`)용 폴백으로만 남는다. 없어도 무방.
- `resolve()` + `relative_to()`로 **경로 탈출을 차단**한다(위반 시 403).
- 둘 다 `index.html`이 없을 때만 `503 {"error": "web_not_built", ...}`.
- `.html`은 `Cache-Control: no-store` → **컨테이너 재시작 없이** 파일만 갱신하면 반영된다.

## 6. 보안 모델 (한계를 분명히)

- **기본 설정에서는 같은 네트워크의 누구나 카메라를 움직이고 사진을 찍고 본다.** PIN을 켜면 관람객의
  오조작과 사진 열람을 막는다. 같은 와이파이의 통신을
  엿보는 공격자는 막지 못한다. HTTP라서 PIN과 `client_id`가 암호화되지 않는다.
- **영상과 `stats.json`은 여전히 누구나 본다.** 경비 모드의 실시간 영상도 마찬가지다.
- 횟수 초기화와 종목 변경은 같은 와이파이의 누구나 할 수 있다. 의도한 동작이다.
- **기본 전제는 로컬 LAN 전용이다.**
- **예외: Tailscale Funnel**(`README.md` §3.2)을 켜면 이 서버가 그대로 공개 인터넷에
  노출된다. 영상, 종목 변경, 초기화가 인터넷의 누구에게나 열리는 것이므로, **보여줄 때만
  켜고 끝나면 반드시 끈다**(`sudo tailscale funnel --https=443 off`).
