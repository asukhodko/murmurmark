#!/usr/bin/env python3
"""Run the interactive review UI for the frozen human lexical seed."""

from __future__ import annotations

import argparse
import fcntl
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

import lexical_seed_audit as audit
from lexical_seed_audit import CORE

try:
    import readline as _readline
except ImportError:  # pragma: no cover - MurmurMark review runs on macOS.
    _readline = None


ROOT = Path(__file__).resolve().parents[1]
REVIEW_COMMANDS = {
    "/r": "replay",
    "/к": "replay",
    "/i": "inaudible",
    "/ш": "inaudible",
    "/m": "mixed",
    "/ь": "mixed",
    "/x": "unusable",
    "/ч": "unusable",
    "/q": "quit",
    "/й": "quit",
}


def check_blind(out: Path, bundle: dict, slot_id: str) -> None:
    if not (out / audit.VERIFIED).exists():
        return
    items = audit.assisted_state(out, bundle, audit.load_drafts(out, bundle))
    queue = audit.index(bundle["queue"], "slot_id")
    if slot_id in queue and any(queue[k]["item_id"] == queue[slot_id]["item_id"] for k in items):
        raise CORE.SeedError("draft_already_shown: use verify-drafts; this item is no longer blind")


def configure_input_history() -> None:
    if _readline is None:
        return
    _readline.clear_history()
    if not hasattr(_readline, "set_auto_history"):
        raise RuntimeError("readline_command_history_unavailable")
    _readline.set_auto_history(False)


def parse_review_input(value: str) -> tuple[str, str | None]:
    stripped = value.strip()
    command = REVIEW_COMMANDS.get(stripped.casefold())
    if command is not None:
        return command, None
    if stripped.startswith("/"):
        return "invalid_command", stripped
    if not CORE.LEXICAL.normalize_text(stripped):
        return "invalid_text", None
    return "exact_text", stripped


def read_review_input(prompt: str) -> str:
    value = input(prompt)
    stripped = value.strip()
    if _readline is not None and stripped.casefold() in REVIEW_COMMANDS:
        _readline.add_history(stripped)
    return value


def review(policy_path: Path, policy: dict[str, Any], sessions_root: Path, out: Path) -> int:
    configure_input_history()
    print("review controls: /r replay (/к in Russian layout); Up Arrow recalls commands only")
    try:
        while True:
            bundle = CORE.load_bundle(policy_path, policy, sessions_root, out)
            slot = CORE.next_unanswered(bundle)
            if slot is None:
                print("review complete")
                return CORE.evaluate(policy_path, policy, sessions_root, out, None, write_outputs=True)
            check_blind(out, bundle, slot["slot_id"])
            print()
            CORE.print_slot(slot, bundle)
            CORE.play(CORE.queue_clip(slot, bundle["workspace"]))
            while True:
                value = read_review_input(
                    "exact text [/r replay, /i inaudible, /m mixed, /x unusable, /q quit]: "
                )
                outcome, text = parse_review_input(value)
                if outcome == "quit":
                    print("review stopped; progress saved")
                    return 0
                if outcome == "replay":
                    CORE.play(CORE.queue_clip(slot, bundle["workspace"]))
                    continue
                if outcome == "invalid_command":
                    print(f"unknown command: {text}; use /r, /i, /m, /x or /q")
                    continue
                if outcome == "invalid_text":
                    print("invalid answer: enter the exact words or a review command")
                    continue
                try:
                    CORE.save_answer(out, bundle, slot["slot_id"], outcome, text)
                except CORE.SeedError as error:
                    print(f"invalid answer: {error}")
                    continue
                break
    except (EOFError, KeyboardInterrupt):
        print("\nreview stopped; progress saved")
        return 0


