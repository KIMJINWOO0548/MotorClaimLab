"""One local SQLite writer per gate decision, with explicit correction ancestry."""

import hashlib
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from .saved_contract import load_saved, sha256
from .temporal import TRACKS, _utc
from .v2_bundle import canonical_bytes, digest

if TYPE_CHECKING:
    from .monitoring import MonitorDecision


class HistoryConflict(ValueError):
    """A concurrent run or correction changed the accepted history."""

    reason = "HISTORY_CONFLICT"


class StaleReference(HistoryConflict):
    """This track has moved to another champion or model revision."""

    reason = "STALE_REFERENCE"


@dataclass(frozen=True)
class RequestReceipt:
    request: dict | None
    issued: bool
    invalidated_request_id: str | None = None
    reason: str | None = None

    def disposition(self, record):
        """Bind the effective status to the registry and the published aggregate alike."""
        if self.reason is None:
            return record
        return {**record, "status": "REVIEW", "reason": self.reason}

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
CREATE TABLE IF NOT EXISTS monitor_reviews (
    decision_id TEXT PRIMARY KEY REFERENCES monitor_windows(decision_id),
    reason TEXT NOT NULL CHECK(reason IN ('EPISODE_CLOSED','OPEN_REQUEST_EXISTS'))
);
CREATE TABLE IF NOT EXISTS monitor_identities (
    token BLOB NOT NULL, decision_id TEXT NOT NULL, PRIMARY KEY(token, decision_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS by_window ON monitor_identities(decision_id);
CREATE TABLE IF NOT EXISTS monitor_sources (
    reference_digest TEXT PRIMARY KEY, tokens BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS monitor_lineage (
    decision_id TEXT PRIMARY KEY, track TEXT NOT NULL,
    champion_digest TEXT NOT NULL, reference_digest TEXT NOT NULL,
    reference_as_of TEXT NOT NULL, snapshot_as_of TEXT NOT NULL,
    latest_label_at TEXT, checksum TEXT NOT NULL
);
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


def stable_identities(track, frame) -> tuple[bytes, ...]:
    """Private comparison keys survive study reruns and input reordering."""
    if track not in TRACKS:
        raise ValueError("Unknown temporal track")
    fields = ("observation_id", "group_id")
    if track == "temporal_frequency":
        fields += ("IDpol",)
    return tuple(
        sorted(
            hashlib.sha256(f"{track}:{field}:{key}".encode()).digest()
            for field in fields
            for key in frame[field].unique()
        )
    )


def _save_lineage(db, decision, fingerprint):
    record = decision.aggregate
    source = b"".join(decision.source_identities)
    reference = record["reference_digest"]
    db.execute(
        "INSERT OR IGNORE INTO monitor_sources(reference_digest,tokens) VALUES (?,?)",
        (reference, source),
    )
    fields = (
        decision.decision_id,
        record["track"],
        record["champion_digest"],
        reference,
        decision.source_as_of,
        record["snapshot_as_of"],
        record["latest_label_at"],
    )
    checksum = digest(
        (
            fields,
            record["scope"],
            record["end"],
            fingerprint,
            sha256(source),
            sha256(b"".join(decision.identities)),
        )
    )
    db.execute(
        "INSERT INTO monitor_lineage(decision_id,track,champion_digest,reference_digest,"
        "reference_as_of,snapshot_as_of,latest_label_at,checksum) VALUES (?,?,?,?,?,?,?,?)",
        (*fields, checksum),
    )


def _checked_history(db, track, *, start=None, identities=()):
    """Include retracted windows and the whole source, even rows excluded from splits."""
    chain, seen = [], {}
    incoming = set(identities)
    try:
        if db.execute(
            "SELECT 1 FROM monitor_lineage l LEFT JOIN monitor_windows w USING(decision_id) "
            "WHERE w.decision_id IS NULL LIMIT 1"
        ).fetchone():
            raise ValueError("Orphaned monitoring evidence")
        rows = db.execute(
            "SELECT w.decision_id,l.track,l.champion_digest,l.reference_digest,"
            "l.reference_as_of,l.snapshot_as_of,l.latest_label_at,w.scope,w.window_end,"
            "w.record_digest,w.superseded_by,l.checksum "
            "FROM monitor_windows w LEFT JOIN monitor_lineage l USING(decision_id) "
            "ORDER BY w.seq"
        )
        for row in rows:
            fields = tuple(row[:7])
            current, kind, _, reference, source_at, snapshot_at, label_at = fields
            scope, end, fingerprint, replaced, checksum = row[7:]
            if kind not in TRACKS:
                raise ValueError("Missing monitoring lineage")
            if (
                kind == track
                and start is not None
                and any(
                    start <= _utc(value)
                    for value in (end, source_at, snapshot_at, label_at)
                    if value is not None
                )
            ):
                raise ValueError("Holdout must follow all monitoring evidence")
            if reference not in seen:
                saved = db.execute(
                    "SELECT tokens FROM monitor_sources WHERE reference_digest=?", (reference,)
                ).fetchone()
                if not saved or not isinstance(saved[0], bytes) or not saved[0]:
                    raise ValueError("Missing study population")
                source = saved[0]
                if (
                    kind == track
                    and incoming
                    and any(source[i : i + 32] in incoming for i in range(0, len(source), 32))
                ):
                    raise ValueError("Holdout overlaps the original study")
                seen[reference] = sha256(source)
            tokens = tuple(
                item[0]
                for item in db.execute(
                    "SELECT token FROM monitor_identities WHERE decision_id=? ORDER BY token",
                    (current,),
                )
            )
            if kind == track and not incoming.isdisjoint(tokens):
                raise ValueError("Holdout overlaps a monitoring window")
            if checksum != digest(
                (
                    fields,
                    scope,
                    end,
                    fingerprint,
                    seen[reference],
                    sha256(b"".join(tokens)),
                )
            ):
                raise ValueError("Monitoring evidence changed")
            if kind == track:
                chain.append((checksum, replaced))
    except sqlite3.OperationalError as exc:
        raise ValueError("Cannot verify monitoring lineage") from exc
    if not chain:
        raise ValueError("No monitoring evidence for this track")
    return digest(chain)


def history_digest(db, track) -> str:
    """Anchor the complete history observed in the caller's registry transaction."""
    return _checked_history(db, track)


def assert_fresh_window(db, *, track, start, identities) -> None:
    """Reject previously seen identities and dates before scoring a new holdout."""
    if not identities or any(not isinstance(key, bytes) or len(key) != 32 for key in identities):
        raise ValueError("Expected non-empty stable holdout identities")
    _checked_history(db, track, start=_utc(start), identities=identities)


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


def _request(db, record, invalidated):
    scope, episode = record["scope"], record["episode_id"]
    previous = db.execute(
        "SELECT status,payload,episode_id FROM gate_requests "
        "WHERE scope=? AND (episode_id=? OR status='OPEN') "
        "ORDER BY episode_id=? DESC LIMIT 1",
        (scope, episode, episode),
    ).fetchone()
    if previous is not None:
        status, payload, prior_episode = previous
        if prior_episode != episode:
            return RequestReceipt(None, False, invalidated, "OPEN_REQUEST_EXISTS")
        if status in ("HELD", "PROMOTED"):
            return RequestReceipt(None, False, invalidated, "EPISODE_CLOSED")
        if status != "OPEN":
            raise HistoryConflict("Gate request superseded")
        return RequestReceipt(load_saved(payload), False, invalidated)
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
    return RequestReceipt(payload, True, invalidated)


def _head(db, track):
    # A registry without candidate approvals has no model_heads table yet.
    if not db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='model_heads'"
    ).fetchone():
        return None
    return db.execute(
        "SELECT champion,revision FROM model_heads WHERE track=?", (track,)
    ).fetchone()


def _local_registry(path):
    path = path.absolute()
    if path.resolve() != path or (
        path.exists() and (not path.is_file() or path.stat().st_nlink != 1)
    ):
        raise ValueError("A local regular registry path is required")
    return path


def monitor_revision(registry_path: Path, track: str) -> int:
    """Read the epoch for a fresh chain. Registration rechecks it under the writer lock."""
    path = _local_registry(registry_path)
    if not path.exists():
        return 0
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30)) as db:
            head = _head(db, track)
            return head[1] if head else 0
    except sqlite3.Error as exc:
        raise RuntimeError("Local gate registry failed") from exc


