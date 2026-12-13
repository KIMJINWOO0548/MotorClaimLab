"""Synthetic time-ordered studies with a separate, replayable monitoring reference."""

import hashlib
import math
import re
import sys
import time
import warnings
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from os.path import abspath
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from threadpoolctl import threadpool_limits

from .data import CATEGORICAL, COLUMNS, sha256_file
from .decision import CostMatrix, Policy, evaluate_policy
from .experiment import _git_commit, _study_environment, code_fingerprint
from .models import CATEGORICAL as MODEL_CATEGORICAL
from .models import COVARIATES, NUMERIC, fit_models
from .monitoring import reference_buckets
from .saved_contract import MODELS, SELECTION_METRIC, load_saved
from .temporal import (
    TRACKS,
    TemporalSnapshot,
    WindowPlan,
    chronological_split,
    load_temporal,
    resampling_blocks,
)
from .v2_bundle import (
    canonical_bytes,
    digest,
    load_bundle,
    publish_manifest,
    write_bytes,
    write_json,
)
from .v2_report import render_study
from .v2_study import (
    ARTIFACTS,
    DEFAULT_POLICY,
    _cost_vector,
    _integer,
    _locked_options,
    _lockfile,
    _occurrence,
    _parse_config,
    _policy_options,
    _read_config,
    _score,
)

KIND = "temporal-study-v2"
SEVERITY_MODEL = "severity_logit"


def _settings(raw: dict):
    config = raw.copy()
    track = config.get("track")
    if track not in TRACKS:
        raise ValueError("Invalid temporal study track")
    windows = WindowPlan.from_dict(config.pop("windows", None))
    severity = None
    if track == "claim_severity":
        severity = config.pop("severity", None)
        if (
            not isinstance(severity, dict)
            or severity.keys()
            != {
                "loss_threshold",
                "currency",
                "value_date",
                "maturity_days",
                "settlement",
                "duplicate_rule",
                "min_cost_delta",
            }
            or not _integer(severity["loss_threshold"], 1, 2**53 - 1)
            or not _integer(severity["maturity_days"], 1, 36500)
            or not isinstance(severity["currency"], str)
            or not re.fullmatch(r"[A-Z]{3}", severity["currency"])
            or not isinstance(severity["value_date"], str)
            or date.fromisoformat(severity["value_date"]).isoformat() != severity["value_date"]
            or severity["settlement"] != "paid_plus_outstanding_minus_recoveries"
            or severity["duplicate_rule"] != "reject"
            or type(severity["min_cost_delta"]) not in (int, float)
            or not 0 < severity["min_cost_delta"] <= 2**53 - 1
        ):
            raise ValueError("Invalid synthetic severity terms")
    config["track"] = "policy_proxy"
    return _parse_config(config), windows, severity


def validate_maturity(frame, severity):
    delay = timedelta(days=severity["maturity_days"])
    if not (
        (frame.outcome_start == frame.score_at) & (frame.outcome_end == frame.score_at + delay)
    ).all():
        raise ValueError("Severity outcome must run from scoring to the configured maturity date")


def fit_severity(train, features, loss_threshold, seed):
    """Fit fixed L2 logistic regression on declared intake covariates only."""
    if tuple(features) != tuple(COVARIATES) or train.LossAmount.isna().any():
        raise ValueError("Severity fit needs mature labels and the approved intake features")
    model = Pipeline(
        [
            (
                "preprocess",
                ColumnTransformer(
                    [
                        ("categorical", OneHotEncoder(handle_unknown="ignore"), MODEL_CATEGORICAL),
                        ("numeric", StandardScaler(), NUMERIC),
                    ]
                ),
            ),
            ("model", LogisticRegression(C=1.0, max_iter=300, random_state=seed, tol=1e-6)),
        ]
    )
    with threadpool_limits(limits=2), warnings.catch_warnings():
        warnings.simplefilter("error", ConvergenceWarning)
        return model.fit(
            train.loc[:, list(features)], (train.LossAmount >= loss_threshold).astype(int)
        )


def _evaluate(frame, models, severity):
    if severity is None:
        return _score(frame.loc[:, list(COLUMNS)], models)
    labels = (frame.LossAmount.to_numpy() >= severity["loss_threshold"]).astype(np.int8)
    scores = models[SEVERITY_MODEL].predict_proba(frame)[:, 1]
    metrics = {"rows": len(frame), "occurrence": _occurrence(labels, scores)}
    return labels, {SEVERITY_MODEL: scores}, {SEVERITY_MODEL: metrics}


