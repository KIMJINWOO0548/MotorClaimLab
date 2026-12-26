# 로컬 감사 기록 검증

심사 메모가 어느 설명에 이어졌는지 확인할 때는 **건별 이력**, 재학습 요청과 모델 상태가 맞는지 확인할 때는 **등록부**를 검사한다. 두 명령 모두 읽기 전용이다. 원천 파일을 다시 읽거나 모델을 학습하지 않는다.

## 설명부터 정정까지

각 단계의 실행 결과에서 마지막 `manifest.json`의 SHA-256을 그 묶음과 분리해 보관한다. 아래 예시는 저장소 루트의 PowerShell에서 실행한다. 정정 직후 별도로 보관한 마지막 해시를 입력한다. 검사 대상 폴더에서 지금 계산한 값만으로는 시작 이후 바뀌지 않았음을 확인할 수 없다.

```powershell
$tip = Read-Host '별도 보관한 마지막 매니페스트 SHA-256'
.\.venv\Scripts\python.exe -m motorclaimlab verify-explanation-v2 --bundle reports/runs/case --bundle reports/runs/review --bundle reports/runs/correction --manifest-digest $tip
```

- `--bundle`을 최초 설명부터 오래된 순서로 반복한다. 원본 설명만 발행했다면 그 디렉터리 하나가 전부다.
- 기본값 `FULL_CHAIN`은 각 묶음의 파일 목록, 크기, 해시, 사건 순서와 정정 전 결정을 검사한다. 직전 manifest와 마지막 사건의 해시, 설명 내용, 이전 사건 목록도 부모와 대조한다. 검토마다 사건 하나만 추가해야 한다.
- 마지막 묶음만 전달받은 경우에는 `--bundle-only`와 `--bundle` 하나를 지정한다. `BUNDLE_ONLY`는 그 안에 복제된 이력의 내부 일관성만 확인한다. 별도 보관한 부모 파일의 존재나 무결성은 확인하지 못한다.
- 성공 시 종료 코드 0과 범위, 묶음·설명·검토·정정 개수만 반환한다. 건별 점수·참조 키·검토 사유는 출력하지 않는다. 중간 묶음 누락, 순서 오류, 변조 등 검증 실패의 종료 코드는 1이다.

## 감시와 후보 등록부

```powershell
.\.venv\Scripts\python.exe -m motorclaimlab verify-registry-v2 --registry reports/runs/review-demo/monitoring/requests.sqlite
```

시작 전에 등록부가 로컬 `reports/runs/` 아래에 있는지 확인한다. 읽기 전용 연결에서 첫 조회 전에 트랜잭션을 시작한다. 여러 창과 이벤트를 읽는 동안 쓰기가 일어나도 한 시점의 상태를 비교한다. 검사 과정에서 테이블을 만들거나 보정하지 않는다.

| 관찰 대상 | 일관성 조건 |
| --- | --- |
| 감시 이력 | 원천과 관측 키, 감시 창의 계보 체크섬을 대조한다. 정정으로 대체된 창도 포함한다. |
| 요청 | 요청 본문과 ID, 발행 창, 트랙, 기준 모델, 성능 근거 시각이 일치한다. 열린 요청의 발행 창은 현재 유효해야 한다. |
| 요청 이벤트 | 최초 발행은 정확히 한 번이다. 종료 시 상태에 맞는 사건이 한 번 더 있다. 정정으로 무효화한 경우 정정 창, 모델 전환으로 무효화한 경우 원래 발행 창을 가리킨다. |
| 모델 검토 | 모의 승인과 후보 이력, 마지막 처리 상태, 승격·복귀 전후 모델과 개정 번호를 대조한다. 승인 직후 또는 평가 도중의 상태도 허용한다. |
| 결과 범위 | 승인 절차를 시작하지 않은 등록부도 검사한다. 트랙별 건수와 개정 번호만 반환한다. 식별자·해시·경로·심사자·입력 원문은 표시하지 않는다. |

