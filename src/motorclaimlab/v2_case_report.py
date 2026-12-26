"""Render local evidence from the same validated records as the case audit log."""

from html import escape
from math import isfinite

from .v2_ui import page

_FEATURES = {
    "VehPower": "차량 출력",
    "VehAge": "차량 연령",
    "DrivAge": "운전자 연령",
    "BonusMalus": "할인·할증 계수",
    "VehBrand": "차량 브랜드",
    "VehGas": "연료 유형",
    "Area": "지역 구분",
    "Density": "인구 밀도",
    "Region": "행정 권역",
}
_MODELS = {
    "mean": "노출 가중 평균",
    "poisson_glm": "포아송 회귀 · 변수별 계수 기여도",
    "poisson_hgb": "포아송 부스팅 · 참조 표본 기반 Shapley 기여도",
    "severity_logit": "로지스틱 회귀 · 변수별 계수 기여도",
}
_REASONS = {
    "INTERVAL_CROSSES_THRESHOLD": "점수 구간의 양 끝에서 임계치 판정이 달라집니다.",
    "INTERVAL_UNAVAILABLE": "점수 구간을 계산할 근거가 부족합니다.",
    "TOP_CONTRIBUTION_INTERVAL_UNAVAILABLE": "일부 상위 기여도의 구간을 확인할 수 없습니다.",
    "OUTSIDE_TRAINING_SUPPORT": "학습 자료의 범위 또는 범주를 벗어난 변수가 있습니다.",
    "RECONSTRUCTION_FAILURE": "기여도 합으로 모델 점수를 재구성하지 못했습니다.",
}
_UNAVAILABLE = {
    "INSUFFICIENT_RESAMPLING_UNITS": "재표집 단위 부족",
    "INSUFFICIENT_VALID_DRAWS": "유효한 재적합 횟수 부족",
    "DEGENERATE_DISTRIBUTION": "구간 경계값이 동일함",
    "STRUCTURAL_ZERO": "구조적 0",
}
_REFERENCE_UNAVAILABLE = {
    "STRUCTURAL_ZERO": "평균 모델에는 변수별 순위가 없습니다.",
    "INSUFFICIENT_REFERENCE_ROWS": "두 표본을 나누려면 학습 자료가 128행 이상 필요합니다.",
    "REFERENCE_EVALUATION_FAILURE": "비교 표본으로 기여도를 계산할 수 없습니다.",
    "RECONSTRUCTION_FAILURE": "기여도 합이 원래 점수와 맞지 않습니다.",
    "REFERENCE_SCORE_MISMATCH": "두 표본에서 같은 모델 점수를 확인할 수 없습니다.",
}
_CSS = """
.case-readout,.case-factor{display:grid;gap:1rem;align-items:center}
.case-readout{grid-template-columns:repeat(3,minmax(0,1fr));margin:1.4rem 0}
.case-readout dt,.case-factor small,.case-log small{display:block;color:#485e60;font-size:.9rem}
.case-readout dd{margin:.2rem 0;font-size:1.25rem;font-weight:700}
.case-factor{grid-template-columns:1fr 1.2fr 1fr;padding:.8rem 0;border-bottom:1px solid #c8d4d1}
.case-factor svg{display:block;width:100%;height:2.4rem;color:#152e32}
.case-factor b{font-size:1.1rem}
.case-factor .down{color:#a23818}
.case-factor .up{color:#073f46}
.case-factor:has(.refit){grid-template-columns:.85fr 1fr 1fr 1.35fr}
.case-factor .refit{font-size:.94rem}
.case-reference{margin:.75rem 0 1rem}
.case-reference td,.case-reference th{white-space:normal}
.case-reference .flip{font-weight:700;color:#98360f}
.case-reference span{display:inline-block;margin-inline-start:.5rem}
.case-review,.case-log{overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.case-log{padding-inline-start:1.6rem}
.case-log li{padding:.85rem 0 .85rem .45rem;border-bottom:1px solid #c8d4d1}
.case-log li::marker{color:#485e60}
.case-log p{margin:.35rem 0}
.case-review code,.case-log code{white-space:normal;overflow-wrap:anywhere}
@media(max-width:46rem){
 .case-factor,.case-readout{grid-template-columns:1fr 1fr;gap:.4rem}
 .case-factor:has(.refit){grid-template-columns:1fr 1fr}
 .case-factor svg{grid-row:2;grid-column:1/-1}
 .case-factor .refit{grid-column:1/-1}
 .case-reference span{display:block;margin:0}
 .case-reference td,.case-reference th{padding:.48rem .2rem}
 .case-readout div:nth-child(2){grid-row:2;grid-column:1/-1}
 .case-readout dd{font-size:1.1rem}
}
@media print{.case-factor,.case-log li,.case-readout{break-inside:avoid}}
"""


