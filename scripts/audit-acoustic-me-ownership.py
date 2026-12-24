#!/usr/bin/env python3
"""Private acoustic ownership replay. Never select, publish, or modify session evidence."""

from __future__ import annotations

import argparse
from collections import Counter
import fcntl
import json
import os
from pathlib import Path
import sys
import time

import murmurmark_resource_policy as resources

if __name__ == "__main__":
    resources.apply_resource_policy(resources.configure_thread_environment_from_environment())

import acoustic_me_corpus as corpus
import acoustic_me_evaluation as evaluation
import acoustic_me_ownership as ownership
import acoustic_me_signal as sound
from acoustic_me_corpus import local, read, require, sha, store
from authoritative_asr_cache import content_sha256


def version(out):
    scripts = ["audit-acoustic-me-ownership.py", "acoustic_me_corpus.py", "acoustic_me_ownership.py",
               "acoustic_me_evaluation.py",
               "acoustic_me_signal.py", "boundary_asr_recovery.py", "residual-me-evidence.py",
               "murmurmark_resource_policy.py", "transcript_publication.py"]
    return {"schema": "murmurmark.acoustic_me_seal/v1", "profile": corpus.PROFILE,
            "inputs": sha(local(out, "inputs.json")), "baseline": corpus.baseline(),
            "policy": vars(resources.resolve_resource_policy(max_compute_threads=resources.max_threads_from_environment())),
            "code": {n: sha(corpus.ROOT / "scripts" / n) for n in scripts}}


def measure(session, key, rec):
    start = time.monotonic()
    evidence = sound.measure(session)
    if key.startswith("L"):
        inventory = session / corpus.LAB / "phase_inventory.jsonl"
        phases = {p["kind"]: evidence.interval(round(p["analysis_start_sec"] * 1000),
                                              round(p["analysis_end_sec"] * 1000))
                  for p in map(json.loads, inventory.read_text().splitlines()) if p["accepted"]}
        require(all(phases.values()) and phases, "missing_lab_evidence")
        return {"phases": phases, "calibration": evidence.calibration}, time.monotonic() - start
    chain = corpus.chain(session, rec)
    events = ownership.audit(chain, evidence)
    delta = ownership.project(chain, events)
    result = {"events": events, "summary": ownership.summarize(events), "projection": delta,
              "calibration": evidence.calibration, "sample": ownership.sample(key, events),
              "tracks": {t: stats for t, (_, _, stats) in chain["tracks"].items()},
              "role_conflicts": chain["conflicts"], "role_checks": len(chain["candidates"]),
              "review_questions": len(chain["questions"]), "display_turns": len(chain["turns"]),
              "generation": rec["generation"], "authoritative_sec": rec["process_sec"]}
    return result, time.monotonic() - start


def checkpoint(path, key, seal):
    data = read(path)
    require(data["seal"] == seal and data["case"] == key
            and content_sha256(data["result"]) == data["sha256"]
            and 0 < data["elapsed_sec"] < float("inf"), "stale_checkpoint")
    return data


def aggregate(records, seal):
    summary = {"schema": "murmurmark.acoustic_me_audit/v1", "seal": seal, "cohorts": {},
               "cases": {k: v["sha256"] for k, v in records.items()}, "review": []}
    for group in "DRH":
        cohort = [data for k, data in records.items() if k.startswith(group)]
        if not cohort:
            continue
        merged = Counter()
        reasons = Counter()
        for item in cohort:
            result = item["result"]
            merged.update(result["summary"]["actions"])
            reasons.update(result["summary"]["reasons"])
            if group == "H":
                summary["review"].extend(result["sample"])
        summary["cohorts"][group] = {
            "meetings": len(cohort), "candidates": sum(merged.values()),
            "actions": dict(merged), "reasons": dict(reasons),
            "cold_sec": round(sum(item["elapsed_sec"] for item in cohort), 3),
            "archive_sec": round(sum(item["result"]["authoritative_sec"] for item in cohort), 3)}
    summary["review"].sort(key=lambda s: s["id"])
    summary.update(evaluation.qualify({k: r for k, r in records.items() if k.startswith("H")}, {}))
    return summary


