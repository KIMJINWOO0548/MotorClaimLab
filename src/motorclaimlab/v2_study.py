"""Select and seal policy-proxy decisions before scoring held-out contracts."""

import hashlib
import math
import sys
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from os.path import abspath
from pathlib import Path

import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score
from threadpoolctl import threadpool_limits

from .data import COLUMNS, NUMERIC, load_source_snapshot, split_frame
from .decision import CostMatrix, Policy, evaluate_policy, proxy_probability, select_policy
from .evaluation import BOOTSTRAP_MIN_VALID_DRAWS, evaluate_predictions
from .experiment import (
    _git_commit,
    _require_unchanged_source,
    _source_metadata,
    _study_environment,
    code_fingerprint,
)
from .models import fit_models
from .saved_contract import MODELS, SELECTION_METRIC, load_saved, sha256
from .v2_bundle import canonical_bytes, digest, publish_manifest, write_bytes, write_json
from .v2_report import LIMITATION, render_study

CONFIG_VERSION = "motorclaimlab.study-config.v1"
MAX_CONFIG_BYTES = 1024 * 1024
MAX_SCENARIOS = 32
ARTIFACTS = (
    "policy-selection.json",
    "decision-results.json",
    "execution.json",
    "report.md",
    "report.html",
)
DEFAULT_POLICY = Policy("THRESHOLD", 0.5)


@dataclass(frozen=True)
class Scenario:
    id: str
    cost_unit: str
    costs: CostMatrix

    def to_dict(self) -> dict:
        return {"id": self.id, "cost_unit": self.cost_unit, **asdict(self.costs)}


@dataclass(frozen=True)
class StudyConfig:
    seed: int
    scenarios: tuple[Scenario, ...]
    capacity: dict | None
    bootstrap_draws: int

    def review_limit(self, rows: int) -> int:
        if self.capacity is None:
            return rows
        if "max_reviews" in self.capacity:
            return min(rows, self.capacity["max_reviews"])
        return rows * self.capacity["max_review_rate_bps"] // 10_000


def _integer(value, minimum: int, maximum: int) -> bool:
    return type(value) is int and minimum <= value <= maximum


def _label(value) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= 80
        and bool(value.strip())
        and value.isprintable()
    )


def _read_config(path: Path) -> tuple[dict, str]:
    with path.open("rb") as stream:
        content = stream.read(MAX_CONFIG_BYTES + 1)
    if len(content) > MAX_CONFIG_BYTES:
        raise ValueError("v2 config exceeds the size limit")
    return load_saved(content), sha256(content)


def _parse_config(config: dict) -> StudyConfig:
    required = {"schema_version", "track", "seed", "scenarios", "capacity"}
    if not required <= config.keys() or config.keys() - required - {"bootstrap_draws"}:
        raise ValueError("Invalid v2 config fields")
    if config["schema_version"] != CONFIG_VERSION or config["track"] != "policy_proxy":
        raise ValueError("Unsupported v2 study configuration or track")
    seed, draws = config["seed"], config.get("bootstrap_draws", 200)
    if not _integer(seed, 0, 2**32 - 1) or not _integer(draws, 1, 2_000):
        raise ValueError("Invalid v2 seed or bootstrap draw count")
    capacity = config["capacity"]
    if capacity is not None:
        valid = isinstance(capacity, dict) and (
            (capacity.keys() == {"max_reviews"} and _integer(capacity["max_reviews"], 0, 1_000_000))
            or (
                capacity.keys() == {"max_review_rate_bps"}
                and _integer(capacity["max_review_rate_bps"], 0, 10_000)
            )
        )
        if not valid:
            raise ValueError("Invalid v2 review capacity")
    scenarios = config["scenarios"]
    if not isinstance(scenarios, list) or not 1 <= len(scenarios) <= MAX_SCENARIOS:
        raise ValueError("Invalid v2 cost scenario count")
    parsed = []
    names = set()
    for row in scenarios:
        keys = ("tn", "fp", "fn", "tp")
        if (
            not isinstance(row, dict)
            or row.keys() != {"id", "cost_unit", *keys}
            or not _label(row["id"])
            or not _label(row["cost_unit"])
            or not all(_integer(row[name], 0, 2**53 - 1) for name in keys)
        ):
            raise ValueError("Invalid v2 cost scenario")
        if row["id"] in names:
            raise ValueError("Duplicate v2 cost scenario ID")
        names.add(row["id"])
        parsed.append(Scenario(row["id"], row["cost_unit"], CostMatrix(*(row[k] for k in keys))))
    return StudyConfig(seed, tuple(parsed), capacity, draws)


