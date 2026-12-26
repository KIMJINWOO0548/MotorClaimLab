"""Frozen reference drift, calendar-block performance and the offline monitoring gate."""

import hashlib
import math
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from .data import CATEGORICAL, COLUMNS
from .decision import evaluate_policy
from .evaluation import evaluate_predictions
from .experiment import _study_environment, code_fingerprint
from .saved_contract import load_saved, sha256
from .v2_bundle import (
    VerifiedBundle,
    _artifact_info,
    _directory_snapshot,
    _file_snapshot,
    _is_sha256,
    _verify_snapshot,
    canonical_bytes,
    digest,
    write_bytes,
    write_json,
)
from .v2_monitor_costs import cost_breakdown, review_load
from .v2_study import _cost_vector

GATE = {
    "version": "motorclaimlab.monitor.v1",
    "psi": [0.10, 0.25],
    "ks": [0.10, 0.20],
    "min_rows": 1000,
    "min_exposure": 200,
    "min_class": 50,
    "min_deviance_delta": 0.01,
    "relative_increase": 0.10,
    "draws": 200,
}
EXIT_CODE = {
    "PASS": 0,
    "INSUFFICIENT": 2,
    "PERFORMANCE_PENDING": 2,
    "REVIEW": 2,
    "RETRAIN_REQUESTED": 3,
    "BLOCKED_DATA": 4,
}


def _numeric(values, *, counts=False):
    x = np.asarray(values)
    if x.ndim != 1 or not x.size or x.dtype.kind not in "iuf" or not np.isfinite(x).all():
        raise ValueError("Expected one nonempty finite numeric vector")
    if counts and (np.any(x < 0) or np.any(x != np.floor(x)) or not np.any(x > 0)):
        raise ValueError("Expected supported, nonnegative integer counts")
    return x


def psi(reference_counts, current_counts) -> float:
    """Smoothed population stability index in natural log units."""
    p, q = (_numeric(counts, counts=True) + 0.5 for counts in (reference_counts, current_counts))
    if p.size != q.size:
        raise ValueError("Bucket counts do not align")
    p, q = p / p.sum(), q / q.sum()
    return float(np.dot(q - p, np.log(q / p)))


def ks_distance(reference, current) -> float:
    """Two-sided ECDF distance, including ties and discrete observations."""
    x, y = map(_numeric, (reference, current))
    points = np.union1d(x, y)
    a = np.searchsorted(np.sort(x), points, side="right").astype(np.int64)
    b = np.searchsorted(np.sort(y), points, side="right").astype(np.int64)
    # Both populations are bounded at 1M. Subtract before dividing to preserve gate ties.
    return int(np.abs(a * y.size - b * x.size).max()) / (x.size * y.size)


def _counts(values, buckets):
    if "levels" in buckets:
        codes = pd.Categorical(pd.Series(values, dtype="string"), categories=buckets["levels"])
        missing = pd.isna(values)
        unknown = (codes.codes < 0) & ~np.asarray(missing)
        known = codes.codes[codes.codes >= 0]
        return [
            *np.bincount(known, minlength=len(buckets["levels"])).tolist(),
            int(unknown.sum()),
            int(np.sum(missing)),
        ]
    bins = np.searchsorted(buckets["cuts"], _numeric(values), side="right")
    return np.bincount(bins, minlength=len(buckets["cuts"]) + 1).tolist()


def reference_buckets(values, *, categorical: bool) -> dict:
    """Training-only cut points or levels; unknown and missing are separate slots."""
    if categorical:
        buckets = {"levels": sorted(pd.Series(values, dtype="string").dropna().unique())}
    else:
        cuts = np.quantile(_numeric(values), np.arange(1, 10) / 10)
        buckets = {"cuts": np.unique(cuts).tolist()}
    return {**buckets, "counts": _counts(values, buckets)}


