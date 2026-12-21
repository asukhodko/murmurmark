#!/usr/bin/env python3
"""Gate capture on disk reserve. Run bounded, resumable archiving after capture starts."""

from __future__ import annotations

import argparse
from collections import Counter
import importlib.util
import os
import signal
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


GIB = 1024**3
CLEANUP_BUDGET_SEC = 15.0
MAINTENANCE_BUDGET_SEC = 120.0
RETRY_SEC = 3600
SCRIPT = Path(__file__).with_name("compact-derived-artifacts.py")
SPEC = importlib.util.spec_from_file_location("murmurmark_compaction", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
compaction = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compaction)
RETENTION_AGE = compaction.RETENTION_AGE


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture-out", type=Path, required=True)
    parser.add_argument("--sessions-root", type=Path, required=True)
    parser.add_argument("--maintenance", action="store_true")
    return parser.parse_args()


def free_space(path: Path, usage: Callable[[Path], Any]) -> tuple[int, int]:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    result = usage(probe)
    return int(result.total), int(result.free)


def compaction_args(session: Path, mode: str) -> argparse.Namespace:
    return argparse.Namespace(
        action="apply",
        target=str(session),
        mode=mode,
        out=None,
        include_pinned=False,
        confirm_delete_derived_media=True,
        confirm_delete_raw=mode == compaction.TRANSCRIPT_ONLY_MODE,
        require_successful_export=False,
        export_manifest=None,
        allow_active_lifecycle=False,
    )


def eligible_ended_at(session: Path, capture_out: Path, pins: set[str], cutoff: datetime) -> datetime | None:
    if (
        not session.is_dir() or session.is_symlink() or session.name.startswith(("_", "."))
        or session.name in pins or session.resolve() == capture_out
        or (session / "session.json").is_symlink()
        or (session / "audio").is_symlink() or (session / "derived").is_symlink()
        or (session / "derived/retention").is_symlink()
    ):
        return None
    payload = compaction.read_json(session / "session.json")
    if payload is None or payload.get("status") not in {"completed", "completed_with_warnings"}:
        return None
    health = payload.get("health") or {}
    if (not isinstance(health, dict) or health.get("partial") or health.get("explicit_stop") is False
            or health.get("summary") not in {None, "ok", "warning"} or payload.get("keep_debug_artifacts")
            or os.path.lexists(session / compaction.ARTIFACT_PIN)):
        return None
    ended_at = compaction.parse_datetime(payload.get("ended_at") or payload.get("stopped_at"))
    if ended_at is None or ended_at > cutoff:
        return None
    for relative, finished in (
        ("derived/meeting-lifecycle/state.json", {"ready", "ready_with_review"}),
        ("derived/pipeline-run/pipeline_run_state.json", {"passed", "completed", "deferred_budget_exhausted"}),
    ):
        path = session / relative
        if path.is_symlink():
            return None
        state = compaction.read_json(path)
        if path.exists() and state is None:
            return None
        if state is not None and (state.get("keep_debug_artifacts") or state.get("status") not in finished):
            return None
    if compaction.pipeline_blockers(session, False) or compaction.raw_files(session, payload)[1]:
        return None
    selected, _ = compaction.selected_paths(session)
    try:
        readable = any(path.name.startswith("transcript") and path.suffix == ".md"
                       and path.read_text(encoding="utf-8").strip() for path in selected)
    except (OSError, UnicodeError):
        return None
    return ended_at if readable else None


def old_sessions(root: Path, capture_out: Path, pins: set[str]) -> list[Path]:
    cutoff = datetime.now(timezone.utc) - RETENTION_AGE
    eligible = []
    for session in root.iterdir():
        try:
            ended_at = eligible_ended_at(session, capture_out, pins, cutoff)
            if (ended_at is None and not session.name.startswith(("_", "."))
                    and session.name not in pins and session != capture_out
                    and (session / "derived/retention/derived_compaction.pending.json").is_file()):
                recover_receipt(session, root)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        if ended_at is not None:
            eligible.append((ended_at, session))
    return [session for _, session in sorted(eligible, key=lambda row: (row[0], row[1].name))]


