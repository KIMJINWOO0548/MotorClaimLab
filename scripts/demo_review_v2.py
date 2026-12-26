"""Run a fresh synthetic candidate comparison and a simulated HOLD under reports/runs."""

import argparse
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd

from motorclaimlab import v2_candidate as service
from motorclaimlab.__main__ import main as cli
from motorclaimlab.data import SEED, sha256_file
from motorclaimlab.saved_contract import load_saved, sha256
from motorclaimlab.v2_authority import local
from motorclaimlab.v2_bundle import (
    _file_snapshot,
    canonical_bytes,
    load_bundle,
    write_bytes,
    write_json,
)
from motorclaimlab.v2_review_overview import render_overview

if __package__:
    from . import demo_v2
else:
    import demo_v2

RISK = "simulated-risk"
REVIEWER = "simulated-reviewer"


def _review_config(monitoring, monitor):
    study = load_bundle(monitoring / "study", "temporal-study-v2")
    config = load_saved(study.artifacts["decision-results.json"])["config"]
    original, _ = _file_snapshot(monitoring / "config.json")
    if (
        study.manifest_digest != monitor["study"]["manifest_sha256"]
        or sha256(original) != study.manifest["metadata"]["config_sha256"]
        or original != canonical_bytes(config) + b"\n"
        or config["seed"] != SEED
    ):
        raise ValueError("The demo configuration differs from the sealed study")
    if canonical_bytes(demo_v2._delay_evidence(monitoring, monitor)) != canonical_bytes(
        monitor["delayed"]
    ):
        raise ValueError("The delayed-label summary differs from the sealed correction")
    return config


def _future(root, config):
    """Keep the last conditional shift, with new dates, groups and random draws."""
    parts = []
    for i, split in enumerate(demo_v2.SPLITS):
        start = datetime(2024, 1, 1, tzinfo=UTC) + timedelta(days=45 * i)
        end = start + demo_v2.DURATION
        config["windows"][split].update(start=start.isoformat(), end=end.isoformat())
        parts.append(demo_v2._rows(start, 7 + i, logit_shift=3.0))
    demo_v2._snapshot(root, "future", pd.concat(parts), end)
    write_json(root / "future-config.json", config)
    return root / "future.json", root / "future-config.json"


def _grant(registry, path, proposal, action):
    if proposal["action"] != action:
        raise ValueError("Unexpected demo authorization")
    actor = {"TRAIN": RISK, "HOLD": REVIEWER}[action]
    expected = sha256(write_json(path, proposal))
    if service.authorize(registry, actor, path) != expected:
        raise ValueError("The approved proposal changed")
    return expected


def _evaluate(root, registry, request, monitoring, monitor, expires):
    source, config = _future(root, _review_config(monitoring, monitor))
    proposal = service.candidate_proposal(
        request, registry, monitoring / "study", source, config, expires_at=expires
    )
    if (
        proposal["request_id"] != monitor["windows"][-1]["request_id"]
        or proposal["monitor_manifest_sha256"] != monitor["windows"][-1]["manifest_sha256"]
        or proposal["reference_digest"] != monitor["study"]["manifest_sha256"]
    ):
        raise ValueError("The issued request does not match the walkthrough")
    approval = root / "train-approval.json"
    grant = _grant(registry, approval, proposal, "TRAIN")
    candidate = root / "candidate"
    code = cli(
        [
            "candidate-v2",
            "--request",
            str(request),
            "--approval",
            str(approval),
            "--registry",
            str(registry),
            "--input",
            str(source),
            "--config",
            str(config),
            "--output",
            str(candidate),
        ]
    )
    if code not in (0, 2):
        raise RuntimeError("Candidate evaluation stopped")
    record = load_saved((candidate / "candidate-evaluation.json").read_bytes())
    comparison = record["comparison"]
    failed = sorted(name for name, passed in comparison["checks"].items() if not passed)
    if (
        (record["status"], code) != (("HELD", 2) if failed else ("READY", 0))
        or comparison["eligible"] is not (not failed)
        or record["approval_sha256"] != grant
        or record["request_id"] != proposal["request_id"]
    ):
        raise ValueError("Inconsistent candidate evidence")
    return {
        "status": record["status"],
        "exit_code": code,
        "comparison": comparison,
        "failed_checks": failed,
        "report": "candidate/report.html",
        "manifest_sha256": sha256_file(candidate / "manifest.json"),
    }


