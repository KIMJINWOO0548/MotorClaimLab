"""Seal local case explanations and append review events in separate bundles."""

import hmac
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .saved_contract import sha256
from .v2_bundle import (
    _artifact_info,
    _directory_snapshot,
    _file_snapshot,
    _is_sha256,
    _parse_json,
    _verify_snapshot,
    canonical_bytes,
    digest,
    write_bytes,
    write_json,
)
from .v2_case_report import render_case_report

_MANIFEST = "manifest.json"
_EVENTS = "case-audit.jsonl"
_EXPLANATIONS = "case-explanations.jsonl"
_REPORT = "case-report.html"
_ARTIFACTS = {1: {_EVENTS, _EXPLANATIONS}, 2: {_EVENTS, _EXPLANATIONS, _REPORT}}
_INITIAL_KIND = "explain-v2"
_REVIEW_KIND = "review-explanation-v2"
_MAX_CASES = 5
_MAX_EVENTS = 128
_MAX_LINE = 64 * 1024
_METADATA_KEYS = {"study_digest", "selection_digest"}
_MANIFEST_KEYS = {
    "schema_version",
    "kind",
    "state",
    "metadata",
    "artifacts",
    "head",
    "parent_manifest_digest",
    "parent_head",
}
_REVIEW_KEYS = {
    "action",
    "case_ref",
    "explanation_digest",
    "reviewer_role",
    "approval_ref",
    "reason",
    "previous_decision",
    "decision",
    "occurred_at",
}
_PRIVATE_KEYS = {"idpol", "policyid", "rawpolicyid", "hmackey", "hmackeypath", "keybytes"}


@dataclass(frozen=True)
class VerifiedCaseBundle:
    """Evidence read from a completed bundle. An independent digest anchors identity."""

    manifest: dict
    manifest_digest: str
    events: tuple[dict, ...]
    explanations: tuple[dict, ...]

    @property
    def head(self) -> str:
        return self.manifest["head"]


def case_reference(key: bytes, study_digest: str, policy_id: int) -> str:
    """Return a study-scoped pseudonym using a local secret kept out of artifacts."""
    if not isinstance(key, bytes) or len(key) < 32:
        raise ValueError("Case reference requires at least 32 bytes of local key material")
    if (
        not _is_sha256(study_digest)
        or type(policy_id) is not int
        or not 0 <= policy_id <= 2**53 - 1
    ):
        raise ValueError("Invalid study digest or policy reference input")
    message = f"motorclaimlab:case-reference:v1:{study_digest}:{policy_id}".encode("ascii")
    return hmac.digest(key, message, "sha256").hex()


def _utc(value: object) -> datetime:
    if not isinstance(value, str) or "T" not in value or not value.endswith(("Z", "+00:00")):
        raise ValueError("Audit event requires an explicit UTC timestamp")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise ValueError("Invalid audit event timestamp") from error
    if parsed.utcoffset() != timedelta(0):
        raise ValueError("Audit event requires an explicit UTC timestamp")
    return parsed.astimezone(UTC)


def _event_body(
    case_ref: str,
    explanation_digest: str,
    study_digest: str,
    selection_digest: str,
    occurred_at: str,
    previous_event_hash: str | None,
) -> dict:
    if not all(
        _is_sha256(x) for x in (case_ref, explanation_digest, study_digest, selection_digest)
    ):
        raise ValueError("Invalid case audit reference or digest")
    if previous_event_hash is not None and not _is_sha256(previous_event_hash):
        raise ValueError("Invalid previous audit event digest")
    _utc(occurred_at)
    return {
        "case_ref": case_ref,
        "explanation_digest": explanation_digest,
        "study_digest": study_digest,
        "selection_digest": selection_digest,
        "occurred_at": occurred_at,
        "previous_event_hash": previous_event_hash,
    }


def build_case_event(
    case_ref: str,
    explanation_digest: str,
    *,
    study_digest: str,
    selection_digest: str,
    occurred_at: str,
    previous_event_hash: str | None = None,
) -> dict:
    """Bind an explanation and locked selection to an ordered audit event."""
    body = _event_body(
        case_ref,
        explanation_digest,
        study_digest,
        selection_digest,
        occurred_at,
        previous_event_hash,
    )
    body["action"] = "EXPLANATION"
    return {**body, "event_hash": digest(body)}


