"""와이파이 설정 시험. 보드 없이 가짜 nmcli로 실제 프로그램을 띄워 확인한다.

실행: python3 -m unittest tests/test_wifi_setup.py -v
QR 해독 시험은 opencv-python이 있을 때만 돈다.
"""
import json
import os
import pathlib
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "provision"))
import qr  # noqa: E402
import wifi_setup as ws  # noqa: E402

LAUNCH = """
import json, pathlib, sys
sys.path.insert(0, sys.argv[1])
import wifi_setup as ws
for k, v in json.loads(sys.argv[2]).items():
    setattr(ws, k, pathlib.Path(v) if k in ("CONFIG_DIR", "BOOT_ID") else v)
sys.exit(ws.main(sys.argv[3:]))
"""
HOME = {"uuid": "11111111-0000-0000-0000-000000000001", "name": "우리집", "disk": True, "psk": "oldpassword",
        "props": {"802-11-wireless.ssid": "HOME".encode().hex().upper()}}
SECRET = " pa ss:\\#=\"'$(id)`~ "      # 공백, 역슬래시, 따옴표가 섞인 비밀번호


def net(ssid, password="", security="WPA2", **kw):
    raw = ssid if isinstance(ssid, bytes) else ssid.encode()
    return {"hex": raw.hex().upper(), "signal": 70, "security": security, "password": password, **kw}


class Base(unittest.TestCase):
    dual = False

    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.cfg = self.dir / "config"
        (self.dir / "boot").write_text("boot-1")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.world(networks=[net("HOME", "oldpassword"), net("NEW", SECRET)], profiles=[HOME],
                   active=HOME["uuid"], permission="yes")
        self.procs = []
        self.addCleanup(self.kill_all)

    def world(self, **changes):
        path = self.dir / "world.json"
        data = json.loads(path.read_text()) if path.exists() else {}
        if changes:
            data.update(changes)
            path.write_text(json.dumps(data))
        return data

    def launch(self, *args):
        opts = {"NMCLI": [sys.executable, str(ROOT / "tests/fake_nmcli.py")], "CONFIG_DIR": str(self.cfg),
                "BOOT_ID": str(self.dir / "boot"), "AP_IP": "127.0.0.1", "AP_PREFIX": 8, "PORT": self.port,
                "REPLY_GRACE": 0.3, "RETRY_DELAY": 0.1, "TICK": 0.05, "SCAN_GAP": 0, "AP_CHECK_EVERY": 0.5,
                "JOIN_TIMEOUT": 1, "DUAL": self.dual}
        out = open(self.dir / "out.log", "a")
        p = subprocess.Popen([sys.executable, "-c", LAUNCH, str(ROOT / "provision"), json.dumps(opts), *args],
                             env={**os.environ, "FAKE_NM": str(self.dir)}, stdout=out, stderr=out)
        out.close()
        self.procs.append(p)
        return p

    def kill_all(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait()

    def until(self, check, seconds=15):
        end = time.time() + seconds
        while time.time() < end:
            try:
                if check():
                    return
            except (OSError, ValueError, urllib.error.URLError):
                pass
            time.sleep(0.05)
        self.fail("시간 안에 조건을 만족하지 못함\n" + self.output())

    def output(self):
        return (self.dir / "out.log").read_text()

    def http(self, path, body=None, headers=None, host=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}",
                                     data=None if body is None else json.dumps(body).encode())
        req.add_header("Host", host or f"127.0.0.1:{self.port}")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read().decode(), r.headers
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode(), e.headers

    def state(self):
        return json.loads(self.http("/api/state")[1])

    def token(self):
        return self.http("/")[1].split('data-token="')[1].split('"')[0]

    def post(self, path, body, **headers):
        base = {"Content-Type": "application/json", "X-Setup-Token": self.token()}
        base.update({k.replace("_", "-"): v for k, v in headers.items()})
        return self.http(path, body, base)

    def apply(self, ssid, password="", security="wpa", **kw):
        return self.post("/api/apply", {"ssid": ssid, "password": password, "security": security, **kw})

    def active(self):
        w = self.world()
        return next((p["name"] for p in w["profiles"] if p["uuid"] == w["active"]), "")

    def ap_up(self):
        return self.active() == "hb-setup" and self.http("/")[0] == 200

    def start_ap(self):
        p = self.launch("ap")
        self.until(self.ap_up)
        return p

    def move(self, p):
        """결과 화면이 나올 때까지 기다렸다가 옮기기를 누른다."""
        self.until(lambda: self.ap_up() and self.state()["phase"] == "done")
        self.assertEqual(self.post("/api/move", {})[0], 202)
        self.assertEqual(p.wait(15), 0)

    def assert_home_untouched(self):
        self.assertIn(HOME, self.world()["profiles"])

    def names(self):
        return [p["name"] for p in self.world()["profiles"]]


