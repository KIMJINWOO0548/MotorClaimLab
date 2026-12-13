"""Local synthetic reviewer grants, reservations and append-only decision receipts.

Provisioning and approval are trusted operator calls. They are not CLI inputs.
The registry must be protected by the research administrator.
"""

import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .saved_contract import load_saved, sha256
from .temporal import _utc
from .v2_bundle import _file_snapshot, canonical_bytes, digest

ROLES = {
    "TRAIN": "RISK",
    "RESUME": "RISK",
    "PROMOTE": "PROMOTER",
    "HOLD": "PROMOTER",
    "ROLLBACK": "ROLLBACK",
}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS reviewers(
    actor TEXT PRIMARY KEY, role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_grants(
    approval TEXT PRIMARY KEY, actor TEXT NOT NULL REFERENCES reviewers, action TEXT NOT NULL,
    granted_at TEXT NOT NULL, expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_heads(
    track TEXT PRIMARY KEY, champion TEXT NOT NULL, revision INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS model_candidates(
    candidate_id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES gate_requests,
    approval TEXT NOT NULL UNIQUE REFERENCES model_grants, binding TEXT NOT NULL,
    track TEXT NOT NULL, history TEXT NOT NULL, revision INTEGER NOT NULL,
    reference TEXT NOT NULL, source_path TEXT NOT NULL, state TEXT NOT NULL,
    used_until TEXT, decision TEXT, target TEXT, evidence TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS active_candidate ON model_candidates(request_id)
    WHERE state IN ('RESERVED','EVALUATING','READY');
CREATE TABLE IF NOT EXISTS used_population(
    token BLOB PRIMARY KEY, candidate_id TEXT NOT NULL REFERENCES model_candidates
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS model_events(
    seq INTEGER PRIMARY KEY, candidate_id TEXT NOT NULL REFERENCES model_candidates,
    action TEXT NOT NULL, approval TEXT NOT NULL REFERENCES model_grants,
    receipt BLOB NOT NULL, fingerprint TEXT NOT NULL UNIQUE, UNIQUE(approval,action)
);
"""


def local(path):
    path = Path(path).absolute()
    root = Path.cwd() / "reports" / "runs"
    if root not in path.parents or path.resolve() != path:
        raise ValueError("Expected a local reports/runs path without redirection")
    return path


def read_payload(path):
    data, _ = _file_snapshot(local(path))
    payload = load_saved(data)
    if not isinstance(payload, dict):
        raise ValueError("Expected a JSON object")
    return payload, sha256(data)


@contextmanager
def transaction(registry, *, provision=False):
    """Never initialize a foreign or missing file from a submitted request."""
    path = local(registry)
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("A regular monitoring registry is required")
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=30)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            if (
                not {"monitor_windows", "gate_requests", "gate_events", "monitor_identities"}
                <= tables
            ):
                raise ValueError("Not a monitoring registry")
            if provision:
                # executescript would implicitly release the writer transaction.
                for statement in _SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
            elif "model_grants" not in tables:
                raise ValueError("Review authority has not been provisioned")
            yield db
    except sqlite3.IntegrityError as exc:
        raise ValueError("Conflicting model reservation, role or receipt") from exc
    except sqlite3.Error as exc:
        raise RuntimeError("Cannot verify the local governance registry") from exc


def provision_reviewer(registry_path, actor, role):
    """Administrator-only enrollment. One pseudonymous principal has exactly one role."""
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", actor) or role not in ROLES.values():
        raise ValueError("Unknown reviewer or role")
    with transaction(registry_path, provision=True) as db:
        db.execute("INSERT INTO reviewers VALUES (?,?)", (actor, role))


def authorize(registry_path, actor, proposal_path):
    """Register one exact file with the identity supplied by the trusted operator."""
    payload, key = read_payload(proposal_path)
    action = payload.get("action")
    now = datetime.now(UTC)
    expires = _utc(payload.get("expires_at"))
    if not isinstance(action, str) or action not in ROLES or expires <= now:
        raise ValueError("Expired or unknown authorization")
    with transaction(registry_path) as db:
        row = db.execute("SELECT role FROM reviewers WHERE actor=?", (actor,)).fetchone()
        if row is None or row[0] != ROLES[action]:
            raise ValueError("The reviewer cannot authorize this action")
        db.execute(
            "INSERT INTO model_grants VALUES (?,?,?,?,?)",
            (key, actor, action, now.isoformat(), expires.isoformat()),
        )
    return key


def check_grant(db, key, payload, now):
    row = db.execute(
        "SELECT * FROM model_grants JOIN reviewers USING(actor) WHERE approval=?", (key,)
    ).fetchone()
    if (
        row is None
        or row["action"] != payload.get("action")
        or row["role"] != ROLES[row["action"]]
        or not _utc(row["granted_at"]) <= now < _utc(row["expires_at"])
        or _utc(row["expires_at"]) != _utc(payload.get("expires_at"))
    ):
        raise ValueError("Missing, incompatible or expired approval")
    return row["actor"]


def event(db, candidate_id, action, approval, **details):
    previous = db.execute(
        "SELECT fingerprint FROM model_events ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    actor = db.execute("SELECT actor FROM model_grants WHERE approval=?", (approval,)).fetchone()[0]
    entry = {
        "candidate_id": candidate_id,
        "action": action,
        "approval": approval,
        "actor": actor,
        "occurred_at": datetime.now(UTC).isoformat(),
        "previous_event": previous[0] if previous else None,
        **details,
    }
    receipt = {**entry, "event_digest": digest(entry)}
    db.execute(
        "INSERT INTO model_events(candidate_id,action,approval,receipt,fingerprint) "
        "VALUES(?,?,?,?,?)",
        (candidate_id, action, approval, canonical_bytes(receipt), receipt["event_digest"]),
    )
    return receipt


def validate_events(db):
    previous = None
    for row in db.execute("SELECT * FROM model_events ORDER BY seq"):
        record = load_saved(row["receipt"])
        if (
            record.pop("event_digest", None) != row["fingerprint"]
            or digest(record) != row["fingerprint"]
            or record.get("previous_event") != previous
            or any(record.get(k) != row[k] for k in ("candidate_id", "action", "approval"))
        ):
            raise ValueError("Model review history does not verify")
        previous = row["fingerprint"]
