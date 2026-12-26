"""Render the offline monitoring aggregate in Korean, including abstentions."""

from fractions import Fraction
from html import escape

from .v2_ui import page

_STATUS = {
    "PASS": "감시 기준을 충족했습니다",
    "REVIEW": "변화 원인을 검토하세요",
    "PERFORMANCE_PENDING": "라벨이 완성될 때까지 성능 판정을 보류합니다",
    "INSUFFICIENT": "표본이 부족해 판정을 보류합니다",
    "RETRAIN_REQUESTED": "재학습 요청을 확인하세요",
    "BLOCKED_DATA": "자료 검증에서 감시를 중단했습니다",
}
_REASONS = {
    "INVALID_REFERENCE": "기준 연구의 원본과 완료 파일의 해시를 대조하세요.",
    "INVALID_WINDOW": "합성 스냅샷과 관측 시각, 라벨, 피처 형식을 확인하세요.",
    "INVALID_HISTORY": "채택한 감시 창의 완료 파일과 보관한 해시를 대조하세요.",
    "INVALID_TIMELINE": "모델 버전, 창 순서와 경계, 과거 계약과의 중복을 확인하세요.",
    "OVERLAPPING_IDENTITIES": "앞선 창과 관측 키, 계약 그룹 또는 계약 번호가 겹치는지 확인하세요.",
    "HISTORY_CONFLICT": "이력이 등록부와 다릅니다. 최근 정정과 채택한 창 순서를 대조하세요.",
    "EPISODE_CLOSED": (
        "이미 검토를 마친 연속 저하 구간입니다. "
        "감시 기록만 저장하고 요청을 다시 발행하지 않았습니다."
    ),
    "OPEN_REQUEST_EXISTS": (
        "다른 구간에서 열린 요청이 있습니다. 이번 창은 기록하고 새 요청 발행은 생략했습니다."
    ),
    "STALE_REFERENCE": (
        "등록부의 기준 모델이 바뀌어 이번 창을 등록하지 않았습니다. "
        "기준 연구와 감시 이력을 다시 확인하세요."
    ),
    "IMMATURE_LABELS": "미성숙 행이 있어 성능을 평가하지 않았습니다. 입력 변화는 별도로 봅니다.",
    "LOW_SUPPORT": "각 창에 1,000행, 빈도는 200 노출년, 심도는 각 클래스 50건 이상이 필요합니다.",
    "INSUFFICIENT_BLOCKS": "달력 블록 수와 블록 경계를 넘는 계약을 확인하세요.",
}


def _num(value):
    return "해당 없음" if value is None else f"{value:,.5g}"


def _performance_lines(record):
    data = record["performance"]
    frequency = record["track"] == "temporal_frequency"
    metric = "노출 가중 포아송 편차" if frequency else "1,000건당 가정 비용"
    yield f"{metric} · {data['signal']} · 성능 기준 {data['reference_rows']:,}행"
    if not frequency:
        scenario = record["scenario"]
        yield f"검증에서 고정한 시나리오 {scenario['id']} · 비용 단위 {scenario['cost_unit']}"
    if data.get("reason"):
        yield _REASONS[data["reason"]]
    if "reference" in data:
        before, current = data["reference"]["value"], data["value"]
        yield f"기준 {_num(before)} → 현재 {_num(current)}"
        if frequency:
            yield f"현재 관측 청구 수 / 예측 청구 수 {_num(data['observed_predicted_ratio'])}"
        else:
            yield (
                f"양성 {data['positives']:,}건 · 음성 {data['negatives']:,}건 · "
                f"Brier {_num(data['brier'])} · 재현율 {_num(data['recall'])}"
            )
    if "delta" in data:
        yield (
            f"변화량 {_num(data['delta'])} · 95% 구간 "
            f"[{_num(data['lower_95'])}, {_num(data['upper_95'])}] · 기준 {_num(data['limit'])}"
        )
        yield (
            f"기준 {data['reference_blocks']:,}개와 현재 {data['current_blocks']:,}개 달력 블록을 "
            "각각 200회 재표집했습니다. 변화량이 경보 기준 이상이고 구간 하한이 0을 넘으면 "
            "성능 저하로 판정합니다."
        )


def _input_table(record):
    header = ["항목", "신호", "PSI", "KS 거리", "미지 범주율"]
    rows = []
    for name, item in record["inputs"].items():
        rate = item["unknown_rate"]
        rows.append(
            [
                name,
                item["signal"],
                _num(item["psi"]),
                _num(item["ks"]),
                "해당 없음" if rate is None else f"{rate:.2%}",
            ]
        )
    order = ["SEVERE", "WARNING", "INSUFFICIENT", "PASS"]
    rows.sort(key=lambda row: order.index(row[1]))
    title = f"학습 기준 {record['training_rows']:,}행과 현재 {record['rows']:,}행 비교"
    note = (
        "PSI 0.10 또는 KS 거리 0.10부터 주의, 각각 0.25 또는 0.20부터 심각입니다. "
        "KS 거리는 수치 피처와 점수에 적용합니다. 각 창이 1,000행 미만이면 신호를 보류합니다."
    )
    html = (
        '<div class="scroll" role="region" tabindex="0" aria-label="입력 분포 비교">'
        f"<table><caption>{title}</caption><thead><tr>"
        + "".join(f'<th scope="col">{cell}</th>' for cell in header)
        + "</tr></thead><tbody>"
    )
    for row in rows:
        style = ' class="warning"' if row[1] in order[:2] else ""
        html += f'<tr{style}><th scope="row">{escape(row[0])}</th>'
        html += "".join(f"<td>{escape(cell)}</td>" for cell in row[1:]) + "</tr>"
    html += f'</tbody></table></div><p class="note">{note}</p>'
    md = "\n".join(
        "| " + " | ".join(map(escape, row)) + " |" for row in [header, ["---"] * len(header), *rows]
    )
    return html, f"{title}\n\n{md}\n\n{note}"


