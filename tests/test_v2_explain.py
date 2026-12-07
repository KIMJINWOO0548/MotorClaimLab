import numpy as np
import pandas as pd
import pytest
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import PoissonRegressor
from sklearn.preprocessing import OneHotEncoder
from threadpoolctl import threadpool_limits

from motorclaimlab.explain import bootstrap_intervals, build_reference, explain_point
from motorclaimlab.models import CATEGORICAL, COVARIATES, NUMERIC, FrequencyModel, MeanFrequency


def _training(frame, count):
    return (
        frame.iloc[np.arange(count) % len(frame)]
        .reset_index(drop=True)
        .assign(IDpol=np.arange(1, count + 1))
    )


def test_glm_groups_one_hot_and_reconstructs(frame):
    background = _training(frame.iloc[[0]], 2).assign(Area=["A", "B"], VehAge=[0, 2])
    case = background.iloc[[0]].assign(VehAge=1, Exposure=0.5)
    preprocessor = ColumnTransformer(
        [
            ("categorical", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL),
            ("numeric", "passthrough", NUMERIC),
        ]
    ).fit(background.loc[:, COVARIATES])
    estimator = PoissonRegressor().fit(preprocessor.transform(background), np.ones(2))
    estimator.coef_ = np.array([0, 0, 0, 0.4, -0.2, 0, 0.5, 0, 0, 0])
    estimator.intercept_ = -3.0

    result = explain_point(FrequencyModel(preprocessor, estimator), case, background, [0.25, 0.75])

    assert result.base_log_rate == pytest.approx(-2.30)
    assert result.log_rate == pytest.approx(-2.10)
    assert result.contributions == pytest.approx(
        dict.fromkeys(COVARIATES, 0.0) | {"Area": 0.45, "VehAge": -0.25}
    )
    assert [item.feature for item in result.top_contributions[:2]] == ["Area", "VehAge"]
    assert [item.value for item in result.top_contributions[:2]] == pytest.approx([0.45, -0.25])
    assert result.other_contribution == 0
    assert result.annual_frequency == pytest.approx(0.1224564282529819)
    assert result.probability == pytest.approx(0.059391444879870775)
    assert result.reconstruction_error <= 1e-8


def test_hgb_two_feature_shapley_oracle(frame):
    class Interaction(HistGradientBoostingRegressor):
        def predict(self, x):
            left, right = x.T
            return np.exp(left + 2 * right + 3 * left * right)

    background = frame.iloc[[0]].assign(VehAge=0, DrivAge=0)
    case = background.assign(VehAge=1, DrivAge=1)
    preprocessor = ColumnTransformer([("pair", "passthrough", ["VehAge", "DrivAge"])]).fit(
        background
    )
    result = explain_point(FrequencyModel(preprocessor, Interaction()), case, background, [1.0])

    assert result.base_log_rate == 0
    assert result.log_rate == 6
    assert result.contributions == pytest.approx(
        dict.fromkeys(COVARIATES, 0.0) | {"VehAge": 2.5, "DrivAge": 3.5}
    )
    assert [entry.feature for entry in result.top_contributions] == [
        "DrivAge",
        "VehAge",
        "VehPower",
    ]
    assert result.other_contribution == 0
    assert result.reconstruction_error <= 1e-8


def test_actual_hgb_reconstructs_and_prediction_batches_are_bounded(frame):
    class BoundedHGB(HistGradientBoostingRegressor):
        def predict(self, x):
            assert len(x) <= 2048
            return super().predict(x)

    train = _training(frame, 80).assign(VehAge=np.arange(80), Exposure=1.0)
    targets = np.where(train.VehAge < 40, 1.0, 4.0)
    preprocessor = ColumnTransformer([("numeric", "passthrough", NUMERIC)]).fit(train)
    with threadpool_limits(limits=2):
        estimator = BoundedHGB(loss="poisson", max_iter=4, min_samples_leaf=5).fit(
            preprocessor.transform(train), targets
        )
        reference = build_reference(train, seed=7)
        model = FrequencyModel(preprocessor, estimator)
        low = explain_point(model, train.iloc[[0]], reference.background, reference.weights)
        high = explain_point(model, train.iloc[[-1]], reference.background, reference.weights)

    assert low.contributions["VehAge"] < 0 < high.contributions["VehAge"]
    for result in (low, high):
        assert result.reconstruction_error <= 1e-8
        assert result.base_log_rate + sum(result.contributions.values()) == pytest.approx(
            result.log_rate, abs=1e-8
        )


