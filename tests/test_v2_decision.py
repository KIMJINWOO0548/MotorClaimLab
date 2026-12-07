from fractions import Fraction

import numpy as np
import pytest

from motorclaimlab.decision import (
    CostMatrix,
    Policy,
    evaluate_policy,
    proxy_probability,
    select_policy,
)


def test_six_policy_oracle():
    scores = np.array([0.65, 0.30, 0.14, 0.08, 0.02, 0.01])
    labels = np.array([1, 0, 0, 1, 0, 0])
    costs = CostMatrix(0, 1, 10, 1)

    best = select_policy(scores, labels, costs, 6, "cost")
    assert best.policy == Policy("THRESHOLD", 0.08)
    assert (best.tn, best.fp, best.fn, best.tp) == (2, 2, 0, 2)
    assert (best.total_cost, best.review_count, best.capacity_breach) == (4, 4, False)
    assert best.review_rate == pytest.approx(2 / 3)
    assert best.f1 == pytest.approx(2 / 3)
    assert best.f1_reason is None

    f1 = select_policy(scores, labels, costs, 6, "f1")
    assert f1.policy == Policy("THRESHOLD", 0.65)
    assert f1.f1 == pytest.approx(2 / 3)
    assert costs.bayes_threshold == pytest.approx(0.1)
    controls = {
        Policy("THRESHOLD", 0.5): 11,
        Policy("THRESHOLD", 0.1): 13,
        Policy("ALL"): 6,
        Policy("NONE"): 20,
    }
    for policy, total_cost in controls.items():
        assert evaluate_policy(scores, labels, costs, policy, 6).total_cost == total_cost


@pytest.mark.parametrize("objective", ["cost", "f1"])
def test_tied_scores_and_capacity_match_bruteforce(objective):
    scores = [0.6, 0.6, 0.2, 0.9, 0.2]
    labels = [0, 1, 1, 0, 1]
    costs = CostMatrix(3, 4, 10, 2)
    per_row_cost = {(0, False): 3, (0, True): 4, (1, False): 10, (1, True): 2}
    candidates = [
        ("NONE", None),
        ("THRESHOLD", 0.9),
        ("THRESHOLD", 0.6),
        ("THRESHOLD", 0.2),
        ("ALL", None),
    ]

    for capacity in range(6):
        feasible = []
        for rank, (kind, threshold) in enumerate(candidates):
            actions = [kind == "ALL" or (kind == "THRESHOLD" and p >= threshold) for p in scores]
            reviewed = sum(actions)
            if reviewed > capacity:
                continue
            total = sum(per_row_cost[y, a] for y, a in zip(labels, actions, strict=True))
            hits = sum(y and a for y, a in zip(labels, actions, strict=True))
            utility = total if objective == "cost" else -Fraction(2 * hits, 3 + reviewed)
            feasible.append(((utility, reviewed, rank), kind, threshold, total))
        rank, kind, threshold, total = min(feasible)

        for order in (np.arange(5), np.array([3, 1, 4, 0, 2])):
            actual = select_policy(
                np.array(scores)[order], np.array(labels)[order], costs, capacity, objective
            )
            assert actual.policy == Policy(kind, threshold)
            assert (actual.review_count, actual.total_cost) == (rank[1], total)


def test_all_differs_from_validation_minimum_on_holdout():
    costs = CostMatrix(0, 1, 10, 1)
    scores, labels = np.array([0.2, 0.3]), np.array([1, 1])
    chosen = select_policy(scores, labels, costs, 2, "cost")
    assert chosen.policy == Policy("THRESHOLD", 0.2)
    assert evaluate_policy(scores, labels, costs, Policy("ALL"), 2).total_cost == chosen.total_cost

    holdout_scores, holdout_labels = np.array([0.1]), np.array([1])
    all_rows = evaluate_policy(holdout_scores, holdout_labels, costs, Policy("ALL"), 0)
    threshold = evaluate_policy(holdout_scores, holdout_labels, costs, chosen.policy, 0)
    assert (all_rows.review_count, all_rows.total_cost, all_rows.capacity_breach) == (1, 1, True)
    assert (threshold.review_count, threshold.total_cost, threshold.capacity_breach) == (
        0,
        10,
        False,
    )


