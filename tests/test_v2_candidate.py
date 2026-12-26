"""Synthetic review chain. Real studies, approvals, chronology and SQLite arbitration."""

import json
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from temporal_fixture import sample_rows, snapshot_file
from test_v2_monitoring import period, rows, run, setup_study, write_json


def expires():
    return (datetime.now(UTC) + timedelta(hours=12)).isoformat()


def future(root, name="future", offset=10000, shift=0, reuse=False):
    source = root / name
    settings = json.loads((root / "source/config.json").read_bytes())
    frames = []
    for i, key in enumerate(("train", "validation", "performance_reference", "test")):
        start = pd.Timestamp("2025-02-01T00:00:00Z") + timedelta(days=shift + i * 45)
        end = start + timedelta(days=40)
        settings["windows"][key].update(start=start.isoformat(), end=end.isoformat())
        frames.append(sample_rows(start=start, rows=1000, offset=offset + 1000 * i))
    if reuse:
        frames[-1].loc[0, "IDpol"] = 5001
    data = snapshot_file(source, pd.concat(frames), as_of=end.isoformat())
    return data, write_json(source / "config.json", settings)


@pytest.fixture(scope="module")
def issued(tmp_path_factory):
    base = tmp_path_factory.mktemp("issued")
    with pytest.MonkeyPatch.context() as mp:
        mp.chdir(base)
        root = setup_study()
        run(root, "a", rows(degraded=True))
        b = run(root, "b", rows(1, degraded=True), 1, history=("a",))
        assert b["issued"] and b["status"] == "RETRAIN_REQUESTED"
        future(root)
    return base / root


@pytest.fixture
def lab(issued, tmp_path, monkeypatch):
    from motorclaimlab import v2_candidate as service

    monkeypatch.chdir(tmp_path)
    root = Path("reports/runs")
    shutil.copytree(issued, root)
    registry = root / "registry.sqlite"
    for actor, role in [("risk-1", "RISK"), ("owner-1", "PROMOTER"), ("audit-1", "ROLLBACK")]:
        service.provision_reviewer(registry, actor, role)
    return service, root, registry


def propose(lab, name="approval", *, files=None, **kwargs):
    service, root, registry = lab
    request = root / "b/gate-request.json"
    source, config = files or (root / "future/snapshot.json", root / "future/config.json")
    proposal = service.candidate_proposal(
        request, registry, root / "study", source, config, expires_at=expires(), **kwargs
    )
    approval = write_json(root / f"{name}.json", proposal)
    return (request, approval, registry, source, config, root / f"trial-{name}")


def approve(lab, *args, **kwargs):
    params = propose(lab, *args, **kwargs)
    lab[0].authorize(params[2], "risk-1", params[1])
    return params


def review(lab, candidate, action, actor, name=""):
    service, root, registry = lab
    payload = service.review_proposal(registry, candidate, action, expires_at=expires())
    path = write_json(root / f"{action}{name}.json", payload)
    service.authorize(registry, actor, path)
    return path


def no_fit(monkeypatch):
    from motorclaimlab import v2_temporal

    def forbidden(*args, **kwargs):
        pytest.fail("approval, request or population was invalid before fitting")

    monkeypatch.setattr(v2_temporal, "_prepare", forbidden)
    monkeypatch.setattr(v2_temporal, "fit_models", forbidden)
    monkeypatch.setattr(v2_temporal, "fit_severity", forbidden)


@pytest.mark.parametrize(
    "reason",
    [
        "self",
        "role",
        "expired",
        "changed",
        "scope",
        "config",
        "request",
        "history",
        "wrong_reference",
        "corrected",
        "reused_contract",
    ],
)
def test_invalid_or_superseded_approval_fits_zero_times(lab, monkeypatch, reason):
    service, root, registry = lab
    if reason == "corrected":
        # Corrections themselves replay the old model. Only count candidate calls.
        params = approve(lab)
        run(root, "fixed", rows(), history=("a", "b"), replaces="a")
    elif reason == "history":
        params = approve(lab)
        run(root, "c", rows(2), 2, history=("a", "b"))
    no_fit(monkeypatch)
    with pytest.raises(ValueError):
        if reason not in ("corrected", "history"):
            data = future(root, "overlap", reuse=True) if reason == "reused_contract" else None
            params = propose(lab, files=data)
            _, path, _, source, config, _ = params
            payload = json.loads(path.read_bytes())
            if reason == "self":
                write_json(path, {**payload, "role": "RISK", "actor": "risk-1"})
            else:
                if reason == "wrong_reference":
                    write_json(path, {**payload, "reference": "reports/runs/b"})
                service.authorize(registry, "owner-1" if reason == "role" else "risk-1", path)
                if reason == "expired":
                    monkeypatch.setattr(
                        service, "_now", lambda: datetime.now(UTC) + timedelta(days=3)
                    )
                if reason == "changed":
                    write_json(path, {**payload, "expires_at": expires()})
                if reason == "scope":
                    source.write_bytes(source.read_bytes() + b" ")
                if reason == "config":
                    config.write_bytes(config.read_bytes() + b" ")
                if reason == "request":
                    write_json(params[0], {"request_id": "e" * 64})
        service.run_candidate(*params)


