#!/usr/bin/env python3
"""Exercise the isolated producer using Whisper rows, without a model or session."""
from __future__ import annotations

import copy
import contextlib
import io
import json
from pathlib import Path
import runpy
import tempfile
from unittest.mock import patch
import wave

from bounded_evidence_compute import MicroDecodes, load_producer
import micro_asr_cache as cache


def check_attributed_handoff(root):
    scripts = Path(__file__).parent
    lifecycle = runpy.run_path(str(scripts / "run-meeting-lifecycle.py"))
    view = runpy.run_path(str(scripts / "check-transcript-read-view.py"))
    for mode in ("selected", "provisional", "unavailable", "unknown", "stale", "corrupt"):
        session = root / mode
        session.mkdir()
        state = mode if mode in {"selected", "provisional", "unavailable"} else "provisional"
        rows, _, outcome = view["fixture"](session, state)
        if mode == "unknown":
            for turn in rows[0]["speaker_turns"]:
                turn["speaker_id"] = "remote_speaker_unknown"
            view["write"](session / "dialogue.json", {"utterances": rows})
            selection = session / view["V"].PROVISIONAL
            pointer = view["V"].read(selection)
            for key in ("rich_transcript", "selected_dialogue"):
                pointer[key]["sha256"] = view["V"].sha(session / "dialogue.json")
            view["write"](selection, pointer)
        publication = view["V"].materialize(session, outcome)
        outcome.update(transcript_read_view=publication, outputs={"transcript": {"path": publication["path"]}})
        if mode == "stale":
            publication["generation"] = "other"
        if mode == "corrupt":
            (session / publication["path"]).write_text("stale")
        supervisor = lifecycle["MeetingLifecycle"](session, Path(__file__), 30, None, mode == "provisional",
                                                   True, 1.0, 0.0)
        supervisor.state = lifecycle["new_state"](session, None, True, 1.0, 0.0)
        original = copy.deepcopy(outcome)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            supervisor.observe_attributed_text("attribute_speakers", outcome)
            supervisor.observe_attributed_text("refresh_final_state", outcome)
        assert outcome == original
        observed = supervisor.state.get("first_attributed_text")
        if mode in {"selected", "provisional"}:
            assert output.getvalue().count("attributed_transcript_available") == 1
            assert observed["state"] == state and observed["action"] == "attribute_speakers"
            assert (observed["after_stop_sec"] is None) == supervisor.resume
            assert observed["attempt_sec"] >= 0 and outcome["export_status"] == "blocked_until_review"
        else:
            assert not observed and not output.getvalue(), mode


def fragment(text, start, end):
    return {"text": text, "offsets": {"from": start, "to": end}, "p": 0.99}


