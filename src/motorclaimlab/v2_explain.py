"""Replay a sealed frequency study and publish local case explanations."""

import hashlib
import hmac
import math
import secrets
from dataclasses import asdict
from datetime import UTC, datetime
from os.path import abspath
from pathlib import Path

from threadpoolctl import threadpool_limits

from .audit import (
    build_case_event,
    case_reference,
    load_case_bundle,
    record_review,
    write_case_bundle,
)
from .data import load_source_snapshot, split_frame
from .decision import Policy, proxy_probability
from .evaluation import evaluate_predictions
from .experiment import (
    _require_unchanged_source,
    _source_metadata,
    _study_environment,
    code_fingerprint,
)
from .explain import bootstrap_intervals, build_reference, explain_point, reference_sensitivity
from .models import fit_model
from .saved_contract import MODELS, SELECTION_METRIC, load_saved
from .v2_bundle import _file_snapshot, digest, load_bundle, write_bytes
from .v2_study import _decision_input, _occurrence, _split_identity

# Source footprint of a095c41, the published weighted-frequency study before explain-v2.
_FIRST_STUDY_CODE = "e955c7f858e583f86b790ecfedae302bff29a6980c6f3c8201488b0288ec88c0"
# 4f3a7b0 used the same frozen frequency protocol, before adding temporal research.
_CASE_STUDY_CODE = "faa6f582632727a8bfbe39023829b3db8ff9d6e5c88f5628bd23f0e9a47ff0a4"
_FIT_PACKAGES = ("numpy", "pandas", "scipy", "scikit-learn", "threadpoolctl")
_CASE_LIMIT = 5
_REQUEST_LIMIT = 16_384
_DRAWS = 200


def _local_output(path: Path) -> tuple[Path, Path]:
    root = Path.cwd() / "reports" / "runs"
    target = Path(abspath(path))
    if root not in target.parents or target.resolve() != target:
        raise ValueError("Case output must be under local reports/runs without redirected paths")
    if target.exists():
        raise FileExistsError("Choose a new case output directory")
    return root, target


def _workspace_key(root: Path) -> bytes:
    root.mkdir(parents=True, exist_ok=True)
    path = root / ".case-audit-key"
    if not path.exists():
        try:
            write_bytes(path, secrets.token_bytes(32))
        except FileExistsError:
            pass  # A concurrent explanation installed the workspace key first.
    content, _ = _file_snapshot(path)
    if len(content) != 32:
        raise ValueError("Invalid local case audit key")
    return content


