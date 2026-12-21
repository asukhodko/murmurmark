# First Recording Runbook

## Review-Safe Finalization

The September repair preserves compatible provisional remote labels after Me review. A retained
sentence is not automatically a confirmed voice or verified text. The current queue separately
shows tasks, interval sum, unique audio duration and unknown bounds; `stale` asks for a report refresh.
Budget exit `75` and interruption `130` preserve completed work. Follow the printed resume command;
neither status means that optional quality checks passed.

In the default reading projection, `[needs_review: text/role/speaker/time]` belongs to that turn,
including when strict attribution is selected. Linked question IDs retain independent decisions.
An approximate parent interval or sound-onset lower bound is explicitly marked; it is not a
word-aligned timestamp. Raw/primary ASR and strict speaker artifacts are not rewritten. A new
micro-ASR ownership warning preserves the hypothesis but does not confirm its words or permit
dropping it. Remote text review cannot trigger `drop_me` or `drop_remote`.

For an already transcribed session, a report-only repair can reuse existing speaker evidence:

```bash
SESSION="sessions/<session-id>"
MURMURMARK_FINALIZE_ONLY=1 murmurmark report "$SESSION"
murmurmark outcome "$SESSION"
murmurmark transcript "$SESSION" --cat
```

Missing or incompatible evidence remains explicit unknown. This command does not run primary ASR.
It also avoids new speaker inference, decision rebasing and review audio construction. The lightweight
listening index is `derived/readiness/review-plan/review_listening_contexts.md`; questions sharing a
clip still require independent answers. Ordinary `murmurmark report` retains the full review workflow.
The automatic final meeting refresh uses this lightweight path within its existing 30-second bound.
The new micro-ASR content cache is still a lab candidate, pending producer qualification; do not
expect a measured production ASR speedup from this repair. See the
[handoff report](../testing/2026-09-30-review-safe-handoff.md) and
[publication verification](../testing/2026-10-01-acoustic-publication-repair.md).
The [October 6 repair](../project/2026-10-06-transcript-evidence-repair.md) also detects suspicious
ordinary interval refinements, without altering words or using a density warning to delete speech.
The [selected-view follow-up](../project/2026-10-06-selected-read-view-repair.md) adds a header with
current quality and attribution states. An approximate `~start-end` is a parent range, not several
speakers starting together. Intersecting IDs identify uncertainty, not verified double-talk.
If CLI warns that the reading projection is missing/stale, use the report-only refresh above;
`transcript --path-only` itself does not update artifacts. Original transcript files remain available.

Use this runbook to prove that a fresh machine can record a minimal MurmurMark session and prepare it for transcription.

## Preconditions

- Xcode command line tools are installed.
- `ffmpeg`, `ffprobe`, `jq`, `swiftlint` are available in `PATH`.
- A verified release is installed, or the repository builds with `scripts/check.sh` for development.
- Before changing capture code, run `MURMURMARK_RUN_LIVE_CAPTURE_TEST=1 scripts/check-capture-regressions.sh`.

## Permission Check

Run:

```bash
scripts/install-local.sh
export PATH="$HOME/.local/bin:$PATH"
murmurmark doctor --strict
murmurmark self-test
murmurmark config init
murmurmark acceptance --skip-release
murmurmark config print
```

To build, install and verify the release layout instead of the working checkout:

```bash
scripts/build-release-bundle.sh --verify --python .venv/bin/python
BUNDLE="$(find dist/release-bundles -maxdepth 1 -type d -name 'murmurmark-*' | sort | tail -1)"
"$BUNDLE/install.sh" --python "$PWD/.venv/bin/python"

cd /path/to/murmurmark-workspace
export MURMURMARK_PYTHON=/absolute/path/to/python3
murmurmark doctor --strict
murmurmark self-test
```

See [Install And Upgrade](install-and-upgrade.md) for the archive checksum, external workspace and
transactional upgrade contract.

Expected before permissions are granted:

- `ffmpeg`, `ffprobe`, `whisper-cli`, Python and required Python modules are found;
- the configured whisper.cpp model exists;
- `microphone permission` is `ok` or clearly reports the missing state;
- `screen/system audio permission` is `ok` or clearly reports that access is missing;
- `shareable displays` is not zero for the normal `record --target-bundle system` path.
- `readiness` is `ok` or `usable_with_warnings` when only optional checks are missing.

If screen or system audio access is missing, grant it in macOS privacy settings for the terminal application or Codex app that launches the CLI. On current macOS versions the setting may appear as either `Screen & System Audio Recording` or screen recording/system audio capture wording.

If microphone access is missing, grant microphone access to the same launching application.

Re-run `doctor` after changing permissions. It prints `murmurmark self-test` and the next normal CLI
commands when the machine is usable. Use `murmurmark doctor --strict` when a setup script should fail
on missing required dependencies.

If `doctor` reports `shareable displays: 0`, run MurmurMark from a logged-in desktop session with an
awake display and re-check before a real meeting. The CLI may have permission but still be unable to
build the system capture filter when macOS does not expose a shareable display to the launching
process. A practical check is:

```bash
caffeinate -u -t 5
murmurmark doctor --strict
```

Use `caffeinate -dimsu ...` for long verification commands such as `scripts/check.sh` when the
machine may otherwise dim or sleep during the run.

## Short Recording

Run:

```bash
rm -rf ./sessions/smoke
murmurmark record --out ./sessions/smoke --duration 5 --target-bundle system
murmurmark inspect ./sessions/smoke
murmurmark export-audio ./sessions/smoke
```

The session is acceptable only if:

- `audio/mic/000001.caf` exists and is non-empty;
- `audio/remote/000001.caf` exists and is non-empty;
- `session.json`, `events.jsonl` and `pipeline_job.json` exist;
- `inspect` reports one mic file and one remote file;
- `derived/asr/mic.wav` is `16000 Hz`, mono and non-empty;
- `derived/asr/remote.wav` is `16000 Hz`, mono and non-empty.

