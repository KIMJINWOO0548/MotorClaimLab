"""An offline review should explain both gates without exposing any local case evidence."""

import hashlib
import re
from pathlib import Path

import pytest


def _example(*, ready=False):
    reviews, upper = (300, 20.0) if ready else (307, 22.0)
    checks = {
        "support": True,
        "noninferiority": ready,
        "capacity": ready,
        "calibration": True,
        "groups": True,
        "explanation": True,
    }
    return {
        "source": "synthetic",
        "track": "claim_severity",
        "monitor": {
            "statuses": ["PASS", "REVIEW", "RETRAIN_REQUESTED"],
            "request_id": "local-secret",
        },
        "candidate": {
            "status": "READY" if ready else "HELD",
            "failed_checks": sorted(k for k, v in checks.items() if not v),
            "report": "local-secret",
            "comparison": {
                "metric": "cost_per_1000",
                "unit": "units",
                "capacity": {"max_reviews": 300},
                "champion": {
                    "value": 1000,
                    "reviews": 296,
                    "max_reviews": 300,
                    "supported": True,
                },
                "candidate": {
                    "value": 970,
                    "supported": True,
                    "reviews": reviews,
                    "max_reviews": 300,
                    "calibration_gap": 0.02,
                },
                "delta": -30,
                "lower_95": -67.5,
                "upper_95": upper,
                "margin": 20.0,
                "draws": 200,
                "blocks": 40,
                "rows": 1000,
                "groups": [{"passed": True, "region": "<script>local-secret</script>"}],
                "explanation": {"sample_size": 3, "max_error": 1e-15, "case_ref": "local-secret"},
                "checks": checks,
                "eligible": ready,
            },
        },
        "review": {
            "action": "HOLD",
            "reason": "DEMO_HOLD_ONLY",
            "champion_unchanged": True,
            "receipt": "local-secret",
        },
    }


def test_overview_explains_two_independent_hold_reasons_without_private_fields():
    from motorclaimlab.v2_review_overview import render_overview

    data = _example()
    html = render_overview(data, public=True)
    assert "후보 모델 검토" in html and "승격 보류" in html
    for value in ("1,000", "970", "−30", "−67.50", "+22.00", "+20.00", "7건 초과"):
        assert value in html
    assert "비열등성" in html and "조사 한도" in html and "모의 검토" in html
    assert "상한이 허용 한계를 2.00 초과" in html
    assert "default-src 'none'" in html and "<script" not in html and " src=" not in html
    assert "local-secret" not in html and "<details" in html
    links = re.findall(r'href="([^"]+)"', html)
    assert links and all(
        link.startswith("#") and html.count(f'id="{link[1:]}"') == 1 for link in links
    )
    local = render_overview(data, public=False)
    assert "local-secret" not in local
    for path in ("monitoring/index.html", "candidate/report.html", "review/review.json"):
        assert f'href="{path}"' in local and path not in html


def test_published_review_is_a_pinned_standalone_aggregate_with_two_failed_checks():
    docs = Path(__file__).resolve().parents[1] / "docs"
    readme = (docs.parent / "README.md").read_text(encoding="utf-8")
    notes = (docs / "V2_REVIEW_DEMO.md").read_text(encoding="utf-8")
    for name in ("candidate-review.html", "candidate-review.png"):
        artifact = (docs / name).read_bytes()
        assert f"docs/{name}" in readme and hashlib.sha256(artifact).hexdigest() in notes
    html = (docs / "candidate-review.html").read_text(encoding="utf-8")
    assert html.count('<li class="failed">') == 2 and html.count('<li class="passed">') == 4
    assert all(s in html for s in ("−86", "4,593", "4,507", "303건", "317건", "975건", "301건"))
    assert "default-src 'none'" in html
    assert not re.search(r"(?i)<script| src=|url\(|[0-9a-f]{64}|\.sqlite|\.json|reports[/\\]", html)
    links = re.findall(r'href="([^"]+)"', html)
    assert links and all(h.startswith("#") and html.count(f'id="{h[1:]}"') == 1 for h in links)


def test_candidate_at_both_limits_can_pass_while_the_simulation_still_holds():
    from motorclaimlab.v2_review_overview import render_overview

    html = render_overview(_example(ready=True), public=True)
    assert "승격 검토 가능" in html and "모의 검토" in html and "기준 모델 유지" in html
    assert "승격 완료" not in html and "0건 초과" not in html
    assert "모의 보류로 이번 요청을 종료했습니다" in html
    assert "승격하려면" not in html


def test_delayed_window_keeps_workload_visible_and_withholds_immature_results():
    from motorclaimlab.v2_review_overview import render_overview

    data = _example()
    data["monitor"]["delayed"] = {
        "rows": 1000,
        "mature_rows": 975,
        "status": "PERFORMANCE_PENDING",
        "performance_signal": "PERFORMANCE_PENDING",
        "reviews": 312,
        "limit": 300,
        "corrected_mature_rows": 1000,
        "corrected_status": "RETRAIN_REQUESTED",
    }
    public = render_overview(data, public=True)
    for item in ("975건", "25건", "312건", "성능 판정 보류", "라벨 도착 후", "재학습 요청"):
        assert item in public
    assert "monitoring/pending/report.html" not in public
    assert "monitoring/pending/report.html" in render_overview(data, public=False)
    data["monitor"]["delayed"]["mature_rows"] = 1000
    with pytest.raises(ValueError):
        render_overview(data, public=True)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("blocks", 1),
        ("draws", 199),
        ("groups", [{"passed": False}]),
        ("explanation", {"sample_size": 0, "max_error": 0.0}),
        ("calibration_gap", 0.07),
    ],
)
def test_ready_view_must_match_the_gate_measurements(field, value):
    from motorclaimlab.v2_review_overview import render_overview

    data = _example(ready=True)
    result = data["candidate"]["comparison"]
    target = result["candidate"] if field == "calibration_gap" else result
    target[field] = value
    with pytest.raises(ValueError):
        render_overview(data, public=True)


def test_summary_cannot_contradict_the_recorded_decision_or_publish_untrusted_text():
    from motorclaimlab.v2_review_overview import render_overview

    for target, key, value in (
        ("review", "champion_unchanged", False),
        ("candidate", "status", "READY"),
        ("comparison", "delta", 30),
        ("comparison", "upper_95", 19),
        ("comparison", "rows", "<script>"),
        ("comparison", "lower_95", float("nan")),
    ):
        data = _example()
        obj = data["candidate"]["comparison"] if target == "comparison" else data[target]
        obj[key] = value
        with pytest.raises(ValueError):
            render_overview(data, public=True)
