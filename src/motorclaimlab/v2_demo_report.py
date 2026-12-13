"""Interactive, offline views of the sealed synthetic study and its three monitoring windows."""

from datetime import date, timedelta
from math import ceil, floor, isfinite, log10
from pathlib import Path

from .v2_bundle import write_bytes
from .v2_demo_style import STYLE

_STEPS = (
    ("normal", "PASS", 0, "기준 충족"),
    ("degraded-1", "REVIEW", 2, "성능 저하 검토"),
    ("degraded-2", "RETRAIN_REQUESTED", 3, "재학습 요청"),
)
_NAMES = {
    "fixed_0_5": "고정 0.5",
    "theoretical": "이론 임계치",
    "cost_optimal": "비용 최적",
    "f1_optimal": "F1 최적",
    "all": "모두 조사",
    "none": "조사 없음",
}
_FEATURES = {
    "DrivAge": "운전자 연령",
    "VehAge": "차량 연식",
    "VehPower": "차량 출력",
    "BonusMalus": "할인·할증 등급",
    "Area": "도시화 구분",
    "Density": "인구 밀도",
    "Region": "지역",
    "VehGas": "연료 종류",
    "VehBrand": "차량 브랜드",
    "score": "모델 점수",
}


def _check(summary: dict):
    if (
        summary["track"] != "claim_severity"
        or summary["source"] != "synthetic"
        or summary["study"]["report"] != "study/report.html"
        or summary["explanation"]["report"] != "explanation/case-report.html"
        or len(summary["windows"]) != len(_STEPS)
    ):
        raise ValueError("Expected the complete local synthetic demonstration")
    for i, (row, (name, status, code, _)) in enumerate(
        zip(summary["windows"], _STEPS, strict=True)
    ):
        if (
            row["name"] != name
            or row["report"] != f"{name}/report.html"
            or row["status"] != status
            or row["exit_code"] != code
            or row["breach_count"] != i
            or bool(row["request_id"]) != (code == 3)
        ):
            raise ValueError("Unexpected monitoring sequence")
        low, high = row["lower_95"], row["upper_95"]
        current, reference = row["cost_per_1000_claims"], row["reference_cost_per_1000_claims"]
        if (
            not all(
                type(v) in (float, int) and isfinite(v) for v in (low, high, current, reference)
            )
            or low > high
            or (i and (low <= 0 or current <= reference))
            or min(current, reference) < 0
            or reference != summary["windows"][0]["reference_cost_per_1000_claims"]
        ):
            raise ValueError("Expected a common performance reference and finite intervals")


_ICONS = {
    "home": "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
    "history": "M2 12h5l3-8 4 16 3-8h5",
    "strategy": "M4 4v16h16M8 16v-5m5 5V5m5 11V8",
    "inputs": "M4 7h8m4 0h4M4 17h4m4 0h8M12 4h4v6h-4zM8 14h4v6H8z",
    "source": "M10 3H5v18h14V9l-6-6h-3m3 0v6h6M9 13h6m-6 4h6",
    "cases": "M15 15l6 6M4 10a6 6 0 1 1 12 0 6 6 0 0 1-12 0",
    "right": "M9 6l6 6-6 6",
    "arrow": "M5 12h14m-6-6 6 6-6 6",
    "external": "M6 18 18 6M7 6h11v11",
    "calendar": "M4 5h16v16H4zM4 10h16M8 3v4m8-4v4",
    "info": "M12 21a9 9 0 1 1 0-18 9 9 0 0 1 0 18M12 11v5m0-9v.5",
    "alert": (
        "M10.3 4.3 2.5 18A2 2 0 0 0 4.2 21h15.6a2 2 0 0 0 1.7-3"
        "L13.7 4.3a2 2 0 0 0-3.4 0M12 10v4m0 3v.3"
    ),
    "layers": "M12 3 2 8l10 5 10-5zM2 12l10 5 10-5M2 16l10 5 10-5",
}


def _icon(name):
    return (
        f'<svg aria-hidden="true" class="icon {name}" fill="none" viewBox="0 0 24 24" '
        f'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
        f'<path d="{_ICONS[name]}"/></svg>'
    )


_LOGO = """<div class="logo"><svg viewBox="0 0 36 36" aria-hidden="true">
 <path fill="#69edcf" d="M0 30 9 6h6l3 11 7-11h6l5 24h-7l-3-14-10 15-5-14-5 13Z"/>
 </svg><span>MotorClaim<b>Lab</b></span></div>"""

