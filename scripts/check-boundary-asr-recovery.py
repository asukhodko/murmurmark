#!/usr/bin/env python3
"""Offline behavior checks for the research reader, splice rules, cache and replay."""

from copy import deepcopy
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch
import wave

import authoritative_asr_cache as cache
import boundary_asr_corpus as corpus
from boundary_asr_decode import Witness
import boundary_asr_recovery as algo
from murmurmark_deadline import ActionStopped, BUDGET_EXIT


audit = runpy.run_path(str(Path(__file__).with_name("audit-boundary-centered-asr.py")), run_name="audit_tests")
shift = corpus.baseline.load_producer(protect_words=False).shift_transcription_row
TEXT = "проверили новую сборку"


def segment(text, start):
    tokens = [{"text": " " + word, "offsets": {"from": start + i * 200, "to": start + i * 200 + 200}}
              for i, word in enumerate(text.split())]
    return {"text": " " + text, "offsets": {"from": start, "to": tokens[-1]["offsets"]["to"]}, "tokens": tokens}


def inputs(text=TEXT):
    before = segment("до этого", 59900)
    before["offsets"]["from"] = before["tokens"][0]["offsets"]["from"] = 59500
    after = segment("после обеда", 61000)
    other = segment("до этого " + text, 4800)
    other["offsets"]["from"] = other["tokens"][0]["offsets"]["from"] = 0
    windows = [
        {"index": 1, "seek_ms": 0, "clip_duration_ms": 65000, "hard_start_ms": 0, "hard_end_ms": 60000,
         "rows": [before, segment(text, 60300)]},
        {"index": 2, "seek_ms": 55000, "clip_duration_ms": 65000, "hard_start_ms": 60000, "hard_end_ms": 120000,
         "rows": [other, segment("после обеда", 6000)]},
    ]
    return {"windows": windows, "saved": [shift(before, 0), shift(after, 0)]}


def witness(text=TEXT):
    return {"track": "remote", "start_sample": 51000 * 16, "end_sample": 69000 * 16,
            "rows": [segment("до этого " + text, 8900)]}


def inspect(source=None, track="remote"):
    return algo.evidence(track, source or inputs(), {"turns": []}, shift)[0]


