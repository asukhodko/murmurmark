"""Paired error counts on listened spans. A selected sample is not a corpus accuracy estimate."""

from __future__ import annotations

from collections import Counter, defaultdict

from acoustic_me_corpus import require
from acoustic_me_ownership import UNCHANGED, slot_id
from boundary_asr_recovery import keys


def duration(intervals):
    total = right = 0
    for start, end in sorted(intervals):
        total += max(0, end - max(start, right))
        right = max(right, end)
    return total


def reference(event, answer, direct):
    """Use independent word boundaries for direct evidence; never infer them from context."""
    owner = answer["owner"]
    require(owner in {"me", "echo", "noise", "mixed", "unknown"}, "unknown_owner")
    if owner in {"mixed", "unknown"}:
        return None
    if event["published"] and not event["sole_link"]:
        return None
    if direct:
        words = answer["words"]
        if [keys(w["text"]) for w in words] != [[w] for w in keys(event["text"])]:
            return None
    else:
        words = event["words"]
    if not words or any(w["ms"] is None for w in words):
        return None
    intervals = [w["ms"] for w in words]
    lo, hi = event["interval_ms"]
    require(all(type(a) is int and type(b) is int and 0 <= a < b for a, b in intervals), "invalid_word_time")
    if (intervals[0][0] < lo or intervals[-1][1] > hi
            or any(a[1] > b[0] for a, b in zip(intervals, intervals[1:]))):
        return None
    return owner == "me", intervals


def score(records, answers, *, direct):
    """Count false and lost Me separately; merge time only within the same recording and error."""
    available = {}
    for case, record in records.items():
        if direct:
            require(case.startswith("H"), "development_not_direct")
        for event in record["result"]["events"]:
            available[slot_id(case, event)] = case, event
    require(set(answers) <= available.keys(), "stale_listening_id")
    counts = defaultdict(list)
    fixed, regressed, measured = [], [], set()
    for sid, answer in answers.items():
        case, event = available[sid]
        pair = reference(event, answer, direct)
        if pair is None:
            continue
        me, intervals = pair
        measured.add(sid)
        was = bool(event["published"])
        now = was if event["action"] == UNCHANGED else event["action"] == "restore_me"
        for name, assigned in (("base", was), ("shadow", now)):
            if assigned != me:
                error = "lost_me" if me else "false_me"
                counts[name, error, case].extend(intervals)
        if was != now:
            (fixed if now == me else regressed).append(sid)
    errors = {}
    for error in ("false_me", "lost_me"):
        row = {}
        for name in ("base", "shadow"):
            groups = [v for (view, kind, _), v in counts.items() if kind == error and view == name]
            row[name + "_words"] = sum(map(len, groups)) if measured else None
            row[name + "_ms"] = sum(map(duration, groups)) if measured else None
        errors[error] = row
    return {"source": "human_timed" if direct else "agent_asr_timed",
            "observations": len(answers), "measured": len(measured),
            "measured_meetings": len({available[i][0] for i in measured}),
            "excluded": sorted(answers.keys() - measured), "errors": errors,
            "fixed": len(fixed), "fixed_meetings": len({available[i][0] for i in fixed}),
            "regressed": len(regressed)}


def qualify(controls, answers):
    """Negative/insufficient audit only. Successful lab results still need a separate rollout."""
    measured = score(controls, answers, direct=True)
    required = {s["id"] for r in controls.values() for s in r["result"]["sample"]}
    changes = Counter(case for case, r in controls.items() for e in r["result"]["events"]
                      if e["action"] != UNCHANGED)
    complete = required <= answers.keys() - set(measured["excluded"])
    sufficient = len(controls) >= 6 and measured["measured_meetings"] >= 6 and complete
    missing = []
    if len(controls) < 6:
        missing.append("independent_meetings")
    if not sufficient:
        missing.append("direct_word_reference")
    if measured["regressed"]:
        missing.append("new_ownership_error")
    if len(controls) >= 6 and (sum(changes.values()) < 10 or len(changes) < 3):
        missing.append("insufficient_change_ceiling")
    if sufficient:
        if measured["fixed"] < 10 or measured["fixed_meetings"] < 3:
            missing.append("confirmed_fix_floor")
        for role, errors in measured["errors"].items():
            for unit in ("words", "ms"):
                before = errors["base_" + unit]
                if not before or errors["shadow_" + unit] * 4 > 3 * before:
                    missing.append(role + "_" + unit + "_gain_unproven")
    # A small old-vs-new timing ratio and private rollback cannot certify the production path.
    proven_block = sufficient or bool(measured["regressed"]) or "insufficient_change_ceiling" in missing
    return {"decision": "DO_NOT_PROMOTE" if proven_block else "REFERENCE_INSUFFICIENT",
            "independent_candidates": len(controls), "additional_meetings": max(0, 6 - len(controls)),
            "direct": measured, "remaining": sorted(required - (answers.keys() - set(measured["excluded"]))),
            "blockers": missing + ["production_parity_cold_and_rollback_unverified"],
            "promotion_allowed": False}
