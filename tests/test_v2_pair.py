"""Independent checks on two frozen rules against one future calendar window."""

import hashlib
import json
import math
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from temporal_fixture import FEATURES, sample_rows

from motorclaimlab.decision import CostMatrix, Policy
from motorclaimlab.models import MeanFrequency
from motorclaimlab.temporal import WindowSpec
from motorclaimlab.v2_temporal import TemporalReplay, fit_severity

WINDOW = WindowSpec("2026-01-01T00:00:00Z", "2026-02-10T00:00:00Z")
SEED = 20261101


def _fixture(track="temporal_frequency", capacity=None):
    train = sample_rows(track, 1000)
    holdout = sample_rows(track, 1000, WINDOW.start, offset=9000)
    severity = track == "claim_severity"
    terms = {"loss_threshold": 1000} if severity else None
    model = fit_severity(train, FEATURES, 1000, SEED) if severity else MeanFrequency(1 / 3)
    scenario = {"id": "first", "cost_unit": "units", "tn": 0, "fp": 1, "fn": 10, "tp": 1}
    replay = TemporalReplay(
        snapshot=SimpleNamespace(track=track, features=FEATURES, schema_digest="schema"),
        partitions={"train": train},
        windows=SimpleNamespace(test=WINDOW),
        model=model,
        policy=Policy("THRESHOLD", 0.2),
        costs=CostMatrix(0, 1, 10, 1),
        decision={
            "seed": SEED,
            "capacity": capacity,
            "scenarios": [scenario],
            "severity": terms,
            "schema_digest": "schema",
        },
        decision_digest="a" * 64,
        study_digest="b" * 64,
        locked_at_utc="2025-12-31T00:00:00Z",
        loss_threshold=1000 if severity else None,
        min_cost_delta=1 if severity else None,
    )
    return replay, holdout


def test_candidate_metrics_pair_identical_population():
    from motorclaimlab.v2_pair import compare_candidates

    rule, frame = _fixture(capacity={"max_review_rate_bps": 5000})
    # Set the exposure explicitly for the hand-worked example, including the claim rows.
    frame["Exposure"] = np.where(frame.index % 2 == 0, 0.5, 1.0)
    assert frame.loc[frame.ClaimNb == 1, "Exposure"].sum() == 125
    record = compare_candidates(rule, rule, frame, WINDOW)
    assert record["metric"] == "mean_poisson_deviance"
    assert record["capacity"] == {"max_review_rate_bps": 5000}
    assert record["rows"] == 1000
    # 250 claims at exposure 0.5. Total exposure is 750, prediction is 250.
    expected = 2 * 250 * math.log(6) / 750
    for side in ("champion", "candidate"):
        assert record[side]["value"] == pytest.approx(expected, abs=1e-12)
        assert record[side]["calibration_gap"] == pytest.approx(0, abs=1e-12)
        assert record[side]["reviews"] == record[side]["max_reviews"] == 500
    assert record["margin"] == pytest.approx(0.02 * expected)
    assert record["lower_95"] == record["upper_95"] == record["delta"] == 0.0
    assert record["blocks"] == 40 and record["draws"] == 200
    assert record["eligible"] and all(record["checks"].values())
    assert record["explanation"]["sample_size"] == 3
    assert record["explanation"]["max_error"] <= 1e-8
    assert record == compare_candidates(rule, rule, frame.sample(frac=1, random_state=90), WINDOW)
    encoded = json.dumps(record, allow_nan=False)
    assert all(key not in encoded for key in ("observation_id", "group_id", "IDpol", "ClaimNb"))


def test_unequal_exposure_and_two_varying_losses_use_the_same_replicates(monkeypatch):
    from motorclaimlab.v2_pair import compare_candidates

    calls = []
    predict = TemporalReplay.predict

    def capture(study, frame):
        assert list(frame.columns) == FEATURES
        calls.append(frame.copy())
        return predict(study, frame)

    monkeypatch.setattr(TemporalReplay, "predict", capture)
    rule, frame = _fixture()
    before = replace(rule, model=MeanFrequency(0.2))
    record = compare_candidates(before, rule, frame, WINDOW)
    assert len(calls) == 2 and calls[0].equals(calls[1])
    # Original fixture assigns 1 year to even rows, half a year to odd rows.
    expected = 2 * 250 * math.log(3) / 750
    assert record["candidate"]["value"] == pytest.approx(expected, abs=1e-12)
    totals = frame.groupby("score_at")[["ClaimNb", "Exposure"]].sum().to_numpy()
    rng = np.random.default_rng(record["seed"])
    differences = []
    for _ in range(200):
        observed, exposure = totals[rng.integers(0, 40, size=40)].sum(axis=0)
        differences.append(2 * (1 / 3 - 0.2 + observed / exposure * math.log(0.6)))
    assert [record["lower_95"], record["upper_95"]] == pytest.approx(
        np.percentile(differences, [2.5, 97.5])
    )