def _interval(differences, weights, blocks, *, seed, draws, scale, unit, structural_zero):
    """Paired block bootstrap of differences in cost rates, conditional on frozen rules."""
    result = {
        "baseline_strategy": "fixed_0_5",
        "unit": unit,
        "confidence_level": 0.95,
        "point": math.fsum(differences) / math.fsum(weights) * scale,
        "ci_lower": None,
        "ci_upper": None,
        "seed": seed,
        "requested_draws": draws,
        "valid_draws": 0,
        "reason": None,
        "calendar_blocks": len(blocks),
    }
    if structural_zero:
        result.update(ci_lower=0.0, ci_upper=0.0, reason="STRUCTURAL_ZERO")
    elif len(blocks) < 30 or draws < 190:
        result["reason"] = "INSUFFICIENT_SUPPORT" if blocks else "GROUP_CROSSES_BLOCKS"
    else:
        costs = np.array([math.fsum(differences[ix]) for ix in blocks])
        support = np.array([math.fsum(weights[ix]) for ix in blocks])
        rng = np.random.default_rng(seed)
        estimates = []
        for _ in range(draws):
            draw = rng.integers(0, len(blocks), len(blocks))
            estimates.append(costs[draw].sum() / support[draw].sum() * scale)
        result["valid_draws"] = len(estimates)
        if min(estimates) == max(estimates):
            result["reason"] = "DEGENERATE_DRAWS"
        else:
            result["ci_lower"], result["ci_upper"] = map(
                float, np.percentile(estimates, [2.5, 97.5])
            )
    return result


def _compare(partition, frame, labels, scores, config, windows, *, locked=None):
    limit = config.review_limit(len(frame))
    frequency = "Exposure" in frame
    weights = frame.Exposure.to_numpy() if frequency else np.ones(len(frame))
    unit = "cost_per_100_exposure_years" if frequency else "cost_per_1000_claims"
    scale = 100 if frequency else 1000
    blocks = resampling_blocks(frame, windows.test) if partition == "test" else ()
    seed = int.from_bytes(
        hashlib.sha256(f"v1:{config.seed}:temporal-cost-bootstrap".encode()).digest()[:4], "big"
    )
    rows = []
    for model, values in scores.items():
        for scenario in config.scenarios:
            costs = scenario.costs
            options = (
                _policy_options(values, labels, costs, limit)
                if locked is None
                else locked[model, scenario.id]
            )
            baseline = _cost_vector(DEFAULT_POLICY, values, labels, costs)
            for strategy, policy, reason in options:
                evaluation = (
                    evaluate_policy(values, labels, costs, policy, limit) if policy else None
                )
                interval = None
                if policy and partition == "test":
                    interval = _interval(
                        _cost_vector(policy, values, labels, costs) - baseline,
                        weights,
                        blocks,
                        seed=seed,
                        draws=config.bootstrap_draws,
                        scale=scale,
                        unit=unit,
                        structural_zero=policy == DEFAULT_POLICY
                        or (costs.tn == costs.fp and costs.fn == costs.tp),
                    )
                rows.append(
                    {
                        "partition": partition,
                        "model": model,
                        "scenario": scenario.id,
                        "strategy": strategy,
                        "policy": asdict(policy) if policy else None,
                        "evaluation": asdict(evaluation) if evaluation else None,
                        "max_reviews": limit,
                        "reason": reason,
                        unit: evaluation.total_cost / math.fsum(weights) * scale
                        if evaluation
                        else None,
                        "cost_difference_interval": interval,
                    }
                )
    return rows


def _membership(part):
    return {
        "rows": len(part),
        "membership_sha256": digest(part.observation_id.tolist()),
        "group_sha256": digest(sorted(set(part.group_id))),
    }


def _decision_input(part):
    ordered = part.sort_index(axis=1).to_csv(index=False, lineterminator="\n", float_format="%.17g")
    return {**_membership(part), "input_sha256": hashlib.sha256(ordered.encode()).hexdigest()}


