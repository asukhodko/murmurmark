#!/usr/bin/env python3
"""Blind, resumable local listening for boundary recovery. Never change meeting review."""

from __future__ import annotations

import argparse
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import authoritative_asr_cache as cache
from boundary_asr_corpus import private, local, read, require, sha, ROOT
from micro_asr_cache import file_identity


COMMANDS = {"/r": "repeat", "/b": "both", "/i": "inaudible", "/m": "mixed", "/x": "unusable",
            "/e": "echo", "/s": "silence", "/q": "quit"}
RUSSIAN = str.maketrans("кишьчуый", "rbimxesq")


def parse(raw):
    value = raw.strip()
    if not value or not value.isprintable():
        return None
    if value.startswith("/"):
        key = value.lower().translate(RUSSIAN)
        return (COMMANDS[key], None) if key in COMMANDS else None
    if not any(c.isalnum() for c in value):
        return None
    return "text", value


def load(directory):
    inputs = local(directory, "inputs.json")
    seal = local(directory, "seal.json")
    control = local(directory, "control")
    summary = local(control, "summary.json")
    version, report, digest = read(seal), read(summary), sha(summary)
    require(sha(inputs) == version["inputs"] and report["version"] == sha(seal)
            and digest == read(local(control, "measurement.json"))["summary_sha256"], "stale_queue")
    cases = read(inputs)["cases"]
    queue = report["review"]
    ids = set()
    for slot in queue:
        key, label, track, center = (slot[k] for k in ("id", "case", "track", "boundary_ms"))
        require(label in cases and label != "D" and track in ("mic", "remote")
                and isinstance(center, int) and center > 0, "invalid_control_slot")
        name = cases[label]["name"]
        require(Path(name).name == name and not name.startswith(("_", ".")), "invalid_control_session")
        expected = cache.content_sha256([version["policy"], label, track, center])[:20]
        require(key == expected and key not in ids, "invalid_control_id")
        ids.add(key)
    answers = local(directory, "blind-responses.json")
    state = {"summary_sha256": digest, "answers": {}}
    if answers.exists():
        state = read(answers)
        require(state["summary_sha256"] == digest and set(state["answers"]) <= ids, "unmatched_responses")
    return cases, queue, answers, state


def clip(root, rec, slot, track, output):
    import soundfile as sf

    relative = f"audio/{track}/000001.caf"
    path = local(local(root, rec["name"]), relative)
    require(file_identity(path) == rec["files"][relative], "raw_changed")
    with sf.SoundFile(path) as src:
        rate = src.samplerate
        start = max(0, round((slot["boundary_ms"] - 6000) * rate / 1000))
        src.seek(start)
        data = src.read(12 * rate, dtype="float32")
        require(len(data) > 6 * rate, "missing_boundary_audio")
        sf.write(output, data, rate, subtype="PCM_16")


def listen(root, directory, limit):
    records, queue, answers, state = load(directory)
    pending = [s for s in queue if s["id"] not in state["answers"]]
    print(f"reviewed: {len(queue) - len(pending)}/{len(queue)}")
    if not limit or not pending:
        return
    player = shutil.which("afplay")
    require(player and sys.stdin.isatty(), "interactive_terminal_and_afplay_required")
    try:
        import readline
        readline.set_auto_history(False)
    except ImportError:
        readline = None
    for slot in pending[:limit]:
        target = slot["track"]
        other = "remote" if target == "mic" else "mic"
        print(f"\n{slot['id']} | {target} | стык на 6-й секунде. Текст модели скрыт.")
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            def play(track):
                path = Path(tmp) / (track + ".wav")
                if not path.exists():
                    clip(root, records[slot["case"]], slot, track, path)
                print("[play]", track, flush=True)
                subprocess.run([player, str(path)], stdin=subprocess.DEVNULL, check=True, timeout=25)

            play(target)
            while True:
                answer = parse(input("Слова на основной дорожке [/r повтор, /b обе, /e эхо, /s тишина, "
                                     "/m смесь, /i неразборчиво, /x непригодно, /q выход]: "))
                if not answer:
                    print("Ввод не принят. Фрагмент не изменён.")
                    continue
                outcome, text = answer
                if outcome == "quit":
                    return
                if outcome in {"repeat", "both"}:
                    if readline is not None:
                        readline.add_history("/b" if outcome == "both" else "/r")
                    if outcome == "both":
                        play(other)
                    play(target)
                    continue
                state["answers"][slot["id"]] = {"outcome": outcome, "text": text}
                cache.atomic_write_json(answers, state)
                break
    print(f"reviewed: {len(state['answers'])}/{len(queue)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("review", "progress"))
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--sessions-root", type=Path, default=ROOT / "sessions")
    args = parser.parse_args()
    require(args.limit > 0, "positive_limit_required")
    os.umask(0o077)
    root = args.sessions_root.absolute()
    directory = private(root)
    if args.action == "progress":
        listen(root, directory, 0)
        return
    with local(directory, "experiment.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        listen(root, directory, args.limit)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"review unavailable: {error}", file=sys.stderr)
        raise SystemExit(2)
    except (EOFError, KeyboardInterrupt):
        print("\nПроверка остановлена. Завершённые ответы сохранены.")
