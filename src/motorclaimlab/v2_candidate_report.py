"""Render one aggregate paired comparison. Eligibility never changes the local champion."""

from html import escape
from math import isfinite

from .v2_pair import GATES
from .v2_ui import page

_CSS = """
section{padding-top:1.35rem}
#comparison{margin-top:1.5rem}
.pair{display:grid;grid-template-columns:minmax(13rem,1fr) minmax(0,2.4fr);
 background:#fff;border:1px solid #b3c6c3;margin-top:1.35rem;align-items:center}
.pair dl{background:#e5efed;margin:0;padding:.85rem 1.25rem;align-self:stretch;
 display:grid;align-content:center}
.pair dl>div{display:flex;flex-wrap:wrap;justify-content:space-between;gap:.3rem;
 padding:.55rem 0;align-items:baseline}
.pair dl>div:last-child{border-top:1px solid #a1b8b5;font-weight:700}
.pair dd{margin:0;font-size:1.15rem;font-weight:650}
.paired-result{padding:1rem 1.4rem}
.paired-result strong{font-size:1.08rem}
.axis{height:3.25rem;position:relative;margin:.85rem .3rem .6rem}
.axis>*{position:absolute}
.beyond{inset:0 0 0 var(--limit);background:#ffede3}
.axis::before{content:"";width:100%;position:absolute;top:50%;border-top:1px solid #91a9a6}
.zero,.limit{height:100%;border-left:2px dashed #506967}
.limit{left:var(--limit);border-left:3px solid #a23818}
.range{top:25%;height:50%;color:#00635e;border-inline:2px solid}
.range::after{content:"";position:absolute;width:100%;top:50%;border-top:3px solid}
.point{top:50%;transform:translate(-50%,-45%);border:.48rem solid #073f46;border-radius:50%}
.checks{padding:0;list-style:none}
.checks li{display:grid;grid-template-columns:8rem 4rem 1fr;align-items:baseline;
 gap:.3rem 1.5rem;padding:.85rem .5rem;border-bottom:1px solid #c8d4d1}
.checks em{font-style:normal;color:#00635e;font-weight:700}
.checks .held em,.held{color:#913314}
.checks .held{background:#ffede3}
@media(max-width:25rem){
 nav{font-size:.875rem;gap:.5rem;justify-content:space-between}
 .mast{column-gap:.25rem}
 .mast span{font-size:.78rem}
 .brand{font-size:1.04rem;gap:.32rem}
}
@media(max-width:48rem){
 .pair{grid-template-columns:minmax(0,1fr)}
 .pair dl{padding:.45rem 1rem}
 .pair dl>div{padding:.24rem 0}
 .paired-result{padding:1rem}
 .checks li{grid-template-columns:1fr auto}
 #comparison{margin-top:1.2rem;padding-top:1rem}
 .pair{margin-top:.75rem}
 .checks span{grid-column:1/-1}
}
@media print{.pair,.checks li{break-inside:avoid}}
"""
_LABELS = {
    "support": "표본과 기간",
    "noninferiority": "비열등성",
    "capacity": "조사 한도",
    "calibration": "전체 보정",
    "groups": "지역별 성능",
    "explanation": "설명 재현",
}
_AUDIT = {
    "candidate_id": "후보 실행",
    "request_id": "재학습 요청",
    "reference_digest": "기준 연구",
    "champion_digest": "기준 모델 결정",
    "decision_digest": "후보 모델 결정",
}


def _num(value):
    if value is None:
        return "산출 보류"
    if not isfinite(value):
        raise ValueError("Invalid numeric evidence")
    return f"{value:,.8g}"


def _md(value):
    clean = escape(" ".join(value.split()))
    return clean.translate(str.maketrans({c: f"&#{ord(c)};" for c in "\\[]|*_~`"}))


