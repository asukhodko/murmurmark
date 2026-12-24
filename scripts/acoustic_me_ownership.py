"""Conservative, whole-mic decisions for private replay, never a transcript selector."""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
import re
import runpy

import asr_chunk_reconciliation as chunks
from acoustic_me_corpus import ROOT, PROFILE, require
from authoritative_asr_cache import content_sha256
from boundary_asr_recovery import keys, locations, matches, span, terms

MARKERS = runpy.run_path(str(ROOT / "scripts/residual-me-evidence.py"))
PROTECTED = chunks.PROTECTED | MARKERS["PROTECTED_MARKERS"]
LEAK = {"remote_leak_echo_overlap", "remote_leak_time_overlap", "remote_duplicate",
        "echo_guard_remote_active", "probable_remote_duplicate"}
UNCHANGED = "retain_baseline"


def linked(rows):
    by_candidate = defaultdict(list)
    for row in rows:
        ids = [row["source_candidate_id"], *(row["quality"].get("text_source_candidate_ids") or [])]
        for cid in dict.fromkeys(ids):
            by_candidate[cid].append(row)
    return by_candidate


def source_terms(candidate, chain):
    """Match repairs back to the original tokens, not the padded micro-ASR interval."""
    primary = chain["tracks"]["mic"][0]
    rows = []
    for sid in candidate.source_segments:
        segment = chain["segments"][sid]
        require(segment["source_track"] == "mic", "wrong_source_track")
        rid = sid.partition("_part")[0]
        if rid in primary and (not rows or rows[-1].raw_id != rid):
            rows.append(primary[rid])
    sequence = terms(rows)
    phrase = keys(candidate.text_raw)
    hits = locations([t.key for t in sequence], phrase) if phrase else []
    if len(hits) != 1:
        return [], "unbound_or_ambiguous_words"
    selected = sequence[hits[0]:hits[0] + len(phrase)]
    measured = span(selected)
    if any(a.key == b.key and a.row.chunk != b.row.chunk
           for a, b in zip(selected, selected[1:])):
        return selected, "repeated_boundary_word"
    if not measured:
        return selected, "incomplete_or_crossed_times"
    if (measured[0] < candidate.start_ms or measured[1] > candidate.end_ms
            or measured[1] - measured[0] < 100 * len(phrase)):
        return selected, "outside_target_or_dense"
    return selected, None


def neighborhood(rows, start, end):
    return [r for r in rows if r.get("start") is not None and r.get("end") is not None
            and r["start"] * 1000 < end + 1000 and r["end"] * 1000 > start - 1000]


def witnesses(phrase, track, start, end):
    """Keep accepted and rejected rows distinct. A rejected match is never a published copy."""
    kept, rejected, _ = track
    evidence = []
    for row in (*kept.values(), *rejected):
        if row.end <= start - 1000 or row.start >= end + 1000:
            continue
        sequence = terms([row])
        tokens = [t.key for t in sequence]
        hits = locations(tokens, phrase) if phrase else []
        times = span(sequence[hits[0]:hits[0] + len(phrase)]) if len(hits) == 1 else None
        evidence.append({**row.source(), "text": row.text, "matches": len(hits), "match_ms": times,
                         "shared": max((m.size for m in matches(phrase, tokens)), default=0)})
    return evidence


def fraction(stats, name):
    return stats[name] / stats["frames"] if stats else 0


def acoustic(stats, words):
    """Evidence about the audio, independent of the old role decision."""
    if not stats:
        return "missing"
    if stats["impulse"] and not stats["voice"] and not stats["playback"]:
        return "transient_noise"
    if (stats["local"] >= 6 and fraction(stats, "local") >= 0.15
            and any(w and w["local"] >= 2 for w in words)):
        return "local_during_playback" if stats["double"] >= 3 else "local"
    if (fraction(stats, "aligned") == 1 and fraction(stats, "playback") >= 0.65
            and fraction(stats, "echo") >= 0.15 and not stats["local"]
            and (fraction(stats, "attenuated") >= 0.35 or fraction(stats, "coupled") >= 0.5)
            and fraction(stats, "novel") < 0.1):
        return "echo"
    if fraction(stats, "quiet") > 0.8 and not stats["voice"]:
        return "quiet_or_noise"
    return "ambiguous"


def retained_copy(event):
    """Require the same independent digital words in accepted ASR and the selected reading."""
    stats = event["audio"]
    lag = stats["lag_ms"]
    if lag is None:
        return False
    start, end = event["interval_ms"]
    for row in event["windows"]["remote"]:
        times = row["match_ms"]
        if not (row["raw_id"] and times and abs(times[0] + lag - start) <= 500
                and abs(times[1] + lag - end) <= 500):
            continue
        for turn in event["nearby"]:
            if (turn["source_track"] == "remote" and turn["role"] == "remote"
                    and row["raw_id"] in turn["primary_ids"]
                    and locations(keys(turn["text"]), keys(event["text"]))):
                return True
    return False


