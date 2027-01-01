"""앱(모바일 웹) 계층 상태 - 세션 관리 + 운영자 제어권 lock.

추론 루프(main.py)와 무관하게 동작하는 순수 상태 객체.
http_server.py의 API handler가 이 모듈의 함수를 호출해 상태를 읽고 쓴다.
스레드 안전을 위해 모든 접근은 전역 lock 하나로 직렬화한다 (호출 빈도가
낮아 - 사람이 누르는 버튼 수준 - lock contention은 문제되지 않음).
"""
import hmac
import os
import threading
import time
import uuid

_lock = threading.Lock()

# === 운영자 제어권 lock ===
# 기본은 PIN 없음이다 (동희 결정, 2027-01-01). 같은 네트워크의 누구나 제어권을 받는다.
# HCB_OPERATOR_PIN을 주면 그때만 PIN을 묻는다. 짧거나 예전에 공개된 값이면 운영자 기능을 잠근다.
_operator_pin = os.environ.get("HCB_OPERATOR_PIN", "").strip()
_pin_off = not _operator_pin
if not _pin_off and (len(_operator_pin) < 4 or _operator_pin == "1234"):
    _operator_pin = ""
    print("[app] HCB_OPERATOR_PIN이 쓸 수 없는 값이라 운영자 기능을 잠급니다", flush=True)
# client_id는 제어권을 증명하는 열쇠다. 짧으면 추측할 수 있고, stats.json에 내보내면 누구나 쓸 수 있다
_MIN_CLIENT_ID = 16
_control_client_id = None
_control_expires_ms = 0.0
_CONTROL_LOCK_MS = 60_000.0

# PIN 무차별 대입 늦추기: 같은 주소에서 연속으로 틀리면 잠시 막는다
PIN_MAX_FAILS = 5
PIN_BLOCK_S = 60.0
_pin_fails = {}     # 주소 -> [연속 실패 수, 마지막 실패 시각(monotonic)]

# === 운동 세션 상태 ===
_session = {
    "session_id": None,
    "mode": "squat",         # squat | overhead | lateral | guard
    "status": "idle",        # idle | running | paused | finished
    "target_reps": 20,
    "started_at_ms": None,
    "paused_elapsed_ms": 0.0,
    "pause_started_ms": None,
    "last_finished": None,   # 마지막 세션 요약 (dict) - 결과 화면용
}

# === 경비 모드 ===
# guard로 전환한 시점부터 GUARD_ARM_DELAY_MS 뒤에 "무장"된다 (전환 순간 사람이
# 화면 안에 있어도 바로 찍히지 않게). 무장 후 사람 감지 시 촬영하되,
# GUARD_CAPTURE_COOLDOWN_MS 안에는 재촬영하지 않는다 (같은 사람이 서있는 동안
# 프레임마다 저장하는 것 방지).
GUARD_ARM_DELAY_MS = 5_000.0
GUARD_CAPTURE_COOLDOWN_MS = 5_000.0
_guard = {
    "armed_at_ms": None,     # 이 시각 이후로 무장 (None = 비무장/비활성)
    "last_capture_ms": None,
    "capture_count": 0,
    "force_capture": False,  # 웹 "직접 촬영" 버튼 - 무장/사람감지 여부와 무관하게 즉시 촬영
}


def _now_ms():
    return time.time() * 1000.0


# ---------- 운영자 제어권 ----------

def _grant(client_id: str) -> dict:
    """_lock을 쥔 채로 부른다."""
    global _control_client_id, _control_expires_ms
    _control_client_id = client_id
    _control_expires_ms = _now_ms() + _CONTROL_LOCK_MS
    return {"ok": True, "lock_until_ms": int(_control_expires_ms)}


