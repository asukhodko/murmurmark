#!/usr/bin/env python3
"""Offline tests for the shadow-only ASR window join; no recordings or models needed."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

import asr_chunk_reconciliation as join
import authoritative_asr_cache as cache
import bounded_evidence_compute as baseline


spec = importlib.util.spec_from_file_location("join_audit", Path(__file__).with_name("audit-asr-chunk-reconciliation.py"))
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)
shift = baseline.load_producer(protect_words=False).shift_transcription_row
PHRASE = "сначала обсудим этот вопрос."


def segment(text, start):
    tokens = []
    pos = start
    for word in text.split():
        tokens.append({"text": " " + word, "offsets": {"from": pos, "to": pos+200}})
        pos += 200
    return {"text": " " + text, "offsets": {"from": start, "to": pos}, "tokens": tokens}


def side(text, start, chunk):
    return join.Row("remote", chunk, 0, segment(text, start), f"raw_remote_{chunk:06d}")


def windows(left, right):
    return [{"index": 1, "hard_start_ms": 0, "hard_end_ms": 2000, "seek_ms": 0,
             "clip_duration_ms": 3000, "rows": [left]},
            {"index": 2, "hard_start_ms": 2000, "hard_end_ms": 4000, "seek_ms": 1000,
             "clip_duration_ms": 3000, "rows": [right]}]


class JoinTests(unittest.TestCase):
    def setUp(self):
        self.left = side("Перед этим " + PHRASE, 1200, 1)
        self.right = side(PHRASE + " Потом другой.", 1600, 2)

    def test_subwords_and_exact_remainder(self):
        chunks = windows(self.left.data, segment(self.right.text.strip(), 600))
        tokens = chunks[1]["rows"][0]["tokens"]
        tokens[:1] = [{"text": "[_BEG_]"}, {"text": " сна", "offsets": {"from": 600, "to": 700}},
                      {"text": "чала", "offsets": {"from": 700, "to": 800}}]
        source = deepcopy(chunks)
        rows, events = join.assemble(chunks, "remote", shift, set())
        before, after = join.materialize(rows, events)
        self.assertEqual(source, chunks)
        self.assertEqual(before[0], after[0])
        self.assertEqual(after[1]["text"], "Потом другой.")
        self.assertEqual(after[1]["start_ms"], 2400)
        self.assertEqual(after[1]["raw_id"], before[1]["raw_id"])
        self.assertEqual(events[0]["patch"]["aligned_tokens"][0], [2, 2, 1, 2])
        self.assertEqual(events[0]["patch"]["removed_token_range"], [1, 5])
        self.assertEqual(join.assemble(chunks, "remote", shift, {rows[0].raw_id})[1][0]["reason"], "mixed_speech")
        events[0]["patch"]["text"] = "другой."
        with self.assertRaisesRegex(ValueError, "nonduplicated_word_change"):
            join.materialize(rows, events)

    def test_whole_row_consumed_and_center_tie(self):
        chunks = windows(segment(PHRASE, 1590), segment(PHRASE, 600))
        rows, events = join.assemble(chunks, "mic", shift, set())
        before, after = join.materialize(rows, events)
        self.assertEqual([r["text"] for r in after], [" " + PHRASE, ""])
        self.assertIsNone(after[1]["start_ms"])
        self.assertEqual(after[1]["duplicate_in"], before[0]["raw_id"])
        chunks[0]["rows"][0] = segment(PHRASE, 1600)
        rows, events = join.assemble(chunks, "mic", shift, set())
        self.assertEqual([r.chunk for r in rows], [2])
        self.assertNotIn("patch", events[0])

    def test_left_cut_preserves_original_punctuation_and_unique_tail(self):
        left = segment("Нет, поправлю: " + PHRASE, 1200)
        right = segment(PHRASE + " Не 15, а 16.", 700)
        # The right continuation begins before the left copy ends; cut only on the left.
        for i, t in enumerate(right["tokens"]):
            t["offsets"] = {"from": 700 + 160 * i, "to": 860 + 160 * i}
        right["offsets"]["to"] = right["tokens"][-1]["offsets"]["to"]
        rows, events = join.assemble(windows(left, right), "remote", shift, set())
        before, after = join.materialize(rows, events)
        self.assertEqual(after[0]["text"], " Нет, поправлю:")
        self.assertEqual(after[0]["end_ms"], 1600)
        self.assertEqual(after[0]["duplicate_in"], before[1]["raw_id"])
        self.assertEqual(after[1], before[1])

    def test_two_seams_using_one_row_are_both_rejected(self):
        ending = "потом продолжим разбирать детали."
        middle = segment(PHRASE, 600)
        tail = segment(ending, 2600)
        middle["text"] += tail["text"]
        middle["tokens"] += tail["tokens"]
        middle["offsets"]["to"] = tail["offsets"]["to"]
        chunks = windows(segment(PHRASE, 1500), middle)
        chunks[1]["clip_duration_ms"] = 4000
        chunks.append({"index": 3, "hard_start_ms": 4000, "hard_end_ms": 6000, "seek_ms": 3000,
                       "clip_duration_ms": 3000, "rows": [segment(ending, 600)]})
        rows, events = join.assemble(chunks, "remote", shift, set())
        self.assertEqual([e["reason"] for e in events], ["competing_seams", "competing_seams"])
        before, after = join.materialize(rows, events)
        self.assertEqual(before, after)

    def test_repeat_or_unsupported(self):
        for phrase in ("Да.", "нет", "да да да да", "раз и два и", "мы не будем платить.",
                       "в пятницу к 14 часам", PHRASE + " " + PHRASE):
            with self.subTest(phrase=phrase):
                e = join.reconcile(side(phrase, 1000, 1), side(phrase, 1000, 2), (0, 6000))
                self.assertNotIn("patch", e)
        for other in (side(PHRASE, 2400, 2), side(PHRASE, 1990, 2),
                      side("сначала обсудим этот вопрос!", 1600, 2),
                      side("сначала обсудим второй вопрос.", 1600, 2),
                      side(PHRASE + " " + PHRASE, 1600, 2),
                      replace(self.right, chunk=3), replace(self.right, track="mic"),
                      replace(self.right, raw_id=self.left.raw_id)):
            self.assertNotIn("patch", join.reconcile(self.left, other, (1000, 4000)))
        self.assertNotIn("patch", join.reconcile(self.left, self.right, (1800, 3000)))

    def test_conflict_requires_listening(self):
        first = side("пока не хватает такой метрики дальше можно решить", 1000, 1)
        second = side("пока не хватает этой метрики дальше можно 4", 1000, 2)
        event = join.reconcile(first, second, (1000, 3000))
        self.assertEqual(event["reason"], "conflicting_versions")
        self.assertTrue(event["alternative"]["review_only"])
        self.assertEqual(event["alternative"]["text"].count("не хватает"), 1)
        self.assertNotIn("patch", event)

    def test_missing_or_unreliable_tokens(self):
        for mode in ("zero", "backwards", "missing", "foreign", "oversize", "multiword", "no_time"):
            chunks = windows(self.left.data, segment(PHRASE, 600))
            row = chunks[1]["rows"][0]
            tokens = row["tokens"]
            if mode == "zero":
                tokens[1]["offsets"]["to"] = 800
            elif mode == "backwards":
                tokens[1]["offsets"]["from"] = 700
            elif mode == "missing":
                del row["tokens"]
            elif mode == "foreign":
                tokens[0]["text"] += "!"
            elif mode == "oversize":
                tokens.extend([{"text": "[_BEG_]"}] * 513)
            elif mode == "multiword":
                tokens[0]["text"] += tokens.pop(1)["text"]
            elif mode == "no_time":
                del tokens[0]["offsets"]["from"]
            rows, events = join.assemble(chunks, "remote", shift, set())
            self.assertNotIn("patch", events[0], mode)
            before, after = join.materialize(rows, events)
            self.assertEqual(before, after)

    def test_both_centres_rejected(self):
        for reliable in (True, False):
            a = segment(PHRASE, 1610)
            if not reliable:
                for t in a["tokens"]:
                    t["offsets"] = {"from": 2410, "to": 2410}
            rows, events = join.assemble(windows(a, segment(PHRASE, 590)), "remote", shift, set())
            self.assertEqual(rows, [])
            self.assertEqual(events[0]["reason"], "possible_omission")
            self.assertEqual(bool(events[0]["evidence"]), reliable)
            self.assertNotIn("patch", events[0])

    def test_multiple_pairs_and_reordering(self):
        chunks = windows(self.left.data, segment(self.right.text.strip(), 600))
        chunks[1]["rows"].append(segment("перебивание", 1200))
        self.assertEqual(join.assemble(chunks, "remote", shift, set())[1][0]["reason"], "multiple_intersections")
        chunks[1]["rows"] = [segment(self.right.text.strip(), 700), segment("перебивание", 1410)]
        self.assertEqual(join.assemble(chunks, "remote", shift, set())[1][0]["reason"], "would_reorder")


def fixture(session):
    folder = session / audit.ASR
    raw = folder / "raw"
    source = folder / "prepared-audio" / "remote.wav"
    source.parent.mkdir(parents=True)
    with wave.open(str(source), "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        w.writeframes(b"\x01\x00" * 64000)
    engine = cache.output_fingerprint(source)
    config = {"engine_identity": {"model": engine, "binary": engine}, "decode_contract": {},
              "source_audio": cache.file_fingerprint(source), "asr_mode": "windowed", "audio_prep": "test"}
    chunks = windows(segment(PHRASE, 1590), segment(PHRASE, 600))
    saved = []
    for c in chunks:
        path = raw / "chunks" / "remote" / str(c["index"])
        c.update(json=str(path.with_suffix(".json")), meta=str(path.with_suffix(".meta.json")),
                 wav=str(path.with_suffix(".wav")), hard_start_sample=c["hard_start_ms"] * 16,
                 hard_end_sample=c["hard_end_ms"] * 16, seek_sample=c["seek_ms"] * 16,
                 clip_end_sample=(c["seek_ms"] + c["clip_duration_ms"]) * 16)
        rows = c.pop("rows")
        saved.append(shift(rows[0], c["seek_ms"]))
        cache.atomic_write_json(Path(c["json"]), {"transcription": rows})
        cache.slice_pcm_wav(source, Path(c["wav"]), c["seek_sample"], c["clip_end_sample"])
        identity = cache.build_chunk_identity(track="remote", role="Colleagues", spec=c, chunk_wav=Path(c["wav"]),
                                              model=source, whisper_cli=source, decode={}, audio_prep="test")
        c["identity_sha256"] = cache.content_sha256(identity)
        cache.atomic_write_json(Path(c["meta"]), cache.build_chunk_cache_entry(
            identity=identity, json_path=Path(c["json"]), origin="batch_decode", created_at="test",
            source={"prepared_audio": config["source_audio"]}))
    report = {"schema": "murmurmark.whisper_cpp_chunk_cache_report/v2", "track": "remote", "status": "completed",
              "source_audio": config["source_audio"], "chunks": chunks, "chunks_total": 2, "chunks_completed": 2,
              "limited_duration_ms": 4000}
    cache.atomic_write_json(raw / "chunks/remote/chunk_cache_report.json", report)
    cache.atomic_write_json(raw / "remote.json", {"transcription": saved})
    cache.atomic_write_json(raw / "remote.meta.json", cache.build_raw_cache_entry(
        config=config, json_path=raw / "remote.json", created_at="test"))
    ids = ["raw_remote_000001", "raw_remote_000002"]
    text = PHRASE + " " + PHRASE
    cache.atomic_write_json(folder / "resolved/raw_segments.json", {"segments": [
        {"id": rid, "source_track": "remote", "text": PHRASE,
         "start": r["offsets"]["from"] / 1000, "end": r["offsets"]["to"] / 1000}
        for rid, r in zip(ids, saved)]})
    cache.atomic_write_json(folder / "resolved/candidate_utterances.json", {"candidates": [
        {"id": "c1", "source_track": "remote", "source_segments": ids, "text_raw": text}]})
    cache.atomic_write_json(session / audit.SELECTION, {})
    cache.atomic_write_json(session / "dialogue.json", {"utterances": [
        {"id": "u1", "role": "remote", "speaker_label": "Colleagues", "source_track": "remote",
         "source_candidate_id": "c1", "quality": {}, "start": 1.59, "end": 2.4,
         "source_start": 1.59, "source_end": 2.4, "text": text}]})
    cache.atomic_write_bytes(session / "transcript.md", f"# Test\n\n## 00:01 Colleagues\n\n{text}\n".encode())
    return {"reader": ["transcript.md", "dialogue.json"]}


class ArchiveTests(unittest.TestCase):
    def test_projection_and_replay(self):
        with tempfile.TemporaryDirectory() as work:
            session = Path(work).resolve()
            rec = fixture(session)
            links = audit.reader_links(session, rec)
            result, _ = audit.score_track(session, "remote", links, shift)
            reader = result["events"][0]["reader"]
            self.assertEqual(reader["preview_only"], PHRASE)
            self.assertEqual(reader["role"], "remote")
            path = session / "audit.json"
            audit.output(path, cache.canonical_json_bytes(result), False)
            second, _ = audit.score_track(session, "remote", links, shift)
            audit.output(path, cache.canonical_json_bytes(second), True)
            self.assertIn(b"visible_pair", audit.preview("D1", second))
            with self.assertRaisesRegex(ValueError, "replay_mismatch"):
                audit.output(path, b"tampered", True)
            links["reader"]["c1"][0]["text"] = PHRASE
            result, _ = audit.score_track(session, "remote", links, shift)
            self.assertEqual(result["events"][0]["reader"]["status"], "single_copy_already_visible")
            cache.atomic_write_bytes(session / "transcript.md", b"# Broken\n")
            with self.assertRaisesRegex(ValueError, "incomplete_reader"):
                audit.reader_links(session, rec)

    def test_reader_rejects_recycled_id_or_different_role(self):
        with tempfile.TemporaryDirectory() as work:
            session = Path(work).resolve()
            rec = fixture(session)
            for mode, expected in (("time", "segment_absent_or_changed"),
                                   ("role", "role_time_or_turn_conflict"),
                                   ("ambiguous", "ambiguous_candidate")):
                with self.subTest(mode=mode):
                    links = audit.reader_links(session, rec)
                    if mode == "time":
                        links["segments"]["raw_remote_000001"]["start"] += 0.01
                    elif mode == "role":
                        links["reader"]["c1"][0]["role"] = "me"
                    else:
                        links["raw"]["raw_remote_000002"].append({"id": "c2"})
                    result, _ = audit.score_track(session, "remote", links, shift)
                    reader = result["events"][0]["reader"]
                    self.assertEqual(reader["status"], expected)
                    self.assertNotIn("preview_only", reader)

    def test_chunk_tampering(self):
        with tempfile.TemporaryDirectory() as work:
            session = Path(work).resolve()
            fixture(session)
            base = session / audit.ASR / "raw/chunks/remote/1"
            base.with_suffix(".wav").unlink()
            self.assertEqual(audit.windows(session, "remote")[1], 2)
            cache.atomic_write_json(base.with_suffix(".json"), {"transcription": []})
            with self.assertRaisesRegex(ValueError, "chunk_identity_mismatch"):
                audit.windows(session, "remote")

    def test_cohort_and_fail_closed(self):
        root = Path("/synthetic")
        development = ["lab"]
        control = [f"case{i}" for i in range(1, 11)]
        def sources(session, reader):
            return {"name": session.name, "reader": reader,
                    "files": {f"audio/{k}/000001.caf": f"{session.name}:{k}" for k in audit.TRACKS}}

        with patch.object(audit, "sources", sources), patch.object(audit, "CLI", Path(__file__)), \
                patch.object(audit, "read", lambda p: {"session_id": p.parent.name}), \
                patch.object(audit, "reader_pair", lambda p: []):
            with self.assertRaisesRegex(ValueError, "repeated_session"):
                audit.manifest(root, development, control + development)
            frozen = json.loads(cache.canonical_json_bytes(audit.manifest(root, development, control)))
            audit.check_inputs(root, frozen)
            frozen["policy"] = "other"
            with self.assertRaisesRegex(ValueError, "inputs_or_code_changed"):
                audit.check_inputs(root, frozen)
        with self.assertRaisesRegex(ValueError, "insufficient_controls"):
            audit.summarize(frozen, {"D1": {}, "H1": {"mic": {"seams": 300}}})
        with self.assertRaisesRegex(ValueError, "external_input"):
            audit.local(root, "../escape")


if __name__ == "__main__":
    unittest.main()
