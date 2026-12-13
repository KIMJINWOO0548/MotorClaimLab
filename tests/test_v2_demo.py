"""The offline walkthrough must create fresh, local, linked evidence."""

import hashlib
import json
import runpy
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "demo_v2.py"


def _demo(output):
    return runpy.run_path(str(_SCRIPT))["main"](["--output", str(output)])


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_demo_refuses_nonlocal_or_existing_outputs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    existing = tmp_path / "reports/runs/old"
    existing.mkdir(parents=True)
    marker = existing / "summary.json"
    marker.write_bytes(b"preserve")
    for path in ("docs/public", "reports/runs/../public", existing):
        assert _demo(path) == 1
    assert marker.read_bytes() == b"preserve"
    assert not (tmp_path / "docs").exists()
    assert not (tmp_path / "reports/public").exists()


def test_demo_replays_a_noisy_study_explanations_and_one_gate(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    output = Path("reports/runs/new")
    assert _demo(output) == 0
    summary = json.loads((output / "summary.json").read_bytes())
    assert summary["source"] == "synthetic" and summary["track"] == "claim_severity"
    assert summary["index_sha256"] == _sha(output / "index.html")
    dashboard = (output / "index.html").read_text(encoding="utf-8")
    assert 'name="comparison"' in dashboard and 'name="period"' in dashboard
    assert "PSI" in dashboard and "KS" in dashboard and "조사 없음" in dashboard
    assert "2023.10.27" in dashboard and "104.7%" in dashboard
    assert dashboard.count('id="policies"') == 1
    windows = summary["windows"]
    assert [row["status"] for row in windows] == ["PASS", "REVIEW", "RETRAIN_REQUESTED"]
    assert [row["exit_code"] for row in windows] == [0, 2, 3]
    assert [row["breach_count"] for row in windows] == [0, 1, 2]
    assert windows[1]["lower_95"] > 0 and windows[2]["lower_95"] > 0
    assert windows[2]["cost_per_1000_claims"] > windows[2]["reference_cost_per_1000_claims"]
    assert windows[2]["request_id"] and len(list(output.rglob("gate-request.json"))) == 1
    for item in (summary["study"], summary["explanation"], *windows):
        report = output / item["report"]
        assert report.is_file() and report.is_relative_to(output)
        assert item["manifest_sha256"] == _sha(report.parent / "manifest.json")
    lock = json.loads((output / "study/policy-selection.json").read_bytes())["decision"]
    assert lock["capacity"] == {"max_reviews": 300}
    assert lock["validation"]["rows"] == 1000
    assert 0.55 < lock["metrics"]["severity_logit"]["occurrence"]["roc_auc"] < 1
    cases = (output / "explanation/case-explanations.jsonl").read_bytes().splitlines()
    assert 1 <= len(cases) <= 2
    for row in cases:
        estimate = json.loads(row)["uncertainty"]
        assert estimate["resampling_units"] >= 30
        assert estimate["valid_draws"] >= 190
        assert estimate["probability_interval"] is not None
    assert not (output / "candidate").exists()


def test_demo_refuses_changed_final_monitor_before_publishing_index(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    main = runpy.run_path(str(_SCRIPT))["main"]
    run = main.__globals__["_run"]
    changed = []

    def swap_cost(root, name, *args, **kwargs):
        entry = run(root, name, *args, **kwargs)
        if name == "degraded-2":
            path = root / name / "monitor.json"
            data = json.loads(path.read_bytes())
            data["performance"]["value"] += 1
            path.write_text(json.dumps(data), encoding="utf-8")
            changed.append(name)
        return entry

    monkeypatch.setitem(main.__globals__, "_run", swap_cost)
    output = Path("reports/runs/tampered")
    code = main(["--output", str(output)])
    assert changed == ["degraded-2"]
    assert code == 1
    assert not (output / "index.html").exists() and not (output / "summary.json").exists()