def _hold(root, registry, candidate, monitor, expires):
    # The reviewer independently verifies the sealed comparison, even for a READY candidate.
    proposal = service.review_proposal(registry, root / "candidate", "HOLD", expires_at=expires)
    champion = monitor["study"]["manifest_sha256"]
    if (
        proposal["evidence_sha256"] != candidate["manifest_sha256"]
        or proposal["target"] != champion
        or proposal["expected_champion"] != champion
    ):
        raise ValueError("Review does not preserve the reference study")
    approval = root / "hold-approval.json"
    grant = _grant(registry, approval, proposal, "HOLD")
    receipt = service.record_model_review(registry, approval, output_dir=root / "review")
    if (
        receipt["action"] != "HOLD"
        or receipt["approval"] != grant
        or receipt["actor"] != REVIEWER
        or receipt["request_id"] != monitor["windows"][-1]["request_id"]
        or receipt["previous"] != champion
        or receipt["champion"] != champion
    ):
        raise ValueError("Unexpected review receipt")
    return {
        "action": receipt["action"],
        "reason": "DEMO_HOLD_ONLY",
        "champion_unchanged": True,
        "receipt": "review/review.json",
        "event_digest": receipt["event_digest"],
        "manifest_sha256": sha256_file(root / "review/manifest.json"),
    }


def run_demo(output: Path) -> dict:
    """Return a local receipt only after both simulated grants and the HOLD succeed."""
    root = local(output)
    root.mkdir(parents=True, exist_ok=False)
    monitoring = root / "monitoring"
    monitoring.mkdir()
    demo_v2._generate(monitoring, delayed_labels=True)
    monitor = load_saved((monitoring / "summary.json").read_bytes())
    periods = monitor["windows"]
    if (
        monitor["source"] != "synthetic"
        or monitor["track"] != demo_v2.TRACK
        or monitor["seed"] != SEED
        or [(p["name"], p["exit_code"], p["status"]) for p in periods] != list(demo_v2.MONITOR)
    ):
        raise ValueError("Unexpected monitoring scenario")
    registry = monitoring / "requests.sqlite"
    request = monitoring / periods[-1]["name"] / "gate-request.json"
    service.provision_reviewer(registry, RISK, "RISK")
    service.provision_reviewer(registry, REVIEWER, "PROMOTER")
    expires = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    candidate = _evaluate(root, registry, request, monitoring, monitor, expires)
    review = _hold(root, registry, candidate, monitor, expires)
    summary = {
        "schema_version": 1,
        "source": "synthetic",
        "track": demo_v2.TRACK,
        "seed": SEED,
        "monitor": {
            "statuses": [p["status"] for p in periods],
            "windows": [f"monitoring/{p['name']}" for p in periods],
            "request_id": periods[-1]["request_id"],
            "delayed": monitor["delayed"],
        },
        "candidate": candidate,
        "review": review,
        "script_sha256": sha256_file(Path(__file__)),
    }
    public = root / "public"
    public.mkdir()
    for folder, key in ((root, "index_sha256"), (public, "public_index_sha256")):
        page = render_overview(summary, public=folder == public)
        write_bytes(folder / "index.html", page.encode("utf-8"))
        summary[key] = sha256_file(folder / "index.html")
    write_json(root / "review-summary.json", summary)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args(argv).output
    try:
        run_demo(output)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, IndexError):
        print("Review demo stopped. Check the new output path and local evidence.", file=sys.stderr)
        return 1
    print(output / "index.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