# Original vehicle outline is decoration only. No simulated telemetry.
_ROAD = """<svg viewBox="0 0 225 105" class="road" aria-hidden="true" fill="none">
 <g stroke="#294057">
 <path d="M-5 94h238M5 84h200M23 75h158M100 65l-130 51M135 65l84 48M110 64
   l-41 46M124 68l17 41"/>
 <path d="m0 61 65-36 30 11 43-25 94 44M0 54l43-26 18 1 20-8 47 17 13-3 37 10 47-21"/></g>
 <g stroke="#76aea9" stroke-width="1.35" stroke-linejoin="round">
 <path fill="#11293b" d="M20 73l3-13 9-4 25-5 31-17q7-4 30-4 15 0 28 6
   l24 12 25 7 10 8 1 10-9 4H24Z"/>
 <path d="M68 50 93 36q4-2 15-2l-2 15Zm45-16 1 15 45-1-18-10q-6-3-28-4ZM23 62
   l20-3M185 57l17 7-17-2-6-5zm-111 4 70-5M79 72h61m-30-21v20
   m7-18h7"/>
 <g fill="#101f31"><circle cx="53" cy="74" r="13"/><circle cx="167" cy="74" r="13"/>
 <circle cx="53" cy="74" r="7"/><circle cx="167" cy="74" r="7"/></g></g></svg>"""


def _nav(public, extended):
    links = [("home", "overview", "검증 개요"), ("history", "trend", "기간별 감시")]
    if extended:
        links += [("strategy", "policies", "조사 정책"), ("inputs", "drift", "입력 분포")]
    links.append(("source", "limits", "연구 정보"))
    nav = "".join(
        f'<a class="{icon}" href="#{anchor}">{_icon(icon)}{label}</a>'
        for icon, anchor, label in links
    )
    if not public:
        nav += (
            '<h2>상세 보고서</h2><a href="study/report.html">'
            f"{_icon('strategy')}모델 비교{_icon('external')}</a>"
            '<a href="explanation/case-report.html">'
            f"{_icon('cases')}건별 설명{_icon('external')}</a>"
        )
    return (
        f'<aside>{_LOGO}<nav aria-label="연구 메뉴"><h2>분석 메뉴</h2>{nav}</nav>'
        f'<div class="side-end">{_ROAD}<p><b>자동차보험 청구 연구'
        "</b>MotorClaimLab &nbsp; / &nbsp; v2</p></div></aside>"
    )


def _toggle(name, legend, choices, selected=0):
    options = "".join(
        f'<input type="radio" name="{name}" id="{key}"{" checked" if selected == i else ""}>'
        f'<label for="{key}">{label}</label>'
        for i, (key, label) in enumerate(choices)
    )
    return f'<div class="toggle" role="radiogroup" aria-label="{legend}">{options}</div>'


def _chart(values, delta):
    top = max(values) or 1
    power = 10 ** floor(log10(top / 4)) / 4
    step = ceil(top / 4 / power) * power
    minimum = min(0, floor(min(values) / step) * step)
    maximum = 4 * step

    def y(v):
        return 100 * (maximum - v) / (maximum - minimum)

    points = [(i * 100 / 3, y(v)) for i, v in enumerate(values)]
    ticks = ""
    for i in range(5):
        value = minimum + (maximum - minimum) * i / 4
        ticks += f'<span class="tick" style="top:{y(value):.3f}%">{value:,.5g}</span>'
    path = " ".join(f"{x:.4f},{height:.4f}" for x, height in points)
    fill = ",".join(f"{x:.4f}% {height:.4f}%" for x, height in points)
    labels = ("기준", "1차", "2차", "3차")
    text = " · ".join(f"{label} {v:,.6g}" for label, v in zip(labels, values, strict=True))
    plot = (
        f'<div class="plot" role="img" aria-label="{text}">{ticks}'
        f'<div class="fill" style="clip-path:polygon(0 100%,{fill},100% 100%)"></div>'
        '<svg aria-hidden="true" viewBox="0 0 100 100" preserveAspectRatio="none">'
        '<path d="M0 0H100M0 25H100M0 50H100M0 75H100M0 100H100"'
        ' vector-effect="non-scaling-stroke" stroke="#345067"/>'
        f'<polyline points="{path}" vector-effect="non-scaling-stroke" stroke="#68f2d2"'
        ' stroke-width="3" stroke-linejoin="round" fill="none"/></svg>'
    )
    for i, (x, height) in enumerate(points):
        pos = f"left:{x:.4f}%;top:{height:.4f}%"
        end = " last" if i == 3 else ""
        n = f"{values[i]:+,.6g}" if delta and i else f"{values[i]:,.6g}"
        plot += (
            f'<span class="xtick" style="left:{x:.4f}%">{labels[i]}</span>'
            f'<i class="mark{end}" style="{pos}"></i><b class="point{end}" style="{pos}">{n}</b>'
        )
    return plot + "</div>"