class Flow(Base):
    def test_result_is_shown_before_moving(self):
        p = self.start_ap()
        self.assertEqual(self.post("/api/move", {})[0], 409)        # 고르기 전에는 못 옮긴다
        self.apply("NEW", SECRET)
        self.until(lambda: self.ap_up() and self.state()["phase"] == "done")
        self.assertEqual(self.state()["ip"], "192.168.7.23")
        self.assertIsNone(p.poll())
        self.assertEqual(self.post("/api/move", {})[0], 202)
        self.assertEqual(p.wait(15), 0)
        self.assertTrue(self.active().startswith("hb-wifi-"))

    def test_saved_network_needs_no_password(self):
        p = self.start_ap()
        first = self.state()["networks"][0]
        self.assertEqual((first["ssid"], first["saved"]), ("HOME", True))       # 저장된 것이 맨 위
        self.assertEqual(self.post("/api/apply", {"ssid_hex": b"NEW".hex(), "saved": True})[0], 400)
        self.assertEqual(self.post("/api/apply", {"ssid_hex": first["hex"], "saved": True})[0], 202)
        self.move(p)
        self.assertEqual(self.active(), HOME["name"])
        self.assertEqual(self.names(), [HOME["name"]])
        self.assert_home_untouched()

    def test_saved_password_changed(self):
        self.world(networks=[net("HOME", "changed-password")])
        self.start_ap()
        self.post("/api/apply", {"ssid_hex": b"HOME".hex(), "saved": True})
        self.until(lambda: self.ap_up() and self.state()["error"])
        self.assertIn("비밀번호가 맞지 않습니다", self.state()["error"])
        self.assert_home_untouched()

    def test_network_lost_before_moving(self):
        self.start_ap()
        self.apply("NEW", SECRET)
        self.until(lambda: self.ap_up() and self.state()["phase"] == "done")
        self.world(networks=[])
        self.post("/api/move", {})
        self.until(lambda: self.ap_up() and self.state()["error"])
        self.assertEqual(self.active(), "hb-setup")

    def test_success_saves_new_profile(self):
        p = self.start_ap()
        self.assertEqual(self.apply("NEW", SECRET)[0], 202)
        self.move(p)
        self.assertTrue(self.active().startswith("hb-wifi-"))
        new = self.world()["profiles"][-1]
        self.assertTrue(new["disk"])
        self.assertEqual(new["psk"], SECRET)
        self.assertEqual(new["props"]["connection.autoconnect"], "yes")
        self.assertEqual(len(self.names()), 2)      # AP와 시험 프로필은 남지 않는다
        self.assert_home_untouched()
        self.assertFalse((self.cfg / "wifi_state.json").exists())
        self.assertEqual(json.loads((self.cfg / "wifi_last.json").read_text())["ip"], "192.168.7.23")

    def test_wrong_password_returns_to_ap(self):
        p = self.start_ap()
        self.apply("NEW", "wrongpassword")
        self.until(lambda: self.ap_up() and self.state()["error"])
        self.assertIn("비밀번호가 맞지 않습니다", self.state()["error"])
        self.assertEqual(sorted(self.names()), sorted(["hb-setup", HOME["name"]]))
        self.assert_home_untouched()
        self.assertEqual(self.apply("NEW", SECRET)[0], 202)     # 바로 다시 시도할 수 있다
        self.move(p)

    def test_timeout_returns_to_ap(self):
        self.world(networks=[net("SLOW", "password1", mode="timeout")])
        self.start_ap()
        self.apply("SLOW", "password1")
        self.until(lambda: self.ap_up() and self.state()["error"])
        self.assertIn("시간 안에", self.state()["error"])

    def test_dhcp_failure_is_not_a_password_error(self):
        cases = {"stuck": {"stuck": "70 (connecting (getting IP configuration))"},
                 "reason": {"reason": "5 (IP configuration could not be reserved)"}}
        for name, extra in cases.items():
            with self.subTest(name):
                self.world(networks=[net("HOME", "oldpassword"), net("NODHCP", "password1", mode="timeout", **extra)],
                           stuck="", reason="")
                p = self.start_ap()
                self.apply("NODHCP", "password1")
                self.until(lambda: self.ap_up() and self.state()["error"])
                self.assertIn("IP 주소를 받지 못했습니다", self.state()["error"])
                self.assertIn("비밀번호 문제는 아닙니다", self.state()["error"])
                self.assertEqual(sorted(self.names()), sorted(["hb-setup", HOME["name"]]))
                self.assert_home_untouched()
                self.assertEqual(self.launch("stop").wait(15), 0)
                p.wait(5)

    def test_auth_stall(self):
        self.world(networks=[net("AUTH", "password1", mode="timeout", stuck="60 (connecting (need authentication))")])
        self.start_ap()
        self.apply("AUTH", "password1")
        self.until(lambda: self.ap_up() and self.state()["error"])
        self.assertIn("비밀번호를 확인", self.state()["error"])

    def test_network_not_found(self):
        self.start_ap()
        self.apply("NOWHERE", "password1", hidden=True)
        self.until(lambda: self.ap_up() and self.state()["error"])
        self.assertIn("찾지 못했습니다", self.state()["error"])

    def test_same_ssid_keeps_old_profile(self):
        self.world(networks=[net("HOME", "newpassword")])
        p = self.start_ap()
        self.apply("HOME", "badpassword")
        self.until(lambda: self.ap_up() and self.state()["error"])
        self.assert_home_untouched()
        self.apply("HOME", "newpassword")
        self.move(p)
        self.assert_home_untouched()
        self.assertTrue(self.active().startswith("hb-wifi-"))

    def test_special_ssids(self):
        for ssid in ("  a:b;\"\\'$(id)`&<b>|", "--", "-x", "한글 와이파이"):
            with self.subTest(ssid=ssid):
                self.world(networks=[net(ssid, "password1")])
                p = self.start_ap()
                shown = self.state()["networks"][0]
                self.assertEqual(shown["ssid"], ssid)
                self.post("/api/apply", {"ssid_hex": shown["hex"], "password": "password1", "security": "wpa"})
                self.move(p)
                self.assertTrue(self.active().startswith("hb-wifi-"))

    def test_cp949_ssid(self):
        raw = "우리집".encode("cp949")
        self.world(networks=[net(raw, "password1")])
        p = self.start_ap()
        shown = self.state()["networks"][0]
        self.assertEqual(shown["ssid"], "우리집")
        self.post("/api/apply", {"ssid_hex": shown["hex"], "password": "password1", "security": "wpa"})
        self.move(p)

    def test_open_network(self):
        self.world(networks=[net("FREE", security="")])
        p = self.start_ap()
        self.apply("FREE", security="open")
        self.move(p)
        self.assertNotIn("802-11-wireless-security.key-mgmt", self.world()["profiles"][-1]["props"])

    def test_no_password_leaks(self):
        p = self.start_ap()
        ap_password = json.loads((self.cfg / "wifi_ap.json").read_text())["password"]
        self.apply("NEW", "wrongpassword")
        self.until(lambda: self.ap_up() and self.state()["error"])
        self.http("/?pw=" + "querypassword")
        self.apply("NEW", SECRET)
        self.move(p)
        text = self.output() + (self.dir / "argv.log").read_text()
        text += "".join(f.read_text() for f in self.cfg.glob("*") if f.name != "wifi_ap.json")
        for secret in (SECRET, json.dumps(SECRET)[1:-1], "wrongpassword", "querypassword", ap_password):
            self.assertNotIn(secret, text)


