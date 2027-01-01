"""PTZ 추적 컨트롤러 - ST3215 시리얼 버스 서보 직접 구동 (MCU 경유 아님).

추적 로직 (v3, 상세: docs/03_algorithm_ptz_tracking.md):
  - 방위각: 프레임을 찍은 시각의 서보 실제 각도 + 화면 오차로 사람의 방향을 구하고,
    alpha-beta 필터로 방향과 속도를 추정해 연속으로 따라간다.
  - 채택: 확실한 사람은 바로 추적하고, 추적 중에는 점수가 떨어져도 근처면 유지한다.
    애매하면 버리지 않고 카메라만 멈춘다.
  - yaw는 5도 벗어나면 시작해 1.5도 안쪽에서 멈추고, pitch는 데드존 기반이다.
  - sector_side·track_scale·both_knee_scale 등 v2 파라미터는 추적에 쓰이지 않는다.

안전:
  - 모든 서보 명령은 소프트리밋으로 클램프 (yaw 중앙±90, pitch 중앙±30 - 실측값).
  - 안전속도(≈569 tick/s = 20ms/° 등가) 고정 - 손가락 끼임 방지.
  - torque는 항상 "현재 위치로 goal 동기화 → ON" 순서로 켬 (켜지는 순간 점프 방지).
  - 시작 시 중앙으로 정렬 후 추적 시작.

시리얼 미지정/열기 실패/서보 무응답이면 disabled 모드 - 추적 상태 계산만 하고
서보 명령은 안 보냄 (웹 UI는 그대로 동작).
"""
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from pose_utils import (
    knee_center_normalized, hip_center_normalized, person_center_normalized,
    shoulder_center_normalized, person_score,
)

try:
    import st3215_bus as bus
except Exception:  # pyserial 부재 등
    bus = None


class TrackState(Enum):
    IN_FRAME = "in_frame"      # 목표가 존 안 (또는 잠금) - 명령 없음
    EDGE = "edge"              # 존 밖 - 추적 중
    LOST = "lost"              # 미검출 grace 통과