def recover_receipt(session: Path, root: Path) -> None:
    """Crash after all unlinks: finish verification only, never infer a remaining deletion."""
    directory = session / "derived/retention"
    pending = directory / "derived_compaction.pending.json"
    if pending.resolve() != pending:
        return
    try:
        with compaction.idle_session(session, root), compaction.compaction_lock(session):
            intent = compaction.read_json(pending) or {}
            if (intent.get("schema") != compaction.MANIFEST_SCHEMA or intent.get("session") != str(session)
                    or intent.get("mode") != compaction.TRANSCRIPT_ONLY_MODE or intent.get("status") != "eligible"
                    or not intent.get("raw_audio") or not intent.get("retained_outputs")
                    or compaction.absent_identity_failures(session, intent["raw_audio"])
                    or compaction.media_inventory(session)[0]
                    or compaction.compare_identities(session, intent["retained_outputs"])):
                return
            intent["status"] = "partial"
            receipt = compaction.verify_manifest(session, intent)
            if receipt["verification"]["passed"]:
                compaction.atomic_write_json(directory / "derived_compaction.json", receipt)
                pending.unlink()
    except (RuntimeError, BlockingIOError):
        return


def retry_key(session: Path) -> list:
    # Scheduling hint only. Never substitutes for proof under locks.
    pointer = "derived/transcript-rich/read-view-v1/selection.json"
    paths = ["session.json", "derived/meeting-lifecycle/state.json",
             "derived/pipeline-run/pipeline_run_state.json",
             "derived/readiness/session_readiness.json", "derived/outcome/outcome.json",
             "derived/readiness/review-plan/review_decisions.jsonl",
             "derived/readiness/review-plan/review_decisions_progress.json",
             "derived/readiness/review-plan/review_decisions.template.jsonl",
             Path(__file__).resolve().with_name("verify-transcript-read-view.py"),
             Path(__file__).resolve().with_name("transcript_read_view.py"),
             pointer,
             "derived/transcript-rich/speaker-resolved-default-v1/selection.json",
             "derived/transcript-rich/speaker-resolved-default-v1/provisional/selection.json"]
    selection = compaction.read_json(session / pointer) or {}
    generation = selection.get("generation")
    if isinstance(generation, str) and len(generation) == 64 and not set(generation) - set("0123456789abcdef"):
        paths.extend(f"derived/transcript-rich/read-view-v1/generations/{generation}/transcript.read.{suffix}"
                     for suffix in ("md", "json"))
    result = []
    for path in paths:
        try:
            stat = (session / path).lstat()
            result.append([stat.st_mtime_ns, stat.st_size])
        except OSError:
            result.append(None)
    return result


def recheck(session: Path, capture_out: Path, project_home: Path, manifest: dict) -> None:
    generation = manifest.get("verified_read_view_generation")
    proof = compaction.verified_read_view(session)
    if (proof[0] if proof else None) != generation:
        raise ValueError("publication_changed")
    if not proof and any(os.path.lexists(session / "derived/transcript-rich/speaker-resolved-default-v1" / path)
                         for path in ("selection.json", "provisional/selection.json")):
        raise ValueError("speaker_publication_not_bound")
    pins, _ = compaction.discover_pins(session.parent, [], strict=True, project_home=project_home)
    if eligible_ended_at(session, capture_out, pins, datetime.now(timezone.utc) - RETENTION_AGE) is None:
        raise ValueError("protection_changed")
    paths, warnings = compaction.selected_paths(session)
    retained = {row["path"] for row in manifest["retained_outputs"]}
    if warnings or any(p.resolve() != p or str(p.relative_to(session)) not in retained for p in paths):
        raise ValueError("selected_paths_changed")