class Dual(Base):
    """ap0이 있을 때: AP를 켜 둔 채 wlan0으로 다른 와이파이에 붙는다."""
    dual = True

    def ap_up(self):
        w = self.world()
        return w.get("active_ap") and self.http("/")[0] == 200

    def start(self):
        p = self.launch("run", "--ap-first")
        self.until(self.ap_up)
        return p, self.world()["active_ap"]

    def test_ap_and_address_stay(self):
        p, ap = self.start()
        self.assertEqual(self.active(), HOME["name"])           # 쓰던 와이파이를 끊지 않는다
        self.until(lambda: self.state()["wifi"]["ssid"] == "HOME")
        self.apply("NEW", SECRET)
        self.until(lambda: self.state()["phase"] == "done")
        self.assertTrue(self.active().startswith("hb-wifi-"))
        self.until(lambda: self.state()["wifi"]["ssid"] == "NEW")
        self.assertEqual(self.world()["active_ap"], ap)         # AP를 다시 켜지 않았다
        self.assertEqual(self.post("/api/move", {})[0], 409)
        self.assertEqual(self.post("/api/apply", {"ssid_hex": b"HOME".hex(), "saved": True})[0], 202)
        self.until(lambda: self.active() == HOME["name"])
        self.assertIsNone(p.poll())

    def test_wrong_password_returns_to_previous_wifi(self):
        _, ap = self.start()
        self.apply("NEW", "wrongpassword")
        self.until(lambda: self.state()["error"])
        self.until(lambda: self.active() == HOME["name"])
        self.assertEqual(self.world()["active_ap"], ap)
        self.assertEqual(sorted(self.names()), sorted(["hb-setup", HOME["name"]]))

    def test_stop_keeps_wifi(self):
        p, _ = self.start()
        self.assertEqual(self.launch("stop").wait(15), 0)
        self.assertEqual(p.wait(5), 0)
        self.assertEqual((self.active(), self.names()), (HOME["name"], [HOME["name"]]))


