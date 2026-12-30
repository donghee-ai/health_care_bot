"""Rep counter state machine - squat (엉덩이 높이 환산 각도) / overhead·lateral (어깨 올림 각도) 공통 base.

설계:
  UP (각도 > up_th) ↔ DOWN (각도 < down_th)
  UP → DOWN → UP 한 사이클 = 1 rep.

함정 방지:
  - min_dwell_ms : 상태 전환 후 최소 유지 시간 - jitter 떨림 방지
  - hysteresis   : down_th < up_th - 임계 사이 진동에서 카운트 폭발 차단
  - 연속 샘플     : 튄 값 하나로 상태가 바뀌지 않게 함
  - max_gap_ms   : 검출이 오래 끊긴 rep은 무효
  - min_rep_ms   : 사람이 할 수 없을 만큼 빨리 이어진 rep은 세지 않음

기존 pose/scripts/squat_counter.py 패턴을 재사용. 종목별 임계값만 다름.
"""
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional, Tuple


@dataclass
class RepCounter:
    """일반화된 rep 카운터 - 각도 시계열 → rep 사이클 검출."""
    down_th: float
    up_th: float
    name: str = "rep"
    min_dwell_ms: float = 200.0
    down_samples: int = 3        # 임계 아래가 이만큼 연속돼야 DOWN (튄 값 1개 차단)
    up_samples: int = 2          # 임계 위가 이만큼 연속돼야 UP
    max_gap_ms: float = 1000.0   # 검출이 이보다 오래 끊기면 진행 중인 rep 무효
    min_rep_ms: float = 800.0    # 직전에 센 rep과 이보다 가까우면 세지 않음
    need_up_first: bool = False  # 시작 자세(UP)를 확인한 뒤에만 센다 (스쿼트)

    # 선 자세 자동 보정 (스쿼트): 카메라 높이·거리에 따라 선 자세가 130도로도 160도로도
    # 읽히므로, 최근 선 자세(base) 대비 얼마나 내려갔는지로 센다
    adaptive: bool = False
    drop_down: float = 30.0      # base보다 이만큼 내려가면 앉음 (down_th보다는 낮아야 함)
    drop_up: float = 15.0        # base에서 이 안쪽으로 돌아오면 일어섬
    base_window_ms: float = 8000.0
    max_down_ms: float = 8000.0  # 이보다 오래 앉아 있으면 의자에 앉은 것 - 세지 않음

    _hist: object = field(default_factory=deque, repr=False)
    _base: Optional[float] = None
    _seated_ms: Optional[float] = None
    _run: int = 0
    _armed: bool = False
    _last_valid_ms: Optional[float] = None
    _last_rep_ms: Optional[float] = None
    n_aborted: int = 0
    n_too_fast: int = 0

    state: str = "UP"
    reps: int = 0
    last_transition_ms: float = 0.0
    min_angle_in_down: Optional[float] = None
    deepest_overall: Optional[float] = None
    last_rep_min_angle: Optional[float] = None

    def update(self, angle_deg: Optional[float], now_ms: Optional[float] = None
               ) -> Optional[Tuple[str, int, float]]:
        """각도 1샘플 → 상태 갱신. rep 완료 시 ('REP', total, bottom_min_angle)."""
        if angle_deg is None:
            return None
        if now_ms is None:
            now_ms = time.perf_counter() * 1000.0

        if self._last_valid_ms is not None and now_ms - self._last_valid_ms > self.max_gap_ms:
            if self.state == "DOWN":
                self.n_aborted += 1
            self.state, self._run, self._armed = "UP", 0, False
            self.min_angle_in_down = self._seated_ms = None
        self._last_valid_ms = now_ms

        down_th, up_th = self._thresholds(angle_deg, now_ms)
        if self.adaptive and self.state == "DOWN" and \
                now_ms - self.last_transition_ms > self.max_down_ms:
            self.state, self._run, self._armed = "UP", 0, False
            self.min_angle_in_down = None
            self.n_aborted += 1
            self._seated_ms = now_ms
        if self._seated_ms is not None and (
                angle_deg > up_th or now_ms - self._seated_ms > 60000.0):
            self._seated_ms = None       # 다시 섰다 (또는 카메라가 바뀐 것으로 보고 재보정)
        if self._seated_ms is not None:
            return None

        if self.state == "UP":
            if angle_deg > up_th:
                self._armed = True
            ok = angle_deg < down_th and (self._armed or not self.need_up_first)
            self._run = self._run + 1 if ok else 0
            if self._run >= self.down_samples and (now_ms - self.last_transition_ms) >= self.min_dwell_ms:
                self.state, self._run = "DOWN", 0
                self.last_transition_ms = now_ms
                self.min_angle_in_down = angle_deg
            return None

        # DOWN
        if self.min_angle_in_down is None or angle_deg < self.min_angle_in_down:
            self.min_angle_in_down = angle_deg
            if self.deepest_overall is None or angle_deg < self.deepest_overall:
                self.deepest_overall = angle_deg

        self._run = self._run + 1 if angle_deg > up_th else 0
        if self._run >= self.up_samples and (now_ms - self.last_transition_ms) >= self.min_dwell_ms:
            self.state, self._run = "UP", 0
            self.last_transition_ms = now_ms
            if self._last_rep_ms is not None and now_ms - self._last_rep_ms < self.min_rep_ms:
                self.n_too_fast += 1
                self.min_angle_in_down = None
                return None
            self._last_rep_ms = now_ms
            self.reps += 1
            self.last_rep_min_angle = self.min_angle_in_down
            min_now = self.min_angle_in_down if self.min_angle_in_down is not None else angle_deg
            self.min_angle_in_down = None
            return ("REP", self.reps, min_now)
        return None

    def _thresholds(self, angle_deg, now_ms):
        if not self.adaptive:
            return self.down_th, self.up_th
        h = self._hist
        if self.state == "UP" and self._seated_ms is None:   # 앉아 있는 동안의 값은 기준에 넣지 않는다
            h.append((now_ms, angle_deg))
        while h and self._seated_ms is None and now_ms - h[0][0] > self.base_window_ms:
            h.popleft()
        if len(h) >= 5:
            v = sorted(a for _, a in h)
            self._base = max(115.0, v[int(len(v) * 0.7)])
        if self._base is None:
            return -1.0, 999.0           # 선 자세를 아직 모름
        up = self._base - self.drop_up
        if self.state == "DOWN" and self.min_angle_in_down is not None:
            # 다 펴지 않고 바로 다음 회로 가도, 내려간 깊이의 65%를 올라오면 일어선 것
            lo = self.min_angle_in_down
            up = min(up, max(lo + 0.65 * (self._base - lo), lo + 25.0))
        return min(self.down_th, self._base - self.drop_down), up

    def rebase(self):
        """횟수는 두고, 진행 중이던 rep과 선 자세 기준만 버린다 (사람이 새로 나타났을 때)."""
        self._hist.clear()
        self._base = self._seated_ms = self._last_valid_ms = self._last_rep_ms = None
        self.state = "UP"
        self._run, self._armed = 0, False
        self.last_transition_ms = 0.0
        self.min_angle_in_down = None

    def reset(self):
        self.rebase()
        self.reps = self.n_aborted = self.n_too_fast = 0
        self.deepest_overall = None
        self.last_rep_min_angle = None

    def snapshot(self) -> dict:
        return {
            "name": self.name,
            "state": self.state,
            "reps": self.reps,
            "aborted": self.n_aborted,
            "too_fast": self.n_too_fast,
            "stand_deg": round(self._base, 1) if self._base is not None else None,
            "deepest_overall_deg": round(self.deepest_overall, 1) if self.deepest_overall is not None else None,
            "last_rep_min_deg": round(self.last_rep_min_angle, 1) if self.last_rep_min_angle is not None else None,
            "current_down_min_deg": round(self.min_angle_in_down, 1) if self.min_angle_in_down is not None else None,
            "thresholds_deg": {"down": self.down_th, "up": self.up_th},
        }


