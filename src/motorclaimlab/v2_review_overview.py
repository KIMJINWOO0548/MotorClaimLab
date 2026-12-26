"""Aggregate-only companion to the synthetic monitoring dashboard."""

from math import isclose, isfinite

from .v2_demo_report import _LOGO, _ROAD, _icon, _toggle
from .v2_demo_style import STYLE
from .v2_pair import GATES, paired_checks
from .v2_review_style import REVIEW_STYLE

_LABELS = {
    "noninferiority": "비열등성",
    "capacity": "조사 한도",
    "support": "평가 표본",
    "calibration": "확률 보정",
    "groups": "지역별 성능",
    "explanation": "설명 재구성",
}


def _comparison(summary):
    """Only accept the complete synthetic HOLD scenario. Do not interpolate source strings."""
    candidate, review = summary["candidate"], summary["review"]
    result = candidate["comparison"]
    before, after = result["champion"], result["candidate"]
    checks = result["checks"]
    if (
        summary["source"] != "synthetic"
        or summary["track"] != "claim_severity"
        or summary["monitor"]["statuses"] != ["PASS", "REVIEW", "RETRAIN_REQUESTED"]
        or review["action"] != "HOLD"
        or review["reason"] != "DEMO_HOLD_ONLY"
        or review["champion_unchanged"] is not True
        or result["metric"] != "cost_per_1000"
        or result["unit"] != "units"
        or checks.keys() != _LABELS.keys()
        or any(type(flag) is not bool for flag in checks.values())
        or not checks["support"]
        or result["eligible"] is not all(checks.values())
        or candidate["status"] != ("READY" if result["eligible"] else "HELD")
        or candidate["failed_checks"] != sorted(k for k, passed in checks.items() if not passed)
    ):
        raise ValueError("Inconsistent review demo")
    limit = result["capacity"]["max_reviews"]
    sample = result["explanation"]
    counts = (
        limit,
        result["rows"],
        result["draws"],
        result["blocks"],
        sample["sample_size"],
        before["reviews"],
        after["reviews"],
    )
    values = (
        result["delta"],
        result["margin"],
        result["lower_95"],
        result["upper_95"],
        before["value"],
        after["value"],
        after["calibration_gap"],
        sample["max_error"],
    )
    if (
        any(type(n) is not int or n < 0 for n in counts)
        or any(type(x) not in (float, int) or not isfinite(x) for x in values)
        or not 0 < limit <= result["rows"]
        or any(x["max_reviews"] != limit or x["reviews"] > result["rows"] for x in (before, after))
        or not isclose(result["delta"], after["value"] - before["value"], abs_tol=1e-10)
        or not isclose(result["margin"], before["value"] * GATES["relative_margin"])
        or result["lower_95"] > result["upper_95"]
        or result["blocks"] > result["rows"]
        or result["draws"] != GATES["draws"]
        or not 0 <= after["calibration_gap"] <= 1
        or sample["max_error"] < 0
        or not result["groups"]
        or any(type(g["passed"]) is not bool for g in result["groups"])
        or checks != paired_checks(result)
    ):
        raise ValueError("Inconsistent paired measurements")
    return result


def _signed(value):
    return f"{value:+,.3f}".removesuffix("0").replace("-", "−")


def _cost(data):
    low, high = data["lower_95"], data["upper_95"]
    delta, margin = data["delta"], data["margin"]
    left, right = min(0, low, delta), max(0, high, margin, delta)
    before, after = data["champion"]["value"], data["candidate"]["value"]

    def x(value):
        return 50 if left == right else 5 + 90 * (value - left) / (right - left)

    difference = _signed(delta).removesuffix(".00")
    over = high - margin
    if over > 0:
        gap = _signed(over)[1:] if over >= 0.001 else f"{over:.2g}"
        finding = f"상한이 허용 한계를 {gap} 초과했습니다."
    else:
        finding = "구간 상한이 허용 한계 이내입니다."
    return f"""
    <section class="panel chart" aria-labelledby="cost-heading">
      <h2 id="cost-heading">청구 1,000건당 가정 비용 차이</h2>
      <div class="change-value"><b>{difference}</b>
        <span>기준 {before:,.0f} {_icon("arrow")} 후보 {after:,.0f}</span></div>
      <figure class="interval">
        <figcaption>후보 − 기준
          <strong>95% 구간 [{_signed(low)}, {_signed(high)}]</strong></figcaption>
        <div aria-hidden="true" class="ruler"
             style="--zero:{x(0):.5f}%;--threshold:{x(margin):.5f}%">
          <i class="guard"></i><i class="origin"></i>
          <i class="whisker" style="left:{x(low):.5f}%;width:{x(high) - x(low):.5f}%"></i>
          <i class="estimate" style="left:{x(delta):.5f}%"></i>
        </div>
        <div class="chart-key"><span>비용 차이</span><span>차이 없음</span>
          <span>허용 한계 {_signed(margin)}</span></div>
        <p class="limit-finding">{finding}</p>
      </figure>
    </section>"""