def distribution_shift(reference, current, *, categorical: bool) -> dict:
    buckets = reference_buckets(reference, categorical=categorical)
    current_counts = _counts(current, buckets)
    index = psi(buckets["counts"], current_counts)
    distance = None if categorical else ks_distance(reference, current)
    signal = "PASS"
    if min(len(reference), len(current)) < GATE["min_rows"]:
        signal = "INSUFFICIENT"
    elif index >= GATE["psi"][1] or (distance is not None and distance >= GATE["ks"][1]):
        signal = "SEVERE"
    elif index >= GATE["psi"][0] or (distance is not None and distance >= GATE["ks"][0]):
        signal = "WARNING"
    return {
        "reference_counts": buckets["counts"],
        "current_counts": current_counts,
        "psi": index,
        "ks": distance,
        "signal": signal,
        "unknown_rate": current_counts[-2] / len(current) if categorical else None,
    }


def _performance_components(study, frame, scores, *, outcome_counts=None):
    """Return the point estimate, support and additive block numerator/denominator."""
    if study.track == "temporal_frequency":
        metrics = evaluate_predictions(frame.loc[:, list(COLUMNS)], scores)
        exposure = frame["Exposure"].to_numpy(dtype=float)
        counts = frame["ClaimNb"].to_numpy(dtype=float)
        positive = counts > 0
        loss = exposure * scores
        loss[positive] += counts[positive] * (
            np.log(counts[positive] / exposure[positive]) - np.log(scores[positive]) - 1
        )
        return (
            {
                "value": metrics["mean_poisson_deviance"],
                "exposure": metrics["exposure"],
                "observed_predicted_ratio": metrics["observed_predicted_ratio"],
                "supported": metrics["exposure"] >= GATE["min_exposure"],
            },
            2 * np.maximum(loss, 0),
            exposure,
        )

    labels = frame["LossAmount"].to_numpy() >= study.loss_threshold
    result = evaluate_policy(scores, labels, study.costs, study.policy, len(frame))
    if outcome_counts is not None:
        outcome_counts.update(tn=result.tn, fp=result.fp, fn=result.fn, tp=result.tp)
    n = result.tp + result.fn
    costs = _cost_vector(study.policy, scores, labels, study.costs)
    return (
        {
            "value": 1000 * result.total_cost / len(frame),
            "positives": n,
            "negatives": len(frame) - n,
            "brier": float(np.mean((scores - labels) ** 2)),
            "recall": result.tp / n if n else None,
            "supported": min(n, len(frame) - n) >= GATE["min_class"],
        },
        1000.0 * costs.astype(float),
        np.ones(len(frame)),
    )


def _draws(blocks, numerator, denominator, rng):
    num = np.array([math.fsum(numerator[ix]) for ix in blocks])
    den = np.array([math.fsum(denominator[ix]) for ix in blocks])
    # Draw one replicate at a time: peak memory scales with the number of blocks.
    values = np.empty(GATE["draws"])
    for i in range(len(values)):
        sample = rng.integers(0, len(blocks), size=len(blocks))
        values[i] = num[sample].sum() / den[sample].sum()
    if not np.all(np.isfinite(values)):
        raise ValueError("Invalid resampled performance")
    return values


def _performance(study, frame, scores, calendar, seed):
    from .temporal import resampling_blocks

    base = study.partitions["performance_reference"]
    frequency = study.track == "temporal_frequency"
    report = {
        "metric": "mean_poisson_deviance" if frequency else "cost_per_1000",
        "reference_rows": len(base),
        "signal": "INSUFFICIENT",
    }
    if frame["label_available_at"].isna().any():
        return {**report, "signal": "PERFORMANCE_PENDING", "reason": "IMMATURE_LABELS"}
    ref_counts, cur_counts = {}, {}
    ref, ref_num, ref_den = _performance_components(
        study, base, study.predict(base), outcome_counts=ref_counts
    )
    cur, cur_num, cur_den = _performance_components(study, frame, scores, outcome_counts=cur_counts)
    report.update(cur, reference=ref)
    if not frequency:
        report["cost_breakdown"] = cost_breakdown(study.costs, ref_counts, cur_counts)
    if min(len(frame), len(base)) < GATE["min_rows"] or not (ref["supported"] and cur["supported"]):
        return {**report, "reason": "LOW_SUPPORT"}
    ref_blocks = resampling_blocks(base, study.windows.performance_reference)
    cur_blocks = resampling_blocks(frame, calendar)
    report.update(reference_blocks=len(ref_blocks), current_blocks=len(cur_blocks))
    if min(len(ref_blocks), len(cur_blocks)) < 2:
        return {**report, "reason": "INSUFFICIENT_BLOCKS"}
    rng = np.random.default_rng(seed)
    ref_draws = _draws(ref_blocks, ref_num, ref_den, rng)
    cur_draws = _draws(cur_blocks, cur_num, cur_den, rng)
    lo, hi = np.quantile(cur_draws - ref_draws, [0.025, 0.975])
    delta = cur["value"] - ref["value"]
    floor = GATE["min_deviance_delta"] if frequency else 1000 * study.min_cost_delta
    limit = max(floor, ref["value"] * GATE["relative_increase"])
    return {
        **report,
        "signal": "DEGRADED" if delta >= limit and lo > 0 else "PASS",
        "lower_95": float(lo),
        "upper_95": float(hi),
        "delta": delta,
        "limit": limit,
    }


