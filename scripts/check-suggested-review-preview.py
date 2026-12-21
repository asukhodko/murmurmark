#!/usr/bin/env python3
"""Prepared review application is current, bounded, atomic and honestly accounted."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

import review_audio_evidence as evidence


ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


A = load("apply-review-workspace-decisions")
O = load("evaluate-outcome")
Q = load("report-session-quality")


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value) + "\n")


def main():
    with tempfile.TemporaryDirectory(prefix="murmurmark-prepared-review-") as directory:
        session = Path(directory) / "session"
        plan = session / "derived/readiness/review-plan"
        write(session / "session.json", {"session_id": "fixture"})
        target = {"id": "me", "role": "me", "source_track": "mic", "text": "independent local reply",
                  "start": 10, "end": 12}
        row = {"session_id": "fixture", "session": str(session), "input_profile": "current",
               "source": "audio_review", "source_audit_id": "arp_fixture", "label": "uncertain",
               "review_lane": "classify_audio", "interval": {"start": 10, "end": 12, "duration_sec": 2},
               "text": [target], "utterance_ids": ["me"], "me_utterance_ids": ["me"],
               "allowed_decisions": ["keep_me", "needs_review"], "decision": "todo", "status": "todo"}
        dialogue = evidence.dialogue_path(row)
        write(dialogue, {"utterances": [target]})
        clip = session / "clip.wav"
        clip.write_bytes(b"synthetic audio fixture")
        policy = session / "judge-policy.json"
        write(policy, {"version": 1})
        candidate = {"schema": "murmurmark.faster_whisper_judge/v1", "id": "fwj_fixture",
                     "session_id": "fixture", "profile": "current", "utterances": [target],
                     "interval": row["interval"], "utterance_ids": ["me"],
                     "sources": ["mic_clean", "remote"],
                     "clips": {"mic_clean": str(clip), "remote": str(clip)},
                     "classification_scope": {"mic_clean": "word_bounded", "remote": "word_bounded"},
                     "classification": {"label": "confirm_me", "confidence": 0.95}}
        evidence.seal_evidence(candidate, policy)
        manifest, answers = plan / "lane.json", plan / "answers.txt"
        write(manifest, {"items": [{"source_audit_id": "arp_fixture", "review_row_key": A.review_row_key(row),
                                   "suggested_decision": "keep_me", "stronger_audio_judge": {"matches": [candidate]},
                                   "suggestion_receipt": evidence.suggestion_receipt([row], [candidate], "keep_me")} ]})
        answers.write_text("k\n")
        template, output = plan / "review_decisions.template.jsonl", plan / "review_decisions.jsonl"
        write(template, row)
        workspace, report = plan / "review_workspace.json", plan / "review_workspace_apply_report.json"
        write(workspace, {"lanes": [{"lane": "classify_audio", "status": "ok", "manifest": str(manifest),
                                     "suggested_answer_sheet": str(answers)}]})
        command = [sys.executable, str(ROOT / "scripts/apply-review-workspace-decisions.py"),
                   "--workspace", str(workspace), "--template", str(template), "--out", str(output),
                   "--report", str(report), "--answers-source", "suggested", "--allow-partial", "--quiet"]

        def run(*flags, expected=0):
            result = subprocess.run(command + list(flags), cwd=ROOT, capture_output=True, text=True, timeout=15)
            assert result.returncode == expected, (result.returncode, result.stderr, result.stdout)
            return result

        run("--require-preview", expected=2)
        run("--dry-run")
        preview = json.loads(report.read_text())
        assert preview["decisions_written"] is False and not output.exists()
        assert preview["summary"]["applied_count"] == 0
        assert preview["summary"]["processed_count"] == 1
        assert preview["summary"]["projected_newly_closed_rows"] == 1
        assert preview["summary"]["written_newly_closed_rows"] == 0
        partial_report = {"answers_source": "suggested", "dry_run": True, "suggested_closure": {
            "before": {"manual_rows": 10, "manual_seconds": 30},
            "remaining_manual_queue": {"rows": 9, "seconds": 28},
            "closed_by_suggestions": {"rows": 1, "seconds": 2}}}
        with patch.object(O, "suggested_review_report", return_value=partial_report):
            pending = O.suggested_review_metrics(session)
        assert pending["suggested_closure_manual_remaining_rows"] == 10
        assert pending["suggested_closure_manual_remaining_seconds"] == 30
        unresolved = {**row, "decision": "needs_review", "review_source": "workspace_suggested_answer_sheet"}
        closure = A.suggested_closure_summary([row], [unresolved], "suggested")
        assert closure["closed_by_suggestions"]["rows"] == 0
        assert closure["remaining_manual_queue"]["rows"] == 1
        skipped = {**row, "decision": "skip", "review_source": "workspace_suggested_answer_sheet"}
        assert A.is_resolved(skipped), "preserve the explicit-skip contract of queue_snapshot"
        pending = Q.suggested_closure_metrics(partial_report)
        assert pending["suggested_closure_manual_remaining_rows"] == 10
        assert pending["suggested_closure_manual_remaining_seconds"] == 30
        snapshot = {"unresolved_rows": 3, "interval_sum_seconds": None}
        with patch.object(O, "suggested_review_report", return_value=partial_report), \
                patch.object(evidence, "read_queue_snapshot", return_value=snapshot):
            pending = O.suggested_review_metrics(session)
            merged = O.merged_metrics({"metrics": {"suggested_closure_manual_remaining_seconds": 99}}, session)
        assert pending["suggested_closure_manual_remaining_rows"] == 3
        assert pending["suggested_closure_manual_remaining_seconds"] is None
        assert merged["suggested_closure_manual_remaining_seconds"] is None
        pending = Q.suggested_closure_metrics(partial_report, {"remaining": 0, "remaining_seconds": 0}, snapshot)
        assert pending["suggested_closure_manual_remaining_rows"] == 3
        assert pending["suggested_closure_manual_remaining_seconds"] is None

        for path, mutation in ((answers, b".\n"), (manifest, b"{}\n"), (template, b"{}\n"),
                               (dialogue, b"{}\n"), (clip, b"changed audio"), (policy, b"{}\n")):
            original, original_report = path.read_bytes(), report.read_bytes()
            path.write_bytes(mutation)
            run("--require-preview", expected=2)
            assert not output.exists() and report.read_bytes() == original_report
            path.write_bytes(original)
        original_answers, original_report = answers.read_bytes(), report.read_bytes()
        apply_lane = A.apply_lane

        def change_during_validation(*args):
            result = apply_lane(*args)
            answers.write_text(".\n")
            return result

        with patch.object(A, "apply_lane", side_effect=change_during_validation), \
                patch.object(sys, "argv", ["apply", *command[2:], "--require-preview"]):
            assert A.main() == 2
        assert not output.exists() and report.read_bytes() == original_report
        answers.write_bytes(original_answers)
        write(output, {**row, "decision": "needs_review", "review_source": "manual"})
        before = output.read_bytes()
        run("--require-preview", expected=2)
        assert output.read_bytes() == before, "never replace a concurrent human decision"
        output.unlink()
        run("--require-preview")
        applied = json.loads(report.read_text())
        assert applied["decisions_written"] is True
        assert applied["summary"]["written_newly_closed_rows"] == 1
        assert applied["applied_preview_sha256"] == preview["preview_binding"]["sha256"]
        assert evidence.effective_decision(json.loads(output.read_text())) == "keep_me"
        before = output.read_bytes()
        run("--require-preview", expected=2)
        assert output.read_bytes() == before, "applying the same preview again must not duplicate writes"
        with patch.object(Path, "replace", side_effect=KeyboardInterrupt):
            try:
                A.write_jsonl(output, [])
                raise AssertionError("expected interruption")
            except KeyboardInterrupt:
                pass
        assert output.read_bytes() == before and not list(plan.glob(".*.tmp"))

        # The real CLI prepared path must not call a workspace builder or a model helper.
        binary = Path(os.environ.get("MURMURMARK_BIN", str(ROOT / ".build/debug/murmurmark")))
        if binary.exists():
            output.unlink()
            run("--dry-run")
            runner, calls = session / "python-runner", session / "calls.jsonl"
            runner.write_text(f"#!{sys.executable}\nimport json, subprocess, sys\nfrom pathlib import Path\n"
                              f"with open({str(calls)!r}, 'a') as stream: stream.write(json.dumps(sys.argv[1:])+'\\n')\n"
                              "name=Path(sys.argv[1]).name\n"
                              "allowed={'apply-review-workspace-decisions.py','report-review-decisions-progress.py',"
                              "'report-session-quality.py','evaluate-outcome.py'}\n"
                              "if name not in allowed: raise SystemExit('unexpected helper: '+name)\n"
                              f"raise SystemExit(subprocess.call([{sys.executable!r}, *sys.argv[1:]]) "
                              "if name == 'apply-review-workspace-decisions.py' else 0)\n")
            runner.chmod(0o755)
            result = subprocess.run([str(binary), "review", "suggested", "apply", str(session),
                                     "--prepared-only", "--no-materialize"], cwd=ROOT, capture_output=True,
                                    text=True, timeout=20, env={**os.environ, "MURMURMARK_PYTHON": str(runner)})
            assert result.returncode == 0, result.stderr
            invocations = [json.loads(line) for line in calls.read_text().splitlines()]
            assert "--require-preview" in invocations[0]
            assert json.loads(report.read_text())["decisions_written"] is True

        # A preview's effect is neither its full queue nor an estimate of human work.
        metrics = {"suggested_closure_auto_rows": 1, "suggested_closure_auto_seconds": 2.0,
                   "suggested_closure_manual_remaining_rows": 10, "suggested_closure_manual_remaining_seconds": 30.0}
        with patch.object(O, "merged_metrics", return_value=metrics), \
                patch.object(O, "suggested_review_report", return_value={"dry_run": True}):
            lane = O.build_review_plan(session, {}, "review_first")["lanes"][0]
        assert lane["estimated_seconds"] == lane["auto_close_seconds"] == 2
        assert lane["projected_remaining_rows"] == 9 and lane["projected_remaining_seconds"] == 28
        assert lane["current_queue_seconds"] == 30
        assert lane["is_manual_work_estimate"] is False and lane["decisions_applied"] is False

    print("suggested review preview checks passed")


if __name__ == "__main__":
    main()
