# MotorClaimLab v2 구현 설계서

> 구현을 시작할 때 `superpowers:subagent-driven-development` 또는 `superpowers:executing-plans`를 적용한다. 체크박스는 구현 작업과 검증 증거를 추적한다.

**목표** — 비용 정책 비교, 건별 설명, 시간순 감시 및 승인된 재학습 후보를 기존 연구와 함께 실행할 수 있게 한다.

**구조** — 통계 계산과 상태 판정은 순수 함수로 두고, v2 실행부가 입력 스냅샷, 선택 잠금과 완료 산출물을 관리한다. `policy_proxy`를 첫 수직 증분으로 제공하고 합성 시간순·고액 청구 경로를 붙인다.

**기준** — 2026-12-07 KST, `main` `6d76b47a571e3252e7430d9d38f0e8604c1739cc`, Python 3.12/3.13, 기존 NumPy·pandas·SciPy·scikit-learn과 표준 라이브러리. [상위 v2 설계](../../MOTORCLAIMLAB_V2_DESIGN.md) · [기존 연구 설계](../../DESIGN.md) · [자료 계약](../../DATA_SOURCE.md)

## 공통 계약

- 기존 CLI와 결과/선택 검증, 학습 전처리, 노출 가중 빈도 평가, 기본 시드 `20261101`, 정책 ID 해시 `60/20/20`, 모델 단순성 순서 및 동결 증거를 회귀 기준으로 둔다. 새 파일에 의한 소스 지문 변경은 provenance에 기록한다. 아카이브 해시는 고정되어야 한다.
- 빈도 입력은 기존 12열 계약을 사용한다. 양의 노출 원본 행을 그대로 보존하며 `IDpol`, `ClaimNb`, `Exposure`와 타깃 파생값은 공변량에서 제외한다. 분류는 별도 라벨·피처 계약을 사용한다. 관측일·금액의 실증 경로는 별도 승인 데이터가 들어올 때 열린다.
- 모든 기준과 후보를 테스트 점수·결과 산출 전에 고정한다. 결정 해시에는 스키마·알고리즘 버전을 넣고 시각과 실행 시간을 제외한다. 동일 환경에서 행 재배열 시 선택·멤버십 digest 정확 일치, 동일 lockfile의 환경 간 실수는 `rtol=1e-8`, `atol=1e-10`을 적용한다. 용도별 난수 시드는 UTF-8 `version:root_seed:purpose`의 SHA-256 선두 4바이트를 big-endian 정수로 해석한다.
- 바이트 상한을 둔 로컬 스냅샷만 읽는다. 경로는 명시된 디렉터리 내부에서 해석하고 파일의 의미와 해시를 같은 바이트에서 검증한다. `reports/runs/` 아래 새 경로와 `tmp_path`를 사용한다. 원본·명부·건별 기록·모델은 로컬에 두고 스키마가 허용한 집계만 공개한다.
- 개발 증분마다 독립 기대값을 먼저 작성해 RED를 관찰하고, 같은 테스트의 GREEN 및 전체 스위트를 기록한다. 실행 기록에는 명령·버전·종료 코드·소스/코드 해시·제한을 남긴다. 외부 설치와 네트워크 실행이 없는 합성 검증을 기본으로 한다.

아래 단계별 명령의 `python`은 프로젝트 가상환경 인터프리터를 뜻한다. Windows PowerShell에서는 `.\.venv\Scripts\python.exe`를 사용한다.

## 파일 구조와 증분 의존성

