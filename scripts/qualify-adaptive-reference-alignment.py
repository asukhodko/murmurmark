#!/usr/bin/env python3
"""Offline Adaptive Reference Alignment v1 qualification; never publishes session data."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time

import numpy as np
import scipy
from scipy.io import wavfile

from adaptive_reference_alignment import HOP, RATE, apply, conditioned, fir

ROOT = Path(__file__).resolve().parents[1]
FIR = ROOT / "scripts/echo-guard-session-local-fir.py"
PROFILE = "adaptive-reference-alignment-v1"
DEFAULT = ROOT / "sessions/_reports" / PROFILE / "private"
CONTROL = ("silence_background", "local_only", "keyboard_noise", "controlled_double_talk", "opening_backchannel")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")


def identity(work):
    return {f.name: sha(f) for f in (Path(__file__), FIR, FIR.with_name("echo_promotion_timeline.py"),
                                    FIR.with_name("adaptive_reference_alignment.py"), work / "freeze.json")}


def check_inputs(work, manifest, rows):
    if (platform.python_version(), scipy.__version__, np.__version__) != (
            manifest["python"], manifest["scipy"], manifest["numpy"]):
        raise ValueError("runtime changed")
    if subprocess.check_output(["ffmpeg", "-version"], text=True).splitlines()[0] != manifest["ffmpeg"]:
        raise ValueError("ffmpeg changed")
    for path, digest in manifest["inputs"].items():
        if sha(ROOT / path) != digest:
            raise ValueError("frozen input changed: " + path)
    for row in rows:
        if Path(row["id"]).name != row["id"] or row["id"] in {"", ".", ".."}:
            raise ValueError("invalid session")
        original = ROOT / "sessions" / row["id"]
        snapshot = work / "inputs" / row["id"]
        for name, info in row["files"].items():
            for base in (original, snapshot):
                path = base / name
                if (path.resolve() != path or not path.is_relative_to(base)
                        or path.stat().st_size != info["bytes"] or sha(path) != info["sha256"]):
                    raise ValueError("input mismatch: " + name)
            if (original / name).samefile(snapshot / name):
                raise ValueError("expected an isolated copy")
        if row["role"] == "diagnostic":
            decisions = "derived/readiness/review-plan/review_decisions.jsonl"
            if (decisions in row["files"]) != (original / decisions).exists():
                raise ValueError("review decisions changed")


def prepare(src, dest, role):
    if role == "diagnostic":
        audio = src / "derived/preprocess/audio"
        return audio / "mic_raw_for_asr.wav", audio / "remote_for_aec.wav"
    # Same materialization as AudioMaterializer in the CLI.
    for track in ("mic", "remote"):
        subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i",
                        str(src / "audio" / track / "000001.caf"), "-map", "0:a:0", "-vn",
                        "-ac", "1", "-ar", "48000", "-c:a", "pcm_f32le", str(dest / (track + ".wav"))],
                       check=True, timeout=120)
    return dest / "mic.wav", dest / "remote.wav"


def baseline(dest, mic_path, ref_path):
    cmd = [sys.executable, "-B", str(FIR), str(dest), "--profile", "conservative", "--role-policy",
           "preserve_local", "--input-mic", str(mic_path), "--input-remote", str(ref_path),
           "--output-clean", "clean.wav", "--output-role-mask", "base.wav", "--output-echo", "echo.wav",
           "--report", "report.json", "--segments", "segments.jsonl"]
    subprocess.run(cmd, check=True, timeout=360, cwd=dest, stdout=subprocess.DEVNULL)


def run_pair(dest, mic_path, ref_path):
    started = time.monotonic()
    baseline(dest, mic_path, ref_path)
    fixed_seconds = time.monotonic() - started
    params = read(dest / "report.json")
    rows = list(map(json.loads, (dest / "segments.jsonl").read_text().splitlines()))
    sr, fixed = wavfile.read(dest / "base.wav")
    if sr != RATE or not np.isfinite(fixed).all():
        raise ValueError("invalid baseline")
    mic, ref = conditioned(mic_path), conditioned(ref_path)
    count = min(mic.size, ref.size)
    mic, ref = mic[:count], ref[:count]
    candidate, log = apply(mic, ref, fixed, params, rows)
    wavfile.write(dest / "adaptive.wav", RATE, candidate)
    full_seconds = time.monotonic() - started
    if not np.isfinite(candidate).all() or len(candidate) != len(fixed):
        raise ValueError("invalid candidate")
    for item in log:
        begin = item["index"] * HOP
        interval = slice(begin, begin + HOP)
        a, b = fixed[interval], candidate[interval]
        if item["reason"] != "applied" and a.tobytes() != b.tobytes():
            raise ValueError("fallback mismatch")
        item["state"] = rows[item["index"]]["state"]
        item["changed"] = int(np.count_nonzero(a.view("u4") != b.view("u4")))
    stats = dict(fixed_sec=fixed_seconds, adaptive_sec=full_seconds, cost_ratio=full_seconds/fixed_seconds,
                 delay_ms=params["summary"]["median_delay_ms"], thresholds=params["summary"],
                 samples=count, baseline=sha(dest / "base.wav"), candidate=sha(dest / "adaptive.wav"),
                 clean=sha(dest / "clean.wav"), reasons=dict(Counter(row["reason"] for row in log)),
                 new_clips=int(np.sum((np.abs(candidate) >= 1.0) & (np.abs(fixed) < 1.0))))
    return fixed, candidate, ref, stats, log


def ratio_db(a, b):
    return 10 * math.log10((np.mean(a.astype(float)**2) + 1e-12) / (np.mean(b.astype(float)**2) + 1e-12))


def interval(a, b, start, end):
    section = slice(round(start * RATE), round(end * RATE))
    x, y = a[section], b[section]
    if not x.size or len(x) != section.stop - section.start:
        raise ValueError("missing protected interval")
    return {"changed": int(np.count_nonzero(x.view("u4") != y.view("u4"))),
            "samples": len(x), "delta_db": ratio_db(x, y)}


def measure_lab(src, base, test, ref, stats, log):
    lab = src / "derived/echo-lab"
    phases = {p["kind"]: p for p in map(json.loads, (lab/"phase_inventory.jsonl").read_text().splitlines())
              if p["accepted"]}
    protected = {k: interval(base, test, v["analysis_start_sec"], v["analysis_end_sec"])
                 for k, v in phases.items() if k in CONTROL}
    prompts = []
    for p in read(lab / "echo_lab_schedule.json")["prompts"]:
        at = p["planned_at_sec"]
        prompts.append(dict(phase=p["phase_id"], at=at, **interval(base, test, at - 0.25, at + 1.0)))
    gains = []
    quiet = missed = 0
    phase = phases.get("remote_only")
    if phase:
        for i, row in enumerate(log):
            start = i * HOP
            if start < phase["analysis_start_sec"] * RATE or start + HOP > phase["analysis_end_sec"] * RATE:
                continue
            section = slice(start, start + HOP)
            level = fir.rms_db(ref[section])
            if level < -55:
                continue
            if level < max(-40, stats["thresholds"]["remote_threshold_db"]):
                quiet += 1
                missed += row["state"] == "local_only"
            gain = ratio_db(base[section], test[section])
            row["remote_only_db"] = gain
            gains.append(gain)
    stats.update(protected=protected, openings=prompts, remote_sec=2*len(gains),
                 median_db=statistics.median(gains) if gains else None,
                 p10_db=float(np.percentile(gains, 10)) if gains else None,
                 quiet_remote_hops=quiet, quiet_false_local_only=missed)


def session(work, row):
    src = work / "inputs" / row["id"]
    diagnostic = row["role"] == "diagnostic"
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp)
        mic, ref = prepare(src, dest, row["role"])
        runs = []
        for _ in range(3 if row["role"] == "dev" else 1):
            with tempfile.TemporaryDirectory(dir=dest) as folder:
                base, test, remote, stats, log = run_pair(Path(folder), mic, ref)
                if diagnostic:
                    for key, name in (("clean", "mic_clean_local_fir"), ("baseline", "mic_for_asr")):
                        if stats[key] != sha(mic.parent / (name + ".wav")):
                            raise ValueError("production replay mismatch: " + name)
                else:
                    measure_lab(src, base, test, remote, stats, log)
                timings = {k: stats.pop(k) for k in ("fixed_sec", "adaptive_sec", "cost_ratio")}
                if runs and (stats, log) != (first, original_log):
                    raise ValueError("non-deterministic replay")
                first, original_log = stats, log
                runs.append(timings)
        stats.update(timings=runs, log=log, role=row["role"])
        print(row["role"], row["id"], stats.get("median_db"), stats["reasons"], flush=True)
        return stats


def si_sdr(estimate, target):
    y = estimate.astype(float) - float(np.mean(estimate))
    s = target.astype(float) - float(np.mean(target))
    component = np.dot(y, s) / (np.dot(s, s) + 1e-12) * s
    return ratio_db(component, y - component)


def controls(work, row):
    """Known near-end source, from dev only; the candidate receives no labels."""
    src = work / "inputs" / row["id"]
    inventory = src / "derived/echo-lab/phase_inventory.jsonl"
    phases = {p["kind"]: p for p in map(json.loads, inventory.read_text().splitlines()) if p["accepted"]}
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp)
        mic, ref = prepare(src, dest, row["role"])

        def cut(path, phase):
            sr, data = wavfile.read(path, mmap=True)
            at = math.ceil(phases[phase]["analysis_start_sec"])
            if sr != 48000 or at + 120 > phases[phase]["analysis_end_sec"]:
                raise ValueError("dev source too short")
            return data[at*sr:(at+120)*sr].copy()

        local = cut(mic, "local_only")
        far = cut(ref, "remote_only")
        clean = dest / "target.wav"
        wavfile.write(clean, 48000, local)
        target = conditioned(clean)
        result = {}
        # A weak digital reference without an acoustic path, and a known
        # mixture with a delayed echo whose path moves ahead halfway through.
        for mode in ("disconnected", "mixed", "quiet_echo"):
            reference = far.copy()
            if mode != "mixed":
                reference *= 10 ** ((-45 - fir.rms_db(reference)) / 20)
            mixture = local.copy() if mode != "quiet_echo" else np.zeros_like(local)
            if mode != "disconnected":
                half = len(reference) // 2
                for begin, end, lag in ((0, half, 480), (half, len(reference), 240)):
                    mixture[begin+lag:end] += 0.2 * reference[begin:end-lag]
            if np.max(np.abs(mixture)) >= 1:
                raise ValueError("clipped synthetic mixture")
            with tempfile.TemporaryDirectory(dir=dest) as folder:
                run = Path(folder)
                wavfile.write(run / "near.wav", 48000, mixture)
                wavfile.write(run / "far.wav", 48000, reference)
                base, test, _, stats, log = run_pair(run, run / "near.wav", run / "far.wav")
                stats.update(interval(base, test, 0, 120))
                if mode == "mixed":
                    differences = []
                    for start in range(0, len(base), HOP):
                        s = slice(start, start+HOP)
                        differences.append(si_sdr(test[s], target[s]) - si_sdr(base[s], target[s]))
                    stats["si_sdr_deltas"] = differences
                    stats["worst_si_sdr_delta"] = min(differences)
                if mode == "quiet_echo":
                    active = [r for r in log if fir.rms_db(reference[r["index"]*96000:(r["index"]+1)*96000]) >= -55]
                    stats["quiet_remote_hops"] = len(active)
                    stats["quiet_false_local_only"] = sum(r["state"] == "local_only" for r in active)
                result[mode] = stats
        return result


def gates(development, hard):
    dev = next(s for s in development["sessions"].values() if s["role"] == "dev")
    controls = development["controls"]
    measurements = [*development["sessions"].values(), hard]
    lab = [s for s in measurements if s["role"] != "diagnostic"]
    tests = {
        "no_new_clips": all(s["new_clips"] == 0 for s in [*measurements, *controls.values()]),
        "negative": controls["disconnected"]["changed"] == 0,
        "mixture": controls["mixed"]["worst_si_sdr_delta"] >= -0.2,
        "me_preserved": all(all(k in s["protected"] and s["protected"][k]["changed"] == 0
                                for k in CONTROL) for s in lab),
        "openings": all(s["openings"] and all(p["changed"] == 0 for p in s["openings"]) for s in lab),
        "cost": len(dev["timings"]) == 3 and statistics.median(
            t["cost_ratio"] for t in dev["timings"]) <= 1.20,
    }
    for role, stats in (("dev", dev), ("hard", hard)):
        tests[role + "_remote"] = (stats["remote_sec"] >= 30 and stats["median_db"] >= 1.0
                                   and stats["p10_db"] >= -0.5)
    return tests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("development", "lock", "holdout", "verify"))
    parser.add_argument("--private", type=Path, default=DEFAULT)
    parser.add_argument("--out", type=Path, required=True, help="New directory for development; reuse for subsequent stages")
    args = parser.parse_args()
    work, out = args.private.resolve(), args.out.resolve()
    os.umask(0o077)
    if not out.is_relative_to(work / "runs"):
        parser.error("output must be inside private/runs")
    if any(os.getenv(k) != "1" for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")):
        parser.error("require one thread per numerical library for comparable timings")
    frozen = read(work / "freeze.json")
    rows = frozen["sessions"]
    if (Counter(r["role"] for r in rows) != {"train": 5, "dev": 1, "hard_test": 1, "diagnostic": 4}
            or len(set(r["id"] for r in rows)) != len(rows)):
        raise ValueError("invalid or overlapping splits")
    hard = next(r for r in rows if r["role"] == "hard_test")
    selected = [r for r in rows if r["role"] != "hard_test"]
    revision = identity(work)
    if args.stage == "development":
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
        check_inputs(work, frozen, selected)
        sessions = {r["id"]: session(work, r) for r in selected}
        mixtures = controls(work, next(r for r in rows if r["role"] == "dev"))
        check_inputs(work, frozen, selected)
        if identity(work) != revision:
            raise ValueError("implementation changed during run")
        write(out / "development.json", dict(identity=revision, sessions=sessions, controls=mixtures))
        return
    development = read(out / "development.json")
    if revision != development["identity"] or set(development["sessions"]) != {r["id"] for r in selected}:
        raise ValueError("run development with the current candidate before locking")
    lock = dict(identity=revision, development=sha(out / "development.json"))
    if args.stage == "lock":
        write(out / "candidate_lock.json", lock)
        print("candidate lock:", sha(out / "candidate_lock.json"))
        return
    if lock != read(out / "candidate_lock.json"):
        raise ValueError("lock mismatch")
    check_inputs(work, frozen, rows)
    if args.stage == "holdout":
        measured = session(work, hard)
        check_inputs(work, frozen, rows)
        if identity(work) != revision or lock != read(out / "candidate_lock.json"):
            raise ValueError("candidate lock changed during evaluation")
        write(out / "holdout.json", dict(lock=lock, session=measured))
    report = read(out / "holdout.json")
    if report["lock"] != lock:
        raise ValueError("foreign holdout")
    checks = gates(development, report["session"])
    # The signal experiment cannot itself authorize a change to production.
    decision = "SIGNAL_GATES_PASSED" if all(checks.values()) else "DO_NOT_PROMOTE"
    summary = dict(decision=decision, gates=checks, lock=sha(out/"candidate_lock.json"),
                   holdout=sha(out/"holdout.json"))
    if args.stage == "holdout":
        write(out / "decision.json", summary)
    if read(out / "decision.json") != summary:
        raise ValueError("decision mismatch")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
