"""Cost and capacity evaluation for policies over frozen binary scores."""

from dataclasses import dataclass
from numbers import Integral, Real
from typing import Literal

import numpy as np


def _nonnegative_integer(value: object) -> bool:
    return isinstance(value, Integral) and not isinstance(value, bool) and value >= 0


@dataclass(frozen=True)
class CostMatrix:
    tn: int
    fp: int
    fn: int
    tp: int

    def __post_init__(self) -> None:
        for name in ("tn", "fp", "fn", "tp"):
            value = getattr(self, name)
            if not _nonnegative_integer(value):
                raise ValueError("Costs must be nonnegative integers")
            object.__setattr__(self, name, int(value))

    @property
    def bayes_threshold(self) -> float | None:
        """Unconstrained threshold for calibrated scores with positive cost differences."""
        false_positive = self.fp - self.tn
        false_negative = self.fn - self.tp
        if false_positive <= 0 or false_negative <= 0:
            return None
        return false_positive / (false_positive + false_negative)


@dataclass(frozen=True)
class Policy:
    kind: Literal["THRESHOLD", "ALL", "NONE"]
    threshold: float | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.kind, str) or self.kind not in ("THRESHOLD", "ALL", "NONE"):
            raise ValueError("Unknown policy kind")
        if self.kind == "THRESHOLD":
            value = self.threshold
            if not isinstance(value, Real) or isinstance(value, bool) or not 0 <= value <= 1:
                raise ValueError("Threshold must be a finite number in [0, 1]")
            object.__setattr__(self, "threshold", 0.0 if value == 0 else float(value))
        elif self.threshold is not None:
            raise ValueError("Only a THRESHOLD policy takes a threshold")


@dataclass(frozen=True)
class PolicyEvaluation:
    policy: Policy
    tn: int
    fp: int
    fn: int
    tp: int
    total_cost: int
    review_count: int
    review_rate: float
    capacity_breach: bool
    f1: float | None
    f1_reason: Literal["NO_POSITIVES"] | None


def _vector(values: np.ndarray, name: str, *, allow_bool: bool = False) -> np.ndarray:
    array = np.asarray(values)
    allowed_kinds = "biuf" if allow_bool else "iuf"
    if array.ndim != 1 or array.size == 0 or array.dtype.kind not in allowed_kinds:
        raise ValueError(f"{name} must be a nonempty, one-dimensional numeric array")
    if not np.all(np.isfinite(array)):
        raise ValueError(f"{name} must be finite")
    return array


def proxy_probability(rates: np.ndarray, exposure: np.ndarray) -> np.ndarray:
    """Evaluate P(N >= 1) under the Poisson assumption for the supplied duration."""
    rates = _vector(rates, "Rates")
    exposure = _vector(exposure, "Exposure")
    if rates.shape != exposure.shape:
        raise ValueError("Rates and exposure must have the same length")
    if np.any(rates <= 0) or np.any(exposure <= 0):
        raise ValueError("Rates and exposure must be positive")
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        expected = rates.astype(np.float64) * exposure.astype(np.float64)
        probabilities = -np.expm1(-expected)
    if not np.all(np.isfinite(expected)):
        raise ValueError("Expected claim counts must be finite")
    return probabilities


def _decision_inputs(
    scores: np.ndarray, labels: np.ndarray, costs: CostMatrix, max_reviews: int
) -> tuple[np.ndarray, np.ndarray, int]:
    if not isinstance(costs, CostMatrix):
        raise ValueError("Expected a CostMatrix")
    if not _nonnegative_integer(max_reviews):
        raise ValueError("Maximum reviews must be a nonnegative integer")
    scores = _vector(scores, "Scores")
    labels = _vector(labels, "Labels", allow_bool=True)
    if scores.shape != labels.shape:
        raise ValueError("Scores and labels must have the same length")
    if np.any((scores < 0) | (scores > 1)):
        raise ValueError("Scores must be in [0, 1]")
    if np.any((labels != 0) & (labels != 1)):
        raise ValueError("Labels must be binary")
    return scores.astype(np.float64), labels.astype(bool), int(max_reviews)