| 작업 | 생성 또는 수정 경로 | 독립 인수 산출물 |
| --- | --- | --- |
| 0 | 기존 `.github/workflows/ci.yml`, `tests/`, `scripts/check_*.py`를 기준선으로 실행 | 증거 해시 및 기존 패키지 계약 |
| 1 | `src/motorclaimlab/decision.py`, `tests/test_v2_decision.py` | 점수·비용·용량·임계치 순수 계산 |
| 2 | `src/motorclaimlab/v2_study.py`, `v2_bundle.py`, `v2_report.py`, 기존 `__main__.py`, `tests/test_v2_study.py`, `tests/test_v2_bundle.py`, `docs/schemas/v2-bundle.v1.schema.json` | 비용 비교를 담은 첫 `study-v2` 실행 및 검증된 리포트 |
| 3 | `src/motorclaimlab/explain.py`, `audit.py`, `models.py`, `__main__.py`, `tests/test_v2_explain.py`, `tests/test_v2_audit.py` | 건별 `explain-v2`와 계산·검토 이벤트 양식 |
| 4 | `src/motorclaimlab/temporal.py`, `v2_study.py`, `tests/test_v2_temporal.py` | 시간순 검증 입력과 합성 고액 청구 실행 |
| 5 | `src/motorclaimlab/monitoring.py`, `v2_registry.py`, `__main__.py`, `tests/test_v2_monitoring.py`, `tests/test_v2_registry.py` | `monitor-v2`, 상태 및 단일 요청 등록 |
| 6 | `src/motorclaimlab/v2_candidate.py`, `v2_registry.py`, `__main__.py`, `tests/test_v2_candidate.py` | 승인된 `candidate-v2`, 승격·복귀 증거 |
| 7 | `tests/test_v2_cli.py`, `docs/schemas/v2-bundle.v1.schema.json`, README/STATUS의 해당 구역 | 세 환경 `verification` 및 증거 기록 |

`0 → 1 → 2` 뒤 3과 4의 모듈 테스트는 병행할 수 있다. 4가 시간 블록·청구 점수 계약을 공급하면 3의 해당 경로를 연결한다. 5는 2의 봉인과 4의 시점 계약, 6은 5의 요청 등록에 의존한다. `__main__.py`와 공유 스키마의 연결 변경은 순차 반영한다.

## 구현 시 우선 검토할 실패 모드

- 검증 최저 점수 임계치와 전건 조사 정책의 테스트 결과가 달라진다. 작업 1에서 정책 타입을 고정한다.
- 테스트 라벨이 바뀌면 입력 해시만 변경된다. 작업 2에서 결정 해시와 평가 경계를 계측한다.
- 확률이 0 또는 1로 포화되거나 봉인 이벤트를 변조하면 건별 설명 또는 감사 근거를 잃는다. 작업 3에서 검증한다.
- 창의 라벨이 미성숙하거나 직전 창이 정정되면 성능 판정과 요청 자격이 바뀐다. 작업 4·5에서 시간·이력 계약을 검증한다.
- 중복·중단 실행과 신뢰할 수 없는 승인 파일은 이중 후보 적합과 홀드아웃 재사용을 유발한다. 작업 5·6에서 원자적 예약과 승인 검증을 시험한다.

## 작업 0. 기존 동작을 기준선으로 확보

- [ ] `git status --short --branch`, `git rev-parse HEAD`와 설치 환경 버전을 기록한다. 기존 `test_experiment`, `test_experiment_provenance`, `test_training_stability`의 선택 순서와 소스 계약을 확인한다.
- [ ] 아래 최종 검증 명령을 기존 코드에 실행한다. 선택 테스트에 고정 학습/검증 입력, 독립 해시 오라클과 정확한 환경별 지표를 남긴다. Windows 로컬 및 GitHub 세 작업의 결과를 따로 기록한다.
- [ ] 비교 기준에 3개 모델 순서, `check_evidence.py`의 10개 기존 blob, `check_presentation.py`의 고정 renderer commit을 포함한다. 기존 합성 증거에 새 구현의 기대값을 덮어쓰지 않는다.

## 작업 1. 비용 정책과 정확한 동률 처리

**파일** — `decision.py`, `tests/test_v2_decision.py`.

**인터페이스**

```text
proxy_probability(rates: ndarray, exposure: ndarray) -> ndarray
select_policy(scores: ndarray, labels: ndarray, costs: CostMatrix,
              max_reviews: int, objective: Literal['cost', 'f1']) -> PolicyEvaluation
evaluate_policy(scores: ndarray, labels: ndarray, costs: CostMatrix,
                policy: Policy, max_reviews: int) -> PolicyEvaluation
```

