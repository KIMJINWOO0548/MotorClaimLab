"""Explicit local CLI; importing the package never downloads data or runs models."""

import argparse
import json
import sys
from pathlib import Path

from .data import SEED, fetch_dataset


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Historical insurance claim frequency research")
    commands = parser.add_subparsers(dest="command", required=True)
    fetch = commands.add_parser("fetch", help="Download pinned OpenML ARFF into a new target")
    fetch.add_argument("--output", type=Path, required=True)
    render = commands.add_parser(
        "render", help="Derive a presentation from frozen aggregate results"
    )
    render.add_argument("--results", type=Path, required=True)
    render.add_argument(
        "--selection", type=Path, help="Selection record (defaults to sibling selection.json)"
    )
    render.add_argument("--output", type=Path, required=True)
    sensitivity = commands.add_parser(
        "sensitivity", help="Compare training caps on operator-confirmed synthetic input"
    )
    stability = commands.add_parser(
        "training-stability", help="Resample synthetic training with fixed validation and test data"
    )
    stability.add_argument(
        "--synthetic",
        action="store_true",
        required=True,
        help="Confirm that the local input was independently generated as synthetic",
    )
    for command in (sensitivity, stability):
        for field in ("input", "results", "selection", "output"):
            command.add_argument(f"--{field}", type=Path, required=True)
    run = commands.add_parser("run", help="Run frozen study and create a standalone report")
    run.add_argument("--input", type=Path, required=True)
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--seed", type=int, default=SEED)
    run.add_argument("--max-rows", type=int)
    run.add_argument("--max-iter", type=int, default=100)
    run.add_argument("--bootstrap-draws", type=int, default=200)
    study_v2 = commands.add_parser(
        "study-v2", help="Lock validation policies and compare scenario costs on held-out contracts"
    )
    for field in ("input", "config", "output"):
        study_v2.add_argument(f"--{field}", type=Path, required=True)
    registry = commands.add_parser(
        "verify-registry-v2", help="Read-only cross-check of gate and model review records"
    )
    registry.add_argument("--registry", type=Path, required=True)
    monitor = commands.add_parser(
        "monitor-v2", help="Compare a new time window against a sealed temporal reference"
    )
    for field in ("reference", "window", "history", "registry", "output"):
        monitor.add_argument(f"--{field}", type=Path, required=True)
    explain_v2 = commands.add_parser(
        "explain-v2", help="Replay a sealed study and write local case explanations"
    )
    for field in ("study", "cases", "output"):
        explain_v2.add_argument(f"--{field}", type=Path, required=True)
    explain_v2.add_argument("--input", type=Path, help="Override the recorded source path")
    explain_v2.add_argument("--scenario", help="Use this scenario instead of the first sealed one")
    review_v2 = commands.add_parser(
        "review-explanation-v2", help="Record a review or correction in a new local bundle"
    )
    for field in ("audit", "review", "output"):
        review_v2.add_argument(f"--{field}", type=Path, required=True)
    review_v2.add_argument("--parent-digest", required=True, help="Independently retained SHA-256")
    verify = commands.add_parser(
        "verify-explanation-v2", help="Verify an anchored case audit without writing any files"
    )
    verify.add_argument(
        "--bundle",
        type=Path,
        action="append",
        required=True,
        help="Repeat in order from the initial explanation through the last review",
    )
    verify.add_argument(
        "--manifest-digest",
        required=True,
        help="Independently retained SHA-256 of the last manifest",
    )
    verify.add_argument(
        "--bundle-only", action="store_true", help="Check one bundle without proving its ancestry"
    )
    candidate = commands.add_parser(
        "candidate-v2", help="Evaluate an authorized synthetic candidate"
    )
    for field in ("request", "approval", "registry", "input", "config", "output"):
        candidate.add_argument(f"--{field}", type=Path, required=True)
    review = commands.add_parser("review-v2", help="Record an authorized local model review")
    for field in ("registry", "review", "output"):
        review.add_argument(f"--{field}", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "fetch":
            print(fetch_dataset(args.output))
        elif args.command == "render":
            from .presentation import render_saved

            manifest = render_saved(args.results, args.output, args.selection)
            print(
                json.dumps(
                    {
                        "renderer_version": manifest["renderer_version"],
                        "renderer_sha256": manifest["renderer_sha256"],
                        "model_execution": False,
                        "artifacts": len(manifest["artifacts"]),
                    },
                    indent=2,
                )
            )
        elif args.command == "sensitivity":
            from .sensitivity import run_sensitivity

            report = run_sensitivity(args.input, args.results, args.selection, args.output)
            print(report["status"], report["reason"] or "")
            return 0 if report["status"] == "COMPARABLE" else 1
        elif args.command == "training-stability":
            from .training_stability import run_training_stability

            report = run_training_stability(args.input, args.results, args.selection, args.output)
            print(report["status"], report["reason"] or "")
            return 0 if report["status"] == "COMPARABLE" else 1
        elif args.command == "study-v2":
            from .v2_study import run_study

            results = run_study(args.input, args.config, args.output)
            print(
                json.dumps(
                    {
                        "track": results["track"],
                        "selected_model": results["selected_model"],
                        "decision_digest": results["decision_digest"],
                        "report": str(args.output / "report.html"),
                    },
                    indent=2,
                )
            )
        elif args.command == "verify-registry-v2":
            from .v2_registry_audit import verify_registry

            summary = verify_registry(args.registry)
            print(json.dumps(summary, indent=2))
            return 0 if summary["status"] == "CONSISTENT" else 2
        elif args.command == "monitor-v2":
            from .monitoring import run_monitor

            result = run_monitor(
                args.reference,
                args.window,
                args.history,
                args.registry,
                args.output,
                command=[
                    sys.executable,
                    "-m",
                    "motorclaimlab",
                    *(sys.argv[1:] if argv is None else argv),
                ],
            )
            print(
                json.dumps(
                    {
                        "status": result["status"],
                        "decision_id": result["decision_id"],
                        "report": str(args.output / "report.html"),
                    },
                    indent=2,
                )
            )
            return result["exit_code"]
        elif args.command == "candidate-v2":
            from .v2_candidate import run_candidate

            result = run_candidate(
                args.request, args.approval, args.registry, args.input, args.config, args.output
            )
            print(json.dumps(result, indent=2))
            return result["exit_code"]
        elif args.command == "review-v2":
            from .v2_candidate import record_model_review

            receipt = record_model_review(args.registry, args.review, output_dir=args.output)
            print(json.dumps({k: receipt[k] for k in ("action", "previous", "champion")}, indent=2))
        elif args.command == "explain-v2":
            from .v2_explain import run_explain

            summary = run_explain(
                args.study,
                args.cases,
                args.output,
                input_path=args.input,
                scenario_id=args.scenario,
            )
            print(json.dumps(summary, indent=2))
        elif args.command == "verify-explanation-v2":
            from .audit import verify_case_evidence

            summary = verify_case_evidence(
                args.bundle,
                expected_manifest_digest=args.manifest_digest,
                bundle_only=args.bundle_only,
            )
            print(json.dumps(summary, indent=2))
        elif args.command == "review-explanation-v2":
            from .v2_explain import run_explanation_review

            summary = run_explanation_review(
                args.audit, args.review, args.output, parent_digest=args.parent_digest
            )
            print(json.dumps(summary, indent=2))
        else:
            from .experiment import run_experiment

            result = run_experiment(
                args.input,
                args.output,
                args.seed,
                args.max_rows,
                args.max_iter,
                args.bootstrap_draws,
            )
            print(
                json.dumps(
                    {
                        "selected_model": result["selected_model"],
                        "rows": result["study"]["rows"],
                        "test_metrics": result["metrics"]["test"],
                        "report": str(args.output / "report.html"),
                    },
                    indent=2,
                )
            )
        return 0
    except (ValueError, OSError, RuntimeError) as error:
        messages = {
            "sensitivity": "Sensitivity could not write or complete the local report.",
            "training-stability": "Could not complete the local training-stability report.",
            "study-v2": "Could not complete the v2 study. Check input, config and new output path.",
            "monitor-v2": "Could not monitor. Check the reference, window, history and registry.",
            "explain-v2": "Could not explain cases. Check the sealed study, source and case list.",
            "review-explanation-v2": "Could not record review. Check the parent digest and review.",
            "verify-registry-v2": "Could not inspect the local registry.",
            "verify-explanation-v2": (
                "Could not verify case evidence. Check bundle order and digest."
            ),
            "candidate-v2": "Candidate stopped. Check approval, history, data and new output path.",
            "review-v2": "Review stopped. Check authorization, current version and evidence.",
        }
        message = messages.get(args.command, f"MotorClaimLab: {error}")
        print(message, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
