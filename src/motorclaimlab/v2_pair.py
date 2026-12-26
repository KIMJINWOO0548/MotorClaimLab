"""Compare two frozen synthetic studies on the same, already-reserved future holdout."""

import hashlib
import math

import numpy as np
import pandas as pd

from .decision import evaluate_policy, proxy_probability
from .explain import RECONSTRUCTION_TOLERANCE, build_reference, explain_point
from .monitoring import GATE, _draws, _performance_components
from .temporal import WindowSpec, resampling_blocks
from .v2_study import CONFIG_VERSION, _parse_config
from .v2_temporal import TemporalReplay

# Synthetic acceptance criteria. The approval binds this complete profile before scoring.
GATES = {
    "version": "v1",
    "min_rows": GATE["min_rows"],
    "min_exposure": GATE["min_exposure"],
    "min_class": GATE["min_class"],
    "min_blocks": 30,
    "draws": GATE["draws"],
    "relative_margin": 0.02,
    "max_calibration_gap": 0.05,
    "group": "Region",
    "group_min_rows": 100,
    "group_min_exposure": 20,
    "group_min_class": 5,
    "group_relative_margin": 0.10,
    "explanation_samples": 3,
    "max_reconstruction_error": RECONSTRUCTION_TOLERANCE,
}


def _common_terms(champion, candidate):
    decision = candidate.decision
    if (
        champion.track != candidate.track
        or champion.decision["schema_digest"] != decision["schema_digest"]
        or champion.decision["severity"] != decision["severity"]
        or champion.decision["capacity"] != decision["capacity"]
        or champion.decision["scenarios"][0] != decision["scenarios"][0]
        or champion.loss_threshold != candidate.loss_threshold
    ):
        raise ValueError("The two frozen studies require the same scoring contract")
    config = _parse_config(
        {
            "schema_version": CONFIG_VERSION,
            "track": "policy_proxy",
            "seed": decision["seed"],
            "capacity": decision["capacity"],
            "scenarios": decision["scenarios"],
        }
    )
    if not champion.costs == candidate.costs == config.scenarios[0].costs:
        raise ValueError("The compared policies must use the first frozen scenario")
    return config


def _side(study, frame, features, limit):
    scores = study.predict(features)
    metrics, losses, weights = _performance_components(study, frame, scores)
    if study.track == "temporal_frequency":
        probabilities = proxy_probability(scores, weights)
        labels = frame.ClaimNb.to_numpy() > 0
        residual = math.fsum(scores * weights) - math.fsum(frame.ClaimNb)
    else:
        probabilities = scores
        labels = frame.LossAmount.to_numpy() >= study.loss_threshold
        residual = math.fsum(scores) - metrics["positives"]
    policy = evaluate_policy(probabilities, labels, study.costs, study.policy, limit)
    metrics.update(
        calibration_gap=abs(residual) / math.fsum(weights),
        reviews=policy.review_count,
        max_reviews=limit,
    )
    return metrics, losses, weights


def _groups(frame, weights, baseline, challenger, loss_threshold):
    groups = []
    for region, ix in frame.groupby(GATES["group"], sort=True).indices.items():
        denominator = math.fsum(weights[ix])
        if loss_threshold is None:
            sample = {"exposure": denominator}
            enough = denominator >= GATES["group_min_exposure"]
        else:
            positives = int((frame.LossAmount.iloc[ix] >= loss_threshold).sum())
            sample = {"positives": positives, "negatives": len(ix) - positives}
            enough = min(sample.values()) >= GATES["group_min_class"]
        supported = enough and len(ix) >= GATES["group_min_rows"]
        before = math.fsum(baseline[ix]) / denominator if supported else None
        after = math.fsum(challenger[ix]) / denominator if supported else None
        groups.append(
            {
                "region": str(region),
                "rows": len(ix),
                **sample,
                "supported": supported,
                "champion": before,
                "candidate": after,
                "passed": supported and after <= before * (1 + GATES["group_relative_margin"]),
            }
        )
    return groups


