"""Hand-calculated checks for refit directions and disjoint reference sensitivity."""

from dataclasses import replace

import numpy as np
import pytest
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import PoissonRegressor
from sklearn.preprocessing import OneHotEncoder

from motorclaimlab import explain
from motorclaimlab.models import CATEGORICAL, COVARIATES, NUMERIC, FrequencyModel


def _draw(age, driver):
    values = dict.fromkeys(COVARIATES, 0.0) | {"VehAge": age, "DrivAge": driver}
    top = tuple(explain.FeatureContribution(name, values[name]) for name in COVARIATES[:3])
    return explain.PointExplanation(0, age + driver, 1.0, 0.5, values, top, 0, 0, False)


def test_modal_share_does_not_imply_agreement_with_the_original_point():
    original = _draw(1, -1)
    # Age is usually opposite to the original. Driver age ties between 0 and negative.
    draws = [_draw(-1, -1)] * 100 + [_draw(-1, 0)] * 90 + [_draw(1, 0)] * 10
    result = explain._summarize_draws(draws, 200, 30, 42)
    assert result.sign_agreement["VehAge"] == 0.95
    agreement = result.point_sign_agreement(original)
    assert agreement["VehAge"] == 0.05
    assert agreement["DrivAge"] == 0.5
    assert agreement["Area"] is None  # zero original has no direction
    assert result.sign_counts["DrivAge"] == {"negative": 100, "zero": 100, "positive": 0}
    assert result.top_three_recurrence["VehPower"] == 0  # zero padding has no rank


@pytest.mark.parametrize(
    ("valid", "units", "expected"), [(190, 30, 0.1), (189, 30, None), (0, 29, None)]
)
def test_direction_uses_only_valid_draws_and_abstains_at_the_same_gates(valid, units, expected):
    draws = ([_draw(1, -1)] * 19 + [_draw(0, 0)] * 171)[:valid]
    result = explain._summarize_draws(draws, 200, units, 42)
    assert result.point_sign_agreement(_draw(1, -1))["VehAge"] == expected
    assert (result.sign_counts["VehAge"] is None) == (expected is None)


@pytest.mark.parametrize("severity", [False, True])
def test_second_background_is_disjoint_and_preserves_the_first_reference(frame, severity):
    train = frame.iloc[np.arange(128) % len(frame)].reset_index(drop=True)
    train = train.assign(IDpol=range(128), Area=[f"private-{i}" for i in range(128)])
    if severity:
        train = train.assign(observation_id=train.Area).drop(columns="IDpol")
    primary = explain.build_reference(train, 7, severity=severity)
    pair = explain.build_reference(train, 7, severity=severity, compare=True)
    shuffled = explain.build_reference(train.iloc[::-1], 7, severity=severity, compare=True)
    assert primary.reference_digest == pair.reference_digest == shuffled.reference_digest
    other = pair.alternative
    assert other.reference_digest == shuffled.alternative.reference_digest
    assert len(pair.background) == len(other.background) == 64
    assert set(pair.background.Area).isdisjoint(other.background.Area)
    assert pair.out_of_support(train.iloc[[0]]) == ()
    weights = train.set_index("Area").loc[other.background.Area, "Exposure"].to_numpy()
    expected = np.full(64, 1 / 64) if severity else weights / sum(weights)
    np.testing.assert_allclose(other.weights, expected)
    short = explain.build_reference(train.iloc[:127], 7, severity=severity, compare=True)
    assert short.alternative is None
    assert len(short.background) == 64


def test_same_fitted_model_compares_signs_ties_entrants_and_exits_without_extra_refits(frame):
    # Unit coefficients give A: (+3, +2, +1, 0), B: (-3, 0, +1, +3).
    row = frame.iloc[[0]].assign(VehAge=5, DrivAge=40, BonusMalus=65, Density=20)
    a = row.assign(VehAge=2, DrivAge=38, BonusMalus=64)
    b = row.assign(VehAge=8, BonusMalus=64, Density=17)
    prep = ColumnTransformer(
        [
            ("categorical", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL),
            ("numeric", "passthrough", NUMERIC),
        ]
    ).fit(row[COVARIATES])
    estimator = PoissonRegressor().fit(prep.transform(row), [1.0])
    estimator.coef_ = np.array([0.0] * 5 + [1.0] * 4)
    estimator.intercept_ = -131.0
    model = FrequencyModel(prep, estimator)
    original = explain.explain_point(model, row, a, [1.0])
    other = explain.build_reference(b, 7)
    result = explain.reference_sensitivity(model, row, original, other)
    assert result["reason"] is None
    assert result["reference_digest"] == other.reference_digest
    assert result["base"] == -2.0
    assert result["reconstruction_error"] <= 1e-8
    assert [
        (item["feature"], item["rank"], item["alternative_rank"], item["alternative_value"])
        for item in result["comparison"]
    ] == [
        ("VehAge", 1, 1, -3.0),
        ("DrivAge", 2, None, 0.0),
        ("BonusMalus", 3, 3, 1.0),
        ("Density", None, 2, 3.0),
    ]
    missing = explain.reference_sensitivity(model, row, original, None)
    assert missing["reason"] == "INSUFFICIENT_REFERENCE_ROWS"
    broken = replace(other, weights=np.array([0.0]))
    unavailable = explain.reference_sensitivity(model, row, original, broken)
    assert unavailable["reason"] == "REFERENCE_EVALUATION_FAILURE"
    assert "comparison" not in unavailable
    assert original.log_rate == pytest.approx(-1.0)
    assert original.contributions["VehAge"] == 3.0