def _case_request(path: Path, study_digest: str, *, temporal=False) -> list:
    with path.open("rb") as stream:
        content = stream.read(_REQUEST_LIMIT + 1)
    if len(content) > _REQUEST_LIMIT:
        raise ValueError("Case list exceeds the size limit")
    request = load_saved(content)
    field = "observation_ids" if temporal else "policy_ids"
    if (
        request.keys() != {"schema_version", "study_digest", field}
        or type(request["schema_version"]) is not int
        or request["schema_version"] != 1
        or request["study_digest"] != study_digest
    ):
        raise ValueError("Case list does not bind to the verified study")
    ids = request[field]
    if temporal:
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= _CASE_LIMIT
            or not all(isinstance(i, str) and i.isprintable() and i.strip() == i and i for i in ids)
            or len(set(ids)) != len(ids)
        ):
            raise ValueError("Supply one to five distinct observation keys")
        return ids
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= _CASE_LIMIT
        or not all(type(i) is int and -(2**63) <= i < 2**63 for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("Case list must contain one to five distinct integer policy IDs")
    return ids


def _recorded_input(study) -> Path:
    execution = load_saved(study.artifacts["execution.json"])
    command = execution.get("command")
    if (
        not isinstance(command, list)
        or len(command) != 10
        or not all(isinstance(item, str) for item in command)
        or command[1:5] != ["-m", "motorclaimlab", "study-v2", "--input"]
        or command[6] != "--config"
        or command[8] != "--output"
    ):
        raise ValueError("Study has no recorded source path. Supply --input.")
    source = Path(command[5])
    workdir = execution.get("working_directory")
    if source.is_absolute() or workdir is None:
        return source
    if not isinstance(workdir, str) or not Path(workdir).is_absolute():
        raise ValueError("Invalid recorded source directory. Supply --input.")
    return Path(workdir) / source


def _locked_policy(decision: dict, model: str, scenario_id: str | None) -> tuple[dict, dict]:
    scenarios, policies = decision.get("scenarios"), decision.get("policies")
    if not isinstance(scenarios, list) or not scenarios or not isinstance(policies, list):
        raise ValueError("Missing locked cost policies")
    if scenario_id is None:
        scenario_id = scenarios[0].get("id") if isinstance(scenarios[0], dict) else None
    selected = [
        item for item in scenarios if isinstance(item, dict) and item.get("id") == scenario_id
    ]
    locked = [
        item
        for item in policies
        if isinstance(item, dict)
        and item.get("partition") == "validation"
        and item.get("model") == model
        and item.get("scenario") == scenario_id
        and item.get("strategy") == "cost_optimal"
    ]
    if len(selected) != 1 or len(locked) != 1 or not isinstance(locked[0].get("policy"), dict):
        raise ValueError("Missing or ambiguous cost policy for the requested scenario")
    rule = locked[0]["policy"]
    policy = asdict(Policy(rule.get("kind"), rule.get("threshold")))
    return selected[0], policy


def _metrics_match(actual, saved) -> bool:
    if isinstance(actual, dict):
        return (
            isinstance(saved, dict)
            and actual.keys() == saved.keys()
            and all(_metrics_match(value, saved[name]) for name, value in actual.items())
        )
    if isinstance(actual, list):
        return (
            isinstance(saved, list)
            and len(actual) == len(saved)
            and all(_metrics_match(a, b) for a, b in zip(actual, saved, strict=True))
        )
    if type(actual) is float:
        return type(saved) in (int, float) and math.isclose(
            actual, saved, rel_tol=1e-8, abs_tol=1e-10
        )
    return type(actual) is type(saved) and actual == saved


def _verify_replay_environment(metadata: dict, current_code: str) -> dict:
    if metadata["code_sha256"] not in {current_code, _FIRST_STUDY_CODE, _CASE_STUDY_CODE}:
        raise ValueError("Study code is incompatible with explanation replay. Run a new study.")
    environment = _study_environment()
    packages = metadata["environment"].get("packages", {})
    if not isinstance(packages, dict) or any(
        packages.get(name) != environment["packages"][name] for name in _FIT_PACKAGES
    ):
        raise ValueError("The study's model dependency versions are required for replay")
    return environment


def _verify_validation(model, validation, expected) -> None:
    rates = model.predict(validation)
    binary = (validation["ClaimNb"].to_numpy() >= 1).astype("int8")
    scores = proxy_probability(rates, validation["Exposure"].to_numpy(dtype=float))
    metrics = {**evaluate_predictions(validation, rates), "occurrence": _occurrence(binary, scores)}
    if not _metrics_match(metrics, expected):
        raise ValueError("Replayed validation metrics do not match the locked model")


def _review_reasons(policy, lower, upper, outside_support, reconstruction_error) -> list[str]:
    reasons = []
    if outside_support:
        reasons.append("OUTSIDE_TRAINING_SUPPORT")
    if reconstruction_error > 1e-8:
        reasons.append("RECONSTRUCTION_FAILURE")
    if lower is None or upper is None:
        reasons.append("INTERVAL_UNAVAILABLE")
    elif policy["kind"] == "THRESHOLD" and lower < policy["threshold"] <= upper:
        reasons.append("INTERVAL_CROSSES_THRESHOLD")
    return reasons


def _case_points(model, cases, reference):
    evidence = []
    for index in range(len(cases)):
        row = cases.iloc[[index]]
        point = explain_point(model, row, reference.background, reference.weights)
        sensitivity = reference_sensitivity(model, row, point, reference.alternative)
        evidence.append((point, sensitivity))
    return evidence


def _explanations(points, intervals, cases, reference, policy, context):
    for index, (evidence, uncertainty) in enumerate(zip(points, intervals, strict=True)):
        point, sensitivity = evidence
        row = cases.iloc[[index]]
        score_interval = uncertainty.probability_interval
        outside = reference.out_of_support(row)
        reasons = _review_reasons(
            policy,
            score_interval.lower if score_interval else None,
            score_interval.upper if score_interval else None,
            outside,
            abs(point.reconstruction_error),
        )
        recommended = policy["kind"] == "ALL" or (
            policy["kind"] == "THRESHOLD" and point.probability >= policy["threshold"]
        )
        point_record, uncertainty_record = asdict(point), asdict(uncertainty)
        uncertainty_record["point_sign_agreement"] = uncertainty.point_sign_agreement(point)
        if context["track"] == "claim_severity":
            uncertainty_record["logit_interval"] = uncertainty_record.pop("log_rate_interval")
        for contribution in point_record["top_contributions"]:
            feature = contribution["feature"]
            contribution["confidence_interval"] = uncertainty_record["contribution_intervals"][
                feature
            ]
            contribution["interval_reason"] = uncertainty.contribution_reasons[feature]
            if feature in reference.numeric_bounds:
                low, high = reference.numeric_bounds[feature]
                contribution["training_support"] = {"min": low, "max": high}
            else:
                contribution["training_support"] = {
                    "known_levels": len(reference.categorical_levels[feature]),
                    "in_support": feature not in outside,
                }
        if any(
            item["value"] != 0 and item["confidence_interval"] is None
            for item in point_record["top_contributions"]
        ):
            reasons.append("TOP_CONTRIBUTION_INTERVAL_UNAVAILABLE")
        yield {
            **context,
            **({"exposure_years": float(row["Exposure"].iloc[0])} if "Exposure" in row else {}),
            "point": point_record,
            "uncertainty": uncertainty_record,
            "reference_sensitivity": sensitivity,
            "recommended_for_review": recommended,
            "status": "HUMAN_REVIEW" if reasons else "EXPLAINED",
            "reasons": reasons,
            "outside_support_features": list(outside),
        }


def _explain_temporal(study_dir, case_list, key_root, output, input_path, scenario_id, expected):
    from .temporal import resampling_blocks
    from .v2_temporal import fit_severity, replay_temporal_study

    ids = _case_request(case_list, expected, temporal=True)
    code_sha = code_fingerprint()
    replay = replay_temporal_study(study_dir, input_path=input_path)
    if replay.study_digest != expected:
        raise ValueError("Temporal study changed during replay")
    decision = replay.decision
    model_name, seed = decision["selected_model"], decision["seed"]
    scenario, policy = _locked_policy(decision, model_name, scenario_id)
    memberships = {
        key: name
        for name, rows in replay.partitions.items()
        for key in rows.loc[rows.observation_id.isin(ids), "observation_id"]
    }
    if set(ids) != memberships.keys():
        raise ValueError("A requested observation is absent from the verified study windows")
    severity = replay.track == "claim_severity"
    frame = replay.snapshot.frame
    columns = list(replay.snapshot.features)
    if not severity:
        columns.append("Exposure")
    cases = frame.loc[frame.observation_id.isin(ids)].set_index("observation_id").loc[ids, columns]
    train = replay.partitions["train"]
    reference = build_reference(train, seed, severity=severity, compare=model_name != "mean")
    blocks = resampling_blocks(train, replay.windows.train)
    bootstrap_seed = int.from_bytes(
        hashlib.sha256(f"v1:{seed}:calendar-refit".encode()).digest()[:4], "big"
    )

    def refit(sample):
        if severity:
            return fit_severity(sample, replay.snapshot.features, replay.loss_threshold, seed)
        return fit_model(sample, model_name, seed=seed)

    with threadpool_limits(limits=2):
        points = _case_points(replay.model, cases, reference)
        intervals = bootstrap_intervals(
            train,
            cases,
            reference,
            refit,
            draws=_DRAWS,
            seed=bootstrap_seed,
            blocks=blocks,
            severity=severity,
        )
    manifest, _ = _file_snapshot(study_dir / "manifest.json")
    if code_fingerprint() != code_sha or hashlib.sha256(manifest).hexdigest() != expected:
        raise ValueError("Code or study changed during temporal explanation")
    metadata = load_saved(manifest)["metadata"]
    context = _explanation_context(
        decision,
        metadata,
        expected,
        replay.decision_digest,
        replay.locked_at_utc,
        scenario,
        policy,
        reference,
        code_sha,
        _verify_replay_environment(metadata, code_sha),
    )
    context["resampling"] = {
        "unit": "occupied_utc_calendar_block",
        "block_days": replay.windows.train.block_days,
    }
    if severity:
        context["loss_threshold"] = replay.loss_threshold
        context["currency"] = decision["severity"]["currency"]
    return _publish_explanations(
        key_root, output, ids, memberships, points, intervals, cases, reference, context
    )


def run_explain(
    study_dir: Path,
    case_list: Path,
    output_dir: Path,
    *,
    input_path: Path | None = None,
    scenario_id: str | None = None,
) -> dict:
    """Explain only cases and a frozen policy from a verified study."""
    key_root, output = _local_output(output_dir)
    manifest_bytes, _ = _file_snapshot(Path(study_dir) / "manifest.json")
    if load_saved(manifest_bytes).get("kind") == "temporal-study-v2":
        return _explain_temporal(
            Path(study_dir),
            Path(case_list),
            key_root,
            output,
            input_path,
            scenario_id,
            hashlib.sha256(manifest_bytes).hexdigest(),
        )
    study = load_bundle(Path(study_dir))
    ids = _case_request(Path(case_list), study.manifest_digest)
    saved = load_saved(study.artifacts["policy-selection.json"])
    decision, decision_digest = saved["decision"], saved["decision_digest"]
    model_name, seed = decision.get("selected_model"), decision.get("seed")
    metrics = decision.get("metrics")
    if (
        decision.get("track") != "policy_proxy"
        or decision.get("version") != 1
        or decision.get("selection_metric") != SELECTION_METRIC
        or decision.get("split_method") != "sha256-policy-id-60-20-20"
        or decision.get("selection_split") != "validation"
        or model_name not in MODELS
        or not isinstance(metrics, dict)
        or not isinstance(metrics.get(model_name), dict)
        or type(seed) is not int
        or not 0 <= seed < 2**32
    ):
        raise ValueError("The study does not contain a compatible frozen policy proxy decision")
    scenario, policy = _locked_policy(decision, model_name, scenario_id)
    metadata = study.manifest["metadata"]
    code_sha = code_fingerprint()
    environment = _verify_replay_environment(metadata, code_sha)
    source = Path(input_path) if input_path is not None else _recorded_input(study)
    original = _source_metadata(source)
    frame, fingerprints = load_source_snapshot(source, csv_categories_as_text=True)
    if fingerprints["source_sha256"] != metadata["source_sha256"]:
        raise ValueError("Case source bytes differ from the sealed study")
    partitions = split_frame(frame, seed=seed)
    train, validation = partitions["train"], partitions["validation"]
    if (
        {name: _split_identity(rows) for name, rows in partitions.items()} != metadata["splits"]
        or _decision_input(train) != decision.get("train")
        or _decision_input(validation) != decision.get("validation")
    ):
        raise ValueError("Replayed partitions differ from the sealed study")
    memberships = {
        int(i): name
        for name, rows in partitions.items()
        for i in rows.loc[rows.IDpol.isin(ids), "IDpol"]
    }
    if set(ids) != memberships.keys():
        raise ValueError("A requested case is absent from the verified source")
    cases = frame.loc[frame.IDpol.isin(ids)].set_index("IDpol").loc[ids].drop(columns="ClaimNb")
    reference = build_reference(train, seed, compare=model_name != "mean")
    bootstrap_seed = int.from_bytes(
        hashlib.sha256(f"v1:{seed}:case-refit".encode()).digest()[:4], "big"
    )

    def refit(sample):
        return fit_model(sample, model_name, seed=seed)

    with threadpool_limits(limits=2):
        model = refit(train)
        _verify_validation(model, validation, metrics[model_name])
        points = _case_points(model, cases, reference)
        intervals = bootstrap_intervals(
            train, cases, reference, refit, draws=_DRAWS, seed=bootstrap_seed
        )
    _require_unchanged_source(source, original)
    if code_sha != code_fingerprint():
        raise ValueError("Code changed during explanation replay")

    context = _explanation_context(
        decision,
        metadata,
        study.manifest_digest,
        decision_digest,
        saved.get("locked_at_utc"),
        scenario,
        policy,
        reference,
        code_sha,
        environment,
    )
    return _publish_explanations(
        key_root, output, ids, memberships, points, intervals, cases, reference, context
    )


def _explanation_context(
    decision,
    metadata,
    study_digest,
    decision_digest,
    locked_at,
    scenario,
    policy,
    reference,
    code_sha,
    environment,
):
    model_name = decision["selected_model"]
    severity = decision["track"] == "claim_severity"
    return {
        "track": decision["track"],
        "model": model_name,
        "seed": decision["seed"],
        "scenario": scenario,
        "model_protocol": "severity-logit-v1" if severity else "weighted-frequency-v1",
        "policy": policy,
        "strategy": "cost_optimal",
        "threshold_locked_at": locked_at,
        "study_digest": study_digest,
        "decision_digest": decision_digest,
        "source_sha256": metadata["source_sha256"],
        "study_code_sha256": metadata["code_sha256"],
        "replay_code_sha256": code_sha,
        "config_sha256": metadata["config_sha256"],
        "environment": environment,
        "train_input_sha256": decision["train"]["input_sha256"],
        "reference_digest": reference.reference_digest,
        "reference_rows": len(reference.background),
        "score_scale": "logit" if severity else "log_annual_frequency",
        "case_score": "high_loss_probability" if severity else "poisson_occurrence_proxy",
        "interval_scope": "pointwise_95_percent_conditional_on_model_reference_and_policy",
        "attribution_method": {
            "severity_logit": "grouped_logit_coefficients",
            "mean": "constant_weighted_frequency",
            "poisson_glm": "grouped_log_link_coefficients",
            "poisson_hgb": "exact_empirical_interventional_shapley",
        }[model_name],
    }


def _publish_explanations(
    key_root, output, ids, memberships, points, intervals, cases, reference, context
):
    study_digest = context["study_digest"]
    decision_digest = context["decision_digest"]
    policy = context["policy"]
    explanations, events = [], []
    audit_key = _workspace_key(key_root)
    occurred = datetime.now(UTC).isoformat()
    for policy_id, explanation in zip(
        ids, _explanations(points, intervals, cases, reference, policy, context), strict=True
    ):
        if context["track"] == "policy_proxy":
            ref = case_reference(audit_key, study_digest, policy_id)
        else:
            message = f"motorclaimlab:observation:v1:{study_digest}:{policy_id}".encode()
            ref = hmac.digest(audit_key, message, "sha256").hex()
        explanation.update(case_ref=ref, partition=memberships[policy_id])
        events.append(
            build_case_event(
                ref,
                digest(explanation),
                study_digest=study_digest,
                selection_digest=decision_digest,
                occurred_at=occurred,
                previous_event_hash=events[-1]["event_hash"] if events else None,
            )
        )
        explanations.append(explanation)
    write_case_bundle(
        output,
        {"study_digest": study_digest, "selection_digest": decision_digest},
        events,
        explanations,
    )
    return _summary(output)


def _summary(output: Path) -> dict:
    bundle = load_case_bundle(output)
    summary = {
        "cases": len(bundle.explanations),
        "events": len(bundle.events),
        "manifest_digest": bundle.manifest_digest,
        "audit_head": bundle.head,
        "report": str(output / "case-report.html"),
    }
    if all("reference_sensitivity" in case for case in bundle.explanations):
        summary["reference_comparisons"] = sum(
            case["reference_sensitivity"]["reason"] is None for case in bundle.explanations
        )
    return summary


def run_explanation_review(
    parent_dir: Path, review_path: Path, output_dir: Path, *, parent_digest: str
) -> dict:
    """Append a local reviewer-supplied decision into a new linked bundle."""
    _, output = _local_output(output_dir)
    record_review(parent_dir, review_path, output, expected_parent_digest=parent_digest)
    return _summary(output)
