#!/usr/bin/env python3
"""Read-only archival experiment; output is private and cannot be selected by meeting."""

from __future__ import annotations

import argparse
from collections import Counter
import fcntl
import json
import os
from pathlib import Path
import shutil
import sys
import time

import authoritative_asr_cache as cache
import boundary_asr_corpus as corpus
from boundary_asr_corpus import local, read, require, sha, write_once
from boundary_asr_decode import POLICY, Witness
import boundary_asr_recovery as recovery
import micro_asr_cache
import murmurmark_resource_policy as resources


def seal(inputs, binary, model, policy):
    folder = Path(__file__).parent
    dependencies = [
        "audit-boundary-centered-asr.py", "boundary_asr_corpus.py", "boundary_asr_recovery.py",
        "boundary_asr_decode.py", "audit-asr-chunk-reconciliation.py", "asr_chunk_reconciliation.py",
        "authoritative_asr_cache.py", "bounded_evidence_compute.py", "transcribe-simple-whispercpp.py",
        "micro_asr_cache.py", "murmurmark_deadline.py", "murmurmark_resource_policy.py",
        "transcript_publication.py",
    ]
    engine = micro_asr_cache.decode_config(
        [str(binary), "--model", str(model), "--file", "-", "--output-file", "-"], {})
    return {"schema": "murmurmark.boundary_seal/v1", "policy": POLICY, "inputs": sha(inputs),
            "baseline": cache.RECONCILIATION_POLICY, "engine": engine, "python": sys.version,
            "resources": vars(policy), "code": {n: sha(folder / n) for n in dependencies}}


def summarize(events):
    all_events = [e for group in events.values() for e in group]
    insertions = [e["insertion"] for e in all_events if "insertion" in e]
    return {"boundaries": len(all_events),
            "leads": sum(e["candidate"] is not None for e in all_events),
            "outcomes": dict(Counter(e["outcome"] for e in all_events)),
            "reasons": dict(Counter(e["reason"] for e in all_events)),
            "proposed": len(insertions),
            "proposed_ms": sum(p["interval_ms"][1] - p["interval_ms"][0] for p in insertions),
            "proposed_words": sum(len(recovery.keys(p["text"])) for p in insertions)}


def sample(label, events):
    """Cover every edit, sensitive conflicts and unflagged controls without exposing text."""
    slots = []
    for track, group in events.items():
        def key(e):
            return cache.content_sha256([POLICY, label, track, e["boundary_ms"]])

        selected = {key(e) for e in group if e.get("proposal") or e.get("candidate")}
        for flagged in (False, True):
            others = [e for e in group if not e["candidate"] and bool(e["overlaps"]) == flagged]
            selected.update(key(e) for e in sorted(others, key=key)[:2])
        for e in group:
            if key(e) in selected:
                slots.append({"id": key(e)[:20], "case": label, "track": track,
                              "boundary_ms": e["boundary_ms"]})
    return slots