def decide(event):
    """Late evidence can veto, never create, a proposal."""
    kept = event["baseline"]["final_role"] == "me"
    sound = event["signal"]
    if (kept and sound != "echo") or (not kept and sound not in {"local", "local_during_playback"}):
        return UNCHANGED, "no_acoustic_contradiction"
    if kept and not event["published"]:
        return UNCHANGED, "not_in_selected_reading"
    if not kept and (event["published"] or event["clean"]):
        return UNCHANGED, "already_recovered"
    if event["role_drift"] or not event["calibrated"]:
        return UNCHANGED, "unverified_baseline_or_echo_path"
    if kept and not retained_copy(event):
        return UNCHANGED, "no_independent_published_copy"
    if event["time_problem"]:
        return UNCHANGED, event["time_problem"]
    phrase = keys(event["text"])
    protected = any(re.search(r"\d", w) or PROTECTED.intersection(w.split()) for w in phrase)
    if (len(set(phrase)) < 2 or protected or any(a == b for a, b in zip(phrase, phrase[1:]))
            or any(t in " ".join(phrase) for t in MARKERS["KNOWN_HALLUCINATIONS"])):
        return UNCHANGED, "short_or_protected"
    words = [w["audio"] for w in event["words"]]
    if not words or not all(words):
        return UNCHANGED, "unmeasured_word"
    if event["review"] or event["queue_state"] != "current":
        return UNCHANGED, "review_or_mixed_source"
    if kept:
        coupled = all(w["echo"] and not w["local"] and fraction(w, "novel") < 0.15 for w in words)
        if not event["sole_link"] or not coupled or event["audio"]["frames"] < 35:
            return UNCHANGED, "possible_local_continuation"
        return "suppress_echo", "coupled_words_with_preserved_copy"
    if event["baseline"]["reason"] not in LEAK or event["repair"]:
        return UNCHANGED, "not_plain_echo_drop"
    if (not 0.85 <= (event["confidence"] or 0) <= 1 or not all(
            w["local"] >= 2 and fraction(w, "local") >= 0.1 and w["level_db"][3] > -65 for w in words)):
        return UNCHANGED, "weak_word_support"
    if any(r["shared"] >= 2 or r["matches"] for r in event["windows"]["remote"]):
        return UNCHANGED, "competing_digital_words"
    start, end = event["interval_ms"]
    for t in event["nearby"]:
        if t["role"] == "me" and t["start"] * 1000 < end and start < t["end"] * 1000:
            return UNCHANGED, "existing_me"
        other = keys(t["text"])
        if (any(m.size >= 2 for m in matches(phrase, other))
                or (t["role"] == "me" and (other[-1:] == phrase[:1] or other[:1] == phrase[-1:]))):
            return UNCHANGED, "existing_words"
    return "restore_me", "independent_local_words"


def audit(chain, signal):
    clean, published = (linked(chain[name]) for name in ("clean", "published"))
    candidates = {c.id: c for c in chain["candidates"]}
    reviewed = {uid for q in chain["questions"] for uid in q["utterance_ids"]}
    display = defaultdict(list)
    for turn in chain["turns"]:
        display[turn["utterance_id"]].append(turn)
    visible = []
    for row in chain["published"]:
        parent = candidates.get(row["source_candidate_id"])
        shown = display[row["id"]]
        text = " ".join(t["text"] for t in shown)
        remote = (parent and parent.source_track == "remote" and shown
                  and all(t["role"] == "remote" for t in shown))
        visible.append({**{k: row[k] for k in ("id", "source_track", "role", "start", "end")},
                        "text": text, "primary_ids": parent.source_segments if remote else []})
    result = []
    for c in candidates.values():
        if c.source_track != "mic":
            continue
        decision = chain["decisions"][c.id]
        require(decision["source_track"] == "mic" and decision["final_role"] in (None, "me"),
                "unexpected_mic_role")
        selected, problem = source_terms(c, chain)
        words = []
        for item in selected:
            src = item.source()
            score = signal.interval(*src["ms"]) if src["ms"] else None
            words.append({**src, "raw_id": item.row.raw_id, "audio": score})
        stats = signal.interval(c.start_ms, c.end_ms)
        heard = acoustic(stats, [w["audio"] for w in words])
        links = published[c.id]
        micro = c.repair.get("micro_reasr") or {}
        phrase = keys(c.text_raw)
        event = {
            "id": c.id, "text": c.text_raw, "interval_ms": [c.start_ms, c.end_ms],
            "display_ms": [c.display_start_ms, c.display_end_ms], "sources": c.source_segments,
            "confidence": c.asr_features.get("token_avg_prob"), "repair": c.repair.get("action"),
            "micro": {k: micro[k] for k in ("slice_start_ms", "slice_end_ms", "source_label") if k in micro},
            "role_features": c.echo_features, "queue_state": chain["queue_state"],
            "baseline": {k: decision[k] for k in ("decision", "final_role", "reason",
                                                  "matched_remote_candidate_id")},
            "role_drift": bool(chain["conflicts"]), "calibrated": signal.calibration["calibrated"],
            "time_problem": problem, "words": words, "audio": stats, "signal": heard,
            "clean": [u["id"] for u in clean[c.id]], "published": [u["id"] for u in links],
            "review": any(u["id"] in reviewed or u["quality"].get("needs_review")
                          or u["quality"].get("overlap") or u["quality"].get("text_source_candidate_ids")
                          for u in links),
            "sole_link": len(links) == 1 and links[0]["text"] == c.text_raw
                         and len(display[links[0]["id"]]) == 1
                         and display[links[0]["id"]][0]["text"] == c.text_raw
                         and display[links[0]["id"]][0]["role"] == "me"
                         and links[0]["role"] == "me" and links[0]["source_track"] == "mic",
            "windows": {t: witnesses(phrase, track, c.start_ms, c.end_ms)
                        for t, track in chain["tracks"].items()},
            "nearby": neighborhood(visible, c.start_ms, c.end_ms),
        }
        event["action"], event["reason"] = decide(event)
        result.append(event)
    # A second drop could refer to the same words. Veto both, independent of order.
    restores = [e for e in result if e["action"] == "restore_me"]
    for event in restores:
        start, end = event["interval_ms"]
        if any(other is not event and other["interval_ms"][1] > start - 1000
               and other["interval_ms"][0] < end + 1000 and (
                   (other["interval_ms"][1] > start and other["interval_ms"][0] < end)
                   or keys(other["text"]) == keys(event["text"])) for other in restores):
            event.update(action=UNCHANGED, reason="conflicting_restorations")
    return result