def evaluate(root, out, cases, action, limit):
    identity = version(out)
    mark = local(out, "seal.json")
    if action == "seal":
        store(mark, identity)
        print(f"sealed={sha(mark)}")
        return
    require(read(mark) == identity, "unsealed_or_changed_experiment")
    seal = sha(mark)
    results = {}
    completed = 0
    for key, rec in sorted(cases.items()):
        session = corpus.verify(root, key, rec)
        path = local(out, f"cases/{key}.json")
        saved = checkpoint(path, key, seal) if path.exists() else None
        if action == "run" and not saved and limit and completed == limit:
            print("paused; continue with run")
            return
        if action != "run":
            require(saved, "missing_checkpoint")
        if not saved or action == "replay":
            result, elapsed = measure(session, key, rec)
            require(version(out) == identity, "code_changed_during_run")
            corpus.verify(root, key, rec)
            digest = content_sha256(result)
            if saved:
                require(digest == saved["sha256"], "nondeterministic_replay")
            else:
                store(path, {"case": key, "seal": seal, "sha256": digest,
                             "elapsed_sec": round(elapsed, 6), "result": result})
                saved = checkpoint(path, key, seal)
                completed += 1
            print(f"{key} {action} {elapsed:.3f}s digest={digest[:12]}", flush=True)
        results[key] = saved
    report = aggregate(results, seal)
    summary = local(out, "summary.json")
    if action == "run":
        store(summary, report)
    require(read(summary) == report, "summary_mismatch")
    if action in ("reference", "diagnostics"):
        data = read(local(out, f"{action}.json"))
        require(data["seal"] == seal and data["source"] == action, "stale_or_wrong_observations")
        if action == "reference":
            result = evaluation.qualify({k: r for k, r in results.items() if k.startswith("H")}, data["answers"])
        else:
            result = {}
            for group in "DRH":
                cohort = {k: r for k, r in results.items() if k.startswith(group)}
                result[group] = evaluation.score(cohort, data["answers"].get(group, {}), direct=False)
        print(json.dumps(result, sort_keys=True))
        return
    print(f"{report['decision']} {len(results)} verified; review={len(report['review'])}")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sessions-root", type=Path, default=corpus.ROOT / "sessions")
    sub = parser.add_subparsers(dest="action", required=True)
    freeze = sub.add_parser("freeze")
    freeze.add_argument("--development", nargs="+", required=True)
    freeze.add_argument("--lab", required=True)
    freeze.add_argument("--archive", nargs="*", default=[])
    freeze.add_argument("--control", nargs="*", default=[])
    sub.add_parser("seal")
    sub.add_parser("run").add_argument("--max-new-cases", type=int)
    sub.add_parser("replay")
    sub.add_parser("verify")
    sub.add_parser("reference")
    sub.add_parser("diagnostics")
    args = parser.parse_args()
    root = args.sessions_root.absolute()
    out = corpus.private(root)
    if args.action == "freeze":
        out.mkdir(mode=0o700, parents=True, exist_ok=True)
    limit = getattr(args, "max_new_cases", None)
    require(limit is None or limit > 0, "positive_limit_required")
    with local(out, "experiment.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "freeze":
            inputs = corpus.freeze(root, args.development, args.lab, args.archive, args.control)
            store(out / "inputs.json", inputs)
            print(f"frozen={len(inputs['cases'])} sha256={sha(out / 'inputs.json')}")
        else:
            evaluate(root, out, corpus.load(root), args.action, limit)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
        print(f"acoustic ownership audit unavailable: {error}", file=sys.stderr)
        raise SystemExit(2)
    except KeyboardInterrupt:
        print("Stopped. Resume with run; completed cases preserved.", file=sys.stderr)
        raise SystemExit(130)
