#!/usr/bin/env python3
"""Exercise recording-start archival only on synthetic sessions."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import fcntl
import importlib.util
import io
import itertools
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parent


def load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


preflight = load("recording_storage_preflight", "preflight-recording-storage.py")
fixtures = load("compaction_fixtures", "check-derived-compaction.py")
TRANSCRIPT = "derived/transcript-simple/whisper-cpp/resolved/transcript.reviewed_v1.md"
STATE = "derived/meeting-lifecycle/state.json"
PIPELINE = "derived/pipeline-run/pipeline_run_state.json"
RAW = ("audio/mic/000001.caf", "audio/remote/000001.caf")
MEDIA = ("derived/preprocess/audio/mic_for_asr.wav", "derived/live/chunks/000001.caf")


def session(root: Path, index: int, *, age: timedelta = timedelta(days=3)) -> Path:
    path = fixtures.write_session(root, f"2026-01-01_{index:02d}-00-00")
    manifest = preflight.compaction.read_json(path / "session.json")
    manifest["ended_at"] = (datetime.now(timezone.utc) - age).isoformat()
    fixtures.write_json(path / "session.json", manifest)
    return path


def identities(paths):
    return {path: fixtures.sha256(path) for path in paths if path.is_file()}


def usage(_path):
    return SimpleNamespace(total=50_000, free=40_000)


def run(root, **kwargs):
    return preflight.run_preflight(root / "sessions/new", root / "sessions", usage=usage,
                                   trigger_bytes=15_000, target_bytes=25_000, **kwargs)


def report(root):
    return preflight.compaction.read_json(root / "sessions/_reports/retention-compaction/recording_storage_preflight.json")


def check_archive_and_protections():
    with tempfile.TemporaryDirectory(prefix="murmurmark-storage-preflight-") as temporary:
        root = Path(temporary)
        ready, review, compacted = (session(root, n) for n in range(1, 4))
        pinned, debug, active, failed, malformed, empty, no_end = (session(root, n) for n in range(4, 11))
        recent = session(root, 11, age=timedelta(hours=47, minutes=59))
        boundary = session(root, 12, age=timedelta(hours=48, minutes=1))
        pipeline_failed = session(root, 13)
        capture_failed = session(root, 14)
        interrupted = session(root, 15)
        held = session(root, 16)
        missing = session(root, 17)
        external = session(root / "external", 18)
        (root / "sessions" / external.name).symlink_to(external, target_is_directory=True)
        unknown, broken_state, malformed_pipeline = (session(root, n) for n in range(19, 22))
        fixtures.write_json(unknown / STATE, {})
        (broken_state / STATE).parent.mkdir(parents=True, exist_ok=True)
        (broken_state / STATE).symlink_to(root / "missing-state.json")
        (malformed_pipeline / PIPELINE).write_text("{", encoding="utf-8")
        fixtures.write_json(root / "sessions/_reports/pins/pinned_sessions.json", {"sessions": [pinned.name]})
        fixtures.write_json(debug / STATE, {"keep_debug_artifacts": True, "status": "ready"})
        (active / "session.lock").write_text("active\n", encoding="utf-8")
        fixtures.write_json(failed / STATE, {"status": "failed"})
        fixtures.write_json(interrupted / STATE, {"status": "interrupted"})
        fixtures.write_json(pipeline_failed / PIPELINE, {"status": "failed"})
        for path in (pinned, debug, active, recent, held, empty):
            fixtures.write_json(path / PIPELINE, {"status": "passed", "message": "pipeline_finished"})
        fixtures.write_json(malformed / STATE, {})
        (malformed / STATE).write_text("{", encoding="utf-8")
        (empty / TRANSCRIPT).write_text(" \n", encoding="utf-8")
        (missing / TRANSCRIPT).unlink()
        for path, change in ((no_end, {"ended_at": None}), (capture_failed, {"status": "failed"})):
            payload = preflight.compaction.read_json(path / "session.json")
            payload.update(change)
            fixtures.write_json(path / "session.json", payload)
        fixtures.write_json(held / STATE, {"status": "ready_with_review"})
        outcome = preflight.compaction.read_json(review / "derived/outcome/outcome.json")
        outcome.update(verdict="risky", readiness={"transcript": "review_required", "export": "blocked"})
        fixtures.write_json(review / "derived/outcome/outcome.json", outcome)
        fixtures.write_json(review / "derived/review/decisions.json", {"decision": "needs_review"})
        cleaned = fixtures.run(root, "apply", str(compacted), "--confirm-delete-derived-media")
        assert cleaned.returncode == 0, cleaned.stderr

        protected = (pinned, debug, active, failed, malformed, empty, no_end, recent,
                     pipeline_failed, capture_failed, interrupted, held, missing, external,
                     unknown, broken_state, malformed_pipeline)
        protected_hashes = identities(s / rel for s in protected for rel in (*RAW, *MEDIA, TRANSCRIPT))
        retained_hashes = identities(p for s in (ready, review, compacted, boundary)
                                    for p in s.rglob("*") if p.suffix in {".json", ".md", ".jsonl"}
                                    and "retention" not in p.parts)
        lock_path = held / "derived/meeting-lifecycle/lifecycle.lock"
        with lock_path.open("a+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            assert run(root) == 0
            assert identities(protected_hashes) == protected_hashes
            for s in (ready, review, compacted, boundary):
                assert all(not (s / rel).exists() for rel in (*RAW, *MEDIA))
                archived = fixtures.manifest(s)
                assert archived["verification"]["passed"] and archived["verification"]["raw_deleted"]
            assert identities(retained_hashes) == retained_hashes
            rows = report(root)["sessions"]
            assert {r["session_id"] for r in rows if r["status"] == "applied"} == {
                s.name for s in (ready, review, compacted, boundary)}
            assert any(r["status"] == "skipped_busy" for r in rows)
            archives = identities(s / "derived/retention/derived_compaction.json"
                                  for s in (ready, review, compacted, boundary))
            assert run(root) == 0
            assert identities(archives) == archives
            assert not any(r.get("deleted_bytes") for r in report(root)["sessions"])
            assert identities(protected_hashes) == protected_hashes


def check_passed_pipeline_reclaims_recording_reserve():
    with tempfile.TemporaryDirectory(prefix="murmurmark-storage-reserve-") as temporary:
        root = Path(temporary)
        passed, running, planned = (session(root, n) for n in range(1, 4))
        for path, status in ((passed, "passed"), (running, "running"), (planned, "planned")):
            fixtures.write_json(path / STATE, {"status": "ready_with_review"})
            fixtures.write_json(path / PIPELINE, {"status": status, "message": "pipeline_finished"})
        saved = identities([passed / TRANSCRIPT, *(s / rel for s in (running, planned) for rel in (*RAW, *MEDIA))])

        def disk_usage(_):
            free = 40_000 if (passed / RAW[0]).exists() else 55_000
            return SimpleNamespace(total=500_000, free=free)

        assert preflight.run_preflight(root / "sessions/new", root / "sessions", usage=disk_usage) == 0
        result = report(root)
        assert result["free_before_bytes"] < result["trigger_bytes"] <= result["free_after_bytes"]
        assert [(row["session_id"], row["status"]) for row in result["sessions"]] == [(passed.name, "applied")]
        assert result["sessions"][0]["verification_passed"]
        assert all(not (passed / rel).exists() for rel in (*RAW, *MEDIA))
        assert identities(saved) == saved


def check_fail_closed_and_bounds():
    with tempfile.TemporaryDirectory(prefix="murmurmark-storage-fail-closed-") as temporary:
        root = Path(temporary)
        one, two = session(root, 1), session(root, 2)
        protected = identities(s / rel for s in (one, two) for rel in (*RAW, *MEDIA, TRANSCRIPT))
        pin_path = root / "sessions/_reports/pins/pinned_sessions.json"
        fixtures.write_json(pin_path, {})
        pin_path.write_text("{", encoding="utf-8")
        assert run(root) == 0
        assert report(root)["status"] == "skipped_invalid_evidence"
        assert identities(protected) == protected
        fixtures.write_json(pin_path, {"sessions": []})
        lease = root / "sessions/.murmurmark-processing/lease.lock"
        lease.parent.mkdir(parents=True)
        with lease.open("a+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            assert run(root) == 0
            assert all(r["status"] == "skipped_busy" for r in report(root)["sessions"])
            assert identities(protected) == protected

        outside = root / "outside"
        outside.mkdir()
        assert preflight.run_preflight(outside / "recording", root / "sessions", usage=usage) == 0
        assert identities(protected) == protected
        linked = root / "linked"
        linked.symlink_to(root / "sessions", target_is_directory=True)
        assert preflight.run_preflight(linked / "new", linked, usage=usage) == 0
        assert identities(protected) == protected

        # Recheck debug and pin changes made after candidate discovery.
        discover = preflight.old_sessions

        def change_protection(*args):
            result = discover(*args)
            fixtures.write_json(pin_path, {"sessions": [one.name]})
            fixtures.write_json(two / STATE, {"keep_debug_artifacts": True})
            return result

        with patch.object(preflight, "old_sessions", side_effect=change_protection):
            assert run(root) == 0
        assert identities(protected) == protected
        fixtures.write_json(pin_path, {"sessions": []})
        fixtures.write_json(two / STATE, {"status": "ready"})
        assert preflight.old_sessions(root / "sessions", one.resolve(), set()) == [two]
        assert preflight.run_preflight(one, root / "sessions", usage=usage, budget_sec=0) == 0
        assert identities(protected) == protected
        assert report(root)["status"] == "partial_budget"

        # Persisting the manifest must precede any destructive action.
        write = preflight.compaction.atomic_write_json

        def fail_inventory(path, payload):
            if path.name == "derived_compaction.json":
                raise OSError("injected manifest write failure")
            write(path, payload)

        with patch.object(preflight.compaction, "atomic_write_json", side_effect=fail_inventory):
            assert run(root) == 0
        assert identities(protected) == protected
        assert report(root)["status"] == "partial_errors"
        assert all(r["status"] == "failed" for r in report(root)["sessions"])

        clock = itertools.chain([0.0, 0.0], itertools.repeat(2.0))
        assert run(root, budget_sec=1.0, monotonic=lambda: next(clock)) == 0
        assert report(root)["status"] == "partial_budget"
        assert sum(not (s / RAW[0]).exists() for s in (one, two)) == 1
        assert run(root) == 0
        assert all(not (s / RAW[0]).exists() for s in (one, two))
        assert all((s / TRANSCRIPT).is_file() for s in (one, two))
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            assert preflight.run_preflight(
                root / "sessions/new", root / "sessions",
                usage=lambda _: SimpleNamespace(total=1024 * preflight.GIB, free=39 * preflight.GIB),
            ) == 2
        assert "39.00 GiB free, 50.00 GiB required" in stderr.getvalue()
        assert preflight.run_preflight(outside / "new", root / "sessions", usage=usage,
                                       trigger_bytes=45_000, target_bytes=46_000) == 2


def check_policy_retirement():
    with tempfile.TemporaryDirectory(prefix="murmurmark-storage-pin-retirement-") as temporary:
        root = Path(temporary)
        retired, explicit, historical = (session(root, n) for n in range(1, 4))
        policy = root / "policies/historical.json"
        fixtures.write_json(policy, {"sessions": [retired.name, explicit.name, historical.name]})
        archive = root / "sessions/_reports/pins"
        fixtures.write_json(archive / "retired_sessions.json", {"sessions": [retired.name, explicit.name]})
        fixtures.write_json(archive / "pinned_sessions.json", {"sessions": [explicit.name]})
        unchanged = identities([policy, *(s / raw for s in (explicit, historical) for raw in RAW)])
        # Caller may be outside project_home. Policies remain automatic pins, not --pin-file overrides.
        with patch.object(preflight, "__file__", str(root / "scripts/preflight-recording-storage.py")):
            assert run(root) == 0
        assert identities(unchanged) == unchanged
        assert all(not (retired / raw).exists() for raw in RAW)
        assert (retired / TRANSCRIPT).is_file()
        assert [row["session_id"] for row in report(root)["sessions"]] == [retired.name]


def check_progress_and_recovery():
    with tempfile.TemporaryDirectory() as temporary, redirect_stdout(io.StringIO()):
        root = Path(temporary).resolve()
        group = [session(root, i, age=timedelta(days=30-i)) for i in range(22)]
        blocked = group[0]
        checks = []

        def verify(path):
            if path == blocked:
                checks.append(path)
                raise ValueError("read_view_not_current")

        with patch.object(preflight.compaction, "verified_read_view", side_effect=verify):
            for _ in group:
                clock = itertools.count()
                assert run(root, budget_sec=2, monotonic=lambda: next(clock)) == 0
            assert all(not (s / RAW[0]).exists() and (s / TRANSCRIPT).is_file() for s in group[1:])
            assert run(root) == 0 and checks == [blocked]
            assert report(root)["sessions"][0]["status"] == "skipped_backoff"
            with patch.object(preflight.time, "time", return_value=time.time() + preflight.RETRY_SEC + 1):
                assert run(root) == 0 and len(checks) == 2
            assert (blocked / RAW[0]).is_file()
        fixtures.write_json(blocked / STATE, {"status": "ready"})
        assert run(root) == 0 and not (blocked / RAW[0]).exists()


def check_budget_and_races():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary).resolve()
        s = session(root, 1)
        end = preflight.compaction.parse_datetime(preflight.compaction.read_json(s / "session.json")["ended_at"])
        for seconds in (-1, 0, 1):
            cutoff = end + timedelta(hours=48, seconds=seconds) - preflight.RETENTION_AGE
            assert bool(preflight.eligible_ended_at(s, root, set(), cutoff)) == (seconds >= 0)
        with patch.object(preflight, "old_sessions", side_effect=AssertionError("startup waited for archive")):
            assert run(root, startup=True) == 0
        retained = identities(s / rel for rel in (*RAW, *MEDIA, TRANSCRIPT))
        pin = root / "sessions/_reports/pins/pinned_sessions.json"
        original = preflight.compaction.apply_manifest

        def pin_before_delete(*args):
            fixtures.write_json(pin, {"sessions": [s.name]})
            original(*args)

        with patch.object(preflight.compaction, "apply_manifest", side_effect=pin_before_delete):
            assert run(root) == 0
            assert identities(retained) == retained
        fixtures.write_json(pin, {"sessions": []})
        with patch.object(preflight.compaction, "apply_manifest", side_effect=preflight.Deadline):
            assert run(root) == 0
            assert report(root)["sessions"][0]["status"] == "deferred_deadline"
            assert identities(retained) == retained
        write = preflight.compaction.atomic_write_json

        def crash_after_delete(path, value):
            if path.name == "derived_compaction.json" and value.get("status") == "applied":
                raise OSError("interrupted commit")
            write(path, value)

        with patch.object(preflight.compaction, "atomic_write_json", side_effect=crash_after_delete):
            assert run(root) == 0 and not (s / RAW[0]).exists()
        receipt = s / "derived/retention/derived_compaction.json"
        assert receipt.with_suffix(".pending.json").is_file()
        assert run(root) == 0 and not receipt.with_suffix(".pending.json").exists()
        assert preflight.compaction.read_json(receipt)["verification"]["passed"]
        assert (s / TRANSCRIPT).is_file()


def check_watchdog():
    # Even a stuck worker cannot bypass a fresh reserve measurement.
    with tempfile.TemporaryDirectory() as temporary, redirect_stderr(io.StringIO()):
        root = Path(temporary).resolve()
        args = SimpleNamespace(maintenance=False, capture_out=root / "new", sessions_root=root)
        launch = subprocess.Popen
        previous = signal.getsignal(signal.SIGTERM)
        low = 1024 * preflight.GIB, 39 * preflight.GIB
        high = low[0], 51 * preflight.GIB
        try:
            for after, expected in ((low, 2), (high, 0)):
                children = []

                def slow(*args, **kwargs):
                    child = launch([sys.executable, "-c", "import time; time.sleep(20)"], **kwargs)
                    children.append(child)
                    return child

                with patch.object(preflight, "parse_args", return_value=args), \
                        patch.object(preflight, "free_space", side_effect=[low, after]), \
                        patch.object(preflight, "CLEANUP_BUDGET_SEC", 1.0), \
                        patch.object(subprocess, "Popen", side_effect=slow):
                    start = time.monotonic()
                    assert preflight.main() == expected
                    assert time.monotonic() - start < 2
                    assert len(children) == 1 and children[0].poll() is not None
            with patch.object(preflight, "parse_args", return_value=args), \
                    patch.object(preflight, "free_space", return_value=high), \
                    patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected worker")):
                assert preflight.main() == 0
        finally:
            signal.signal(signal.SIGTERM, previous)


def main() -> int:
    check_watchdog()
    check_progress_and_recovery()
    check_budget_and_races()
    check_archive_and_protections()
    check_passed_pipeline_reclaims_recording_reserve()
    check_fail_closed_and_bounds()
    check_policy_retirement()
    print("recording storage preflight checks ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