class KeepAp(Base):
    """AP는 설정이 끝나거나 stop을 부를 때까지 유지한다."""

    def test_sigterm_and_restart_keep_ap(self):
        p = self.start_ap()
        p.send_signal(signal.SIGTERM)
        self.assertEqual(p.wait(15), 0)
        self.assertEqual(self.active(), "hb-setup")
        self.launch("run", "--wait", "30")      # 기다리지 않고 바로 이어서 켠다
        self.until(self.ap_up, 8)

    def test_sigkill_then_restart(self):
        p = self.start_ap()
        p.kill()
        p.wait()
        self.assertEqual(self.active(), "hb-setup")
        self.launch("run", "--wait", "30")
        self.until(self.ap_up, 8)

    def test_sighup_is_ignored(self):
        p = self.start_ap()
        p.send_signal(signal.SIGHUP)
        time.sleep(0.5)
        self.assertIsNone(p.poll())

    def test_kill_while_joining(self):
        for sig in (signal.SIGTERM, signal.SIGKILL):
            with self.subTest(sig=sig):
                self.world(networks=[net("STUCK", "password1", mode="hang")])
                (self.dir / "hanging").unlink(missing_ok=True)
                p = self.launch("ap")
                self.until(self.ap_up)
                self.apply("STUCK", "password1")
                self.until((self.dir / "hanging").exists)
                p.send_signal(sig)
                p.wait(15)
                if sig == signal.SIGKILL:       # 죽은 뒤 다시 실행하면 AP로 돌아온다
                    p = self.launch("run", "--wait", "30")
                    self.until(self.ap_up, 8)
                self.assertEqual(self.active(), "hb-setup")
                self.assertEqual(sorted(self.names()), sorted(["hb-setup", HOME["name"]]))
                self.assert_home_untouched()

    def test_ap_is_raised_again_when_lost(self):
        self.start_ap()
        w = self.world()
        self.world(active="", profiles=[p for p in w["profiles"] if p["name"] != "hb-setup"])
        self.until(self.ap_up)

    def test_stop_returns_to_previous(self):
        p = self.start_ap()
        self.assertEqual(self.launch("stop").wait(15), 0)
        self.assertEqual(p.wait(5), 0)
        self.assertEqual(self.active(), HOME["name"])
        self.assertEqual(self.names(), [HOME["name"]])

    def test_stop_without_running_program(self):
        p = self.start_ap()
        p.kill()
        p.wait()
        self.assertEqual(self.launch("stop").wait(15), 0)
        self.assertEqual(self.active(), HOME["name"])
        self.assertFalse((self.cfg / "wifi_state.json").exists())

    def test_run_exits_when_connected(self):
        self.assertEqual(self.launch("run", "--wait", "5").wait(15), 0)
        self.assertEqual(self.active(), HOME["name"])

    def test_ap_first_ignores_saved_wifi(self):
        self.launch("run", "--ap-first")            # 저장된 와이파이에 붙어 있어도 AP를 켠다
        self.until(self.ap_up)
        self.assert_home_untouched()

    def test_run_raises_ap_after_wait_and_ignores_old_boot(self):
        self.start_ap().kill()
        (self.dir / "boot").write_text("boot-2")        # 재부팅: 메모리 프로필이 사라진다
        self.world(active="", profiles=[HOME])
        self.launch("run", "--wait", "1")
        self.until(lambda: "초 기다립니다" in self.output())
        self.until(self.ap_up)

    def test_no_permission_does_not_drop_wifi(self):
        self.world(permission="auth")
        self.assertEqual(self.launch("ap").wait(15), 1)
        self.assertEqual(self.active(), HOME["name"])

    def test_second_instance_refused(self):
        self.start_ap()
        self.assertEqual(self.launch("ap").wait(15), 1)