`CostMatrix`는 `tn`, `fp`, `fn`, `tp`의 비음수 최소 비용 단위 정수다. `Policy`는 `kind=THRESHOLD|ALL|NONE`과 대응하는 `threshold=float|null`을 가진다. `PolicyEvaluation`은 정책, 혼동 행렬, 정수 비용, 조사 수·비율, `capacity_breach`, F1 또는 정의 불가 사유를 담는다. 입력 길이 불일치·빈 배열·비유한 값·논리값 비용을 거부한다. 비용과 F1 동률은 정수 총합 및 분수의 정수 교차곱으로 비교한다.

- [ ] `test_six_policy_oracle`, `test_tied_scores_and_capacity_match_bruteforce`, `test_all_differs_from_validation_minimum_on_holdout`를 먼저 작성한다. 6행 기대값은 `t=.08`, 비용 `4`, 조사 `4`, F1 정책 `.65`, `.50` 비용 `11`, 이론 `.10` 비용 `13`, `ALL=6`, `NONE=20`이다. 검증 점수 `[.2,.3]`와 테스트 점수 `.1`에서 `ALL`의 선택과 `.2` 임계치의 제외를 확인한다.
- [ ] `python -m pytest -q tests/test_v2_decision.py`의 RED를 기록한다. NaN·잘못된 라벨·용량 0·단일 클래스의 출력 계약을 포함한다.
- [ ] 점수는 `-expm1(-rate*exposure)`로 계산한다. 빈도·노출은 유한 양수, 곱은 유한이어야 한다. 정책 탐색은 점수 그룹별 누적 혼동 행렬로 한 번 계산한다. 같은 목적값에서는 조사 수가 가장 적은 정책을 고르고 이후 `NONE → 임계치 내림차순 → ALL`로 구분한다. 검증 양성 0건의 F1 정책은 `NO_POSITIVES`로 보류한다. 이론 비교값은 `fp-tn>0`과 `fn-tp>0`일 때만 정의한다. 용량 비율은 basis point 정수로 받아 `행 수 × bps // 10000`으로 환산한다. 용량을 초과한 고정 비교 정책도 위반 상태와 함께 표시한다.
- [ ] 같은 명령의 GREEN과 전체 스위트를 확인한다. 작업 2에는 점수 함수와 검증이 끝난 정책 객체를 넘긴다.

## 작업 2. 첫 `study-v2` 실행과 선택 잠금

**파일** — `v2_study.py`, `v2_bundle.py`, `v2_report.py`, `__main__.py`, `tests/test_v2_study.py`, `tests/test_v2_bundle.py`, `docs/schemas/v2-bundle.v1.schema.json`.

**인터페이스** — `run_study(input_path: Path, config_path: Path, output_dir: Path) -> dict`, `load_bundle(run_dir: Path, expected_kind: str) -> VerifiedBundle`, `render_study(results: dict, output_dir: Path) -> None`. `VerifiedBundle`은 종류, 검증된 manifest와 읽은 산출물 바이트를 가진다. 기존 `load_source_snapshot`, `split_frame`, `fit_models`, `evaluate_predictions` 및 `saved_contract.load_saved`를 재사용한다.

설정에서 `schema_version`, `track`, `seed`, 비용 `scenarios`, `capacity`의 타입·필수 필드를 검사한다. 처음에는 `track=policy_proxy`를 연결한다. 세 빈도 모델과 비용 시나리오별로 `0.5`, 이론값, 검증 비용/F1 최적, `ALL`, `NONE`의 검증 정책을 작성한다. 그 다음 테스트 점수로 재평가한다. 리포트는 빈도 지표와 정책 비교를 단위별 표에 표기하고, Brier·AP·ROC-AUC·F1 및 정책 간 비용 차이 쌍체 구간을 낸다. 단일 클래스, 분모 0, 구간 미충족은 `null`과 사유가 동행한다.