def _capacity(data):
    limit = data["capacity"]["max_reviews"]
    before, after = data["champion"]["reviews"], data["candidate"]["reviews"]
    maximum = max(before, after, limit) * 1.08

    def bar(name, count):
        return f"""<div class="load-item">
          <div class="row"><span>{name}</span><b>{count:,}건</b></div>
          <div class="measure" aria-hidden="true" style="--quota:{100 * limit / maximum:.5f}%">
            <i style="width:{100 * min(limit, count) / maximum:.5f}%"></i>
            <i style="width:{100 * max(0, count - limit) / maximum:.5f}%"></i>
          </div>
        </div>"""

    excess = after - limit
    line = f"조사 한도 {excess:,}건 초과" if excess > 0 else "후보가 한도 이내입니다"
    status = "over" if excess > 0 else "within"
    return f"""
    <section class="panel allocation" aria-labelledby="load-heading">
      <div class="row"><h2 id="load-heading">조사 대상 건수</h2>
        <strong>한도 {limit:,}건</strong></div>
      {bar("기준 모델", before)}{bar("후보 모델", after)}
      <p class="quota-note {status}">{_icon("alert" if excess > 0 else "info")}{line}</p>
    </section>"""


def _checks(data):
    checks = data["checks"]
    current, sample = data["candidate"], data["explanation"]
    groups = data["groups"]
    n_ok = sum(group["passed"] is True for group in groups)
    items = {
        "noninferiority": (
            f"95% 구간 상한 {_signed(data['upper_95'])}",
            f"{_signed(data['margin'])} 이하 · 기준 비용의 {GATES['relative_margin']:.0%}",
        ),
        "capacity": (f"{current['reviews']:,}건", f"{current['max_reviews']:,}건 이하"),
        "support": (
            f"{data['rows']:,}건 · {data['blocks']}개 블록",
            f"{GATES['min_rows']:,}건 이상 · 블록 {GATES['min_blocks']}개 이상"
            f" · 양성·음성 각 {GATES['min_class']}건 이상",
        ),
        "calibration": (
            f"평균 확률과 실제 비율 차이 {current['calibration_gap'] * 100:.2f}%p",
            f"{GATES['max_calibration_gap'] * 100:g}%p 이하",
        ),
        "groups": (
            f"{len(groups)}개 지역 중 {n_ok}개 충족",
            f"모든 지역에서 표본 충족 · 비용 증가 {GATES['group_relative_margin']:.0%} 이내",
        ),
        "explanation": (
            f"{sample['sample_size']}건 · 최대 오차 {sample['max_error']:.2g}",
            f"{GATES['explanation_samples']}건 · 오차 {GATES['max_reconstruction_error']:g} 이하",
        ),
    }
    rows = []
    for key in sorted(_LABELS, key=checks.get):
        passed = checks[key]
        observed, limit = items[key]
        rows.append(
            f'<li class="{"passed" if passed else "failed"}"><b>{_LABELS[key]}</b>'
            f"<span>{observed}</span><small>{limit}</small>"
            f'<span class="flag {"s0" if passed else "s2"}">'
            f"{'충족' if passed else '미충족'}</span></li>"
        )
    count = len(checks) - sum(checks.values())
    control = (
        _toggle(
            "filter",
            "판정별 기준 보기",
            [("all-checks", "전체"), ("failed-only", f"미충족 {count}")],
        )
        if count
        else '<strong class="ok">모두 충족</strong>'
    )
    return f"""<section id="policies" class="panel sheet rules">
      <div class="row"><h2>후보 평가 기준</h2>{control}</div>
      <div class="columns" aria-hidden="true"><span>검토 항목</span><span>후보 평가값</span>
        <span>충족 조건</span><span>판정</span></div>
      <ul>{"".join(rows)}</ul>
      <details><summary>비용 차이와 95% 구간 읽는 법</summary>
        <p>같은 청구에 두 모델을 적용한 뒤 달력 블록을 쌍으로 {data["draws"]}회 재표집했습니다.
        후보에서 기준을 뺀 값이 음수면 이 표본에서는 후보의 가정 비용이 더 낮습니다.
        비열등성은 차이의 95% 구간 상한으로 판단합니다. 상한이 허용 한계 이하여야 통과합니다.</p>
      </details>
    </section>"""


