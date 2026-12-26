"""Approved synthetic retraining with a single-use holdout and a separate review."""

import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from . import v2_authority as authority
from .data import sha256_file
from .experiment import _git_commit, _study_environment, code_fingerprint
from .monitoring import _history_bundle
from .saved_contract import load_saved, sha256
from .temporal import _utc, chronological_split, load_temporal
from .v2_authority import event, local, read_payload, transaction, validate_events
from .v2_bundle import (
    _artifact_info,
    _directory_snapshot,
    _file_snapshot,
    _fingerprint,
    _is_sha256,
    _verify_snapshot,
    canonical_bytes,
    digest,
    load_bundle,
    write_bytes,
    write_json,
)
from .v2_candidate_report import render_candidate
from .v2_pair import GATES, compare_candidates
from .v2_registry import assert_fresh_window, history_digest, stable_identities
from .v2_study import _lockfile, _read_config
from .v2_temporal import (
    KIND,
    _execute_study,
    _settings,
    replay_temporal_study,
    validate_maturity,
)

provision_reviewer = authority.provision_reviewer
authorize = authority.authorize


def _now():
    return datetime.now(UTC)


def review_proposal(registry_path, candidate_dir, action, *, expires_at):
    from .v2_model_review import review_proposal as propose

    return propose(registry_path, candidate_dir, action, expires_at=expires_at)


def record_model_review(registry_path, review_path, *, output_dir=None):
    from .v2_model_review import record_model_review as review

    return review(registry_path, review_path, output_dir=output_dir)


@dataclass(frozen=True)
class _Inputs:
    request: dict
    fields: dict
    identities: tuple[bytes, ...]
    start: datetime
    used_until: str


def _issued_request(path):
    """Only the originating, completed monitor can be an approval basis."""
    if path.name != "gate-request.json":
        raise ValueError("Expected the issuing monitor request")
    request, request_sha = read_payload(path)
    manifest_sha = sha256(_file_snapshot(path.parent / "manifest.json")[0])
    monitor = _history_bundle(path.parent, manifest_sha)
    record = load_saved(monitor.artifacts["monitor.json"])
    # Re-exporting the origin after a failed publication sets issued=False. The bound
    # fields below identify that decision, and _basis checks its active OPEN request.
    if (
        type(record.get("issued")) is not bool
        or record.get("registered") is not True
        or record.get("status") != "RETRAIN_REQUESTED"
        or monitor.manifest["artifacts"].get(path.name, {}).get("sha256") != request_sha
        or request.get("request_id")
        != digest({k: v for k, v in request.items() if k != "request_id"})
        or any(
            request.get(k) != record.get(k)
            for k in (
                "request_id",
                "decision_id",
                "scope",
                "record_digest",
                "reference_digest",
                "champion_digest",
                "track",
                "episode_id",
            )
        )
    ):
        raise ValueError("The supplied bundle did not issue this request")
    return request, request_sha, manifest_sha