def test_same_approved_request_reserves_one_candidate(lab, monkeypatch):
    from motorclaimlab import v2_temporal

    service, root, registry = lab
    params = approve(lab)
    original = v2_temporal._prepare
    calls = []

    def count(snapshot, *args, **kwargs):
        calls.append(snapshot.sha256)
        return original(snapshot, *args, **kwargs)

    monkeypatch.setattr(v2_temporal, "_prepare", count)

    def compete(i):
        try:
            return service.run_candidate(*params[:-1], root / f"attempt-{i}")
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = list(pool.map(compete, [1, 2]))
    assert sum(a is not None for a in attempts) == 1
    assert len(calls) == len(set(calls)) == 2  # one replay and one candidate
    with closing(sqlite3.connect(registry)) as db:
        assert db.execute(
            "SELECT count(*) FROM model_events WHERE action='EVALUATING'"
        ).fetchone() == (1,)


def test_candidate_metrics_pair_identical_population(lab):
    service, root, registry = lab
    params = approve(lab)
    result = service.run_candidate(*params)
    directory = params[-1]
    record = json.loads((directory / "candidate-evaluation.json").read_bytes())
    metrics = record["comparison"]
    assert metrics["rows"] == 1000
    assert metrics["delta"] == pytest.approx(0, abs=1e-12)
    assert metrics["upper_95"] == pytest.approx(0, abs=1e-12)
    assert metrics["eligible"] and result["status"] == "READY"
    assert (directory / "study/policy-selection.json").is_file()
    assert (directory / "report.html").is_file() and (directory / "report.md").is_file()
    assert (directory / "manifest.json").is_file()
    assert "observation_id" not in (directory / "candidate-evaluation.json").read_text(
        encoding="utf8"
    )
    with closing(sqlite3.connect(registry)) as db:
        assert db.execute("SELECT action FROM model_events ORDER BY seq").fetchall() == [
            ("RESERVED",),
            ("EVALUATING",),
            ("READY",),
        ]
        assert db.execute("SELECT champion FROM model_heads").fetchone() == (
            record["reference_digest"],
        )


def test_after_hold_retains_breach_without_reissuing_or_reusing_evidence(lab):
    from motorclaimlab.v2_registry import assert_fresh_window, history_digest, stable_identities

    service, root, registry = lab
    params = approve(lab)
    service.run_candidate(*params)
    hold = review(lab, params[-1], "HOLD", "owner-1")
    service.record_model_review(registry, hold)
    prior = json.loads((root / "b/monitor.json").read_bytes())
    next_rows = rows(2, degraded=True)
    with closing(sqlite3.connect(registry)) as db:
        before = history_digest(db, prior["track"])

    saved = run(root, "continued", next_rows, 2, history=("a", "b"))
    assert saved["registered"] and saved["reason"] == "EPISODE_CLOSED"
    assert (saved["status"], saved["exit_code"], saved["breach_count"]) == ("REVIEW", 2, 3)
    assert saved["episode_id"] == prior["episode_id"]
    assert saved["request_id"] is None and not saved["issued"]
    assert not (root / "continued/gate-request.json").exists()
    with closing(sqlite3.connect(registry)) as db:
        assert history_digest(db, prior["track"]) != before
        assert db.execute("SELECT status FROM gate_requests").fetchall() == [("HELD",)]
        with pytest.raises(ValueError, match="overlaps a monitoring window"):
            assert_fresh_window(
                db,
                track=prior["track"],
                start="2030-01-01T00:00:00Z",
                identities=stable_identities(prior["track"], next_rows),
            )

    reopened = run(root, "old-trigger", rows(1, degraded=True), 1, history=("a",))
    assert not reopened["registered"] and reopened["request_id"] is None
    assert run(root, "retry", next_rows, 2, history=("a", "b")) == saved
    history = ("a", "b", "continued")
    recovered = run(root, "ok", rows(3), 3, history=history)
    assert recovered["status"] == "PASS" and recovered["breach_count"] == 0
    first = run(root, "new", rows(4, degraded=True), 4, history=(*history, "ok"))
    assert first["breach_count"] == 1 and first["episode_id"] != saved["episode_id"]
    again = run(root, "again", rows(5, degraded=True), 5, history=(*history, "ok", "new"))
    assert again["issued"] and again["request_id"] != prior["request_id"]
    from motorclaimlab.v2_registry_audit import verify_registry

    assert verify_registry(registry)["status"] == "CONSISTENT"
    changed = root / "unbound.sqlite"
    shutil.copyfile(registry, changed)
    with closing(sqlite3.connect(changed)) as db, db:
        db.execute("UPDATE model_candidates SET reference=?", ("f" * 64,))
    assert verify_registry(changed) == {"status": "REVIEW", "reason": "MODEL_HISTORY"}