def _check_private_fields(value: object) -> None:
    if isinstance(value, dict):
        for name, item in value.items():
            if not isinstance(name, str) or name.casefold().replace("_", "") in _PRIVATE_KEYS:
                raise ValueError("Case explanation contains a private or invalid field")
            _check_private_fields(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _check_private_fields(item)


def _check_metadata(metadata: object) -> None:
    if (
        not isinstance(metadata, dict)
        or set(metadata) != _METADATA_KEYS
        or not all(_is_sha256(value) for value in metadata.values())
    ):
        raise ValueError("Invalid case audit study or locked selection metadata")


def _short_text(value: object, limit: int) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= limit
        and value.isprintable()
        and bool(value.strip())
    )


def _review_event(
    review: dict, metadata: dict, previous_event_hash: str, parent_manifest_digest: str
) -> dict:
    if set(review) != _REVIEW_KEYS or not _is_sha256(parent_manifest_digest):
        raise ValueError("Invalid case review fields or parent digest")
    previous_decision = review["previous_decision"]
    if (
        review["action"] not in ("REVIEW", "CORRECTION")
        or (review["action"] == "REVIEW" and previous_decision is not None)
        or (review["action"] == "CORRECTION" and not _short_text(previous_decision, 80))
        or not _short_text(review["reviewer_role"], 128)
        or not _short_text(review["approval_ref"], 128)
        or not _short_text(review["reason"], 500)
        or not _short_text(review["decision"], 80)
    ):
        raise ValueError("Invalid case review action, role, or decision")
    body = {
        **_event_body(
            review["case_ref"],
            review["explanation_digest"],
            metadata["study_digest"],
            metadata["selection_digest"],
            review["occurred_at"],
            previous_event_hash,
        ),
        **review,
        "parent_manifest_digest": parent_manifest_digest,
    }
    return {**body, "event_hash": digest(body)}


def _validate_history(metadata: dict, events: tuple[dict, ...], explanations: tuple[dict, ...]):
    _check_metadata(metadata)
    if (
        not 0 < len(explanations) <= _MAX_CASES
        or not len(explanations) <= len(events) <= _MAX_EVENTS
    ):
        raise ValueError("Invalid case audit event or explanation count")

    references = {}
    decisions = {}
    previous_hash = None
    previous_time = None
    initial_count = len(explanations)
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            raise ValueError("Invalid audit event record")
        current_time = _utc(event.get("occurred_at"))
        if previous_time is not None and current_time < previous_time:
            raise ValueError("Audit event time precedes the previous event")
        if index < initial_count:
            explanation = explanations[index]
            _check_private_fields(explanation)
            if not isinstance(explanation, dict) or not _is_sha256(explanation.get("case_ref")):
                raise ValueError("Invalid case explanation record")
            reference = explanation["case_ref"]
            if reference in references:
                raise ValueError("Duplicate case reference in explanation bundle")
            references[reference] = digest(explanation)
            expected = build_case_event(
                reference,
                references[reference],
                **metadata,
                occurred_at=event["occurred_at"],
                previous_event_hash=previous_hash,
            )
        else:
            review = {key: event[key] for key in _REVIEW_KEYS & event.keys()}
            expected = _review_event(
                review, metadata, previous_hash, event.get("parent_manifest_digest")
            )
            reference = review["case_ref"]
            if references.get(reference) != review["explanation_digest"]:
                raise ValueError("Audit review does not bind to an existing explanation")
            if decisions.get(reference) != review["previous_decision"]:
                raise ValueError("Audit review does not match the previous review decision")
            decisions[reference] = review["decision"]
        if event != expected:
            raise ValueError("Audit event hash, shape, or explanation binding mismatch")
        previous_hash = event["event_hash"]
        previous_time = current_time


