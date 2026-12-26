"""Local case review must preserve the sealed evidence and the meaning of each scale."""

import hashlib
import json
from html.parser import HTMLParser

import pytest

from motorclaimlab.audit import (
    build_case_event,
    load_case_bundle,
    record_review,
    write_case_bundle,
)
from motorclaimlab.v2_bundle import digest
from motorclaimlab.v2_explain import _summary

META = {"study_digest": "b" * 64, "selection_digest": "c" * 64}
REPORT = "case-report.html"


class Document(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.anchors = []
        self.targets = []
        self.text = []
        self.feed(path.read_text(encoding="utf-8"))
        self.close()

    def handle_starttag(self, tag, attrs):
        assert tag not in {"script", "object", "iframe", "link", "form", "img"}
        for name, value in attrs:
            assert not name.startswith("on") and name != "src"
            if name == "href":
                assert value.startswith("#")
                self.targets.append(value[1:])
            if name == "id":
                self.anchors.append(value)

    def handle_data(self, data):
        self.text.append(data)


@pytest.fixture
def case():
    def contribution(feature, value, lower, upper):
        return {
            "feature": feature,
            "value": value,
            "confidence_interval": {"lower": lower, "upper": upper},
            "interval_reason": None,
        }

    return {
        "case_ref": "a" * 64,
        "partition": "test",
        "track": "policy_proxy",
        "model": "poisson_glm",
        "scenario": {"id": "trial<svg onload=alert(1)>"},
        "policy": {"kind": "THRESHOLD", "threshold": 0.2},
        "threshold_locked_at": "2026-12-01T01:00:00Z",
        "exposure_years": 1.0,
        "point": {
            "probability": 0.18,
            "base_log_rate": -1.8,
            "log_rate": -1.617,
            "annual_frequency": 0.19845,
            "structural_zero": False,
            "other_contribution": -0.017,
            "reconstruction_error": 0.0,
            "top_contributions": [
                contribution("DrivAge", 0.30, 0.11, 0.47),
                contribution("BonusMalus", -0.15, -0.23, -0.06),
                contribution("Area", 0.05, -0.03, 0.08),
            ],
        },
        "uncertainty": {
            "probability_interval": {"lower": 0.11, "upper": 0.2},
            "draws": 200,
            "valid_draws": 195,
            "reason": None,
        },
        "recommended_for_review": False,
        "status": "HUMAN_REVIEW",
        "reasons": ["INTERVAL_CROSSES_THRESHOLD", "OUTSIDE_TRAINING_SUPPORT"],
        "outside_support_features": ["VehBrand"],
        "environment": {"secret_path": "never-show-workspace-or-keys"},
    }


def publish(directory, *cases):
    events = []
    for case in cases:
        events.append(
            build_case_event(
                case["case_ref"],
                digest(case),
                **META,
                occurred_at="2026-12-07T12:00:00Z",
                previous_event_hash=events[-1]["event_hash"] if events else None,
            )
        )
    return write_case_bundle(directory, META, events, list(cases))


def test_report_explains_threshold_crossing_separately_from_policy_action(tmp_path, case):
    output = tmp_path / "initial"
    publish(output, case)
    doc = Document(output / REPORT)
    text = " ".join(doc.text)
    assert all(word in text for word in ("로컬", "공유 금지", "모의 조사 제외", "검토 필요"))
    assert "임계치" in text and "구간" in text and "VehBrand" in text
    assert all(value in text for value in ("18%", "11%", "20%", "195", "200", "95%"))
    assert "trial<svg onload=alert(1)>" in text
    assert "never-show-workspace-or-keys" not in text
    assert digest(case) in text and case["case_ref"] in text


def test_signed_evidence_is_also_available_as_text_and_uses_log_rate(tmp_path, case):
    output = tmp_path / "initial"
    publish(output, case)
    text = " ".join(Document(output / REPORT).text)
    assert "로그 빈도" in text and "인과" in text
    assert text.index("DrivAge") < text.index("BonusMalus") < text.index("Area")
    assert all(value in text for value in ("+0.30", "-0.15", "-0.23", "+0.08", "-0.017"))
    assert "0 포함" in text


def test_original_direction_counts_and_reference_change_are_separate_local_evidence(tmp_path, case):
    case.update(reference_rows=64, reference_digest="e" * 64)
    case["point"]["contributions"] = {"DrivAge": 0.3, "BonusMalus": -0.15, "Area": 0.05}
    driver, bonus, area = case["point"]["top_contributions"]
    driver["confidence_interval"] = {"lower": -0.47, "upper": 0.3}
    bonus["confidence_interval"] = {"lower": -0.15, "upper": 0.0}
    area.update(confidence_interval=None, interval_reason="DEGENERATE_DISTRIBUTION")
    case["reasons"].append("TOP_CONTRIBUTION_INTERVAL_UNAVAILABLE")
    case["uncertainty"].update(
        valid_draws=190,
        sign_agreement={"DrivAge": 0.9, "BonusMalus": 0.5, "Area": 1.0},
        point_sign_agreement={"DrivAge": 0.1, "BonusMalus": 0.5, "Area": 0.0},
        sign_counts={
            "DrivAge": {"negative": 171, "zero": 0, "positive": 19},
            "BonusMalus": {"negative": 95, "zero": 95, "positive": 0},
            "Area": {"negative": 0, "zero": 190, "positive": 0},
        },
    )
    case["reference_sensitivity"] = {
        "reason": None,
        "reference_rows": 64,
        "reference_digest": "d" * 64,
        "base": -1.1,
        "reconstruction_error": 0.0,
        "comparison": [
            {"feature": "DrivAge", "rank": 1, "alternative_rank": 2, "alternative_value": -0.2},
            {
                "feature": "BonusMalus",
                "rank": 2,
                "alternative_rank": 1,
                "alternative_value": -0.317,
            },
            {"feature": "Area", "rank": 3, "alternative_rank": None, "alternative_value": 0.0},
        ],
        "private_extra": "never-emit-this-reference-label",
    }
    output = tmp_path / "paired"
    publish(output, case)
    lines = Document(output / REPORT).text
    assert any("B의 재구성 오차는 전체 변수" in line for line in lines)
    text = " ".join(lines)
    assert "원래 방향" in text and "19/190회" in text and "10%" in text
    assert "최빈" in text and "90%" in text and "동률" in text and "0도 분모" in text
    assert any("최빈" in line and "감소" in line and "90%" in line for line in lines)
    assert any("동률" in line and "50%" in line and "감소" not in line for line in lines)
    assert _summary(output)["reference_comparisons"] == 1
    assert "참조 표본" in text and "64행" in text and "노출 가중" in text
    assert "방향 반전" in text and "-0.317" in text and "1위" in text and "2위" in text
    assert "모의 조사 제외" in text and "never-emit-this-reference-label" not in text
    assert case["reference_sensitivity"]["reference_digest"] in text
    assert load_case_bundle(output).events[0]["explanation_digest"] == digest(case)


def test_short_reference_and_insufficient_refits_are_not_reported_as_stability(tmp_path, case):
    case["reference_sensitivity"] = {"reason": "INSUFFICIENT_REFERENCE_ROWS"}
    case["uncertainty"].update(
        valid_draws=189,
        reason="INSUFFICIENT_VALID_DRAWS",
        probability_interval=None,
        point_sign_agreement={"DrivAge": None},
        sign_counts={"DrivAge": None},
    )
    output = tmp_path / "thin"
    publish(output, case)
    text = " ".join(Document(output / REPORT).text)
    assert "128행" in text and "비교 보류" in text
    assert _summary(output)["reference_comparisons"] == 0
    assert "원래 방향" in text and "190회" in text and "189회" in text
    assert "방향 반전" not in text and "None" not in text
    assert "모의 조사 제외" in text


@pytest.mark.parametrize("track", ["temporal_frequency", "claim_severity"])
def test_calendar_uncertainty_and_score_scale_follow_the_selected_track(tmp_path, case, track):
    case["track"] = track
    case["uncertainty"]["resampling_units"] = 37
    if track == "claim_severity":
        case.update(model="severity_logit", loss_threshold=123456, currency="KRW")
        del case["exposure_years"]
        point = case["point"]
        point["base_logit"] = point.pop("base_log_rate")
        point["logit"] = point.pop("log_rate")
        del point["annual_frequency"]
    output = tmp_path / "calendar"
    publish(output, case)
    text = " ".join(Document(output / REPORT).text)
    assert "합성" in text and "37개" in text and "블록" in text
    if track == "claim_severity":
        assert "로그 오즈" in text and "123,456" in text and "KRW" in text
        assert "로그 빈도" not in text and "노출" not in text
    else:
        assert "로그 빈도" in text and "노출" in text and "오즈" not in text


def test_partial_point_interval_is_not_presented_as_zero(tmp_path, case):
    case["point"]["top_contributions"][0].update(
        confidence_interval=None, interval_reason="DEGENERATE_DISTRIBUTION"
    )
    case["reasons"] = ["TOP_CONTRIBUTION_INTERVAL_UNAVAILABLE", "RECONSTRUCTION_FAILURE"]
    case["point"]["reconstruction_error"] = 1e-5
    case["outside_support_features"] = []
    output = tmp_path / "partial"
    publish(output, case)
    text = " ".join(Document(output / REPORT).text)
    assert "산출 보류" in text and "재구성" in text and "기여도" in text
    assert "+0.30" in text and "-0.23" in text


def test_temporal_performance_reference_is_distinct_from_test(tmp_path, case):
    case.update(track="temporal_frequency", partition="performance_reference")
    case["uncertainty"]["resampling_units"] = 40
    output = tmp_path / "reference"
    publish(output, case)
    text = " ".join(Document(output / REPORT).text)
    assert "성능 기준" in text and "테스트 세트" not in text


def test_barely_below_threshold_preserves_unrounded_interval_and_recurrence(tmp_path, case):
    case["point"]["probability"] = 0.199999999999
    case["uncertainty"].update(
        probability_interval={"lower": 0.199999999998, "upper": 0.2},
        top_three_recurrence={"DrivAge": 0.892, "BonusMalus": 0.724, "Area": 0.315},
    )
    output = tmp_path / "near"
    publish(output, case)
    text = " ".join(Document(output / REPORT).text)
    assert "0.199999999999" in text and "0.199999999998" in text
    assert "모의 조사 제외" in text and "임계치 미만" in text
    assert "89.2%" in text and "31.5%" in text
    visible = (output / REPORT).read_text(encoding="utf-8").split("<details", 1)[0]
    assert "반올림 전 점수로 판정" in visible


def test_zero_placeholder_has_no_rank_but_keeps_its_interval(tmp_path, case):
    case["point"]["top_contributions"][-1].update(
        value=0.0, confidence_interval={"lower": -0.041, "upper": 0.027}
    )
    output = tmp_path / "zero"
    publish(output, case)
    text = " ".join(Document(output / REPORT).text)
    assert "변화 없음 · 순위 제외" in text
    assert "-0.0410" in text and "+0.0270" in text


def test_invalid_explanation_cannot_leak_unknown_fields_or_create_partial_output(tmp_path, case):
    case["point"]["top_contributions"][0]["feature"] = "PRIVATE-INPUT"
    output = tmp_path / "invalid"
    with pytest.raises(ValueError) as error:
        publish(output, case)
    assert "PRIVATE-INPUT" not in str(error.value)
    assert not output.exists()


def test_training_reference_and_reconstruction_can_be_checked_without_source_rows(tmp_path, case):
    case.update(reference_rows=63, reference_digest="f" * 64)
    case["point"].update(
        base_log_rate=-1.8000000002,
        log_rate=-1.6170000002,
    )
    output = tmp_path / "reference"
    publish(output, case)
    text = " ".join(Document(output / REPORT).text)
    assert "63건" in text and case["reference_digest"] in text
    assert "-1.8000000002" in text and "-1.6170000002" in text


def test_missing_interval_constant_model_and_multi_case_navigation(tmp_path, case):
    case.update(
        policy={"kind": "NONE", "threshold": None},
        model="mean",
        reasons=["INTERVAL_UNAVAILABLE"],
        outside_support_features=[],
    )
    case["uncertainty"].update(
        probability_interval=None, valid_draws=189, reason="INSUFFICIENT_VALID_DRAWS"
    )
    case["point"].update(structural_zero=True, other_contribution=0)
    for item in case["point"]["top_contributions"]:
        item.update(value=0.0, confidence_interval=None, interval_reason="STRUCTURAL_ZERO")
    second = dict(
        case,
        case_ref="d" * 64,
        policy={"kind": "ALL", "threshold": None},
        recommended_for_review=True,
    )
    output = tmp_path / "initial"
    publish(output, case, second)
    doc = Document(output / REPORT)
    text = " ".join(doc.text)
    assert "구조적 0" in text and "산출 보류" in text and "189" in text
    assert "전건 제외" in text and "전건 조사" in text
    assert "None" not in text
    assert len(doc.anchors) == len(set(doc.anchors))
    assert len(set(doc.targets)) >= 2 and set(doc.targets) <= set(doc.anchors)


def test_legacy_bundle_accepts_review_and_retains_escaped_chronological_history(tmp_path, case):
    initial, legacy = tmp_path / "initial", tmp_path / "legacy"
    manifest = publish(initial, case)
    assert manifest["schema_version"] == 2
    legacy.mkdir()
    manifest["schema_version"] = 1
    del manifest["artifacts"][REPORT]
    for filename in manifest["artifacts"]:
        (legacy / filename).write_bytes((initial / filename).read_bytes())
    (legacy / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    parent = legacy
    assert "reference_comparisons" not in _summary(legacy)
    previous = None
    for index, decision in enumerate(("CHECK_AGAIN", "SEEN"), start=1):
        verified = load_case_bundle(parent)
        entry = {
            "action": "REVIEW" if previous is None else "CORRECTION",
            "case_ref": case["case_ref"],
            "explanation_digest": digest(case),
            "reviewer_role": "tester<&>",
            "approval_ref": f"SYN-{index}",
            "reason": f"note {index} <script>alert(0)</script>",
            "previous_decision": previous,
            "decision": decision,
            "occurred_at": f"2026-12-07T12:0{index}:00Z",
        }
        review = tmp_path / f"review-{index}.json"
        review.write_text(json.dumps(entry), encoding="utf-8")
        child = tmp_path / f"review-{index}"
        record_review(parent, review, child, expected_parent_digest=verified.manifest_digest)
        bundle = load_case_bundle(child, parent=verified)
        text = " ".join(Document(child / REPORT).text)
        assert entry["reason"] in text and entry["reviewer_role"] in text
        assert entry["approval_ref"] in text and decision in text
        assert bundle.head in text and verified.manifest_digest in text
        previous = decision
        parent = child
    assert text.index("note 1") < text.index("note 2")
    assert "정정" in text and "CHECK_AGAIN" in text
    assert not (legacy / REPORT).exists()


@pytest.mark.parametrize("tamper", ["change", "omit", "relabel"])
def test_sealed_case_report_rejects_tampering_or_schema_confusion(tmp_path, case, tamper):
    output = tmp_path / "sealed"
    manifest = publish(output, case)
    path = output / REPORT
    content = path.read_bytes()
    assert manifest["artifacts"][REPORT]["sha256"] == hashlib.sha256(content).hexdigest()
    if tamper == "change":
        path.write_bytes(content + b"<script>alert(0)</script>")
    elif tamper == "omit":
        path.unlink()
        del manifest["artifacts"][REPORT]
    else:
        manifest["schema_version"] = 1
    (output / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError):
        load_case_bundle(output)