def verify_drafts(policy_path: Path, policy: dict, sessions_root: Path, out: Path) -> int:
    configure_input_history()
    bundle = CORE.load_bundle(policy_path, policy, sessions_root, out)
    drafts = audit.load_drafts(out, bundle)
    items = audit.assisted_state(out, bundle, drafts)
    already_blind = {s["item_id"] for s in bundle["queue"] if s["slot_id"] in bundle["answer_map"]}
    pending = [s for s in bundle["queue"] if s["kind"] == "primary" and s["item_id"] not in already_blind
               and items.get(s["slot_id"], {}).get("outcome", "shown") == "shown"]
    pending.sort(key=lambda s: audit.ISSUES.index(drafts[s["slot_id"]]["issue"]))
    if not pending:
        print("assisted review complete; blind answers unchanged")
        return 0
    print(f"{len(pending)} фрагментов. После показа подсказки слепая разметка этого фрагмента "
          "и его повтора будет недоступна. Для слепого режима выйди и запусти review.")
    if input("Введи /assist для проверки с подсказками, Enter для выхода: ").strip() != "/assist":
        return 0
    for pos, slot in enumerate(pending, 1):
        key = slot["slot_id"]
        draft = drafts[key]
        clip = CORE.queue_clip(slot, bundle["workspace"])
        print(f"\n{pos}/{len(pending)}  {key}  {slot['role']}  {draft['issue']}")
        CORE.play(clip)
        # Record exposure before revealing the draft, even if the reviewer quits immediately.
        items[key] = {"outcome": "shown", "clip_sha256": draft["clip_sha256"]}
        audit.save_assisted(out, drafts, items)
        mixed = draft["issue"] == "mixed"
        if mixed:
            print("Возможно, несколько голосов. /m или запиши услышанное самостоятельно.")
        else:
            print("Черновик:", draft["draft_text"])
        controls = "" if mixed else "/ok подтвердить, /edit исправить, "
        while True:
            value = read_review_input(f"Текст или {controls}/r повтор, /i /m /x /q: ")
            if value.strip().casefold() == "/edit" and not mixed and _readline is not None:
                _readline.set_startup_hook(lambda: _readline.insert_text(draft["draft_text"]))
                try:
                    value = read_review_input("Исправь текст: ")
                finally:
                    _readline.set_startup_hook()
            if value.strip().casefold() == "/ok" and not mixed:
                outcome, text = "exact_text", draft["draft_text"]
            else:
                outcome, text = parse_review_input(value)
            if outcome == "quit":
                print("assisted review stopped; progress saved")
                return 0
            if outcome == "replay":
                CORE.play(clip)
                continue
            if outcome in {"invalid_command", "invalid_text"}:
                print("Ответ не сохранён. Проверь команду или введи исправленный текст.")
                continue
            items[key].update(outcome=outcome, truth_grade="human_verified", text=text)
            audit.save_assisted(out, drafts, items)
            break
    print("assisted review complete; blind answers unchanged")
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("action", choices=["review", "verify-drafts", "audit", "audit-replay"])
    result.add_argument("--policy", type=Path, default=CORE.DEFAULT_POLICY)
    result.add_argument("--out-dir", type=Path, default=CORE.DEFAULT_OUT)
    result.add_argument("--sessions-root", type=Path, default=ROOT / "sessions")
    return result


def main() -> int:
    args = (CORE.parser() if sys.argv[1:2] == ["grade"] else parser()).parse_args()
    policy_path = args.policy.expanduser().resolve()
    out = args.out_dir.expanduser().resolve()
    sessions_root = args.sessions_root.expanduser().resolve()
    policy = CORE.load_policy(policy_path)
    # Serialize the two reviewer modes without writing a lock into the frozen inputs.
    with (out / CORE.QUEUE).open("rb") as queue:
        try:
            fcntl.flock(queue, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise CORE.SeedError("lexical_review_busy") from None
        if args.action in {"audit", "audit-replay"}:
            return audit.audit(policy_path, policy, sessions_root, out, args.action == "audit-replay")
        if args.action == "verify-drafts":
            return verify_drafts(policy_path, policy, sessions_root, out)
        if args.action == "grade":
            if (out / audit.VERIFIED).exists():
                bundle = CORE.load_bundle(policy_path, policy, sessions_root, out)
                check_blind(out, bundle, args.slot_id)
            return CORE.main()
        return review(policy_path, policy, sessions_root, out)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        raise SystemExit(main())
    except (EOFError, KeyboardInterrupt):
        print("\nreview stopped; saved answers retained")
    except (KeyError, TypeError, OSError, ValueError, CORE.SeedError, subprocess.SubprocessError) as error:
        print(f"lexical_seed_v1: error={error}", file=sys.stderr)
        raise SystemExit(2)
