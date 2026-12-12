"""Render the v2 policy-proxy study from aggregate fields only."""

from html import escape
from pathlib import Path

from .v2_bundle import write_bytes
from .v2_ui import page

LIMITATION = (
    "Historical policy-occurrence proxy. Scores use realized exposure and a Poisson assumption. "
    "Costs are scenario units. The study provides no high-value claim, monetary savings, "
    "or operational decision evidence."
)


def _value(value):
    if value is None:
        return "Unavailable"
    if isinstance(value, float):
        return f"{value:.8g}"
    return str(value)


def _interval(value):
    if value is None or value["ci_lower"] is None:
        return "Unavailable" if value is None else value["reason"]
    if value["reason"] == "STRUCTURAL_ZERO":
        return "[0, 0] (structural)"
    return f"[{_value(value['ci_lower'])}, {_value(value['ci_upper'])}]"


_SPLIT = {"validation": "검증", "test": "테스트", "performance_reference": "성능 기준"}
_MODEL = {
    "mean": "학습 평균",
    "poisson_glm": "포아송 회귀",
    "poisson_hgb": "포아송 부스팅",
    "severity_logit": "로지스틱 회귀",
}
_POLICY = {
    "fixed_0_5": "고정 0.5",
    "cost_optimal": "비용 최적",
    "f1_optimal": "F1 최적",
    "theoretical": "이론 임계치",
    "all": "모두 조사",
    "none": "조사 없음",
}

_STYLE = """
.scenarios{display:flex;gap:.5rem 1.3rem;flex-wrap:wrap;margin-top:1rem}
.scenarios a{padding-block:.35rem}
#costs{border:0;margin-top:1rem;padding:0}
.scenario{margin-top:.85rem;background:#fff;border:1px solid #c8d4d1}
.scenario:target{border-color:#00635e}
.scenario h3{margin:0;font-size:1.1rem;padding:.8rem 1.3rem;color:white;background:#073f46}
.scenario h3 span{font-weight:400;color:#ceece7}
.compare{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.65fr)}
.rule,.plot{padding:1.25rem 1.4rem}
.rule{background:#e8f3f0}
.rule strong{color:#073f46}
.rule p:first-child{margin:0;font-weight:650}
.rule .cut{font-size:1.28rem;margin:.25rem 0 .9rem}
.rule .delta{border-top:1px solid #b4cfca;margin-top:1rem;padding-top:.8rem}
.plot{align-self:center}
figcaption{font-weight:700;margin-bottom:.75rem}
.bars{display:grid;gap:.5rem 1rem;grid-template-columns:6rem minmax(4rem,1fr) max-content 5rem;
 align-items:center;font-size:.92rem}
.bar{display:contents}
.bar b{text-align:right;font-weight:550}
.track{display:block;background:#edf1ef}
.track i{display:block;background:#678686;height:.85rem}
.bar.locked{color:#00635e;font-weight:750}
.bar.locked .track i{background:#00746b}
.bar.locked b{font-weight:750}
.breach{color:#a23818;font-weight:700;text-align:right}
.plot .note{margin-top:1.2rem}
@media(max-width:54rem){.compare{grid-template-columns:1fr}.rule,.plot{padding:1rem}}
@media(max-width:38rem){
 .rule .cut{font-size:1rem}
 .rule .cut strong{display:block}
 .bars{grid-template-columns:1fr;gap:.85rem}
 .bar{display:grid;grid-template-columns:1fr 1fr;gap:.25rem .6rem}
 .bar b{grid-column:2;grid-row:1}
 .track{grid-row:2;grid-column:1/-1}
 .breach:not(:empty){grid-row:3;grid-column:1/-1}
 .bar .breach:empty{display:none}
 .scenario h3{padding:.75rem 1rem}
}
"""


def _rate(row, severity):
    return row["cost_per_1000_claims" if severity else "cost_per_100_exposure_years"]


def _unit(severity):
    return "청구 1,000건" if severity else "100 노출년"


