"""Build synthetic SQL receipts directly, without fitting or opening study files."""

import sqlite3
from contextlib import closing

import pytest

from motorclaimlab import v2_authority
from motorclaimlab.v2_bundle import canonical_bytes, digest
from motorclaimlab.v2_model_audit import verify_models

_TRACK = "claim_severity"
_SOURCE, _TARGET, _BINDING = "a" * 64, "b" * 64, "c" * 64
_EVIDENCE, _DECISION = "d" * 64, "e" * 64
_TIME = "2024-06-01T00:00:00+00:00"


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE gate_requests(request_id TEXT PRIMARY KEY, status TEXT)")
        db.executescript(v2_authority._SCHEMA)
        db.execute("INSERT INTO gate_requests VALUES ('private-request','OPEN')")
        db.executemany(
            "INSERT INTO reviewers VALUES (?,?)",
            [
                ("private-risk", "RISK"),
                ("private-owner", "PROMOTER"),
                ("private-audit", "ROLLBACK"),
            ],
        )
        yield db


def _audit(db):
    db.commit()
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    changes = db.total_changes
    result = verify_models(db)
    assert db.in_transaction and db.total_changes == changes
    return result


def _grant(db, action, actor="private-risk", *, tag=""):
    key = digest([action, actor, tag])
    db.execute(
        "INSERT INTO model_grants VALUES (?,?,?,?,?)",
        (key, actor, action, "2024-01-01T00:00:00Z", "2024-12-31T00:00:00Z"),
    )
    return key


def _event(db, key, step, grant=None, **details):
    if grant is None:
        grant = db.execute(
            "SELECT approval FROM model_candidates WHERE candidate_id=?", (key,)
        ).fetchone()[0]
    actor = db.execute("SELECT actor FROM model_grants WHERE approval=?", (grant,)).fetchone()[0]
    last = db.execute("SELECT fingerprint FROM model_events ORDER BY seq DESC LIMIT 1").fetchone()
    body = dict(
        candidate_id=key,
        approval=grant,
        actor=actor,
        action=step,
        occurred_at=_TIME,
        previous_event=last[0] if last else None,
        **details,
    )
    fingerprint = digest(body)
    db.execute(
        "INSERT INTO model_events(candidate_id,action,approval,receipt,fingerprint) "
        "VALUES(?,?,?,?,?)",
        (key, step, grant, canonical_bytes({**body, "event_digest": fingerprint}), fingerprint),
    )
    db.execute("UPDATE model_candidates SET state=? WHERE candidate_id=?", (step, key))
    return fingerprint


def _reserve(db, resume=None):
    grant = _grant(db, "RESUME" if resume else "TRAIN")
    key = digest({"binding": _BINDING, "approval": grant})
    db.execute("INSERT OR IGNORE INTO model_heads VALUES (?,?,0)", (_TRACK, _SOURCE))
    db.execute(
        "INSERT INTO model_candidates(candidate_id,request_id,approval,binding,track,history,"
        "revision,reference,source_path,state) VALUES (?,'private-request',?,?,?, ?,0,?,"
        "'private-path','RESERVED')",
        (key, grant, _BINDING, _TRACK, "f" * 64, _SOURCE),
    )
    receipt = _event(db, key, "RESERVED", grant, binding=_BINDING, resume_of=resume)
    return key, receipt


def _consume(db, key):
    db.execute(
        "UPDATE model_candidates SET decision=?,used_until=? WHERE candidate_id=?",
        (_DECISION, _TIME, key),
    )
    db.execute("INSERT INTO used_population VALUES (?,?)", (b"x" * 32, key))
    _event(db, key, "EVALUATING", decision=_DECISION, used_until=_TIME)


def _seal(db, key, state):
    db.execute(
        "UPDATE model_candidates SET target=?,evidence=? WHERE candidate_id=?",
        (_TARGET, _EVIDENCE, key),
    )
    _event(db, key, state, target=_TARGET, evidence=_EVIDENCE)


def _review(db, key, action, previous, champion, revision, state):
    grant = _grant(db, action, "private-audit" if action == "ROLLBACK" else "private-owner")
    _event(
        db,
        key,
        action,
        grant,
        previous=previous,
        champion=champion,
        revision=revision,
        evidence=_EVIDENCE,
        track=_TRACK,
        request_id="private-request",
    )
    db.execute("UPDATE model_candidates SET state=? WHERE candidate_id=?", (state, key))
    db.execute("UPDATE model_heads SET champion=?,revision=?", (champion, revision))