def _number(value) -> float:
    if type(value) not in (float, int) or not isfinite(value):
        raise ValueError("Invalid numeric case report evidence")
    return value


def _percent(value) -> str:
    return f"{100 * _number(value):.5g}%"


def _signed(value) -> str:
    if value and abs(value) < 0.0001:
        return f"{_number(value):+.3g}"
    return f"{_number(value):+.4f}" if value else "0"


def _interval(bounds, reason, formatter) -> str:
    if bounds is None:
        cause = _UNAVAILABLE.get(reason, "근거 부족")
        return f"산출 보류 · {cause}"
    return f"{formatter(bounds['lower'])} ~ {formatter(bounds['upper'])}"


def _plot(value, bounds, span):
    """Draw the point and interval on a common signed scale within this case."""

    def x(v):
        return 120 + 110 * (_number(v) / span)

    center = x(value)
    color = "#a23818" if value < 0 else "#073f46"
    line = ""
    if bounds:
        lo, hi = x(bounds["lower"]), x(bounds["upper"])
        line = (
            f'<path d="M{lo} 17H{hi} M{lo} 12v10 M{hi} 12v10" stroke="{color}" stroke-width="2.5"/>'
        )
    return (
        '<svg viewBox="0 0 240 34" aria-hidden="true" focusable="false">'
        '<path d="M10 17H230" stroke="#c8d4d1"/>'
        '<path d="M120 0V34" stroke="#485e60" stroke-dasharray="3 2"/>'
        f'{line}<circle cx="{center}" cy="17" r="5" fill="{color}"/></svg>'
    )


def _refit_direction(uncertainty: dict, feature: str, value: float) -> str:
    if "point_sign_agreement" not in uncertainty:
        return ""
    if not value:
        return '<div class="refit">원래 기여도 0 · 방향 없음</div>'
    share = uncertainty["point_sign_agreement"].get(feature)
    if share is None:
        return ""
    counts = uncertainty["sign_counts"][feature]
    matched = counts["positive" if value > 0 else "negative"]
    valid = uncertainty["valid_draws"]
    modal = uncertainty["sign_agreement"][feature]
    labels = {"negative": "감소", "zero": "0", "positive": "증가"}
    maximum = max(counts.values())
    modes = [label for sign, label in labels.items() if counts[sign] == maximum]
    mode = modes[0] if len(modes) == 1 else "동률"
    return (
        '<div class="refit">'
        f"원래 방향 일치 <strong>{_percent(share)}</strong> "
        f"({_number(matched)}/{_number(valid)}회)"
        f"<small>최빈 부호 · {mode} {_percent(modal)}</small></div>"
    )


