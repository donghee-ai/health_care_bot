# Health Care Bot

**English** | **[한국어 버전 보기](README_KR.md)**

A robot that follows you with its camera while you exercise, counts your reps, and shows them in a phone browser.
Pose estimation, motor control and the web app all run on the CPU of a single Arduino UNO Q (Qualcomm Dragonwing QRB2210).

<p align="center"><img src="docs/assets/robot.jpg" width="320" alt="The robot: a head with the camera on a hexagonal base that holds the board"></p>

## Demo

| Squat | Overhead press |
|:---:|:---:|
| <img src="docs/assets/squat-counting.gif" width="400" alt="Squat"> | <img src="docs/assets/overhead-press.gif" width="400" alt="Overhead press"> |
| **Side lateral raise** | **Person tracking** |
| <img src="docs/assets/lateral-raise.gif" width="400" alt="Side lateral raise"> | <img src="docs/assets/ptz-tracking.gif" width="400" alt="Person tracking"> |

Recorded from the robot's web app on 2027-01-01, no speed-up. Below the video are the exercise picker, the reset button, auto/manual tracking, and live FPS, inference time, CPU temperature and memory.

## Features

- **Rep counting**: squat, overhead press and side lateral raise. You pick the exercise on screen.
- **Person tracking**: two servos pan and tilt the camera.
- **Web app**: live video, reps and camera control in a phone browser, nothing to install.
- **QR access**: the robot starts its own Wi-Fi at power-on. The phone address stays the same even after it joins a nearby network.
- **Guard mode**: follows a person in view and takes photos.

## How it works

```text
USB camera → UNO Q (Linux, one Docker container)
               ├─ pose estimation   MoveNet Thunder INT8
               ├─ rep counting      hip height, shoulder angle
               ├─ person tracking → servo adapter → two ST3215 servos
               └─ web server      → phone browser :8080/app
```

Hardware: Arduino UNO Q, USB camera, **externally powered USB hub**, two ST3215 servos with an adapter, and servo power (6–12.6 V). Printable parts are in [`3d_model/`](3d_model/).

## Run

On the UNO Q:

```bash
git clone https://github.com/donghee-ai/health_care_bot.git
cd health_care_bot
bash docker/run.sh
```

Open `http://<UNO Q address>:8080/app` on a phone on the same Wi-Fi. Stop with `docker stop health-care-bot`.

To see the web app without the board or a camera (needs `numpy` and `opencv-python`):

```bash
python scripts/mock_serve.py     # http://localhost:8090/app
```

Servo setup, start-on-boot and Wi-Fi are covered in the [runbook](docs/07_runbook.md) and [Wi-Fi setup](docs/10_wifi_setup.md). The detailed docs are in Korean.

## Performance

| Item | Value | Condition |
|---|---|---|
| End-to-end speed | 11.2 FPS | 2027-01-01, one person, one laptop connected, log median |
| Two viewers | about 8 FPS | August 2026, PC and phone |
| Tracking error | 16.0° → 2.0° | simulation, person moving at 15°/s, old vs new method |

The QRB2210 has no NPU. The on-chip GPU has not been measured yet. More numbers are in the [performance notes](docs/09_performance_roadmap.md).

## Limits

- Lifting a leg can count as a squat, and a rep can be missed if the arms are not lowered enough. Accuracy across several people has not been measured.
- Tracking struggles when a person moves at 45°/s or faster (simulation).
- It does not judge exercise form.

## Before you use it

- **There is no login by default.** Anyone on the same network can watch the video and move the camera. Set `HCB_OPERATOR_PIN` if you need one, and do not expose the robot to the internet.
- **Do not raise the servo speed.** It is limited to prevent pinched fingers.
- Follow the [calibration procedure](docs/06_hardware_calibration.md). A mistake can break printed parts.

## Folders and docs

| Folder | Contents |
|---|---|
| [`src/`](src/) | inference, counting, tracking, web server |
| [`web/app/`](web/app/) | workout screen |
| [`provision/`](provision/) | Wi-Fi setup, start on boot |
| [`docker/`](docker/) · [`models/`](models/) | runtime image, pose model |
| [`scripts/`](scripts/) · [`tests/`](tests/) | servo tools, tests |
| [`3d_model/`](3d_model/) | 3D model of the body |

- Start here: [overview](docs/00_project_blueprint.md), [architecture](docs/01_architecture.md)
- Algorithms: [tracking](docs/03_algorithm_ptz_tracking.md), [rep counting](docs/04_algorithm_exercise.md)
- Development: [HTTP API](docs/02_http_api_and_stats.md), [web app](docs/05_web_ui_fluid.md), [troubleshooting](docs/08_troubleshooting.md)
- Records: [history](docs/history/), [issues we hit](docs/issues/)

## Related repo and license

- The pose model comes from our tests in [unoq-edge-ai-lines](https://github.com/donghee-ai/unoq-edge-ai-lines).
- This repo has no license yet. Third-party attributions are in [THIRD_PARTY.md](THIRD_PARTY.md).

## People

- Author: DongHee Kim (Hansung University)
- Mentor: Shaun Kim
