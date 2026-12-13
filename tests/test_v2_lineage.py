"""A new holdout must postdate and exclude every observation known to the local study."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd
import pytest
from temporal_fixture import sample_rows, snapshot_file, temporal_files
from test_v2_monitoring import monitor_files, period, rows, run, setup_study

FREQUENCY = "temporal_frequency"
SEVERITY = "claim_severity"
FUTURE = pd.Timestamp("2025-01-02T00:00:00Z")


def _check(db, frame, *, track=FREQUENCY, start=FUTURE):
    from motorclaimlab.v2_registry import assert_fresh_window, stable_identities

    assert_fresh_window(db, track=track, start=start, identities=stable_identities(track, frame))


def test_stable_tokens_are_order_independent_opaque_and_namespaced():
    from motorclaimlab.v2_registry import stable_identities

    frame = rows().iloc[:2]
    tokens = stable_identities(FREQUENCY, frame)
    assert len(tokens) == len(set(tokens)) == 6
    assert all(isinstance(token, bytes) and len(token) == 32 for token in tokens)
    assert tokens == stable_identities(FREQUENCY, frame.iloc[::-1])
    assert not set(tokens).intersection(stable_identities(SEVERITY, frame))
    with pytest.raises(ValueError):
        stable_identities("unknown", frame)


def test_post_request_and_replaced_rows_remain_ineligible(tmp_path, monkeypatch):
    from motorclaimlab.v2_registry import history_digest

    monkeypatch.chdir(tmp_path)
    root = setup_study()
    path = root / "registry.sqlite"
    run(root, "a", rows(degraded=True))
    request = run(root, "b", rows(1, degraded=True), 1, history=("a",))
    assert request["request_id"]
    after = rows(2)
    canary = "do-not-store-this-observation"
    after.loc[0, "observation_id"] = canary
    with closing(sqlite3.connect(path)) as db:
        before = history_digest(db, FREQUENCY)
        run(root, "c", after, 2, history=("a", "b"))
        current = history_digest(db, FREQUENCY)
        assert current != before
        run(root, "retry", after, 2, history=("a", "b"))
        assert history_digest(db, FREQUENCY) == current
        revised = rows(2)
        revised[["observation_id", "group_id", "IDpol"]] = rows(3)[
            ["observation_id", "group_id", "IDpol"]
        ]
        assert run(root, "revised", revised, 2, history=("a", "b", "c"), replaces="c")["registered"]
        assert history_digest(db, FREQUENCY) != current
        new = rows(5)
        _check(db, new)
        for key in ("observation_id", "group_id", "IDpol"):
            for prior in (rows(1), after, rows(3)):
                reused = new.copy()
                reused.loc[0, key] = prior.loc[0, key]
                with pytest.raises(ValueError):
                    _check(db, reused)
        # The snapshot is later than both the interval end and the last known label.
        boundary = pd.Timestamp("2025-01-01T09:00:00+09:00")
        with pytest.raises(ValueError):
            _check(db, new, start=boundary)
        _check(db, new, start=boundary + pd.Timedelta(1, unit="ns"))
    assert canary.encode() not in path.read_bytes()


def test_original_population_including_rows_outside_windows_is_excluded(tmp_path, monkeypatch):
    from motorclaimlab.v2_temporal import run_temporal_study

    monkeypatch.chdir(tmp_path)
    root = Path("reports/runs")
    manifest, config = temporal_files(root / "source", SEVERITY)
    original = pd.read_csv(manifest.parent / "observations.csv", dtype=str)
    outside = sample_rows(SEVERITY, 1, "2022-12-01T00:00:00Z", 9000)
    source = snapshot_file(
        root / "extra", pd.concat([original, outside]), SEVERITY, FUTURE.isoformat()
    )
    run_temporal_study(source, config, root / "study")
    run(root, "a", rows(track=SEVERITY), track=SEVERITY)
    with closing(sqlite3.connect(root / "registry.sqlite")) as db:
        candidate = rows(6, track=SEVERITY)
        with pytest.raises(ValueError):
            _check(db, candidate, start=FUTURE, track=SEVERITY)
        later = FUTURE + pd.Timedelta(1, unit="D")
        _check(db, candidate, start=later, track=SEVERITY)
        for previous in ("1", "121", "9001"):
            for field in ("group_id", "observation_id"):
                reused = candidate.copy()
                reused.loc[0, field] = previous
                with pytest.raises(ValueError):
                    _check(db, reused, start=later, track=SEVERITY)


def test_new_manifest_cannot_reset_history_and_legacy_gaps_block_use(tmp_path, monkeypatch):
    from motorclaimlab.monitoring import run_monitor
    from motorclaimlab.v2_registry import history_digest
    from motorclaimlab.v2_temporal import run_temporal_study

    monkeypatch.chdir(tmp_path)
    root = setup_study()
    first = run(root, "a", rows())
    path = root / "registry.sqlite"
    with closing(sqlite3.connect(path)) as db:
        locked = history_digest(db, FREQUENCY)
        source = root / "source"
        run_temporal_study(source / "snapshot.json", source / "config.json", root / "repeat")
        args = monitor_files(root, "repeat-a", rows(1), start=period(1))
        assert run_monitor(root / "repeat", *args[1:])["status"] == "PASS"
        assert history_digest(db, FREQUENCY) != locked
        _check(db, rows(5))
        for prior in (rows(0), rows(1)):
            with pytest.raises(ValueError):
                _check(db, prior)
        with db:
            db.execute("DELETE FROM monitor_lineage WHERE decision_id=?", (first["decision_id"],))
        with pytest.raises(ValueError):
            _check(db, rows(5))
        with pytest.raises(ValueError):
            history_digest(db, FREQUENCY)


def test_truncated_or_relabeled_history_cannot_hide_an_earlier_window(tmp_path, monkeypatch):
    from motorclaimlab.v2_registry import history_digest

    monkeypatch.chdir(tmp_path)
    root = setup_study()
    first = run(root, "a", rows())
    run(root, "b", rows(1), 1, history=("a",))
    with closing(sqlite3.connect(root / "registry.sqlite")) as db:
        original = history_digest(db, FREQUENCY)
        for command in (
            "DELETE FROM monitor_identities WHERE decision_id=?",
            "UPDATE monitor_lineage SET track='claim_severity' WHERE decision_id=?",
            "DELETE FROM monitor_windows WHERE decision_id=?",
        ):
            db.execute(command, (first["decision_id"],))
            with pytest.raises(ValueError):
                _check(db, rows())
            db.rollback()
            assert history_digest(db, FREQUENCY) == original
