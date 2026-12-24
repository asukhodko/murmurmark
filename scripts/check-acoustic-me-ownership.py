#!/usr/bin/env python3
"""Offline role and acoustic regressions. No corpus, model, network or audio output."""

from copy import deepcopy
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf

import acoustic_me_corpus as corpus
import acoustic_me_evaluation as evaluation
import acoustic_me_ownership as testee
import acoustic_me_signal as sound
from asr_chunk_reconciliation import Row
from authoritative_asr_cache import content_sha256

runner = runpy.run_path(str(Path(__file__).with_name("audit-acoustic-me-ownership.py")))
reader = runpy.run_path(str(Path(__file__).with_name("read-acoustic-me-ownership.py")))
TEXT = "проверили новую сборку"


def example(delay=-1800):
    """Broadband reference, delayed attenuated copy and independent periodic residual."""
    random = np.random.default_rng(42)
    n = 12 * sound.RATE
    reference = random.normal(0, 0.05, n).astype("f")
    reference[2 * sound.RATE:6 * sound.RATE] = 0
    local = np.zeros(n, dtype="f")
    local[4 * sound.RATE:8 * sound.RATE] = np.tile(random.normal(0, 0.05, 50), 640)
    echo = np.roll(reference, delay)
    clean = 0.012 * echo + local
    tracks = (0.4 * echo + local, reference, clean, clean.copy())
    return sound.classify(*sound.features(tracks, 0, n - sound.FRAME + 1))


def raw(track, start, text=TEXT, chunk=1, rid="source"):
    tokens = [{"text": " " + w, "offsets": {"from": start + 300 * i, "to": start + 300 * i + 300}}
              for i, w in enumerate(text.split())]
    return Row(track, chunk, 0, {"text": " " + text, "offsets": {
        "from": start, "to": tokens[-1]["offsets"]["to"]}, "tokens": tokens}, rid)


def inputs(start, kept, *, copy=True):
    remote_text = TEXT if copy else "другой человек говорит"
    mic = raw("mic", start)
    ref = raw("remote", start + 225, remote_text, rid="digital")
    candidate = SimpleNamespace(id="mic", source_track="mic", text_raw=TEXT, start_ms=start,
                                end_ms=start + 900, display_start_ms=start, display_end_ms=start + 900,
                                source_segments=["source"], repair={}, echo_features={},
                                asr_features={"token_avg_prob": 0.96})
    other = SimpleNamespace(id="remote", source_track="remote", source_segments=["digital"])
    decision = dict(source_track="mic", final_role="me" if kept else None,
                    decision="keep" if kept else "drop", matched_remote_candidate_id="remote",
                    reason="strong_local_only" if kept else "remote_leak_echo_overlap")
    published = []
    for row in ([mic, ref] if kept else [ref]):
        published.append(dict(id=row.track, source_track=row.track, role="me" if row is mic else "remote",
                              text=row.text.strip(), start=row.start / 1000, end=row.end / 1000,
                              source_candidate_id=row.track, quality={}))
    return {"published": published, "clean": deepcopy(published),
            "turns": [dict(utterance_id=t["id"], text=t["text"], role=t["role"]) for t in published],
            "questions": [], "queue_state": "current", "conflicts": [], "candidates": [candidate, other],
            "segments": {"source": {"source_track": "mic"}}, "decisions": {"mic": decision},
            "tracks": {"mic": ({"source": mic}, [], {}), "remote": ({"digital": ref}, [], {})}}


