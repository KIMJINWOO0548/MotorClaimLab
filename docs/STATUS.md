# Status

## v2 합성 시간순 연구와 검토 화면

검증 잠금, 로컬 건별 설명, 합성 시간순 빈도 및 고액 청구 분류, 감시와 재학습 요청을 연결한다. [모니터링 화면](index.html)에서 비용·조사량·분포를 비교할 수 있다. 기본 실습은 요청 발행에서 멈춘다. [승인된 후보 평가](V2_REVIEW_WORKFLOW.md#승인된-후보-평가)와 승격·보류·롤백은 별도 로컬 명령이며 외부 배포를 수행하지 않는다. 기존 프랑스 자료의 지표는 다시 추정하지 않았다.

- 합성 고액 청구 예제를 실행했다. 검증 조사량은 299건, 테스트 조사량은 314건으로 300건 한도를 초과했다. 테스트를 본 후 규칙을 바꾸지 않았다. 두 건의 설명은 각각 학습 달력 블록 40개로 재적합 200회가 유효했다.
- 기준과 비교한 세 기간의 1,000건당 가정 비용 차이는 +12, +1,221, +3,594였다. 첫 구간은 0을 포함했다. 이후 두 번의 성능 저하가 검토와 요청 등록으로 이어졌다. 합성 생성 규칙으로 만든 상황이며 실제 보험 효과의 근거로 쓸 수 없다.
- [Stageshow 시연](../demo/stageshow/README.md)은 [공개 화면](index.html)의 집계로 데스크톱과 모바일 장면을 재구성한다. 새 합성 실행에서 생성한 공개 HTML과 저장소의 화면은 SHA-256이 일치했다. Chrome에서 320·390·768·1,024·1,280·1,440px로 비용·조사량·입력 분포 전환, 내부 링크와 본문 너비를 확인했다. [영상 확인 범위와 한계](../demo/stageshow/REHEARSAL.md)를 별도로 기록했다.
- Chrome 320px에서 실습 목차, 연구 비용, 건별 설명, 마지막 감시 화면 본문의 가로 넘침이 없었다. 키보드로 연구 목차에서 모델·보정 표를 펼치고 스크롤 영역에 진입했다. 표 자체의 좌우 이동이 필요한 경우가 있다. 전체 접근성 인증이나 외부 사용자 평가를 수행하지 않았다.
- 로컬 Ruff 검사와 포맷, 원본 증거 10개와 v3.1 표현 검증, wheel·소스 배포물의 로컬 데이터 제외 검사를 통과했다. 아래 과거 실행의 테스트 수와 CI 결과는 당시 버전에만 적용한다.
- 합성 실습을 도입한 `2ab5756`의 [verification](https://github.com/KIMJINWOO0548/MotorClaimLab/actions/runs/49003175027)은 Linux 3.12·3.13과 Windows 3.12에서 통과했다. [공개 비용 보고서](evidence/v2-synthetic-review/report.html)에는 합성 집계만 포함한다. [생성 조건과 해시](evidence/v2-synthetic-review/evidence.json)의 명령은 저장소 루트에서 새 출력 폴더를 사용하는 재현 예시다.

## Exposure and source provenance — 2026-11-16 KST

The separate improvement branch covers MC1–MC4 with exposure-specific totals, source capture bound to the model's parsed input, validated saved run/selection pairs, and bootstrap abstention. The Windows synthetic suite passed 257 tests. The frozen benchmark and existing browser artifacts were retained. See [the criterion mapping and verification](EXPOSURE_PROVENANCE_20261116.md) for exact coverage and limits.

## Audit and split-total integrity — 2026-11-09 UTC

Independent change on `improve/exposure-total-integrity-20261109` from accessible
remote base `69e0e85582530f77a99928beeb2ea09c8576ce3e`. Input audit now keeps
exact integer claim sums and rejects nonfinite aggregate exposure; split metadata
reuses the same validated totals. Normal and sampled population meanings, model
selection, frozen results and renderer/UI are preserved. Inaccessible
preservation files were not read or restored.

Actual local Linux/Python 3.12.14: baseline **167 passed**, independent new RED
**8 failed / 2 passed**, affected **53 passed**, full **177 passed**. Lint,
format, dependency and existing Git-blob/pinned-presentation checks passed.
See [scope, controller failure and unverified limits](POPULATION_TOTALS_2026-11-09.md)
and [aggregate-only evidence](evidence/population-totals-20261109/verification.json).
Commit/push/remote CI remain separate observations. No real-data accuracy or
full-pipeline arbitrary-precision support is claimed.

## Renderer 3.4 partition investigation — 2026-11-06 UTC

The report now exposes within-dimension cancellation, largest under/over count differences and saved-test support, with native links to all group tables. Invalid/incomplete totals suppress derived findings; overlapping dimensions are never summed. Models, data, split/selection and historical 8.21% model result are unchanged. The fresh-manifest browser-status correction reproduced RED, then **44 affected tests** and the final full suite **167 tests** passed (47.73 s during other host work), with lint/format passing. The new manifest says NOT_RUN at generation rather than inheriting a historical browser denial; browser results are recorded separately.

New saved-aggregate outputs are in [presentation-v3-4](evidence/presentation-v3-4/report.html), with 8 artifact hashes, 2 input hashes and 2 renderer-source hashes verified. All **50 previously tracked evidence files** remain byte-identical, including renderer 3.3. Local cost records (before/intermediate/final) are in [renderer-benchmark.json](evidence/competitive-depth/renderer-benchmark.json); they do not establish a speedup or competitor advantage. Actual Chrome checks passed with JavaScript disabled, native links/disclosures, 390 px layout and no remote requests; desktop/mobile captures were visually inspected. PDF pagination remains unverified. The public Evidently demo attempt failed before initial state capture, so reference workflow/performance remain NOT_RUN/blocked. See [complete scope and validation](COMPETITIVE_DEPTH_20261106.md). Commit/push/remote CI remain coordinator steps until confirmed.

## Renderer 3.3 descriptive error direction — 2026-11-06 UTC

HTML and Markdown segment tables now display signed observed-minus-predicted claim totals and textual direction with the existing support/Sparse context. This is a descriptive rendering of saved aggregates, without refitting or threshold selection. Full suite **152 passed**, new RED→GREEN cases **9**, Ruff lint/format passed. REA captured the public Evidently regression documentation and Replica's scoped matrix was actually executed. See [commands and limitations](REFERENCE_TRANSFER_20261106.md). Existing 41 published evidence files remain unchanged; local browser verification remains unrun under the prior denial. Commit/push/remote CI are pending coordinator finalization.

2026-11-01 KST.

| Item | State | Evidence |
| --- | --- | --- |
| Scope, protocol, source/rights boundary | SPECIFIED | DESIGN.md, DATA_SOURCE.md |
| Public GitHub repository | created | https://github.com/KIMJINWOO0548/MotorClaimLab, main |
| Data audit and split | VERIFIED | Pinned MD5/SHA-256; 678,013 rows; 406061/136283/135669 split |
| Models and evaluation | IMPLEMENTED + synthetic VERIFIED | Three frozen models; weighted metrics and paired bootstrap |
| CLI and report | IMPLEMENTED + synthetic VERIFIED | Real temporary CSV CLI; source/overwrite boundaries; report regressions |
| Real-data model experiment | VERIFIED | Full 678,013 rows; selected poisson_hgb; test deviance 0.574883; RESULTS.md |
| Automated verification | 112 passed | Current full local suite exit 0; Ruff/format/uv dependency checks passed |
| CI | VERIFIED | Analysis 751e6f7/run 41218810116; evidence integrity dda7b54/run 41219758581; Windows 3.12 / Linux 3.12 and 3.13 success |
| Isolated wheel installation and execution | VERIFIED | Separate runtime environment; 300-row synthetic CLI outside checkout, exit 0 |
| Final online fetch CLI | VERIFIED | Fresh source directory, gzip transport and pinned checksum, exit 0 |
| Offline plot inspection | VERIFIED | Actual Matplotlib PNG model/calibration charts inspected; no browser claim |
| Published evidence integrity | VERIFIED | All ten original artifact hashes match actual Git blobs; expected hashes retained |
| Browser audit | SKIPPED / DENIED | file URL protocol rejected; no alternate surface/server workaround |

No external human review, operational use or measured business outcome is claimed.

## Renderer 2.0 supplement

The saved experiment is unchanged. New renderer-only files are in `docs/evidence/presentation-v2/`; provenance and eight derived artifacts have a separate manifest. Local full suite: **104 passed**, Ruff/format and isolated wheel rendering exit 0. Implementation `782018f` passed actual CI `41223891243` on Windows 3.12 and Linux 3.12/3.13, including original and derived Git-blob checks. [PRESENTATION_V2_VALIDATION.md](PRESENTATION_V2_VALIDATION.md) records tools, licenses, commands and limitations. Browser execution remains SKIPPED/DENIED; no workaround occurred.

## Renderer 3.0 visual supplement

The explicit user request for a bolder, distinctive UI is implemented in a chart-led petrol/coral opening and light analytical content. The local full suite now passes **108 tests**, including a reproduced missing-calibration warning/legend overlap regression and offline contrast/navigation checks. Outputs are separate in `docs/evidence/presentation-v3/`; original and v2 evidence remain unchanged. Implementation `7323b70` passed all three Windows/Linux CI jobs in actual run `41226676309`. [PRESENTATION_V3_VALIDATION.md](PRESENTATION_V3_VALIDATION.md) records packaging, publication and CI results. Actual browser layout/keyboard/responsive/print/accessibility execution remains SKIPPED/DENIED; no alternate server or browser surface was used.

## Renderer 3.1 reading-flow closure

The supplied v2 PNG/source review was compared against current v3, then only remaining support/context/exploration gaps were addressed. Exact three-model comparison remains visible; standalone interval names models/95%/fixed conditions, calibration support accompanies the curve, and native disclosures expose the 4/3/6 saved segment groups. Final local suite **112 passed**. [AUDIT_CLOSURE_V3_1.md](AUDIT_CLOSURE_V3_1.md) distinguishes resolved items, actual checks and the still unverified browser/aesthetic boundary. New outputs are in `docs/evidence/presentation-v3-1/`; all prior public evidence is preserved. No new model statistics or retraining occurred.

Implementation `6efb433791c012e273ef12a6a6fcb28dfd525b51` passed actual CI `41228214013` on Windows 3.12 and Linux 3.12/3.13. Original/current Git-blob checks passed; 31 prior public evidence files are byte-identical; isolated wheel execution outside checkout produced the same eight artifacts. Browser/page capture and aesthetic acceptance remain SKIPPED/DENIED and are assigned to the supervisor's screen-control workflow.

## Local cloud regression increment

2026-11-01 UTC, branch `improve/experiment-regression-provenance` from
`fa7ade7c466a8a3f6ba8b6f2c0d2478121a03a8f`: a reproduced late source-hashing
provenance defect now fails on source/code changes observed at explicit
checkpoints. Six synthetic regressions strengthen provenance, train-only fitting,
validation-before-test selection, repeatability and frozen split membership.
Local Linux/Python 3.12.14 full suite: **118 passed**; lint, format, dependency,
build/distribution and existing Git-blob evidence/presentation checks passed.
All 41 existing evidence files are byte-identical; frozen model results and
presentations were not regenerated. No full-data rerun, remote CI, push or
deployment occurred. Browser capture remains unrun under the existing denial.
See [CLOUD_REGRESSION_VALIDATION.md](CLOUD_REGRESSION_VALIDATION.md) for the
reproduction commands and checkpoint-detection limits.

## Sampled-population context correction

2026-11-02 UTC, local renderer **3.2** on branch
`improve/sampled-population-context` from `1bfe1faf`: a synthetic 120-row sample
has 84.75 exposure-years, but the opening previously paired its row count with
the full-input 200 years. HTML/Markdown now use consistent saved split totals
and label the full-input audit separately. Invalid or inconsistent population
metadata displays N/A; model, split, seed, selection and frozen evaluation
values are unchanged.

Local verification: **143 full tests / 58 affected tests passed**; lint, format,
dependency, build/distribution, original evidence and pinned historical renderer
checks passed. Fresh v3.2 source/artifact manifests were verified on synthetic
aggregates. Existing 41 evidence files, first delivery package and prior branch
refs are preserved. Historical v3.1 source validation now explicitly pins its
original renderer commit; default current-source comparison remains strict.
No remote CI, push retry, new authentication or deployment occurred. See
[SAMPLED_POPULATION_VALIDATION.md](SAMPLED_POPULATION_VALIDATION.md).
