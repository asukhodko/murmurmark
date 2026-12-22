#!/usr/bin/env python3
"""Compare default transcript delivery on a private, frozen set of local meetings."""

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
HEADER = re.compile(rb"^## [^\s]+ remote_speaker_\d+\b", re.M)


def read(path):
    return json.loads(path.read_bytes())


def hash_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sources(session):
    # Include the original recordings, decisions, publications and compaction receipts.
    files = [session / "session.json"]
    for folder in ("audio", "derived/retention", "derived/transcript-rich", "derived/outcome",
                   "derived/readiness", "derived/meeting-lifecycle", "derived/transcript-simple"):
        for path in (session / folder).rglob("*"):
            if path.is_file() and (path.suffix in {".json", ".jsonl", ".md", ".caf"}):
                if path.resolve() != path:
                    raise ValueError(f"unexpected link: {path.name}")
                files.append(path)
    return {str(p.relative_to(session)): hash_file(p) for p in sorted(files)}


def publication(session, path):
    if path.resolve() != path or not path.is_relative_to(session):
        raise ValueError("invalid CLI path")
    data = path.read_bytes()
    companion = path.with_suffix(".json")
    payload = read(companion) if companion.is_file() else {}
    turns = payload.get("display_turns") or payload.get("utterances") or []
    fields = ("text", "speaker_label", "role", "start", "end")
    projection = [[row.get(k) for k in fields] for row in turns]
    return {"path": str(path.relative_to(session)), "sha256": hashlib.sha256(data).hexdigest(),
            "numbered": len(HEADER.findall(data)), "turns": len(turns),
            "projection": hashlib.sha256(json.dumps(projection).encode()).hexdigest() if turns else None}


def compare_versions(session, original, current):
    """Distinguish a later committed presentation from a changed conversation."""
    first = session / original["path"]
    second = session / current["path"]
    old = read(first.with_suffix(".json"))
    new = read(second.with_suffix(".json"))
    if not old.get("utterances") or old["utterances"] != new["utterances"]:
        raise ValueError("utterances, roles, labels, order or source timing changed")
    result = {"unchanged_utterances": len(old["utterances"])}
    if original["projection"] and original["projection"] == current["projection"]:
        return {**result, "reason": "same_display_turns"}
    # Before display_turns_v1, speaker turns were printed in parent order.
    header = re.compile(r"^## (\S+) (remote_speaker_\w+|Me)\b[^\n]*\n\n([^\n]+)", re.M)
    before = header.findall(first.read_text(encoding="utf-8"))
    after = header.findall(second.read_text(encoding="utf-8"))
    turns = new["display_turns"]
    ordered = sorted(turns, key=lambda x: (x["parent_position"], x["turn_index"]))
    def pairs(rows):
        return [(r["speaker_label"], r["text"].strip()) for r in rows]

    if (old.get("display_turns") or not turns or new.get("publication_version") != "display_turns_v1"
            or pairs(ordered) != [(s, text.strip()) for _, s, text in before]
            or pairs(turns) != [(s, text.strip()) for _, s, text in after]
            or any(t["start"] > u["start"] for t, u in zip(turns, turns[1:]))):
        raise ValueError("unexplained display projection change")
    return {**result, "reason": "parent_order_to_display_turns_v1", "turns": len(turns),
            "different_time_headers_by_position": sum(a[0] != b[0] for a, b in zip(before, after)),
            "reordered_positions": sum(a[1:] != b[1:] for a, b in zip(before, after))}


def invoke(cli, session, *args):
    return subprocess.run([cli, "transcript", str(session), *args], cwd=ROOT, stdin=subprocess.DEVNULL,
                          capture_output=True, check=True, timeout=30)


