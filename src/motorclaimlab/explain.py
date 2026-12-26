"""Local explanations and training-refit intervals for fitted frequency models."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from heapq import nsmallest
from math import comb, fsum
from numbers import Integral

import numpy as np
import pandas as pd
from scipy.sparse import issparse
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression, PoissonRegressor
from sklearn.pipeline import Pipeline
from threadpoolctl import threadpool_limits

from .data import _policy_hash
from .decision import proxy_probability
from .models import CATEGORICAL, COVARIATES, NUMERIC, FrequencyModel, MeanFrequency, _features

MAX_REFERENCE_ROWS = 64
MAX_CASES = 5
MAX_PREDICTION_ROWS = 2048
MIN_RESAMPLING_UNITS = 30
MIN_VALID_DRAWS = 190
DEFAULT_DRAWS = 200
RECONSTRUCTION_TOLERANCE = 1e-8
_FIT_FAILURES = (ValueError, ArithmeticError, ConvergenceWarning)


@dataclass(frozen=True)
class ExplanationReference:
    background: pd.DataFrame
    weights: np.ndarray
    categorical_levels: dict[str, tuple[str | float, ...]]
    numeric_bounds: dict[str, tuple[float, float]]
    reference_digest: str
    alternative: "ExplanationReference | None" = None

    def out_of_support(self, row: pd.DataFrame) -> tuple[str, ...]:
        """Name case covariates outside the full training population's support."""
        point = _single_case(row).iloc[0]
        outside = {
            name for name, levels in self.categorical_levels.items() if point[name] not in levels
        }
        outside.update(
            name
            for name, (low, high) in self.numeric_bounds.items()
            if not low <= point[name] <= high
        )
        return tuple(name for name in COVARIATES if name in outside)


@dataclass(frozen=True)
class FeatureContribution:
    feature: str
    value: float


@dataclass(frozen=True)
class PointExplanation:
    base_log_rate: float
    log_rate: float
    annual_frequency: float
    probability: float
    contributions: dict[str, float]
    top_contributions: tuple[FeatureContribution, ...]
    other_contribution: float
    reconstruction_error: float
    structural_zero: bool


@dataclass(frozen=True)
class SeverityPoint:
    base_logit: float
    logit: float
    probability: float
    contributions: dict[str, float]
    top_contributions: tuple[FeatureContribution, ...]
    other_contribution: float
    reconstruction_error: float
    structural_zero: bool = False


@dataclass(frozen=True)
class Interval:
    lower: float
    upper: float


@dataclass(frozen=True)
class CaseIntervals:
    probability_interval: Interval | None
    log_rate_interval: Interval | None
    contribution_intervals: dict[str, Interval | None]
    contribution_reasons: dict[str, str | None]
    draws: int
    valid_draws: int
    failed_draws: int
    resampling_units: int
    seed: int
    reason: str | None
    sign_agreement: dict[str, float | None]
    top_three_recurrence: dict[str, float | None]
    sign_counts: dict[str, dict[str, int] | None]

    def point_sign_agreement(self, original: PointExplanation | SeverityPoint) -> dict:
        """Compare each nonzero point direction with all valid draws, including zeros."""
        agreement = dict.fromkeys(COVARIATES)
        for name, counts in self.sign_counts.items():
            value = original.contributions[name]
            if counts is not None and value != 0:
                agreement[name] = counts["positive" if value > 0 else "negative"] / self.valid_draws
        return agreement


def _seed(seed: int) -> int:
    if not isinstance(seed, Integral) or isinstance(seed, bool) or seed < 0:
        raise ValueError("Explanation seed must be a nonnegative integer")
    return int(seed)


def _training_ids(train: pd.DataFrame) -> np.ndarray:
    if train.empty or "IDpol" not in train:
        raise ValueError("Explanation training requires policy IDs")
    ids = train["IDpol"].to_numpy()
    if ids.dtype.kind not in "iu" or not train["IDpol"].is_unique:
        raise ValueError("Explanation training requires unique integer policy IDs")
    return ids


