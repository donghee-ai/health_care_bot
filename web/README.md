# `web/`

로봇의 `/app`이 보여 주는 화면은 `app/index.html` 파일 하나다.
HTML·CSS·JS가 모두 들어 있고 외부 폰트, CDN, 빌드 단계가 없다.

- 고칠 때는 이 파일을 직접 고친다. 올리기 전에 `<script>` 부분을 `node --check`로 확인하거나 브라우저 콘솔을 연다.
- 로봇 없이 보기: `python scripts/mock_serve.py` 실행 후 `http://localhost:8090/app`
- 화면 구성과 배포: [`../docs/05_web_ui_fluid.md`](../docs/05_web_ui_fluid.md)
