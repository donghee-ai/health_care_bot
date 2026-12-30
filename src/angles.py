"""관절 각도 + 자세 분류.

함정 방지:
  - keypoint conf 임계 미달이면 None 반환 (NaN 전파 차단)
  - 정의역 안전 - np.clip(cos, -1, 1)로 acos 도메인 보호
  - 좌/우 선택은 pick_angle() 헬퍼로 통일
"""
import numpy as np

from pose_utils import KP


def angle_3pt(a, b, c):
    """3개 2D 점 (y, x), 중심 b - 각도 0~180 deg."""
    ba = a - b
    bc = c - b
    cos = float(np.dot(ba, bc) / (np.linalg.norm(ba) * np.linalg.norm(bc) + 1e-9))
    return float(np.degrees(np.arccos(np.clip(cos, -1.0, 1.0))))


def _joint_angle(kp, names, conf_th):
    a_i, b_i, c_i = (KP[n] for n in names)
    if min(kp[a_i, 2], kp[b_i, 2], kp[c_i, 2]) < conf_th:
        return None
    return angle_3pt(kp[a_i, :2], kp[b_i, :2], kp[c_i, :2])


def knee_angle(kp, side, conf_th=0.3):
    """hip-knee-ankle 각도. side='left'|'right'."""
    return _joint_angle(kp, (f"{side}_hip", f"{side}_knee", f"{side}_ankle"), conf_th)


def elbow_angle(kp, side, conf_th=0.3):
    """shoulder-elbow-wrist 각도. side='left'|'right'."""
    return _joint_angle(kp, (f"{side}_shoulder", f"{side}_elbow", f"{side}_wrist"), conf_th)


def shoulder_elev_angle(kp, side, conf_th=0.3):
    """elbow-shoulder-hip 각도 = 어깨 올림(팔 들기) 각도. side='left'|'right'.

    팔을 내리면 ≈10~20°, 옆으로 어깨 높이(레터럴 레이즈)면 ≈90°,
    머리 위로 편 상태(숄더프레스)면 ≈160~170°. 정면을 보고 서서 하는
    상체 운동을 하나의 각도로 커버한다 (몸 방향 무관, 이미지 평면 안 움직임)."""
    return _joint_angle(kp, (f"{side}_elbow", f"{side}_shoulder", f"{side}_hip"), conf_th)


def pick_angle(left, right, mode="better"):
    """좌/우 중 1개 대표 각도.
    'better': 둘 다 있으면 평균, 한쪽만 있으면 그쪽.
    'left'/'right': 강제 선택. 'avg': 둘 다 있을 때만 평균.
    """
    if mode == "left":
        return left
    if mode == "right":
        return right
    if mode == "avg":
        return (left + right) / 2.0 if (left is not None and right is not None) else None
    if left is not None and right is not None:
        return (left + right) / 2.0
    return left if left is not None else right


def body_orientation(kp, conf_th=0.3):
    """어깨중점-엉덩이중점 라인의 수직성으로 자세 분류.
       returns 'vertical' (서있음) | 'horizontal' (엎드림) | None.

    엎드린 자세에서 어깨↔엉덩이 라인은 수평에 가까움 (|dy| < |dx|).
    (푸시업 자동 분류용으로 만들었고 푸시업은 2026-07-26에 제거됐다.
     현재는 텔레메트리 `orientation` 필드에만 쓰인다.)
    squat 자세에서는 수직 (|dy| > |dx|).
    """
    ls, rs = KP["left_shoulder"], KP["right_shoulder"]
    lh, rh = KP["left_hip"], KP["right_hip"]
    confs = [kp[ls, 2], kp[rs, 2], kp[lh, 2], kp[rh, 2]]
    if min(confs) < conf_th:
        return None
    shoulder = (kp[ls, :2] + kp[rs, :2]) / 2.0
    hip = (kp[lh, :2] + kp[rh, :2]) / 2.0
    dy = abs(shoulder[0] - hip[0])
    dx = abs(shoulder[1] - hip[1])
    return "horizontal" if dx > dy else "vertical"


class SquatDepth:
    """엉덩이가 무릎 쪽으로 내려온 정도 → 무릎 각도로 환산 (선 자세 180, 허벅지 수평 90).

    정면에서는 무릎이 카메라 쪽으로 굽어 hip-knee-ankle 각도가 뭉개진다. 반면 엉덩이와
    무릎의 높이 차는 정면·측면 모두 그대로 보인다. 몸통 길이로 나눠 거리 영향을 없애고,
    두 점의 차이만 쓰므로 카메라가 움직여도 유지된다. 발목은 필요 없다."""

    def __init__(self, conf_th=0.3):
        self.conf_th = conf_th
        self.reset()

    def reset(self):
        """몸 기준을 처음 상태로. 사람이 바뀌면 부른다."""
        self.torso, self.stand = None, 0.85

    def update(self, kp, learn=True):
        """learn=False면 각도만 계산하고 몸 기준은 고치지 않는다 (사람인지 모를 때)."""
        def mid(a, b):
            p = [kp[KP[n], :2] for n in (a, b) if kp[KP[n], 2] >= self.conf_th]
            return np.mean(p, axis=0) if p else None
        sh = mid("left_shoulder", "right_shoulder")
        hip = mid("left_hip", "right_hip")
        knee = mid("left_knee", "right_knee")
        if hip is None or knee is None:
            return None
        torso = self.torso
        if sh is not None:
            d = float(np.linalg.norm(sh - hip))
            # 숙이면 몸통이 짧아 보이므로 커질 땐 빨리, 작아질 땐 천천히 따라간다
            torso = d if torso is None else torso + (0.3 if d > torso else 0.01) * (d - torso)
            if learn:
                self.torso = torso
        if not torso or torso < 20:
            return None
        r = float(knee[0] - hip[0]) / torso
        if learn and r > 0.6:                      # 선 자세의 허벅지 비율을 사람마다 맞춘다
            self.stand += (0.2 if r > self.stand else 0.01) * (min(r, 1.3) - self.stand)
        return 180.0 - float(np.degrees(np.arccos(np.clip(r / self.stand, -1.0, 1.0))))
