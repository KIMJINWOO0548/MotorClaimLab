"""Calendars, exact observation membership, maturity and held-out study behavior."""

import hashlib
import json

import numpy as np
import pandas as pd
import pytest
from temporal_fixture import sample_rows, snapshot_file, temporal_files

from motorclaimlab.v2_bundle import load_bundle


def _read(path):
    return json.loads(path.read_bytes())


def _write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def _frame(root):
    return pd.read_csv(root / "observations.csv", dtype={"observation_id": str, "group_id": str})


def test_temporal_half_open_and_embargo(tmp_path):
    from motorclaimlab.temporal import WindowPlan, chronological_split, load_temporal

    manifest, config = temporal_files(tmp_path)
    plan = WindowPlan.from_dict(_read(config)["windows"])
    frame = _frame(tmp_path)
    # At exactly train.end the observation belongs to the embargo, not train.
    gap = sample_rows(rows=1, start="2023-02-10T09:00:00+09:00", offset=1000)
    manifest = snapshot_file(tmp_path, pd.concat([frame, gap]))
    snapshot = load_temporal(manifest, require_mature=True)
    assert snapshot.frame.score_at.iloc[40] == pd.Timestamp("2023-02-10T00:00:00Z")
    splits = chronological_split(snapshot, plan)
    assert {k: len(v) for k, v in splits.items()} == {
        "train": 40,
        "validation": 40,
        "performance_reference": 40,
        "test": 40,
    }
    assert splits["validation"].iloc[0].observation_id == "41"
    assert not any("1001" in set(v.observation_id) for v in splits.values())
    assert len(snapshot.frame) == 161
    raw = _read(config)["windows"]
    raw["embargo_days"] = 20
    with pytest.raises(ValueError, match="embargo"):
        WindowPlan.from_dict(raw)


@pytest.mark.parametrize(
    "key, value",
    [
        ("score_at", "2023-01-01T00:00:00"),
        ("score_at", "2025-01-02T00:00:00Z"),
        ("feature_available_at", "2023-01-01T00:00:01Z"),
        ("outcome_start", "2022-12-31T23:59:59Z"),
        ("outcome_end", "2023-01-01T00:00:00Z"),
        ("label_available_at", "2023-01-01T23:59:59Z"),
        ("label_available_at", "2025-01-01T00:00:01Z"),
        ("label_available_at", ""),
        ("ClaimNb", ""),
        ("ClaimNb", "-1"),
        ("Exposure", "0"),
        ("Exposure", "inf"),
        ("Density", "-1"),
        ("IDpol", "2"),
        ("observation_id", "2"),
        ("group_id", ""),
    ],
)
def test_group_or_availability_leakage_rejected(tmp_path, key, value):
    from motorclaimlab.temporal import load_temporal

    frame = sample_rows().astype(object)
    frame.loc[0, key] = value
    manifest = snapshot_file(tmp_path, frame)
    with pytest.raises(ValueError):
        load_temporal(manifest, require_mature=False)


@pytest.mark.parametrize(
    "key, value",
    [
        ("group_id", "41"),
        ("label_available_at", "2023-03-01T00:00:00Z"),
    ],
)
def test_cross_window_leakage_rejected_before_fit(tmp_path, key, value):
    from motorclaimlab.temporal import WindowPlan, chronological_split, load_temporal

    _, config = temporal_files(tmp_path)
    frame = _frame(tmp_path)
    frame.loc[0, key] = value
    snapshot = load_temporal(snapshot_file(tmp_path, frame), require_mature=True)
    with pytest.raises(ValueError, match="group|matur"):
        chronological_split(snapshot, WindowPlan.from_dict(_read(config)["windows"]))


