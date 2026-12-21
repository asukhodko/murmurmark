"""Bounded, provisional whole-turn attribution from unanimous short voice windows."""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import importlib.util
import importlib.metadata
import json
import math
from pathlib import Path
import sys
from types import SimpleNamespace

from authoritative_asr_cache import atomic_write_json
from micro_asr_cache import file_identity
from murmurmark_deadline import ActionStopped, check_deadline, run_bounded


SCHEMA = "murmurmark.remote_window_evidence/v1"
BACKEND = Path(__file__).with_name("audit-remote-speaker-diarization.py")
PARAMETERS = {"window_sec": 6.0, "stride_sec": 3.0, "short_window_max_sec": 8.0,
              "min_similarity": 0.82, "min_margin": 0.08, "seeds_per_speaker": 4,
              "min_seeds": 3, "max_windows": 256}


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def runtime() -> dict:
    versions = {}
    for name in ("resemblyzer", "numpy", "torch", "soundfile"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    return {"python": sys.version, "packages": versions}


def balanced_order(rows: list) -> list:
    """Give both early and late speakers a chance within a short compute budget."""
    if len(rows) <= 2:
        return rows
    result = [rows[0], rows[-1]]
    intervals = [(1, len(rows) - 1)]
    while intervals:
        left, right = intervals.pop(0)
        if left < right:
            middle = (left + right) // 2
            result.append(rows[middle])
            intervals.extend(((left, middle), (middle + 1, right)))
    return result


def read_json(path: Path) -> dict:
    value = json.loads(path.read_text())
    if not isinstance(value, dict):
        raise ValueError("expected_object")
    return value


def interval(row: dict) -> tuple[float, float] | None:
    start, end = row.get("start"), row.get("end")
    if (any(not isinstance(value, (int, float)) or isinstance(value, bool)
            or not math.isfinite(value) for value in (start, end)) or not 0 <= start < end):
        return None
    return float(start), float(end)


def plan(utterances: list[dict], mapped: dict, *, audit_existing: bool = False) -> dict:
    remote = [row for row in utterances if row.get("role") == "remote"]
    seeds: dict[str, list[dict]] = defaultdict(list)
    for row in remote:
        speaker = (mapped.get(str(row.get("id") or "")) or {}).get("speaker_id")
        if speaker:
            seeds[speaker] = []
    targets = []
    for row in remote:
        bounds = interval(row)
        uid = str(row.get("id") or "")
        if not bounds or not uid:
            continue
        start, end = bounds
        # The audio window must not include another known remote turn.
        if any(other is not row and (b := interval(other)) is not None
               and min(end, b[1]) > max(start, b[0]) for other in remote):
            continue
        assignment = mapped.get(uid) or {}
        unit = {"id": uid, "start": start, "end": end}
        if (assignment.get("speaker_id") and 1 <= end - start <= (8 if audit_existing else 12)
                and not (row.get("quality") or {}).get("needs_review")):
            seeds[assignment["speaker_id"]].append(unit)
        elif audit_existing and assignment.get("speaker_id") and end - start > 8:
            targets.append(unit)
        elif (not audit_existing and not (row.get("quality") or {}).get("needs_review")
              and not assignment.get("speaker_id")
              and assignment.get("reason") == "too_long_for_single_speaker_evidence"):
            targets.append(unit)
    selected = {}
    for speaker, rows in sorted(seeds.items()):
        rows.sort(key=lambda row: (row["start"], row["id"]))
        count = min(len(rows), PARAMETERS["seeds_per_speaker"])
        selected[speaker] = (rows[:] if count <= 1 else
                             [rows[round(index * (len(rows) - 1) / (count - 1))] for index in range(count)])
    return {"seeds": selected, "targets": sorted(targets, key=lambda row: (row["start"], row["id"]))}


def model_path() -> Path | None:
    spec = importlib.util.find_spec("resemblyzer")
    return Path(spec.origin).with_name("pretrained.pt") if spec and spec.origin else None


def inputs_current(request: dict) -> bool:
    try:
        return all(file_identity(Path(row["path"])) == row["identity"]
                   for row in request["inputs"].values())
    except (OSError, KeyError, TypeError, ValueError):
        return False


def load_report(path: Path, request: dict) -> dict | None:
    try:
        report = read_json(path)
        content = {key: value for key, value in report.items() if key != "content_sha256"}
        if (report.get("schema") == SCHEMA and report.get("request_sha256") == digest(request)
                and report.get("content_sha256") == digest(content) and inputs_current(request)):
            return report
    except (OSError, ValueError):
        pass
    return None


def resolve(session: Path, out_dir: Path, dialogue: Path, source_report: Path,
            utterances: list[dict], mapped: dict, *, cached_only: bool,
            audit_existing: bool = False) -> tuple[dict, dict]:
    """Never change strict evidence, enroll new voices or run inference during finalization."""
    work = plan(utterances, mapped, audit_existing=audit_existing)
    if not work["targets"] or not work["seeds"]:
        return {}, {"status": "not_applicable"}
    try:
        payload = read_json(source_report)
        source = payload["source"]
        audio = (session / source["remote_audio"]["path"]).resolve()
        model = model_path()
        if not audio.is_relative_to(session) or model is None:
            return {}, {"status": "unavailable"}
        if ((payload.get("model") or {}).get("model") or {}).get("sha256") != file_identity(model):
            return {}, {"status": "source_model_mismatch"}
        paths = {"audio": audio, "model": model, "dialogue": dialogue, "evidence": source_report,
                 "backend": BACKEND, "implementation": Path(__file__).resolve()}
        request = {"schema": SCHEMA, "parameters": PARAMETERS, "runtime": runtime(), **work,
                   "purpose": "audit_existing_labels" if audit_existing else "extend_unattributed",
                   "inputs": {key: {"path": str(path), "identity": file_identity(path)}
                              for key, path in paths.items()}}
    except (OSError, ValueError, KeyError, TypeError):
        return {}, {"status": "unavailable"}
    directory = out_dir / "window-evidence" / digest(request)
    report_path = directory / "report.json"
    report = load_report(report_path, request)
    if report is None and not cached_only:
        try:
            atomic_write_json(directory / "request.json", request)
            run_bounded([sys.executable, str(Path(__file__).resolve()), str(directory / "request.json")],
                        max_seconds=30)
        except OSError as error:
            return {}, {"status": "worker_unavailable", "reason": type(error).__name__, "errno": error.errno}
        report = load_report(report_path, request)
    if report is None:
        return {}, {"status": "unavailable" if not cached_only else "not_cached"}
    return report.get("attributions", {}), {
        "status": report["status"], "report": str(report_path.relative_to(session)),
        "sha256": file_identity(report_path), "request_sha256": digest(request),
        "inputs": request["inputs"], "runtime": request["runtime"], "summary": report.get("summary", {}),
    }


def reused_units(utterances: list[dict]) -> tuple[list[dict], dict, dict]:
    """Project valid existing turns to audio units without inventing word times."""
    units, mapped, parents = [], {}, {}
    for row in utterances:
        turns = row.get("speaker_turns")
        parent = interval(row)
        if row.get("role") != "remote" or not parent or not isinstance(turns, list):
            continue
        if (any(not isinstance(turn, dict) or interval(turn) is None for turn in turns)
                or "".join(str(turn.get("text") or "") for turn in turns) != row.get("text")):
            continue
        for index, turn in enumerate(turns):
            bounds = interval(turn)
            if not parent[0] <= bounds[0] < bounds[1] <= parent[1]:
                continue
            uid = f"{row['id']}:turn:{index}"
            speaker = turn.get("speaker_id")
            if speaker == "remote_speaker_unknown":
                speaker = None
            units.append({"id": uid, "role": "remote", "start": bounds[0], "end": bounds[1],
                          "quality": row.get("quality") or {}})
            mapped[uid] = {"speaker_id": speaker}
            parents[uid] = row["id"]
    return units, mapped, parents


def reused_conflicts(assignments: dict, mapped: dict, parents: dict) -> dict:
    conflicts = {}
    for uid, assessment in assignments.items():
        expected = (mapped.get(uid) or {}).get("speaker_id")
        voices = {w.get("speaker_id") for w in assessment.get("windows", []) if w.get("speaker_id")}
        if expected and voices - {expected} and uid in parents:
            conflicts.setdefault(parents[uid], []).append({
                "unit_id": uid, "expected": expected, "observed": sorted(voices),
                "reason": "reused_voice_window_conflict", "windows": assessment.get("windows", []),
                "label_changed": False, "word_alignment_inferred": False})
    return conflicts


def audit_reused(session: Path, out_dir: Path, dialogue: Path, coverage: dict,
                 rich: dict, *, cached_only: bool) -> tuple[dict, dict]:
    source = ((coverage.get("source") or {}).get("v2_artifacts") or {}).get("report") or {}
    try:
        path = (session / source["path"]).resolve()
        if not path.is_relative_to(session) or file_identity(path) != source["sha256"]:
            return {}, {"status": "stale_reused_frame_source"}
    except (OSError, KeyError, ValueError, TypeError):
        return {}, {"status": "reused_frame_source_unavailable"}
    units, mapped, parents = reused_units(rich.get("utterances") or [])
    assignments, evidence = resolve(session, out_dir, dialogue, path, units, mapped,
                                    cached_only=cached_only, audit_existing=True)
    conflicts = reused_conflicts(assignments, mapped, parents)
    return conflicts, {**evidence, "purpose": "audit_reused_v3_labels", "labels_modified": False,
                       "conflicting_utterances": len(conflicts)}


def reference_current(session: Path, evidence: dict) -> bool:
    if not evidence.get("report"):
        return True
    try:
        path = (session / evidence["report"]).resolve()
        return (path.is_relative_to(session) and file_identity(path) == evidence["sha256"]
                and evidence.get("runtime") == runtime() and inputs_current({"inputs": evidence["inputs"]}))
    except (OSError, KeyError, ValueError, TypeError):
        return False


def unanimous(windows: list[dict]) -> tuple[str | None, str]:
    known = {row["speaker_id"] for row in windows if row.get("speaker_id")}
    if len(known) > 1:
        return None, "conflicting_voice_windows"
    if not windows or any(not row.get("speaker_id") for row in windows):
        return None, "incomplete_or_ambiguous_voice_windows"
    return next(iter(known)), "unanimous_voice_windows"


def evaluate(request: dict, directory: Path, backend_module=None) -> dict:
    from murmurmark_resource_policy import apply_resource_policy, resolve_resource_policy, max_threads_from_environment
    resource = apply_resource_policy(resolve_resource_policy(max_compute_threads=max_threads_from_environment()))
    import numpy as np
    import soundfile as sf
    if backend_module is None:
        spec = importlib.util.spec_from_file_location("remote_window_backend", BACKEND)
        assert spec and spec.loader
        backend_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(backend_module)
    args = SimpleNamespace(model_path=Path(request["inputs"]["model"]["path"]),
                           embedding_fixture=None, **PARAMETERS)
    report = {"schema": SCHEMA, "request_sha256": digest(request), "status": "running",
              "attributions": {}, "seed_checks": {}, "summary": {}, "resource_policy": resource,
              "phase": "validating_inputs",
              "strict_promotion": False, "text_modified": False}

    def save(status: str) -> None:
        report["status"] = status
        report["summary"] = {"targets": len(request["targets"]),
                             "examined": len(report["attributions"]),
                             "homogeneous_seed_speakers": sum(bool(s.get("accepted"))
                                                               for s in report["seed_checks"].values()),
                             "phase": report["phase"],
                             "attributed": sum(bool(row.get("speaker_id"))
                                               for row in report["attributions"].values())}
        report.pop("content_sha256", None)
        report["content_sha256"] = digest(report)
        atomic_write_json(directory / "report.json", report)

    save("partial")
    try:
        check_deadline()
        if not inputs_current(request) or request.get("runtime") != runtime() or request.get("parameters") != PARAMETERS:
            save("stale_inputs")
            return report
        report["phase"] = "loading_model"
        save("partial")
        backend = backend_module.EmbeddingBackend(args)
        if backend.status != "ready":
            report["reason"] = backend.reason
            save("backend_unavailable")
            return report
        embeddings_path = directory / "embeddings.json"
        try:
            stored = read_json(embeddings_path)
            vectors = stored["vectors"] if stored.get("request_sha256") == digest(request) else {}
        except (OSError, ValueError, KeyError):
            vectors = {}
        report["phase"] = "checking_seeds"
        save("partial")
        with sf.SoundFile(request["inputs"]["audio"]["path"]) as audio:
            def embed(key: str, start: float, end: float):
                check_deadline()
                if end > len(audio) / audio.samplerate:
                    raise ValueError("audio_interval_truncated")
                cached = vectors.get(key)
                if isinstance(cached, dict) and cached.get("sha256") == digest(cached.get("vector")):
                    return backend_module.normalize(np.asarray(cached["vector"], dtype=np.float32))
                value = backend.embed(audio, key, start, end)
                vectors[key] = {"vector": value.tolist(), "sha256": digest(value.tolist())}
                atomic_write_json(embeddings_path, {"request_sha256": digest(request), "vectors": vectors})
                return value

            centroids, rivals, eligible = {}, {}, set()
            for speaker, units in request["seeds"].items():
                values, errors, complete_units = [], [], 0
                for unit in units:
                    try:
                        unit_values = []
                        for index, (start, end) in enumerate(backend_module.analysis_windows(unit["start"], unit["end"], args)):
                            unit_values.append(embed(f"seed:{unit['id']}:{index}", start, end))
                        values.extend(unit_values)
                        complete_units += 1
                    except ActionStopped:
                        raise
                    except (ValueError, RuntimeError) as error:
                        errors.append({"id": unit["id"], "reason": str(error)})
                if values:
                    matrix = np.stack(values)
                    purity = float(np.min(matrix @ matrix.T))
                    centroids[speaker] = backend_module.normalize(matrix.mean(axis=0))
                    rivals[speaker] = matrix
                    if complete_units >= PARAMETERS["min_seeds"] and purity >= PARAMETERS["min_similarity"]:
                        eligible.add(speaker)
                    report["seed_checks"][speaker] = {"min_pair_similarity": round(purity, 6),
                                                       "accepted": speaker in eligible,
                                                       "complete_units": complete_units, "errors": errors}
                else:
                    report["seed_checks"][speaker] = {"accepted": False, "errors": errors}
            # Missing a competitor must not make the remaining voice easier to accept.
            if len(centroids) != len(request["seeds"]) or not eligible:
                save("insufficient_homogeneous_seeds")
                return report
            used = 0
            report["phase"] = "checking_targets"
            for unit in balanced_order(request["targets"]):
                windows = backend_module.analysis_windows(unit["start"], unit["end"], args)
                if used + len(windows) > PARAMETERS["max_windows"]:
                    save("partial_window_limit")
                    return report
                rows = []
                for index, (start, end) in enumerate(windows):
                    used += 1
                    try:
                        value = embed(f"target:{unit['id']}:{index}", start, end)
                        result = backend_module.classify(value, centroids, PARAMETERS["min_similarity"], PARAMETERS["min_margin"])
                        speaker = result["speaker_id"]
                        if speaker is not None:
                            # Impure clusters still act as competitors through every
                            # seed voice; dropping them would inflate the margin.
                            competing = max((float(np.max(matrix @ value)) for other, matrix in rivals.items()
                                             if other != speaker), default=-1.0)
                            result["rival_similarity"] = round(competing, 6)
                            if speaker not in eligible or float(value @ centroids[speaker]) - competing < PARAMETERS["min_margin"]:
                                result.update(speaker_id=None, reason="impure_seed_or_rival_voice")
                    except ActionStopped:
                        raise
                    except (ValueError, RuntimeError) as error:
                        result = {"speaker_id": None, "reason": type(error).__name__}
                    rows.append({"start": start, "end": end, **result})
                speaker, reason = unanimous(rows)
                report["attributions"][unit["id"]] = {
                    "speaker_id": speaker, "speaker_label": speaker or "remote_speaker_unknown",
                    "reason": reason, "tier": "provisional_window_consensus", "windows": rows,
                    "cluster": None, "word_alignment_inferred": False,
                }
                save("partial")
        if not inputs_current(request):
            report["attributions"] = {}
            save("stale_inputs")
        else:
            save("completed")
    except ActionStopped:
        save("partial_budget_exhausted")
    except KeyboardInterrupt:
        save("partial_interrupted")
    except (OSError, ValueError, RuntimeError, ImportError, KeyError, TypeError) as error:
        report["reason"] = type(error).__name__
        save("unavailable")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", type=Path)
    arguments = parser.parse_args()
    evaluate(read_json(arguments.request), arguments.request.parent)