def _prepare(snapshot, raw):
    config, windows, severity = _settings(raw)
    if snapshot.track != raw["track"]:
        raise ValueError("Temporal source and study tracks differ")
    if severity:
        validate_maturity(snapshot.frame, severity)
    parts = chronological_split(snapshot, windows)
    train, val = parts["train"], parts["validation"]
    if severity:
        fitted = fit_severity(train, snapshot.features, severity["loss_threshold"], config.seed)
        models = {SEVERITY_MODEL: fitted}
    else:
        models = fit_models(train.loc[:, list(COLUMNS)], seed=config.seed)
    labels, scores, metrics = _evaluate(val, models, severity)
    selected = (
        SEVERITY_MODEL
        if severity
        else min(MODELS, key=lambda name: metrics[name]["mean_poisson_deviance"])
    )
    rows = _compare("validation", val, labels, scores, config, windows)
    decision = {
        "version": 1,
        "track": snapshot.track,
        "seed": config.seed,
        "selection_split": "validation",
        "split_method": "calendar_utc_half_open",
        "selection_metric": "fixed_logistic" if severity else SELECTION_METRIC,
        "selected_model": selected,
        "capacity": config.capacity,
        "scenarios": [s.to_dict() for s in config.scenarios],
        "severity": severity,
        "windows": windows.to_dict(),
        "schema_digest": snapshot.schema_digest,
        "features": list(snapshot.features),
        "train": _decision_input(train),
        "validation": _decision_input(val),
        "metrics": metrics,
        "policies": rows,
    }
    return config, windows, severity, parts, models, decision


def _predict(model, frame, severity):
    return model.predict_proba(frame)[:, 1] if severity else model.predict(frame)


def _reference(snapshot, parts, decision, models, config, windows):
    train, base = parts["train"], parts["performance_reference"]
    name = decision["selected_model"]
    severity = decision["severity"]
    train_scores = _predict(models[name], train, severity)
    buckets = {
        k: reference_buckets(train[k], categorical=k in CATEGORICAL) for k in snapshot.features
    }
    buckets["score"] = reference_buckets(train_scores, categorical=False)
    labels, scores, metrics = _evaluate(base, models, severity)
    comparisons = _compare(
        "performance_reference",
        base,
        labels,
        scores,
        config,
        windows,
        locked=_locked_options(decision["policies"]),
    )
    reference = {
        "schema_version": 1,
        "track": snapshot.track,
        "decision_digest": digest(decision),
        "selected_model": name,
        "schema_digest": snapshot.schema_digest,
        "score_version": "severity_probability_v1" if severity else "annual_frequency_v1",
        "target_version": "loss_ge_threshold_v1" if severity else "claim_frequency_v1",
        "train": {**_membership(train), "buckets": buckets},
        "performance_reference": {
            **_membership(base),
            "metrics": metrics[name],
            "policies": [r for r in comparisons if r["model"] == name],
            "calendar_blocks": len(resampling_blocks(base, windows.performance_reference)),
        },
    }
    return reference, metrics, comparisons


def _unchanged(snapshot, path, code_sha):
    if code_fingerprint() != code_sha:
        raise ValueError("Code bytes changed during temporal study")
    if (
        sha256_file(path) != snapshot.sha256
        or sha256_file(snapshot.data_path) != snapshot.data_sha256
    ):
        raise ValueError("Temporal source bytes changed after acquisition")


def run_temporal_study(
    input_path: Path, config_path: Path, output_dir: Path, *, expected_config_sha256=None
):
    """Freeze validation policies before scoring the reference or test windows."""
    results, _ = _execute_study(
        input_path, config_path, output_dir, expected_config_sha256=expected_config_sha256
    )
    return results