def _exposure(frame: pd.DataFrame) -> np.ndarray:
    if "Exposure" not in frame or pd.api.types.is_bool_dtype(frame["Exposure"]):
        raise ValueError("Explanation requires positive finite exposure")
    exposure = pd.to_numeric(frame["Exposure"], errors="raise").to_numpy(dtype=np.float64)
    if not np.isfinite(exposure).all() or np.any(exposure <= 0):
        raise ValueError("Explanation requires positive finite exposure")
    return exposure


def _normalized_weights(weights: np.ndarray, length: int) -> np.ndarray:
    weights = np.asarray(weights)
    if (
        weights.shape != (length,)
        or weights.dtype.kind not in "iuf"
        or not np.isfinite(weights).all()
        or np.any(weights < 0)
    ):
        raise ValueError("Reference weights must be finite nonnegative numbers for every row")
    try:
        total = fsum(weights)
    except OverflowError:
        raise ValueError("Reference weight total must be positive and finite") from None
    if not total > 0:
        raise ValueError("Reference weight total must be positive and finite")
    return weights.astype(np.float64) / total


def build_reference(
    train: pd.DataFrame, seed: int, *, severity=False, compare=False
) -> ExplanationReference:
    """Freeze training support and a background weighted by exposure or by claim."""
    seed = _seed(seed)
    features = _features(train)
    if severity:
        if train.empty or not train["observation_id"].is_unique:
            raise ValueError("Claim reference requires unique observation keys")
        ids = train["observation_id"].tolist()
        exposure = np.ones(len(train))
    else:
        ids = _training_ids(train).tolist()
        exposure = _exposure(train)

    def rank(i):
        if severity:
            return sha256(f"v1:claim-reference:{seed}:{ids[i]}".encode()).digest(), ids[i]
        return _policy_hash(ids[i], seed, "v2-explanation-reference"), ids[i]

    # Keep the primary sample and digest unchanged. Only compare equally sized samples.
    paired = compare and len(train) >= 2 * MAX_REFERENCE_ROWS
    count = 2 * MAX_REFERENCE_ROWS if paired else MAX_REFERENCE_ROWS
    indices = nsmallest(count, range(len(train)), key=rank)
    categorical = {name: tuple(sorted(features[name].unique().tolist())) for name in CATEGORICAL}
    numeric = {name: (float(features[name].min()), float(features[name].max())) for name in NUMERIC}

    def freeze(selected, alternative=None):
        background = features.iloc[selected].reset_index(drop=True)
        weights = _normalized_weights(exposure[selected], len(background))
        payload = {
            "version": 1,
            "seed": seed,
            "row_keys": [ids[index] for index in selected],
            "features": background.to_dict(orient="split"),
            "weights": weights.tolist(),
            "categorical_levels": categorical,
            "numeric_bounds": numeric,
        }
        digest = sha256(
            json.dumps(payload, sort_keys=True, allow_nan=False).encode("utf-8")
        ).hexdigest()
        return ExplanationReference(background, weights, categorical, numeric, digest, alternative)

    alternate = freeze(indices[MAX_REFERENCE_ROWS:]) if paired else None
    return freeze(indices[:MAX_REFERENCE_ROWS], alternate)


def _single_case(row: pd.DataFrame) -> pd.DataFrame:
    if len(row) != 1:
        raise ValueError("A point explanation requires exactly one case")
    return _features(row)


def _glm_contributions(
    preprocessor, coefficients, intercept, point, background, weights
) -> tuple[float, dict[str, float]]:
    encoded = preprocessor.transform(pd.concat([point, background], ignore_index=True))
    if issparse(encoded):
        encoded = encoded.toarray()
    center = weights @ encoded[1:]
    components = coefficients * (encoded[0] - center)
    base = float(intercept + coefficients @ center)

    grouped = {}
    categorical = preprocessor.named_transformers_["categorical"]
    start = preprocessor.output_indices_["categorical"].start
    for name, levels in zip(CATEGORICAL, categorical.categories_, strict=True):
        end = start + len(levels)
        grouped[name] = fsum(components[start:end])
        start = end
    numeric = preprocessor.output_indices_["numeric"]
    grouped.update(zip(NUMERIC, components[numeric].tolist(), strict=True))
    return base, {name: grouped[name] for name in COVARIATES}


