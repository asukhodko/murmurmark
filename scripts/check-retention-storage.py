#!/usr/bin/env python3
"""Exercise age, protection, atomic lossless packing and independent COW writes."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

import retention_storage as m


fx = runpy.run_path(str(Path(__file__).with_name("check-derived-compaction.py")))


class StorageTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name).resolve()
        self.s = fx["write_session"](self.root, "2025-01-01_10-00-00")
        self.raw = self.s / "audio/mic/000001.caf"
        self.audio = self.s / "derived/preprocess/audio/trial.wav"
        self.audio.parent.mkdir(exist_ok=True, parents=True)
        self.audio.write_bytes(b"experimental PCM" * 30000)
        self.digest = m.compact.sha256_file

    def test_export_waits_for_capture_end_plus_48h(self):
        p = self.s / "session.json"
        manifest = json.loads(p.read_text())
        export = self.root / "export_manifest.json"
        fx["write_json"](export, {"schema": "murmurmark.export_manifest/v1", "status": "exported",
                                  "session_id": self.s.name, "blockers": []})
        flags = ("--mode", "transcript_only", "--confirm-delete-derived-media", "--confirm-delete-raw",
                 "--allow-active-lifecycle", "--require-successful-export", "--export-manifest", str(export))
        for ended in (None, (datetime.now(timezone.utc)-timedelta(hours=47, minutes=59)).isoformat()):
            manifest["ended_at"] = ended
            fx["write_json"](p, manifest)
            result = fx["run"](self.root, "apply", str(self.s), *flags)
            self.assertEqual(result.returncode, 3)
            self.assertTrue(self.raw.is_file() and self.audio.is_file())
            self.assertFalse((self.s/"derived/retention/derived_compaction.json").exists())
            self.assertFalse(m.old_final(self.s))
        manifest["ended_at"] = (datetime.now(timezone.utc)-timedelta(hours=48, minutes=1)).isoformat()
        fx["write_json"](p, manifest)
        state = self.s / "derived/meeting-lifecycle/state.json"
        fx["write_json"](state, {"status": "ready", "keep_debug_artifacts": True})
        self.assertEqual(fx["run"](self.root, "apply", str(self.s), *flags).returncode, 2)
        self.assertTrue(self.raw.is_file())
        self.assertEqual(fx["run"](self.root, "apply", "all", *flags).returncode, 2)
        fx["write_json"](state, {"status": "ready", "keep_debug_artifacts": False})
        result = fx["run"](self.root, "apply", str(self.s), *flags)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.raw.exists())

    def test_corrupt_pin_blocks_full_compaction_even_with_override(self):
        marker = self.s / m.compact.ARTIFACT_PIN
        marker.parent.mkdir(exist_ok=True, parents=True)
        marker.write_text("{")
        self.assertIn(self.s.name, m.compact.discover_pins(self.root/"sessions", [], strict=True)[0])
        run = fx["run"](self.root, "apply", str(self.s), "--include-pinned", "--confirm-delete-derived-media")
        self.assertEqual(run.returncode, 2)
        with self.assertRaises(ValueError):
            m.pack_pin(self.s, Counter(), True)
        self.assertTrue(self.audio.is_file())

    def test_only_named_exactly_rebuildable_pcm_is_evicted_and_restored(self):
        asr = runpy.run_path(str(Path(__file__).with_name("check-authoritative-incremental-asr.py")))
        model, whisper, count = (self.root / n for n in ("model", "whisper", "count"))
        model.write_bytes(b"fixture")
        asr["make_fake_whisper"](whisper)
        for track in ("mic", "remote"):
            asr["write_wav"](self.s / f"derived/asr/{track}.wav", seconds=65, frequency=480)
        self.assertEqual(asr["run_transcriber"](self.s, model, whisper, count), 4)
        windows = sorted((self.s / "derived/transcript-simple/whisper-cpp/raw/chunks").glob("*/*.wav"))
        want = self.digest(windows[0])
        source = Path(asr["report"](self.s, windows[0].parent.name)["source_audio"]["path"])
        src = str(source.relative_to(self.s))
        pin = {"schema": "murmurmark.artifact_pin/v1", "session": self.s.name,
               "keep": {src: self.digest(source)}, "rebuildable": {
                   str(windows[0].relative_to(self.s)): {"source": src, "sha256": want}}}
        fx["write_json"](self.s / m.compact.ARTIFACT_PIN, pin)
        m.pack_pin(self.s, Counter(), False)
        self.assertTrue(windows[0].is_file())
        m.pack_pin(self.s, Counter(), True)
        self.assertFalse(windows[0].exists())
        self.assertTrue(all(p.is_file() for p in windows[1:]))
        self.assertEqual(asr["authoritative_check"](self.s), 0)
        m.pack_pin(self.s, Counter(), True)
        m.pack_pin(self.s, Counter(), True, restore=True)
        self.assertEqual(self.digest(windows[0]), want)
        self.assertEqual(asr["authoritative_check"](self.s), 0)
        self.assertEqual(asr["run_transcriber"](self.s, model, whisper, count), 0)

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS filesystem compression")
    def test_archived_diagnostics_remain_readable_and_idempotent(self):
        p = self.s / "derived/transcript-rich/evidence.json"
        p.parent.mkdir(exist_ok=True, parents=True)
        p.write_text(json.dumps({"evidence": ["archived words"] * 30000}))
        before = self.digest(p)
        m.pack_archive(self.s, Counter(), True)
        self.assertFalse(p.stat().st_flags & m.COMPRESSED)
        run = fx["run"](self.root, "apply", str(self.s), "--mode", "transcript_only",
                        "--confirm-delete-raw", "--confirm-delete-derived-media")
        self.assertEqual(run.returncode, 0, run.stdout)
        stats = Counter()
        m.pack_archive(self.s, stats, True)
        self.assertGreater(stats["allocated_bytes_saved"], 0)
        self.assertEqual(self.digest(p), before)
        ino = p.stat().st_ino
        m.pack_archive(self.s, stats, True)
        self.assertEqual(p.stat().st_ino, ino)
        self.assertEqual(fx["run"](self.root, "verify", str(self.s)).returncode, 0)

    @unittest.skipUnless(sys.platform == "darwin", "requires clonefile")
    def test_corpus_skips_recent_generation_and_rejects_invalid_inventory(self):
        directory = self.root / "_reports/target-me-identifiability-corpus-v1"
        current, older, recent = (c * 64 for c in "abc")
        fx["write_json"](directory / "current.json", {
            "schema": "murmurmark.target_me_identifiability_current/v1", "fingerprint": current,
            "publication": f"published/{current}"})
        paths = []
        for fingerprint in (current, older, recent):
            d = directory / "published" / fingerprint
            d.mkdir(parents=True)
            clip = d / "voice.wav"
            clip.write_bytes(b"published PCM " * 10000)
            rows = [{"path": clip.name, "bytes": clip.stat().st_size, "sha256": self.digest(clip)}]
            tree = hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            manifest = d / "publication_manifest.json"
            fx["write_json"](manifest, {"schema": "murmurmark.target_me_identifiability_publication/v1",
                                       "fingerprint": fingerprint, "files": rows, "tree_fingerprint": tree})
            if fingerprint != recent:
                for path in (clip, manifest):
                    os.utime(path, (100, 100))
            paths.append(clip)
        latest_inode = paths[2].stat().st_ino
        stats = Counter()
        m.pack_corpus(self.root, stats, True)
        self.assertEqual(stats["changed_files"], 1)
        self.assertEqual(m.clone_id(paths[0]), m.clone_id(paths[1]))
        self.assertEqual(paths[2].stat().st_ino, latest_inode)
        manifest = paths[0].parent / "publication_manifest.json"
        data = json.loads(manifest.read_text())
        data["files"][0]["sha256"] = "0" * 64
        fx["write_json"](manifest, data)
        os.utime(manifest, (100, 100))
        with self.assertRaisesRegex(ValueError, "invalid corpus manifest"):
            m.pack_corpus(self.root, Counter(), True)
        self.assertEqual(paths[2].stat().st_ino, latest_inode)

    @unittest.skipUnless(sys.platform == "darwin", "requires clonefile")
    def test_clones_remain_independent_and_reject_stale_or_linked_data(self):
        original = self.audio.with_name("winner.wav")
        original.write_bytes(self.audio.read_bytes())
        want = self.digest(original)
        before = self.audio.stat()
        with self.assertRaises(ValueError):
            m.replace_verified(self.s, self.audio, Counter(), True, "0" * 64, original)
        with patch.object(m, "share_blocks", side_effect=lambda a,b,c: b.write_bytes(b"bad")):
            with self.assertRaises(ValueError):
                m.replace_verified(self.s, self.audio, Counter(), True, want, original)
        self.assertEqual(self.audio.stat().st_ino, before.st_ino)
        marker = self.s / m.compact.ARTIFACT_PIN
        fx["write_json"](marker, {"schema": "murmurmark.artifact_pin/v1", "session": self.s.name,
                         "keep": {str(original.relative_to(self.s)): want},
                         "pack": {str(self.audio.relative_to(self.s)): want}})
        stats = Counter()
        m.pack_pin(self.s, stats, True)
        self.assertEqual(stats["clone_shared_logical_bytes"], before.st_size)
        self.assertNotEqual(original.stat().st_ino, self.audio.stat().st_ino)
        self.assertEqual(m.clone_id(original), m.clone_id(self.audio))
        self.assertEqual(self.audio.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(self.digest(self.audio), want)
        with self.audio.open("r+b") as fh:
            fh.write(b"changed")
        self.assertEqual(self.digest(original), want)
        self.assertTrue(self.raw.is_file())
        link = original.with_name("link.wav")
        link.symlink_to(self.audio)
        with self.assertRaises(ValueError):
            m.replace_verified(self.s, link, Counter(), True)
        os.link(self.audio, original.with_name("hard.wav"))
        with self.assertRaises(ValueError):
            m.replace_verified(self.s, self.audio, Counter(), True)


if __name__ == "__main__":
    unittest.main()