_COST_STYLE = """
#cost-breakdown tfoot{font-weight:700;background:#e9f7f4;color:#073f46}
#cost-breakdown tbody td:nth-child(2){font-weight:700}
#cost-breakdown .increase{color:#963719}
#cost-breakdown .decrease{color:#006855}
.pan-hint{display:none}
@media screen and (max-width:50rem){
 .pan-hint{display:block;font-size:.82rem;color:#405568}
 #cost-breakdown .scroll{margin-top:.5rem}
 #cost-breakdown tr>:first-child{box-shadow:1px 0 #d7e3e4}
}
.cost-scale{display:block;position:relative;min-width:7rem;height:.5rem;margin-top:.2rem}
.cost-scale::before{content:"";position:absolute;left:50%;inset-block:0;border-left:1px solid #789}
.cost-scale i{position:absolute;left:50%;height:.35rem;top:.075rem;background:currentColor}
.decrease .cost-scale i{left:auto;right:50%}
@media screen{
 #cost-breakdown tr>:first-child{position:sticky;left:0;z-index:1;background:#fff}
 #cost-breakdown thead tr>:first-child{background:#edf2f7}
 #cost-breakdown tfoot tr>:first-child{background:#e9f7f4}
}
@media print{
 #cost-breakdown,#review-load{break-inside:avoid}
 .cost-scale{display:none}
}
"""


def _amount(numerator, denominator, *, signed=False):
    if 0 < abs(numerator) * 100 < denominator:
        direction = " 증가" if numerator > 0 else " 감소"
        return "0.01 미만" + (direction if signed else "")
    value = Fraction(numerator, denominator)
    return f"{value:+,.2f}" if signed and numerator else f"{value:,.2f}"


def _cost_table(detail):
    before, after = detail["reference_rows"], detail["current_rows"]
    cells = detail["cells"]
    peak = max(abs(item["delta_numerator"]) for item in cells.values())
    title = "청구 1,000건당 가정 비용과 증감"
    header = ["유형", "비용 증감", "기준 비용", "현재 비용", "건당 단가", "기준 건수", "현재 건수"]
    names = {"tn": "저액 제외 (TN)", "fp": "오탐 (FP)", "fn": "미탐 (FN)", "tp": "정탐 (TP)"}
    rows, largest = [], []
    html = (
        '<p class="pan-hint">표를 좌우로 움직여 비용과 건수를 비교하세요.</p>'
        '<div class="scroll" role="region" tabindex="0" aria-label="유형별 비용 비교">'
        f"<table><caption>{title}</caption><thead><tr>"
        + "".join(f'<th scope="col">{cell}</th>' for cell in header)
        + "</tr></thead><tbody>"
    )
    for key, label in [*names.items(), ("totals", "합계")]:
        total = key == "totals"
        data = detail["totals"] if total else cells[key]
        delta = data["delta_numerator"]
        row = [
            label,
            _amount(delta, detail["delta_denominator"], signed=True),
            _amount(1000 * data["reference_cost"], before),
            _amount(1000 * data["current_cost"], after),
            "—" if total else f"{data['unit_cost']:,}",
            f"{before if total else data['reference_count']:,}",
            f"{after if total else data['current_count']:,}",
        ]
        rows.append(row)
        bar, style = "", ""
        if total:
            html += "</tbody><tfoot>"
        elif peak:
            if abs(delta) == peak:
                largest.append(f"{label} {row[1]}")
            width = 50 * abs(delta) / peak
            style = ' class="increase"' if delta > 0 else ' class="decrease"' if delta < 0 else ""
            bar = (
                '<span class="cost-scale" aria-hidden="true">'
                f'<i style="width:{width:.3f}%"></i></span>'
            )
        html += f'<tr><th scope="row">{label}</th><td{style}>{row[1]}{bar}</td>'
        html += "".join(f"<td>{value}</td>" for value in row[2:]) + "</tr>"
    note = (
        "오탐은 기준액 미만이면서 조사 대상으로 분류한 건, 미탐은 조사에서 빠진 고액 청구입니다. "
        "건수에 단가를 곱해 각 기간의 청구 1,000건당 비용을 구했습니다. "
        "표시값은 반올림해 합계와 다를 수 있습니다. "
        "이 내역은 관측된 차이만 보여 줍니다. 인과관계나 실제 절감액은 추정하지 않습니다."
    )
    key_change = (
        "1,000건당 절대 변화가 가장 큰 항목 · " + ", ".join(largest)
        if largest
        else "1,000건당 비용은 모든 항목에서 동일합니다."
    )
    html = f"<p><strong>{key_change}</strong></p>" + html
    html += f'</tfoot></table></div><p class="note">{note}</p>'
    md = "\n".join("| " + " | ".join(row) + " |" for row in [header, ["---"] + ["---:"] * 6, *rows])
    return html, f"{key_change}\n\n{title}\n\n{md}\n\n{note}"


