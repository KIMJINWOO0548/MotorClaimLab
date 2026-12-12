"""Study artifacts must still match what the producer computed at publication time."""

import json

import numpy as np
import pandas as pd
import pytest
from temporal_fixture import temporal_files


@pytest.mark.parametrize("track", ["policy_proxy", "claim_severity"])
@pytest.mark.parametrize(
    "name", ["report.html", "report.md", "decision-results.json", "execution.json"]
)
def test_swapped_bytes_cannot_receive_a_completion_seal(track, name, tmp_path, frame, monkeypatch):
    from motorclaimlab import v2_study, v2_temporal

    manifest, config = temporal_files(tmp_path, "claim_severity")
    producer = v2_temporal
    if track == "policy_proxy":
        producer = v2_study
        raw = json.loads(config.read_bytes())
        del raw["windows"], raw["severity"]
        raw["track"] = track
        config.write_text(json.dumps(raw), encoding="utf-8")
        manifest = tmp_path / "synthetic.csv"
        train = pd.concat([frame] * 30, ignore_index=True)
        train["IDpol"] = np.arange(len(train)) + 1
        train.to_csv(manifest, index=False)

    publish = producer.publish_manifest
    target = tmp_path / "run"

    def substitute(*args, **kwargs):
        path = target / name
        if name.endswith(".json"):
            content = json.loads(path.read_bytes())
            if name == "execution.json":
                content["command"] = ["unrelated-command"]
            else:
                content["metrics"]["test"][content["selected_model"]]["rows"] = 9_999_999
            path.write_text(json.dumps(content), encoding="utf-8")
        else:
            path.write_bytes(b"Unrelated report")
        return publish(*args, **kwargs)

    monkeypatch.setattr(producer, "publish_manifest", substitute)
    with pytest.raises(ValueError, match="publication"):
        v2_study.run_study(manifest, config, target)
    assert not (target / "manifest.json").exists()
    assert json.loads((target / "failure.json").read_bytes())["state"] == "FAILED"
