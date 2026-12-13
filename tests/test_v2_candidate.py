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
from test_v2_monitoring import rows, run, setup_study, write_json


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
    with pytest.raises(ValueError):
        review(lab, out, "ROLLBACK", "owner-1", "denied")
    rollback = review(lab, out, "ROLLBACK", "audit-1")
    restored = service.record_model_review(registry, rollback)
    assert restored["previous"] == result["champion"]
    assert restored["champion"] == result["previous"]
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
