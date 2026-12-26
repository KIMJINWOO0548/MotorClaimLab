"""Real SQLite contention, history ancestry and trigger recovery."""

import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from test_v2_candidate import expires, future
from test_v2_monitoring import monitor_files, period, rows, run, setup_study


def test_concurrent_requests_register_once(tmp_path, monkeypatch):
    from motorclaimlab.monitoring import run_monitor

    monkeypatch.chdir(tmp_path)
    root = setup_study()
    run(root, "a", rows(degraded=True))
    args = monitor_files(root, "b", rows(1, degraded=True), start=period(1), history=("a",))

    def publish(name):
        run_monitor(*args[:-1], root / name)
        return json.loads((root / name / "gate-request.json").read_bytes())

    with ThreadPoolExecutor(max_workers=2) as workers:
        first, second = workers.map(publish, ("b1", "b2"))
    assert first == second == publish("recovered")
    with closing(sqlite3.connect(args[3])) as db:
        assert db.execute("SELECT request_id, status FROM gate_requests").fetchall() == [
            (first["request_id"], "OPEN")
        ]
        assert db.execute("SELECT count(*) FROM gate_events WHERE action='ISSUED'").fetchone() == (
            1,
        )


def test_correction_revokes_open_request_and_stale_history_cannot_reopen(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = setup_study()
    run(root, "a", rows(degraded=True))
    original = run(root, "b", rows(1, degraded=True), 1, history=("a",))
    fixed = run(root, "fixed", rows(), history=("a", "b"), replaces="a")
    assert fixed["status"] == "PASS"
    assert fixed["invalidated_request_id"] == original["request_id"]
    stale = run(root, "stale", rows(1, degraded=True), 1, history=("a",))
    assert stale["status"] == "REVIEW" and stale["request_id"] is None
    assert not (root / "stale" / "gate-request.json").exists()
    with closing(sqlite3.connect(root / "registry.sqlite")) as db:
        assert db.execute("SELECT request_id,status FROM gate_requests").fetchall() == [
            (original["request_id"], "INVALIDATED")
        ]


def test_overlap_foreign_keys_and_corrupted_history_cannot_issue(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = setup_study()
    run(root, "a", rows(degraded=True))
    overlapping = run(root, "overlapping", rows(0, degraded=True), history=("a",))
    assert overlapping["status"] in {"REVIEW", "BLOCKED_DATA"}
    repeated = rows(1, degraded=True)
    repeated.loc[0, "group_id"] = "5001"
    result = run(root, "repeated", repeated, 1, history=("a",))
    assert result["status"] == "BLOCKED_DATA"
    (root / "a" / "monitor.json").write_bytes(b"{}")
    result = run(root, "untrusted", rows(1, degraded=True), 1, history=("a",))
    assert result["status"] == "BLOCKED_DATA"
    with closing(sqlite3.connect(root / "registry.sqlite")) as db:
        assert db.execute("SELECT count(*) FROM gate_requests").fetchone() == (0,)


def test_commit_survives_interrupted_publish_and_recovery(tmp_path, monkeypatch):
    from motorclaimlab import monitoring, v2_candidate

    monkeypatch.chdir(tmp_path)
    root = setup_study()
    run(root, "a", rows(degraded=True))
    args = monitor_files(root, "b", rows(1, degraded=True), start=period(1), history=("a",))
    publish = monitoring.write_json

    def interrupt(path, data):
        if path.name == "manifest.json":
            raise OSError("simulated storage failure")
        return publish(path, data)

    with monkeypatch.context() as patch:
        patch.setattr(monitoring, "write_json", interrupt)
        with pytest.raises(OSError):
            monitoring.run_monitor(*args)
    assert not (root / "b" / "manifest.json").exists()
    receipt = json.loads((root / "b" / "gate-request.json").read_bytes())
    result = monitoring.run_monitor(*args[:-1], root / "b-recovered")
    assert result["request_id"] == receipt["request_id"]
    recovered = root / "b-recovered"
    assert json.loads((recovered / "monitor.json").read_bytes())["issued"] is False
    v2_candidate.provision_reviewer(args[3], "risk-1", "RISK")
    source, config = future(root)

    def proposal(window):
        return v2_candidate.candidate_proposal(
            window / "gate-request.json", args[3], args[0], source, config, expires_at=expires()
        )

    basis = proposal(recovered)
    assert basis["request_id"] == receipt["request_id"]
    assert (
        basis["monitor_manifest_sha256"]
        == hashlib.sha256((recovered / "manifest.json").read_bytes()).hexdigest()
    )

    # A later observation can reference this request, but it did not originate it.
    history = ("a", "b-recovered")
    later = run(root, "c", rows(2, degraded=True), 2, history=history)
    assert later["request_id"] == receipt["request_id"] and later["issued"] is False
    with pytest.raises(ValueError, match="did not issue"):
        proposal(root / "c")
    with closing(sqlite3.connect(args[3])) as db:
        assert db.execute("SELECT count(*) FROM gate_requests").fetchone() == (1,)
        assert db.execute(
            "SELECT request_id FROM gate_events WHERE action='ISSUED'"
        ).fetchall() == [(receipt["request_id"],)]

    corrected = run(root, "fixed", rows(), history=(*history, "c"), replaces="a")
    assert corrected["invalidated_request_id"] == receipt["request_id"]
    with pytest.raises(ValueError, match="invalidated gate request"):
        proposal(recovered)


def test_existing_foreign_registry_is_untouched(tmp_path, monkeypatch):
    from motorclaimlab.monitoring import run_monitor

    monkeypatch.chdir(tmp_path)
    root = setup_study()
    args = monitor_files(root, "a", rows(), start=period())
    with closing(sqlite3.connect(args[3])) as db:
        db.execute("CREATE TABLE unrelated(value INTEGER)")
    before = args[3].read_bytes()
    with pytest.raises(RuntimeError):
        run_monitor(*args)
    assert args[3].read_bytes() == before


def test_correction_preserving_a_breach_supersedes_the_old_basis(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = setup_study()
    run(root, "a", rows(degraded=True))
    original = run(root, "b", rows(1, degraded=True), 1, history=("a",))
    revised = rows(1, degraded=True)
    revised.loc[0, "ClaimNb"] += 1
    fixed = run(root, "fixed", revised, 1, history=("a", "b"), replaces="b")
    assert fixed["registered"] and fixed["status"] == "RETRAIN_REQUESTED"
    assert fixed["invalidated_request_id"] == original["request_id"]
    assert fixed["request_id"] != original["request_id"]
    with closing(sqlite3.connect(root / "registry.sqlite")) as db:
        assert db.execute(
            "SELECT request_id FROM gate_requests WHERE status='OPEN'"
        ).fetchall() == [(fixed["request_id"],)]


def test_substituted_report_cannot_receive_completion_manifest(tmp_path, monkeypatch):
    from motorclaimlab import monitoring

    monkeypatch.chdir(tmp_path)
    root = setup_study()
    args = monitor_files(root, "a", rows(), start=period())
    publish = monitoring.write_bytes

    def substitute(path, content):
        publish(path, content)
        if path.name == "report.html":
            path.write_bytes(b"unexpected")

    monkeypatch.setattr(monitoring, "write_bytes", substitute)
    with pytest.raises(ValueError):
        monitoring.run_monitor(*args)
    assert not (root / "a" / "manifest.json").exists()


def test_rehashed_breach_cannot_manufacture_a_retraining_request(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = setup_study()
    original = run(root, "a", rows())
    assert original["status"] == "PASS"
    monitor, manifest = root / "a/monitor.json", root / "a/manifest.json"
    forged = {**original, "status": "REVIEW", "breach_count": 1, "episode_id": "1" * 64}
    forged["performance"]["signal"] = "DEGRADED"
    for name, expected in (("rehash", "BLOCKED_DATA"), ("reseal", "REVIEW")):
        if name == "reseal":
            # A forged manifest can be self-consistent, but the registry retains
            # the independently registered aggregate digest of the real first window.
            core = forged.copy()
            for field in (
                "record_digest",
                "registered",
                "exit_code",
                "request_id",
                "issued",
                "invalidated_request_id",
            ):
                core.pop(field)
            canonical = json.dumps(core, sort_keys=True, separators=(",", ":")).encode()
            forged["record_digest"] = hashlib.sha256(canonical).hexdigest()
        payload = json.dumps(forged).encode()
        monitor.write_bytes(payload)
        envelope = json.loads(manifest.read_bytes())
        envelope["artifacts"]["monitor.json"] = {
            "size_bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        manifest.write_text(json.dumps(envelope), encoding="utf-8")
        result = run(root, name, rows(1, degraded=True), 1, history=("a",))
        assert result["status"] == expected and not result["registered"]
        assert not (root / name / "gate-request.json").exists()
    with closing(sqlite3.connect(root / "registry.sqlite")) as db:
        assert db.execute("SELECT count(*) FROM gate_requests").fetchone() == (0,)