| 종료 코드 | 의미 | 확인할 내용 |
| --- | --- | --- |
| 0 | `CONSISTENT` | 검사한 시점의 관계가 일치한다. 통계적 성능이나 승격 적합성을 보증하지 않는다. |
| 2 | `REVIEW` | 반환된 사유에 해당하는 원래의 기록과 별도 보관본을 대조한다. 불일치 상태를 강제로 복구하거나 새 요청을 발행하지 않는다. |
| 1 | 검사 불가 | 경로, 파일 접근 권한, 데이터베이스 잠금, 스키마를 확인한다. 인자 자체가 잘못된 경우에는 명령줄 파서가 사용법과 코드 2를 반환한다. |

후보 평가 `HELD`와 요청 상태 `OPEN`은 동시에 존재할 수 있다. 실제 보류를 기록하려면 별도의 모의 승인과 `HOLD`가 필요하다. 복귀해도 당시 승격 사실은 지워지지 않으므로 기존 요청은 `PROMOTED`로 남는다.

### 불일치가 나온 경우

종료 코드 2와 함께 JSON에 `status=REVIEW`가 있다면 `reason`은 [검사가 멈춘 단계](../src/motorclaimlab/v2_registry_audit.py)다. 원인을 하나로 특정하지는 않는다. 원본은 보존하고 해당 단계에서 참조한 파일과 별도 보관본부터 대조한다.

| `reason` | 먼저 확인할 기록 |
| --- | --- |
| `MONITOR_LINEAGE` | 창의 기간, 정정 대상과 이전 창, 원천과 관측 키에 대한 체크섬 |
| `GATE_REQUESTS` | 요청 본문과 발행 창의 연결, 정정 이후에도 유효한 요청인지 여부 |
| `GATE_EVENTS` | 발행·종결·무효화 사건의 순서와 해당 트랙의 기준 모델 변경 기록 |
| `MODEL_HISTORY` | 후보, 모의 승인, 평가, 보류·승격·복귀의 순서와 최종 모델 개정 번호 |

## 다른 실행의 영수증이 섞이지 않았는지 확인하기

[후보 실습](V2_REVIEW_DEMO.md)에서 같은 집계가 나와도 승인 시각과 이력이 다를 수 있다. 다음은 **실행이 끝난 뒤 별도로 대조하는 항목**이다. 두 감사 명령만으로 모든 파일의 연결을 검사하지는 않는다. 경로는 검토 실습의 출력 폴더를 기준으로 한다.

| 파일의 SHA-256 | 값이 같아야 하는 필드 |
| --- | --- |
| `monitoring/pending/manifest.json` | `monitoring/degraded-2/monitor.json`의 `replaces_digest`. 같은 파일의 `previous_digest`는 2차 감시의 매니페스트를 가리킨다. |
| `monitoring/degraded-2/gate-request.json` | `train-approval.json`의 `request_sha256` |
| `train-approval.json` | `candidate/candidate-evaluation.json`의 `approval_sha256` |
| `candidate/study/manifest.json` | `candidate/candidate-evaluation.json`의 `study_digest` |
| `candidate/manifest.json` | `hold-approval.json`의 `evidence_sha256`, `review/review.json`의 `evidence` |
| `hold-approval.json` | `review/review.json`의 `approval` |
| `monitoring/study/manifest.json` | 모의 보류 영수증 `review/review.json`의 `previous`와 `champion` |
| `review/manifest.json` | `review-summary.json`의 `review.manifest_sha256` |

예를 들어 다음 PowerShell 명령은 후보 평가 묶음과 보류 영수증의 연결 한 곳을 확인한다. 메시지에는 키나 승인 내용을 출력하지 않는다.

```powershell
$run = 'reports/runs/review-demo'
$manifest = Get-FileHash -Algorithm SHA256 -LiteralPath "$run/candidate/manifest.json" -ErrorAction Stop
$evidence = jq -er '.evidence' "$run/review/review.json"
if ($LASTEXITCODE -ne 0 -or $manifest.Hash -ne $evidence) { throw '후보 평가와 보류 영수증을 대조하세요.' }
```

파일 해시는 저장된 바이트 그대로 계산한다. `decision_digest`나 `event_digest`는 정해진 필드를 정규화해 계산하므로 JSON 파일 전체의 해시를 대신 쓸 수 없다. 대조가 끝나도 실행 폴더와 승인서는 로컬에만 둔다.

## 등록부가 일관돼도 별도로 확인할 두 가지

