"""Synthetic v2 study tests for the validation/test boundary and publication."""

import hashlib
import importlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from motorclaimlab.data import split_frame


@pytest.fixture
def study_input(frame, tmp_path):
    records = pd.concat([frame] * 30, ignore_index=True)
    records["IDpol"] = np.arange(1, len(records) + 1)
    input_path = tmp_path / "policies.csv"
    records.to_csv(input_path, index=False)

    config_path = tmp_path / "study.json"
    config_path.write_text(
        json.dumps(
            {
                "schema_version": "motorclaimlab.study-config.v1",
                "track": "policy_proxy",
                "seed": 20261101,
                "scenarios": [
                    {"id": "example", "cost_unit": "units", "tn": 0, "fp": 1, "fn": 10, "tp": 1}
                ],
                "capacity": None,
                "bootstrap_draws": 20,
            }
        ),
        encoding="utf-8",
    )
    return records, input_path, config_path


def _study_module():
    name = "motorclaimlab.v2_study"
    assert importlib.util.find_spec(name) is not None, "v2 study entry point is missing"
    return importlib.import_module(name)


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _fake_fit(monkeypatch, study, records, on_test=None):
    partitions = split_frame(records, seed=20261101)
    expected_train = set(partitions["train"]["IDpol"])
    expected_test = set(partitions["test"]["IDpol"])

    class FixedModel:
        def predict(self, rows):
            if on_test is not None and expected_test.intersection(rows["IDpol"]):
                assert set(rows["IDpol"]) == expected_test
                on_test()
            return np.full(len(rows), 0.7)

    def fit(train, seed=20261101, max_iter=100):
        assert set(train["IDpol"]) == expected_train
        assert seed == 20261101
        return {name: FixedModel() for name in ("mean", "poisson_glm", "poisson_hgb")}

    monkeypatch.setattr(study, "fit_models", fit)


def test_policy_is_locked_before_test_scoring(study_input, tmp_path, monkeypatch):
    study = _study_module()
    records, input_path, config_path = study_input
    output = tmp_path / "new-run"
    selection_path = output / "policy-selection.json"
    observed_selections = []

    def observe_selection():
        observed_selections.append(_read_json(selection_path)["decision_digest"])
        assert not (output / "manifest.json").exists()

    _fake_fit(monkeypatch, study, records, on_test=observe_selection)
    result = study.run_study(input_path, config_path, output)

    assert observed_selections
    assert set(observed_selections) == {result["decision_digest"]}
    assert _read_json(selection_path)["decision_digest"] == result["decision_digest"]
    assert result["selected_model"] == "mean"
    assert result["comparisons"]
    assert (output / "manifest.json").is_file()


def test_test_label_mutation_changes_only_provenance_and_test_results(
    study_input, tmp_path, monkeypatch
):
    study = _study_module()
    records, input_path, config_path = study_input
    _fake_fit(monkeypatch, study, records)
    test_ids = split_frame(records, seed=20261101)["test"]["IDpol"]
    mutated = records.copy()
    mutated.loc[mutated["IDpol"].isin(test_ids), "ClaimNb"] += 3
    changed_input = tmp_path / "changed-labels.csv"
    mutated.to_csv(changed_input, index=False)

    original = study.run_study(input_path, config_path, tmp_path / "original-run")
    changed = study.run_study(changed_input, config_path, tmp_path / "changed-run")

    assert original["decision_digest"] == changed["decision_digest"]
    assert original["selected_model"] == changed["selected_model"]
    assert original["metrics"]["validation"] == changed["metrics"]["validation"]
    assert original["metrics"]["test"] != changed["metrics"]["test"]
    assert (
        original["provenance"]["source_sha256"]
        == hashlib.sha256(input_path.read_bytes()).hexdigest()
    )
    assert (
        changed["provenance"]["source_sha256"]
        == hashlib.sha256(changed_input.read_bytes()).hexdigest()
    )
    assert original["provenance"]["source_sha256"] != changed["provenance"]["source_sha256"]


def test_row_reordering_preserves_the_decision_digest(study_input, tmp_path, monkeypatch):
    study = _study_module()
    records, input_path, config_path = study_input
    _fake_fit(monkeypatch, study, records)
    reversed_input = tmp_path / "reversed-policies.csv"
    records.iloc[::-1].to_csv(reversed_input, index=False)

    first = study.run_study(input_path, config_path, tmp_path / "first-run")
    second = study.run_study(reversed_input, config_path, tmp_path / "reversed-run")

    assert first["decision_digest"] == second["decision_digest"]
    assert first["provenance"]["source_sha256"] != second["provenance"]["source_sha256"]