def _register(db, decision):
    record = decision.aggregate
    scope, current = record["scope"], decision.decision_id
    head = _head(db, record["track"])
    if (head is not None and head[0] != record["reference_digest"]) or record.get(
        "model_revision", 0
    ) != (head[1] if head else 0):
        raise StaleReference("The active study or model revision changed")
    previous = db.execute(
        "SELECT record_digest,superseded_by,request_id,invalidated_request_id,reason "
        "FROM monitor_windows LEFT JOIN monitor_reviews USING(decision_id) WHERE decision_id=?",
        (current,),
    ).fetchone()
    if previous:
        if previous[1] is not None:
            raise HistoryConflict("The referenced decision was replaced")
        request = None
        if previous[2] is not None:
            saved = db.execute(
                "SELECT payload FROM gate_requests WHERE request_id=? AND status='OPEN'",
                (previous[2],),
            ).fetchone()
            if not saved:
                raise HistoryConflict("Gate request no longer open")
            request = load_saved(saved[0])
        receipt = RequestReceipt(request, False, previous[3], previous[4])
        if previous[0] != digest(receipt.disposition(record)):
            raise HistoryConflict("The referenced decision diverged")
        return receipt

    # Switching models resets the streak, never the clock or observed population.
    if (
        head
        and head[1]
        and db.execute(
            "SELECT 1 FROM monitor_windows w JOIN monitor_lineage l USING(decision_id) "
            "WHERE l.track=? AND w.scope<>? AND w.window_end>? LIMIT 1",
            (record["track"], scope, record["start"]),
        ).fetchone()
    ):
        raise HistoryConflict("A new model chain must follow earlier windows on this track")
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
        "LEFT JOIN monitor_lineage prior ON prior.decision_id=active.decision_id "
        "WHERE new.decision_id=? AND ((active.scope=? AND active.superseded_by IS NULL) "
        "OR (? > 0 AND prior.track=? AND active.scope<>?)) LIMIT 1",
        (current, scope, record.get("model_revision", 0), record["track"], scope),
    ).fetchone()
    if overlap:
        raise ValueError("Overlapping observation or policy group")
    receipt = (
        _request(db, record, invalidated)
        if decision.request_eligible
        else RequestReceipt(None, False, invalidated)
    )
    fingerprint = digest(receipt.disposition(record))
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
    if receipt.reason:
        db.execute("INSERT INTO monitor_reviews VALUES (?,?)", (current, receipt.reason))
    _save_lineage(db, decision, fingerprint)
    return receipt


def register_request(registry_path: Path, decision: "MonitorDecision") -> RequestReceipt:
    """Check the complete active chain and register the window and request atomically."""
    path = _local_registry(registry_path)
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
