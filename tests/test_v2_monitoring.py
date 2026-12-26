"""Check drift, uncertainty, chronological gates and sealed monitor outputs."""

import hashlib
import json
import math
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from temporal_fixture import sample_rows, snapshot_file, temporal_files


def test_psi_ks_by_hand():
    from motorclaimlab.monitoring import ks_distance, psi

    assert psi([80, 20], [80, 20]) == 0
    expected = 20 / 101 * math.log(80.5 * 40.5 / (60.5 * 20.5))
    assert psi([80, 20], [60, 40]) == pytest.approx(expected, abs=1e-12, rel=0)
    assert ks_distance([1, 2, 3, 4], [3, 4, 5, 6]) == pytest.approx(0.5, abs=1e-12, rel=0)
    assert ks_distance([0] * 10, [0] * 9 + [1]) == 0.1
    assert ks_distance([5] * 10, [5, 5]) == 0


@pytest.mark.parametrize("bad", [[], [[1, 2]], [np.nan], [np.inf], ["0"], [True]])
def test_invalid_signal_inputs_rejected(bad):
    from motorclaimlab.monitoring import ks_distance, psi

    with pytest.raises(ValueError):
        ks_distance([1], bad)
    with pytest.raises(ValueError):
        psi(bad, [1])


@pytest.mark.parametrize("bad", [[0], [-1], [0.1], [1, 2]])
def test_psi_rejects_invalid_support(bad):
    from motorclaimlab.monitoring import psi

    with pytest.raises(ValueError):
        psi(bad, [1])


def test_frozen_bins_preserve_unknown_missing_and_constant_support():
    from motorclaimlab.monitoring import distribution_shift, reference_buckets

    reference = ["UNKNOWN", "MISSING", "MISSING", None]
    summary = reference_buckets(reference, categorical=True)
    assert summary == {"levels": ["MISSING", "UNKNOWN"], "counts": [2, 1, 0, 1]}
    result = distribution_shift(reference, ["A", "B", "MISSING", None], categorical=True)
    assert result["current_counts"] == [1, 0, 2, 1]
    assert result["unknown_rate"] == 0.5 and result["ks"] is None
    constant = distribution_shift([4] * 1000, [1] * 1000, categorical=False)
    assert constant["ks"] == 1 and constant["signal"] == "SEVERE"
    stable = distribution_shift([4] * 1000, [4] * 1000, categorical=False)
    assert stable["signal"] == "PASS" and stable["psi"] == 0


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def manifest_hash(directory):
    return hashlib.sha256((directory / "manifest.json").read_bytes()).hexdigest()


def setup_study(track="temporal_frequency"):
    from motorclaimlab.v2_temporal import run_temporal_study

    root = Path("reports/runs")
    source, config = temporal_files(root / "source", track, 1000)
    run_temporal_study(source, config, root / "study")
    return root


def monitor_files(
    root,
    name,
    frame,
    *,
    start,
    history=(),
    track="temporal_frequency",
    replaces=None,
    extra=None,
    as_of="2025-01-01T00:00:00Z",
    reference=None,
):
    folder = root / f"window-{name}"
    source = snapshot_file(folder, frame, track, as_of=as_of)
    wrapper = {
        "schema_version": 1,
        "start": start.isoformat(),
        "end": (start + timedelta(days=40)).isoformat(),
        "snapshot": source.name,
    }
    if replaces:
        wrapper["replaces"] = manifest_hash(root / replaces)
    wrapper.update(extra or {})
    path = write_json(folder / "window.json", wrapper)
    windows = [{"path": prior, "digest": manifest_hash(root / prior)} for prior in history]
    previous = write_json(root / f"history-{name}.json", {"schema_version": 1, "windows": windows})
    return reference or root / "study", path, previous, root / "registry.sqlite", root / name


def period(i=0):
    return pd.Timestamp("2023-09-01T00:00:00Z") + timedelta(days=40 * i)


def rows(i=0, *, track="temporal_frequency", degraded=False):
    frame = sample_rows(track, 1000, period(i), 5000 + 1000 * i)
    if degraded:
        frame["ClaimNb"] += 3
    return frame


def run(root, name, frame, i=0, **kwargs):
    from motorclaimlab.monitoring import run_monitor

    result = run_monitor(*monitor_files(root, name, frame, start=period(i), **kwargs))
    saved = json.loads((root / name / "monitor.json").read_bytes())
    assert (root / name / "manifest.json").is_file()
    assert result["status"] == saved["status"]
    return saved


