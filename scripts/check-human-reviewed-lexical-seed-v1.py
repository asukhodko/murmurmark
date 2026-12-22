#!/usr/bin/env python3
"""Regression checks for the blind human-reviewed lexical seed."""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from unittest.mock import patch
import wave
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv/bin/python"
SCRIPT = ROOT / "scripts/build-human-reviewed-lexical-seed-v1.py"
REVIEW_SCRIPT = ROOT / "scripts/review-human-reviewed-lexical-seed-v1.py"


def load() -> Any:
    spec = importlib.util.spec_from_file_location("murmurmark_human_lexical_seed_check", SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot_load_human_lexical_seed")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


SEED = load()


def load_review() -> Any:
    spec = importlib.util.spec_from_file_location("murmurmark_human_lexical_seed_review_check", REVIEW_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot_load_human_lexical_seed_review")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


REVIEW = load_review()


def run(args: list[str], expected: int = 0) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        [str(PYTHON), str(SCRIPT), *args],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != expected:
        raise AssertionError(
            f"unexpected exit {completed.returncode}, expected {expected}\n"
            f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
        )
    return completed


def write_wave(path: Path, duration: float = 40.0) -> None:
    sample_rate = 16000
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        frames = bytearray()
        for index in range(int(duration * sample_rate)):
            value = 1200 if (index // 80) % 2 else -1200
            frames.extend(struct.pack("<h", value))
        handle.writeframes(frames)


def artifact(path: Path, session: Path) -> dict[str, Any]:
    return {
        "path": str(path.relative_to(session)),
        "bytes": path.stat().st_size,
        "sha256": SEED.sha256(path),
    }


def utterances() -> list[dict[str, Any]]:
    rows = []
    index = 0
    for role, offset in (("me", 1.0), ("remote", 20.0)):
        for item in range(4):
            index += 1
            start = offset + item * 4.0
            text = (
                f"Проверяем Kubernetes сервис номер {item} сегодня"
                if item == 0
                else f"Это обычная контрольная фраза номер {item} для встречи"
            )
            rows.append(
                {
                    "id": f"utt_{index:06d}",
                    "role": role,
                    "speaker_label": "Me" if role == "me" else "Colleagues",
                    "start": start,
                    "end": start + 3.0,
                    "text": text,
                    "quality": {
                        "needs_review": False,
                        "overlap": False,
                        "role_confidence": 1.0,
                    },
                }
            )
    return sorted(rows, key=lambda row: row["start"])


def build_session(root: Path, session_id: str, speakers: int, similarity: float) -> None:
    session = root / session_id
    mic = session / "audio/mic/000001.wav"
    remote = session / "audio/remote/000001.wav"
    write_wave(mic)
    write_wave(remote)
    dialogue = session / "derived/dialogue.json"
    coverage = session / "derived/coverage.json"
    transcript = session / "derived/transcript.md"
    rich = session / "derived/rich.json"
    echo = session / "derived/preprocess/echo/echo_suppression_report.json"
    SEED.write_json(dialogue, {"schema": "fixture", "utterances": utterances()})
    SEED.write_json(
        coverage,
        {
            "schema": "fixture",
            "decision": "PUBLISH_EVIDENCE",
            "summary": {"published_speakers": speakers},
        },
    )
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text("# private fixture transcript\n", encoding="utf-8")
    SEED.write_json(rich, {"schema": "fixture", "utterances": utterances()})
    SEED.write_json(echo, {"metrics": {"remote_similarity_before": similarity}})
    session_json = {
        "schema": "murmurmark.session/v1",
        "status": "completed",
        "files": {
            "mic": [{"path": str(mic.relative_to(session))}],
            "remote": [{"path": str(remote.relative_to(session))}],
        },
    }
    SEED.write_json(session / "session.json", session_json)
    selection = {
        "state": "selected",
        "batch_authoritative": True,
        "selected_profile": "reviewed_v1",
        "selected_speaker_profile": "remote_speaker_coverage_v3",
        "gates": {"speaker_evidence_promoted": True},
        "selected_dialogue": artifact(dialogue, session),
        "coverage_report": artifact(coverage, session),
        "selected_transcript": artifact(transcript, session),
        "rich_transcript": artifact(rich, session),
    }
    SEED.write_json(
        session / "derived/transcript-rich/speaker-resolved-default-v1/selection.json",
        selection,
    )


def policy(path: Path) -> None:
    SEED.write_json(
        path,
        {
            "schema": SEED.POLICY_SCHEMA,
            "version": "fixture",
            "state": "collecting_human_truth",
            "selection": {
                "salt": "fixture-human-lexical",
                "primary_slots_per_session_role": 2,
                "repeat_slots_per_session_role": 1,
                "minimum_duration_sec": 2.0,
                "maximum_duration_sec": 5.0,
                "minimum_hypothesis_words": 4,
                "maximum_hypothesis_words": 20,
                "minimum_role_confidence": 0.8,
                "clip_padding_sec": 0.1,
            },
            "sessions": [
                {
                    "alias": "group_low_leak",
                    "session_id": "group",
                    "meeting_mode": "group",
                    "acoustic_mode": "headphones_or_low_leak",
                },
                {
                    "alias": "one_to_one_speaker_playback",
                    "session_id": "one",
                    "meeting_mode": "1x1",
                    "acoustic_mode": "speaker_playback",
                },
            ],
            "acoustic_validation": {
                "maximum_low_leak_similarity": 0.06,
                "minimum_speaker_playback_similarity": 0.08,
            },
            "domain_terms": ["Kubernetes", "сервис"],
            "gates": {
                "minimum_sessions": 2,
                "minimum_primary_exact_slots_per_session_role": 2,
                "minimum_reference_words": 20,
                "required_meeting_modes": ["1x1", "group"],
                "required_acoustic_modes": ["headphones_or_low_leak", "speaker_playback"],
                "required_roles": ["me", "remote"],
                "minimum_repeat_consistency": 1.0,
            },
            "production_changes_allowed": False,
        },
    )


def command_args(policy_path: Path, sessions: Path, out: Path) -> list[str]:
    return [
        "--policy",
        str(policy_path),
        "--sessions-root",
        str(sessions),
        "--out-dir",
        str(out),
    ]


def expect_error(reason: str, action: Any) -> None:
    try:
        action()
    except REVIEW.CORE.SeedError as error:
        assert reason in str(error), error
    else:
        raise AssertionError(f"expected {reason}")


def check_lineage() -> None:
    audit = REVIEW.audit
    selected = {"id": "u", "start": 2, "end": 5, "role": "remote", "source_track": "remote",
                "source_candidate_id": "c", "text": "один два"}
    slot = {**selected, "utterance_id": "u", "hypothesis_text": selected["text"]}
    rich = {"u": {**selected, "speaker_turns": [{"text": "один "}, {"text": "два"}]}}
    rendered = audit.rendered_words(rich, "# header\n## 00:02 A\nодин\n## 00:02 B\nдва\n")
    assert rendered == {"u": "один два"}
    assert not audit.rendered_words(rich, "## 00:02 A\nодин\n## 00:02 B\nтри\n")
    stages = {
        "dialogue": {"u": selected}, "rich": rich, "rendered": rendered,
        "candidates": {"c": {"id": "c", "source_track": "remote", "text_raw": "один два три",
                              "source_segments": ["raw_remote_000001", "raw_remote_000002"]}},
        "segments": {
            "raw_remote_000001": {"source_track": "remote", "start": 2, "end": 4, "text": "один"},
            "raw_remote_000002": {"source_track": "remote", "start": 3, "end": 5, "text": "два три"},
        },
        "remote": [{"offsets": {"from": 2000, "to": 4000}, "text": "ноль один"},
                   {"offsets": {"from": 3000, "to": 5000}, "text": "два три"}],
    }
    trace = audit.trace(slot, stages)
    assert trace["max_decode_overlap_sec"] == 1
    assert trace["changes"]["primary_asr_to_segments"]["deletions"] == 1
    assert trace["changes"]["candidate_to_selected"]["deletions"] == 1
    assert "primary_asr" not in audit.comparison("один два", slot, trace, {"domain_terms": []})
    stages["segments"]["raw_remote_000001"]["end"] = 3
    stages["remote"][0]["offsets"]["to"] = 3000
    aligned = audit.trace(slot, stages)
    assert "primary_asr" in audit.comparison("один два", slot, aligned, {"domain_terms": []})
    stages["remote"][0]["offsets"]["from"] = 1800
    wider = audit.trace(slot, stages)
    assert wider["status"] == "linked" and wider["max_decode_overlap_sec"] == 0
    assert "primary_asr" not in audit.comparison("один два", slot, wider, {"domain_terms": []})
    stages["remote"][0]["offsets"]["from"] = 2200
    assert audit.trace(slot, stages)["status"] == "decode_bounds_conflict"
    stages.pop("segments")
    assert audit.trace(slot, stages)["status"] == "segment_unlinked"


def check_assisted(policy_path: Path, sessions: Path, out: Path) -> None:
    audit = REVIEW.audit
    args = (policy_path, SEED.load_policy(policy_path), sessions, out)
    bundle = SEED.load_bundle(*args)
    queue = bundle["queue"]
    repeated = {row["item_id"] for row in queue if row["kind"] == "repeat"}
    blind = next(row for row in queue if row["item_id"] not in repeated)
    SEED.save_answer(out, bundle, blind["slot_id"], "exact_text", "независимый ответ")
    bundle = SEED.load_bundle(*args)
    before = (out / SEED.ANSWERS).read_bytes()
    labels = out / audit.DRAFTS / "labels.jsonl"
    rows = []
    for slot in queue:
        if slot == blind:
            continue
        rows.append({
            "schema": "murmurmark.independent_audio_model_label/v1", "truth_grade": audit.MODEL,
            "human_verified": False, "issue": "clear", "draft_text": "секретная подсказка",
            "clip_sha256": slot["clip"]["sha256"],
            **{k: slot[k] for k in ("slot_id", "session_alias", "role", "start", "end")},
        })
    mixed = next(row for row in queue if row["kind"] == "primary" and row["item_id"] in repeated)
    next(row for row in rows if row["slot_id"] == mixed["slot_id"]).update(issue="mixed", draft_text=None)
    SEED.write_jsonl(labels, rows)
    paths = (SEED.QUEUE, SEED.ANSWERS, SEED.SLOTS, SEED.ARTIFACTS, SEED.FREEZE)
    manifest = {
        "schema": "murmurmark.independent_audio_model_annotation_batch/v1", "truth_grade": audit.MODEL,
        "automatic_import_as_human": False, "production_hypotheses_consulted": False,
        "input_sha256": {p.name: SEED.sha256(out / p) for p in paths},
        "queue_sha256": SEED.sha256(out / SEED.QUEUE),
        "metrics": {"count": len(rows), "labels_sha256": SEED.sha256(labels)},
    }
    SEED.write_json(labels.parent / "manifest.json", manifest)
    with patch.object(REVIEW.CORE, "play"), patch("builtins.input", return_value=""):
        assert REVIEW.verify_drafts(*args) == 0
        assert not (out / audit.VERIFIED).exists()
    with patch.object(REVIEW.CORE, "play"), patch("builtins.input", side_effect=["/assist", "/ok", "/q"]):
        assert REVIEW.verify_drafts(*args) == 0
    assert SEED.read_json(out / audit.VERIFIED)["items"][mixed["slot_id"]]["outcome"] == "shown"
    repeat = next(row for row in queue if row["kind"] == "repeat" and row["item_id"] == mixed["item_id"])
    for exposed in (mixed, repeat):
        argv = [str(REVIEW_SCRIPT), "grade", exposed["slot_id"], "--outcome", "unusable",
                *command_args(policy_path, sessions, out)]
        with patch.object(sys, "argv", argv):
            expect_error("draft_already_shown", REVIEW.main)
    assert (out / SEED.ANSWERS).read_bytes() == before
    with patch.object(REVIEW.CORE, "play"), patch("builtins.input", side_effect=[
        "/assist", "/m", "/к", "/ok", "поправленный текст", "/q",
    ]):
        assert REVIEW.verify_drafts(*args) == 0
    with patch("sys.stdout", new_callable=io.StringIO) as stdout:
        assert audit.audit(*args, replay=False) == 0
        serialized = stdout.getvalue()
        assert "подсказка" not in serialized and "независимый" not in serialized
        summary = SEED.read_json(out / audit.AUDIT / "report.json")["summary"]
        assert summary["diagnostic_decision"] == "EVIDENCE_BOUND"
        assert summary["blind_decision"] == "REVIEW_REQUIRED"
        assert summary["human_reviewed"]["selected"]["compared"] == 1
        assert summary["human_verified"]["selected"]["compared"] == 2
        assert summary["model_disagreement"]["selected"]["compared"] == 6
        assert summary["repeats"]["compared"] == 0 and summary["verified_slots"] == 3
    assert audit.audit(*args, replay=True) == 0
    assert (out / SEED.ANSWERS).read_bytes() == before
    assert not (out / SEED.REPORT).exists()
    SEED.write_json(sessions / "group/derived/raw_segments.json", {"segments": []})
    expect_error("audit_sources_stale", lambda: audit.audit(*args, replay=True))
    SEED.write_jsonl(labels, rows[:-1])
    expect_error("draft_labels_stale", lambda: audit.load_drafts(out, bundle))
    manifest["metrics"]["labels_sha256"] = SEED.sha256(labels)
    SEED.write_json(labels.parent / "manifest.json", manifest)
    expect_error("draft_coverage_invalid", lambda: audit.load_drafts(out, bundle))
    rows[-1]["draft_text"] = "другая версия подсказки"
    SEED.write_jsonl(labels, rows)
    manifest["metrics"]["labels_sha256"] = SEED.sha256(labels)
    SEED.write_json(labels.parent / "manifest.json", manifest)
    expect_error("draft_batch_changed", lambda: audit.load_drafts(out, bundle))


def check() -> None:
    check_lineage()
    assert REVIEW.parse_review_input("/r") == ("replay", None)
    assert REVIEW.parse_review_input("/к") == ("replay", None)
    assert REVIEW.parse_review_input("/Ш") == ("inaudible", None)
    assert REVIEW.parse_review_input("/ь") == ("mixed", None)
    assert REVIEW.parse_review_input("/ч") == ("unusable", None)
    assert REVIEW.parse_review_input("/Й") == ("quit", None)
    assert REVIEW.parse_review_input("/unknown") == ("invalid_command", "/unknown")
    assert REVIEW.parse_review_input("   ") == ("invalid_text", None)
    assert REVIEW.parse_review_input("  точная фраза  ") == ("exact_text", "точная фраза")
    REVIEW.configure_input_history()
    if REVIEW._readline is not None:
        assert REVIEW._readline.get_current_history_length() == 0
        with patch("builtins.input", side_effect=["/r", "точная фраза"]):
            assert REVIEW.read_review_input("prompt: ") == "/r"
            assert REVIEW._readline.get_current_history_length() == 1
            assert REVIEW.read_review_input("prompt: ") == "точная фраза"
            assert REVIEW._readline.get_current_history_length() == 1
        assert REVIEW._readline.get_history_item(1) == "/r"
        REVIEW.configure_input_history()

    with tempfile.TemporaryDirectory(prefix="murmurmark-human-lexical-seed-v1-") as temporary:
        root = Path(temporary)
        sessions = root / "sessions"
        out = sessions / "_reports/human-reviewed-lexical-seed-v1"
        policy_path = root / "policy.json"
        build_session(sessions, "group", speakers=3, similarity=0.03)
        build_session(sessions, "one", speakers=1, similarity=0.16)
        policy(policy_path)
        base = command_args(policy_path, sessions, out)
        raw = {
            path: SEED.sha256(path)
            for path in sessions.glob("*/audio/*/*.wav")
        }
        run(["preflight", *base])
        run(["freeze", *base])
        inputs = iter(["/unknown", "/к", "/q"])
        original_input = REVIEW.read_review_input
        original_play = REVIEW.CORE.play
        REVIEW.read_review_input = lambda _prompt: next(inputs)
        REVIEW.CORE.play = lambda _path: None
        try:
            assert REVIEW.review(policy_path, REVIEW.CORE.load_policy(policy_path), sessions, out) == 0
        finally:
            REVIEW.read_review_input = original_input
            REVIEW.CORE.play = original_play
        assert SEED.read_jsonl(out / SEED.ANSWERS) == []
        slots = SEED.read_jsonl(out / SEED.SLOTS)
        queue = SEED.read_jsonl(out / SEED.QUEUE)
        assert len(slots) == 8
        assert len(queue) == 12
        assert all("hypothesis_text" in row for row in slots)
        assert all("hypothesis_text" not in row for row in queue)
        by_item = {row["item_id"]: row for row in slots}
        assisted_out = sessions / "_reports/assisted"
        run(["freeze", *command_args(policy_path, sessions, assisted_out)])
        check_assisted(policy_path, sessions, assisted_out)
        run(["evaluate", *base], expected=2)
        incomplete = SEED.read_json(out / SEED.REPORT)
        assert incomplete["decision"] == "REVIEW_REQUIRED"
        for row in queue:
            text = by_item[row["item_id"]]["hypothesis_text"]
            run(
                [
                    "grade",
                    row["slot_id"],
                    "--outcome",
                    "exact_text",
                    "--text",
                    text,
                    *base,
                ]
            )
        # A special primary answer cannot inherit its repeat's exact text.
        repeat = next(row for row in queue if row["kind"] == "repeat")
        primary = next(row for row in queue if row["kind"] == "primary" and row["item_id"] == repeat["item_id"])
        for outcome in ("inaudible", "mixed", "unusable"):
            run(["grade", primary["slot_id"], "--outcome", outcome, *base])
            partial, scored, _ = SEED.evaluate_payload(policy_path, SEED.load_policy(policy_path), sessions, out)
            assert partial["decision"] == "EVIDENCE_BOUND"
            assert len(scored) == len(slots) - 1 and all(s["item_id"] != primary["item_id"] for s in scored)
        run(["grade", primary["slot_id"], "--outcome", "exact_text",
             "--text", by_item[primary["item_id"]]["hypothesis_text"], *base])
        snapshot = root / "snapshot.json"
        run(["evaluate", "--write-snapshot", str(snapshot), *base])
        report = SEED.read_json(out / SEED.REPORT)
        assert report["decision"] == "REFERENCE_READY"
        assert report["metrics"]["overall"]["wer"] == 0.0
        assert report["metrics"]["overall"]["cer"] == 0.0
        assert report["metrics"]["overall"]["domain_terms"]["accuracy"] == 1.0
        assert report["metrics"]["overall"]["reference_words"] == sum(
            len(SEED.LEXICAL.normalize_text(s["hypothesis_text"]).split()) for s in slots
        )
        assert report["repeat_review"]["consistency"] == 1.0
        public = json.dumps(report, ensure_ascii=False)
        assert "private fixture transcript" not in public
        assert str(root) not in public
        run(["replay", "--write-snapshot", str(snapshot), *base])
        assert all(SEED.sha256(path) == digest for path, digest in raw.items())
        dialogue = sessions / "group/derived/dialogue.json"
        payload = SEED.read_json(dialogue)
        payload["utterances"][0]["text"] += " изменено"
        SEED.write_json(dialogue, payload)
        run(["replay", "--write-snapshot", str(snapshot), *base], expected=2)


def main() -> int:
    check()
    print("human reviewed lexical seed v1 checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