def _inputs(request_path, reference, input_path, config_path):
    request, request_sha, monitor_sha = _issued_request(local(request_path))
    if not isinstance(reference, (str, Path)):
        raise ValueError("A local reference study is required")
    study = local(reference)
    bundle = load_bundle(study, KIND)
    meta = bundle.manifest["metadata"]
    code, lock = code_fingerprint(), _lockfile()
    if (
        request["reference_digest"] != bundle.manifest_digest
        or request["champion_digest"] != meta["decision_digest"]
        or code != meta["code_sha256"]
        or not lock
        or lock != meta["lockfile_sha256"]
    ):
        raise ValueError("Request, study or execution environment mismatch")
    decision = load_saved(bundle.artifacts["policy-selection.json"])["decision"]
    snapshot = load_temporal(local(input_path), require_mature=True)
    raw, config_sha = _read_config(local(config_path))
    config, windows, severity = _settings(raw)
    if (
        snapshot.track != request["track"]
        or raw["track"] != snapshot.track
        or snapshot.schema_digest != decision["schema_digest"]
        or severity != decision["severity"]
        or config.capacity != decision["capacity"]
        or config.scenarios[0].to_dict() != decision["scenarios"][0]
    ):
        raise ValueError("Candidate and champion scoring contracts differ")
    if severity:
        validate_maturity(snapshot.frame, severity)
    chronological_split(snapshot, windows)
    fields = {
        "schema_version": 1,
        "track": snapshot.track,
        "request_id": request["request_id"],
        "request_sha256": request_sha,
        "monitor_manifest_sha256": monitor_sha,
        "reference": str(study),
        "reference_digest": bundle.manifest_digest,
        "champion_digest": request["champion_digest"],
        "source_sha256": snapshot.sha256,
        "data_sha256": snapshot.data_sha256,
        "config_sha256": config_sha,
        "code_sha256": code,
        "lockfile_sha256": lock,
        "gates_sha256": digest(GATES),
        "windows": windows.to_dict(),
    }
    return _Inputs(
        request,
        fields,
        stable_identities(snapshot.track, snapshot.frame),
        min(windows.train.start, snapshot.frame.score_at.min()),
        snapshot.snapshot_as_of.isoformat(),
    )


def _basis(db, inputs, *, fresh):
    """Read the latest authority, request, chronology and champion under one writer lock."""
    validate_events(db)
    request = inputs.request
    track = request["track"]
    row = db.execute(
        "SELECT g.payload FROM gate_requests g JOIN monitor_windows w USING(decision_id) "
        "WHERE g.request_id=? AND g.status='OPEN' AND w.superseded_by IS NULL "
        "AND w.scope=? AND w.record_digest=? AND w.request_id=g.request_id",
        (request["request_id"], request["scope"], request["record_digest"]),
    ).fetchone()
    if not row or row[0] != canonical_bytes(request):
        raise ValueError("Missing, changed or invalidated gate request")
    head = db.execute(
        "SELECT champion,revision FROM model_heads WHERE track=?", (track,)
    ).fetchone()
    if head and head[0] != request["reference_digest"]:
        raise ValueError("Champion has changed")
    if fresh:
        assert_fresh_window(db, track=track, start=inputs.start, identities=inputs.identities)
        if any(
            inputs.start <= _utc(r[0])
            for r in db.execute(
                "SELECT used_until FROM model_candidates WHERE track=? AND used_until IS NOT NULL",
                (track,),
            )
        ):
            raise ValueError("Previously used evaluation period")
        if not set(inputs.identities).isdisjoint(
            r[0] for r in db.execute("SELECT token FROM used_population")
        ):
            raise ValueError("Previously used candidate population")
    return {
        **inputs.fields,
        "history_digest": history_digest(db, track),
        "revision": head[1] if head else 0,
    }


def _proposal(basis, expires_at, resume_of):
    if resume_of is not None and not _is_sha256(resume_of):
        raise ValueError("Resumption requires the earlier candidate ID")
    return {
        **basis,
        "action": "TRAIN" if resume_of is None else "RESUME",
        "expires_at": _utc(expires_at).isoformat(),
        "resume_of": resume_of,
    }


def candidate_proposal(
    request_path, registry_path, reference, input_path, config_path, *, expires_at, resume_of=None
):
    """Create an unsigned proposal. The separately provisioned operator must grant it."""
    inputs = _inputs(request_path, reference, input_path, config_path)
    with transaction(registry_path) as db:
        return _proposal(_basis(db, inputs, fresh=True), expires_at, resume_of)


def _verify(db, inputs, approval, key, *, fresh=True):
    basis = _basis(db, inputs, fresh=fresh)
    expected = _proposal(basis, approval.get("expires_at"), approval.get("resume_of"))
    if digest(expected) != digest(approval):
        raise ValueError("Authorized proposal no longer matches this run")
    authority.check_grant(db, key, approval, _now())
    return digest(basis)