def _intro(results):
    track = results["track"]
    selected = results["selected_model"]
    label = _MODEL[selected]
    test = results["metrics"]["test"][selected]
    if track == "claim_severity":
        title = "합성 고액 청구의 조사 비용 비교"
        summary = (
            f"{label}의 조사 규칙을 검증 세트에서 고정하고 "
            f"합성 청구 {test['rows']:,}건에 적용했습니다."
        )
    else:
        title = (
            "합성 시간순 " if track == "temporal_frequency" else ""
        ) + "청구 발생과 조사 비용 비교"
        summary = (
            f"검증 세트의 노출 가중 포아송 편차로 {label} 모델을 선택했습니다. "
            f"테스트 계약 {test['rows']:,}건({test['exposure']:,.2f} 노출년)에 "
            "고정한 규칙을 적용했습니다."
        )
    unit = "같은 계약" if track == "policy_proxy" else "같은 달력 블록"
    method = (
        "이론 임계치는 점수가 잘 보정됐다고 가정합니다. "
        "비용 차이는 같은 모델의 고정 0.5 정책 비용을 뺀 값입니다. "
        f"테스트 구간은 모델과 정책을 고정한 뒤 두 정책에서 {unit}을 쌍으로 재표집한 결과입니다. "
        "모델을 다시 학습하거나 미래 환경이 바뀌면서 생길 수 있는 변동은 반영하지 않습니다."
    )
    return title, summary, method


def _uncertainty(interval):
    if not interval or interval["ci_lower"] is None:
        reason = {
            "INSUFFICIENT_SUPPORT": "표본 또는 재표집 횟수 부족",
            "GROUP_CROSSES_BLOCKS": "여러 달력 블록에 같은 계약 그룹 포함",
            "DEGENERATE_DRAWS": "재표집한 비용 차이가 모두 같음",
            "NONFINITE_DRAWS": "재표집 결과의 수치 범위 초과",
            "NONFINITE_COST_RATE": "비용률의 수치 범위 초과",
        }.get(_interval(interval), "전체 정책 비교에서 보류 원인을 확인하세요.")
        return f"95% 구간 산출 보류 · {reason}"
    if interval["reason"] == "STRUCTURAL_ZERO":
        return "정책 또는 비용 구조가 같아 차이는 0입니다."
    if interval["ci_lower"] <= 0 <= interval["ci_upper"]:
        meaning = "0을 포함해 비용 차이의 방향은 불확실합니다."
    elif interval["ci_upper"] < 0:
        meaning = "구간 전체가 0보다 낮아 기준 대비 비용이 낮은 방향입니다."
    else:
        meaning = "구간 전체가 0보다 높아 기준 대비 비용이 높은 방향입니다."
    return f"95% 쌍체 구간 {_interval(interval)}<br>{meaning}"


def _rule(validation, test):
    policy = validation["policy"]
    if test["policy"] != policy:
        raise ValueError("Test policy differs from the validation lock")
    rule = {"NONE": "조사 없음", "ALL": "모두 조사"}.get(policy["kind"])
    if rule is None:
        rule = f"점수 ≥ {policy['threshold']!r}"
    metrics = test["evaluation"]
    breach = metrics["capacity_breach"]
    interval = test["cost_difference_interval"]
    difference = (
        _value(interval["point"]) if interval and interval["point"] is not None else "산출 보류"
    )
    return (
        '<div class="rule"><p>검증에서 고정한 비용 최적 규칙</p>'
        f'<p class="cut"><strong>{rule}</strong></p>'
        f"<p>검증 조사 {validation['evaluation']['review_count']:,}건"
        f" · 한도 {validation['max_reviews']:,}건</p>"
        f'<p class="{"warning" if breach else ""}">테스트 조사 {metrics["review_count"]:,}건'
        f" · 한도 {test['max_reviews']:,}건 {'초과' if breach else '이내'}</p>"
        f"<p>미탐 {metrics['fn']:,}건 · 오탐 {metrics['fp']:,}건</p>"
        f'<p class="delta">고정 0.5 대비 비용 차이 <strong>{difference}</strong></p>'
        f'<p class="note">{_uncertainty(interval)}</p></div>'
    )