def _interval(result):
    low, high = result["lower_95"], result["upper_95"]
    margin, delta = result["margin"], result["delta"]
    if low is high is None and not result["checks"]["noninferiority"]:
        return "", "표본과 기간 기준을 확인하세요. 95% 구간 산출 보류"
    if low is None or high is None or low > high:
        raise ValueError("Invalid paired interval")
    if result["checks"]["noninferiority"] != (high <= margin):
        raise ValueError("Inconsistent non-inferiority evidence")
    description = f"95% 쌍체 구간 [{_num(low)}, {_num(high)}] · 허용 한계 {_num(margin)}"
    left, right = min(0, low, delta), max(high, margin, delta)

    def pos(value):
        return 50 if left == right else 4 + 92 * (value - left) / (right - left)

    return (
        "<figure>"
        f"<strong>{description}</strong>"
        f'<div class="axis" aria-hidden="true" style="--limit:{pos(margin):.6f}%">'
        '<span class="beyond"></span>'
        f'<span class="zero" style="left:{pos(0):.6f}%"></span>'
        '<span class="limit"></span>'
        f'<span class="range" style="left:{pos(low):.6f}%;'
        f'width:{pos(high) - pos(low):.6f}%"></span>'
        f'<span class="point" style="left:{pos(delta):.6f}%"></span></div>'
        '<figcaption class="note">점은 차이, 가로선은 95% 구간입니다. '
        "세로 점선은 차이 0, 실선은 허용 한계입니다.</figcaption></figure>",
        description,
    )


def _sample(row):
    if "exposure" in row:
        return f"{_num(row['exposure'])} 노출년"
    if "positives" in row:
        return f"양성 {_num(row['positives'])}건 · 음성 {_num(row['negatives'])}건"
    return "자료 없음"


def _minimum(frequency, prefix=""):
    if frequency:
        return f"{GATES[prefix + 'min_exposure']} 노출년"
    return f"양성과 음성 각 {GATES[prefix + 'min_class']}건"


def _rules(result, frequency):
    candidate = result["candidate"]
    margin = _num(result["margin"])
    cap = candidate["max_reviews"]
    capacity = "한도 미설정" if result.get("capacity", cap) is None else f"한도 {_num(cap)}건"
    explanation = result["explanation"]
    groups = result["groups"]
    passing = sum(1 for row in groups if row["passed"])
    return {
        "support": (
            f"최소 {GATES['min_rows']:,}행 · 달력 블록 {GATES['min_blocks']}개 · "
            f"{_minimum(frequency)} 이상. {_sample(candidate)}"
        ),
        "noninferiority": (
            "95% 구간 산출 보류"
            if result["upper_95"] is None
            else f"95% 상한 {_num(result['upper_95'])} · 허용 한계 {margin} "
            f"(기준의 {100 * GATES['relative_margin']:g}%)"
        ),
        "capacity": f"후보 조사 {_num(candidate['reviews'])}건 · {capacity}",
        "calibration": (
            f"후보의 예측과 관측 간 절대 차이 {_num(candidate['calibration_gap'])} · "
            f"{_num(GATES['max_calibration_gap'])} 이하"
        ),
        "groups": (
            f"지역 {len(groups)}개 중 {passing}개 충족 · 각 지역 기준 지표의 "
            f"{100 * (1 + GATES['group_relative_margin']):g}% 이내"
        ),
        "explanation": (
            f"후보 {explanation['sample_size']}건의 최대 재구성 오차 "
            f"{_num(explanation['max_error'])} · {GATES['explanation_samples']}건에서 "
            f"{_num(GATES['max_reconstruction_error'])} 이하"
        ),
    }


def _regions(groups, frequency):
    minimum = _minimum(frequency, "group_")
    note = (
        f"지역마다 최소 {GATES['group_min_rows']}행 및 {minimum} 이상이 필요합니다. "
        "표본 부족 시 승격을 보류합니다."
    )
    if not groups:
        return f"<p>{note}</p>", note
    headers = [
        "지역",
        "표본 수",
        "노출량" if frequency else "고액 청구 여부",
        "기준",
        "후보",
        "판정",
    ]
    table = (
        '<div class="scroll" role="region" aria-label="지역별 지표 비교" tabindex="0">'
        "<table><caption>같은 지역 안에서 비교한 주지표</caption><thead><tr>"
        + "".join(f'<th scope="col">{text}</th>' for text in headers)
        + "</tr></thead><tbody>"
    )
    md = [" | ".join(headers), "--- | ---: | ---: | ---: | ---: | ---"]
    for region in groups:
        verdict = "충족" if region["passed"] else "미충족" if region["supported"] else "표본 부족"
        label = str(region["region"])
        values = [
            _num(region["rows"]),
            _sample(region),
            _num(region["champion"]),
            _num(region["candidate"]),
            verdict,
        ]
        css = "" if region["passed"] else ' class="held"'
        table += (
            f'<tr{css}><th scope="row">{escape(label)}</th>'
            + "".join(f"<td>{value}</td>" for value in values)
            + "</tr>"
        )
        md.append(" | ".join([_md(label), *values]))
    return (
        table + f'</tbody></table></div><p class="note">{note}</p>',
        "\n".join(md) + "\n\n" + note,
    )


