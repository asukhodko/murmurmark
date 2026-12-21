#!/usr/bin/env python3
"""Read only frozen inputs. Keep per-utterance diagnostics inside the private workspace."""
from __future__ import annotations

import argparse
from collections import defaultdict
import contextlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import time

import authoritative_asr_cache as artifacts
import bounded_evidence_compute as experiment
import bounded_producer_replay as timeline
import micro_asr_cache as cache
from murmurmark_deadline import ActionStopped, run_bounded
from murmurmark_processing_lease import ProcessingLease
from murmurmark_resource_policy import apply_resource_policy, resolve_resource_policy


PRIVATE = experiment.ROOT / "sessions/_reports/bounded-evidence-compute-v1/private"
REPLAY = Path(__file__).with_name("check-micro-asr-cache-replay.py")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def verify(work, manifest, labels):
    for name, digest in manifest["inputs"].items():
        if cache.digest(experiment.ROOT / name) != digest:
            raise ValueError(f"shared input changed: {name}")
    for label in labels:
        row = manifest["sessions"][label]
        original = experiment.ROOT / "sessions" / row["id"]
        frozen = work / "inputs" / row["id"]
        if Path(row["id"]).name != row["id"] or row["id"] in {"", ".", ".."}:
            raise ValueError("invalid session identifier")
        for path in frozen.rglob("*"):
            if path.is_symlink() or (not path.is_dir() and str(path.relative_to(frozen)) not in row["files"]):
                raise ValueError(f"unlisted or linked input: {label}")
        for name, digest in row["files"].items():
            for base in (frozen, original):
                f = base / name
                if f.resolve() != f or not f.is_relative_to(base) or cache.digest(f) != digest:
                    raise ValueError(f"changed input: {label}/{name}")
            if (original / name).samefile(frozen / name):
                raise ValueError(f"non-isolated input: {label}/{name}")


def lexical(text):
    return "".join(re.findall(r"[а-яёa-z0-9]+", text.lower()))


def read_rows(producer, raw):
    rows, dropped = producer.read_utterances(raw, "mic", "me", "Me")
    grouped = defaultdict(list)
    for row in rows:
        grouped[row.id.split("_part")[0]].append(row)
    return grouped, dropped


def compare_words(session, stock, candidate):
    raw = session / "derived/transcript-simple/whisper-cpp/raw/mic.json"
    selection = load(session / "derived/transcript-rich/read-view-v1/selection.json")
    rich = session / selection["rich"]["path"]
    if not rich.resolve().is_relative_to(session) or rich.resolve() != rich:
        raise ValueError("publication outside the isolated snapshot")
    published = load(rich)["utterances"]
    candidate.timing_warnings.clear()
    previous, dropped = read_rows(stock, raw)
    current, now_dropped = read_rows(candidate, raw)
    if list(previous) != list(current) or dropped != now_dropped:
        raise ValueError("source order or drop decisions changed")
    changes = []
    regressions = []
    rows = load(raw)["transcription"]
    for index, row in enumerate(rows):
        key = f"raw_mic_{index + 1:06d}"
        if key not in previous:
            continue
        expected = lexical(row["text"])
        before, after = [lexical(" ".join(part.raw_text for part in group[key]))
                         for group in (previous, current)]
        if after != expected:
            regressions.append(key)
        if before == expected:
            continue
        prefix = expected[:-len(before)] if before and expected.endswith(before) else None
        start = row["offsets"]["from"] / 1000 - 2
        end = row["offsets"]["to"] / 1000 + 2
        nearby = [u["id"] for u in published if u["start"] <= end and u["end"] >= start
                  and prefix and prefix in lexical(u["text"])]
        changes.append(dict(id=key, prefix=prefix, nearby=nearby, original=row["text"],
                            previous=[part.raw_text for part in previous[key]],
                            candidate=[part.raw_text for part in current[key]], restored=after == expected))
    return dict(rows=len(rows), accepted=len(current), dropped=len(dropped), changes=changes,
                shortened=sum(bool(c["prefix"]) for c in changes),
                not_found_nearby=sum(bool(c["prefix"]) and not c["nearby"] for c in changes),
                restored=sum(c["restored"] for c in changes), regressions=regressions,
                different_part_counts=sum(len(previous[k]) != len(current[k]) for k in current),
                timing_warnings=list(candidate.timing_warnings))


def inventory(session):
    replay = runpy.run_path(str(REPLAY))
    counts, groups = replay["inspect_clips"](session)
    counts.pop("inputs")  # Covered by the freeze manifest.
    pairs = sorted((cache.pcm_identity(clips[0])["sha256"],
                    [str(clip.relative_to(session)) for clip in clips]) for clips in groups)
    counts.update(groups=pairs, shared_between_passes=sum(
        len({clip.parent for clip in group}) > 1 for group in groups))
    pipeline = load(session / "derived/pipeline-run/pipeline_run_report.json")
    lifecycle = load(session / "derived/meeting-lifecycle/report.json")
    counts["historical_seconds"] = {
        "post_stop": lifecycle["elapsed_sec"]["total_after_stop"],
        "processing_lease_wait": pipeline["performance"]["processing_lease"]["waited_sec"],
        "transcribe_current": next(s["duration_sec"] for s in pipeline["steps"]
                                   if s["name"] == "transcribe_current"),
    }
    return counts