def test_mean_keeps_structural_zeros_when_probability_saturates(frame):
    case = frame.iloc[[0]].assign(Exposure=1.0)
    result = explain_point(MeanFrequency(1000), case, case, [1.0])
    assert result.probability == 1.0
    assert result.base_log_rate == result.log_rate == pytest.approx(6.907755278982137)
    assert result.structural_zero
    assert result.contributions == dict.fromkeys(COVARIATES, 0.0)


def test_reconstruction_failure_is_visible_and_cannot_support_an_interval(frame):
    class BatchDependentHGB(HistGradientBoostingRegressor):
        def predict(self, x):
            return np.full(len(x), 2.0 if len(x) == 1 else 1.0)

    train = _training(frame, 30)
    case = frame.iloc[[0]]
    preprocessor = ColumnTransformer([("numeric", "passthrough", NUMERIC)]).fit(train)
    model = FrequencyModel(preprocessor, BatchDependentHGB())
    reference = build_reference(train, seed=2)

    point = explain_point(model, case, reference.background, reference.weights)
    assert point.reconstruction_error == pytest.approx(0.6931471805599453)
    [interval] = bootstrap_intervals(train, case, reference, lambda _: model, draws=1, seed=2)
    assert interval.probability_interval is None
    assert (interval.valid_draws, interval.failed_draws) == (0, 1)


def test_reference_is_deterministic_exposure_weighted_and_uses_full_training_support(frame):
    train = _training(frame, 84).assign(Area=[f"area-{i}" for i in range(84)])
    reference = build_reference(train, seed=2)
    shuffled = build_reference(train.iloc[::-1], seed=2)
    assert reference.reference_digest == shuffled.reference_digest
    pd.testing.assert_frame_equal(reference.background, shuffled.background)
    assert len(reference.background) == 64

    exposure = train.set_index("Area").loc[reference.background["Area"], "Exposure"].to_numpy()
    np.testing.assert_allclose(reference.weights, exposure / sum(exposure))
    outside_background = train.loc[~train["Area"].isin(reference.background["Area"])].iloc[[0]]
    assert reference.out_of_support(outside_background) == ()
    assert reference.out_of_support(outside_background.assign(Area="unseen", VehAge=100)) == (
        "VehAge",
        "Area",
    )


@pytest.mark.parametrize(("failures", "reason"), [(10, None), (11, "INSUFFICIENT_VALID_DRAWS")])
def test_refit_intervals_require_190_valid_draws_and_reuse_each_fit(frame, failures, reason):
    train = _training(frame, 30)
    original = train.copy(deep=True)
    reference = build_reference(train, seed=5)
    cases = frame.iloc[[0, 1]].assign(IDpol=[982, 983], Exposure=[0.5, 1.0])
    calls = 0

    def fit(sample):
        nonlocal calls
        calls += 1
        assert len(sample) == 30
        assert set(sample.IDpol) <= set(original.IDpol)
        sample.loc[:, "IDpol"] = -1
        if calls > 200 - failures:
            raise ConvergenceWarning("Synthetic failed fit")
        return MeanFrequency(calls / 200)

    results = bootstrap_intervals(train, cases, reference, fit, draws=200, seed=99)
    assert calls == 200
    pd.testing.assert_frame_equal(train, original)
    for result in results:
        assert result.reason == reason
        assert (result.draws, result.valid_draws, result.failed_draws) == (
            200,
            200 - failures,
            failures,
        )
        assert result.resampling_units == 30
    if reason is None:
        # Linear interpolation at index 4.725 or 184.275 of the 190 ordered scores.
        assert results[0].probability_interval.lower == pytest.approx(0.014209948651962179)
        assert results[1].probability_interval.upper == pytest.approx(0.6040124508184398)
        assert results[0].contribution_reasons == dict.fromkeys(COVARIATES, "STRUCTURAL_ZERO")
    else:
        assert all(result.probability_interval is None for result in results)


def test_refit_intervals_reject_29_units_without_fitting(frame):
    train = _training(frame, 29)
    reference = build_reference(train, seed=9)

    def fit(_):
        pytest.fail("A thin training sample must not be refitted")

    [result] = bootstrap_intervals(train, frame.iloc[[0]], reference, fit, seed=10)
    assert result.reason == "INSUFFICIENT_RESAMPLING_UNITS"
    assert result.resampling_units == 29
    assert result.valid_draws == result.failed_draws == 0
    assert result.probability_interval is None


def test_constant_refit_probability_abstains_from_interval(frame):
    train = _training(frame, 30)
    reference = build_reference(train, seed=5)
    [result] = bootstrap_intervals(
        train, frame.iloc[[0]], reference, lambda _: MeanFrequency(1), seed=7
    )
    assert result.valid_draws == 200
    assert result.reason == "DEGENERATE_DISTRIBUTION"
    assert result.probability_interval is None