def run_preflight(
    capture_out: Path,
    sessions_root: Path,
    *,
    usage: Callable[[Path], Any] = shutil.disk_usage,
    trigger_bytes: int | None = None,
    target_bytes: int | None = None,
    budget_sec: float = CLEANUP_BUDGET_SEC,
    monotonic: Callable[[], float] = time.monotonic,
    startup: bool = False,
) -> int:
    started = monotonic()
    capture_out = capture_out.expanduser().resolve()
    sessions_root = sessions_root.expanduser().absolute()
    root_is_symlink = sessions_root.is_symlink()
    sessions_root = sessions_root.resolve()
    total, before = free_space(capture_out.parent, usage)
    trigger = trigger_bytes if trigger_bytes is not None else min(50 * GIB, total // 10)
    target = target_bytes if target_bytes is not None else min(100 * GIB, total // 5)
    if startup and before >= trigger:
        if before < target:
            print("storage_preflight: target reserve not reached; recording may need more space", file=sys.stderr)
        return 0
    rows: list[dict[str, Any]] = []
    if (
        root_is_symlink
        or not sessions_root.is_dir()
        or capture_out.parent != sessions_root.resolve()
    ):
        print(
            "storage_preflight: automatic cleanup skipped outside the canonical sessions directory",
            file=sys.stderr,
        )
        return 2 if before < trigger else 0

    project_home = Path(__file__).resolve().parents[1]
    directory = sessions_root / "_reports/retention-compaction"
    checkpoint = directory / "recording_storage_queue.json"
    if directory.resolve() != directory or checkpoint.is_symlink():
        return 2 if before < trigger else 0
    queue = compaction.read_json(checkpoint) or {}
    retry = queue.get("blocked") if isinstance(queue.get("blocked"), dict) else {}
    pins: set[str] = set()
    sessions: list[Path] = []
    status = "completed"
    errors: list[str] = []
    try:
        pins, pin_sources = compaction.discover_pins(
            sessions_root, [], strict=True, project_home=project_home,
        )
        sessions = old_sessions(sessions_root, capture_out, pins)
        names = [s.name for s in sessions]
        retry = {k: v for k, v in retry.items() if k in names and isinstance(v, dict)}
        if queue.get("cursor") in names:
            pivot = names.index(queue["cursor"]) + 1
            sessions = sessions[pivot:] + sessions[:pivot]
    except Deadline:
        status = "partial_budget"
    except (OSError, ValueError) as error:
        status = "skipped_invalid_evidence"
        errors.append(str(error))
    if sessions:
        print(
            f"storage_preflight: {len(sessions)} old session(s); "
            "archiving audio including raw after 48h, keeping transcripts; pinned/debug work is excluded",
            flush=True,
        )
    free = before
    for session in sessions:
        row: dict[str, Any] = {"session_id": session.name, "mode": compaction.TRANSCRIPT_ONLY_MODE}
        last = retry.get(session.name, {})
        if (last.get("key") == retry_key(session) and isinstance(last.get("until"), (int, float))
                and time.time() < last["until"] <= time.time() + RETRY_SEC):
            rows.append({**row, "status": "skipped_backoff", "reason": last.get("reason")})
            continue
        if monotonic() - started >= budget_sec:
            status = "partial_budget"
            break
        retry.pop(session.name, None)
        # Commit the attempt first: cancellation in an expensive verifier must advance the queue.
        queue = {"cursor": session.name, "blocked": retry}
        compaction.atomic_write_json(checkpoint, queue)
        try:
            with compaction.idle_session(session, sessions_root):
                if eligible_ended_at(session, capture_out, pins, datetime.now(timezone.utc) - RETENTION_AGE) is None:
                    row["status"] = "skipped_changed_evidence"
                    rows.append(row)
                    continue
                args = compaction_args(session, compaction.TRANSCRIPT_ONLY_MODE)
                args.allow_active_lifecycle = True  # This worker owns lifecycle.lock above.
                args.before_delete = lambda manifest: recheck(session, capture_out, project_home, manifest)
                manifest, _ = compaction.process_session(
                    session, args, pins=pins, pin_sources=pin_sources,
                )
                application = manifest.get("application") or {}
                row.update(
                    status=manifest.get("status"),
                    deleted_bytes=int(application.get("deleted_bytes") or 0),
                    deleted_raw_bytes=int(application.get("deleted_raw_bytes") or 0),
                    verification_passed=(manifest.get("verification") or {}).get("passed") is True,
                    blockers=list((manifest.get("eligibility") or {}).get("blockers") or []),
                    failures=list((manifest.get("verification") or {}).get("failures") or []),
                )
                remaining = budget_sec - (monotonic() - started)
                if sys.platform == "darwin" and row["verification_passed"] and remaining > 0:
                    # Only spend spare startup time. Large backfills run outside capture.
                    try:
                        import retention_storage
                        packed = Counter()
                        with compaction.compaction_lock(session):
                            retention_storage.pack_archive(session, packed, True,
                                deadline=time.monotonic() + min(0.5, remaining))
                        row["diagnostic_storage"] = dict(packed)
                    except (ImportError, OSError, RuntimeError, ValueError, KeyError, TypeError,
                            subprocess.SubprocessError) as error:
                        row["diagnostic_storage"] = {"deferred": str(error)}
        except Deadline:
            row["status"] = "deferred_deadline"
            rows.append(row)
            status = "partial_budget"
            break
        except BlockingIOError:
            row["status"] = "skipped_busy"
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired) as error:
            row.update(status="failed", error=str(error))
        if row.get("status") == "blocked" and row.get("blockers"):
            retry[session.name] = {"key": retry_key(session), "until": time.time() + RETRY_SEC,
                                   "reason": row["blockers"]}
            compaction.atomic_write_json(checkpoint, queue)
        rows.append(row)
        _, free = free_space(capture_out.parent, usage)
        if startup and free >= trigger:
            break

    if status == "completed":
        if any(row["status"] in {"failed", "partial", "blocked", "reexpanded_or_invalid"} for row in rows):
            status = "partial_errors"
        elif any(row["status"].startswith("skipped_") for row in rows):
            status = "deferred"

    _, free = free_space(capture_out.parent, usage)
    report = {
        "schema": "murmurmark.recording_storage_preflight/v1",
        "policy": "transcript_only_after_48h",
        "status": status,
        "errors": errors,
        "budget_sec": budget_sec,
        "elapsed_sec": round(monotonic() - started, 3),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "capture_out": str(capture_out),
        "free_before_bytes": before,
        "free_after_bytes": free,
        "trigger_bytes": trigger,
        "target_bytes": target,
        "pinned_session_count": len(pins),
        "candidate_session_count": len(sessions),
        "deferred_count": len(sessions) - len(rows),
        "counts": dict(Counter(row["status"] for row in rows)),
        "sessions": rows,
    }
    for error in errors:
        print(f"storage_preflight: cleanup skipped: {error}", file=sys.stderr)
    report_path = sessions_root / "_reports/retention-compaction/recording_storage_preflight.json"
    try:
        compaction.atomic_write_json(report_path, report)
    except OSError as error:
        print(f"storage_preflight: could not write report: {error}", file=sys.stderr)
    deleted_bytes = sum(int(row.get("deleted_bytes") or 0) for row in rows)
    if sessions or errors or before < trigger:
        print(
            f"storage_preflight: {status}; reclaimed {deleted_bytes / GIB:.1f} GiB; "
            f"free now {free / GIB:.1f} GiB; report: {report_path}",
            flush=True,
        )
    if free < trigger:
        print(
            f"storage_preflight: not enough space for a reliable recording: {free / GIB:.2f} GiB free, "
            f"{trigger / GIB:.2f} GiB required. "
            "Inspect the report and free space manually; pinned/debug/active sessions were preserved.",
            file=sys.stderr,
        )
        return 2
    if free < target:
        print("storage_preflight: target reserve not reached; recording may need more space", file=sys.stderr)
    return 0


class Deadline(BaseException):
    pass


def handle_timeout(signum, frame):
    raise Deadline()


def main() -> int:
    args = parse_args()
    # A watchdog also owns the verifier's subprocess group. The worker's soft
    # deadline leaves time to finish a deletion receipt before the hard stop.
    budget = MAINTENANCE_BUDGET_SEC if args.maintenance else CLEANUP_BUDGET_SEC
    if not args.maintenance:
        total, free = free_space(args.capture_out.parent, shutil.disk_usage)
        if free >= min(50 * GIB, total // 10):
            if free < min(100 * GIB, total // 5):
                print("storage_preflight: target reserve not reached; recording may need more space", file=sys.stderr)
            return 0
    if os.environ.get("MURMURMARK_STORAGE_WORKER") == str(os.getppid()):
        signal.signal(signal.SIGALRM, handle_timeout)
        signal.signal(signal.SIGTERM, handle_timeout)
        signal.setitimer(signal.ITIMER_REAL, budget - 1.0)
        try:
            return run_preflight(args.capture_out, args.sessions_root, startup=not args.maintenance,
                                 budget_sec=budget - 1.0)
        except (Deadline, KeyboardInterrupt, OSError):
            return 75
    signal.signal(signal.SIGTERM, handle_timeout)
    worker = subprocess.Popen([sys.executable, *sys.argv], start_new_session=True,
                              env={**os.environ, "MURMURMARK_STORAGE_WORKER": str(os.getpid())})
    try:
        status = worker.wait(timeout=budget - 0.5)
    except (subprocess.TimeoutExpired, Deadline, KeyboardInterrupt):
        status = 75
    # A verifier may have its own children still running after its parent timed out.
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(worker.pid, sig)
        except ProcessLookupError:
            break
        except PermissionError:
            # Darwin can return EPERM for a group containing only an exited child.
            if worker.poll() is not None:
                break
            worker.send_signal(sig)
        if sig == signal.SIGTERM:
            time.sleep(0.1)
    worker.wait()
    if status in (0, 2):
        return status
    total, free = free_space(args.capture_out.parent, shutil.disk_usage)
    required = min(50 * GIB, total // 10)
    print(f"storage_preflight: maintenance deferred; {free / GIB:.2f} GiB free, "
          f"{required / GIB:.2f} GiB required", file=sys.stderr)
    return 2 if free < required else 0


if __name__ == "__main__":
    raise SystemExit(main())
