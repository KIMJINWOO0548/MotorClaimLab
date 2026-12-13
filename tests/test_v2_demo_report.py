"""The offline index must distinguish requests and model changes."""

import re

import pytest


def _summary():
    def item(path):
        return {"report": path, "manifest_sha256": "a" * 64, "exit_code": 0}

    windows = []
    for i, (name, status, code) in enumerate(
        [("normal", "PASS", 0), ("degraded-1", "REVIEW", 2), ("degraded-2", "RETRAIN_REQUESTED", 3)]
    ):
        windows.append(
            {
                **item(f"{name}/report.html"),
                "exit_code": code,
                "name": name,
                "status": status,
                "breach_count": i,
                "cost_per_1000_claims": 150 + 100 * i,
                "reference_cost_per_1000_claims": 150,
                "lower_95": -10 + 100 * i,
                "upper_95": 10 + 100 * i,
                "request_id": "c" * 64 if i == 2 else None,
            }
        )
    return {
        "schema_version": 1,
        "track": "claim_severity",
        "source": "synthetic",
        "seed": 20261101,
        "study": item("study/report.html"),
        "explanation": item("explanation/case-report.html"),
        "windows": windows,
        "index": "index.html",
    }


def test_offline_navigation_keeps_the_dashboard_identity_on_detail_pages():
    from motorclaimlab.v2_ui import page

    text = page("비용", "검증", [("rule", "조사 규칙")], '<section id="rule"></section>')
    assert "MotorClaim<b>Lab</b>" in text
    assert 'aria-label="보고서 목차"' in text and "prefers-reduced-motion" in text
    assert "focus-visible" in text and "<script" not in text and "url(" not in text


def test_private_walkthrough_also_builds_an_independent_public_copy(tmp_path):
    from motorclaimlab.v2_demo_report import publish_overviews

    summary = _summary()
    publish_overviews(tmp_path, summary)
    public = tmp_path / "public"
    assert [p.name for p in public.iterdir()] == ["index.html"]
    private = (tmp_path / "index.html").read_bytes()
    aggregate = (public / "index.html").read_bytes()
    assert b"case-report.html" in private and b"case-report.html" not in aggregate
    assert b"reports/runs" not in aggregate and b"file://" not in aggregate
    assert b"manifest_sha256" not in aggregate and b"request_id" not in aggregate
    with pytest.raises(FileExistsError):
        publish_overviews(tmp_path, summary)


def test_demo_index_carries_baseline_cost_change_and_local_links_only(tmp_path):
    from motorclaimlab.v2_demo_report import render_index

    render_index(tmp_path, _summary())
    index = (tmp_path / "index.html").read_text(encoding="utf-8")
    links = [x for x in re.findall('href="([^"]+)"', index) if not x.startswith("#")]
    assert sorted(set(links)) == sorted(
        [
            "study/report.html",
            "explanation/case-report.html",
            "normal/report.html",
            "degraded-1/report.html",
            "degraded-2/report.html",
        ]
    )
    for fact in ("합성", "모델은 변경되지", "로컬", "150", "250", "350", "[190, 210]", "95%"):
        assert fact in index
    assert "<script" not in index and "c" * 64 not in index
    with pytest.raises(FileExistsError):
        render_index(tmp_path, _summary())


def test_demo_index_refuses_misdirected_link_or_false_gate_claim(tmp_path):
    from motorclaimlab.v2_demo_report import render_index

    bad_link, bad_status = _summary(), _summary()
    bad_link["study"]["report"] = "https://invalid.example/"
    bad_status["windows"][2]["status"] = "PASS"
    for summary in (bad_link, bad_status):
        with pytest.raises(ValueError):
            render_index(tmp_path, summary)
        assert not (tmp_path / "index.html").exists()


def test_index_surfaces_a_held_out_review_breach_even_when_first_monitor_passes(tmp_path):
    from motorclaimlab.v2_demo_report import render_index

    summary = _summary()
    summary["study"]["reviews"] = {"validation": 12, "test": 19, "limit": 15}
    render_index(tmp_path, summary)
    first = (tmp_path / "index.html").read_text(encoding="utf-8").split('id="trend"')[0]
    for label in ("검증 12건", "테스트 19건", "한도 15건", "4건 초과"):
        assert label in first


def test_monitoring_explains_the_reference_and_distinguishes_a_request_from_training(tmp_path):
    from motorclaimlab.v2_demo_report import render_index

    sample = _summary()
    sample["study"]["reviews"] = {"validation": 8, "test": 9, "limit": 10}
    render_index(tmp_path, sample, public=True)
    text = (tmp_path / "index.html").read_text(encoding="utf-8")
    opening, history = text.split('id="trend"', 1)
    assert "청구 1,000건당 가정 비용" in opening
    assert "검증에서 정한 임계치를 테스트에도 적용" in opening
    assert "기준 기간의 비용 150" in history
    assert "비용 차이의 95% 구간" in history
    assert "두 기간 연속" in history and "모델은 변경되지 않았습니다" in history
    assert "한도 10건 이내" in opening
    assert "937" not in history


def test_switchable_cost_and_delta_chart_has_a_keyboard_and_text_equivalent(tmp_path):
    from motorclaimlab.v2_demo_report import render_index

    sample = _summary()
    sample["study"]["reviews"] = {"validation": 10, "test": 18, "limit": 15}
    render_index(tmp_path, sample)
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert html.count('name="measure"') == 2 and 'type="radio"' in html
    assert "기준 대비" in html and "120.0%" in html and "3건 초과" in html
    assert "<table" in html and "<caption" in html and 'scope="row"' in html
    assert 'role="img"' in html and 'aria-label="' in html
    assert "display:none" not in re.sub(r"\s+", "", html).split("input[type=radio]")[-1][:50]
    assert "prefers-reduced-motion" in html and "focus-visible" in html


def test_public_version_has_no_local_links_or_user_supplied_text(tmp_path):
    from motorclaimlab.v2_demo_report import render_index

    example = _summary()
    example["private"] = "DO_NOT_PUBLISH"
    render_index(tmp_path, example, public=True)
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    targets = re.findall(' href="([^"]+)"', html)
    assert targets and all(t.startswith("#") and html.count(f'id="{t[1:]}"') == 1 for t in targets)
    for token in ("<script", "file://", "DO_NOT_PUBLISH", "c" * 64, "case-report.html", "url("):
        assert token not in html