| 파일 | 최초 고정 내용 |
| --- | --- |
| `policy-selection.json` | 검증 멤버십 digest·학습/검증의 정규 입력 digest, 시나리오 설정·용량·모델 ID, 기준 정책과 선택 임계치. 이 결정 페이로드의 SHA-256으로 `decision_digest` 생성 |
| `decision-results.json` | 잠근 정책의 검증·테스트 평가, 포아송 성능, 시나리오·지지도·구간 정의, 제한 |
| `manifest.json` | `schema_version`, `kind`, 결정·입력·코드·설정·lockfile 해시, 분할과 실행 환경, 모든 발행 산출물의 경로·크기·해시 |
| `execution.json` | 상태, 명령, 소요 시간, 종료 코드와 오류 사유. 결정 페이로드 밖에 둠 |

`scenarios`에는 고유 `id`, `cost_unit`과 정수 `tn`, `fp`, `fn`, `tp`가 들어간다. `capacity`는 `null`(무제한), `max_reviews` 또는 `max_review_rate_bps` 중 하나다. 비용 차이 구간의 각 재표집에서는 동일 계약 그룹과 라벨을 두 정책에 적용하고 단위당 비용 분모를 다시 합산한다. 기존 v1 `run_identity`는 전체 소스와 테스트 청구 합계도 포함하므로 v2 결정 digest에 사용하지 않는다.

- [ ] `test_policy_is_locked_before_test_scoring`, `test_test_label_mutation_changes_only_provenance_and_test_results`, `test_no_overwrite_or_partial_bundle`을 먼저 작성한다. 스파이로 테스트 예측과 테스트 라벨 접근 시점을 검사한다. 기존 파서의 전체 입력 유효성 확인은 허용하되 모델 적합·정책 최적화에 테스트 자료가 전달되면 실패다.
- [ ] `python -m pytest -q tests/test_v2_study.py tests/test_v2_bundle.py` RED를 확인한다. 중복 JSON 키·비유한 수·변조 바이트를 거부하고 행 순서만 바꾸면 결정 digest가 일치해야 한다.
- [ ] 새 출력 디렉터리를 배타적으로 예약한다. 로컬 임시 파일을 완성한 후 같은 파일시스템에서 각 파일을 발행하고, 완료 `execution.json`의 해시를 포함하는 `manifest.json`을 마지막에 발행한다. `load_bundle`은 경로 이탈, 누락, 종류 불일치, 해시 불일치, 완료 상태 부재를 거부한다. 완료 뒤에는 파일을 변경하지 않는다. 렌더러에는 허용된 집계만 전달하고 HTML을 이스케이프한다.
- [ ] `study-v2 --input PATH --config PATH --output NEW_DIR`를 lazy dispatch로 연결한다. 기존 CLI와 v1 결과 구조를 변경 없이 통과시키고, 같은 테스트 명령 및 전체 스위트에서 GREEN을 기록한다.

## 작업 3. 건별 모델 설명과 봉인된 감사 이력

**파일** — `explain.py`, `audit.py`, `models.py`, `__main__.py`, `tests/test_v2_explain.py`, `tests/test_v2_audit.py`.

**인터페이스** — `explain_point(model, row: DataFrame, background: DataFrame, weights: ndarray) -> PointExplanation`, `estimate_intervals(study: VerifiedBundle, cases: DataFrame, draws: int, seed: int) -> list[CaseIntervals]`, `run_explain(study_dir: Path, case_list: Path, output_dir: Path) -> dict`, `verify_events(events: list[dict], trusted_head: str) -> None`. `PointExplanation`은 원시 점수 척도, 기준값, 전체 원천 기여, 보고용 상위 3개·기타 합과 상태를 가진다.