def _hero(windows):
    ref = windows[0]["reference_cost_per_1000_claims"]
    series = [ref, *(w["cost_per_1000_claims"] for w in windows)]
    diff = [v - ref for v in series]
    controls = _toggle(
        "measure", "비용 그래프 기준", [("total", "가정 비용"), ("change", "기준 대비")]
    )
    return (
        '<section class="panel chart"><div class="row"><h2>청구 1,000건당 가정 비용</h2>'
        f'{controls}</div><div class="primary"><div class="amount"><b>{series[-1]:,.6g}</b>'
        f"<span>기준 대비 {diff[-1]:+,.6g}</span></div>{_chart(series, False)}</div>"
        f'<div class="alt"><div class="amount"><b>{diff[-1]:+,.6g}</b>'
        f"<span>기준 비용 {ref:,.6g}</span></div>{_chart(diff, True)}</div></section>"
    )


def _capacity(reviews):
    if reviews is None:
        return '<section class="panel load"><h2>조사 한도</h2><p>조사량 자료 없음</p></section>'
    val, test, limit = (reviews[k] for k in ("validation", "test", "limit"))
    if not all(type(v) is int and v >= 0 for v in (val, test, limit)):
        raise ValueError("Invalid demonstration review totals")
    percent = f"{100 * test / limit:.1f}%" if limit else "산출 불가"
    diff = test - limit
    alert = f"한도 {limit:,}건 · {diff:,}건 초과" if diff > 0 else f"한도 {limit:,}건 이내"
    # Both arcs use the same scale. The fine tick marks the actual review limit.
    total = max(test, limit, 1)
    arc = "M14 119a106 106 0 0 1 212 0"

    def line(value, color):
        return (
            (
                f'<path d="{arc}" stroke="{color}" pathLength="100" '
                f'stroke-dasharray="{value * 100 / total:.4f} 101"/>'
            )
            if value
            else ""
        )

    dial = (
        f'<svg viewBox="0 0 240 126" aria-hidden="true" fill="none">'
        f'<g stroke-width="17"><path d="{arc}" stroke="#edf1f5"/>'
        + line(test, "#f4774b")
        + line(min(test, limit), "#0a9d86")
        + "</g>"
        f'<path d="M1 119h26" transform="rotate({180 * limit / total:.4f}'
        ' 120 119)" stroke="#233c50" stroke-width="2.6"/></svg>'
    )
    return (
        '<section class="panel load"><div class="row"><h2>조사 한도 사용률</h2>'
        f'<a href="#policies" class="go">정책 비교 {_icon("arrow")}</a></div>'
        f'<div class="dial">{dial}<strong>{percent}'
        "</strong><small>테스트 조사량 / 한도</small></div>"
        f'<div class="volumes"><span>검증 {val:,}건</span>테스트 {test:,}건</div>'
        '<p class="muted">검증에서 정한 임계치를 테스트에도 적용</p>'
        f'<div class="excess{"" if diff > 0 else " ok"}">'
        f"{_icon('alert' if diff > 0 else 'info')}{alert}</div></section>"
    )


def _period(row):
    if "start" not in row:
        return ""
    start = date.fromisoformat(row["start"][:10])
    last = date.fromisoformat(row["end"][:10]) - timedelta(days=1)
    return f"{start:%m.%d} – {last:%m.%d}"


