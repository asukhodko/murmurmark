"""Read-only, meeting-disjoint evidence for the Acoustic Me Ownership audit."""

from __future__ import annotations

from pathlib import Path
import sys

import numpy as np
import scipy
import soundfile as sf

import asr_chunk_reconciliation as chunks
import bounded_evidence_compute as producer
from boundary_asr_corpus import ASR, AUDIT, ROOT, TRACKS, local, read, require, sha, snapshot, write_once

PROFILE = "acoustic_me_ownership_v1"
EXPERIMENT = "acoustic-me-ownership-v1"
PROTOCOL = ROOT / "docs/project/2026-12-24-acoustic-me-ownership.md"
CLEAN = Path("derived/preprocess/audio/mic_clean_local_fir.wav")
MIC_ASR = CLEAN.with_name("mic_for_asr.wav")
LAB = Path("derived/echo-lab")
RAW = tuple(f"audio/{track}/000001.caf" for track in TRACKS)
HISTORY = (
    "bounded-evidence-compute-v1/private/freeze.json",
    "overlap-aware-asr-chunk-reconciliation-v1/private/freeze.json",
    "boundary-centered-asr-recovery-v1/private/inputs.json",
)
BASE = (
    "transcribe-simple-whispercpp.py", "bounded_evidence_compute.py", "asr_chunk_reconciliation.py",
    "audit-asr-chunk-reconciliation.py", "boundary_asr_corpus.py", "authoritative_asr_cache.py",
)


def private(root):
    require(root.resolve() == root and root.is_dir(), "unsafe_sessions_root")
    return local(root, Path("_reports") / EXPERIMENT / "private")


def store(path, payload):
    """No new publication or updates to an existing checkpoint, even on resume."""
    require(path.resolve() == path, "unsafe_checkpoint")
    if path.exists():
        require(read(path) == payload, "stale_checkpoint")
    else:
        write_once(path, payload)


def baseline():
    return {"protocol": sha(PROTOCOL), "python": sys.version.split()[0], "numpy": np.__version__,
            "scipy": scipy.__version__, "soundfile": sf.__version__, "libsndfile": sf.__libsndfile_version__,
            "scripts": {n: sha(ROOT / "scripts" / n) for n in BASE}}


def history(root):
    previous = set()
    hashes = {}
    for rel in HISTORY:
        path = local(root, Path("_reports") / rel)
        hashes[rel] = sha(path)
        doc = read(path)
        for rec in (doc.get("cases") or doc["sessions"]).values():
            name = rec.get("name") or rec["id"]
            previous.add(name)
            previous.update(rec["files"][p] for p in RAW)
            source = local(root, Path(name) / "session.json")
            if source.is_file():
                previous.add(read(source)["session_id"])
    return hashes, previous


def capture(session, lab):
    if lab:
        require(read(local(session, LAB / "inspection.json"))["accepted"], "unaccepted_lab")
        names = {"session.json", *RAW}
        names.update(str(p.relative_to(session)) for p in (session / LAB).rglob("*.json*") if p.is_file())
        rec = {"name": session.name, "id": read(local(session, "session.json"))["session_id"],
               "files": {p: sha(local(session, p)) for p in sorted(names)}}
    else:
        # Same immutable read-view pair, lifecycle raw fingerprints and window files as the seam audit.
        rec = snapshot(session)
        for name in ("raw_segments", "candidate_utterances", "role_decisions", "clean_dialogue"):
            require(str(ASR / f"resolved/{name}.json") in rec["files"], "incomplete_role_chain")
    for p in (CLEAN, MIC_ASR):
        rec["files"][str(p)] = sha(local(session, p))
    return rec


def disjoint(cases, previous):
    seen = set()
    for key, rec in cases.items():
        marks = {rec["name"], rec["id"], *(rec["files"][p] for p in RAW)}
        require(len(marks) == 4 and not marks & seen, "duplicate_meeting_or_track")
        if key.startswith("H"):
            require(not marks & previous, "control_previously_seen")
        seen.update(marks)


