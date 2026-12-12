"""Independent hand-calculated study outcomes for the reader-facing report."""

import re
from html import unescape

from motorclaimlab.v2_report import render_study


def _study():
    # 10 rows, one year each. Missed positives cost ten and every review costs one.
    occurrence = {
        "positives": 2,
        "roc_auc": 0.8,
        "roc_auc_reason": None,
        "average_precision": 0.65,
        "average_precision_reason": None,
        "brier": 0.15,
        "calibration": [],
    }
    metrics = {
        "mean": {
            "exposure": 10,
            "rows": 10,
            "mean_poisson_deviance": 0.456,
            "weighted_mae": 0.3,
            "occurrence": occurrence,
        }
    }
    dangerous = 'a"><script>probe</script>'
    rows = []
    for partition in ("validation", "test"):
        for strategy, threshold, reviews, missed in (
            ("fixed_0_5", 0.5, 1, 1),
            ("cost_optimal", 0.125, 3 if partition == "validation" else 4, 0),
        ):
            false_alarms = reviews - (2 - missed)
            rows.append(
                {
                    "model": "mean",
                    "scenario": dangerous,
                    "partition": partition,
                    "strategy": strategy,
                    "max_reviews": 3,
                    "policy": {"kind": "THRESHOLD", "threshold": threshold},
                    "evaluation": {
                        "tn": 8 - false_alarms,
                        "fp": false_alarms,
                        "fn": missed,
                        "tp": 2 - missed,
                        "review_count": reviews,
                        "review_rate": reviews / 10,
                        "capacity_breach": reviews > 3,
                        "total_cost": reviews + 10 * missed,
                        "f1": 2 * (2 - missed) / (2 + reviews),
                        "f1_reason": None,
                    },
                    "cost_per_100_exposure_years": (reviews + 10 * missed) * 10,
                    "cost_difference_interval": None
                    if partition == "validation"
                    else {
                        "point": 0 if missed else -70,
                        "ci_lower": 0 if missed else -200,
                        "ci_upper": 0 if missed else 10,
                        "reason": "STRUCTURAL_ZERO" if missed else None,
                    },
                }
            )
    return {
        "selected_model": "mean",
        "track": "policy_proxy",
        "decision_digest": "a" * 64,
        "metrics": {"test": metrics, "validation": metrics},
        "comparisons": rows,
        "scenarios": [{"id": dangerous, "cost_unit": "unit&", "tn": 0, "fp": 1, "fn": 10, "tp": 1}],
    }


def test_selected_policy_comparison_keeps_test_cost_capacity_and_uncertainty_together(tmp_path):
    render_study(_study(), tmp_path)
    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    visible = unescape(re.sub("<[^>]+>", " ", html.split("<main", 1)[1].split("<details", 1)[0]))
    text = " ".join(visible.split())
    for fact in ("0.125", "4건", "한도 3건", "초과", "100 노출년", "-70", "[-200, 10]", "0을 포함"):
        assert fact in text
    assert "검증" in text and "테스트" in text
    assert "unit&" in text and "probe" in text
    assert "<script" not in html and "default-src 'none'" in html
    assert "a" * 64 in html


def test_anchor_targets_are_unique_and_no_external_assets_or_unavailable_interval_claim(tmp_path):
    study = _study()
    study["comparisons"][-1]["cost_difference_interval"].update(
        ci_lower=None, ci_upper=None, reason="INSUFFICIENT_SUPPORT"
    )
    render_study(study, tmp_path)
    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    ids = re.findall(r' id="([^"]+)"', html)
    links = re.findall(r' href="([^"]+)"', html)
    assert len(set(links)) >= 4 and all(link.startswith("#") and link[1:] in ids for link in links)
    assert len(ids) == len(set(ids))
    assert 'lang="ko"' in html and 'tabindex="0"' in html and "<caption>" in html
    assert "INSUFFICIENT_SUPPORT" in html and "0을 포함" not in html
    assert " src=" not in html and "url(" not in html
    assert "INSUFFICIENT_SUPPORT" in (tmp_path / "report.md").read_text(encoding="utf-8")


def test_reader_can_distinguish_unavailable_interval_and_test_limit_from_validation(tmp_path):
    study = _study()
    study["comparisons"][-1]["cost_difference_interval"].update(
        ci_lower=None, ci_upper=None, reason="INSUFFICIENT_SUPPORT"
    )
    render_study(study, tmp_path)
    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    summary = html.split("<main", 1)[1].split("<details", 1)[0]
    for fact in ("표본 또는 재표집 횟수 부족", "검증 조사 3건", "테스트 조사 4건"):
        assert fact in summary


def test_cost_rules_cannot_be_mixed_across_partitions(tmp_path):
    import pytest

    study = _study()
    study["comparisons"][-1]["policy"]["threshold"] = 0.25
    with pytest.raises(ValueError, match="policy"):
        render_study(study, tmp_path)
    assert not (tmp_path / "report.html").exists()
