"""Admit synthetic, time-stamped observations and separate observation calendars."""

import csv
import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from io import TextIOWrapper
from pathlib import Path
from tempfile import TemporaryFile

import numpy as np
import pandas as pd

from .data import COLUMNS, MAX_INPUT_ROWS, _capture_source, validate_frame
from .models import COVARIATES, _features
from .saved_contract import load_saved, sha256
from .v2_bundle import digest

PARTITIONS = ("train", "validation", "performance_reference", "test")
TRACKS = ("temporal_frequency", "claim_severity")
_TIMES = ("score_at", "feature_available_at", "outcome_start", "outcome_end", "label_available_at")
_KEYS = ("observation_id", "group_id")
_VERSION_FIELDS = ("time_source", "model_version", "feature_version", "period_version")
_ISO = (
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}"
    r"(?::[0-9]{2}(?:\.[0-9]{1,9})?)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def _utc(value) -> pd.Timestamp:
    if isinstance(value, datetime):
        value = value.isoformat()
    if not isinstance(value, str) or not re.fullmatch(_ISO, value):
        raise ValueError("Temporal timestamp requires a date, time and explicit timezone")
    return pd.Timestamp(value).tz_convert("UTC").as_unit("ns")


@dataclass(frozen=True)
class WindowSpec:
    start: pd.Timestamp
    end: pd.Timestamp
    block_days: int = 1

    def __post_init__(self):
        object.__setattr__(self, "start", _utc(self.start))
        object.__setattr__(self, "end", _utc(self.end))
        if (
            self.start >= self.end
            or type(self.block_days) is not int
            or not 1 <= self.block_days <= 36500
        ):
            raise ValueError("Invalid calendar window or block length")

    def contains(self, times: pd.Series) -> pd.Series:
        return (times >= self.start) & (times < self.end)

    def to_dict(self) -> dict:
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "block_days": self.block_days,
        }


@dataclass(frozen=True)
class WindowPlan:
    train: WindowSpec
    validation: WindowSpec
    performance_reference: WindowSpec
    test: WindowSpec
    embargo_days: int = 0

    def __post_init__(self):
        if type(self.embargo_days) is not int or not 0 <= self.embargo_days <= 36500:
            raise ValueError("Invalid temporal embargo")
        for first, second in zip(PARTITIONS[:-1], PARTITIONS[1:], strict=True):
            if (
                getattr(self, first).end + timedelta(days=self.embargo_days)
                > getattr(self, second).start
            ):
                raise ValueError("Calendar windows overlap or violate the embargo")

    @classmethod
    def from_dict(cls, raw: dict):
        if not isinstance(raw, dict) or raw.keys() != {*PARTITIONS, "embargo_days"}:
            raise ValueError("Expected four temporal windows and an explicit embargo")
        try:
            return cls(*(WindowSpec(**raw[key]) for key in PARTITIONS), raw["embargo_days"])
        except TypeError as exc:
            raise ValueError("Invalid temporal window fields") from exc

    def to_dict(self) -> dict:
        return {
            **{k: getattr(self, k).to_dict() for k in PARTITIONS},
            "embargo_days": self.embargo_days,
        }


@dataclass(frozen=True)
class TemporalSnapshot:
    track: str
    frame: pd.DataFrame
    snapshot_as_of: pd.Timestamp
    features: tuple[str, ...]
    mature: bool
    sha256: str
    schema_digest: str
    audit: dict
    data_path: Path
    data_sha256: str


