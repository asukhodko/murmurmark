#!/usr/bin/env python3
"""Verify a saved reading projection without inference or session writes."""

import argparse
import importlib.util
from pathlib import Path
import sys

import transcript_read_view as view


# Last v1 publisher before per-generation selection receipts. Never load saved code.
LEGACY_PUBLISHER = "c4c538271fc1cd8a93669f10ca4b0f8fbe2af8b1c1bd346efd11f138e232dc93"


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def legacy_source_current(m, session, selection, dialogue, rich):
    # verify_existing skips the acoustic audit on *any* stale dependency, including
    # the publisher itself. Replay that audit before accepting an old generation.
    source = selection["source_evidence"]
    report = m.resolve_session_path(session, source.get("path"))
    if report is None or report.name != "report.json" or session / source["path"] != report:
        return False
    reuse = selection.get("evidence_reuse")
    if source.get("exists") is False:
        # A recorded absence is evidence only for a publication with zero labels.
        return (selection["state"] == "unavailable" and not reuse
                and source == {"path": str(m.CANONICAL_V1 / "report.json"), "exists": False}
                and not report.exists() and not rich["speaker_map"]
                and rich["summary"]["attributed_remote_utterances"] == 0
                and all(not row.get("speaker_id") and row["speaker_label"] == "remote_speaker_unknown"
                        for row in rich["remote_utterance_attributions"].values()))
    if not m.same_identity(source, report):
        return False
    if not reuse:
        # Verify the bound report, not a later, higher-ranked diagnostic candidate.
        data = m.read_json(report)
        inputs = data["source"]
        return (data["schema"] == m.V1_REPORT_SCHEMA and inputs["profile"] == selection["selected_profile"]
                and data["implementation"]["fingerprint"]["sha256"] == m.sha256_file(m.V1_IMPLEMENTATION)
                and inputs["raw_remote_before"] == inputs["raw_remote_after"]
                and inputs["raw_remote_after"]["exists"] is True and inputs["remote_audio"]["exists"] is True
                and m.valid_artifact_bundle(report.parent, m.V1_MANIFEST_SCHEMA,
                                            {"report.json", "utterance_attribution.jsonl"})
                and m.v1_source_current(session, data, dialogue))
    if reuse.get("kind") != "v3":
        return False
    rows = m.read_json(dialogue)["utterances"]
    evidence = m.compatible_v3_evidence(session, report.parent, rows)
    if not evidence or evidence[1].get("projection") != reuse.get("projection"):
        return False
    turns = {row["id"]: row["speaker_turns"] for row in evidence[1]["utterances"] if row["role"] == "remote"}
    return (reuse.get("strict_publication_promoted") is False
            and reuse["projection_sha256"] == m.sha256_bytes(m.compact_json_bytes(m.review_compatible_projection(rows)))
            and turns == {row["id"]: row.get("speaker_turns") for row in rich["utterances"] if row["role"] == "remote"})


def legacy_archive_matches(session, outcome, reader):
    m = load_script("materialize-provisional-speaker-transcript")
    directory = session / view.PROVISIONAL.parent
    profile, aggregate, dialogue = m.readiness_inputs(session)
    p, reasons = m.verify_existing(session, directory, profile, aggregate, dialogue)
    if (reasons != ["selection_implementation_stale"] or not p
            or p["implementation"] != {"exists": True, "path": "scripts/materialize-provisional-speaker-transcript.py",
                                       "bytes": 56016, "sha256": LEGACY_PUBLISHER}
            or p["version"] != 1 or p["session_id"] != session.name
            or reader.speaker_selection_result(session, profile, p, m.SELECTION_SCHEMA,
                                               {"provisional", "unavailable"}) != outcome["speaker_resolution"]):
        return False
    profiles = {"provisional": "remote_speaker_provisional_v1",
                "unavailable": "remote_speaker_attribution_unavailable_v1"}
    if p["selected_speaker_profile"] != profiles[p["state"]]:
        return False
    generation = directory / "generations" / p["rich_transcript"]["sha256"]
    for key, ext in (("rich_transcript", "json"), ("selected_transcript", "md")):
        path = generation / f"transcript.provisional.{ext}"
        if path.resolve() != path or p[key]["path"] != str(path.relative_to(session)):
            return False
    rich = m.read_json(generation / "transcript.provisional.json")
    if (rich["schema"] != m.TRANSCRIPT_SCHEMA or any(p[key] != rich[key] for key in (
            "version", "session_id", "state", "selected_profile", "selected_speaker_profile",
            "summary", "warnings", "fallback_reason", "evidence_reuse", "acoustic_timing_evidence", "window_evidence"))):
        return False
    markdown = m.render_markdown(rich["utterances"], rich["remote_utterance_attributions"], profile,
                                 p["state"], p["fallback_reason"], p["summary"], rich["display_turns"],
                                 p["evidence_reuse"])
    return ((generation / "transcript.provisional.md").read_bytes() == markdown.encode()
            and legacy_source_current(m, session, p, dialogue, rich))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("--verify-only", action="store_true", help="Explicit alias for the default read-only mode.")
    parser.add_argument("--expected-generation", help="Reject a pointer replaced after the caller selected it.")
    parser.add_argument("--print-path", action="store_true")
    parser.add_argument("--for-archive", action="store_true", help="Verify preservation only, never select a transcript.")
    args = parser.parse_args()
    if args.for_archive and (not args.expected_generation or args.print_path or not args.verify_only):
        parser.error("--for-archive requires --verify-only and --expected-generation without --print-path")
    session = args.session.expanduser().resolve()
    try:
        outcome_path = session / "derived/outcome/outcome.json"
        outcome = view.read(outcome_path)
        path = view.checked_path(session, outcome, expected_generation=args.expected_generation,
                                 archive=args.for_archive)
        module = load_script("evaluate-outcome")
        current = module.speaker_resolution(session, outcome.get("selected_profile"))
        saved = outcome["speaker_resolution"]
        if current != saved and not (
                args.for_archive and current.get("state") == "fallback"
                and saved["state"] in {"provisional", "unavailable"}
                and legacy_archive_matches(session, outcome, module)):
            raise view.ReadViewMismatch("read_view_speaker_unverified")
        if view.read(outcome_path) != outcome:
            return 2
        if args.print_path:
            print(path)
        return 0
    except view.ReadViewMismatch as error:
        if args.for_archive:
            print(str(error), file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