def _hgb_contributions(
    model: FrequencyModel, point: pd.DataFrame, background: pd.DataFrame, weights: np.ndarray
) -> tuple[float, dict[str, float]]:
    feature_count = len(COVARIATES)
    subset_count = 1 << feature_count
    bits = 1 << np.arange(feature_count)
    values = np.empty(subset_count)
    reference_rows = len(background)
    subsets_per_batch = MAX_PREDICTION_ROWS // reference_rows
    for start in range(0, subset_count, subsets_per_batch):
        stop = min(start + subsets_per_batch, subset_count)
        masks = np.arange(start, stop)[:, None] & bits
        masks = np.repeat(masks != 0, reference_rows, axis=0)
        hybrid = pd.DataFrame(
            {
                name: np.where(
                    masks[:, i],
                    point[name].iat[0],
                    np.tile(background[name].to_numpy(), stop - start),
                )
                for i, name in enumerate(COVARIATES)
            }
        )
        log_rates = np.log(model.predict(hybrid)).reshape(-1, reference_rows)
        values[start:stop] = log_rates @ weights

    multipliers = [1 / (feature_count * comb(feature_count - 1, n)) for n in range(feature_count)]
    contributions = {}
    for index, name in enumerate(COVARIATES):
        bit = 1 << index
        contributions[name] = fsum(
            multipliers[subset.bit_count()] * (values[subset | bit] - values[subset])
            for subset in range(subset_count)
            if not subset & bit
        )
    return float(values[0]), contributions


def _explain(
    model: MeanFrequency | FrequencyModel | Pipeline,
    point: pd.DataFrame,
    exposure: np.ndarray | None,
    background: pd.DataFrame,
    weights: np.ndarray,
) -> PointExplanation | SeverityPoint:
    structural_zero = isinstance(model, MeanFrequency)
    if isinstance(model, Pipeline):
        estimator = model.named_steps.get("model")
        if (
            not isinstance(estimator, LogisticRegression)
            or "preprocess" not in model.named_steps
            or not np.array_equal(estimator.classes_, [0, 1])
        ):
            raise ValueError("Unsupported severity model for explanation")
        # Obtain the logit before conversion: an extreme probability may round to 0 or 1.
        raw = float(model.decision_function(point)[0])
        probability = float(model.predict_proba(point)[0, 1])
        base, contributions = _glm_contributions(
            model.named_steps["preprocess"],
            estimator.coef_[0],
            estimator.intercept_[0],
            point,
            background,
            weights,
        )
    else:
        rates = model.predict(point)
        raw = float(np.log(rates[0]))
        probability = float(proxy_probability(rates, exposure)[0])
        if structural_zero:
            base, contributions = raw, dict.fromkeys(COVARIATES, 0.0)
        elif isinstance(model.estimator, PoissonRegressor):
            base, contributions = _glm_contributions(
                model.preprocessor,
                model.estimator.coef_,
                model.estimator.intercept_,
                point,
                background,
                weights,
            )
        elif isinstance(model.estimator, HistGradientBoostingRegressor):
            base, contributions = _hgb_contributions(model, point, background, weights)
        else:
            raise ValueError("Unsupported frequency model for explanation")
    error = abs(fsum((base, *contributions.values())) - raw)
    if not np.isfinite(error):
        raise ValueError("Feature contributions produced a nonfinite reconstruction error")
    ranked = sorted(contributions, key=lambda name: -abs(contributions[name]))
    common = dict(
        probability=probability,
        contributions=contributions,
        top_contributions=tuple(
            FeatureContribution(name, contributions[name]) for name in ranked[:3]
        ),
        other_contribution=fsum(contributions[name] for name in ranked[3:]),
        reconstruction_error=error,
        structural_zero=structural_zero,
    )
    if isinstance(model, Pipeline):
        return SeverityPoint(base_logit=base, logit=raw, **common)
    return PointExplanation(
        base_log_rate=base, log_rate=raw, annual_frequency=float(rates[0]), **common
    )