@pytest.mark.parametrize(
    "track, target", [("claim_severity", "LossAmount"), ("temporal_frequency", "ClaimNb")]
)
def test_pending_label_stays_pending(tmp_path, track, target):
    from motorclaimlab.temporal import load_temporal

    frame = sample_rows(track)
    frame.loc[0, [target, "label_available_at"]] = None
    manifest = snapshot_file(tmp_path, frame, track)
    snapshot = load_temporal(manifest, require_mature=False)
    assert snapshot.mature is False
    assert snapshot.audit["pending_rows"] == 1
    assert pd.isna(snapshot.frame.iloc[0][target])
    assert pd.isna(snapshot.frame.iloc[0].label_available_at)
    if track == "temporal_frequency":
        assert snapshot.audit["exposure"] == 30
        assert snapshot.frame.iloc[0].Exposure == 1
    with pytest.raises(ValueError, match="pending"):
        load_temporal(manifest, require_mature=True)


@pytest.mark.parametrize(
    "field,value",
    [
        ("source", "historical"),
        ("features", ["LossAmount"]),
        ("features", ["VehPower", "VehPower"]),
        ("data_file", "../observations.csv"),
        ("data_sha256", "0" * 64),
        ("snapshot_as_of", "2023-12-01"),
        ("timezone", "guess"),
        ("period_version", ""),
    ],
)
def test_claim_admission_rejects_unverified_schema(tmp_path, field, value):
    from motorclaimlab.temporal import load_temporal

    manifest, _ = temporal_files(tmp_path, "claim_severity")
    _write(manifest, {**_read(manifest), field: value})
    with pytest.raises(ValueError):
        load_temporal(manifest, require_mature=True)


def test_openml_has_no_temporal_result(tmp_path):
    from motorclaimlab.temporal import load_temporal

    path = tmp_path / "freMTPL2freq.arff"
    path.write_bytes(b"@RELATION freMTPL2freq")
    with pytest.raises(ValueError, match="BLOCKED_DATA"):
        load_temporal(path, require_mature=False)


def test_calendar_blocks_keep_ties_and_abstain_on_crossing_groups(tmp_path):
    from motorclaimlab.temporal import WindowSpec, load_temporal, resampling_blocks

    frame = sample_rows(rows=8, days=4)
    window = WindowSpec("2023-01-01T00:00Z", "2023-01-05T00:00Z", 2)
    snapshot = load_temporal(snapshot_file(tmp_path, frame), require_mature=True)
    blocks = resampling_blocks(snapshot.frame, window)
    assert [list(block) for block in blocks] == [[0, 1, 2, 3], [4, 5, 6, 7]]
    frame.loc[4, "group_id"] = "1"
    snapshot = load_temporal(snapshot_file(tmp_path, frame), require_mature=True)
    assert resampling_blocks(snapshot.frame, window) == ()


def test_severity_uses_exact_l_and_replays_train_only_pipeline(tmp_path):
    from motorclaimlab.v2_temporal import replay_temporal_study, run_temporal_study

    manifest, config = temporal_files(tmp_path, "claim_severity")
    frame = _frame(tmp_path)
    frame.loc[120:, "Region"] = "unseen-test"
    manifest = snapshot_file(tmp_path, frame, "claim_severity")
    out = tmp_path / "result"
    results = run_temporal_study(manifest, config, out)
    bundle = load_bundle(out, "temporal-study-v2")
    assert results["metrics"]["test"]["severity_logit"]["occurrence"]["positives"] == 10
    assert len(results["comparisons"]) >= 12
    for row in results["comparisons"]:
        if row["strategy"] == "none":
            assert row["evaluation"]["total_cost"] == 100
            assert row["cost_per_1000_claims"] == 2500
    lock = _read(out / "policy-selection.json")["decision"]
    assert lock["severity"] == _read(config)["severity"]
    assert lock["selection_split"] == "validation"
    assert lock["train"]["rows"] == 40
    reference = _read(out / "reference.json")
    assert reference["performance_reference"]["rows"] == 40
    assert reference["train"]["rows"] == 40
    assert reference["decision_digest"] == results["decision_digest"]
    replay = replay_temporal_study(out)
    assert replay.study_digest == bundle.manifest_digest
    test = replay.partitions["test"]
    assert replay.loss_threshold == 1000
    assert set(replay.model.feature_names_in_) == set(replay.snapshot.features)
    assert "unseen-test" not in str(replay.model["preprocess"].transformers_[0][1].categories_)
    logits = replay.model.decision_function(test)
    np.testing.assert_allclose(replay.predict(test), 1 / (1 + np.exp(-logits)))
    with pytest.raises(FileExistsError):
        run_temporal_study(manifest, config, out)
    # Sealed model replay rejects changes to the underlying input.
    frame.loc[0, "VehAge"] = 99
    snapshot_file(tmp_path, frame, "claim_severity")
    with pytest.raises(ValueError, match="source|digest"):
        replay_temporal_study(out)


