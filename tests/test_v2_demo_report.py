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