@dataclass(frozen=True)
class MonitorDecision:
    """The public aggregate and private ancestry/intersection checks are distinct."""

    aggregate: dict
    history: tuple[tuple[str, str], ...]
    identities: tuple[bytes, ...]
    source_identities: tuple[bytes, ...]
    source_as_of: str

    @property
    def status(self):
        return self.aggregate["status"]

    @property
    def decision_id(self):
        return self.aggregate["decision_id"]

    @property
    def request_eligible(self):
        return self.status == "RETRAIN_REQUESTED"


def _input_digest(frame, snapshot):
    # The exact file hash is recorded separately. Input order cannot change a decision.
    canonical = frame.to_csv(index=False, lineterminator="\n", float_format="%.17g")
    return digest(
        {
            "rows_sha256": sha256(canonical.encode()),
            "schema": snapshot.schema_digest,
            "as_of": snapshot.snapshot_as_of.isoformat(),
        }
    )


def _ancestry(history, scope, calendar, replaces, as_of):
    records = []
    previous = None
    replacing = None
    for prior in history:
        record = load_saved(prior.artifacts["monitor.json"])
        if (
            record["scope"] != scope
            or record["previous_digest"] != previous
            or pd.Timestamp(record["snapshot_as_of"]) > as_of
            or record["status"] == "BLOCKED_DATA"
            or not record["registered"]
        ):
            raise ValueError("Untrusted monitor history")
        previous = prior.manifest_digest
        if previous == replaces:
            replacing = len(records)
        records.append((record, previous))
    if replaces is not None:
        if replacing is None:
            raise ValueError("Correction is missing a declared ancestor")
        target = records[replacing][0]
        if (target["start"], target["end"]) != (
            calendar.start.isoformat(),
            calendar.end.isoformat(),
        ):
            raise ValueError("A correction must preserve the exact calendar window")
    retained = records[:replacing]
    prior, prior_digest = retained[-1] if retained else (None, None)
    if prior and pd.Timestamp(prior["end"]) > calendar.start:
        raise ValueError("Monitoring windows overlap")
    chain = tuple((row["decision_id"], row["record_digest"]) for row, _ in records)
    return prior, prior_digest, chain, target["decision_id"] if replaces else None