def _manifest(path: Path) -> tuple[dict, bytes]:
    if path.suffix.lower() != ".json":
        raise ValueError(
            "BLOCKED_DATA: temporal study requires a dated synthetic manifest, not OpenML"
        )
    with path.open("rb") as stream:
        content = stream.read(1024**2 + 1)
    if len(content) > 1024**2:
        raise ValueError("Temporal manifest exceeds size limit")
    info = load_saved(content)
    if (
        info.keys()
        != {
            "schema_version",
            "track",
            "source",
            "snapshot_as_of",
            "features",
            "data_file",
            "data_sha256",
            "timezone",
            *_VERSION_FIELDS,
        }
        or info["schema_version"] != "motorclaimlab.temporal.v1"
        or info["track"] not in TRACKS
        or info["source"] != "synthetic"
        or info["timezone"] != "explicit_offset"
        or not all(
            isinstance(info[k], str)
            and info[k].strip()
            and info[k].isprintable()
            and len(info[k]) <= 128
            for k in _VERSION_FIELDS
        )
        or not isinstance(info["data_file"], str)
        or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.csv", info["data_file"])
        or not isinstance(info["features"], list)
        or not all(isinstance(k, str) for k in info["features"])
        or sorted(info["features"]) != sorted(COVARIATES)
    ):
        raise ValueError("Invalid synthetic temporal manifest, versions or allowed features")
    return info, content


def _read_rows(path: Path, info: dict) -> pd.DataFrame:
    expected = COLUMNS if info["track"] == "temporal_frequency" else (*COVARIATES, "LossAmount")
    if path.is_symlink() or path.resolve().parent != path.parent.resolve():
        raise ValueError("Temporal data must be a local sibling CSV")
    with TemporaryFile(mode="w+b") as stream:
        if _capture_source(path, stream)["source_sha256"] != info["data_sha256"]:
            raise ValueError("Temporal data source digest mismatch")
        stream.seek(0)
        with TextIOWrapper(stream, encoding="utf-8-sig", newline="") as text:
            reader = csv.reader(text, strict=True)
            try:
                columns = next(reader, [])
                if len(columns) != len(set(columns)) or set(columns) != {
                    *expected,
                    *_KEYS,
                    *_TIMES,
                }:
                    raise ValueError("Invalid temporal CSV columns")
                rows = []
                for row in reader:
                    if len(row) != len(columns) or len(rows) >= MAX_INPUT_ROWS:
                        raise ValueError("Temporal CSV row width or row limit exceeded")
                    rows.append(row)
            except csv.Error as exc:
                raise ValueError("Invalid temporal CSV syntax") from exc
    if not rows:
        raise ValueError("Empty temporal snapshot")
    return pd.DataFrame(rows, columns=columns)


def _timestamps(frame: pd.DataFrame, as_of: pd.Timestamp) -> pd.Series:
    pending = frame.label_available_at.eq("")
    for name in _TIMES:
        values = frame[name]
        present = values[~pending] if name == "label_available_at" else values
        if not present.str.fullmatch(_ISO).all():
            raise ValueError(f"{name} requires explicit timezone")
        frame[name] = pd.to_datetime(present, format="ISO8601", utc=True, errors="raise")
    if not (
        (frame.feature_available_at <= frame.score_at)
        & (frame.score_at <= as_of)
        & (frame.score_at <= frame.outcome_start)
        & (frame.outcome_start < frame.outcome_end)
        & (
            pending
            | (
                (frame.outcome_end <= frame.label_available_at)
                & (frame.label_available_at <= as_of)
            )
        )
    ).all():
        raise ValueError("Temporal feature, score, outcome or label availability violation")
    return pending


def _integers(raw: pd.Series) -> pd.Series:
    if not raw.str.fullmatch(r"[0-9]+(?:\.0+)?").all():
        raise ValueError(f"Invalid integer values for {raw.name}")
    values = pd.to_numeric(raw.str.replace(r"\.0+$", "", regex=True), errors="raise")
    if (values > 2**53 - 1).any():
        raise ValueError(f"{raw.name} exceeds the exact integer range")
    return values.astype("int64")


