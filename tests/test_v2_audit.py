"""Behavior tests for local explanation events and append-only review bundles."""

import hmac
import json
from hashlib import sha256

import pytest

from motorclaimlab.audit import (
    build_case_event,
    case_reference,
    load_case_bundle,
    record_review,
    write_case_bundle,
)
from motorclaimlab.v2_bundle import digest

STUDY = "a" * 64
SELECTION = "b" * 64
KEY = b"0123456789abcdef" * 2
STAMP = "2026-12-07T00:00:00Z"
META = {"study_digest": STUDY, "selection_digest": SELECTION}


@pytest.fixture
def evidence():
    explanations = [
        {"case_ref": case_reference(KEY, STUDY, policy), "point": {"score": 0.075}}
        for policy in (42, 43)
    ]
    events = []
    for explanation in explanations:
        event = build_case_event(
            explanation["case_ref"],
            digest(explanation),
            study_digest=STUDY,
            selection_digest=SELECTION,
            occurred_at=STAMP,
            previous_event_hash=events[-1]["event_hash"] if events else None,
        )
        events.append(event)
    return events, explanations


@pytest.fixture
def parent(tmp_path, evidence):
    directory = tmp_path / "original"
    events, explanations = evidence
    write_case_bundle(directory, META, events, explanations)
    return directory, load_case_bundle(directory)


def _review(bundle, path, **changes):
    explanation = bundle.explanations[0]
    review = {
        "case_ref": explanation["case_ref"],
        "explanation_digest": digest(explanation),
        "action": "REVIEW",
        "reviewer_role": "model-reviewer",
        "approval_ref": "SYN-REVIEW-01",
        "reason": "Checked the cost policy boundary.",
        "previous_decision": None,
        "decision": "RETAIN_SELECTION",
        "occurred_at": "2026-12-07T00:00:10Z",
        **changes,
    }
    path.write_text(json.dumps(review), encoding="utf-8")
    return path


def test_case_reference_matches_a_domain_separated_hmac():
    message = b"motorclaimlab:case-reference:v1:" + STUDY.encode() + b":42"
    expected = hmac.digest(KEY, message, "sha256").hex()
    assert case_reference(KEY, STUDY, 42) == expected
    assert case_reference(KEY, "c" * 64, 42) != expected
    assert case_reference(KEY, STUDY, 43) != expected
    for policy in (True, -1, "42"):
        with pytest.raises(ValueError):
            case_reference(KEY, STUDY, policy)
    with pytest.raises(ValueError):
        case_reference(b"short", STUDY, 42)


def test_sealed_case_bundle_binds_exact_explanation_without_raw_keys(parent, evidence):
    directory, verified = parent
    events, explanations = evidence
    assert verified.head == events[-1]["event_hash"]
    assert verified.events == tuple(events)
    assert verified.explanations == tuple(explanations)
    assert verified.manifest["metadata"] == META
    assert verified.events[1]["previous_event_hash"] == verified.events[0]["event_hash"]
    for path in directory.iterdir():
        content = path.read_bytes()
        assert KEY not in content
        assert b'"IDpol"' not in content
        assert b'"policy_id"' not in content


@pytest.mark.parametrize("failure", ["tampered", "missing", "reordered", "wrong-anchor", "extra"])
def test_load_rejects_changed_bundle_or_anchor(parent, failure):
    directory, verified = parent
    path = directory / "case-audit.jsonl"
    expected = verified.manifest_digest
    if failure == "tampered":
        path.write_bytes(path.read_bytes().replace(b"2026-12-07", b"2026-12-08"))
    elif failure == "missing":
        path.unlink()
    elif failure == "reordered":
        path.write_bytes(b"\n".join(reversed(path.read_bytes().splitlines())) + b"\n")
    elif failure == "wrong-anchor":
        expected = "d" * 64
    else:
        (directory / "extra.jsonl").write_bytes(b"{}\n")
    with pytest.raises(ValueError):
        load_case_bundle(directory, expected_manifest_digest=expected)


def test_event_rewrite_cannot_be_hidden_by_rehashing_the_artifact(parent):
    directory, verified = parent
    path = directory / "case-audit.jsonl"
    modified = path.read_bytes().replace(b"2026-12-07", b"2026-12-08")
    path.write_bytes(modified)
    manifest = verified.manifest
    manifest["artifacts"][path.name]["sha256"] = sha256(modified).hexdigest()
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="event"):
        load_case_bundle(directory)


@pytest.mark.parametrize("failure", ["wrong-reference", "reordered-events", "idpol", "oversize"])
def test_write_rejects_invalid_explanation_before_reserving_output(tmp_path, evidence, failure):
    events, explanations = evidence
    if failure == "wrong-reference":
        explanations[0]["point"]["score"] = 0.09
    elif failure == "reordered-events":
        events.reverse()
    elif failure == "idpol":
        explanations[0]["point"]["IDpol"] = 42
    else:
        explanations[0]["point"]["text"] = "x" * (128 * 1024)
    output = tmp_path / "invalid"
    with pytest.raises(ValueError):
        write_case_bundle(output, META, events, explanations)
    assert not output.exists()


