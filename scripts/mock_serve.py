"""수동 검증용 목업 서버 — 카메라/모델 없이 http_server.py + app_state.py 통합 확인.
실제 배포에는 쓰이지 않음. 배포 UI(Fluid)는 빌드가 없으므로 http://localhost:8090/app 을 바로 열면 된다.

가짜 사람이 3초마다 한 번씩 반복한다. 사람 확인·횟수·초기화는 실제 코드(src/workout.py)가 처리한다.
  HCB_OPERATOR_PIN=<시험용 PIN> python scripts/mock_serve.py
  python scripts/mock_serve.py --leave-at 20 --auto-reset-s 10     # 20초 뒤 사람이 나감
  python scripts/mock_serve.py --freeze-at 15 --freeze-for 20      # 15초 뒤 카메라가 멈췄다 돌아옴
"""
import argparse
import math
import os
import secrets
import sys
import time
from pathlib import Path

if not os.environ.get("HCB_OPERATOR_PIN"):
    os.environ["HCB_OPERATOR_PIN"] = f"{secrets.randbelow(10**6):06d}"
    print("이번 실행의 PIN:", os.environ["HCB_OPERATOR_PIN"])

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import cv2
import numpy as np

import app_state
from http_server import update_live_state, patch_live_state, start_server, init_app
from ptz_controller import PTZController
from exercise_counter import SquatCounter, OverheadPressCounter, LateralRaiseCounter
from workout import Workout

RANGE = {"squat": (165, 85), "overhead": (15, 165), "lateral": (15, 95)}     # (쉬는 각도, 움직인 각도)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--auto-reset-s", type=float, default=30.0)
    ap.add_argument("--leave-at", type=float, default=0, help="이 시각(초)에 사람이 나간다")
    ap.add_argument("--freeze-at", type=float, default=0, help="이 시각(초)에 카메라가 멈춘다")
    ap.add_argument("--freeze-for", type=float, default=20)
    args = ap.parse_args()

    ptz = PTZController()
    ptz.open()
    workout = Workout(SquatCounter(), OverheadPressCounter(), LateralRaiseCounter(),
                      auto_reset_s=args.auto_reset_s)
    app_state.set_mode("squat")

    init_app(ptz=ptz, workout=workout, avg_fps_fn=lambda: 10.5)
    start_server(args.port)
    print(f"mock server on http://localhost:{args.port} (/app, /stats.json, /stream.mjpg)", flush=True)

    frame_idx, t0 = 0, time.perf_counter()
    while True:
        time.sleep(0.095)
        t = time.perf_counter() - t0
        reset = workout.apply_reset()
        if args.freeze_at and args.freeze_at <= t < args.freeze_at + args.freeze_for:
            if reset:
                patch_live_state(workout.snapshot())
            continue
        mode, now_ms = app_state.get_mode(), t * 1000.0 + 1000.0
        here = not (args.leave_at and t > args.leave_at)
        ptz.set_track_mode(mode)
        if workout.observe(0.75 if here else 0.2, now_ms):
            app_state.session_reset()
        angle = None
        if here and mode in RANGE:
            rest, peak = RANGE[mode]
            angle = rest + (peak - rest) * (1 - math.cos(2 * math.pi * t / 3)) / 2
        workout.count(mode, angle, now_ms)

        img = np.full((480, 640, 3), 40, dtype=np.uint8)
        cv2.putText(img, f"MOCK FRAME {frame_idx}", (40, 240), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 0), 2)
        if app_state.guard_pop_force_capture() and mode == "guard":
            import guard_capture
            app_state.guard_register_manual_capture()
            guard_capture.save_capture(img, time.time() * 1000.0, meta={"manual": True})
        update_live_state(img, {
            "frame": frame_idx,
            "fps": 10.5,
            "loop_ms": 95.0,
            "mode": mode,
            "exercise_active": mode,
            "orientation": "vertical",
            "angle_deg": {"left": angle, "right": angle, "used": angle},
            "person_center_norm": [0.5, 0.5] if here else [None, None],
            **workout.snapshot(),
            "last_ptz_cmd": None,
            "dropped_frames": 0,
            "rss_mb": 210.5,
            "cpu_temp_c": 52.3,
        }, q=70)
        frame_idx += 1


if __name__ == "__main__":
    main()
