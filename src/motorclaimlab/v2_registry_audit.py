"""Read a single local snapshot. This audit never provisions, repairs or authorizes."""

import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from .temporal import TRACKS, _utc
from .v2_authority import local
from .v2_bundle import canonical_bytes, digest
from .v2_registry import history_digest

_MONITOR = {
    "monitor_windows",
    "monitor_lineage",
    "monitor_identities",
    "monitor_sources",
    "gate_requests",
    "gate_events",
}
_AUTHORITY = {
    "reviewers",
    "model_grants",
    "model_candidates",
    "model_events",
    "model_heads",
    "used_population",
}
_STATUSES = ("OPEN", "HELD", "PROMOTED", "INVALIDATED")


def _windows(db):
    rows = db.execute(
        "SELECT w.*,l.track,l.champion_digest,l.reference_digest,"
        "l.snapshot_as_of,l.latest_label_at "
        "FROM monitor_windows w LEFT JOIN monitor_lineage l USING(decision_id) ORDER BY seq"
    )
    windows = {row["decision_id"]: row for row in rows}
    if not windows:
        raise ValueError("Missing monitoring evidence")
    # The existing verifier checks every lineage and token checksum in a single traversal.
    history_digest(db, next(iter(windows.values()))["track"])
    if db.execute(
        "SELECT 1 FROM monitor_identities i LEFT JOIN monitor_windows w USING(decision_id) "
        "WHERE w.decision_id IS NULL LIMIT 1"
    ).fetchone():
        raise ValueError("Orphaned identity")
    counts = {}
    active_ends = {}
    for row in windows.values():
        start, end = _utc(row["window_start"]), _utc(row["window_end"])
        if start >= end:
            raise ValueError("Invalid monitoring interval")
        replaced = row["superseded_by"]
        if replaced is None:
            scope = row["scope"]
            if scope in active_ends and start < active_ends[scope]:
                raise ValueError("Overlapping active windows")
            active_ends[scope] = end
        if replaced is not None and (
            replaced not in windows
            or row["scope"] != windows[replaced]["scope"]
            or row["seq"] >= windows[replaced]["seq"]
        ):
            raise ValueError("Invalid correction sequence")
        stats = counts.setdefault(
            row["track"],
            {
                "active_windows": 0,
                "replaced_windows": 0,
                "requests": dict.fromkeys(_STATUSES, 0),
                "revision": None,
                "candidates": 0,
                "model_events": 0,
            },
        )
        stats["active_windows" if replaced is None else "replaced_windows"] += 1
    return windows, counts


def _requests(db, windows, counts):
    requests = {}
    for row in db.execute("SELECT * FROM gate_requests"):
        key, status = row["request_id"], row["status"]
        origin = windows[row["decision_id"]]
        body = {
            "schema_version": 1,
            "episode_id": row["episode_id"],
            **{
                k: origin[k]
                for k in (
                    "scope",
                    "decision_id",
                    "record_digest",
                    "champion_digest",
                    "reference_digest",
                    "window_end",
                    "snapshot_as_of",
                    "latest_label_at",
                    "track",
                )
            },
        }
        if (
            status not in _STATUSES
            or origin["request_id"] != key
            or origin["scope"] != row["scope"]
            or (status == "OPEN" and origin["superseded_by"] is not None)
            or digest(body) != key
            or canonical_bytes({**body, "request_id": key}) != row["payload"]
        ):
            raise ValueError("Request does not match the issuing window")
        counts[origin["track"]]["requests"][status] += 1
        requests[key] = row

    for window in windows.values():
        if (key := window["request_id"]) is not None:
            origin = windows[requests[key]["decision_id"]]
            if origin["scope"] != window["scope"] or origin["seq"] > window["seq"]:
                raise ValueError("Request reference is outside the originating history")
        if (prior := window["invalidated_request_id"]) is not None:
            request = requests[prior]
            origin = windows[request["decision_id"]]
            if (
                request["status"] != "INVALIDATED"
                or origin["superseded_by"] != window["decision_id"]
            ):
                raise ValueError("Invalid correction reference")
    return requests


def _events(db, windows, requests):
    retirements = set()
    events = defaultdict(list)
    for row in db.execute("SELECT * FROM gate_events ORDER BY seq"):
        events[row["request_id"]].append((row["action"], row["decision_id"]))
    if events.keys() != requests.keys():
        raise ValueError("Missing or orphaned events")
    for key, row in requests.items():
        decision, status = row["decision_id"], row["status"]
        expected = [("ISSUED", decision)]
        if status != "OPEN":
            terminal = decision
            if status == "INVALIDATED":
                replacement = windows.get(windows[decision]["superseded_by"])
                if replacement and replacement["invalidated_request_id"] == key:
                    terminal = replacement["decision_id"]
                else:
                    retirements.add(windows[decision]["track"])
            expected.append((status, terminal))
        if events[key] != expected:
            raise ValueError("Request lifecycle mismatch")
    return retirements


def _inspect(db, tables):
    stage = "MONITOR_LINEAGE"
    try:
        windows, counts = _windows(db)
        stage = "GATE_REQUESTS"
        # Older registries predate the separate no-request review disposition.
        if (
            "monitor_reviews" in tables
            and db.execute(
                "SELECT 1 FROM monitor_reviews JOIN monitor_windows USING(decision_id) "
                "WHERE request_id IS NOT NULL LIMIT 1"
            ).fetchone()
        ):
            raise ValueError("A review-only window cannot carry a gate request")
        requests = _requests(db, windows, counts)
        stage = "GATE_EVENTS"
        retirements = _events(db, windows, requests)
        stage = "MODEL_HISTORY"
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Orphaned registry record")
        if _AUTHORITY <= tables:
            from .v2_model_audit import verify_models

            if db.execute(
                "SELECT 1 FROM model_candidates c JOIN gate_requests g USING(request_id) "
                "JOIN monitor_lineage l USING(decision_id) "
                "WHERE c.track<>l.track OR c.reference<>l.reference_digest LIMIT 1"
            ).fetchone():
                raise ValueError("Candidate does not match the request origin")
            for track, result in verify_models(db).items():
                if track not in TRACKS:
                    raise ValueError("Unknown model track")
                counts[track].update(result)
        elif any(r["status"] in ("HELD", "PROMOTED") for r in requests.values()):
            raise ValueError("Closed request without a model review")
        # Only promotion and rollback advance the revision in verified model replay.
        stage = "GATE_EVENTS"
        if any(not counts[track]["revision"] for track in retirements):
            raise ValueError("Retirement without a model transition on the same track")
    except (
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        IndexError,
        OverflowError,
        RecursionError,
    ):
        return {"status": "REVIEW", "reason": stage}
    return {"status": "CONSISTENT", "tracks": counts}


def verify_registry(registry: Path) -> dict:
    """Return aggregate counts or the failing stage, never raw identities or receipts."""
    path = local(registry)
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("Expected an existing local registry")
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            tables = {
                row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")
            }
            if not _MONITOR <= tables or (tables & _AUTHORITY and not _AUTHORITY <= tables):
                raise ValueError("Unsupported registry layout")
            return _inspect(db, tables)
    except sqlite3.Error as error:
        raise RuntimeError("Cannot read registry") from error
