"""데모룸 시험: 사람 확인, 초기화, 권한, 카메라 재연결. 카메라와 보드 없이 돈다.

실행: python tests/test_demo_room.py   (numpy, opencv-python 필요)
"""
import json
import math
import os
import pathlib
import random
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
PIN = "test-pin-only"
os.environ["HCB_OPERATOR_PIN"] = PIN
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
_argv, sys.argv = sys.argv, [sys.argv[0], str(ROOT / "src")]    # sim_counters는 인자로 src 폴더를 받는다
from sim_counters import squat_kp  # noqa: E402
sys.argv = _argv
try:
    import ai_edge_litert.interpreter  # noqa: E402,F401
except ImportError:                     # main.py를 불러오기만 하면 되므로 빈 모듈로 대신한다
    sys.modules["ai_edge_litert"] = types.ModuleType("ai_edge_litert")
    sys.modules["ai_edge_litert"].interpreter = None

import numpy as np  # noqa: E402
import app_state  # noqa: E402
import http_server  # noqa: E402
import main as bot  # noqa: E402
from exercise_counter import LateralRaiseCounter, OverheadPressCounter, SquatCounter  # noqa: E402
from pose_utils import person_score  # noqa: E402
from ptz_controller import PTZController  # noqa: E402
from workout import Workout  # noqa: E402

FPS = 10.5


def workout(**kw):
    return Workout(SquatCounter(), OverheadPressCounter(), LateralRaiseCounter(), **kw)


class Scene:
    """시간을 흘려보내며 main.py와 같은 순서로 Workout을 부른다."""

    def __init__(self, seed=0, **kw):
        self.w, self.t, self.rng = workout(**kw), 1.0, random.Random(seed)
        self.auto_resets = 0

    def step(self, kp=None, score=None, angle=None, mode="squat"):
        ms = self.t * 1000
        self.w.apply_reset()
        self.auto_resets += bool(self.w.observe(person_score(kp) if score is None else score, ms))
        if kp is not None and mode == "squat":
            angle = self.w.depth.update(kp, learn=self.w.learning)
        self.w.count(mode, angle, ms)
        self.t += 1 / FPS

    def squats(self, reps, period=3.0, conf=lambda k: 0.8, scale=1.0, thigh=1.0):
        for k in range(int((reps * period + 2) * FPS)):
            p = (k / FPS - 1) / period
            th = 45 * (1 - math.cos(2 * math.pi * p)) if 0 < p < reps else 5
            kp = squat_kp(th, self.rng, 0)
            kp[:, :2] *= scale
            if thigh != 1.0:    # 허벅지 비율이 다른 사람
                for n in (13, 14):
                    kp[n, 0] = kp[n - 2, 0] + (kp[n, 0] - kp[n - 2, 0]) * thigh
            kp[:, 2] = conf(k)
            self.step(kp)

    def empty(self, seconds, lo=0.10, hi=0.28, mode="squat"):
        """사람 없는 책상: 낮은 점수에 운동처럼 크게 튀는 각도."""
        for k in range(int(seconds * FPS)):
            a = 125 + 45 * math.cos(2 * math.pi * k / 15) + self.rng.gauss(0, 10)
            self.step(score=self.rng.uniform(lo, hi), angle=a, mode=mode)

    @property
    def reps(self):
        return self.w.counters["squat"].reps