@pytest.mark.parametrize(
    "field,value",
    [
        ("loss_threshold", 0),
        ("currency", ""),
        ("maturity_days", 2),
        ("settlement", ""),
        ("value_date", "n/a"),
        ("min_cost_delta", 0),
        ("duplicate_rule", "drop"),
    ],
)
def test_invalid_severity_semantics_prevent_publication(tmp_path, field, value):
    from motorclaimlab.v2_temporal import run_temporal_study

    manifest, config = temporal_files(tmp_path, "claim_severity")
    raw = _read(config)
    raw["severity"][field] = value
    _write(config, raw)
    with pytest.raises(ValueError):
        run_temporal_study(manifest, config, tmp_path / "study")
    assert not (tmp_path / "study" / "manifest.json").exists()


def test_temporal_frequency_validation_lock_excludes_holdouts_and_row_order(tmp_path):
    from motorclaimlab.v2_temporal import replay_temporal_study, run_temporal_study

    manifest, config = temporal_files(tmp_path)
    initial = run_temporal_study(manifest, config, tmp_path / "one")
    replay = replay_temporal_study(tmp_path / "one")
    assert replay.track == "temporal_frequency"
    assert replay.predict(replay.partitions["test"]).shape == (40,)
    assert initial["metrics"]["test"]["mean"]["exposure"] == 30
    frame = _frame(tmp_path)
    frame.loc[80:, "ClaimNb"] = 4
    manifest = snapshot_file(tmp_path, frame.iloc[::-1], as_of="2023-08-11T00:00:00Z")
    changed = run_temporal_study(manifest, config, tmp_path / "two")
    assert initial["decision_digest"] == changed["decision_digest"]
    assert changed["metrics"]["test"]["mean"]["occurrence"]["positives"] == 40
    assert initial["splits"] == changed["splits"]
    assert (
        changed["provenance"]["source_sha256"] == hashlib.sha256(manifest.read_bytes()).hexdigest()
    )


def test_mutated_reference_is_never_replayed(tmp_path):
    from motorclaimlab.v2_temporal import replay_temporal_study, run_temporal_study

    manifest, config = temporal_files(tmp_path, "claim_severity")
    out = tmp_path / "result"
    run_temporal_study(manifest, config, out)
    path = out / "reference.json"
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="hash|size"):
        replay_temporal_study(out)


def test_reference_cannot_be_replaced_even_if_manifest_is_rehashed(tmp_path):
    from motorclaimlab.v2_temporal import replay_temporal_study, run_temporal_study

    manifest, config = temporal_files(tmp_path, "claim_severity")
    out = tmp_path / "result"
    run_temporal_study(manifest, config, out)
    path = out / "reference.json"
    reference = _read(path)
    reference["performance_reference"]["rows"] += 1
    _write(path, reference)
    metadata = _read(out / "manifest.json")
    metadata["artifacts"]["reference.json"] = {
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "size_bytes": path.stat().st_size,
    }
    _write(out / "manifest.json", metadata)
    with pytest.raises(ValueError, match="reference"):
        replay_temporal_study(out)


def test_partial_calendar_rows_are_not_skipped(tmp_path):
    from motorclaimlab.temporal import load_temporal

    manifest, _ = temporal_files(tmp_path)
    csv_path = tmp_path / "observations.csv"
    csv_path.write_bytes(csv_path.read_bytes() + b"\n")
    _write(
        manifest,
        {**_read(manifest), "data_sha256": hashlib.sha256(csv_path.read_bytes()).hexdigest()},
    )
    with pytest.raises(ValueError, match="row"):
        load_temporal(manifest, require_mature=True)
