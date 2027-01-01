<h1 align="center">
  <img src="web/sua.svg" width="36" alt=""> 수아 · Sua
</h1>

<p align="center">
  <strong>내 PC에서 문서를 읽는 한국어 AI</strong><br>
  Qwen3 8B · 오프라인 대화 · API 키 불필요
</p>

<p align="center">
  <a href="https://github.com/suabread/Sua_LLM/archive/refs/heads/codex/sua-local-assistant.zip"><strong>개발 버전 받기 ↓</strong></a>
  &nbsp;·&nbsp; <a href="https://github.com/suabread/Sua_LLM/blob/codex/sua-local-assistant/README.md">사용 가이드</a>
  &nbsp;·&nbsp; <a href="https://github.com/suabread/Sua_LLM/blob/codex/sua-local-assistant/ROADMAP.md">로드맵</a>
</p>

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/sua-mobile-dark.png">
  <source media="(max-width: 600px)" srcset="docs/sua-mobile-light.png">
  <source media="(prefers-color-scheme: dark)" srcset="docs/sua-dark.png">
  <img src="docs/sua-light.png" alt="수아가 봄 산책 행사 초안과 확정안을 비교해 장소 변경과 정원 18명 증가를 표와 인용 번호로 보여 주는 예시">
</picture>

<p align="center"><sub>비교 예시 · 앱에서 [1], [2]를 누르면 근거 문단이 열립니다.</sub></p>

## 수아로 할 수 있는 일

- **문서 비교** · PDF·DOCX·Markdown·TXT 파일을 최대 6개까지 골라 차이점을 확인하세요.
- **글과 코드 편집** · 프로젝트별로 자료를 모으고 작업 노트에서 원하는 부분만 고치세요.
- **답변 비교** · 빠른 답변과 심층 사고를 비교하고 더 나은 답변으로 대화를 이어 가세요.

GPT·Gemini·Claude는 각 서비스의 API 키로 연결할 수 있습니다. 전송할 내용과 목적지를 확인하고 승인하면 해당 서비스로 요청을 보냅니다.

## Windows에서 시작하기

Windows x64 · Python 3.11 x64 · `curl.exe` · 여유 공간 약 10GB

1. [개발 버전 ZIP](https://github.com/suabread/Sua_LLM/archive/refs/heads/codex/sua-local-assistant.zip)을 받아 압축을 풉니다.
2. 인터넷에 연결한 상태에서 `setup.cmd`를 실행해 모델을 설치합니다.
3. `start.cmd`를 실행하면 브라우저에서 수아가 열립니다. 종료할 때는 `stop.cmd`를 실행하세요.

---

[개발 코드](https://github.com/suabread/Sua_LLM/tree/codex/sua-local-assistant) · [변경 이력](https://github.com/suabread/Sua_LLM/blob/codex/sua-local-assistant/README.md#변경-이력) · [MIT 라이선스](LICENSE)