- [ ] `test_glm_groups_one_hot_and_reconstructs`, `test_hgb_two_feature_shapley_oracle`, `test_interval_gate_and_raw_logit_saturation`, `test_review_bundle_rejects_changed_previous_event`를 먼저 작성한다. 두 피처 함수 `g(x)=x1+2*x2+3*x1*x2`, 참조 `(0,0)`, 대상 `(1,1)`의 기대 기여는 `(2.5,3.5)`, 기준 `0`이다. 실제 HGB 합성 예제도 `abs(base+sum(phi)-g(x))<=1e-8`을 검사한다.
- [ ] `python -m pytest -q tests/test_v2_explain.py tests/test_v2_audit.py` RED를 확인한다. 200회 중 189/190 유효 경계, 29/30 재표집 단위, 미지원 범주, 95% 구간의 임계치 접촉·교차, 기존 이벤트 위조를 테스트한다.
- [ ] 평균은 구조적 0, GLM은 학습 참조 대비 원천 피처 계수 합, HGB는 원천 피처 부분집합과 공개 `predict`의 가중 평균으로 정확한 경험적 Shapley를 구한다. `p` 포화에서도 분류 설명에는 `decision_function`의 원시 로짓을 사용한다. 수치 임계치의 판단 불확실성은 `lo < threshold <= hi`이며 `ALL`·`NONE`에는 비적용이다. 학습 전체의 관측 범위와 범주에서 범위 이탈을 판단한다. HGB는 최대 512개 부분집합과 64개 참조이므로 점 추정 1건당 최대 32,768개 모델 입력이다. 초기 호출 상한은 5건, 배치는 2,048개 입력으로 설정하며 큰 요청은 나눠 실행한다.
- [ ] 참조와 대상을 고정하고 학습 계약 그룹만 재표집한다. `models.py`에서 모델 한 종류의 적합을 호출할 수 있도록 기존 생성과 적합 경로를 공유한다. 기존 `fit_models`의 세 모델 순서·전처리·하이퍼파라미터·가중치를 회귀 테스트로 확인한다. 시간순 경로는 작업 4의 달력 블록을 사용한다. 기본 반복 200회, 유효 190회, 재표집 단위 30개에서 재적합된 모델은 모든 대상에 재사용한다. 축소 CI는 테스트용 설정으로 경계 제어와 실행을 확인한다. 점 추정·구간·검토 상태의 분리, 확률 변환 단계 및 사유 코드를 고정한다.
- [ ] `explain-v2 --study DIR --cases PATH --output NEW_DIR`는 봉인된 학습 스냅샷과 설정으로 재현할 수 있는 모델만 사용한다. 케이스 목록은 로컬 관측 키와 연구 ID만 받으며 일치하는 로컬 원천과 대조한다. 건별 계산·검토 이벤트를 여러 번들에 이어 붙일 때 이전 완료 digest, 설명·임계치 잠금 digest, HMAC 참조와 역할을 연결한다. 독립 보관한 head의 검증이 성공한 이벤트만 열람한다.
- [ ] 같은 테스트와 전체 스위트가 통과하고 공개 집계의 케이스 ID·건별 예측·기여 상세가 0개인지 확인한다. GLM 오라클은 절편 `−3`, 범주 계수 A=`.4`/B=`−.2`, 수치 계수 `.5`, 참조 `(A,0),(B,2)`의 가중치 `.25,.75`, 대상 `(A,1)`에서 기준 `−2.30`과 기여 `+.45,−.25`를 추가로 확인한다. 합성 고액 청구의 실제 호출은 작업 4 후 추가한다.

## 작업 4. 시간순 자료와 합성 고액 청구 경로

**파일** — `temporal.py`, `v2_study.py`, `explain.py`, `tests/test_v2_temporal.py`.

**인터페이스** — `load_temporal(manifest_path: Path, *, require_mature: bool) -> TemporalSnapshot`, `chronological_split(snapshot: TemporalSnapshot, windows: WindowPlan) -> dict[str, DataFrame]`, `resampling_blocks(frame: DataFrame, window: WindowSpec) -> tuple[ndarray, ...]`. `TemporalSnapshot`은 내용 해시와 UTC `snapshot_as_of`, 정규 관측·샘플 지지도, 허용 열과 라벨 성숙 상태를 가진다. `WindowPlan`에는 `train`, `validation`, `performance_reference`, `test`의 반개구간과 명시된 격리 기간이 있다.

