"""Read-only, same-track alternative to joining Whisper windows by row centre alone."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
import re
from statistics import median


POLICY = "overlap_aware_shadow_v1"
MAX_WORDS = 128
MAX_TOKENS = 512
MAX_CHARS = 4096
CONTROL = re.compile(r"\[_(?:BEG_|TT_\d+)\]")
LEXICAL = re.compile(r"\w+", re.UNICODE)
PROTECTED = {"не", "ни", "нет", "без", "ничего", "никто", "никогда", "нельзя",
             "no", "not", "never", "ноль", "один", "два", "три", "четыре", "пять",
             "шесть", "семь", "восемь", "девять", "десять"}


@dataclass(frozen=True)
class Row:
    track: str
    chunk: int
    index: int  # zero-based inside the chunk
    data: dict  # shifted by the production producer
    raw_id: str = ""

    @property
    def text(self) -> str:
        return self.data["text"]

    @property
    def start(self) -> int:
        return self.data["offsets"]["from"]

    @property
    def end(self) -> int:
        return self.data["offsets"]["to"]

    def source(self) -> dict:
        return {"track": self.track, "chunk": self.chunk, "index": self.index,
                "raw_id": self.raw_id, "start_ms": self.start, "end_ms": self.end}


@dataclass(frozen=True)
class Word:
    surface: str
    char: int
    first: int
    last: int
    start: int
    end: int

    @property
    def key(self) -> str:
        # Keep punctuation in surface. This looser key is for review leads only.
        return " ".join(LEXICAL.findall(self.surface.casefold()))

    @property
    def mid(self) -> float:
        return (self.start + self.end) / 2


def measured_offsets(node: dict) -> bool:
    offsets = node.get("offsets")
    return (isinstance(offsets, dict) and type(offsets.get("from")) is int
            and type(offsets.get("to")) is int and 0 <= offsets["from"] <= offsets["to"])


def timed_words(row: Row) -> list[Word]:
    """Bind whitespace words to whole original subword tokens, never interpolate."""
    tokens = row.data.get("tokens")
    if not isinstance(tokens, list) or not tokens or len(tokens) > MAX_TOKENS or len(row.text) > MAX_CHARS:
        return []
    parts = []
    pos = 0
    text = ""
    for i, t in enumerate(tokens):
        if not isinstance(t, dict) or not isinstance(t.get("text"), str):
            return []
        piece = t["text"]
        if not piece or CONTROL.fullmatch(piece):
            continue
        if len(text) + len(piece) > MAX_CHARS:
            return []
        if not measured_offsets(t):
            return []
        a, b = t["offsets"]["from"], t["offsets"]["to"]
        if not row.start <= a <= b <= row.end or (parts and a < parts[-1][-1]):
            return []
        text += piece
        parts.append((pos, len(text), i, a, b))
        pos = len(text)
    if text != row.text:
        return []
    result = []
    cursor = 0
    for m in re.finditer(r"\S+", text):
        while cursor < len(parts) and parts[cursor][1] <= m.start():
            cursor += 1
        first = parts[cursor]
        while parts[cursor][1] < m.end():
            cursor += 1
        last = parts[cursor]
        if (result and first[2] <= result[-1].last) or len(result) >= MAX_WORDS:
            return []
        result.append(Word(m[0], m.start(), first[2], last[2], first[3], last[4]))
    return result


def shared_words(left: list[Word], right: list[Word]) -> int:
    """Only whole, identical lexical units may be removed; ignore initial case."""
    for k in range(min(len(left), len(right)), 0, -1):
        if all(a.surface.casefold() == b.surface.casefold() for a, b in zip(left[-k:], right[:k])):
            return k
    return 0


def review_splice(left: Row, right: Row, a: list[Word], b: list[Word]) -> dict | None:
    """Show an alternative at a shared anchor. It never becomes an automatic edit."""
    keys, other = [w.key for w in a], [w.key for w in b]
    aligned = SequenceMatcher(None, keys, other, autojunk=False).get_matching_blocks()
    pairs = [(i + n, j + n) for i, j, count in aligned for n in range(count) if keys[i + n]]
    if len(pairs) < 4 or len(pairs) < 0.6 * min(len(a), len(b)):
        return None
    anchors = [(i, j) for i, j in pairs
               if len(keys[i]) >= 3 and keys.count(keys[i]) == other.count(keys[i]) == 1
               and min(a[i].end, b[j].end) > max(a[i].start, b[j].start)]
    if not anchors:
        return None
    center = (max(left.start, right.start) + min(left.end, right.end)) / 2
    i, j = min(anchors, key=lambda p: abs(a[p[0]].mid - center) + abs(b[p[1]].mid - center))
    lhs = left.text[:a[i].char + len(a[i].surface)]
    rhs = right.text[b[j].char + len(b[j].surface):]
    return {"text": lhs + rhs, "shared_words": len(pairs), "left_end_token": a[i].last,
            "right_end_token": b[j].last, "review_only": True}


def reconcile(left: Row, right: Row, common: tuple[int, int], *, mixed: bool = False) -> dict:
    """Propose at most one exact edit at one boundary. Retain the source on doubt."""
    if left.track not in ("mic", "remote") or left.track != right.track or left.chunk + 1 != right.chunk:
        return {"reason": "unrelated_windows"}
    if not left.raw_id or not right.raw_id or left.raw_id == right.raw_id:
        return {"reason": "invalid_source_ids"}
    if mixed:
        return {"reason": "mixed_speech"}
    lo = max(common[0], left.start, right.start)
    hi = min(common[1], left.end, right.end)
    if hi <= lo:
        return {"reason": "no_time_overlap"}
    if len(left.text) > MAX_CHARS or len(right.text) > MAX_CHARS:
        return {"reason": "oversize"}
    a, b = timed_words(left), timed_words(right)
    if not a or not b:
        return {"reason": "unbound_tokens"}
    k = shared_words(a, b)
    if k < 4:
        alternative = review_splice(left, right, a, b)
        if alternative:
            return {"reason": "conflicting_versions", "alternative": alternative}
        return {"reason": "short_match" if k else "no_exact_alignment"}

    lhs, rhs = a[-k:], b[:k]
    keys = [w.key for w in lhs]
    if (not all(keys) or len(set(keys)) < 3 or sum(len(s) >= 3 for s in set(keys)) < 2
            or any(re.search(r"\d", s) or PROTECTED.intersection(s.split()) for s in keys)):
        return {"reason": "protected_or_repetitive"}
    if any(not common[0] <= w.start < w.end <= common[1] for w in lhs + rhs):
        return {"reason": "weak_word_bounds"}
    deltas = [abs(x.mid - y.mid) for x, y in zip(lhs, rhs)]
    anchors = sum(min(x.end, y.end) > max(x.start, y.start) for x, y in zip(lhs, rhs))
    if max(deltas) > 500 or median(deltas) > 200 or anchors * 2 < k:
        return {"reason": "weak_alignment"}
    if min(lhs[-1].end, rhs[-1].end) - max(lhs[0].start, rhs[0].start) < 600:
        return {"reason": "short_span"}
    # A second occurrence or competing context here could be a genuine repeat.
    if (any(w.mid >= rhs[0].mid for w in a[:-k]) or any(w.mid <= lhs[-1].mid for w in b[k:])
            or len(set(zip(keys, keys[1:], keys[2:]))) != k - 2
            or (len(a) >= k * 2 and [w.key for w in a[-2*k:-k]] == keys)
            or (len(b) >= k * 2 and [w.key for w in b[k:2*k]] == keys)):
        return {"reason": "ambiguous_context"}

    # Keep one full surface, including its punctuation. Never fabricate a token timestamp.
    if k == len(b) or (k < len(a) and b[k].start >= lhs[-1].end and b[k].end > b[k].start):
        target, kept, removed = right, left, rhs
        replacement = right.text[b[k].char:] if len(b) > k else ""
        bounds = [b[k].start, right.end] if replacement else None
    elif k == len(a) or (a[-k-1].end <= rhs[0].start and a[-k-1].end > a[-k-1].start):
        target, kept, removed = left, right, lhs
        replacement = left.text[:lhs[0].char].rstrip()
        bounds = [left.start, a[-k-1].end] if replacement else None
    else:
        return {"reason": "unsafe_cut"}
    return {
        "reason": "aligned_duplicate",
        "patch": {"raw_id": target.raw_id, "retained_in": kept.raw_id,
                  "text": replacement, "words": k,
                  "retained_bounds_ms": bounds,
                  "removed_token_range": [removed[0].first, removed[-1].last],
                  "aligned_tokens": [[x.first, x.last, y.first, y.last] for x, y in zip(lhs, rhs)],
                  "median_shift_ms": median(deltas), "max_shift_ms": max(deltas)},
    }


def gap_signal(left: list[Row], right: list[Row], boundary: int, gap: tuple[int, int]) -> list[Row]:
    """Two rows can each have their centre on the other side and both disappear."""
    start, end = gap
    if not start < boundary < end:
        return []

    def excluded(rows, after):
        for row in rows:
            if ((row.start + row.end >= 2 * boundary) == after
                    and min(row.end, end) - max(row.start, start) >= 200 and row.text.strip()):
                yield row

    a = max(excluded(left, True), key=lambda r: min(r.end, end) - max(r.start, start), default=None)
    b = max(excluded(right, False), key=lambda r: min(r.end, end) - max(r.start, start), default=None)
    if a and b and min(a.end, b.end, end) > max(a.start, b.start, start):
        return [a, b]
    return []


def gap_evidence(a: Row, b: Row, gap: tuple[int, int]) -> list[dict]:
    """Localize corroborating words inside a gap. Never use them as a patch."""
    def inside(row):
        return [w for w in timed_words(row) if w.key and w.end > w.start and gap[0] <= w.mid < gap[1]]

    left, right = inside(a), inside(b)
    blocks = SequenceMatcher(None, [w.key for w in left], [w.key for w in right], autojunk=False)
    matches = []
    for i, j, count in blocks.get_matching_blocks():
        if count < 3:
            continue
        x, y = left[i:i+count], right[j:j+count]
        if len(set(w.key for w in x)) < 3 or max(abs(l.mid-r.mid) for l, r in zip(x, y)) > 750:
            continue
        matches.append({"words": [w.key for w in x],
                        "left_tokens": [x[0].first, x[-1].last],
                        "right_tokens": [y[0].first, y[-1].last]})
    return matches


def assemble(windows: list[dict], track: str, shift_row, mixed_ids: set[str]) -> tuple[list[Row], list[dict]]:
    """Recreate baseline IDs before deriving non-destructive patches. Work per seam is bounded."""
    accepted = []
    by_chunk = {}
    original = {}
    invalid = set()
    for chunk in windows:
        idx = chunk["index"]
        original[idx] = []
        by_chunk[idx] = []
        for pos, entry in enumerate(chunk["rows"]):
            # The producer coerces absent offsets to zero. Do not treat those as measured times.
            tokens = entry.get("tokens")
            if (not measured_offsets(entry) or entry["offsets"]["to"] > chunk["clip_duration_ms"]
                    or not isinstance(tokens, list)
                    or any(not isinstance(t, dict) or not (CONTROL.fullmatch(str(t.get("text"))) or measured_offsets(t))
                           for t in tokens)):
                invalid.add((idx, pos))
            row = Row(track, idx, pos, shift_row(entry, chunk["seek_ms"]))
            original[idx].append(row)
            center = (row.start + row.end) / 2
            if chunk["hard_start_ms"] <= center < chunk["hard_end_ms"]:
                accepted.append(row)
    accepted.sort(key=lambda r: (r.start, r.end))
    for pos, row in enumerate(accepted):
        named = Row(track, row.chunk, row.index, row.data, f"raw_{track}_{pos + 1:06d}")
        accepted[pos] = named
        by_chunk[row.chunk].append((pos, named))

    events = []
    uses = {}
    for prev, curr in zip(windows, windows[1:]):
        i, j = prev["index"], curr["index"]
        boundary = prev["hard_end_ms"]
        event = {"track": track, "boundary_ms": boundary, "chunks": [i, j]}
        events.append(event)
        if i + 1 != j or curr["hard_start_ms"] != boundary:
            event["reason"] = "nonadjacent"
            continue
        lo, hi = curr["seek_ms"], prev["seek_ms"] + prev["clip_duration_ms"]
        lhs, rhs = by_chunk[i], by_chunk[j]
        last_end = max((r.end for _, r in lhs), default=lo)
        first_start = rhs[0][1].start if rhs else hi
        gap = (max(lo, last_end), min(hi, first_start))
        signal = gap_signal(original[i], original[j], boundary, gap)
        if signal:
            evidence = [] if any((r.chunk, r.index) in invalid for r in signal) else gap_evidence(*signal, gap)
            event.update(reason="possible_omission", excluded=[r.source() for r in signal],
                         gap_ms=list(gap), evidence=evidence,
                         support="timed_words" if evidence else "excluded_intervals_only")
            continue
        if not lhs or not rhs:
            event["reason"] = "empty_side"
            continue
        lp, left = lhs[-1]
        rp, right = rhs[0]
        if first_start >= last_end or hi <= lo:
            event["reason"] = "no_time_overlap"
            continue
        event.update(left=left.source(), right=right.source())
        if len(lhs) * len(rhs) > 65536:
            event["reason"] = "oversize"
            continue
        overlap = max((min(a.end, b.end, hi) - max(a.start, b.start, lo)
                       for _, a in lhs if a.end > first_start for _, b in rhs if b.start < last_end),
                      default=0)
        if overlap <= 0:
            event["reason"] = "no_time_overlap"
            continue
        event["overlap_ms"] = overlap
        if (rp != lp + 1 or any(r.end > first_start for _, r in lhs[:-1])
                or (len(rhs) > 1 and rhs[1][1].start < last_end)):
            event["reason"] = "multiple_intersections"
            continue
        if (i, left.index) in invalid or (j, right.index) in invalid:
            event["reason"] = "unbound_tokens"
            continue
        event.update(reconcile(left, right, (lo, hi),
                               mixed=left.raw_id in mixed_ids or right.raw_id in mixed_ids))
        if "patch" in event:
            patch = event["patch"]
            bounds = patch["retained_bounds_ms"]
            if (bounds and patch["raw_id"] == right.raw_id and rp + 1 < len(accepted)
                    and bounds[0] > accepted[rp + 1].start):
                event.pop("patch")
                event["reason"] = "would_reorder"
                continue
            for row in (left, right):
                uses.setdefault(row.raw_id, []).append(event)
    for edits in uses.values():
        if len(edits) > 1:
            for event in edits:
                event.pop("patch", None)
                event["reason"] = "competing_seams"
    return accepted, events


def materialize(rows: list[Row], events: list[dict]) -> tuple[list[dict], list[dict]]:
    """Keep a tombstone for a wholly consumed row. Never renumber downstream evidence."""
    indices = {r.raw_id: i for i, r in enumerate(rows)}
    if len(indices) != len(rows):
        raise ValueError("duplicate_source_id")
    original = [{**r.source(), "text": r.text} for r in rows]
    candidate = list(original)
    changed = set()
    for e in events:
        patch = e.get("patch")
        if not patch:
            continue
        i = indices[e["left"]["raw_id"]]
        j = indices[e["right"]["raw_id"]]
        if (j != i + 1 or changed.intersection((i, j)) or rows[i].track != rows[j].track
                or rows[i].source() != e["left"] or rows[j].source() != e["right"]):
            raise ValueError("invalid_edit_pair")
        changed.update((i, j))
        target = indices[patch["raw_id"]]
        other = indices[patch["retained_in"]]
        k = patch["words"]
        a, b = rows[i].text.split(), rows[j].text.split()
        if ({target, other} != {i, j} or not 4 <= k <= min(len(a), len(b))
                or [x.casefold() for x in a[-k:]] != [x.casefold() for x in b[:k]]
                or patch["text"].split() != (a[:-k] if target == i else b[k:])):
            raise ValueError("nonduplicated_word_change")
        start, end = patch["retained_bounds_ms"] or (None, None)
        if patch["text"] and not rows[target].start <= start < end <= rows[target].end:
            raise ValueError("unsupported_cut")
        candidate[target] = {**original[target], "text": patch["text"], "start_ms": start, "end_ms": end,
                             "duplicate_in": patch["retained_in"]}
    starts = [r["start_ms"] for r in candidate if r["start_ms"] is not None]
    if starts != sorted(starts):
        raise ValueError("changed_chronology")
    return original, candidate
