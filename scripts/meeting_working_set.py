"""Bounded cleanup of reproducible primary-ASR PCM; never raw or review evidence."""

from __future__ import annotations

from contextlib import contextmanager
import fcntl
import importlib.util
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
import wave
from typing import Any, Callable, Iterator

import authoritative_asr_cache as cache


SPEC = importlib.util.spec_from_file_location(
    "working_set_compaction", Path(__file__).with_name("compact-derived-artifacts.py")
)
assert SPEC is not None and SPEC.loader is not None
compaction = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compaction)
SCHEMA = "murmurmark.meeting_working_set_cleanup/v1"
RECEIPT = "derived/retention/working_set_cleanup.json"
RAW_CACHE = "derived/transcript-simple/whisper-cpp/raw"
CHUNK_NAME = re.compile(r"\d{4,}_\d{6,}s\.wav\Z")


def write_receipt(path: Path, payload: dict[str, Any]) -> None:
    cache.atomic_write_json(path, payload)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def safe_path(session: Path, path: Path) -> bool:
    try:
        relative = path.relative_to(session)
    except ValueError:
        return False
    return ".." not in relative.parts and not any(
        (session / Path(*relative.parts[:index])).is_symlink()
        for index in range(1, len(relative.parts) + 1)
    )


def chunk_path(session: Path, path: Path) -> bool:
    return (
        safe_path(session, path)
        and path.parent in {session / RAW_CACHE / "chunks" / track for track in ("mic", "remote")}
        and CHUNK_NAME.fullmatch(path.name) is not None
    )


def source_path(session: Path, value: str) -> Path | None:
    path = Path(value)
    if not path.is_absolute():
        path = session / path
    parents = {session / "derived/asr", session / "derived/transcript-simple/whisper-cpp/prepared-audio"}
    return path if path.parent in parents and safe_path(session, path) and path.is_file() else None


