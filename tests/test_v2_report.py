"""Independent hand-calculated study outcomes for the reader-facing report."""

import re
from copy import deepcopy
from html import unescape

import pytest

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
    study = _study()
    study["comparisons"][-1]["policy"]["threshold"] = 0.25
    with pytest.raises(ValueError, match="policy"):
        render_study(study, tmp_path)
    assert not (tmp_path / "report.html").exists()


def _stress_study(*, severity=False):
    # Scores .9, .8, .7, .6. Two positives (first and last) in validation, only the
    # first positive in test. The severity test adds a fifth negative with score .65.
    model = "severity_logit" if severity else "poisson_glm"
    study = _study()
    study.update(
        selected_model=model,
        track="claim_severity" if severity else "policy_proxy",
        metrics={},
        comparisons=[],
        scenarios=[
            {"id": "base", "cost_unit": "u", "tn": 0, "fp": 1, "fn": 2, "tp": 1},
            {"id": "stress", "cost_unit": "v", "tn": 0, "fp": 1, "fn": 5, "tp": 1},
        ],
    )
    if severity:
        study["scenarios"][0].update(tn=1, fp=8, fn=2, tp=8)
        study["scenarios"][1].update(tn=2, fp=3, fn=12, tp=4)
    for split in ("validation", "test"):
        validation = split == "validation"
        metric = _study()["metrics"]["test"]["mean"]
        metric["rows"] = 5 if severity and not validation else 4
        metric["occurrence"]["positives"] = 2 if validation else 1
        if severity:
            del metric["exposure"]
            base = (2, 0, 2, 0, 6) if validation else (4, 0, 1, 0, 6)
            stress = (0, 2, 0, 2, 14) if validation else (0, 4, 0, 1, 16)
        else:
            metric["exposure"] = 2 if validation else 1.25
            base = (2, 0, 1, 1, 3) if validation else (3, 0, 0, 1, 1)
            stress = (0, 2, 0, 2, 4) if validation else (0, 3, 0, 1, 4)
        study["metrics"][split] = {model: metric}
        for name, threshold, (tn, fp, fn, tp, total) in (
            ("base", None if severity else 0.9, base),
            ("stress", 0.6, stress),
        ):
            policy = {"kind": "NONE" if threshold is None else "THRESHOLD", "threshold": threshold}
            row = {
                "partition": split,
                "model": model,
                "scenario": name,
                "strategy": "cost_optimal",
                "max_reviews": 4,
                "policy": policy,
                "evaluation": {
                    "policy": policy.copy(),
                    "tn": tn,
                    "fp": fp,
                    "fn": fn,
                    "tp": tp,
                    "review_count": fp + tp,
                    "review_rate": (fp + tp) / metric["rows"],
                    "capacity_breach": fp + tp > 4,
                    "total_cost": total,
                    "f1": 2 * tp / (2 * tp + fp + fn),
                    "f1_reason": None,
                },
                "cost_difference_interval": None,
            }
            if severity:
                row["cost_per_1000_claims"] = total * 1000 / metric["rows"]
            else:
                row["cost_per_100_exposure_years"] = total * 100 / metric["exposure"]
            study["comparisons"].append(row)
    return study


def test_stress_reprices_each_matrix_without_reselecting_on_the_test_split(tmp_path):
    study = _stress_study()
    # Other models and the separate temporal reference cannot replace the test counts.
    study["comparisons"].extend(
        [
            dict(study["comparisons"][0], model="mean"),
            dict(study["comparisons"][0], partition="performance_reference"),
        ]
    )
    study["comparisons"].reverse()
    original = deepcopy(study)
    render_study(study, tmp_path)
    assert study == original
    markdown = (tmp_path / "report.md").read_text(encoding="utf-8")
    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert 'href="#sensitivity"' in html
    section = html.split('id="sensitivity"', 1)[1].split("</section>", 1)[0]
    visible = " ".join(unescape(re.sub("<[^>]+>", " ", section)).split())
    # The base rule costs 3 under its own assumption. Repriced at FN=5 it costs
    # 6 on validation and 1 on test. The stress rule costs 4 on both splits.
    for row in ("6 (300) | 4 (200) | -2 (-100)", "1 (80) | 4 (320) | 3 (240)"):
        assert row in markdown
        assert row.replace(" | ", " ") in visible
    for text in (markdown, visible):
        assert "점추정" in text and "테스트에서" in text and "다시 선택하지" in text
        assert "1.25 노출년" in text and "100 노출년" in text and "0.9" in text
    assert "95%" not in visible and "0.5" not in visible
    assert "| stress | v |" in markdown