def test_another_episode_cannot_copy_a_pending_request(lab):
    _, root, registry = lab
    # A calendar gap starts an independent episode while the first still awaits review.
    first = run(root, "d", rows(3, degraded=True), 3, history=("a", "b"))
    assert first["breach_count"] == 1
    held = run(root, "e", rows(4, degraded=True), 4, history=("a", "b", "d"))
    assert (held["status"], held["exit_code"], held["registered"]) == ("REVIEW", 2, True)
    assert held["reason"] == "OPEN_REQUEST_EXISTS" and held["request_id"] is None
    assert not (root / "e/gate-request.json").exists()
    with closing(sqlite3.connect(registry)) as db:
        assert db.execute("SELECT status FROM gate_requests").fetchall() == [("OPEN",)]
        assert db.execute("SELECT count(*) FROM gate_events").fetchone() == (1,)
        # Simulate the other review closing. The actual HOLD path is exercised above.
        db.execute("UPDATE gate_requests SET status='HELD' WHERE status='OPEN'")
        db.commit()
    history = ("a", "b", "d", "e")
    late = run(root, "late", rows(5, degraded=True), 5, history=history)
    assert late["issued"] and late["breach_count"] == 3
    changed = rows(5, degraded=True)
    changed.loc[0, "ClaimNb"] += 1
    corrected = run(root, "fixed", changed, 5, history=(*history, "late"), replaces="late")
    assert corrected["registered"] and corrected["issued"]
    assert corrected["invalidated_request_id"] == late["request_id"]
    assert corrected["request_id"] != late["request_id"]
    # A retry of the suppressed window still describes its own disposition.
    assert run(root, "retry-e", rows(4, degraded=True), 4, history=("a", "b", "d")) == held


def test_promotion_and_rollback_require_separate_roles(lab):
    service, root, registry = lab
    params = approve(lab)
    service.run_candidate(*params)
    out = params[-1]
    with pytest.raises(ValueError):
        review(lab, out, "PROMOTE", "risk-1", "denied")
    promote = review(lab, out, "PROMOTE", "owner-1")
    result = service.record_model_review(registry, promote)
    assert result["action"] == "PROMOTE"
    assert result["previous"] != result["champion"]
    assert service.record_model_review(registry, promote) == result
    from motorclaimlab.v2_registry import history_digest

    with closing(sqlite3.connect(registry)) as db:
        before = history_digest(db, "temporal_frequency")
    stale = run(root, "retired", rows(2, degraded=True), 2, history=("a", "b"))
    assert not stale["registered"] and stale["reason"] == "STALE_REFERENCE"
    assert stale["exit_code"] == 2 and not (root / "retired/gate-request.json").exists()
    with closing(sqlite3.connect(registry)) as db:
        assert history_digest(db, "temporal_frequency") == before
    with pytest.raises(ValueError):
        review(lab, out, "ROLLBACK", "owner-1", "denied")

    def next_period(name, i, reference, *history, reused=None):
        frame = rows(i, degraded=True)
        if reused is not None:
            frame.loc[0, "IDpol"] = reused
        return run(
            root,
            name,
            frame,
            i,
            history=history,
            reference=reference,
            as_of=period(i + 1).isoformat(),
        )

    new_ref = out / "study"
    assert next_period("c1", 20, new_ref)["breach_count"] == 1
    departing = next_period("c2", 21, new_ref, "c1")
    assert departing["issued"]
    rollback = review(lab, out, "ROLLBACK", "audit-1")
    restored = service.record_model_review(registry, rollback)
    assert restored["previous"] == result["champion"]
    assert restored["champion"] == result["previous"]
    # A rollback starts a new chain, but cannot turn prior evidence into a new incident.
    recycled = run(root, "recycled", rows(0, degraded=True))
    assert not recycled["registered"] and recycled["request_id"] is None
    with closing(sqlite3.connect(registry)) as db:
        assert db.execute(
            "SELECT action FROM gate_events WHERE request_id=? ORDER BY seq",
            (departing["request_id"],),
        ).fetchall() == [("ISSUED",), ("INVALIDATED",)]
    original = root / "study"
    duplicate = next_period("duplicate", 22, original, reused=5001)
    assert duplicate["status"] == "BLOCKED_DATA" and not duplicate["registered"]
    resumed = next_period("resumed", 22, original)
    assert resumed["registered"] and resumed["breach_count"] == 1
    assert resumed["request_id"] is None and resumed["scope"] != stale["scope"]
    again = next_period("after-rollback", 23, original, "resumed")
    assert again["issued"] and again["breach_count"] == 2
    from motorclaimlab.v2_registry_audit import verify_registry

    result = verify_registry(registry)
    assert result["status"] == "CONSISTENT"
    assert result["tracks"]["temporal_frequency"] == {
        "active_windows": 6,
        "replaced_windows": 0,
        "requests": {"OPEN": 1, "HELD": 0, "PROMOTED": 1, "INVALIDATED": 1},
        "revision": 2,
        "candidates": 1,
        "model_events": 5,
    }
    with closing(sqlite3.connect(registry)) as db:
        assert db.execute("SELECT champion,revision FROM model_heads").fetchone() == (
            restored["champion"],
            2,
        )
        assert db.execute(
            "SELECT count(*) FROM model_events WHERE action='PROMOTE'"
        ).fetchone() == (1,)