@dataclass
class PTZController:
    # 연결
    serial_port: Optional[str] = None
    baudrate: int = 1_000_000            # ST3215 버스 기본 baud
    yaw_id: int = 1
    pitch_id: int = 2

    # 각도 컨벤션 (tick 2047 캘리브레이션 = 180°), 실측 가동범위
    yaw_center: float = 180.0
    yaw_min: float = 90.0
    yaw_max: float = 270.0
    pitch_center: float = 180.0
    pitch_min: float = 150.0
    pitch_max: float = 210.0

    # 추적 파라미터
    conf_th: float = 0.3
    sector_side: float = 1.0 / 6.0       # 좌우 섹터 각 1/6 → 중앙 4/6 밴드
    # pitch는 무릎 높이를 쫓지 않는다: 스쿼트 중 무릎이 상하로 크게 움직이므로
    # 좁은 데드존이면 카메라가 매 rep마다 끄덕인다. 기준점을 하단쪽(0.62)에 두고
    # 데드존을 넓게 잡아 "큰 프레이밍 오차"만 교정한다.
    pitch_deadzone: float = 0.20
    pitch_target_y: float = 0.62         # pitch 세로 기준점 (무릎이 화면 하단 1/3쯤)
    # 상체 모드(숄더프레스/레터럴): 무릎 대신 어깨를 추적하고, 어깨를 화면
    # 하단쪽(pitch_target_y_upper)에 둬 머리 위로 든 팔이 프레임 밖으로 잘리지
    # 않게 한다. 어깨는 상하로 거의 안 흔들리므로 데드존은 좁게. main.py가
    # set_track_mode()로 운동 종목에 맞춰 넘긴다.
    pitch_target_y_upper: float = 0.64
    pitch_deadzone_upper: float = 0.15
    # 경비 모드: 운동이 아니라 사람 전신을 화면 중앙 부근에 두는 게 목적이라
    # 무릎/어깨 우선순위 없이 person_center_normalized(어깨+엉덩이 평균)를 바로 쓴다.
    pitch_target_y_guard: float = 0.50
    pitch_deadzone_guard: float = 0.20
    guard_home_after_s: float = 10.0     # 경비 모드에서 이 시간 이상 미검출이면 홈(중앙)으로 복귀
    track_mode: str = "lower"            # "lower"(스쿼트: 무릎) | "upper"(상체: 어깨) | "guard"(전신)
    reengage: float = 0.18
    yaw_reengage_hyst: float = 0.05
    lock_frames: int = 10
    smooth_alpha: float = 0.4
    # 추적 속도는 deg/s로 직접 표현한다 (프레임 수와 무관).
    # 원래는 "프레임당 도수"(gain=8.0, max_step=4.0 deg/frame)였는데, 이 값이
    # 개발 PC(~29 FPS) 기준이라 11 FPS인 UNO Q에서는 각속도가 1/2.6로 떨어져
    # 서보가 22ms 움직이고 228ms 멈추는 "톡톡" 끊김이 생겼다. 아래 값은 기존
    # 튜닝에 29를 곱해 환산한 것이라 PC 동작은 그대로 유지된다.
    gain_deg_per_s: float = 232.0        # 정규화 오차 1.0당 각속도 (8.0 x 29)
    max_deg_per_s: float = 116.0         # 오차가 커도 이 이상은 안 돈다 (4.0 x 29)
    track_scale: float = 0.5             # 추적 속도 1/2
    both_knee_scale: float = 0.5         # 양 무릎 보이면 추가 1/2 (총 1/4)
    # -> 양 무릎이 보일 때 실제 상한은 116 x 0.5 x 0.5 = 29 deg/s
    max_dt_s: float = 0.15               # dt 상한 - LOST 복귀 직후 튀는 것 방지
    yaw_sign: int = 1
    pitch_sign: int = -1  # 2026-08-07 재조립 이후 확정값 (실측 확인됨) - 재조립 전엔 1
    frame_out_grace: int = 15            # 미검출 N프레임 후 LOST
    # 추적 손실 복구 사다리 (yaw 전용, pitch는 그대로 둔다)
    #   관성 -> 그 자리 대기 -> 관성 이전으로 복귀 후 대기 -> 중앙 복귀 후 정지
    # 어느 단계든 재검출되면 즉시 취소하고 정상 추적으로 돌아간다.
    # 관성 방향/속도는 "마지막 yaw 각속도"를 쓴다. 사람이 중앙에 가만히 있어
    # 카메라가 안 움직이던 중이면 속도가 0이라 관성이 아예 안 걸린다 —
    # 검출만 깜빡인 경우의 헛발질이 이 규칙으로 자연히 걸러진다.
    coast_start_misses: int = 3          # 단발 깜빡임 무시 - 연속 N프레임부터 관성
    # 관성 지속 "프레임 수" — 시간이 아니라 프레임이므로 FPS가 다르면 지속 시간과
    # 이동 거리가 달라진다 (11 FPS에서 15프레임 = 1.36초, 29 FPS면 0.52초).
    # 알려진 한계로 남겨둔 부분. 상세: docs/history/2026-07-19_02
    coast_frames: int = 15               # 11 FPS 기준 약 1.36초
    # 프레임당 속도 감쇠. 1.0이면 감쇠 없이 등속으로 끝까지 돌다 딱 멈춘다.
    # 관성 이동 "거리"를 결정하는 지배적 인자 (coast_frames는 거의 영향 없음):
    #   0.8 -> 27도, 0.9 -> 44도, 1.0 -> 84도  (15프레임, 11 FPS 기준)
    coast_decay: float = 0.9
    coast_hold_s: float = 1.0            # 관성 끝 지점에서 대기
    return_hold_s: float = 2.0           # 관성 이전 위치에서 대기
    # 화면 내 이동량(정규화 0~1)을 각도로 환산하는 계수 = 카메라 수평 화각.
    # 정확한 값을 모르면 대략 60도로 두고 실측으로 보정한다 (카메라를 알려진
    # 각도만큼 돌려놓고 피사체가 화면에서 몇 % 밀리는지 재면 나온다).
    coast_fov_deg: float = 60.0
    # 서보(50 deg/s)가 목표각이 미는 속도(최대 29 deg/s)보다 1.7배 빠르다.
    # 250ms 주기로 던지면 서보가 먼저 도착해 주기의 40~70%를 멈춰 있어서
    # "톡톡" 끊겨 보인다. 프레임 간격(11 FPS = 91ms)보다 짧게 줘서 사실상
    # 매 프레임 갱신되게 한다. 1Mbaud에 명령 15바이트라 버스 부하는 무시 가능.
    command_cooldown_ms: float = 80.0
    servo_speed: int = 569               # 안전속도
    servo_acc: int = 20

    # --- v3 연속 추적 ---
    vfov_deg: float = 46.0               # 수직 화각 (수평 60도, 4:3 기준 추정)
    camera_latency_ms: float = 40.0      # 셔터 -> 프레임 수신 추정 지연
    ab_alpha: float = 0.6                # 방위각 추정 반응성
    ab_beta: float = 0.2                 # 속도 추정 반응성
    lead_s: float = 0.10                 # 서보가 따라붙는 시간만큼 앞을 겨냥
    yaw_gain: float = 0.8
    yaw_start_deg: float = 5.0           # 이만큼 벗어나면 움직이기 시작 (화면 폭의 약 8%)
    yaw_settle_deg: float = 1.5          # 여기까지 가운데로 맞춘 뒤 멈춤
    pitch_gain: float = 0.5
    pitch_max_deg_per_s: float = 30.0
    hip_target_y: float = 0.40           # 무릎이 안 보일 때 엉덩이가 있어야 할 높이
    shoulder_target_y: float = 0.20      # 엉덩이도 안 보일 때 어깨 높이
    acquire_score: float = 0.55          # 새 대상을 바로 사람으로 인정하는 점수
    gate_deg: float = 25.0               # 약한 검출이 한 번에 이보다 멀리 튀면 무시
    weak_hold_s: float = 1.5             # 약하고 안 움직이는 검출이 이만큼 이어지면 정지
    weak_move_deg: float = 6.0           # 약해도 이만큼 움직이면 사람으로 인정

    ambiguous_max_s: float = 20.0        # 놓친 뒤 애매한 대상을 멈춰서 지켜보는 최대 시간

    # 둘러보기: 사람을 놓치고 중앙으로 돌아온 뒤에도 안 보이면 좌우를 한 번 천천히 훑는다.
    # 기다리는 시간은 동희 결정(2027-01-01). 운동 중 가장 길게 놓친 때가 약 5초(종목 변경)였다.
    search_after_s: float = 10.0         # 아무도 안 보인 시간. 0이면 둘러보지 않는다
    search_span_deg: float = 60.0        # 중앙에서 좌우로 이만큼
    search_deg_per_s: float = 20.0
    search_rearm_frames: int = 5         # 확실한 사람을 이만큼 봐야 다음에 또 둘러본다

    # 내부 상태
    _bus_lock: object = field(default_factory=threading.Lock, init=False, repr=False)
    _gone_s: float = field(default=0.0, init=False)
    _search_path: list = field(default_factory=list, init=False)
    _search_armed: bool = field(default=False, init=False)     # 사람을 본 적이 있어야 '놓친' 것이다
    _strong_frames: int = field(default=0, init=False)
    _ambiguous_s: float = field(default=0.0, init=False)
    _hist: object = field(default_factory=lambda: deque(maxlen=30), init=False, repr=False)
    _sent: list = field(default_factory=lambda: [180.0, 180.0], init=False)
    _tracking: bool = field(default=False, init=False)
    _bearing: float = field(default=180.0, init=False)
    _bvel: float = field(default=0.0, init=False)
    _yaw_moving: bool = field(default=False, init=False)
    _pitch_moving: bool = field(default=False, init=False)
    _weak_since_ms: Optional[float] = field(default=None, init=False)
    _weak_ref: float = field(default=0.0, init=False)
    _weak_path: list = field(default_factory=list, init=False)
    person_score: float = field(default=0.0, init=False)
    n_read_errors: int = field(default=0, init=False)
    _ser: Optional[object] = field(default=None, init=False, repr=False)
    _last_cmd_ms: float = field(default=0.0, init=False)
    _last_update_ms: Optional[float] = field(default=None, init=False)
    _last_yaw_vel: float = field(default=0.0, init=False)      # 마지막 yaw 각속도 (deg/s, 부호 포함)
    _prev_smooth_x: Optional[float] = field(default=None, init=False)
    _last_subject_vel: float = field(default=0.0, init=False)  # 화면 내 피사체 속도 (정규화 x/초)
    _recover_stage: str = field(default="none", init=False)    # none|coast|hold|returned|centered|search
    _coast_vel: float = field(default=0.0, init=False)
    _coast_left: int = field(default=0, init=False)
    _pre_coast_pan: Optional[float] = field(default=None, init=False)
    _stage_since_ms: float = field(default=0.0, init=False)
    _miss_frames: int = field(default=0, init=False)
    _smooth_x: Optional[float] = field(default=None, init=False)
    _smooth_y: Optional[float] = field(default=None, init=False)
    _centered: int = field(default=0, init=False)
    _guard_lost_since_ms: Optional[float] = field(default=None, init=False)   # 경비 모드 - 미검출 시작 시각
    _guard_at_home: bool = field(default=True, init=False)                   # 경비 모드 - 이미 홈으로 보냈는지
    locked: bool = field(default=False, init=False)
    state: TrackState = field(default=TrackState.IN_FRAME, init=False)
    n_pan_cmds: int = field(default=0, init=False)
    n_tilt_cmds: int = field(default=0, init=False)
    enabled: bool = field(default=False, init=False)
    auto_track_enabled: bool = field(default=True, init=False)
    pan_deg: float = field(default=180.0, init=False)   # yaw 절대각 (중앙 180)
    tilt_deg: float = field(default=180.0, init=False)  # pitch 절대각 (중앙 180)

    # ---------- 연결 / 종료 ----------

    def open(self) -> bool:
        """서보 버스 연결 + torque 안전 ON + 중앙 정렬. 실패 시 disabled 모드."""
        self.pan_deg, self.tilt_deg = self.yaw_center, self.pitch_center
        if not self.serial_port:
            print("[ptz] serial_port 미지정 - disabled (추적 계산만)")
            return False
        if bus is None:
            print("[ptz] st3215_bus 사용 불가(pyserial?) - disabled")
            return False
        try:
            self._ser = bus.serial.Serial(self.serial_port, self.baudrate, timeout=0.3)
        except Exception as e:
            print(f"[ptz] 포트 열기 실패 ({e}) - disabled")
            self._ser = None
            return False
        # 서보 응답 확인 - 전원/배선 문제면 여기서 걸러 disabled 로 떨어뜨림
        try:
            bus.ping(self._ser, self.yaw_id)
            bus.ping(self._ser, self.pitch_id)
        except Exception as e:
            print(f"[ptz] 서보 무응답 ({e}) - 서보 전원/버스 케이블 확인. disabled")
            self.close()
            return False

        self.enabled = True
        cur_y = self._torque_on_safe(self.yaw_id)
        cur_p = self._torque_on_safe(self.pitch_id)
        self._write(self.yaw_id, self.yaw_center)
        self._write(self.pitch_id, self.pitch_center)
        deg_per_s = self.servo_speed / bus.TICKS_PER_DEG
        settle = min(3.0, max(abs(cur_y - self.yaw_center),
                              abs(cur_p - self.pitch_center)) / max(deg_per_s, 1e-6) + 0.4)
        time.sleep(settle)
        self.pan_deg, self.tilt_deg = self.yaw_center, self.pitch_center
        print(f"[ptz] 버스 연결 {self.serial_port} @ {self.baudrate}, "
              f"중앙({self.yaw_center:.0f}/{self.pitch_center:.0f}) 정렬 후 시작")
        return True

    def close(self):
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
            self._ser = None
        self.enabled = False

    # ---------- 저수준 서보 ----------

    def _torque_on_safe(self, servo_id: int) -> float:
        """현재 위치로 goal 동기화 후 torque ON - 켜지는 순간 점프 방지."""
        cur = bus.read_position_deg(self._ser, servo_id)
        bus.write_pos_ex(self._ser, servo_id, cur, speed=self.servo_speed, acc=self.servo_acc)
        bus.write_byte(self._ser, servo_id, bus.ADDR_TORQUE_ENABLE, 1)
        return cur

    def _write(self, servo_id: int, deg: float) -> bool:
        if not self.enabled or self._ser is None:
            return False
        try:
            # 웹 요청 스레드와 메인 루프가 같은 선을 쓴다. 명령과 응답이 섞이지 않게 한 번에 하나만
            with self._bus_lock:
                bus.write_pos_ex(self._ser, servo_id, deg, speed=self.servo_speed, acc=self.servo_acc)
            self._sent[0 if servo_id == self.yaw_id else 1] = deg
            return True
        except Exception as e:
            print(f"[ptz] 서보 쓰기 오류: {e}")
            return False

    @staticmethod
    def _clamp(v, lo, hi):
        return max(lo, min(hi, v))

    # ---------- 수동 조작 (웹 /api/ptz) ----------

    def set_auto_track(self, enabled: bool):
        self.auto_track_enabled = bool(enabled)
        if not self.auto_track_enabled:
            self._stop_search()

    def _stop_search(self):
        """직접 조작이나 모드 변경이 들어오면 둘러보기를 그만둔다. 다시 시작하지 않는다."""
        self._gone_s, self._search_armed = 0.0, False
        if self._recover_stage == "search":
            self._recover_stage = "centered"

    def set_track_mode(self, exercise_or_mode: str):
        """운동 종목(또는 'guard')에 맞춰 추적 타깃/프레이밍 전환.
        overhead/lateral(또는 'upper') → 상체(어깨 중점), guard → 전신(사람 중심),
        그 외 → 하체(무릎 중점).

        모드가 실제로 바뀌는 순간에는 잠금을 강제로 푼다. 안 그러면 스쿼트에서
        무릎을 잠그고 정지해 있던 카메라가 상체 모드로 바뀐 뒤에도 새 타깃(어깨)과의
        오차가 reengage 히스테리시스를 못 넘으면 계속 잠긴 채 안 움직인다 - 무릎/어깨
        기본 타깃 y가 프레임상 비슷하게 잡히도록 설계돼 있어 이 케이스가 흔하다.

        guard로 "진입"하는 순간에는 추가로 즉시 홈(중앙)으로 정렬한다 - 경비 모드는
        기본적으로 홈 자세를 유지하다가 사람이 나타나면 추적하는 것이라, 직전
        운동 모드에서 어디를 보고 있었든 상관없이 항상 같은 자세로 시작해야 한다."""
        new_mode = "guard" if exercise_or_mode == "guard" else (
            "upper" if exercise_or_mode in ("upper", "overhead", "lateral") else "lower")
        if new_mode != self.track_mode:
            self.track_mode = new_mode
            self.locked = False
            self._centered = 0
            if new_mode == "guard":
                self._stop_search()
                self.center()
                self._guard_lost_since_ms = None
                self._guard_at_home = True

    def manual_pan(self, delta_deg: float):
        """운영자 직접 조작 - cooldown 무관 즉시, 소프트리밋 클램프."""
        delta_deg = self._clamp(float(delta_deg), -10.0, 10.0)
        self.pan_deg = self._clamp(self.pan_deg + self.yaw_sign * delta_deg, self.yaw_min, self.yaw_max)
        self._write(self.yaw_id, self.pan_deg)
        self.n_pan_cmds += 1
        self._last_cmd_ms = time.perf_counter() * 1000.0
        self.locked = False
        self._centered = 0

    def manual_tilt(self, delta_deg: float):
        delta_deg = self._clamp(float(delta_deg), -10.0, 10.0)
        self.tilt_deg = self._clamp(self.tilt_deg + self.pitch_sign * delta_deg, self.pitch_min, self.pitch_max)
        self._write(self.pitch_id, self.tilt_deg)
        self.n_tilt_cmds += 1
        self._last_cmd_ms = time.perf_counter() * 1000.0
        self.locked = False
        self._centered = 0

    def center(self):
        self.pan_deg, self.tilt_deg = self.yaw_center, self.pitch_center
        self._write(self.yaw_id, self.pan_deg)
        self._write(self.pitch_id, self.tilt_deg)
        self.locked = False
        self._centered = 0

    def manual_center(self):
        self._stop_search()
        self.center()

    # ---------- 추적 ----------

    def _target(self, kp, frame_h, frame_w):
        """추적 목표점.
        guard(경비): 사람 전신 중심(어깨+엉덩이 평균) - 무릎/어깨 우선순위 없음.
        lower(스쿼트): 두 무릎 중점 → 엉덩이 → 몸통.
        upper(상체): 두 어깨 중점 → 엉덩이 → 몸통 (머리 위 팔을 위해 상체 추적)."""
        if self.track_mode == "guard":
            return person_center_normalized(kp, frame_h, frame_w, self.conf_th)
        if self.track_mode == "upper":
            tx, ty = shoulder_center_normalized(kp, frame_h, frame_w, self.conf_th)
        else:
            tx, ty = knee_center_normalized(kp, frame_h, frame_w, self.conf_th, require_both=True)
        if tx is None:
            tx, ty = hip_center_normalized(kp, frame_h, frame_w, self.conf_th)
        if tx is None:
            tx, ty = person_center_normalized(kp, frame_h, frame_w, self.conf_th)
        return tx, ty

    # ---------- 추적 손실 복구 (yaw 전용) ----------

    def _emit_yaw(self, now_ms: float, tag: str, force: bool = False) -> Optional[str]:
        """복구 동작의 yaw 목표를 서보에 반영. force면 쿨다운 무시(1회성 이동)."""
        if not force and now_ms - self._last_cmd_ms < self.command_cooldown_ms:
            return None
        if self._write(self.yaw_id, self.pan_deg):
            self.n_pan_cmds += 1
        self._last_cmd_ms = now_ms
        return f"{tag} {self.pan_deg:.1f}"

    def _reset_recovery(self):
        """재검출 시 복구 사다리를 통째로 취소하고 정상 추적으로 되돌린다."""
        self._recover_stage = "none"
        self._coast_vel = 0.0
        self._coast_left = 0
        self._pre_coast_pan = None

    def _recover_yaw(self, now_ms: float, dt_s: float) -> Optional[str]:
        """미검출 구간에서만 호출. 사다리를 한 단계씩 진행한다.
        coast -> hold -> returned -> centered 순이며, 각 단계는 재검출되면
        _reset_recovery()로 즉시 취소된다."""
        if self._miss_frames < self.coast_start_misses:
            return None                  # 단발 깜빡임 - 아직 아무것도 안 함

        if self._recover_stage == "none":
            self._pre_coast_pan = self.pan_deg
            # 사람의 실제 각속도 = 카메라가 이미 돌던 속도 + 화면에 남은 이동량.
            # 둘 중 하나만 보면 놓친다: 중앙에서 빠르게 이탈하면 카메라는 안
            # 움직였고(전자 0), 카메라가 잘 따라가던 중이면 화면 속 사람은
            # 거의 정지해 보인다(후자 0). 제자리 손실은 둘 다 0이라 관성이
            # 안 걸리고, 이게 헛발질을 막는 성질이다.
            self._coast_vel = self._clamp(
                self._last_yaw_vel + self.yaw_sign * self._last_subject_vel * self.coast_fov_deg,
                -self.max_deg_per_s, self.max_deg_per_s)
            self._last_yaw_vel = 0.0     # 관성은 한 번 놓칠 때 한 번만
            self._coast_left = self.coast_frames if abs(self._coast_vel) > 1.0 else 0
            # 정지 중 손실(각속도 0)이면 관성을 건너뛰고 바로 대기 단계로
            self._recover_stage = "coast" if self._coast_left > 0 else "hold"
            self._stage_since_ms = now_ms

        if self._recover_stage == "coast":
            self.pan_deg = self._clamp(self.pan_deg + self._coast_vel * dt_s,
                                       self.yaw_min, self.yaw_max)
            self._coast_vel *= self.coast_decay
            self._coast_left -= 1
            if self._coast_left <= 0:
                self._recover_stage = "hold"
                self._stage_since_ms = now_ms
            return self._emit_yaw(now_ms, "COAST")

        if self._recover_stage == "hold":
            if now_ms - self._stage_since_ms < self.coast_hold_s * 1000.0:
                return None
            if self._pre_coast_pan is not None:
                self.pan_deg = self._clamp(self._pre_coast_pan, self.yaw_min, self.yaw_max)
            self._recover_stage = "returned"
            self._stage_since_ms = now_ms
            return self._emit_yaw(now_ms, "BACK", force=True)

        if self._recover_stage == "returned":
            if now_ms - self._stage_since_ms < self.return_hold_s * 1000.0:
                return None
            self.pan_deg = self.yaw_center
            # 위아래도 같이 복귀 - 한계각에 걸린 채면 사람이 돌아와도 안 보인다
            self.tilt_deg = self.pitch_center
            if self._write(self.pitch_id, self.tilt_deg):
                self.n_tilt_cmds += 1
            self._recover_stage = "centered"
            self._stage_since_ms = now_ms
            return self._emit_yaw(now_ms, "CENTER", force=True)

        if self._recover_stage == "centered" and self._search_armed and self.search_after_s > 0 \
                and (self._gone_s >= self.search_after_s or self._ambiguous_s >= self.ambiguous_max_s):
            self._search_armed = False
            self._recover_stage = "search"
            self._search_path = [self._clamp(self.yaw_center + d, self.yaw_min, self.yaw_max)
                                 for d in (-self.search_span_deg, self.search_span_deg, 0.0)]
        if self._recover_stage == "search":
            step = self.search_deg_per_s * dt_s
            self.pan_deg += self._clamp(self._search_path[0] - self.pan_deg, -step, step)
            if abs(self._search_path[0] - self.pan_deg) < 1e-6:
                self._search_path.pop(0)
                if not self._search_path:
                    self._recover_stage = "centered"
                    return self._emit_yaw(now_ms, "SEARCH", force=True)
            return self._emit_yaw(now_ms, "SEARCH")

        return None                      # centered - 사람 찾을 때까지 그대로 대기

    def _guard_home(self, now_ms: float) -> Optional[str]:
        """경비 모드 전용 미검출 처리. 운동 모드의 yaw 관성 사다리(_recover_yaw)
        대신 훨씬 단순한 규칙을 쓴다: guard_home_after_s(기본 10초) 이상
        연속으로 사람을 못 찾으면 pan/tilt를 둘 다 한 번에 홈(중앙)으로 보내고
        멈춘다 - 관성/단계적 복귀 없이, 사람이 없으면 그냥 정위치로 돌아가
        대기하는 게 경비 카메라의 자연스러운 기본 동작이기 때문이다."""
        if self._guard_lost_since_ms is None:
            self._guard_lost_since_ms = now_ms
        if self._guard_at_home:
            return None
        if (now_ms - self._guard_lost_since_ms) / 1000.0 < self.guard_home_after_s:
            return None
        self.pan_deg, self.tilt_deg = self.yaw_center, self.pitch_center
        moved_yaw = self._write(self.yaw_id, self.pan_deg)
        moved_pitch = self._write(self.pitch_id, self.tilt_deg)
        if moved_yaw:
            self.n_pan_cmds += 1
        if moved_pitch:
            self.n_tilt_cmds += 1
        self._last_cmd_ms = now_ms
        self._guard_at_home = True
        self.locked = False
        return "HOME"

    # ---------- v3: 방위각 기반 연속 추적 ----------

    def _pose_now(self, now_ms: float):
        """서보 실제 각도를 읽어 이력에 남긴다. 읽기 실패 시 마지막 값을 쓴다."""
        pos = self._hist[-1][1:] if self._hist else (self.pan_deg, self.tilt_deg)
        if self.enabled and self._ser is not None:
            try:
                with self._bus_lock:
                    pos = (bus.read_position_deg(self._ser, self.yaw_id),
                           bus.read_position_deg(self._ser, self.pitch_id))
            except Exception as e:
                self.n_read_errors += 1
                if self.n_read_errors in (1, 10, 100):
                    print(f"[ptz] 위치 읽기 오류 {self.n_read_errors}회: {e}")
        else:
            pos = (self.pan_deg, self.tilt_deg)
        self._hist.append((now_ms, pos[0], pos[1]))
        return pos

    def _pose_at(self, t_ms: float):
        """프레임이 찍힌 시각의 서보 각도 (이력 보간). 추론하는 동안 카메라가 돈 만큼의
        오차를 없앤다 - 이걸 빼먹으면 카메라가 지나쳤다 돌아오기를 반복한다."""
        h = self._hist
        if t_ms <= h[0][0]:
            return h[0][1], h[0][2]
        for (t0, y0, p0), (t1, y1, p1) in zip(h, list(h)[1:]):
            if t0 <= t_ms <= t1:
                r = (t_ms - t0) / max(t1 - t0, 1e-6)
                return y0 + r * (y1 - y0), p0 + r * (p1 - p0)
        return h[-1][1], h[-1][2]

    def _observe(self, kp, h, w):
        """(ex, ey|None). x는 몸통 중심선, y는 보이는 부위마다 '그 부위가 있어야 할 높이'와
        비교한다. 부위가 바뀌어도 목표 높이가 같이 바뀌므로 pitch가 튀지 않는다."""
        c = self.conf_th
        sh = shoulder_center_normalized(kp, h, w, c)
        hip = hip_center_normalized(kp, h, w, c)
        knee = knee_center_normalized(kp, h, w, c, require_both=True)
        xs = [p[0] for p in (sh, hip) if p[0] is not None] or \
             ([knee[0]] if knee[0] is not None else [])
        if not xs:
            return None, None
        if self.track_mode == "guard":
            order = ((person_center_normalized(kp, h, w, c), self.pitch_target_y_guard),)
        elif self.track_mode == "upper":
            order = ((sh, self.pitch_target_y_upper),)
        else:
            order = ((knee, self.pitch_target_y), (hip, self.hip_target_y),
                     (sh, self.shoulder_target_y))
        ey = next((p[1] - ref for p, ref in order if p[1] is not None), None)
        return sum(xs) / len(xs) - 0.5, ey

    def _accept(self, bearing: float, score: float, now_ms: float, dt_s: float) -> bool:
        """이 검출로 카메라를 움직여도 되는가. 확신이 없으면 버리는 게 아니라 멈춰서 본다."""
        strong = score >= self.acquire_score
        if strong:
            self._weak_since_ms = None
        if self._tracking:
            gap = abs(bearing - (self._bearing + self._bvel * dt_s))
            miss_s = self._miss_frames * max(dt_s, 0.05)
            near = gap <= self.gate_deg + 40.0 * miss_s
            if strong:
                if not near:                   # 확실한 사람이 다른 곳에 - 그쪽으로 재획득
                    self._bearing, self._bvel = bearing, 0.0
                return True
            if not near:
                return False                   # 약한 검출이 엉뚱한 곳으로 점프 (예: 의자)
            if self._weak_since_ms is None:
                self._weak_since_ms, self._weak_ref = now_ms, bearing
            if abs(bearing - self._weak_ref) > self.weak_move_deg:
                self._weak_since_ms, self._weak_ref = now_ms, bearing   # 움직임 = 사람
            if now_ms - self._weak_since_ms > self.weak_hold_s * 1000.0:
                self._tracking = False         # 약하고 정지 - 멈춰서 지켜본다
                self._weak_path = [bearing]
                return False
            return True
        # 미획득: 확실하면 즉시, 약하면 이어지는 움직임이 있을 때 획득
        if not strong:
            if self._weak_path and abs(bearing - self._weak_path[-1]) < self.gate_deg / 2:
                self._weak_path = (self._weak_path + [bearing])[-20:]
            else:
                self._weak_path = [bearing]
            if len(self._weak_path) < 4 or \
                    abs(bearing - self._weak_path[0]) < self.weak_move_deg:
                return False
        self._tracking, self._bearing, self._bvel = True, bearing, 0.0
        self._weak_since_ms, self._weak_path = None, []
        return True

    def _send(self, now_ms: float, yaw: bool, pitch: bool) -> Optional[str]:
        """목표각이 0.3도 이상 바뀐 축만 전송."""
        if now_ms - self._last_cmd_ms < self.command_cooldown_ms:
            return None
        out = []
        if yaw and abs(self.pan_deg - self._sent[0]) >= 0.3:
            if self._write(self.yaw_id, self.pan_deg):
                self.n_pan_cmds += 1
            self._sent[0] = self.pan_deg
            out.append(f"YAW {self.pan_deg:.1f}")
        if pitch and abs(self.tilt_deg - self._sent[1]) >= 0.3:
            if self._write(self.pitch_id, self.tilt_deg):
                self.n_tilt_cmds += 1
            self._sent[1] = self.tilt_deg
            out.append(f"PITCH {self.tilt_deg:.1f}")
        if not out:
            return None
        self._last_cmd_ms = now_ms
        return " | ".join(out)

    def update(self, kp, frame_h: int, frame_w: int, now_ms: float,
               capture_ms: Optional[float] = None) -> Optional[str]:
        """매 프레임 호출. kp = MoveNet 17 keypoint (원본 픽셀 y,x,conf).
        capture_ms = 프레임이 찍힌 시각 (now_ms와 같은 시계). 반환: 표시용 문자열 또는 None."""
        dt_s = 0.0 if self._last_update_ms is None else \
            min(max((now_ms - self._last_update_ms) / 1000.0, 0.0), self.max_dt_s)
        self._last_update_ms = now_ms
        self._pose_now(now_ms)
        cap_ms = (now_ms if capture_ms is None else capture_ms) - self.camera_latency_ms
        pan0, tilt0 = self._pose_at(cap_ms)
        age_s = min(max((now_ms - cap_ms) / 1000.0, 0.0), 0.3)

        ex, ey = self._observe(kp, frame_h, frame_w)
        self.person_score = round(person_score(kp), 3)
        accepted = False
        if ex is not None:
            bearing = pan0 + self.yaw_sign * ex * self.coast_fov_deg
            # 둘러보는 중에는 확실한 사람에게만 멈춘다 (의자 같은 약한 검출에 붙잡히지 않게)
            if self._recover_stage != "search" or self.person_score >= self.acquire_score:
                accepted = self._accept(bearing, self.person_score, now_ms, dt_s)
            self._smooth_x = ex + 0.5
            if ey is not None:
                self._smooth_y = ey + 0.5      # 0.5 = 목표 높이에 정확히 있음

        if not accepted:
            if ex is not None and not self._tracking and self._recover_stage != "search":
                # 사람인지 애매한 대상 - 멈춰서 지켜본다. 복구 단계는 취소하지 않고 잠시
                # 세워만 둔다 (취소하면 검출이 깜빡일 때마다 관성이 새로 걸려 헛돈다).
                self.state, self.locked = TrackState.IN_FRAME, False
                self._last_yaw_vel = 0.0
                self._ambiguous_s += dt_s
                if self._recover_stage == "coast":
                    self._recover_stage, self._stage_since_ms = "hold", now_ms
                if self._ambiguous_s < self.ambiguous_max_s:
                    self._stage_since_ms += dt_s * 1000.0
                    return None
            self._miss_frames += 1
            if self._miss_frames >= self.frame_out_grace:
                self.state = TrackState.LOST
            if self.track_mode == "guard":
                return self._guard_home(now_ms)
            if self.enabled and self.auto_track_enabled:
                self._gone_s += dt_s
                cmd = self._recover_yaw(now_ms, dt_s)
                self._sent[0] = self.pan_deg
                if self._recover_stage in ("returned", "centered"):
                    self._tracking = False
                return cmd
            return None

        self._miss_frames = 0
        self._guard_lost_since_ms = None
        self._guard_at_home = False
        self._ambiguous_s = self._gone_s = 0.0
        if self.person_score >= self.acquire_score:
            self._strong_frames += 1
            if self._strong_frames >= self.search_rearm_frames and self.auto_track_enabled:
                self._search_armed = True
        else:
            self._strong_frames = 0
        self._reset_recovery()

        # 방위각·속도 추정 (alpha-beta 필터). 카메라가 돌아도 사람의 실제 방향은 안 흔들린다
        pred = self._bearing + self._bvel * dt_s
        r = bearing - pred
        self._bearing = pred + self.ab_alpha * r
        if dt_s > 1e-3:
            self._bvel = self._clamp(self._bvel + self.ab_beta * r / dt_s, -90.0, 90.0)
        self._last_yaw_vel = self._bvel if abs(self._bvel) > 6.0 else 0.0
        self._last_subject_vel = 0.0           # 방위각 속도에 이미 포함됨

        err = self._bearing - self.pan_deg
        if self._yaw_moving:
            self._yaw_moving = abs(err) > self.yaw_settle_deg or abs(self._bvel) > 6.0
        else:
            self._yaw_moving = abs(err) > self.yaw_start_deg
        if ey is not None:
            dz = {"upper": self.pitch_deadzone_upper,
                  "guard": self.pitch_deadzone_guard}.get(self.track_mode, self.pitch_deadzone)
            self._pitch_moving = abs(ey) > (0.06 if self._pitch_moving else dz)
        else:
            self._pitch_moving = False

        moving = self._yaw_moving or self._pitch_moving
        self.state = TrackState.EDGE if moving else TrackState.IN_FRAME
        self._centered = 0 if moving else self._centered + 1
        self.locked = self._centered >= self.lock_frames > 0
        if not self.auto_track_enabled:
            return None

        if self._yaw_moving:
            lead = self._bvel * (age_s + self.lead_s) if abs(self._bvel) > 6.0 else 0.0
            goal = self._clamp(self._bearing + self._clamp(lead, -15.0, 15.0),
                               self.yaw_min, self.yaw_max)
            self.pan_deg += self.yaw_gain * (goal - self.pan_deg)
        if self._pitch_moving:
            goal = self._clamp(tilt0 + self.pitch_sign * ey * self.vfov_deg,
                               self.pitch_min, self.pitch_max)
            step = self.pitch_max_deg_per_s * dt_s
            self.tilt_deg += self._clamp(self.pitch_gain * (goal - self.tilt_deg), -step, step)
        return self._send(now_ms, self._yaw_moving, self._pitch_moving)

    def snapshot(self) -> dict:
        return {
            "enabled": self.enabled,
            "state": self.state.value,
            "track_mode": self.track_mode,
            "locked": self.locked,
            "tracking": self._tracking,
            "person_score": self.person_score,
            "bearing_deg": round(self._bearing, 1),
            "bearing_vel": round(self._bvel, 1),
            "actual_pan_deg": round(self._hist[-1][1], 1) if self._hist else None,
            "read_errors": self.n_read_errors,
            "miss_frames": self._miss_frames,
            "searching": self._recover_stage == "search",
            "guard_at_home": self._guard_at_home if self.track_mode == "guard" else None,
            "target_norm": [
                round(self._smooth_x, 3) if self._smooth_x is not None else None,
                round(self._smooth_y, 3) if self._smooth_y is not None else None,
            ],
            "pan_cmds_total": self.n_pan_cmds,
            "tilt_cmds_total": self.n_tilt_cmds,
            "sector_side": self.sector_side,
            "grace_frames": self.frame_out_grace,
            "auto_track_enabled": self.auto_track_enabled,
            # 절대 서보각 (중앙=180) + 중앙 기준 오프셋
            "pan_deg": round(self.pan_deg, 1),
            "tilt_deg": round(self.tilt_deg, 1),
            "pan_offset_deg": round(self.pan_deg - self.yaw_center, 1),
            "tilt_offset_deg": round(self.tilt_deg - self.pitch_center, 1),
        }
