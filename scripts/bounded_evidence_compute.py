"""Laboratory producer for Bounded Evidence Compute v1, never imported by recording."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
from dataclasses import replace
from types import ModuleType

import micro_asr_cache as cache
from murmurmark_deadline import check_deadline

ROOT = Path(__file__).resolve().parents[1]
PRODUCER = ROOT / "scripts/transcribe-simple-whispercpp.py"


def load_producer(*, protect_words: bool) -> ModuleType:
    """Load an independent instance, leaving the qualified producer file untouched."""
    policy = json.loads((ROOT / "policies/speaker-preserving-neural-echo-production-v2.json").read_text())
    if hashlib.sha256(PRODUCER.read_bytes()).hexdigest() != policy["transcriber_runtime_sha256"]:
        raise ValueError("unqualified baseline transcriber")
    name = "bounded_candidate" if protect_words else "bounded_baseline"
    spec = importlib.util.spec_from_file_location(name, PRODUCER)
    if not spec or not spec.loader:
        raise ImportError(str(PRODUCER))
    producer = importlib.util.module_from_spec(spec)
    sys.modules[name] = producer
    spec.loader.exec_module(producer)
    if protect_words:
        protect_mic_splits(producer)
    return producer


def timing_problem(tokens: list[dict], start: int, end: int) -> str | None:
    last_start = last_end = start
    for token in tokens:
        left, right = token["start_ms"], token["end_ms"]
        if right < left:
            return "invalid_token_duration"
        if left < start or right > end:
            return "token_outside_parent"
        if left < last_start or right < last_end:
            return "nonmonotonic_tokens"
        last_start, last_end = left, right
    if tokens and not any(t["end_ms"] > t["start_ms"] for t in tokens):
        return "no_positive_span"
    return None


def protect_mic_splits(producer: ModuleType) -> None:
    original = producer.split_mic_row_if_needed
    producer.timing_warnings = []
    uncertain = {}

    def split(row, start_ms, end_ms, text):
        tokens = producer.word_tokens(row)
        # The baseline treats an explicit end of 0 as a missing value.
        source = (item for item in row.get("tokens") or []
                  if not str(item.get("text") or "").startswith("[_")
                  and producer.word_like_token(str(item.get("text") or "")))
        for token, item in zip(tokens, source, strict=True):
            if (item.get("offsets") or {}).get("to") == 0:
                token["end_ms"] = 0
        reason = timing_problem(tokens, start_ms, end_ms)
        if reason is None:
            parts = original(row, start_ms, end_ms, text)
            joined = " ".join(part[2] for part in parts)
            if producer.normalized_short(joined) == producer.normalized_short(text):
                for _, _, _, stats, part_tokens in parts:
                    # A zero-length subword need not invalidate neighbouring
                    # words, but cannot independently establish a speech bound.
                    positive = [t for t in part_tokens if t["end_ms"] > t["start_ms"]]
                    if len(positive) != len(part_tokens):
                        bounds = producer.token_confidence_stats_for_tokens(positive)
                        for key in ("token_confident_start_ms", "token_confident_end_ms"):
                            stats[key] = bounds[key]
                return parts
            reason = "split_changed_words"

        # Keep the original text at the parent's resolution. Do not repair a
        # backwards token by swapping/clipping times or infer a new local island.
        warning = {
            "track": "mic", "start_ms": start_ms, "end_ms": end_ms,
            "reason": reason, "resolution": "parent_only",
            "source_sha256": hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest(),
        }
        # A broken prefix does not invalidate the entire search window. Preserve
        # the parent's left edge and the last usable word's right edge for
        # seeking audio only. No token in this row is used to infer child text.
        previous = original(row, start_ms, end_ms, text)
        warning["changed_words"] = producer.normalized_short(" ".join(part[2] for part in previous)) != producer.normalized_short(text)
        if reason == "invalid_token_duration":
            valid = [t for t in tokens if start_ms <= t["start_ms"] < t["end_ms"] <= end_ms]
            if valid and not timing_problem(valid, start_ms, end_ms) and len(producer.split_tokens_on_gaps(valid)) == 1:
                warning["seek_end_ms"] = valid[-1]["end_ms"]
                if len(previous) == 1 and previous[0][1] == warning["seek_end_ms"] < end_ms:
                    warning["group_end_ms"] = previous[0][1]
        producer.timing_warnings.append(warning)
        uncertain[start_ms, end_ms, text] = warning
        stats = producer.token_confidence_stats_for_tokens(tokens)
        stats["token_confident_start_ms"] = stats["token_confident_end_ms"] = None
        return [(start_ms, end_ms, text, stats, [])]

    producer.split_mic_row_if_needed = split
    protect_search_windows(producer, uncertain)


def protect_search_windows(producer, uncertain):
    build = producer.build_candidates
    geometry = producer.timeline_repair_geometry
    decide = producer.decide_roles
    affected = {}

    def candidates(utterances, speaker_states, *args, **options):
        affected.clear()
        grouping = []
        by_id = {u.id: u for u in utterances}
        for u in utterances:
            warning = uncertain.get((u.start_ms, u.end_ms, u.raw_text))
            if u.source_track == "mic" and warning:
                affected[u.id] = warning
                if "group_end_ms" in warning:
                    u = replace(u, end_ms=warning["group_end_ms"])
            grouping.append(u)
        # Rebuild with the actual parents, not the acoustic grouping hints.
        return [producer.make_candidate(c.id, [by_id[i] for i in c.source_segments], speaker_states)
                if any(i in affected for i in c.source_segments) else c
                for c in build(grouping, speaker_states, *args, **options)]

    def windows(*, candidate, speaker_states, **options):
        result = geometry(candidate=candidate, speaker_states=speaker_states, **options)
        if not result or not any(i in affected for i in candidate.source_segments):
            return result
        if producer.state_action_intervals(
                candidate.start_ms, candidate.end_ms, speaker_states, {"pass_raw_local_only"}):
            return result
        hints = [affected[i] for i in candidate.source_segments if i in affected and "seek_end_ms" in affected[i]]
        if hints:
            search = [(h["start_ms"], h["seek_end_ms"]) for h in hints
                      if h["seek_end_ms"] - h["start_ms"] >= producer.LOCAL_ISLAND_MIN_MS]
            result["local_intervals"] = sorted(result["local_intervals"] + search)
            result["islands"] = producer.subtract_intervals(result["local_intervals"], result["guarded_blocks"])
        return result

    def decisions(candidates, mic_policy):
        result = decide(candidates, mic_policy)
        for item in result:
            row = item.candidate
            warnings = {k: affected[k]["reason"] for k in row.source_segments if k in affected}
            if warnings and item.final_role is not None:
                row.repair.update(timing_resolution="parent_only", token_timing_warnings=warnings)
                if row.repair.get("action") in {"split", "micro_reasr"} or any(
                        affected[k]["changed_words"] for k in warnings):
                    row.repair["needs_review"] = True
        return result

    producer.build_candidates = candidates
    producer.timeline_repair_geometry = windows
    producer.decide_roles = decisions


class MicroDecodes:
    """Intercept only the two micro paths in a private producer instance."""

    def __init__(self, producer, session: Path, *, reuse: bool):
        self.session = session.resolve()
        self.cache = self.session / "derived/transcript-simple/whisper-cpp/.decode-cache-v1"
        self.reuse = reuse
        self.producer = producer
        self.decode = producer.run_whisper_cli_with_cpu_fallback
        self.active = threading.local()
        self.calls = []
        self.publish_lock = threading.Lock()
        producer.run_whisper_cli_with_cpu_fallback = self.invoke
        producer.run_micro_reasr_current = self.consumer(producer.run_micro_reasr_current, "repair_dir")
        producer.materialize_micro_reasr = self.consumer(producer.materialize_micro_reasr, "micro_dir")

    def consumer(self, original, parameter):
        # A fresh directory avoids the legacy "JSON exists" and local-glob
        # shortcuts, including when a previous run left an incomplete alias.
        def request(**kwargs):
            root = Path(kwargs[parameter]).resolve()
            if not root.is_relative_to(self.session) or self.cache.resolve() != self.cache:
                raise ValueError("micro-ASR output escaped the session")
            if "session" in kwargs and kwargs["session"].resolve() != self.session:
                raise ValueError("different micro-ASR session")
            if "source" in kwargs and not kwargs["source"].resolve().is_relative_to(self.session):
                raise ValueError("different micro-ASR source")
            dest = root / "micro_reasr" if parameter == "repair_dir" else root
            if dest.resolve() != dest:
                raise ValueError("linked micro-ASR output")
            dest.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=root, prefix=".consumer-") as tmp:
                stage = Path(tmp)
                self.active.request = (bool(kwargs["force"]), dest)
                try:
                    text, meta = original(**{**kwargs, parameter: stage})
                finally:
                    del self.active.request
                if "json" not in meta:
                    return text, meta
                marker = Path(meta["json"])
                if not marker.is_relative_to(stage):
                    raise ValueError("unexpected consumer result")
                with self.publish_lock:
                    check_deadline()
                    for suffix in (".wav", *cache.SUFFIXES[1:], ".json"):
                        src = marker.with_suffix(suffix)
                        target = dest / src.name
                        if src.is_file():
                            os.replace(src, target)
                        else:
                            target.unlink(missing_ok=True)
                meta["json"] = str(dest / marker.name)
                return text, meta
        return request

    def invoke(self, command, log):
        request = getattr(self.active, "request", None)
        if request is None:
            return self.decode(command, log)
        force, dest = request
        base = Path(command[command.index("--output-file") + 1])
        if self.producer._WHISPER_FORCE_CPU_AFTER_GPU_CRASH and "--no-gpu" not in command:
            command = list(command)
            command.insert(command.index("--file"), "--no-gpu")
        result = self.materialize(command, base, force=force)
        self.calls.append({"consumer": str((dest / base.name).relative_to(self.session)), **result})
        return result

    def materialize(self, command, base, *, force):
        check_deadline()
        started = time.monotonic()
        invoked = False
        completed = None

        def run(args, log):
            nonlocal invoked, completed
            invoked = True
            result = self.decode(args, log)
            # The frozen callback retries exactly once on a GPU init crash.
            result.setdefault("model_invocations", 2 if result["mode"] == "cpu_fallback" else 1)
            # Keep this consumer's valid result even if the cache cannot
            # publish its manifest. The consumer directory is still private.
            stage = Path(args[args.index("--output-file") + 1])
            if stage != base:
                for suffix in cache.SUFFIXES:
                    if stage.with_suffix(suffix).is_file():
                        shutil.copyfile(stage.with_suffix(suffix), base.with_suffix(suffix))
            completed = result
            return result

        if self.reuse:
            try:
                return cache.materialize(command, base, force=force, decode=run, cache_root=self.cache)
            except OSError:
                if invoked and completed is None:
                    raise
                check_deadline()
        result = completed if completed is not None else run(command, base.with_suffix(".run.log"))
        if not cache.valid_decode(json.loads(base.with_suffix(".json").read_text())):
            raise ValueError("invalid independent micro-ASR decode")
        result.update(cache_hit=False, cache_bypassed=self.reuse, call_metrics={
            "model_invocations": result["model_invocations"], "decode_callback_invocations": 1,
            "decode_callback_sec": time.monotonic() - started, "lock_wait_sec": 0.0,
        })
        return result