def _reserve(db, inputs, approval, key):
    binding = _verify(db, inputs, approval, key)
    request_id = approval["request_id"]
    prior = db.execute(
        "SELECT candidate_id,state,binding FROM model_candidates WHERE request_id=? "
        "ORDER BY rowid DESC LIMIT 1",
        (request_id,),
    ).fetchone()
    if approval["action"] == "RESUME":
        if not prior or tuple(prior) != (approval["resume_of"], "FAILED_BEFORE", binding):
            raise ValueError("Only an interrupted, unevaluated candidate may resume unchanged")
    elif prior and prior["state"] != "FAILED_AFTER":
        raise ValueError("This request is already reserved or requires explicit resumption")
    candidate_id = digest({"binding": binding, "approval": key})
    db.execute(
        "INSERT OR IGNORE INTO model_heads VALUES (?,?,0)",
        (approval["track"], approval["reference_digest"]),
    )
    db.execute(
        "INSERT INTO model_candidates(candidate_id,request_id,approval,binding,track,history,"
        "revision,reference,source_path,state) VALUES (?,?,?,?,?,?,?,?,?,'RESERVED')",
        (
            candidate_id,
            request_id,
            key,
            binding,
            approval["track"],
            approval["history_digest"],
            approval["revision"],
            approval["reference_digest"],
            approval["reference"],
        ),
    )
    event(db, candidate_id, "RESERVED", key, binding=binding, resume_of=approval["resume_of"])
    return candidate_id


def _consume(db, candidate_id, inputs, approval, key, decision_digest):
    binding = _verify(db, inputs, approval, key)
    updated = db.execute(
        "UPDATE model_candidates SET state='EVALUATING',used_until=?,decision=? "
        "WHERE candidate_id=? AND state='RESERVED' AND binding=? AND approval=?",
        (inputs.used_until, decision_digest, candidate_id, binding, key),
    )
    if updated.rowcount != 1:
        raise ValueError("Candidate reservation is no longer current")
    db.executemany(
        "INSERT INTO used_population VALUES (?,?)",
        ((token, candidate_id) for token in inputs.identities),
    )
    event(
        db, candidate_id, "EVALUATING", key, decision=decision_digest, used_until=inputs.used_until
    )


def _publish(output, record, execution):
    html, markdown = render_candidate(record)
    files = {
        "candidate-evaluation.json": canonical_bytes(record) + b"\n",
        "execution.json": canonical_bytes(execution) + b"\n",
        "report.html": html.encode(),
        "report.md": markdown.encode(),
    }
    for name, data in files.items():
        write_bytes(output / name, data)
    before = _directory_snapshot(output, {*files, "study"})
    snapshots = {"study": _fingerprint((output / "study").lstat())}
    if load_bundle(output / "study", KIND).manifest_digest != record["study_digest"]:
        raise ValueError("Candidate study changed before publication")
    for name, intended in files.items():
        data, snapshots[name] = _file_snapshot(output / name)
        if data != intended:
            raise ValueError("Candidate report changed before publication")
    _verify_snapshot(output, before, snapshots)
    seal = write_json(
        output / "manifest.json",
        {
            "schema_version": 1,
            "kind": "candidate-v2",
            "state": "COMPLETE",
            "candidate_id": record["candidate_id"],
            "study_digest": record["study_digest"],
            "artifacts": {k: _artifact_info(v) for k, v in files.items()},
        },
    )
    if _file_snapshot(output / "manifest.json")[0] != seal:
        raise ValueError("Candidate manifest changed before registration")
    return sha256(seal)


_RECOVERY_TRANSITIONS = {
    "RESERVED": "FAILED_BEFORE",
    "EVALUATING": "FAILED_AFTER",
    "FAILED_BEFORE": "CLOSED_HELD",
    "FAILED_AFTER": "CLOSED_HELD",
}