def _factors(point: dict, scale: str, key: str, uncertainty: dict) -> str:
    if point["structural_zero"]:
        return "<p>평균 모델의 변수별 기여도는 모두 구조적 0입니다. 변수 간 순위가 없습니다.</p>"
    factors = point["top_contributions"]
    recurrence = uncertainty.get("top_three_recurrence", {})
    note = ""
    if "point_sign_agreement" in uncertainty:
        if uncertainty["reason"] in ("INSUFFICIENT_VALID_DRAWS", "INSUFFICIENT_RESAMPLING_UNITS"):
            note = (
                '<p class="note">원래 방향 일치율과 재등장률 산출 보류 · 재표집 단위 30개 이상, '
                "유효 재적합 190회 이상이 필요합니다.</p>"
            )
        else:
            note = (
                '<p class="note">원래 방향 일치율은 유효 재적합 중 기여도 부호가 원래와 '
                "같은 비율입니다. 기여도 0도 분모에 포함합니다. 최빈 부호 비중은 "
                "증가·감소·0 중 가장 많은 쪽의 비율입니다.</p>"
            )
    values = [
        abs(_number(value))
        for item in factors
        for value in (item["value"], *(item["confidence_interval"] or {}).values())
    ]
    span = max(values) or 1
    rows = []
    for item in factors:
        feature, value = item["feature"], item["value"]
        bounds = item["confidence_interval"]
        interval = _interval(bounds, item["interval_reason"], _signed)
        if bounds and bounds["lower"] <= 0 <= bounds["upper"]:
            interval += " · 0 포함"
        repeat = recurrence.get(feature)
        frequency = (
            f"<small>재적합 시 상위 3개 포함 {_percent(repeat)}</small>"
            if repeat is not None
            else ""
        )
        direction = "증가" if value > 0 else "감소" if value < 0 else "변화 없음 · 순위 제외"
        style = "down" if value < 0 else "up"
        rows.append(
            '<div class="case-factor">'
            f"<div><b>{_FEATURES[feature]}</b><small>{escape(feature)}</small></div>"
            f"{_plot(value, bounds, span)}"
            f'<div><b class="{style}">{_signed(value)} {direction}</b>'
            f"<small>{interval}</small>{frequency}</div>"
            f"{_refit_direction(uncertainty, feature, value)}</div>"
        )
    return (
        f"<p>점은 {scale} 기여도, 선은 점별 95% 신뢰구간입니다. "
        "중앙선 왼쪽은 감소, 오른쪽은 증가를 뜻합니다. "
        "0을 포함한 구간은 기여 방향이 달라질 수 있습니다.</p>"
        + "".join(rows)
        + note
        + f"<p>기타 변수 합 <strong>{_signed(point['other_contribution'])}</strong>"
        f" · 기준값 {_number(point['base_' + key]):.6g} · {scale} {_number(point[key]):.6g}"
        f" · 재구성 오차 {_number(point['reconstruction_error']):.3g}</p>"
        "<p>기여도 절댓값 순으로 최대 3개를 표시합니다. 기여도는 인과관계나 확률의 변화량을 "
        "나타내지 않습니다.</p>"
    )


def _reference_comparison(case: dict, scale: str) -> str:
    diagnostic = case.get("reference_sensitivity")
    if not diagnostic:
        return ""
    heading = "<h3>참조 표본을 바꿨을 때</h3>"
    if diagnostic["reason"]:
        reason = _REFERENCE_UNAVAILABLE[diagnostic["reason"]]
        return f"{heading}<p>비교 보류 · {reason}</p>"

    def ranked(rank, value):
        label = "순위 없음" if rank is None else f"{_number(rank)}위"
        return f"<td>{label} <span>{_signed(value)}</span></td>"

    rows = []
    for item in diagnostic["comparison"]:
        name = item["feature"]
        before = _number(case["point"]["contributions"][name])
        after = _number(item["alternative_value"])
        if before == 0 or after == 0:
            change = "0에서 증가" if after > 0 else "0에서 감소" if after < 0 else "0으로 변경"
        elif (before > 0) != (after > 0):
            change = '<strong class="flip">방향 반전</strong>'
        else:
            change = "방향 유지"
        rows.append(
            f'<tr><th scope="row">{_FEATURES[name]}</th>'
            f"{ranked(item['rank'], before)}{ranked(item['alternative_rank'], after)}"
            f"<td>{change}</td></tr>"
        )
    if not rows:
        return f"{heading}<p>두 표본에서 기여도가 모두 0입니다. 비교할 순위가 없습니다.</p>"
    weighting = "청구 건별 동일 가중" if case["track"] == "claim_severity" else "노출 가중"
    return (
        f"{heading}<p>모델과 사례를 고정하고 학습 자료에서 참조 행만 바꿨습니다. "
        "두 표본은 겹치지 않으며 점수와 모의 판정은 같습니다.</p>"
        '<table class="case-reference">'
        f"<caption>두 표본 중 한 곳에서라도 상위 3개에 든 변수 · {scale} 기여도</caption>"
        '<thead><tr><th scope="col">변수</th>'
        f'<th scope="col">기준 A · {_number(case["reference_rows"])}행</th>'
        f'<th scope="col">비교 B · {_number(diagnostic["reference_rows"])}행</th>'
        '<th scope="col">방향</th></tr></thead><tbody>'
        + "".join(rows)
        + f'</tbody></table><p class="note">{weighting} · 절댓값 순위에서 0은 제외하고 '
        "동률은 고정된 변수 순서로 정합니다. 행이 달라도 통계적 독립을 보장하지 않습니다. "
        "B의 재구성 오차는 전체 변수로 계산합니다. 표에 나온 변수만 더하면 원시 점수와 "
        "다를 수 있습니다. 점별 95% 신뢰구간에는 표본 변경 효과가 포함되지 않습니다.</p>"
    )