Useful checks:

```bash
find ./sessions/smoke -maxdepth 3 -type f -print
ffprobe -v error -show_entries stream=sample_rate,channels -of compact=p=0:nk=1 ./sessions/smoke/derived/asr/mic.wav
ffprobe -v error -show_entries stream=sample_rate,channels -of compact=p=0:nk=1 ./sessions/smoke/derived/asr/remote.wav
```

When testing a real call without headphones, the microphone track may also contain remote participants through speaker bleed. This is expected at the capture layer: MurmurMark records what reaches the selected microphone before any later echo cleanup or source separation.

## Real Task Recording

For real meetings, install the local wrapper once and use the one-command lifecycle:

```bash
murmurmark meeting --target-bundle system
```

Installation, configuration, `doctor --strict` and `self-test` belong to the one-time permission
check above and are repeated after an update or environment change, not before every meeting.

Stop capture with the first `Ctrl-C`. MurmurMark finalizes both raw tracks, runs the authoritative
batch pipeline, bounded local enrichment, safe suggested review and guarded finish. A second
`Ctrl-C` during processing preserves checkpoints and prints:

```bash
murmurmark meeting --resume sessions/<id>
```

The first authoritative handoff excludes optional Neural Echo candidate evaluation. Enrichment is
bounded by a recorded lifecycle budget and may be deferred without hiding the transcript. Final
`status` is `complete`, an executable recovery action, or `human_decision_required` with a bounded
item count and duration. The machine-readable details are in
`derived/meeting-lifecycle/report.json`; `report.md` is the readable view.

For bounded `meeting`, enrichment, report, suggested review and export share one optional deadline.
Initial speaker attribution now precedes this window and has its own five-minute limit. After the
optional window, a 30-second cache-only final refresh reconciles outcome; it never launches another
speaker model. A missing model or unfinished attribution remains an explicit warning, not a reason
to remove the available transcript.
Keep-only review no longer forces a fresh speaker pass: compatible cached labels are published with
a provisional disclaimer. `status`, `outcome` and `transcript --path-only` only read/verify this result.
Budget exhaustion preserves the review checkpoint and prints `deferred_budget_exhausted`; resume the
same session to continue optional work. A cache-only repair for an already processed session is:

```bash
.venv/bin/python scripts/reconcile-session-state.py "$SESSION" \
  --skip-review-rebase --cached-speakers-only
```

This refreshes profile/readiness/outcome without applying new review decisions or rerunning ASR.
The supervisor reserves up to five minutes (or `20%` when less time remains) for follow-ups after
enrichment. Those steps also stop at the shared deadline; the transcript remains available, unfinished
actions are listed in the lifecycle report, and `meeting --resume SESSION` grants a fresh bounded attempt.
The deferred pipeline admits the heavy Neural Echo selector only when its frozen maximum runtime
estimate fits after a `900s` reserve for review evidence. Otherwise baseline synthesis and selector
are marked skipped, and stronger audio/review work can consume the budget. Run
`murmurmark enrich "$SESSION"` explicitly when you deliberately want the full selector regardless
of the one-command lifecycle budget.

Post-capture work uses the `background` resource profile by default:

- the capture child keeps normal scheduling until both raw tracks are finalized;
- batch and enrichment run at `nice=20` under Darwin background scheduling;
- native numerical libraries are capped at three threads;
- primary mic/remote ASR runs sequentially instead of loading both tracks at once;
- live ASR is a single best-effort worker and cannot change capture priority.

Only one heavy batch/enrichment pipeline is admitted across the `sessions/` root. A second session
waits in the global FIFO processing queue and prints its current owner and position. The queue does
not own the recording lock, so another meeting may still start and durably capture raw audio. Pressing
`Ctrl-C` while waiting removes the queue ticket and prints the command needed to resume.

During transcription, `status` separates `primary_asr_chunks` from `asr_stage`. Completed primary
chunks do not mean the whole transcription step is complete: the reported
`post_primary_timeline_and_micro_asr` phase still includes timeline repair, bounded micro-ASR,
shadow comparison and final assembly. This observation lives in the pipeline so the qualified
transcriber file and its frozen SHA-256 remain unchanged.

Confirm the active settings with `murmurmark config print`. For a deliberate benchmark, bypass the
limits for one low-level run with:

```bash
murmurmark process "$SESSION" --resource-profile performance
```

For normal-priority applications to stay responsive while MurmurMark consumes otherwise idle CPU,
use the work-conserving profile:

```bash
murmurmark process "$SESSION" --resource-profile opportunistic
```

`opportunistic` keeps `nice=20`, does not apply `taskpolicy -b`, and retains the three-thread ceiling
and one heavy ASR worker. It can use that bounded budget more consistently than `background`, but
`background` remains preferable for live capture, low battery or limited charger power.

Do not make `performance` the normal meeting default: it is the only unlimited profile, restores the
old parallelism and can consume most CPU/GPU and charger headroom. A smaller cap can be set with
`--max-compute-threads N` or `processing.max_compute_threads` in the local config. For normal
profiles, legacy `0` and values above `3` are normalized to `3`.

Use the low-level `record -> inspect -> process` sequence only for diagnostics or older sessions.
The lifecycle contract and artifact paths are documented in
`docs/contracts/meeting-lifecycle.md`.

For the one-time implementation acceptance, validate the resulting session after the lifecycle
summary:

```bash
SESSION="sessions/$(date +%Y-%m-%d_%H-%M-%S)-meeting-soak"
murmurmark meeting --out "$SESSION" --target-bundle system --duration 30
murmurmark acceptance --live-session "$SESSION" \
  --require-meeting-lifecycle \
  --report /tmp/murmurmark-meeting-lifecycle.json
```

