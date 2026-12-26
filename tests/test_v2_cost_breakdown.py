"""Synthetic monitoring windows with known actions, losses and per-1,000 costs."""

from datetime import timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from motorclaimlab.decision import CostMatrix, Policy
from motorclaimlab.monitoring import evaluate_window
from motorclaimlab.temporal import WindowSpec
from motorclaimlab.v2_monitor_report import render_monitor

_THRESHOLD = Policy("THRESHOLD", 0.5)
_BASE = [(0.2, 1), (0.5, 1), (0.2, 100), (0.5, 100)] * 150
_CHANGED = [(0.2, 1), (0.5, 1), (0.5, 1), (0.2, 100), (0.2, 100), (0.5, 100)] * 125
_DAY = timedelta(days=1)


def _frame(start, daily):
    # Two identical daily blocks make the bootstrap interval analytically checkable.
    frame = pd.DataFrame(daily * 2, columns=["risk", "LossAmount"])
    frame["observation_id"] = [f"synthetic-{start.day}-{i}" for i in frame.index]
    frame["group_id"] = frame["observation_id"]
    frame["score_at"] = [start] * len(daily) + [start + _DAY] * len(daily)
    frame["outcome_start"] = frame["score_at"]
    frame["outcome_end"] = frame["label_available_at"] = frame["score_at"] + _DAY
    return frame


def _window(capacity, *, policy=_THRESHOLD, daily=_CHANGED, pending=False):
    start = pd.Timestamp("2026-01-01", tz="UTC")
    baseline = WindowSpec(start, start + 2 * _DAY)
    test = WindowSpec(start + 3 * _DAY, start + 5 * _DAY)
    current = WindowSpec(start + 6 * _DAY, start + 8 * _DAY)
    base, frame = _frame(start, _BASE), _frame(current.start, daily)
    if pending:
        frame.loc[0, "LossAmount"] = float("nan")
        frame.loc[0, "label_available_at"] = pd.NaT
    schema = dict(track="claim_severity", schema_digest="a" * 64, features=())
    costs = CostMatrix(tn=2, fp=3, fn=11, tp=5)
    study = SimpleNamespace(
        track="claim_severity",
        snapshot=SimpleNamespace(**schema, frame=base, snapshot_as_of=test.end),
        windows=SimpleNamespace(test=test, performance_reference=baseline),
        partitions={
            "train": base,
            "performance_reference": base,
            "test": _frame(test.start, _BASE[:4]),
        },
        study_digest="b" * 64,
        decision_digest="c" * 64,
        decision={
            "severity": {"maturity_days": 1},
            "capacity": capacity,
            "seed": 123,
            "scenarios": [{"id": "sample", "cost_unit": "units", **vars(costs)}],
        },
        policy=policy,
        costs=costs,
        loss_threshold=100,
        min_cost_delta=0.1,
        predict=lambda data: data["risk"].to_numpy(),
    )
    snapshot = SimpleNamespace(**schema, frame=frame, snapshot_as_of=current.end)
    decision = evaluate_window(study, snapshot, (), calendar=current)
    return {**decision.aggregate, "request_id": None, "issued": False}