def _recovery(db, candidate_id, expected_state, expires_at):
    validate_events(db)
    if not _is_sha256(candidate_id) or not isinstance(expected_state, str):
        raise ValueError("Expected a registered candidate and its exact prior state")
    row = db.execute(
        "SELECT c.*,g.status,g.decision_id FROM model_candidates c "
        "JOIN gate_requests g USING(request_id) WHERE c.candidate_id=? AND "
        "c.rowid=(SELECT max(x.rowid) FROM model_candidates x WHERE x.request_id=c.request_id)",
        (candidate_id,),
    ).fetchone()
    last = db.execute(
        "SELECT action,fingerprint FROM model_events WHERE candidate_id=? "
        "ORDER BY seq DESC LIMIT 1",
        (candidate_id,),
    ).fetchone()
    target = _RECOVERY_TRANSITIONS.get(expected_state)
    if (
        row is None
        or not target
        or row["state"] != expected_state
        or not last
        or last["action"] != expected_state
        or candidate_id != digest({"binding": row["binding"], "approval": row["approval"]})
        or (target == "CLOSED_HELD" and row["status"] != "OPEN")
    ):
        raise ValueError("Candidate is not eligible for this recovery transition")
    consumed = expected_state in ("EVALUATING", "FAILED_AFTER")
    previous = db.execute(
        "SELECT 1 FROM used_population WHERE candidate_id=? LIMIT 1",
        (candidate_id,),
    ).fetchone()
    if (
        bool(previous) != consumed
        or (row["used_until"] is not None) != consumed
        or (row["decision"] is not None) != consumed
    ):
        raise ValueError("Recovery cannot establish holdout consumption")
    return {
        "schema_version": 1,
        "action": "HOLD",
        "purpose": "RECOVERY",
        "candidate_id": candidate_id,
        "request_id": row["request_id"],
        "request_status": row["status"],
        "monitor_decision": row["decision_id"],
        "history_digest": history_digest(db, row["track"]),
        "previous_event": last["fingerprint"],
        "expected_state": expected_state,
        "target": target,
        "expires_at": _utc(expires_at).isoformat(),
    }


def recovery_proposal(registry_path, candidate_id, expected_state, *, expires_at):
    """Prepare a separately authorized recovery or disposition of the latest failed attempt."""
    with transaction(registry_path) as db:
        return _recovery(db, candidate_id, expected_state, expires_at)


def recover_candidate(registry_path, approval_path, *, process_stopped=False):
    """Trusted operator only. Never release an evaluated population or change the champion."""
    from .v2_registry import _event

    approval, key = read_payload(approval_path)
    candidate_id, expected = approval.get("candidate_id"), approval.get("expected_state")
    with transaction(registry_path) as db:
        proposal = _recovery(db, candidate_id, expected, approval.get("expires_at"))
        if digest(approval) != digest(proposal):
            raise ValueError("Recovery approval no longer matches this reservation")
        authority.check_grant(db, key, approval, _now())
        target = proposal["target"]
        if target == "CLOSED_HELD":
            request = proposal["request_id"]
            db.execute("UPDATE gate_requests SET status='HELD' WHERE request_id=?", (request,))
            _event(db, request, proposal["monitor_decision"], "HELD")
        elif process_stopped is not True:
            raise ValueError("An operator must confirm that the original process has terminated")
        db.execute(
            "UPDATE model_candidates SET state=? WHERE candidate_id=?", (target, candidate_id)
        )
        return event(
            db,
            candidate_id,
            target,
            key,
            recovery_of=proposal["previous_event"],
            prior_state=expected,
            process_stopped=process_stopped is True,
        )