def explain_point(
    model: MeanFrequency | FrequencyModel | Pipeline,
    row: pd.DataFrame,
    background: pd.DataFrame,
    weights: np.ndarray,
) -> PointExplanation | SeverityPoint:
    """Explain frequency on the log-rate scale or a high-loss classifier on the logit scale."""
    if not isinstance(model, (MeanFrequency, FrequencyModel, Pipeline)):
        raise ValueError("Unsupported frequency model for explanation")
    if not 1 <= len(background) <= MAX_REFERENCE_ROWS:
        raise ValueError("Point explanation requires 1 to 64 reference rows")
    return _explain(
        model,
        _single_case(row),
        None if isinstance(model, Pipeline) else _exposure(row),
        _features(background),
        _normalized_weights(weights, len(background)),
    )


def reference_sensitivity(
    model: MeanFrequency | FrequencyModel | Pipeline,
    row: pd.DataFrame,
    point: PointExplanation | SeverityPoint,
    alternative: ExplanationReference | None,
) -> dict:
    """Vary only the background. This diagnostic never enters interval or policy selection."""
    if point.structural_zero:
        return {"reason": "STRUCTURAL_ZERO"}
    if point.reconstruction_error > RECONSTRUCTION_TOLERANCE:
        return {"reason": "RECONSTRUCTION_FAILURE"}
    if alternative is None:
        return {"reason": "INSUFFICIENT_REFERENCE_ROWS"}
    try:
        other = explain_point(model, row, alternative.background, alternative.weights)
    except _FIT_FAILURES:
        return {"reason": "REFERENCE_EVALUATION_FAILURE"}
    if other.reconstruction_error > RECONSTRUCTION_TOLERANCE:
        return {"reason": "RECONSTRUCTION_FAILURE"}
    if isinstance(point, SeverityPoint):
        base = other.base_logit
        same_score = point.logit == other.logit
    else:
        base = other.base_log_rate
        same_score = point.log_rate == other.log_rate
    if not same_score or other.probability != point.probability:
        return {"reason": "REFERENCE_SCORE_MISMATCH"}

    def ranks(values):
        # Stable ordering for equal absolute contributions. A zero has no rank.
        order = sorted(COVARIATES, key=lambda name: -abs(values[name]))
        return {name: i for i, name in enumerate(order, 1) if values[name] != 0}

    primary = ranks(point.contributions)
    secondary = ranks(other.contributions)
    features = dict.fromkeys([*list(primary)[:3], *list(secondary)[:3]])
    return {
        "reason": None,
        "reference_rows": len(alternative.background),
        "reference_digest": alternative.reference_digest,
        "base": base,
        "reconstruction_error": other.reconstruction_error,
        "comparison": [
            {
                "feature": name,
                "rank": primary.get(name),
                "alternative_rank": secondary.get(name),
                "alternative_value": other.contributions[name],
            }
            for name in features
        ],
    }


def _interval(values: list[float]) -> Interval | None:
    lower, upper = np.percentile(values, [2.5, 97.5], method="linear")
    return Interval(float(lower), float(upper)) if lower < upper else None