`acceptance --live-checklist` intentionally prints two gates. Use `live_recording_gate` for normal
real meetings. Treat `near_realtime_shadow_gate` as shadow evidence collection only: it starts with
`MURMURMARK_RUN_LIVE_CAPTURE_TEST=1 scripts/check-capture-regressions.sh` and must keep live
promotion blocked until live-vs-batch parity evidence is explicitly approved.
For a short lab run after the safety probe, use the normal recorder with the committed-PCM
experiment sidecar:

```bash
SESSION="sessions/$(date +%Y-%m-%d_%H-%M-%S)-live-evidence"
murmurmark record --out "$SESSION" --target-bundle system --duration 120 --experiment live-shadow-v1
# New conservative live turns appear in this terminal automatically.
# After recording stops:
murmurmark process "$SESSION"
murmurmark experiment status "$SESSION"
murmurmark experiment report "$SESSION"
murmurmark experiment compare "$SESSION" --experiment live-shadow-v1
murmurmark live evidence "$SESSION"
murmurmark live replay "$SESSION" --refresh
```

This command still writes the normal raw CAF session first. The live draft is shadow evidence and
must not be treated as final transcript while parity gates are red.

Near-realtime evidence has two paths. The old inline `--live-pipeline` path remains unsafe/lab-only
and must not be used for valuable meetings. The controlled experiment path keeps the normal raw
writer as the only source of truth and lets the sidecar consume committed PCM after raw write:

```bash
SESSION="sessions/$(date +%Y-%m-%d_%H-%M-%S)-live-lab"
murmurmark record --out "$SESSION" --target-bundle system --duration 120 --experiment live-shadow-v1
murmurmark process "$SESSION"
murmurmark experiment status "$SESSION"
murmurmark experiment report "$SESSION"
murmurmark experiment compare "$SESSION" --experiment live-shadow-v1
```

The runtime shape is:

```text
capture -> durable raw writer -> stable session
                    |
                    +-> nonblocking committed PCM queue -> live segmenter -> live ASR draft
```

The sidecar writes closed segment files into `derived/experiments/live-shadow-v1/audio/` and keeps
compatibility rows in `derived/live/segments.jsonl`. `derived/live/transcript.preview.md` updates
during the meeting and keeps only causal Target-Me candidates accepted by the remote-energy gate.
The fuller `derived/live/transcript.draft.md` is diagnostic evidence and may include rejected
candidate-only text. The batch transcript from raw CAF remains authoritative. The raw commit log is
still written as evidence and as a post-stop fallback; preview never reads still-open CAF files.

The recorder starts a read-only console watcher by default and prints new or materially revised
conservative timestamp blocks in the same terminal. Use `--live-no-console` for quiet recording.
An optional second terminal can attach with `murmurmark live watch "$SESSION"`; pass the explicit
path because `latest` is not stable during another recording. Use `--diagnostic-draft` only when
investigating all candidate evidence. The watcher also prints stage/chunk/lag changes and a periodic
heartbeat, so a stalled preview remains visible without repeatedly redrawing the whole transcript.
It is a separate fail-open process: failure or termination of the console view does not stop raw
capture or the live worker.
`murmurmark live evidence "$SESSION"` additionally checks
`derived/live/preview_snapshots.jsonl`: at least one non-empty snapshot must predate `ended_at` and
carry `recording_time_committed_pcm`. This is the proof that the visible preview was not rebuilt by
post-stop replay.

`murmurmark experiment compare ...` reads existing realtime artifacts only. If the recording-time
worker timed out and a diagnostic post-stop draft is useful, run
`murmurmark experiment recover-draft ...` explicitly. Recovery writes a separate fallback namespace
and cannot satisfy pre-stop parity gates.
`murmurmark live evidence "$SESSION"` is the per-session acceptance view. It writes a compact JSON
and Markdown verdict and distinguishes transport evidence from full transcript parity. After three
fresh sessions, refresh the corpus once with `murmurmark corpus live all --refresh`.
Use `murmurmark live replay "$SESSION" --refresh` to iterate without another recording. It writes a
policy matrix under `derived/live/replay-lab/`, keeps batch authoritative and accepts a candidate
only when local recall improves without extra remote leakage or blocking order errors. The same
report records why the current live chunk geometry can or cannot seed the batch ASR cache.
The default comparison computes only the required parity gates. Exploratory Target-Me profiles are
excluded because they can add several minutes on a long meeting and cannot change the authoritative
transcript. For a focused shadow experiment, materialize the selected policy explicitly:

```bash
POLICY=online_live_me_remote_overlap_filter_plus_target_me_possible_timeline_safe_audio_safe_union_local_speaker_boundary_shadow_live_boundary_split_retime_voice_activity_token_density_target_me_remote_gap_trim_micro_asr_v1
.venv/bin/python scripts/report-live-boundary-island-micro-asr-lab.py \
  --candidate-source target-me-remote-gap \
  --source-scope live
scripts/compare-live-batch.py "$SESSION" --lab-policy "$POLICY"
```

`--lab-policy` is repeatable. Use `--with-labs` only for deliberate full laboratory sweeps; it runs all
exploratory profiles and can take many minutes on a long meeting.

The completed Causal Local-Island Micro-ASR v2 remains an explicit-only corpus experiment. To
rebuild it for one of the bounded capture-safe sessions without rewriting previous shadows:

```bash
BASE=online_live_me_remote_overlap_filter_live_boundary_split_retime_causal_remote_energy_v1
CAND=online_live_me_remote_overlap_filter_live_boundary_split_retime_causal_remote_energy_local_island_micro_asr_v2

.venv/bin/python scripts/live-causal-local-island-micro-asr.py "$SESSION"
.venv/bin/python scripts/compare-live-batch.py "$SESSION" \
  --only-lab-policy "$BASE" \
  --only-lab-policy "$CAND" \
  --write-shadow-policy "$CAND"
```