class Ownership(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.signal = example()

    def test_signed_lag_silence_and_overlap(self):
        for delay in (-1800, 680):
            signal = example(delay)
            self.assertEqual(signal.interval(500, 1400)["lag_ms"], delay / 8)
            self.assertEqual(signal.interval(500, 1400)["local"], 0)
            self.assertEqual(signal.interval(3000, 3900)["voice"], 0)
            self.assertGreater(signal.interval(4900, 5400)["local"], 18)
            self.assertGreater(signal.interval(6800, 7500)["double"], 25)
            self.assertIsNone(signal.interval(550, 550))
            self.assertIsNone(signal.interval(550, 552))

    def test_silent_reference_has_no_fictitious_delay(self):
        zero = np.zeros(3 * sound.RATE, dtype="f")
        value = sound.classify(*sound.features([zero] * 4, 0, len(zero) - sound.FRAME + 1))
        row = value.interval(1000, 2000)
        self.assertIsNone(row["lag_ms"])
        self.assertEqual(row["gap"], row["frames"])
        self.assertEqual(row["local"] + row["echo"], 0)
        self.assertFalse(value.calibration["calibrated"])

    def test_preserved_duplicate_and_reversible_shadow(self):
        chain = inputs(500, True)
        before = deepcopy(chain["published"])
        event, = testee.audit(chain, self.signal)
        self.assertEqual(event["action"], "suppress_echo")
        diff = testee.project(chain, [event])
        self.assertEqual(diff["shadow"], content_sha256(before[1:]))
        self.assertEqual(chain["published"], before)
        self.assertFalse(diff["published"])

    def test_repair_with_only_rejected_remote_copy_is_protected(self):
        chain = inputs(500, True)
        chain["candidates"][0].repair = {"action": "micro_reasr"}
        chain["tracks"]["remote"] = ({}, [raw("remote", 725, rid="")], {})
        event, = testee.audit(chain, self.signal)
        self.assertEqual(event["signal"], "echo")
        self.assertEqual(event["reason"], "no_independent_published_copy")
        self.assertEqual(event["action"], testee.UNCHANGED)

    def test_restore_survives_simultaneous_digital_speech(self):
        chain = inputs(6800, False, copy=False)
        event, = testee.audit(chain, self.signal)
        self.assertEqual(event["signal"], "local_during_playback")
        self.assertEqual(event["action"], "restore_me")
        self.assertEqual(testee.project(chain, [event])["changes"][0]["row"]["source_track"], "mic")
        other, = testee.audit(inputs(6800, False), self.signal)
        self.assertEqual(other["reason"], "competing_digital_words")

    def test_short_reply_is_not_deleted_even_with_a_digital_match(self):
        chain = inputs(500, True)
        chain["candidates"][0].text_raw = "Ага"
        for layer in ("turns", "published", "clean"):
            for row in chain[layer]:
                row["text"] = "Ага"
        for track in ("mic", "remote"):
            for row in chain["tracks"][track][0].values():
                row.data["text"] = " Ага"
                row.data["tokens"] = [{"text": " Ага", "offsets": row.data["offsets"]}]
        event, = testee.audit(chain, self.signal)
        self.assertEqual(event["signal"], "echo")
        self.assertTrue(testee.retained_copy(event))
        self.assertEqual(event["reason"], "short_or_protected")
        self.assertEqual(testee.project(chain, [event])["changes"], [])

    def test_protect_review_provenance_and_unmeasured_intervals(self):
        original, = testee.audit(inputs(500, True), self.signal)
        for changes in ({"review": True}, {"calibrated": False}, {"role_drift": True},
                        {"sole_link": False}, {"published": []}, {"time_problem": "unknown"},
                        {"queue_state": "stale"}, {"text": "не проверили новую сборку"}):
            self.assertEqual(testee.decide({**original, **changes})[0], testee.UNCHANGED)
        chain = inputs(500, True)
        chain["questions"].append({"utterance_ids": ["mic"]})
        guarded, = testee.audit(chain, self.signal)
        self.assertEqual(guarded["reason"], "review_or_mixed_source")
        chain["turns"][1]["text"] = "другая реплика"
        hidden, = testee.audit(chain, self.signal)
        self.assertEqual(hidden["reason"], "no_independent_published_copy")

    def test_boundary_repeat_and_zero_time_not_silently_spliced(self):
        chain = inputs(6800, False, copy=False)
        c = chain["candidates"][0]
        c.source_segments.append("second")
        c.text_raw = TEXT + " сборку завтра"
        chain["segments"]["second"] = {"source_track": "mic"}
        chain["tracks"]["mic"][0]["second"] = raw("mic", 7410, "сборку завтра", 2, "second")
        event, = testee.audit(chain, self.signal)
        self.assertEqual(event["reason"], "repeated_boundary_word")
        chain = inputs(6800, False, copy=False)
        chain["tracks"]["mic"][0]["source"].data["tokens"][0]["offsets"]["to"] = 6800
        event, = testee.audit(chain, self.signal)
        self.assertIsNone(event["words"][0]["audio"])
        self.assertEqual(event["action"], testee.UNCHANGED)

    def test_blind_slots_and_paired_counts(self):
        examples = [inputs(500, True), inputs(6800, False, copy=False)]
        events = [testee.audit(chain, self.signal)[0] for chain in examples]
        slots = testee.sample("H01", events)
        self.assertEqual(len(slots), 2)
        self.assertEqual(set(slots[0]), {"id", "case", "start_ms", "end_ms"})
        control = {"H01": {"result": {"events": events, "sample": slots}}}
        missing = evaluation.qualify(control, {})
        self.assertEqual(missing["decision"], "REFERENCE_INSUFFICIENT")
        self.assertIsNone(missing["direct"]["errors"]["false_me"]["base_words"])
        answers = {testee.slot_id("H01", e): {"owner": owner, "words": [
            {"text": w["surface"], "ms": w["ms"]} for w in e["words"]]}
                   for e, owner in zip(events, ("echo", "me"))}
        result = evaluation.qualify(control, answers)
        for error in ("false_me", "lost_me"):
            self.assertEqual(result["direct"]["errors"][error], {
                "base_words": 3, "base_ms": 900, "shadow_words": 0, "shadow_ms": 0})
        self.assertEqual(result["additional_meetings"], 5)
        self.assertEqual(result["decision"], "REFERENCE_INSUFFICIENT")
        answers[testee.slot_id("H01", events[0])]["owner"] = "me"
        self.assertEqual(evaluation.qualify(control, answers)["decision"], "DO_NOT_PROMOTE")
        self.assertEqual(evaluation.duration([(100, 200), (150, 210), (250, 300)]), 160)
        with self.assertRaises(ValueError):
            evaluation.score({"R01": control["H01"]}, {}, direct=True)

    def test_frozen_inputs_and_digest_guard(self):
        rec = {"name": "a", "id": "session", "files": dict(zip(corpus.RAW, ("x", "y")))}
        with self.assertRaisesRegex(ValueError, "duplicate"):
            corpus.disjoint({"D01": rec, "H01": dict(rec, name="b", id="another")}, set())
        with self.assertRaisesRegex(ValueError, "previously"):
            corpus.disjoint({"H01": rec}, {"x"})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            path = root / "case.json"
            corpus.store(path, {"result": {}, "sha256": "wrong", "case": "D01",
                                "seal": "test", "elapsed_sec": 1})
            with self.assertRaisesRegex(ValueError, "stale"):
                runner["checkpoint"](path, "D01", "test")
            with self.assertRaisesRegex(ValueError, "stale"):
                corpus.store(path, {})
            (root / "alias").symlink_to(root)
            with self.assertRaisesRegex(ValueError, "unsafe"):
                corpus.store(root / "alias/other.json", {})

    def test_word_gain_does_not_hide_insufficient_time_gain(self):
        # Six artificial, already disjoint inputs to the scoring layer, not a corpus claim.
        echo, = testee.audit(inputs(500, True), self.signal)
        reply, = testee.audit(inputs(6800, False, copy=False), self.signal)
        missed = dict(reply, id="unresolved", action=testee.UNCHANGED, interval_ms=[8000, 11500])
        events = [echo, reply, missed]
        controls, answers = {}, {}
        for i in range(6):
            key = f"H{i + 1:02}"
            controls[key] = {"result": {"events": events, "sample": testee.sample(key, events)}}
            for event in events:
                answers[testee.slot_id(key, event)] = {
                    "owner": "echo" if event is echo else "me",
                    "words": [{"text": w["surface"], "ms": w["ms"]} for w in event["words"]],
                }
            last = answers[testee.slot_id(key, missed)]["words"]
            for word, start in zip(last, (8000, 9000, 10000)):
                word["ms"] = [start, start + 1000]
        outcome = evaluation.qualify(controls, answers)
        self.assertEqual(outcome["direct"]["fixed"], 12)
        self.assertIn("lost_me_ms_gain_unproven", outcome["blockers"])
        self.assertNotIn("lost_me_words_gain_unproven", outcome["blockers"])
        self.assertFalse(outcome["promotion_allowed"])
        for key in controls:
            # 900 / (900 + 2700) reaches 25% exactly. Production still needs independent gates.
            answers[testee.slot_id(key, missed)]["words"][-1]["ms"][1] = 10700
        outcome = evaluation.qualify(controls, answers)
        self.assertEqual(outcome["blockers"], ["production_parity_cold_and_rollback_unverified"])
        self.assertEqual(outcome["decision"], "DO_NOT_PROMOTE")
        self.assertFalse(outcome["promotion_allowed"])
        answers[testee.slot_id("H01", reply)] = {"owner": "mixed"}
        self.assertEqual(evaluation.qualify(controls, answers)["decision"], "REFERENCE_INSUFFICIENT")

    def test_resume_only_missing_and_compare_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp).resolve()
            fake = {"phases": {"noise": True}}
            state = {"L01": {}, "L02": {}}
            env = runner["evaluate"].__globals__
            with patch.dict(env, version=lambda _: {"inputs": "test"}), patch.object(corpus, "verify"), \
                    patch.dict(env, measure=lambda s, k, r: (fake, 1.0)):
                call = lambda op, limit=None: runner["evaluate"](out, out, state, op, limit)
                call("seal")
                call("run", 1)
                self.assertFalse((out / "summary.json").exists())
                stamp = (out / "cases/L01.json").stat().st_mtime_ns
                call("run")
                call("replay")
                self.assertEqual((out / "cases/L01.json").stat().st_mtime_ns, stamp)
                with patch.dict(env, measure=lambda s, k, r: ({}, 0.1)):
                    with self.assertRaisesRegex(ValueError, "nondeterministic"):
                        call("replay")

    def test_archived_evidence_needs_anchor_not_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            out = corpus.private(root)
            corpus.store(out / "inputs.json", {"cases": {"L01": {}}, "baseline": {}})
            corpus.store(out / "seal.json", {"profile": corpus.PROFILE, "baseline": {},
                                             "inputs": corpus.sha(out / "inputs.json")})
            seal = corpus.sha(out / "seal.json")
            record = {"case": "L01", "seal": seal, "sha256": content_sha256({"phases": {}}),
                      "elapsed_sec": 1.0, "result": {"phases": {}}}
            path = out / "cases/L01.json"
            corpus.store(path, record)
            summary = runner["aggregate"]({"L01": record}, seal)
            corpus.store(out / "summary.json", summary)
            digest = corpus.sha(out / "summary.json")
            self.assertEqual(reader["archive"](root, digest)[0], summary)
            with self.assertRaisesRegex(ValueError, "digest_mismatch"):
                reader["archive"](root, "untrusted")
            # Even an internally consistent replacement result is not the reviewed checkpoint.
            path.unlink()
            corpus.store(path, dict(record, result={}, sha256=content_sha256({})))
            with self.assertRaisesRegex(ValueError, "summary_mismatch"):
                reader["archive"](root, digest)

    def test_blind_reference_rejects_agent_stale_and_nonqueued_answers(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp).resolve()
            path = out / "reference.json"
            summary = {"seal": "current", "review": [{"id": "blind"}]}
            data = {"source": "reference", "seal": "current", "answers": {"blind": {"owner": "mixed"}}}
            corpus.store(path, data)
            read = reader["reference_answers"]
            self.assertEqual(read(out, summary, corpus.sha(path)), data["answers"])
            with self.assertRaisesRegex(ValueError, "digest_mismatch"):
                read(out, summary, "wrong")
            for alteration in ({"source": "diagnostics"}, {"seal": "older"}, {"answers": {}},
                               {"answers": {"outside": {"owner": "me"}}}):
                path.unlink()
                corpus.store(path, {**data, **alteration})
                with self.assertRaisesRegex(ValueError, "wrong_reference|outside_blind_queue"):
                    read(out, summary, corpus.sha(path))

    def test_frozen_inventory_permits_added_but_not_changed_receipts(self):
        root = Path.cwd().resolve()
        rec = {"name": "meeting", "files": {"session.json": "original"}}
        added = {f"derived/retention/derived_compaction{suffix}.json": "new" for suffix in ("", ".pending")}
        current = dict(rec, files={**rec["files"], **added})
        with patch.object(corpus, "capture", side_effect=lambda *_: deepcopy(current)):
            with self.assertRaisesRegex(ValueError, "input_changed"):
                corpus.verify(root, "D01", rec)
            self.assertEqual(reader["frozen_session"](root, "D01", rec), (root / "meeting", added))
            for name in added:
                older = dict(rec, files={**rec["files"], name: "different"})
                with self.assertRaisesRegex(ValueError, "input_changed"):
                    reader["frozen_session"](root, "D01", older)
            current["files"]["derived/review/answers.json"] = "new"
            with self.assertRaisesRegex(ValueError, "unexpected_new_evidence"):
                reader["frozen_session"](root, "D01", rec)

    def test_frozen_replay_rechecks_evidence_and_never_resaves_it(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(corpus, "HISTORY", ()):
            root = Path(tmp).resolve()
            out = corpus.private(root)
            session = root / "lab"
            corpus.store(session / "session.json", {"session_id": "lab-id"})
            corpus.store(session / corpus.LAB / "inspection.json", {"accepted": True})
            corpus.store(session / corpus.LAB / "phase_inventory.jsonl", {
                "kind": "silence", "accepted": True, "analysis_start_sec": 1, "analysis_end_sec": 2})
            for i, name in enumerate((*corpus.RAW, corpus.CLEAN, corpus.MIC_ASR)):
                path = session / name
                path.parent.mkdir(parents=True, exist_ok=True)
                sf.write(path, np.zeros(24000 + i), sound.RATE,
                         format="CAF" if path.suffix == ".caf" else "WAV")
            inputs = corpus.freeze(root, [], session.name, [], [])
            corpus.store(out / "inputs.json", inputs)
            (out / "experiment.lock").touch()
            for action in ("seal", "run"):
                runner["evaluate"](root, out, inputs["cases"], action, None)
            digest = corpus.sha(out / "summary.json")
            checkpoint = out / "cases/L01.json"
            stamp = checkpoint.stat().st_mtime_ns
            reader["replay_frozen"](root, digest)
            self.assertEqual(checkpoint.stat().st_mtime_ns, stamp)
            self.assertEqual(corpus.sha(out / "summary.json"), digest)
            with patch.dict(reader["audit"], measure=lambda *_: ({}, 0.1)):
                with self.assertRaisesRegex(ValueError, "nondeterministic"):
                    reader["replay_frozen"](root, digest)
            later = session / corpus.LAB / "new.json"
            corpus.store(later, {})
            with self.assertRaisesRegex(ValueError, "unexpected_new_evidence"):
                reader["replay_frozen"](root, digest)
            later.unlink()
            (session / corpus.RAW[0]).write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "input_changed"):
                reader["replay_frozen"](root, digest)

    def test_blind_play_checks_both_sources_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            session = {"name": "meeting", "files": {}}
            slot = {"start_ms": 200, "end_ms": 1200}
            for name in corpus.RAW:
                path = root / session["name"] / name
                path.parent.mkdir(parents=True)
                sf.write(path, np.zeros(3 * 8000, dtype="f"), 8000, format="CAF")
                session["files"][name] = corpus.sha(path)
            played = []

            def inspect(cmd, **kwargs):
                clip = Path(cmd[1])
                self.assertEqual(cmd[0], "afplay")
                self.assertEqual(sf.info(clip).frames, 17600)
                played.append(clip)

            with patch("subprocess.run", side_effect=inspect):
                reader["play"](root, session, slot)
                self.assertEqual([p.stem for p in played], ["mic", "remote"])
                self.assertFalse(any(p.exists() for p in played))
                session["files"][corpus.RAW[-1]] = "modified"
                with self.assertRaisesRegex(ValueError, "raw_changed"):
                    reader["play"](root, session, slot)
                self.assertEqual(len(played), 2)


if __name__ == "__main__":
    unittest.main()