def _total_cost(costs: CostMatrix, tn: int, fp: int, fn: int, tp: int) -> int:
    return costs.tn * tn + costs.fp * fp + costs.fn * fn + costs.tp * tp


def _evaluate(
    scores: np.ndarray, labels: np.ndarray, costs: CostMatrix, policy: Policy, max_reviews: int
) -> PolicyEvaluation:
    if policy.kind == "THRESHOLD":
        reviewed = scores >= policy.threshold
    else:
        reviewed = np.full(scores.shape, policy.kind == "ALL", dtype=bool)
    reviews = int(np.count_nonzero(reviewed))
    positives = int(np.count_nonzero(labels))
    tp = int(np.count_nonzero(reviewed & labels))
    fp = reviews - tp
    fn = positives - tp
    tn = len(labels) - positives - fp
    return PolicyEvaluation(
        policy=policy,
        tn=tn,
        fp=fp,
        fn=fn,
        tp=tp,
        total_cost=_total_cost(costs, tn, fp, fn, tp),
        review_count=reviews,
        review_rate=reviews / len(labels),
        capacity_breach=reviews > max_reviews,
        f1=2 * tp / (positives + reviews) if positives else None,
        f1_reason=None if positives else "NO_POSITIVES",
    )


def evaluate_policy(
    scores: np.ndarray, labels: np.ndarray, costs: CostMatrix, policy: Policy, max_reviews: int
) -> PolicyEvaluation:
    """Apply a fixed policy and report any capacity breach without changing its actions."""
    if not isinstance(policy, Policy):
        raise ValueError("Expected a Policy")
    scores, labels, max_reviews = _decision_inputs(scores, labels, costs, max_reviews)
    return _evaluate(scores, labels, costs, policy, max_reviews)


def select_policy(
    scores: np.ndarray,
    labels: np.ndarray,
    costs: CostMatrix,
    max_reviews: int,
    objective: Literal["cost", "f1"],
) -> PolicyEvaluation:
    """Search whole score groups in validation, favoring fewer reviews on ties."""
    if not isinstance(objective, str) or objective not in ("cost", "f1"):
        raise ValueError("Objective must be cost or f1")
    scores, labels, max_reviews = _decision_inputs(scores, labels, costs, max_reviews)
    positives = int(np.count_nonzero(labels))
    negatives = len(labels) - positives
    minimize_cost = objective == "cost"
    if not minimize_cost and positives == 0:
        raise ValueError("NO_POSITIVES: F1 policy selection requires validation positives")

    order = np.argsort(scores)[::-1]
    sorted_scores = scores[order]
    positive_counts = np.cumsum(labels[order], dtype=np.int64)
    group_ends = np.flatnonzero(sorted_scores[1:] != sorted_scores[:-1]) + 1
    group_ends = np.append(group_ends, len(sorted_scores))

    best_policy = Policy("NONE")
    best_numerator = _total_cost(costs, negatives, 0, positives, 0) if minimize_cost else 0
    best_denominator = 1 if minimize_cost else positives
    for group_end in group_ends:
        reviews = int(group_end)
        if reviews > max_reviews:
            break
        tp = int(positive_counts[reviews - 1])
        if minimize_cost:
            fp = reviews - tp
            numerator = _total_cost(costs, negatives - fp, fp, positives - tp, tp)
            denominator = 1
        else:
            numerator = -2 * tp
            denominator = positives + reviews
        if numerator * best_denominator < best_numerator * denominator:
            best_numerator, best_denominator = numerator, denominator
            best_policy = Policy("THRESHOLD", float(sorted_scores[reviews - 1]))

    # ALL has the same validation actions as the last threshold and lower priority on the tie.
    return _evaluate(scores, labels, costs, best_policy, max_reviews)