Do not use this profile as the normal watch, transcript or export source. It is selected in the
focused corpus report only after every session passes missing-`Me`, remote-like-`Me`, order, token-F1
and review-burden gates. Batch transcript remains authoritative.

The completed remote-active v1 experiment is another explicit-only layer. Rebuild it only for a
bounded corpus session:

```bash
BASE=online_live_me_remote_overlap_filter_live_boundary_split_retime_causal_remote_energy_local_island_micro_asr_v2
CAND=${BASE}_causal_remote_active_me_separation_v1

.venv/bin/python scripts/live-causal-remote-active-me-separation.py "$SESSION"
.venv/bin/python scripts/compare-live-batch.py "$SESSION" \
  --only-lab-policy "$BASE" \
  --only-lab-policy "$CAND" \
  --write-shadow-policy "$CAND"
```

Inspect the causal evidence and focused corpus decision with:

```bash
jq '.' "$SESSION/derived/live/causal-remote-active-me-separation-v1/state.json"
less "$SESSION/derived/live/causal-remote-active-me-separation-v1/report.md"
jq '{status, summary, completion_checks, corpus_agreement}' \
  sessions/_reports/live-pipeline/causal_remote_active_me_separation_v1.json
```

The replay remains useful for reproducibility. Recording-Time Causal Me Recovery Integration v1
also runs the same layers automatically after each base live chunk is durable. The child persists
stage watermarks and content-addressed DSP/candidate/micro-ASR objects, so each cutoff processes only
new or invalidated suffix evidence. It is bounded, fail-open and diagnostic-only; `murmurmark live
watch` deliberately continues to show the normal conservative preview.

Inspect the recording-time shadow explicitly:

```bash
jq '.' "$SESSION/derived/live/causal-me-recovery-runtime-v1/worker_state.json"
jq '.' "$SESSION/derived/live/causal-me-recovery-runtime-v1/state.json"
jq '.incremental_runtime' "$SESSION/derived/live/causal-me-recovery-runtime-v1/state.json"
less "$SESSION/derived/live/causal-me-recovery-runtime-v1/transcript.shadow.md"
```

Missing files mean that the optional enrichment did not complete; they do not invalidate raw
capture or the base live draft. Reproduce the seven-session replay/runtime proof with:

```bash
.venv/bin/python scripts/report-recording-time-causal-me-recovery-runtime-v1.py \
  --run-paced-replay \
  --run-compare \
  --verify-warm-final
```

Use `--stride-chunks 1` when measuring the live `p95 <= 30s` latency gate. Larger strides validate
batched corpus throughput and must not be interpreted as per-cutoff live latency.

After `murmurmark process`, validate each fresh real-session proof with the strict recovery gate:

```bash
murmurmark live recovery-evidence "$SESSION" \
  --refresh \
  --strict \
  --min-sessions 1 \
  --max-recovery-final-lag-sec 0
```

The command fails unless capture and batch are healthy, the experiment avoided backpressure, the
incremental recovery worker completed without timeout, accepted final candidates have recording-time
evidence, and `final_live_lag_sec` is exactly zero. Recovery gets a bounded `30s` latest-cutoff drain
after capture stops; failure remains isolated from raw CAF and the authoritative batch transcript.
When three fresh sessions exist, run the aggregate gate:

```bash
murmurmark live recovery-evidence all \
  --refresh \
  --strict \
  --min-sessions 3 \
  --max-recovery-final-lag-sec 0
```

The aggregate accepts only date-named manager `1.1.0+` sessions with a completed recovery invocation
from the recording-time worker. Replaying an older session after stop cannot satisfy this freshness
gate. Its report is `sessions/_reports/live-pipeline/live_recovery_real_evidence_v1.{json,md}`.

Do not use the runtime profile as transcript, notes or export input. Batch remains authoritative.

Normal `process` keeps the stronger-audio-judge queue broad but bounded: cheap cleanup runs first,
the review pack is rebuilt from the residual transcript, and the judge decodes `mic_clean + remote`.
Use `--stronger-audio-judge-exhaustive` only when all four clip sources are needed for diagnosis.

Suggested review chooses source requirements per row. A quick confirmed row does not require another
four-source run merely because a different row needs text or local-recall review. The lifecycle's
cache-only policy remains in force; pending means that current evidence is insufficient, not that the
recording failed. Legacy evidence is refreshed against text, role, interval and clip hashes before
it can authorize another automatic decision.

For a deliberate word-boundary investigation (not part of the ordinary meeting recipe):

```bash
murmurmark audit stronger-audio-judge "$SESSION" --adaptive-sources --word-timestamps
murmurmark review suggested "$SESSION"
```

Word timestamps change decode settings and can require fresh inference. They are not enabled
automatically for an entire meeting. If a suggested apply reports
`stale_or_missing_suggestion_receipt`, rebuild with `review suggested` and inspect the refreshed
proposal. Do not bypass the check. Historical decisions can be inspected without changing the session:

```bash
.venv/bin/python scripts/audit-review-decision-evidence.py "$SESSION" \
  --out sessions/_reports/review-evidence-hardening/decision-audit.json
```

The current profile first trims strongly confirmed Target-Me spans to gaps between guarded live
remote turns, then runs short-window micro-ASR only for compact weak-text gaps. It publishes a
micro-ASR replacement only with local-source support and low remote similarity, and rejects text
already covered by a base `Me` turn. The generated draft is still shadow evidence; use the batch
transcript for notes and export.

The live worker now runs the causal past-only local-speaker path directly. It evaluates each chunk
using positive and remote-negative seeds from closed earlier chunks, then enrolls the current chunk.
Focused micro-ASR is limited to unpublished groups from chunk-level suppressed mic chunks. It first
uses remote-free gaps and then, only as a fallback, speaker-confirmed sliding windows. Inspect
its state and accepted/rejected candidates with:

