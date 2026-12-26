"""Read-only verification of model decisions in a caller-owned registry snapshot."""

from collections import Counter

from .saved_contract import load_saved
from .temporal import TRACKS, _utc
from .v2_authority import ROLES, validate_events
from .v2_bundle import _is_sha256, digest

# An operator can hold a completed evaluation or separately close a failed attempt.
_ALLOWED_FROM = {
    "RESERVED": (None,),
    "EVALUATING": ("RESERVED",),
    "READY": ("EVALUATING",),
    "HELD": ("EVALUATING",),
    "FAILED_BEFORE": ("RESERVED",),
    "FAILED_AFTER": ("EVALUATING",),
    "CLOSED_HELD": ("FAILED_BEFORE", "FAILED_AFTER"),
    "HOLD": ("READY", "HELD"),
    "PROMOTE": ("READY",),
    "ROLLBACK": ("PROMOTED",),
}
_REVIEW_STATE = {"HOLD": "CLOSED_HELD", "PROMOTE": "PROMOTED", "ROLLBACK": "ROLLED_BACK"}


def _require(condition):
    if not condition:
        raise ValueError


def _review_head(head, row, event):
    champion, revision = head
    action = event["action"]
    if action == "ROLLBACK":
        _require(champion == row["target"])
    else:
        _require(head == (row["reference"], row["revision"]))
    target = row["target"] if action == "PROMOTE" else row["reference"]
    revision += int(action != "HOLD")
    _require(all(event[k] == row[k] for k in ("track", "request_id", "evidence")))
    _require(event["previous"] == champion and event["champion"] == target)
    _require(type(event["revision"]) is int and event["revision"] == revision)
    return target, revision


def _check_grant(row, event, grant, last):
    action = event["action"]
    _require(event["actor"] == grant["actor"])
    if action in _REVIEW_STATE:
        _require(grant["action"] == action)
    elif grant["action"] == "HOLD":
        _require(action in ("FAILED_BEFORE", "FAILED_AFTER", "CLOSED_HELD"))
        _require(last == (event["prior_state"], event["recovery_of"]))
        _require(action == "CLOSED_HELD" or event["process_stopped"] is True)
    else:
        _require(event["approval"] == row["approval"] and grant["action"] in ("TRAIN", "RESUME"))
        _require(action != "CLOSED_HELD")
        if action in ("FAILED_BEFORE", "FAILED_AFTER"):
            _require(bool(event["error_type"]) and "recovery_of" not in event)


def _replay(db):
    validate_events(db)
    grants = {
        row["approval"]: row
        for row in db.execute(
            "SELECT g.approval,g.action,g.granted_at,g.expires_at,g.actor,r.role "
            "FROM model_grants g JOIN reviewers r USING(actor)"
        )
    }
    for approval, grant in grants.items():
        _require(_is_sha256(approval) and grant["role"] == ROLES[grant["action"]])
        _require(_utc(grant["granted_at"]) < _utc(grant["expires_at"]))
    candidates = {
        row["candidate_id"]: row
        for row in db.execute(
            "SELECT candidate_id,request_id,approval,binding,track,revision,reference,state,"
            "used_until,decision,target,evidence FROM model_candidates"
        )
    }
    heads, latest, last, closed = {}, {}, {}, {}
    consumed, completed = set(), set()
    counts = Counter()
    for entry in db.execute("SELECT receipt,fingerprint FROM model_events ORDER BY seq"):
        event = load_saved(entry["receipt"])
        key, action = event["candidate_id"], event["action"]
        row, grant = candidates[key], grants[event["approval"]]
        track, request = row["track"], row["request_id"]
        counts[track] += 1
        previous = last.get(key, (None, None))
        _require(previous[0] in _ALLOWED_FROM[action])
        _check_grant(row, event, grant, previous)
        # Training records several phases. A review or recovery authorizes one event.
        if grant["action"] not in ("TRAIN", "RESUME"):
            del grants[event["approval"]]
        if action == "RESERVED":
            _require(track in TRACKS and type(row["revision"]) is int)
            _require(event["binding"] == row["binding"] and _is_sha256(row["reference"]))
            _require(key == digest({"binding": row["binding"], "approval": row["approval"]}))
            head = heads.setdefault(track, (row["reference"], 0))
            _require(head == (row["reference"], row["revision"]))
            prior = latest.get(request)
            if grant["action"] == "RESUME":
                _require(prior is not None and prior == event["resume_of"])
                _require(last[prior][0] == "FAILED_BEFORE")
                _require(candidates[prior]["binding"] == row["binding"])
            else:
                _require(event["resume_of"] is None)
                _require(prior is None or last[prior][0] == "FAILED_AFTER")
            latest[request] = key
        _require(latest[request] == key)
        if action == "EVALUATING":
            _require(event["decision"] == row["decision"] and _is_sha256(row["decision"]))
            _require(event["used_until"] == row["used_until"])
            _utc(row["used_until"])
            consumed.add(key)
        elif action in ("READY", "HELD"):
            _require(all(event[k] == row[k] and _is_sha256(row[k]) for k in ("target", "evidence")))
            completed.add(key)
        elif action in _REVIEW_STATE:
            heads[track] = _review_head(heads[track], row, event)
        if action in ("HOLD", "CLOSED_HELD", "PROMOTE"):
            closed[request] = "PROMOTED" if action == "PROMOTE" else "HELD"
        last[key] = (_REVIEW_STATE.get(action, action), entry["fingerprint"])

    for key, row in candidates.items():
        _require(last[key][0] == row["state"])
        if key not in consumed:
            _require(row["used_until"] is None and row["decision"] is None)
        if key not in completed:
            _require(row["target"] is None and row["evidence"] is None)
    used = set()
    for candidate_id, well_formed in db.execute(
        "SELECT DISTINCT candidate_id, typeof(token)='blob' AND length(token)=32 "
        "FROM used_population"
    ):
        _require(well_formed)
        used.add(candidate_id)
    _require(consumed == used)
    statuses = db.execute(
        "SELECT request_id,status FROM gate_requests WHERE status IN ('HELD','PROMOTED')"
    )
    _require(closed == dict(statuses))
    current = db.execute("SELECT track,champion,revision FROM model_heads")
    _require(heads == {track: (model, revision) for track, model, revision in current})
    attempts = Counter(r["track"] for r in candidates.values())
    return {
        track: {"revision": revision, "candidates": attempts[track], "model_events": counts[track]}
        for track, (_, revision) in heads.items()
    }


def verify_models(db) -> dict[str, dict]:
    """Verify one snapshot without reading evidence files or reauthorizing past grants."""
    try:
        return _replay(db)
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        raise ValueError("Inconsistent model review history") from None
