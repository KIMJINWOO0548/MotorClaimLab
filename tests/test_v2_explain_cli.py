"""Synthetic integration tests for local explanations and sealed review history."""

import hashlib
import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from motorclaimlab.__main__ import main
from motorclaimlab.data import split_frame
from motorclaimlab.models import MeanFrequency
from motorclaimlab.saved_contract import MODELS
from motorclaimlab.v2_bundle import digest
from motorclaimlab.v2_study import run_study


@pytest.fixture
def study_case(frame, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    records = pd.concat([frame] * 12, ignore_index=True)
    records["IDpol"] = range(9_876_543_200, 9_876_543_200 + len(records))
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    source = inputs / "synthetic.csv"
    config = tmp_path / "config.json"
    study = tmp_path / "reports" / "runs" / "study"
    records.to_csv(source, index=False)
    config.write_text(
        json.dumps(
            {
                "schema_version": "motorclaimlab.study-config.v1",
                "track": "policy_proxy",
                "seed": 20261101,
                "scenarios": [
                    {"id": "base", "cost_unit": "unit", "tn": 0, "fp": 1, "fn": 10, "tp": 1}
                ],
                "capacity": None,
                "bootstrap_draws": 3,
            }
        ),
        encoding="utf-8",
    )

    def equal_estimators(train, seed):
        rate = float(train["ClaimNb"].sum() / train["Exposure"].sum())
        return {name: MeanFrequency(rate) for name in MODELS}

    monkeypatch.setattr("motorclaimlab.v2_study.fit_models", equal_estimators)
    monkeypatch.chdir(inputs)
    run_study(Path(source.name), config, study)
    monkeypatch.chdir(tmp_path)
    held_out = int(split_frame(records)["test"].IDpol.iloc[0])
    case_list = tmp_path / "cases.json"
    case_list.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "study_digest": hashlib.sha256((study / "manifest.json").read_bytes()).hexdigest(),
                "policy_ids": [held_out],
            }
        ),
        encoding="utf-8",
    )
    return study, source, case_list, held_out


def test_explain_cli_refits_and_seals_local_case_history(study_case, tmp_path, capsys):
    study, _, case_list, policy_id = study_case
    output = tmp_path / "reports" / "runs" / "explain"
    assert (
        main(
            [
                "explain-v2",
                "--study",
                str(study),
                "--cases",
                str(case_list),
                "--output",
                str(output),
            ]
        )
        == 0
    )
    summary = json.loads(capsys.readouterr().out)
    assert summary["cases"] == 1
    assert (
        summary["manifest_digest"]
        == hashlib.sha256((output / "manifest.json").read_bytes()).hexdigest()
    )
    explanation_line = (output / "case-explanations.jsonl").read_text(encoding="utf-8")
    explanation = json.loads(explanation_line)
    event = json.loads((output / "case-audit.jsonl").read_text(encoding="utf-8"))
    assert explanation["partition"] == "test"
    assert explanation["point"]["structural_zero"] is True
    assert explanation["reference_sensitivity"] == {"reason": "STRUCTURAL_ZERO"}
    assert summary["reference_comparisons"] == 0
    assert all(v is None for v in explanation["uncertainty"]["point_sign_agreement"].values())
    assert len(explanation["point"]["top_contributions"]) == 3
    assert explanation["uncertainty"]["valid_draws"] == 200
    interval = explanation["uncertainty"]["probability_interval"]
    assert 0 < interval["lower"] < interval["upper"] < 1
    assert event["explanation_digest"] == digest(explanation)
    assert event["case_ref"] == explanation["case_ref"]
    assert str(policy_id) not in explanation_line
    assert str(policy_id) not in json.dumps(summary)

    review = tmp_path / "review.json"
    review.write_text(
        json.dumps(
            {
                "case_ref": explanation["case_ref"],
                "explanation_digest": digest(explanation),
                "action": "REVIEW",
                "reviewer_role": "model-reviewer",
                "approval_ref": "synthetic-review-1",
                "reason": "Reviewed the synthetic explanatory evidence.",
                "previous_decision": None,
                "decision": "CHECKED",
                "occurred_at": (datetime.now(UTC) + timedelta(seconds=1)).isoformat(),
            }
        ),
        encoding="utf-8",
    )
    reviewed = tmp_path / "reports" / "runs" / "reviewed"
    assert (
        main(
            [
                "review-explanation-v2",
                "--audit",
                str(output),
                "--parent-digest",
                summary["manifest_digest"],
                "--review",
                str(review),
                "--output",
                str(reviewed),
            ]
        )
        == 0
    )
    review_summary = json.loads(capsys.readouterr().out)
    assert review_summary["events"] == 2
    assert json.loads((output / "case-audit.jsonl").read_text(encoding="utf-8")) == event


def test_source_mutation_does_not_enter_explanation_fit(study_case, tmp_path, monkeypatch):
    study, source, case_list, _ = study_case
    assert importlib.util.find_spec("motorclaimlab.v2_explain") is not None
    from motorclaimlab import v2_explain

    changed = pd.read_csv(source)
    changed.loc[0, "ClaimNb"] += 1
    changed.to_csv(source, index=False)
    output = tmp_path / "reports" / "runs" / "explain"

    def unexpected_fit(*args, **kwargs):
        pytest.fail("source hash must be verified before any fit")

    monkeypatch.setattr(v2_explain, "fit_model", unexpected_fit)
    with pytest.raises(ValueError, match="source"):
        v2_explain.run_explain(study, case_list, output, input_path=source)
    assert not output.exists()


def test_review_interval_boundary_matches_inclusive_referral():
    assert importlib.util.find_spec("motorclaimlab.v2_explain") is not None
    from motorclaimlab.v2_explain import _review_reasons

    policy = {"kind": "THRESHOLD", "threshold": 0.2}
    assert _review_reasons(policy, 0.1, 0.2, (), 0.0) == ["INTERVAL_CROSSES_THRESHOLD"]
    assert _review_reasons(policy, 0.2, 0.3, (), 0.0) == []
    assert _review_reasons({"kind": "ALL", "threshold": None}, 0.1, 0.2, (), 0.0) == []
    assert _review_reasons(policy, None, None, ("Area",), 1e-7) == [
        "OUTSIDE_TRAINING_SUPPORT",
        "RECONSTRUCTION_FAILURE",
        "INTERVAL_UNAVAILABLE",
    ]