def _review_summary(load):
    limit = load["limit"]
    summary = f"전체 {load['rows']:,}건 중 조사 대상 {load['reviews']:,}건"
    if limit is None:
        summary += " · 한도 없음"
    else:
        state = f"{load['excess']:,}건 초과" if load["excess"] else "한도 이내"
        summary += f" · 한도 {limit:,}건 · {state}"
    note = (
        "검증에서 고정한 규칙으로 라벨 없이 집계하며 임계치와 같은 점수도 포함합니다. "
        "조사 한도는 참고용입니다. 초과해도 조사 대상이나 감시 판정, 재학습 요청을 바꾸지 않습니다."
    )
    style = ' class="warning"' if load["status"] == "OVER_LIMIT" else ""
    html = f'<p{style}><strong>{summary}</strong></p><p class="note">{note}</p>'
    return html, f"**{summary}**\n\n{note}"


def render_monitor(record):
    status = record["status"]
    title = _STATUS[status]
    intro = [f"합성 자료 · {status}"]
    sections = []
    if record.get("reason"):
        intro.append(_REASONS[record["reason"]])
    if "performance" in record:
        start, end = (record[k].removesuffix("+00:00").replace("T", " ") for k in ("start", "end"))
        intro.append(
            f"UTC 기준 {start}부터 {end} 직전까지 · "
            f"성숙 {record['mature_rows']:,} / 전체 {record['rows']:,}행"
            + (f" · {_num(record['exposure'])} 노출년" if record["exposure"] is not None else "")
        )
        inputs, alerts = record["inputs"], record["input_alerts"]
        if alerts:
            intro.append(f"입력 경보 · {', '.join(alerts)}")
        elif "score" in inputs and all(item["signal"] == "PASS" for item in inputs.values()):
            intro.append(f"입력 {len(inputs) - 1}개와 점수 분포는 경보 기준 이내입니다.")
        else:
            intro.append("일부 분포의 표본이 부족해 변화 판정을 보류했습니다.")
        count = record["breach_count"]
        if count:
            streak = f"{count}회 연속 " if count > 1 else ""
            intro.append(f"성숙한 자료에서 성능 저하가 {streak}확인됐습니다.")
        if record["request_id"]:
            intro.append(
                "재학습 요청을 새로 등록했습니다."
                if record["issued"]
                else "이미 열린 요청을 참조합니다. 중복 발행을 보류했습니다."
            )
        lines = list(_performance_lines(record))
        sections.append(
            (
                "performance",
                "성능 변화",
                "".join(f"<p>{escape(x)}</p>" for x in lines),
                "\n\n".join(
                    escape(line).translate(str.maketrans({c: "\\" + c for c in "\\[]|`"}))
                    for line in lines
                ),
            )
        )
        if detail := record["performance"].get("cost_breakdown"):
            sections.append(("cost-breakdown", "비용 변화 내역", *_cost_table(detail)))
        if "review_load" in record:
            sections.append(("review-load", "조사 한도", *_review_summary(record["review_load"])))
        sections.append(("drift", "입력과 점수 변화", *_input_table(record)))
    fields = [
        ("결정", "decision_id"),
        ("기준 연구", "reference_digest"),
        ("이전 창", "previous_digest"),
        ("대체한 창", "replaces_digest"),
        ("요청", "request_id"),
        ("무효화한 요청", "invalidated_request_id"),
    ]
    evidence = [(key, record[name]) for key, name in fields if record.get(name)]
    sections.append(
        (
            "audit",
            "감사 기록",
            "".join(f"<p>{key} <code>{escape(value)}</code></p>" for key, value in evidence),
            "\n\n".join(f"{key} {escape(value)}" for key, value in evidence),
        )
    )
    intro.append(
        "성능 저하가 두 창 연속 확인되면 재학습 검토 대상입니다. "
        "재학습과 모델 교체는 자동으로 실행되지 않습니다."
    )
    body = "".join(f'<p class="lead">{escape(line)}</p>' for line in intro)
    md = [f"# {title}", *map(escape, intro)]
    nav = []
    for anchor, heading, html, markdown in sections:
        nav.append((anchor, heading))
        body += f'<section id="{anchor}"><h2>{heading}</h2>{html}</section>'
        md.extend((f"## {heading}", markdown))
    css = _COST_STYLE if "review_load" in record else ""
    return page(title, "시간순 감시", nav, body, extra_css=css), "\n\n".join(md) + "\n"