@pytest.mark.parametrize(
    ("field", "initial", "heldout"), [("Density", 4, 1.25), ("Area", "01", "new")]
)
def test_holdout_dtype_does_not_change_the_decision(
    study_input, tmp_path, monkeypatch, field, initial, heldout
):
    study = _study_module()
    records, input_path, config_path = study_input
    records[field] = initial
    records.to_csv(input_path, index=False)
    test_id = split_frame(records)["test"]["IDpol"].iloc[0]
    mutated = records.copy()
    mutated[field] = mutated[field].astype(type(heldout))
    mutated.loc[mutated["IDpol"] == test_id, field] = heldout
    changed_input = tmp_path / "changed-input.csv"
    mutated.to_csv(changed_input, index=False)
    _fake_fit(monkeypatch, study, records)

    original = study.run_study(input_path, config_path, tmp_path / "original")
    changed = study.run_study(changed_input, config_path, tmp_path / "changed")

    assert original["decision_digest"] == changed["decision_digest"]
    assert original["provenance"]["source_sha256"] != changed["provenance"]["source_sha256"]


def test_observed_zero_cost_is_not_a_structural_zero(study_input, tmp_path, monkeypatch):
    study = _study_module()
    records, input_path, config_path = study_input
    test_ids = split_frame(records)["test"]["IDpol"]
    records.loc[records["IDpol"].isin(test_ids), "ClaimNb"] = 1
    records.to_csv(input_path, index=False)
    _fake_fit(monkeypatch, study, records)
    config = _read_json(config_path)
    config["scenarios"][0].update(tn=0, fp=10, fn=5, tp=5)
    config["bootstrap_draws"] = 40
    config_path.write_text(json.dumps(config), encoding="utf-8")

    result = study.run_study(input_path, config_path, tmp_path / "zero-difference")
    all_reviews = [
        row
        for row in result["comparisons"]
        if row["partition"] == "test" and row["strategy"] == "all"
    ]
    assert len(all_reviews) == 3
    for row in all_reviews:
        assert row["cost_difference_interval"]["point"] == 0
        assert row["cost_difference_interval"]["ci_lower"] is None
        assert row["cost_difference_interval"]["reason"] == "DEGENERATE_DRAWS"


def test_redirected_output_path_rejected_before_writes(study_input, tmp_path, monkeypatch):
    study = _study_module()
    _, input_path, config_path = study_input
    output = tmp_path / "alias" / "output"
    original_resolve = Path.resolve

    def resolve(path, *args, **kwargs):
        if path == output:
            return tmp_path / "different-directory" / "output"
        return original_resolve(path, *args, **kwargs)

    def unexpected_fit(*args, **kwargs):
        pytest.fail("fit ran before validating the output path")

    monkeypatch.setattr(Path, "resolve", resolve)
    monkeypatch.setattr(study, "fit_models", unexpected_fit)
    with pytest.raises(ValueError, match="output path"):
        study.run_study(input_path, config_path, output)
    assert not output.parent.exists()


def test_no_overwrite_or_partial_bundle(study_input, tmp_path, monkeypatch):
    study = _study_module()
    records, input_path, config_path = study_input
    output = tmp_path / "new-run"

    def stop_during_test():
        raise RuntimeError("synthetic scoring interruption")

    _fake_fit(monkeypatch, study, records, on_test=stop_during_test)
    with pytest.raises(RuntimeError, match="synthetic scoring interruption"):
        study.run_study(input_path, config_path, output)

    assert not (output / "manifest.json").exists()
    selection_path = output / "policy-selection.json"
    first_selection = selection_path.read_bytes()

    def unexpected_fit(*args, **kwargs):
        pytest.fail("attempted to fit into an existing output directory")

    monkeypatch.setattr(study, "fit_models", unexpected_fit)
    with pytest.raises((FileExistsError, ValueError)):
        study.run_study(input_path, config_path, output)

    assert selection_path.read_bytes() == first_selection
    assert not (output / "manifest.json").exists()


def test_study_v2_cli_publishes_a_completed_run(study_input, tmp_path):
    _, input_path, config_path = study_input
    config = _read_json(config_path)
    config["scenarios"][0]["id"] = "<img src=x>"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    output = tmp_path / "cli-run"
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "motorclaimlab",
            "study-v2",
            "--input",
            str(input_path),
            "--config",
            str(config_path),
            "--output",
            str(output),
        ],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert (output / "manifest.json").is_file()
    assert (
        _read_json(output / "decision-results.json")["decision_digest"]
        == _read_json(output / "policy-selection.json")["decision_digest"]
    )
    html = (output / "report.html").read_text(encoding="utf-8")
    assert "&lt;img src=x&gt;" in html
    assert "<img src=x>" not in html