def check_cli(cli, session, all_modes):
    result = invoke(cli, session, "--path-only")
    path = ROOT / result.stdout.decode().strip()
    info = publication(session, path)
    info["historical"] = b"historical publication:" in result.stderr
    if all_modes:
        cat = invoke(cli, session, "--cat")
        normal = invoke(cli, session)
        match = re.search(rb"^  path: (.+)$", normal.stdout, re.M)
        expected = path.read_bytes()
        # A legacy aggregate lacking a publication header carries its capture warning inline.
        if b"  kind: aggregate_colleagues\n" in normal.stdout and b"  capture_complete: false\n" in normal.stdout:
            message = re.search(rb"^warning: (capture is incomplete: .+)$", normal.stderr, re.M)
            if not message or not all(message[1] in res.stderr for res in (cat, result)):
                raise ValueError("capture warning lost")
            expected = b"> [!WARNING]\n> " + message[1] + b".\n\n" + expected
        if not match or ROOT / match[1].decode() != path or cat.stdout != expected:
            raise ValueError("transcript modes disagree")
        flagged = b"  publication: historical\n" in normal.stdout
        if flagged != info["historical"] or any(flagged != (b"historical publication:" in res.stderr)
                                                for res in (cat, normal)):
            raise ValueError("inconsistent historical warning")
        if flagged and b"  current_evidence: false\n" not in normal.stdout:
            raise ValueError("history represented as current evidence")
    return info


def eligible(start, end):
    for p in sorted((ROOT / "sessions").glob("20??-??-??_*")):
        report = p / "derived/meeting-lifecycle/report.json"
        if not start <= p.name <= end or not report.is_file():
            continue
        life = read(report)
        if (life.get("result") == "ready_with_review" and life["elapsed_sec"]["capture"] > 120
                and read(p / "derived/outcome/outcome.json").get("session_classification") == "conversation"):
            yield p.name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not args.baseline and not (args.start and args.end):
        parser.error("freeze with --start and --end or compare against --baseline")
    os.umask(0o077)
    output = args.out.resolve()
    if not output.is_relative_to(ROOT / "sessions/_reports") or output.exists():
        parser.error("use a new private report under sessions/_reports")
    cli = args.cli.absolute()
    previous = read(args.baseline)["meetings"] if args.baseline else {}
    cohort = list(previous) if args.baseline else list(eligible(args.start, args.end))
    if not cohort:
        raise ValueError("empty cohort")
    totals = Counter()
    rows = {}
    for i, name in enumerate(cohort, 1):
        p = ROOT / "sessions" / name
        if p.resolve() != p or p.parent != ROOT / "sessions":
            raise ValueError("invalid session")
        hashes = sources(p)
        original = publication(p, Path(read(p / "derived/meeting-lifecycle/report.json")["transcript"]))
        try:
            current = check_cli(cli, p, bool(args.baseline))
        except (ValueError, subprocess.SubprocessError) as exc:
            raise ValueError(f"CLI check failed at row {i}") from exc
        row = {"sources": hashes, "original": original, "read": current}
        if args.baseline:
            frozen = previous[name]
            if frozen["sources"] != hashes or frozen["original"] != original:
                raise ValueError(f"inputs changed at row {i}")
            if frozen["read"]["numbered"]:
                if current["sha256"] != frozen["read"]["sha256"] or current["path"] != frozen["read"]["path"]:
                    totals["changed_control"] += 1
                else:
                    totals["preserved_control"] += 1
            if not original["numbered"] and not current["numbered"]:
                totals["negative_control"] += 1
            if original["numbered"] and not frozen["read"]["numbered"] and current["numbered"]:
                totals["recovered"] += 1
                if not current["historical"]:
                    raise ValueError(f"unmarked recovery at row {i}")
                if current["sha256"] == original["sha256"]:
                    totals["identical_markdown"] += 1
                else:
                    row["presentation_change"] = compare_versions(p, original, current)
                    totals[row["presentation_change"]["reason"]] += 1
        totals["meetings"] += 1
        totals["initial_numbered"] += int(bool(original["numbered"]))
        totals["current_numbered"] += int(bool(current["numbered"]))
        totals["unavailable"] += int(bool(original["numbered"] and not current["numbered"]))
        totals["unexpected_labels"] += int(bool(current["numbered"] and not original["numbered"]))
        totals["historical"] += int(current["historical"])
        rows[name] = row
        if i % 10 == 0:
            print(f"checked {i}/{len(cohort)}", flush=True)
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with output.open("x") as stream:
        json.dump({"cli_sha256": hash_file(cli), "summary": totals, "meetings": rows}, stream, sort_keys=True)
    print(json.dumps(totals, sort_keys=True))
    return int(bool(totals["changed_control"] or totals["unexpected_labels"] or (args.baseline and totals["unavailable"])))


if __name__ == "__main__":
    raise SystemExit(main())
