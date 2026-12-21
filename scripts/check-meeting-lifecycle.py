#!/usr/bin/env python3
"""Exercise the one-command meeting supervisor without audio or ASR."""

from __future__ import annotations

import fcntl
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SUPERVISOR = ROOT / "scripts" / "run-meeting-lifecycle.py"
SWIFT_CLI = ROOT / "Sources" / "MurmurMarkCLI" / "MurmurMarkCLI.swift"


FAKE_CLI = r'''#!/usr/bin/env python3
import json
import os
import signal
import sys
import time
from pathlib import Path


def write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def session_from(args):
    for value in reversed(args):
        candidate = Path(value)
        if (candidate / "session.json").is_file():
            return candidate.resolve()
    raise SystemExit("session argument missing")


def artifacts(session, ready, auto_rows, blocked=False):
    transcript = session / "derived/transcript-simple/whisper-cpp/resolved/transcript.fixture.md"
    dialogue = session / "derived/transcript-simple/whisper-cpp/resolved/clean_dialogue.fixture.json"
    notes = session / "derived/synthesis-simple/extractive/notes.fixture.md"
    verdict = session / "derived/synthesis-simple/extractive/quality_verdict.fixture.md"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    notes.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text("# Transcript\n", encoding="utf-8")
    notes.write_text("# Notes\n", encoding="utf-8")
    verdict.write_text("# Verdict\n", encoding="utf-8")
    write(dialogue, {
        "schema": "murmurmark.clean_dialogue/v1",
        "session": str(session),
        "utterances": [] if ready else [
            {
                "id": "utt_fixture_1",
                "role": "me",
                "start": 0.25,
                "end": 1.25,
                "text": "fixture text must not enter lifecycle events",
                "quality": {"needs_review": True, "decision_reason": "fixture_review"},
            },
            {
                "id": "utt_fixture_2",
                "role": "me",
                "start": 1.25,
                "end": 2.0,
                "text": "second private fixture",
                "quality": {"needs_review": True, "decision_reason": "fixture_review"},
            },
        ],
    })
    metrics = {
        "review_scope_remaining_rows": 0 if ready else 2,
        "transcript_review_burden_sec": 0.0 if ready else 4.5,
        "suggested_closure_auto_rows": auto_rows,
        "suggested_closure_actionable_rows": auto_rows,
        "needs_review_count": 0 if ready else 2,
    }
    readiness = {
        "schema": "murmurmark.session_readiness/v1",
        "generated_at": str(time.time_ns()),
        "use_gate": "ready_for_notes" if ready else ("do_not_use_without_manual_review" if blocked else "review_first"),
        "selected_profile": "fixture",
        "verdict": "good" if ready else "usable_with_review",
        "review_blockers": [] if ready else ["fixture_review"],
        "export_blockers": [] if ready else ["fixture_review"],
        "metrics": metrics,
        "recommended_next": "touch SHOULD_NOT_RUN",
    }
    outcome = {
        "schema": "murmurmark.outcome/v1",
        "generated_at": str(time.time_ns()),
        "outcome": "ready_for_notes" if ready else ("blocked" if blocked else "review_first"),
        "selected_profile": "fixture",
        "verdict": "good" if ready else "usable_with_review",
        "export_status": "not_exported" if ready else "blocked_until_review",
        "summary": {"can_export": ready, "can_read_notes": True},
        "metrics": metrics,
        "outputs": {
            "transcript": {"path": str(transcript.relative_to(session)), "exists": True},
            "clean_dialogue": {"path": str(dialogue.relative_to(session)), "exists": True},
            "notes": {"path": str(notes.relative_to(session)), "exists": True},
            "quality_verdict": {"path": str(verdict.relative_to(session)), "exists": True},
        },
    }
    write(session / "derived/readiness/session_readiness.json", readiness)
    write(session / "derived/outcome/outcome.json", outcome)
    review_root = session / "derived/readiness/review-plan"
    review_root.mkdir(parents=True, exist_ok=True)
    pending = [] if ready else [
        {
            "schema": "murmurmark.review_decision/v1",
            "decision": "todo",
            "status": "todo",
            "source_audit_id": f"fixture_{index}",
            "review_lane": "check_transcript_text",
            "interval": {"start": float(index), "end": float(index) + 1.0},
            "allowed_decisions": ["keep_me", "needs_review"],
            "utterance_ids": [f"utt_fixture_{index}"],
            "suggested_decision_reason": "fixture_review",
        }
        for index in (1, 2)
    ]
    (review_root / "review_decisions.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in pending),
        encoding="utf-8",
    )
    (review_root / "review_decisions.template.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in pending),
        encoding="utf-8",
    )
    write(review_root / "review_decisions_progress.json", {
        "schema": "murmurmark.review_decisions_progress/v1",
        "summary": {
            "total": 0 if ready else 2,
            "reviewed": 0,
            "remaining": 0 if ready else 2,
            "remaining_seconds": 0.0 if ready else 2.0,
            "invalid_rows": 0,
            "ready_for_batch_apply": ready,
        },
    })


args = sys.argv[1:]
command = args[0]
session = session_from(args)
scenario = os.environ.get("FAKE_MEETING_SCENARIO", "review")
with (session / "fake-cli.log").open("a", encoding="utf-8") as handle:
    handle.write(" ".join(args) + "\n")

state = json.loads((session / "derived/meeting-lifecycle/state.json").read_text())
current_action = state["current_action"]
if current_action == os.environ.get("FAKE_MEETING_SLOW_ACTION"):
    (session / "fake-slow-pid").write_text(str(os.getpid()))
    signal.signal(signal.SIGINT, lambda *_: sys.exit(130))
    time.sleep(30)
if command in {"enrich", "report", "review", "finish"}:
    signal.signal(signal.SIGINT, lambda *_: sys.exit(130))
# Mandatory speaker attribution and finalization also call report.
if current_action in (state.get("optional_budget") or {}).get("scope", []):
    time.sleep(float(os.environ.get("FAKE_MEETING_OPTIONAL_DELAY", "0")))

if command == "inspect":
    raise SystemExit(0)
if command == "process":
    if scenario == "process_failed":
        raise SystemExit(9)
    if os.environ.get("FAKE_MEETING_SLEEP_PROCESS") == "1":
        signal_count = os.environ.get("FAKE_MEETING_SIGNAL_COUNT_FILE")
        signal_ready = os.environ.get("FAKE_MEETING_SIGNAL_READY_FILE")

        def handle_interrupt(signum, _frame):
            if signal_count:
                with Path(signal_count).open("a", encoding="utf-8") as handle:
                    handle.write(f"{signum}\n")
            raise SystemExit(128 + signum)

        signal.signal(signal.SIGINT, handle_interrupt)
        signal.signal(signal.SIGTERM, handle_interrupt)
        if signal_ready:
            Path(signal_ready).write_text("ready\n", encoding="utf-8")
        time.sleep(30)
    if scenario == "stale_process":
        raise SystemExit(0)
    if scenario == "checkpoint_reuse":
        runs = session / "derived/pipeline-run/authoritative_handoff_runs.jsonl"
        runs.parent.mkdir(parents=True, exist_ok=True)
        with runs.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"mode": "checkpoint_reuse", "at": time.time_ns()}) + "\n")
        raise SystemExit(0)
    artifacts(session, ready=False, auto_rows=0, blocked=scenario == "blocked")
    write(
        session / "derived/pipeline-run/pipeline_run_report.json",
        {
            "schema": "murmurmark.session_pipeline_run/v1",
            "session": str(session),
            "status": "passed",
            "phase": "authoritative_handoff",
            "performance": {"deferred_stages_pending": ["fixture_enrich"]},
        },
    )
    raise SystemExit(0)
if command == "enrich":
    write(
        session / "fake-enrich-env.json",
        {
            "bounded": os.environ.get("MURMURMARK_DEFERRED_BOUNDED"),
            "budget_sec": os.environ.get("MURMURMARK_DEFERRED_BUDGET_SEC"),
        },
    )
    if scenario == "enrich_failed":
        raise SystemExit(7)
    if scenario == "enrich_slow":
        state_path = session / "derived/pipeline-run/pipeline_run_state.json"
        deferred_report_path = session / "derived/pipeline-run/deferred_enrichment_report.json"
        handoff_path = session / "derived/pipeline-run/authoritative_handoff.json"
        state = {
            "schema": "murmurmark.pipeline_run_state/v1",
            "status": "running",
            "phase": "deferred_enrichment",
            "message": "pipeline_started",
        }
        write(state_path, state)
        write(deferred_report_path, {
            "schema": "murmurmark.session_pipeline_run/v1",
            "status": "running",
            "phase": "deferred",
            "session": str(session),
        })
        write(handoff_path, {
            "deferred_enrichment": {
                "status": "running",
                "report": "derived/pipeline-run/deferred_enrichment_report.json",
            },
        })

        def interrupt_enrich(signum, _frame):
            state["status"] = "interrupted"
            state["message"] = "pipeline_finished"
            write(state_path, state)
            write(deferred_report_path, {
                "schema": "murmurmark.session_pipeline_run/v1",
                "status": "interrupted",
                "phase": "deferred",
                "session": str(session),
            })
            write(handoff_path, {
                "deferred_enrichment": {
                    "status": "interrupted",
                    "report": "derived/pipeline-run/deferred_enrichment_report.json",
                },
            })
            raise SystemExit(128 + signum)

        signal.signal(signal.SIGINT, interrupt_enrich)
        time.sleep(30)
    if scenario == "mutate_raw":
        with (session / "audio/mic/000001.caf").open("ab") as handle:
            handle.write(b"changed")
    report_path = session / "derived/pipeline-run/pipeline_run_report.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report["phase"] = "full"
    report["performance"]["deferred_stages_pending"] = []
    write(report_path, report)
    write(
        session / "derived/pipeline-run/deferred_enrichment_report.json",
        {
            "schema": "murmurmark.session_pipeline_run/v1",
            "status": "passed",
            "phase": "deferred",
            "session": str(session),
        },
    )
    write(
        session / "derived/pipeline-run/authoritative_handoff.json",
        {"deferred_enrichment": {"status": "completed"}},
    )
    raise SystemExit(0)
if command in {"outcome", "report"}:
    write(session / f"fake-{current_action}-env.json", {
        "speaker_refresh_mode": os.environ.get("MURMURMARK_SPEAKER_REFRESH_MODE"),
    })
    if scenario == "stale_refresh":
        raise SystemExit(0)
    applied = (session / "fixture-applied").exists()
    auto_rows = 1 if scenario in {"ready", "stale_finish", "archived_finish"} and not applied else 0
    artifacts(session, ready=applied, auto_rows=auto_rows, blocked=scenario == "blocked")
    raise SystemExit(0)
if command == "review":
    write(
        session / "fake-review-env.json",
        {"targeted_judge_compute": os.environ.get("MURMURMARK_TARGETED_JUDGE_COMPUTE")},
    )
if command == "review" and "preview" in args:
    auto_rows = 1 if scenario in {"ready", "stale_finish", "archived_finish"} else 0
    # Preview is fresher than readiness; the lifecycle must use its closure directly.
    artifacts(session, ready=False, auto_rows=0, blocked=scenario == "blocked")
    write(
        session / "derived/readiness/review-plan/review_workspace_apply_report.json",
        {
            "schema": "murmurmark.review_workspace_apply_report/v1",
            "generated_at": str(time.time_ns()),
            "dry_run": True,
            "answers_source": "suggested",
            "suggested_closure": {"closed_by_suggestions": {"rows": auto_rows}},
        },
    )
    raise SystemExit(0)
if command == "review" and "apply" in args:
    (session / "fixture-applied").write_text("yes\n", encoding="utf-8")
    artifacts(session, ready=True, auto_rows=0)
    decisions = session / "derived/readiness/review-plan/review_decisions.jsonl"
    decisions.write_text(
        json.dumps({
            "schema": "murmurmark.review_decision/v1",
            "source_audit_id": "fixture_1",
            "status": "reviewed",
            "decision": "keep_me",
        }) + "\n",
        encoding="utf-8",
    )
    write(
        session / "derived/readiness/review-plan/review_workspace_apply_report.json",
        {
            "schema": "murmurmark.review_workspace_apply_report/v1",
            "generated_at": str(time.time_ns()),
            "dry_run": False,
            "answers_source": "suggested",
            # A fixed-point apply persists its final no-more-work iteration here.
            "suggested_closure": {"closed_by_suggestions": {"rows": 0}},
        },
    )
    raise SystemExit(0)
if command == "finish":
    manifest = Path.cwd() / "exports/private" / session.name / "export_manifest.json"
    if scenario == "stale_finish":
        blocked = Path.cwd() / "exports/private" / f"{session.name}.export_blocked.json"
        write(blocked, {"schema": "murmurmark.export_manifest/v1", "status": "blocked"})
        raise SystemExit(0)
    session_payload = json.loads((session / "session.json").read_text(encoding="utf-8"))
    outcome = json.loads((session / "derived/outcome/outcome.json").read_text(encoding="utf-8"))
    write(manifest, {
        "schema": "murmurmark.export_manifest/v1",
        "status": "exported",
        "session_id": session_payload.get("session_id", session.name),
        "session": str(session),
        "selected_profile": outcome.get("selected_profile"),
        "blockers": [],
        "created_at": str(time.time()),
    })
    if scenario == "archived_finish":
        raw_audio = []
        for source in ("mic", "remote"):
            for entry in session_payload.get("files", {}).get(source, []):
                path = session / entry["path"]
                raw_audio.append({
                    "path": entry["path"],
                    "bytes": path.stat().st_size,
                    "source": source,
                })
                path.unlink()
        write(session / "derived/retention/derived_compaction.json", {
            "schema": "murmurmark.derived_compaction/v1",
            "mode": "transcript_only",
            "status": "applied",
            "raw_audio": raw_audio,
            "application": {
                "deleted_files": len(raw_audio),
                "deleted_bytes": sum(item["bytes"] for item in raw_audio),
                "deleted_raw_files": len(raw_audio),
                "deleted_raw_bytes": sum(item["bytes"] for item in raw_audio),
            },
            "verification": {
                "passed": True,
                "raw_deleted": True,
                "retained_outputs_preserved": True,
                "remaining_media_files": 0,
            },
        })
    raise SystemExit(0)
raise SystemExit(0)
'''


