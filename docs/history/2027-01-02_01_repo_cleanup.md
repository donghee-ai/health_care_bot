# 2027-01-02 안 쓰는 파일 정리

런타임에 쓰이지 않는 파일을 뺐다. 정리 전 상태는 커밋 `1310bf9`에 있다.

| 뺀 것 | 이유 |
|---|---|
| `web/src/`, `web/public/`, `web/fonts-src/`, 빌드 설정 | 2026년 7월 React 시안 6종과 전용 폰트. 로봇은 `web/app/index.html`만 쓴다 |
| `design_demos/` | 2026-07-26에서 멈춘 HTML 시안 |
| `ptz/sketch/` | MCU를 거치던 예전 설계의 아두이노 스케치. 지금은 Linux가 서보를 직접 구동한다 |
| `scripts/ptz_camera_track_v1.py`, `_v2_ptz_squat.py` | 옛 백업. v2는 `ptz_camera_track.py`와 내용이 같았다 |
| `app_reference.png` | 초기 참고 그림. 비슷한 그림이 `docs/assets/`에 있다 |

- `web/ARCHITECTURE.md`, `web/DESIGN.md`는 `docs/archive/`로 옮겼다.
- README 한·영을 짧게 다시 썼다. 실행 옵션은 [`07`](../07_runbook.md) §11, 함정은 [`08`](../08_troubleshooting.md)로 옮겼다.
- 서버의 `web/dist` 폴백도 뺐다. 빌드할 코드가 없어졌기 때문이다.