def evaluate_window(
    reference,
    window,
    history: tuple[VerifiedBundle, ...],
    *,
    calendar,
    replaces=None,
    model_revision=0,
) -> MonitorDecision:
    """Evaluate a validated temporal replay. No monitoring row is passed to fit."""
    frame = window.frame.sort_values("observation_id").reset_index(drop=True)
    source = reference.snapshot
    identity_fields = ("observation_id", "group_id")
    if reference.track == "temporal_frequency":
        identity_fields += ("IDpol",)
    if (
        frame.empty
        or source.schema_digest != window.schema_digest
        or window.track != reference.track
        or source.features != window.features
        or calendar.start < reference.windows.test.end
        or calendar.start <= reference.partitions["test"]["label_available_at"].max()
        or calendar.end > window.snapshot_as_of
        or (frame["score_at"] < calendar.start).any()
        or (frame["score_at"] >= calendar.end).any()
        or (frame["outcome_end"] > calendar.end).any()
        or any(frame[key].isin(source.frame[key]).any() for key in identity_fields)
    ):
        raise ValueError("Window identity, source contract or time range mismatch")
    if reference.track == "claim_severity":
        from .v2_temporal import validate_maturity

        validate_maturity(frame, reference.decision["severity"])
    if type(model_revision) is not int or model_revision < 0:
        raise ValueError("Invalid model revision")
    # Keep the original scope for the initial champion. A rollback starts a fresh chain.
    revision = {"model_revision": model_revision} if model_revision else {}
    scope = digest(
        {
            "study": reference.study_digest,
            "champion": reference.decision_digest,
            "gate": GATE,
            **revision,
        }
    )
    previous, previous_digest, chain, replaces_id = _ancestry(
        history, scope, calendar, replaces, window.snapshot_as_of
    )
    seed = int.from_bytes(
        hashlib.sha256(
            f"{GATE['version']}:{reference.decision['seed']}:performance".encode()
        ).digest()[:4],
        "big",
    )
    train = reference.partitions["train"]
    with threadpool_limits(limits=2):
        scores = reference.predict(frame)
        load = review_load(reference, scores) if reference.track == "claim_severity" else None
        inputs = {
            key: distribution_shift(train[key], frame[key], categorical=key in CATEGORICAL)
            for key in source.features
        }
        inputs["score"] = distribution_shift(reference.predict(train), scores, categorical=False)
        performance = _performance(reference, frame, scores, calendar, seed)
    identity = {
        "scope": scope,
        "start": calendar.start.isoformat(),
        "end": calendar.end.isoformat(),
        "window_digest": _input_digest(frame, window),
        "previous_digest": previous_digest,
        "replaces_digest": replaces,
    }
    decision_id = digest(identity)
    consecutive = previous and previous["end"] == identity["start"]
    degraded = performance["signal"] == "DEGRADED"
    count, episode = 0, None
    if degraded:
        count = previous["breach_count"] + 1 if consecutive else 1
        episode = (
            previous["episode_id"]
            if count > 1
            else digest(
                {
                    "scope": scope,
                    "first": decision_id,
                }
            )
        )
        # Correcting the triggering window revokes that basis. A supported replacement
        # must have its own request identity, still rooted in the first breach.
        # An earlier request can also defer issuance beyond the second breach.
        if replaces and (
            count == 2 or (count > 2 and previous.get("reason") == "OPEN_REQUEST_EXISTS")
        ):
            episode = digest({"episode": episode, "revision": decision_id})
    alerts = [name for name, info in inputs.items() if info["signal"] in ("WARNING", "SEVERE")]
    if count >= 2:
        status = "RETRAIN_REQUESTED"
    elif alerts or degraded:
        status = "REVIEW"
    elif performance["signal"] == "PERFORMANCE_PENDING":
        status = "PERFORMANCE_PENDING"
    elif performance["signal"] == "INSUFFICIENT" or len(train) < GATE["min_rows"]:
        status = "INSUFFICIENT"
    else:
        status = "PASS"
    aggregate = {
        **identity,
        "decision_id": decision_id,
        **revision,
        "reference_digest": reference.study_digest,
        "champion_digest": reference.decision_digest,
        "track": reference.track,
        "scenario": (
            {k: reference.decision["scenarios"][0][k] for k in ("id", "cost_unit")}
            if reference.track == "claim_severity"
            else None
        ),
        "gate": GATE,
        "seed": seed,
        "status": status,
        "rows": len(frame),
        "training_rows": len(train),
        "snapshot_as_of": window.snapshot_as_of.isoformat(),
        "latest_label_at": frame["label_available_at"].max().isoformat()
        if frame["label_available_at"].notna().any()
        else None,
        "mature_rows": int(frame["label_available_at"].notna().sum()),
        "exposure": math.fsum(frame["Exposure"])
        if reference.track == "temporal_frequency"
        else None,
        "inputs": inputs,
        "input_alerts": alerts,
        "performance": performance,
        "breach_count": count,
        "episode_id": episode,
        "replaces_id": replaces_id,
    }
    if load is not None:
        aggregate["review_load"] = load
    from .v2_registry import stable_identities

    return MonitorDecision(
        aggregate,
        chain,
        stable_identities(reference.track, frame),
        stable_identities(reference.track, source.frame),
        source.snapshot_as_of.isoformat(),
    )