FAKE_REPORT_RUNTIME = r'''
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

path = Path(os.environ["FAKE_REPORT_PIDS"])
ready = path.with_suffix(".ready")
child_code = "import signal,time,sys; from pathlib import Path; signal.signal(signal.SIGINT, signal.SIG_IGN); Path(sys.argv[1]).touch(); time.sleep(30)"
child = subprocess.Popen([sys.executable, "-c", child_code, str(ready)], start_new_session=True)
while not ready.exists():
    time.sleep(.01)
path.write_text(json.dumps([os.getpid(), child.pid]))
signal.signal(signal.SIGINT, lambda *_: sys.exit(130))
time.sleep(30)
'''


def write_session(root: Path, name: str, partial: bool = False, warning: bool = False) -> Path:
    session = root / "sessions" / name
    mic = session / "audio/mic/000001.caf"
    remote = session / "audio/remote/000001.caf"
    mic.parent.mkdir(parents=True)
    remote.parent.mkdir(parents=True)
    mic.write_bytes(b"mic-fixture" * 32)
    remote.write_bytes(b"remote-fixture" * 32)
    health = {
        "actual_duration_sec": 2.0,
        "explicit_stop": not partial,
        "partial": partial,
        "summary": "partial" if partial else ("warning" if warning else "ok"),
        "warnings": ["fixture capture warning"] if warning else [],
        "tracks": {
            "mic": {"frames": 96000, "duration_sec": 2.0},
            "remote": {"frames": 96000, "duration_sec": 2.0},
        },
    }
    manifest = {
        "schema": "murmurmark.session/v1",
        "status": "partial" if partial else ("completed_with_warnings" if warning else "completed"),
        "health": health,
        "files": {
            "mic": [{"path": "audio/mic/000001.caf"}],
            "remote": [{"path": "audio/remote/000001.caf"}],
        },
    }
    (session / "session.json").write_text(json.dumps(manifest), encoding="utf-8")
    return session