- [ ] `test_temporal_half_open_and_embargo`, `test_group_or_availability_leakage_rejected`, `test_pending_label_stays_pending`, `test_openml_has_no_temporal_result`와 합성 고액 CLI 테스트를 작성한다. 경계 시각은 다음 창에만 포함되며 늦은 피처·미래 라벨·분할 간 중복 그룹은 적합/평가 호출 전에 처리되어야 한다.
- [ ] `python -m pytest -q tests/test_v2_temporal.py tests/test_v2_study.py tests/test_v2_explain.py` RED를 확인한다. 기존 빈도 열과 시간 메타데이터를 분리한다. 기존 빈도 검증에는 12열 view만 넘기고 학습용 계약군 ID의 중복을 digest로 확인한다.
- [ ] 명시 시간대 → UTC 변환, `feature_available_at <= score_at <= outcome_start < outcome_end`, `score_at <= snapshot_as_of`를 검사한다. `label_available_at`이 실제 가용 시각으로 주어지면 결과기간 끝과 스냅샷 사이인지 검증한다. 미성숙 라벨은 값·시각 `null`로 보존하고 완결되지 않은 평가를 보류한다. 다음 창 이전까지 필요한 앞 창 라벨이 성숙하도록 시간 간격을 검증한다. 학습 참조와 성능 기준 창의 집계를 별도로 기록한다.
- [ ] `claim_severity` 초기 구현에 합성 출처 선언과 시점상 허용된 피처 목록을 요구한다. 정규 로지스틱 회귀의 학습 전처리와 `decision_function`을 같은 모델 객체에 묶는다. `L`, 통화, 성숙 기준 값, 손해액 정산 정의를 설정에 잠그고 동일 검증 비용 모듈을 호출한다. 현행 ARFF를 이 경로로 입력하면 차단 사유를 출력한다.
- [ ] 같은 테스트와 전체 스위트 통과 후, `reference.json`에 모델·대상·스코어 버전 및 고정 학습 분포, 선택과 분리된 `performance_reference`의 성숙 지표를 발행한다. PSI/KS 계산에 필요한 참조 관측과 성능 구간용 블록 자료는 제한된 로컬 산출물로 보낸다.

## 작업 5. 감시와 요청 등록

**파일** — `monitoring.py`, `v2_registry.py`, `__main__.py`, `tests/test_v2_monitoring.py`, `tests/test_v2_registry.py`.

**인터페이스** — `psi(reference_counts: ndarray, current_counts: ndarray) -> float`, `ks_distance(reference: ndarray, current: ndarray) -> float`, `evaluate_window(reference: VerifiedBundle, window: TemporalSnapshot, history: tuple[VerifiedBundle, ...]) -> MonitorDecision`, `register_request(registry_path: Path, decision: MonitorDecision) -> RequestReceipt`. `MonitorDecision`은 데이터·입력·성능 신호, 최종 상태, 채택된 이전 창 digest, `decision_id`, 요청 자격을 가진다.

