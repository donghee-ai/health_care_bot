# Health Care Bot

**[English version](README.md)** | **한국어**

운동하는 사람을 카메라로 따라가며 횟수를 세고, 폰 브라우저에 보여 주는 로봇입니다.
자세 추론부터 모터 제어, 웹 화면까지 Arduino UNO Q(Qualcomm Dragonwing QRB2210) 한 대의 CPU에서 실행합니다.

<p align="center"><img src="docs/assets/robot.jpg" width="320" alt="헬스케어 봇 실물: 카메라가 든 머리와 보드가 든 육각 받침"></p>

## 실행 화면

| 스쿼트 | 숄더프레스 |
|:---:|:---:|
| <img src="docs/assets/squat-counting.gif" width="400" alt="스쿼트"> | <img src="docs/assets/overhead-press.gif" width="400" alt="숄더프레스"> |
| **사이드 레터럴 레이즈** | **사람 추적** |
| <img src="docs/assets/lateral-raise.gif" width="400" alt="사이드 레터럴 레이즈"> | <img src="docs/assets/ptz-tracking.gif" width="400" alt="사람 추적"> |

2027-01-01 로봇 웹 화면 녹화, 배속 없음. 영상 아래에서 종목을 고르고, 횟수를 초기화하고, 자동 추적과 직접 조작을 바꿉니다. 속도, 추론 시간, CPU 온도, 메모리도 바로 보입니다.

## 기능

- **횟수 세기**: 스쿼트, 숄더프레스, 사이드 레터럴 레이즈. 종목은 화면에서 고릅니다.
- **사람 추적**: 서보 2개로 카메라를 좌우·상하로 돌립니다.
- **웹 화면**: 앱 설치 없이 폰 브라우저에서 영상과 횟수를 보고 카메라를 움직입니다.
- **QR 접속**: 전원을 켜면 로봇이 와이파이를 띄웁니다. 주변 와이파이에 연결해도 폰 주소는 그대로입니다.
- **경비 모드**: 사람이 보이면 따라가며 사진을 찍습니다.

## 구성

```text
USB 카메라 → UNO Q (Linux, Docker 컨테이너 1개)
               ├─ 자세 추론   MoveNet Thunder INT8
               ├─ 횟수 세기   엉덩이 높이, 어깨 각도
               ├─ 사람 추적 → 서보 어댑터 → ST3215 서보 2개
               └─ 웹 서버   → 폰 브라우저 :8080/app
```

준비물: Arduino UNO Q, USB 카메라, **외부 전원 USB 허브**, ST3215 서보 2개와 어댑터, 서보 전원(6~12.6V). 몸체 출력 파일은 [`3d_model/`](3d_model/)에 있습니다.

## 실행

UNO Q에서:

```bash
git clone https://github.com/donghee-ai/health_care_bot.git
cd health_care_bot
bash docker/run.sh
```

같은 와이파이의 폰에서 `http://<UNO Q 주소>:8080/app`을 엽니다. 멈출 때는 `docker stop health-care-bot`.

보드와 카메라 없이 화면만 볼 때 (`numpy`, `opencv-python` 필요):

```bash
python scripts/mock_serve.py     # http://localhost:8090/app
```

서보 설정, 자동 시작, 와이파이 설치는 [실행 안내](docs/07_runbook.md)와 [와이파이 설정](docs/10_wifi_setup.md)을 봅니다.

## 성능

| 항목 | 값 | 조건 |
|---|---|---|
| 전체 속도 | 11.2 FPS | 2027-01-01, 사람 1명, 노트북 1대 접속, 로그 중앙값 |
| 2대 동시 접속 | 약 8 FPS | 2026년 8월, PC와 폰 |
| 추적 오차 | 16.0° → 2.0° | 시뮬레이션, 15°/s로 움직이는 사람, 이전과 지금 방식 |

QRB2210에는 NPU가 없습니다. 내장 GPU 속도는 아직 재지 않았습니다. 자세한 값은 [성능 문서](docs/09_performance_roadmap.md)에 있습니다.

## 한계

- 다리만 들어도 스쿼트로 세거나, 팔을 덜 내리면 놓칠 수 있습니다. 여러 사람 정확도는 재지 않았습니다.
- 45°/s 이상으로 빠르게 움직이면 추적이 어렵습니다(시뮬레이션).
- 바른 자세인지는 판단하지 않습니다.

## 사용 전 주의

- **기본 설정에는 로그인이 없습니다.** 같은 네트워크의 누구나 영상을 보고 카메라를 움직일 수 있습니다. 필요하면 `HCB_OPERATOR_PIN`을 설정하고, 인터넷에 공개하지 마세요.
- **서보 회전 속도를 올리지 마세요.** 손가락 끼임을 막는 값입니다.
- 서보 보정은 [절차](docs/06_hardware_calibration.md)대로 합니다. 잘못하면 부품이 부러질 수 있습니다.

## 폴더와 문서

| 폴더 | 내용 |
|---|---|
| [`src/`](src/) | 추론, 횟수, 추적, 웹 서버 |
| [`web/app/`](web/app/) | 운동 화면 |
| [`provision/`](provision/) | 와이파이 설정, 자동 시작 |
| [`docker/`](docker/) · [`models/`](models/) | 실행 환경, 추론 모델 |
| [`scripts/`](scripts/) · [`tests/`](tests/) | 서보 도구, 시험 |
| [`3d_model/`](3d_model/) | 몸체 3D 모델 |

- 처음 읽기: [전체 개요](docs/00_project_blueprint.md), [구조](docs/01_architecture.md)
- 동작 원리: [사람 추적](docs/03_algorithm_ptz_tracking.md), [횟수 세기](docs/04_algorithm_exercise.md)
- 개발: [HTTP API](docs/02_http_api_and_stats.md), [웹 화면](docs/05_web_ui_fluid.md), [문제 해결](docs/08_troubleshooting.md)
- 기록: [개발 과정](docs/history/), [겪은 문제](docs/issues/)

## 관련 저장소와 라이선스

- 추론 모델은 [unoq-edge-ai-lines](https://github.com/donghee-ai/unoq-edge-ai-lines)에서 시험한 것을 가져왔습니다.
- 이 저장소의 라이선스는 아직 정하지 않았습니다. 외부 자산 표기는 [THIRD_PARTY.md](THIRD_PARTY.md)에 있습니다.

## 만든 사람

- 만든 사람: 김동희 (한성대학교)
- 멘토: 김상혁
