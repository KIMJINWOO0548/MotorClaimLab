"""What a reviewer can verify in both standalone candidate report formats."""

import re

import pytest


def _record():
    return {
        "candidate_id": "a" * 64,
        "request_id": "b" * 64,
        "reference_digest": "c" * 64,
        "champion_digest": "d" * 64,
        "decision_digest": "e" * 64,
        "track": "claim_severity",
        "comparison": {
            "metric": "cost_per_1000",
            "unit": "units",
            "rows": 1000,
            "champion": {
                "value": 1000,
                "reviews": 284,
                "max_reviews": 300,
                "calibration_gap": 0.02,
            },
            "candidate": {
                "value": 990,
                "reviews": 301,
                "max_reviews": 300,
                "calibration_gap": 0.03,
            },
            "delta": -10,
            "lower_95": -72,
            "upper_95": 36,
            "margin": 20,
            "blocks": 40,
            "draws": 200,
            "seed": 1337,
            "checks": {
                "support": True,
                "noninferiority": False,
                "capacity": False,
                "calibration": True,
                "groups": True,
                "explanation": True,
            },
            "eligible": False,
            "groups": [
                {
                    "region": "A",
                    "rows": 500,
                    "champion": 1100,
                    "candidate": 1080,
                    "supported": True,
                    "passed": True,
                },
                {
                    "region": "B",
                    "rows": 500,
                    "champion": 900,
                    "candidate": 900,
                    "supported": True,
                    "passed": True,
                },
            ],
            "explanation": {"sample_size": 3, "max_error": 1e-12},
        },
    }


def test_lower_point_cost_can_still_fail_the_interval_and_review_cap():
    from motorclaimlab.v2_candidate_report import render_candidate

    record = _record()
    html, md = render_candidate(record)
    for report in html, md:
        for expected in (
            "승격 보류",
            "합성",
            "1,000건당 가정 비용",
            "units",
            "990",
            "후보 − 기준",
            "-10",
            "95%",
            "[-72, 36]",
            "상한 36",
            "허용 한계 20",
            "301건",
            "한도 300건",
            "200회",
            "40개",
            "1337",
            "1e-12",
            "a" * 64,
            "b" * 64,
            "c" * 64,
            "d" * 64,
            "e" * 64,
        ):
            assert expected in report
    intro = html.split("<h1>")[1].split("<figure")[0]
    assert "비열등성" in intro and "조사 한도" in intro
    assert "<figure" in html and "<figcaption" in html
    assert 'tabindex="0"' in html and "<caption>" in html and 'scope="row"' in html
    assert "<script" not in html and " src=" not in html and "default-src 'none'" in html
    for anchor in re.findall('href="([^"]+)"', html):
        assert anchor.startswith("#") and html.count(f'id="{anchor[1:]}"') == 1


def test_eligible_boundary_explicitly_requires_an_independent_decision():
    from motorclaimlab.v2_candidate_report import render_candidate

    record = _record()
    record["track"] = "temporal_frequency"
    comparison = record["comparison"]
    comparison.update(
        metric="mean_poisson_deviance", unit="per_exposure_year", eligible=True, upper_95=20
    )
    comparison["checks"].update(noninferiority=True, capacity=True)
    comparison["candidate"].update(max_reviews=None, reviews=601)
    for report in render_candidate(record):
        assert "승격 검토 가능" in report and "별도 승인" in report
        assert "노출 가중 포아송 편차" in report and "가정 비용" not in report
        assert "한도 미설정" in report and "승격 완료" not in report


def test_unsupported_interval_is_never_drawn_as_zero():
    from motorclaimlab.v2_candidate_report import render_candidate

    record = _record()
    comparison = record["comparison"]
    comparison.update(lower_95=None, upper_95=None, blocks=12, draws=0, groups=[])
    comparison["checks"].update(support=False, groups=False)
    html, md = render_candidate(record)
    for report in html, md:
        assert "구간 산출 보류" in report and "12개" in report
        assert "[0, 0]" not in report and "None" not in report
    assert "<figure" not in html


def test_group_label_is_text_only_and_private_inputs_are_not_published():
    from motorclaimlab.v2_candidate_report import render_candidate

    record = _record()
    record["observation_id"] = "do-not-render"
    group = record["comparison"]["groups"][0]
    group.update(
        region="<svg>|![hidden](file:///local)\n# title",
        supported=False,
        passed=None,
        champion=None,
        candidate=None,
    )
    html, md = render_candidate(record)
    for report in html, md:
        assert "<svg>" not in report and "do-not-render" not in report
        assert "표본 부족" in report and "None" not in report
    assert "![hidden]" not in md and "\n# title" not in md


@pytest.mark.parametrize("bad", ["flags", "interval", "nonfinite"])
def test_inconsistent_evidence_cannot_imply_clearance(bad):
    from motorclaimlab.v2_candidate_report import render_candidate

    record = _record()
    if bad == "flags":
        record["comparison"]["eligible"] = True
    elif bad == "interval":
        record["comparison"]["lower_95"] = 80
    else:
        record["comparison"]["upper_95"] = float("inf")
    with pytest.raises(ValueError):
        render_candidate(record)


def test_uncapped_population_and_observed_support_are_visible():
    from motorclaimlab.v2_candidate_report import render_candidate

    record = _record()
    comparison = record["comparison"]
    comparison["capacity"] = None
    comparison["checks"]["capacity"] = True
    comparison["candidate"].update(max_reviews=1000, positives=170, negatives=830)
    comparison["groups"][0].update(positives=60, negatives=440)
    comparison["groups"][1].update(positives=110, negatives=390)
    for report in render_candidate(record):
        assert "한도 미설정" in report and "한도 1,000건" not in report
        assert "양성 170건" in report and "음성 830건" in report
        assert "양성 60건" in report and "음성 390건" in report


def test_gate_copy_tracks_the_bound_profile(monkeypatch):
    from motorclaimlab.v2_candidate_report import render_candidate
    from motorclaimlab.v2_pair import GATES

    monkeypatch.setitem(GATES, "min_blocks", 35)
    monkeypatch.setitem(GATES, "group_min_rows", 107)
    monkeypatch.setitem(GATES, "max_calibration_gap", 0.0375)
    for report in render_candidate(_record()):
        assert "35개" in report and "107행" in report and "0.0375" in report
