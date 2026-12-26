"""Separate local authorization for holding, promoting or reverting synthetic studies."""

from .saved_contract import load_saved, sha256
from .v2_authority import check_grant, event, local, read_payload, transaction, validate_events
from .v2_bundle import (
    _artifact_info,
    _directory_snapshot,
    _file_snapshot,
    _fingerprint,
    _verify_snapshot,
    canonical_bytes,
    digest,
    load_bundle,
    write_json,
)
from .v2_registry import _event, history_digest
from .v2_temporal import KIND

_FILES = {"candidate-evaluation.json", "execution.json", "report.html", "report.md"}
_ACTIONS = {"PROMOTE", "HOLD", "ROLLBACK"}


def _evidence(db, root):
    """Read only registered evidence and bind both source and candidate study seals."""
    before = _directory_snapshot(root, _FILES | {"study", "manifest.json"})
    raw, info = _file_snapshot(root / "manifest.json")
    row = db.execute("SELECT * FROM model_candidates WHERE evidence=?", (sha256(raw),)).fetchone()
    if row is None:
        raise ValueError("No registered candidate evidence")
    snapshots = {"manifest.json": info, "study": _fingerprint((root / "study").lstat())}
    artifacts = {}
    for name in sorted(_FILES):
        artifacts[name], snapshots[name] = _file_snapshot(root / name)
    manifest = {
        "schema_version": 1,
        "kind": "candidate-v2",
        "state": "COMPLETE",
        "candidate_id": row["candidate_id"],
        "study_digest": row["target"],
        "artifacts": {k: _artifact_info(v) for k, v in artifacts.items()},
    }
    if load_saved(raw) != manifest:
        raise ValueError("Candidate evidence has changed")
    reference = load_bundle(local(row["source_path"]), KIND)
    nested = load_bundle(root / "study", KIND)
    record = load_saved(artifacts["candidate-evaluation.json"])
    completion = db.execute(
        "SELECT receipt FROM model_events WHERE candidate_id=? AND action IN ('READY','HELD')",
        (row["candidate_id"],),
    ).fetchone()
    if not completion:
        raise ValueError("Missing candidate completion event")
    seal = load_saved(completion["receipt"])
    if (
        seal["target"] != row["target"]
        or seal["evidence"] != row["evidence"]
        or seal["approval"] != row["approval"]
        or seal["action"] != record["status"]
    ):
        raise ValueError("Candidate completion event does not match the evidence")
    expected = {
        "schema_version": 1,
        "candidate_id": row["candidate_id"],
        "request_id": row["request_id"],
        "track": row["track"],
        "reference_digest": row["reference"],
        "study_digest": row["target"],
        "champion_digest": reference.manifest["metadata"]["decision_digest"],
        "decision_digest": row["decision"],
        "approval_sha256": row["approval"],
        "history_digest": row["history"],
    }
    if (
        reference.manifest_digest != row["reference"]
        or nested.manifest_digest != row["target"]
        or nested.manifest["metadata"]["decision_digest"] != row["decision"]
        or any(record.get(k) != v for k, v in expected.items())
    ):
        raise ValueError("Candidate or reference differs from the registered study")
    _verify_snapshot(root, before, snapshots)
    return row, record, seal["actor"]


def _proposal(db, root, row, action, expires_at):
    if not isinstance(action, str) or action not in _ACTIONS:
        raise ValueError("Unsupported review action")
    current = db.execute(
        "SELECT champion,revision FROM model_heads WHERE track=?", (row["track"],)
    ).fetchone()
    if current is None:
        raise ValueError("The study has no registered champion")
    target = {"HOLD": row["reference"], "PROMOTE": row["target"], "ROLLBACK": row["reference"]}
    return {
        "schema_version": 1,
        "action": action,
        "candidate_dir": str(root),
        "candidate_id": row["candidate_id"],
        "request_id": row["request_id"],
        "evidence_sha256": row["evidence"],
        "track": row["track"],
        "expected_champion": current["champion"],
        "revision": current["revision"],
        "target": target[action],
        "expires_at": expires_at,
    }


def review_proposal(registry_path, candidate_dir, action, *, expires_at):
    """Prepare an untrusted proposal. Only a corresponding operator grant authorizes it."""
    root = local(candidate_dir)
    with transaction(registry_path) as db:
        validate_events(db)
        row, _, _ = _evidence(db, root)
        return _proposal(db, root, row, action, expires_at)


def _validate_rollback(db, row, payload, actor):
    basis = db.execute(
        "SELECT receipt FROM model_events WHERE candidate_id=? AND action='PROMOTE'",
        (row["candidate_id"],),
    ).fetchone()
    if row["state"] != "PROMOTED" or not basis:
        raise ValueError("No reversible promotion exists")
    promotion = load_saved(basis["receipt"])
    if (
        promotion["actor"] == actor
        or promotion["champion"] != row["target"]
        or promotion["previous"] != row["reference"]
        or promotion["evidence"] != row["evidence"]
        or payload["expected_champion"] != promotion["champion"]
    ):
        raise ValueError("Rollback requires a separate reviewer and the exact predecessor")


