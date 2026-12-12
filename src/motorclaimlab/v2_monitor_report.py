"""Render the offline monitoring aggregate in Korean, including abstentions."""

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


def render_monitor(record):
    status = record["status"]
    title = _STATUS[status]
    intro = [f"합성 자료 · {status}"]
    sections = []
    if record.get("reason"):
        intro.append(_REASONS[record["reason"]])
    if "performance" in record:
        intro.append(
            f"{record['start']}부터 {record['end']} 직전까지 · "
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
        "성능 저하가 두 창 연속 확인되면 검토 요청만 남깁니다. 모델은 자동으로 바뀌지 않습니다."
    )
    body = "".join(f'<p class="lead">{escape(line)}</p>' for line in intro)
    md = [f"# {title}", *map(escape, intro)]
    nav = []
    for anchor, heading, html, markdown in sections:
        nav.append((anchor, heading))
        body += f'<section id="{anchor}"><h2>{heading}</h2>{html}</section>'
        md.extend((f"## {heading}", markdown))
    return page(title, "시간순 감시", nav, body), "\n\n".join(md) + "\n"