def check_consumer_reuse(session):
    producer = load_producer(protect_words=True)
    audio = session / "derived/preprocess/audio/mic_clean_local_fir.wav"
    audio.parent.mkdir(parents=True)
    with wave.open(str(audio), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\x01\x00" * 16000 * 10)
    cli, model = session / "whisper", session / "model.bin"
    cli.write_bytes(b"cli")
    model.write_bytes(b"model")
    attempts = []

    def decode(command, log):
        attempts.append(command)
        out = Path(command[command.index("--output-file") + 1])
        out.with_suffix(".json").write_text(json.dumps({"transcription": [
            fragment("Да, только завтра", 1100, 1600)]}))
        return {"mode": "default"}

    producer.run_whisper_cli_with_cpu_fallback = decode
    adapter = MicroDecodes(producer, session, reuse=True)
    opts = dict(whisper_cli=str(cli), model=model, language="ru", threads=1)
    current = session / "timeline-repair"
    shadow = session / "timeline-repair-shadow_v2/micro_reasr"

    def first(force=False):
        return producer.run_micro_reasr_current(
            session=session, repair_dir=current, start_ms=1000, end_ms=2000, force=force, **opts)

    def second():
        return producer.materialize_micro_reasr(
            source=audio, source_label="clean_local_fir", window_label="wide",
            micro_dir=shadow, recognition_start_ms=4000, recognition_end_ms=7000,
            selection_start_ms=5000, selection_end_ms=6000, target_start_ms=5000,
            target_end_ms=6000, repair_profile="shadow_v2", force=False, **opts)

    with contextlib.redirect_stdout(io.StringIO()):
        first_text, one = first()
        second_text, two = second()
        assert first_text == second_text == "Да, только завтра"
        assert one["rows"][0]["start_ms"] == 1100 and two["rows"][0]["start_ms"] == 5100
        assert one["json"] != two["json"] and two["execution"]["cache_hit"]
        assert one["execution"]["decode_key"] == two["execution"]["decode_key"]
        assert len(attempts) == 1
        alias = Path(one["json"])
        alias.write_text('{"transcription":[]}')
        assert first()[0] == first_text and len(attempts) == 1
        assert not first(force=True)[1]["execution"]["cache_hit"] and len(attempts) == 2
        with patch.object(cache.artifacts, "atomic_write_json", side_effect=OSError("interrupted")):
            result, meta = first(force=True)
            assert meta["execution"]["cache_bypassed"] and result == first_text
        assert len(attempts) == 3 and second()[1]["execution"]["cache_hit"]
        model.write_bytes(b"other model")
        assert not first()[1]["execution"]["cache_hit"] and len(attempts) == 4
        producer._WHISPER_FORCE_CPU_AFTER_GPU_CRASH = True
        assert not first()[1]["execution"]["cache_hit"] and "--no-gpu" in attempts[-1]
        assert second()[1]["execution"]["cache_hit"]
    assert sum(c["call_metrics"]["model_invocations"] for c in adapter.calls) == len(attempts)


def check_search_windows(producer, path):
    # A bad prefix and trailing punctuation must not silently join two turns.
    first = dict(fragment("Не сейчас.", 4000, 6800), tokens=[
        fragment("Не", 4000, 1000), fragment(" сейчас", 4000, 6420), fragment(".", 6420, 6800)])
    second = fragment("Только когда будет готово.", 7120, 8300)
    path.write_text(json.dumps({"transcription": [first, second]}))
    mic, _ = producer.read_utterances(path, "mic", "me", "Me")
    options = dict(merge_gap_ms=600, max_merged_chars=220, max_merged_ms=15000)
    left, right = producer.build_candidates(mic, [], **options)
    assert left.end_ms == 6800 and left.text_raw == first["text"] and right.text_raw == second["text"]
    # A bad time alone can be flagged without opening a new lexical decision.
    point = dict(fragment("Да, проверю сегодня", 100, 1510), tokens=[fragment("Да, проверю сегодня", 250, 250)])
    path.write_text(json.dumps({"transcription": [point]}))
    mic, _ = producer.read_utterances(path, "mic", "me", "Me")
    answer, = producer.build_candidates(mic, [], **options)
    producer.decide_roles([answer], "keep_all")
    assert answer.repair["timing_resolution"] == "parent_only" and not answer.repair.get("needs_review")

    # Remote guards leave a 390ms search island. The broken token cannot
    # assign the parent's text to this child if the acoustic check fails.
    row = dict(fragment("Нет, только если успеем.", 4100, 12100), tokens=[
        fragment("Нет,", 4100, 2100), fragment(" только если", 4100, 6100),
        fragment(" успеем.", 6100, 12000)])
    path.write_text(json.dumps({"transcription": [row]}))
    mic, _ = producer.read_utterances(path, "mic", "me", "Me")
    remote = producer.Utterance("remote", "remote", "remote", "Colleagues", 4690, 13000, "Да")
    parent, other = producer.build_candidates([*mic, remote], [], **options)
    assert other.text_raw == "Да" and other.source_track == "remote"
    parent.echo_features["remote_active_ratio"] = 0.9
    bounds = producer.authoritative_remote_intervals([other])
    bounds[0]["guarded_start_ms"] = 4490
    raw = {u.id: u for u in mic}
    geometry = producer.timeline_repair_geometry(
        candidate=parent, speaker_states=[], remote_intervals=bounds, utterances_by_id=raw)
    assert geometry["islands"] == [(4100, 4490)], geometry
    assert producer.token_text_for_interval(parent, raw, 4100, 4490) == ""
    parent.repair.update(action="micro_reasr")
    producer.decide_roles([parent], "current")
    assert parent.repair["needs_review"] and parent.repair["timing_resolution"] == "parent_only"


def main():
    stock = load_producer(protect_words=False)
    candidate = load_producer(protect_words=True)
    with tempfile.TemporaryDirectory() as temporary:
        check_attributed_handoff(Path(temporary).resolve())
        check_consumer_reuse(Path(temporary) / "session")
        path = Path(temporary) / "mic.json"
        check_search_windows(candidate, path)

        def parse(module, row):
            path.write_text(json.dumps({"transcription": [row]}))
            items, dropped = module.read_utterances(path, "mic", "me", "Me")
            assert not dropped
            return items

        # A bad first piece looks like a long pause to the original splitter.
        row = dict(fragment("Не раньше, чем завтра", 4100, 6200), tokens=[
            fragment("Не", 4100, 1800), fragment(" раньше", 4100, 4600),
            fragment(", чем завтра", 4600, 6200)])
        unchanged = copy.deepcopy(row)
        assert parse(stock, row)[0].raw_text == "раньше, чем завтра"
        fixed, = parse(candidate, row)
        assert (fixed.raw_text, fixed.start_ms, fixed.end_ms) == (row["text"], 4100, 6200)
        assert fixed.tokens == [] and fixed.token_confident_start_ms is None
        assert fixed.token_confident_end_ms is None
        assert candidate.timing_warnings[-1]["reason"] == "invalid_token_duration"
        for offset in (0, 13500, 38000):
            shifted = candidate.shift_transcription_row(row, offset)
            rebound, = parse(candidate, shifted)
            assert rebound.raw_text == row["text"]
            assert (rebound.start_ms, rebound.end_ms) == (4100 + offset, 6200 + offset)
            assert shifted["tokens"][0]["offsets"]["to"] == 1800 + offset
        assert row == unchanged
        assert parse(stock, row)[0].raw_text == "раньше, чем завтра"

        # Retain a true pause instead of always joining turns.
        pause = dict(fragment("Да если сможем", 100, 3700), tokens=[
            fragment("Да", 100, 400), fragment(" если", 2600, 3010),
            fragment(" сможем", 3010, 3700)])
        assert [(u.raw_text, u.start_ms, u.end_ms) for u in parse(candidate, pause)] == [
            ("Да", 100, 400), ("если сможем", 2600, 3700)]
        missing = dict(pause, text="Да только если сможем")
        assert parse(candidate, missing)[0].raw_text == missing["text"]
        assert candidate.timing_warnings[-1]["reason"] == "split_changed_words"
        reversed_order = dict(pause, tokens=list(reversed(pause["tokens"])))
        assert parse(candidate, reversed_order)[0].raw_text == pause["text"]
        assert candidate.timing_warnings[-1]["reason"] == "nonmonotonic_tokens"
        point = dict(fragment("Да", 100, 510), tokens=[fragment("Да", 250, 250)])
        assert parse(candidate, point)[0].tokens == []
        assert candidate.timing_warnings[-1]["reason"] == "no_positive_span"
        assert parse(candidate, dict(point, tokens=[fragment("Да", 250, 0)]))[0].tokens == []
        assert candidate.timing_warnings[-1]["reason"] == "invalid_token_duration"
        okay = dict(fragment("Пока нет", 100, 700), tokens=[
            fragment("Пока", 100, 100), fragment(" нет", 235, 670)])
        retained, = parse(candidate, okay)
        assert retained.raw_text == "Пока нет"
        assert (retained.token_confident_start_ms, retained.token_confident_end_ms) == (235, 670)
    print("bounded evidence compute: token integrity and isolated producer reuse passed")


if __name__ == "__main__":
    main()