def render_candidate(record: dict) -> tuple[str, str]:
    """Show the frozen comparison and why the candidate may or may not enter review."""
    result = record["comparison"]
    checks = result["checks"]
    if checks.keys() != _LABELS.keys() or result["eligible"] != all(checks.values()):
        raise ValueError("Inconsistent candidate eligibility")
    frequency = record["track"] == "temporal_frequency"
    title = "후보 모델 승격 검토 가능" if result["eligible"] else "후보 모델 승격 보류"
    blockers = [name for key, name in _LABELS.items() if not checks[key]]
    status = (
        "미충족 항목 · " + ", ".join(blockers)
        if blockers
        else "검토 기준을 모두 충족했습니다. 승격에는 별도 승인이 필요합니다."
    )
    population = "계약" if frequency else "청구"
    metric = "노출 가중 포아송 편차" if frequency else f"1,000건당 가정 비용 ({result['unit']})"
    summary = f"같은 기간의 합성 {population} {result['rows']:,}건을 비교했습니다."
    action = "기준 모델은 그대로 유지됩니다."
    evidence = [
        ("기준 모델", _num(result["champion"]["value"])),
        ("후보 모델", _num(result["candidate"]["value"])),
        ("후보 − 기준", _num(result["delta"])),
    ]
    chart, caption = _interval(result)
    method = (
        f"달력 블록 {result['blocks']}개 · 쌍체 재표집 {result['draws']}회 · 시드 {result['seed']}"
    )
    meaning = "낮을수록 유리합니다. 차이의 95% 상한이 허용 한계 이하면 비열등성 기준을 충족합니다."
    nav = [
        ("comparison", "쌍체 비교"),
        ("checks", "검토 기준"),
        ("regions", "지역별 성능"),
        ("audit", "감사 기록"),
    ]
    tone = "warning" if blockers else "lead"
    body = (
        f'<p class="{tone}">{status}</p><p>{summary} {action}</p>'
        f'<section id="comparison"><h2>{escape(metric)}</h2>'
        f'<p>{meaning}</p><div class="pair"><dl>'
        + "".join(f"<div><dt>{label}</dt><dd>{value}</dd></div>" for label, value in evidence)
        + f'</dl><div class="paired-result">{chart or caption}</div></div>'
        f'<p class="note">{escape(method)}</p></section>'
        '<section id="checks"><h2>검토 기준</h2><ul class="checks">'
    )
    md = [
        f"# {title}",
        status,
        summary,
        action,
        f"## {_md(metric)}",
        meaning,
        " · ".join(f"{label} {value}" for label, value in evidence),
        caption,
        method,
        "## 검토 기준",
    ]
    for key, reason in _rules(result, frequency).items():
        verdict = "충족" if checks[key] else "미충족"
        css = "" if checks[key] else ' class="held"'
        body += (
            f"<li{css}><strong>{_LABELS[key]}</strong><em>{verdict}</em>"
            f"<span>{escape(reason)}</span></li>"
        )
        md.append(f"- {_LABELS[key]} · {verdict} · {_md(reason)}")
    regions, region_text = _regions(result["groups"], frequency)
    body += (
        f'</ul></section><section id="regions"><h2>지역별 성능</h2>{regions}</section>'
        '<section id="audit"><h2>감사 기록</h2>'
    )
    md.extend(("## 지역별 성능", region_text, "## 감사 기록"))
    for key, label in _AUDIT.items():
        body += f"<p>{label} <code>{escape(record[key])}</code></p>"
        md.append(f"{label} {_md(record[key])}")
    return page(
        title, "합성 연구 · 후보 비교", nav, body + "</section>", extra_css=_CSS
    ), "\n\n".join(md) + "\n"