def run_supervisor(
    root: Path,
    session: Path,
    fake: Path,
    scenario: str,
    *extra: str,
    env_extra: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["FAKE_MEETING_SCENARIO"] = scenario
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [
            sys.executable,
            str(SUPERVISOR),
            str(session),
            "--murmurmark-bin",
            str(fake),
            # Two-second fixture recordings still need a realistic follow-up
            # budget; dedicated budget tests override this below.
            "--post-stop-budget-ratio", "100",
            *extra,
        ],
        cwd=root,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def report(session: Path) -> dict:
    path = session / "derived/meeting-lifecycle/report.json"
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def seed_processed_artifacts(session: Path, *, deferred_complete: bool = False) -> None:
    transcript = session / "derived/transcript-simple/whisper-cpp/resolved/transcript.fixture.md"
    dialogue = session / "derived/transcript-simple/whisper-cpp/resolved/clean_dialogue.fixture.json"
    notes = session / "derived/synthesis-simple/extractive/notes.fixture.md"
    verdict = session / "derived/synthesis-simple/extractive/quality_verdict.fixture.md"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    notes.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text("# Transcript\n", encoding="utf-8")
    notes.write_text("# Notes\n", encoding="utf-8")
    verdict.write_text("# Verdict\n", encoding="utf-8")
    write_json(
        dialogue,
        {
            "schema": "murmurmark.clean_dialogue/v1",
            "session": str(session),
            "utterances": [
                {
                    "id": "utt_fixture_1",
                    "role": "me",
                    "start": 0.25,
                    "end": 1.25,
                    "quality": {"needs_review": True, "decision_reason": "fixture_review"},
                },
                {
                    "id": "utt_fixture_2",
                    "role": "me",
                    "start": 1.25,
                    "end": 2.0,
                    "quality": {"needs_review": True, "decision_reason": "fixture_review"},
                },
            ],
        },
    )
    metrics = {
        "review_scope_remaining_rows": 2,
        "transcript_review_burden_sec": 4.5,
        "suggested_closure_auto_rows": 0,
        "needs_review_count": 2,
    }
    write_json(
        session / "derived/readiness/session_readiness.json",
        {
            "schema": "murmurmark.session_readiness/v1",
            "generated_at": "seed",
            "use_gate": "review_first",
            "selected_profile": "fixture",
            "verdict": "usable_with_review",
            "review_blockers": ["fixture_review"],
            "export_blockers": ["fixture_review"],
            "metrics": metrics,
        },
    )
    write_json(
        session / "derived/outcome/outcome.json",
        {
            "schema": "murmurmark.outcome/v1",
            "generated_at": "seed",
            "outcome": "review_first",
            "selected_profile": "fixture",
            "verdict": "usable_with_review",
            "summary": {"can_export": False, "can_read_notes": True},
            "metrics": metrics,
            "outputs": {
                "transcript": {"path": str(transcript.relative_to(session)), "exists": True},
                "clean_dialogue": {"path": str(dialogue.relative_to(session)), "exists": True},
                "notes": {"path": str(notes.relative_to(session)), "exists": True},
                "quality_verdict": {"path": str(verdict.relative_to(session)), "exists": True},
            },
        },
    )
    write_json(
        session / "derived/pipeline-run/pipeline_run_report.json",
        {
            "schema": "murmurmark.session_pipeline_run/v1",
            "session": str(session.resolve()),
            "status": "passed",
            "phase": "handoff",
            "performance": {"deferred_stages_pending": ["fixture_enrich"]},
        },
    )
    if deferred_complete:
        write_json(
            session / "derived/pipeline-run/deferred_enrichment_report.json",
            {
                "schema": "murmurmark.session_pipeline_run/v1",
                "session": str(session.resolve()),
                "status": "passed",
                "phase": "deferred",
            },
        )
        write_json(
            session / "derived/pipeline-run/authoritative_handoff.json",
            {"deferred_enrichment": {"status": "completed"}},
        )


def wait_for_process_action(session: Path, process: subprocess.Popen[str]) -> None:
    state_path = session / "derived/meeting-lifecycle/state.json"
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and process.poll() is None:
        if state_path.is_file():
            payload = json.loads(state_path.read_text(encoding="utf-8"))
            if payload.get("current_action") == "process":
                return
        time.sleep(0.05)
    raise AssertionError("supervisor did not enter process action")


def wait_for_path(path: Path, process: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if path.is_file():
            return
        if process.poll() is not None:
            stdout, stderr = process.communicate()
            raise AssertionError((process.returncode, stdout, stderr))
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {path}")


def main() -> None:
    swift_source = SWIFT_CLI.read_text(encoding="utf-8")
    refresh_start = swift_source.index("private static func refreshReadiness")
    refresh_end = swift_source.index("private static func refreshOutcome", refresh_start)
    refresh_body = swift_source[refresh_start:refresh_end]
    assert "SessionStateReconciler.run" in refresh_body

    with tempfile.TemporaryDirectory(prefix="murmurmark-meeting-lifecycle-") as temporary:
        root = Path(temporary)
        fake = root / "fake-murmurmark"
        fake.write_text(FAKE_CLI, encoding="utf-8")
        fake.chmod(0o755)

        ready_session = write_session(root, "ready")
        ready_run = run_supervisor(root, ready_session, fake, "ready")
        assert ready_run.returncode == 0, (ready_run.stdout, ready_run.stderr)
        assert ready_run.stdout.index("[meeting] transcript_available:") < ready_run.stdout.index("[meeting] enrich")
        assert "not a guarded-export approval" in ready_run.stdout
        ready_report = report(ready_session)
        assert ready_report["result"] == "ready"
        assert ready_report["raw"]["preserved"] is True
        assert ready_report["resume_available"] is False
        assert ready_report["elapsed_sec"]["capture"] == 2.0
        assert ready_report["elapsed_sec"]["capture_finalize"] == 0.0
        assert ready_report["elapsed_sec"]["authoritative_process"] >= 0
        assert ready_report["elapsed_sec"]["enrichment"] >= 0
        assert ready_report["elapsed_sec"]["total_after_stop"] >= 0
        assert ready_report["actions"]["review_suggested_apply"]["status"] == "passed"
        assert ready_report["actions"]["finish"]["status"] == "passed"
        actions_log = (ready_session / "fake-cli.log").read_text().splitlines()
        assert next(i for i, line in enumerate(actions_log) if line.startswith("report ")) < next(
            i for i, line in enumerate(actions_log) if line.startswith("enrich ")
        )
        assert ready_report["derived_compaction"]["status"] == "not_attempted"
        assert ready_report["working_set_cleanup"]["status"] == "nothing_to_do"
        assert "working_set_cleanup:" in ready_run.stdout
        assert not (root / "SHOULD_NOT_RUN").exists()

        archived_session = write_session(root, "archived")
        archived_run = run_supervisor(root, archived_session, fake, "archived_finish")
        assert archived_run.returncode == 0, (archived_run.stdout, archived_run.stderr)
        archived_report = report(archived_session)
        assert archived_report["result"] == "ready", archived_report
        assert archived_report["raw"]["preserved"] is False
        assert archived_report["raw"]["archived"] is True
        assert archived_report["raw"]["acceptable"] is True
        assert archived_report["derived_compaction"]["status"] == "applied"
        assert not (archived_session / "audio/mic/000001.caf").exists()
        archived_resume = run_supervisor(
            root,
            archived_session,
            fake,
            "archived_finish",
            "--resume",
        )
        assert archived_resume.returncode == 0, (
            archived_resume.stdout,
            archived_resume.stderr,
        )
        ready_state = json.loads(
            (ready_session / "derived/meeting-lifecycle/state.json").read_text(encoding="utf-8")
        )
        ready_next = json.loads(
            (ready_session / "derived/meeting-lifecycle/next_action.json").read_text(encoding="utf-8")
        )
        ready_events = [
            json.loads(line)
            for line in (ready_session / "derived/meeting-lifecycle/events.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line
        ]
        assert ready_state["schema"] == "murmurmark.meeting_lifecycle_state/v1"
        assert ready_state["transition_count"] <= 16
        assert ready_next["schema"] == "murmurmark.meeting_next_action/v1"
        assert ready_next["decision"] == "terminal" and ready_next["action"] == "complete"
        assert ready_report["next"]["status"] == "complete"
        assert ready_report["manual_decisions"]["total"] == 0
        assert all(row["schema"] == "murmurmark.meeting_lifecycle_event/v1" for row in ready_events)
        assert {row["event"] for row in ready_events} >= {
            "lifecycle_started",
            "action_started",
            "action_passed",
            "raw_inputs_frozen",
            "raw_inputs_verified",
            "lifecycle_completed",
        }
        assert "fixture text must not enter lifecycle events" not in (
            ready_session / "derived/meeting-lifecycle/events.jsonl"
        ).read_text(encoding="utf-8")
        for action_state in ready_report["actions"].values():
            command = action_state.get("command")
            if not isinstance(command, list):
                continue
            assert not {"--full", "--force-asr", "--allow-partial"}.intersection(command)
            assert action_state.get("reason")
        log_before = (ready_session / "fake-cli.log").read_text(encoding="utf-8")
        repeat = run_supervisor(root, ready_session, fake, "ready")
        assert repeat.returncode == 0
        assert (ready_session / "fake-cli.log").read_text(encoding="utf-8") == log_before

        timing_session = write_session(root, "timing")
        (timing_session / "events.jsonl").write_text(json.dumps({
            "type": "capture.started", "storage_preflight_sec": 3, "capture_prepare_sec": 1,
            "capture_startup_sec": 1.25,
        }) + "\n")
        timing_run = run_supervisor(
            root,
            timing_session,
            fake,
            "review",
            "--record-elapsed-sec",
            "6.75",
        )
        assert timing_run.returncode == 0, (timing_run.stdout, timing_run.stderr)
        timing_report = report(timing_session)
        assert timing_report["elapsed_sec"]["capture"] == 2.0
        assert timing_report["elapsed_sec"]["storage_preflight"] == 3.0
        assert timing_report["elapsed_sec"]["capture_startup"] == 1.25
        assert timing_report["elapsed_sec"]["capture_finalize"] == 0.75
        assert timing_report["elapsed_sec"]["total_after_stop"] >= 0.75
        assert timing_report["result"] == "ready_with_review"
        assert timing_report["working_set_cleanup"]["status"] == "nothing_to_do"

        debug_session = write_session(root, "keep-debug")
        debug_run = run_supervisor(
            root,
            debug_session,
            fake,
            "ready",
            "--keep-debug-artifacts",
        )
        assert debug_run.returncode == 0, (debug_run.stdout, debug_run.stderr)
        debug_state = json.loads(
            (debug_session / "derived/meeting-lifecycle/state.json").read_text(encoding="utf-8")
        )
        assert debug_state["keep_debug_artifacts"] is True
        assert debug_state["resume_command"].endswith(" --keep-debug-artifacts")
        assert report(debug_session)["derived_compaction"]["status"] == "skipped_debug"
        assert report(debug_session)["working_set_cleanup"]["status"] == "skipped_debug"
        debug_log = (debug_session / "fake-cli.log").read_text(encoding="utf-8")
        assert f"finish {debug_session.resolve()} --keep-debug-artifacts" in debug_log

        cli_value = os.environ.get("MURMURMARK_BIN")
        if cli_value:
            cli_bin = Path(cli_value).resolve()
            assert cli_bin.is_file() and os.access(cli_bin, os.X_OK), cli_bin
            cli_env = os.environ.copy()
            cli_env["MURMURMARK_HOME"] = str(ROOT)
            cli_env["MURMURMARK_PYTHON"] = sys.executable
            spec = importlib.util.spec_from_file_location("meeting_supervisor", SUPERVISOR)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            tree_session = write_session(root, "swift-worker-timeout")
            supervisor = module.MeetingLifecycle(tree_session, cli_bin, 30, None, False, True, 1.0, 1.0)
            supervisor.state = module.new_state(tree_session, None, True, 1.0, 1.0)
            supervisor.state["current_action"] = "refresh_after_enrich"
            runtime = root / "fake-report-runtime"
            runtime.write_text(f"#!{sys.executable}\n" + FAKE_REPORT_RUNTIME)
            runtime.chmod(0o755)
            pids_path = root / "report-pids.json"
            started = time.monotonic()
            # A user interrupt during deadline cleanup must not switch back
            # to killing only the already-dead Swift process group.
            interrupt = threading.Timer(2.0, setattr, args=(supervisor.interrupts, "requested", True))
            interrupt.start()
            try:
                _, interrupted, timed_out = supervisor.run_command(
                    [str(cli_bin), "report", str(tree_session)], timeout_sec=1.0,
                    extra_env={**cli_env, "MURMURMARK_PYTHON": str(runtime), "FAKE_REPORT_PIDS": str(pids_path)},
                )
                assert timed_out and interrupted
                assert time.monotonic() - started < 18
                pids = json.loads(pids_path.read_text())
                assert all(pid not in supervisor.process_snapshot() for pid in pids), pids
            finally:
                interrupt.cancel()
                interrupt.join()
                if pids_path.is_file():
                    for pid in json.loads(pids_path.read_text()):
                        try:
                            os.kill(pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
            # A recycled PID does not make the new process or its children ours.
            owned = {1111: "old birth"}
            supervisor.extend_owned_processes(owned, {1111: (1, "new birth"), 2222: (1111, "new child")})
            assert owned == {1111: "old birth"}
            report_before = (ready_session / "derived/meeting-lifecycle/report.json").read_bytes()
            events_before = (ready_session / "derived/meeting-lifecycle/events.jsonl").read_bytes()
            cli_resume = subprocess.run(
                [str(cli_bin), "meeting", "--resume", str(ready_session)],
                cwd=root,
                env=cli_env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            assert cli_resume.returncode == 0, (cli_resume.stdout, cli_resume.stderr)
            assert "meeting:" in cli_resume.stdout
            assert "raw_capture: preserved" in cli_resume.stdout
            assert (ready_session / "fake-cli.log").read_text(encoding="utf-8") == log_before
            assert (ready_session / "derived/meeting-lifecycle/report.json").read_bytes() == report_before
            assert (ready_session / "derived/meeting-lifecycle/events.jsonl").read_bytes() == events_before

        review_session = write_session(root, "review")
        review_run = run_supervisor(root, review_session, fake, "review", "--max-transitions", "11")
        assert review_run.returncode == 0, (review_run.stdout, review_run.stderr)
        review_report = report(review_session)
        assert review_report["result"] == "ready_with_review"
        assert review_report["unresolved_review"]["count"] == 2
        assert review_report["unresolved_review"]["seconds"] == 2.0
        assert review_report["unresolved_review"]["blockers"] == ["fixture_review"]
        assert review_report["export"]["blockers"] == ["fixture_review"]
        assert review_report["reason"] == "structured_review_gate_remains"
        assert review_report["actions"]["review_suggested_apply"]["status"] == "skipped"
        assert review_report["actions"]["finish"]["status"] == "skipped"
        assert review_report["manual_decisions"]["total"] == 2
        assert review_report["next"]["status"] == "human_decision_required"
        review_next = json.loads(
            (review_session / "derived/meeting-lifecycle/next_action.json").read_text(encoding="utf-8")
        )
        assert review_next["decision"] == "human" and review_next["command"] is None
        assert all("text" not in item for item in review_report["manual_decisions"]["items"])

        blocked_session = write_session(root, "blocked-review")
        blocked_run = run_supervisor(
            root,
            blocked_session,
            fake,
            "blocked",
            "--max-transitions",
            "11",
        )
        assert blocked_run.returncode == 0, (blocked_run.stdout, blocked_run.stderr)
        blocked_report = report(blocked_session)
        assert blocked_report["result"] == "ready_with_review"
        assert blocked_report["reason"] == "structured_review_gate_remains"
        assert blocked_report["export"]["status"] == "blocked_until_review"
        assert blocked_report["manual_decisions"]["total"] == 2
        assert blocked_report["next"]["status"] == "human_decision_required"

        if cli_value:
            cli_bin = Path(cli_value).resolve()
            cli_env = os.environ.copy()
            cli_env["MURMURMARK_HOME"] = str(ROOT)
            cli_env["MURMURMARK_PYTHON"] = sys.executable
            cli_status = subprocess.run(
                [str(cli_bin), "status", str(review_session)],
                cwd=root,
                env=cli_env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            assert cli_status.returncode == 0, (cli_status.stdout, cli_status.stderr)
            assert "status: human_decision_required" in cli_status.stdout
            assert "manual_decisions: 2 items / 2.00s" in cli_status.stdout
            assert "next: human_decision_required" in cli_status.stdout
            assert f"next: murmurmark status {review_session}" not in cli_status.stdout
            cli_next = subprocess.run(
                [str(cli_bin), "next", str(review_session)],
                cwd=root,
                env=cli_env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            assert cli_next.returncode == 0, (cli_next.stdout, cli_next.stderr)
            assert "status: human_decision_required" in cli_next.stdout
            assert "source: meeting_lifecycle" in cli_next.stdout
            assert "manual_decisions: 2 items / 2.00s" in cli_next.stdout
            assert "non_actionable_review_blocker" not in cli_next.stdout

        review_progress_path = (
            review_session / "derived/readiness/review-plan/review_decisions_progress.json"
        )
        write_json(
            review_progress_path,
            {
                "schema": "murmurmark.review_decisions_progress/v1",
                "summary": {
                    "total": 2,
                    "reviewed": 2,
                    "remaining": 0,
                    "invalid_rows": 0,
                    "ready_for_batch_apply": True,
                },
            },
        )
        write_json(
            review_session
            / "derived/transcript-simple/whisper-cpp/review-decisions"
            / "review_decisions_report.fixture.json",
            {
                "schema": "murmurmark.review_decisions_report/v1",
                "output_profile": "fixture",
                "summary": {
                    "output_profile": "fixture",
                    "decision_rows": 2,
                    "pending_decision_rows": 0,
                    "rejected_decision_rows": 0,
                    "conflict_count": 0,
                    "review_scope_complete": True,
                },
                "gates": {"passed": True, "hard_failures": []},
            },
        )
        completed_review_run = run_supervisor(root, review_session, fake, "review")
        assert completed_review_run.returncode == 0, (
            completed_review_run.stdout,
            completed_review_run.stderr,
        )
        completed_review_report = report(review_session)
        assert completed_review_report["manual_decisions"]["total"] == 0
        assert completed_review_report["manual_decisions"]["status"] == "complete"
        assert completed_review_report["manual_decisions"]["residual_quality_flag_count"] == 2
        assert completed_review_report["unresolved_review"]["count"] == 2
        assert completed_review_report["next"]["status"] == "blocked_unactionable"

        warning_session = write_session(root, "warning", warning=True)
        warning_run = run_supervisor(root, warning_session, fake, "review")
        assert warning_run.returncode == 0, (warning_run.stdout, warning_run.stderr)
        warning_report = report(warning_session)
        assert warning_report["actions"]["capture_validate"]["status"] == "passed"
        assert "capture: fixture capture warning" in warning_report["warnings"]

        partial_session = write_session(root, "partial", partial=True)
        partial_run = run_supervisor(root, partial_session, fake, "review")
        assert partial_run.returncode == 2
        assert report(partial_session)["result"] == "failed"
        assert not (partial_session / "fake-cli.log").exists()

        failed_session = write_session(root, "process-failed")
        failed_run = run_supervisor(root, failed_session, fake, "process_failed")
        assert failed_run.returncode == 2
        assert report(failed_session)["result"] == "failed"
        assert report(failed_session)["actions"]["process"]["status"] == "failed_hard"
        assert report(failed_session)["resume_available"] is True
        for _ in range(2):
            failed_retry = run_supervisor(root, failed_session, fake, "process_failed", "--resume")
            assert failed_retry.returncode == 2
        failed_log = (failed_session / "fake-cli.log").read_text(encoding="utf-8")
        exhausted = run_supervisor(root, failed_session, fake, "process_failed", "--resume")
        assert exhausted.returncode == 2
        assert report(failed_session)["reason"] == "hard_action_failed:process"
        assert report(failed_session)["resume_available"] is False
        assert (failed_session / "fake-cli.log").read_text(encoding="utf-8") == failed_log

        stale_process_session = write_session(root, "stale-process")
        seed_processed_artifacts(stale_process_session)
        stale_process_run = run_supervisor(root, stale_process_session, fake, "stale_process")
        assert stale_process_run.returncode == 2
        stale_process_report = report(stale_process_session)
        assert stale_process_report["actions"]["process"]["status"] == "failed_hard"
        assert "stale artifacts" in stale_process_report["actions"]["process"]["error"]

        checkpoint_session = write_session(root, "checkpoint-reuse")
        seed_processed_artifacts(checkpoint_session, deferred_complete=True)
        checkpoint_run = run_supervisor(root, checkpoint_session, fake, "checkpoint_reuse")
        assert checkpoint_run.returncode == 0, (checkpoint_run.stdout, checkpoint_run.stderr)
        checkpoint_report = report(checkpoint_session)
        assert checkpoint_report["result"] == "ready_with_review"
        assert checkpoint_report["actions"]["process"]["status"] == "passed"
        assert checkpoint_report["actions"]["enrich"]["status"] == "skipped"
        assert "checkpoint_reuse" in (
            checkpoint_session / "derived/pipeline-run/authoritative_handoff_runs.jsonl"
        ).read_text(encoding="utf-8")

        optional_session = write_session(root, "optional-failure")
        optional_run = run_supervisor(root, optional_session, fake, "enrich_failed")
        assert optional_run.returncode == 0, (optional_run.stdout, optional_run.stderr)
        optional_report = report(optional_session)
        assert optional_report["result"] == "ready_with_review"
        assert optional_report["actions"]["enrich"]["status"] == "failed_soft"
        assert any(item.startswith("enrich:") for item in optional_report["warnings"])
        enrich_env = json.loads((optional_session / "fake-enrich-env.json").read_text())
        assert enrich_env["bounded"] == "1", enrich_env
        assert float(enrich_env["budget_sec"]) > 0, enrich_env
        review_env = json.loads((optional_session / "fake-review-env.json").read_text())
        assert review_env["targeted_judge_compute"] == "0", review_env

        budget_skip_session = write_session(root, "budget-skip")
        budget_skip_run = run_supervisor(
            root,
            budget_skip_session,
            fake,
            "review",
            "--post-stop-budget-ratio",
            "0",
        )
        assert budget_skip_run.returncode == 0, (
            budget_skip_run.stdout,
            budget_skip_run.stderr,
        )
        budget_skip_report = report(budget_skip_session)
        assert budget_skip_report["actions"]["enrich"]["status"] == "deferred_budget_exhausted"
        assert budget_skip_report["deferred_work"]["status"] == "deferred_budget_exhausted"
        assert budget_skip_report["deferred_work"]["blocking"] is False
        assert budget_skip_report["budgets"]["status"] == "enrichment_deferred_budget_exhausted"
        assert budget_skip_report["raw"]["preserved"] is True
        budget_skip_log = (budget_skip_session / "fake-cli.log").read_text(encoding="utf-8").splitlines()
        assert not any(line.startswith("enrich ") for line in budget_skip_log)
        assert all(line.startswith(("inspect ", "process ", "report ")) for line in budget_skip_log), budget_skip_log
        assert budget_skip_report["actions"]["attribute_speakers"]["status"] == "passed"
        assert budget_skip_report["actions"]["refresh_final_state"]["status"] == "passed"
        final_env = json.loads((budget_skip_session / "fake-refresh_final_state-env.json").read_text())
        assert final_env["speaker_refresh_mode"] == "cache_only"
        assert budget_skip_report["resume_available"] is True
        assert budget_skip_report["next"]["action"] == "resume"

        # Follow-ups share one deadline, including report and export. Timing
        # out an apply must not rewrite a successful enrichment checkpoint.
        for slow_action in ("refresh_after_enrich", "review_suggested_preview", "review_suggested_apply",
                            "refresh_after_review", "finish"):
            followup_session = write_session(root, f"budget-{slow_action}")
            started = time.monotonic()
            budget = "18" if slow_action in {"review_suggested_preview", "review_suggested_apply", "refresh_after_review", "finish"} else "1.5"
            run = run_supervisor(root, followup_session, fake, "ready",
                                 "--max-enrichment-budget-sec", budget,
                                 env_extra={"FAKE_MEETING_SLOW_ACTION": slow_action})
            assert run.returncode == 0, (run.stdout, run.stderr)
            assert time.monotonic() - started < float(budget) + 8, slow_action
            payload = report(followup_session)
            assert payload["actions"][slow_action]["status"] == "deferred_budget_exhausted", payload
            assert payload["actions"]["enrich"]["status"] == "passed"
            assert payload["budgets"]["status"] == "follow_up_deferred_budget_exhausted"
            assert payload["deferred_work"]["pending_actions"] and payload["next"]["action"] == "resume"
            assert payload["raw"]["preserved"] and payload["resume_available"]
            transcript = followup_session / "derived/transcript-simple/whisper-cpp/resolved/transcript.fixture.md"
            assert transcript.is_file()
            pipeline = json.loads((followup_session / "derived/pipeline-run/pipeline_run_report.json").read_text())
            assert pipeline["status"] == "passed" and pipeline["phase"] == "full"
            pid = int((followup_session / "fake-slow-pid").read_text())
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                pass
            else:
                raise AssertionError(f"timed-out worker left running: {pid}")
            # Simulate expensive required ASR from the original run: explicit
            # recovery still has a fresh finite budget and never repeats ASR.
            state_path = followup_session / "derived/meeting-lifecycle/state.json"
            state = json.loads(state_path.read_text())
            state["actions"]["process"]["duration_sec"] = 10000
            write_json(state_path, state)
            resumed = run_supervisor(root, followup_session, fake, "ready", "--resume",
                                     "--max-enrichment-budget-sec", "30")
            assert resumed.returncode == 0, (resumed.stdout, resumed.stderr)
            recovered = report(followup_session)
            assert recovered["result"] == "ready", recovered
            assert not recovered["deferred_work"]["pending_actions"]
            assert not recovered["resume_available"]
            assert recovered["budgets"]["optional_budget"]["explicit_resume"] is True
            log = (followup_session / "fake-cli.log").read_text().splitlines()
            assert sum(line.startswith("process ") for line in log) == 1
            assert sum(line.startswith("enrich ") for line in log) == 1

        shared_session = write_session(root, "shared-budget")
        started = time.monotonic()
        shared = run_supervisor(root, shared_session, fake, "ready", "--max-enrichment-budget-sec", "1.5",
                                env_extra={"FAKE_MEETING_OPTIONAL_DELAY": "0.4"})
        assert shared.returncode == 0, (shared.stdout, shared.stderr)
        assert time.monotonic() - started < 3.5
        shared_report = report(shared_session)
        budget = shared_report["budgets"]["optional_budget"]
        assert budget["limit_sec"] == 1.5 and "enrich" in budget["scope"]
        spent = sum(shared_report["actions"][name].get("duration_sec") or 0 for name in budget["scope"])
        assert spent <= budget["limit_sec"] + 0.5, (spent, shared_report)
        assert shared_report["deferred_work"]["pending_actions"], shared_report
        assert shared_report["actions"]["enrich"]["status"] == "passed"
        assert shared_report["raw"]["preserved"]

        budget_timeout_session = write_session(root, "budget-timeout")
        budget_timeout_run = run_supervisor(
            root,
            budget_timeout_session,
            fake,
            "enrich_slow",
            "--post-stop-budget-ratio",
            "100",
            "--max-enrichment-budget-sec",
            "0.2",
        )
        assert budget_timeout_run.returncode == 0, (
            budget_timeout_run.stdout,
            budget_timeout_run.stderr,
        )
        budget_timeout_report = report(budget_timeout_session)
        assert budget_timeout_report["actions"]["enrich"]["status"] == "deferred_budget_exhausted"
        assert budget_timeout_report["deferred_work"]["status"] == "deferred_budget_exhausted"
        assert budget_timeout_report["budgets"]["enrichment_budget_sec"] <= 0.2
        assert budget_timeout_report["budgets"]["enrichment_finalization_reserve_sec"] > 0
        assert (
            budget_timeout_report["budgets"]["enrichment_execution_budget_sec"]
            < budget_timeout_report["budgets"]["enrichment_budget_sec"]
        )
        assert budget_timeout_report["raw"]["preserved"] is True
        assert "Traceback" not in budget_timeout_run.stderr
        budget_pipeline_state_path = (
            budget_timeout_session / "derived/pipeline-run/pipeline_run_state.json"
        )
        budget_pipeline_state = json.loads(
            budget_pipeline_state_path.read_text(encoding="utf-8")
        )
        assert budget_pipeline_state["status"] == "deferred_budget_exhausted"
        assert budget_pipeline_state["message"] == "deferred_enrichment_budget_exhausted"
        budget_deferred_report = json.loads(
            (
                budget_timeout_session
                / "derived/pipeline-run/deferred_enrichment_report.json"
            ).read_text(encoding="utf-8")
        )
        assert budget_deferred_report["status"] == "deferred_budget_exhausted"
        assert budget_deferred_report["recommended_next"].startswith("murmurmark enrich ")
        budget_handoff = json.loads(
            (
                budget_timeout_session / "derived/pipeline-run/authoritative_handoff.json"
            ).read_text(encoding="utf-8")
        )
        assert (
            budget_handoff["deferred_enrichment"]["status"]
            == "deferred_budget_exhausted"
        )

        budget_resume = run_supervisor(root, budget_timeout_session, fake, "review", "--resume")
        assert budget_resume.returncode == 0, (budget_resume.stdout, budget_resume.stderr)
        budget_resume_report = report(budget_timeout_session)
        assert budget_resume_report["actions"]["enrich"]["status"] == "passed"
        assert budget_resume_report["deferred_work"]["status"] == "completed"
        budget_resume_log = (budget_timeout_session / "fake-cli.log").read_text(encoding="utf-8").splitlines()
        assert any(line.startswith("enrich ") for line in budget_resume_log)

        if cli_value:
            budget_pipeline_state["status"] = "interrupted"
            budget_pipeline_state["message"] = "pipeline_finished"
            write_json(budget_pipeline_state_path, budget_pipeline_state)
            lifecycle_report_path = budget_timeout_session / "derived/meeting-lifecycle/report.json"
            lifecycle_mtime = lifecycle_report_path.stat().st_mtime
            os.utime(budget_pipeline_state_path, (lifecycle_mtime - 1, lifecycle_mtime - 1))
            status_run = subprocess.run(
                [str(cli_bin), "status", str(budget_timeout_session)],
                cwd=root,
                env=cli_env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            assert status_run.returncode == 0, (status_run.stdout, status_run.stderr)
            assert "status: process_interrupted" not in status_run.stdout
            assert "can_read_notes: true" in status_run.stdout

        stale_finish_session = write_session(root, "stale-finish")
        stale_manifest = root / "exports/private" / stale_finish_session.name / "export_manifest.json"
        write_json(
            stale_manifest,
            {
                "schema": "murmurmark.export_manifest/v1",
                "status": "exported",
                "session_id": stale_finish_session.name,
                "session": str(stale_finish_session.resolve()),
                "selected_profile": "fixture",
                "blockers": [],
                "created_at": "old",
            },
        )
        stale_finish_run = run_supervisor(root, stale_finish_session, fake, "stale_finish")
        assert stale_finish_run.returncode == 0, (
            stale_finish_run.stdout,
            stale_finish_run.stderr,
        )
        stale_finish_report = report(stale_finish_session)
        assert stale_finish_report["result"] == "ready_with_review"
        assert stale_finish_report["reason"] == "guarded_export_not_completed"
        assert stale_finish_report["actions"]["finish"]["status"] == "failed_soft"
        assert stale_finish_report["export"]["status"] == "failed"
        assert stale_finish_report["export"]["manifest"] is None
        assert "stale export manifest" in stale_finish_report["actions"]["finish"]["error"]
        assert stale_finish_report["next"]["status"] == "action_required"
        assert stale_finish_report["next"]["command"].startswith("murmurmark finish ")

        stale_refresh_session = write_session(root, "stale-refresh")
        stale_refresh_run = run_supervisor(root, stale_refresh_session, fake, "stale_refresh")
        assert stale_refresh_run.returncode == 0, (
            stale_refresh_run.stdout,
            stale_refresh_run.stderr,
        )
        stale_refresh_report = report(stale_refresh_session)
        assert stale_refresh_report["result"] == "ready_with_review"
        assert stale_refresh_report["actions"]["refresh_after_enrich"]["status"] == "failed_soft"
        assert stale_refresh_report["actions"]["review_suggested_preview"]["status"] == "skipped"
        assert stale_refresh_report["actions"]["refresh_after_review"]["status"] == "failed_soft"
        assert stale_refresh_report["actions"]["finish"]["status"] == "skipped"
        assert "outcome refresh left stale" in stale_refresh_report["actions"]["refresh_after_enrich"]["error"]

        mutate_session = write_session(root, "mutate")
        mutate_run = run_supervisor(root, mutate_session, fake, "mutate_raw")
        assert mutate_run.returncode == 2
        mutate_report = report(mutate_session)
        assert mutate_report["result"] == "failed"
        assert mutate_report["raw"]["preserved"] is False

        interrupted_session = write_session(root, "interrupted")
        env = os.environ.copy()
        env["FAKE_MEETING_SCENARIO"] = "review"
        env["FAKE_MEETING_SLEEP_PROCESS"] = "1"
        signal_count = root / "meeting-signal-count.txt"
        signal_ready = root / "meeting-signal-ready.txt"
        env["FAKE_MEETING_SIGNAL_COUNT_FILE"] = str(signal_count)
        env["FAKE_MEETING_SIGNAL_READY_FILE"] = str(signal_ready)
        process = subprocess.Popen(
            [
                sys.executable,
                str(SUPERVISOR),
                str(interrupted_session),
                "--murmurmark-bin",
                str(fake),
            ],
            cwd=root,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        wait_for_process_action(interrupted_session, process)
        wait_for_path(signal_ready, process)
        process.send_signal(signal.SIGINT)
        process.send_signal(signal.SIGINT)
        stdout, stderr = process.communicate(timeout=20)
        assert process.returncode == 130, (stdout, stderr)
        assert "Traceback" not in stderr, stderr
        assert signal_count.read_text(encoding="utf-8").splitlines() == [str(signal.SIGINT)]
        assert report(interrupted_session)["result"] == "interrupted"
        assert report(interrupted_session)["resume_available"] is True
        assert report(interrupted_session)["next"]["action"] == "resume"

        implicit_resume = run_supervisor(root, interrupted_session, fake, "review")
        assert implicit_resume.returncode == 2
        assert "resume explicitly" in implicit_resume.stderr
        assert report(interrupted_session)["result"] == "interrupted"

        limited_session = root / "sessions" / "limited"
        shutil.copytree(interrupted_session, limited_session)
        limited_state_path = limited_session / "derived/meeting-lifecycle/state.json"
        limited_state = json.loads(limited_state_path.read_text(encoding="utf-8"))
        limited_state["transition_count"] = 9
        limited_state_path.write_text(json.dumps(limited_state), encoding="utf-8")
        limited_run = run_supervisor(
            root,
            limited_session,
            fake,
            "review",
            "--resume",
            "--max-transitions",
            "11",
        )
        assert limited_run.returncode == 0, (limited_run.stdout, limited_run.stderr)
        limited_state = json.loads(limited_state_path.read_text(encoding="utf-8"))
        assert limited_state["transition_count"] <= 11, limited_state
        assert limited_state["cumulative_transition_count"] >= 9, limited_state

        resumed = run_supervisor(root, interrupted_session, fake, "review", "--resume")
        assert resumed.returncode == 0, (resumed.stdout, resumed.stderr)
        assert report(interrupted_session)["result"] == "ready_with_review"

        locked_session = write_session(root, "locked")
        lock_path = locked_session / "derived/meeting-lifecycle/lifecycle.lock"
        lock_path.parent.mkdir(parents=True)
        with lock_path.open("a+", encoding="utf-8") as lock_handle:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked_run = run_supervisor(root, locked_session, fake, "review")
            assert locked_run.returncode == 3

        stale_session = write_session(root, "stale-terminal")
        stale_ready = run_supervisor(root, stale_session, fake, "ready")
        assert stale_ready.returncode == 0
        stale_log = (stale_session / "fake-cli.log").read_text(encoding="utf-8")
        with (stale_session / "audio/mic/000001.caf").open("ab") as handle:
            handle.write(b"changed-after-completion")
        stale_repeat = run_supervisor(root, stale_session, fake, "ready")
        assert stale_repeat.returncode == 2
        assert report(stale_session)["reason"] == "raw_capture_changed_after_completion"
        assert (stale_session / "fake-cli.log").read_text(encoding="utf-8") == stale_log

        refreshed_session = write_session(root, "refresh-terminal-handoff")
        refreshed_ready = run_supervisor(root, refreshed_session, fake, "ready")
        assert refreshed_ready.returncode == 0
        refreshed_log = (refreshed_session / "fake-cli.log").read_text(encoding="utf-8")
        artifacts_root = refreshed_session / "derived/transcript-simple/whisper-cpp/resolved"
        transcript_v2 = artifacts_root / "transcript.fixture_v2.md"
        dialogue_v2 = artifacts_root / "clean_dialogue.fixture_v2.json"
        transcript_v2.write_text("# Refreshed transcript\n", encoding="utf-8")
        write_json(
            dialogue_v2,
            {
                "schema": "murmurmark.clean_dialogue/v1",
                "session": str(refreshed_session),
                "utterances": [
                    {
                        "id": "utt_late_review",
                        "role": "me",
                        "start": 1.0,
                        "end": 1.5,
                        "text": "must remain outside lifecycle events",
                        "quality": {
                            "needs_review": True,
                            "decision_reason": "late_review_residual",
                        },
                    }
                ],
            },
        )
        outcome_path = refreshed_session / "derived/outcome/outcome.json"
        outcome_payload = json.loads(outcome_path.read_text(encoding="utf-8"))
        outcome_payload["selected_profile"] = "fixture_v2"
        outcome_payload["summary"]["can_export"] = False
        outcome_payload["outputs"]["transcript"] = {
            "path": str(transcript_v2.relative_to(refreshed_session)),
            "exists": True,
        }
        outcome_payload["outputs"]["clean_dialogue"] = {
            "path": str(dialogue_v2.relative_to(refreshed_session)),
            "exists": True,
        }
        write_json(outcome_path, outcome_payload)
        readiness_path = refreshed_session / "derived/readiness/session_readiness.json"
        readiness_payload = json.loads(readiness_path.read_text(encoding="utf-8"))
        readiness_payload["selected_profile"] = "fixture_v2"
        readiness_payload["metrics"]["needs_review_count"] = 1
        readiness_payload["metrics"]["transcript_review_burden_sec"] = 0.5
        readiness_payload["export_blockers"] = ["full_transcript_review_required"]
        write_json(readiness_path, readiness_payload)
        refreshed_repeat = run_supervisor(root, refreshed_session, fake, "ready")
        assert refreshed_repeat.returncode == 0, (refreshed_repeat.stdout, refreshed_repeat.stderr)
        refreshed_report = report(refreshed_session)
        assert refreshed_report["selected_profile"] == "fixture_v2"
        assert refreshed_report["transcript"].endswith("transcript.fixture_v2.md")
        assert refreshed_report["manual_decisions"]["total"] == 1
        assert refreshed_report["next"]["status"] == "human_decision_required"
        assert (refreshed_session / "fake-cli.log").read_text(encoding="utf-8") == refreshed_log
        assert "must remain outside lifecycle events" not in (
            refreshed_session / "derived/meeting-lifecycle/events.jsonl"
        ).read_text(encoding="utf-8")

        spec = importlib.util.spec_from_file_location("meeting_publication_checks", SUPERVISOR)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        publication_session = write_session(root, "publication-timeout")
        supervisor = module.MeetingLifecycle(publication_session, fake, 30, None, False, True, 1.0, 0.0)
        supervisor.state = module.new_state(publication_session, None, True, 1.0, 0.0)
        assert "--prepared-only" in supervisor.command_for("review_suggested_apply")
        assert "--skip-target-me" in supervisor.command_for("review_suggested_preview")
        assert "--skip-targeted-judge" in supervisor.command_for("review_suggested_preview")
        with patch.object(supervisor, "enrichment_budget_remaining_sec", return_value=100.0):
            assert supervisor.optional_execution_budget_sec("review_suggested_preview") == 70
            assert supervisor.optional_execution_budget_sec("review_suggested_apply") == 100
        with patch.object(supervisor, "enrichment_budget_remaining_sec", return_value=10.0):
            assert supervisor.optional_execution_budget_sec("review_suggested_preview") == 7
            for action in module.ACTION_ORDER:
                supervisor.state["actions"][action]["status"] = "passed"
            supervisor.state["actions"]["review_suggested_preview"]["status"] = "pending"
            with patch.object(supervisor, "review_is_required", return_value=True):
                action, reason = supervisor.choose_next_action()
            assert action == "skip:review_suggested_preview" and "10s minimum" in reason
            supervisor.skip_action(action.removeprefix("skip:"), reason)
            assert supervisor.state["actions"]["review_suggested_preview"]["status"] == "deferred_budget_exhausted"
            assert supervisor.state["actions"]["review_suggested_preview"].get("attempts", 0) == 0
        with patch.object(module, "read_json", side_effect=lambda path: (
            {"answers_source": "suggested", "dry_run": True, "suggested_closure": {"closed_by_suggestions": {"rows": 0}}}
            if path == supervisor.review_apply_report_path() else {"metrics": {"suggested_closure_auto_rows": 10}}
        )):
            assert supervisor.safe_suggested_rows() == 0, "fresh zero preview must override stale positive metrics"
        with patch.object(supervisor, "run_command", return_value=(130, False, True)) as command:
            assert supervisor.execute_action("attribute_speakers", "test bounded publication") == "failed_soft"
            assert command.call_args.kwargs["timeout_sec"] == 300.0
            assert supervisor.execute_action("refresh_final_state", "test bounded final publication") == "failed_soft"
            assert command.call_args.kwargs["timeout_sec"] == 30.0
            assert command.call_args.kwargs["extra_env"]["MURMURMARK_SPEAKER_REFRESH_MODE"] == "cache_only"
            assert command.call_args.kwargs["extra_env"]["MURMURMARK_FINALIZE_ONLY"] == "1"
        module.recover_state_for_resume(supervisor.state)
        assert supervisor.state["actions"]["attribute_speakers"]["status"] == "pending"
        assert supervisor.state["actions"]["refresh_final_state"]["status"] == "pending"
        supervisor.state["current_action"] = "review_suggested_apply"
        result = supervisor.run_command(
            [sys.executable, "-c", "import os; assert 'MURMURMARK_ACTION_DEADLINE_EPOCH' in os.environ; raise SystemExit(75)"],
            timeout_sec=30,
        )
        assert result == (75, False, True), result

        outcome_path = ready_session / "derived/outcome/outcome.json"
        failed_outcome = json.loads(outcome_path.read_text())
        failed_outcome["outcome"] = "pipeline_failed"
        write_json(outcome_path, failed_outcome)
        supervisor = module.MeetingLifecycle(ready_session, fake, 30, None, True, True, 1.0, 0.0)
        supervisor.state = module.new_state(ready_session, None, True, 1.0, 0.0)
        with patch.object(supervisor, "verify_raw_preserved", return_value=(True, [])):
            assert supervisor.build_report()["result"] == "failed"

    print("meeting lifecycle checks passed")


if __name__ == "__main__":
    main()
