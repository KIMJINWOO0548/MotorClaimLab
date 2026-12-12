"""Oracle cases for raw log odds, calendar blocks and released replay fingerprints."""

import numpy as np
import pandas as pd
import pytest
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

from motorclaimlab.experiment import _study_environment
from motorclaimlab.explain import bootstrap_intervals, build_reference, explain_point
from motorclaimlab.models import CATEGORICAL, COVARIATES, NUMERIC, MeanFrequency
from motorclaimlab.v2_explain import _verify_replay_environment


def test_saturated_logit_retains_signed_contribution_without_exposure(frame):
    train = frame.iloc[[0, 0]].assign(VehAge=[0, 2])[COVARIATES]
    prep = ColumnTransformer(
        [
            ("categorical", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL),
            ("numeric", "passthrough", NUMERIC),
        ]
    )
    model = Pipeline([("preprocess", prep), ("model", LogisticRegression())]).fit(train, [0, 1])
    estimator = model.named_steps["model"]
    estimator.coef_[:] = 0
    estimator.coef_[0, 5] = 1000
    estimator.intercept_[:] = -1100
    result = explain_point(model, train.iloc[[1]], train, [0.5, 0.5])
    assert result.probability == 1
    assert result.logit == 900 and result.base_logit == -100
    assert result.contributions == dict.fromkeys(COVARIATES, 0) | {"VehAge": 1000}
    assert result.reconstruction_error == 0


def test_calendar_bootstrap_keeps_blocks_intact_and_uses_block_count(frame):
    train = pd.concat([frame] * 10, ignore_index=True).assign(IDpol=np.arange(60))
    blocks = tuple(np.arange(2 * i, 2 * i + 2) for i in range(30))
    reference = build_reference(train, 1)

    def fit(sample):
        pairs = sample.IDpol.to_numpy().reshape(-1, 2)
        assert (pairs[:, 0] % 2 == 0).all()
        assert (pairs[:, 0] + 1 == pairs[:, 1]).all()
        return MeanFrequency(1.0)

    (result,) = bootstrap_intervals(
        train, train.iloc[[0]], reference, fit, draws=2, seed=17, blocks=blocks
    )
    assert result.resampling_units == 30 and result.valid_draws == 2
    (absent,) = bootstrap_intervals(
        train, train.iloc[[0]], reference, fit, draws=2, seed=17, blocks=()
    )
    assert absent.reason == "INSUFFICIENT_RESAMPLING_UNITS"
    assert absent.resampling_units == 0 and absent.valid_draws == 0


def test_replay_allows_published_task_three_only_with_matching_packages():
    metadata = {
        "code_sha256": "faa6f582632727a8bfbe39023829b3db8ff9d6e5c88f5628bd23f0e9a47ff0a4",
        "environment": _study_environment(),
    }
    _verify_replay_environment(metadata, "a" * 64)
    with pytest.raises(ValueError):
        _verify_replay_environment({**metadata, "code_sha256": "b" * 64}, "a" * 64)
    metadata["environment"]["packages"]["scikit-learn"] = "incompatible"
    with pytest.raises(ValueError):
        _verify_replay_environment(metadata, "a" * 64)
