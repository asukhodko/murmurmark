"""Private, read-only investigation of the frozen lexical seed and its ASR lineage."""

from __future__ import annotations

from collections import Counter
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any


def load_core() -> Any:
    path = Path(__file__).with_name("build-human-reviewed-lexical-seed-v1.py")
    spec = importlib.util.spec_from_file_location("murmurmark_human_lexical_seed_core", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot_load_human_lexical_seed_core")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


CORE = load_core()
LEX = CORE.LEXICAL
AUDIT = CORE.PRIVATE / "lexical_audit_v1"
DRAFTS = CORE.PRIVATE / "independent_audio_model_v1"
VERIFIED = AUDIT / "assisted.json"
MODEL = "independent_audio_model"
VERIFICATION_SCHEMA = "murmurmark.lexical_seed_assisted_review/v1"
ISSUES = ("mixed", "uncertain", "edge", "clear")


def require(ok: Any, reason: str) -> None:
    if not ok:
        raise CORE.SeedError(reason)


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def digest(value: Any) -> str:
    return hashlib.sha256(CORE.canonical(value)).hexdigest()


def answer_hash(rows: list[dict]) -> str:
    encoded = b"".join(json.dumps(row, ensure_ascii=False, sort_keys=True).encode() + b"\n" for row in rows)
    return hashlib.sha256(encoded).hexdigest()


def index(rows: list[dict], key: str) -> dict:
    result = {row[key]: row for row in rows}
    require(len(result) == len(rows), f"nonunique_{key}")
    return result


def load_drafts(out: Path, bundle: dict) -> dict:
    manifest_path = out / DRAFTS / "manifest.json"
    manifest = CORE.read_json(manifest_path)
    labels = out / DRAFTS / "labels.jsonl"
    require(manifest["schema"] == "murmurmark.independent_audio_model_annotation_batch/v1"
            and manifest["truth_grade"] == MODEL and manifest["automatic_import_as_human"] is False
            and manifest["production_hypotheses_consulted"] is False, "invalid_model_provenance")
    inputs = manifest["input_sha256"]
    for path in (CORE.QUEUE, CORE.SLOTS, CORE.FREEZE, CORE.ARTIFACTS):
        require(CORE.sha256(out / path) == inputs[path.name], "draft_source_stale")
    require(manifest["queue_sha256"] == inputs[CORE.QUEUE.name]
            and CORE.sha256(labels) == manifest["metrics"]["labels_sha256"], "draft_labels_stale")
    drafts = index(CORE.read_jsonl(labels), "slot_id")
    queue = index(bundle["queue"], "slot_id")
    require(len(drafts) == manifest["metrics"]["count"] and drafts.keys() <= queue.keys(),
            "draft_coverage_invalid")
    for key, row in drafts.items():
        slot = queue[key]
        require(row["schema"] == "murmurmark.independent_audio_model_label/v1"
                and row["truth_grade"] == MODEL and row["human_verified"] is False
                and row["issue"] in ISSUES and row["clip_sha256"] == slot["clip"]["sha256"]
                and all(row[k] == slot[k] for k in ("session_alias", "role", "start", "end"))
                and (row["issue"] == "mixed" or LEX.normalize_text(row["draft_text"])),
                "draft_slot_invalid")
    # A later blind answer is allowed, but none of the pre-draft answers may be replaced.
    original = [row for row in bundle["answers"] if row["slot_id"] not in drafts]
    require(all(row.get("truth_grade") == "human_reviewed" and row.get("schema") == CORE.ANSWER_SCHEMA
                for row in bundle["answers"]), "nonhuman_blind_answer")
    require(len(original) + len(drafts) == len(queue)
            and answer_hash(original) == inputs[CORE.ANSWERS.name],
            "original_blind_answers_stale")
    pinned = out / AUDIT / "sources.json"
    if pinned.exists():
        require(CORE.read_json(pinned)["batch"] == CORE.sha256(manifest_path), "draft_batch_changed")
    return drafts


def assisted_state(out: Path, bundle: dict, drafts: dict) -> dict:
    path = out / VERIFIED
    if not path.exists():
        return {}
    state = CORE.read_json(path)
    require(state["schema"] == VERIFICATION_SCHEMA and state["batch"] == digest(drafts),
            "assisted_batch_stale")
    queue = index(bundle["queue"], "slot_id")
    for key, answer in state["items"].items():
        require(key in drafts and queue[key]["kind"] == "primary"
                and answer["clip_sha256"] == drafts[key]["clip_sha256"], "assisted_slot_invalid")
        require(not any(row["item_id"] == queue[key]["item_id"] and row["slot_id"] in bundle["answer_map"]
                        for row in bundle["queue"]), "blind_assisted_overlap")
        if answer["outcome"] == "shown":
            require(answer.get("truth_grade") is None, "invalid_exposure")
            continue
        require(answer["truth_grade"] == "human_verified"
                and answer["outcome"] in {"exact_text", *CORE.SPECIAL_OUTCOMES}
                and (answer["outcome"] != "exact_text" or LEX.normalize_text(answer["text"])),
                "assisted_answer_invalid")
    return state["items"]


def save_assisted(out: Path, drafts: dict, items: dict) -> None:
    atomic_write(out / VERIFIED, CORE.canonical({
        "schema": VERIFICATION_SCHEMA, "batch": digest(drafts), "items": items,
    }))


def rendered_words(utterances: dict, markdown: str) -> dict:
    # Frozen Coverage v3 emits one Markdown block per remote turn, not per utterance.
    blocks = re.split(r"^## [^\n]+\n", markdown, flags=re.MULTILINE)[1:]
    rendered = {}
    offset = 0
    for key, row in utterances.items():
        turns = row.get("speaker_turns") if row["role"] == "remote" else [row]
        if not turns:
            return {}
        end = offset + len(turns)
        parts = blocks[offset:end]
        if len(parts) == len(turns) and all(LEX.normalize_text(part) == LEX.normalize_text(turn["text"])
                                              for part, turn in zip(parts, turns)):
            rendered[key] = " ".join(part.strip() for part in parts)
        offset = end
    return rendered if offset == len(blocks) else {}


def read_stages(session: dict, workspace: Path, sources: dict) -> dict:
    frozen = session["sources"]
    dialogue = CORE.fingerprint_path(frozen["dialogue"], workspace)
    root = dialogue.parent
    paths = {
        "segments": root / "raw_segments.json",
        "candidates": root / "candidate_utterances.json",
        "mic": root.parent / "raw/mic.json",
        "remote": root.parent / "raw/remote.json",
    }
    data = {}
    for name, path in paths.items():
        if not path.is_file():
            sources[name] = None
            continue
        raw = path.read_bytes()
        sources[name] = hashlib.sha256(raw).hexdigest()
        doc = json.loads(raw)
        if name in ("mic", "remote"):
            data[name] = doc["transcription"]
        else:
            data[name] = index(doc[name], "id")
    for name in ("dialogue", "rich"):
        data[name] = index(CORE.read_json(CORE.fingerprint_path(frozen[name], workspace))["utterances"], "id")
    markdown = CORE.fingerprint_path(frozen["transcript"], workspace).read_text(encoding="utf-8")
    data["rendered"] = rendered_words(data["rich"], markdown)
    return data


def trace(slot: dict, stages: dict) -> dict:
    """Follow explicit lineage only. A wider decode is not a word-level time alignment."""
    identifier = slot["utterance_id"]
    selected = stages["dialogue"].get(identifier)
    rich = stages["rich"].get(identifier)
    require(selected and selected["text"].strip() == slot["hypothesis_text"]
            and all(selected[k] == slot[k] for k in ("role", "start", "end")), "slot_dialogue_mismatch")
    if not rich or any(rich[k] != slot[k] for k in ("role", "start", "end")):
        return {"status": "publication_unlinked"}
    if identifier not in stages["rendered"]:
        return {"status": "markdown_unverified"}
    track = "mic" if slot["role"] == "me" else "remote"
    candidate = stages.get("candidates", {}).get(selected.get("source_candidate_id"))
    if not candidate or selected.get("source_track") != track or candidate["source_track"] != track:
        return {"status": "candidate_unlinked"}
    if (selected.get("quality") or {}).get("text_source_candidate_ids"):
        return {"status": "alternate_text_sources"}
    ids = candidate["source_segments"]
    if not ids or len(set(ids)) != len(ids):
        return {"status": "ambiguous_segments"}
    decoded, segments, windows = [], [], []
    for source_id in ids:
        part = stages.get("segments", {}).get(source_id)
        match = re.fullmatch(rf"raw_{track}_([0-9]+)", source_id)
        if not part or part["source_track"] != track or not match:
            return {"status": "segment_unlinked"}
        i = int(match[1]) - 1
        if not 0 <= i < len(stages.get(track, [])):
            return {"status": "decode_unlinked"}
        original = stages[track][i]
        start, end = (original["offsets"][key] / 1000 for key in ("from", "to"))
        if not start <= part["start"] < part["end"] <= end or (windows and start < windows[-1][0]):
            return {"status": "decode_bounds_conflict"}
        windows.append([start, end])
        decoded.append(original["text"])
        segments.append(part["text"])
    if any(end <= slot["start"] or start >= slot["end"] for start, end in windows):
        return {"status": "interval_disjoint"}
    texts = {
        "primary_asr": " ".join(decoded),
        "segments": " ".join(segments),
        "candidate": candidate["text_raw"],
        "selected": selected["text"],
        "published_json": rich["text"],
        "markdown": stages["rendered"][identifier],
    }
    changes = {f"{a}_to_{b}": LEX.edit_metrics(texts[a], texts[b])
               for a, b in zip(texts, list(texts)[1:])
               if LEX.normalize_text(texts[a]) != LEX.normalize_text(texts[b])}
    overlap = max((a[1] - b[0] for a, b in zip(windows, windows[1:]) if a[1] > b[0]), default=0)
    return {
        "status": "linked", "candidate_id": candidate["id"], "source_segments": ids,
        "decode_windows": windows, "texts": texts, "changes": changes,
        "max_decode_overlap_sec": round(overlap, 3),
        "same_bounds": not overlap and [windows[0][0], windows[-1][1]] == [slot["start"], slot["end"]],
    }


def metrics(reference: str, hypothesis: str, policy: dict) -> dict:
    return {
        **LEX.edit_metrics(reference, hypothesis),
        "domain_terms": LEX.domain_term_metrics(reference, hypothesis, policy["domain_terms"]),
    }


def comparison(reference: str, slot: dict, lineage: dict, policy: dict) -> dict:
    result = {"selected": metrics(reference, slot["hypothesis_text"], policy)}
    if lineage["status"] == "linked":
        result["markdown"] = metrics(reference, lineage["texts"]["markdown"], policy)
        if lineage["same_bounds"]:
            result["primary_asr"] = metrics(reference, lineage["texts"]["primary_asr"], policy)
    return result


def summarize(rows: list[dict], grade: str) -> dict:
    result = {}
    for stage in ("selected", "markdown", "primary_asr"):
        scored = [{"role": row["role"], "metrics": row[grade][stage]}
                  for row in rows if stage in row.get(grade, {})]
        if grade == MODEL:
            # A disagreement is a listening priority, not an ASR word error.
            result[stage] = {
                "compared": len(scored),
                "different": sum(row["metrics"]["word_errors"] > 0 for row in scored),
            }
        else:
            result[stage] = {
                "compared": len(scored), "overall": CORE.metric_totals(scored),
                "by_role": CORE.grouped_metrics(scored, "role"),
            }
    return result


def audit(policy_path: Path, policy: dict, sessions_root: Path, out: Path, replay: bool) -> int:
    bundle = CORE.load_bundle(policy_path, policy, sessions_root, out)
    drafts = load_drafts(out, bundle)
    verified = assisted_state(out, bundle, drafts)
    sources = {
        "batch": CORE.sha256(out / DRAFTS / "manifest.json"),
        "freeze": CORE.sha256(out / CORE.FREEZE),
        "sessions": {},
    }
    stages = {}
    for session in bundle["manifest"]["sessions"]:
        alias = session["alias"]
        sources["sessions"][alias] = {}
        stages[alias] = read_stages(session, bundle["workspace"], sources["sessions"][alias])
    pinned = out / AUDIT / "sources.json"
    if replay or pinned.exists():
        require(pinned.read_bytes() == CORE.canonical(sources), "audit_sources_stale")

    slots = index(bundle["slots"], "item_id")
    primary = index([row for row in bundle["queue"] if row["kind"] == "primary"], "item_id")
    require(primary.keys() == slots.keys(), "primary_items_mismatch")
    rows = []
    for item, slot in slots.items():
        key = primary[item]["slot_id"]
        lineage = trace(slot, stages[slot["session_alias"]])
        row = {
            "slot_id": key, "role": slot["role"], "session_alias": slot["session_alias"],
            "start": slot["start"], "end": slot["end"], "lineage": lineage,
        }
        for grade, answers in (("human_reviewed", bundle["answer_map"]), ("human_verified", verified)):
            if key in answers and answers[key]["outcome"] == "exact_text":
                row[grade] = comparison(answers[key]["text"], slot, lineage, policy)
        if key in drafts:
            draft = drafts[key]
            row["issue"] = draft["issue"]
            if draft["issue"] != "mixed":
                row[MODEL] = comparison(draft["draft_text"], slot, lineage, policy)
        rows.append(row)

    blind, _, _ = CORE.evaluate_payload(policy_path, policy, sessions_root, out)
    expected_hash = answer_hash(bundle["answers"]) if (out / CORE.ANSWERS).exists() else None
    require(blind["provenance"]["answers_sha256"] == expected_hash,
            "blind_answers_changed_during_audit")
    direct = summarize(rows, "human_reviewed")
    require(not blind["metrics"] or direct["selected"]["overall"] == blind["metrics"]["overall"],
            "blind_metric_mismatch")
    summary = {
        "diagnostic_only": True, "blind_decision": blind["decision"],
        "diagnostic_decision": "EVIDENCE_BOUND" if blind["failed_gates"] else "SEE_BLIND_REPORT",
        "blind": blind["summary"], "failed_gates": blind["failed_gates"],
        "repeats": blind["repeat_review"], "primary_items": len(rows),
        "lineage": dict(Counter(row["lineage"]["status"] for row in rows)),
        "exact_decode_bounds": sum(row["lineage"].get("same_bounds", False) for row in rows),
        "overlapping_decodes": sum(bool(row["lineage"].get("max_decode_overlap_sec")) for row in rows),
        "changes": dict(Counter(k for row in rows for k in row["lineage"].get("changes", {}))),
        "draft_slots": len(drafts), "draft_issues": dict(Counter(d["issue"] for d in drafts.values())),
        "verified_slots": sum(a["outcome"] != "shown" for a in verified.values()),
        "human_reviewed": direct,
        "human_verified": summarize(rows, "human_verified"),
        "model_disagreement": summarize(rows, MODEL),
    }
    CORE.assert_public_safe(summary)
    report = CORE.canonical({
        "schema": "murmurmark.lexical_seed_lineage_audit/v1",
        "provenance": {
            "sources": digest(sources), "answers": blind["provenance"]["answers_sha256"],
            "assisted": digest(verified), "audit": CORE.sha256(Path(__file__)),
        },
        "summary": summary, "items": rows,
    })
    path = out / AUDIT / "report.json"
    if replay:
        require(path.read_bytes() == report, "audit_replay_stale")
        print("lexical_audit: replay=byte_exact")
    else:
        if not pinned.exists():
            atomic_write(pinned, CORE.canonical(sources))
        atomic_write(path, report)
        total = direct["selected"]["overall"]
        print(f"lexical_audit: {summary['diagnostic_decision']} (diagnostic only); blind={blind['decision']}")
        print(f"linked: {summary['lineage'].get('linked', 0)}/{len(rows)}; "
              f"matching decode bounds: {summary['exact_decode_bounds']}; "
              f"overlapping decodes: {summary['overlapping_decodes']}")
        print(f"blind exact primary only: {direct['selected']['compared']} intervals, "
              f"{total['reference_words']} words; WER={total['wer']} CER={total['cer']}")
        print(f"drafts: {len(drafts)}; verified separately: {summary['verified_slots']}; "
              f"model vs selected: {summary['model_disagreement']['selected']}")
        print(f"private report: {path}")
    return 0
