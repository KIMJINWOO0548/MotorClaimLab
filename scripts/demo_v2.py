"""Run from the checkout with Python scripts/demo_v2.py --output reports/runs/NEW_DIR.

The severity intake is entirely synthetic. Later periods increase the odds of a
large outcome at unchanged intake distributions. A request ends the walkthrough.
"""

import argparse
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from motorclaimlab.__main__ import main as cli
from motorclaimlab.data import SEED, sha256_file
from motorclaimlab.models import COVARIATES
from motorclaimlab.monitoring import _history_bundle
from motorclaimlab.saved_contract import load_saved
from motorclaimlab.v2_bundle import load_bundle, write_json

TRACK = "claim_severity"
DURATION = timedelta(days=40)
SPLITS = ("train", "validation", "performance_reference", "test")
MONITOR = (
    ("normal", 0, "PASS"),
    ("degraded-1", 2, "REVIEW"),
    ("degraded-2", 3, "RETRAIN_REQUESTED"),
)


def _rows(start, period):
    rng = np.random.default_rng([SEED, period])
    i = np.arange(1000)
    score = start + pd.to_timedelta(i // 25, unit="D")
    age = rng.integers(20, 80, 1000)
    vehicle = rng.integers(0, 21, 1000)
    power = rng.integers(4, 11, 1000)
    # The relationship is noisy. Only the last two periods change the conditional odds.
    logit = (
        (age - 50) * 0.035
        - (vehicle - 10) * 0.11
        + (power - 7) * 0.38
        - 1.9
        + max(0, period - 4) * 1.5
    )
    high = rng.random(1000) < 1 / (1 + np.exp(-logit))
    return pd.DataFrame(
        {
            "observation_id": period * 1000 + i + 1,
            "group_id": period * 1000 + i + 1,
            "score_at": score,
            "feature_available_at": score,
            "outcome_start": score,
            "outcome_end": score + timedelta(days=1),
            "label_available_at": score + timedelta(days=1),
            "DrivAge": age,
            "VehAge": vehicle,
            "VehPower": power,
            "VehBrand": rng.choice(["A", "B", "C"], 1000),
            "VehGas": rng.choice(["Petrol", "Diesel"], 1000),
            "Region": rng.choice(["North", "South", "East", "West"], 1000),
            "Area": rng.choice(["A", "B", "C"], 1000),
            "Density": rng.integers(10, 5000, 1000),
            "BonusMalus": rng.integers(50, 110, 1000),
            "LossAmount": rng.integers(0, 10000, 1000) + 10000 * high,
        }
    )


def _snapshot(root, name, frame, end):
    path = root / f"{name}.csv"
    frame.to_csv(path, index=False, mode="x", lineterminator="\n")
    write_json(
        root / f"{name}.json",
        {
            "schema_version": "motorclaimlab.temporal.v1",
            "track": TRACK,
            "source": "synthetic",
            "snapshot_as_of": end.isoformat(),
            "time_source": "demo_calendar",
            "timezone": "explicit_offset",
            "model_version": "v1",
            "feature_version": "v1",
            "period_version": "v1",
            "features": COVARIATES,
            "data_file": path.name,
            "data_sha256": sha256_file(path),
        },
    )


def _run(root, name, command, expected=0, **paths):
    args = [command]
    for key, path in {**paths, "output": name}.items():
        args += [f"--{key}", str(root / path)]
    code = cli(args)
    if code != expected:
        raise RuntimeError(f"{name} exited with {code}, expected {expected}")
    report = "case-report.html" if command == "explain-v2" else "report.html"
    return {
        "exit_code": code,
        "report": f"{name}/{report}",
        "manifest_sha256": sha256_file(root / name / "manifest.json"),
    }


def _generate(root):
    from motorclaimlab.v2_demo_report import publish_overviews

    first = datetime(2023, 1, 1, tzinfo=UTC)
    windows, parts = {"embargo_days": 5}, []
    for i, split in enumerate(SPLITS):
        start = first + timedelta(days=45 * i)
        end = start + DURATION
        windows[split] = {"start": start.isoformat(), "end": end.isoformat(), "block_days": 1}
        parts.append(_rows(start, i))
    _snapshot(root, "initial", pd.concat(parts), end)
    write_json(
        root / "config.json",
        {
            "schema_version": "motorclaimlab.study-config.v1",
            "track": TRACK,
            "seed": SEED,
            "windows": windows,
            "capacity": {"max_reviews": 300},
            "scenarios": [
                {"id": "demo", "cost_unit": "units", "tn": 0, "fp": 1, "fn": 10, "tp": 1}
            ],
            "severity": {
                "loss_threshold": 10000,
                "currency": "EUR",
                "value_date": "2022-12-31",
                "maturity_days": 1,
                "settlement": "paid_plus_outstanding_minus_recoveries",
                "duplicate_rule": "reject",
                "min_cost_delta": 0.1,
            },
        },
    )
    study = _run(root, "study", "study-v2", input="initial.json", config="config.json")
    verified = load_bundle(root / "study", "temporal-study-v2")
    if verified.manifest_digest != study["manifest_sha256"]:
        raise ValueError("Study changed before the walkthrough")
    results = load_saved(verified.artifacts["decision-results.json"])
    locked = {
        row["partition"]: row
        for row in results["comparisons"]
        if row["strategy"] == "cost_optimal"
        and row["model"] == results["selected_model"]
        and row["scenario"] == results["scenarios"][0]["id"]
    }
    study["reviews"] = {
        "validation": locked["validation"]["evaluation"]["review_count"],
        "test": locked["test"]["evaluation"]["review_count"],
        "limit": locked["test"]["max_reviews"],
    }
    study["policies"] = {
        row["strategy"]: {
            key: row["evaluation"][key] for key in ("review_count", "total_cost", "fn", "fp")
        }
        for row in results["comparisons"]
        if row["partition"] == "test"
        and row["model"] == results["selected_model"]
        and row["scenario"] == results["scenarios"][0]["id"]
    }
    write_json(
        root / "cases.json",
        {
            "schema_version": 1,
            "study_digest": study["manifest_sha256"],
            "observation_ids": ["3001", "3002"],
        },
    )
    explanation = _run(root, "explanation", "explain-v2", study="study", cases="cases.json")
    history, periods = [], []
    for i, (name, code, status) in enumerate(MONITOR):
        start = first + timedelta(days=180) + i * DURATION
        end = start + DURATION
        _snapshot(root, f"data-{i}", _rows(start, i + 4), end)
        write_json(
            root / f"window-{i}.json",
            {
                "schema_version": 1,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "snapshot": f"data-{i}.json",
            },
        )
        write_json(root / f"history-{i}.json", {"schema_version": 1, "windows": history})
        entry = _run(
            root,
            name,
            "monitor-v2",
            code,
            reference="study",
            window=f"window-{i}.json",
            history=f"history-{i}.json",
            registry="requests.sqlite",
        )
        verified_window = _history_bundle(root / name, entry["manifest_sha256"])
        record = load_saved(verified_window.artifacts["monitor.json"])
        if record["status"] != status or record["breach_count"] != i:
            raise RuntimeError(f"Unexpected gate state for {name}")
        perf = record["performance"]
        periods.append(
            {
                **entry,
                "name": name,
                "status": status,
                "breach_count": record["breach_count"],
                "request_id": record["request_id"],
                "cost_per_1000_claims": perf["value"],
                "reference_cost_per_1000_claims": perf["reference"]["value"],
                "lower_95": perf["lower_95"],
                "upper_95": perf["upper_95"],
                "start": record["start"],
                "end": record["end"],
                "drift": {
                    key: [signal["psi"], signal["ks"], signal["signal"]]
                    for key, signal in record["inputs"].items()
                },
            }
        )
        history.append({"path": name, "digest": entry["manifest_sha256"]})
    summary = {
        "schema_version": 1,
        "source": "synthetic",
        "track": TRACK,
        "seed": SEED,
        "study": study,
        "explanation": explanation,
        "windows": periods,
        "index": "index.html",
        "script_sha256": sha256_file(Path(__file__)),
    }
    publish_overviews(root, summary)
    summary["public_index_sha256"] = sha256_file(root / "public/index.html")
    summary["index_sha256"] = sha256_file(root / "index.html")
    write_json(root / "summary.json", summary)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    root = parser.parse_args(argv).output.absolute()
    try:
        if Path.cwd() / "reports" / "runs" not in root.parents or root.resolve() != root:
            raise ValueError("Choose a new local subdirectory of reports/runs")
        root.mkdir(parents=True, exist_ok=False)
        _generate(root)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Demo stopped. {error}", file=sys.stderr)
        return 1
    print(root / "index.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