def _execute_study(
    input_path,
    config_path,
    output_dir,
    *,
    expected_config_sha256=None,
    expected_source_sha256=None,
    before_test=None,
):
    """Keep the fitted candidate in memory for the paired comparison only."""
    input_path, config_path, output_dir = map(Path, (input_path, config_path, output_dir))
    raw, config_sha = _read_config(config_path)
    if expected_config_sha256 is not None and config_sha != expected_config_sha256:
        raise ValueError("Temporal config changed since dispatch")
    absolute = Path(abspath(output_dir))
    if absolute.resolve() != absolute:
        raise ValueError("Temporal output cannot be redirected")
    absolute.mkdir(parents=True, exist_ok=False)
    start = time.perf_counter()
    execution = {
        "started_at_utc": datetime.now(UTC).isoformat(),
        "working_directory": str(Path.cwd()),
        "command": [
            sys.executable,
            "-m",
            "motorclaimlab",
            "study-v2",
            "--input",
            str(input_path),
            "--config",
            str(config_path),
            "--output",
            str(output_dir),
        ],
    }
    try:
        code_sha, lock_sha = code_fingerprint(), _lockfile()
        snapshot = load_temporal(input_path, require_mature=True)
        if expected_source_sha256 is not None and snapshot.sha256 != expected_source_sha256:
            raise ValueError("Unauthorized temporal source")
        with threadpool_limits(limits=2):
            config, windows, severity, parts, models, decision = _prepare(snapshot, raw)
            decision_digest = digest(decision)
            lock = canonical_bytes(
                {
                    "decision": decision,
                    "decision_digest": decision_digest,
                    "locked_at_utc": datetime.now(UTC).isoformat(),
                }
            )
            lock_path = output_dir / "policy-selection.json"
            write_bytes(lock_path, lock)
            reference, ref_metrics, ref_rows = _reference(
                snapshot, parts, decision, models, config, windows
            )
            if before_test is not None:
                _unchanged(snapshot, input_path, code_sha)
                if lock_path.read_bytes() != lock or sha256_file(config_path) != config_sha:
                    raise ValueError("Candidate decision or config changed before evaluation")
                before_test(decision_digest)
            labels, scores, test_metrics = _evaluate(parts["test"], models, severity)
            rows = _compare(
                "test",
                parts["test"],
                labels,
                scores,
                config,
                windows,
                locked=_locked_options(decision["policies"]),
            )
        splits = {key: _membership(frame) for key, frame in parts.items()}
        before = int((snapshot.frame.score_at < windows.train.start).sum())
        after = int((snapshot.frame.score_at >= windows.test.end).sum())
        excluded = len(snapshot.frame) - sum(len(frame) for frame in parts.values())
        provenance = {
            "source_sha256": snapshot.sha256,
            "config_sha256": config_sha,
            "code_sha256": code_sha,
            "lockfile_sha256": lock_sha,
        }
        results = {
            "schema_version": 1,
            "kind": KIND,
            "track": snapshot.track,
            "decision_digest": decision_digest,
            "selected_model": decision["selected_model"],
            "scenarios": decision["scenarios"],
            "metrics": {
                "validation": decision["metrics"],
                "performance_reference": ref_metrics,
                "test": test_metrics,
            },
            "comparisons": decision["policies"] + ref_rows + rows,
            "splits": splits,
            "config": raw,
            "reference_digest": digest(reference),
            "audit": {
                **snapshot.audit,
                "excluded": {
                    "before": before,
                    "after": after,
                    "between_windows": excluded - before - after,
                },
            },
            "provenance": {
                **provenance,
                "data_sha256": snapshot.data_sha256,
                "git_commit": _git_commit(),
                "snapshot_as_of": snapshot.snapshot_as_of.isoformat(),
            },
            "limitations": [
                "합성 시간순 자료의 모의 비용과 성능입니다. 실제 조사 효과는 측정하지 않습니다."
            ],
        }
        intended = {
            "policy-selection.json": lock,
            "reference.json": write_json(output_dir / "reference.json", reference),
            "decision-results.json": write_json(output_dir / "decision-results.json", results),
            **render_study(results, output_dir),
        }
        environment = {
            **_study_environment(),
            "thread_limit": 2,
            "lockfile_status": "CAPTURED" if lock_sha else "UNAVAILABLE",
        }
        _unchanged(snapshot, input_path, code_sha)
        if lock_path.read_bytes() != lock or sha256_file(config_path) != config_sha:
            raise ValueError("Temporal selection or settings changed after locking")
        intended["execution.json"] = write_json(
            output_dir / "execution.json",
            {
                **execution,
                "state": "COMPLETE",
                "exit_code": 0,
                "finished_at_utc": datetime.now(UTC).isoformat(),
                "elapsed_seconds": time.perf_counter() - start,
            },
        )
        publish_manifest(
            output_dir,
            {
                **provenance,
                "environment": environment,
                "splits": splits,
                "decision_digest": decision_digest,
            },
            (*ARTIFACTS, "reference.json"),
            kind=KIND,
            intended=intended,
        )
        replay = None
        if before_test is not None:
            replay = _as_replay(
                snapshot,
                parts,
                windows,
                models,
                config,
                decision,
                decision_digest,
                sha256_file(output_dir / "manifest.json"),
                load_saved(lock)["locked_at_utc"],
            )
        return results, replay
    except Exception as error:
        path = output_dir / "execution.json"
        write_json(
            output_dir / "failure.json" if path.exists() else path,
            {
                **execution,
                "state": "FAILED",
                "exit_code": 1,
                "error_type": type(error).__name__,
                "finished_at_utc": datetime.now(UTC).isoformat(),
                "elapsed_seconds": time.perf_counter() - start,
            },
        )
        raise