def _both_reports(output):
    html = (output / "report.html").read_text(encoding="utf-8")
    yield " ".join(unescape(re.sub("<[^>]+>", " ", html)).split())
    yield (output / "report.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("capacity", "expected"),
    [
        (None, "한도 없음"),
        ({"max_reviews": 8}, "설정 한도 8건 · 표본 상한 5건"),
        ({"max_review_rate_bps": 10000}, "설정 비율 100% · 적용 한도 5건"),
    ],
)
def test_capacity_distinguishes_rules_with_identical_review_counts(tmp_path, capacity, expected):
    study = _stress_study(severity=True)
    study["config"] = {"capacity": capacity}
    # All three settings allow every row. The five test rows are the effective bound.
    for row in study["comparisons"]:
        if row["partition"] == "test":
            row["max_reviews"] = 5
            row["evaluation"]["capacity_breach"] = False
    original = deepcopy(study)
    render_study(study, tmp_path)
    assert study == original
    for text in _both_reports(tmp_path):
        assert expected in text and "설정 미기록" not in text
        if capacity is None:
            assert "한도 5건" not in text and "한도 없음 이내" not in text


def test_percent_limit_is_floored_and_cannot_be_reported_as_unlimited(tmp_path):
    study = _study()
    study.update(track="temporal_frequency", config={"capacity": None})
    with pytest.raises(ValueError, match="capacity"):
        render_study(study, tmp_path)
    assert not any(tmp_path.iterdir())
    study["config"]["capacity"] = {"max_review_rate_bps": 3500}
    render_study(study, tmp_path)
    for text in _both_reports(tmp_path):
        assert "설정 비율 35% · 적용 한도 3건" in text


def test_stress_handles_zero_reviews_all_four_cost_cells_and_test_capacity(tmp_path):
    study = _stress_study(severity=True)
    render_study(study, tmp_path)
    markdown = (tmp_path / "report.md").read_text(encoding="utf-8")
    # Test: 4 TN + 1 FN at (2, 12) vs 4 FP + 1 TP at (3, 4), per 1,000 claims.
    assert "20 (4000) | 16 (3200) | -4 (-800)" in markdown
    for text in _both_reports(tmp_path):
        assert "조사 없음" in text and "설정 미기록 · 적용 한도 4건" in text
        assert "5건 (1건 초과)" in text and "5건 초과" not in text
        assert "한도 없음" not in text
    assert "청구 1,000건" in markdown and "노출년" not in markdown


@pytest.mark.parametrize(
    "invalid", ["duplicate", "missing", "policy", "count", "cost", "limit", "unit"]
)
def test_stress_rejects_ambiguous_or_inconsistent_locked_evidence(tmp_path, invalid):
    study = _stress_study()
    rows = study["comparisons"]
    if invalid == "duplicate":
        rows.append(deepcopy(rows[-1]))
    elif invalid == "missing":
        rows[-1]["model"] = "mean"
    elif invalid == "policy":
        rows[-1]["evaluation"]["policy"]["threshold"] = 0.7
    elif invalid == "count":
        rows[-1]["evaluation"]["tn"] += 1
    elif invalid == "cost":
        rows[-1]["evaluation"]["total_cost"] += 1
    elif invalid == "limit":
        rows[-1]["max_reviews"] = 2
    else:
        study["scenarios"][1]["cost_unit"] = ""
    with pytest.raises(ValueError):
        render_study(study, tmp_path)
    assert not any(tmp_path.iterdir())
