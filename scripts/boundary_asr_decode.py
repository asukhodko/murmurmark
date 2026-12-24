"""Bounded local witness decodes, independent of the authoritative ASR cache."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import tempfile
import time
import wave

import authoritative_asr_cache as artifacts
import micro_asr_cache as cache
import murmurmark_deadline as deadline


POLICY = "boundary_centered_recovery_v1"
MAX_CALL_SEC = 40
RESERVE_SEC = 3


@contextmanager
def limit(seconds):
    previous = os.environ.get(deadline.DEADLINE_ENV)
    remaining = deadline.remaining_seconds()
    if remaining is not None:
        seconds = min(seconds, remaining)
    os.environ[deadline.DEADLINE_ENV] = str(time.time() + seconds)
    try:
        deadline.check_deadline()
        yield
    finally:
        if previous is None:
            os.environ.pop(deadline.DEADLINE_ENV, None)
        else:
            os.environ[deadline.DEADLINE_ENV] = previous


def bounds(source, center_ms, radius_ms):
    with wave.open(str(source), "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
            raise ValueError("unexpected_prepared_format")
        start = max(0, (center_ms - radius_ms) * 16)
        end = min(wav.getnframes(), (center_ms + radius_ms) * 16)
        if not start < center_ms * 16 < end:
            raise ValueError("boundary_outside_pcm")
        return start, end


class Witness:
    def __init__(self, directory, binary, model, threads, seconds, *, replay=False):
        self.directory = directory
        self.binary = binary
        self.model = model
        self.threads = min(3, max(1, threads))
        self.stop = time.monotonic() + seconds
        self.replay = replay
        self.attempts = []

    def request(self, track, source, center_ms, radius_ms):
        started = time.monotonic()
        stats = {"track": track, "center_ms": center_ms, "radius_ms": radius_ms,
                 "invocations": 0, "hit": False, "audio_ms": 0}
        self.attempts.append(stats)
        try:
            with limit(min(MAX_CALL_SEC, self.stop - started - RESERVE_SEC)):
                result = self._decode(track, source, center_ms, radius_ms, stats)
                stats["status"] = "ok"
                return result
        except deadline.ActionStopped as error:
            if error.returncode != deadline.BUDGET_EXIT:
                raise
            stats["status"] = "budget_exhausted"
        except (OSError, EOFError, ValueError, RuntimeError, wave.Error, KeyError, TypeError) as error:
            stats["status"] = "witness_unavailable"
            stats["detail"] = type(error).__name__
        finally:
            stats["seconds"] = round(time.monotonic() - started, 6)
        return {"error": stats["status"]}

    def _decode(self, track, source, center_ms, radius_ms, stats):
        config = source["config"]
        identity = config["engine_identity"]
        if (cache.file_identity(self.binary) != identity["binary"]["sha256"]
                or cache.file_identity(self.model) != identity["model"]["sha256"]):
            raise ValueError("engine_changed")
        decode = config["decode_contract"]
        expected = artifacts.decode_contract(language=decode["language"], threads=self.threads,
                                            max_context=0, prompt=None, duration_ms=0)
        if decode != expected:
            raise ValueError("unsupported_decode_contract")
        start, end = bounds(source["path"], center_ms, radius_ms)
        namespace = {"policy": POLICY, "track": track, "start_sample": start, "end_sample": end,
                     "audio_prep": config["audio_prep"], "decode": decode, "engine": identity}
        directory = self.directory / artifacts.content_sha256(namespace)
        if directory.resolve() != directory:
            raise ValueError("unsafe_cache")
        stats["audio_ms"] = (end - start) / 16
        with tempfile.TemporaryDirectory(dir=self.directory.parent) as tmp:
            clip, output = Path(tmp) / "clip.wav", Path(tmp) / "witness"
            artifacts.slice_pcm_wav(source["path"], clip, start, end)
            command = [str(self.binary), "--model", str(self.model), "--language", decode["language"],
                       "--threads", str(self.threads), "--max-context", "0", "--output-json",
                       "--output-json-full", "--output-file", str(output), "--no-prints", "--log-score",
                       "--suppress-nst", "--suppress-regex", decode["suppress_regex"], "--file", str(clip)]

            def invoke(argv, log):
                if self.replay:
                    raise ValueError("replay_cache_miss")
                result = deadline.run_bounded(argv, cwd=Path(tmp))
                stats["invocations"] += int(result.get("started", True))
                if result["status"] == "interrupted":
                    raise KeyboardInterrupt
                if result["status"] == "budget_exhausted":
                    raise deadline.ActionStopped(deadline.BUDGET_EXIT)
                if result["returncode"] != 0:
                    raise RuntimeError("local_decoder_failed")
                return {"mode": "default", "model_invocations": 1}

            call = cache.materialize(command, output, force=False, decode=invoke, cache_root=directory)
            stats["hit"] = call["cache_hit"]
            payload = artifacts.read_json(output.with_suffix(".json"))
            if not cache.valid_decode(payload):
                raise ValueError("invalid_decode")
            return {**namespace, "pcm_sha256": call["pcm_sha256"], "decode_key": call["decode_key"],
                    "rows": payload["transcription"]}