def _explanation(candidate, frame, seed):
    # Fixed positions in canonical observation order, independent of labels and residuals.
    severity = candidate.track == "claim_severity"
    reference = build_reference(candidate.partitions["train"], seed, severity=severity)
    columns = list(candidate.snapshot.features)
    if not severity:
        columns.append("Exposure")
    positions = sorted({0, len(frame) // 2, len(frame) - 1})
    errors = []
    for pos in positions:
        point = explain_point(
            candidate.model, frame.iloc[[pos]][columns], reference.background, reference.weights
        )
        errors.append(point.reconstruction_error)
    return {"sample_size": len(errors), "max_error": max(errors)}


def _has_support(rows, blocks, before, after):
    return (
        rows >= GATES["min_rows"]
        and blocks >= GATES["min_blocks"]
        and before["supported"]
        and after["supported"]
    )


def paired_checks(result):
    """Use the same six rules when scoring and presenting paired measurements."""
    after = result["candidate"]
    support = _has_support(result["rows"], result["blocks"], result["champion"], after)
    explanation = result["explanation"]
    return {
        "support": support,
        "noninferiority": support and result["upper_95"] <= result["margin"],
        "capacity": after["reviews"] <= after["max_reviews"],
        "calibration": after["calibration_gap"] <= GATES["max_calibration_gap"],
        "groups": all(group["passed"] for group in result["groups"]),
        "explanation": (
            explanation["sample_size"] == GATES["explanation_samples"]
            and explanation["max_error"] <= GATES["max_reconstruction_error"]
        ),
    }


def compare_candidates(
    champion: TemporalReplay, candidate: TemporalReplay, frame: pd.DataFrame, window: WindowSpec
) -> dict:
    """Use the same ordered examples, denominator and calendar draw for both rules."""
    config = _common_terms(champion, candidate)
    target = "ClaimNb" if candidate.track == "temporal_frequency" else "LossAmount"
    required = ["observation_id", "group_id", "label_available_at", GATES["group"], target]
    if frame.empty or frame[required].isna().any().any() or not frame.observation_id.is_unique:
        raise ValueError("Expected mature, uniquely identified holdout observations")
    frame = frame.sort_values("observation_id").reset_index(drop=True)
    blocks = resampling_blocks(frame, window)
    features = frame.loc[:, list(candidate.snapshot.features)]
    limit = config.review_limit(len(frame))
    before, baseline, weights = _side(champion, frame, features, limit)
    after, challenger, _ = _side(candidate, frame, features, limit)
    margin = before["value"] * GATES["relative_margin"]
    support = _has_support(len(frame), len(blocks), before, after)
    seed = int.from_bytes(
        hashlib.sha256(f"{GATES['version']}:{config.seed}:paired-holdout".encode()).digest()[:4],
        "big",
    )
    lower = upper = None
    if support:
        # Difference first. Taking separate bootstrap samples would discard the pairing.
        draws = _draws(blocks, challenger - baseline, weights, np.random.default_rng(seed))
        lower, upper = map(float, np.quantile(draws, [0.025, 0.975]))
    groups = _groups(frame, weights, baseline, challenger, candidate.loss_threshold)
    explanation = _explanation(candidate, frame, config.seed)
    frequency = candidate.track == "temporal_frequency"
    result = {
        "metric": "mean_poisson_deviance" if frequency else "cost_per_1000",
        "unit": "per_exposure_year" if frequency else config.scenarios[0].cost_unit,
        "rows": len(frame),
        "capacity": config.capacity,
        "champion": before,
        "candidate": after,
        "delta": after["value"] - before["value"],
        "lower_95": lower,
        "upper_95": upper,
        "margin": margin,
        "blocks": len(blocks),
        "draws": GATES["draws"] if support else 0,
        "seed": seed,
        "groups": groups,
        "explanation": explanation,
    }
    checks = paired_checks(result)
    return {**result, "checks": checks, "eligible": all(checks.values())}