```bash
jq '.' "$SESSION/derived/live/causal-target-me/state.json"
less "$SESSION/derived/live/causal-target-me/candidates.jsonl"
jq '.temporal_provenance, [.parity_gates.gates[] | select(.name | startswith("pre_stop"))]' \
  "$SESSION/derived/live/live_batch_comparison.json"
```

Replay the same causal logic over existing closed live chunks without touching raw capture or batch:

```bash
.venv/bin/python scripts/live-progressive-target-me.py "$SESSION"
.venv/bin/python scripts/compare-live-batch.py "$SESSION"
```

The runtime profile remains shadow-only. Corpus parity, not candidate count, decides whether it
improves local recall without increasing remote leakage or order risk.

Existing experiment sessions can still be analyzed without starting capture:

```bash
SESSION="sessions/<session-id>"
murmurmark experiment status "$SESSION"
murmurmark experiment report "$SESSION"
murmurmark experiment compare "$SESSION" --experiment live-shadow-v1
```

Use direct `record --experiment live-shadow-v1` for the current committed-PCM controlled evidence
path. `murmurmark live pilot --controlled-real` still guards the older pilot workflow with its
explicit unsafe escape hatch; keep that command for compatibility, not as the normal recorder.

If recording finished but post-stop processing was interrupted, resume the same evidence collection
without starting another recording:

```bash
SESSION="sessions/<session-id>"
murmurmark process "$SESSION"
murmurmark experiment status "$SESSION"
murmurmark experiment compare "$SESSION" --experiment live-shadow-v1
```

This is the canonical v1 path for Echo Guard work: ScreenCaptureKit writes separate `audio/mic/000001.caf` and `audio/remote/000001.caf` tracks, and later preprocessing works algorithmically from those two tracks. Do not use BlackHole, Loopback or `--remote-backend audio-input` for normal Echo Guard tests.

Legacy live-shadow recording is disabled by default:

```bash
MURMURMARK_ENABLE_UNSAFE_LIVE_PIPELINE=1 \
  murmurmark record --target-bundle system --live-pipeline --live-segment-sec 60 --live-overlap-sec 5
```

Do not use this as the normal meeting command. Older inline live segment writing could starve
ScreenCaptureKit audio delivery, which can leave the raw `mic` and `remote` tracks mostly silent.
Use `--experiment live-shadow-v1` for controlled sidecar evidence and the plain recording command
for production.

The supported experiment contract lives outside `derived/live`:

```text
derived/experiments/live-shadow-v1/
  experiment_manifest.json
  state.json
  events.jsonl
  report.json
  report.md
```

`derived/live` is compatibility storage for the current draft/chunk implementation. The experiment
contract is the stable status surface. It records `batch_authoritative: true`,
`promotion_allowed: false`, `raw_capture_affected`, recovery and comparison commands, raw seconds,
sidecar seconds and backpressure/disabled state. Check it after a pilot or failed sidecar run:

```bash
murmurmark experiment status "$SESSION"
murmurmark experiment report "$SESSION"
murmurmark experiment compare "$SESSION" --experiment live-shadow-v1
```

After batch processing, `derived/live/live_parity_session_report.md` explains whether the session can
count as a passing live comparison and lists the exact non-passing gates.

`murmurmark status "$SESSION"` prints the live worker, stage, captured/preprocessed/asr seconds, lag,
chunk count and final-reconcile status when these artifacts exist.

Each live segment has two timelines:

- `start_sec..end_sec`: the non-overlapping hard window that may be published for this segment.
- `clip_start_sec..clip_end_sec`: the copied audio clip passed to ASR, including overlap context
  before and after the hard window.

The default `--live-overlap-sec 5` is deliberately small: it gives Whisper boundary context without
letting adjacent segments publish the same words twice.

The final reconcile also writes `derived/live/live_asr_cache_report.json`. Check it when live mode
does not speed up post-meeting processing:

```bash
jq '.status, .reasons' "$SESSION/derived/live/live_asr_cache_report.json"
```

Common v1 reasons include `live_report_missing`, `raw_cache_already_exists`,
`segment_count_mismatch`, `asr_json_missing:remote:1`, `audio_prep_mismatch:mic:1`,
`window_duration_mismatch:1` and `overlap_after_mismatch:1`. They mean the live draft may still be
useful for orientation, but the final transcript should use normal batch ASR.

For a corpus-level live promotion check:

```bash
murmurmark corpus live all --refresh
less sessions/_reports/live-pipeline/live_corpus_gates_report.md
jq '.real_blocker_triage_summary' sessions/_reports/live-pipeline/live_corpus_gates_report.json
```

`--refresh` reruns `compare-live-batch.py` from existing derived live/batch artifacts before
aggregation, so the corpus report does not use stale gate JSON after live-parity logic changes.
It does not modify raw capture or the authoritative batch transcript.

To refresh one materialized profile instead of every laboratory profile:

```bash
POLICY=online_live_me_remote_overlap_filter_plus_target_me_possible_timeline_safe_audio_safe_union_local_speaker_boundary_shadow_live_boundary_split_retime_voice_activity_token_density_target_me_remote_gap_trim_micro_asr_v1
.venv/bin/python scripts/report-live-boundary-island-micro-asr-lab.py \
  --candidate-source target-me-remote-gap \
  --source-scope live
scripts/report-live-corpus-gates.py all --refresh --refresh-lab-policy "$POLICY"
```

