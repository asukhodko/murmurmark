"""Fingerprint-bound reading projection; never changes speaker eligibility or gates."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

import review_audio_evidence as review
import transcript_publication as publication
import transcript_interval_evidence
import micro_asr_evidence
from murmurmark_deadline import check_deadline

SCHEMA = "murmurmark.transcript_read_view/v1"
DIRECTORY = Path("derived/transcript-rich/read-view-v1")
PLAN = Path("derived/readiness/review-plan")
STRICT = Path("derived/transcript-rich/speaker-resolved-default-v1/selection.json")
PROVISIONAL = Path("derived/transcript-rich/speaker-resolved-default-v1/provisional/selection.json")
DISPLAY_REASONS = {"speaker_turn_text_mismatch", "speaker_turn_time_conflict", "timestamp_unavailable",
                   "zero_duration_text_interval", "reused_voice_window_conflict"}


def read(path: Path) -> dict:
    value = json.loads(path.read_text())
    if not isinstance(value, dict):
        raise ValueError(f"expected object: {path.name}")
    return value


def encoded(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def local(session: Path, value: str) -> Path:
    path = (session / value).resolve()
    if not path.is_relative_to(session.resolve()):
        raise ValueError("read-view path outside session")
    return path


def identity(path: Path) -> dict:
    return {"path": str(path), "sha256": sha(path) if path.is_file() else None}


def context(outcome: dict) -> dict:
    return {**{key: outcome.get(key) for key in ("selected_profile", "outcome", "verdict", "use_gate", "export_status")},
            "deferred_enrichment": next((g.get("value") for g in outcome.get("gates", [])
                                         if g.get("id") == "deferred_enrichment"), "not_reported")}


def reading_queue(session: Path) -> dict | None:
    snapshot = review.read_queue_snapshot(session)
    if snapshot is not None:
        return snapshot
    # Older queues contain absolute script paths. Only reading a publication may
    # rebind that one directory; never use this to authorize a review decision.
    try:
        saved = read(session / PLAN / "review_decisions_progress.json")["queue_snapshot"]
        if (saved["schema"] != "murmurmark.review_queue_snapshot/v1"
                or saved["fingerprint"] != review.digest({"files": saved["files"], "items": saved["items"]})):
            return None
        scripts = {path.name: path for path in review.QUEUE_IMPLEMENTATIONS}
        required = {session / PLAN / filename for filename in ("review_decisions.template.jsonl",
                                                                "review_decisions.jsonl")}
        roots = set()
        for item in saved["files"]:
            path = Path(item["path"])
            if not path.is_absolute() or ".." in path.parts:
                return None
            if path.is_relative_to(session):
                if path.resolve() != path or review.file_identity(path) != item:
                    return None
                required.discard(path)
                continue
            roots.add(path.parent)
            script = scripts.pop(path.name, None)
            if script is None or item != {"path": str(path), "sha256": sha(script)}:
                return None
        if not scripts and not required and len(roots) == 1:
            return saved
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def basis(session: Path, outcome: dict) -> dict:
    session = session.expanduser().resolve()
    speaker = outcome.get("speaker_resolution") or {}
    selection_path = session / (PROVISIONAL if speaker.get("state") in {"provisional", "unavailable"} else STRICT)
    selection = read(selection_path)
    if selection.get("selected_profile") != outcome.get("selected_profile"):
        raise ValueError("read-view source profile mismatch")
    if (selection.get("state") != speaker.get("state") or
            selection.get("semantic_fingerprint") != speaker.get("selection_fingerprint") or
            (selection.get("selected_transcript") or {}).get("path") != speaker.get("transcript_path")):
        raise ValueError("read-view source selection mismatch")
    inputs = [selection_path, session / "derived/readiness/session_readiness.json",
              session / PLAN / "review_decisions_progress.json",
              session / PLAN / "review_decisions.template.jsonl", session / PLAN / "review_decisions.jsonl"]
    for key in ("selected_dialogue", "rich_transcript", "selected_transcript"):
        row = selection.get(key)
        if row is None and key == "rich_transcript":
            continue
        if not isinstance(row, dict) or not isinstance(row.get("path"), str):
            raise ValueError("read-view source identity missing")
        path = local(session, row["path"])
        if not path.is_file() or sha(path) != row.get("sha256"):
            raise ValueError("read-view source identity stale")
        inputs.append(path)
    implementations = [Path(__file__), Path(publication.__file__), Path(review.__file__),
                       Path(transcript_interval_evidence.__file__), Path(micro_asr_evidence.__file__)]
    snapshot = reading_queue(session)
    return {"source_selection": str(selection_path.relative_to(session)),
            "speaker_resolution": speaker, "context": context(outcome),
            "inputs": [identity(p) for p in inputs],
            # A release bundle can move without changing the renderer or the source session.
            "implementations": [{"path": p.name, "sha256": sha(p)} for p in implementations],
            "queue_fingerprint": snapshot["fingerprint"] if snapshot else None}


def questions(session: Path, profile: str) -> tuple[list[dict], str]:
    session = session.expanduser().resolve()
    snapshot = reading_queue(session)
    if snapshot is None:
        return [], "unavailable_or_stale"
    pending = {item["id"] for item in snapshot["items"]}
    result = []
    # The queue also retains unresolved historical decisions absent from the
    # regenerated template. Their exact identity must still match the snapshot.
    lines = []
    for name in ("review_decisions.template.jsonl", "review_decisions.jsonl"):
        path = session / PLAN / name
        if path.is_file():
            lines.extend(path.read_text().splitlines())
    emitted = set()
    for line in lines:
        if not line.strip():
            continue
        row = json.loads(line)
        qid = review.digest(review.row_identity(row))
        if qid not in pending or qid in emitted:
            continue
        emitted.add(qid)
        if row.get("session_id") != session.name:
            raise ValueError("read-view queue scope mismatch")
        features = row.get("review_features") or {}
        reasons = list(features.get("micro_asr_selection_review_reasons") or [])
        reasons += (features.get("interval_ownership_review") or {}).get("reasons") or []
        if not reasons:
            reasons = [row.get("label") or row.get("source") or "review_required"]
        source = row.get("source")
        facet = {"transcript_text": "text", "transcript_order": "time", "local_recall": "text"}.get(source, "role")
        ids = row.get("utterance_ids") or list(dict.fromkeys((row.get("me_utterance_ids") or []) + (row.get("remote_utterance_ids") or [])))
        result.append({"id": qid, "source_audit_id": row.get("source_audit_id"), "facet": facet,
                       "reasons": sorted(set(reasons)), "utterance_ids": ids,
                       "input_profile": row.get("input_profile"),
                       "placement_state": "current_profile" if row.get("input_profile") == profile else "historical_profile_unplaced",
                       "interval": row.get("interval"), "decision_scope": "individual_question"})
    if {q["id"] for q in result} != pending:
        raise ValueError("read-view queue incomplete")
    return result, "current"


def project(utterances: list[dict], pending: list[dict], queue_state: str,
            timing: dict | None = None, attributions: dict | None = None) -> list[dict]:
    turns = publication.display_turns(utterances, attributions=attributions, timing_evidence=timing)
    by_id: dict[str, list[dict]] = {}
    for question in pending:
        if question.get("placement_state") == "historical_profile_unplaced":
            continue
        for uid in question["utterance_ids"]:
            by_id.setdefault(uid, []).extend({"facet": question["facet"], "reason": reason,
                "question_id": question["id"], "evidence_key": question["source_audit_id"]}
                for reason in question["reasons"])
    for turn in turns:
        # A current full queue governs review closure. Historical source flags
        # must not resurrect questions already answered in their own scope.
        if queue_state == "current":
            turn["review_reasons"] = [r for r in turn["review_reasons"]
                                      if r["reason"] in DISPLAY_REASONS or r["evidence_key"] == "acoustic_timing"]
        turn["review_reasons"].extend(by_id.get(turn["utterance_id"], []))
    for row in utterances:
        projected = sorted((t for t in turns if t["utterance_id"] == row["id"]), key=lambda t: t["turn_index"])
        if "".join(t["text"] for t in projected) != row["text"]:
            raise ValueError("read-view text conservation failed")
    return turns


def render(payload: dict, *, audio_markers: bool = True) -> str:
    ctx = payload["basis"]["context"]
    speaker = payload["basis"]["speaker_resolution"]
    ratio = speaker.get("attributed_remote_speech_ratio")
    coverage = f"{ratio * 100:.2f}%" if isinstance(ratio, (int, float)) and not isinstance(ratio, bool) else "unknown"
    lines = ["# Transcript", "", "> Reading projection; original text and speaker evidence are unchanged.",
             f"> Quality: `{ctx['outcome']}`; use gate: `{ctx['use_gate']}`; export: `{ctx['export_status']}`.",
             f"> Attribution: `{speaker.get('state')}` / `{speaker.get('selected_speaker_profile')}`. Labels are not verified human identities.",
             f"> Attributed remote-speech coverage: {coverage}; this is not speaker or word accuracy.",
             f"> Attribution fallback reason: `{speaker.get('fallback_reason') or 'none'}`. Unknown labels do not identify one person.",
             f"> Additional checks: `{ctx['deferred_enrichment']}`. Attribution selection does not clear review gates.",
             f"> Review queue: `{payload['queue_state']}`; open questions: {len(payload['questions']) if payload['queue_state'] == 'current' else 'unknown'}.", ""]
    if payload.get("local_projection"):
        lines.extend(["> Provisional word-level reuse: only compatible labels were retained. "
                      "Changed or ambiguous words may be unknown.", ""])
    if payload["unplaced_question_ids"]:
        lines.extend(["> Some open questions have no matching utterance in this view; see the complete Review Questions appendix.", ""])
    # A recall island may have a candidate ID but no published utterance. Locate
    # the question in time without attaching it to somebody else's words.
    unplaced = set(payload["unplaced_question_ids"]) if audio_markers else set()
    audio_questions = sorted((q for q in payload["questions"] if q["id"] in unplaced
                              and q["placement_state"] == "current_profile"
                              and isinstance(q.get("interval"), dict)
                              and publication.interval(q["interval"]) is not None),
                             key=lambda q: (q["interval"]["start"], q["id"]))

    def audio_marker(question: dict) -> list[str]:
        bounds = question["interval"]
        return [f"### Audio review ~{publication.format_time(bounds['start'])}-{publication.format_time(bounds['end'])}",
                "", "> No matching transcript utterance; this marker does not assert speech or a speaker.",
                f"> [{question['source_audit_id']}](#review-{question['id']}): " + ", ".join(question["reasons"]) + ".", ""]

    index = 0
    for turn in payload["display_turns"]:
        while index < len(audio_questions) and (turn["start"] is None or
                audio_questions[index]["interval"]["start"] <= turn["start"]):
            lines.extend(audio_marker(audio_questions[index]))
            index += 1
        lines.extend(publication.render_body([turn]))
    for question in audio_questions[index:]:
        lines.extend(audio_marker(question))
    if payload["questions"]:
        lines.extend(["## Review Questions", "", "Each question has an independent decision; a reading projection does not answer it.", ""])
        for question in payload["questions"]:
            lines.extend([f"<a id=\"review-{question['id']}\"></a>",
                          f"- `{question['id']}` / `{question['source_audit_id']}` ({question['facet']}): "
                          + ", ".join(question["reasons"]) + "; utterances: "
                          + ", ".join(f"`{uid}`" for uid in question["utterance_ids"])
                          + f"; profile: `{question['input_profile']}`; placement: `{question['placement_state']}`.", ""])
    return "\n".join(lines).rstrip() + "\n"


def atomic_write(path: Path, data: bytes) -> None:
    check_deadline()
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def reading_payload(session: Path, source_basis: dict) -> dict:
    selection = read(session / source_basis["source_selection"])
    rich_identity = selection.get("rich_transcript") or selection["selected_dialogue"]
    source = read(local(session, rich_identity["path"]))
    utterances = source.get("utterances") or []
    if not isinstance(utterances, list) or len({u["id"] for u in utterances}) != len(utterances):
        raise ValueError("read-view utterance IDs invalid")
    pending, queue_state = questions(session, source_basis["context"]["selected_profile"])
    utterance_ids = {u["id"] for u in utterances}
    payload = {"schema": SCHEMA, "basis": source_basis, "queue_state": queue_state,
               "questions": pending, "utterances": utterances,
               "unplaced_question_ids": [q["id"] for q in pending if q["placement_state"] != "current_profile"
                                         or not set(q["utterance_ids"]) & utterance_ids],
               "display_turns": project(utterances, pending, queue_state, source.get("acoustic_timing_evidence"),
                                        source.get("remote_utterance_attributions"))}
    if (source.get("evidence_reuse") or {}).get("projection"):
        payload["local_projection"] = True
    return payload


def materialize(session: Path, outcome: dict) -> dict:
    session = session.expanduser().resolve()
    source_basis = basis(session, outcome)
    payload = reading_payload(session, source_basis)
    generation = hashlib.sha256(encoded(payload)).hexdigest()
    directory = session / DIRECTORY / "generations" / generation
    rich, markdown = directory / "transcript.read.json", directory / "transcript.read.md"
    atomic_write(rich, encoded(payload))
    atomic_write(markdown, render(payload).encode())
    if basis(session, outcome) != source_basis:
        raise ValueError("read-view inputs changed during publication")
    pointer = {"schema": SCHEMA, "basis": source_basis, "generation": generation,
               "rich": {"path": str(rich.relative_to(session)), "sha256": sha(rich), "bytes": rich.stat().st_size},
               "markdown": {"path": str(markdown.relative_to(session)), "sha256": sha(markdown), "bytes": markdown.stat().st_size}}
    pointer_bytes = encoded(pointer)
    atomic_write(session / DIRECTORY / "selection.json", pointer_bytes)
    # Bind the rendered Markdown as well as the JSON to the separately committed outcome.
    return {"status": "current", "path": pointer["markdown"]["path"], "generation": generation,
            "pointer_sha256": hashlib.sha256(pointer_bytes).hexdigest()}


# Predecessors of the v1 renderer, first with absolute paths, then with basenames.
# A known digest only permits replay; it never replaces checking the rendered bytes.
V1_RENDERERS = {
    "ace9bca5e0db585e682664e161cfb4e102d510aaf4018e6f7d5b4498cff73d7f",
    "79abc33f47b46830fdb386f872aca5ec71d69336917152ba8f79505d968d3a95",
    "f0eb75c3281a2ad03c261516037a5f554cad26532f1e3cd15e3eb45e30e8e2e8",
}


class ReadViewMismatch(ValueError):
    pass


def check_unattributed(payload: dict) -> None:
    # A parent can be unknown while nested turns still contain stale speaker IDs.
    for row in payload.get("display_turns") or payload["utterances"]:
        if row.get("role") != "me" and (row.get("speaker_id") or row.get("speaker_label") != "remote_speaker_unknown"):
            raise ReadViewMismatch("read_view_unexpected_speaker")


def check_basis(saved: dict, current: dict) -> None:
    implementations = saved["implementations"]
    if saved != {**current, "implementations": implementations}:
        raise ReadViewMismatch("read_view_inputs_changed")
    expected = current["implementations"]
    if not isinstance(implementations, list) or len(implementations) != len(expected):
        raise ReadViewMismatch("read_view_implementation_unknown")
    for index, (previous, actual) in enumerate(zip(implementations, expected)):
        # Never load the recorded code or follow a path supplied by a publication.
        path = Path(previous["path"])
        if (set(previous) != {"path", "sha256"} or path.name != actual["path"]
                or (not path.is_absolute() and previous["path"] != actual["path"])
                or (previous["sha256"] != actual["sha256"]
                    and not (index == 0 and previous["sha256"] in V1_RENDERERS))):
            raise ReadViewMismatch("read_view_implementation_unknown")


def checked_path(session: Path, outcome: dict, *, expected_generation: str | None,
                 archive: bool = False) -> Path:
    session = session.expanduser().resolve()
    location = session / DIRECTORY / "selection.json"
    pointer = read(location)
    generation = pointer["generation"]
    if (location.resolve() != location or pointer["schema"] != SCHEMA
            or (expected_generation is not None and generation != expected_generation)):
        raise ReadViewMismatch("read_view_generation_changed")
    current = basis(session, outcome)
    saved = pointer["basis"]
    check_basis(saved, current)
    # Rebuild from the selected dialogue and current review decisions. The original
    # implementation metadata remains part of the immutable generation digest.
    payload = reading_payload(session, saved)
    if archive and (not current["queue_fingerprint"] or payload["queue_state"] != "current"):
        raise ReadViewMismatch("read_view_queue_unverified")
    if archive and current["speaker_resolution"]["state"] == "unavailable":
        check_unattributed(payload)
    rich = encoded(payload)
    if hashlib.sha256(rich).hexdigest() != generation:
        raise ReadViewMismatch("read_view_projection_changed")
    directory = session / DIRECTORY / "generations" / generation
    for kind, filename, content in (("rich", "transcript.read.json", rich),
                                    ("markdown", "transcript.read.md", render(payload).encode())):
        path = directory / filename
        if (path.resolve() != path or pointer[kind] != {
                "path": str(path.relative_to(session)), "bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest()} or path.read_bytes() != content):
            raise ReadViewMismatch("read_view_output_changed")
    receipt = outcome.get("transcript_read_view") or {}
    expected = {"status": "current", "path": pointer["markdown"]["path"], "generation": generation}
    if "pointer_sha256" in receipt:
        expected["pointer_sha256"] = sha(location)
    # Even a pre-digest outcome must have committed this exact generation.
    if receipt != expected:
        raise ReadViewMismatch("read_view_outcome_changed")
    if read(location) != pointer or basis(session, outcome) != current:
        raise ReadViewMismatch("read_view_inputs_changed")
    return directory / "transcript.read.md"


def verified_path(session: Path, outcome: dict, *, expected_generation: str | None = None) -> Path | None:
    try:
        return checked_path(session, outcome, expected_generation=expected_generation)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
