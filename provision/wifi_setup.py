#!/usr/bin/env python3
"""키보드 없이 와이파이 설정: 로봇이 설정용 AP를 띄우고 폰 웹 페이지에서 와이파이를 고른다.

컨테이너 밖 호스트에서 돈다. 표준 라이브러리와 nmcli만 쓴다.

  run     저장된 와이파이를 기다리다가 연결되지 않으면 AP를 켠다(부팅용)
          --ap-first를 붙이면 기다리지 않고 바로 AP를 켠다(보드에 설치한 방식)
  ap      지금 바로 AP를 켠다
  stop    AP를 끄고 원래 와이파이로 돌아간다
  qr      벽에 붙일 QR 인쇄물(HTML)을 만든다
  status  현재 상태를 보여 준다

규칙
- AP는 와이파이 설정이 끝나거나 stop을 부를 때까지 켜 둔다. 오류, SIGTERM, 강제 종료로는
  끄지 않고, 같은 부팅 안에서 다시 실행하면 이어서 AP를 켠다.
- AP와 시험 중인 프로필은 메모리(save no)에만 둔다. 전원을 껐다 켜면 사라진다.
- 이름이 hb-setup, hb-try-*인 자기 프로필만 지운다. 그 밖의 프로필은 고치지도 지우지도 않는다.
- 비밀번호는 nmcli 인자로 넘기지 않고 로그에 남기지 않는다.
"""
from __future__ import annotations

import argparse
import dataclasses
import fcntl
import hmac
import html
import ipaddress
import json
import logging
import os
import pathlib
import re
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import qr

IFNAME = "wlan0"
AP_IF = "ap0"           # ap_iface.py가 만드는 AP 전용 인터페이스
# 있으면 AP를 끄지 않고 wlan0으로 다른 와이파이에 붙는다. 없으면 wlan0 하나로 번갈아 쓴다
DUAL = pathlib.Path("/sys/class/net", AP_IF).exists()
NMCLI = ["nmcli"]
AP_IP, AP_PREFIX, PORT = "10.42.0.1", 24, 8088
APP_PORT = 8080
AP_CON, TRY_PREFIX, SAVED_PREFIX = "hb-setup", "hb-try-", "hb-wifi-"
CONFIG_DIR = pathlib.Path.home() / ".config" / "health_care_bot"
BOOT_ID = pathlib.Path("/proc/sys/kernel/random/boot_id")

JOIN_TIMEOUT = 45       # 와이파이 접속 한 번에 기다리는 시간(초)
AP_TIMEOUT = 30
REPLY_GRACE = 2.0       # 승인 응답이 폰에 닿을 시간을 주고 AP를 내린다
AP_CHECK_EVERY = 30.0   # AP가 살아 있는지 확인하는 간격
SCAN_GAP = 8.0
RETRY_DELAY = 3.0
TICK = 0.5

PERMISSIONS = ("network-control", "wifi.scan", "wifi.share.protected", "settings.modify.system")
PASS_CHARS = "abcdefghjkmnpqrstuvwxyz23456789"   # 헷갈리는 i, l, o, 0, 1 제외

log = logging.getLogger("wifi_setup")


class Stopped(Exception):
    """SIGTERM/SIGINT를 받았다."""


class NmError(Exception):
    def __init__(self, code: int, text: str):
        super().__init__(f"nmcli 종료 코드 {code}: {text}")
        self.code, self.text = code, text
        self.stage = ""         # 접속이 멈춘 단계 (Nm.failed_stage)


# ---- 설정 파일 ----------------------------------------------------------------