class Recovery(unittest.TestCase):
    def test_loss_past_boundary_and_exact_original_rows(self):
        src = inputs()
        frozen = deepcopy(src)
        e = inspect(src)
        self.assertEqual(e["gap_ms"][0], 60300)
        self.assertEqual(e["boundary_ms"], 60000)
        self.assertEqual(e["candidate"]["keys"], TEXT.split())
        algo.adjudicate(e, witness(), shift)
        rows = algo.assemble_shadow([e], src["saved"])
        self.assertEqual([r["text"] for r in rows], [" до этого", TEXT, " после обеда"])
        self.assertEqual(rows[1]["start_ms"], 60300)
        self.assertEqual(rows[1]["end_ms"], 60900)
        self.assertFalse(e["insertion"]["publishable"])
        self.assertIsNone(e["insertion"]["speaker"])
        self.assertEqual(src, frozen)

    def test_all_rejected_rows_and_subword_tokens(self):
        src = inputs()
        first = segment("проверили новую", 60300)
        first["tokens"][:1] = [{"text": "[_BEG_]"}, {"text": " прове", "offsets": {"from": 60300, "to": 60400}},
                                {"text": "рили", "offsets": {"from": 60400, "to": 60500}}]
        src["windows"][0]["rows"][1:] = [first, segment("сборку", 60700)]
        e = inspect(src)
        self.assertEqual(e["candidate"]["left"][0]["tokens"], [1, 2])
        self.assertEqual(e["candidate"]["left"][-1]["row"], 2)
        self.assertEqual(algo.radius(e["candidate"]), 6000)
        algo.adjudicate(e, witness(), shift)
        self.assertEqual(e["outcome"], "recovered")

    def test_nonliteral_words_are_not_guessed(self):
        for text in ("не было ответа", "срок 17 июня"):
            e = inspect(inputs(text))
            algo.adjudicate(e, witness(text), shift)
            self.assertEqual(e["reason"], "protected_words")
            self.assertNotIn("insertion", e)
        for response in (witness("обсудили именно это"), witness(TEXT + " " + TEXT),
                         {"error": "budget_exhausted"}, {**witness(), "track": "mic"}):
            e = inspect()
            algo.adjudicate(e, response, shift)
            self.assertNotIn("insertion", e)

    def test_saved_text_or_changed_generation_is_never_overwritten(self):
        src = inputs()
        src["saved"][0]["text"] += "!"
        with self.assertRaisesRegex(ValueError, "baseline_mismatch"):
            inspect(src)
        e = inspect()
        e["visible"] = [{"role": "remote", "text": t} for t in ("проверили", "новую сборку")]
        algo.adjudicate(e, witness(), shift)
        self.assertEqual(e["outcome"], "already_covered")

    def test_opposite_role_and_overlap(self):
        e = inspect()
        e["visible"] = [{"role": "me", "start": 60.1, "end": 60.9, "text": "новую сборку"}]
        with patch.object(algo, "acoustic", return_value={"active_ms": {"remote": 480, "remote_prepared": 460}}):
            self.assertFalse(algo.inspect_audio(e, None, {}))
            self.assertEqual(e["reason"], "cross_role_words")
        algo.adjudicate(e, witness(), shift)
        self.assertEqual(e["reason"], "cross_role_words")
        e = inspect()
        e["overlaps"].append({"phrase": ["действительно", "правда"]})
        algo.adjudicate(e, witness(), shift)
        self.assertNotIn("insertion", e)

    def test_speaker_transition_and_repeated_edge(self):
        e = inspect()
        e["visible"] = [{"role": "remote", "speaker": label, "text": "позже",
                         "start": start, "end": start + 0.4} for label, start in (("a", 59.9), ("b", 61.0))]
        algo.adjudicate(e, witness(), shift)
        self.assertEqual(e["reason"], "speaker_transition")
        e["visible"][0].update(start=55.0, end=55.5)
        algo.adjudicate(e, witness(), shift)
        self.assertEqual(e["outcome"], "recovered")
        e = inspect()
        e["accepted"][-1]["text"] = "сборку обсудили"
        algo.adjudicate(e, witness(), shift)
        self.assertEqual(e["reason"], "repeated_boundary_word")

    def test_replay_never_retries_refusal(self):
        replay = audit["Replay"](None, None, None, 3, 60, refusals={("mic", 500): "budget_exhausted"})
        self.assertEqual(replay.request("mic", {}, 500, 300), {"error": "budget_exhausted"})
        self.assertFalse(replay.attempts)

    def test_control_selection_and_upper_bound_are_not_accuracy(self):
        controls = {}
        for i in range(6):
            events = {}
            for track in ("mic", "remote"):
                events[track] = [{"track": track, "boundary_ms": n * 60000,
                                  "candidate": None, "overlaps": [], "reason": "quiet",
                                  "outcome": "insufficient_evidence"} for n in range(1, 26)]
            controls[str(i)] = {"events": events, "summary": audit["summarize"](events)}
        first = audit["aggregate"](controls, "fixed")
        self.assertEqual(len(first["review"]), 24)
        self.assertEqual(first["decision"], "DO_NOT_PROMOTE")
        for case in controls.values():
            for n in (0, 1):
                row = case["events"]["mic"][n]
                row.update(candidate={"keys": TEXT.split()}, outcome="recovered",
                           insertion={"interval_ms": [0, 770], "text": TEXT})
            case["summary"] = audit["summarize"](case["events"])
        second = audit["aggregate"](controls, "fixed")
        self.assertEqual(second["decision"], "REFERENCE_INSUFFICIENT")
        self.assertEqual(second["automatic_recovery_upper_bound"], 12)
        self.assertEqual(sum(slot["boundary_ms"] <= 120000 and slot["track"] == "mic"
                             for slot in second["review"]), 12)
        self.assertTrue(all(set(slot) == {"case", "track", "boundary_ms", "id"} for slot in second["review"]))

    def test_missing_and_shifted_word_bounds(self):
        for bad in (None, {"from": 9300, "to": 9300}):
            w = witness()
            w["rows"][0]["tokens"][2]["offsets"] = bad
            e = inspect()
            algo.adjudicate(e, w, shift)
            self.assertNotIn("insertion", e)
        e = inspect()
        algo.adjudicate(e, {**witness(), "rows": [segment("до этого " + TEXT, 11000)]}, shift)
        self.assertEqual(e["reason"], "shifted_word_times")

    def test_active_remote_is_not_evidence_for_me(self):
        e = inspect(track="mic")
        e["candidate"]["visible_roles"] = ["remote"]
        with patch.object(algo, "acoustic", return_value={"active_ms": {"remote": 480}}):
            self.assertFalse(algo.inspect_audio(e, None, {}))
        self.assertEqual(e["outcome"], "remote_leak_candidate")
        with patch.object(algo, "acoustic", side_effect=OSError):
            self.assertFalse(algo.inspect_audio(e, None, {}))
        self.assertEqual(e["outcome"], "insufficient_evidence")

    def test_repeat_and_timeline_collision(self):
        src = inputs()
        a = inspect(src)
        algo.adjudicate(a, witness(), shift)
        b = deepcopy(a)
        rows = algo.assemble_shadow([a, b], src["saved"])
        self.assertEqual(len(rows), 3)
        self.assertEqual(b["reason"], "timeline_collision")


