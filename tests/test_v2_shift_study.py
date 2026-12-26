"""Controlled shifts must preserve pairing and use the frozen decision in every branch."""

from pathlib import Path

import pytest


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import study_shift_v2

    return study_shift_v2


def test_experiment_changes_only_the_predeclared_columns_on_the_same_population(study):
    branches = study.scenarios()
    original = branches["base"]
    assert len(original) == 1000 and original["score_at"].nunique() == 40
    assert original["observation_id"].is_unique
    for key in ("region", "outcome", "both"):
        branch = branches[key]
        fields = ["Region", "LossAmount"]
        assert branch.drop(columns=fields).equals(original.drop(columns=fields))
    for left, right in (("base", "region"), ("outcome", "both")):
        unchanged = branches[left]
        edited = branches[right]
        assert unchanged["LossAmount"].equals(edited["LossAmount"])
        flagged = unchanged.groupby("score_at").cumcount() < 10
        assert sum(flagged) == 400 and edited.loc[flagged, "Region"].eq("East").all()
        assert unchanged.loc[~flagged, "Region"].equals(edited.loc[~flagged, "Region"])
    for left, right in (("base", "outcome"), ("region", "both")):
        assert branches[left]["Region"].equals(branches[right]["Region"])
        diff = branches[right]["LossAmount"] - branches[left]["LossAmount"]
        assert set(diff) == {0, 10000}


def test_signed_changes_include_the_overlap_and_cannot_hide_review_movement(study):
    # Reviews + 10 per miss. The overlap is signed, not the unsigned sum of two changes.
    base = {"reviews": 120, "cost": 220, "missed": 10}
    region = {"reviews": 125, "cost": 215, "missed": 9}
    outcome = {"reviews": 120, "cost": 420, "missed": 30}
    both = {"reviews": 125, "cost": 395, "missed": 27}
    data = {"base": base, "region": region, "outcome": outcome, "both": both}
    assert study.effects(data) == {"region": -5, "outcome": 200, "interaction": -20, "total": 175}
    with pytest.raises(ValueError):
        study.effects({**data, "both": {**both, "cost": 394}})
    with pytest.raises(ValueError):
        study.effects({**data, "both": {**both, "cost": 394, "reviews": 124}})


def test_experiment_cannot_overwrite_or_create_a_gate_on_failure(study, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    demo = Path("reports/runs/source")
    demo.mkdir(parents=True)
    (demo / "summary.json").write_bytes(b"{}")
    original = {p: p.read_bytes() for p in demo.iterdir()}
    for output in (demo, demo / "nested", Path("docs/public"), Path("reports/runs/invalid")):
        assert study.main(["--demo", str(demo), "--output", str(output)]) == 1
        assert not (output / "results.json").exists()
    assert {p: p.read_bytes() for p in demo.iterdir()} == original
    assert not Path("docs").exists()
    assert not list(tmp_path.rglob("*.sqlite"))