def _split_identity(frame) -> dict:
    ids = "\n".join(str(int(policy_id)) for policy_id in frame["IDpol"])
    return {"rows": len(frame), "membership_sha256": sha256(ids.encode("ascii"))}


def _decision_input(frame) -> dict:
    floats = [name for name in NUMERIC if name not in {"IDpol", "ClaimNb"}]
    canonical = frame.loc[:, list(COLUMNS)].astype(dict.fromkeys(floats, "float64"))
    canonical[floats] += 0.0
    ordered_csv = canonical.to_csv(index=False, lineterminator="\n", float_format="%.17g")
    return {**_split_identity(frame), "input_sha256": sha256(ordered_csv.encode("utf-8"))}


def _occurrence(labels, scores) -> dict:
    positives = int(labels.sum())
    indices = np.minimum((scores * 10).astype(int), 9)
    counts = np.bincount(indices, minlength=10)
    predicted = np.bincount(indices, weights=scores, minlength=10)
    observed = np.bincount(indices, weights=labels, minlength=10)
    both_classes = 0 < positives < len(labels)
    return {
        "positives": positives,
        "roc_auc": float(roc_auc_score(labels, scores)) if both_classes else None,
        "roc_auc_reason": None if both_classes else "SINGLE_CLASS",
        "average_precision": float(average_precision_score(labels, scores)) if positives else None,
        "average_precision_reason": None if positives else "NO_POSITIVES",
        "brier": float(np.mean(np.square(scores - labels))),
        "calibration": [
            {
                "lower": i / 10,
                "upper": (i + 1) / 10,
                "rows": int(n),
                "observed_rate": float(observed[i] / n) if n else None,
                "mean_score": float(predicted[i] / n) if n else None,
            }
            for i, n in enumerate(counts)
        ],
    }


def _score(frame, models) -> tuple[np.ndarray, dict, dict]:
    labels = (frame["ClaimNb"].to_numpy() >= 1).astype(np.int8)
    exposure = frame["Exposure"].to_numpy(dtype=float)
    scores, metrics = {}, {}
    for name in MODELS:
        rates = models[name].predict(frame)
        scores[name] = proxy_probability(rates, exposure)
        metrics[name] = {
            **evaluate_predictions(frame, rates),
            "occurrence": _occurrence(labels, scores[name]),
        }
    return labels, scores, metrics


def _policy_options(scores, labels, costs: CostMatrix, limit: int):
    theoretical = costs.bayes_threshold
    f1 = select_policy(scores, labels, costs, limit, "f1").policy if labels.any() else None
    return (
        ("fixed_0_5", DEFAULT_POLICY, None),
        (
            "theoretical",
            Policy("THRESHOLD", theoretical) if theoretical is not None else None,
            None if theoretical is not None else "NONPOSITIVE_COST_INCREMENT",
        ),
        ("cost_optimal", select_policy(scores, labels, costs, limit, "cost").policy, None),
        ("f1_optimal", f1, None if f1 else "NO_POSITIVES"),
        ("all", Policy("ALL"), None),
        ("none", Policy("NONE"), None),
    )


def _per_100(total_cost: float, exposure: float) -> float | None:
    value = float(total_cost) / exposure * 100
    return value if math.isfinite(value) else None


def _cost_vector(policy: Policy, scores, labels, costs: CostMatrix) -> np.ndarray:
    if policy.kind == "THRESHOLD":
        review = scores >= policy.threshold
    else:
        review = policy.kind == "ALL"
    return np.where(
        labels, np.where(review, costs.tp, costs.fn), np.where(review, costs.fp, costs.tn)
    )