def test_pair_uses_costs_and_one_shared_calendar_resample():
    from motorclaimlab.v2_pair import compare_candidates

    rule, frame = _fixture("claim_severity")
    incumbent = replace(rule, policy=Policy("NONE"))
    challenger = replace(rule, policy=Policy("ALL"))
    result = compare_candidates(incumbent, challenger, frame, WINDOW)
    assert result["metric"] == "cost_per_1000" and result["unit"] == "units"
    assert result["capacity"] is None
    assert result["champion"]["value"] == 2500
    assert result["candidate"]["value"] == 1000
    assert result["delta"] == -1500 and result["margin"] == 50
    assert result["candidate"]["reviews"] == 1000
    assert result["eligible"]
    # Every 25-row day incurs 25 investigation units or 10 per missed high loss.
    daily = [25 - 10 * sum(i % 4 == 0 for i in range(j, j + 25)) for j in range(0, 1000, 25)]
    seed = int.from_bytes(hashlib.sha256(f"v1:{SEED}:paired-holdout".encode()).digest()[:4], "big")
    rng = np.random.default_rng(seed)
    draws = [sum(daily[j] for j in rng.integers(0, 40, size=40)) for _ in range(200)]
    assert result["seed"] == seed
    assert [result["lower_95"], result["upper_95"]] == pytest.approx(
        np.percentile(draws, [2.5, 97.5])
    )
    reverse = compare_candidates(challenger, incumbent, frame, WINDOW)
    assert reverse["upper_95"] == pytest.approx(-result["lower_95"])
    assert not reverse["checks"]["noninferiority"] and not reverse["eligible"]


def test_fixed_threshold_cannot_be_reselected_to_clear_capacity():
    from motorclaimlab.v2_pair import compare_candidates

    rule, frame = _fixture(capacity={"max_reviews": 499})
    result = compare_candidates(rule, rule, frame, WINDOW)
    assert result["candidate"]["reviews"] == 500
    assert not result["checks"]["capacity"] and not result["eligible"]


def test_calibration_and_region_caps_can_each_prevent_acceptance():
    from motorclaimlab.v2_pair import compare_candidates

    rule, frame = _fixture()
    wrong = replace(rule, model=MeanFrequency(0.5))
    result = compare_candidates(wrong, wrong, frame, WINDOW)
    assert result["checks"]["noninferiority"]
    assert not result["checks"]["calibration"] and not result["eligible"]
    # Mean rate is calibrated. One region lacks sufficient support.
    frame.loc[0, "Region"] = "Tiny"
    result = compare_candidates(rule, rule, frame, WINDOW)
    assert result["checks"]["calibration"] and not result["checks"]["groups"]
    assert not result["eligible"]
    small = next(item for item in result["groups"] if item["region"] == "Tiny")
    assert not small["supported"] and small["candidate"] is None


def test_group_regression_can_block_a_better_aggregate():
    from motorclaimlab.v2_pair import compare_candidates

    rule, frame = _fixture()
    frame["Region"] = np.where(frame.index % 2 == 0, "North", "South")
    result = compare_candidates(replace(rule, model=MeanFrequency(0.25)), rule, frame, WINDOW)
    assert result["delta"] < 0 and result["checks"]["noninferiority"]
    assert all(group["supported"] for group in result["groups"])
    assert not result["checks"]["groups"] and not result["eligible"]


@pytest.mark.parametrize("cause", ["rows", "blocks", "crossing", "exposure", "classes"])
def test_unsupported_pair_never_passes(cause):
    from motorclaimlab.v2_pair import compare_candidates

    rule, frame = _fixture("claim_severity" if cause == "classes" else "temporal_frequency")
    window = WINDOW
    if cause == "rows":
        frame = frame.iloc[:-1]
    elif cause == "blocks":
        window = replace(WINDOW, block_days=2)
    elif cause == "crossing":
        frame.loc[26, "group_id"] = frame.loc[0, "group_id"]
    elif cause == "exposure":
        frame["Exposure"] = 0.1
    else:
        frame["LossAmount"] = 999
    result = compare_candidates(rule, rule, frame, window)
    assert not result["checks"]["support"] and not result["eligible"]
    assert result["lower_95"] is result["upper_95"] is None


def test_a_failed_explanation_gate_is_a_hold(monkeypatch):
    from motorclaimlab import v2_pair

    rule, frame = _fixture()
    monkeypatch.setattr(
        v2_pair, "explain_point", lambda *args: SimpleNamespace(reconstruction_error=0.01)
    )
    result = v2_pair.compare_candidates(rule, rule, frame, WINDOW)
    assert not result["checks"]["explanation"] and not result["eligible"]


def test_cannot_compare_different_contracts_or_patently_invalid_holdout():
    from motorclaimlab.v2_pair import compare_candidates

    rule, frame = _fixture()
    with pytest.raises(ValueError):
        compare_candidates(rule, replace(rule, costs=CostMatrix(0, 1, 5, 1)), frame, WINDOW)
    with pytest.raises(ValueError):
        compare_candidates(rule, rule, frame.assign(label_available_at=None), WINDOW)
    with pytest.raises(ValueError):
        compare_candidates(rule, rule, frame.assign(observation_id="duplicate"), WINDOW)


def test_unobserved_high_loss_is_not_a_negative_example():
    from motorclaimlab.v2_pair import compare_candidates

    rule, frame = _fixture("claim_severity")
    frame["LossAmount"] = frame.LossAmount.astype(float)
    frame.loc[1, "LossAmount"] = np.nan
    with pytest.raises(ValueError):
        compare_candidates(rule, rule, frame, WINDOW)