def _late_labels(monitor, public):
    entry = monitor.get("delayed")
    if entry is None:
        return ""
    n, mature = entry["rows"], entry["mature_rows"]
    count, limit = entry["reviews"], entry["limit"]
    if (
        any(type(x) is not int for x in (n, mature, count, limit))
        or not 0 <= mature < n
        or not 0 <= count <= n
        or not 0 <= limit <= n
        or entry["corrected_mature_rows"] != n
        or entry["performance_signal"] != "PERFORMANCE_PENDING"
        or entry["status"] not in ("PERFORMANCE_PENDING", "REVIEW")
        or entry["corrected_status"] != "RETRAIN_REQUESTED"
    ):
        raise ValueError("Inconsistent label correction")
    links = (
        ""
        if public
        else (
            '<div class="by"><a class="go" href="monitoring/pending/report.html">정정 전 보고서</a>'
            '<a class="go" href="monitoring/degraded-2/report.html">정정 후 보고서</a></div>'
        )
    )
    return f"""<details class="delay">
      <summary>마지막 감시 기간의 라벨 지연 {n - mature:,}건</summary>
      <p><b>성능 판정 보류</b> · 청구 {n:,}건 중 {mature:,}건만 결과가 확정됐습니다.
      조사 대상 {count:,}건과 한도 {limit:,}건은 이때도 비교할 수 있습니다.</p>
      <p><b>라벨 도착 후</b> · 하루 뒤 같은 기간의 {n:,}건을 모두 평가했습니다.
      조사 건수는 그대로였고 두 기간 연속 성능 저하가 확인돼 재학습을 요청했습니다.</p>
{links}
    </details>"""


def _navigation(public):
    links = (
        ("home", "overview", "검토 요약"),
        ("strategy", "policies", "평가 기준"),
        ("history", "trend", "검토 이력"),
        ("source", "limits", "연구 정보"),
    )
    nav = "".join(
        f'<a class="{icon}" href="#{target}">{_icon(icon)}{label}</a>'
        for icon, target, label in links
    )
    if not public:
        nav += (
            f'<h2>상세 보고서</h2><a href="monitoring/index.html">{_icon("inputs")}기간별 감시</a>'
            f'<a href="candidate/report.html">{_icon("layers")}후보 비교</a>'
        )
    return (
        f'<aside>{_LOGO}<nav aria-label="연구 메뉴"><h2>분석 메뉴</h2>{nav}</nav>'
        f'<div class="side-end">{_ROAD}<p><b>자동차보험 청구 연구'
        "</b>MotorClaimLab &nbsp; / &nbsp; v2</p></div></aside>"
    )


def render_overview(summary: dict, *, public: bool) -> str:
    data = _comparison(summary)
    ready = data["eligible"]
    verdict = "승격 검토 가능" if ready else "승격 보류"
    reasons = [label for key, label in _LABELS.items() if not data["checks"][key]]
    lead = (
        "평가 당시 모든 기준을 충족했습니다. 모의 보류로 이번 요청을 종료했습니다."
        if ready
        else "미충족 항목 · " + ", ".join(reasons)
    )
    receipt = (
        ""
        if public
        else f'<a class="go" href="review/review.json">검토 영수증 {_icon("external")}</a>'
    )
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';
 base-uri 'none'; form-action 'none'">
<title>후보 모델 검토 · MotorClaimLab</title><style>{STYLE}{REVIEW_STYLE}</style></head>
<body><a class="skip" href="#overview">본문 바로가기</a>{_navigation(public)}
<main id="overview"><div class="topbar"><div class="inside">
  <div class="by">{_icon("layers")}모델 검증 {_icon("right")}<strong>고액 청구</strong></div>
  <div class="actions"><span class="sample">합성 데이터</span>
    <a href="#limits">{_icon("info")}연구 정보</a></div>
</div></div><div class="inside">
  <div class="row heading"><div><div class="by"><h1>후보 모델 검토</h1>
    <span class="flag {"s0" if ready else "s2"}">{verdict}</span></div><p>{lead}</p></div>
    <div class="dates">{_icon("layers")}합성 청구 {data["rows"]:,}건 · 동일 평가 표본</div></div>
  <div class="hero">{_cost(data)}{_capacity(data)}</div>
  {_checks(data)}
  <section class="panel sheet" id="trend"><div class="row"><h2>검토 이력</h2>{receipt}</div>
    <ol class="trail"><li><strong>재학습 요청</strong>
      <p>두 기간 연속 성능 저하를 확인했습니다.</p></li>
    <li><strong>후보 평가 · {verdict}</strong>
      <p>모의 승인 후 새 기간에서 두 모델을 비교했습니다.</p></li>
    <li><strong>모의 검토 · 기준 모델 유지</strong>
      <p>평가 결과와 별개로 이번 요청은 모의 보류로 종료했습니다.</p></li></ol>
    {_late_labels(summary["monitor"], public)}
  </section>
  <section id="limits" class="limits"><h2>연구 정보</h2><p>합성 자료를 이용한 교육용 실습입니다.
  비용은 가정한 단위로 계산했습니다. 실제 손해액이나 비용 절감 실적을 추정하지 않습니다.
  이 실습은 외부 배포나 보험금 지급 판단을 수행하지 않습니다.</p></section>
  <footer>MotorClaimLab · 교육용 모의 실험<a href="#overview">처음으로 ↑</a></footer>
</div></main></body></html>"""