def _summarize_draws(
    points: list[PointExplanation | SeverityPoint], draws: int, units: int, seed: int
) -> CaseIntervals:
    valid = len(points)
    intervals = dict.fromkeys(COVARIATES)
    sign_agreement = dict.fromkeys(COVARIATES)
    sign_counts = dict.fromkeys(COVARIATES)
    recurrence = dict.fromkeys(COVARIATES)
    probability, log_rate = None, None
    if units < MIN_RESAMPLING_UNITS:
        reason = "INSUFFICIENT_RESAMPLING_UNITS"
        failed = 0
    else:
        reason = "INSUFFICIENT_VALID_DRAWS" if valid < MIN_VALID_DRAWS else None
        failed = draws - valid
    reasons = dict.fromkeys(COVARIATES, reason)
    if reason is None:
        probability = _interval([point.probability for point in points])
        log_rate = _interval(
            [
                point.logit if isinstance(point, SeverityPoint) else point.log_rate
                for point in points
            ]
        )
        reason = None if probability is not None else "DEGENERATE_DISTRIBUTION"
        if all(point.structural_zero for point in points):
            reasons = dict.fromkeys(COVARIATES, "STRUCTURAL_ZERO")
        else:
            for name in COVARIATES:
                values = [point.contributions[name] for point in points]
                intervals[name] = _interval(values)
                if intervals[name] is None:
                    reasons[name] = "DEGENERATE_DISTRIBUTION"
                signs = np.sign(values).astype(int) + 1
                counts = np.bincount(signs, minlength=3).tolist()
                sign_counts[name] = dict(zip(("negative", "zero", "positive"), counts, strict=True))
                sign_agreement[name] = max(counts) / valid  # legacy modal share, including ties
                recurrence[name] = (
                    sum(
                        any(
                            item.feature == name and item.value != 0
                            for item in point.top_contributions
                        )
                        for point in points
                    )
                    / valid
                )

    return CaseIntervals(
        probability,
        log_rate,
        intervals,
        reasons,
        draws,
        valid,
        failed,
        units,
        seed,
        reason,
        sign_agreement,
        recurrence,
        sign_counts,
    )


def bootstrap_intervals(
    train: pd.DataFrame,
    cases: pd.DataFrame,
    reference: ExplanationReference,
    fit: Callable[[pd.DataFrame], MeanFrequency | FrequencyModel | Pipeline],
    *,
    draws: int = DEFAULT_DRAWS,
    seed: int,
    blocks: tuple[np.ndarray, ...] | None = None,
    severity: bool = False,
) -> list[CaseIntervals]:
    """Refit on whole training policies or calendar blocks. Reuse fits across cases."""
    seed = _seed(seed)
    if not isinstance(draws, Integral) or isinstance(draws, bool) or draws < 1:
        raise ValueError("Refit draws must be a positive integer")
    draws = int(draws)
    if not 1 <= len(cases) <= MAX_CASES:
        raise ValueError("Refit intervals require 1 to 5 cases")
    if blocks is None:
        ids = _training_ids(train)
        ordered_train = train.iloc[np.argsort(ids)]
        units = len(ids)
    else:
        units = len(blocks)
        if units and not np.array_equal(np.sort(np.concatenate(blocks)), np.arange(len(train))):
            raise ValueError("Calendar blocks must partition training observations")
        ordered_train = train
    points = [[] for _ in range(len(cases))]
    if units >= MIN_RESAMPLING_UNITS:
        case_features = _features(cases)
        exposure = None if severity else _exposure(cases)
        rng = np.random.Generator(np.random.PCG64(seed))
        with threadpool_limits(limits=2):
            for _ in range(draws):
                index = rng.integers(units, size=units)
                if blocks is not None:
                    index = np.concatenate([blocks[i] for i in index])
                sample = ordered_train.iloc[index].reset_index(drop=True)
                try:
                    model = fit(sample)
                except _FIT_FAILURES:
                    continue
                for i, replicates in enumerate(points):
                    try:
                        result = _explain(
                            model,
                            case_features.iloc[[i]],
                            None if severity else exposure[i : i + 1],
                            reference.background,
                            reference.weights,
                        )
                    except _FIT_FAILURES:
                        continue
                    if result.reconstruction_error <= RECONSTRUCTION_TOLERANCE:
                        replicates.append(result)
    return [_summarize_draws(draw, draws, units, seed) for draw in points]