def _cost_interval(differences, exposure, point, seed, draws, *, structural_zero) -> dict:
    interval = {
        "baseline_strategy": "fixed_0_5",
        "unit": "cost_per_100_exposure_years",
        "confidence_level": 0.95,
        "point": point,
        "ci_lower": None,
        "ci_upper": None,
        "seed": seed,
        "requested_draws": draws,
        "valid_draws": 0,
        "reason": None,
    }
    if point is None:
        interval["reason"] = "NONFINITE_COST_RATE"
    elif structural_zero:
        interval.update(ci_lower=0.0, ci_upper=0.0, reason="STRUCTURAL_ZERO")
    elif len(differences) < 2 or draws < BOOTSTRAP_MIN_VALID_DRAWS:
        interval["reason"] = "INSUFFICIENT_SUPPORT"
    elif not np.any(differences):
        interval["reason"] = "DEGENERATE_DRAWS"
    else:
        rng = np.random.Generator(np.random.PCG64(seed))
        values = []
        for _ in range(draws):
            index = rng.integers(0, len(differences), len(differences))
            delta = _per_100(np.sum(differences[index], dtype=float), float(exposure[index].sum()))
            if delta is not None:
                values.append(delta)
        interval["valid_draws"] = len(values)
        if len(values) != draws:
            interval["reason"] = "NONFINITE_DRAWS"
        elif min(values) == max(values):
            interval["reason"] = "DEGENERATE_DRAWS"
        else:
            interval["ci_lower"], interval["ci_upper"] = map(
                float, np.percentile(values, [2.5, 97.5])
            )
    return interval


def _comparison_rows(partition, labels, scores, exposure, config, *, selection=None):
    limit = config.review_limit(len(labels))
    years = math.fsum(exposure)
    seed = int.from_bytes(
        hashlib.sha256(f"v1:{config.seed}:cost-bootstrap".encode()).digest()[:4], "big"
    )
    rows = []
    for model in MODELS:
        for scenario in config.scenarios:
            costs = scenario.costs
            if selection is None:
                options = _policy_options(scores[model], labels, costs, limit)
            else:
                options = selection[model, scenario.id]
                baseline = _cost_vector(DEFAULT_POLICY, scores[model], labels, costs)
                base_total = evaluate_policy(
                    scores[model], labels, costs, DEFAULT_POLICY, limit
                ).total_cost
            for strategy, policy, reason in options:
                row = {
                    "partition": partition,
                    "model": model,
                    "scenario": scenario.id,
                    "strategy": strategy,
                    "policy": asdict(policy) if policy else None,
                    "evaluation": None,
                    "reason": reason,
                    "max_reviews": limit,
                    "cost_per_100_exposure_years": None,
                    "cost_difference_interval": None,
                }
                if policy is not None:
                    evaluation = evaluate_policy(scores[model], labels, costs, policy, limit)
                    row["evaluation"] = asdict(evaluation)
                    row["cost_per_100_exposure_years"] = _per_100(evaluation.total_cost, years)
                    if selection is not None:
                        differences = _cost_vector(policy, scores[model], labels, costs) - baseline
                        point = _per_100(evaluation.total_cost - base_total, years)
                        row["cost_difference_interval"] = _cost_interval(
                            differences,
                            exposure,
                            point,
                            seed,
                            config.bootstrap_draws,
                            structural_zero=policy == DEFAULT_POLICY
                            or (costs.tn == costs.fp and costs.fn == costs.tp),
                        )
                rows.append(row)
    return rows


def _locked_options(rows) -> dict:
    options = {}
    for row in rows:
        policy = Policy(**row["policy"]) if row["policy"] is not None else None
        options.setdefault((row["model"], row["scenario"]), []).append(
            (row["strategy"], policy, row["reason"]),
        )
    return options


def _lockfile() -> str | None:
    lockfile = Path(__file__).resolve().parents[2] / "requirements-dev.lock"
    return sha256(lockfile.read_bytes()) if lockfile.is_file() else None