def test_input_alert_retained_while_labels_pending(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = setup_study()
    frame = rows()
    frame.loc[0, "label_available_at"] = pd.NaT
    frame.loc[0, "ClaimNb"] = np.nan
    pending = run(root, "pending", frame)
    assert pending["status"] == "PERFORMANCE_PENDING" and pending["exit_code"] == 2
    frame["Region"] = "<script>new-value</script>"
    shifted = run(root, "shifted", frame, history=("pending",), replaces="pending")
    assert shifted["status"] == "REVIEW"
    assert shifted["performance"]["signal"] == "PERFORMANCE_PENDING"
    assert shifted["inputs"]["Region"]["unknown_rate"] == 1
    assert shifted["inputs"]["Region"]["signal"] == "SEVERE"
    assert shifted["rows"] == 1000 and shifted["mature_rows"] == 999
    assert shifted["breach_count"] == 0
    for artifact in ("monitor.json", "report.md", "report.html"):
        content = (root / "shifted" / artifact).read_text(encoding="utf-8")
        assert "new-value" not in content and "<script" not in content
        assert "Region" in content and "PERFORMANCE_PENDING" in content
        assert "분포는 경보 기준 이내입니다" not in content


@pytest.mark.parametrize("reuse", ["study", "monitor"])
def test_policy_id_cannot_reappear_under_new_observation_and_group(tmp_path, monkeypatch, reuse):
    monkeypatch.chdir(tmp_path)
    root = setup_study()
    prior = rows(degraded=True)
    run(root, "a", prior)
    duplicate = rows(1, degraded=True)
    duplicate.loc[0, "IDpol"] = 1 if reuse == "study" else prior.loc[0, "IDpol"]
    blocked = run(root, "duplicate", duplicate, 1, history=("a",))
    assert blocked["status"] == "BLOCKED_DATA" and blocked["exit_code"] == 4
    assert not (root / "duplicate/gate-request.json").exists()
    # Rejection cannot consume the valid next period or issue an early request.
    valid = run(root, "b", rows(1, degraded=True), 1, history=("a",))
    assert valid["status"] == "RETRAIN_REQUESTED" and valid["issued"]


def test_performance_only_two_windows_requests_retrain(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = setup_study()
    first = run(root, "a", rows(degraded=True))
    assert first["status"] == "REVIEW" and first["breach_count"] == 1
    assert first["performance"]["lower_95"] > 0
    assert first["performance"]["delta"] >= first["performance"]["limit"]
    assert all(signal["signal"] == "PASS" for signal in first["inputs"].values())
    assert not (root / "a" / "gate-request.json").exists()
    second = run(root, "b", rows(1, degraded=True), 1, history=("a",))
    assert second["status"] == "RETRAIN_REQUESTED" and second["exit_code"] == 3
    assert second["previous_digest"] == manifest_hash(root / "a")
    assert second["episode_id"] == first["episode_id"]
    assert second["request_id"] and second["breach_count"] == 2
    for ext in ("md", "html"):
        report = (root / "b" / f"report.{ext}").read_text(encoding="utf-8")
        assert "입력 9개와 점수 분포는 경보 기준 이내입니다." in report
        assert "성숙한 자료에서 성능 저하가 2회 연속 확인됐습니다." in report
    assert (root / "b" / "gate-request.json").is_file()
    evidence = json.loads((root / "b" / "gate-request.json").read_bytes())
    assert evidence["snapshot_as_of"] == "2025-01-01T00:00:00+00:00"
    assert evidence["latest_label_at"] == period(2).isoformat()
    third = run(root, "c", rows(2, degraded=True), 2, history=("a", "b"))
    assert third["request_id"] == second["request_id"]
    assert third["breach_count"] == 3


def test_gap_or_correction_changes_decision(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = setup_study()
    run(root, "a", rows(degraded=True))
    before = run(root, "c", rows(2, degraded=True), 2, history=("a",))
    assert before["breach_count"] == 1 and before["status"] == "REVIEW"
    corrected = run(root, "a-corrected", rows(), history=("a", "c"), replaces="a")
    assert corrected["status"] == "PASS" and corrected["exit_code"] == 0
    assert corrected["replaces_digest"] == manifest_hash(root / "a")
    after = run(root, "c-replay", rows(2, degraded=True), 2, history=("a-corrected",))
    assert after["decision_id"] != before["decision_id"]
    assert after["breach_count"] == 1


@pytest.mark.parametrize("cause", ["empty", "extra_score", "group", "tamper", "model", "outside"])
def test_bad_monitor_input_is_blocked_without_gate(tmp_path, monkeypatch, cause):
    from motorclaimlab.monitoring import run_monitor

    monkeypatch.chdir(tmp_path)
    root = setup_study()
    frame = rows()
    if cause == "empty":
        frame = frame.iloc[:0]
    if cause == "group":
        frame.loc[0, "group_id"] = "1"
    if cause == "outside":
        frame.loc[0, "score_at"] = period(1)
    args = monitor_files(
        root,
        "invalid",
        frame,
        start=period(),
        extra={"score_file": "unbound.csv"} if cause == "extra_score" else {},
    )
    if cause == "tamper":
        (root / "study" / "reference.json").write_bytes(b"{}")
    if cause == "model":
        source = args[1].with_name("snapshot.json")
        write_json(source, {**json.loads(source.read_bytes()), "model_version": "wrong"})
    result = run_monitor(*args)
    assert result["status"] == "BLOCKED_DATA" and result["exit_code"] == 4
    assert (args[-1] / "manifest.json").is_file()
    assert not (args[-1] / "gate-request.json").exists()


def test_severity_requires_both_classes_and_reports_cost_units(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    track = "claim_severity"
    root = setup_study(track)
    frame = rows(track=track)
    frame["LossAmount"] = 0
    under = run(root, "under", frame, track=track)
    assert under["status"] == "INSUFFICIENT" and under["performance"]["positives"] == 0
    assert under["exit_code"] == 2
    same = run(root, "same", rows(1, track=track), 1, history=("under",), track=track)
    assert same["status"] == "PASS"
    assert same["performance"]["metric"] == "cost_per_1000"
    assert same["performance"]["limit"] >= 100
    assert 0 <= same["performance"]["brier"] <= 1
    assert same["scenario"] == {"id": "example", "cost_unit": "units"}
    for filename in ("report.md", "report.html"):
        text = (root / "same" / filename).read_text(encoding="utf-8")
        assert "example" in text and "units" in text
    trace = json.loads((root / "same/execution.json").read_bytes())
    assert "original training" in trace["limitations"]


def test_row_order_replay_preserves_decision_and_cannot_overwrite(tmp_path, monkeypatch):
    from motorclaimlab.monitoring import run_monitor

    monkeypatch.chdir(tmp_path)
    root = setup_study()
    frame = rows(degraded=True)
    baseline = run(root, "ordered", frame)
    shuffled = run(root, "shuffled", frame.sample(frac=1, random_state=7))
    assert shuffled["decision_id"] == baseline["decision_id"]
    assert shuffled["performance"] == baseline["performance"]
    assert shuffled["status"] == baseline["status"] == "REVIEW"
    before = manifest_hash(root / "ordered")
    with pytest.raises(FileExistsError):
        run_monitor(
            root / "study",
            root / "window-ordered/window.json",
            root / "history-ordered.json",
            root / "registry.sqlite",
            root / "ordered",
        )
    assert manifest_hash(root / "ordered") == before


def test_label_and_support_gaps_clear_an_earlier_breach(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = setup_study()
    run(root, "a", rows(degraded=True))
    small = rows(1, degraded=True).iloc[:999]
    held = run(root, "small", small, 1, history=("a",))
    assert held["status"] == "INSUFFICIENT" and held["breach_count"] == 0
    next_bad = run(root, "c", rows(2, degraded=True), 2, history=("a", "small"))
    assert next_bad["status"] == "REVIEW" and next_bad["breach_count"] == 1
    assert next_bad["request_id"] is None


def test_one_outlying_block_is_not_a_reliable_performance_signal(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = setup_study()
    frame = rows()
    frame.loc[frame["score_at"] == period(), "ClaimNb"] += 10
    result = run(root, "shock", frame)
    signal = result["performance"]
    assert signal["delta"] >= signal["limit"]
    assert signal["lower_95"] <= 0 < signal["upper_95"]
    assert result["status"] == "PASS" and result["breach_count"] == 0


def test_monitor_cannot_see_a_decision_from_a_later_snapshot(tmp_path, monkeypatch):
    from motorclaimlab.monitoring import run_monitor

    monkeypatch.chdir(tmp_path)
    root = setup_study()
    run(root, "a", rows(degraded=True))
    args = monitor_files(root, "past", rows(1, degraded=True), start=period(1), history=("a",))
    source = args[1].with_name("snapshot.json")
    write_json(
        source, {**json.loads(source.read_bytes()), "snapshot_as_of": "2024-01-01T00:00:00Z"}
    )
    result = run_monitor(*args)
    assert result["status"] == "BLOCKED_DATA"
    assert not (root / "past" / "gate-request.json").exists()


def test_missing_command_file_is_an_io_failure_not_a_completed_signal(tmp_path, monkeypatch):
    from motorclaimlab.monitoring import run_monitor

    monkeypatch.chdir(tmp_path)
    root = Path("reports/runs")
    with pytest.raises(OSError):
        run_monitor(
            root / "missing",
            root / "missing-window.json",
            root / "history.json",
            root / "registry.sqlite",
            root / "result",
        )
    assert not (root / "result" / "manifest.json").exists()