def _bars(rows, scenario, severity):
    maximum = max((_rate(row, severity) or 0 for row in rows), default=0)
    bars = []
    for row in rows:
        strategy, metrics = row["strategy"], row["evaluation"]
        value = _rate(row, severity)
        percent = 100 * (value / maximum) if maximum and value is not None else 0
        number = _value(value) if value is not None else "산출 보류"
        status = "한도 초과" if metrics and metrics["capacity_breach"] else ""
        style = "bar locked" if strategy == "cost_optimal" else "bar"
        bars.append(
            f'<div class="{style}"><span>{_POLICY[strategy]}</span>'
            f'<span class="track" aria-hidden="true"><i style="width:{percent:.5f}%"></i></span>'
            f'<b>{number}</b><span class="breach">{status}</span></div>'
        )
    return (
        f'<figure class="plot"><figcaption>테스트 · {_unit(severity)}당 가정 비용 '
        f'({escape(scenario["cost_unit"])})</figcaption><div class="bars">'
        + "".join(bars)
        + '</div><p class="note">건당 비용 가정'
        f" · 미탐 {scenario['fn']:,} · 오탐 {scenario['fp']:,}"
        f" · 정탐 {scenario['tp']:,} · 정상 제외 {scenario['tn']:,}</p></figure>"
    )


def _comparisons(results):
    severity = results["track"] == "claim_severity"
    model = results["selected_model"]
    scenarios = results["scenarios"]
    text = '<section id="costs"><h2>정책별 비용</h2>'
    scope = "합성 고액 청구" if severity else "관측 기간의 청구 발생"
    text += (
        f'<p class="note">{scope}에 대한 가정 비용입니다. 비용이 낮을수록 유리합니다. '
        "실제 절감액이나 심사 결정을 뜻하지 않습니다.</p>"
    )
    if len(scenarios) > 1:
        text += (
            '<div class="scenarios">'
            + "".join(
                f'<a href="#scenario-{i}">{escape(s["id"])}</a>' for i, s in enumerate(scenarios, 1)
            )
            + "</div>"
        )
    for i, scenario in enumerate(scenarios, 1):
        rows = [
            r
            for r in results["comparisons"]
            if r["scenario"] == scenario["id"] and r["model"] == model
        ]
        locked = {row["partition"]: row for row in rows if row["strategy"] == "cost_optimal"}
        test = [row for row in rows if row["partition"] == "test"]
        text += (
            f'<article class="scenario" id="scenario-{i}"><h3>{escape(scenario["id"])}'
            f" <span>· {_MODEL[model]} · {_unit(severity)}당 "
            f"{escape(scenario['cost_unit'])}</span></h3>"
            '<div class="compare">'
            + _rule(locked["validation"], locked["test"])
            + _bars(test, scenario, severity)
            + "</div></article>"
        )
    return text + "</section>"


def _tables(results):
    severity = results["track"] == "claim_severity"
    yield (
        "건당 비용 가정" if severity else "계약당 비용 가정",
        ("Scenario", "Unit", "TN", "FP", "FN", "TP"),
        [
            (s["id"], s["cost_unit"], s["tn"], s["fp"], s["fn"], s["tp"])
            for s in results["scenarios"]
        ],
    )
    for partition, models in results["metrics"].items():
        label = _SPLIT[partition]
        yield (
            f"{label} 모델 성능",
            (
                "모델",
                "청구 수" if severity else "계약 수",
                *(() if severity else ("노출년", "포아송 편차 (가중)", "MAE (가중)")),
                "고액 청구 수" if severity else "청구 발생 계약 수",
                "ROC-AUC",
                "AP",
                "Brier",
            ),
            [
                (
                    model,
                    row["rows"],
                    *(
                        ()
                        if severity
                        else (row["exposure"], row["mean_poisson_deviance"], row["weighted_mae"])
                    ),
                    row["occurrence"]["positives"],
                    row["occurrence"]["roc_auc_reason"] or row["occurrence"]["roc_auc"],
                    row["occurrence"]["average_precision_reason"]
                    or row["occurrence"]["average_precision"],
                    row["occurrence"]["brier"],
                )
                for model, row in models.items()
            ],
        )
        yield (
            f"{label} 확률 보정 · 점수 구간별 관측 비율과 평균 점수",
            ("모델", "점수 구간", "건수", "관측 비율", "평균 점수"),
            [
                (
                    model,
                    f"{cell['lower']:.1f}–{cell['upper']:.1f}",
                    cell["rows"],
                    cell["observed_rate"],
                    cell["mean_score"],
                )
                for model, row in models.items()
                for cell in row["occurrence"]["calibration"]
                if cell["rows"]
            ],
        )

    rows = []
    for row in results["comparisons"]:
        policy = row["policy"]
        metrics = row["evaluation"]
        prefix = (_SPLIT[row["partition"]], row["model"], row["scenario"], row["strategy"])
        if metrics is None:
            rows.append((*prefix, row["reason"], *(None,) * 10))
            continue
        rule = policy["kind"]
        if rule == "THRESHOLD":
            rule = f"p ≥ {policy['threshold']!r}"
        rows.append(
            (
                *prefix,
                rule,
                f"{metrics['tn']}/{metrics['fp']}/{metrics['fn']}/{metrics['tp']}",
                metrics["review_count"],
                f"{100 * metrics['review_rate']:.2f}%",
                row["max_reviews"],
                "초과" if metrics["capacity_breach"] else "이내",
                metrics["total_cost"],
                _rate(row, severity),
                metrics["f1_reason"] or metrics["f1"],
                row["cost_difference_interval"]["point"]
                if row["cost_difference_interval"]
                else None,
                _interval(row["cost_difference_interval"]),
            )
        )
    yield (
        "전체 정책 비교 · 혼동 행렬과 F1은 관측별로 한 번씩 집계",
        (
            "분할",
            "모델",
            "시나리오",
            "정책",
            "규칙",
            "TN/FP/FN/TP",
            "조사 수",
            "조사 비율",
            "한도",
            "한도 준수",
            "총비용",
            f"{_unit(severity)}당 비용",
            "F1",
            f"{_unit(severity)}당 차이 (0.5 대비)",
            "95% 쌍체 구간 (테스트)",
        ),
        rows,
    )