def freeze(root, development, lab, archive, control):
    previous_files, previous = history(root)
    cases = {}
    for group, names in (("D", development), ("L", [lab]), ("R", archive), ("H", control)):
        for i, name in enumerate(names, 1):
            require(Path(name).name == name and not name.startswith(("_", ".")), "expected_session_name")
            cases[f"{group}{i:02}"] = capture(local(root, name), group == "L")
    disjoint(cases, previous)
    return {"schema": "murmurmark.acoustic_me_inputs/v1", "baseline": baseline(),
            "history": previous_files, "cases": cases}


def load(root):
    out = private(root)
    inputs = read(local(out, "inputs.json"))
    require(inputs["schema"] == "murmurmark.acoustic_me_inputs/v1" and inputs["baseline"] == baseline(),
            "baseline_changed")
    files, previous = history(root)
    require(files == inputs["history"], "history_changed")
    disjoint(inputs["cases"], previous)
    return inputs["cases"]


def verify(root, key, rec):
    session = local(root, rec["name"])
    require(session.parent == root and capture(session, key.startswith("L")) == rec, "input_changed")
    return session


def primary(session, track, shift):
    windows, checked = AUDIT["windows"](session, track)
    require(len(windows) == checked, "missing_prepared_pcm")
    raw = session / ASR / "raw"
    saved = read(raw / f"{track}.json")["transcription"]
    kept, _ = chunks.assemble(windows, track, shift, set())
    require([r.data for r in kept] == saved, "baseline_assembly_mismatch")
    seen = {(r.chunk, r.index) for r in kept}
    rejected = [chunks.Row(track, w["index"], i, shift(row, w["seek_ms"]))
                for w in windows for i, row in enumerate(w["rows"]) if (w["index"], i) not in seen]
    return {r.raw_id: r for r in kept}, rejected, {
        "windows": checked, "accepted": len(kept), "rejected": len(rejected),
        "engine": read(raw / f"{track}.meta.json")["config"]["engine_identity"]}


def candidate(api, row):
    def ms(key):
        return round(row[key] * 1000)

    return api.Candidate(row["id"], row["source_track"], row["initial_role"], row["speaker_label"],
                         ms("start"), ms("end"), ms("display_start"), ms("display_end"),
                         row["text_raw"], row["text_norm"], row["source_segments"],
                         row["echo_features"], row["asr_features"], row.get("repair") or {})


def chain(session, rec):
    """Reconstruct both sets of windows and the *actual* selected reading, not an ASR-only proxy."""
    api = producer.load_producer(protect_words=False)
    tracks = {t: primary(session, t, api.shift_transcription_row) for t in TRACKS}
    folder = session / ASR / "resolved"
    rows = read(folder / "candidate_utterances.json")["candidates"]
    archived = read(folder / "role_decisions.json")["decisions"]
    decisions = {r["candidate_id"]: r for r in archived}
    require(len(rows) == len(archived) == len(decisions) == len({r["id"] for r in rows})
            and all(r["id"] in decisions for r in rows), "broken_candidate_chain")
    candidates = [candidate(api, r) for r in rows]
    conflicts = []
    for d in api.decide_roles(candidates, "echo_guard"):
        row = decisions[d.candidate.id]
        if any(getattr(d, key) != row[key] for key in
               ("decision", "final_role", "reason", "matched_remote_candidate_id")):
            conflicts.append(d.candidate.id)
    published, turns = AUDIT["checked_reader"](session, rec)
    view = read(session / rec["reader"][1])
    return dict(tracks=tracks, candidates=candidates, decisions=decisions, conflicts=conflicts,
                segments={r["id"]: r for r in read(folder / "raw_segments.json")["segments"]},
                clean=read(folder / "clean_dialogue.json")["utterances"], published=published,
                turns=turns, questions=view["questions"], queue_state=view["queue_state"])