class Web(Base):
    def test_rejects_forged_requests(self):
        self.start_ap()
        good = {"ssid": "NEW", "password": SECRET, "security": "wpa"}
        self.assertEqual(self.http("/", host="evil.example")[0], 403)
        self.assertEqual(self.http("/api/state", host="evil.example")[0], 403)
        self.assertEqual(self.post("/api/apply", good, X_Setup_Token="x")[0], 403)
        self.assertEqual(self.post("/api/apply", good, Origin="http://evil.example")[0], 403)
        self.assertEqual(self.post("/api/apply", good, Content_Type="text/plain")[0], 403)
        self.assertEqual(self.post("/api/apply", {"ssid": "x" * 5000})[0], 413)
        self.assertEqual(self.active(), "hb-setup")
        self.assertNotIn("Access-Control-Allow-Origin", self.http("/api/state")[2])

    def test_rejects_bad_input(self):
        self.start_ap()
        for body in ({"ssid": "", "password": "password1", "security": "wpa"},
                     {"ssid": "한" * 11, "password": "password1", "security": "wpa"},
                     {"ssid": "a\nb", "password": "password1", "security": "wpa"},
                     {"ssid": "NEW", "password": "short", "security": "wpa"},
                     {"ssid": "NEW", "password": "a" * 64, "security": "sae"},
                     {"ssid": "NEW", "password": "password\n1", "security": "wpa"},
                     {"ssid": "NEW", "password": "비밀번호비밀번호", "security": "wpa"},
                     {"ssid": "NEW", "password": "password1", "security": "wep"},
                     {"ssid": "HealthBot-Setup", "password": "password1", "security": "wpa"},
                     {"ssid": 3}, [], {"ssid_hex": "zz", "security": "open"}):
            with self.subTest(body=body):
                self.assertEqual(self.post("/api/apply", body)[0], 400)
        self.assertEqual(self.state()["phase"], "ready")

    def test_only_ap_subnet(self):
        handler = ws.Handler.__new__(ws.Handler)
        handler.headers = type("H", (), {"get_all": lambda s, k: [f"{ws.AP_IP}:{ws.PORT}"]})()
        handler.reply = lambda *a: None
        for ip, ok in (("10.42.0.227", True), ("10.42.1.5", False), ("172.17.0.2", False), ("192.168.0.9", False)):
            handler.client_address = (ip, 1)
            self.assertEqual(handler.allowed(), ok, ip)

    def test_page(self):
        self.start_ap()
        code, page, headers = self.http("/")
        self.assertEqual(code, 200)
        self.assertIn("바로 운동하기", page)
        self.assertIn('href="http://127.0.0.1:8080/app"', page)
        self.assertNotRegex(page, r"__[A-Z_]+__")
        self.assertNotRegex(page, r"(src|href)=\"https?://(?!127\.0\.0\.1:8080|[\w-]+\.local:8080)")
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])