def preview(result):
    lines = ["# Private recovery diagnostics", "", "Not a published transcript. No speaker assigned.", ""]
    for group in result["events"].values():
        for e in group:
            if not e["candidate"] and not e["overlaps"]:
                continue
            minutes, seconds = divmod(e["boundary_ms"] // 1000, 60)
            lines.extend([f"## {minutes:02}:{seconds:02} {e['track']} / {e['outcome']} ({e['reason']})", ""])
            lines.append("Accepted: " + " ".join(r["text"].strip() for r in e["accepted"]))
            lines.append("")
            for r in e["rejected"]:
                lines.append(f"- Rejected {r['chunk']}:{r['index']} [{r['start_ms']}, {r['end_ms']}): {r['text']}")
            if "proposal" in e:
                c = e["context_only"]
                lines.extend(["", f"Context (not inserted): {c['before']} […] {c['after']}",
                              "", f"Candidate: {e['proposal']['text']}"])
            lines.append("")
    return ("\n".join(lines) + "\n").encode()


class Replay(Witness):
    """A replay of a bounded run must not spend an unspent decode or retry an earlier refusal."""
    def __init__(self, *args, refusals):
        super().__init__(*args, replay=True)
        self.refusals = refusals

    def request(self, track, source, center_ms, radius_ms):
        reason = self.refusals.get((track, center_ms))
        if reason:
            return {"error": reason}
        return super().request(track, source, center_ms, radius_ms)


def measure_case(root, folder, label, rec, args, identity, replay):
    session = local(root, rec["name"])
    result_file = local(folder, f"{label}.json")
    preview_file = local(folder, f"{label}.md")
    timing_file = local(folder, f"{label}.timing.json")
    tracks, links, shift = corpus.inputs(session, rec)
    dev = label == "D"
    seconds = rec["process_sec"] * 0.05
    cache_dir = local(folder.parent, "dev-cache" if dev else "control-cache")
    params = cache_dir, args.binary, args.model, args.threads
    if replay:
        original = read(result_file)
        refused = {(e["track"], e["boundary_ms"]): e["witness"]["error"]
                   for group in original["events"].values() for e in group if "error" in e.get("witness", {})}
        witness = Replay(*params, 600, refusals=refused)
    else:
        # A crash before publishing the result can leave timing/Markdown sidecars, not a completed case.
        require(not result_file.exists(), "completed_case_exists")
        witness = Witness(*params, seconds)
    # Archive validation and private serialization are not part of online detection/reconciliation.
    start = time.monotonic()
    result = recovery.recover(session, tracks, links, shift, witness)
    elapsed = time.monotonic() - start
    require(all(result["events"].values()), "need_two_windows_per_track")
    result.update(policy=POLICY, version=identity, case=label, generation=rec["generation"],
                  summary=summarize(result["events"]))
    require(corpus.snapshot(session) == rec, "inputs_changed_during_analysis")
    attempts = witness.attempts
    timing = {"seconds": round(elapsed, 6), "attempts": attempts, "historical_sec": rec["process_sec"],
              "calls": sum(a["invocations"] for a in attempts), "cache_hits": sum(a["hit"] for a in attempts),
              "decoded_ms": sum(a["audio_ms"] * a["invocations"] for a in attempts)}
    rendered = preview(result)
    if replay:
        require(timing["calls"] == 0 and result_file.read_bytes() == cache.canonical_json_bytes(result)
                and rendered == preview_file.read_bytes(), "non_deterministic_replay_or_missing_cache")
        recorded = read(timing_file)
        require(recorded["result_sha256"] == sha(result_file) and
                recorded["historical_sec"] == rec["process_sec"], "wrong_timing_provenance")
    else:
        timing["result_sha256"] = cache.content_sha256(result)
        cache.atomic_write_bytes(preview_file, rendered)
        cache.atomic_write_json(timing_file, timing)
        write_once(result_file, result)
    print(label, result["summary"]["boundaries"], "joins", result["summary"]["proposed"], "shadow inserts",
          timing["calls"], "calls", timing["cache_hits"], "hits", timing["seconds"], "s", flush=True)
    return result, timing


def aggregate(results, version):
    events = {tr: [e for result in results.values() for e in result["events"][tr]] for tr in corpus.TRACKS}
    slots = sorted((s for label, result in results.items() for s in sample(label, result["events"])),
                   key=lambda s: s["id"])
    summary = summarize(events)
    with_proposals = sum(v["summary"]["proposed"] > 0 for v in results.values())
    # This runner has no direct labels. Even the best-case number of fixes is only an upper bound.
    enough = len(results) >= 6 and summary["boundaries"] >= 300
    impossible = summary["proposed"] < 10 or with_proposals < 3
    return {"version": version, "cases": {k: cache.content_sha256(v) for k, v in results.items()},
            "decision": "DO_NOT_PROMOTE" if enough and impossible else "REFERENCE_INSUFFICIENT",
            "direct_qualification": "not_measured",
            "automatic_recovery_upper_bound": summary["proposed"],
            "summary": summary, "tracks": {k: summarize({k: v}) for k, v in events.items()},
            "with_proposals": with_proposals,
            "review": slots}


def measure_all(args, root, directory, records, identity):
    replay = args.action == "replay"
    folder = local(directory, "control")
    results, timings = {}, {}
    for label, record in records.items():
        if label == "D":
            continue
        completed = local(folder, f"{label}.json").exists()
        result, timing = measure_case(root, folder, label, record, args, identity, replay or completed)
        results[label] = result
        timings[label] = read(local(folder, f"{label}.timing.json")) if completed and not replay else timing
    summary = aggregate(results, identity)
    target = local(folder, "summary.json")
    if replay or target.exists():
        require(cache.canonical_json_bytes(summary) == target.read_bytes(), "changed_summary")
    else:
        write_once(target, summary)
    costs = {label: read(local(folder, f"{label}.timing.json")) for label in results}
    cost_file = local(folder, "measurement.json")
    measurement = {"summary_sha256": sha(target), "timings_sha256": cache.content_sha256(costs),
                   "cold": not any(t["cache_hits"] for t in costs.values()),
                   "budget_pass": sum(t["seconds"] for t in costs.values()) <=
                   0.05 * sum(t["historical_sec"] for t in costs.values())}
    if replay or cost_file.exists():
        require(measurement == read(cost_file), "measurement_changed")
    else:
        write_once(cost_file, measurement)
    cost = sum(t["seconds"] for t in timings.values())
    baseline = sum(t["historical_sec"] for t in timings.values())
    counts = {key: sum(t[key] for t in timings.values()) for key in ("calls", "cache_hits", "decoded_ms")}
    print(json.dumps({"duration_sec": round(cost, 6), "historical_sec": round(baseline, 6),
                      "ratio": round(cost / baseline, 6), "replay": replay, **counts,
                      "summary": summary["summary"], "cases_with_proposals": summary["with_proposals"],
                      "decision": summary["decision"], "measurement": measurement,
                      "slots": len(summary["review"]), "digest": sha(target)}, sort_keys=True))


def execute(args, root, directory, policy):
    path = local(directory, "inputs.json")
    sealed = local(directory, "seal.json")
    if args.action == "freeze":
        require(not path.exists() and args.development and args.control, "need_fresh_cohort")
        value = corpus.freeze(root, args.development, args.control)
        for rec in value["cases"].values():
            corpus.inputs(root / rec["name"], rec)
        write_once(path, value)
        print("inputs:", sha(path))
        return
    require(not args.development and not args.control, "use_frozen_cohort")
    manifest = read(path)
    require(manifest["protocol"] == sha(corpus.PROTOCOL), "protocol_changed")
    require(manifest["previous"] == sha(local(root, Path("_reports") / corpus.AUDIT["EXPERIMENT"]
                                              / "private/freeze.json")), "prior_split_changed")
    records = manifest["cases"]
    require(len(records) >= 7 and "D" in records, "insufficient_cohort")
    current = seal(path, args.binary, args.model, policy)
    identity = cache.content_sha256(current)
    if args.action == "development":
        require(not sealed.exists(), "already_sealed")
        folder = local(directory, "development-" + identity)
        measure_case(root, folder, "D", records["D"], args, identity, (folder / "D.json").is_file())
    elif args.action == "seal":
        require(not sealed.exists(), "already_sealed")
        require(sha(path) == args.inputs_sha256, "verify_input_commitment")
        development = local(directory, "development-" + identity)
        measure_case(root, development, "D", records["D"], args, identity, True)
        write_once(sealed, current)
        print("sealed:", identity)
    else:
        require(sealed.read_bytes() == cache.canonical_json_bytes(current), "inputs_or_algorithm_changed")
        require(args.seal_sha256 == identity, "verify_algorithm_commitment")
        measure_all(args, root, directory, records, identity)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["freeze", "development", "seal", "control", "replay"])
    parser.add_argument("--sessions-root", type=Path, default=corpus.ROOT / "sessions")
    parser.add_argument("--binary", type=Path, default=Path(shutil.which("whisper-cli") or "whisper-cli"))
    parser.add_argument("--model", type=Path, default=Path.home() /
                        ".local/share/murmurmark/models/whisper.cpp/ggml-large-v3-q5_0.bin")
    parser.add_argument("--development")
    parser.add_argument("--control", nargs="+")
    parser.add_argument("--inputs-sha256")
    parser.add_argument("--seal-sha256")
    args = parser.parse_args()
    args.binary, args.model = args.binary.absolute(), args.model.absolute()
    root = args.sessions_root.absolute()
    os.umask(0o077)
    policy = resources.resolve_resource_policy(max_compute_threads=resources.max_threads_from_environment())
    resources.apply_resource_policy(policy)
    args.threads = resources.bounded_threads(3, policy)
    directory = corpus.private(root)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with local(directory, "experiment.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        execute(args, root, directory, policy)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
        print(f"boundary audit stopped: {error}", file=sys.stderr)
        raise SystemExit(2)
    except KeyboardInterrupt:
        print("stopped; completed decodes retained", file=sys.stderr)
        raise SystemExit(130)