def _history(windows, public):
    low = min(0, *(row["lower_95"] for row in windows))
    high = max(0, *(row["upper_95"] for row in windows))

    def x(value):
        return 4 + 92 * (value - low) / (high - low or 1)

    rows = ""
    for i, row in enumerate(windows):
        name, _, _, label = _STEPS[i]
        lower, upper = row["lower_95"], row["upper_95"]
        cost = row["cost_per_1000_claims"]
        delta = cost - row["reference_cost_per_1000_claims"]
        flag = f'<span class="flag s{i}">{label}</span>'
        if not public:
            flag = (
                f'<a href="{name}/report.html" aria-label="{i + 1}차 {label} 보고서">'
                f"{flag}{_icon('arrow')}</a>"
            )
        rows += (
            f'<tr><th scope="row">{i + 1}차 감시<small>{_period(row)}</small></th>'
            f'<td class="number"><strong>{cost:,.6g}</strong></td>'
            f'<td class="{"rise" if i else ""}"><span class="sr">기준 대비 </span>'
            f"{delta:+,.6g}</td>"
            '<td class="interval"><div class="track"'
            f' aria-hidden="true"><span style="left:{x(0):.4f}%"></span>'
            f'<i style="left:{x(lower):.4f}%;width:{x(upper) - x(lower):.4f}%"></i>'
            f'<b style="left:{x(delta):.4f}%"></b></div></td>'
            f'<td><small><span class="sr">95% 구간 </span>[{lower:,.6g}, {upper:,.6g}]</small></td>'
            f"<td>{flag}</td></tr>"
        )
    return (
        '<section id="trend" class="panel sheet"><div class="row"><h2>기간별 감시</h2>'
        f'<span class="muted">기준 기간의 비용 {windows[0]["reference_cost_per_1000_claims"]:,.6g}'
        " 대비 차이와 95% 구간</span></div>"
        '<table><caption class="sr">합성 청구 1,000건당 가정 비용과 기준 대비 차이</caption>'
        "<thead><tr><th>감시 기간</th><th>가정 비용</th><th>기준 대비</th>"
        '<th class="interval" style="width:20%">차이와 구간'
        "</th><th>95% 구간</th><th>판정</th></tr></thead>"
        f'<tbody>{rows}</tbody></table><p class="muted">{_icon("info")}'
        "두 기간 연속 성능이 저하돼 재학습을 요청했습니다. "
        "모델은 변경되지 않았습니다.</p></section>"
    )


def _meter(value, maximum, limit=None):
    mark = "" if limit is None else f'<b style="left:{100 * limit / maximum:.4f}%"></b>'
    cls = " over" if limit is not None and value > limit else ""
    return (
        f'<span class="meter{cls}" aria-hidden="true"><i'
        f' style="width:{100 * value / maximum:.4f}%"></i>'
        f"{mark}</span>"
    )


def _policies(study):
    data = study.get("policies")
    if not data:
        return '<div id="policies"></div>'
    controls = _toggle(
        "comparison", "정책 비교 지표", [("costs", "가정 비용"), ("reviews", "조사량")]
    )
    limit = study["reviews"]["limit"]
    body = ""
    for key, css, title in (
        ("total_cost", "primary", "가정 비용"),
        ("review_count", "alt", "조사량"),
    ):
        scale = max(1, limit if key == "review_count" else 0, *(data[k][key] for k in _NAMES))
        rows = ""
        for name, label in _NAMES.items():
            stats = data[name]
            v = stats[key]
            amount = stats["review_count"]
            over = amount > limit
            mark = limit if key == "review_count" else None
            amount_label = "초과" if over else "이내"
            rows += (
                f'<tr class="{"selected" if name == "cost_optimal" else ""}">'
                f'<th scope="row">{label}</th><td class="ticks">{_meter(v, scale, mark)}</td>'
                f"<td><strong>{v:,}</strong></td><td>{stats['fn']:,}</td><td>{stats['fp']:,}</td>"
                f'<td><span class="flag s{2 if over else 0}">{amount_label}</span></td></tr>'
            )
        body += (
            f'<div class="{css}"><table><caption class="sr">테스트 정책별 {title}</caption>'
            f'<thead><tr><th>정책</th><th class="interval" style="width:32%"></th><th>{title}</th>'
            f"<th>미탐</th><th>오탐</th><th>한도</th></tr></thead><tbody>{rows}</tbody></table></div>"
        )
    return (
        '<section id="policies" class="sheet panel"><div'
        f' class="row"><h2>조사 정책 비교</h2>{controls}</div>'
        f'{body}<p class="muted">강조한 행은 검증에서 선택한 비용 최적 정책입니다. '
        f"테스트 청구 1,000건 중 조사 한도는 {limit:,}건입니다. "
        "조사 한 건에 1, 고액 청구를 놓친 한 건에 10의 비용을 가정합니다.</p></section>"
    )


