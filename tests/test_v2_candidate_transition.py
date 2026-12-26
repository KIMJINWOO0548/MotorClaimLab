"""New authority, interruption and manual disposition boundaries at the test-score instant."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest
from temporal_fixture import snapshot_file
from test_v2_candidate import approve, expires, review
from test_v2_candidate import issued as issued
from test_v2_candidate import lab as lab
from test_v2_monitoring import rows, run, write_json


def test_real_calibration_failure_holds_the_candidate_and_forbids_promotion(lab):
    service, root, registry = lab
    frame = pd.read_csv(root / "future/observations.csv")
    frame.loc[frame["IDpol"] > 13000, "ClaimNb"] += 3
    as_of = json.loads((root / "future/snapshot.json").read_bytes())["snapshot_as_of"]
    source = snapshot_file(root / "shifted", frame, as_of=as_of)
    params = approve(lab, files=(source, root / "future/config.json"))
    result = service.run_candidate(*params)
    assert result["status"] == "HELD" and result["exit_code"] == 2
    record = json.loads((params[-1] / "candidate-evaluation.json").read_bytes())
    assert record["comparison"]["checks"]["calibration"] is False
    with pytest.raises(ValueError):
        service.record_model_review(registry, review(lab, params[-1], "PROMOTE", "owner-1"))
    service.record_model_review(registry, review(lab, params[-1], "HOLD", "owner-1"))
    with closing(sqlite3.connect(registry)) as db:
        assert db.execute("SELECT revision FROM model_heads").fetchone() == (0,)
        assert db.execute("SELECT status FROM gate_requests").fetchone() == ("HELD",)


def _recovery(lab, candidate_id, expected_state):
    service, root, registry = lab
    proposal = service.recovery_proposal(
        registry, candidate_id, expected_state, expires_at=expires()
    )
    path = write_json(root / f"recovery-{expected_state}.json", proposal)
    with pytest.raises(ValueError):
        service.authorize(registry, "risk-1", path)
    service.authorize(registry, "owner-1", path)
    return path


@pytest.mark.parametrize("change", ["expired", "new_monitor"])
def test_revocation_between_lock_and_scoring_does_not_open_holdout(lab, monkeypatch, change):
    from motorclaimlab import v2_temporal

    service, root, registry = lab
    params = approve(lab)
    execute = service._execute_study
    evaluate = v2_temporal._evaluate
    crossed = []

    def no_candidate_test(frame, *args, **kwargs):
        assert not (frame["IDpol"] > 13000).any()
        return evaluate(frame, *args, **kwargs)

    def interrupt(*args, before_test, **kwargs):
        def invalidate(decision_digest):
            crossed.append(decision_digest)
            if change == "expired":
                monkeypatch.setattr(service, "_now", lambda: datetime.now(UTC) + timedelta(days=1))
            else:
                run(root, "later", rows(2), 2, history=("a", "b"))
            before_test(decision_digest)

        return execute(*args, before_test=invalidate, **kwargs)

    monkeypatch.setattr(service, "_execute_study", interrupt)
    monkeypatch.setattr(v2_temporal, "_evaluate", no_candidate_test)
    with pytest.raises(ValueError):
        service.run_candidate(*params)
    assert len(crossed) == 1
    failure = json.loads((params[-1] / "failure.json").read_bytes())
    assert failure["status"] == "FAILED_BEFORE"
    with closing(sqlite3.connect(registry)) as db:
        assert db.execute("SELECT count(*) FROM used_population").fetchone() == (0,)
    if change == "new_monitor":
        hold = _recovery(lab, failure["candidate_id"], "FAILED_BEFORE")
        assert service.recover_candidate(registry, hold)["action"] == "CLOSED_HELD"
        with closing(sqlite3.connect(registry)) as db:
            assert db.execute("SELECT status FROM gate_requests").fetchone() == ("HELD",)


@pytest.mark.parametrize("before", [True, False])
def test_process_loss_requires_explicit_recovery_and_never_releases_scores(
    lab, monkeypatch, before
):
    service, _, registry = lab
    params = approve(lab)

    def stop(*args, **kwargs):
        raise SystemExit(137)

    with monkeypatch.context() as patch:
        patch.setattr(service, "replay_temporal_study" if before else "compare_candidates", stop)
        with pytest.raises(SystemExit):
            service.run_candidate(*params)
    expected = "RESERVED" if before else "EVALUATING"
    with closing(sqlite3.connect(registry)) as db:
        candidate, state = db.execute("SELECT candidate_id,state FROM model_candidates").fetchone()
        assert state == expected
        n = db.execute("SELECT count(*) FROM used_population").fetchone()[0]
        assert n == (0 if before else 12000)
    with pytest.raises(ValueError):
        service.recovery_proposal(registry, "0" * 64, expected, expires_at=expires())
    with pytest.raises(ValueError):
        service.recovery_proposal(registry, candidate, "READY", expires_at=expires())
    from motorclaimlab.v2_registry_audit import verify_registry

    assert verify_registry(registry)["status"] == "CONSISTENT"
    grant = _recovery(lab, candidate, expected)
    with pytest.raises(ValueError):
        service.recover_candidate(registry, grant)
    recovered = service.recover_candidate(registry, grant, process_stopped=True)
    assert recovered["action"] == ("FAILED_BEFORE" if before else "FAILED_AFTER")
    assert verify_registry(registry)["status"] == "CONSISTENT"
    with pytest.raises(ValueError):
        service.recover_candidate(registry, grant, process_stopped=True)
    with closing(sqlite3.connect(registry)) as db:
        assert db.execute("SELECT count(*) FROM used_population").fetchone()[0] == n
    if before:
        assert (
            service.run_candidate(*approve(lab, "resume", resume_of=candidate))["status"] == "READY"
        )
    else:
        with pytest.raises(ValueError):
            service.run_candidate(*approve(lab, "forbidden"))
