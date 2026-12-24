"""Shadow-only recovery of omissions between adjacent primary ASR windows."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
import re

import asr_chunk_reconciliation as join


def norm(text):
    return " ".join(join.LEXICAL.findall(text.casefold()))


def keys(text):
    return [word for piece in text.split() if (word := norm(piece))]


def locations(words, phrase):
    return [i for i in range(len(words) - len(phrase) + 1) if words[i:i + len(phrase)] == phrase]


@dataclass(frozen=True)
class Term:
    row: join.Row
    position: int
    surface: str
    word: join.Word | None

    @property
    def key(self):
        return norm(self.surface)

    def source(self):
        word = self.word
        return {"chunk": self.row.chunk, "row": self.row.index, "position": self.position,
                "surface": self.surface, "tokens": [word.first, word.last] if word else None,
                "ms": [word.start, word.end] if word and word.start < word.end else None}


def terms(rows):
    result = []
    for row in rows:
        words = join.timed_words(row)
        for pos, part in enumerate(row.text.split()):
            if norm(part):
                result.append(Term(row, pos, part, words[pos] if words else None))
    return result


def span(terms):
    if not terms or any(not t.word or t.word.end <= t.word.start for t in terms):
        return None
    if any(b.word.start < a.word.end or b.word.start - a.word.end > 900 for a, b in zip(terms, terms[1:])):
        return None
    return [terms[0].word.start, terms[-1].word.end]


def matches(left, right):
    return SequenceMatcher(None, left, right, autojunk=False).get_matching_blocks()[:-1]


def signal(left, right, retained):
    """Match across rejected row boundaries; do not require a hole containing the hard cut."""
    a, b = [terms(side) for side in (left, right)]
    ak, bk = [[t.key for t in side] for side in (a, b)]
    result = []
    for i, j, count in matches(ak, bk):
        phrase = ak[i:i + count]
        if count < 2 or len(set(phrase)) < 2:
            continue
        x, y = a[i:i + count], b[j:j + count]
        # Keep competing evidence visible. Do not silently crop an apparent repeat.
        result.append({"keys": phrase, "left": [t.source() for t in x], "right": [t.source() for t in y],
                       "left_ms": span(x), "right_ms": span(y),
                       "multiplicity": [len(locations(k, phrase)) for k in (ak, bk)],
                       "baseline_matches": len(locations(retained, phrase))})
    return result


def evidence(track, source, links, shift):
    chunks = source["windows"]
    rows, _ = join.assemble(chunks, track, shift, set())
    if [r.data for r in rows] != source["saved"]:
        raise ValueError("hard_window_center_baseline_mismatch")
    accepted = {(r.chunk, r.index): r for r in rows}
    by_chunk = []
    for window in chunks:
        group = []
        for i, data in enumerate(window["rows"]):
            cid = window["index"]
            row = accepted.get((cid, i)) or join.Row(track, cid, i, shift(data, window["seek_ms"]))
            group.append(row)
        by_chunk.append(group)
    role = "me" if track == "mic" else "remote"
    result = []
    for index, (prev, curr) in enumerate(zip(chunks, chunks[1:])):
        center = prev["hard_end_ms"]
        lo, hi = curr["seek_ms"], prev["seek_ms"] + prev["clip_duration_ms"]
        groups = by_chunk[index:index + 2]
        kept = [[r for r in group if r.raw_id] for group in groups]
        excluded = [[r for r in group if not r.raw_id and r.start < hi and lo < r.end] for group in groups]
        nearby = [r for r in rows if r.start < hi + 2000 and r.end > lo - 2000]
        retained = keys(" ".join(r.text for r in nearby))
        left_end = max((r.end for r in kept[0]), default=lo)
        right_start = min((r.start for r in kept[1]), default=hi)
        gap = [max(lo, left_end), min(hi, right_start)]
        overlaps = []
        for a in kept[0]:
            for b in kept[1]:
                if a.end <= b.start or a.start >= b.end:
                    continue
                x, y = keys(a.text), keys(b.text)
                for i, j, n in matches(x, y):
                    if n >= 2:
                        overlaps.append({"left": a.raw_id, "right": b.raw_id, "phrase": x[i:i+n]})
        visible = [dict(id=t.get("utterance_id", t.get("id")), role=t["role"], text=t["text"],
                        start=t["start"], end=t["end"], speaker=t.get("speaker_label"))
                   for t in links["turns"] if t.get("start") is not None and t.get("end") is not None
                   and t["start"] * 1000 < hi + 2000 and t["end"] * 1000 > lo - 2000]
        alternatives = signal(*excluded, retained)
        for alt in alternatives:
            alt["visible_roles"] = sorted({t["role"] for t in visible if locations(keys(t["text"]), alt["keys"])})
        candidates = [alt for alt in alternatives if not alt["baseline_matches"] and role not in alt["visible_roles"]]
        candidates.sort(key=lambda c: -len(c["keys"]))
        reason = "no_shared_omission"
        outcome = "insufficient_evidence"
        if overlaps:
            reason, outcome = "accepted_overlap", "duplicate_candidate"
        elif alternatives:
            reason, outcome = "existing_words", "already_covered"
        if candidates:
            reason, outcome = "rejected_by_both_windows", "needs_review"
        result.append({
            "track": track, "boundary_ms": center, "chunks": [prev["index"], curr["index"]],
            "overlap_ms": [lo, hi], "gap_ms": gap, "outcome": outcome, "reason": reason,
            "overlaps": overlaps, "alternatives": alternatives, "candidate": candidates[0] if candidates else None,
            "accepted": [{**r.source(), "text": r.text} for r in nearby],
            "rejected": [{**r.source(), "text": r.text, "reason": "center_outside_hard_window"}
                         for side in excluded for r in side],
            "visible": visible,
        })
    return result


def acoustic(session, tracks, start_ms, end_ms):
    """Activity is a veto, not speaker recognition. Use aligned frames, not ASR segment length."""
    import numpy as np
    import soundfile as sf

    def frames(path):
        with sf.SoundFile(path) as audio:
            rate = audio.samplerate
            if rate % 50 or audio.channels not in (1, 2):
                raise ValueError("unexpected_source_format")
            n = rate // 50
            audio.seek(round(rate * start_ms / 1000))
            samples = audio.read((end_ms - start_ms) // 20 * n, dtype="float32", always_2d=True)
            count = len(samples) // n
            if not count or not np.isfinite(samples).all():
                raise ValueError("invalid_pcm")
            return np.mean(samples[:count * n].reshape(count, -1) ** 2, axis=1)

    levels = {}
    for track in ("mic", "remote"):
        levels[track] = frames(session / "audio" / track / "000001.caf")
        levels[track + "_prepared"] = frames(tracks[track]["path"])
    size = min(map(len, levels.values()))
    if size < 5 or size < (end_ms - start_ms) // 20 - 1:
        return {"error": "truncated_or_short"}
    active = {k: v[:size] > 10 ** (-50 / 10) for k, v in levels.items()}
    active["mic_only"] = active["mic"] & active["mic_prepared"] & ~active["remote"]
    active["both"] = active["mic"] & active["remote"]
    return {"start_ms": start_ms, "end_ms": end_ms, "frame_ms": 20, "frames": size,
            "threshold_dbfs": -50, "active_ms": {k: 20 * int(v.sum()) for k, v in active.items()}}


def witness_terms(answer, shift):
    start, end = answer["start_sample"], answer["end_sample"]
    rows = []
    for pos, entry in enumerate(answer["rows"]):
        if not join.measured_offsets(entry) or entry["offsets"]["to"] * 16 > end - start:
            return []
        rows.append(join.Row(answer["track"], 0, pos, shift(entry, start // 16)))
    return terms(rows)


def radius(candidate):
    # A shorter context limits distant speech when the primary rows already split the phrase.
    return 6000 if any(len({s["row"] for s in candidate[side]}) > 1 for side in ("left", "right")) else 9000


def time_source(candidate):
    for side in ("left", "right"):
        if candidate[side + "_ms"]:
            return side
    return None


def other_role_overlap(event, first, last):
    role = "me" if event["track"] == "mic" else "remote"
    phrase = event["candidate"]["keys"]
    return any(t["role"] != role and t["start"] * 1000 < last and t["end"] * 1000 > first
               and any(m.size >= 2 for m in matches(phrase, keys(t["text"]))) for t in event["visible"])


def inspect_audio(event, session, tracks):
    candidate = event["candidate"]
    start, end = event["overlap_ms"]
    if candidate and (side := time_source(candidate)):
        start, end = candidate[side + "_ms"]
    try:
        # Keep candidate audio distinct from activity anywhere in a long context window.
        event["acoustic"] = acoustic(session, tracks, start, end)
    except (OSError, RuntimeError, ValueError):
        event["acoustic"] = {"error": "acoustic_evidence_missing"}
    if not candidate:
        return False

    def skip(status, reason):
        event.update(outcome=status, reason=reason)
        return False

    if "error" in event["acoustic"]:
        return skip("insufficient_evidence", event["acoustic"]["error"])
    active = event["acoustic"]["active_ms"]
    track = event["track"]
    if track == "mic" and active["remote"] >= 120:
        if "remote" in candidate["visible_roles"]:
            return skip("remote_leak_candidate", "digital_reference_matches")
        if active["mic_only"] < 300 or active["remote"] >= (end - start) * 0.6:
            return skip("conflicting_evidence", "ambiguous_local_ownership")
    if min(active[track], active[track + "_prepared"]) < 120:
        return skip("insufficient_evidence", "source_activity_missing")
    if len(candidate["keys"]) < 3 or len(set(candidate["keys"])) < 3:
        return skip("needs_review", "short_or_repeated")
    if candidate["multiplicity"] != [1, 1]:
        return skip("needs_review", "ambiguous_alignment")
    if not time_source(candidate):
        return skip("needs_review", "no_primary_word_times")
    if other_role_overlap(event, start, end):
        return skip("conflicting_evidence", "cross_role_words")
    if not event["gap_ms"][0] < event["gap_ms"][1]:
        return skip("needs_review", "no_room_between_kept_rows")
    return True


def adjudicate(event, witness, shift):
    """Emit only insertion operations; unsupported times and ambiguous roles remain evidence."""
    def decide(status, reason):
        event.update(outcome=status, reason=reason)

    candidate = event["candidate"]
    event["witness"] = witness
    if "error" in witness:
        return decide("insufficient_evidence", witness["error"])
    if witness.get("track") != event["track"]:
        return decide("insufficient_evidence", "wrong_track")
    sequence = witness_terms(witness, shift)
    phrase = candidate["keys"]
    hits = locations([t.key for t in sequence], phrase)
    if len(hits) != 1:
        return decide("conflicting_evidence", "ambiguous_witness" if hits else "lexical_disagreement")
    start = hits[0]
    found = sequence[start:start + len(phrase)]
    preceding = sequence[max(0, start - 4):start]
    following = sequence[start + len(phrase):start + len(phrase) + 4]
    event["context_only"] = {
        "before": " ".join(t.surface for t in preceding),
        "after": " ".join(t.surface for t in following),
    }
    measured = span(found)
    primary = candidate[time_source(candidate) + "_ms"]
    first, last = primary
    event["proposal"] = {
        "text": " ".join(t.surface for t in found), "interval_ms": primary, "witness_ms": measured,
        "tokens": [t.source() for t in found], "time_source": time_source(candidate),
        "track": event["track"], "speaker": None, "publishable": False,
    }
    role = "me" if event["track"] == "mic" else "remote"
    turns = event["visible"]
    visible = keys(" ".join(t["text"] for t in turns if t["role"] == role))
    if locations(visible, phrase):
        return decide("already_covered", "visible_across_turns")
    if other_role_overlap(event, first, last):
        return decide("conflicting_evidence", "cross_role_words")
    # A distant turn inside the decoder's context is not a transition at the proposed splice.
    voices = {t["speaker"] for t in turns if t["role"] == role and t.get("speaker")
              and t["start"] * 1000 < last + 1000 and t["end"] * 1000 > first - 1000}
    if len(voices) > 1:
        return decide("needs_review", "speaker_transition")
    if any(w in join.PROTECTED or re.search(r"\d", w)
           for w in [*phrase, *(t.key for t in preceding[-2:] + following[:2])]):
        return decide("needs_review", "protected_words")
    if role == "me" and event["acoustic"]["active_ms"]["remote"] >= 120:
        return decide("needs_review", "concurrent_digital_audio")
    if event["overlaps"] or sum(not c["baseline_matches"] for c in event["alternatives"]) > 1:
        return decide("needs_review", "competing_spans")
    if not event["gap_ms"][0] <= first < last <= event["gap_ms"][1]:
        return decide("needs_review", "no_room_between_kept_rows")
    if not measured or not candidate["left_ms"] or not candidate["right_ms"]:
        return decide("needs_review", "unbound_word_time")
    for a, b, w in zip(candidate["left"], candidate["right"], found):
        mids = [sum(a["ms"]) / 2, sum(b["ms"]) / 2, w.word.mid]
        if max(mids) - min(mids) > 750:
            return decide("conflicting_evidence", "shifted_word_times")
    if last - first < len(phrase) * 100 or any(re.search(r"[.!?]", t.surface) for t in found[:-1]):
        return decide("needs_review", "density_or_turn_change")
    kept = keys(" ".join(r["text"] for r in event["accepted"]))
    if any(m.size >= 2 for view in (visible, kept) for m in matches(phrase, view)):
        return decide("needs_review", "partial_visible_repeat")
    # Do not publish a common fragment when the two longer hypotheses disagree at the splice.
    left = keys(" ".join(r["text"] for r in event["accepted"] if r["end_ms"] <= first))
    right = keys(" ".join(r["text"] for r in event["accepted"] if r["start_ms"] >= last))
    if left[-1:] == phrase[:1] or right[:1] == phrase[-1:]:
        return decide("needs_review", "repeated_boundary_word")
    if not ((len(preceding) >= 2 and left[-2:] == [t.key for t in preceding[-2:]]) or
            (len(following) >= 2 and right[:2] == [t.key for t in following[:2]])):
        return decide("needs_review", "no_context_anchor")
    if any(len({s.casefold().rstrip(".,!?:;") for s in (a["surface"], b["surface"], w.surface)}) > 1
           for a, b, w in zip(candidate["left"], candidate["right"], found)):
        return decide("needs_review", "different_written_forms")
    event["insertion"] = {**event["proposal"], "operation": "insert", "role": role}
    return decide("recovered", "two_primary_windows_and_centered_decode")


def assemble_shadow(events, accepted):
    """Keep immutable raw IDs. Never publish or mutate the accepted rows."""
    rows = [{"id": f"raw_{events[0]['track']}_{i:06d}", "start_ms": row["offsets"]["from"],
             "end_ms": row["offsets"]["to"], "text": row["text"]} for i, row in enumerate(accepted, 1)]
    for event in events:
        patch = event.get("insertion")
        if not patch:
            continue
        first, last = patch["interval_ms"]
        if any(first < r["end_ms"] and r["start_ms"] < last for r in rows):
            event.pop("insertion")
            event.update(outcome="conflicting_evidence", reason="timeline_collision")
            continue
        rows.append({"id": f"recovery_{event['track']}_{event['boundary_ms']}", "start_ms": first,
                     "end_ms": last, "text": patch["text"]})
    return sorted(rows, key=lambda row: row["start_ms"])


def recover(session, tracks, links, shift, decoder):
    events = {tr: evidence(tr, src, links, shift) for tr, src in tracks.items()}
    pending = []
    for group in events.values():
        for event in group:
            if inspect_audio(event, session, tracks):
                pending.append(event)
    for event in sorted(pending, key=lambda e: (-len(e["candidate"]["keys"]), e["boundary_ms"], e["track"])):
        tr = event["track"]
        answer = decoder.request(tr, tracks[tr], event["boundary_ms"], radius(event["candidate"]))
        adjudicate(event, answer, shift)
    shadow = {tr: assemble_shadow(group, tracks[tr]["saved"]) for tr, group in events.items() if group}
    return {"events": events, "shadow": shadow}