- [ ] `test_psi_ks_by_hand`, `test_input_alert_retained_while_labels_pending`, `test_performance_only_two_windows_requests_retrain`, `test_gap_or_correction_changes_decision`, `test_concurrent_requests_register_once`를 먼저 작성한다. PSI 동일 버킷 `0`과 `[80,20]` 대 `[60,40]`의 상위 설계 계산, KS `0.5`를 `1e-12` 이내로 확인한다. 입력 변화만, 미성숙 성능, 성능만 저하, 이력 수정·누락·겹침을 분리한다.
- [ ] `python -m pytest -q tests/test_v2_monitoring.py tests/test_v2_registry.py` RED를 기록한다. 빈 창·상수 피처·두 클래스 지지도 부족, 공급된 점수의 챔피언/스냅샷 출처 불일치를 포함한다.
- [ ] 학습 분포의 버킷을 재사용하고 PSI는 각 버킷에 `.5`를 더한 뒤 창별 분모로 나눈다. KS는 점수와 수치 입력의 양측 ECDF 거리다. 초기 설정값은 주의·심각 순으로 PSI `.10/.25`, KS `.10/.20`이며 최소 창 1,000행, 빈도 성능 200 노출년, 분류 성능 클래스별 50건이다. 성능 저하는 성숙 빈도 편차의 `max(.01, 기준×.10)` 이상 악화 또는 설정된 청구 비용 기준 초과와 변화량 구간 하한 `> 0`을 조합한다. 최종 상태 우선순위는 `BLOCKED_DATA → RETRAIN_REQUESTED → REVIEW → PERFORMANCE_PENDING → INSUFFICIENT → PASS`다. 하위 신호는 집계에 보존한다. `decision_id`에 현재 창의 고정 입력과 채택된 직전 창 digest를 결합하고, 재발행을 차단할 `episode_id`에는 챔피언/참조/연속 위반 시작 창을 넣는다.
- [ ] 로컬 SQLite 등록부에서 한 쓰기 트랜잭션으로 최신 이력, 해당 episode와 열린 요청을 대조한다. `(연구 범위, episode_id)`의 요청 유일성과 연구 범위당 열린 요청 한 건을 각각 제약으로 보장한다. 등록 커밋 뒤 번들 발행 전에 중단된 실행은 동일 `request_id`를 읽어 산출물만 다시 생성한다. 정정으로 열린 요청의 근거가 사라지면 무효화 이벤트를 남기고 후보 소비를 막는다. 적합·파일 렌더링 중에는 쓰기 트랜잭션을 보유하지 않는다.
- [ ] `monitor-v2 --reference DIR --window PATH --history PATH --registry PATH --output NEW_DIR`를 연결한다. `--history`는 채택된 창과 정정 계보를 선언한 로컬 JSON 파일이다. 합성 첫 경로에서는 `--window`의 시점 검증된 피처를 봉인 모델로 점수화한다. 모델을 재생할 경우 기존 학습 스냅샷과 설정만 사용하며 감시 행은 예측에만 전달한다. 공급된 점수를 읽는 경로는 관측·모델·시점·피처 스냅샷의 바인딩을 검증할 수 있을 때 추가한다. 반환은 `0` 통과, `2` 검토/보류, `3` 재학습 요청, `4` 데이터 차단, `1` 실행 실패로 하고 집계 완료 manifest로 파서 오류와 구별한다. 같은 테스트와 전체 스위트의 GREEN을 확인한다.

## 작업 6. 승인된 후보 실행과 승격 증거

**파일** — `v2_candidate.py`, `v2_registry.py`, `__main__.py`, `tests/test_v2_candidate.py`.

**인터페이스** — `run_candidate(request_path: Path, approval_path: Path, registry_path: Path, input_path: Path, config_path: Path, output_dir: Path) -> dict`, `record_model_review(registry_path: Path, review_path: Path) -> dict`. 후보 적합 전에 등록부가 요청과 승인, 평가 기간 및 홀드아웃 사용 상태를 대조한다. 검증된 후보와 챔피언을 같은 미래 홀드아웃에서 비교하고 `candidate-evaluation.json`·승인 판단 증거를 발행한다.

