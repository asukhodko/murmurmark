#!/usr/bin/env python3
"""Read an anchored private result without replaying ASR or requiring retained sessions."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

import murmurmark_resource_policy as resources

if __name__ == "__main__":
    resources.apply_resource_policy(resources.configure_thread_environment_from_environment())

import soundfile as sf

import acoustic_me_corpus as corpus
from acoustic_me_corpus import local, read, require, sha
from acoustic_me_evaluation import score

audit = runpy.run_path(str(Path(__file__).with_name("audit-acoustic-me-ownership.py")))


def checked(path, expected):
    require(sha(path) == expected, f"digest_mismatch:{path.name}")
    return read(path)


def archive(root, digest):
    out = corpus.private(root)
    summary = checked(local(out, "summary.json"), digest)
    seal = checked(local(out, "seal.json"), summary["seal"])
    inputs = checked(local(out, "inputs.json"), seal["inputs"])
    require(seal["profile"] == corpus.PROFILE and inputs["baseline"] == seal["baseline"]
            and inputs["cases"].keys() == summary["cases"].keys(), "archive_mismatch")
    cases = {key: audit["checkpoint"](local(out, f"cases/{key}.json"), key, summary["seal"])
             for key in sorted(inputs["cases"])}
    require(audit["aggregate"](cases, summary["seal"]) == summary, "summary_mismatch")
    return summary, inputs["cases"], cases


def play(root, session, slot):
    """Prepare both original tracks before playing either. Keep each recording's own clock."""
    folder = local(root, session["name"])
    require(folder.parent == root, "invalid_folder")
    with tempfile.TemporaryDirectory(prefix="mm-ownership-") as tmp:
        clips = []
        for track, name in zip(corpus.TRACKS, corpus.RAW):
            path = local(folder, name)
            require(sha(path) == session["files"][name], "raw_changed")
            with sf.SoundFile(path) as source:
                rate = source.samplerate
                start = slot["start_ms"] * rate // 1000
                end = (slot["end_ms"] * rate + 999) // 1000
                require(0 <= start < end <= source.frames, "outside_recording")
                left, right = max(0, start - rate), min(source.frames, end + rate)
                source.seek(left)
                audio = source.read(right - left, dtype="float32")
                require(len(audio) == right - left, "short_audio")
                clip = Path(tmp) / f"{track}.wav"
                sf.write(clip, audio, rate, subtype="FLOAT")
                clips.append(clip)
        for clip in clips:
            print(f"[play] {clip.stem}", flush=True)
            subprocess.run(["afplay", str(clip)], check=True, stdin=subprocess.DEVNULL,
                           timeout=(slot["end_ms"] - slot["start_ms"]) / 1000 + 10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary_sha256")
    parser.add_argument("--sessions-root", type=Path, default=corpus.ROOT / "sessions")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--queue", action="store_true")
    mode.add_argument("--play", metavar="SLOT")
    mode.add_argument("--diagnostics-sha256")
    args = parser.parse_args()
    root = args.sessions_root.absolute()
    summary, inputs, cases = archive(root, args.summary_sha256)
    if args.play is not None:
        matches = [s for s in summary["review"] if s["id"] == args.play]
        require(len(matches) == 1, "unknown_or_ambiguous_slot")
        slot = matches[0]
        play(root, inputs[slot["case"]], slot)
        return
    if args.queue:
        payload = summary["review"]
    elif args.diagnostics_sha256 is not None:
        notes = checked(local(corpus.private(root), "diagnostics.json"), args.diagnostics_sha256)
        require(notes["seal"] == summary["seal"] and notes["source"] == "diagnostics", "wrong_notes")
        payload = {g: score({k: r for k, r in cases.items() if k.startswith(g)},
                            notes["answers"].get(g, {}), direct=False) for g in "DRH"}
    else:
        payload = {k: summary[k] for k in ("decision", "cohorts", "direct", "blockers", "additional_meetings")}
    print(json.dumps(payload, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"acoustic ownership archive unavailable: {error}", file=sys.stderr)
        raise SystemExit(2)
    except KeyboardInterrupt:
        raise SystemExit(130)
