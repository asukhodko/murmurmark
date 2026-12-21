"""Candidate relative-decode cache; not wired into the frozen production ASR."""

from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import platform
import re
import shutil
import tempfile
import threading
import time
import uuid
import wave
from pathlib import Path
from typing import Any, Callable

import authoritative_asr_cache as artifacts
from murmurmark_deadline import ActionStopped, BUDGET_EXIT, check_deadline


SCHEMA = "murmurmark.micro_asr_decode_cache/v1"
SUFFIXES = (".json", ".txt", ".score.txt", ".run.log")
MAX_LOCK_WAIT_SEC = 120.0
_identities: dict[tuple[Any, ...], str] = {}
_identity_lock = threading.Lock()


def digest(path: Path) -> str:
    checksum = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def file_identity(path: Path) -> str:
    path = path.resolve()
    stat = path.stat()
    key = (str(path), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    with _identity_lock:
        if key not in _identities:
            _identities[key] = digest(path)
        return _identities[key]


def pcm_identity(path: Path) -> dict[str, Any]:
    try:
        stream = wave.open(str(path), "rb")
    except (wave.Error, EOFError) as error:
        raise ValueError("invalid prepared micro-ASR PCM") from error
    with stream as audio:
        result = {
            "rate": audio.getframerate(), "channels": audio.getnchannels(),
            "sample_width": audio.getsampwidth(), "frames": audio.getnframes(),
            "compression": audio.getcomptype(),
        }
        checksum = hashlib.sha256()
        frames = 0
        while block := audio.readframes(65536):
            checksum.update(block)
            frames += len(block) // (audio.getnchannels() * audio.getsampwidth())
        if frames != audio.getnframes():
            raise ValueError("incomplete prepared micro-ASR PCM")
        result["sha256"] = checksum.hexdigest()
        return result


def valid_decode(decoded: Any) -> bool:
    return (
        isinstance(decoded, dict) and isinstance(decoded.get("transcription"), list)
        and all(isinstance(row, dict) and isinstance(row.get("text"), str)
                and isinstance(row.get("offsets"), dict)
                and all(isinstance(row["offsets"].get(key), (int, float))
                        and not isinstance(row["offsets"][key], bool)
                        and math.isfinite(row["offsets"][key]) for key in ("from", "to"))
                and 0 <= row["offsets"]["from"] <= row["offsets"]["to"]
                for row in decoded["transcription"])
    )


def runtime_files(executable: Path, model: Path) -> dict[str, str]:
    # Homebrew can upgrade ggml independently of the CLI. Core ML can load
    # the unquantized encoder bundle for a quantized model.
    binary = executable.resolve()
    dirs = {binary.parent, binary.parent.parent / "lib"}
    for parent in binary.parents:
        if parent.name == "Cellar":
            dirs.add(parent.parent / "opt/ggml/lib")
    for name in ("DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH", "GGML_METAL_PATH_RESOURCES"):
        dirs.update(Path(p) for p in os.environ.get(name, "").split(os.pathsep) if p)
    paths = {f for directory in dirs for pattern in ("libggml*.dylib", "libwhisper*.dylib", "ggml*.metal*")
             for f in directory.glob(pattern) if f.is_file()}
    for stem in {model.stem, re.sub(r"-q\d+_[\w]+$", "", model.stem)}:
        for suffix in ("-encoder.mlmodelc", "-encoder-openvino.xml", "-encoder-openvino.bin"):
            sidecar = model.with_name(stem + suffix)
            if sidecar.is_dir():
                paths.update(p for p in sidecar.rglob("*") if p.is_file())
            elif sidecar.is_file():
                paths.add(sidecar)
    return {str(p): file_identity(p) for p in sorted(paths)}


def decode_config(command: list[str], pcm: dict[str, Any]) -> dict[str, Any]:
    for flag in ("--model", "--file", "--output-file"):
        if command.count(flag) != 1 or command[-1] == flag:
            raise ValueError(f"expected a single {flag} argument")
    options = []
    input_files = {}
    index = 1
    while index < len(command):
        if command[index] in {"--prompt-file", "--vad-model", "--grammar-file"}:
            flag = command[index]
            if flag in input_files or index + 1 == len(command):
                raise ValueError(f"ambiguous {flag}")
            input_files[flag] = file_identity(Path(command[index + 1]))
            index += 2
        elif command[index] == "--prompt":
            options.extend(["--prompt", hashlib.sha256(command[index + 1].encode()).hexdigest()])
            index += 2
        elif command[index] in {"--file", "--output-file", "--model"}:
            index += 2
        else:
            options.append(command[index])
            index += 1
    executable = Path(shutil.which(command[0]) or command[0])
    model = Path(command[command.index("--model") + 1])
    return {
        "schema": SCHEMA, "pcm": pcm,
        "model_sha256": file_identity(model),
        "executable_sha256": file_identity(executable),
        "runtime": [platform.system(), platform.release(), platform.machine()],
        "runtime_files": runtime_files(executable, model),
        "options": options,
        "input_files": input_files,
        "environment": {key: hashlib.sha256(os.fsencode(value)).hexdigest() for key, value in sorted(os.environ.items())
                        if key.startswith(("GGML_", "WHISPER_", "DYLD_", "ACCELERATE_"))
                        or key in {"OMP_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "OPENBLAS_NUM_THREADS",
                                   "MKL_NUM_THREADS", "BLIS_NUM_THREADS", "NUMEXPR_NUM_THREADS"}},
    }


def valid_entry(directory: Path, key: str) -> dict[str, Any] | None:
    try:
        payload = json.loads((directory / "completion.json").read_text())
        if not isinstance(payload, dict) or payload.get("schema") != SCHEMA or payload.get("decode_key") != key:
            return None
        identity = payload.pop("completion_sha256", None)
        if not identity or artifacts.content_sha256(payload) != identity:
            return None
        payload["completion_sha256"] = identity
        config = payload.get("config")
        if not isinstance(config, dict) or hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest() != key:
            return None
        files = payload["artifacts"]
        if not isinstance(files, dict) or ".json" not in files or not isinstance(payload.get("execution"), dict):
            return None
        # A CPU fallback is not evidence for the requested GPU configuration.
        execution_mode = payload["execution"].get("mode")
        if execution_mode != "default" and not (execution_mode == "cpu" and "--no-gpu" in config["options"]):
            return None
        generation = str(payload.get("generation") or "")
        if not re.fullmatch("[0-9a-f]{32}", generation):
            return None
        source = directory / generation
        if source.is_symlink() or (directory / "completion.json").is_symlink():
            return None
        for suffix, checksum in files.items():
            if (suffix not in SUFFIXES or (source / f"decode{suffix}").is_symlink()
                    or digest(source / f"decode{suffix}") != checksum):
                return None
        decoded = json.loads((source / "decode.json").read_text())
        if not valid_decode(decoded):
            return None
        return payload
    except (OSError, ValueError, KeyError, TypeError):
        return None


def materialize(
    command: list[str], output_base: Path, *, force: bool,
    decode: Callable[[list[str], Path], dict[str, Any]],
    cache_root: Path | None = None,
) -> dict[str, Any]:
    check_deadline()
    pcm = pcm_identity(Path(command[command.index("--file") + 1]))
    config = decode_config(command, pcm)
    key = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    cache = cache_root or output_base.parent / ".decode-cache-v1"
    cache.mkdir(parents=True, exist_ok=True)
    output_base.parent.mkdir(parents=True, exist_ok=True)
    entry = cache / key
    if cache.is_symlink() or entry.is_symlink() or (cache / f"{key}.lock").is_symlink():
        raise ValueError("unexpected link in decode cache")
    waiting_started = time.monotonic()
    decode_elapsed = 0.0
    # flock also serializes independent processes; interrupted owners release it.
    with (cache / f"{key}.lock").open("a") as lock:
        while True:
            check_deadline()
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() - waiting_started >= MAX_LOCK_WAIT_SEC:
                    raise ActionStopped(BUDGET_EXIT)
                time.sleep(0.05)
        check_deadline()
        lock_wait = time.monotonic() - waiting_started
        if decode_config(command, pcm_identity(Path(command[command.index("--file") + 1]))) != config:
            raise ValueError("micro-ASR inputs changed while waiting for cache lock")
        payload = None if force else valid_entry(entry, key)
        hit = payload is not None
        if payload is None:
            with tempfile.TemporaryDirectory(prefix=f".{key}.", dir=cache) as temporary:
                stage = Path(temporary)
                staged_base = stage / "decode"
                invocation = list(command)
                invocation[invocation.index("--output-file") + 1] = str(staged_base)
                decode_started = time.monotonic()
                execution = decode(invocation, staged_base.with_suffix(".run.log"))
                decode_elapsed = time.monotonic() - decode_started
                decoded = json.loads(staged_base.with_suffix(".json").read_text())
                if not valid_decode(decoded):
                    raise ValueError("Whisper produced an incomplete micro-ASR result")
                check_deadline()
                if decode_config(command, pcm_identity(Path(command[command.index("--file") + 1]))) != config:
                    raise ValueError("micro-ASR inputs changed during decoding")
                generation = uuid.uuid4().hex
                payload = {
                    "schema": SCHEMA, "decode_key": key, "config": config,
                    "generation": generation,
                    "execution": execution,
                    "artifacts": {suffix: digest(staged_base.with_suffix(suffix))
                                  for suffix in SUFFIXES if staged_base.with_suffix(suffix).is_file()},
                }
                payload["completion_sha256"] = artifacts.content_sha256(payload)
                entry.mkdir(parents=True, exist_ok=True)
                os.replace(stage, entry / generation)
                try:
                    artifacts.atomic_write_json(entry / "completion.json", payload)
                except BaseException:
                    shutil.rmtree(entry / generation)
                    raise
                for old in entry.iterdir():
                    if (old.is_dir() and not old.is_symlink() and old.name != generation
                            and re.fullmatch("[0-9a-f]{32}", old.name)):
                        shutil.rmtree(old)
        source = entry / str(payload.get("generation") or "")
        check_deadline()
        # JSON is the consumer's completion marker. Publish it after sidecars.
        for suffix in (*SUFFIXES[1:], SUFFIXES[0]):
            destination = output_base.with_suffix(suffix)
            if suffix not in payload["artifacts"]:
                destination.unlink(missing_ok=True)
                continue
            temporary = destination.with_name(f".{destination.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            try:
                shutil.copyfile(source / f"decode{suffix}", temporary)
                os.replace(temporary, destination)
            finally:
                temporary.unlink(missing_ok=True)
        execution = dict(payload["execution"])
        if hit:
            execution = {"mode": "slice_content_cache", "original_execution": execution}
        execution.update({"decode_key": key, "pcm_sha256": pcm["sha256"],
                          "cached_output_base": str(source / "decode"), "cache_hit": hit})
        execution["call_metrics"] = {
            "scope": "current_cache_consumer", "decode_callback_invocations": 0 if hit else 1,
            "lock_wait_sec": round(lock_wait, 6), "decode_callback_sec": round(decode_elapsed, 6),
            # A callback can retry a failed GPU call on CPU. Do not invent the
            # number of actual model calls when the backend does not report it.
            "model_invocations": 0 if hit else payload["execution"].get("model_invocations"),
        }
        return execution
