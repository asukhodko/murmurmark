#!/usr/bin/env python3
"""Verify a previously selected transcript after intentional audio compaction."""

from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import re

import transcript_read_view as view


def load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


selector = load_script("select-speaker-resolved-transcript")
coverage = load_script("audit-remote-speaker-coverage-v3")


def verified_receipt(session: Path, *, display_only: bool = False) -> dict | None:
    location = session / "derived/retention/derived_compaction.json"
    if location.resolve() != location:
        return None
    receipt = selector.read_json(location)
    verification = receipt.get("verification") or {}
    keep_raw = receipt.get("mode") == "keep_raw"
    if not (
        receipt.get("schema") == "murmurmark.derived_compaction/v1"
        and (receipt.get("mode") == "transcript_only" or (keep_raw and
             (display_only or receipt.get("verified_coverage_audio") or receipt.get("verified_read_view_generation"))))
        and receipt.get("status") in {"applied", "verified"}
        and receipt.get("session") == str(session)
        and verification.get("passed") is True
        and verification.get("raw_deleted") is (not keep_raw)
        and (not keep_raw or verification.get("raw_preserved") is True)
        and verification.get("retained_outputs_preserved") is True
        and receipt.get("raw_audio") and receipt.get("retained_outputs")
    ):
        return None
    for key in ("raw_audio", "retained_outputs"):
        if len({r["path"] for r in receipt[key]}) != len(receipt[key]):
            return None
    for row in receipt["raw_audio"]:
        path = local(session, row["path"])
        if path.resolve() != path or not path.is_relative_to(session / "audio") or path.is_symlink():
            return None
        if keep_raw and (not path.is_file() or path.stat().st_size != row.get("bytes")):
            return None
        if not keep_raw and path.exists():
            return None
    for row in receipt["retained_outputs"]:
        path = local(session, row["path"])
        # Empty review queues are valid files. A missing size or file is not.
        if (not path.is_file()
                or path.stat().st_size != row.get("bytes") or selector.sha256_file(path) != row.get("sha256")):
            return None
    return receipt


def verified_read_view(session: Path, generation: str) -> bool:
    try:
        receipt = verified_receipt(session)
        if (not re.fullmatch(r"[0-9a-f]{64}", generation) or not receipt
                or receipt.get("verified_read_view_generation") != generation):
            return False
        pointer = session / view.DIRECTORY / "selection.json"
        directory = pointer.parent / "generations" / generation
        required = {pointer, directory / "transcript.read.md", directory / "transcript.read.json"}
        retained = {session / row["path"] for row in receipt["retained_outputs"]}
        if not required <= retained or any(path.resolve() != path for path in required):
            return False
        outcome = view.read(local(session, "derived/outcome/outcome.json"))
        source = view.STRICT if outcome["speaker_resolution"]["state"] == "selected" else view.PROVISIONAL
        selection = view.read(local(session, str(source)))
        check_speaker_decisions(session, selection)
        if selection["state"] == "unavailable":
            view.check_unattributed(view.read(directory / "transcript.read.json"))
        return view.verified_path(session, outcome, expected_generation=generation) == directory / "transcript.read.md"
    except (KeyError, TypeError, AttributeError, OSError, ValueError, selector.SelectionError):
        return False


def archived_coverage_valid(session: Path, directory: Path, report: dict) -> bool:
    """Only the deliberately removed remote WAV may be absent from the evidence."""
    try:
        receipt = verified_receipt(session)
        if not receipt:
            return False
        retained = receipt["retained_outputs"]
        selected = directory / "transcript.rich.shadow.md"
        if not any(selector.resolve_session_path(session, row.get("path")) == selected for row in retained):
            return False
        source = report["source"]
        if receipt.get("mode") == "keep_raw" and receipt.get("verified_coverage_audio") != {
            k: source["remote_audio"][k] for k in ("path", "bytes", "sha256")
        }:
            return False
        remote = selector.resolve_session_path(session, source["remote_audio"].get("path"))
        if (remote is None or not selector.within(remote, session / "derived")
                or remote.suffix != ".wav" or remote.exists() or remote.is_symlink()):
            return False
        manifest = selector.read_json(directory / "artifact_manifest.json")
        artifacts = manifest.get("artifacts") or {}
        required = {"report.json", "transcript.rich.shadow.json", "transcript.rich.shadow.md"}
        if manifest.get("schema") != coverage.MANIFEST_SCHEMA or not required <= artifacts.keys():
            return False
        for name, digest in artifacts.items():
            path = selector.resolve_session_path(session, str(directory / name))
            if (path is None or not selector.within(path, directory)
                    or not path.is_file() or selector.sha256_file(path) != digest):
                return False
        rows = list(source["v2_artifacts"].values()) + [
            source[key] for key in ("dialogue", "raw_remote_json", "v1_report", "v1_attribution")
        ]
        for row in rows:
            path = selector.resolve_session_path(session, row.get("path"))
            if path is None or not selector.same_identity(row, path):
                return False
        return coverage.verify_v3_promotion(report)
    except (KeyError, TypeError, AttributeError, OSError, ValueError, selector.SelectionError):
        return False