@dataclass(frozen=True)
class TemporalReplay:
    snapshot: TemporalSnapshot
    partitions: dict[str, pd.DataFrame]
    windows: WindowPlan
    model: object
    policy: Policy
    costs: CostMatrix
    decision: dict
    decision_digest: str
    study_digest: str
    locked_at_utc: str
    loss_threshold: int | None
    min_cost_delta: float | None

    @property
    def track(self):
        return self.snapshot.track

    def predict(self, frame):
        return _predict(self.model, frame, self.decision["severity"])


def replay_temporal_study(
    study_dir: Path, *, input_path: Path | None = None, expected_manifest_digest=None
) -> TemporalReplay:
    """Regenerate and compare the locked validation decision and pre-test reference only."""
    bundle = load_bundle(study_dir, KIND)
    if expected_manifest_digest is not None and bundle.manifest_digest != expected_manifest_digest:
        raise ValueError("Temporal reference no longer matches the approval")
    metadata = bundle.manifest["metadata"]
    selection = load_saved(bundle.artifacts["policy-selection.json"])
    results = load_saved(bundle.artifacts["decision-results.json"])
    execution = load_saved(bundle.artifacts["execution.json"])
    if input_path is None:
        command = execution.get("command")
        if (
            not isinstance(command, list)
            or len(command) != 10
            or command[4] != "--input"
            or not isinstance(command[5], str)
            or not isinstance(execution.get("working_directory"), str)
        ):
            raise ValueError("Invalid recorded temporal source path")
        input_path = Path(execution["working_directory"]) / command[5]
    if metadata["code_sha256"] != code_fingerprint() or metadata["lockfile_sha256"] != _lockfile():
        raise ValueError("Temporal study code or dependency digest mismatch")
    snapshot = load_temporal(input_path, require_mature=True)
    if snapshot.sha256 != metadata["source_sha256"]:
        raise ValueError("Temporal source digest mismatch")
    with threadpool_limits(limits=2):
        config, windows, severity, parts, models, decision = _prepare(snapshot, results["config"])
        if digest(decision) != metadata["decision_digest"]:
            raise ValueError("Temporal validation decision replay mismatch")
        reference, _, _ = _reference(snapshot, parts, decision, models, config, windows)
    if digest(reference) != results["reference_digest"]:
        raise ValueError("Temporal reference replay mismatch")
    if {key: _membership(frame) for key, frame in parts.items()} != metadata["splits"]:
        raise ValueError("Temporal split membership mismatch")
    _unchanged(snapshot, input_path, metadata["code_sha256"])
    return _as_replay(
        snapshot,
        parts,
        windows,
        models,
        config,
        decision,
        metadata["decision_digest"],
        bundle.manifest_digest,
        selection["locked_at_utc"],
    )


def _as_replay(
    snapshot, parts, windows, models, config, decision, decision_digest, study_digest, locked_at
):
    severity = decision["severity"]
    selected = decision["selected_model"]
    scenario = config.scenarios[0]
    policy = next(
        Policy(**r["policy"])
        for r in decision["policies"]
        if r["model"] == selected
        and r["strategy"] == "cost_optimal"
        and r["scenario"] == scenario.id
    )
    return TemporalReplay(
        snapshot,
        parts,
        windows,
        models[selected],
        policy,
        scenario.costs,
        decision,
        decision_digest,
        study_digest,
        locked_at,
        severity["loss_threshold"] if severity else None,
        severity["min_cost_delta"] if severity else None,
    )
