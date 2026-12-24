"""Immutable, session-disjoint inputs for the private boundary recovery experiment."""

from __future__ import annotations

import math
from pathlib import Path
import runpy

import authoritative_asr_cache as cache
import bounded_evidence_compute as baseline


ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = ROOT / "docs/project/2026-12-24-boundary-centered-asr-recovery.md"
EXPERIMENT = "boundary-centered-asr-recovery-v1"
AUDIT = runpy.run_path(str(ROOT / "scripts/audit-asr-chunk-reconciliation.py"), run_name="archive_audit")
ASR, TRACKS = AUDIT["ASR"], AUDIT["TRACKS"]
read, require, sha = AUDIT["read"], AUDIT["require"], AUDIT["sha"]
VIEW = Path("derived/transcript-rich/read-view-v1/selection.json")
LIFECYCLE = Path("derived/meeting-lifecycle/report.json")


def local(parent, name):
    path = parent / name
    require(path.resolve() == path and path.is_relative_to(parent), "unsafe_path")
    return path


def private(root):
    require(root.is_dir() and root.resolve() == root, "unsafe_archive")
    return local(root, Path("_reports") / EXPERIMENT / "private")


def snapshot(session):
    view = read(local(session, VIEW))
    reader = []
    for key in ("markdown", "rich"):
        entry = view[key]
        p = local(session, entry["path"])
        require(p.stat().st_size == entry["bytes"] and sha(p) == entry["sha256"], "stale_publication")
        reader.append(entry["path"])
    require(view["generation"] == view["rich"]["sha256"], "wrong_generation")
    report = read(local(session, LIFECYCLE))
    elapsed = report["elapsed_sec"]["authoritative_process"]
    require(math.isfinite(elapsed) and elapsed > 0, "missing_process_time")
    files = {"session.json", str(VIEW), str(LIFECYCLE), *reader}
    for path in (session / "derived").rglob("*"):
        if path.suffix in {".json", ".jsonl", ".md"} and path.is_file():
            files.add(str(path.relative_to(session)))
    for track in TRACKS:
        files.add(f"audio/{track}/000001.caf")
        raw = ASR / "raw"
        prepared = read(local(session, raw / f"{track}.meta.json"))["config"]["source_audio"]
        source = local(session, prepared["path"])
        require(source.parent == session / ASR / "prepared-audio", "unexpected_prepared_input")
        files.add(str(source.relative_to(session)))
    hashes = {p: sha(local(session, p)) for p in sorted(files)}
    require(report["raw"]["before"] == report["raw"]["after"] and
            {i["path"]: i["sha256"] for i in report["raw"]["before"]} ==
            {f"audio/{t}/000001.caf": hashes[f"audio/{t}/000001.caf"] for t in TRACKS}, "raw_changed")
    return {"name": session.name, "id": read(session / "session.json")["session_id"],
            "reader": reader, "generation": view["generation"], "files": hashes, "process_sec": elapsed}


def freeze(root, development, control):
    require(len(control) >= 6, "six_controls_required")
    previous = local(root, Path("_reports") / AUDIT["EXPERIMENT"] / "private/freeze.json")
    excluded = set()
    for rec in read(previous)["cases"].values():
        excluded.add(rec["name"])
        excluded.update(rec["files"][f"audio/{t}/000001.caf"] for t in TRACKS)
        source = local(local(root, rec["name"]), "session.json")
        if source.is_file():
            excluded.add(read(source)["session_id"])
    manifest = {"schema": "murmurmark.boundary_inputs/v1", "protocol": sha(PROTOCOL),
                "previous": sha(previous), "cases": {}}
    for i, name in enumerate([development, *control]):
        require(Path(name).name == name and not name.startswith(("_", ".")), "expected_session_name")
        rec = snapshot(local(root, name))
        keys = {name, rec["id"], *(rec["files"][f"audio/{t}/000001.caf"] for t in TRACKS)}
        require(len(keys) == 4 and not keys & excluded, "repeated_or_previously_tested_recording")
        excluded.update(keys)
        manifest["cases"]["D" if not i else f"H{i:02d}"] = rec
    return manifest


def inputs(session, record):
    """Reuse the previous auditor's PCM, window and reader checks; never reuse its proposed edits."""
    require(snapshot(session) == record, "input_changed")
    links = AUDIT["reader_links"](session, record)
    producer = baseline.load_producer(protect_words=False)
    tracks = {}
    for track in TRACKS:
        windows, count = AUDIT["windows"](session, track)
        raw = session / ASR / "raw" / track
        config = read(raw.with_suffix(".meta.json"))["config"]
        require(count == len(windows) and config["asr_window_sec"] == 60 and
                config["asr_overlap_sec"] == 5 and not config["prompt"], "unsupported_window_policy")
        saved = read(raw.with_suffix(".json"))["transcription"]
        tracks[track] = {"windows": windows, "config": config, "saved": saved,
                         "path": local(session, config["source_audio"]["path"])}
    return tracks, links, producer.shift_transcription_row


def write_once(path, value):
    require(path.resolve() == path and not path.exists(), "output_exists_or_unsafe")
    cache.atomic_write_bytes(path, cache.canonical_json_bytes(value))