def test_exact_change_with_different_window_sizes_and_no_double_charging():
    record = _window({"max_review_rate_bps": 4999})
    perf = record["performance"]
    assert (record["status"], record["breach_count"], perf["signal"]) == ("REVIEW", 1, "DEGRADED")
    assert perf["reference"]["value"] == 5250
    assert perf["value"] == pytest.approx(17500 / 3)
    assert perf["limit"] == 525
    for field in ("delta", "lower_95", "upper_95"):
        assert perf[field] == pytest.approx(1750 / 3)

    detail = perf["cost_breakdown"]
    assert (detail["reference_rows"], detail["current_rows"]) == (1200, 1500)
    assert detail["delta_denominator"] == 1_800_000
    assert detail["totals"] == {
        "reference_cost": 6300,
        "current_cost": 8750,
        "delta_numerator": 1_050_000_000,
    }
    expected = {
        "tn": (2, 300, 250, 600, 500, -300_000_000),
        "fp": (3, 300, 500, 900, 1500, 450_000_000),
        "fn": (11, 300, 500, 3300, 5500, 1_650_000_000),
        "tp": (5, 300, 250, 1500, 1250, -750_000_000),
    }
    fields = (
        "unit_cost",
        "reference_count",
        "current_count",
        "reference_cost",
        "current_cost",
        "delta_numerator",
    )
    assert detail["cells"] == {k: dict(zip(fields, v, strict=True)) for k, v in expected.items()}
    cells = detail["cells"].values()
    for key, total in detail["totals"].items():
        assert type(total) is int and sum(cell[key] for cell in cells) == total
    assert record["review_load"] == {
        "rows": 1500,
        "reviews": 750,
        "limit": 749,
        "excess": 1,
        "status": "OVER_LIMIT",
    }
    html, md = render_monitor(record)
    assert '<th scope="row">미탐 (FN)</th>' in html
    assert '<section id="cost-breakdown">' in html and '<section id="review-load">' in html
    assert "| 미탐 (FN) |" in md
    assert "좌우로" in html
    for text in (html, md):
        assert "절대 변화가 가장 큰 항목" in text and "미탐 (FN) +916.67" in text
        assert "2026-01-07 00:00" in text and "2026-01-09 00:00" in text and "UTC" in text
    for report in (html, md):
        assert "비용 변화 내역" in report and "1,000건당" in report
        assert "+583.33" in report and "+916.67" in report and "-416.67" in report
        assert "인과관계" in report and "실제 절감액" in report
        assert "1건 초과" in report and "조사 한도" in report
        assert "감시 판정" in report and "synthetic-" not in report


def test_breach_alone_does_not_trigger_review_or_training():
    record = _window({"max_reviews": 0}, daily=_BASE)
    assert (record["status"], record["breach_count"]) == ("PASS", 0)
    assert record["review_load"]["excess"] == 600
    assert record["performance"]["cost_breakdown"]["totals"]["delta_numerator"] == 0


@pytest.mark.parametrize(
    ("policy", "capacity", "reviews", "limit", "excess", "status", "description"),
    [
        (_THRESHOLD, None, 750, None, None, "UNLIMITED", "한도 없음"),
        (_THRESHOLD, {"max_review_rate_bps": 5000}, 750, 750, 0, "WITHIN_LIMIT", "한도 이내"),
        (Policy("NONE"), {"max_reviews": 0}, 0, 0, 0, "WITHIN_LIMIT", "한도 이내"),
        (Policy("ALL"), {"max_reviews": 0}, 1500, 0, 1500, "OVER_LIMIT", "1,500건 초과"),
    ],
)
def test_pending_labels_allow_load_only(
    policy, capacity, reviews, limit, excess, status, description
):
    record = _window(capacity, policy=policy, pending=True)
    assert record["status"] == "PERFORMANCE_PENDING"
    assert "cost_breakdown" not in record["performance"]
    assert record["review_load"] == {
        "rows": 1500,
        "reviews": reviews,
        "limit": limit,
        "excess": excess,
        "status": status,
    }
    for report in render_monitor(record):
        assert description in report
        assert "비용 변화 내역" not in report and "미탐 (FN)" not in report


def test_low_support_is_descriptive_only_and_legacy_aggregate_still_renders():
    record = _window({"max_reviews": 100}, daily=_CHANGED[:6])
    perf = record["performance"]
    assert record["status"] == "INSUFFICIENT"
    assert "delta" not in perf and "lower_95" not in perf
    assert perf["cost_breakdown"]["current_rows"] == 12
    assert record["review_load"]["limit"] == 12
    for report in render_monitor(record):
        assert "미탐 (FN)" in report and "한도 이내" in report
        assert "판정을 보류" in report and "95% 구간" not in report

    del record["review_load"], perf["cost_breakdown"]
    for report in render_monitor(record):
        assert "비용 변화 내역" not in report and "조사 한도" not in report
