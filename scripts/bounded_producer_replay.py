"""Replay both timeline passes on frozen ASR. Never use this cache for actual inference."""
from __future__ import annotations

from collections import Counter
import contextlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from unittest.mock import patch

import authoritative_asr_cache as artifacts
import bounded_evidence_compute as experiment
import micro_asr_cache as cache
from murmurmark_deadline import check_deadline

ASR = Path("derived/transcript-simple/whisper-cpp")
PARTS = {"raw_segments": "segments", "candidate_utterances": "candidates",
         "role_decisions": "decisions", "clean_dialogue": "utterances"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def stage_session(source, target):
    target.mkdir(parents=True, exist_ok=False)
    for name in ("session.json", "events.jsonl", ASR / "raw/mic.json", ASR / "raw/remote.json"):
        (target / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / name, target / name)
    for name in ("derived/asr", "derived/preprocess", ASR / "prepared-audio"):
        if sys.platform == "darwin":
            # APFS clone, not a hard link. Never run a producer on the snapshot.
            subprocess.run(["/bin/cp", "-cpR", source / name, target / name], check=True)
        else:
            shutil.copytree(source / name, target / name)


def semantic(value, directory):
    # Only remove the execution receipt and rebase private file paths.
    if isinstance(value, dict):
        return {k: semantic(v, directory) for k, v in value.items() if k != "execution"}
    if isinstance(value, list):
        return [semantic(v, directory) for v in value]
    if isinstance(value, str) and value.startswith(str(directory) + "/"):
        return value[len(str(directory)):]
    return value


def fingerprint(session):
    products = {}
    for suffix in ("", ".shadow_v2"):
        for stem, key in PARTS.items():
            name = stem + suffix
            rows = read(session / ASR / "resolved" / (name + ".json"))[key]
            products[name] = artifacts.content_sha256(semantic(rows, session))
    return products


def saved_decodes(session):
    entries = {}
    for clip in sorted((session / ASR).glob("*/micro*/*.wav")):
        path = clip.with_suffix(".json")
        if not path.is_file():
            continue
        data = read(path)
        if not cache.valid_decode(data):
            continue
        identity = artifacts.content_sha256(cache.pcm_identity(clip))
        digest = artifacts.content_sha256(data["transcription"])
        if identity in entries and entries[identity][1] != digest:
            raise ValueError("conflicting saved decodes of identical PCM")
        entries[identity] = path, digest
    return entries


def run_pass(source, target, phase, entries, model, language, threads):
    check_deadline()
    if phase != "warm":
        stage_session(source, target)
    producer = experiment.load_producer(protect_words=phase != "stock")
    cli = [str(experiment.PRODUCER), str(target), "--skip-export", "--skip-transcribe",
           "--model", str(model), "--language", language, "--threads", str(threads),
           "--track-workers", "1", "--micro-asr-workers", "1", "--repair-profile", "shadow_v2"]
    replayed, selections = [], []
    original_read = producer.read_micro_reasr_text

    def replay(command, log):
        check_deadline()
        wav = Path(command[command.index("--file") + 1])
        key = artifacts.content_sha256(cache.pcm_identity(wav))
        if key not in entries:
            raise ValueError("no saved decode for " + key)
        saved, digest = entries[key]
        base = Path(command[command.index("--output-file") + 1])
        shutil.copyfile(saved, base.with_suffix(".json"))
        replayed.append({"pcm": key, "transcription": digest, "saved": str(saved.relative_to(source))})
        return {"mode": "default", "model_invocations": 0, "source": "frozen_replay_only"}

    def select(json_path, global_offset_ms, start_ms, end_ms):
        text, rows = original_read(json_path, global_offset_ms, start_ms, end_ms)
        selections.append(dict(consumer=json_path.name, offset=global_offset_ms, start=start_ms, end=end_ms,
                               words_sha256=artifacts.content_sha256([text, rows])))
        return text, rows

    producer.run_whisper_cli_with_cpu_fallback = replay
    producer.read_micro_reasr_text = select
    adapter = None
    if phase != "stock":
        adapter = experiment.MicroDecodes(producer, target, reuse=phase != "independent")
        # A saved fixture is not runtime proof. Segregate from live cache generations.
        adapter.cache = target / ".fixture-decodes"
    started = time.monotonic()
    with (target / f"{phase}.log").open("x") as log, contextlib.redirect_stdout(log), patch.object(sys, "argv", cli):
        if producer.main():
            raise ValueError("producer failed")
    elapsed = time.monotonic() - started
    calls = adapter.calls if adapter else []
    report = dict(phase=phase, elapsed_replay_sec=elapsed, real_model_invocations=0, saved=replayed,
                  calls=calls, selections=selections, products=fingerprint(target),
                  warnings=getattr(producer, "timing_warnings", []))
    artifacts.atomic_write_json(target / f"{phase}.json", report)
    print(target.parent.parent.name, phase, "selections", len(selections), "saved", len(replayed),
          "hits", sum(c["cache_hit"] for c in calls), flush=True)
    return report


def dialogue_delta(before, after, suffix):
    def dialogue(session):
        return read(session / ASR / "resolved" / f"clean_dialogue{suffix}.json")["utterances"]

    left, right = dialogue(before), dialogue(after)
    fields = ("source_track", "source_candidate_id", "role", "speaker_label")
    changed = []
    for i, (a, b) in enumerate(zip(left, right)):
        if any(a.get(k) != b.get(k) for k in (*fields, "start", "end", "text")):
            words = [re.sub(r"[^a-zа-яё0-9]", "", row["text"].lower()) for row in (a, b)]
            changed.append({"index": i, "before": a["id"], "after": b["id"],
                            "same_role_and_source": all(a[k] == b[k] for k in fields),
                            "same_start": a["start"] == b["start"], "end_delta": b["end"] - a["end"],
                            "kept_suffix": bool(words[0]) and words[1].endswith(words[0]),
                            "marked": bool(b["quality"].get("needs_review"))})
    return {"counts": [len(left), len(right)], "changes": changed,
            "review_flags": [sum(bool(u["quality"].get("needs_review")) for u in rows) for rows in (left, right)],
            "only_marked_extensions": len(left) == len(right) and all(
                d["same_role_and_source"] and d["same_start"] and d["end_delta"] >= 0
                and d["kept_suffix"] and d["marked"] for d in changed)}


def replay_timeline(source, out, config, policy):
    entries = saved_decodes(source)
    model = Path(config["transcription"]["model"]).expanduser().resolve()
    phases = {}
    for name in ("stock", "independent", "cold", "warm"):
        target = out / ("cold" if name == "warm" else name) / source.name
        phases[name] = run_pass(source, target, name, entries, model,
                                config["transcription"].get("language", "ru"), policy.asr_threads)
    stock, independent, cold, warm = phases.values()
    misses = Counter(c["decode_key"] for c in cold["calls"] if not c["cache_hit"])
    delta = {name: dialogue_delta(out / "stock" / source.name, out / "independent" / source.name, suffix)
             for name, suffix in (("current", ""), ("shadow", ".shadow_v2"))}
    checks = {
        "no_lost_turns": all(d["only_marked_extensions"] for d in delta.values()),
        "baseline_selections_preserved": stock["selections"] == independent["selections"],
        "all_consumers": bool(cold["calls"]) and all(len(p["calls"]) == len(p["selections"])
                                                       for p in (independent, cold, warm)),
        "selections_equal": independent["selections"] == cold["selections"] == warm["selections"],
        "products_equal": independent["products"] == cold["products"] == warm["products"],
        "cold_once": bool(misses) and max(misses.values()) == 1,
        "warm_zero": not warm["saved"] and all(c["cache_hit"] for c in warm["calls"]),
    }
    return {"scope": "producer_replay_not_runtime_qualification", "checks": checks, "delta": delta,
            "stock_differences": [k for k, v in stock["products"].items() if independent["products"][k] != v],
            "phases": {name: {"consumers": len(p["selections"]), "saved": len(p["saved"]),
                              "hits": sum(c["cache_hit"] for c in p["calls"])}
                       for name, p in phases.items()}}