def _drift(windows):
    if "drift" not in windows[0]:
        return ""
    controls = _toggle(
        "period", "입력 분포 감시 기간", [(f"p{i}", f"{i}차") for i in range(1, 4)], 2
    )
    scale = max(0.1, *(w["drift"][key][0] for w in windows for key in _FEATURES))
    views = ""
    for n, window in enumerate(windows, 1):
        rows = ""
        signals = window["drift"]
        for key, label in _FEATURES.items():
            psi, ks, state = signals[key]
            result = {"PASS": "이내", "SEVERE": "심각", "WARNING": "주의", "INSUFFICIENT": "보류"}[
                state
            ]
            kstext = f"{ks:.4f}" if ks is not None else "해당 없음"
            rows += (
                f'<tr><th scope="row">{label}</th><td class="ticks">'
                f"{_meter(psi, scale, 0.1)}</td>"
                f"<td>{psi:.4f}</td><td>{kstext}</td><td>{result}</td></tr>"
            )
        views += (
            f'<div class="period p{n}"><table><caption class="sr">{n}차 감시 입력 분포</caption>'
            '<thead><tr><th>항목</th><th class="interval" style="width:32%">PSI 주의 기준 0.10</th>'
            "<th>PSI</th><th>KS 거리</th><th>경보 기준</th></tr>"
            f"</thead><tbody>{rows}</tbody></table></div>"
        )
    return (
        '<section id="drift" class="sheet panel"><div class="row"><h2>입력 분포 변화</h2>'
        f'{controls}</div>{views}<p class="muted">각 기간의 입력과 모델 점수 분포를 '
        "학습 자료와 비교합니다. "
        "분포에 경보가 없어도 고액 청구를 놓치면 비용이 늘 수 있습니다.</p></section>"
    )


def _info(seed, public):
    scope = (
        "공개 화면에는 합성 집계만 담았습니다. 건별 설명은 로컬 실습에서 열 수 있습니다."
        if public
        else "건별 설명과 감사 이력은 로컬 전용입니다. 실습 폴더에는 원본과 사례가 포함됩니다."
    )
    return (
        '<section id="limits" class="sheet panel"><h2>연구 정보</h2>'
        '<p class="muted">합성 고액 청구 분류 실험입니다.'
        " 실제 손해액이나 절감 효과를 측정하지 않았습니다.</p>"
        "<details><summary>어떤 경우에 재학습을 요청하나요?</summary>"
        "<p>각 감시 기간의 비용을 별도 기준 기간과 비교합니다. "
        "비용 차이의 95% 구간은 달력 블록을 재표집해 구합니다. "
        "비용이 100 이상 늘고 구간 하한이 0보다 크면 성능 저하로 봅니다. "
        "첫 번째는 검토하고, 다음 기간에도 이어지면 재학습을 요청합니다.</p></details>"
        "<details><summary>데이터와 검증 조건</summary>"
        f"<p>마지막 두 기간의 고액 발생 확률을 높인 모의 실험입니다. 시드 {int(seed)} · "
        "검증 세트에서 임계치 잠금 · 로지스틱 회귀 · 재표집 200회.</p>"
        f"<p>{scope}</p></details></section>"
    )


def render_index(root: Path, summary: dict, *, public=False) -> None:
    """Render a standalone keyboard-accessible overview without exporting cases or paths."""
    _check(summary)
    windows, study = summary["windows"], summary["study"]
    dates = ""
    if "start" in windows[0]:
        start = date.fromisoformat(windows[0]["start"][:10])
        end = date.fromisoformat(windows[-1]["end"][:10]) - timedelta(days=1)
        dates = f'<div class="dates">{_icon("calendar")}{start:%Y.%m.%d} – {end:%Y.%m.%d}</div>'
    extended = "policies" in study and "drift" in windows[0]
    content = (
        _nav(public, extended)
        + '<main id="overview"><div class="topbar"><div class="inside">'
        + f'<div class="by">{_icon("layers")}모델 검증 '
        f"{_icon('right')}<strong>고액 청구</strong></div>"
        + '<div class="actions"><span class="sample">합성 데이터'
        f'</span><a href="#limits">{_icon("info")}연구 정보</a></div>'
        + '</div></div><div class="inside"><div class="row heading"><div>'
        + '<div class="by"><h1>고액 청구 모니터링</h1><span'
        ' class="flag s2">재학습 요청</span></div>'
        + "<p>조사 한도와 기간별 비용을 비교해 재학습 요청 사유를 확인하세요.</p></div>"
        + dates
        + '</div><div class="hero">'
        + _hero(windows)
        + _capacity(study.get("reviews"))
        + "</div>"
        + _history(windows, public)
        + _policies(study)
        + _drift(windows)
        + _info(summary["seed"], public)
        + "<footer>MotorClaimLab · 교육용 모의 실험<a"
        ' href="#overview">처음으로 ↑</a></footer></div></main>'
    )
    html = f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';
 base-uri 'none'; form-action 'none'">
<title>고액 청구 모니터링 · MotorClaimLab</title><style>{STYLE}</style></head>
<body><a class="skip" href="#overview">본문 바로가기</a>{content}</body></html>"""
    write_bytes(root / "index.html", html.encode("utf-8"))


def publish_overviews(root: Path, summary: dict) -> None:
    """Keep study drill-downs local and render an independent, aggregate-only view."""
    public = root / "public"
    public.mkdir()
    render_index(public, summary, public=True)
    render_index(root, summary)