class Decode(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        source = self.root / "source.wav"
        with wave.open(str(source), "wb") as w:
            w.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            w.writeframes(bytes(32000 * 24))
        self.model = self.root / "weights"
        self.model.write_bytes(b"fixture")
        self.config = {"audio_prep": "fixture",
                       "engine_identity": {"binary": {"sha256": corpus.sha(self.model)},
                                           "model": {"sha256": corpus.sha(self.model)}},
                       "decode_contract": cache.decode_contract(language="ru", threads=3, max_context=0,
                                                               prompt=None, duration_ms=0)}
        self.source = {"config": self.config, "path": source}
        self.args = (self.root / "cache", self.model, self.model, 3)

    @staticmethod
    def fake(argv, cwd):
        output = Path(argv[argv.index("--output-file") + 1])
        output.with_suffix(".json").write_text(json.dumps({"transcription": [segment(TEXT, 0)]}))
        return {"returncode": 0, "started": True, "status": "completed"}

    def test_strict_cache_resume_and_corruption(self):
        cold = Witness(*self.args, 60)
        with patch("boundary_asr_decode.deadline.run_bounded", side_effect=self.fake) as run:
            args = ("mic", self.source, 9000, 6000)
            first = cold.request(*args)
            self.assertNotIn("error", first)
            self.assertEqual(Witness(*self.args, 60, replay=True).request(*args), first)
            self.assertEqual(run.call_count, 1)
            cold.request("mic", self.source, 9200, 6000)  # same silence, different absolute bounds
            self.config["decode_contract"]["language"] = "en"
            cold.request(*args)
            self.assertEqual(run.call_count, 3)
            self.config["decode_contract"]["language"] = "ru"
            for p in (self.root / "cache").rglob("decode.json"):
                p.write_bytes(b"{")
            self.assertIn("error", Witness(*self.args, 60, replay=True).request(*args))
            self.assertEqual(cold.request(*args), first)
            self.assertEqual(run.call_count, 4)
            self.model.write_bytes(b"changed")
            self.assertIn("error", cold.request(*args))
            self.assertEqual(run.call_count, 4)

    def test_time_limit_and_interrupted_owner(self):
        args = ("mic", self.source, 9000, 6000)
        with patch("boundary_asr_decode.deadline.run_bounded", side_effect=ActionStopped(BUDGET_EXIT)) as run:
            self.assertEqual(Witness(*self.args, 0).request(*args), {"error": "budget_exhausted"})
            self.assertFalse(run.called)
            self.assertEqual(Witness(*self.args, 60).request(*args), {"error": "budget_exhausted"})
            self.assertEqual(run.call_count, 1)
        self.assertFalse(list(self.root.rglob("completion.json")))
        with patch("boundary_asr_decode.deadline.run_bounded", side_effect=self.fake):
            self.assertIn("rows", Witness(*self.args, 60).request(*args))

    def test_no_external_source_or_cache_symlink(self):
        (self.root / "link").symlink_to(self.root)
        with self.assertRaisesRegex(ValueError, "unsafe_path"):
            corpus.local(self.root, "link/x")
        with self.assertRaisesRegex(ValueError, "unsafe_path"):
            corpus.local(self.root, "../x")


class BlindListening(unittest.TestCase):
    def setUp(self):
        import types
        self.reader = runpy.run_path(str(Path(__file__).with_name("review-boundary-asr.py")), run_name="blind_tests")
        self.module = types.SimpleNamespace(**self.reader)

    def test_bad_commands_and_layout(self):
        self.assertIsNone(self.module.parse("/oops"))
        self.assertIsNone(self.module.parse("\x1b[A"))
        self.assertEqual(self.module.parse("/к"), ("repeat", None))
        self.assertEqual(self.module.parse("/и"), ("both", None))
        self.assertEqual(self.module.parse("обычный текст"), ("text", "обычный текст"))

    def test_history_and_progress(self):
        fake = self.module
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp).resolve()
            case = {"D": {"name": "fixture"}}
            items = [{"id": str(i), "track": "mic", "case": "D", "boundary_ms": i * 60000} for i in [1, 2]]
            answer_file = directory / "blind-responses.json"
            state = {"answers": {}}
            with patch.dict(fake.listen.__globals__, {"load": lambda d: (case, items, answer_file, state),
                                                      "clip": lambda *a: None}), \
                    patch("shutil.which", return_value="afplay"), patch("sys.stdin.isatty", return_value=True), \
                    patch("subprocess.run") as run, patch("readline.add_history") as remember, \
                    patch("readline.set_auto_history"), \
                    patch("builtins.input", side_effect=["/oops", "/к", "/b", TEXT, "/q"]):
                fake.listen(directory, directory, 2)
            self.assertEqual([x.args[0] for x in remember.call_args_list], ["/r", "/b"])
            self.assertEqual(run.call_count, 5)
            self.assertEqual(corpus.read(answer_file)["answers"], {"1": {"outcome": "text", "text": TEXT}})

    def test_only_unique_control_slots_on_the_original_track(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            case = {"name": "fixture"}
            cache.atomic_write_json(base / "inputs.json", {"cases": {"D": case, "H01": case}})
            cache.atomic_write_json(base / "seal.json", {"inputs": corpus.sha(base / "inputs.json"), "policy": "v1"})
            summary = base / "control/summary.json"
            item = {"id": cache.content_sha256(["v1", "H01", "mic", 60000])[:20],
                    "case": "H01", "track": "mic", "boundary_ms": 60000}

            def read_slots(slots):
                cache.atomic_write_json(summary, {"version": corpus.sha(base / "seal.json"), "review": slots})
                cache.atomic_write_json(base / "control/measurement.json", {"summary_sha256": corpus.sha(summary)})
                return self.module.load(base)[1]

            self.assertEqual(read_slots([item]), [item])
            for slots in ([item, item], [dict(item, track="remote")], [dict(item, case="D")],
                          [dict(item, track="../bad")], [dict(item, boundary_ms=0)]):
                with self.subTest(slots=slots), self.assertRaisesRegex(ValueError, "invalid_control"):
                    read_slots(slots)

    def test_stale_results_do_not_reuse_grades(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            cache.atomic_write_json(base / "inputs.json", {"cases": {}})
            cache.atomic_write_json(base / "seal.json", {"inputs": corpus.sha(base / "inputs.json")})
            summary = base / "control/summary.json"
            cache.atomic_write_json(summary, {"version": corpus.sha(base / "seal.json"), "review": []})
            cache.atomic_write_json(base / "control/measurement.json", {"summary_sha256": corpus.sha(summary)})
            self.assertFalse(self.module.load(base)[1])
            cache.atomic_write_json(base / "blind-responses.json", {"summary_sha256": "stale", "answers": {}})
            with self.assertRaisesRegex(ValueError, "unmatched_responses"):
                self.module.load(base)


if __name__ == "__main__":
    unittest.main()
