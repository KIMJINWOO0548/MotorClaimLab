"""Publish and read bounded, sealed v2 aggregate bundles."""

import json
import os
import re
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from .saved_contract import load_saved, sha256

_MANIFEST = "manifest.json"
_MANIFEST_LIMIT = 1024**2
_ARTIFACT_LIMIT = 16 * 1024**2
_ARTIFACTS = {
    "study-v2": frozenset(
        (
            "decision-results.json",
            "execution.json",
            "policy-selection.json",
            "report.html",
            "report.md",
        )
    )
}
_ARTIFACTS["temporal-study-v2"] = _ARTIFACTS["study-v2"] | {"reference.json"}
_MANIFEST_FIELDS = {"schema_version", "kind", "state", "metadata", "artifacts"}
_REQUIRED_PROVENANCE_DIGESTS = ("source_sha256", "code_sha256", "config_sha256")
_PROVENANCE_FIELDS = (*_REQUIRED_PROVENANCE_DIGESTS, "lockfile_sha256")
_METADATA_FIELDS = set(_PROVENANCE_FIELDS) | {"decision_digest", "environment", "splits"}
_SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class VerifiedBundle:
    kind: str
    manifest: dict
    artifacts: dict[str, bytes]
    manifest_digest: str


def canonical_bytes(value: object) -> bytes:
    """Use the existing saved-run digest convention, without a trailing newline."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value: object) -> str:
    return sha256(canonical_bytes(value))


def _byte_limit(name: str) -> int:
    return _MANIFEST_LIMIT if name == _MANIFEST else _ARTIFACT_LIMIT


def write_bytes(path: Path, content: bytes) -> None:
    """Publish a completed sibling temporary file without replacing the target."""
    if len(content) > _byte_limit(path.name):
        raise ValueError(f"Invalid bundle file size: {path.name}")
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".v2-write-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        # Linking an already completed file both publishes it and refuses an existing name.
        os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def write_json(path: Path, value: object) -> bytes:
    """Keep the exact intended bytes for comparison at publication."""
    content = canonical_bytes(value) + b"\n"
    write_bytes(path, content)
    return content


def _fingerprint(info: os.stat_result) -> tuple[int, ...]:
    # Windows path and descriptor stats can disagree on st_ctime for the same file.
    identity_time = info.st_birthtime_ns if os.name == "nt" else info.st_ctime_ns
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_size,
        info.st_mtime_ns,
        identity_time,
    )


def _is_link_or_reparse_point(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _directory_snapshot(directory: Path, names: set[str] | frozenset[str]) -> tuple[int, ...]:
    try:
        info = directory.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or _is_link_or_reparse_point(info)
            or directory.resolve(strict=True) != directory
        ):
            raise ValueError("Expected a regular bundle directory")
        if {entry.name for entry in directory.iterdir()} != names:
            raise ValueError("Bundle inventory does not match the expected artifact names")
    except (OSError, RuntimeError) as error:
        raise ValueError("Cannot inspect bundle directory") from error
    return _fingerprint(info)


def _file_snapshot(path: Path) -> tuple[bytes, tuple[int, ...]]:
    limit = _byte_limit(path.name)
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or _is_link_or_reparse_point(info):
            raise ValueError(f"Expected a regular bundle file: {path.name}")
        if not 0 <= info.st_size <= limit:
            raise ValueError(f"Invalid bundle file size: {path.name}")
        before = _fingerprint(info)
        # The descriptor checks also apply on systems without O_NOFOLLOW.
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        descriptor = os.open(path, flags | getattr(os, "O_BINARY", 0))
        with os.fdopen(descriptor, "rb") as stream:
            if _fingerprint(os.fstat(stream.fileno())) != before:
                raise ValueError(f"Bundle file changed while opening: {path.name}")
            content = stream.read(limit + 1)
            if _fingerprint(os.fstat(stream.fileno())) != before or len(content) != info.st_size:
                raise ValueError(f"Bundle file changed while reading: {path.name}")
    except OSError as error:
        raise ValueError(f"Cannot read bundle file: {path.name}") from error
    return content, before


def _verify_snapshot(
    directory: Path, before: tuple[int, ...], snapshots: dict[str, tuple[int, ...]]
) -> None:
    for name, expected in snapshots.items():
        try:
            current = (directory / name).lstat()
        except OSError as error:
            raise ValueError(f"Bundle file changed during verification: {name}") from error
        if _fingerprint(current) != expected or _is_link_or_reparse_point(current):
            raise ValueError(f"Bundle file changed during verification: {name}")
    if _directory_snapshot(directory, set(snapshots)) != before:
        raise ValueError("Bundle directory changed during verification")


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _validate_metadata(metadata: object) -> None:
    if not isinstance(metadata, dict) or set(metadata) != _METADATA_FIELDS:
        raise ValueError("Invalid bundle metadata fields")
    if not all(
        _is_sha256(metadata[field]) for field in ("decision_digest", *_REQUIRED_PROVENANCE_DIGESTS)
    ):
        raise ValueError("Invalid bundle metadata SHA-256")
    environment = metadata["environment"]
    if not isinstance(environment, dict) or not isinstance(metadata["splits"], dict):
        raise ValueError("Invalid bundle metadata environment or splits")
    lockfile_digest = metadata["lockfile_sha256"]
    expected_status = "UNAVAILABLE" if lockfile_digest is None else "CAPTURED"
    if (lockfile_digest is not None and not _is_sha256(lockfile_digest)) or environment.get(
        "lockfile_status"
    ) != expected_status:
        raise ValueError("Invalid bundle lockfile digest or status")


def _parse_json(content: bytes, name: str) -> dict:
    try:
        return load_saved(content)
    except (ValueError, RecursionError) as error:
        raise ValueError(f"Invalid bundle JSON: {name}") from error


def _validate_artifacts(artifacts: dict[str, bytes], metadata: dict) -> None:
    execution = _parse_json(artifacts["execution.json"], "execution.json")
    if (
        execution.get("state") != "COMPLETE"
        or type(execution.get("exit_code")) is not int
        or execution["exit_code"] != 0
    ):
        raise ValueError("Bundle execution is incomplete or did not succeed")
    selection = _parse_json(artifacts["policy-selection.json"], "policy-selection.json")
    results = _parse_json(artifacts["decision-results.json"], "decision-results.json")
    decision_digest = metadata["decision_digest"]
    if (
        not isinstance(selection.get("decision"), dict)
        or selection.get("decision_digest") != decision_digest
        or results.get("decision_digest") != decision_digest
        or digest(selection["decision"]) != decision_digest
    ):
        raise ValueError("Bundle decision digest mismatch")
    provenance = results.get("provenance")
    if not isinstance(provenance, dict):
        raise ValueError("Invalid bundle result provenance")
    for field in _PROVENANCE_FIELDS:
        if field not in provenance or provenance[field] != metadata[field]:
            raise ValueError(f"Bundle result provenance mismatch: {field}")
    if canonical_bytes(results.get("splits")) != canonical_bytes(metadata["splits"]):
        raise ValueError("Bundle result splits mismatch")
    if "reference.json" in artifacts:
        reference = _parse_json(artifacts["reference.json"], "reference.json")
        if reference.get("decision_digest") != decision_digest or digest(reference) != results.get(
            "reference_digest"
        ):
            raise ValueError("Temporal reference digest mismatch")


def _artifact_info(content: bytes) -> dict:
    return {"size_bytes": len(content), "sha256": sha256(content)}


def _validate_manifest(manifest: dict, kind: str, names: frozenset[str]) -> None:
    if (
        set(manifest) != _MANIFEST_FIELDS
        or type(manifest["schema_version"]) is not int
        or manifest["schema_version"] != 1
        or manifest["kind"] != kind
        or manifest["state"] != "COMPLETE"
    ):
        raise ValueError("Invalid bundle kind, schema, or completion state")
    _validate_metadata(manifest["metadata"])
    records = manifest["artifacts"]
    if not isinstance(records, dict) or set(records) != names:
        raise ValueError("Invalid bundle artifact names")
    for name, record in records.items():
        if (
            not isinstance(record, dict)
            or set(record) != {"sha256", "size_bytes"}
            or not _is_sha256(record["sha256"])
            or type(record["size_bytes"]) is not int
            or not 0 <= record["size_bytes"] <= _ARTIFACT_LIMIT
        ):
            raise ValueError(f"Invalid bundle artifact hash or size: {name}")


def publish_manifest(
    run_dir: Path,
    metadata: dict,
    artifact_names: Iterable[str],
    *,
    kind: str = "study-v2",
    intended: dict[str, bytes] | None = None,
) -> dict:
    """Publish the final completion record only after verifying the study artifacts."""
    if kind not in _ARTIFACTS:
        raise ValueError("Unsupported bundle kind")
    names = tuple(artifact_names)
    expected = _ARTIFACTS[kind]
    if len(names) != len(expected) or set(names) != expected:
        raise ValueError("Invalid bundle artifact names")
    _validate_metadata(metadata)
    directory = Path(os.path.abspath(run_dir))
    before = _directory_snapshot(directory, expected)
    artifacts, snapshots = {}, {}
    for name in sorted(expected):
        artifacts[name], snapshots[name] = _file_snapshot(directory / name)
    if intended is not None and artifacts != intended:
        raise ValueError("Study artifacts changed before publication")
    _validate_artifacts(artifacts, metadata)
    manifest = {
        "schema_version": 1,
        "kind": kind,
        "state": "COMPLETE",
        "metadata": metadata,
        "artifacts": {name: _artifact_info(content) for name, content in artifacts.items()},
    }
    _verify_snapshot(directory, before, snapshots)
    write_json(directory / _MANIFEST, manifest)
    return manifest


def load_bundle(run_dir: Path, expected_kind: str = "study-v2") -> VerifiedBundle:
    """Return the validated manifest and exact bytes read at verification time."""
    names = _ARTIFACTS.get(expected_kind)
    if names is None:
        raise ValueError("Unsupported bundle kind")
    directory = Path(os.path.abspath(run_dir))
    before = _directory_snapshot(directory, names | {_MANIFEST})
    content, manifest_snapshot = _file_snapshot(directory / _MANIFEST)
    manifest = _parse_json(content, _MANIFEST)
    _validate_manifest(manifest, expected_kind, names)
    artifacts, snapshots = {}, {_MANIFEST: manifest_snapshot}
    for name in sorted(names):
        artifacts[name], snapshots[name] = _file_snapshot(directory / name)
        if _artifact_info(artifacts[name]) != manifest["artifacts"][name]:
            raise ValueError(f"Bundle artifact hash or size mismatch: {name}")
    _validate_artifacts(artifacts, manifest["metadata"])
    _verify_snapshot(directory, before, snapshots)
    return VerifiedBundle(expected_kind, manifest, artifacts, sha256(content))