def SquatCounter(down_th: float = 110.0, up_th: float = 140.0,
                 min_dwell_ms: float = 200.0) -> RepCounter:
    """엉덩이 높이에서 환산한 무릎 각도(angles.SquatDepth) 기반.
    down<110 → 앉음, up>140 → 일어섬. 무릎 손상 방지 위해 ATG(<75)는 카운트로만."""
    return RepCounter(down_th=down_th, up_th=up_th, name="squat", min_dwell_ms=min_dwell_ms,
                      need_up_first=True, adaptive=True, down_samples=2, min_rep_ms=1000.0)


def OverheadPressCounter(down_th: float = 60.0, up_th: float = 140.0,
                         min_dwell_ms: float = 200.0) -> RepCounter:
    """어깨 올림 각도 elbow-shoulder-hip 기반 (팔 위로 / 숄더프레스).
    down<60 → 팔 내림(휴식), up>140 → 머리 위로 편 상태. 정면에서 강건 —
    (제거된) 푸시업과 달리 팔이 이미지 평면 안(수직)에서 움직여 각도가 안 뭉개진다."""
    return RepCounter(down_th=down_th, up_th=up_th, name="overhead", min_dwell_ms=min_dwell_ms)


def LateralRaiseCounter(down_th: float = 35.0, up_th: float = 80.0,
                        min_dwell_ms: float = 200.0) -> RepCounter:
    """어깨 올림 각도 elbow-shoulder-hip 기반 (사이드 레터럴 레이즈).
    down<35 → 팔 내림, up>80 → 어깨 높이로 옆으로 든 상태. 팔이 완전한 정면
    평면(옆으로)에서 움직여 2D 포즈 오차가 가장 적은 종목."""
    return RepCounter(down_th=down_th, up_th=up_th, name="lateral", min_dwell_ms=min_dwell_ms,
                      up_samples=3)
