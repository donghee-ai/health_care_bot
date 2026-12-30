"""사람 확인 + 횟수 세기 + 초기화를 한곳에서 처리한다. main.py, 재생 시험, 목업이 같이 쓴다.

기준의 근거와 한계: docs/04_algorithm_exercise.md 3-3절.
"""
import threading
from collections import deque
from dataclasses import dataclass, field

from angles import SquatDepth


@dataclass
class PersonGate:
    """person_score(0~1) 시계열 -> 지금 사람이 있는가.

    들어올 때는 엄격하게(sure가 여러 번), 확인한 뒤에는 느슨하게(weak만 보여도) 본다.
    카메라 추적 상태는 쓰지 않으므로 자동 추적을 꺼도 똑같이 동작한다."""
    sure: float = 0.55              # 확실한 사람 (PTZ의 acquire_score와 같은 값)
    weak: float = 0.35              # 확인된 사람을 유지하는 점수
    sure_frames: int = 4            # sure_window_ms 안에 sure가 이만큼 있어야 확인
    sure_window_ms: float = 800.0
    count_gap_ms: float = 500.0     # weak도 안 되는 상태가 이만큼 이어지면 각도를 세지 않음
    hold_ms: float = 1500.0         # weak도 안 되는 상태가 이만큼 이어지면 사람 없음
    weak_max_ms: float = 10000.0    # 확실한 모습 없이 weak로만 버틸 수 있는 시간 (빈 의자 대비)

    present: bool = False
    seen: bool = False              # 이번 프레임이 weak 이상
    score: float = 0.0
    _sure_at: deque = field(default_factory=deque, repr=False)
    _last_seen_ms: float = 0.0
    _last_sure_ms: float = 0.0

    def update(self, score, now_ms: float) -> bool:
        self.score = float(score or 0.0)
        self.seen = self.score >= self.weak
        if self.score >= self.sure:
            self._sure_at.append(now_ms)
        while self._sure_at and now_ms - self._sure_at[0] > self.sure_window_ms:
            self._sure_at.popleft()
        if self.seen:
            # 이미 hold가 지났으면 약한 점수로 되살리지 않는다
            if self.present and now_ms - self._last_seen_ms > self.hold_ms:
                self.present = False
            self._last_seen_ms = now_ms
        if len(self._sure_at) >= self.sure_frames:
            self.present, self._last_sure_ms = True, now_ms
        elif self.present and (now_ms - self._last_seen_ms > self.hold_ms
                               or now_ms - self._last_sure_ms > self.weak_max_ms):
            self.present = False
        return self.present

    def countable(self, now_ms: float) -> bool:
        """이번 각도를 횟수에 써도 되는가. 점수가 잠깐 떨어진 것은 봐주되, 사람이 나간 직후
        빈 장면에서 튀는 각도가 유지 시간(hold_ms) 안에 1회로 세어지는 것은 막는다."""
        return self.present and now_ms - self._last_seen_ms <= self.count_gap_ms


class Workout:
    """카운터 3종과 스쿼트 몸 기준을 함께 관리한다.

    request_reset()만 다른 스레드에서 불러도 된다. 나머지는 모두 메인 루프 전용이다."""

    def __init__(self, squat, overhead, lateral, depth=None, gate=None, auto_reset_s: float = 30.0):
        self.counters = {"squat": squat, "overhead": overhead, "lateral": lateral}
        self.depth = depth or SquatDepth()
        self.gate = gate or PersonGate()
        self.auto_reset_s = auto_reset_s        # 0이면 자동 초기화 안 함
        self.absent_ms = 0.0
        self.last_reset = {"id": 0, "reason": None}
        self._last_ms = None
        self._lock = threading.Lock()
        self._requested = False

    def request_reset(self):
        with self._lock:
            self._requested = True

    def apply_reset(self):
        """요청이 있었으면 지우고 True. 카메라가 멈춘 동안에도 메인 루프가 부른다."""
        with self._lock:
            requested, self._requested = self._requested, False
        if requested:
            self._clear("button")
        return requested

    def observe(self, score, now_ms: float):
        """매 프레임 한 번, 각도 계산보다 먼저 부른다. 자동 초기화를 했으면 True."""
        # 카메라가 끊겼던 시간은 사람이 없던 시간으로 치지 않는다
        dt = 0.0 if self._last_ms is None else min(max(now_ms - self._last_ms, 0.0), 1000.0)
        self._last_ms = now_ms
        was = self.gate.present
        if self.gate.update(score, now_ms):
            self.absent_ms = 0.0
            if not was:                         # 새로 나타난 사람 - 앞사람의 몸 기준을 버린다
                self.depth.reset()
                for c in self.counters.values():
                    c.rebase()
            return False
        self.absent_ms += dt
        if self.auto_reset_s > 0 and self.absent_ms >= self.auto_reset_s * 1000.0 \
                and any(c.reps for c in self.counters.values()):
            self._clear("auto")
            return True
        return False

    @property
    def learning(self) -> bool:
        """이번 프레임으로 몸 기준을 고쳐도 되는가."""
        return self.gate.present and self.gate.seen

    def count(self, exercise: str, angle, now_ms: float):
        c = self.counters.get(exercise)
        return c.update(angle, now_ms=now_ms) if c is not None and self.gate.countable(now_ms) else None

    def _clear(self, reason: str):
        for c in self.counters.values():
            c.reset()
        self.depth.reset()
        self.last_reset = {"id": self.last_reset["id"] + 1, "reason": reason}

    def snapshot(self) -> dict:
        left = None
        if self.auto_reset_s > 0 and not self.gate.present and any(c.reps for c in self.counters.values()):
            left = round(max(0.0, self.auto_reset_s - self.absent_ms / 1000.0), 1)
        return {
            **{k: c.snapshot() for k, c in self.counters.items()},
            "person": {"present": self.gate.present, "score": round(self.gate.score, 3),
                       "absent_s": round(self.absent_ms / 1000.0, 1), "auto_reset_in_s": left},
            "last_reset": self.last_reset,
        }