The correct v1 outcome is normally `shadow_only_not_promotable`; promotion requires future gates for
capture safety, order risk, local recall, remote leakage, review burden and boundary speech. The
current comparison already measures the first practical version of those checks from live chunks
versus the selected batch transcript, including source-level `live_boundary_gate` suppression at
chunk edges. Boundary suppression now distinguishes safe resolved duplicates from unresolved
suppression with possible unique-word loss; only unresolved boundary suppression blocks the
chunk-boundary gate. Even so,
`promotion_allowed` must remain `false` until real
live-session coverage is broad enough and the corpus gates are intentionally promoted. While live is
quarantined, the report is evidence only. The command prints `recommended_next` and `next:` lines;
follow them only when they point to controlled pilot collection after full fail-open proof, or use
them to inspect the current blocker and return to the normal non-live `record -> process` path.
The Markdown report's
`Gate Issues` section lists the exact non-passing gates by session. `real_parity_dimensions` is the
promotion scope and counts only date-named real meeting sessions; diagnostic `_debug_*` and
`live-pilot-*` sessions stay visible for failure analysis but cannot satisfy real coverage.
After the full capture fail-open proof passes, also check `capture_safe_candidate_scope` and
`real_capture_safe_candidate_parity_dimensions`. This narrower slice includes only real,
meaningful, compared sessions whose capture safety and required artifacts already passed. It helps
separate remaining live parity blockers from older broken-capture evidence. It is still shadow-only:
`new_real_live_collection_allowed` must remain false until live promotion is explicitly approved.
If the full proof has passed, `controlled_real_live_pilot_allowed` may be true. That means a
future controlled Live Evidence run would be allowed only after capture isolation is proven again.
For now the runner refuses to start a new real live recording without
`--allow-unsafe-controlled-real-recording`; do not use that escape hatch for valuable meetings.
Use `next_focus` to see whether the next step is a candidate blocker or lab evidence.
`Parity Dimensions` keeps the full mixed audit view by capture safety, order risk, local recall,
remote leakage, review burden, notes readiness and chunk-boundary risk. `draft_text_recall` is
separate from `required_artifacts`: present live files are not enough if live draft text no longer
matches the authoritative batch transcript.
Start with `real_blocker_triage_summary` when deciding the next action. It groups real-session
blockers into actionable buckets such as batch review/readiness, missing artifacts, capture safety
risk, local recall gap, remote leakage and live draft drift. Treat it as diagnosis only: it does not
permit promotion or normal production live use.

Order/role reconciliation has a separate compact audit. Refresh the corpus report, then inspect the
effective blocker result:

```bash
murmurmark corpus live all --refresh
jq '.live_order_role_reconciliation' \
  sessions/_reports/live-pipeline/live_corpus_gates_report.json
less sessions/_reports/live-pipeline/live_order_role_reconciliation_v1.md
```

The 2026-07-14 seven-session scope classifies all `23` order rows and resolves the `15` previous
effective blockers without changing live turns. Raw matcher counters remain visible. A passing
effective order gate is therefore evidence that matcher/reference ambiguity no longer blocks the
candidate; it is not live-promotion approval. Local recall, remote leakage, review burden, notes
readiness and chunk-boundary gates still apply.
`objective_audit` is the compact checklist for the active near-realtime goal: real live sessions,
live-vs-batch comparison, required dimensions, batch-authoritative policy and promotion/collection
blocks. During quarantine it should keep `ready_for_live_promotion` and
`new_real_live_collection_allowed` false. `controlled_real_live_pilot_allowed` is a separate
evidence-collection flag and does not make live output authoritative.
It also checks `sessions/_reports/capture-regression/capture_regression_check.json`. A static
capture regression report proves the code shape and fixtures, but it cannot create live promotion
safety proof by itself. If full proof already exists, a later static check preserves it instead of
downgrading the operator state. Before any controlled Live Evidence run is allowed, run the full
local proof at least once:

```bash
MURMURMARK_RUN_LIVE_CAPTURE_TEST=1 scripts/check-capture-regressions.sh
```

The required proof status is `full_fail_open_proof_passed`; `static_only` keeps live collection
blocked.
If `capture_safety` is blocking, `objective_audit.next_focus` should be
`capture_safe_redesign_before_more_live_coverage`; do not treat missing passing coverage as a prompt
to collect more real live sessions.
In quarantine, `recommended_next` and `next:` should lead to triage, inspection or a controlled pilot
preflight. They should not print raw `record --live-pipeline` as the next action.

For live-parity promotion diagnostics, use the explicit strict gate:

```bash
murmurmark live gate
```

It refreshes the corpus report and exits non-zero while live capture is quarantined or until enough
real sessions have meaningful passing comparisons. Under the hood it runs:

```bash
murmurmark corpus live all --refresh \
  --min-live-sessions 3 \
  --min-compared-sessions 3 \
  --min-meaningful-compared-sessions 3 \
  --min-passing-compared-sessions 3 \
  --max-order-mismatches 0 \
  --max-missing-me-sec 0 \
  --max-remote-in-me-sec 0 \
  --max-boundary-duplicates 0 \
  --require-passing-gates \
  --fail-on-promotion
```

This command should fail whenever coverage is missing or any live parity gate is still warning,
failed or not evaluated. Do not satisfy it by hand-running `record --live-pipeline`; use
`murmurmark live pilot --controlled-real` only when `murmurmark live status` says controlled evidence
collection is allowed. Batch output remains authoritative until the gate and promotion policy pass.

Without `--duration`, recording continues until `Ctrl-C`. MurmurMark catches that explicit stop,
stops capture, closes audio files and writes `session.json`.

Run only one active `murmurmark record` process at a time. Do not start a safe recording in one
terminal and a live recording in another terminal for the same call. MurmurMark keeps a recording
lock and rejects a second concurrent capture before it creates another session.