def render_study(results: dict, output_dir: Path) -> dict[str, bytes]:
    """Write comparisons and return their original bytes for the final seal."""
    title, summary, method = _intro(results)
    limits = results.get("limitations", [LIMITATION])
    identity = f"검증 결정 SHA-256 · {results['decision_digest']}"
    markdown = [f"# {title}", "", summary, "", identity, "", method, "", *limits, ""]
    nav = [("costs", "정책별 비용"), ("metrics", "모델과 보정"), ("evidence", "검증 기록")]
    html = [
        f'<p class="lead">{escape(summary)}</p>',
        _comparisons(results),
        '<section id="metrics"><h2>모델과 보정</h2>',
        '<p class="note">표를 펼치면 모델별 수치와 표본 수를 확인할 수 있습니다. '
        "넓은 표에서는 좌우 방향키로 열을 이동하세요.</p>",
    ]

    escapes = str.maketrans({char: "\\" + char for char in "\\|[]`"})

    def md_row(row):
        cells = [escape(_value(value)).translate(escapes) for value in row]
        return "| " + " | ".join(cells) + " |"

    for caption, headers, rows in _tables(results):
        markdown.extend([f"## {caption}", "", md_row(headers), md_row(["---"] * len(headers))])
        markdown.extend(md_row(row) for row in rows)
        markdown.append("")
        html.append(
            f"<details><summary>{escape(caption)}</summary>"
            f'<div class="scroll" tabindex="0" role="region" aria-label="{escape(caption)}">'
            f"<table><caption>{escape(caption)}</caption><thead><tr>"
        )
        html.extend(f'<th scope="col">{escape(header)}</th>' for header in headers)
        html.append("</tr></thead><tbody>")
        for row in rows:
            html.append(
                f'<tr><th scope="row">{escape(_value(row[0]))}</th>'
                + "".join(f"<td>{escape(_value(value))}</td>" for value in row[1:])
                + "</tr>"
            )
        html.append("</tbody></table></div></details>")
    html.append('</section><section id="evidence"><h2>검증 기록과 해석 범위</h2>')
    html.append(f"<p>{escape(method)}</p>")
    html.extend(f'<p class="note">{escape(line)}</p>' for line in limits)
    html.append(f"<p><code>{escape(identity)}</code></p></section>")
    report = page(title, "모델 검증 연구", nav, "\n".join(html), extra_css=_STYLE)
    reports = {
        "report.html": report.encode("utf-8"),
        "report.md": "\n".join(markdown).encode("utf-8"),
    }
    for name, content in reports.items():
        write_bytes(output_dir / name, content)
    return reports