def measured_decoder(attempts):
    def decode(command, log):
        start = time.monotonic()
        result = run_bounded(command, max_seconds=120)
        attempts.append(dict(started=result["started"], status=result["status"],
                             code=result["returncode"], seconds=time.monotonic() - start))
        log.write_text(result["stdout"] + "\n" + result["stderr"])
        if result["status"] != "completed":
            raise ActionStopped(result["returncode"])
        if result["returncode"]:
            raise subprocess.CalledProcessError(result["returncode"], command)
        return {"mode": "default", "model_invocations": 1}
    return decode


def primary(session, out, config, policy):
    """First minute of both tracks, including real chunk validation on repeat."""
    out.mkdir(parents=True, exist_ok=False)
    producer = experiment.load_producer(protect_words=True)
    model = Path(config["transcription"]["model"]).expanduser().resolve()
    cli = Path(shutil.which("whisper-cli")).resolve()
    phases = {}
    for phase in ("cold", "warm"):
        attempts = []
        producer.run_whisper_cli_with_cpu_fallback = measured_decoder(attempts)
        products = {}
        lease = ProcessingLease(sessions_root=out, session=out / session.name, phase=phase)
        lease.acquire()
        try:
            started = time.monotonic()
            with (out / f"{phase}.log").open("x") as log, contextlib.redirect_stdout(log):
                for track, prep, role in (("mic", "speech", "Me"), ("remote", "loudnorm", "Colleagues")):
                    path = session / timeline.ASR / f"prepared-audio/{track}_{prep}.wav"
                    opts = dict(model=model, language=config["transcription"].get("language", "ru"),
                                threads=policy.asr_threads, max_context=0, prompt=None, duration_ms=60000,
                                audio_prep=prep, source_audio=producer.audio_fingerprint(path))
                    raw = producer.whisper_cache_config(whisper_cli=cli, asr_mode="windowed",
                                                        asr_window_sec=60, asr_overlap_sec=5, **opts)
                    producer.run_whisper_windowed(whisper_cli=str(cli), input_wav=path, output_base=out / track,
                                                   raw_cache_config=raw, window_sec=60, overlap_sec=5,
                                                   track=track, role=role, force=False, **opts)
                    products[track] = artifacts.content_sha256(load(out / f"{track}.json")["transcription"])
            elapsed = time.monotonic() - started
        finally:
            queue = lease.release()
        phases[phase] = dict(seconds=elapsed, attempts=attempts, results=products,
                             queue_uncontended_sec=queue["waited_sec"])
        print(session.name, "primary", phase, round(elapsed, 3), "calls", len(attempts), flush=True)
    cold, warm = phases.values()
    return dict(scope="first_60s_each_track_isolated_lease", phases=phases,
                passed=len(cold["attempts"]) == 2 and not warm["attempts"] and cold["results"] == warm["results"])


