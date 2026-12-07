# MotorClaimLab

2026-11-16 개선본은 학습 파일을 읽는 바이트와 해시를 결합하고, 새 저장 결과를 선택 기록과 대조합니다. 지표별 노출량 분모와 bootstrap 구간을 보류하는 조건은 [개선본 검증 기록](docs/EXPOSURE_PROVENANCE_20261116.md)에 정리했습니다.

Renderer 3.4 adds a partition review index: net versus absolute group gaps, largest under/over differences, support shares and fail-closed saved-total reconciliation. [Read the new frozen-aggregate report](docs/evidence/presentation-v3-4/report.html) and [validation/measurement limits](docs/COMPETITIVE_DEPTH_20261106.md). Historical model results are unchanged.

**자동차보험 청구 빈도를 분석하고 모델의 오차와 한계를 설명하는 재현 가능한 연구 프로젝트.**

보험 가입 기간이 다른 계약을 공정하게 비교하면서, 단순 평균·포아송 회귀·부스팅 모델의 예측과 집단별 과소·과대예측을 평가합니다. 채용 포트폴리오를 위한 개인 프로젝트이며 KB손해보험 또는 다른 보험사의 의뢰·검증·운영 시스템이 아닙니다.

현재 단계: **전체 678,013행의 동결 실험을 보존한 renderer 3.4**. 새 증분의 로컬 전체 **167개 테스트**와 lint/format이 통과했습니다. [명령·한계와 공개 제품 적용 근거](docs/COMPETITIVE_DEPTH_20261106.md)를 확인하세요. 이전 renderer 3.1의 [실제 Windows·Linux CI 3개 작업](https://github.com/KIMJINWOO0548/MotorClaimLab/actions/runs/41228214013)은 역사적 증거이며 새 증분의 원격 CI는 최종 작업 기록에서 구분합니다. 검증 분할에서 선택한 부스팅 모델의 테스트 포아송 편차가 평균 기준 모델 대비 **8.21% 낮았습니다**. 과거 프랑스 자료의 고정 분할 결과이며 업무 효과를 주장하지 않습니다.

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

### v2 건별 설명과 검토 이력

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

자동 테스트는 직접 작성한 합성 자료로 실행하며 네트워크를 사용하지 않습니다. 실제 공개 자료 실험과 별도입니다. 브라우저 접근은 URL 정책으로 차단되어 실제 브라우저 접근성 검사는 미실행입니다. 다른 서버나 브라우저 경로로 우회하지 않았습니다.

`check_evidence.py`는 Git 체크아웃에서 실행하며 실제 Git blob과 공개 증거의 SHA-256을 대조합니다. 이 검사는 바이트 일치만 확인하며 자료 권리·저자·과학적 타당성을 인증하지 않습니다.

`check_presentation.py`는 보존된 v3.1 표현의 동결 입력·산출물을 현재 Git blob과, renderer 소스는 명시한 당시 커밋과 대조합니다. `--renderer-ref`를 생략하면 현재 소스를 엄격히 대조하므로 v3.2 소스와 기존 v3.1 manifest의 조합은 실패합니다. 전체 Git 이력이 필요하며 검사기는 자동 fetch를 하지 않습니다. 현재 renderer 3.2의 표본 노출 표시와 별도 manifest 검증은 [SAMPLED_POPULATION_VALIDATION.md](docs/SAMPLED_POPULATION_VALIDATION.md)에 기록합니다. [표현 개선 설계](docs/PRESENTATION_V3.md)와 [읽기 동선의 보완](docs/AUDIT_CLOSURE_V3_1.md)은 기존 실험의 모델 선택·평가와 구분됩니다. 이전 v2·v3·v3.1 산출물과 manifest는 보존합니다.

## 연구 경계

자료는 과거 프랑스 자동차보험 벤치마크입니다. 현재 한국 보험시장의 성능·수익·업무 절감이나 미래 시점 일반화는 입증하지 않습니다. 예측값으로 보험료, 인수 여부 또는 보험금 지급을 결정하지 않습니다.

Original project code is licensed under MIT. Dataset and referenced documentation have separate terms; see [DATA_SOURCE](docs/DATA_SOURCE.md).
