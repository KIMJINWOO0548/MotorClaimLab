# MotorClaimLab

**자동차보험 청구 모델을 비교하고, 검증에서 정한 조사 규칙이 이후 기간에도 유효한지 살펴봅니다.**

[합성 청구 실습](#합성-자료로-검증-흐름-따라가기)에서는 조사 비용과 성능 저하를 추적합니다. [프랑스 자동차보험 연구](#보존한-프랑스-빈도-실험)에서는 보험 가입 기간을 반영해 청구 빈도를 비교합니다. 두 실험은 서로 다른 자료를 사용합니다.

## 고액 청구 모니터링

**입력 분포에 경보가 없는데 왜 재학습을 요청했을까요?** 3차 감시에서 입력 9개와 모델 점수는 모두 분포 경보 기준 안에 있었습니다. 하지만 청구 1,000건당 가정 비용은 기준 기간 937에서 3차 4,531로 늘었습니다.

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/monitoring.png">
  <source media="(max-width: 640px)" srcset="docs/media/monitoring-mobile.gif">
  <img src="docs/media/monitoring.gif" alt="합성 청구의 1,000건당 가정 비용이 949, 2,158, 4,531로 증가했습니다. 2차 성능 저하 검토에 이어 3차에 재학습을 요청했고 모델은 유지했습니다.">
</picture>

[MP4 다운로드](docs/media/monitoring.mp4?raw=true) · [모바일 시연](docs/media/monitoring-mobile.gif) · [실제 화면 보기](docs/monitoring.png) · [오프라인 HTML 다운로드](docs/index.html?raw=true)

[Stageshow](https://benji.org/stageshow)로 공개 집계 결과를 재구성한 애니메이션입니다. 영상에서 기간을 선택하는 동작은 연출입니다. [시연 코드와 생성 방법](demo/stageshow/README.md)에서 수치 출처와 검증 기록을 확인할 수 있습니다.

### 대시보드에서 직접 확인하기

`docs/index.html`을 내려받아 브라우저에서 엽니다. 서버나 Python 설치 없이 사용할 수 있습니다.

1. **기준 대비**를 선택하면 세 기간의 비용 증가분이 +12, +1,221, +3,594로 바뀝니다. 2차와 3차 모두 증가분이 100 이상이고 차이의 95% 구간 하한이 0보다 커서 재학습을 요청했습니다. 이 요청만으로 모델이 바뀌지는 않습니다.
2. **조사 정책 → 조사량**에서 [검증 때 299건을 선택한 이유](docs/V2_REVIEW_WORKFLOW.md#왜-검증에서-299건을-조사하는-규칙을-골랐나)를 확인하세요. 같은 규칙으로 테스트에서는 314건을 조사해 한도 300건을 14건 초과했습니다. 테스트 결과를 보고 임계치를 다시 정하지 않았습니다.
3. **입력 분포 → 3차**에서 각 항목의 PSI와 KS 거리를 확인하세요. 분포 변화와 실제로 놓친 고액 청구의 비용을 따로 점검하는 이유입니다.

개인 연구용 포트폴리오입니다. 비용은 합성 실험에서 가정한 단위이며 실제 절감액을 측정하지 않았습니다. KB손해보험이나 다른 보험사의 의뢰·검증 또는 운영 적용 이력은 없습니다.

## 후보 모델을 보류한 이유

**같은 미래 청구 1,000건에서 후보의 가정 비용은 86단위 낮았지만 두 기준을 충족하지 못했습니다.** 비용 차이의 95% 구간 상한은 +100.275로 허용 한계 +91.86을 넘었습니다. 조사 대상은 기존 303건에서 후보 317건으로 늘어 두 모델 모두 한도 300건을 초과했습니다.

[![후보 검토 화면. 비용 차이의 구간과 조사량, 미충족 기준 두 가지가 표시됩니다.](docs/candidate-review.png)](docs/candidate-review.html?raw=true)

[검토 화면 다운로드](docs/candidate-review.html?raw=true) · [실습 순서와 검산](docs/V2_REVIEW_DEMO.md) · [이력 검증](docs/V2_AUDIT.md)

다운로드한 HTML을 열고 **미충족 2**를 선택하면 두 기준을 따로 볼 수 있습니다. **검토 이력**에서는 마지막 감시 창의 라벨 25건이 하루 늦게 도착하기 전후를 비교하세요. 이때의 조사량 301건은 후보를 평가한 기간과 구분합니다. 실습의 모의 검토자는 평가 결과와 관계없이 기존 모델을 유지합니다.

## 합성 자료로 검증 흐름 따라가기

[실행 환경](#실행)을 준비한 뒤 아래 두 실습 중 하나를 고르세요. 원자료를 내려받지 않습니다. 매번 저장소 루트에서 새 출력 경로를 사용하세요.

**라벨 지연부터 후보 평가·보류까지** 한 번에 따라가려면 다음 명령을 사용합니다. 기본 실습의 연구와 설명, 감시도 포함합니다.

```powershell
.\.venv\Scripts\python.exe scripts/demo_review_v2.py --output reports/runs/review-demo
Start-Process reports/runs/review-demo/index.html
.\.venv\Scripts\python.exe -m motorclaimlab verify-registry-v2 --registry reports/runs/review-demo/monitoring/requests.sqlite
```

**모니터링과 재학습 요청까지만** 보려면 기본 실습을 선택하세요.

```powershell
.\.venv\Scripts\python.exe scripts/demo_v2.py --output reports/runs/demo
Start-Process reports/runs/demo/index.html
```

첫 화면에서 조사 규칙과 비용을 비교하고, 두 건의 설명과 점별 95% 구간을 확인한 다음 세 기간의 감시 결과를 따라갑니다. 마지막 두 기간에는 고액 청구 발생 관계를 의도적으로 바꿨습니다. 재학습 요청 한 건을 로컬에 등록하는 데서 실습이 끝납니다. 후보 학습이나 승격은 실행하지 않습니다.

조사 한 건에 1, 고액 청구 미탐 한 건에 10의 비용을 가정합니다. [합성 비용 보고서](docs/evidence/v2-synthetic-review/report.html)와 [생성 조건 및 SHA-256](docs/evidence/v2-synthetic-review/evidence.json)에서 정책별 계산을 확인할 수 있습니다.

두 실습 모두 `public/index.html`에는 독립적으로 열 수 있는 집계 화면만 담습니다. 루트의 `index.html`은 상세 근거를 연결하는 로컬 전용 화면입니다. 전체 폴더는 공유하지 마세요. [네 조건 실험](docs/V2_DRIFT_EXPERIMENT.md)에서는 같은 40일을 사용해 입력 분포와 고액 발생 관계가 달라질 때 비용이 어떻게 변하는지 살펴봅니다. [수동 후보 평가·승격·롤백](docs/V2_REVIEW_WORKFLOW.md#승인된-후보-평가)은 별도의 승인이 필요합니다.

| 경로 | 자료와 해석 | 확인할 결과 |
| --- | --- | --- |
| `policy_proxy` | 실현 노출기간 중 계약의 청구 발생 여부 | 검증에서 고정한 임계치와 테스트 100 노출년당 가정 비용 |
| `temporal_frequency` | 시각 및 라벨 가용 시점을 지정한 합성 계약 | 노출 가중 포아송 편차, 분포 변화, 달력 블록 구간 |
| `claim_severity` | 합성 청구 접수 자료와 손해액 기준 | 원시 로짓 기여도, 1,000건당 가정 비용, 성능 저하 감시 |

[화면과 검토 기준](docs/V2_REVIEW_WORKFLOW.md) · [시간순 실험과 감시 명령](#시간순-자료와-감시) · [v2 설계](docs/MOTORCLAIMLAB_V2_DESIGN.md) · [검증 상태](docs/STATUS.md)

## 보존한 프랑스 빈도 실험

과거 프랑스 자료 678,013행을 고정 분할한 실험에서 검증 분할로 선택한 부스팅 모델의 테스트 포아송 편차가 평균 기준 모델 대비 **8.21% 낮았습니다**. 이 자료에는 관측일과 손해액이 없습니다. [학습 입력과 해시의 검증 기록](docs/EXPOSURE_PROVENANCE_20261116.md)과 [표현 개선의 측정 범위](docs/COMPETITIVE_DEPTH_20261106.md)를 확인하세요.

[현재 renderer 3.4 HTML](docs/evidence/presentation-v3-4/report.html)은 집단별로 관측 − 예측 청구 건수와 과소/과대예측 방향을 같은 행의 표본·노출량과 함께 보여 줍니다. 기존에 저장된 집계만 다시 표현했으며 새로운 모델 적합이나 평가를 하지 않았습니다. [별도 입력·소스·산출물 manifest](docs/evidence/presentation-v3-4/presentation.json)는 이전 버전의 원본을 덮어쓰지 않습니다.

새 [presentation v3.1 HTML](docs/evidence/presentation-v3-1/report.html)은 자동차 계기의 선명한 대비를 참고한 첫 화면, 실제 보정 곡선 옆의 표본·노출량, 세 모델 비교와 13개 집단의 차원별 탐색을 제공합니다. 구간 그림에는 비교 모델명·95% 수준·고정 조건을 명시했습니다. [시각 참고 기록](docs/UI_VISUAL_REFERENCES.md), [구체 감사 항목의 대조·보완](docs/AUDIT_CLOSURE_V3_1.md)을 확인하세요. MLflow·Evidently·scikit-learn에서 채택한 분석 보고서 패턴은 [기존 적용 기록](docs/REFERENCE_ADOPTION.md)에 있습니다. 재학습 없이 같은 결과 JSON에서 파생했으며 [renderer·입력·출력 해시](docs/evidence/presentation-v3-1/presentation.json)로 추적합니다. 원래 10개 실험 증거와 예상 해시, 이전 v2·v3는 보존했습니다.

| 모델 | 검증 포아송 편차 | 테스트 포아송 편차 | 테스트 관측 / 예측 청구 |
| --- | ---: | ---: | ---: |
| 학습 평균 기준 | 0.627851 | 0.626294 | 1.002149 |
| 포아송 회귀 | 0.606750 | 0.605803 | 1.002349 |
| 포아송 부스팅 | **0.575899** | **0.574883** | 1.005993 |

선택 모델 − 기준 모델의 테스트 편차 차이 95% 쌍체 부트스트랩 구간은 **[-0.05512, -0.04785]**입니다. 고정 분할과 이미 적합한 모델에 조건부이며 재학습·미래 시점 불확실성을 포함하지 않습니다.

![실제 테스트 세트의 노출 가중 포아송 편차 비교](docs/evidence/presentation-v3-1/figures/model-comparison.png)

전체 평균 오차가 줄어도 예측 상위 10% 구간에는 과소예측이 남았습니다. [결과와 해석](docs/RESULTS.md), [원본 집계 JSON](docs/evidence/benchmark/results.json), [오프라인 HTML 보고서](docs/evidence/benchmark/report.html), [실제 CI](https://github.com/KIMJINWOO0548/MotorClaimLab/actions/runs/41218810116)를 확인하세요.

- 설계: [docs/DESIGN.md](docs/DESIGN.md)
- 구현 계획: [docs/superpowers/plans/2026-11-01-motorclaimlab.md](docs/superpowers/plans/2026-11-01-motorclaimlab.md)
- 데이터 출처·이용조건: [docs/DATA_SOURCE.md](docs/DATA_SOURCE.md)
- 실제 검증 상태: [docs/STATUS.md](docs/STATUS.md)
- 검증 명령·실패와 복구: [docs/VALIDATION.md](docs/VALIDATION.md)

Python 3.12를 기본 실행 환경으로 사용하며 CI에서 Linux 3.12·3.13, Windows 3.12를 실제 실행했습니다. 데이터 원본·계약별 예측·가상환경은 공개 저장소에서 제외합니다. 공개 자료는 집계 결과와 이를 재현하는 코드로 제한합니다.

## 실행

Windows PowerShell, 저장소 루트 기준입니다. 별도 계정·API 키·유료 서비스가 필요하지 않습니다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements-dev.lock
.\.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
```

합성 실습은 여기까지 준비한 뒤 [실습 명령](#합성-자료로-검증-흐름-따라가기)을 사용합니다. 원본 프랑스 빈도 연구를 재현할 때만 다음 명령으로 자료를 내려받습니다.

```powershell
.\.venv\Scripts\python.exe -m motorclaimlab fetch --output data/raw
.\.venv\Scripts\python.exe -m motorclaimlab run --input data/raw/freMTPL2freq.arff --output reports/runs/my-study
```

모델 실행 없이 저장된 결과의 새 표현만 만들려면 새 출력 경로를 사용합니다.

```powershell
.\.venv\Scripts\python.exe -m motorclaimlab render --results docs/evidence/benchmark/results.json --selection docs/evidence/benchmark/selection.json --output reports/runs/my-presentation
```

`fetch`는 기존 원본을, `run`은 기존 출력 디렉터리를 덮어쓰지 않습니다. 재실행에는 새 출력 경로를 지정하세요. 다운로드는 체크섬을 검증합니다. 모든 모델과 전처리는 학습 자료에만 적합하고 검증 자료로 모델을 선택한 뒤 테스트 자료를 평가합니다.

작은 탐색 실행은 `run`에 `--max-rows 50000 --max-iter 30 --bootstrap-draws 50`을 추가할 수 있습니다. 표본·설정 변경 사실이 결과에 기록되며 전체 고정 프로토콜 실행과 구분됩니다.

새 실행 폴더에는 `results.json`, `report.html`, `report.md`, SVG·PNG 차트, 설정 및 선택 기록이 생성됩니다. `predictions.csv`와 `split-membership.csv`는 재현 확인용 로컬 파일이며 공개하지 않습니다.

### v2 비용 민감 임계치 연구

`study-v2`는 관측 노출기간 중 계약별 청구 발생 여부에 대해 비용 정책을 비교합니다. 예시 설정을 `data/processed/v2-cost.json`에 저장한 뒤 새 출력 경로로 실행하세요.

```json
{
  "schema_version": "motorclaimlab.study-config.v1",
  "track": "policy_proxy",
  "seed": 20261101,
  "capacity": null,
  "scenarios": [{"id": "example", "cost_unit": "units", "tn": 0, "fp": 1, "fn": 10, "tp": 1}]
}
```

```powershell
.\.venv\Scripts\python.exe -m motorclaimlab study-v2 --input data/raw/freMTPL2freq.arff --config data/processed/v2-cost.json --output reports/runs/my-cost-study
```

`capacity`는 `null`, `{"max_reviews": 100}`, `{"max_review_rate_bps": 500}`(5%) 중 하나를 받습니다. 비용·F1 최적 정책과 비교 기준을 검증 세트에서 `policy-selection.json`에 고정합니다. 완료된 `report.html`에서 테스트 조사량·혼동 행렬·가정 비용을 확인할 수 있습니다. `manifest.json`은 모든 산출물이 완성된 후 작성됩니다. 이 예시는 가정한 조사 비용과 실현 노출기간을 사용한 회고적 연구입니다. [v2 설계](docs/MOTORCLAIMLAB_V2_DESIGN.md)

시나리오를 여러 개 설정하면 **첫 시나리오의 규칙**과 각 시나리오의 규칙을 같은 비용표로 다시 계산합니다. 비교표의 가로 한 줄은 같은 단위입니다. 단위가 다른 줄끼리 총액을 빼지 마세요. 조사량 옆 괄호에는 한도 초과 건수가 표시됩니다.

### v2 건별 설명과 검토 이력

설명과 검토 명령을 실행할 때마다 새 폴더의 `case-report.html`에서 상위 기여도, 불확실성, 수치 검산과 감사 이력을 열 수 있습니다. 기존 건별 번들도 읽을 수 있습니다. 검토 사유는 직접 입력한 텍스트가 보존됩니다. 식별 정보를 입력하거나 로컬 결과 폴더를 외부로 공유하지 마세요.

완료한 `study-v2`의 manifest SHA-256과 해당 원천의 계약 ID 1~5개를 담은 JSON을 로컬에 저장합니다. 예시의 `12345`는 설명하려는 로컬 계약 키로 바꿉니다. 출력 경로는 새 `reports/runs/` 하위 디렉터리를 사용합니다.

```powershell
$study = 'reports/runs/my-cost-study'
$cases = 'reports/runs/my-cases.json'
@{
    schema_version = 1
    study_digest = (Get-FileHash "$study/manifest.json" -Algorithm SHA256).Hash.ToLowerInvariant()
    policy_ids = @(12345)
} | ConvertTo-Json | Set-Content $cases -Encoding utf8
.\.venv\Scripts\python.exe -m motorclaimlab explain-v2 --study $study --cases $cases --output reports/runs/my-case-explanation
```

원천 파일을 옮겼다면 `--input`으로 동일 바이트의 파일을 지정합니다. `--scenario`를 생략하면 봉인된 첫 비용 시나리오를 사용합니다. 설명은 검증 지표를 재현한 선택 모델과 그 시나리오의 잠긴 비용 최적 정책에 연결됩니다. `case-explanations.jsonl`에는 계약 순서대로 로그 빈도 상위 3개 기여도, 기타 합, 발생 점수, 건별 95% 구간과 `HUMAN_REVIEW` 사유가 기록됩니다. 200회 학습 계약 재표집에 기반하며, 구간은 고정한 모델 종류·참조·정책에서의 추정 변동을 나타냅니다. HGB의 정확한 Shapley 재적합 설명은 GLM·평균보다 오래 걸릴 수 있습니다.

`case-audit.jsonl`과 manifest는 설명, 잠긴 결정, 사건의 해시를 연결합니다. 계약 ID 대신 작업 디렉터리의 로컬 키로 계산한 참조를 사용합니다. CLI가 출력한 manifest SHA-256을 별도 보관하면 검토 시 부모 증거를 대조할 수 있습니다. `review-explanation-v2 --audit DIR --parent-digest SHA256 --review PATH --output NEW_DIR`가 검토·정정을 새 번들로 작성합니다. 검토 JSON에는 `case_ref`, `explanation_digest`, `action` (`REVIEW` 또는 `CORRECTION`), `reviewer_role`, `approval_ref`, `reason`, `previous_decision` (첫 검토는 `null`), `decision`, `occurred_at` (UTC ISO 시각)을 넣습니다. 건별 파일과 키는 로컬 무시 경로에 보관합니다.

점수가 임계치에 가까울 때는 **반올림 전 수치**를 펼쳐 확인하세요. [기여도 진단](docs/V2_EXPLANATION_DIAGNOSTICS.md)에서는 재적합했을 때 원래 방향이 유지되는지, 학습 참조 표본을 바꾸면 순위가 달라지는지 확인합니다. [감사 명령](docs/V2_AUDIT.md)의 `verify-explanation-v2`는 별도 보관한 마지막 해시로 설명부터 정정까지의 연결을 검사합니다.

### 시간순 자료와 감시

감시 폴더의 `initial.json`은 CSV 해시, 관측 시점, 피처 목록과 합성 출처를 선언합니다. `config.json`에는 시드, 비용, 조사 한도, 학습·검증·성능 기준·테스트의 네 기간과 격리 일수를 기록합니다. 합성 고액 청구는 정산 기준, 통화, 금액 경계, 라벨 성숙 일수를 함께 고정합니다. 시각은 명시된 시간대에서 UTC로 변환해 시작을 포함하고 끝은 제외합니다. [생성 예제](scripts/demo_v2.py)와 [두 경로의 최소 입력 예제](tests/temporal_fixture.py)를 참고하세요.

실습을 만든 뒤 첫 감시 창을 새 등록부로 재현할 수 있습니다. 후보 검토 실습을 선택했다면 아래 `$d`를 `reports/runs/review-demo/monitoring`으로 지정합니다.

```powershell
$d = 'reports/runs/demo'
.\.venv\Scripts\python.exe -m motorclaimlab monitor-v2 --reference "$d/study" --window "$d/window-0.json" --history "$d/history-0.json" --registry "$d/replay.sqlite" --output "$d/replay-first"
```

감시 창에는 `start`, `end`, `snapshot`과 `schema_version: 1`이 필요합니다. 이력 파일은 `{"schema_version":1,"windows":[]}`에서 시작합니다. 이후 창에는 채택한 각 폴더의 상대 경로 `path`와 manifest SHA-256 `digest`를 시간순으로 추가합니다. 한 연구의 이력을 이어갈 때는 같은 등록부와 같은 기준 연구를 사용하세요. 정정 시에는 `replaces`에 원래 감시 manifest의 SHA-256을 지정합니다. 정정한 창 이후에는 새 이력으로 다시 평가합니다.

| 종료 코드 | 의미와 다음 확인 |
| --- | --- |
| 0 | `PASS` · 해당 창의 기준을 충족함 |
| 2 | `REVIEW`, `PERFORMANCE_PENDING`, `INSUFFICIENT` · 입력 경보, 성능 저하, 라벨 미성숙, 표본 부족 또는 이력 충돌을 보고서에서 확인 |
| 3 | `RETRAIN_REQUESTED` · 연속 두 창에서 성능이 저하되어 요청을 등록하거나 기존 요청을 참조함 |
| 4 | `BLOCKED_DATA` · 시간·자료·이력 검증 차단 사유를 확인 |
| 1 | 실행 실패 · 경로와 파일을 확인. 잘못된 CLI 인수는 argparse가 별도로 2를 반환하므로 완료 manifest도 확인 |

시간순 설명의 입력은 `policy_ids` 대신 문자열 배열 `observation_ids`를 사용합니다. 예제의 `cases.json`에서 번들 연결 방식을 확인할 수 있습니다. 점별 구간은 학습 창의 달력 블록을 재표집합니다. 감시는 첫 시나리오의 잠긴 규칙을 사용합니다. 입력 변화만으로 재학습 요청을 만들지 않습니다.

## 확인된 데이터 범위

OpenML 원본 **678,013행·12열**, 청구 **36,102건**, 노출 합계 **358,499.445년**을 확인했습니다. 1년 초과 노출 1,224행과 4건 초과 청구 9행을 임의로 자르지 않고 보존합니다. SHA-256은 `a45363e056e2ea56408b38eeb9d4d04d7f6c6982eb7a14ed5e807c7c71807cdd`입니다.

고정 seed `20261101`의 정책 ID 해시 분할은 학습 406,061행 / 검증 136,283행 / 테스트 135,669행입니다. 관측 날짜를 대체하는 분할이 아닙니다.

## 검증 명령

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check src tests scripts
.\.venv\Scripts\python.exe -m ruff format --check src tests scripts
.\.venv\Scripts\python.exe -m build --no-isolation
.\.venv\Scripts\python.exe scripts/check_distribution.py
.\.venv\Scripts\python.exe scripts/check_evidence.py
.\.venv\Scripts\python.exe scripts/check_presentation.py --renderer-ref 6efb433791c012e273ef12a6a6fcb28dfd525b51
```

자동 테스트는 직접 작성한 합성 자료로 실행하며 네트워크를 사용하지 않습니다. 실제 공개 자료 실험과 브라우저 검증은 [실행별 검증 상태](docs/STATUS.md)에서 구분합니다.

`check_evidence.py`는 Git 체크아웃에서 실행하며 실제 Git blob과 공개 증거의 SHA-256을 대조합니다. 이 검사는 바이트 일치만 확인하며 자료 권리·저자·과학적 타당성을 인증하지 않습니다.

`check_presentation.py`는 보존된 v3.1 표현의 동결 입력·산출물을 현재 Git blob과, renderer 소스는 명시한 당시 커밋과 대조합니다. `--renderer-ref`를 생략하면 현재 소스를 엄격히 대조하므로 v3.2 소스와 기존 v3.1 manifest의 조합은 실패합니다. 전체 Git 이력이 필요하며 검사기는 자동 fetch를 하지 않습니다. 이전 renderer 3.2의 표본 노출 표시와 별도 manifest 검증은 [SAMPLED_POPULATION_VALIDATION.md](docs/SAMPLED_POPULATION_VALIDATION.md)에 기록합니다. [표현 개선 설계](docs/PRESENTATION_V3.md)와 [읽기 동선의 보완](docs/AUDIT_CLOSURE_V3_1.md)은 기존 실험의 모델 선택·평가와 구분됩니다. 이전 v2·v3·v3.1 산출물과 manifest는 보존합니다.

## 연구 경계

자료는 과거 프랑스 자동차보험 벤치마크입니다. 현재 한국 보험시장의 성능·수익·업무 절감이나 미래 시점 일반화는 입증하지 않습니다. 예측값으로 보험료, 인수 여부 또는 보험금 지급을 결정하지 않습니다.

Original project code is licensed under MIT. Dataset and referenced documentation have separate terms; see [DATA_SOURCE](docs/DATA_SOURCE.md).