def project(chain, events):
    """Reversible private row projection only. Never render it as a new, selectable generation."""
    original = chain["published"]
    before = content_sha256(original)
    shadow = list(original)
    changes = []
    for event in events:
        action = event["action"]
        if action == UNCHANGED:
            continue
        require((action, event["reason"]) == decide(event), "unverified_change")
        cid = event["id"]
        if action == "suppress_echo":
            i, = [j for j, t in enumerate(shadow) if t["source_candidate_id"] == cid]
            row = shadow.pop(i)
            require(row["role"] == "me" and row["source_track"] == "mic"
                    and row["text"] == event["text"], "unsafe_suppression")
        else:
            require(action == "restore_me", "unknown_proposal")
            start, end = [v / 1000 for v in event["interval_ms"]]
            require(not any(t["role"] == "me" and t["start"] < end and start < t["end"]
                            for t in shadow), "overlapping_me_changes")
            i = bisect_right([t["start"] for t in shadow], start)
            row = dict(id="shadow_" + cid, role="me", source_candidate_id=cid,
                       source_track="mic", text=event["text"], start=start, end=end)
            shadow.insert(i, row)
        changes.append(dict(action=action, index=i, row=row))
    after = content_sha256(shadow)
    require([t for t in shadow if t["role"] != "me"] ==
            [t for t in original if t["role"] != "me"], "digital_change")
    if changes:
        require(all(a["start"] <= b["start"] for a, b in zip(shadow, shadow[1:])), "changed_order")
    for change in reversed(changes):
        if change["action"] == "restore_me":
            require(shadow.pop(change["index"]) == change["row"], "unexpected_insert")
        else:
            shadow.insert(change["index"], change["row"])
    require(content_sha256(shadow) == before == content_sha256(original), "rollback_mismatch")
    return {"base": before, "shadow": after, "changes": changes, "published": False}


def slot_id(key, event):
    return content_sha256([PROFILE, key, event["id"], *event["interval_ms"]])[:20]


def sample(key, events):
    """All edits, plus one deterministic refusal per direction, prioritizing hard cases."""
    slots, refused = [], defaultdict(list)
    for e in events:
        start, end = e["interval_ms"]
        if end <= start or start < 0:
            require(e["action"] == UNCHANGED, "invalid_edit_time")
            continue
        sid = slot_id(key, e)
        slot = {"id": sid, "case": key, "start_ms": start, "end_ms": end}
        if e["action"] != UNCHANGED:
            slots.append(slot)
            continue
        kept = e["baseline"]["final_role"] == "me"
        if kept != bool(e["published"]):
            continue
        # Individual questions remain in their original queue, including on rejected examples.
        score = (e["reason"] != "no_acoustic_contradiction", end - start <= 4000,
                 bool(e["time_problem"]), bool(e["audio"] and e["audio"]["playback"]), sid)
        refused[kept].append((score, slot))
    slots.extend(max(group)[1] for group in refused.values())
    return sorted(slots, key=lambda x: x["id"])


def summarize(events):
    return {"candidates": len(events),
            "signals": dict(Counter(e["signal"] for e in events)),
            "actions": dict(Counter(e["action"] for e in events)),
            "reasons": dict(Counter(e["reason"] for e in events)),
            "word_counts": dict(Counter("timed" if w["audio"] else "unmeasured"
                                        for e in events for w in e["words"])),
            "unbound_candidates": sum(not e["words"] for e in events),
            "potential_false_me": sum(e["signal"] == "echo" and bool(e["published"])
                                      and e["baseline"]["final_role"] == "me" for e in events),
            "potential_lost_me": sum(e["signal"].startswith("local") and not e["published"]
                                     and e["baseline"]["final_role"] is None for e in events)}