def write_private(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(name: str):
    try:
        return json.loads((CONFIG_DIR / name).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def load_ap() -> dict:
    """AP 이름과 비밀번호. 없을 때만 새로 만든다. 깨졌다고 새로 만들면 인쇄한 QR이 못 쓰게 된다."""
    path = CONFIG_DIR / "wifi_ap.json"
    if not path.exists():
        password = "".join(secrets.choice(PASS_CHARS) for _ in range(16))
        write_private(path, json.dumps({"ssid": "HealthBot-Setup", "password": password}))
        log.info("AP 비밀번호를 새로 만들었습니다: %s", path)
    os.chmod(path, 0o600)
    try:
        ap = json.loads(path.read_text(encoding="utf-8"))
        ssid, password = ap["ssid"], ap["password"]
        check_ssid(ssid.encode("utf-8"))
        check_password("wpa", password)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise SystemExit(f"AP 설정 파일을 읽을 수 없습니다: {path}\n"
                         "지우고 다시 실행하면 새로 만들지만 QR도 다시 인쇄해야 합니다.") from None
    return {"ssid": ssid, "password": password}


def boot_id() -> str:
    try:
        return BOOT_ID.read_text().strip()
    except OSError:
        return "unknown"


def load_state():
    """이번 부팅에서 AP를 켜 두기로 한 기록. 재부팅했으면 무시한다."""
    try:
        state = read_json("wifi_state.json")
    except ValueError:
        return None
    return state if isinstance(state, dict) and state.get("boot") == boot_id() else None


def save_state(prev: str) -> None:
    write_private(CONFIG_DIR / "wifi_state.json", json.dumps({"boot": boot_id(), "prev": prev}))


def clear_state() -> None:
    for name in ("wifi_state.json", "wifi_stop"):
        try:
            (CONFIG_DIR / name).unlink()
        except FileNotFoundError:
            pass


def take_lock():
    """프로그램이 하나만 돌게 한다. 이미 돌고 있으면 None."""
    CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    f = open(CONFIG_DIR / "wifi.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    return f


# ---- 입력 검사 ----------------------------------------------------------------

def check_ssid(raw: bytes) -> None:
    if not 1 <= len(raw) <= 32:
        raise ValueError("와이파이 이름은 1~32바이트여야 합니다. 한글은 한 글자가 3바이트입니다.")
    if b"\0" in raw:
        raise ValueError("지원하지 않는 와이파이 이름입니다.")


def check_password(kind: str, password: str) -> None:
    if kind == "wpa" and re.fullmatch(r"[0-9A-Fa-f]{64}", password):
        return
    if not 8 <= len(password) <= 63:
        raise ValueError("비밀번호는 8~63자여야 합니다.")
    if not all(" " <= ch <= "~" for ch in password):
        raise ValueError("비밀번호에는 영문, 숫자, 기호만 쓸 수 있습니다.")


def ssid_text(raw: bytes) -> str:
    """화면 표시용. 오래된 국내 공유기는 SSID를 CP949로 보낸다."""
    for enc in ("utf-8", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", "replace")


@dataclasses.dataclass
class Job:
    ssid: bytes
    kind: str                                         # wpa / sae / open
    password: str = dataclasses.field(repr=False)     # 로그에 찍히지 않게
    hidden: bool = False
    uuid: str = ""            # 저장된 와이파이를 그대로 쓸 때의 프로필


def parse_job(data) -> Job:
    if not isinstance(data, dict):
        raise ValueError("요청 형식이 잘못되었습니다.")
    get = lambda k: data.get(k, "")  # noqa: E731
    if not all(isinstance(get(k), str) for k in ("ssid", "ssid_hex", "security", "password")):
        raise ValueError("요청 형식이 잘못되었습니다.")
    if get("ssid_hex"):
        if not re.fullmatch(r"(?:[0-9A-Fa-f]{2})+", get("ssid_hex")):
            raise ValueError("요청 형식이 잘못되었습니다.")
        raw = bytes.fromhex(get("ssid_hex"))
    else:
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in get("ssid")):
            raise ValueError("와이파이 이름에 쓸 수 없는 문자가 있습니다.")
        try:
            raw = get("ssid").encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("와이파이 이름에 쓸 수 없는 문자가 있습니다.") from None
    check_ssid(raw)
    kind, password = get("security"), get("password")
    if kind not in ("wpa", "sae", "open"):
        raise ValueError("지원하지 않는 보안 방식입니다.")
    if kind == "open":
        password = ""
    else:
        check_password(kind, password)
    return Job(raw, kind, password, data.get("hidden") is True)


# ---- nmcli --------------------------------------------------------------------

def security_kind(text: str) -> str:
    words = text.split()
    if not words:
        return "open"
    if "802.1X" in words:
        return "unsupported"      # 아이디가 필요한 기업용
    if "WPA1" in words or "WPA2" in words:
        return "wpa"
    return "sae" if "WPA3" in words else "unsupported"    # WEP, OWE


class Nm:
    """nmcli 호출. 인자는 항상 목록으로 넘기고 셸을 쓰지 않는다."""

    def __init__(self):
        self.interrupted = threading.Event()
        self.shielded = False       # 정리 중에는 SIGTERM이 와도 끝까지 마친다

    def check(self):
        if self.interrupted.is_set() and not self.shielded:
            raise Stopped()

    def run(self, *args, secret: str = "", timeout: float = 20) -> str:
        cmd, fds, rfd = list(NMCLI), (), -1
        if secret:
            # 비밀번호는 파이프로만 넘긴다. passwd-file은 역슬래시를 해석하고 앞뒤 공백을
            # 버리므로 영숫자가 아닌 문자는 모두 8진수로 적는다.
            esc = "".join(ch if ch.isalnum() else f"\\{ord(ch):03o}" for ch in secret)
            rfd, wfd = os.pipe()
            with os.fdopen(wfd, "w") as w:
                w.write(f"802-11-wireless-security.psk:{esc}\n")
            args += ("passwd-file", f"/dev/fd/{rfd}")
            fds = (rfd,)
        try:
            p = subprocess.Popen(cmd + list(args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, pass_fds=fds, start_new_session=True,
                                 env={**os.environ, "LC_ALL": "C.UTF-8", "LANGUAGE": "C"})
        except OSError as e:
            raise NmError(-1, f"nmcli를 실행할 수 없습니다({e.strerror})") from None
        finally:
            if rfd >= 0:
                os.close(rfd)
        end = time.monotonic() + timeout
        try:
            while True:
                try:
                    out, err = p.communicate(timeout=TICK)
                    break
                except subprocess.TimeoutExpired:
                    self.check()
                    if time.monotonic() > end:
                        raise NmError(3, "시간 초과") from None
        finally:
            if p.poll() is None:
                p.kill()
                p.communicate()
        if p.returncode:
            text = err.decode("utf-8", "replace").strip()
            if secret:
                text = text.replace(secret, "***")
            raise NmError(p.returncode, text)
        return out.decode("utf-8", "replace")

    def device(self, ifname: str = "") -> tuple:
        """(상태 번호, 프로필 이름, 프로필 UUID). 100이면 연결됨."""
        out = self.run("-e", "no", "-g", "GENERAL.STATE,GENERAL.CONNECTION,GENERAL.CON-UUID",
                       "device", "show", ifname or IFNAME).split("\n")
        num = re.match(r"\d+", out[0])
        return (int(num.group()) if num else 0, *(out[1:3] + ["", ""])[:2])

    def failed_stage(self) -> str:
        """접속 실패 직후 장치 상태로 멈춘 단계를 짐작한다: "ip", "auth", 모르면 "".

        nmcli는 시간 초과의 원인을 알려 주지 않는다. 프로필을 지우면 상태가 사라지므로
        그 전에 불러야 한다. 번호는 NetworkManager의 NMDeviceState, NMDeviceStateReason."""
        try:
            state = self.device()[0]
            if 70 <= state <= 90:       # IP 설정 단계: 인증은 이미 통과했다
                return "ip"
            if state == 60:
                return "auth"
            m = re.match(r"\d+", self.run("-g", "GENERAL.REASON", "device", "show", IFNAME))
            reason = int(m.group()) if m else 0
        except (NmError, Stopped):
            return ""
        return "ip" if reason in (5, 6, 15, 16, 17) else "auth" if reason == 7 else ""

    def connected(self) -> bool:
        state, name, _ = self.device()
        return state == 100 and name != AP_CON and not name.startswith(TRY_PREFIX)

    def ap_active(self) -> bool:
        state, name, _ = self.device(AP_IF if DUAL else IFNAME)
        return state == 100 and name == AP_CON

    def missing_permissions(self) -> list:
        out = self.run("-t", "-f", "PERMISSION,VALUE", "general", "permissions")
        got = dict(line.rsplit(":", 1) for line in out.splitlines() if ":" in line)
        return [p for p in PERMISSIONS
                if got.get("org.freedesktop.NetworkManager." + p) != "yes"]

    def scan(self) -> list:
        out = self.run("-g", "SSID-HEX,SIGNAL,SECURITY", "device", "wifi", "list",
                       "ifname", IFNAME, "--rescan", "yes", timeout=30)
        best = {}
        for line in out.splitlines():
            hexa, signal_, sec = (line.split(":", 2) + ["", ""])[:3]
            if not re.fullmatch(r"(?:[0-9A-Fa-f]{2})+", hexa) or not hexa.strip("0"):
                continue
            item = {"hex": hexa.upper(), "ssid": ssid_text(bytes.fromhex(hexa)),
                    "signal": int(signal_) if signal_.isdigit() else 0,
                    "security": security_kind(sec)}
            key = (item["hex"], item["security"])
            if key not in best or best[key]["signal"] < item["signal"]:
                best[key] = item
        return sorted(best.values(), key=lambda n: -n["signal"])

    def delete_own(self, *, ap: bool = True) -> None:
        """이 프로그램이 만든 임시 프로필만 지운다."""
        out = self.run("-t", "-f", "UUID,NAME", "connection", "show")
        for line in out.splitlines():
            uuid, _, name = line.partition(":")
            if name.startswith(TRY_PREFIX) or (ap and name == AP_CON and self._is_ap(uuid)):
                self.run("connection", "delete", "uuid", uuid)

    def _is_ap(self, uuid: str) -> bool:
        return self.run("-g", "802-11-wireless.mode", "connection", "show",
                        "uuid", uuid).strip() == "ap"

    def saved(self) -> dict:
        """저장된 와이파이 {SSID 16진수: UUID}. 이름이 같으면 가장 최근에 쓴 것."""
        best = {}
        for line in self.run("-t", "-f", "UUID,NAME", "connection", "show").splitlines():
            uuid, _, name = line.partition(":")
            if name == AP_CON or name.startswith(TRY_PREFIX):
                continue
            out = self.run("-e", "no", "-g", "connection.timestamp,802-11-wireless.mode,802-11-wireless.ssid",
                           "connection", "show", "uuid", uuid).split("\n")
            stamp, mode, ssid = (out + ["", "", ""])[:3]
            if not ssid or mode == "ap":
                continue            # 와이파이가 아니거나 AP
            key, when = ssid.encode("utf-8", "replace").hex().upper(), int(stamp) if stamp.isdigit() else 0
            if key not in best or best[key][0] <= when:
                best[key] = (when, uuid)
        return {k: v[1] for k, v in best.items()}

    def up_saved(self, uuid: str) -> None:
        """저장된 프로필로 연결한다. 실패해도 그 프로필은 고치거나 지우지 않는다."""
        try:
            self.run("-w", str(JOIN_TIMEOUT), "connection", "up", "uuid", uuid, timeout=JOIN_TIMEOUT + 10)
        except NmError as e:
            e.stage = self.failed_stage()
            raise

    def start_ap(self, ap: dict) -> None:
        self.delete_own()
        sec = "802-11-wireless-security."
        if DUAL:        # 저장된 와이파이가 AP 인터페이스에 자동으로 붙지 않게
            self.run("device", "set", AP_IF, "autoconnect", "no")
        self.run("connection", "add", "save", "no", "type", "wifi", "ifname", AP_IF if DUAL else IFNAME,
                 "con-name", AP_CON, "autoconnect", "no",
                 "802-11-wireless.ssid", ap["ssid"], "802-11-wireless.mode", "ap",
                 "802-11-wireless.band", "bg", sec + "key-mgmt", "wpa-psk", sec + "proto", "rsn",
                 sec + "pairwise", "ccmp", "ipv4.method", "shared",
                 "ipv4.addresses", f"{AP_IP}/{AP_PREFIX}", "ipv6.method", "disabled")
        self.run("-w", str(AP_TIMEOUT), "connection", "up", "id", AP_CON,
                 secret=ap["password"], timeout=AP_TIMEOUT + 10)

    def join(self, job: Job) -> None:
        """새 프로필로 시험하고 성공했을 때만 디스크에 저장한다. 실패하면 새 프로필만 지운다."""
        tag = secrets.token_hex(4)
        name = TRY_PREFIX + tag
        opts = ["802-11-wireless.ssid", job.ssid]    # 바이트 그대로 넘겨 CP949 SSID도 지원
        if job.hidden:
            opts += ["802-11-wireless.hidden", "yes"]
        if job.kind != "open":
            opts += ["802-11-wireless-security.key-mgmt", "wpa-psk" if job.kind == "wpa" else "sae"]
        try:
            self.run("connection", "add", "save", "no", "type", "wifi", "ifname", IFNAME,
                     "con-name", name, "autoconnect", "no", "connection.auth-retries", "1", *opts)
            self.run("-w", str(JOIN_TIMEOUT), "connection", "up", "id", name,
                     secret=job.password, timeout=JOIN_TIMEOUT + 10)
            state, active, _ = self.device()
            if state != 100 or active != name:
                raise NmError(4, "다른 연결로 바뀜")
            # --temporary 없이 고치면 메모리에만 있던 프로필이 비밀번호와 함께 디스크에 저장된다
            self.run("connection", "modify", "id", name, "connection.id", SAVED_PREFIX + tag,
                     "connection.autoconnect", "yes", "connection.auth-retries", "-1")
        except BaseException as e:
            if isinstance(e, NmError):
                e.stage = self.failed_stage()
            self.shielded = True
            try:
                self.delete_own(ap=False)
            except NmError as e:
                log.warning("시험 프로필을 지우지 못했습니다: %s", e)
            finally:
                self.shielded = False
            raise


def join_error(e: NmError) -> str:
    """nmcli 오류를 화면에 보여 줄 이유로 바꾼다."""
    t = e.text.lower()
    if "secrets were required" in t or "no valid secrets" in t or "invalid secrets" in t:
        return "비밀번호가 맞지 않습니다. 대소문자를 확인하고 다시 입력해 주세요."
    if "could not be found" in t or "no network with ssid" in t:
        return "와이파이를 찾지 못했습니다. 이름을 확인하거나 로봇을 공유기 가까이 옮겨 주세요."
    if e.stage == "ip" or "ip configuration" in t or "ip-config" in t:
        return ("와이파이에는 붙었지만 공유기에서 IP 주소를 받지 못했습니다. 비밀번호 문제는 아닙니다. "
                "공유기를 껐다 켜거나 다른 와이파이를 골라 주세요.")
    if e.stage == "auth":
        return "인증 단계에서 멈췄습니다. 비밀번호를 확인하고 다시 입력해 주세요."
    if e.code == 3 or "timeout" in t or "timed out" in t or "too long" in t:
        return ("시간 안에 연결되지 않았습니다. 비밀번호가 틀렸을 때도 이렇게 나옵니다. 비밀번호를 다시 입력하고, "
                "그래도 안 되면 신호가 약하지 않은지 확인해 주세요.")
    return "연결하지 못했습니다. 비밀번호와 와이파이 상태를 확인해 주세요."


# ---- 설정 웹 페이지 -------------------------------------------------------------

def app_running() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", APP_PORT), 0.3):
            return True
    except OSError:
        return False


class Portal:
    """웹 요청과 주 반복문 사이에서 공유하는 상태."""

    def __init__(self, nm: Nm, ap: dict):
        self.nm, self.ap = nm, ap
        self.token = secrets.token_urlsafe(24)
        self.host = re.sub(r"[^A-Za-z0-9-]", "", socket.gethostname().split(".")[0]) or "localhost"
        self.lock = threading.Lock()
        self.networks, self.scanning, self.last_scan = [], False, float("-inf")
        self.phase, self.error, self.target = "ready", "", ""
        self.job = None
        self.saved, self.ip, self.uuid, self.move = {}, "", "", False
        self.wifi = {"ssid": "", "ip": ""}      # 지금 붙어 있는 다른 와이파이 (DUAL일 때만)

    def scan(self) -> None:
        try:
            nets = self.nm.scan()
            own = self.ap["ssid"].encode("utf-8").hex().upper()
            saved = self.nm.saved()
            nets = [{**n, "saved": n["hex"] in saved} for n in nets if n["hex"] != own]
            nets.sort(key=lambda n: not n["saved"])     # 저장된 것을 위로, 그 안에서는 신호 순
            with self.lock:
                self.networks, self.saved = nets or self.networks, saved
        except (NmError, Stopped) as e:
            log.warning("와이파이 목록을 새로 받지 못했습니다: %s", e)
        finally:
            with self.lock:
                self.scanning, self.last_scan = False, time.monotonic()

    def request_scan(self) -> None:
        with self.lock:
            if self.scanning or self.phase != "ready" or \
                    time.monotonic() - self.last_scan < SCAN_GAP:
                return
            self.scanning = True
        threading.Thread(target=self.scan, daemon=True).start()

    def reserve(self, job: Job) -> bool:
        with self.lock:
            if self.phase not in ("ready", "done"):
                return False
            self.phase, self.error, self.target = "joining", "", ssid_text(job.ssid)
            return True

    def failed(self, reason: str) -> None:
        with self.lock:
            self.job, self.phase, self.error = None, "ready", reason

    def done(self, uuid: str, ip: str) -> None:
        """접속을 확인했다. AP로 돌아가 주소를 알려 주고, 폰에서 옮기기를 누르면 옮겨 간다."""
        with self.lock:
            self.job, self.phase, self.uuid, self.ip = None, "done", uuid, ip

    def refresh_wifi(self) -> None:
        now = {"ssid": "", "ip": ""}
        if DUAL and self.nm.connected():
            uuid = self.nm.device()[2]
            now["ssid"] = self.nm.run("-e", "no", "-g", "802-11-wireless.ssid",
                                      "connection", "show", "uuid", uuid).strip("\n")
            now["ip"] = self.nm.run("-g", "IP4.ADDRESS", "device", "show", IFNAME).split("/")[0].strip()
        with self.lock:
            self.wifi = now

    def reserve_move(self) -> bool:
        with self.lock:
            if self.phase != "done" or DUAL:
                return False
            self.phase = "moving"
            return True

    def view(self) -> dict:
        with self.lock:
            return {"phase": self.phase, "error": self.error, "target": self.target,
                    "ip": self.ip if self.phase in ("done", "moving") else "",
                    "wifi": self.wifi, "networks": self.networks, "scanning": self.scanning,
                    "app": app_running()}


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "HealthBot", ""
    timeout = 10
    portal: Portal

    def log_message(self, *args):
        pass    # 요청 줄에 비밀번호가 섞여 들어올 수 있어 기본 로그는 쓰지 않는다

    def allowed(self) -> bool:
        """AP 대역의 기기가 정해진 주소로 연 요청만 받는다(DNS 리바인딩 방지)."""
        net = ipaddress.ip_network(f"{AP_IP}/{AP_PREFIX}", strict=False)
        origin = f"{AP_IP}:{PORT}"
        if ipaddress.ip_address(self.client_address[0]) not in net or \
                self.headers.get_all("Host") != [origin]:
            self.reply(403, {"error": f"http://{origin}/ 주소로 열어 주세요."})
            return False
        return True

    def reply(self, code: int, body, nonce: str = "") -> None:
        is_page = isinstance(body, str)
        raw = (body if is_page else json.dumps(body, ensure_ascii=False)).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type",
                         ("text/html" if is_page else "application/json") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        policy = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        if is_page:
            policy += f"; connect-src 'self'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'"
        self.send_header("Content-Security-Policy", policy)
        self.end_headers()
        self.wfile.write(raw)
        self.wfile.flush()

    def do_GET(self):
        if not self.allowed():
            return
        if self.path == "/":
            nonce = secrets.token_urlsafe(12)
            page = pathlib.Path(__file__).with_name("setup_page.html").read_text(encoding="utf-8")
            for key, value in {"NONCE": nonce, "TOKEN": self.portal.token,
                               "AP_SSID": self.portal.ap["ssid"], "MODE": "dual" if DUAL else "single",
                               "APP_AP": f"http://{AP_IP}:{APP_PORT}/app"}.items():
                page = page.replace(f"__{key}__", html.escape(value, quote=True))
            self.reply(200, page, nonce)
        elif self.path == "/api/state":
            self.reply(200, self.portal.view())
        else:
            self.reply(404, {"error": "없는 주소입니다."})

    def do_POST(self):
        if not self.allowed():
            return
        # 다른 사이트가 폰 브라우저를 시켜 보내는 요청을 막는다(CSRF)
        origin = self.headers.get("Origin")
        token = self.headers.get("X-Setup-Token", "")
        if (origin is not None and origin != f"http://{AP_IP}:{PORT}") or \
                self.headers.get_content_type() != "application/json" or \
                not hmac.compare_digest(token.encode(), self.portal.token.encode()):
            return self.reply(403, {"error": "화면을 새로 고친 뒤 다시 시도해 주세요."})
        length = self.headers.get("Content-Length", "")
        if not (length.isascii() and length.isdigit() and int(length) <= 4096):
            return self.reply(413, {"error": "요청 형식이 잘못되었습니다."})
        body = self.rfile.read(int(length))
        if self.path == "/api/scan":
            self.portal.request_scan()
            return self.reply(202, {"ok": True})
        if self.path == "/api/move":
            if not self.portal.reserve_move():
                return self.reply(409, {"error": "먼저 와이파이를 골라 연결해 주세요."})
            try:
                self.reply(202, {"ok": True})
            finally:
                self.portal.move = True
            return
        if self.path != "/api/apply":
            return self.reply(404, {"error": "없는 주소입니다."})
        try:
            data = json.loads(body.decode("utf-8"))
            if isinstance(data, dict) and data.get("saved") is True:
                key = str(data.get("ssid_hex", "")).upper()
                if key not in self.portal.saved:
                    raise ValueError("저장된 와이파이가 아닙니다. 비밀번호를 입력해 주세요.")
                job = Job(bytes.fromhex(key), "saved", "", uuid=self.portal.saved[key])
            else:
                job = parse_job(data)
            if job.ssid == self.portal.ap["ssid"].encode("utf-8"):
                raise ValueError("로봇이 띄운 와이파이입니다. 다른 와이파이를 골라 주세요.")
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            return self.reply(400, {"error": "요청 형식이 잘못되었습니다."})
        except ValueError as e:
            return self.reply(400, {"error": str(e)})
        if not self.portal.reserve(job):
            return self.reply(409, {"error": "이미 연결을 시도하고 있습니다."})
        try:
            self.reply(202, {"ok": True})
        finally:
            self.portal.job = job       # 응답을 보낸 뒤에야 주 반복문이 AP를 내린다


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        log.warning("웹 요청 처리 오류: %s", sys.exc_info()[0].__name__)


# ---- 실행 ---------------------------------------------------------------------

def stop_requested() -> bool:
    return (CONFIG_DIR / "wifi_stop").exists()


def wait_saved(nm: Nm, seconds: float) -> bool:
    """저장된 와이파이에 NetworkManager가 스스로 연결하기를 기다린다."""
    end = time.monotonic() + seconds
    extra = end + min(30, seconds)      # 접속이 진행 중이면 조금 더 기다린다
    while True:
        state = 0
        try:
            if nm.connected():
                return True
            state = nm.device()[0]
        except NmError as e:
            log.info("NetworkManager 응답을 기다립니다: %s", e)
        now = time.monotonic()
        if now >= extra or (now >= end and not 40 <= state < 100):
            return False
        nm.check()
        time.sleep(min(TICK * 2, 1))


def go_back(nm: Nm, prev: str) -> bool:
    """AP를 끄고 원래 와이파이로 돌아간다. 기록이 없으면 자동 연결에 맡긴다."""
    nm.delete_own()
    for _ in range(3 if prev else 0):
        try:
            nm.run("-w", str(JOIN_TIMEOUT), "connection", "up", "uuid", prev,
                   timeout=JOIN_TIMEOUT + 10)
            return True
        except NmError as e:
            log.warning("원래 와이파이에 다시 연결하지 못했습니다: %s", e)
            time.sleep(RETRY_DELAY)
    return wait_saved(nm, JOIN_TIMEOUT)


def finish_stop(nm: Nm) -> int:
    nm.shielded = True
    state = load_state()
    ok = go_back(nm, (state or {}).get("prev", ""))
    clear_state()
    log.info("AP를 껐습니다. %s", "와이파이에 연결되었습니다." if ok else
             "아직 와이파이에 연결되지 않았습니다. 저장된 와이파이가 보이면 자동으로 연결합니다.")
    return 0 if ok else 1


def record_success(nm: Nm, target: str, host: str) -> str:
    ip = ""
    try:
        ip = nm.run("-g", "IP4.ADDRESS", "device", "show", IFNAME).split("/")[0].strip()
        write_private(CONFIG_DIR / "wifi_last.json", json.dumps(
            {"ssid": target, "ip": ip, "host": host, "time": time.strftime("%F %T")},
            ensure_ascii=False))
    except (NmError, OSError) as e:
        log.warning("접속 정보를 기록하지 못했습니다: %s", e)
    log.info("연결 성공: %r, http://%s:%d/app (안 되면 http://%s.local:%d/app)",
             target, ip or "?", APP_PORT, host, APP_PORT)
    return ip


def serve(nm: Nm, ap: dict) -> int:
    """AP를 유지하면서 설정 요청을 처리한다. 다른 와이파이로 옮기거나 stop을 받을 때만 끝난다.

    새 와이파이는 먼저 붙어 보고 AP로 돌아와 결과와 주소를 알려 준다. AP를 내린 채로는 폰에
    새 주소를 알려 줄 방법이 없기 때문이다.

    DUAL이면 AP를 켜 둔 채 wlan0으로 연결하므로 옮길 필요가 없고, stop을 받을 때까지 계속 돈다."""
    portal = Portal(nm, ap)
    handler = type("BoundHandler", (Handler,), {"portal": portal})
    server, next_check = None, 0.0
    if not nm.ap_active():
        portal.scan()       # AP를 켜기 전에 목록을 한 번 받아 둔다
    try:
        while True:
            try:
                nm.check()
                if stop_requested():
                    finish_stop(nm)
                    return 0    # 0이 아니면 systemd가 다시 실행해 AP를 또 켠다
                if portal.job:
                    job, reason = portal.job, ""
                    time.sleep(0 if DUAL else REPLY_GRACE)
                    log.info("연결 시도: %r (%s)", portal.target, job.kind)
                    prev = nm.device()[2] if DUAL and nm.connected() else ""
                    try:
                        nm.delete_own(ap=not DUAL)
                        if job.uuid:
                            nm.up_saved(job.uuid)
                        else:
                            nm.join(job)
                        uuid = nm.device()[2]
                        ip = record_success(nm, portal.target, portal.host)
                    except NmError as e:
                        log.warning("연결 실패: %s (멈춘 단계: %s)", e, e.stage or "모름")
                        reason = join_error(e)
                    if reason:
                        portal.failed(reason)
                        if prev:        # 쓰던 와이파이로 되돌린다
                            try:
                                nm.up_saved(prev)
                            except NmError as e:
                                log.warning("쓰던 와이파이로 돌아가지 못했습니다: %s", e)
                    else:
                        portal.done(uuid, ip)
                    next_check = 0.0
                if portal.move:
                    portal.move = False
                    time.sleep(REPLY_GRACE)
                    try:
                        nm.delete_own()
                        nm.up_saved(portal.uuid)
                    except NmError as e:
                        log.warning("옮기지 못했습니다: %s (멈춘 단계: %s)", e, e.stage or "모름")
                        portal.failed(join_error(e))
                        next_check = 0.0
                    else:
                        clear_state()
                        record_success(nm, portal.target, portal.host)
                        return 0
                if time.monotonic() >= next_check:
                    if not nm.ap_active():
                        nm.start_ap(ap)
                        log.info("AP를 켰습니다: %s, http://%s:%d/", ap["ssid"], AP_IP, PORT)
                    if server is None:
                        server = Server((AP_IP, PORT), handler)
                        threading.Thread(target=server.serve_forever, daemon=True).start()
                    portal.refresh_wifi()
                    next_check = time.monotonic() + AP_CHECK_EVERY
            except Stopped:
                # AP는 끄지 않는다. 접속을 시험하던 중이었으면 AP를 되살리고 끝낸다.
                nm.shielded = True
                if not nm.ap_active():
                    nm.start_ap(ap)
                log.info("프로그램을 끝냅니다. AP는 켜 둡니다. 끄려면 stop 명령을 쓰세요.")
                return 0
            except (NmError, OSError) as e:
                log.error("오류가 나서 다시 시도합니다: %s", e)
                if portal.phase in ("joining", "moving"):
                    portal.failed("로봇에서 오류가 났습니다. 다시 시도해 주세요.")
                next_check = 0.0
                time.sleep(RETRY_DELAY)
            time.sleep(TICK)
    finally:
        if server:
            server.shutdown()
            server.server_close()


def start(manual: bool, wait: float, ap_first: bool = False) -> int:
    lock = take_lock()
    if lock is None:
        print("이미 실행 중입니다. status로 확인하거나 stop으로 끝내 주세요.", file=sys.stderr)
        return 1
    ap = load_ap()
    nm = Nm()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: nm.interrupted.set())
    signal.signal(signal.SIGHUP, signal.SIG_IGN)    # AP를 켜면 SSH가 끊겨도 계속 돈다
    try:
        (CONFIG_DIR / "wifi_stop").unlink()
    except FileNotFoundError:
        pass
    state = load_state()
    try:
        if manual:
            missing = nm.missing_permissions()
            if missing:
                log.error("nmcli 권한이 없어 시작하지 않습니다: %s", ", ".join(missing))
                return 1
        if state is None:
            if ap_first:
                log.info("기다리지 않고 바로 AP를 켭니다.")
            elif not manual:
                log.info("저장된 와이파이를 %d초 기다립니다.", wait)
                if wait_saved(nm, wait):
                    log.info("저장된 와이파이에 연결되어 있습니다. 설정을 켜지 않습니다.")
                    return 0
            save_state(nm.device()[2] if manual and not DUAL and nm.connected() else "")
        else:
            log.info("켜 두기로 한 AP를 이어서 켭니다.")
        return serve(nm, ap)
    except Stopped:
        return 0
    except NmError as e:
        log.error("시작하지 못했습니다: %s", e)
        return 1


def stop() -> int:
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    lock = take_lock()
    if lock is not None:        # 돌고 있는 프로그램이 없으면 직접 정리한다
        nm = Nm()
        if load_state() is None and nm.connected():
            nm.delete_own()
            print("AP가 켜져 있지 않습니다.")
            return 0
        return finish_stop(nm)
    write_private(CONFIG_DIR / "wifi_stop", "")
    print("AP를 끄고 원래 와이파이로 돌아갑니다. 최대 4분 걸립니다.", flush=True)
    for _ in range(480):
        time.sleep(0.5)
        lock = take_lock()
        if lock is not None:
            if stop_requested():    # 처리하기 전에 프로그램이 죽었다
                return finish_stop(Nm())
            return 0 if Nm().connected() else 1
    print("아직 끝나지 않았습니다. status로 확인해 주세요.", file=sys.stderr)
    return 1


def status() -> int:
    lock = take_lock()
    state, name, _ = Nm().device()
    print(f"설정 프로그램: {'꺼짐' if lock else '실행 중'}")
    print(f"AP 유지 기록: {'있음' if load_state() else '없음'}")
    print(f"{IFNAME}: 상태 {state}, 프로필 {name or '없음'}")
    print(f"운동 앱({APP_PORT}): {'켜짐' if app_running() else '꺼짐'}")
    last = read_json("wifi_last.json")
    if last:
        print(f"마지막 설정: {last['ssid']!r}, IP {last['ip']}, {last['time']}")
        print(f"그때의 앱 주소: http://{last['ip'] or '?'}:{APP_PORT}/app")
    return 0


def print_qr(out: str) -> int:
    path = pathlib.Path(out).expanduser().resolve() if out else CONFIG_DIR / "wifi_setup_qr.html"
    if any((d / ".git").exists() for d in path.parents):
        print("비밀번호가 들어가는 파일이라 git 저장소 안에는 만들지 않습니다.", file=sys.stderr)
        return 1
    ap = load_ap()
    url = f"http://{AP_IP}:{PORT}/"
    try:
        wifi_qr, url_qr = qr.svg(qr.wifi_text(ap["ssid"], ap["password"])), qr.svg(url)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    page = pathlib.Path(__file__).with_name("qr_sheet.html").read_text(encoding="utf-8")
    for key, value in {"SSID": html.escape(ap["ssid"]), "PASSWORD": html.escape(ap["password"]),
                       "URL": url, "WIFI_QR": wifi_qr, "URL_QR": url_qr}.items():
        page = page.replace(f"__{key}__", value)
    write_private(path, page)
    print(f"만들었습니다(비밀번호 포함, 공유 금지): {path}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="키보드 없이 와이파이 설정")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="저장된 와이파이에 연결되지 않으면 AP를 켠다(부팅용)")
    p.add_argument("--wait", type=float, default=45, help="저장된 와이파이를 기다릴 시간(초)")
    p.add_argument("--ap-first", action="store_true", help="기다리지 않고 바로 AP를 켠다")
    sub.add_parser("ap", help="지금 바로 AP를 켠다")
    sub.add_parser("stop", help="AP를 끄고 원래 와이파이로 돌아간다")
    p = sub.add_parser("qr", help="QR 인쇄물을 만든다")
    p.add_argument("--out", default="", help="저장할 HTML 경로(git 저장소 밖)")
    sub.add_parser("status", help="현재 상태를 보여 준다")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(message)s")
    logging.raiseExceptions = False     # 터미널이 끊긴 뒤에도 로그 때문에 멈추지 않게
    try:
        if args.cmd in ("run", "ap"):
            return start(args.cmd == "ap", getattr(args, "wait", 0),
                         getattr(args, "ap_first", False))
        if args.cmd == "qr":
            return print_qr(args.out)
        return stop() if args.cmd == "stop" else status()
    except NmError as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
