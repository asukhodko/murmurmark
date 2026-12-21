#!/usr/bin/env python3
"""Verify a previously selected transcript after intentional audio compaction."""

from __future__ import annotations

import argparse
import importlib.util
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


def verified_receipt(session: Path) -> dict | None:
    location = session / "derived/retention/derived_compaction.json"
    if location.resolve() != location:
        return None
    receipt = selector.read_json(location)
    verification = receipt.get("verification") or {}
    keep_raw = receipt.get("mode") == "keep_raw"
    if not (
        receipt.get("schema") == "murmurmark.derived_compaction/v1"
        and (receipt.get("mode") == "transcript_only" or (keep_raw and
             (receipt.get("verified_coverage_audio") or receipt.get("verified_read_view_generation"))))
        and receipt.get("status") in {"applied", "verified"}
        and receipt.get("session") == str(session)
        and verification.get("passed") is True
        and verification.get("raw_deleted") is (not keep_raw)
        and (not keep_raw or verification.get("raw_preserved") is True)
        and verification.get("retained_outputs_preserved") is True
        and receipt.get("raw_audio") and receipt.get("retained_outputs")
    ):
        return None
    for row in receipt["raw_audio"]:
        path = session / row["path"]
        if path.resolve() != path or not path.is_relative_to(session / "audio") or path.is_symlink():
            return None
        if keep_raw and (not path.is_file() or path.stat().st_size != row.get("bytes")):
            return None
        if not keep_raw and path.exists():
            return None
    for row in receipt["retained_outputs"]:
        path = selector.resolve_session_path(session, row.get("path"))
        # Empty review queues are valid files. A missing size or file is not.
        if (path is None or path != session / row["path"] or not path.is_file()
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
        outcome = view.read(session / "derived/outcome/outcome.json")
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--read-view-generation")
    args = parser.parse_args()
    session = args.session.expanduser().resolve()
    valid = (verified_read_view(session, args.read_view_generation)
             if args.read_view_generation is not None else verify(session))
    print(f"archived_speaker_selection: verify={'ok' if valid else 'stale_or_invalid'}")
    return 0 if valid else 2


if __name__ == "__main__":
    raise SystemExit(main())
