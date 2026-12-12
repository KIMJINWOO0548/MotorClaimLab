"""Exercise public study, explanation and monitoring entry points on synthetic timelines."""

import hashlib
import json
from pathlib import Path

import pytest
from temporal_fixture import sample_rows, snapshot_file, temporal_files

from motorclaimlab.__main__ import main


def _write(path, record):
    path.write_text(json.dumps(record), encoding="utf-8")
    return str(path)


def _study(tmp_path, track):
    manifest, config = temporal_files(tmp_path / "inputs", track)
    study = tmp_path / "reports/runs/study"
    assert (
        main(
            [
                "study-v2",
                "--input",
                str(manifest),
                "--config",
                str(config),
                "--output",
                str(study),
            ]
        )
        == 0
    )
    assert (study / "reference.json").is_file()
    return study


@pytest.mark.parametrize("track", ["temporal_frequency", "claim_severity"])
def test_temporal_study_and_local_explanation_preserve_units(track, tmp_path, monkeypatch):
    from motorclaimlab import v2_explain

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(v2_explain, "_DRAWS", 2)
    study = _study(tmp_path, track)
    html = (study / "report.html").read_text(encoding="utf-8")
    severity = track == "claim_severity"
    assert ("1,000건" if severity else "100 노출년") in html
    assert "합성" in html and "성능 기준" in html
    assert ("포아송 편차" in html) != severity
    cases = _write(
        tmp_path / "cases.json",
        {
            "schema_version": 1,
            "study_digest": hashlib.sha256((study / "manifest.json").read_bytes()).hexdigest(),
            "observation_ids": ["121", "41"],
        },
    )
    output = study.parent / "explanations"
    assert (
        main(
            [
                "explain-v2",
                "--study",
                str(study),
                "--cases",
                cases,
                "--output",
                str(output),
            ]
        )
        == 0
    )
    rows = [
        json.loads(row) for row in (output / "case-explanations.jsonl").read_bytes().splitlines()
    ]
    assert [r["partition"] for r in rows] == ["test", "validation"]
    assert all("observation_id" not in r and "LossAmount" not in r for r in rows)
    for row in rows:
        assert row["track"] == track and row["status"] == "HUMAN_REVIEW"
        assert row["uncertainty"]["resampling_units"] == 40
        assert row["uncertainty"]["reason"] == "INSUFFICIENT_VALID_DRAWS"
        point = row["point"]
        scale = "logit" if severity else "log_rate"
        assert point["base_" + scale] + sum(point["contributions"].values()) == pytest.approx(
            point[scale], abs=1e-8
        )
        assert ("exposure_years" in row) != severity
        assert ("annual_frequency" in point) != severity
    assert (output / "case-report.html").is_file()


def test_monitor_small_synthetic_window_reports_insufficient_not_pass(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    study = _study(tmp_path, "temporal_frequency")
    root = study.parent
    current = sample_rows(rows=40, start="2023-09-01T00:00:00Z", offset=200)
    snapshot = snapshot_file(root / "current", current)
    window = _write(
        root / "window.json",
        {
            "schema_version": 1,
            "snapshot": snapshot.relative_to(root).as_posix(),
            "start": "2023-09-01T00:00:00Z",
            "end": "2023-10-11T00:00:00Z",
        },
    )
    history = _write(root / "history.json", {"schema_version": 1, "windows": []})
    output = root / "monitor"
    assert (
        main(
            [
                "monitor-v2",
                "--reference",
                str(study),
                "--window",
                window,
                "--history",
                history,
                "--registry",
                str(root / "requests.db"),
                "--output",
                str(output),
            ]
        )
        == 2
    )
    assert (output / "manifest.json").is_file()
    assert "INSUFFICIENT" in (output / "report.html").read_text(encoding="utf-8")
    assert not list(Path.cwd().glob("*.db"))
