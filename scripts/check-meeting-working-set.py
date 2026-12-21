#!/usr/bin/env python3
"""Prove cleanup safety and exact cache reuse without real ASR or user sessions."""

import importlib.util
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

import meeting_working_set as working


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("asr_fixture", ROOT / "scripts/check-authoritative-incremental-asr.py")
asr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(asr)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="murmurmark-working-set-test-") as temporary:
        root = Path(temporary).resolve()
        session = root / "sessions/2026-10-10_12-00-00"
        model, whisper, count = (root / name for name in ("model", "whisper", "calls"))
        model.write_bytes(b"model")
        asr.make_fake_whisper(whisper)
        raw = {}
        for track, frequency in (("mic", 440), ("remote", 660)):
            asr.write_wav(session / f"derived/asr/{track}.wav", seconds=65, frequency=frequency)
            path = session / f"audio/{track}/000001.caf"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"raw-preserved")
            raw[track] = [{"path": str(path.relative_to(session)), "bytes": path.stat().st_size}]
        asr.write_json(session / "session.json", {
            "status": "completed", "files": raw,
            "health": {"actual_duration_sec": 65, "explicit_stop": True, "partial": False,
                       "summary": "ok", "warnings": [],
                       "tracks": {track: {"frames": 1040000, "duration_sec": 65} for track in raw}},
        })
        assert asr.run_transcriber(session, model, whisper, count) == 4
        before = asr.output_snapshot(session)
        evidence = session / "derived/audit/audio-review-pack/clips/still-needed.wav"
        evidence.parent.mkdir(parents=True)
        evidence.write_bytes(b"review-evidence")
        micro = session / "derived/transcript-simple/whisper-cpp/micro-asr/still-needed.wav"
        micro.parent.mkdir(parents=True)
        micro.write_bytes(b"micro-asr-cache")
        decisions = session / "derived/readiness/review-plan/review_decisions.jsonl"
        decisions.parent.mkdir(parents=True)
        decisions.write_text('{"decision":"todo"}\n')
        protected = [session / "audio/mic/000001.caf", session / "audio/remote/000001.caf",
                     session / "derived/asr/mic.wav", session / "derived/asr/remote.wav", evidence, micro, decisions]
        hashes = {p: working.compaction.sha256_file(p) for p in protected}
        chunk_dir = session / working.RAW_CACHE / "chunks"

        def clean(**kwargs):
            return working.cleanup_after_meeting(session, root, result=kwargs.pop("result", "ready_with_review"),
                                                  keep_debug=kwargs.pop("keep_debug", False), **kwargs)

        def untouched():
            assert len(list(chunk_dir.glob("*/*.wav"))) == 4
            assert {p: working.compaction.sha256_file(p) for p in protected} == hashes
            assert asr.output_snapshot(session) == before

        for status in ("failed", "interrupted"):
            assert clean(result=status)["status"] == "skipped_incomplete"
            untouched()
        assert clean(keep_debug=True)["status"] == "skipped_debug"
        pin = root / "sessions/_reports/fixture/pinned_sessions.json"
        asr.write_json(pin, {"sessions": [session.name]})
        assert clean()["status"] == "skipped_pinned"
        pin.write_text("{broken")
        assert clean()["status"] == "failed_soft"
        untouched()
        pin.unlink()
        capture_lock = session / "session.lock"
        capture_lock.touch()
        policy = root / "policies/historical.json"
        asr.write_json(policy, {"sessions": [session.name]})
        assert clean()["status"] == "skipped_pinned"
        retired = pin.with_name("retired_sessions.json")
        asr.write_json(retired, {"sessions": [session.name]})
        assert clean()["status"] == "skipped_active_pipeline"
        asr.write_json(pin, {"sessions": [session.name]})
        assert clean()["status"] == "skipped_pinned"
        pin.unlink()
        capture_lock.unlink()
        pipeline = session / "derived/pipeline-run/pipeline_run_state.json"
        asr.write_json(pipeline, {"status": "running"})
        assert clean()["status"] == "skipped_active_pipeline"
        pipeline.unlink()
        with working.processing_idle_lock(root / "sessions"):
            assert clean()["status"] == "skipped_busy"
        with working.compaction.compaction_lock(session):
            assert clean()["status"] == "failed_soft"
        assert clean(budget_sec=0)["status"] == "partial_budget"
        untouched()

        prepared = Path(asr.report(session, "mic")["source_audio"]["path"]).parent
        backup = prepared.with_name("asr-backup")
        prepared.rename(backup)
        prepared.symlink_to(backup, target_is_directory=True)
        assert clean()["deleted_files"] == 0
        prepared.unlink()
        backup.rename(prepared)
        untouched()
        with patch.object(working, "validate_reconstructed_chunk", side_effect=OSError("fixture read failure")):
            assert clean()["status"] == "failed_soft"
        untouched()

        result = clean()
        assert result["status"] == "applied" and result["deleted_files"] == 4, result
        assert result["verification_passed"] is True
        assert {p: working.compaction.sha256_file(p) for p in protected} == hashes
        assert asr.output_snapshot(session) == before
        assert len(list(chunk_dir.glob("*/*.wav"))) == 0
        assert asr.authoritative_check(session) == 0
        assert clean()["deleted_files"] == 0
        assert asr.authoritative_check(session) == 0
        assert asr.run_transcriber(session, model, whisper, count) == 0
        assert asr.output_snapshot(session) == before

        source = Path(asr.report(session, "remote")["source_audio"]["path"])
        original = source.read_bytes()
        source.write_bytes(original[:-4] + b"xxxx")
        assert asr.authoritative_check(session) == 2
        source.write_bytes(original)
        assert asr.authoritative_check(session) == 0
        meta_path = chunk_dir / "mic/0001_000000s.meta.json"
        meta_bytes = meta_path.read_bytes()
        meta = json.loads(meta_bytes)
        meta["output"]["json"]["sha256"] = "tampered"
        asr.write_json(meta_path, meta)
        assert asr.authoritative_check(session) == 2
        meta_path.write_bytes(meta_bytes)
        assert asr.authoritative_check(session) == 0
        receipt = session / working.RECEIPT
        receipt_bytes = receipt.read_bytes()
        receipt.unlink()
        assert asr.authoritative_check(session) == 2
        receipt.write_bytes(receipt_bytes)

        # Chunk regeneration must use the saved inference, even when the combined raw JSON is rebuilt.
        asr.invalidate_raw(session)
        assert asr.run_transcriber(session, model, whisper, count) == 0
        untouched()
        partial = clean(interrupted=lambda: len(list(chunk_dir.glob("*/*.wav"))) < 4)
        assert partial["status"] == "partial_budget" and partial["deleted_files"] == 1, partial
        assert asr.authoritative_check(session) == 0
        assert clean()["deleted_files"] == 3
        assert asr.authoritative_check(session) == 0

        asr.invalidate_raw(session)
        assert asr.run_transcriber(session, model, whisper, count) == 0
        lifecycle_spec = importlib.util.spec_from_file_location("lifecycle_fixture", ROOT / "scripts/check-meeting-lifecycle.py")
        lifecycle = importlib.util.module_from_spec(lifecycle_spec)
        lifecycle_spec.loader.exec_module(lifecycle)
        fake = root / "fake-murmurmark"
        fake.write_text(lifecycle.FAKE_CLI)
        fake.chmod(0o755)
        run = lifecycle.run_supervisor(root, session, fake, "review", env_extra={"MURMURMARK_HOME": str(root)})
        assert run.returncode == 0, (run.stdout, run.stderr)
        final = lifecycle.report(session)
        assert final["result"] == "ready_with_review"
        assert final["export"]["status"] == "blocked_until_review"
        assert final["working_set_cleanup"]["deleted_files"] == 4, final["working_set_cleanup"]
        assert asr.authoritative_check(session) == 0
        assert evidence.read_bytes() == b"review-evidence"
        assert micro.read_bytes() == b"micro-asr-cache"

    print("meeting working-set safety and zero-inference resume checks passed")


if __name__ == "__main__":
    main()