def _encode_lines(records: tuple[dict, ...], limit: int) -> bytes:
    if not 0 < len(records) <= limit:
        raise ValueError("Invalid case audit record count")
    lines = [canonical_bytes(record) for record in records]
    if any(len(line) > _MAX_LINE for line in lines):
        raise ValueError("Case audit record exceeds the byte limit")
    return b"\n".join(lines) + b"\n"


def _decode_lines(content: bytes, name: str, limit: int) -> tuple[dict, ...]:
    lines = content.splitlines()
    if not content.endswith(b"\n") or not 0 < len(lines) <= limit:
        raise ValueError(f"Invalid case audit record count or framing: {name}")
    if any(not line or len(line) > _MAX_LINE for line in lines):
        raise ValueError(f"Invalid case audit record size: {name}")
    return tuple(_parse_json(line, name) for line in lines)


def _local_path(path: Path, *, strict: bool) -> Path:
    absolute = Path(os.path.abspath(path))
    try:
        if absolute.resolve(strict=strict) != absolute:
            raise ValueError("Linked paths are outside the case audit bundle contract")
    except (OSError, RuntimeError) as error:
        raise ValueError("Cannot resolve the local case audit path") from error
    return absolute


def _write_bundle(
    output_dir: Path,
    metadata: dict,
    events: tuple[dict, ...],
    explanations: tuple[dict, ...],
    parent: VerifiedCaseBundle | None,
) -> dict:
    contents = {
        _EVENTS: _encode_lines(events, _MAX_EVENTS),
        _EXPLANATIONS: _encode_lines(explanations, _MAX_CASES),
    }
    _validate_history(metadata, events, explanations)
    contents[_REPORT] = render_case_report(explanations, events).encode("utf-8")
    manifest = {
        "schema_version": 2,
        "kind": _INITIAL_KIND if parent is None else _REVIEW_KIND,
        "state": "COMPLETE",
        "metadata": metadata,
        "artifacts": {name: _artifact_info(data) for name, data in contents.items()},
        "head": events[-1]["event_hash"],
        "parent_manifest_digest": parent.manifest_digest if parent else None,
        "parent_head": parent.head if parent else None,
    }
    directory = _local_path(output_dir, strict=False)
    directory.mkdir(parents=True, exist_ok=False)
    for name, payload in contents.items():
        write_bytes(directory / name, payload)
    before = _directory_snapshot(directory, _ARTIFACTS[2])
    snapshots = {}
    for name, expected in contents.items():
        actual, snapshots[name] = _file_snapshot(directory / name)
        if actual != expected:
            raise ValueError(f"Case audit artifact changed before publication: {name}")
    _verify_snapshot(directory, before, snapshots)
    write_json(directory / _MANIFEST, manifest)
    return manifest


def write_case_bundle(
    output_dir: Path, metadata: dict, events: list[dict], explanations: list[dict]
) -> dict:
    """Publish an initial case bundle under a new directory."""
    if len(events) != len(explanations):
        raise ValueError("Initial case bundle requires one event per explanation")
    return _write_bundle(output_dir, metadata, tuple(events), tuple(explanations), None)


def _validate_lineage(bundle: VerifiedCaseBundle, parent: VerifiedCaseBundle | None) -> None:
    manifest = bundle.manifest
    last = bundle.events[-1]
    expected_kind = _INITIAL_KIND if last["action"] == "EXPLANATION" else _REVIEW_KIND
    if (
        manifest["kind"] != expected_kind
        or bundle.head != last["event_hash"]
        or manifest["parent_manifest_digest"] != last.get("parent_manifest_digest")
        or manifest["parent_head"]
        != (last["previous_event_hash"] if expected_kind == _REVIEW_KIND else None)
    ):
        raise ValueError("Case audit manifest head or parent binding mismatch")
    if parent is not None and (
        manifest["parent_manifest_digest"] != parent.manifest_digest
        or manifest["parent_head"] != parent.head
        or manifest["metadata"] != parent.manifest["metadata"]
        or bundle.events[:-1] != parent.events
        or bundle.explanations != parent.explanations
    ):
        raise ValueError("Case audit history does not extend the verified parent")


