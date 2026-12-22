#!/usr/bin/env python3
"""Regressions for attributed transcript reads after intentional audio deletion."""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BIN = Path(os.environ.get("MURMURMARK_BIN", ROOT / ".build/debug/murmurmark")).resolve()

spec = importlib.util.spec_from_file_location(
    "archive", Path(__file__).with_name("verify-archived-speaker-selection.py")
)
archive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(archive)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


class ArchivedSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="murmurmark-archive-selection-")
        self.addCleanup(self.temporary.cleanup)
        self.session = Path(self.temporary.name).resolve()
        self.directory = self.session / "derived/coverage"
        self.directory.mkdir(parents=True)
        self.markdown = self.directory / "transcript.rich.shadow.md"
        self.markdown.write_text("# remote_speaker_01\nPreserved text.\n", encoding="utf-8")
        self.rich = self.directory / "transcript.rich.shadow.json"
        write_json(self.rich, {"words": ["Preserved", "text"]})
        self.dependency = self.session / "derived/evidence.json"
        write_json(self.dependency, {"evidence": "unchanged"})
        identity = archive.selector.identity(self.dependency, self.session)
        self.remote = self.session / "derived/asr/remote.wav"
        self.report = {
            "source": {
                "remote_audio": {"path": "derived/asr/remote.wav", "exists": True, "bytes": 100, "sha256": "former"},
                "v2_artifacts": {"report": identity},
                **{key: identity for key in ("dialogue", "raw_remote_json", "v1_report", "v1_attribution")},
            }
        }
        self.report_path = self.directory / "report.json"
        write_json(self.report_path, self.report)
        write_json(self.directory / "artifact_manifest.json", {
            "schema": archive.coverage.MANIFEST_SCHEMA,
            "artifacts": {p.name: archive.selector.sha256_file(p)
                          for p in (self.report_path, self.markdown, self.rich)},
        })
        self.receipt = {
            "schema": "murmurmark.derived_compaction/v1", "mode": "transcript_only",
            "status": "verified", "session": str(self.session),
            "verification": {"passed": True, "raw_deleted": True, "retained_outputs_preserved": True},
            "raw_audio": [{"path": "audio/mic/000001.caf"}, {"path": "audio/remote/000001.caf"}],
            "retained_outputs": [archive.selector.identity(p, self.session) for p in (self.markdown, self.dependency)],
        }
        self.receipt_path = self.session / "derived/retention/derived_compaction.json"
        write_json(self.receipt_path, self.receipt)
        self.payload = {
            "state": "selected", "coverage_report": archive.selector.identity(self.report_path, self.session),
            "rich_transcript": archive.selector.identity(self.rich, self.session),
        }
        self.selection = patch.object(archive.selector, "verify_selection", return_value=(
            self.payload, ["coverage_verification_failed"]
        )).start()
        self.promotion = patch.object(archive.coverage, "verify_v3_promotion", return_value=True).start()
        self.addCleanup(patch.stopall)

    def test_archive_can_read_preserved_attribution(self):
        self.assertTrue(archive.verify(self.session))

    def test_keep_raw_needs_exact_removed_coverage_input_and_intact_raw(self):
        self.receipt.update(mode="keep_raw", verified_coverage_audio={
            key: self.report["source"]["remote_audio"][key] for key in ("path", "bytes", "sha256")
        })
        self.receipt["verification"].update(raw_deleted=False, raw_preserved=True)
        for row in self.receipt["raw_audio"]:
            p = self.session / row["path"]
            p.parent.mkdir(parents=True)
            p.write_bytes(b"raw")
            row["bytes"] = 3
        write_json(self.receipt_path, self.receipt)
        self.assertTrue(archive.verify(self.session))
        self.receipt["verified_coverage_audio"]["sha256"] = "wrong"
        write_json(self.receipt_path, self.receipt)
        self.assertFalse(archive.verify(self.session))
        self.receipt["verified_coverage_audio"]["sha256"] = self.report["source"]["remote_audio"]["sha256"]
        write_json(self.receipt_path, self.receipt)
        p.unlink()
        self.assertFalse(archive.verify(self.session))

    def test_absent_receipt_is_not_an_archive(self):
        self.receipt_path.unlink()
        self.assertFalse(archive.verify(self.session))

    def test_incomplete_or_unrelated_receipt_is_rejected(self):
        for key, value in (("mode", "keep_raw"), ("status", "partial"), ("session", "/other"),
                           ("raw_audio", []), ("retained_outputs", []), ("verification", {})):
            with self.subTest(key=key):
                write_json(self.receipt_path, {**self.receipt, key: value})
                self.assertFalse(archive.verify(self.session))

    def test_retained_text_and_evidence_cannot_change(self):
        for path in (self.markdown, self.rich, self.dependency, self.report_path):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(original + b"changed")
                self.assertFalse(archive.verify(self.session))
                path.write_bytes(original)

    def test_only_removed_audio_may_be_missing(self):
        self.dependency.unlink()
        self.assertFalse(archive.verify(self.session))

    def test_recreated_audio_requires_normal_verification(self):
        for path in (self.remote, self.session / "audio/mic/000001.caf"):
            with self.subTest(path=str(path)):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"different audio")
                self.assertFalse(archive.verify(self.session))
                path.unlink()

    def test_policy_stays_required(self):
        self.promotion.return_value = False
        self.assertFalse(archive.verify(self.session))

    def test_unrelated_selector_failures_cannot_be_waived(self):
        for reasons in ([], ["selection_output_stale"], ["coverage_verification_failed", "selection_policy_stale"]):
            with self.subTest(reasons=reasons):
                self.selection.return_value = (self.payload, reasons)
                self.assertFalse(archive.verify(self.session))

    def test_corrupt_receipt_is_rejected(self):
        self.receipt_path.write_text("{", encoding="utf-8")
        self.assertFalse(archive.verify(self.session))

    def test_compaction_keeps_source_identities_beneath_read_view(self):
        compaction = archive.load_script("compact-derived-artifacts")
        view = self.session / "derived/read-view/transcript.read.md"
        view.parent.mkdir(parents=True)
        view.write_text("# Reading view\n", encoding="utf-8")
        write_json(self.session / "derived/outcome/outcome.json", {
            "summary": {"transcript_path": str(view.relative_to(self.session))}
        })
        pointer = self.session / archive.selector.DEFAULT_OUTPUT_DIR / "selection.json"
        write_json(pointer, {**self.payload, "selected_transcript": archive.selector.identity(self.markdown, self.session)})
        paths, warnings = compaction.selected_paths(self.session)
        self.assertFalse(warnings)
        self.assertTrue({view, pointer, self.markdown, self.rich, self.report_path} <= set(paths))

    def test_orphaned_pointer_does_not_make_session_eligible(self):
        compaction = archive.load_script("compact-derived-artifacts")
        pointer = self.session / archive.selector.DEFAULT_OUTPUT_DIR / "selection.json"
        write_json(pointer, {**self.payload, "selected_transcript": archive.selector.identity(self.markdown, self.session)})
        paths, _ = compaction.selected_paths(self.session)
        self.assertFalse(compaction.has_selected_transcript(paths))


class ArchivedReadViewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="murmurmark-archived-read-")
        self.addCleanup(tmp.cleanup)
        fixtures = archive.load_script("check-derived-compaction")
        self.s = fixtures.write_session(Path(tmp.name).resolve(), "2026-01-01_01-00-00")
        _, _, outcome = archive.load_script("check-transcript-read-view").fixture(self.s, "provisional")
        pointer = self.s / archive.view.PROVISIONAL
        selection = archive.view.read(pointer)
        selection.update(schema="murmurmark.provisional_speaker_transcript_selection/v1",
                         selected_speaker_profile="remote_speaker_provisional_v1", fallback_reason="fixture")
        selection["selected_transcript"]["bytes"] = (self.s / "transcript.md").stat().st_size
        write_json(pointer, selection)
        outcome["summary"] = {"transcript_path": "transcript.md"}
        write_json(self.s / "derived/synthesis-simple/extractive/quality_verdict.json",
                   {"selected_transcript_profile": outcome["selected_profile"]})
        self.pub = archive.view.materialize(self.s, outcome)
        self.outcome_path = self.s / "derived/outcome/outcome.json"
        write_json(self.outcome_path, {**outcome, "transcript_read_view": self.pub})
        pf = archive.load_script("preflight-recording-storage")
        self.compactor = pf.compaction
        self.args = pf.compaction_args(self.s, pf.compaction.TRANSCRIPT_ONLY_MODE)

    def apply(self):
        return self.compactor.process_session(self.s, self.args, pins=set(), pin_sources=[])

    def publish_old_version(self, *, with_evidence=True):
        view = archive.view
        m = archive.load_script("materialize-provisional-speaker-transcript")
        reader = archive.load_script("evaluate-outcome")
        readiness = self.s / "derived/readiness/session_readiness.json"
        write_json(readiness, {"schema": m.READINESS_SCHEMA, "selected_profile": "fixture",
                              "outputs": {"transcript": {"path": "transcript.md"},
                                          "clean_dialogue": {"path": "dialogue.json"}}})
        if with_evidence:
            directory = self.s / m.CANONICAL_V1
            raw = m.identity(self.s / "audio/remote/000001.caf", self.s)
            wav = self.s / "derived/asr/remote.wav"
            wav.parent.mkdir(parents=True, exist_ok=True)
            wav.write_bytes(b"synthetic remote")
            write_json(directory / "report.json", {
                "schema": m.V1_REPORT_SCHEMA, "decision": "DO_NOT_PUBLISH",
                "implementation": {"fingerprint": {"sha256": view.sha(m.V1_IMPLEMENTATION)}},
                "source": {"profile": "fixture", "dialogue": m.identity(self.s / "dialogue.json", self.s),
                           "raw_remote_before": raw, "raw_remote_after": raw, "remote_audio": m.identity(wav, self.s)},
                "clusters": [{"cluster": 7, "unit_count": 10, "speech_sec": 70, "span_sec": 70,
                              "cohesion_median": 0.94, "first_start": 0.0}]})
            self.attribution = directory / "utterance_attribution.jsonl"
            self.attribution.write_text('{"utterance_id": "r", "cluster": 7}\n')
            write_json(directory / "artifact_manifest.json", {
                "schema": m.V1_MANIFEST_SCHEMA,
                "artifacts": {p.name: view.sha(p) for p in (directory / "report.json", self.attribution)}})
        selection = m.materialize(SimpleNamespace(session=self.s, out_dir=view.PROVISIONAL.parent, cached_only=True))
        self.assertEqual(selection["state"], "provisional" if with_evidence else "unavailable")
        selection["implementation"].update(bytes=56016, sha256="c4c538271fc1cd8a93669f10ca4b0f8fbe2af8b1c1bd346efd11f138e232dc93")
        selection["semantic_fingerprint"] = m.sha256_bytes(m.compact_json_bytes(m.semantic_basis(selection)))
        write_json(self.s / view.PROVISIONAL, selection)
        outcome = view.read(self.outcome_path)
        outcome["speaker_resolution"] = reader.speaker_selection_result(
            self.s, "fixture", selection, m.SELECTION_SCHEMA, {"provisional", "unavailable"})
        basis = view.basis(self.s, outcome)
        for item in basis["implementations"]:
            item["path"] = "/former/release/scripts/" + item["path"]
        basis["implementations"][0]["sha256"] = "79abc33f47b46830fdb386f872aca5ec71d69336917152ba8f79505d968d3a95"
        with patch.object(view, "basis", return_value=basis):
            self.pub = view.materialize(self.s, outcome)
        write_json(self.outcome_path, {**outcome, "transcript_read_view": self.pub})

    def publish_history(self, *, bound=True, with_evidence=True):
        """A committed result whose selector no longer qualifies as current."""
        self.publish_old_version(with_evidence=with_evidence)
        v = archive.view
        self.readiness = self.s / "derived/readiness/session_readiness.json"
        self.pointer = self.s / v.DIRECTORY / "selection.json"
        self.template = self.s / v.PLAN / "review_decisions.template.jsonl"
        self.decisions = self.s / v.PLAN / "review_decisions.jsonl"
        self.progress = self.s / v.PLAN / "review_decisions_progress.json"
        outcome = v.read(self.outcome_path)
        snapshot = v.read(self.progress)["queue_snapshot"]
        outcome.update(schema="murmurmark.outcome/v1", session=str(self.s), review_queue_snapshot=snapshot,
                       selected_speaker_profile=outcome["speaker_resolution"]["selected_speaker_profile"])
        rd = v.read(self.readiness)
        rd.update(session_id=self.s.name, review_queue_snapshot=snapshot, use_gate=outcome["use_gate"],
                  verdict=outcome["verdict"])
        write_json(self.readiness, rd)
        basis = v.basis(self.s, outcome)
        basis["implementations"][0]["sha256"] = "1" * 64
        with patch.object(v, "basis", return_value=basis):
            self.pub = v.materialize(self.s, outcome)
        if not bound:
            del self.pub["pointer_sha256"]
        self.published = self.s / self.pub["path"]
        outcome["summary"]["transcript_path"] = self.pub["path"]
        write_json(self.outcome_path, {**outcome, "transcript_read_view": self.pub})

    def test_pre_read_view_archive_needs_a_receipt_for_the_selected_generation(self):
        self.publish_history()
        v = archive.view
        outcome = v.read(self.outcome_path)
        del outcome["transcript_read_view"]
        source = v.read(self.s / v.PROVISIONAL)
        text = self.s / source["selected_transcript"]["path"]
        outcome["summary"]["transcript_path"] = source["selected_transcript"]["path"]
        write_json(self.outcome_path, outcome)
        self.pointer.unlink()
        with self.assertRaisesRegex(ValueError, "legacy_publication_unverified"):
            archive.published_read(self.s)
        files = [self.s / "session.json", self.outcome_path, self.readiness, self.s / "dialogue.json", text]
        raw = [archive.selector.identity(self.s / f"audio/{track}/000001.caf", self.s)
               for track in ("mic", "remote")]
        for row in raw:
            (self.s / row["path"]).unlink()
        receipt = {"schema": "murmurmark.derived_compaction/v1", "mode": "transcript_only",
                   "status": "verified", "session": str(self.s), "raw_audio": raw,
                   "verification": {"passed": True, "raw_deleted": True, "retained_outputs_preserved": True},
                   "retained_outputs": [archive.selector.identity(path, self.s) for path in files]}
        location = self.s / "derived/retention/derived_compaction.json"
        write_json(location, receipt)
        self.assertEqual(archive.published_read(self.s)["markdown"]["path"], str(text.relative_to(self.s)))
        receipt["retained_outputs"][-1] = archive.selector.identity(self.published, self.s)
        write_json(location, receipt)
        with self.assertRaisesRegex(ValueError, "publication_not_retained"):
            archive.published_read(self.s)

    def test_changed_selection_roster_or_missing_unarchived_audio_is_not_history(self):
        self.publish_history()
        for relative in (archive.view.STRICT, archive.selector.DEFAULT_ROSTER):
            path = self.s / relative
            write_json(path, {"state": "selected", "selected_profile": "another"})
            with self.assertRaises(archive.PublicationError):
                archive.published_read(self.s)
            path.unlink()
        (self.s / "audio/mic/000001.caf").unlink()
        with self.assertRaisesRegex(archive.PublicationError, "compaction_unverified"):
            archive.published_read(self.s)

    def test_interrupted_publication_never_replaces_outcome_with_an_uncommitted_pointer(self):
        self.publish_history()
        v = archive.view
        outcome = v.read(self.outcome_path)
        pending = v.materialize(self.s, outcome)
        self.assertNotEqual(pending["generation"], self.pub["generation"])
        with self.assertRaisesRegex(archive.PublicationError, "publication_generation_conflict"):
            archive.published_read(self.s)
        write_json(self.outcome_path, {**outcome, "transcript_read_view": pending,
                                      "summary": {"transcript_path": pending["path"]}})
        self.assertEqual(archive.published_read(self.s)["markdown"]["path"], pending["path"])

    def test_legacy_outcome_must_commit_the_same_reading_generation(self):
        v = archive.view
        outcome = v.read(self.outcome_path)
        reference = outcome.pop("transcript_read_view")
        legacy = {key: reference[key] for key in ("path", "status", "generation")}
        for ref in (legacy, reference):
            current = {**outcome, "transcript_read_view": ref}
            self.assertEqual(v.verified_path(self.s, current), self.s / reference["path"])
        self.assertIsNone(v.verified_path(self.s, outcome))
        for change in ({"generation": "0" * 64}, {"status": "blocked"}, {"path": "other.md"},
                       {"pointer_sha256": "0" * 64}):
            stale = {**outcome, "transcript_read_view": {**legacy, **change}}
            self.assertIsNone(v.verified_path(self.s, stale))

    def test_committed_publication_is_display_only(self):
        self.publish_history()
        self.assertEqual(archive.published_read(self.s)["markdown"]["path"], self.pub["path"])
        self.assertFalse(archive.verify(self.s))
        self.assertFalse(archive.verified_read_view(self.s, self.pub["generation"]))
        self.assertIsNone(archive.view.verified_path(self.s, archive.view.read(self.outcome_path)))
        self.assertEqual(self.apply()[1], 2)
        self.assertTrue((self.s / "audio/mic/000001.caf").is_file())
        self.assertEqual(archive.published_read(self.s)["state"], "provisional")

    def test_historical_pair_does_not_use_a_directory_scan(self):
        self.publish_history()
        for path, key, wrong in (
            (self.outcome_path, "session", "sessions/another-meeting"),
            (self.outcome_path, "selected_profile", "another-profile"),
            (self.readiness, "session_id", "another-meeting"),
            (self.readiness, "use_gate", "pass"),
            (self.pointer, "generation", "0" * 64),
            (self.pointer, "markdown", {"path": "../transcript.md"}),
            (self.s / archive.view.PROVISIONAL, "state", "unavailable"),
            (self.s / archive.view.PROVISIONAL, "semantic_fingerprint", "0" * 64),
        ):
            with self.subTest(path=path.name, key=key):
                before = path.read_bytes()
                write_json(path, {**archive.view.read(path), key: wrong})
                with self.assertRaises((ValueError, KeyError)):
                    archive.published_read(self.s)
                path.write_bytes(before)
        for path in (self.published, self.published.with_suffix(".json"), self.pointer, self.template,
                     self.progress, self.s / "transcript.md", self.s / "dialogue.json"):
            with self.subTest(path=path.name):
                before = path.read_bytes()
                path.write_bytes(before + b" ")
                with self.assertRaises(ValueError):
                    archive.published_read(self.s)
                path.write_bytes(before)
        self.pointer.unlink()
        with self.assertRaises(FileNotFoundError):
            archive.published_read(self.s)

    def test_no_following_symlinks_even_with_identical_contents(self):
        self.publish_history()
        for path in (self.published, self.pointer, self.template, self.s / archive.view.PROVISIONAL):
            with self.subTest(path=path.name):
                copy = self.s.parent / ("external-" + path.name)
                path.rename(copy)
                path.symlink_to(copy)
                with self.assertRaises(ValueError):
                    archive.published_read(self.s)
                path.unlink()
                copy.rename(path)
        self.assertEqual(archive.published_read(self.s)["state"], "provisional")

    def remove_fixture_speaker_turns(self):
        path = self.s / "dialogue.json"
        dialogue = archive.view.read(path)
        del dialogue["utterances"][0]["speaker_turns"]
        write_json(path, dialogue)

    def test_unknown_parent_does_not_authorize_numbered_child_voices(self):
        self.publish_history(with_evidence=False)
        self.assertIn(b"remote_speaker_01", self.published.read_bytes())
        with self.assertRaisesRegex(ValueError, "read_view_unexpected_speaker"):
            archive.published_read(self.s)

    def test_inconsistent_unknown_archive_preserves_both_tracks(self):
        self.publish_old_version(with_evidence=False)
        manifest, code = self.apply()
        self.assertEqual(code, 2)
        self.assertIn("cannot_preserve_read_view:read_view_unexpected_speaker", manifest["eligibility"]["blockers"])
        for channel in ("mic", "remote"):
            self.assertTrue((self.s / f"audio/{channel}/000001.caf").is_file())

    def test_legacy_pair_replays_markdown_instead_of_trusting_rehashed_pointer(self):
        self.remove_fixture_speaker_turns()
        self.publish_history(bound=False, with_evidence=False)
        self.assertEqual(archive.published_read(self.s)["state"], "unavailable")
        self.published.write_text("## 00:01 remote_speaker_10\n")
        pointer = archive.view.read(self.pointer)
        pointer["markdown"].update(sha256=archive.view.sha(self.published), bytes=self.published.stat().st_size)
        write_json(self.pointer, pointer)
        with self.assertRaisesRegex(ValueError, "publication_markdown_mismatch"):
            archive.published_read(self.s)

    def test_manual_decision_supersedes_history_even_when_progress_is_stale(self):
        self.publish_history()
        self.decisions.write_bytes(self.template.read_bytes())
        with self.assertRaisesRegex(ValueError, "review_input_changed"):
            archive.published_read(self.s)
        self.refresh_answers()
        self.assertEqual(archive.published_read(self.s)["state"], "provisional")
        answer = json.loads(self.template.read_bytes())
        answer.update(decision="keep_me", status="done")
        self.decisions.write_text(json.dumps(answer) + "\n")
        self.refresh_answers()
        with self.assertRaisesRegex(ValueError, "review_decisions_changed"):
            archive.published_read(self.s)

    def refresh_answers(self):
        snapshot = archive.view.review.queue_snapshot([json.loads(self.decisions.read_bytes())],
                                                      self.template, self.decisions)
        write_json(self.progress, {"queue_snapshot": snapshot})
        write_json(self.readiness, {**archive.view.read(self.readiness), "review_queue_snapshot": snapshot})

    @unittest.skipUnless(BIN.is_file(), "built CLI required for end-to-end transcript read")
    def test_cli_default_reads_history_but_never_overrides_explicit_aggregate(self):
        self.publish_history()
        cmd = [str(BIN), "transcript", str(self.s), "--sessions-root", str(self.s.parent)]
        env = {**os.environ, "MURMURMARK_HOME": str(ROOT), "MURMURMARK_PYTHON": sys.executable}

        def invoke(*args):
            return subprocess.run([*cmd, *args], env=env, cwd=ROOT, capture_output=True, check=True)

        aggregate = self.s / "derived/transcript-simple/whisper-cpp/resolved/transcript.fixture.md"
        aggregate.parent.mkdir(parents=True, exist_ok=True)
        aggregate.write_bytes((self.s / "transcript.md").read_bytes())
        before = {p: archive.view.sha(p) for p in self.s.rglob("*") if p.is_file()}
        path = invoke("--path-only")
        self.assertEqual((ROOT / path.stdout.decode().strip()).resolve(), self.published)
        self.assertIn(b"historical publication:", path.stderr)
        self.assertIn(b"current_evidence: false", invoke().stdout)
        opened = subprocess.run([cmd[0], "open", *cmd[2:], "--kind", "transcript", "--path-only"],
                                env=env, cwd=ROOT, capture_output=True, check=True)
        self.assertEqual(opened.stdout, path.stdout)
        self.assertIn(b"historical publication:", opened.stderr)
        self.assertIn(b"historical provisional", invoke("--historical", "--path-only").stderr)
        self.assertEqual(invoke("--cat").stdout, self.published.read_bytes())
        for flags in (["--aggregate"], ["--profile", "fixture"]):
            explicit = invoke(*flags, "--path-only")
            self.assertNotIn(b"historical publication:", explicit.stderr)
            self.assertEqual((ROOT / explicit.stdout.decode().strip()).resolve(), aggregate)
        self.assertEqual(before, {p: archive.view.sha(p) for p in self.s.rglob("*") if p.is_file()})
        self.decisions.write_text('{"decision":"keep_me"}\n')
        stale = invoke("--path-only")
        self.assertNotIn(b"historical publication:", stale.stderr)
        self.assertEqual((ROOT / stale.stdout.decode().strip()).resolve(), aggregate)

    @unittest.skipUnless(BIN.is_file(), "built CLI required for end-to-end transcript read")
    def test_open_cannot_bypass_a_rejected_publication_via_readiness(self):
        self.publish_history()
        aggregate = self.s / "derived/transcript-simple/whisper-cpp/resolved/transcript.fixture.md"
        aggregate.parent.mkdir(parents=True, exist_ok=True)
        aggregate.write_bytes((self.s / "transcript.md").read_bytes())
        foreign = self.s.parent / "other-session.md"
        foreign.write_text("Another meeting")
        self.pointer.unlink()
        env = {**os.environ, "MURMURMARK_HOME": str(ROOT), "MURMURMARK_PYTHON": sys.executable}

        def invoke(cmd, *flags):
            return subprocess.run([BIN, cmd, self.s, "--sessions-root", self.s.parent, *flags],
                                  env=env, cwd=ROOT, capture_output=True)

        readiness = archive.view.read(self.readiness)
        for stale in (self.published, foreign):
            with self.subTest(path=stale.name):
                readiness["outputs"]["transcript"]["path"] = str(stale)
                write_json(self.readiness, readiness)
                opened = invoke("open", "--kind", "transcript", "--cat")
                self.assertEqual(opened.returncode, 0, opened.stderr)
                self.assertEqual(opened.stdout, aggregate.read_bytes())
                self.assertNotIn(b"historical publication:", opened.stderr)
        aggregate.unlink()
        aggregate.symlink_to(foreign)
        for args in (("transcript",), ("transcript", "--aggregate"), ("open", "--kind", "transcript")):
            with self.subTest(flags=args):
                refused = invoke(*args, "--cat")
                self.assertNotEqual(refused.returncode, 0)
                self.assertEqual(refused.stdout, b"")

    def test_legacy_replay_preserves_but_does_not_promote(self):
        self.publish_old_version()
        command = [sys.executable, str(ROOT / "scripts/verify-transcript-read-view.py"),
                   str(self.s), "--verify-only", "--expected-generation", self.pub["generation"]]
        self.assertEqual(subprocess.run(command, capture_output=True).returncode, 2)
        self.assertEqual(subprocess.run(command + ["--for-archive", "--print-path"], capture_output=True).returncode, 2)
        saved = {path: path.read_bytes() for path in (self.outcome_path, self.s / archive.view.PROVISIONAL,
                                                     self.s / self.pub["path"])}
        manifest, code = self.apply()
        self.assertEqual(code, 0, manifest["eligibility"])
        self.assertFalse((self.s / "audio/remote/000001.caf").exists())
        self.assertTrue(archive.verified_read_view(self.s, self.pub["generation"]))
        for path, data in saved.items():
            self.assertEqual(path.read_bytes(), data)

    def test_legacy_absence_stays_unavailable(self):
        self.remove_fixture_speaker_turns()
        view = archive.view
        template = self.s / view.PLAN / "review_decisions.template.jsonl"
        decisions = self.s / view.PLAN / "review_decisions.jsonl"
        template.write_bytes(b"")
        decisions.write_bytes(b"")
        write_json(self.s / view.PLAN / "review_decisions_progress.json",
                   {"queue_snapshot": view.review.queue_snapshot([], template, decisions)})
        self.publish_old_version(with_evidence=False)
        self.assertEqual(self.apply()[1], 0)
        self.assertTrue(archive.verified_read_view(self.s, self.pub["generation"]))
        self.assertEqual(archive.view.read(self.outcome_path)["speaker_resolution"]["state"], "unavailable")
        decisions.unlink()
        self.assertFalse(archive.verified_read_view(self.s, self.pub["generation"]))

    def test_receipt_alone_cannot_override_new_speaker_decisions(self):
        self.publish_old_version()
        self.assertEqual(self.apply()[1], 0)
        generation = self.pub["generation"]
        self.assertTrue(archive.verified_read_view(self.s, generation))
        for relative in (archive.selector.DEFAULT_ROSTER, archive.view.STRICT):
            with self.subTest(path=relative):
                path = self.s / relative
                self.assertFalse(path.exists())
                write_json(path, {"state": "selected"})
                self.assertFalse(archive.verified_read_view(self.s, generation))
                path.unlink()
                self.assertTrue(archive.verified_read_view(self.s, generation))

    def test_legacy_changed_manifest_or_queue_preserves_audio(self):
        self.publish_old_version()
        original = self.attribution.read_bytes()
        self.attribution.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "read_view_speaker_unverified"):
            self.compactor.verified_read_view(self.s)
        self.attribution.write_bytes(original)
        location = self.attribution.parent / "artifact_manifest.json"
        original_manifest = location.read_bytes()
        evidence = archive.view.read(location)
        evidence["artifacts"]["utterance_attribution.jsonl"] = None
        write_json(location, evidence)
        with self.assertRaisesRegex(ValueError, "read_view_speaker_unverified"):
            self.compactor.verified_read_view(self.s)
        location.write_bytes(original_manifest)
        (self.s / archive.view.PLAN / "review_decisions.jsonl").write_text("{}\n")
        manifest, code = self.apply()
        self.assertEqual(code, 2)
        self.assertIn("cannot_preserve_read_view:read_view_inputs_changed", manifest["eligibility"]["blockers"])
        self.assertTrue((self.s / "audio/remote/000001.caf").exists())

    def test_failed_live_verification_does_not_delete_audio(self):
        # The synthetic selection has no acoustic evidence for the live verifier.
        manifest, code = self.apply()
        self.assertEqual(code, 2)
        self.assertIn("cannot_preserve_read_view:read_view_not_current", manifest["eligibility"]["blockers"])
        self.assertTrue((self.s / "audio/remote/000001.caf").is_file())
        self.assertTrue((self.s / "derived/preprocess/audio/mic_for_asr.wav").is_file())

    def test_refused_upgrade_keeps_previous_receipt(self):
        self.args.mode = "keep_raw"
        # First establish an actual successful receipt; the later upgrade loses live evidence.
        self.assertEqual(self.apply()[1], 2)
        with patch.object(self.compactor.subprocess, "run", return_value=SimpleNamespace(returncode=0)):
            self.assertEqual(self.apply()[1], 0)
        self.assertTrue(archive.verified_read_view(self.s, self.pub["generation"]))
        receipt = self.s / "derived/retention/derived_compaction.json"
        before = receipt.read_bytes()
        self.args.mode = "transcript_only"
        self.assertEqual(self.apply()[1], 2)
        self.assertEqual(receipt.read_bytes(), before)
        self.assertTrue((self.s / "audio/remote/000001.caf").is_file())

    @unittest.skipUnless(BIN.is_file(), "built CLI required for end-to-end transcript read")
    def test_cli_reads_archived_file_with_provisional_warning(self):
        self.check_cli_read()

    @unittest.skipUnless(BIN.is_file(), "built CLI required for end-to-end transcript read")
    def test_cli_keeps_reading_provisional_generation_with_raw_present(self):
        self.args.mode = "keep_raw"
        self.check_cli_read()
        self.assertTrue((self.s / "audio/remote/000001.caf").is_file())

    def check_cli_read(self):
        self.publish_old_version()
        manifest, code = self.apply()
        self.assertEqual(code, 0, manifest["eligibility"])
        cmd = [str(BIN), "transcript", str(self.s), "--sessions-root", str(self.s.parent)]
        env = {**os.environ, "MURMURMARK_HOME": str(ROOT), "MURMURMARK_PYTHON": sys.executable}
        path = subprocess.run([*cmd, "--path-only"], env=env, cwd=ROOT, capture_output=True)
        self.assertEqual(path.returncode, 0, path.stderr.decode())
        self.assertEqual((ROOT / path.stdout.decode().strip()).resolve(), self.s / self.pub["path"])
        result = subprocess.run([*cmd, "--cat"], env=env, cwd=ROOT, capture_output=True, check=True)
        self.assertTrue(result.stdout.endswith((self.s / self.pub["path"]).read_bytes()))
        self.assertIn(b"audio was archived", result.stderr)
        self.assertIn(b"historical publication:", result.stderr)
        self.assertIn(b"attribution is provisional", result.stderr)

    def test_verified_provisional_publication_survives_only_as_the_same_generation(self):
        generation = self.pub["generation"]
        self.assertFalse(archive.verified_read_view(self.s, generation))
        with patch.object(self.compactor.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as check:
            manifest, code = self.apply()
        self.assertIn(generation, check.call_args.args[0])
        self.assertEqual(code, 0)
        self.assertEqual(manifest["verified_read_view_generation"], generation)
        self.assertTrue(archive.verified_read_view(self.s, generation))
        self.assertFalse(archive.verified_read_view(self.s, "0" * 64))
        for target in (self.s / self.pub["path"], self.s / archive.view.PROVISIONAL,
                       self.s / archive.view.PLAN / "review_decisions.jsonl",
                       self.s / "audio/remote/000001.caf"):
            with self.subTest(target=target):
                old = target.read_bytes() if target.exists() else None
                target.write_bytes(b"changed")
                self.assertFalse(archive.verified_read_view(self.s, generation))
                if old is None:
                    target.unlink()
                else:
                    target.write_bytes(old)
                self.assertTrue(archive.verified_read_view(self.s, generation))


if __name__ == "__main__":
    unittest.main()