@pytest.mark.parametrize("cause", ["tampered", "correction", "expired"])
def test_review_rechecks_evidence_and_current_basis(lab, monkeypatch, cause):
    service, root, registry = lab
    params = approve(lab)
    result = service.run_candidate(*params)
    promote = review(lab, params[-1], "PROMOTE", "owner-1")
    if cause == "tampered":
        (params[-1] / "report.html").write_bytes(b"wrong")
    if cause == "correction":
        run(root, "fixed", rows(), history=("a", "b"), replaces="a")
    if cause == "expired":
        monkeypatch.setattr(service, "_now", lambda: datetime.now(UTC) + timedelta(days=2))
    with pytest.raises(ValueError):
        service.record_model_review(registry, promote)
    assert result["status"] == "READY"
    with closing(sqlite3.connect(registry)) as db:
        assert db.execute("SELECT revision FROM model_heads").fetchone() == (0,)


def test_used_holdout_is_rejected(lab, monkeypatch):
    service, root, _ = lab
    params = approve(lab)

    def fail(*args):
        raise RuntimeError("interrupted after scoring")

    with monkeypatch.context() as mp:
        mp.setattr(service, "compare_candidates", fail)
        with pytest.raises(RuntimeError, match="interrupted"):
            service.run_candidate(*params)
    with monkeypatch.context() as mp:
        no_fit(mp)
        for files in (
            None,
            future(root, "new-keys", offset=25000),
            future(root, "new-dates", shift=365),
        ):
            with pytest.raises(ValueError):
                service.run_candidate(*approve(lab, "retry", files=files))
    next_files = future(root, "next", offset=30000, shift=365)
    assert service.run_candidate(*approve(lab, "next", files=next_files))["status"] == "READY"


def test_interruption_before_scoring_requires_explicit_new_approval(lab, monkeypatch):
    service, _, _ = lab
    params = approve(lab)

    def stop(*args, **kwargs):
        raise RuntimeError("pre-fit interruption")

    with monkeypatch.context() as mp:
        mp.setattr(service, "replay_temporal_study", stop)
        with pytest.raises(RuntimeError, match="pre-fit"):
            service.run_candidate(*params)
    with pytest.raises(ValueError):
        service.run_candidate(*params[:-1], params[-1].with_name("retry"))
    prior = json.loads((params[-1] / "failure.json").read_bytes())
    assert prior["status"] == "FAILED_BEFORE"
    resume = approve(lab, "resume", resume_of=prior["candidate_id"])
    assert service.run_candidate(*resume)["status"] == "READY"


def test_candidate_cli_and_review_publish_local_receipts(lab, capsys):
    from motorclaimlab.__main__ import main

    _, root, registry = lab
    args = approve(lab)
    argv = ["candidate-v2"]
    for key, path in zip(
        ("request", "approval", "registry", "input", "config", "output"), args, strict=True
    ):
        argv.extend(["--" + key, str(path)])
    assert main(argv) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "READY"
    approval = review(lab, args[-1], "PROMOTE", "owner-1")
    receipt = root / "review"
    command = [
        "review-v2",
        "--registry",
        str(registry),
        "--review",
        str(approval),
        "--output",
        str(receipt),
    ]
    assert main(command) == 0
    assert json.loads((receipt / "review.json").read_bytes())["action"] == "PROMOTE"
    assert (receipt / "manifest.json").is_file()
    assert main(command) == 1
    assert main(argv) == 1
    assert not (args[-1] / "failure.json").exists()