def load_case_bundle(
    directory: Path,
    *,
    expected_manifest_digest: str | None = None,
    parent: VerifiedCaseBundle | None = None,
) -> VerifiedCaseBundle:
    """Check exact artifacts and event bindings, with optional independent anchors."""
    directory = _local_path(directory, strict=True)
    version = 2 if (directory / _REPORT).exists() else 1
    before = _directory_snapshot(directory, _ARTIFACTS[version] | {_MANIFEST})
    payload, manifest_snapshot = _file_snapshot(directory / _MANIFEST)
    manifest_digest = sha256(payload)
    if expected_manifest_digest is not None and manifest_digest != expected_manifest_digest:
        raise ValueError("Case audit manifest does not match the independent digest")
    manifest = _parse_json(payload, _MANIFEST)
    if (
        set(manifest) != _MANIFEST_KEYS
        or type(manifest["schema_version"]) is not int
        or manifest["schema_version"] != version
        or manifest["state"] != "COMPLETE"
    ):
        raise ValueError("Invalid or incomplete case audit manifest")
    contents, snapshots = {}, {_MANIFEST: manifest_snapshot}
    for name in sorted(_ARTIFACTS[version]):
        contents[name], snapshots[name] = _file_snapshot(directory / name)
    if manifest["artifacts"] != {name: _artifact_info(data) for name, data in contents.items()}:
        raise ValueError("Case audit artifact hash, size, or inventory mismatch")
    events = _decode_lines(contents[_EVENTS], _EVENTS, _MAX_EVENTS)
    explanations = _decode_lines(contents[_EXPLANATIONS], _EXPLANATIONS, _MAX_CASES)
    _validate_history(manifest["metadata"], events, explanations)
    verified = VerifiedCaseBundle(manifest, manifest_digest, events, explanations)
    _validate_lineage(verified, parent)
    _verify_snapshot(directory, before, snapshots)
    return verified


def verify_case_evidence(
    directories: list[Path], *, expected_manifest_digest: str, bundle_only: bool = False
) -> dict:
    """Verify a retained tip and every link back to the original, or just one local bundle."""
    if not _is_sha256(expected_manifest_digest) or not 1 <= len(directories) <= _MAX_EVENTS:
        raise ValueError("Expected an independent tip digest and a bounded history")
    if bundle_only and len(directories) != 1:
        raise ValueError("Single-bundle verification accepts exactly one directory")
    parent = None
    for index, path in enumerate(directories):
        tip = index == len(directories) - 1
        try:
            current = load_case_bundle(
                path,
                expected_manifest_digest=expected_manifest_digest if tip else None,
                parent=parent,
            )
        except (KeyError, TypeError, OverflowError, RecursionError) as error:
            raise ValueError("Malformed case evidence") from error
        if not bundle_only and parent is None and current.manifest["kind"] != _INITIAL_KIND:
            raise ValueError("Complete evidence must start with the original explanation")
        parent = current
    # Do not echo hashes, paths, actor references, or free-form review text into logs.
    return {
        "status": "VERIFIED",
        "scope": "BUNDLE_ONLY" if bundle_only else "FULL_CHAIN",
        "bundles": len(directories),
        "explanations": len(parent.explanations),
        "reviews": sum(event["action"] == "REVIEW" for event in parent.events),
        "corrections": sum(event["action"] == "CORRECTION" for event in parent.events),
    }


def record_review(
    parent_dir: Path, review_path: Path, output_dir: Path, *, expected_parent_digest: str
) -> dict:
    """Append a review or correction to a new bundle after checking the trusted parent."""
    if not _is_sha256(expected_parent_digest):
        raise ValueError("An independent parent manifest digest is required")
    parent = load_case_bundle(parent_dir, expected_manifest_digest=expected_parent_digest)
    path = _local_path(review_path, strict=True)
    payload, _ = _file_snapshot(path)
    if not payload or len(payload) > _MAX_LINE:
        raise ValueError("Invalid case review input size")
    review = _parse_json(payload, "review input")
    metadata = parent.manifest["metadata"]
    event = _review_event(review, metadata, parent.head, parent.manifest_digest)
    return _write_bundle(output_dir, metadata, (*parent.events, event), parent.explanations, parent)