def claim_control(client_id: str, pin: str, addr: str = "") -> dict:
    """제어권을 준다. 다른 기기가 쥐고 있어도 넘겨받는다. PIN을 켠 경우에는 맞아야 준다."""
    with _lock:
        if len(client_id) < _MIN_CLIENT_ID:
            return {"ok": False, "error": "bad_client_id"}
        if _pin_off:
            return _grant(client_id)
        if not _operator_pin:
            return {"ok": False, "error": "pin_not_set"}
        if not pin:                         # 앱이 PIN이 필요한지 물어본 것. 실패로 세지 않는다
            return {"ok": False, "error": "pin_required"}
        t = time.monotonic()
        for k in [k for k, v in _pin_fails.items() if t - v[1] >= PIN_BLOCK_S]:
            del _pin_fails[k]
        fails = _pin_fails.get(addr, [0, t])
        if fails[0] >= PIN_MAX_FAILS:       # 막힌 동안은 맞는 PIN도 받지 않는다
            return {"ok": False, "error": "too_many_attempts",
                    "retry_after_s": int(PIN_BLOCK_S - (t - fails[1])) + 1}
        if not hmac.compare_digest(pin.encode("utf-8", "replace"), _operator_pin.encode("utf-8")):
            _pin_fails[addr] = [fails[0] + 1, t]
            return {"ok": False, "error": "invalid_pin"}
        _pin_fails.pop(addr, None)
        return _grant(client_id)


def heartbeat_control(client_id: str) -> dict:
    global _control_expires_ms
    with _lock:
        now = _now_ms()
        if _control_client_id != client_id or _control_expires_ms <= now:
            return {"ok": False, "error": "not_holder"}
        _control_expires_ms = now + _CONTROL_LOCK_MS
        return {"ok": True, "lock_until_ms": int(_control_expires_ms)}


def release_control(client_id: str) -> dict:
    global _control_client_id, _control_expires_ms
    with _lock:
        if _control_client_id == client_id:
            _control_client_id = None
            _control_expires_ms = 0.0
        return {"ok": True}


def has_control(client_id: str) -> bool:
    with _lock:
        return _control_client_id == client_id and _control_expires_ms > _now_ms()


def control_snapshot() -> dict:
    with _lock:
        now = _now_ms()
        active = _control_client_id is not None and _control_expires_ms > now
        return {
            "locked": active,
            "pin_set": bool(_operator_pin),
            "lock_remaining_ms": max(0, int(_control_expires_ms - now)) if active else 0,
        }


# ---------- 운동 세션 ----------

def set_mode(mode: str, operator: bool = True) -> dict:
    """운동 3종 사이의 변경은 누구나, 경비 모드를 켜고 끄는 것은 운영자만."""
    if mode not in ("squat", "overhead", "lateral", "guard"):
        return {"ok": False, "error": "invalid_mode"}
    with _lock:
        was_guard = _session["mode"] == "guard"
        if (mode == "guard" or was_guard) and not operator:
            return {"ok": False, "error": "control_not_claimed"}
        _session["mode"] = mode
        if mode == "guard" and not was_guard:
            _guard["armed_at_ms"] = _now_ms() + GUARD_ARM_DELAY_MS
        elif mode != "guard":
            _guard["armed_at_ms"] = None
        return {"ok": True, "mode": mode}


def get_mode() -> str:
    with _lock:
        return _session["mode"]


# ---------- 경비 모드 ----------

def guard_is_armed() -> bool:
    """guard 모드이고 무장 딜레이가 지났으면 True."""
    with _lock:
        armed_at = _guard["armed_at_ms"]
        return armed_at is not None and _now_ms() >= armed_at


def guard_try_capture() -> bool:
    """쿨다운을 통과했으면 촬영을 "예약"(카운트+마지막 시각 갱신)하고 True 반환.
    실제 이미지 저장은 호출부(main.py)가 True를 받은 뒤 수행한다."""
    with _lock:
        now = _now_ms()
        last = _guard["last_capture_ms"]
        if last is not None and now - last < GUARD_CAPTURE_COOLDOWN_MS:
            return False
        _guard["last_capture_ms"] = now
        _guard["capture_count"] += 1
        return True


def guard_request_capture() -> dict:
    """웹 "직접 촬영" 버튼 - 무장 상태·사람 감지와 무관하게 다음 프레임에서
    즉시 촬영하도록 요청한다."""
    with _lock:
        _guard["force_capture"] = True
    return {"ok": True}


def guard_register_manual_capture():
    """수동 촬영은 자동 감지 쿨다운(GUARD_CAPTURE_COOLDOWN_MS)을 무시하고 무조건
    즉시 찍혀야 한다 - 안 그러면 사람이 계속 화면 안에 있어(테스트 중 본인처럼)
    자동 촬영이 쿨다운을 계속 선점할 때 버튼을 눌러도 조용히 씹혀서 "안 되는
    것"처럼 보인다. 카운트/마지막 촬영 시각은 갱신해 이후 자동 감지 쿨다운
    계산에는 그대로 반영되게 한다(수동 찍은 직후 자동이 또 바로 찍히진 않음)."""
    with _lock:
        _guard["last_capture_ms"] = _now_ms()
        _guard["capture_count"] += 1