def verify(session: Path) -> bool:
    try:
        payload, reasons = selector.verify_selection(
            session, session / selector.DEFAULT_OUTPUT_DIR, selector.DEFAULT_POLICY, False
        )
        if reasons != ["coverage_verification_failed"] or not payload or payload.get("state") != "selected":
            return False
        report_path = selector.resolve_session_path(session, payload["coverage_report"]["path"])
        rich_path = selector.resolve_session_path(session, payload["rich_transcript"]["path"])
        if (report_path is None or rich_path is None
                or not selector.same_identity(payload["coverage_report"], report_path)
                or not selector.same_identity(payload["rich_transcript"], rich_path)):
            return False
        return archived_coverage_valid(session, report_path.parent, selector.read_json(report_path))
    except (KeyError, TypeError, OSError, ValueError, selector.SelectionError):
        return False


class PublicationError(ValueError):
    """Stable reason for rejecting a historical read, never a path or transcript."""


def require(condition, reason):
    if not condition:
        raise PublicationError(reason)


def local(session, relative):
    path = session / relative
    require(not Path(relative).is_absolute() and path.resolve() == path
            and path.is_relative_to(session) and str(path.relative_to(session)) == relative,
            "publication_path_invalid")
    return path


def review_inputs(session, outcome, readiness):
    """Check the recorded queue, not the version of the program that built it."""
    progress = local(session, str(view.PLAN / "review_decisions_progress.json"))
    template = local(session, str(view.PLAN / "review_decisions.template.jsonl"))
    decisions = local(session, str(view.PLAN / "review_decisions.jsonl"))
    old = outcome["review_queue_snapshot"]
    current = view.read(progress)["queue_snapshot"]
    require(readiness["verdict"] == outcome["verdict"] and readiness["use_gate"] == outcome["use_gate"],
            "review_gate_changed")
    require(current == readiness["review_queue_snapshot"], "review_progress_conflict")
    for snapshot in (old, current):
        require(snapshot["schema"] == "murmurmark.review_queue_snapshot/v1"
                and snapshot["fingerprint"] == view.review.digest({
                    "files": snapshot["files"], "items": snapshot["items"]}), "review_snapshot_invalid")
    replaced = set()
    if old != current:
        # A regenerated blank answer sheet may replace another pending-only sheet.
        # Never waive a decision, changed template or changed question.
        pending = [json.loads(line) for line in template.read_text().splitlines() if line.strip()]
        require(pending and all(row.get("decision") == "todo" and row.get("status") == "todo" for row in pending)
                and decisions.read_bytes() == template.read_bytes()
                and [view.review.digest(view.review.row_identity(row)) for row in pending] ==
                [item["id"] for item in old["items"] if item["decision"] == "todo"]
                and len(old["items"]) == len(pending)
                and {**old, "files": current["files"], "fingerprint": current["fingerprint"]} == current
                and [view.review.file_identity(decisions) if r["path"] == str(decisions) else r
                     for r in old["files"]] == current["files"], "review_decisions_changed")
        replaced = {decisions, progress, session / "derived/readiness/session_readiness.json"}
    files = set()
    implementations = {p.name for p in view.review.QUEUE_IMPLEMENTATIONS}
    script_root = None
    for row in current["files"]:
        path = Path(row["path"])
        require(path.is_absolute() and ".." not in path.parts, "review_path_invalid")
        if not path.is_relative_to(session):
            # Script paths are inert provenance. Never open external paths from a queue.
            require(path.name in implementations and script_root in (None, path.parent)
                    and re.fullmatch(r"[a-f0-9]{64}", row["sha256"]),
                    "review_input_outside_session")
            implementations.remove(path.name)
            script_root = path.parent
            continue
        require(path.resolve() == path and path not in files and view.review.file_identity(path) == row,
                "review_input_changed")
        files.add(path)
    require({template, decisions} <= files and template.is_file(), "review_files_missing")
    return replaced