def run_candidate(request_path, approval_path, registry_path, input_path, config_path, output_dir):
    """Refit exactly once after approval and durably consume before looking at test scores."""
    output = local(output_dir)
    approval, key = read_payload(approval_path)
    inputs = _inputs(request_path, approval.get("reference"), input_path, config_path)
    study = Path(inputs.fields["reference"])
    if output.is_relative_to(study) or output.is_relative_to(local(request_path).parent):
        raise ValueError("Candidate outputs must not alter their parent evidence")
    output.mkdir(parents=True, exist_ok=False)
    started = _now()
    with transaction(registry_path) as db:
        candidate_id = _reserve(db, inputs, approval, key)

    def verify_files():
        if (
            read_payload(approval_path)[1] != key
            or sha256_file(input_path) != approval["source_sha256"]
            or sha256_file(config_path) != approval["config_sha256"]
            or _issued_request(local(request_path))[1:]
            != (approval["request_sha256"], approval["monitor_manifest_sha256"])
            or load_bundle(study, KIND).manifest_digest != approval["reference_digest"]
            or code_fingerprint() != approval["code_sha256"]
            or _lockfile() != approval["lockfile_sha256"]
            or digest(GATES) != approval["gates_sha256"]
        ):
            raise ValueError("Approved evidence changed during execution")

    def before_test(decision_digest):
        verify_files()
        with transaction(registry_path) as db:
            _consume(db, candidate_id, inputs, approval, key, decision_digest)

    try:
        champion = replay_temporal_study(
            study, expected_manifest_digest=approval["reference_digest"]
        )
        verify_files()
        with transaction(registry_path) as db:
            _verify(db, inputs, approval, key)
        _, candidate = _execute_study(
            input_path,
            config_path,
            output / "study",
            expected_config_sha256=approval["config_sha256"],
            expected_source_sha256=approval["source_sha256"],
            before_test=before_test,
        )
        comparison = compare_candidates(
            champion, candidate, candidate.partitions["test"], candidate.windows.test
        )
        status, exit_code = ("READY", 0) if comparison["eligible"] else ("HELD", 2)
        record = {
            "schema_version": 1,
            "candidate_id": candidate_id,
            "request_id": approval["request_id"],
            "track": approval["track"],
            "reference_digest": champion.study_digest,
            "champion_digest": champion.decision_digest,
            "study_digest": candidate.study_digest,
            "decision_digest": candidate.decision_digest,
            "approval_sha256": key,
            "history_digest": approval["history_digest"],
            "comparison": comparison,
            "status": status,
        }
        execution = {
            "command": [
                sys.executable,
                "-m",
                "motorclaimlab",
                "candidate-v2",
                "--request",
                str(request_path),
                "--approval",
                str(approval_path),
                "--registry",
                str(registry_path),
                "--input",
                str(input_path),
                "--config",
                str(config_path),
                "--output",
                str(output_dir),
            ],
            "started_at_utc": started.isoformat(),
            "finished_at_utc": _now().isoformat(),
            "working_directory": str(Path.cwd()),
            "environment": _study_environment(),
            "git_commit": _git_commit(),
            "exit_code": exit_code,
            "approval": approval,
            "limitations": ["Synthetic retrospective study only. No automatic model promotion."],
        }
        verify_files()
        evidence = _publish(output, record, execution)
        with transaction(registry_path) as db:
            binding = _verify(db, inputs, approval, key, fresh=False)
            updated = db.execute(
                "UPDATE model_candidates SET state=?,target=?,evidence=? "
                "WHERE candidate_id=? AND state='EVALUATING' AND binding=? AND decision=?",
                (
                    status,
                    candidate.study_digest,
                    evidence,
                    candidate_id,
                    binding,
                    candidate.decision_digest,
                ),
            )
            if updated.rowcount != 1:
                raise ValueError("Candidate evaluation lost its reservation")
            event(db, candidate_id, status, key, target=candidate.study_digest, evidence=evidence)
    except (Exception, KeyboardInterrupt) as error:
        with transaction(registry_path) as db:
            state = db.execute(
                "SELECT state FROM model_candidates WHERE candidate_id=?", (candidate_id,)
            ).fetchone()[0]
            status = "FAILED_BEFORE" if state == "RESERVED" else "FAILED_AFTER"
            db.execute(
                "UPDATE model_candidates SET state=? WHERE candidate_id=?", (status, candidate_id)
            )
            event(db, candidate_id, status, key, error_type=type(error).__name__)
        write_json(
            output / "failure.json",
            {
                "candidate_id": candidate_id,
                "status": status,
                "exit_code": 1,
                "error_type": type(error).__name__,
                "approval_sha256": key,
            },
        )
        raise
    return {
        "status": status,
        "candidate_id": candidate_id,
        "manifest_sha256": evidence,
        "exit_code": exit_code,
        "report": str(output / "report.html"),
    }