`murmurmark meeting` runs capture in a short-lived child process. After `Ctrl-C`, that child closes
raw CAF, releases its ScreenCaptureKit/ReplayKit connection and exits before post-processing starts.
It is therefore safe to start the next meeting while the previous one is still being processed in a
different terminal. Multiple lifecycle supervisors may remain open, but their heavy post-capture
actions pass through one FIFO processing lease and do not compete for the three-thread background
budget. ScreenCaptureKit content lookup and stream start/stop are bounded; a missing
completion produces a startup failure and releases the recording lock instead of hanging forever.
For normal ScreenCaptureKit recording, the silent-track check is collected incrementally during raw
writes, so a long meeting does not add a second full CAF scan before that lock is released.
The lock is released as soon as `session.json` exists; unfinished Live Shadow finalization remains
best-effort work in the old session and does not reserve capture for the next meeting.
For live-vs-batch evidence, record once with `--experiment live-shadow-v1`; both paths consume the
same raw session.
If ScreenCaptureKit stops before `Ctrl-C`, MurmurMark tries to restart the capture stream and keep
recording into the same session. A successful restart is written to `events.jsonl` as
`capture.restarted`. Only one restart may be in flight: repeated stop/stall signals join it, while
meeting shutdown cancels and awaits it before writers close. For `stream_stopped`, MurmurMark does
not stop the already stopped stream and does not add the former fixed `500ms` delay.

New captures persist exact writer-observed gaps in `session.json.health.capture_gaps`. Inserted
silence preserves timestamps but has `captured_audio=false`; it cannot hide missing speech. Restart
provenance in `events.jsonl` separates MurmurMark software idle, ScreenCaptureKit start latency,
first mic/remote callbacks and first committed PCM. During `process`, the continuity audit uses
these native rows. Old sessions use the bounded raw-PCM scan. The report is shown by `status` and
`outcome`:

```bash
jq '{status, capture_complete, terminal_completeness_gate,
     screen_capture_restart_count, observed_gap_count, observed_gap_seconds,
     restart_provenance_status, restart_latency, partial_recommended}' \
  "$SESSION/derived/audit/capture-continuity/capture_continuity_report.json"
```

`capture_complete: false` means at least one source interval was not captured. Even a short gap
keeps the batch transcript usable as a partial artifact but blocks terminal completeness and adds a
warning to `murmurmark transcript --cat`. `partial_recommended: true` is the separate severe-loss
threshold. `restart_provenance_status: incomplete` is never interpreted as proof of continuity.
The audit never repairs, truncates or rewrites raw CAF.

For development-only restart evidence:

```bash
MURMURMARK_TEST_CAPTURE_RESTART_AFTER_SEC=8 murmurmark record \
  --out sessions/_capture-continuity-controlled \
  --target-bundle system \
  --duration 25

scripts/audit-capture-continuity.py sessions/_capture-continuity-controlled
```

Do not set `MURMURMARK_TEST_CAPTURE_RESTART_AFTER_SEC` for a real meeting.

Maintainers can inspect the product-level convergence map without rerunning meetings or mutating
their artifacts:

```bash
murmurmark corpus terminal-gate-v1 status
murmurmark corpus terminal-gate-v1 replay --write-snapshot
```

`TERMINAL_GATE_INSTRUMENT_READY` means the eight dimensions are reproducibly measurable. Check
`product_decision` separately; `NOT_READY` is an expected honest result while any row is bounded or
blocked. Use `all --refresh` only when intentionally freezing a new set of canonical reports.

ScreenCaptureKit can omit audio buffers during silence or source inactivity. MurmurMark preserves
the wall-clock timeline by inserting silence for timestamp gaps in the raw CAF tracks. If no
ScreenCaptureKit audio samples arrive at the start of recording, MurmurMark tries short restarts and
then finalizes the session as partial instead of waiting through a whole meeting. If restart fails
after a real stream stop, if the final written CAF tracks cover far less time than the wall-clock
recording, if both mic and remote tracks are effectively silent, or if a long recording contains only
sparse audio bursts, MurmurMark writes explicit health warnings and blocks normal processing.
`SIGTERM` and `SIGHUP` are also treated as unexpected stops rather than successful meeting ends.

The `sparse_capture` blocker means the raw CAF files may be long, but there is too little active
audio for a meeting transcript. This usually points to ScreenCaptureKit not delivering useful audio
for most of the session. Do not trust old derived transcripts from such a session.

Do not process a partial or all-silent session as a complete meeting; inspect it or start a new
recording. `murmurmark status SESSION` and `murmurmark next SESSION` point to
`murmurmark inspect SESSION` for these cases. The normal `murmurmark process` path refuses
unrecovered interrupted or silent captures unless `--allow-partial` is passed explicitly for
debugging.

Without `--out`, MurmurMark creates a fresh directory under `./sessions`, for example:

```text
recording until Ctrl-C -> ./sessions/<session>
```

Use that printed path for processing and export. For real meetings, the safer pattern is to set
`SESSION` before recording and pass it with `--out "$SESSION"`; then every later command uses the
same variable. If the terminal scrollback is gone, `murmurmark latest` prints a copyable
`SESSION="..."` assignment, but `latest` is unsafe when another terminal may have started a newer
session.

```bash
murmurmark process "$SESSION"
murmurmark status "$SESSION"
murmurmark next "$SESSION"
murmurmark acceptance --live-session "$SESSION" \
  --require-meeting-lifecycle \
  --report /tmp/murmurmark-live-session.json

# If readiness says review_first, follow the printed review command first.
murmurmark notes "$SESSION" --kind verdict
murmurmark notes "$SESSION"
murmurmark transcript "$SESSION"
murmurmark finish "$SESSION"
```

`--mic-backend voice-processing` and `--remote-backend audio-input` are experimental comparison modes. They are not the main product path and should not be used to judge the algorithmic subtraction problem unless the test explicitly says so.

After a successful guarded export, `meeting`/`finish` keep the selected text and structured
provenance. Automatic audio archival still waits at least 48 hours. Add `--keep-debug-artifacts` to
the original `meeting` command when raw capture, retranscription, preprocessing, audit, Live Shadow
or candidate audio may still be needed.