class Person(unittest.TestCase):
    def test_empty_scene_never_counts(self):
        for mode in ("squat", "overhead", "lateral"):
            for seed in range(10):
                s = Scene(seed)
                s.empty(120, mode=mode)
                self.assertEqual([c.reps for c in s.w.counters.values()], [0, 0, 0])
        # 같은 각도를 사람 확인 없이 넣으면 세어진다 (시험이 무효가 아님을 확인)
        s, c = Scene(0), SquatCounter()
        s.w.count = lambda m, a, t: c.update(a, now_ms=t)
        s.empty(120)
        self.assertGreater(c.reps, 10)

    def test_single_high_frames_do_not_open_the_gate(self):
        s = Scene()
        for k in range(600):        # 책상 장면에서 0.56이 한 프레임씩 나온 적이 있다
            s.step(score=0.60 if k % 12 == 0 else 0.25, angle=90 if k % 14 < 7 else 160)
        self.assertEqual(s.reps, 0)

    def test_person_is_counted(self):
        for period in (3.0, 1.5):
            for seed in range(10):
                s = Scene(seed)
                s.squats(10, period)
                self.assertEqual(s.reps, 10, (period, seed))

    def test_score_dips_do_not_lose_reps(self):
        # 앉을 때마다 0.5초쯤 점수가 0.32로 떨어진다. 관절은 보이므로 계속 세야 한다
        s = Scene()
        s.squats(10, conf=lambda k: 0.32 if k % 31 < 5 else 0.75)
        self.assertEqual(s.reps, 10)

    def test_weak_person_kept_for_a_while(self):
        s = Scene()
        s.squats(1)
        s.squats(2, conf=lambda k: 0.42)        # 가려져서 8초 동안 0.42
        self.assertEqual(s.reps, 3)

    def test_chair_after_person_expires(self):
        s = Scene()
        s.squats(2)
        for _ in range(int(12 * FPS)):
            s.step(score=0.42)
        self.assertFalse(s.w.gate.present)
        n = s.reps
        s.empty(20, lo=0.30, hi=0.50)
        self.assertEqual(s.reps, n)

    def test_works_with_auto_track_off(self):
        ptz, w, rng = PTZController(), workout(), random.Random(0)
        ptz.set_auto_track(False)
        for k in range(int(32 * FPS)):
            t = k / FPS
            kp = squat_kp(45 * (1 - math.cos(2 * math.pi * (t - 2) / 3)) if 2 < t < 32 else 5, rng, 0)
            ptz.update(kp, 480, 640, t * 1000 + 1000)
            w.observe(person_score(kp), t * 1000 + 1000)
            w.count("squat", w.depth.update(kp, learn=w.learning), t * 1000 + 1000)
        self.assertIn(w.counters["squat"].reps, (9, 10))      # 마지막 1회는 녹화 끝에서 잘릴 수 있다


class Reset(unittest.TestCase):
    def test_next_person_gets_new_body_baseline(self):
        s = Scene()
        s.squats(3)
        torso = s.w.depth.torso
        s.empty(5)
        self.assertEqual(s.w.depth.torso, torso)        # 사람이 아닌 동안 기준이 바뀌지 않는다
        s.squats(5, scale=0.5, thigh=0.8)               # 멀리 선, 허벅지가 짧은 다음 사람
        self.assertEqual(s.reps, 8)                     # 30초 전이면 횟수는 이어진다
        self.assertLess(s.w.depth.torso, torso * 0.65)
        fresh = Scene()
        fresh.squats(5, scale=0.5, thigh=0.8)
        self.assertAlmostEqual(s.w.depth.torso, fresh.w.depth.torso, delta=3)

    def test_low_score_frames_do_not_move_baseline(self):
        s = Scene()
        s.squats(1)
        torso, stand = s.w.depth.torso, s.w.depth.stand
        kp = squat_kp(5, s.rng, 0)
        kp[:, 0] *= 2.0
        kp[:, 2] = 0.31
        for _ in range(8):
            s.step(kp)
        self.assertEqual((s.w.depth.torso, s.w.depth.stand), (torso, stand))

    def test_button_clears_everything(self):
        s = Scene()
        s.squats(3)
        s.w.counters["lateral"].reps = 4
        s.w.request_reset()
        self.assertEqual(s.reps, 3)                     # 다른 스레드는 요청만 남긴다
        self.assertTrue(s.w.apply_reset())
        self.assertEqual([c.reps for c in s.w.counters.values()], [0, 0, 0])
        self.assertEqual((s.w.depth.torso, s.w.depth.stand), (None, 0.85))
        self.assertIsNone(s.w.counters["squat"]._base)
        s.squats(4)
        self.assertEqual(s.reps, 4)

    def test_concurrent_requests(self):
        s, stop, errors = Scene(), threading.Event(), []
        observe = s.w.observe

        def observe_and_yield(score, ms):       # 실제 루프는 추론하는 동안 GIL을 놓는다. 쉬지 않으면 요청 스레드가 굶는다
            time.sleep(0.0005)
            return observe(score, ms)
        s.w.observe = observe_and_yield

        def hammer():
            while not stop.is_set():
                try:
                    s.w.request_reset()
                    time.sleep(0.0002)
                except Exception as e:      # pragma: no cover
                    errors.append(e)
        threads = [threading.Thread(target=hammer) for _ in range(8)]
        for th in threads:
            th.start()
        try:
            end = time.time() + 10
            while s.w.last_reset["id"] < 50 and time.time() < end:
                s.squats(3)
        finally:
            stop.set()
            for th in threads:
                th.join()
        self.assertEqual(errors, [])
        self.assertGreaterEqual(s.w.last_reset["id"], 50)
        s.w.apply_reset()
        s.squats(3)
        self.assertEqual(s.reps, 3)

    def test_no_request_is_lost(self):
        w = workout()
        for k in range(1, 501):
            th = threading.Thread(target=w.request_reset)
            th.start()
            th.join()
            self.assertTrue(w.apply_reset())
            self.assertEqual(w.last_reset["id"], k)
        self.assertFalse(w.apply_reset())

    def test_auto_reset_after_absence(self):
        s = Scene()
        s.squats(3)
        s.empty(25)
        self.assertEqual((s.reps, s.auto_resets), (3, 0))
        s.empty(10)
        self.assertEqual((s.reps, s.auto_resets), (0, 1))
        s.empty(120)
        self.assertEqual(s.auto_resets, 1)              # 지울 것이 없으면 반복하지 않는다

    def test_auto_reset_not_during_workout(self):
        s = Scene()
        for _ in range(6):                              # 20초씩 여섯 번 끊겨도 합산하지 않는다
            s.squats(3)
            s.empty(20)
        self.assertEqual((s.reps, s.auto_resets), (18, 0))

    def test_auto_reset_ignores_camera_outage(self):
        s = Scene()
        s.squats(3)
        s.t += 300                                      # 카메라가 5분 끊겼다 돌아옴
        s.squats(2)
        self.assertEqual((s.reps, s.auto_resets), (5, 0))

    def test_auto_reset_can_be_turned_off(self):
        s = Scene(auto_reset_s=0)
        s.squats(3)
        s.empty(200)
        self.assertEqual((s.reps, s.auto_resets), (3, 0))


