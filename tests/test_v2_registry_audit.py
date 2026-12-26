"""Exercise the read-only registry audit with small, real gate transactions."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from motorclaimlab.__main__ import main
from motorclaimlab.monitoring import MonitorDecision
from motorclaimlab.v2_bundle import digest
from motorclaimlab.v2_registry import register_request


def _window(i, *history, replaces=None):
    record = {
        "scope": digest("study-and-gate"),
        "decision_id": digest(["decision", i, replaces]),
        "status": "RETRAIN_REQUESTED" if i else "REVIEW",
        "episode_id": digest(["episode", replaces]),
        "start": f"2026-01-0{i + 1}T00:00:00+00:00",
        "end": f"2026-01-0{i + 2}T00:00:00+00:00",
        "snapshot_as_of": "2026-02-01T00:00:00+00:00",
        "latest_label_at": "2026-01-10T00:00:00+00:00",
        "track": "claim_severity",
        "reference_digest": digest("reference"),
        "champion_digest": digest("model"),
        "replaces_id": replaces,
    }
    return MonitorDecision(
        record,
        tuple((x.decision_id, digest(x.aggregate)) for x in history),
        (bytes([i]) * 32,),
        (b"s" * 32,),
        "2025-12-31T00:00:00+00:00",
    )


@pytest.fixture
def registered(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = Path("reports/runs/local.sqlite")
    path.parent.mkdir(parents=True)
    first = _window(0)
    register_request(path, first)
    second = _window(1, first)
    register_request(path, second)
    return path, first, second


def _run(capsys, path, expected):
    assert main(["verify-registry-v2", "--registry", str(path)]) == expected
    capture = capsys.readouterr()
    assert "local.sqlite" not in capture.out + capture.err
    if expected == 1:
        assert capture.out == "" and capture.err == "Could not inspect the local registry.\n"
        return None
    assert capture.err == ""
    return json.loads(capture.out)


def test_reader_never_provisions_or_observes_uncommitted_changes(registered, capsys):
    path, first, second = registered
    before = path.read_bytes()
    counts = {
        "active_windows": 2,
        "replaced_windows": 0,
        "requests": {"OPEN": 1, "INVALIDATED": 0, "PROMOTED": 0, "HELD": 0},
        "revision": None,
        "candidates": 0,
        "model_events": 0,
    }
    expected = {"status": "CONSISTENT", "tracks": {"claim_severity": counts}}
    with closing(sqlite3.connect(path)) as writer:
        writer.execute("UPDATE gate_requests SET status='HELD'")
        assert _run(capsys, path, 0) == expected
        writer.rollback()
    assert path.read_bytes() == before
    assert list(path.parent.iterdir()) == [path]
    replacement = _window(1, first, second, replaces=second.decision_id)
    register_request(path, replacement)
    counts["replaced_windows"] = 1
    counts["requests"]["INVALIDATED"] = 1
    assert _run(capsys, path, 0) == expected


@pytest.mark.parametrize(
    ("statement", "category"),
    [
        ("UPDATE monitor_lineage SET checksum='changed'", "MONITOR_LINEAGE"),
        ("UPDATE gate_requests SET payload=x'7b7d'", "GATE_REQUESTS"),
        ("UPDATE monitor_windows SET request_id='changed' WHERE seq=2", "GATE_REQUESTS"),
        ("UPDATE gate_events SET action='PROMOTED'", "GATE_EVENTS"),
        ("UPDATE gate_requests SET status='HELD'", "GATE_EVENTS"),
    ],
)
def test_reader_rejects_inconsistent_evidence_without_echoing_rows(
    registered, capsys, statement, category
):
    path, _, _ = registered
    with closing(sqlite3.connect(path)) as writer, writer:
        writer.execute(statement)
    before = path.read_bytes()
    assert _run(capsys, path, 2) == {"status": "REVIEW", "reason": category}
    assert path.read_bytes() == before


def test_correction_event_must_point_to_the_replacing_window(registered, capsys):
    path, first, second = registered
    register_request(path, _window(1, first, second, replaces=second.decision_id))
    with closing(sqlite3.connect(path)) as writer, writer:
        # An invalidation caused by a correction is not a retirement of the whole model.
        writer.execute(
            "UPDATE gate_events SET decision_id=? WHERE action='INVALIDATED'",
            (second.decision_id,),
        )
    assert _run(capsys, path, 2) == {"status": "REVIEW", "reason": "GATE_EVENTS"}


@pytest.mark.parametrize("start", ["2026-01-03T00:00:00Z", "2026-01-01T23:59:59Z"])
def test_invalid_or_overlapping_active_intervals_cannot_pass(registered, capsys, start):
    path, _, _ = registered
    with closing(sqlite3.connect(path)) as writer, writer:
        writer.execute("UPDATE monitor_windows SET window_start=? WHERE seq=2", (start,))
    assert _run(capsys, path, 2) == {"status": "REVIEW", "reason": "MONITOR_LINEAGE"}


def test_review_reason_and_request_cannot_both_describe_one_window(registered, capsys):
    path, first, second = registered
    later = _window(2, first, second)
    later.aggregate["episode_id"] = digest("another episode")
    assert register_request(path, later).reason == "OPEN_REQUEST_EXISTS"
    assert _run(capsys, path, 0)["status"] == "CONSISTENT"
    with closing(sqlite3.connect(path)) as writer, writer:
        writer.execute(
            "INSERT INTO monitor_reviews VALUES (?, 'EPISODE_CLOSED')", (second.decision_id,)
        )
    assert _run(capsys, path, 2) == {"status": "REVIEW", "reason": "GATE_REQUESTS"}


def test_earlier_registry_without_review_table_still_verifies(registered, capsys):
    path, _, _ = registered
    with closing(sqlite3.connect(path)) as writer, writer:
        writer.execute("ALTER TABLE monitor_reviews RENAME TO unused_empty_table")
    before = path.read_bytes()
    assert _run(capsys, path, 0)["status"] == "CONSISTENT"
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    ("revisions", "exit_code"),
    [
        ({}, 2),
        ({"claim_severity": 0}, 2),
        ({"temporal_frequency": 1}, 2),
        ({"claim_severity": 1}, 0),
        ({"claim_severity": 2}, 0),
    ],
)
def test_retirement_requires_a_transition_on_the_request_track(
    registered, capsys, monkeypatch, revisions, exit_code
):
    from motorclaimlab import v2_authority, v2_model_audit

    path, _, _ = registered
    other = _window(2)
    other.aggregate.update(track="temporal_frequency", scope=digest("other"), status="REVIEW")
    register_request(path, other)
    with closing(sqlite3.connect(path)) as writer, writer:
        writer.execute("UPDATE gate_requests SET status='INVALIDATED'")
        writer.execute(
            "INSERT INTO gate_events(occurred_at, request_id, decision_id, action) "
            "SELECT occurred_at,request_id,decision_id,'INVALIDATED' FROM gate_events"
        )
        if revisions:
            writer.executescript(v2_authority._SCHEMA)
    # Isolate the gate readout from model replay, exercised with real SQL receipts separately.
    monkeypatch.setattr(
        v2_model_audit,
        "verify_models",
        lambda db: {track: {"revision": revision} for track, revision in revisions.items()},
    )
    result = _run(capsys, path, exit_code)
    if exit_code:
        assert result == {"status": "REVIEW", "reason": "GATE_EVENTS"}
    else:
        assert result["tracks"]["claim_severity"]["requests"]["INVALIDATED"] == 1


def test_reader_cannot_create_missing_or_repair_unrelated_database(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    path = Path("reports/runs/local.sqlite")
    _run(capsys, path, 1)
    assert not path.parent.exists()
    path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE unrelated(entry INTEGER)")
    before = path.read_bytes()
    _run(capsys, path, 1)
    assert path.read_bytes() == before
