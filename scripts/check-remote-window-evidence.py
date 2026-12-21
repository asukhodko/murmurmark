#!/usr/bin/env python3
"""Checks for bounded provisional voice windows, conservation and stale evidence."""
from __future__ import annotations

import copy
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

import numpy as np
import soundfile as sf
import remote_window_evidence as W
from murmurmark_deadline import DEADLINE_ENV, ActionStopped


def main() -> None:
    spec = importlib.util.spec_from_file_location("window_test_backend", W.BACKEND)
    assert spec and spec.loader
    backend = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backend)
    rows = [{"id": f"seed_{speaker}_{index}", "role": "remote", "start": index * 30 + speaker * 10,
             "end": index * 30 + speaker * 10 + 4, "text": "unchanged"}
            for speaker in (1, 2) for index in range(4)]
    mapped = {row["id"]: {"speaker_id": f"remote_speaker_0{row['id'].split('_')[1]}"} for row in rows}
    for uid, start in (("long_one", 140), ("switch", 180), ("late_return", 220), ("silent", 260), ("unknown", 300)):
        rows.append({"id": uid, "role": "remote", "start": start, "end": start + 18, "text": "preserve every word"})
        mapped[uid] = {"speaker_id": None, "reason": "too_long_for_single_speaker_evidence"}
    original = copy.deepcopy((rows, mapped))
    work = W.plan(rows, mapped)
    assert len(work["seeds"]) == 2 and len(work["targets"]) == 5
    assert (rows, mapped) == original
    unsafe = rows + [{"id": "overlap", "role": "remote", "start": 150, "end": 152}]
    assert "long_one" not in {row["id"] for row in W.plan(unsafe, mapped)["targets"]}
    changed = copy.deepcopy(rows)
    changed[-1]["quality"] = {"needs_review": True}
    assert len(W.plan(changed, mapped)["targets"]) == 4
    assert W.interval({"start": float("nan"), "end": 4}) is None
    assert W.interval({"start": False, "end": 4}) is None
    sparse_rows = [row for row in rows if not row["id"].startswith("seed_2_") or row["id"] == "seed_2_0"]
    sparse_work = W.plan(sparse_rows, mapped)
    assert len(sparse_work["seeds"]["remote_speaker_02"]) == 1
    no_seed_rows = copy.deepcopy(sparse_rows)
    next(row for row in no_seed_rows if row["id"] == "seed_2_0")["quality"] = {"needs_review": True}
    no_seed_work = W.plan(no_seed_rows, mapped)
    assert no_seed_work["seeds"]["remote_speaker_02"] == []
    assert W.unanimous([])[0] is None
    assert W.unanimous([{"speaker_id": "one"}, {"speaker_id": None}])[0] is None
    assert W.unanimous([{"speaker_id": "one"}, {"speaker_id": "two"}])[1] == "conflicting_voice_windows"
    reused = [{"id": "v3", "role": "remote", "start": 0, "end": 20, "text": "AB",
               "speaker_turns": [{"start": 0, "end": 10, "text": "A", "speaker_id": "one"},
                                 {"start": 10, "end": 20, "text": "B", "speaker_id": "one"}]}]
    frozen = copy.deepcopy(reused)
    units, labels, parents = W.reused_units(reused)
    assert len(W.plan(units, labels, audit_existing=True)["targets"]) == 2
    observations = {"v3:turn:0": {"windows": [{"speaker_id": "one"}, {"speaker_id": "two"}]}}
    conflicts = W.reused_conflicts(observations, labels, parents)
    assert conflicts["v3"][0]["observed"] == ["one", "two"] and not conflicts["v3"][0]["label_changed"]
    assert not W.reused_conflicts({"v3:turn:0": {"windows": [{"speaker_id": None}]}}, labels, parents)
    assert reused == frozen
    malformed = copy.deepcopy(reused)
    malformed[0]["speaker_turns"][0]["end"] = 0
    assert W.reused_units(malformed)[0] == []
    for size in range(20):
        balanced = W.balanced_order(list(range(size)))
        assert sorted(balanced) == list(range(size))
        if size > 1:
            assert balanced[:2] == [0, size - 1]

    class FixtureBackend:
        status, reason = "ready", None
        calls = 0
        def __init__(self, args):
            pass
        def embed(self, audio, key, start, end):
            FixtureBackend.calls += 1
            if key.startswith("seed:seed_2") or "late_return" in key or ("switch" in key and start >= 189):
                return np.array([0., 1.], dtype=np.float32)
            if "silent" in key:
                raise ValueError("silent_audio")
            if "unknown" in key:
                return np.array([-1., 0.], dtype=np.float32)
            return np.array([1., 0.], dtype=np.float32)

    backend.EmbeddingBackend = FixtureBackend
    with tempfile.TemporaryDirectory(prefix="murmurmark-voice-windows-") as temporary:
        root = Path(temporary).resolve()
        audio, model, dialogue, source = [root / name for name in ("remote.wav", "model", "dialogue.json", "report.json")]
        sf.write(audio, np.zeros(340 * 16000), 16000)
        model.write_bytes(b"fixture")
        dialogue.write_text(json.dumps({"utterances": rows}))
        source.write_text(json.dumps({"source": {"remote_audio": {"path": "remote.wav"}},
                                      "model": {"model": {"sha256": W.file_identity(model)}}}))
        paths = {"audio": audio, "model": model, "dialogue": dialogue, "evidence": source,
                 "backend": W.BACKEND, "implementation": Path(W.__file__).resolve()}
        request = {"schema": W.SCHEMA, "parameters": W.PARAMETERS, "runtime": W.runtime(), **work,
                   "purpose": "extend_unattributed",
                   "inputs": {key: {"path": str(path), "identity": W.file_identity(path)} for key, path in paths.items()}}
        directory = root / "out/window-evidence" / W.digest(request)
        directory.mkdir(parents=True)
        report = W.evaluate(request, directory, backend)
        assert report["status"] == "completed", report
        assignments = report["attributions"]
        assert assignments["long_one"]["speaker_id"] == "remote_speaker_01"
        assert assignments["late_return"]["speaker_id"] == "remote_speaker_02"
        assert assignments["switch"]["speaker_id"] is None
        assert assignments["switch"]["reason"] == "conflicting_voice_windows"
        assert assignments["silent"]["speaker_id"] is None
        assert assignments["unknown"]["speaker_id"] is None
        assert not report["strict_promotion"] and not report["text_modified"]
        assert W.load_report(directory / "report.json", request)
        calls = FixtureBackend.calls
        W.evaluate(request, directory, backend)
        # Failed silent windows may retry; valid embeddings are reused.
        assert FixtureBackend.calls - calls == len(assignments["silent"]["windows"])
        with patch.object(W, "model_path", return_value=model), patch.object(W, "run_bounded", side_effect=AssertionError("no inference")):
            additions, ref = W.resolve(root, root / "out", dialogue, source, rows, mapped, cached_only=True)
            assert additions == assignments
            assert W.reference_current(root, ref)
            model.write_bytes(b"changed")
            assert not W.reference_current(root, ref)
            assert W.load_report(directory / "report.json", request) is None
            assert W.resolve(root, root / "out", dialogue, source, rows, mapped, cached_only=True)[0] == {}
        model.write_bytes(b"fixture")
        report_path = directory / "report.json"
        report_path.write_text("{}")
        assert W.load_report(report_path, request) is None
        with patch.dict(os.environ, {DEADLINE_ENV: "1"}):
            stopped = W.evaluate(request, directory, backend)
        assert stopped["status"] == "partial_budget_exhausted" and not stopped["attributions"]
        assert FixtureBackend.calls == calls + len(assignments["silent"]["windows"])
        # A deadline inside a target cannot be swallowed as a bad embedding or
        # publish an attribution based on its already completed prefix.
        directory2 = root / "interrupted"
        directory2.mkdir()
        original_embed = FixtureBackend.embed
        def stop_inside_window(self, audio, key, start, end):
            if key == "target:long_one:1":
                raise ActionStopped(75)
            return original_embed(self, audio, key, start, end)
        with patch.object(FixtureBackend, "embed", stop_inside_window):
            stopped = W.evaluate(request, directory2, backend)
        assert stopped["status"] == "partial_budget_exhausted" and not stopped["attributions"]
        assert W.load_report(directory2 / "report.json", request)
        # Corrupt cached vectors must not turn into a positive assignment.
        cached = json.loads((directory / "embeddings.json").read_text())
        cached["vectors"]["target:long_one:0"]["vector"] = [0., 1.]
        (directory / "embeddings.json").write_text(json.dumps(cached))
        repaired = W.evaluate(request, directory, backend)
        assert repaired["attributions"]["long_one"]["speaker_id"] == "remote_speaker_01"
        directory3 = root / "impure-rival"
        directory3.mkdir()
        def impure_rival(self, audio, key, start, end):
            if key.startswith("seed:seed_2") and "seed_2_0:" not in key:
                return backend.normalize(np.array([0.95, 0.312], dtype=np.float32))
            return original_embed(self, audio, key, start, end)
        with patch.object(FixtureBackend, "embed", impure_rival):
            guarded = W.evaluate(request, directory3, backend)
        assert not guarded["seed_checks"]["remote_speaker_02"]["accepted"]
        assert guarded["attributions"]["long_one"]["speaker_id"] is None
        assert any(row.get("reason") == "impure_seed_or_rival_voice"
                   for row in guarded["attributions"]["long_one"]["windows"])
        directory4 = root / "sparse-rival"
        directory4.mkdir()
        def sparse_rival(self, audio, key, start, end):
            if key.startswith("seed:seed_2"):
                return backend.normalize(np.array([0.95, 0.312], dtype=np.float32))
            return original_embed(self, audio, key, start, end)
        with patch.object(FixtureBackend, "embed", sparse_rival):
            guarded = W.evaluate({**request, **sparse_work}, directory4, backend)
        assert not guarded["seed_checks"]["remote_speaker_02"]["accepted"]
        assert guarded["attributions"]["long_one"]["speaker_id"] is None
        missing_seed = W.evaluate({**request, **no_seed_work}, directory4, backend)
        assert missing_seed["status"] == "insufficient_homogeneous_seeds"
        assert not missing_seed["attributions"]
        def all_impure(self, audio, key, start, end):
            assert key.startswith("seed:"), "target inference cannot help without any eligible seed cluster"
            return np.array([1., 0.] if "_0:" in key or "_2:" in key else [0., 1.], dtype=np.float32)
        with patch.object(FixtureBackend, "embed", all_impure):
            guarded = W.evaluate(request, root / "all-impure", backend)
        assert guarded["status"] == "insufficient_homogeneous_seeds" and not guarded["attributions"]
        assert guarded["summary"]["homogeneous_seed_speakers"] == 0
        with patch.object(FixtureBackend, "status", "unavailable"):
            missing = W.evaluate(request, directory3, backend)
        assert missing["status"] == "backend_unavailable" and not missing["attributions"]
        with patch.dict(W.PARAMETERS, {"max_windows": 1}):
            bounded = W.evaluate(request, directory3, backend)
        assert bounded["status"] == "partial_window_limit" and not bounded["attributions"]
    print("remote window evidence checks passed")


if __name__ == "__main__":
    main()