Each recording attempts to archive completed sessions at least 48 hours after capture ended once a
nonempty selected transcript exists. Both derived and raw audio are deleted even with pending
review and ample disk space. Text and JSON remain; audio cannot be recovered without a backup.
Pinned, debug, recent, failed and active sessions are preserved. With enough space, maintenance
starts after capture (up to 120 seconds). Only low reserve triggers synchronous recovery (15 seconds).
Busy or blocked work is deferred; no timer is installed.
The report is `sessions/_reports/retention-compaction/recording_storage_preflight.json`.
If free space remains below 50 GiB or 10% (whichever is smaller), `meeting` stops before capture.
The ordinary command needs no extra cleanup flag. Use `--keep-debug-artifacts` or a pin for audio
that must survive automatic archival; see the [retention contract](../contracts/retention-policy.md).

Older completed sessions can be compacted manually:

```bash
murmurmark retention compact plan "$SESSION"
murmurmark retention compact apply "$SESSION" --confirm-delete-derived-media
murmurmark retention compact verify "$SESSION"
```

To remove raw capture as well from old, unpinned sessions:

```bash
murmurmark retention compact plan all --mode transcript_only --older-than 7d --exclude-pinned
murmurmark retention compact apply all --mode transcript_only --older-than 7d --exclude-pinned \
  --confirm-delete-derived-media --confirm-delete-raw
murmurmark retention compact verify all --older-than 7d --exclude-pinned
```

This archive mode is irreversible. It preserves the selected transcript and structured evidence,
but the session can no longer be retranscribed or used for audio research.

Historical frozen policies can keep completed research sessions pinned after a newer corpus has
superseded them. Put reviewed retirements in a private
`sessions/_reports/<name>/retired_sessions.json` manifest. Keep currently useful exceptions in
`pinned_sessions.json`; explicit pins take precedence. Always run `plan` before `apply`.

For the normal path, expected `session.json` values are:

```json
{
  "capture_mode": "screencapturekit_system",
  "remote_audio": { "backend": "screencapturekit_audio" },
  "mic_audio": { "backend": "screencapturekit_microphone" }
}
```

For low-level capture or Echo Guard debugging, inspect the raw and derived audio explicitly:

```bash
murmurmark inspect "$SESSION"
murmurmark preprocess "$SESSION" --echo diagnostic
murmurmark preprocess "$SESSION" --echo clean --echo-engine local_fir
murmurmark inspect "$SESSION" --echo
murmurmark export-audio "$SESSION"
afplay "$SESSION/audio/mic/000001.caf"
afplay "$SESSION/audio/remote/000001.caf"
afplay "$SESSION/derived/preprocess/audio/mic_role_preview.wav"
afplay "$SESSION/derived/preprocess/audio/mic_role_masked_for_asr.wav"
afplay "$SESSION/derived/asr/mic.wav"
afplay "$SESSION/derived/asr/remote.wav"
```

If Echo Guard has already run, `derived/asr/mic.wav` is exported from
`derived/preprocess/audio/mic_for_asr.wav`. If cleanup was rejected, `mic_for_asr.wav` is the
prepared raw mic fallback.

If you need a fixed directory for a planned test, pass `--out` explicitly:

```bash
murmurmark record --out ./sessions/my-test --target-bundle system
```

MurmurMark refuses to write into a non-empty output directory.

Echo diagnostics are optional for the minimal capture workflow. They are useful when recording without headphones and you want to know whether remote audio probably leaked into the microphone track.

`local_fir` is the current recommended Echo Guard cleanup engine for real speaker-bleed sessions. It keeps raw CAF files untouched, writes a diagnostic clean mic, writes a role-selected mic for ASR, and keeps raw mic as fallback if the quality gate rejects the candidate. `linear_baseline`, `speexdsp` and `webrtc-apm` remain comparison engines. `speexdsp` requires Homebrew packages `pkgconf` and `speexdsp` when the helper has not been built yet. `webrtc-apm` requires `rust`, `meson`, `ninja`, `cmake` and `abseil` when the helper has not been built yet.

## Known Limitation

The current CLI uses ScreenCaptureKit as the working capture backend. The target Core Audio Process
Tap design remains documented in ADR-0001 and ADR-0008 as a future option for more precise
per-application capture.

## Verify Causal Double-Talk Recovery

This is a maintainer acceptance path, not a normal meeting command. It never modifies raw CAF,
normal preview or authoritative transcript.

```bash
CORPUS="sessions/_reports/live-pipeline/causal-double-talk-me-recovery-v1"

.venv/bin/python scripts/build-causal-double-talk-corpus.py --require-valid

.venv/bin/python scripts/replay-live-causal-me-recovery-runtime.py \
  sessions/2026-07-09_15-15-52 \
  --stride-chunks 1 \
  --max-captured-sec 300 \
  --output-dir sessions/2026-07-09_15-15-52/derived/live/causal-me-recovery-runtime-v1-double-talk-v1 \
  --verify-warm-final \
  --agreement-scope double-talk

.venv/bin/python scripts/report-causal-double-talk-me-recovery-v1.py \
  --runtime-replay sessions/2026-07-09_15-15-52/derived/live/causal-me-recovery-runtime-v1-double-talk-v1/paced_replay.json \
  --require-stable \
  --require-acceptance

jq '{summary, acceptance, manifest_contract, lab_evidence, completion_evidence, runtime_acceptance, frozen_inputs}' \
  "$CORPUS/recovery_report_v1.json"
```

The accepted v1 result is `16/16` stable outcomes, `4` recovered rows / `11.56s`, missing `Me`
`1657.89s -> 1639.73s`, remote-like `Me=108.42s`, order blockers `0`, runtime p95 `23.473s`, final
lag `0`, and no changed frozen input hashes. Use `--refresh` on the corpus builder only for an
intentional new corpus version; ordinary verification must remain immutable.

The completion audit must additionally report four residual families, `161` evaluated views,
explicit reasons for all rejected views, strict evidence on every accepted candidate and
evaluation-only boundary evidence on every recovered row.
