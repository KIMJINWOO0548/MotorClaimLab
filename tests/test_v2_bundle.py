"""Behavior fixtures for a sealed aggregate study bundle."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from motorclaimlab.v2_bundle import (
    canonical_bytes,
    digest,
    load_bundle,
    publish_manifest,
    write_bytes,
    write_json,
)

DECISION_BYTES = b'{"threshold":0.08}'
DECISION_DIGEST = hashlib.sha256(DECISION_BYTES).hexdigest()
PROVENANCE = {
    "source_sha256": "b" * 64,
    "code_sha256": "c" * 64,
    "config_sha256": "d" * 64,
    "lockfile_sha256": "e" * 64,
}
SPLITS = {"train": {"rows": 4}}
ARTIFACTS = {
    "decision-results.json": json.dumps(
        {
            "rows": 6,
            "decision_digest": DECISION_DIGEST,
            "provenance": PROVENANCE,
            "splits": SPLITS,
        },
        separators=(",", ":"),
    ).encode(),
    "execution.json": b'{"exit_code":0,"state":"COMPLETE"}\n',
    "policy-selection.json": (
        b'{"decision":' + DECISION_BYTES + f',"decision_digest":"{DECISION_DIGEST}"}}\n'.encode()
    ),
    "report.html": b"<!doctype html><p>Six contracts</p>\n",
    "report.md": b"# Six contracts\n",
}
METADATA = {
    "decision_digest": DECISION_DIGEST,
    **PROVENANCE,
    "environment": {"python": "3.12", "lockfile_status": "CAPTURED"},
    "splits": SPLITS,
}


@pytest.fixture
def unsealed(tmp_path):
    for name, content in ARTIFACTS.items():
        (tmp_path / name).write_bytes(content)
    return tmp_path


@pytest.fixture
def completed(unsealed):
    # Produce the expected format here without calling the production publisher.
    manifest = {
        "schema_version": 1,
        "kind": "study-v2",
        "state": "COMPLETE",
        "metadata": METADATA.copy(),
        "artifacts": {
            name: {"sha256": hashlib.sha256(data).hexdigest(), "size_bytes": len(data)}
            for name, data in ARTIFACTS.items()
        },
    }
    (unsealed / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return unsealed, manifest


def test_canonical_json_is_sorted_and_has_known_digest():
    payload = {"z": [True, None], "a": "값"}
    expected = b'{"a":"\\uac12","z":[true,null]}'
    assert canonical_bytes(payload) == expected
    assert digest(payload) == hashlib.sha256(expected).hexdigest()
    with pytest.raises(ValueError):
        canonical_bytes({"score": float("inf")})


def test_publish_and_load_reconcile_all_artifact_bytes(unsealed):
    result = publish_manifest(unsealed, METADATA, reversed(ARTIFACTS))
    assert (unsealed / "manifest.json").is_file()
    assert result["schema_version"] == 1
    assert result["state"] == "COMPLETE"
    assert result["artifacts"]["report.md"] == {
        "sha256": hashlib.sha256(ARTIFACTS["report.md"]).hexdigest(),
        "size_bytes": len(ARTIFACTS["report.md"]),
    }
    verified = load_bundle(unsealed)
    assert verified.kind == "study-v2"
    assert verified.manifest == result
    assert verified.artifacts == ARTIFACTS


def test_write_json_concurrency_never_overwrites_completed_path(tmp_path):
    path = tmp_path / "decision.json"
    ready = Barrier(2, timeout=5)

    def publish(number):
        ready.wait()
        try:
            write_json(path, {"number": number})
        except FileExistsError:
            return None
        return number

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(publish, (1, 2)))

    winner = next(number for number in outcomes if number is not None)
    assert outcomes.count(None) == 1
    assert path.read_bytes() == f'{{"number":{winner}}}\n'.encode()
    assert list(tmp_path.iterdir()) == [path]


def test_write_bytes_refuses_to_replace_a_report(tmp_path):
    path = tmp_path / "report.md"
    write_bytes(path, b"# First\n")
    with pytest.raises(FileExistsError):
        write_bytes(path, b"# Replacement\n")
    assert path.read_bytes() == b"# First\n"


@pytest.mark.parametrize("problem", ["missing", "extra", "incomplete", "failure"])
def test_publish_does_not_seal_incomplete_bundle(unsealed, problem):
    if problem == "missing":
        (unsealed / "report.md").unlink()
    elif problem == "extra":
        (unsealed / "predictions.csv").write_text("private", encoding="utf-8")
    elif problem == "incomplete":
        (unsealed / "execution.json").write_bytes(b'{"state":"RUNNING","exit_code":0}')
    else:
        (unsealed / "execution.json").write_bytes(b'{"state":"COMPLETE","exit_code":false}')
    with pytest.raises(ValueError):
        publish_manifest(unsealed, METADATA, ARTIFACTS)
    assert not (unsealed / "manifest.json").exists()


def test_load_rejects_unsealed_and_wrong_kind(unsealed, completed):
    directory, _ = completed
    with pytest.raises(ValueError):
        load_bundle(directory, expected_kind="monitor-v2")
    (unsealed / "manifest.json").unlink()
    with pytest.raises(ValueError):
        load_bundle(unsealed)


@pytest.mark.parametrize(
    "change", ["traversal", "size-bool", "state", "extra", "missing", "invalid-digest"]
)
def test_manifest_closed_shape_and_artifact_names(completed, change):
    directory, manifest = completed
    if change == "traversal":
        manifest["artifacts"]["../report.md"] = manifest["artifacts"].pop("report.md")
    elif change == "size-bool":
        manifest["artifacts"]["report.md"]["size_bytes"] = True
    elif change == "state":
        manifest["state"] = "RUNNING"
    elif change == "extra":
        manifest["unrecognized"] = None
    elif change == "invalid-digest":
        manifest["metadata"]["source_sha256"] = "not-a-sha256"
    else:
        manifest["artifacts"].pop("report.md")
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError):
        load_bundle(directory)


@pytest.mark.parametrize("invalid_field", ['"rows":6,"rows":7', '"score":NaN', '"score":1e999'])
def test_manifest_rejects_duplicate_and_nonfinite_json(completed, invalid_field):
    directory, manifest = completed
    invalid = json.dumps(manifest).replace('"python": "3.12"', f'"python": "3.12", {invalid_field}')
    (directory / "manifest.json").write_text(invalid, encoding="utf-8")
    with pytest.raises(ValueError, match=r"Invalid bundle JSON: manifest\.json"):
        load_bundle(directory)


def test_decision_digest_checks_payload_even_if_file_is_resealed(completed):
    directory, manifest = completed
    altered = ARTIFACTS["policy-selection.json"].replace(b'"threshold":0.08', b'"threshold":0.18')
    (directory / "policy-selection.json").write_bytes(altered)
    manifest["artifacts"]["policy-selection.json"] = {
        "sha256": hashlib.sha256(altered).hexdigest(),
        "size_bytes": len(altered),
    }
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="decision"):
        load_bundle(directory)


@pytest.mark.parametrize("field", [*PROVENANCE, "splits"])
def test_load_rejects_conflicting_manifest_and_result_provenance(completed, field):
    directory, manifest = completed
    manifest["metadata"][field] = {"train": {"rows": 5}} if field == "splits" else "f" * 64
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match=field):
        load_bundle(directory)


def test_publish_does_not_seal_conflicting_provenance(unsealed):
    metadata = {**METADATA, "config_sha256": "f" * 64}
    with pytest.raises(ValueError, match="config_sha256"):
        publish_manifest(unsealed, metadata, ARTIFACTS)
    assert not (unsealed / "manifest.json").exists()


def test_missing_wheel_lockfile_has_explicit_unavailable_status(unsealed):
    metadata = {**METADATA, "lockfile_sha256": None}
    with pytest.raises(ValueError, match="lockfile"):
        publish_manifest(unsealed, metadata, ARTIFACTS)

    results = json.loads(ARTIFACTS["decision-results.json"])
    results["provenance"]["lockfile_sha256"] = None
    (unsealed / "decision-results.json").write_text(json.dumps(results), encoding="utf-8")
    metadata["environment"] = {**metadata["environment"], "lockfile_status": "UNAVAILABLE"}
    publish_manifest(unsealed, metadata, ARTIFACTS)
    assert load_bundle(unsealed).manifest["metadata"]["lockfile_sha256"] is None


def test_load_rejects_same_size_mutation_and_resealed_failed_execution(completed):
    directory, manifest = completed
    report = directory / "report.md"
    report.write_bytes(ARTIFACTS["report.md"].replace(b"Six", b"Two"))
    with pytest.raises(ValueError, match="report.md"):
        load_bundle(directory)
    report.write_bytes(ARTIFACTS["report.md"])
    failed = b'{"exit_code":1,"state":"COMPLETE"}'
    (directory / "execution.json").write_bytes(failed)
    manifest["artifacts"]["execution.json"] = {
        "sha256": hashlib.sha256(failed).hexdigest(),
        "size_bytes": len(failed),
    }
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="execution"):
        load_bundle(directory)


def test_oversize_manifest_and_artifact_are_rejected(completed):
    directory, manifest = completed
    path = directory / "manifest.json"
    path.write_bytes(b" " * (1024**2 + 1))
    with pytest.raises(ValueError, match="size"):
        load_bundle(directory)

    report = directory / "report.md"
    with report.open("wb") as stream:
        stream.truncate(16 * 1024**2 + 1)
    manifest["artifacts"]["report.md"]["size_bytes"] = report.stat().st_size
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="size"):
        load_bundle(directory)


def test_artifact_symlink_is_rejected_even_for_matching_bytes(completed):
    directory, _ = completed
    original = directory / "report.md"
    target = directory.parent / f"{directory.name}-matching-report.md"
    original.unlink()
    target.write_bytes(ARTIFACTS["report.md"])
    try:
        original.symlink_to(target)
    except (NotImplementedError, OSError):
        pytest.skip("The test environment does not permit symlink creation")
    with pytest.raises(ValueError, match="report.md"):
        load_bundle(directory)


def test_already_read_artifact_mutation_is_detected(completed, monkeypatch):
    directory, _ = completed
    original_lstat = Path.lstat
    modified = False

    def lstat(path):
        nonlocal modified
        if path == directory / "execution.json" and not modified:
            changed = ARTIFACTS["decision-results.json"].replace(b'"rows":6', b'"rows":9')
            (directory / "decision-results.json").write_bytes(changed)
            modified = True
        return original_lstat(path)

    monkeypatch.setattr(Path, "lstat", lstat)
    with pytest.raises(ValueError, match="decision-results.json"):
        load_bundle(directory)
    assert modified