def checked_publication_pair(session, outcome, selection, source, rich, replaced):
    ref = outcome["transcript_read_view"]
    generation = ref["generation"]
    require(ref["status"] == "current" and re.fullmatch(r"[a-f0-9]{64}", generation),
            "publication_not_committed")
    location = local(session, str(view.DIRECTORY / "selection.json"))
    pointer = view.read(location)
    require(pointer["schema"] == view.SCHEMA and pointer["generation"] == generation,
            "publication_generation_conflict")
    if "pointer_sha256" in ref:
        require(view.sha(location) == ref["pointer_sha256"], "publication_receipt_invalid")
    directory = view.DIRECTORY / "generations" / generation
    for kind, suffix in (("rich", "json"), ("markdown", "md")):
        path = local(session, str(directory / f"transcript.read.{suffix}"))
        require(pointer[kind] == {"path": str(path.relative_to(session)), "bytes": path.stat().st_size,
                                  "sha256": view.sha(path)}, "publication_output_changed")
    require(pointer["rich"]["sha256"] == generation and pointer["markdown"]["path"] == ref["path"],
            "publication_pair_mismatch")
    saved = view.read(session / pointer["rich"]["path"])
    if selection["state"] == "unavailable":
        view.check_unattributed(saved)
    basis = pointer["basis"]
    require(saved["schema"] == view.SCHEMA and saved["basis"] == basis
            and basis["context"] == view.context(outcome)
            and basis["speaker_resolution"] == outcome["speaker_resolution"]
            and basis["source_selection"] == str(source)
            and basis["queue_fingerprint"] == outcome["review_queue_snapshot"]["fingerprint"]
            and saved["queue_state"] == "current" and saved["utterances"] == rich["utterances"],
            "publication_basis_changed")
    paths = [session / source, session / "derived/readiness/session_readiness.json",
             session / view.PLAN / "review_decisions_progress.json",
             session / view.PLAN / "review_decisions.template.jsonl",
             session / view.PLAN / "review_decisions.jsonl"]
    paths.extend(session / selection[k]["path"] for k in ("selected_dialogue", "rich_transcript", "selected_transcript"))
    require([row["path"] for row in basis["inputs"]] == list(map(str, paths))
            and all(path.resolve() == path and (path in replaced or view.identity(path) == row)
                    for path, row in zip(paths, basis["inputs"])), "publication_inputs_changed")
    if replaced:
        # Even with identical question IDs the visible review reasons must be identical.
        require(view.reading_payload(session, basis) == saved, "review_projection_changed")
    if "pointer_sha256" not in ref:
        # Older outcomes bind only JSON. Replay the original presentation, including
        # the v1 template before standalone markers for unplaced questions.
        legacy = basis["implementations"][0]["sha256"] == (
            "37fc80e6ee2aa6887245c1e1472a6b84b533fe5121b1a3c8995317c647f9832b")
        require(view.render(saved, audio_markers=not legacy).encode() ==
                (session / ref["path"]).read_bytes(), "publication_markdown_mismatch")
    require(view.read(location) == pointer, "publication_changed_while_reading")
    return pointer["markdown"]


def check_speaker_decisions(session, selection):
    """Both read paths must yield to newer manual labels and strict selections."""
    strict = selection
    if selection["state"] != "selected":
        strict_path = local(session, str(view.STRICT))
        strict = load_script("materialize-provisional-speaker-transcript").strict_selection_basis(session)
        require(strict == selection.get("strict_selection_basis", {"exists": False})
                and (not strict_path.exists() or strict.get("state") in {"fallback", "selected"}),
                "publication_strict_selection_changed")
    roster = local(session, str(selector.DEFAULT_ROSTER))
    if "speaker_roster" in strict or roster.exists():
        require(selector.identity(roster, session) == strict.get("speaker_roster"), "publication_roster_changed")