def _review_reasons(case):
    if case["status"] != "HUMAN_REVIEW":
        return ""
    reasons = "".join(
        f"<li>{_REASONS.get(reason, escape(reason))}</li>" for reason in case["reasons"]
    )
    outside = ", ".join(escape(name) for name in case["outside_support_features"])
    if outside:
        reasons += f"<li>학습 범위 밖 변수 · {outside}</li>"
    return f'<div class="warning"><strong>설명 검토 필요</strong><ul>{reasons}</ul></div>'


def _evidence(case: dict) -> str:
    point, uncertainty = case["point"], case["uncertainty"]
    policy = case["policy"]
    rule = {"ALL": "전건 조사", "NONE": "전건 제외"}.get(policy["kind"])
    if rule is None:
        relation = "임계치 이상" if case["recommended_for_review"] else "임계치 미만"
        rule = f"{relation} · 기준 {_percent(policy['threshold'])} · 반올림 전 점수로 판정"
    score = _percent(point["probability"])
    interval = _interval(uncertainty["probability_interval"], uncertainty["reason"], _percent)
    action = "모의 조사 대상" if case["recommended_for_review"] else "모의 조사 제외"
    severity = case["track"] == "claim_severity"
    if severity:
        label, scale, key = "고액 청구 점수", "로그 오즈", "logit"
        context = (
            f"합성 고액 청구 분류 · 기준 금액 {_number(case['loss_threshold']):,} "
            f"{escape(case['currency'])}"
        )
    else:
        label, scale, key = "청구 발생 점수", "로그 빈도", "log_rate"
        dataset = "합성 시계열" if case["track"] == "temporal_frequency" else "계약별 발생 연구"
        context = (
            f"{dataset} · 노출 {_number(case['exposure_years']):.6g}년 · "
            f"예측 연간 빈도 {_number(point['annual_frequency']):.6g}건 · 포아송 가정"
        )
    sampling = "학습 계약"
    if case["track"] != "policy_proxy":
        sampling = f"달력 블록 {_number(uncertainty['resampling_units']):,}개"
    partition = {
        "train": "학습",
        "validation": "검증",
        "performance_reference": "성능 기준",
        "test": "테스트",
    }[case["partition"]]
    return (
        f"<p>{context} · {partition} 세트</p>"
        '<dl class="case-readout">'
        f"<div><dt>{label}</dt><dd>{score}</dd></div>"
        f"<div><dt>점별 95% 신뢰구간</dt><dd>{interval}</dd></div>"
        f"<div><dt>{rule}</dt><dd>{action}</dd></div></dl>"
        + _review_reasons(case)
        + f"<p>검증 세트에서 고정한 비용 정책 · 시나리오 {escape(case['scenario']['id'])}</p>"
        f"<p>{sampling} 재표집 · 유효 {_number(uncertainty['valid_draws']):,}회 "
        f"/ 계획 {_number(uncertainty['draws']):,}회. 모델 종류와 참조 표본, 정책을 고정한 "
        "추정 변동입니다.</p>"
        f"<h3>변수별 기여도 · {scale}</h3><p>{_MODELS[case['model']]}</p>"
        + _factors(point, scale, key, uncertainty)
        + _reference_comparison(case, scale)
    )