def _close_request(db, row, payload, record):
    action = payload["action"]
    request = db.execute(
        "SELECT * FROM gate_requests WHERE request_id=? AND status='OPEN'",
        (row["request_id"],),
    ).fetchone()
    if (
        row["state"] not in ("READY", "HELD")
        or record["status"] != row["state"]
        or payload["expected_champion"] != row["reference"]
        or payload["revision"] != row["revision"]
        or not request
    ):
        raise ValueError("The request, candidate or current champion has changed")
    original = load_saved(request["payload"])
    if (
        original.pop("request_id") != row["request_id"]
        or digest(original) != row["request_id"]
        or original["decision_id"] != request["decision_id"]
        or original["reference_digest"] != row["reference"]
    ):
        raise ValueError("The original gate request no longer verifies")
    if action == "PROMOTE":
        metrics = record["comparison"]
        if (
            row["state"] != "READY"
            or metrics["eligible"] is not True
            or not metrics["checks"]
            or not all(v is True for v in metrics["checks"].values())
            or history_digest(db, row["track"]) != row["history"]
        ):
            raise ValueError("Ineligible result or newer monitoring history")
    status = "PROMOTED" if action == "PROMOTE" else "HELD"
    db.execute("UPDATE gate_requests SET status=? WHERE request_id=?", (status, row["request_id"]))
    _event(db, row["request_id"], request["decision_id"], status)


def _apply(db, payload, approval, row, record, actor):
    action = payload["action"]
    if action == "ROLLBACK":
        _validate_rollback(db, row, payload, actor)
    else:
        _close_request(db, row, payload, record)
    if action != "HOLD":
        # Open requests cannot follow a retired model into another revision, even on rollback.
        retired = db.execute(
            "UPDATE gate_requests SET status='INVALIDATED' WHERE status='OPEN' AND "
            "decision_id IN (SELECT decision_id FROM monitor_lineage WHERE track=?) "
            "RETURNING request_id,decision_id",
            (row["track"],),
        ).fetchall()
        for request_id, decision_id in retired:
            _event(db, request_id, decision_id, "INVALIDATED")
    revision = payload["revision"] + int(action != "HOLD")
    state = {"PROMOTE": "PROMOTED", "HOLD": "CLOSED_HELD", "ROLLBACK": "ROLLED_BACK"}[action]
    db.execute(
        "UPDATE model_candidates SET state=? WHERE candidate_id=?", (state, row["candidate_id"])
    )
    db.execute(
        "UPDATE model_heads SET champion=?, revision=? WHERE track=?",
        (payload["target"], revision, row["track"]),
    )
    return event(
        db,
        row["candidate_id"],
        action,
        approval,
        track=row["track"],
        previous=payload["expected_champion"],
        champion=payload["target"],
        revision=revision,
        request_id=row["request_id"],
        evidence=row["evidence"],
    )


def _publish(output, receipt):
    intended = write_json(output / "review.json", receipt)
    content, _ = _file_snapshot(output / "review.json")
    if content != intended:
        raise ValueError("The exported review changed before completion")
    _directory_snapshot(output, {"review.json"})
    seal = write_json(
        output / "manifest.json",
        {
            "schema_version": 1,
            "kind": "review-v2",
            "state": "COMPLETE",
            "event_digest": receipt["event_digest"],
            "artifacts": {"review.json": _artifact_info(content)},
        },
    )
    if _file_snapshot(output / "manifest.json")[0] != seal:
        raise ValueError("The exported seal changed during publication")


def record_model_review(registry_path, review_path, *, output_dir=None):
    """Apply a single authorized transition or re-export its immutable receipt."""
    from . import v2_candidate

    payload, approval = read_payload(review_path)
    output = local(output_dir) if output_dir is not None else None
    with transaction(registry_path) as db:
        validate_events(db)
        actor = check_grant(db, approval, payload, v2_candidate._now())
        if not isinstance(payload.get("candidate_dir"), str):
            raise ValueError("Missing candidate directory")
        root = local(payload["candidate_dir"])
        row, record, risk_actor = _evidence(db, root)
        if actor == risk_actor:
            raise ValueError("Training and review require separate principals")
        prior = db.execute(
            "SELECT receipt FROM model_events WHERE approval=? AND action=?",
            (approval, payload["action"]),
        ).fetchone()
        if prior:
            receipt = load_saved(prior["receipt"])
        else:
            expected = _proposal(db, root, row, payload["action"], payload["expires_at"])
            if canonical_bytes(payload) != canonical_bytes(expected):
                raise ValueError("The submitted transition does not match the current basis")
            receipt = _apply(db, payload, approval, row, record, actor)
            # A SQLite writer lock excludes other decisions, not changes on disk.
            # Recheck late so a changed artifact or expired grant rolls back the whole event.
            current, _, _ = _evidence(db, root)
            if current["evidence"] != row["evidence"] or read_payload(review_path)[1] != approval:
                raise ValueError("Candidate evidence or review approval changed")
            check_grant(db, approval, payload, v2_candidate._now())
        if output is not None:
            if root in output.parents or local(row["source_path"]) in output.parents:
                raise ValueError("Review output cannot modify sealed evidence")
            output.mkdir(parents=True, exist_ok=False)
    # A failed export leaves a committed receipt that the same grant can recover.
    if output is not None:
        _publish(output, receipt)
    return receipt