def check_source(session, selection, rich):
    """Validate the frozen selector format, without executing its recorded implementation."""
    state = selection["state"]
    require(selection["version"] == 1 and rich["session_id"] == session.name
            and rich["selected_profile"] == selection["selected_profile"], "publication_rich_mismatch")
    if state == "selected":
        basis = {k: selection[k] for k in (
            "schema", "version", "session_id", "state", "selected_profile", "selected_speaker_profile",
            "fallback_reason", "aggregate_transcript", "selected_dialogue", "selected_transcript",
            "rich_transcript", "coverage_report", "speaker_roster", "policy")}
        require(selection["schema"] == selector.SCHEMA
                and selection["selected_speaker_profile"] == "remote_speaker_coverage_v3"
                and rich["schema"] == selector.V3_RICH_SCHEMA and rich["decision"] == "PUBLISH_EVIDENCE",
                "publication_coverage_mismatch")
    else:
        provisional = load_script("materialize-provisional-speaker-transcript")
        basis = provisional.semantic_basis(selection)
        # v1 added these fields in groups. No other omission is compatible.
        for group in (("window_evidence", "window_evidence_implementation"),
                      ("interval_evidence_implementation",),
                      ("publication_implementation", "micro_evidence_implementation",
                       "acoustic_timing_evidence", "acoustic_timing_implementation")):
            if any(k in selection for k in group):
                break
            for key in group:
                del basis[key]
        require(all(k in selection for k in basis), "publication_source_incomplete")
        expected = ("remote_speaker_provisional_v1" if state == "provisional"
                    else "remote_speaker_attribution_unavailable_v1")
        folder = view.PROVISIONAL.parent / "generations" / selection["rich_transcript"]["sha256"]
        require(selection["schema"] == provisional.SELECTION_SCHEMA
                and selection["selected_speaker_profile"] == expected
                and rich["schema"] == provisional.TRANSCRIPT_SCHEMA
                and all(rich[k] == selection[k] for k in ("state", "version", "selected_speaker_profile",
                                                         "summary", "warnings", "fallback_reason", "evidence_reuse"))
                and selection["rich_transcript"]["path"] == str(folder / "transcript.provisional.json")
                and selection["selected_transcript"]["path"] == str(folder / "transcript.provisional.md"),
                "publication_provisional_mismatch")
        if state == "unavailable":
            require(not rich["speaker_map"] and rich["summary"]["attributed_remote_utterances"] == 0,
                    "publication_unexpected_speaker")
            view.check_unattributed(rich)
    require(selector.sha256_bytes(selector.compact_json_bytes(basis)) == selection["semantic_fingerprint"],
            "publication_fingerprint_changed")
    check_speaker_decisions(session, selection)