def load_temporal(manifest_path: Path, *, require_mature: bool) -> TemporalSnapshot:
    """Hash and parse the same manifest and CSV bytes, preserving unavailable outcomes."""
    path = Path(manifest_path)
    info, content = _manifest(path)
    as_of = _utc(info["snapshot_as_of"])
    data_path = path.parent / info["data_file"]
    frame = _read_rows(data_path, info)
    for key in _KEYS:
        if not frame[key].map(lambda s: bool(s) and s.strip() == s and s.isprintable()).all():
            raise ValueError("Invalid temporal observation or group key")
    if frame.observation_id.duplicated().any():
        raise ValueError("Duplicated temporal observations")
    pending = _timestamps(frame, as_of)
    frequency = info["track"] == "temporal_frequency"
    target = "ClaimNb" if frequency else "LossAmount"
    if not frame[target].eq("").equals(pending):
        raise ValueError("Pending observations must omit both label value and availability")
    if require_mature and pending.any():
        raise ValueError("Temporal study contains pending labels")
    frame[target] = _integers(frame.loc[~pending, target])
    frame[COVARIATES] = _features(frame)
    audit = {
        "rows": len(frame),
        "pending_rows": int(pending.sum()),
        "mature_rows": int((~pending).sum()),
        "groups": int(frame.group_id.nunique()),
    }
    if frequency:
        frame["IDpol"] = _integers(frame.IDpol)
        frame["Exposure"] = pd.to_numeric(frame.Exposure, errors="raise").astype(float)
        if frame.IDpol.duplicated().any() or not (frame.Exposure > 0).all():
            raise ValueError("Duplicate IDpol or invalid temporal exposure")
        try:
            exposure = math.fsum(frame.Exposure)
        except OverflowError as exc:
            raise ValueError("Temporal exposure total must be finite") from exc
        if not math.isfinite(exposure):
            raise ValueError("Temporal exposure total must be finite")
        # Pending rows still pass all predictor, ID and duration checks. Never impute a count.
        if not pending.all():
            audit["observed"] = validate_frame(frame.loc[~pending, list(COLUMNS)])
        audit["exposure"] = exposure
    frame = frame.sort_values(["score_at", "observation_id"]).reset_index(drop=True)
    schema = {
        k: v for k, v in info.items() if k not in {"snapshot_as_of", "data_file", "data_sha256"}
    }
    return TemporalSnapshot(
        info["track"],
        frame,
        as_of,
        tuple(COVARIATES),
        not bool(pending.any()),
        sha256(content),
        digest(schema),
        audit,
        data_path,
        info["data_sha256"],
    )


def chronological_split(snapshot: TemporalSnapshot, windows: WindowPlan) -> dict[str, pd.DataFrame]:
    """Enforce disjoint groups, closed score windows and mature labels before the next stage."""
    if not snapshot.mature:
        raise ValueError("Evaluation withheld for pending temporal labels")
    frame = snapshot.frame
    if windows.test.end > snapshot.snapshot_as_of:
        raise ValueError("Test window is not complete at the snapshot time")
    parts, groups = {}, set()
    for position, name in enumerate(PARTITIONS):
        window = getattr(windows, name)
        part = frame.loc[window.contains(frame.score_at)].copy().reset_index(drop=True)
        if part.empty:
            raise ValueError(f"Empty temporal split: {name}")
        if groups.intersection(part.group_id):
            raise ValueError("Temporal group crosses split boundaries")
        groups.update(part.group_id)
        if name != "test":
            next_start = getattr(windows, PARTITIONS[position + 1]).start
            if part.label_available_at.max() >= next_start:
                raise ValueError(f"{name} labels must mature before the next score window")
        parts[name] = part
    return parts


def resampling_blocks(frame: pd.DataFrame, window: WindowSpec) -> tuple[np.ndarray, ...]:
    """Return occupied UTC blocks by position, abstaining if groups cross blocks."""
    if not window.contains(frame.score_at).all():
        raise ValueError("Observation outside resampling window")
    slots = (frame.score_at - window.start) // timedelta(days=window.block_days)
    if slots.groupby(frame.group_id).nunique().gt(1).any():
        return ()
    return tuple(np.asarray(index) for index in frame.groupby(slots, sort=True).indices.values())