def benchmark(session, out, groups, config, policy):
    replay = runpy.run_path(str(REPLAY))
    model = Path(config["transcription"]["model"]).expanduser().resolve()
    original = experiment.ROOT / "sessions" / session.name
    files = [[session / name for name in paths] for _, paths in groups]
    consumers = replay["replay_consumers"](session, files, original=original)
    tasks = [(digest, clip) for (digest, _), clips in zip(groups[:6], files[:6], strict=True)
             for clip in clips[:2]]
    for digest, clip in tasks:
        if cache.pcm_identity(clip)["sha256"] != digest:
            raise ValueError("benchmark PCM mismatch")
    runs = {}
    for phase in ("independent", "cold", "warm"):
        attempts = []

        producer = experiment.load_producer(protect_words=True)
        producer.run_whisper_cli_with_cpu_fallback = measured_decoder(attempts)
        decoder = experiment.MicroDecodes(producer, out, reuse=phase != "independent")
        aliases = out / phase
        aliases.mkdir(parents=True, exist_ok=False)
        rows = []
        started = time.monotonic()
        for i, (digest, clip) in enumerate(tasks):
            base = aliases / f"clip_{i:03d}"
            command = replay["micro_command"](clip, base, model, config, policy)
            result = decoder.materialize(command, base, force=False)
            transcript = load(base.with_suffix(".json"))["transcription"]
            rows.append(dict(clip=str(clip.relative_to(session)), pcm=digest,
                             relative_sha256=artifacts.content_sha256(transcript),
                             hit=result["cache_hit"], key=result.get("decode_key"),
                             metrics=result["call_metrics"]))
        elapsed = time.monotonic() - started
        calls = sum(m["started"] for m in attempts)
        hits = sum(r["hit"] for r in rows)
        runs[phase] = dict(seconds=elapsed, calls=calls, hits=hits, attempts=attempts, rows=rows)
        artifacts.atomic_write_json(out / f"{phase}.json", runs[phase])
        print(out.name, phase, f"{elapsed:.3f}s", "calls", calls, "hits", hits, flush=True)
    independent, cold, warm = (runs[name] for name in ("independent", "cold", "warm"))
    checks = {
        "six_pairs": len(tasks) == 12 and len(set(d for d, _ in tasks)) == 6,
        "decodes": [r["calls"] for r in runs.values()] == [12, 6, 0],
        "hits": [r["hits"] for r in runs.values()] == [0, 6, 12],
        "keys": all(row["key"] and row["key"] == other["key"]
                    for row, other in zip(cold["rows"], warm["rows"], strict=True)),
        "exact": all(a["relative_sha256"] == b["relative_sha256"] == c["relative_sha256"]
                     for a, b, c in zip(*(run["rows"] for run in runs.values()), strict=True)),
        "cold": cold["seconds"] <= 0.8 * independent["seconds"],
        "warm": warm["seconds"] <= 0.5 * independent["seconds"],
    }
    return dict(runs=runs, checks=checks, replay=consumers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["inventory", "development", "holdout"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--development-sha256", help="locked digest of private/runs/.../development.json")
    parser.add_argument("--development", type=Path)
    args = parser.parse_args()
    work = PRIVATE.resolve()
    out = args.out.resolve()
    if work != PRIVATE or out.parent != work / "runs" or out.exists():
        parser.error("use a new run directory under private/runs")
    os.umask(0o077)
    freeze = work / "freeze.json"
    manifest = load(freeze)
    config = load(experiment.ROOT / "murmurmark.config.json")
    policy = resolve_resource_policy(
        manifest["processing"]["resource_profile"], manifest["processing"]["max_compute_threads"])
    resources = apply_resource_policy(policy)
    development = ("A", "B", "D1", "D2")
    if set(manifest["sessions"]) != {*development, "C"} or len(
            {s["id"] for s in manifest["sessions"].values()}) != 5:
        raise ValueError("invalid split")
    files = [Path(__file__), Path(experiment.__file__), experiment.PRODUCER, REPLAY,
             Path(artifacts.__file__), experiment.ROOT / "scripts/murmurmark_deadline.py",
             Path(cache.__file__), Path(timeline.__file__),
             experiment.ROOT / "scripts/murmurmark_processing_lease.py", freeze]
    revision = {f.name: cache.digest(f) for f in files}
    if args.stage == "holdout":
        prior = args.development.resolve() if args.development else None
        if (not prior or prior.parent.parent != work / "runs" or prior.name != "development.json"
                or not args.development_sha256 or cache.digest(prior) != args.development_sha256):
            parser.error("holdout requires an intact development report and digest")
        previous = load(prior)
        if (previous["identity"] != revision or set(previous["sessions"]) != set(development)
                or not previous["split_integrity_passed"]
                or any("timeline" not in previous["sessions"][label] for label in ("A", "B"))):
            parser.error("candidate changed or development evidence incomplete")
        labels = ("C",)
    else:
        labels = development
    out.mkdir(parents=True, exist_ok=False)
    artifacts.atomic_write_json(out / "lock.json", dict(identity=revision, stage=args.stage,
                                development_sha256=args.development_sha256, labels=labels))
    verify(work, manifest, labels)
    stock = experiment.load_producer(protect_words=False)
    candidate = experiment.load_producer(protect_words=True)
    result = {}
    for label in labels:
        session = work / "inputs" / manifest["sessions"][label]["id"]
        words = compare_words(session, stock, candidate)
        result[label] = dict(words=words)
        if label in ("A", "B", "C"):
            result[label]["inventory"] = inventory(session)
            if args.stage != "inventory":
                result[label]["primary"] = primary(session, out / label / "primary", config, policy)
                result[label]["benchmark"] = benchmark(session, out / label, result[label]["inventory"]["groups"],
                                                       config, policy)
                result[label]["timeline"] = timeline.replay_timeline(session, out / label / "timeline", config, policy)
                artifacts.atomic_write_json(out / label / "measurement.json", result[label])
        print(label, "prefixes", words["shortened"], "restored", words["restored"],
              "missing nearby", words["not_found_nearby"], "regressions", len(words["regressions"]),
              flush=True)
    verify(work, manifest, manifest["sessions"] if args.stage == "holdout" else labels)
    if revision != {f.name: cache.digest(f) for f in files}:
        raise ValueError("experiment changed during replay")
    passed = all(not r["words"]["regressions"] for r in result.values())
    if args.stage != "holdout":
        passed &= (sum(r["words"]["shortened"] for r in result.values()) == 40
                   and sum(r["words"]["not_found_nearby"] for r in result.values()) == 8)
    with (out / f"{args.stage}.json").open("x", encoding="utf-8") as f:
        json.dump(dict(identity=revision, sessions=result, split_integrity_passed=passed, resources=resources,
                       development_sha256=args.development_sha256, production_decision="DO_NOT_PROMOTE",
                       scope="bounded_producer_evidence_only"),
                  f, ensure_ascii=False, indent=2)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