아래는 [합성 후보 실습](V2_REVIEW_DEMO.md)을 마친 로컬 폴더의 사후 점검이다. Windows PowerShell에서 `jq` 1.8.2와 `sqlite3` 3.53.4를 사용했다. 두 도구가 있는 환경에서만 실행한다. 실습 자체에는 두 도구가 필요하지 않다.

**정정한 자료에 새로운 근거가 있는가.** 3차 감시의 정정 대상과 원래 매니페스트를 대조한다. 두 묶음의 행·스키마·기준 시각을 묶은 `window_digest`까지 같다면 변경 근거를 확인해야 한다.

```powershell
$monitor = 'reports/runs/review-demo/monitoring'
$old = "$monitor/pending"
$new = "$monitor/degraded-2"
$tip = (Get-FileHash -Algorithm SHA256 -LiteralPath "$old/manifest.json" -ErrorAction Stop).Hash.ToLowerInvariant()
jq -se --arg tip $tip '
  length == 2 and .[0].decision_id != null and
  .[0].decision_id == .[1].replaces_id and .[1].replaces_digest == $tip and
  .[0].window_digest != null and .[1].window_digest != null and
  .[0].window_digest != .[1].window_digest
' "$old/monitor.json" "$new/monitor.json"
if ($LASTEXITCODE -ne 0) { throw '정정 대상과 입력 변경 근거를 확인하세요.' }
```

실습에서는 누락된 라벨 25건이 도착해 `true`가 나온다. 같은 자료와 기준 시각을 다시 제출한 복사본에서는 `false`가 나왔다. 기준 시각만 달라져도 해시가 바뀔 수 있으므로 실제 변경 열과 라벨 가용 시각을 따로 대조한다.

**후보 입력과 감시 자료에 공통 키가 있는가.** 같은 등록부의 후보 입력 전체와 감시 창 전체를 비교한다. 정정으로 대체한 감시 창도 포함한다. 두 키 테이블 중 하나라도 비어 있으면 결과를 보류한다. 일부 키가 누락됐는지는 원자료 대조가 필요하다.

```powershell
$monitor = 'reports/runs/review-demo/monitoring'
$sql = 'SELECT COUNT(DISTINCT u.token)
FROM used_population u JOIN monitor_identities m ON m.token = u.token
HAVING EXISTS (SELECT 1 FROM used_population) AND EXISTS (SELECT 1 FROM monitor_identities);'
$overlap = sqlite3 -batch -noinit -readonly "$monitor/requests.sqlite" $sql
if ($LASTEXITCODE -ne 0 -or $overlap -ne '0') { throw '후보와 감시 자료의 키를 대조하세요.' }
```

후보 입력에 사용한 키와 감시 키의 교집합은 이 실습에서 0개였다. 복귀 뒤 과거 평가 계약 키를 한 번 다시 쓴 별도 복사본에서는 1개였다. 이 값은 고유 키 수다. 한 관측에 여러 키가 있을 수 있으므로 청구 건수로 환산하지 않는다. 후보 평가 이력이 없거나 키가 누락된 경우에는 이 검사로 자료가 분리됐는지 판단할 수 없다.

## 한계

기존 등록부에서 검증할 수 있는 범위는 다음과 같다.

- 모델 변경에 따른 요청 무효화는 같은 트랙의 전환 이력과 개정 번호를 확인한다. 개별 무효화와 특정 모델 전환을 직접 연결하는 키는 없다.
- 사용 표본 이력은 후보별 존재 여부와 토큰 형식만 검사한다. 원래 포함돼야 했던 모든 관측이 기록됐는지 확인하려면 별도 원천 자료가 필요하다.
- 감사 시에는 승인서의 발행 시각이 만료 시각보다 이른지, 역할과 행위가 맞는지 확인한다. 각 사건의 발생 시각이 승인 유효기간 안에 있었는지는 이 명령으로 검증하지 않는다. 이미 완료한 이력의 승인서가 현재 만료된 것은 오류 사유가 아니다.

로컬 파일을 관리하는 사람이 모든 기록과 외부 보관본을 함께 바꿀 수 있다면 무결성을 독립적으로 보증할 수 없다. 이 검사는 현재 보이는 기록 간의 관계만 확인한다. 누락된 전체 이력의 존재, 사용자 신원, 승인 당시의 사실관계와 원자료의 정확성은 별도 관리 대상이다. 검증에 성공해도 실제 배포나 지급 판단은 일어나지 않는다.