class Units(Base):
    def test_security_kind(self):
        for text, kind in (("", "open"), ("WPA2", "wpa"), ("WPA1 WPA2", "wpa"), ("WPA2 WPA3", "wpa"),
                           ("WPA3", "sae"), ("WPA2 802.1X", "unsupported"), ("WEP", "unsupported"),
                           ("OWE", "unsupported")):
            self.assertEqual(ws.security_kind(text), kind, text)

    def test_ap_file_is_private_and_stable(self):
        self.assertEqual(self.launch("qr").wait(15), 0)
        path = self.cfg / "wifi_ap.json"
        first = path.read_text()
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.cfg / "wifi_setup_qr.html").stat().st_mode), 0o600)
        self.assertEqual(self.launch("qr").wait(15), 0)
        self.assertEqual(path.read_text(), first)
        path.write_text("{}")
        self.assertNotEqual(self.launch("qr").wait(15), 0)      # 깨졌다고 새로 만들지 않는다
        self.assertEqual(path.read_text(), "{}")

    def test_qr_refuses_git_repo(self):
        repo = self.dir / "repo"
        (repo / ".git").mkdir(parents=True)
        self.assertEqual(self.launch("qr", "--out", str(repo / "a.html")).wait(15), 1)
        self.assertFalse((repo / "a.html").exists())

    def test_job_repr_hides_password(self):
        self.assertNotIn("password1", repr(ws.parse_job({"ssid": "a", "password": "password1", "security": "wpa"})))


QR_TEXTS = ["http://10.42.0.1:8088/", "a", "x" * 62,
            qr.wifi_text("HealthBot-Setup", "abcdefgh23456789"), qr.wifi_text('a;b,"c', "p:w\\d;1234")]


class Qr(unittest.TestCase):
    def test_escape_and_limit(self):
        self.assertEqual(qr.wifi_text('a;b,"c', "p:w\\d"), 'WIFI:T:WPA;S:a\\;b\\,\\"c;P:p\\:w\\\\d;;')
        with self.assertRaises(ValueError):
            qr.matrix("x" * 63)

    def test_decodes(self):
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest("opencv-python 없음")
        for text in QR_TEXTS:
            img = 255 - np.pad(np.array(qr.matrix(text), np.uint8), 4) * 255
            img = np.kron(img, np.ones((10, 10), np.uint8))
            self.assertEqual(cv2.QRCodeDetector().detectAndDecode(img)[0], text)


if __name__ == "__main__":
    unittest.main()