- [ ] `test_invalid_or_superseded_approval_fits_zero_times`, `test_same_approved_request_reserves_one_candidate`, `test_used_holdout_is_rejected`, `test_candidate_metrics_pair_identical_population`, `test_promotion_and_rollback_require_separate_roles`를 먼저 작성한다. 변조 승인·만료·잘못된 역할·다른 요청·다른 데이터 범위의 적합 호출은 각각 0회다.
- [ ] `python -m pytest -q tests/test_v2_candidate.py tests/test_v2_registry.py` RED를 기록한다. 승인 파일이 스스로 역할을 선언한 값은 권한 근거로 쓰지 않는다. 연구 관리자가 별도 권한으로 관리하는 로컬 승인 기록과 승인 payload digest를 대조한다. 테스트의 승인 역할은 합성 fixture에서 구성한다.
- [ ] `candidate-v2 --request PATH --approval PATH --registry PATH --input PATH --config PATH --output NEW_DIR`에서 승인 범위 내 스냅샷·코드 설정과 이전 홀드아웃/감시 창 중복을 검사한다. 등록부에서 요청·승인을 한 후보 예약으로 소비한다. 테스트 점수를 보기 직전에 홀드아웃 사용을 기록한다. 평가 전 실패는 별도 확인을 거쳐 같은 봉인 설정으로 재개하고, 평가가 시작된 뒤 실패하면 새 홀드아웃으로 재승인한다.
- [ ] 테스트를 열기 전에 기록한 비열등 한계와 필수 용량·보정·집단·설명 조건을 비교 집계로 출력한다. 승격과 복귀의 로컬 입력 경로 `review-v2 --registry PATH --review PATH --output NEW_DIR`는 `record_model_review`를 호출한다. `PROMOTE`·`ROLLBACK` 요청은 별도 책임자의 신뢰된 승인 기록, 기존 챔피언 예상 ID, 후보/복귀 대상 ID와 완료 증거 해시가 일치할 때 트랜잭션으로 반영한다. 합성 초기 비열등 기준은 후보-챔피언 주지표 차이 95% 상한이 챔피언 지표의 `+2%` 이내다. 사업 기준은 사용 사례별 승인 설정으로 받는다.
- [ ] 같은 테스트와 전체 스위트가 통과하고 승인 없는 적합·중복 후보·홀드아웃 재사용이 각각 0건인지 확인한다.

## 작업 7. 통합 검증과 구현 완료 기준

- [ ] `tests/test_v2_cli.py`에서 합성 `study-v2 → explain-v2 → monitor-v2 → candidate-v2`를 임시 디렉터리와 별도 registry로 실행한다. 시간순 정상 창, 미성숙, 2회 성능 악화, 승인 성공과 거부에 해당하는 상태·종료 코드·manifest가 모두 맞아야 한다. 동일 선행 입력의 재실행과 동시 실행, 잘못된 CLI 인수의 코드도 확인한다.
- [ ] 공개 스키마 필드를 허용 목록으로 검증하고 건별 ID·스코어·원본·적합 파일의 집계/배포 포함이 0건임을 확인한다. 테스트 스코어 교란의 어떤 영향도 모델, 정책, 참조, 승인된 설정으로 역전파되지 않는지 확인한다.
- [ ] 프로젝트 루트에서 다음 명령을 실행한다. 기존 `.venv`를 사용하고, 빌드·배포 검사에 새 임시 체크아웃을 사용할 수 있다.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check src tests scripts
.\.venv\Scripts\python.exe -m ruff format --check src tests scripts
.\.venv\Scripts\python.exe scripts/check_evidence.py
.\.venv\Scripts\python.exe scripts/check_presentation.py --renderer-ref 6efb433791c012e273ef12a6a6fcb28dfd525b51
.\.venv\Scripts\python.exe -m build --no-isolation
.\.venv\Scripts\python.exe scripts/check_distribution.py
```

- [ ] `verification`의 Linux 3.12·3.13, Windows 3.12 세 작업이 완료됐는지 확인한다. 이전 동결 결과를 수정하지 않고 새 실행의 로그·해시·한계를 기록한다. 재현성, 수치 오라클, 누수, 감사 위조, 등록부 동시성, 승인 조건을 각각 결과 기록에 매핑한다.
- [ ] 통과한 증분 단위로 파일을 제한해 커밋한다. 최종 README/STATUS에는 실제 통과한 명령과 연구 범위를 기록한다. 비용·경보 숫자는 합성 예시이며, 실제 고액 청구·시간순 성능에 대한 증거는 별도 자료의 검증 결과에 한정한다.
