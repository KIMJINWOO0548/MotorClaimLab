"""Replay only the selected frequency model on synthetic training resamples."""

import numpy as np
import pandas as pd
import pytest
from threadpoolctl import threadpool_limits

from motorclaimlab import models


def _fit_model(*args, **kwargs):
    assert hasattr(models, "fit_model"), "the single-model fit entry point is missing"
    return models.fit_model(*args, **kwargs)


@pytest.mark.parametrize("name", ["mean", "poisson_glm", "poisson_hgb"])
def test_single_fit_replays_the_existing_model_with_the_same_settings(frame, name):
    train = pd.concat([frame] * 44, ignore_index=True)
    train["IDpol"] = np.arange(1, len(train) + 1)
    test = frame.copy()
    test["VehBrand"] = "held-out-brand"
    test["Density"] += 15
    seed = 87
    max_iter = 4

    original = models.fit_models(train, seed=seed, max_iter=max_iter)
    selected = _fit_model(train, name, seed=seed, max_iter=max_iter)
    replay = _fit_model(train, name, seed=seed, max_iter=max_iter)

    assert list(original) == ["mean", "poisson_glm", "poisson_hgb"]
    with threadpool_limits(limits=2):
        np.testing.assert_array_equal(selected.predict(test), original[name].predict(test))
        np.testing.assert_array_equal(replay.predict(test), selected.predict(test))
    if name == "poisson_hgb":
        assert selected.estimator.random_state == seed
        assert selected.estimator.max_iter == max_iter


@pytest.mark.parametrize(
    ("name", "unused"),
    [
        ("mean", ("PoissonRegressor", "HistGradientBoostingRegressor")),
        ("poisson_glm", ("MeanFrequency", "HistGradientBoostingRegressor")),
        ("poisson_hgb", ("MeanFrequency", "PoissonRegressor")),
    ],
)
def test_single_fit_preserves_resampled_row_weights_and_skips_other_models(
    frame, name, unused, monkeypatch
):
    train = pd.concat([frame.iloc[[0]]] * 3, ignore_index=True)
    train["IDpol"] = [10, 20, 20]
    train["ClaimNb"] = [0, 1, 1]
    train["Exposure"] = [0.5, 1.0, 1.0]
    original = train.copy(deep=True)

    def unexpected_model(*args, **kwargs):
        pytest.fail("single-model replay constructed an unrelated model")

    for symbol in unused:
        monkeypatch.setattr(models, symbol, unexpected_model)

    model = _fit_model(train, name, max_iter=4)
    with threadpool_limits(limits=2):
        # Equal covariates imply one fitted frequency. Both repeated claims contribute.
        np.testing.assert_allclose(model.predict(train), [0.8] * 3, rtol=1e-8, atol=1e-10)
    pd.testing.assert_frame_equal(train, original)


def test_single_fit_rejects_unsupported_model(frame):
    with pytest.raises(ValueError, match="Unknown frequency model"):
        _fit_model(frame, "unregistered-model")


def test_single_fit_rejects_resample_without_positive_claims(frame):
    frame["ClaimNb"] = 0
    with pytest.raises(ValueError, match="positive total of claims"):
        _fit_model(frame, "poisson_glm")