def guard_pop_force_capture() -> bool:
    """main.py가 매 프레임 호출 - 요청이 있었으면 True를 반환하고 플래그를 소비(리셋)한다."""
    with _lock:
        v = _guard["force_capture"]
        _guard["force_capture"] = False
        return v


def guard_snapshot() -> dict:
    with _lock:
        armed_at = _guard["armed_at_ms"]
        now = _now_ms()
        armed = armed_at is not None and now >= armed_at
        arm_remaining_ms = max(0, round(armed_at - now)) if (armed_at is not None and not armed) else 0
        return {
            "active": _session["mode"] == "guard",
            "armed": armed,
            "arm_remaining_ms": arm_remaining_ms,
            "capture_count": _guard["capture_count"],
            "last_capture_ms": _guard["last_capture_ms"],
        }


def session_start(target_reps: int = None) -> dict:
    with _lock:
        _session["session_id"] = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        _session["status"] = "running"
        _session["started_at_ms"] = _now_ms()
        _session["paused_elapsed_ms"] = 0.0
        _session["pause_started_ms"] = None
        if target_reps is not None:
            _session["target_reps"] = max(1, int(target_reps))
        return {"ok": True, "session": dict(_session)}


def session_pause() -> dict:
    with _lock:
        if _session["status"] != "running":
            return {"ok": False, "error": "not_running"}
        _session["status"] = "paused"
        _session["pause_started_ms"] = _now_ms()
        return {"ok": True, "session": dict(_session)}


def session_resume() -> dict:
    with _lock:
        if _session["status"] != "paused":
            return {"ok": False, "error": "not_paused"}
        if _session["pause_started_ms"] is not None:
            _session["paused_elapsed_ms"] += _now_ms() - _session["pause_started_ms"]
            _session["pause_started_ms"] = None
        _session["status"] = "running"
        return {"ok": True, "session": dict(_session)}


def session_reset() -> dict:
    """세션 상태만 지운다. 횟수는 Workout.request_reset()이 메인 루프에서 지운다."""
    with _lock:
        _session["status"] = "idle"
        _session["started_at_ms"] = None
        _session["paused_elapsed_ms"] = 0.0
        _session["pause_started_ms"] = None
        _session["last_finished"] = None
    return {"ok": True}


def session_finish(snaps=None, avg_fps=None) -> dict:
    """snaps = {"squat": snapshot, "overhead": ..., "lateral": ...} (일부 None 허용)."""
    snaps = snaps or {}
    with _lock:
        if _session["started_at_ms"] is None:
            return {"ok": False, "error": "no_active_session"}
        elapsed_ms = _now_ms() - _session["started_at_ms"] - _session["paused_elapsed_ms"]
        if _session["status"] == "paused" and _session["pause_started_ms"] is not None:
            elapsed_ms -= (_now_ms() - _session["pause_started_ms"])
        summary = {
            "session_id": _session["session_id"],
            "mode": _session["mode"],
            "elapsed_ms": max(0, round(elapsed_ms)),
            "reps": {k: (v or {}).get("reps", 0) for k, v in snaps.items()},
            "best_deg": {k: (v or {}).get("deepest_overall_deg") for k, v in snaps.items()},
            "avg_fps": avg_fps,
            "finished_at_ms": int(_now_ms()),
        }
        _session["status"] = "finished"
        _session["last_finished"] = summary
        return {"ok": True, "summary": summary}


def session_elapsed_ms() -> float:
    with _lock:
        if _session["started_at_ms"] is None:
            return 0.0
        elapsed = _now_ms() - _session["started_at_ms"] - _session["paused_elapsed_ms"]
        if _session["status"] == "paused" and _session["pause_started_ms"] is not None:
            elapsed -= (_now_ms() - _session["pause_started_ms"])
        return max(0.0, elapsed)


def session_snapshot() -> dict:
    with _lock:
        s = dict(_session)
    s["elapsed_ms"] = round(session_elapsed_ms())
    return s