def test_verify_cli_anchors_every_bundle_and_reports_only_counts(parent, tmp_path, capsys):
    from motorclaimlab.__main__ import main

    original, base = parent
    first, second = tmp_path / "review", tmp_path / "correction"
    record_review(
        original,
        _review(base, tmp_path / "review.json"),
        first,
        expected_parent_digest=base.manifest_digest,
    )
    reviewed = load_case_bundle(first)
    change = _review(
        reviewed,
        tmp_path / "correction.json",
        action="CORRECTION",
        previous_decision="RETAIN_SELECTION",
        decision="REVIEW_AGAIN",
        occurred_at="2026-12-07T00:01:00Z",
    )
    record_review(first, change, second, expected_parent_digest=reviewed.manifest_digest)
    final_digest = sha256((second / "manifest.json").read_bytes()).hexdigest()
    original_bytes = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}

    def verify(*paths, digest=final_digest, single=False):
        args = ["verify-explanation-v2", "--manifest-digest", digest]
        for path in paths:
            args.extend(["--bundle", str(path)])
        if single:
            args.append("--bundle-only")
        code = main(args)
        captured = capsys.readouterr()
        if code:
            assert code == 1 and captured.out == ""
            assert (
                captured.err == "Could not verify case evidence. Check bundle order and digest.\n"
            )
            return None
        assert captured.err == ""
        return json.loads(captured.out)

    counts = {"explanations": 2, "reviews": 1, "corrections": 1}
    assert verify(original, first, second) == {
        "status": "VERIFIED",
        "scope": "FULL_CHAIN",
        "bundles": 3,
        **counts,
    }
    assert verify(second, single=True) == {
        "status": "VERIFIED",
        "scope": "BUNDLE_ONLY",
        "bundles": 1,
        **counts,
    }
    assert verify(second) is None  # A reviewed leaf alone cannot prove its parent exists.
    assert verify(original, second) is None
    assert verify(first, second) is None
    assert verify(original, first, second, digest=reviewed.manifest_digest) is None
    assert verify(first, second, single=True) is None
    assert verify(original, first, second, digest="not-a-digest") is None
    assert original_bytes == {
        path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()
    }
    (first / "case-audit.jsonl").write_bytes(b"{}\n")
    assert verify(original, first, second) is None


def test_review_and_correction_create_distinct_bundles(parent, tmp_path):
    directory, verified = parent
    before = {path.name: path.read_bytes() for path in directory.iterdir()}
    review_input = _review(verified, tmp_path / "review.json")
    review_dir = tmp_path / "review"
    record_review(
        directory, review_input, review_dir, expected_parent_digest=verified.manifest_digest
    )
    reviewed = load_case_bundle(review_dir, parent=verified)
    assert reviewed.explanations == verified.explanations
    assert reviewed.events[:-1] == verified.events
    assert reviewed.events[-1]["previous_event_hash"] == verified.head
    assert reviewed.events[-1]["parent_manifest_digest"] == verified.manifest_digest
    assert reviewed.events[-1]["selection_digest"] == SELECTION
    assert {path.name: path.read_bytes() for path in directory.iterdir()} == before

    correct_input = _review(
        reviewed,
        tmp_path / "correct.json",
        action="CORRECTION",
        previous_decision="RETAIN_SELECTION",
        decision="REVIEW_AGAIN",
        occurred_at="2026-12-07T00:01:00Z",
    )
    correction_dir = tmp_path / "correction"
    record_review(
        review_dir, correct_input, correction_dir, expected_parent_digest=reviewed.manifest_digest
    )
    corrected = load_case_bundle(correction_dir, parent=reviewed)
    assert corrected.events[-1]["previous_decision"] == "RETAIN_SELECTION"
    assert corrected.events[-1]["decision"] == "REVIEW_AGAIN"
    with pytest.raises(ValueError):
        load_case_bundle(correction_dir, parent=verified)


@pytest.mark.parametrize("failure", ["anchor", "explanation", "prior", "time", "raw-id"])
def test_review_rejects_unbound_requests_before_creating_output(parent, tmp_path, failure):
    directory, verified = parent
    anchor = verified.manifest_digest
    changes = {}
    if failure == "anchor":
        anchor = "c" * 64
    elif failure == "explanation":
        changes["explanation_digest"] = "c" * 64
    elif failure == "prior":
        changes.update(action="CORRECTION", previous_decision="UNKNOWN")
    elif failure == "time":
        changes["occurred_at"] = "2026-12-07T09:00:10+09:00"
    else:
        changes["IDpol"] = 42
    review_input = _review(verified, tmp_path / "review.json", **changes)
    output = tmp_path / "rejected"
    with pytest.raises(ValueError):
        record_review(directory, review_input, output, expected_parent_digest=anchor)
    assert not output.exists()


def test_writer_does_not_overwrite_a_sealed_output(parent, evidence):
    directory, verified = parent
    events, explanations = evidence
    with pytest.raises(FileExistsError):
        write_case_bundle(directory, META, events, explanations)
    assert load_case_bundle(directory).manifest_digest == verified.manifest_digest


def test_symbolic_linked_file_is_rejected_even_if_bytes_match(parent, tmp_path):
    directory, _ = parent
    path = directory / "case-audit.jsonl"
    linked = tmp_path / "linked.jsonl"
    linked.write_bytes(path.read_bytes())
    path.unlink()
    try:
        path.symlink_to(linked)
    except (OSError, NotImplementedError):
        pytest.skip("The test environment does not permit symlink creation")
    with pytest.raises(ValueError):
        load_case_bundle(directory)