def source_matches(path: Path, identity: dict[str, Any], checked: dict) -> bool:
    stat = path.stat()
    key = (str(path), stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    if key not in checked:
        checked[key] = compaction.sha256_file(path)
    return stat.st_size == identity.get("bytes") and checked[key] == identity.get("sha256")


def validate_reconstructed_chunk(base: Path, source: Path, identity: dict, *,
                               file_sha256: str | None = None, restore: bool = False) -> tuple[bool, str]:
    # Exercise the unchanged strict cache validator against exact, regenerated PCM.
    # The source, cache metadata and inference outputs are never rewritten.
    with tempfile.TemporaryDirectory(prefix="murmurmark-working-set-", dir=base.parent if restore else None) as temporary:
        restored = Path(temporary) / base.name
        for suffix in (".json", ".meta.json"):
            shutil.copyfile(base.with_suffix(suffix), restored.with_suffix(suffix))
        window = identity["window"]
        cache.slice_pcm_wav(source, restored.with_suffix(".wav"),
                            int(window["clip_start_sample"]), int(window["clip_end_sample"]))
        valid, reason, _ = cache.validate_chunk_cache(restored, identity)
        if valid and file_sha256 and compaction.sha256_file(restored.with_suffix(".wav")) != file_sha256:
            return False, "reconstructed_file_sha256_mismatch"
        if valid and restore:
            # Publish only into an absent name; never overwrite a concurrent reconstruction.
            os.link(restored.with_suffix(".wav"), base.with_suffix(".wav"))
        return valid, reason


def validate_compacted_chunk(
    session: Path, base: Path, identity: dict, checked_sources: dict | None = None,
) -> tuple[bool, str]:
    """Validate intentionally missing PCM from retained audio, not from a receipt alone."""
    try:
        wav = base.with_suffix(".wav")
        receipt_path = session / RECEIPT
        if not chunk_path(session, wav) or not safe_path(session, receipt_path):
            return False, "unsafe_compacted_chunk_path"
        receipt = compaction.read_json(receipt_path) or {}
        if receipt.get("schema") != SCHEMA:
            return False, "pcm_compaction_receipt_missing"
        proof = receipt.get("chunks", {}).get(str(wav.relative_to(session))) or {}
        if proof.get("identity_sha256") != cache.content_sha256(identity):
            return False, "compacted_chunk_identity_mismatch"
        source_identity = proof.get("source") or {}
        source = source_path(session, str(source_identity.get("path") or ""))
        if source is None or not source_matches(source, source_identity, checked_sources if checked_sources is not None else {}):
            return False, "compacted_chunk_source_changed_or_missing"
        for suffix in (".json", ".meta.json"):
            if not safe_path(session, base.with_suffix(suffix)):
                return False, "unsafe_compacted_chunk_metadata"
        valid, reason = validate_reconstructed_chunk(base, source, identity)
        return valid, "exact_reconstructed_pcm_and_integrity_match" if valid else reason
    except (OSError, ValueError, KeyError, TypeError, EOFError, wave.Error, AttributeError):
        return False, "compacted_chunk_reconstruction_failed"


@contextmanager
def processing_idle_lock(sessions_root: Path) -> Iterator[None]:
    # Nonblocking: cleanup never waits behind another session's heavy pipeline.
    path = sessions_root / ".murmurmark-processing/lease.lock"
    if not safe_path(sessions_root, path):
        raise RuntimeError("unsafe_processing_lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def cleanup_after_meeting(
    session: Path, project_home: Path, *, result: str, keep_debug: bool,
    budget_sec: float = 15.0, interrupted: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """Caller owns lifecycle.lock and has verified the terminal transcript/raw state."""
    started = time.monotonic()
    summary: dict[str, Any] = {"status": "not_attempted", "deleted_files": 0, "deleted_bytes": 0}
    receipt: dict[str, Any] = {"schema": SCHEMA, "chunks": {}}
    receipt_path = session / RECEIPT

    def expired() -> bool:
        return interrupted() or time.monotonic() - started >= budget_sec

    def execute() -> None:
        if result not in {"ready", "ready_with_review"}:
            summary["status"] = "skipped_incomplete"
            return
        if keep_debug:
            summary["status"] = "skipped_debug"
            return
        sessions_root = project_home / "sessions"
        if (session.is_symlink() or sessions_root.is_symlink() or session.parent != sessions_root
                or not safe_path(session, receipt_path)):
            summary["status"] = "skipped_unsafe_path"
            return
        pins, _ = compaction.discover_pins(
            sessions_root, [], strict=True, project_home=project_home,
        )
        if session.name in pins:
            summary["status"] = "skipped_pinned"
            return
        with processing_idle_lock(sessions_root), compaction.compaction_lock(session):
            session_data = compaction.read_json(session / "session.json") or {}
            raw, raw_errors = compaction.raw_files(session, session_data)
            if raw_errors or session_data.get("status") not in {"completed", "completed_with_warnings"}:
                summary["status"] = "skipped_capture_unavailable"
                return
            if compaction.pipeline_blockers(session, allow_active_lifecycle=True):
                summary["status"] = "skipped_active_pipeline"
                return
            selected, _ = compaction.selected_paths(session)
            if not compaction.has_selected_transcript(selected):
                summary["status"] = "skipped_transcript_missing"
                return
            protected = [compaction.path_identity(path, session, hash_content=True) for path in selected]
            existing = compaction.read_json(receipt_path) or {}
            if existing.get("schema") == SCHEMA and isinstance(existing.get("chunks"), dict):
                receipt["chunks"] = existing["chunks"]
            checked: dict = {}
            summary["status"] = "nothing_to_do"
            for track in ("mic", "remote"):
                directory = session / RAW_CACHE / "chunks" / track
                report_path = directory / "chunk_cache_report.json"
                if not safe_path(session, report_path):
                    continue
                report = compaction.read_json(report_path) or {}
                if (report.get("schema") != "murmurmark.whisper_cpp_chunk_cache_report/v2"
                        or report.get("status") != "completed"
                        or not report.get("chunks_total")
                        or report.get("chunks_total") != report.get("chunks_completed")):
                    continue
                source_info = report.get("source_audio") or {}
                source = source_path(session, str(source_info.get("path") or ""))
                if expired():
                    summary["status"] = "partial_budget"
                    break
                if source is None:
                    continue
                source_id = {"path": str(source.relative_to(session)), "bytes": source_info.get("size"),
                             "sha256": source_info.get("sha256")}
                if not source_matches(source, source_id, checked):
                    continue
                for wav in sorted(directory.glob("*.wav")):
                    if expired():
                        summary["status"] = "partial_budget"
                        break
                    base = wav.with_suffix("")
                    if not chunk_path(session, wav) or any(
                        not safe_path(session, base.with_suffix(suffix)) for suffix in (".json", ".meta.json")
                    ):
                        continue
                    meta = compaction.read_json(base.with_suffix(".meta.json")) or {}
                    identity = meta.get("identity")
                    if not isinstance(identity, dict):
                        continue
                    valid, _, _ = cache.validate_chunk_cache(base, identity)
                    if not valid:
                        continue
                    valid, _ = validate_reconstructed_chunk(base, source, identity)
                    if not valid:
                        continue
                    relative = str(wav.relative_to(session))
                    receipt["chunks"][relative] = {"identity_sha256": cache.content_sha256(identity), "source": source_id}
                    # Persist recovery proof before unlink, including interruption between the two.
                    write_receipt(receipt_path, receipt)
                    size = wav.stat().st_size
                    if not safe_path(session, wav):
                        raise RuntimeError("chunk_path_changed")
                    wav.unlink()
                    summary["status"] = "applied"
                    summary["deleted_files"] += 1
                    summary["deleted_bytes"] += size
            failures = compaction.compare_identities(session, raw + protected)
            summary["verification_passed"] = not failures
            if failures:
                summary.update(status="verification_failed", failures=failures)

    try:
        execute()
    except BlockingIOError:
        summary["status"] = "skipped_busy"
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, EOFError, wave.Error) as error:
        summary.update(status="partial_error" if summary["deleted_files"] else "failed_soft", reason=str(error))
    summary["elapsed_sec"] = round(time.monotonic() - started, 3)
    if receipt["chunks"] and safe_path(session, receipt_path):
        try:
            receipt.update(summary, updated_at=compaction.now())
            write_receipt(receipt_path, receipt)
            summary["manifest"] = str(receipt_path)
        except OSError as error:
            summary.update(status="failed_soft", reason=str(error))
    return summary
