# 고액 청구 모니터링 시연

[데스크톱 GIF](../../docs/media/monitoring.gif) · [모바일 GIF](../../docs/media/monitoring-mobile.gif) · [MP4](../../docs/media/monitoring.mp4?raw=true) · [실제 대시보드](../../docs/index.html)

영상은 합성 청구의 감시 결과를 재구성한다. 1차에는 비용 차이의 95% 구간이 0을 포함한다. 2차와 3차에는 비용이 기준보다 100 이상 늘고 하한도 양수다. 두 번째 연속 성능 저하로 재학습 요청을 등록하며 모델은 유지한다.

[Monitoring.jsx](Monitoring.jsx)는 공개한 `docs/index.html`에서 그래프 값, 기간, 비용 차이, 95% 구간과 판정을 읽는다. 시연은 이 순서와 세 기간의 분포 경보가 모두 없다는 조건에 맞춰 구성했다. 커서와 기간 선택은 애니메이션이다. 보고서에서 비용 그래프는 **기준 대비**, 입력 분포 표는 **1차·2차·3차**로 전환할 수 있다. [해석 기준](../../docs/V2_REVIEW_WORKFLOW.md)을 함께 참고한다.

## 다시 만들기

영상 제작은 선택 사항이다. 일반 실습과 정적 HTML 열람에는 Node.js가 필요 없다. 별도로 준비된 [Stageshow 1.1.1](https://github.com/benjitaylor/skills/tree/299140fafd08df55a9c234e610c3f64af3f45531/stageshow) 작업 폴더의 `kit/`, `scripts/`, `node_modules/`를 사용한다. 렌더러는 패키지를 설치하지 않는다.

저장소 루트에서 PowerShell로 실행한다. 두 환경 변수의 경로는 로컬 환경에 맞춘다. 실행 이름마다 새 `reports/runs/` 하위 폴더를 만들며 같은 이름은 거부한다.

```powershell
$env:STAGESHOW_HOME = 'C:\tools\stageshow'
$env:CHROME_PATH = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
node demo/stageshow/render.mjs tour-preview --preview
Start-Process reports/runs/tour-preview/index.html
node demo/stageshow/render.mjs tour-film
```

`--preview`는 브라우저에서 반복 재생할 HTML을 만든다. 동작 줄이기 설정에서는 마지막 판정을 표시한다. 전체 렌더링은 Stageshow 가상 시계로 장면을 한 프레임씩 진행하고 Chrome으로 캡처한다. FFmpeg가 MP4와 두 크기의 GIF를 만든다. 테스트한 환경은 Node.js 26.13.1, React와 React DOM 18.3.1, esbuild 0.25.12, Playwright Core 1.48.2, Chrome 158, FFmpeg 9.1이다.

## 공개 범위

영상과 [해시 기록](../../docs/media/monitoring.json) 네 파일만 검토 후 `docs/media/`에 반영한다. 생성 폴더 전체를 공개하지 않는다. `python -m pytest -q tests/test_stageshow.py`는 HTML과 제작 소스, 공개 미디어의 SHA-256 및 README 연결을 대조한다. 글꼴, 브라우저, 인코더가 달라지면 재생성한 파일의 바이트는 달라질 수 있다.

[Stageshow](https://benji.org/stageshow)의 차트 예제와 Stage, Roll, 가상 시계를 사용했다. 원저작자 Benji Taylor의 [MIT 라이선스](https://github.com/benjitaylor/skills/blob/299140fafd08df55a9c234e610c3f64af3f45531/stageshow/LICENSE)를 따른다. [장면 점검 기록](REHEARSAL.md)에서 확인 범위를 볼 수 있다.