def run_study(input_path: Path, config_path: Path, output_dir: Path) -> dict:
    """Run an opt-in policy proxy study and publish the completed aggregate bundle."""
    input_path, config_path, output_dir = map(Path, (input_path, config_path, output_dir))
    raw_config, config_sha = _read_config(config_path)
    if raw_config.get("track") in ("temporal_frequency", "claim_severity"):
        from .v2_temporal import run_temporal_study

        return run_temporal_study(
            input_path, config_path, output_dir, expected_config_sha256=config_sha
        )
    config = _parse_config(raw_config)
    absolute_output = Path(abspath(output_dir))
    if absolute_output.resolve() != absolute_output:
        raise ValueError("Invalid v2 output path with a redirected component")
    absolute_output.mkdir(parents=True, exist_ok=False)
    started = datetime.now(UTC).isoformat()
    start_ticks = time.perf_counter()
    execution = {
        "started_at_utc": started,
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
    execution_path = output_dir / "execution.json"
    try:
        source_signature = _source_metadata(input_path)
        frame, source_fingerprints = load_source_snapshot(input_path, csv_categories_as_text=True)
        _require_unchanged_source(input_path, source_signature)
        partitions = split_frame(frame, seed=config.seed)
        if any(part.empty for part in partitions.values()):
            raise ValueError("v2 hash split requires nonempty train, validation and test")
        code_sha = code_fingerprint()
        lock_sha = _lockfile()
        environment = {
            **_study_environment(),
            "thread_limit": 2,
            "lockfile_status": "CAPTURED" if lock_sha else "UNAVAILABLE",
        }
        scenarios = [scenario.to_dict() for scenario in config.scenarios]
        train, validation, test = (partitions[name] for name in ("train", "validation", "test"))
        with threadpool_limits(limits=2):
            models = fit_models(train, seed=config.seed)
            val_labels, val_scores, val_metrics = _score(validation, models)
            selected = min(MODELS, key=lambda name: val_metrics[name]["mean_poisson_deviance"])
            val_rows = _comparison_rows(
                "validation",
                val_labels,
                val_scores,
                validation["Exposure"].to_numpy(),
                config,
            )
            decision = {
                "version": 1,
                "track": "policy_proxy",
                "seed": config.seed,
                "split_method": "sha256-policy-id-60-20-20",
                "selection_split": "validation",
                "selection_metric": SELECTION_METRIC,
                "selected_model": selected,
                "capacity": config.capacity,
                "scenarios": scenarios,
                "train": _decision_input(train),
                "validation": _decision_input(validation),
                "metrics": val_metrics,
                "policies": val_rows,
            }
            decision_digest = digest(decision)
            selection_bytes = canonical_bytes(
                {
                    "decision_digest": decision_digest,
                    "decision": decision,
                    "locked_at_utc": datetime.now(UTC).isoformat(),
                }
            )
            selection_path = output_dir / "policy-selection.json"
            write_bytes(selection_path, selection_bytes)
            test_labels, test_scores, test_metrics = _score(test, models)
        test_rows = _comparison_rows(
            "test",
            test_labels,
            test_scores,
            test["Exposure"].to_numpy(),
            config,
            selection=_locked_options(val_rows),
        )
        _require_unchanged_source(input_path, source_signature)
        if code_fingerprint() != code_sha:
            raise ValueError("Code bytes changed during the v2 study")
        with selection_path.open("rb") as stream:
            if stream.read(len(selection_bytes) + 1) != selection_bytes:
                raise ValueError("v2 policy selection changed after locking")
        splits = {name: _split_identity(part) for name, part in partitions.items()}
        provenance = {
            **source_fingerprints,
            "code_sha256": code_sha,
            "config_sha256": config_sha,
            "lockfile_sha256": lock_sha,
            "git_commit": _git_commit(),
        }
        results = {
            "schema_version": 1,
            "kind": "study-v2",
            "track": "policy_proxy",
            "decision_digest": decision_digest,
            "selected_model": selected,
            "metrics": {"validation": val_metrics, "test": test_metrics},
            "comparisons": val_rows + test_rows,
            "scenarios": scenarios,
            "splits": splits,
            "provenance": provenance,
            "limitations": [LIMITATION],
        }
        intended = {
            "policy-selection.json": selection_bytes,
            "decision-results.json": write_json(output_dir / "decision-results.json", results),
            **render_study(results, output_dir),
        }
        intended["execution.json"] = write_json(
            execution_path,
            {
                **execution,
                "state": "COMPLETE",
                "exit_code": 0,
                "finished_at_utc": datetime.now(UTC).isoformat(),
                "elapsed_seconds": time.perf_counter() - start_ticks,
            },
        )
        publish_manifest(
            output_dir,
            {
                "decision_digest": decision_digest,
                "source_sha256": provenance["source_sha256"],
                "code_sha256": code_sha,
                "config_sha256": config_sha,
                "lockfile_sha256": lock_sha,
                "environment": environment,
                "splits": splits,
            },
            ARTIFACTS,
            intended=intended,
        )
        return results
    except Exception as error:
        failure = {
            **execution,
            "state": "FAILED",
            "exit_code": 1,
            "error_type": type(error).__name__,
            "finished_at_utc": datetime.now(UTC).isoformat(),
            "elapsed_seconds": time.perf_counter() - start_ticks,
        }
        if not execution_path.exists():
            write_json(execution_path, failure)
        else:
            write_json(output_dir / "failure.json", failure)
        raise