def test_provisioned_without_candidates_and_missing_schema_are_distinct(db):
    assert _audit(db) == {}
    with closing(sqlite3.connect(":memory:")) as missing, pytest.raises(sqlite3.Error):
        verify_models(missing)


@pytest.mark.parametrize("phase", ["RESERVED", "EVALUATING", "HELD", "HOLD"])
def test_live_states_and_operator_hold_are_valid_with_expired_grants(db, phase):
    key, _ = _reserve(db)
    if phase != "RESERVED":
        _consume(db, key)
    if phase in ("HELD", "HOLD"):
        _seal(db, key, "HELD")
    if phase == "HOLD":
        _review(db, key, "HOLD", _SOURCE, _SOURCE, 0, "CLOSED_HELD")
        db.execute("UPDATE gate_requests SET status='HELD'")
    count = {"RESERVED": 1, "EVALUATING": 2, "HELD": 3, "HOLD": 4}[phase]
    assert _audit(db) == {_TRACK: {"revision": 0, "candidates": 1, "model_events": count}}


def test_rollback_preserves_the_promoted_gate_receipt(db):
    key, _ = _reserve(db)
    _consume(db, key)
    _seal(db, key, "READY")
    _review(db, key, "PROMOTE", _SOURCE, _TARGET, 1, "PROMOTED")
    db.execute("UPDATE gate_requests SET status='PROMOTED'")
    _review(db, key, "ROLLBACK", _TARGET, _SOURCE, 2, "ROLLED_BACK")
    assert _audit(db) == {_TRACK: {"revision": 2, "candidates": 1, "model_events": 5}}


@pytest.mark.parametrize("extra", [b"short", "x" * 32])
def test_one_valid_token_does_not_hide_a_malformed_population_entry(db, extra):
    key, _ = _reserve(db)
    _consume(db, key)
    db.execute("INSERT INTO used_population VALUES (?,?)", (extra, key))
    with pytest.raises(ValueError, match="Inconsistent model review history"):
        _audit(db)


@pytest.mark.parametrize("stopped", [True, False])
def test_recovery_resume_failure_and_separate_disposition(db, stopped):
    first, reserved = _reserve(db)
    _event(
        db,
        first,
        "FAILED_BEFORE",
        _grant(db, "HOLD", "private-owner", tag="recover"),
        prior_state="RESERVED",
        recovery_of=reserved,
        process_stopped=stopped,
    )
    key, _ = _reserve(db, resume=first)
    _consume(db, key)
    failed = _event(db, key, "FAILED_AFTER", error_type="RuntimeError")
    _event(
        db,
        key,
        "CLOSED_HELD",
        _grant(db, "HOLD", "private-owner"),
        prior_state="FAILED_AFTER",
        recovery_of=failed,
        process_stopped=False,
    )
    db.execute("UPDATE gate_requests SET status='HELD'")
    if stopped:
        assert _audit(db) == {_TRACK: {"revision": 0, "candidates": 2, "model_events": 6}}
    else:
        with pytest.raises(ValueError):
            _audit(db)


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE model_heads SET champion='private-wrong'",
        "UPDATE model_heads SET revision=0",
        "UPDATE model_grants SET actor='private-risk' WHERE action='PROMOTE'",
        "UPDATE reviewers SET role='ROLLBACK' WHERE role='PROMOTER'",
        "UPDATE model_candidates SET state='READY'",
        "DELETE FROM used_population",
        "UPDATE gate_requests SET status='OPEN'",
        "UPDATE model_events SET receipt='{}' WHERE action='READY'",
    ],
)
def test_inconsistent_rows_never_report_identifiers(db, change):
    key, _ = _reserve(db)
    _consume(db, key)
    _seal(db, key, "READY")
    _review(db, key, "PROMOTE", _SOURCE, _TARGET, 1, "PROMOTED")
    db.execute("UPDATE gate_requests SET status='PROMOTED'")
    db.execute(change)
    with pytest.raises(ValueError) as error:
        _audit(db)
    assert "private-" not in str(error.value) and key not in str(error.value)


def test_consistent_hash_chain_cannot_skip_evaluation(db):
    key, _ = _reserve(db)
    _seal(db, key, "READY")
    with pytest.raises(ValueError):
        _audit(db)


def test_gate_closure_requires_a_corresponding_model_event(db):
    db.execute("UPDATE gate_requests SET status='HELD'")
    with pytest.raises(ValueError):
        _audit(db)