def test_adjacent_large_integer_costs_do_not_create_false_tie():
    amount = 2**53
    costs = CostMatrix(0, 1, amount + 1, amount)
    result = select_policy(np.array([0.2]), np.array([True]), costs, 1, "cost")
    assert result.total_cost == amount
    assert result.policy == Policy("THRESHOLD", 0.2)


def test_signed_zero_threshold_has_one_canonical_representation():
    labels = np.array([1, 1])
    costs = CostMatrix(0, 1, 10, 1)
    for scores in (np.array([-0.0, 0.0]), np.array([0.0, -0.0])):
        result = select_policy(scores, labels, costs, 2, "cost")
        assert result.policy == Policy("THRESHOLD", 0.0)
        assert not np.signbit(result.policy.threshold)


def test_proxy_probability_stays_positive_for_very_small_expected_count():
    scores = proxy_probability(np.array([1e-20, 2.0, 1000.0]), np.array([0.5, 0.5, 1.0]))
    np.testing.assert_allclose(scores, [5e-21, 0.6321205588285577, 1.0], atol=0.0, rtol=1e-15)


@pytest.mark.parametrize(
    ("rates", "exposure"),
    [
        ([], []),
        ([0.1], [0.5, 1.0]),
        ([np.nan], [1.0]),
        ([1.0], [0.0]),
        ([1e308], [1e308]),
        ([[0.1]], [[1.0]]),
        ([True], [1.0]),
        ([1j], [1.0]),
    ],
)
def test_proxy_rejects_invalid_inputs(rates, exposure):
    with pytest.raises(ValueError):
        proxy_probability(np.asarray(rates), np.asarray(exposure))


@pytest.mark.parametrize(
    ("scores", "labels", "capacity", "objective"),
    [
        ([], [], 0, "cost"),
        ([0.1, 0.2], [0], 1, "cost"),
        ([np.nan], [0], 1, "cost"),
        ([np.inf], [0], 1, "cost"),
        ([-0.1], [0], 1, "cost"),
        ([1.1], [0], 1, "cost"),
        ([0.1], [2], 1, "cost"),
        ([0.1], [np.nan], 1, "cost"),
        ([0.1], ["1"], 1, "cost"),
        ([0.1], [1], True, "cost"),
        ([0.1], [1], -1, "cost"),
        ([0.1], [1], 0.5, "cost"),
        ([0.1], [1], 1, "accuracy"),
    ],
)
def test_select_rejects_invalid_inputs(scores, labels, capacity, objective):
    with pytest.raises(ValueError):
        select_policy(
            np.asarray(scores), np.asarray(labels), CostMatrix(0, 1, 10, 1), capacity, objective
        )


def test_no_positive_labels_leave_f1_unavailable_and_cost_defined():
    scores, labels = np.array([0.2, 0.5]), np.array([0, 0])
    costs = CostMatrix(0, 1, 10, 1)
    result = select_policy(scores, labels, costs, 2, "cost")
    assert (result.policy, result.total_cost) == (Policy("NONE"), 0)
    assert (result.f1, result.f1_reason) == (None, "NO_POSITIVES")
    with pytest.raises(ValueError, match="NO_POSITIVES"):
        select_policy(scores, labels, costs, 2, "f1")


@pytest.mark.parametrize("cost", [True, np.bool_(False), -1, 0.0, np.inf])
def test_costs_reject_boolean_negative_and_nonintegers(cost):
    with pytest.raises(ValueError):
        CostMatrix(0, 1, cost, 1)


def test_bayes_threshold_needs_positive_cost_differences():
    assert CostMatrix(1, 1, 10, 1).bayes_threshold is None
    assert CostMatrix(0, 1, 1, 1).bayes_threshold is None


@pytest.mark.parametrize(
    ("kind", "threshold"),
    [
        ("ALL", 0.0),
        ("NONE", 1.0),
        ("THRESHOLD", None),
        ("THRESHOLD", True),
        ("THRESHOLD", np.nan),
        ("THRESHOLD", 1.1),
        ("TOP_K", None),
    ],
)
def test_policy_rejects_inconsistent_threshold(kind, threshold):
    with pytest.raises(ValueError):
        Policy(kind, threshold)