_FILES = {"monitor.json", "report.html", "report.md", "execution.json"}
_RECEIPT_FIELDS = {
    "record_digest",
    "registered",
    "exit_code",
    "request_id",
    "issued",
    "invalidated_request_id",
}


def _history_bundle(path, expected_digest):
    content, metadata = _file_snapshot(path / "manifest.json")
    if sha256(content) != expected_digest:
        raise ValueError("Prior manifest digest mismatch")
    manifest = load_saved(content)
    names = set(manifest["artifacts"])
    if (
        manifest["kind"] != "monitor-v2"
        or manifest["state"] != "COMPLETE"
        or manifest["schema_version"] != 1
        or names not in (_FILES, _FILES | {"gate-request.json"})
    ):
        raise ValueError("Invalid prior monitor manifest")
    before = _directory_snapshot(path, names | {"manifest.json"})
    files, snapshots = {}, {"manifest.json": metadata}
    for name in names:
        data, snapshots[name] = _file_snapshot(path / name)
        if _artifact_info(data) != manifest["artifacts"][name]:
            raise ValueError("Prior monitor artifact mismatch")
        if name == "monitor.json":
            files[name] = data
    _verify_snapshot(path, before, snapshots)
    record = load_saved(files["monitor.json"])
    core = {k: v for k, v in record.items() if k not in _RECEIPT_FIELDS}
    if record["record_digest"] != digest(core) or manifest["decision_id"] != record["decision_id"]:
        raise ValueError("Prior monitor decision mismatch")
    return VerifiedBundle("monitor-v2", manifest, files, expected_digest)


def _child(root, name):
    if not isinstance(name, str) or Path(name).anchor or ".." in Path(name).parts:
        raise ValueError("Expected a local relative path")
    path = root / name
    if root not in path.parents or path.resolve() != path:
        raise ValueError("Redirected input path")
    return path


def _inputs(path, fields, provenance, key):
    content, _ = _file_snapshot(path)
    provenance[key] = sha256(content)
    data = load_saved(content)
    if (
        set(data) != fields
        or type(data["schema_version"]) is not int
        or data["schema_version"] != 1
    ):
        raise ValueError("Invalid local manifest fields")
    return data


def _history(path, provenance):
    data = _inputs(path, {"schema_version", "windows"}, provenance, "history_sha256")
    windows = data["windows"]
    if not isinstance(windows, list) or len(windows) > 256:
        raise ValueError("Expected at most 256 prior windows")
    history = []
    for item in windows:
        if not isinstance(item, dict) or set(item) != {"path", "digest"}:
            raise ValueError("Expected monitor manifest references")
        history.append(_history_bundle(_child(path.parent, item["path"]), item["digest"]))
    return tuple(history)


def _monitor_window(path, reference, provenance):
    from .temporal import WindowSpec, load_temporal

    content, _ = _file_snapshot(path)
    provenance["window_sha256"] = sha256(content)
    data = load_saved(content)
    replaces = data.pop("replaces", None)
    if (
        set(data) != {"schema_version", "start", "end", "snapshot"}
        or type(data["schema_version"]) is not int
        or data["schema_version"] != 1
        or (replaces is not None and not _is_sha256(replaces))
    ):
        raise ValueError("Unbound or invalid monitoring input")
    calendar = WindowSpec(data["start"], data["end"], reference.windows.test.block_days)
    window = load_temporal(_child(path.parent, data["snapshot"]), require_mature=False)
    provenance.update(snapshot_sha256=window.sha256, data_sha256=window.data_sha256)
    return window, calendar, replaces


