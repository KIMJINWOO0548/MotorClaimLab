"""Exercise idempotent review receipts, competing grants and frozen evidence."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from temporal_fixture import snapshot_file
from test_v2_candidate import approve, review
from test_v2_candidate import issued as issued
from test_v2_candidate import lab as lab
from test_v2_monitoring import rows, run


def test_review_cannot_create_an_unprovisioned_registry(tmp_path, monkeypatch):
    from motorclaimlab.v2_model_review import record_model_review

    monkeypatch.chdir(tmp_path)
    root = tmp_path / "reports/runs"
    root.mkdir(parents=True)
    path = root / "self.json"
    path.write_text(json.dumps({"action": "PROMOTE", "role": "PROMOTER"}))
    with pytest.raises(ValueError):
        record_model_review(root / "missing.sqlite", path, output_dir=root / "copy")
    assert not (root / "missing.sqlite").exists()
    assert not (root / "copy").exists()


@pytest.fixture
def ready(lab):
    params = approve(lab)
    lab[0].run_candidate(*params)
    return params[-1]


def test_hold_consumes_only_the_request_and_blocks_a_waiting_promotion(lab, ready):
    service, _, registry = lab
    promote = review(lab, ready, "PROMOTE", "owner-1")
    hold = review(lab, ready, "HOLD", "owner-1")
    receipt = service.record_model_review(registry, hold)
    assert receipt["previous"] == receipt["champion"]
    assert receipt["action"] == "HOLD"
    with pytest.raises(ValueError):
        service.record_model_review(registry, promote)
    with closing(sqlite3.connect(registry)) as db:
        assert db.execute("SELECT status FROM gate_requests").fetchone() == ("HELD",)
        assert db.execute("SELECT revision FROM model_heads").fetchone() == (0,)


def test_automatic_hold_cannot_be_overridden_by_promoter(lab):
    from motorclaimlab.temporal import load_temporal

    service, root, registry = lab
    snapshot = load_temporal(root / "future/snapshot.json", require_mature=True)
    # Vary only the future outcomes. The frozen estimate will be severely undercalibrated.
    frame = snapshot.frame.copy()
    frame.loc[frame.index[-1000:], "ClaimNb"] += 5
    path = snapshot_file(root / "high", frame, as_of=snapshot.snapshot_as_of.isoformat())
    params = approve(lab, files=(path, root / "future/config.json"))
    result = service.run_candidate(*params)
    assert result["status"] == "HELD"
    promote = review(lab, params[-1], "PROMOTE", "owner-1")
    with pytest.raises(ValueError):
        service.record_model_review(registry, promote)
    hold = review(lab, params[-1], "HOLD", "owner-1")
    held = service.record_model_review(registry, hold)
    assert held["previous"] == held["champion"]
    assert held["revision"] == 0


@pytest.mark.parametrize("change", ["original", "extra", "study", "history", "version"])
def test_promotion_rechecks_both_seals_inventory_and_current_lineage(lab, ready, change):
    service, root, registry = lab
    approval = review(lab, ready, "PROMOTE", "owner-1")
    if change == "extra":
        (ready / "unlisted.json").write_bytes(b"{}")
    elif change == "history":
        run(root, "c", rows(2), 2, history=("a", "b"))
    elif change == "version":
        with closing(sqlite3.connect(registry)) as db, db:
            db.execute("UPDATE model_heads SET revision=revision+1")
    else:
        path = root / "study" if change == "original" else ready / "study"
        (path / "report.md").write_bytes(b"replacement")
    with pytest.raises(ValueError):
        service.record_model_review(registry, approval)
    with closing(sqlite3.connect(registry)) as db:
        assert db.execute("SELECT status FROM gate_requests").fetchone() == ("OPEN",)
    if change == "history":
        # A stale result must remain closable by its authorized owner.
        hold = review(lab, ready, "HOLD", "owner-1")
        closed = service.record_model_review(registry, hold)
        assert closed["action"] == "HOLD" and closed["previous"] == closed["champion"]


def test_concurrent_review_and_receipt_replay_do_not_repeat_a_transition(lab, ready):
    service, root, registry = lab
    approval = review(lab, ready, "PROMOTE", "owner-1")
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, repeated = pool.map(
            lambda _: service.record_model_review(registry, approval), [1, 2]
        )
    assert repeated == first
    reversal = review(lab, ready, "ROLLBACK", "audit-1")
    service.record_model_review(registry, reversal)
    output = root / "copy"
    assert service.record_model_review(registry, approval, output_dir=output) == first
    assert json.loads((output / "review.json").read_bytes()) == first
    with closing(sqlite3.connect(registry)) as db:
        assert db.execute("SELECT champion,revision FROM model_heads").fetchone() == (
            first["previous"],
            2,
        )
        assert db.execute(
            "SELECT count(*) FROM model_events WHERE action='PROMOTE'"
        ).fetchone() == (1,)


def test_output_may_not_modify_a_sealed_candidate(lab, ready):
    service, _, registry = lab
    grant = review(lab, ready, "PROMOTE", "owner-1")
    with pytest.raises(ValueError):
        service.record_model_review(registry, grant, output_dir=ready / "child")
    assert not (ready / "child").exists()
    assert service.record_model_review(registry, grant)["action"] == "PROMOTE"


@pytest.mark.parametrize("change", ["expired", "evidence", "approval"])
def test_race_during_history_validation_cannot_commit(lab, ready, monkeypatch, change):
    from motorclaimlab import v2_model_review

    service, _, registry = lab
    approval = review(lab, ready, "PROMOTE", "owner-1")
    verify = v2_model_review.history_digest

    def advance_clock(*args):
        result = verify(*args)
        if change == "expired":
            monkeypatch.setattr(service, "_now", lambda: datetime.now(UTC) + timedelta(days=2))
        elif change == "evidence":
            (ready / "report.md").write_bytes(b"replaced")
        else:
            approval.write_bytes(approval.read_bytes() + b" ")
        return result

    monkeypatch.setattr(v2_model_review, "history_digest", advance_clock)
    with pytest.raises(ValueError, match="expired" if change == "expired" else None):
        service.record_model_review(registry, approval)
    with closing(sqlite3.connect(registry)) as db:
        assert db.execute("SELECT revision FROM model_heads").fetchone() == (0,)
        assert db.execute("SELECT status FROM gate_requests").fetchone() == ("OPEN",)
        assert db.execute("SELECT state FROM model_candidates").fetchone() == ("READY",)
