"""One local SQLite writer per gate decision, with explicit correction ancestry."""

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from .saved_contract import load_saved
from .v2_bundle import canonical_bytes, digest

if TYPE_CHECKING:
    from .monitoring import MonitorDecision


class HistoryConflict(ValueError):
    """A concurrent run or correction changed the accepted history."""


@dataclass(frozen=True)
class RequestReceipt:
    request: dict | None
    issued: bool
    invalidated_request_id: str | None = None

    @property
    def request_id(self):
        return self.request["request_id"] if self.request is not None else None


_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS monitor_windows (
    seq INTEGER PRIMARY KEY,
    scope TEXT NOT NULL,
    decision_id TEXT NOT NULL UNIQUE,
    record_digest TEXT NOT NULL,
    window_start TEXT NOT NULL,
    window_end TEXT NOT NULL,
    superseded_by TEXT,
    request_id TEXT,
    invalidated_request_id TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS accepted_window ON monitor_windows(scope, window_start)
    WHERE superseded_by IS NULL;
CREATE TABLE IF NOT EXISTS monitor_identities (
    token BLOB NOT NULL, decision_id TEXT NOT NULL, PRIMARY KEY(token, decision_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS by_window ON monitor_identities(decision_id);
CREATE TABLE IF NOT EXISTS gate_requests (
    request_id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    episode_id TEXT NOT NULL,
    decision_id TEXT NOT NULL,
    status TEXT NOT NULL,
    payload BLOB NOT NULL,
    UNIQUE(scope, episode_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS open_request ON gate_requests(scope) WHERE status='OPEN';
CREATE TABLE IF NOT EXISTS gate_events (
    seq INTEGER PRIMARY KEY,
    occurred_at TEXT NOT NULL,
    request_id TEXT NOT NULL,
    decision_id TEXT NOT NULL,
    action TEXT NOT NULL
);
"""


def _event(db, request_id, decision_id, action):
    db.execute(
        "INSERT INTO gate_events(occurred_at, request_id, decision_id, action) VALUES (?,?,?,?)",
        (datetime.now(UTC).isoformat(), request_id, decision_id, action),
    )


def _supersede(db, record):
    scope, current = record["scope"], record["decision_id"]
    target = db.execute(
        "SELECT seq FROM monitor_windows WHERE scope=? AND decision_id=? "
        "AND window_start=? AND window_end=? AND superseded_by IS NULL",
        (scope, record["replaces_id"], record["start"], record["end"]),
    ).fetchone()
    if target is None:
        raise HistoryConflict("The original window is not active")
    # Later decisions depend on the corrected manifest and must be replayed in sequence.
    db.execute(
        "UPDATE monitor_windows SET superseded_by=? WHERE scope=? AND seq>=? "
        "AND superseded_by IS NULL",
        (current, scope, target[0]),
    )
    invalidated = db.execute(
        "UPDATE gate_requests SET status='INVALIDATED' WHERE scope=? AND status='OPEN' "
        "AND decision_id IN (SELECT decision_id FROM monitor_windows WHERE superseded_by=?) "
        "RETURNING request_id",
        (scope, current),
    ).fetchone()
    if invalidated is not None:
        _event(db, invalidated[0], current, "INVALIDATED")
        return invalidated[0]
    return None


def _request(db, record):
    scope, episode = record["scope"], record["episode_id"]
    previous = db.execute(
        "SELECT status,payload FROM gate_requests "
        "WHERE scope=? AND (episode_id=? OR status='OPEN') "
        "ORDER BY status='OPEN' DESC LIMIT 1",
        (scope, episode),
    ).fetchone()
    if previous is not None:
        if previous[0] != "OPEN":
            raise HistoryConflict("This episode has already been closed")
        return load_saved(previous[1]), False
    body = {
        "schema_version": 1,
        "scope": scope,
        "episode_id": episode,
        "decision_id": record["decision_id"],
        "record_digest": digest(record),
        "champion_digest": record["champion_digest"],
        "reference_digest": record["reference_digest"],
        "window_end": record["end"],
        "snapshot_as_of": record["snapshot_as_of"],
        "latest_label_at": record["latest_label_at"],
        "track": record["track"],
    }
    request_id = digest(body)
    payload = {**body, "request_id": request_id}
    db.execute(
        "INSERT INTO gate_requests(request_id,scope,episode_id,decision_id,status,payload) "
        "VALUES(?,?,?,?,'OPEN',?)",
        (request_id, scope, episode, record["decision_id"], canonical_bytes(payload)),
    )
    _event(db, request_id, record["decision_id"], "ISSUED")
    return payload, True


def _register(db, decision):
    record = decision.aggregate
    scope, current, fingerprint = record["scope"], decision.decision_id, digest(record)
    previous = db.execute(
        "SELECT record_digest,superseded_by,request_id,invalidated_request_id "
        "FROM monitor_windows WHERE decision_id=?",
        (current,),
    ).fetchone()
    if previous:
        if previous[0] != fingerprint or previous[1] is not None:
            raise HistoryConflict("The referenced decision was replaced or diverged")
        request = None
        if previous[2] is not None:
            saved = db.execute(
                "SELECT payload FROM gate_requests WHERE request_id=? AND status='OPEN'",
                (previous[2],),
            ).fetchone()
            if not saved:
                raise HistoryConflict("Gate request no longer open")
            request = load_saved(saved[0])
        return RequestReceipt(request, False, previous[3])

    accepted = db.execute(
        "SELECT decision_id,record_digest FROM monitor_windows WHERE scope=? "
        "AND superseded_by IS NULL ORDER BY seq",
        (scope,),
    ).fetchall()
    if tuple(accepted) != decision.history:
        raise HistoryConflict("Stale monitor history")
    invalidated = _supersede(db, record) if record["replaces_id"] else None
    # Only opaque digests of keys enter the restricted registry. Never publish a key list.
    db.executemany(
        "INSERT INTO monitor_identities(token,decision_id) VALUES (?,?)",
        ((token, current) for token in decision.identities),
    )
    overlap = db.execute(
        "SELECT 1 FROM monitor_identities AS new "
        "JOIN monitor_identities AS old ON new.token=old.token "
        "JOIN monitor_windows AS active ON active.decision_id=old.decision_id "
        "WHERE new.decision_id=? AND active.superseded_by IS NULL LIMIT 1",
        (current,),
    ).fetchone()
    if overlap:
        raise ValueError("Overlapping observation or policy group")
    request, issued = _request(db, record) if decision.request_eligible else (None, False)
    receipt = RequestReceipt(request, issued, invalidated)
    db.execute(
        "INSERT INTO monitor_windows(scope,decision_id,record_digest,window_start,window_end,"
        "request_id,invalidated_request_id) VALUES(?,?,?,?,?,?,?)",
        (
            scope,
            current,
            fingerprint,
            record["start"],
            record["end"],
            receipt.request_id,
            invalidated,
        ),
    )
    return receipt


def register_request(registry_path: Path, decision: "MonitorDecision") -> RequestReceipt:
    """Check the complete active chain and register the window and request atomically."""
    path = registry_path.absolute()
    if path.resolve() != path or (
        path.exists() and (not path.is_file() or path.stat().st_nlink != 1)
    ):
        raise ValueError("A local regular registry path is required")
    try:
        with closing(sqlite3.connect(path, timeout=30)) as db, db:
            tables = {
                row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")
            }
            required = {"monitor_windows", "monitor_identities", "gate_requests", "gate_events"}
            if tables and not required.issubset(tables):
                raise RuntimeError("Existing file is not a gate registry")
            db.executescript(_SCHEMA)
            return _register(db, decision)
    except sqlite3.Error as exc:
        raise RuntimeError("Local gate registry failed") from exc
