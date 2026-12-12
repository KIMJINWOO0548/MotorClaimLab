"""Independent synthetic UTC snapshots shared by v2 CLI and replay tests."""

import hashlib
import json
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

FEATURES = [
    "VehPower",
    "VehAge",
    "DrivAge",
    "BonusMalus",
    "VehBrand",
    "VehGas",
    "Area",
    "Density",
    "Region",
]


def sample_rows(
    track="temporal_frequency", rows=40, start="2023-01-01T00:00:00Z", offset=0, days=40
):
    i = np.arange(rows)
    score = pd.Timestamp(start) + pd.to_timedelta(i * days // rows, unit="D")
    frame = pd.DataFrame(
        {
            "observation_id": (i + offset + 1).astype(str),
            "group_id": (i + offset + 1).astype(str),
            "score_at": score,
            "feature_available_at": score - timedelta(hours=1),
            "outcome_start": score,
            "outcome_end": score + timedelta(days=1),
            "label_available_at": score + timedelta(days=1),
            "VehPower": 5 + i % 3,
            "VehAge": i % 8,
            "DrivAge": 21 + i % 35,
            "BonusMalus": 50 + i % 10,
            "VehBrand": np.where(i % 2, "A", "B"),
            "VehGas": np.where(i % 3, "Diesel", "Petrol"),
            "Area": np.where(i % 5, "A", "B"),
            "Density": 20 + i % 17,
            "Region": np.where(i % 6, "North", "South"),
        }
    )
    if track == "claim_severity":
        frame["LossAmount"] = np.where(i % 4 == 0, 1000, 999)
    else:
        frame["IDpol"] = i + offset + 1
        frame["Exposure"] = np.where(i % 2, 0.5, 1.0)
        frame["ClaimNb"] = (i % 4 == 0).astype(int)
    return frame


def snapshot_file(
    root: Path, frame: pd.DataFrame, track="temporal_frequency", as_of="2025-01-01T00:00:00Z"
):
    root.mkdir(parents=True, exist_ok=True)
    data = root / "observations.csv"
    frame.to_csv(data, index=False)
    path = root / "snapshot.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": "motorclaimlab.temporal.v1",
                "track": track,
                "source": "synthetic",
                "snapshot_as_of": as_of,
                "time_source": "synthetic_calendar",
                "timezone": "explicit_offset",
                "model_version": "v1",
                "feature_version": "v1",
                "period_version": "v1",
                "features": FEATURES,
                "data_file": data.name,
                "data_sha256": hashlib.sha256(data.read_bytes()).hexdigest(),
            }
        ),
        encoding="utf-8",
    )
    return path


def temporal_files(root: Path, track="temporal_frequency", rows=40):
    names = ("train", "validation", "performance_reference", "test")
    windows = {"embargo_days": 5}
    parts = []
    for i, name in enumerate(names):
        start = pd.Timestamp(f"2023-{2 * i + 1:02d}-01T00:00:00Z")
        windows[name] = {
            "start": start.isoformat(),
            "end": (start + timedelta(days=40)).isoformat(),
            "block_days": 1,
        }
        parts.append(sample_rows(track, rows, start, offset=i * rows))
    path = snapshot_file(root, pd.concat(parts), track, "2023-08-11T00:00:00Z")
    config = {
        "schema_version": "motorclaimlab.study-config.v1",
        "track": track,
        "seed": 20261101,
        "capacity": None,
        "scenarios": [{"id": "example", "cost_unit": "units", "tn": 0, "fp": 1, "fn": 10, "tp": 1}],
        "windows": windows,
    }
    if track == "claim_severity":
        config["severity"] = {
            "loss_threshold": 1000,
            "currency": "EUR",
            "value_date": "2022-12-31",
            "maturity_days": 1,
            "settlement": "paid_plus_outstanding_minus_recoveries",
            "duplicate_rule": "reject",
            "min_cost_delta": 0.1,
        }
    config_path = root / "config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    return path, config_path
