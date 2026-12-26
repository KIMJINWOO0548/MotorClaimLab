"""Compare four synthetic variants of one window, without touching a gate registry."""

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from motorclaimlab.data import SEED, sha256_file
from motorclaimlab.decision import CostMatrix
from motorclaimlab.experiment import _study_environment, code_fingerprint
from motorclaimlab.monitoring import GATE, _history_bundle, evaluate_window
from motorclaimlab.saved_contract import load_saved, sha256
from motorclaimlab.temporal import WindowSpec, load_temporal
from motorclaimlab.v2_authority import local
from motorclaimlab.v2_bundle import _file_snapshot, digest, write_json
from motorclaimlab.v2_temporal import replay_temporal_study

if __package__:
    from . import demo_v2
else:
    import demo_v2

_START = datetime(2023, 6, 30, tzinfo=UTC)
_PERIOD = WindowSpec(_START, _START + demo_v2.DURATION)


def scenarios():
    """Change the regional composition and the outcome mechanism independently."""
    base = demo_v2._rows(_START, 4, logit_shift=0.0)
    outcome = demo_v2._rows(_START, 4, logit_shift=1.5)
    if not base.drop(columns="LossAmount").equals(outcome.drop(columns="LossAmount")):
        raise ValueError("Outcome shift changed inputs")
    selection = base.groupby("score_at").cumcount() < 10
    if len(base) != 1000 or selection.sum() != 400:
        raise ValueError("Unexpected demo calendar")
    region, both = base.copy(), outcome.copy()
    for frame in (region, both):
        frame.loc[selection, "Region"] = "East"
    return {"base": base, "region": region, "outcome": outcome, "both": both}


def effects(rows):
    """These signed differences refer to this sample only, not the performance reference."""
    for row in rows.values():
        if row["cost"] != row["reviews"] + 10 * row["missed"]:
            raise ValueError("Cost does not reconcile with the locked demo matrix")
    for left, right in (("base", "outcome"), ("region", "both")):
        if rows[left]["reviews"] != rows[right]["reviews"]:
            raise ValueError("Outcomes must not change the assigned review count")
    base, region, outcome, both = (rows[k]["cost"] for k in ("base", "region", "outcome", "both"))
    return {
        "region": region - base,
        "outcome": outcome - base,
        "interaction": both - region - outcome + base,
        "total": both - base,
    }


def _reference(root):
    source, _ = _file_snapshot(root / "summary.json")
    summary = load_saved(source)
    first = summary["windows"][0]
    if (
        summary["source"] != "synthetic"
        or summary["track"] != demo_v2.TRACK
        or summary["seed"] != SEED
        or summary["script_sha256"] != sha256_file(Path(demo_v2.__file__))
        or first["name"] != "normal"
    ):
        raise ValueError("Expected the current synthetic demo")
    origin = _history_bundle(root / "normal", first["manifest_sha256"])
    baseline = load_saved(origin.artifacts["monitor.json"])
    reference = replay_temporal_study(
        root / "study",
        input_path=root / "initial.json",
        expected_manifest_digest=summary["study"]["manifest_sha256"],
    )
    if (
        reference.track != demo_v2.TRACK
        or reference.loss_threshold != 10000
        or reference.costs != CostMatrix(tn=0, fp=1, fn=10, tp=1)
        or reference.decision["seed"] != SEED
        or reference.decision["capacity"] != {"max_reviews": 300}
        or reference.study_digest != baseline["reference_digest"]
    ):
        raise ValueError("Unexpected policy contract")
    return reference, baseline["record_digest"], sha256(source)


def _summary(record):
    measure = record["performance"]
    cost = measure["cost_breakdown"]
    if record["mature_rows"] != 1000 or cost["current_rows"] != 1000:
        raise ValueError("A complete, fixed evaluation population is required")
    return {
        "region_psi": record["inputs"]["Region"]["psi"],
        "score_ks": record["inputs"]["score"]["ks"],
        "input_alerts": record["input_alerts"],
        "high_loss": measure["positives"],
        "missed": cost["cells"]["fn"]["current_count"],
        "reviews": record["review_load"]["reviews"],
        "cost": cost["totals"]["current_cost"],
        "reference_delta": measure["delta"],
        "reference_delta_95": [measure["lower_95"], measure["upper_95"]],
        "performance_signal": measure["signal"],
        "status": record["status"],
    }


def run_study(demo, output, command):
    root, target = local(demo), local(output)
    if root == target or root in target.parents or target in root.parents:
        raise ValueError("Use separate directories for the walkthrough and experiment")
    target.mkdir(parents=True, exist_ok=False)
    started = datetime.now(UTC).isoformat()
    reference, expected, source_hash = _reference(root)
    observations, sources, inputs = {}, {}, {}
    frames = scenarios()
    for name, frame in frames.items():
        demo_v2._snapshot(target, name, frame, _PERIOD.end)
        window = load_temporal(target / f"{name}.json", require_mature=True)
        sources[name] = {"snapshot": window.sha256, "csv": window.data_sha256}
        decision = evaluate_window(reference, window, (), calendar=_PERIOD)
        record = decision.aggregate
        if name == "base" and digest(record) != expected:
            raise ValueError("The initial window does not reproduce")
        inputs[name] = record["inputs"]
        observations[name] = _summary(record)
    if inputs["base"] != inputs["outcome"] or inputs["region"] != inputs["both"]:
        raise ValueError("Outcomes must not change the input and score distributions")
    result = {
        "schema_version": 1,
        "source": "synthetic",
        "seed": SEED,
        "window": _PERIOD.to_dict(),
        "rows_per_condition": 1000,
        "changed_regions": int((frames["base"].Region != frames["region"].Region).sum()),
        "reference_cost": record["performance"]["reference"]["value"],
        "conditions": observations,
        "cost_difference": effects(observations),
        "limitations": (
            "One synthetic population, four paired conditions. No causal or sequential inference. "
            "Intervals compare each condition only with the original performance reference."
        ),
    }
    write_json(
        target / "execution.json",
        {
            "command": command,
            "environment": _study_environment(),
            "started_at": started,
            "finished_at": datetime.now(UTC).isoformat(),
            "exit_code": 0,
            "code_sha256": code_fingerprint(),
            "generator_sha256": sha256_file(Path(demo_v2.__file__)),
            "script_sha256": sha256_file(Path(__file__)),
            "demo_summary_sha256": source_hash,
            "study_sha256": reference.study_digest,
            "decision_sha256": reference.decision_digest,
            "gate_sha256": digest(GATE),
            "input_sha256": sources,
            "result_digest": digest(result),
        },
    )
    write_json(target / "results.json", result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    command = [sys.executable, sys.argv[0], *(sys.argv[1:] if argv is None else argv)]
    try:
        run_study(args.demo, args.output, command)
    except (KeyError, IndexError, OSError, TypeError, ValueError, RuntimeError):
        print("Shift study stopped. Check the sealed demo and fresh output path.", file=sys.stderr)
        return 1
    print(args.output / "results.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
