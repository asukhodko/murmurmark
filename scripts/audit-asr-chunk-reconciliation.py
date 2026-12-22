#!/usr/bin/env python3
"""Qualify a read-only window join from local archives. Never invoke ASR or publish."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time
import wave

import asr_chunk_reconciliation as join
import authoritative_asr_cache as cache
import bounded_evidence_compute as baseline
import transcript_publication as publication


ROOT = Path(__file__).resolve().parents[1]
SELECTION = Path("derived/transcript-rich/speaker-resolved-default-v1/selection.json")
ASR = Path("derived/transcript-simple/whisper-cpp")
RENDERER = ROOT / "scripts/audit-remote-speaker-coverage-v3.py"
PROTOCOL = ROOT / "docs/project/2026-12-22-asr-chunk-reconciliation.md"
EXPERIMENT = "overlap-aware-asr-chunk-reconciliation-v1"
TRACKS = ("mic", "remote")
CLI = ROOT / ".build/debug/murmurmark"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def local(session, path):
    path = (session / path).resolve()
    require(path.is_relative_to(session), "external_input")
    return path


def reader_pair(session):
    command = [str(CLI), "transcript", str(session), "--path-only"]
    result = subprocess.run(command, cwd=ROOT, timeout=60, capture_output=True, text=True, check=True)
    md = local(session, ROOT / result.stdout.strip())
    require(md.name.startswith("transcript.") and md.suffix == ".md", "not_a_transcript")
    if md.name in ("transcript.read.md", "transcript.rich.shadow.md"):
        companion = md.with_suffix(".json")
    else:
        companion = md.with_name(md.name.replace("transcript.", "clean_dialogue.", 1)).with_suffix(".json")
    return [str(p.relative_to(session)) for p in (md, companion)]


def sources(session, reader):
    """Fingerprint private inputs before scoring, including retained WAVs if available."""
    selection = read(session / SELECTION)
    files = [session / SELECTION, session / "session.json", *(local(session, p) for p in reader)]
    stale = []
    for key in ("selected_dialogue", "selected_transcript", "aggregate_transcript", "rich_transcript"):
        item = selection.get(key)
        if key == "rich_transcript" and not item:
            continue
        path = local(session, item["path"])
        # A subsequently regenerated dialogue is not the historical input of a rich artifact.
        if sha(path) != item["sha256"]:
            require(key in ("selected_dialogue", "aggregate_transcript"), "stale_selection")
            stale.append(key)
        files.append(path)
    files.extend(session / ASR / "resolved" / name for name in ("raw_segments.json", "candidate_utterances.json"))
    for track in TRACKS:
        files.append(session / "audio" / track / "000001.caf")
    for folder in ("raw", "prepared-audio"):
        files.extend(p for p in (session / ASR / folder).rglob("*") if p.is_file())
    return {"name": session.name, "reader": reader, "stale_links": stale,
            "files": {str(p.relative_to(session)): sha(local(session, p)) for p in sorted(set(files))}}


def manifest(root, development, control, *, previous=None):
    require(development and len(control) >= 6, "need_development_and_six_controls")
    implementation = [Path(__file__), Path(join.__file__), Path(cache.__file__), Path(baseline.__file__),
                      baseline.PRODUCER, RENDERER, PROTOCOL, Path(publication.__file__),
                      ROOT / "policies/speaker-preserving-neural-echo-production-v2.json"]
    result = {"schema": "murmurmark.chunk_join_freeze/v1", "policy": join.POLICY,
              "python": sys.version.split()[0], "baseline": cache.RECONCILIATION_POLICY,
              "reader_cli_at_freeze": previous["reader_cli_at_freeze"] if previous else sha(CLI),
              "code": {p.name: sha(p) for p in implementation}, "cases": {}}
    seen = set()
    for prefix, cases in (("D", development), ("H", control)):
        for i, name in enumerate(cases, 1):
            session = local(root, name)
            require(session.parent == root and session.name == name, "invalid_case_name")
            label = f"{prefix}{i}"
            reader = previous["cases"][label]["reader"] if previous else reader_pair(session)
            rec = sources(session, reader)
            files = rec["files"]
            keys = {read(session / "session.json")["session_id"],
                    *(files[f"audio/{track}/000001.caf"] for track in TRACKS)}
            require(len(keys) == 3, "identical_input_tracks")
            require(not (keys & seen), "repeated_session_or_track")
            seen.update(keys)
            result["cases"][label] = rec
    return result


def windows(session, track):
    """Validate identities against the archive. Missing media is not a PCM pass."""
    base = session / ASR / "raw" / track
    report = read(base.parent / "chunks" / track / "chunk_cache_report.json")
    config = read(base.with_suffix(".meta.json"))["config"]
    ok, reason = cache.validate_raw_cache(base, config)
    require(ok, reason)
    prepared = report["source_audio"]
    source = local(session, prepared["path"])
    chunks = report["chunks"]
    require(report["schema"] == "murmurmark.whisper_cpp_chunk_cache_report/v2"
            and report["status"] == "completed" and report["track"] == track
            and 0 < len(chunks) == report["chunks_total"] == report["chunks_completed"]
            and config["source_audio"] == prepared and config["asr_mode"] == "windowed",
            "incomplete_or_mismatched_track")
    if source.exists():
        require(sha(source) == prepared["sha256"] and source.parent == base.parent.parent / "prepared-audio",
                "prepared_audio_changed")
    result = []
    pcm_checked = 0
    prev_end = 0
    for i, chunk in enumerate(chunks, 1):
        path = local(session, chunk["json"])
        require(path.parent == base.parent / "chunks" / track and path.suffix == ".json"
                and path.with_suffix(".meta.json") == local(session, chunk["meta"])
                and path.with_suffix(".wav") == local(session, chunk["wav"]), "chunk_path_mismatch")
        meta = read(path.with_suffix(".meta.json"))
        identity = meta["identity"]
        win = identity["window"]
        require(meta["schema"] == cache.CACHE_ENTRY_SCHEMA and meta["completed"] is True
                and identity["schema"] == cache.IDENTITY_SCHEMA and identity["track"] == track
                and identity["role"] == ("Me" if track == "mic" else "Colleagues")
                and identity["engine"] == {"name": "whisper.cpp", **config["engine_identity"]}
                and identity["decode"] == config["decode_contract"] and identity["audio_prep"] == config["audio_prep"]
                and meta["identity_sha256"] == chunk["identity_sha256"] == cache.content_sha256(identity)
                and meta["output"]["json"] == cache.output_fingerprint(path)
                and meta["provenance"]["source"]["prepared_audio"] == prepared,
                "chunk_identity_mismatch")
        rate = win["sample_rate"]
        pcm_identity = identity["pcm"]
        require(rate == pcm_identity["sample_rate"] == 16000 and pcm_identity["channels"] == 1
                and pcm_identity["sample_width_bytes"] == 2 and pcm_identity["encoding"] == "pcm_s16le"
                and win["reconciliation"] == cache.RECONCILIATION_POLICY and win["index"] == chunk["index"] == i
                and win["hard_start_sample"] == prev_end < win["hard_end_sample"]
                and win["hard_start_sample"] == chunk["hard_start_sample"]
                and win["hard_end_sample"] == chunk["hard_end_sample"]
                and 0 <= win["clip_start_sample"] <= prev_end < win["hard_end_sample"] <= win["clip_end_sample"]
                and win["hard_start_sample"] - win["clip_start_sample"] == win["overlap_before_sample"]
                and win["clip_end_sample"] - win["hard_end_sample"] == win["overlap_after_sample"]
                and win["clip_start_sample"] == chunk["seek_sample"]
                and win["clip_end_sample"] == chunk["clip_end_sample"]
                and win["clip_end_sample"] - win["clip_start_sample"] == identity["pcm"]["frames"]
                and all(round(win[k + "_sample"] * 1000 / rate) == chunk[k + "_ms"]
                        for k in ("hard_start", "hard_end"))
                and round(win["clip_start_sample"] * 1000 / rate) == chunk["seek_ms"]
                and round(win["clip_end_sample"] * 1000 / rate) == chunk["clip_duration_ms"] + chunk["seek_ms"],
                "window_bounds_mismatch")
        prev_end = win["hard_end_sample"]
        wav = path.with_suffix(".wav")
        if source.exists():
            with wave.open(str(source), "rb") as f:
                require(f.getframerate() == rate == 16000 and f.getsampwidth() == 2 and f.getnchannels() == 1,
                        "unexpected_wave_format")
                f.setpos(win["clip_start_sample"])
                count = identity["pcm"]["frames"]
                pcm = f.readframes(count)
            require(len(pcm) == count * 2 and hashlib.sha256(pcm).hexdigest() == identity["pcm"]["sha256"],
                    "prepared_slice_changed")
            pcm_checked += 1
        if wav.exists():
            require(cache.pcm_fingerprint(wav) == identity["pcm"], "chunk_pcm_changed")
        rows = read(path)["transcription"]
        require(isinstance(rows, list) and all(
            isinstance(r, dict) and isinstance(r.get("text"), str) and isinstance(r.get("offsets"), dict)
            and all(type(r["offsets"].get(k)) is int for k in ("from", "to")) for r in rows),
            "malformed_chunk_rows")
        result.append({**chunk, "rows": rows})
    require(chunks[-1]["hard_end_ms"] == report["limited_duration_ms"], "track_duration_mismatch")
    return result, pcm_checked


def checked_reader(session, rec):
    """Match the actual command output by ordered turn, not by a global substring search."""
    markdown, companion = [local(session, path) for path in rec["reader"]]
    data = read(companion)
    md = markdown.read_text(encoding="utf-8")
    rows = data["utterances"]
    if markdown.name == "transcript.rich.shadow.md":
        require(md == render_rich(data), "rich_reader_mismatch")
    else:
        turns = data.get("display_turns", rows)
        blocks = md.split("\n## ")[1:]
        require(len(blocks) >= len(turns), "incomplete_reader")
        for turn, block in zip(turns, blocks):
            if "display_turns" in data:
                heading = publication.render_body([turn])[0][3:].split(" [")[0]
            else:
                start = int(turn["start"])
                clock = time.strftime("%H:%M:%S" if start >= 3600 else "%M:%S", time.gmtime(start))
                heading = f'{clock} {turn["speaker_label"]}'
            title, body = block.split("\n", 1)
            require(title.split(" [")[0] == heading and body.strip().split("\n\n")[0] == turn["text"].strip(),
                    "reader_turn_mismatch")
    return rows, data.get("display_turns", [])


def render_rich(data):
    renderer = runpy.run_path(str(RENDERER))["transcript_markdown"]
    return renderer(data["utterances"], data["selected_profile"])


def reader_links(session, rec):
    rows, turns = checked_reader(session, rec)
    selection = read(session / SELECTION)
    historical = []
    if selection.get("rich_transcript"):
        rich = read(local(session, selection["rich_transcript"]["path"]))
        require(render_rich(rich) == local(session, selection["selected_transcript"]["path"]).read_text(),
                "historical_render_mismatch")
        historical = rich["utterances"]

    folder = session / ASR / "resolved"
    segments = {r["id"]: r for r in read(folder / "raw_segments.json")["segments"]}
    by_raw = defaultdict(list)
    candidates = read(folder / "candidate_utterances.json")["candidates"]
    for c in candidates:
        for raw in c["source_segments"]:
            by_raw[raw].append(c)
    displayed = defaultdict(list)
    for t in turns:
        displayed[t["utterance_id"]].append(t)
    mixed = set()
    for u in rows + historical:
        ids = {u["source_candidate_id"], *(u["quality"].get("text_source_candidate_ids") or [])}
        for uid in ids:
            if (u["quality"].get("overlap") or len(u.get("speaker_turns") or []) > 1
                    or len(ids) > 1 or len(displayed[u["id"]]) > 1):
                mixed.add(uid)

    def index(utterances):
        result = defaultdict(list)
        for u in utterances:
            result[u["source_candidate_id"]].append(u)
        return result

    veto = {rid for c in candidates if c["id"] in mixed for rid in c["source_segments"]}
    return {"segments": segments, "raw": by_raw, "reader": index(rows), "historical": index(historical),
            "displayed": displayed, "mixed": veto, "turns": turns or rows}


def project(event, before, after, links, view):
    """Counterfactual only: require the very same adjacent spans in one verified displayed turn."""
    segments, by_raw = links["segments"], links["raw"]
    ids = [event[k]["raw_id"] for k in ("left", "right")]
    for rid in ids:
        s = segments.get(rid)
        r = before[rid]
        if (not s or s["source_track"] != r["track"] or s["text"] != r["text"].strip()
                or round(s["start"] * 1000) != r["start_ms"] or round(s["end"] * 1000) != r["end_ms"]):
            return {"status": "segment_absent_or_changed"}
    if any(len(by_raw[rid]) != 1 for rid in ids):
        return {"status": "ambiguous_candidate"}
    c = by_raw[ids[0]][0]
    pos = c["source_segments"].index(ids[0])
    original = " ".join(before[k]["text"].strip() for k in ids)
    if (c["source_track"] != event["track"] or c["source_segments"][pos:pos+2] != ids
            or c["text_raw"].count(original) != 1):
        return {"status": "split_or_changed_candidate"}
    result = {"candidate_id": c["id"]}
    found = links[view][c["id"]]
    if len(found) != 1:
        return {**result, "status": "no_unique_utterance"}
    u = found[0]
    result.update(utterance_id=u["id"], role=u["role"], interval=[u["start"], u["end"]])
    current = links["displayed"][u["id"]] if view == "reader" else None
    turns = current or u.get("speaker_turns") or [u]
    if (u["source_track"] != event["track"] or u["role"] != ("me" if event["track"] == "mic" else "remote")
            or len(turns) != 1 or u["quality"].get("overlap")
            or u.get("source_start") is None or u.get("source_end") is None
            or not u["source_start"] < before[ids[0]]["end_ms"] / 1000
            or not u["source_end"] > before[ids[1]]["start_ms"] / 1000):
        return {**result, "status": "role_time_or_turn_conflict"}
    text = turns[0]["text"].strip()
    if "patch" in event:
        replacement = " ".join(after[k]["text"].strip() for k in ids if after[k]["text"].strip())
    else:
        replacement = event["alternative"]["text"].strip()
    result["speaker_label"] = turns[0]["speaker_label"]
    if text.count(original) != 1:
        single = text.count(replacement) == 1 and original not in text and "patch" in event
        return {**result, "status": "single_copy_already_visible" if single else "not_verbatim"}
    return {**result, "status": "visible_pair", "before": text,
            "preview_only": text.replace(original, replacement, 1)}


def observations(turns, event, before, after):
    """Weaker than ID linkage: count copies near the seam even if the lineage was lost."""
    route = "me" if event["track"] == "mic" else "remote"
    boundary = event["boundary_ms"] / 1000
    pair = [event[k]["raw_id"] for k in ("left", "right")]
    forms = [" ".join(d[k]["text"].strip() for k in pair if d[k]["text"].strip()) for d in (before, after)]
    nearby = [t["text"] for t in turns if t["role"] == route and t["start"] is not None
              and t["end"] is not None and t["start"] < boundary + 5 and t["end"] > boundary - 5]
    return [sum(text.count(form) for text in nearby) for form in forms]


def score_track(session, track, links, shift_row):
    chunks, pcm_count = windows(session, track)
    started = time.monotonic()
    rows, events = join.assemble(chunks, track, shift_row, links["mixed"])
    original, candidate = join.materialize(rows, events)
    elapsed = time.monotonic() - started
    saved = read(session / ASR / "raw" / (track + ".json"))["transcription"]
    require(cache.canonical_json_bytes([r.data for r in rows]) == cache.canonical_json_bytes(saved),
            "baseline_mismatch")
    before = {r["raw_id"]: r for r in original}
    after = {r["raw_id"]: r for r in candidate}
    for e in events:
        if "excluded" in e:
            for src in e["excluded"]:
                src["text"] = chunks[src["chunk"]-1]["rows"][src["index"]]["text"]
        if "patch" not in e and "alternative" not in e:
            continue
        for view in ("reader", "historical"):
            e[view] = project(e, before, after, links, view)
        if "patch" in e:
            e["nearby_form_counts"] = observations(links["turns"], e, before, after)
    stats = Counter(windows=len(chunks), seams=len(events), pcm_checked=pcm_count,
                    duration_ms=chunks[-1]["hard_end_ms"], baseline_rows=len(rows),
                    baseline_words=sum(len(r.text.split()) for r in rows),
                    candidate_words=sum(len(r["text"].split()) for r in candidate),
                    changed_rows=sum(b != a for b, a in zip(original, candidate)),
                    intersections=sum("overlap_ms" in e for e in events),
                    timed_gaps=sum(bool(e.get("evidence")) for e in events))
    stats.update("reason:" + e["reason"] for e in events)
    stats.update("reader:" + e["reader"]["status"] for e in events if "patch" in e)
    stats.update("conflict_reader:" + e["reader"]["status"] for e in events if "alternative" in e)
    stats["duplicate_words"] = sum(e["patch"]["words"] for e in events if "patch" in e)
    require(stats["baseline_words"] - stats["candidate_words"] == stats["duplicate_words"]
            and stats["changed_rows"] == stats["reason:aligned_duplicate"]
            and len(events) == len(chunks) - 1, "word_or_seam_accounting")
    return {"track": track, "stats": dict(stats), "events": events,
            "baseline": original, "candidate": candidate}, elapsed


def preview(label, report):
    lines = [f"# {label} / {report['track']} / research only", ""]
    before = {r["raw_id"]: r["text"].strip() for r in report["baseline"]}
    after = {r["raw_id"]: r["text"].strip() for r in report["candidate"]}
    for e in report["events"]:
        if not any(k in e for k in ("patch", "alternative", "excluded")):
            continue
        seconds = e["boundary_ms"] / 1000
        lines += [f"## {seconds:g}s / {e['reason']} / {e['chunks']}", ""]
        if "excluded" in e:
            lines += [f"Gap (ms): {e['gap_ms']} / {e['support']}. No insertion.", ""]
            lines.extend(f"- {s['chunk']}:{s['index']}: {s['text']}" for s in e["excluded"])
        else:
            ids = [e[k]["raw_id"] for k in ("left", "right")]
            lines += [f"- {rid}: {before[rid]}" for rid in ids]
            if "patch" in e:
                lines.append("Shadow: " + " ".join(after[k] for k in ids if after[k]))
            else:
                lines.append("Unchanged. Alternative for listening only: " + e["alternative"]["text"])
            for view in ("reader", "historical"):
                result = e[view]
                lines += ["", f"{view}: {result['status']}"]
                if "before" in result:
                    lines += ["", result["before"], "", "Preview only: " + result["preview_only"]]
        lines.append("")
    return "\n".join(lines).encode()


def summarize(freeze, scores):
    groups = {}
    for prefix in ("D", "H"):
        cases = [label for label in scores if label.startswith(prefix)]
        totals = Counter()
        for label in cases:
            for stats in scores[label].values():
                totals.update(stats)
        groups[prefix] = {"sessions": len(cases), **totals}
    require(groups["H"]["sessions"] >= 6 and groups["H"]["seams"] >= 300, "insufficient_controls")
    blockers = ["no_independent_listening_labels_for_changes", "production_rollback_not_qualified"]
    if groups["H"].get("reader:visible_pair", 0) < 10:
        blockers.append("fewer_than_ten_visible_pairs")
    return {"schema": "murmurmark.chunk_join_report/v1", "baseline": freeze["baseline"], "policy": join.POLICY,
            "freeze_sha256": cache.content_sha256(freeze), "decision": "DO_NOT_PROMOTE",
            "blockers": blockers, "groups": groups, "cases": scores}


def check_inputs(root, freeze):
    def names(group):
        labels = (key for key in freeze["cases"] if key.startswith(group))
        return [freeze["cases"][key]["name"] for key in sorted(labels, key=lambda x: int(x[1:]))]

    refreshed = manifest(root, names("D"), names("H"), previous=freeze)
    require(refreshed == freeze, "inputs_or_code_changed")


def output(path, data, replay):
    require(not path.is_symlink(), "symlink_output")
    if replay or path.exists():
        require(path.read_bytes() == data, "replay_mismatch")
    else:
        cache.atomic_write_bytes(path, data)


def evaluate(root, folder, freeze, replay):
    require(replay or not (folder.parent / "summary.json").exists(), "already_evaluated_use_replay")
    check_inputs(root, freeze)
    producer = baseline.load_producer(protect_words=False)
    scores, timing = {}, {}
    for label, rec in freeze["cases"].items():
        session = local(root, rec["name"])
        links = reader_links(session, rec)
        scores[label], timing[label] = {}, {}
        for track in TRACKS:
            result, elapsed = score_track(session, track, links, producer.shift_transcription_row)
            scores[label][track] = result["stats"]
            timing[label][track] = elapsed
            output(folder / f"{label}.{track}.json", cache.canonical_json_bytes(result), replay)
            output(folder / f"{label}.{track}.md", preview(label, result), replay)
    summary = summarize(freeze, scores)
    check_inputs(root, freeze)
    if not replay and not (folder / "join_seconds.json").exists():
        output(folder / "join_seconds.json", cache.canonical_json_bytes(timing), False)
    output(folder.parent / "summary.json", cache.canonical_json_bytes(summary), replay)
    print(json.dumps({"action": "replay" if replay else "evaluate", "join_seconds": sum(
        sum(times.values()) for times in timing.values()), "groups": summary["groups"],
        "decision": summary["decision"], "report_sha256": cache.content_sha256(summary)}, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("freeze", "evaluate", "replay"))
    parser.add_argument("--development", nargs="+")
    parser.add_argument("--control", nargs="+")
    parser.add_argument("--sessions-root", type=Path, default=ROOT / "sessions")
    args = parser.parse_args()
    root = args.sessions_root.resolve()
    folder = root / "_reports" / EXPERIMENT / "private"
    os.umask(0o077)
    require(folder.resolve() == folder, "symlink_report_folder")
    path = folder / "freeze.json"
    if args.action == "freeze":
        require(not path.exists(), "freeze_exists")
        freeze = manifest(root, args.development or [], args.control or [])
        output(path, cache.canonical_json_bytes(freeze), False)
        print(json.dumps({"freeze_sha256": cache.content_sha256(freeze), "sessions": len(freeze["cases"])}))
    else:
        require(not args.development and not args.control and not path.is_symlink(), "use_frozen_cohort")
        evaluate(root, folder, read(path), args.action == "replay")


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError, wave.Error, EOFError) as exc:
        # Keep private file names out of the public status.
        reason = str(exc) if type(exc) is ValueError and str(exc).isidentifier() else type(exc).__name__
        print("chunk_join: blocked:", reason, file=sys.stderr)
        raise SystemExit(2) from None