def _identity(case: dict, event: dict) -> str:
    values = [
        ("가명 참조", event["case_ref"]),
        ("설명", event["explanation_digest"]),
        ("연구", event["study_digest"]),
        ("정책 잠금", event["selection_digest"]),
    ]
    if case.get("threshold_locked_at"):
        values.append(("잠금 시각", case["threshold_locked_at"]))
    if case.get("reference_digest"):
        rows = _number(case["reference_rows"])
        values.append((f"학습 참조 {rows}건", case["reference_digest"]))
    diagnostic = case.get("reference_sensitivity")
    if diagnostic and diagnostic["reason"] is None:
        values.append(("비교 참조 B", diagnostic["reference_digest"]))
        values.append(("비교 기준값", str(_number(diagnostic["base"]))))
        values.append(("비교 재구성 오차", str(_number(diagnostic["reconstruction_error"]))))
        for row in diagnostic["comparison"]:
            name = row["feature"]
            before = _number(case["point"]["contributions"][name])
            after = _number(row["alternative_value"])
            values.append((f"{_FEATURES[name]} · A → B", f"{before} → {after}"))
    if case.get("policy", {}).get("kind") == "THRESHOLD":
        values.append(("반올림 전 임계치", str(_number(case["policy"]["threshold"]))))
    point = case.get("point", {})
    if "probability" in point:
        values.append(("반올림 전 점수", str(_number(point["probability"]))))
        bounds = case["uncertainty"]["probability_interval"]
        if bounds:
            interval = _interval(bounds, None, _number)
            values.append(("반올림 전 구간", interval))
        key = "logit" if case["track"] == "claim_severity" else "log_rate"
        terms = [point["base_" + key], *(item["value"] for item in point["top_contributions"])]
        terms.append(point["other_contribution"])
        expression = " + ".join(f"({_number(value)})" for value in terms)
        values.append(("기준값과 기여도 합산식", expression))
        values.append(("대조할 원시 점수", str(_number(point[key]))))
    items = "".join(f"<p>{label} <code>{escape(item)}</code></p>" for label, item in values)
    return f"<details><summary>반올림 전 수치와 정책 잠금 근거</summary>{items}</details>"


def _history(events: tuple[dict, ...], labels: dict[str, str]) -> str:
    rows = []
    actions = {"EXPLANATION": "설명 생성", "REVIEW": "검토", "CORRECTION": "정정"}
    for event in events:
        action = event["action"]
        anchor = labels[event["case_ref"]]
        entry = (
            f'<li><strong><a href="#case-{anchor}">사례 {anchor}</a> · {actions[action]}</strong>'
            f"<small>{escape(event['occurred_at'])}</small>"
        )
        hashes = f"<p>이벤트 <code>{escape(event['event_hash'])}</code></p>"
        if action != "EXPLANATION":
            previous = event["previous_decision"]
            source = f"{escape(previous)} → " if previous is not None else ""
            entry += (
                f"<p>{escape(event['reviewer_role'])} · {escape(event['approval_ref'])}</p>"
                f"<p><b>{source}{escape(event['decision'])}</b></p>"
                f"<p>{escape(event['reason'])}</p>"
            )
            hashes += f"<p>부모 manifest <code>{escape(event['parent_manifest_digest'])}</code></p>"
        rows.append(entry + f"<details><summary>연결 해시</summary>{hashes}</details></li>")
    return (
        '<section id="history"><h2>감사 이력</h2>'
        "<p>UTC 시간순입니다. 검토 역할과 판단은 입력한 기록이며 권한 인증을 보장하지 않습니다. "
        "무결성 확인에는 별도 보관한 manifest SHA-256이 필요합니다.</p>"
        '<ol class="case-log">' + "".join(rows) + "</ol></section>"
    )


def render_case_report(explanations: tuple[dict, ...], events: tuple[dict, ...]) -> str:
    """Write no source fields, environment, raw input values or workspace locations."""
    labels = {case["case_ref"]: str(i) for i, case in enumerate(explanations, 1)}
    needs_review = sum(case.get("status") == "HUMAN_REVIEW" for case in explanations)
    navigation = [(f"case-{i}", f"사례 {i}") for i in labels.values()]
    navigation.append(("history", "감사 이력"))
    body = [
        f'<p class="lead">전체 {len(labels)}건 중 설명 검토 필요 {needs_review}건'
        f" · 검토 및 정정 기록 {len(events) - len(labels)}건</p>",
        '<p class="note">로컬 전용 · 외부 공유 금지. 연구용 모의 결과입니다. '
        "보험금 지급이나 인수 판단에 사용하지 마세요.</p>",
    ]
    for index, case in enumerate(explanations):
        label = labels[case["case_ref"]]
        try:
            evidence = (
                _evidence(case)
                if case.get("track") in ("policy_proxy", "claim_severity", "temporal_frequency")
                else "<p>이전 기록에서 점수 근거를 확인할 수 없습니다.</p>"
            )
            identity = _identity(case, events[index])
        except (KeyError, TypeError, AttributeError, OverflowError):
            raise ValueError("Unsupported case report evidence") from None
        body.append(
            f'<section class="case-review" id="case-{label}"><h2>사례 {label}</h2>'
            f"{evidence}{identity}</section>"
        )
    body.append(_history(events, labels))
    return page("건별 설명과 검토 이력", "건별 검토", navigation, "".join(body), extra_css=_CSS)
