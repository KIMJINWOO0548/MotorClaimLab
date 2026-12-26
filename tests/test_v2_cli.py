"""Exercise a single synthetic review journey, including the independent audit trail."""

import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from motorclaimlab.temporal import load_temporal
from motorclaimlab.v2_bundle import digest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _read(path):
    return json.loads(path.read_bytes())


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def demo():
    with pytest.MonkeyPatch.context() as mp:
        mp.syspath_prepend(str(SCRIPTS))
        import demo_review_v2

        return demo_review_v2


def test_new_period_can_keep_the_last_shift_without_reusing_rows(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import demo_v2

    start = datetime(2024, 1, 1, tzinfo=UTC)
    original = demo_v2._rows(start, 6)
    assert original.equals(demo_v2._rows(start, 6, logit_shift=3.0))
    new = demo_v2._rows(start, 7, logit_shift=3.0)
    for column in ("observation_id", "group_id"):
        assert set(original[column]).isdisjoint(new[column])
    assert new.LossAmount.ge(10000).sum() < demo_v2._rows(start, 7).LossAmount.ge(10000).sum()


def test_review_demo_rejects_bad_arguments_and_preserves_prior_work(demo, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    old = Path("reports/runs/previous")
    old.mkdir(parents=True)
    marker = old / "review-summary.json"
    marker.write_bytes(b"keep")
    for path in ("docs/public", "reports/runs/../elsewhere", old):
        assert demo.main(["--output", str(path)]) == 1
    assert marker.read_bytes() == b"keep"
    assert not Path("docs").exists() and not Path("reports/elsewhere").exists()
    with pytest.raises(SystemExit, match="2"):
        demo.main(["--output", "reports/runs/invalid", "--action", "PROMOTE"])
    assert not Path("reports/runs/invalid").exists()


def test_monitor_failure_cannot_publish_a_decision(demo, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def fail(_root, *, delayed_labels=False):
        assert delayed_labels is True
        raise RuntimeError("No verified gate request")

    monkeypatch.setattr(demo.demo_v2, "_generate", fail)
    root = Path("reports/runs/stopped")
    assert demo.main(["--output", str(root)]) == 1
    assert not (root / "candidate").exists()
    assert not (root / "review").exists()
    assert not (root / "review-summary.json").exists()


@pytest.fixture(scope="module")
def run(demo, tmp_path_factory):
    base = tmp_path_factory.mktemp("r")
    root = base / "reports/runs/new"
    with pytest.MonkeyPatch.context() as mp:
        mp.chdir(base)
        summary = demo.run_demo(root)
    assert summary == _read(root / "review-summary.json")
    return root, summary


def test_real_cli_binds_the_monitor_request_to_one_fresh_candidate(run):
    root, summary = run
    assert summary["source"] == "synthetic" and summary["track"] == "claim_severity"
    assert summary["seed"] == 20261101
    monitor = summary["monitor"]
    assert monitor["statuses"] == ["PASS", "REVIEW", "RETRAIN_REQUESTED"]
    windows = [root / name for name in monitor["windows"]]
    assert [p.name for p in windows] == ["normal", "degraded-1", "degraded-2"]
    assert [_read(p / "monitor.json")["exit_code"] for p in windows] == [0, 2, 3]
    assert list(root.rglob("gate-request.json")) == [windows[-1] / "gate-request.json"]
    request = _read(windows[-1] / "gate-request.json")
    evaluation = _read(root / "candidate/candidate-evaluation.json")
    assert monitor["request_id"] == request["request_id"] == evaluation["request_id"]
    assert evaluation["reference_digest"] == _sha(root / "monitoring/study/manifest.json")
    assert evaluation["study_digest"] == _sha(root / "candidate/study/manifest.json")
    assert evaluation["approval_sha256"] == _sha(root / "train-approval.json")
    candidate = summary["candidate"]
    comparison = candidate["comparison"]
    assert comparison == evaluation["comparison"]
    assert comparison["rows"] == 1000 and comparison["blocks"] == 40
    assert comparison["metric"] == "cost_per_1000" and comparison["unit"] == "units"
    assert comparison["delta"] == comparison["candidate"]["value"] - comparison["champion"]["value"]
    checks = comparison["checks"]
    assert checks["capacity"] == (comparison["candidate"]["reviews"] <= 300)
    assert checks["calibration"] == (comparison["candidate"]["calibration_gap"] <= 0.05)
    failed = sorted(name for name, passed in checks.items() if not passed)
    assert candidate["failed_checks"] == failed
    assert (candidate["status"], candidate["exit_code"]) == (
        ("HELD", 2) if failed else ("READY", 0)
    )
    assert candidate["status"] == evaluation["status"]
    assert candidate["exit_code"] == _read(root / "candidate/execution.json")["exit_code"]
    assert (root / candidate["report"]).is_file()
    assert _sha(root / "index.html") == summary["index_sha256"]
    public = root / "public/index.html"
    assert _sha(public) == summary["public_index_sha256"]
    page = public.read_text(encoding="utf-8")
    assert f"{comparison['candidate']['reviews']:,}건" in page
    assert request["request_id"] not in page and summary["review"]["event_digest"] not in page


def test_audit_separates_training_from_hold_and_preserves_champion(run, monkeypatch):
    root, summary = run
    monkeypatch.chdir(root.parents[2])
    registry = root / "monitoring/requests.sqlite"
    review = summary["review"]
    receipt = _read(root / review["receipt"])
    assert review["reason"] == "DEMO_HOLD_ONLY" and review["champion_unchanged"] is True
    assert review["action"] == receipt["action"] == "HOLD"
    assert (
        receipt["champion"] == receipt["previous"] == _sha(root / "monitoring/study/manifest.json")
    )
    assert receipt["evidence"] == _sha(root / "candidate/manifest.json")
    assert receipt["approval"] == _sha(root / "hold-approval.json")
    assert receipt["request_id"] == summary["monitor"]["request_id"]
    assert receipt.pop("event_digest") == digest(receipt) == review["event_digest"]
    assert _read(root / "review/manifest.json")["event_digest"] == review["event_digest"]
    with closing(sqlite3.connect(registry)) as db:
        events = db.execute("SELECT action,receipt FROM model_events ORDER BY seq").fetchall()
        assert [e[0] for e in events] == [
            "RESERVED",
            "EVALUATING",
            summary["candidate"]["status"],
            "HOLD",
        ]
        assert db.execute("SELECT champion,revision FROM model_heads").fetchall() == [
            (receipt["champion"], 0)
        ]
        assert db.execute("SELECT status FROM gate_requests").fetchall() == [("HELD",)]
        assert db.execute("SELECT state FROM model_candidates").fetchall() == [("CLOSED_HELD",)]
    risk = json.loads(events[0][1])["actor"]
    assert risk != receipt["actor"]
    from motorclaimlab.v2_candidate import authorize

    with pytest.raises(ValueError, match="cannot authorize"):
        authorize(registry, risk, root / "hold-approval.json")


def test_read_only_verifiers_reconcile_the_same_completed_demo(run, monkeypatch):
    from motorclaimlab.audit import verify_case_evidence
    from motorclaimlab.v2_registry_audit import verify_registry

    root, _ = run
    monkeypatch.chdir(root.parents[2])
    monitoring = root / "monitoring"
    registry = monitoring / "requests.sqlite"
    before = _sha(registry)
    assert verify_registry(registry) == {
        "status": "CONSISTENT",
        "tracks": {
            "claim_severity": {
                "active_windows": 3,
                "replaced_windows": 1,
                "requests": {"OPEN": 0, "HELD": 1, "INVALIDATED": 0, "PROMOTED": 0},
                "model_events": 4,
                "candidates": 1,
                "revision": 0,
            }
        },
    }
    assert _sha(registry) == before
    tip = _read(monitoring / "summary.json")["explanation"]["manifest_sha256"]
    assert verify_case_evidence([monitoring / "explanation"], expected_manifest_digest=tip) == {
        "status": "VERIFIED",
        "scope": "FULL_CHAIN",
        "bundles": 1,
        "explanations": 2,
        "reviews": 0,
        "corrections": 0,
    }


def test_immature_labels_withhold_performance_and_issue_no_request(run):
    root, summary = run
    monitoring = root / "monitoring"
    output = monitoring / "pending"
    pending = _read(output / "monitor.json")
    corrected = _read(monitoring / "degraded-2/monitor.json")
    assert (output / "report.html").is_file()
    assert pending["exit_code"] == 2 and pending["status"] == "PERFORMANCE_PENDING"
    assert pending["performance"]["reason"] == "IMMATURE_LABELS"
    assert pending["performance"]["signal"] == "PERFORMANCE_PENDING"
    assert "value" not in pending["performance"] and "cost_breakdown" not in pending["performance"]
    assert pending["breach_count"] == 0 and pending["request_id"] is None
    assert not (output / "gate-request.json").exists()

    assert corrected["replaces_digest"] == _sha(output / "manifest.json")
    assert corrected["replaces_id"] == pending["decision_id"]
    assert corrected["previous_digest"] == _sha(monitoring / "degraded-1/manifest.json")
    assert corrected["inputs"] == pending["inputs"]
    assert corrected["review_load"] == pending["review_load"]
    assert pending["mature_rows"] == 975 and corrected["mature_rows"] == 1000
    assert summary["monitor"]["delayed"] == {
        "rows": 1000,
        "mature_rows": 975,
        "status": "PERFORMANCE_PENDING",
        "performance_signal": "PERFORMANCE_PENDING",
        "reviews": pending["review_load"]["reviews"],
        "limit": 300,
        "corrected_mature_rows": 1000,
        "corrected_status": "RETRAIN_REQUESTED",
    }

    early = load_temporal(monitoring / "data-pending.json", require_mature=False)
    late = load_temporal(monitoring / "data-2.json", require_mature=True)
    assert early.snapshot_as_of == datetime.fromisoformat(pending["end"])
    assert late.snapshot_as_of == early.snapshot_as_of + timedelta(days=1)
    assert late.snapshot_as_of < datetime.fromisoformat(
        _read(root / "future-config.json")["windows"]["train"]["start"]
    )
    labels = ["LossAmount", "label_available_at"]
    assert early.frame.drop(columns=labels).equals(late.frame.drop(columns=labels))
    for column in labels:
        assert early.frame[column].isna().tolist() == [False] * 975 + [True] * 25
        assert early.frame[column].iloc[:975].tolist() == late.frame[column].iloc[:975].tolist()
    assert late.frame["label_available_at"].iloc[-25:].eq(late.snapshot_as_of).all()


def test_only_the_late_labels_may_change(demo, tmp_path):
    start = datetime(2023, 9, 18, tzinfo=UTC)
    end = start + timedelta(days=40)
    frame = demo.demo_v2._rows(start, 6)
    missing = frame.index[-25:]
    early = frame.copy()
    early.loc[missing, ["LossAmount", "label_available_at"]] = None
    frame.loc[missing, "label_available_at"] = end + timedelta(days=1)
    demo.demo_v2._snapshot(tmp_path, "early", early, end)
    demo.demo_v2._snapshot(tmp_path, "late", frame, end + timedelta(days=1))
    before = load_temporal(tmp_path / "early.json", require_mature=False)
    after = load_temporal(tmp_path / "late.json", require_mature=True)
    check = demo.demo_v2._check_arrival
    check(before, after)
    for column, value in (
        ("observation_id", "new-observation"),
        ("group_id", "new-group"),
        ("DrivAge", after.frame.loc[0, "DrivAge"] + 1),
        ("LossAmount", after.frame.loc[0, "LossAmount"] + 1),
        ("label_available_at", end),
    ):
        changed = after.frame.copy()
        changed.loc[0, column] = value
        with pytest.raises(ValueError):
            check(before, replace(after, frame=changed))
    with pytest.raises(ValueError):
        check(before, replace(after, snapshot_as_of=end + timedelta(days=2)))


def test_changed_demo_inputs_stop_before_training_proposal(demo, run, tmp_path, monkeypatch):
    root, _ = run
    monitoring = root / "monitoring"
    summary = _read(monitoring / "summary.json")

    def unreachable(*args, **kwargs):
        pytest.fail("Unverified monitoring inputs must stop before the training proposal")

    monkeypatch.setattr(demo.service, "candidate_proposal", unreachable)
    assert demo._review_config(monitoring, summary) == _read(monitoring / "config.json")
    changed = tmp_path / "changed"
    changed.mkdir()
    shutil.copytree(monitoring / "study", changed / "study")
    config = _read(monitoring / "config.json")
    config["seed"] += 1
    (changed / "config.json").write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match="configuration"):
        demo._evaluate(tmp_path, None, None, changed, summary, None)

    summary["delayed"]["reviews"] -= 1
    with pytest.raises(ValueError, match="delayed-label summary"):
        demo._evaluate(tmp_path, None, None, monitoring, summary, None)