class Fast(unittest.TestCase):
    def test_impossible_speed_is_rejected(self):
        c = SquatCounter()
        for k in range(1050):       # 0.76초 주기로 30도 이상 출렁이는 값
            c.update(160 if k % 8 < 4 else 85, now_ms=1000 + k * 95.0)
        self.assertGreater(c.n_too_fast, 50)
        self.assertLessEqual(c.reps, 1050 * 0.095 / 1.0)


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = workout()
        http_server.init_app(ptz=PTZController(), workout=cls.w, avg_fps_fn=lambda: 10)
        cls.srv, _ = http_server.start_server(0)
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.tmp = tempfile.TemporaryDirectory()
        http_server.CAPTURE_DIR = pathlib.Path(cls.tmp.name)
        http_server.LOG_PATH = http_server.CAPTURE_DIR / "guard_log.jsonl"
        (http_server.CAPTURE_DIR / "a.jpg").write_bytes(b"jpeg")
        http_server.LOG_PATH.write_text(json.dumps({"time": "t", "file": "a.jpg"}) + "\n")

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        app_state._pin_fails.clear()
        app_state._control_client_id = None
        app_state.set_mode("squat")
        self.me = "browser-" + os.urandom(16).hex()

    def call(self, path, body=None, headers=None, ctype="application/json"):
        req = urllib.request.Request(self.url + path, headers=headers or {},
                                     data=None if body is None else json.dumps(body).encode())
        if body is not None:
            req.add_header("Content-Type", ctype)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read(), e.headers

    def post(self, path, **body):
        code, raw, _ = self.call(path, {"client_id": self.me, **body})
        return code, json.loads(raw)

    def test_visitor_can_change_exercise_and_reset(self):
        for mode in ("overhead", "lateral", "squat"):
            self.assertEqual(self.post("/api/mode", mode=mode)[0], 200)
            self.assertEqual(app_state.get_mode(), mode)
        self.w.counters["squat"].reps = 5
        self.assertEqual(self.post("/api/session/reset")[0], 200)
        self.assertTrue(self.w.apply_reset())
        self.assertEqual(self.w.counters["squat"].reps, 0)

    def test_operator_actions_need_control(self):
        for path, body in (("/api/mode", {"mode": "guard"}), ("/api/ptz", {"command": "center"}),
                           ("/api/ptz", {"command": "auto_track", "enabled": False}),
                           ("/api/guard/capture-now", {}), ("/api/session/start", {}),
                           ("/api/session/finish", {})):
            self.assertEqual(self.post(path, **body)[0], 403, path)
        self.assertEqual(app_state.get_mode(), "squat")
        app_state.set_mode("guard")
        self.assertEqual(self.post("/api/mode", mode="squat")[0], 403)      # 관람객이 경비를 끌 수 없다
        self.assertEqual(app_state.get_mode(), "guard")

    def test_photos_need_control(self):
        for path in ("/api/guard/captures", "/captures/a.jpg", "/captures/guard_log.jsonl", "/captures/none.jpg"):
            self.assertEqual(self.call(path)[0], 403, path)
            self.assertEqual(self.call(path, headers={"X-Client-Id": self.me})[0], 403, path)
        self.assertTrue(self.post("/api/control/claim", pin=PIN)[1]["ok"])
        h = {"X-Client-Id": self.me}
        self.assertEqual(json.loads(self.call("/api/guard/captures", headers=h)[1])["captures"][0]["file"], "a.jpg")
        self.assertEqual(self.call("/captures/a.jpg", headers=h)[1], b"jpeg")
        self.assertEqual(self.call("/captures/..%2f..%2fetc", headers=h)[0], 404)
        self.assertEqual(self.post("/api/mode", mode="guard")[0], 200)
        self.post("/api/control/release")
        self.assertEqual(self.call("/captures/a.jpg", headers=h)[0], 403)

    def test_control_id_is_not_public(self):
        self.post("/api/control/claim", pin=PIN)
        self.assertNotIn(self.me.encode(), self.call("/stats.json")[1])
        code, raw, _ = self.call("/api/control/claim", {"client_id": "hcb-demo", "pin": PIN})
        self.assertEqual(json.loads(raw)["error"], "bad_client_id")

    def test_no_cors_and_no_cross_site_post(self):
        for path in ("/stats.json", "/api/guard/captures", "/captures/a.jpg"):
            self.assertNotIn("Access-Control-Allow-Origin", self.call(path)[2])
        _, _, headers = self.call("/api/session/reset", {})
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        self.w.apply_reset()
        self.assertEqual(self.call("/api/session/reset", {}, ctype="text/plain")[0], 415)
        self.assertFalse(self.w.apply_reset())

    def test_pin_guessing_is_slowed(self):
        for _ in range(app_state.PIN_MAX_FAILS + 1):      # 빈 값은 물어보는 것이라 실패로 세지 않는다
            self.assertEqual(self.post("/api/control/claim")[1]["error"], "pin_required")
        for _ in range(app_state.PIN_MAX_FAILS):
            self.assertEqual(self.post("/api/control/claim", pin="0000")[1]["error"], "invalid_pin")
        r = self.post("/api/control/claim", pin=PIN)[1]
        self.assertEqual(r["error"], "too_many_attempts")
        self.assertGreater(r["retry_after_s"], 50)
        for v in app_state._pin_fails.values():
            v[1] -= app_state.PIN_BLOCK_S
        self.assertTrue(self.post("/api/control/claim", pin=PIN)[1]["ok"])

    def test_pin_is_optional(self):
        """PIN을 안 주면 누구나 제어권을 받고, 약한 PIN을 주면 열리지 않고 잠긴다."""
        code = ("import app_state as a; print(a.claim_control('x'*32, '1234').get('error'),"
                " a.claim_control('x'*32, '').get('error'))")
        for env, want in (({}, "None"), ({"HCB_OPERATOR_PIN": ""}, "None"), ({"HCB_OPERATOR_PIN": "1234"}, "pin_not_set")):
            clean = {k: v for k, v in os.environ.items() if k != "HCB_OPERATOR_PIN"}
            out = subprocess.run([sys.executable, "-c", code], cwd=ROOT / "src", env={**clean, **env},
                                 capture_output=True, text=True).stdout
            self.assertEqual(out.split()[-2:], [want, want], env)

    def test_stale_frames_are_reported(self):
        http_server.update_live_state(np.zeros((8, 8, 3), np.uint8), {"frame": 1})
        self.assertEqual(json.loads(self.call("/stats.json")[1])["camera"]["state"], "ok")
        http_server._latest_frame_mono -= 5
        self.assertEqual(json.loads(self.call("/stats.json")[1])["camera"]["state"], "stale")


