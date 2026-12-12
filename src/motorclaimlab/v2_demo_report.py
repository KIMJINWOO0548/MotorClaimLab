"""Link local synthetic runs and compare cost changes on a common, zero-marked axis."""

from html import escape
from math import isfinite
from pathlib import Path

from .v2_bundle import write_bytes
from .v2_ui import page

_STEPS = (
    ("normal", "PASS", 0, "기준 충족"),
    ("degraded-1", "REVIEW", 2, "성능 저하 검토"),
    ("degraded-2", "RETRAIN_REQUESTED", 3, "재학습 요청"),
)
_CSS = """
.study-links{display:flex;flex-wrap:wrap;gap:1.5rem;margin-top:1.4rem}
.study-links a,.trend a{font-weight:700}
.study-links a{display:inline-block;border:1px solid #00635e;padding:.55rem 1rem}
.study-links a:hover{background:#e0f2ef}
.trend{--tone:#00635e;display:grid;grid-template-columns:14rem minmax(0,1fr) 14rem;
 gap:1.4rem;background:white;border-bottom:1px solid #c8d4d1;align-items:center;
 padding:.9rem 1.2rem}
.trend.alert{--tone:#aa4021}
.trend small{display:block;color:#485e60;font-size:.9rem}
.whisker{position:relative;height:3rem;margin-inline:.5rem}
.whisker i,.whisker b,.whisker span{position:absolute;color:var(--tone)}
.whisker span{height:100%;border-inline-start:1px dashed #485e60}
.whisker i{height:1.1rem;top:.95rem;border-inline:2px solid}
.whisker i::before{content:"";position:absolute;top:50%;width:100%;border-top:2px solid}
.whisker b{width:.9rem;height:.9rem;top:1.05rem;border:7px solid;border-radius:50%;
 transform:translateX(-50%)}
.trend strong{color:var(--tone)}
.trend + .note{margin-top:1rem}
@media(max-width:54rem){
 .trend{grid-template-columns:1fr 1fr;gap:.6rem;padding:1rem}
 .whisker{grid-row:2;grid-column:1/-1}
 .trend>div:last-child{text-align:right}
 .study-links{gap:.65rem}
}
@media(max-width:28rem){
 .trend{grid-template-columns:1fr}
 .trend>div:last-child{text-align:left}
 .whisker{grid-row:3}
}
"""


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


def _trends(windows):
    baseline = windows[0]["reference_cost_per_1000_claims"]
    values = [row["cost_per_1000_claims"] - baseline for row in windows]
    low = min(0, *values, *(row["lower_95"] for row in windows))
    high = max(0, *values, *(row["upper_95"] for row in windows))

    def x(value):
        return 4 + 92 * (value - low) / (high - low or 1)

    for i, (row, delta) in enumerate(zip(windows, values, strict=True)):
        name, _, _, label = _STEPS[i]
        lower, upper = row["lower_95"], row["upper_95"]
        current = row["cost_per_1000_claims"]
        yield (
            f'<div class="trend{" alert" if i else ""}">'
            f'<div><a href="{name}/report.html">{i + 1}차 감시 · {label}</a>'
            f"<small>가정 비용 {current:,.6g}</small></div>"
            f'<div class="whisker" aria-hidden="true"><span style="left:{x(0):.6f}%"></span>'
            f'<i style="left:{x(lower):.6f}%;width:{x(upper) - x(lower):.6f}%"></i>'
            f'<b style="left:{x(delta):.6f}%"></b></div>'
            f"<div><strong>차이 {delta:+,.6g}</strong>"
            f"<small>95% 구간 [{lower:,.6g}, {upper:,.6g}]</small></div></div>"
        )


def _capacity(reviews):
    if reviews is None:
        return ""
    validation, test, limit = (reviews[key] for key in ("validation", "test", "limit"))
    if not all(type(v) is int and v >= 0 for v in (validation, test, limit)):
        raise ValueError("Invalid demonstration review totals")
    label = f"조사량 · 검증 {validation:,}건 → 테스트 {test:,}건 · 한도 {limit:,}건"
    if test > limit:
        return f'<p class="warning">{label} · {test - limit:,}건 초과</p>'
    return f"<p>{label} 이내</p>"


def render_index(root: Path, summary: dict) -> None:
    """Render only the demonstrated timeline, using a fixed allowlist of relative links."""
    _check(summary)
    windows = summary["windows"]
    reference = windows[0]["reference_cost_per_1000_claims"]
    body = (
        '<p class="lead">합성 청구에서 고액 손해를 놓치는 비용과 조사 비용을 비교합니다. '
        "검증에서 고정한 규칙을 유지한 채 세 기간의 성능 변화를 살펴보세요.</p>"
        f"{_capacity(summary['study'].get('reviews'))}"
        '<div class="study-links" id="study"><a href="study/report.html">조사 규칙과 비용 비교</a>'
        '<a href="explanation/case-report.html">건별 기여도와 감사 이력</a></div>'
        '<p class="note">건별 자료는 로컬 전용입니다. 이 폴더를 외부에 공유하지 마세요.</p>'
        '<section id="trend"><h2>두 기간 연속 성능 저하 기준을 넘었습니다</h2>'
        "<p>청구 1,000건당 가정 비용을 같은 기준 기간과 비교했습니다. "
        f"기준 비용은 {reference:,.6g}입니다.</p>"
        '<p class="note">점은 비용 차이, 가로선은 95% 구간입니다. '
        "세로 점선 오른쪽은 기준보다 높은 비용을 뜻합니다.</p>"
        + "".join(_trends(windows))
        + '<p class="note">마지막 기간에 재학습 요청을 등록했습니다. '
        "모델은 변경되지 않았습니다. 각 기간의 링크에서 입력 분포와 성능 판정을 확인하세요.</p>"
        '</section><section id="limits"><h2>연구 범위</h2>'
        "<p>성능 저하를 의도적으로 만든 합성 예제입니다. "
        "실제 보험 계약과 절감액을 나타내지 않습니다. "
        "모든 입력과 보고서는 이 폴더에 저장됩니다.</p>"
        f'<p class="note">시드 {escape(str(summary["seed"]))} · '
        "실행별 검증값은 <code>summary.json</code>에 기록했습니다.</p></section>"
    )
    html = page(
        "고액 청구 조사 규칙의 검증과 감시",
        "합성 연구 실습",
        [("study", "연구 결과"), ("trend", "기간별 변화"), ("limits", "연구 범위")],
        body,
        extra_css=_CSS,
    )
    write_bytes(root / "index.html", html.encode("utf-8"))