def published_read(session):
    """Verify publication integrity only. Not a current selector or an export/retention gate."""
    capture = view.read(local(session, "session.json"))
    require(capture["schema"] == "murmurmark.session/v1", "publication_session_invalid")
    tracks = capture["files"]
    require(tracks["mic"] and tracks["remote"], "publication_tracks_missing")
    raw = {}
    for channel in ("mic", "remote"):
        for item in tracks[channel]:
            path = item["path"]
            require(re.fullmatch(rf"audio/{channel}/[0-9]+\.caf", path) and item["bytes"] > 0
                    and path not in raw, "publication_track_invalid")
            raw[path] = item["bytes"]
    outcome_path = local(session, "derived/outcome/outcome.json")
    outcome = view.read(outcome_path)
    local(session, "derived/readiness/session_readiness.json")
    readiness, profile, aggregate, dialogue = selector.readiness_inputs(session)
    speaker = outcome["speaker_resolution"]
    state = speaker["state"]
    source = view.STRICT if state == "selected" else view.PROVISIONAL
    location = local(session, str(source))
    selection = view.read(location)
    require(outcome["schema"] == "murmurmark.outcome/v1"
            and outcome["session"] in (str(session), f"sessions/{session.name}")
            and readiness["session_id"] == selection["session_id"] == session.name
            and outcome["selected_profile"] == selection["selected_profile"] == profile
            and selection["state"] == state and state in {"provisional", "selected", "unavailable"}
            and speaker["selected_speaker_profile"] == selection["selected_speaker_profile"] == outcome["selected_speaker_profile"]
            and speaker["selection_fingerprint"] == selection["semantic_fingerprint"]
            and speaker["transcript_path"] == selection["selected_transcript"]["path"],
            "publication_source_conflict")
    paths = {}
    for key in ("selected_dialogue", "aggregate_transcript", "rich_transcript", "selected_transcript"):
        path = local(session, selection[key]["path"])
        require(selector.identity(path, session) == selection[key] and path.is_file(),
                "publication_source_changed")
        paths[key] = path
    require(paths["selected_dialogue"] == dialogue and paths["aggregate_transcript"] == aggregate,
            "publication_profile_changed")
    rich = view.read(paths["rich_transcript"])
    check_source(session, selection, rich)
    replaced = review_inputs(session, outcome, readiness)
    receipt_path = local(session, "derived/retention/derived_compaction.json")
    receipt = view.read(receipt_path) if receipt_path.exists() else {}
    retained = set()
    if receipt.get("status") in {"applied", "verified"}:
        require(verified_receipt(session, display_only=True) == receipt
                and {r["path"]: r["bytes"] for r in receipt["raw_audio"]} == raw, "compaction_receipt_invalid")
        retained = {r["path"] for r in receipt["retained_outputs"]}
    else:
        if receipt_path.exists():
            require(receipt["schema"] == "murmurmark.derived_compaction/v1"
                    and receipt["session"] == str(session) and receipt["status"] in {"blocked", "eligible"},
                    "compaction_not_final")
        for path, size in raw.items():
            track = local(session, path)
            require(track.is_file() and track.stat().st_size == size, "compaction_unverified")
    if "transcript_read_view" in outcome:
        row = checked_publication_pair(session, outcome, selection, source, rich, replaced)
        if retained:
            require(receipt.get("verified_read_view_generation") in (None, outcome["transcript_read_view"]["generation"]),
                    "compaction_generation_conflict")
    else:
        # Without a dedicated reading view, the compaction receipt must bind the original Markdown.
        row = selection["selected_transcript"]
        require(retained and not replaced and not local(session, str(view.DIRECTORY / "selection.json")).exists()
                and (state != "selected" or selection["rich_transcript"]["path"] in retained),
                "legacy_publication_unverified")
    if retained:
        require({"session.json", "derived/outcome/outcome.json", "derived/readiness/session_readiness.json",
                 selection["selected_dialogue"]["path"], row["path"]} <= retained, "publication_not_retained")
    require(outcome["summary"]["transcript_path"] == row["path"] and view.read(outcome_path) == outcome
            and view.read(location) == selection and review_inputs(session, outcome, readiness) == replaced,
            "publication_changed_while_reading")
    return {"state": state, "profile": profile, "fingerprint": selection["semantic_fingerprint"],
            "markdown": {k: row[k] for k in ("path", "bytes", "sha256")}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--read-view-generation")
    parser.add_argument("--published-read", action="store_true", help="Resolve history for display only.")
    args = parser.parse_args()
    session = args.session.expanduser().resolve()
    if args.published_read:
        if args.read_view_generation is not None or args.verify_only:
            parser.error("--published-read cannot verify a selection or authorize compaction")
        try:
            result = published_read(session)
        except (PublicationError, view.ReadViewMismatch) as exc:
            result = {"error": str(exc)}
        except (KeyError, IndexError, TypeError, AttributeError, OSError, ValueError, RuntimeError, selector.SelectionError):
            result = {"error": "publication_missing_or_invalid"}
        print(json.dumps(result, sort_keys=True))
        return 0
    valid = (verified_read_view(session, args.read_view_generation)
             if args.read_view_generation is not None else verify(session))
    print(f"archived_speaker_selection: verify={'ok' if valid else 'stale_or_invalid'}")
    return 0 if valid else 2


if __name__ == "__main__":
    raise SystemExit(main())