class FakeCap:
    """open/read를 흉내 낸다. plugged가 꺼지면 읽기가 실패하고 다시 열 수 없다."""
    plugged, raises, opened = True, False, 0

    @classmethod
    def open(cls):
        if not cls.plugged:
            return None
        cls.opened += 1
        return cls()

    def __init__(self):
        self.alive = True

    def read(self):
        time.sleep(0.01)
        if FakeCap.raises:
            raise RuntimeError("드라이버 오류")
        if not FakeCap.plugged:
            self.alive = False          # 한 번 뽑힌 핸들은 다시 꽂아도 살아나지 않는다
        return (True, np.zeros((480, 640, 3), np.uint8)) if self.alive else (False, None)

    def release(self):
        self.alive = False


class Camera(unittest.TestCase):
    def setUp(self):
        FakeCap.plugged, FakeCap.raises, FakeCap.opened = True, False, 0

    def until(self, check, seconds=5):
        end = time.time() + seconds
        while time.time() < end:
            if check():
                return
            time.sleep(0.01)
        self.fail("시간 초과")

    def test_replug_and_read_error(self):
        g = bot.FrameGrabber(FakeCap.open, reopen_after_s=0.1, retry_s=0.05).start()
        self.addCleanup(g.stop)
        self.until(lambda: g.latest()[0] > 3)
        for attr, bad, good in (("plugged", False, True), ("raises", True, False)):
            setattr(FakeCap, attr, bad)
            time.sleep(0.3)
            n = g.latest()[0]
            time.sleep(0.1)
            self.assertEqual(g.latest()[0], n)
            setattr(FakeCap, attr, good)
            self.until(lambda: g.latest()[0] > n + 3)

    def run_main(self, body, *args):
        """main()을 가짜 카메라·모델로 별도 프로세스에서 돌린다."""
        code = f"""
import sys, time, types, threading
sys.path[:0] = [{str(ROOT / 'src')!r}, {str(ROOT / 'tests')!r}]
import numpy as np
class Itp:
    n = 0
    def __init__(s, **k): pass
    def allocate_tensors(s): pass
    def get_input_details(s): return [dict(index=0, shape=[1, 256, 256, 3], dtype=np.uint8)]
    def get_output_details(s): return [dict(index=1)]
    def set_tensor(s, *a): pass
    def invoke(s): Itp.n += 1
    def get_tensor(s, i): return np.full((1, 1, 17, 3), .5, np.float32)
lite = types.ModuleType('ai_edge_litert'); lite.interpreter = types.SimpleNamespace(Interpreter=Itp)
sys.modules['ai_edge_litert'] = lite
import main as bot
class Cap:
    on = True
    def read(s):
        time.sleep(.01)
        return (True, np.zeros((480, 640, 3), np.uint8)) if Cap.on else (False, None)
    def release(s): pass
bot.open_camera = lambda *a: Cap() if Cap.on else None
{body}
sys.argv = ['main.py', {str(ROOT / 'models/movenet_thunder_int8.tflite')!r}] + {list(args)!r}
bot.main()
"""
        return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)

    def test_exit_code_when_camera_never_returns(self):
        r = self.run_main("threading.Timer(.5, lambda: setattr(Cap, 'on', False)).start()", "--camera-timeout", "1")
        self.assertEqual(r.returncode, bot.EXIT_CAMERA, r.stdout + r.stderr)
        r = self.run_main("Cap.on = False", "--camera-timeout", "1")
        self.assertEqual(r.returncode, bot.EXIT_CAMERA)

    def test_inference_errors(self):
        once = "def inv(s):\n    Itp.n += 1\n    if Itp.n % 7 == 3: raise RuntimeError('한 번')\nItp.invoke = inv"
        r = self.run_main(once, "--max-frames", "40")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("frames=40", r.stdout)
        always = "def inv(s): raise RuntimeError('계속')\nItp.invoke = inv"
        self.assertEqual(self.run_main(always).returncode, bot.EXIT_INFERENCE)

    def test_sigterm_stops_cleanly(self):
        r = self.run_main("import os, signal\nthreading.Timer(1, lambda: os.kill(os.getpid(), signal.SIGTERM)).start()")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("SUMMARY", r.stdout)


if __name__ == "__main__":
    unittest.main()