def _publish(output, record, execution, request):
    from .v2_monitor_report import render_monitor

    report_html, markdown = render_monitor(record)
    files = {
        "monitor.json": record,
        "execution.json": execution,
        "report.html": report_html.encode(),
        "report.md": markdown.encode(),
    }
    if request is not None:
        files["gate-request.json"] = request
    for name, value in files.items():
        if isinstance(value, bytes):
            write_bytes(output / name, value)
        else:
            write_json(output / name, value)
    before = _directory_snapshot(output, set(files))
    artifacts, snapshots = {}, {}
    for name, value in files.items():
        data, snapshots[name] = _file_snapshot(output / name)
        expected = value if isinstance(value, bytes) else canonical_bytes(value) + b"\n"
        if data != expected:
            raise ValueError("Generated monitor artifact changed before sealing")
        artifacts[name] = _artifact_info(data)
    _verify_snapshot(output, before, snapshots)
    write_json(
        output / "manifest.json",
        {
            "schema_version": 1,
            "kind": "monitor-v2",
            "state": "COMPLETE",
            "decision_id": record["decision_id"],
            "artifacts": artifacts,
        },
    )


def run_monitor(
    reference_dir: Path,
    window_path: Path,
    history_path: Path,
    registry_path: Path,
    output_dir: Path,
    *,
    command=None,
) -> dict:
    """Replay, evaluate, atomically register, then publish the completion manifest last."""
    from .v2_registry import HistoryConflict, monitor_revision, register_request
    from .v2_temporal import replay_temporal_study

    root = Path.cwd() / "reports" / "runs"
    output, registry = output_dir.absolute(), registry_path.absolute()
    if any(root not in p.parents or p.resolve() != p for p in (output, registry)):
        raise ValueError("Monitoring records and registry require local reports/runs paths")
    if output == registry or output in registry.parents:
        raise ValueError("Registry must be outside the output directory")
    # Missing command inputs are execution errors. Invalid content in a supplied
    # snapshot is instead a recorded BLOCKED_DATA outcome.
    for path in (reference_dir, window_path, history_path):
        path.stat()
    output.mkdir(parents=True, exist_ok=False)
    provenance = {"code_sha256": code_fingerprint(), "gate_sha256": digest(GATE)}
    execution = {
        "command": command
        or [
            sys.executable,
            "-m",
            "motorclaimlab",
            "monitor-v2",
            "--reference",
            str(reference_dir),
            "--window",
            str(window_path),
            "--history",
            str(history_path),
            "--registry",
            str(registry_path),
            "--output",
            str(output_dir),
        ],
        "environment": _study_environment(),
        "started_at": datetime.now(UTC).isoformat(),
        "provenance": provenance,
        "limitations": (
            "Synthetic calendars. Replay fits only the original training window. "
            "No fitting on monitoring observations or deployment."
        ),
    }
    request = None
    try:
        phase = "INVALID_REFERENCE"
        reference = replay_temporal_study(reference_dir)
        provenance["reference_sha256"] = reference.study_digest
        phase = "INVALID_HISTORY"
        history = _history(history_path.absolute(), provenance)
        phase = "INVALID_WINDOW"
        window, calendar, replaces = _monitor_window(window_path.absolute(), reference, provenance)
        phase = "INVALID_TIMELINE"
        revision = (
            load_saved(history[0].artifacts["monitor.json"]).get("model_revision", 0)
            if history
            else monitor_revision(registry, reference.track)
        )
        decision = evaluate_window(
            reference,
            window,
            history,
            calendar=calendar,
            replaces=replaces,
            model_revision=revision,
        )
        phase = "OVERLAPPING_IDENTITIES"
        receipt = register_request(registry, decision)
        request = receipt.request
        aggregate = receipt.disposition(decision.aggregate)
        record = {
            **aggregate,
            "registered": True,
            "record_digest": digest(aggregate),
            "request_id": receipt.request_id,
            "issued": receipt.issued,
            "invalidated_request_id": receipt.invalidated_request_id,
        }
    except HistoryConflict as conflict:
        record = {
            **decision.aggregate,
            "registered": False,
            "status": "REVIEW",
            "reason": conflict.reason,
            "request_id": None,
            "issued": False,
        }
    except (KeyError, ValueError, TypeError, OverflowError, RecursionError):
        record = {
            "status": "BLOCKED_DATA",
            "reason": phase,
            "registered": False,
            "decision_id": digest({"reason": phase, "provenance": provenance}),
            "request_id": None,
        }
    record["exit_code"] = EXIT_CODE[record["status"]]
    execution.update(exit_code=record["exit_code"], state="COMPLETE")
    _publish(output, record, execution, request)
    return {key: record[key] for key in ("status", "exit_code", "decision_id", "request_id")}
