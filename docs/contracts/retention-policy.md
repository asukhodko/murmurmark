# Retention Policy Contract

Retention policy defines what MurmurMark may keep, export or delete after a
session has been processed.

The default posture is conservative:

- raw audio stays local;
- raw audio is never copied into export bundles;
- external providers are disabled;
- raw deletion is limited to explicit archival and the documented automatic retention paths below;
- completed primary-ASR PCM windows may be removed without export; broader compaction has separate gates.

## Policy File

Tracked example:

```text
examples/retention-policy.local-first.json
```

Schema: `murmurmark.retention_policy/v1`.

```json
{
  "schema": "murmurmark.retention_policy/v1",
  "name": "local_first_keep_raw",
  "raw_audio": {
    "after_successful_export": "keep",
    "delete_requires_confirmation": true
  },
  "derived_artifacts": {
    "default_action": "keep"
  },
  "exports": {
    "default_out_dir": "exports/private",
    "copy_raw_audio": false,
    "include_json": true
  },
  "external_providers": {
    "allow": false,
    "require_payload_manifest": true
  },
  "audit": {
    "write_events": true,
    "content_free": true
  }
}
```

`raw_audio.after_successful_export` currently supports:

- `keep`;
- `delete`.

`delete` is honored only when all of these are true:

- command mode is `apply`;
- `--confirm-delete-raw` is present;
- export manifest exists;
- export manifest schema is `murmurmark.export_manifest/v1`;
- export status is `exported` or `exported_with_warnings`;
- export manifest has no blockers.

## Plan

Command:

```bash
murmurmark retention plan SESSION
```

Output:

```text
SESSION/derived/retention/retention_plan.json
```

Schema: `murmurmark.retention_plan/v1`.

The CLI also prints a human-readable summary with:

- plan path;
- mode, derived retention status, raw-audio file count and planned action counts;
- `can_apply` and `applied`;
- export manifest path, success flag, status/reason and audit-log paths when known;
- warnings and the next safe command.

The JSON plan is the authoritative artifact; the CLI summary is only a handoff view.

The plan records:

- selected policy;
- export manifest status;
- raw audio files, bytes and SHA-256 hashes;
- planned action per raw file;
- external provider policy;
- warnings;
- whether the plan can be applied;
- `recommended_next`, `next_commands` and `open_commands` for the next retention/export step.

If an export manifest is present, the plan treats it as successful only when the manifest belongs to
the same session. A stale or mismatched `exports/private/<session>/export_manifest.json` is reported
as `export_manifest_session_mismatch` and cannot unlock retention payload or raw-audio deletion.

Plan mode never deletes files.

## Provider Payload Manifest

Command:

```bash
murmurmark retention payload SESSION
```

Output:

```text
SESSION/derived/retention/provider_payload_manifest.json
```

Schema: `murmurmark.provider_payload_manifest/v1`.

The manifest is an inventory and gate. It does not send data.
The CLI summary prints the manifest path, status, provider, payload counts, `sends_data`,
`raw_audio_included`, blockers/warnings and a reminder to inspect the manifest before any
external handoff.

Default local-first policy produces:

```json
{
  "schema": "murmurmark.provider_payload_manifest/v1",
  "status": "blocked",
  "blockers": ["external_providers_disabled_by_policy"],
  "payload_files": [],
  "raw_audio_included": false,
  "sends_data": false
}
```

If a policy enables external providers and the export manifest is successful,
the manifest lists candidate payload files from the export bundle with bytes,
SHA-256 hashes and content classes. Raw audio files are always blockers in v1.

Required fields:

```json
{
  "schema": "murmurmark.provider_payload_manifest/v1",
  "status": "ready_for_review",
  "provider": "provider-name",
  "purpose": "reviewed_export_handoff",
  "policy": {
    "external_providers": {
      "allow": true,
      "raw_audio_allowed": false,
      "require_payload_manifest": true
    }
  },
  "export_manifest": {},
  "blockers": [],
  "warnings": [],
  "candidate_files": [],
  "payload_files": [],
  "payload_file_count": 0,
  "payload_bytes": 0,
  "raw_audio_included": false,
  "sends_data": false,
  "recommended_next": "less SESSION/derived/retention/provider_payload_manifest.json",
  "next_commands": [
    {
      "id": "inspect_payload_manifest",
      "command": "less SESSION/derived/retention/provider_payload_manifest.json"
    }
  ],
  "open_commands": [
    {
      "id": "open_provider_payload_manifest",
      "command": "less SESSION/derived/retention/provider_payload_manifest.json"
    }
  ]
}
```

`status: ready_for_review` means the payload inventory is policy-compatible.
It is not approval to upload automatically.

`provider_payload_manifest.json` is also self-guiding: `recommended_next` points to inspecting the
manifest before any external handoff, `next_commands` contains that inspection command, and
`open_commands` links the payload and export manifests.

The payload manifest applies the same session-match check to the export manifest before inventorying
files for an external provider.

## Apply

Command:

```bash
murmurmark retention apply SESSION --policy ./policy.json --confirm-delete-raw
```

Apply mode may delete raw CAF files only when the plan says `can_apply: true`.
It never deletes derived transcript, notes, review or export files in v1.

## Derived Media Compaction

### Lightweight Meeting Cleanup

`meeting` performs a best-effort working-set cleanup when it reaches `ready` or
`ready_with_review`, including when review blocks export. This is distinct from `finish`
archival and does not delete raw audio. No extra user command is required.

The v1 allowlist is deliberately narrow: only regular
`derived/transcript-simple/whisper-cpp/raw/chunks/{mic,remote}/NNNN_NNNNNNs.wav`
files from completed primary-ASR tracks. Before unlinking a window, the worker verifies its
strict cache entry, the retained source SHA-256 and byte-exact reconstruction of the window's PCM.
It preserves prepared ASR inputs, every inference JSON/cache entry, micro-ASR clips,
review audio, echo fallback snapshots, live evidence, transcript publications and review decisions.
It does not scan arbitrary temporary directories or prune unknown files.

Recovery proofs are persisted before deletion in `derived/retention/working_set_cleanup.json`
(`murmurmark.meeting_working_set_cleanup/v1`). A missing chunk is accepted by the cache audit
only when that proof and the current retained source reconstruct PCM that passes the unchanged
strict cache validator. Missing or changed audio/JSON/identity fails validation; a receipt alone
is not evidence. Normal resume can use the combined ASR cache; a chunk-level rebuild recreates
WAV windows and can reuse the saved inference without calling the model again.

Cleanup runs under the owning lifecycle lock, the compaction lock and a nonblocking processing
lock. It skips active pipelines, unfinished capture, missing transcripts/raw, pinned or debug
sessions, noncanonical output directories and symlinked paths. Failed/interrupted lifecycles
do not clean up. The cooperative budget is 15 seconds, checked between file operations;
partial progress is resumable. Contention, interruption or cleanup failure cannot invalidate
the transcript or approve export. The lifecycle prints `working_set_cleanup` separately from
`derived_compaction`, including status and reclaimed bytes, and accounts for cleanup time.

This only reduces disposable working copies. Raw, review and experimental evidence are covered
by the separate age-based startup archival below. Use `--keep-debug-artifacts` to preserve the
whole working set from automatic cleanup.

### Explicit Session Compaction

Session compaction has two explicit modes:

```bash
murmurmark retention compact plan SESSION
murmurmark retention compact apply SESSION --confirm-delete-derived-media
murmurmark retention compact verify SESSION
```

```bash
murmurmark retention compact plan SESSION --mode transcript_only
murmurmark retention compact apply SESSION --mode transcript_only \
  --confirm-delete-derived-media --confirm-delete-raw
murmurmark retention compact verify SESSION
```

Output:

```text
SESSION/derived/retention/derived_compaction.json
SESSION/derived/retention/derived_compaction.md
```

Schema: `murmurmark.derived_compaction/v1`.

Mode `keep_raw` removes regular media files with an allowlisted audio suffix below
`SESSION/derived/`. It preserves:

- all files below `SESSION/audio/`;
- `session.json`, `events.jsonl` and pipeline metadata;
- selected transcript, notes and quality verdict;
- review decisions, readiness, outcome and retention artifacts;
- every JSON, JSONL and Markdown provenance artifact.

Mode `transcript_only` performs the same derived-media cleanup and additionally deletes only the
raw mic/remote paths declared by `session.json`. It preserves their path, size and capture metadata
in `session.json` and their pre-deletion identities in `derived_compaction.json`. Apply requires the
two independent confirmations `--confirm-delete-derived-media` and `--confirm-delete-raw`.
Verification requires those raw paths to remain absent while retained outputs still match their
recorded hashes.

Compaction is allowed only when capture is finalized, no recording or lifecycle lock is active,
pipeline state is not `running`, raw files declared by `session.json` still exist with their
expected sizes, and a selected transcript exists. The implementation does not follow symlinks and
rejects any candidate whose resolved path leaves `SESSION/derived/`.

The manifest records candidate count and bytes, summaries by subtree and extension, raw and selected
output identities, inventory fingerprint, blockers, warnings, applied totals and verification
result. It does not hash every rebuildable audio copy because that would reread hundreds of
gigabytes before deleting data already reproducible from raw.

Bulk mode accepts `all`, `--older-than 7d` and `--exclude-pinned`. Frozen-corpus, split, baseline,
immutable hard-test and `pinned_sessions.json` manifests under `sessions/_reports/`, plus explicit
pin files, provide the pinned session set. A private archive manifest uses schema
`murmurmark.pinned_sessions/v1` and may list session IDs or `sessions/<id>` paths. This protects
experiments without exposing private IDs in tracked files. Pinned sessions require
`--include-pinned` before manual compaction.

Completed experiments may leave immutable historical policies that still name their source
sessions. A private `sessions/_reports/**/retired_sessions.json` overlay with schema
`murmurmark.retired_sessions/v1` removes those automatic historical pins without editing the frozen
policy. An explicit `pinned_sessions.json` or `--pin-file` always wins over retirement. Retirement
only makes a session eligible for the normal transcript and lifecycle checks; it never bypasses
them. Every `plan` and `verify` refreshes the reported pin state from the current manifests, including
sessions compacted before they were pinned.

Recording-start and post-meeting cleanup use the same precedence: project policies are automatic
sources, not explicit pin overrides. A retirement overlay therefore applies to historical policy
references in every cleanup path; an actual `pinned_sessions.json` or `--pin-file` still wins.

After successful guarded export, `murmurmark finish` defers automatic audio archival until at
least 48 hours after capture ends. A missing end time does not expire. This also applies when
`meeting` calls `finish`. A previously promoted frozen profile becomes ineligible for
fresh automatic selection after its raw/working evidence is intentionally compacted. The preserved
profile outputs and frozen corpus report remain auditable, while runtime selection fails open to a
currently verifiable profile. Corpus regression checks accept this state only when the
`transcript_only` manifest is verified, raw deletion is recorded, and retained outputs still match.
Both commands accept:

```bash
--keep-debug-artifacts
```

This flag skips automatic compaction for sessions retained for retranscription, corpus work, audio
or pipeline investigation.
Each recording checks free space first. Routine maintenance starts after capture is running.
Eligible sessions must be complete for at least 48 hours from `ended_at`/`stopped_at`. The mode is `transcript_only`:
derived audio and declared raw mic/remote files are deleted irreversibly once a nonempty selected
transcript is available. Pending review and blocked export do not prevent this age-based archival;
text, JSON provenance and review decisions remain, but subsequent audio review/ASR needs a backup.
There is no scheduled service. No new recording means no automatic age-based deletion.

For a recorded pipeline state, `passed` (the batch runner's success status), `completed` and
`deferred_budget_exhausted` are eligible; all other archival checks still apply.
Pinned, debug, recent, failed, interrupted and active sessions are excluded. Invalid pin/state files,
unknown completion time, missing transcripts/raw or unsafe paths prevent deletion. Candidate checks
are repeated while holding nonblocking processing and lifecycle locks; busy work is deferred.
The compactor persists its inventory before unlinking files and verifies retained outputs afterwards.
For a published reading view, `transcript_only` first verifies its exact generation with audio
still present, then records the generation and the SHA-256 of its pointer, JSON, Markdown and
present source/review inputs in the canonical session receipt. Empty review files must remain
empty and present. If this check fails, it leaves the audio in place. After archival,
`transcript` can read that same publication; it does not certify speaker identities or unblock export.

For supported v1 predecessors, the verifier uses the installed code to rebuild the saved view
in memory from the selected source and current queue, retaining the original implementation
metadata. Both outputs must match byte for byte. It checks the outcome link, profile, gates,
speaker resolution and source hashes. A legacy provisional publisher is accepted for storage
only after checking the exact referenced evidence, never by choosing another candidate.
Explicit absence of evidence can preserve an unavailable result without labels, never a speaker.
Unknown implementations, stale decisions, changed evidence or incomplete queues block archival.
See [archive compatibility](../project/2026-12-21-archive-compatibility.md).

Below the minimum reserve only, synchronous recovery gets at most 15 seconds and the recorder
rechecks free space. Routine maintenance has a 120-second limit and stops with the recorder.
The queue checkpoints the attempted session before verification and rotates past it on restart.
A blocked verification defers another attempt for up to one hour or until the tracked publication,
outcome, review or lifecycle metadata changes. Scheduling hints never grant deletion permission.
The worker repeats pin discovery, eligibility, generation and retained-output checks under processing,
lifecycle and compaction locks. An interrupted attempt is re-evaluated. A pending receipt can be
verified without further deletion when all planned media is already absent; partial raw loss
requires inspection. Automatic cleanup only operates in
the canonical sessions directory; it does not follow a symlinked root or clean arbitrary outputs.

`sessions/_reports/retention-compaction/recording_storage_preflight.json` records the last completed run,
policy `transcript_only_after_48h`, cleanup status, per-session actions and free space before/after.
Below `min(50 GiB, 10% of volume)` after cleanup, recording is refused. Below the recommended
`min(100 GiB, 20% of volume)` reserve, it warns and proceeds. Errors/busy locks do not block capture
when the minimum reserve remains available. This does not monitor disk space during recording.
`--keep-debug-artifacts` protects automatic cleanup, not an explicit manual bulk compaction;
use a pin to also protect against manual `--exclude-pinned` commands.

### Lossless Maintenance

`murmurmark retention maintain plan|apply archive|pins|corpus` optimizes physical storage
on macOS without changing the paths or file bytes that readers, reviews and test fixtures use.
For a single archived or pinned session add `--session <directory-name>`. Plan is read-only.
Apply runs at low priority and writes counts under `sessions/_reports/retention-compaction/maintenance/`.
Reports distinguish allocated bytes saved by compression from logical bytes shared by APFS clones;
do not add both to an observed change in free space.

- **archive:** requires a verified `transcript_only` receipt, missing archived raw, and a capture
  at least 48 hours old. Selected Markdown remains directly available. Large JSON/JSONL files in
  `derived/{preprocess,transcript-simple,transcript-rich}` use transparent filesystem compression.
  The preflight can spend up to half a second of spare budget on a newly archived session;
  use `maintain apply archive` for a backlog. No archive extraction or ASR is needed.
- **pins:** whole-session pins remain in force for audio deletion. A private
  `derived/retention/artifact_pin.json` can specify exactly which files may change storage:
  `{"schema":"murmurmark.artifact_pin/v1","session":"<directory-name>","keep":{"<relative path>":"<sha256>"},"pack":{"derived/preprocess/<trial>.wav":"<sha256>"}}`.
  Its presence also protects the session from ordinary bulk and explicit whole-session compaction.
  Unlisted files, raw, review evidence and the files in `keep` are never replaced. With no custom
  policy, an already pinned session with a frozen echo-promotion report can pack only its fingerprinted
  candidate WAVs; its selected WAV must match. Exact twins can share blocks, unique samples are
  compressed losslessly when beneficial. A malformed pin gives no permission to delete.
  To omit an exact primary-ASR PCM window, explicitly list it under
  `"rebuildable":{"<relative chunk.wav>":{"source":"<relative prepared WAV>","sha256":"<whole-file SHA-256>"}}`
  and pin the source in `keep`. The cache must validate both the original and a regenerated
  window, including its full-file hash. The recovery receipt is durable before unlink. To
  rematerialize those windows without inference: `murmurmark retention maintain restore pins --session <id>`.
- **corpus:** only fingerprinted WAVs in Target-Me identifiability publications at least 48 hours
  old are candidates. The active pointer and every generation remain intact. Equal files keep
  separate inodes and independent future writes; no hard links are introduced.

Replacements are staged on the same filesystem, hash-verified against the original and atomically
renamed. Unsupported storage, unsafe links or changed evidence never authorize deleting the original.

Re-running `murmurmark process SESSION` may recreate derived media. A later compaction plan scans the
current filesystem and can return the session to thin storage.

Bulk summary output:

```text
sessions/_reports/retention-compaction/derived_compaction_report.json
sessions/_reports/retention-compaction/derived_compaction_report.md
```

Schema: `murmurmark.derived_compaction_report/v1`.

## Audit Events

Destructive actions append content-free events to:

```text
SESSION/derived/retention/retention_audit.jsonl
```

Schema: `murmurmark.retention_audit_event/v1`.

Example:

```json
{
  "schema": "murmurmark.retention_audit_event/v1",
  "created_at": "2026-06-27T00:00:00Z",
  "session_id": "2026-06-26T14-31-17Z_170c89",
  "action": "delete_raw_audio",
  "path": "audio/mic/000001.caf",
  "source": "mic",
  "bytes": 123456,
  "sha256": "abc...",
  "reason": "policy_delete_after_successful_export"
}
```

Audit events must not contain transcript text, notes, speaker names or audio
content.

Derived compaction writes one content-free summary event per apply/verify operation with schema
`murmurmark.derived_compaction_audit_event/v1`. It contains counts, byte totals, inventory
fingerprints and failure reasons, not one row per deleted audio file.

## Reading Archived Attribution

For a previously selected coverage-v3 transcript, the CLI may use
`verify-archived-speaker-selection.py` after `transcript_only` compaction. This
read-only path requires a successful compaction receipt retaining the exact
speaker Markdown, unchanged text and JSON evidence, and the original promoted
policy. Only the intentionally deleted remote WAV may be missing from coverage
inputs. Partial receipts, changed evidence and unrelated selector failures do not
qualify. The CLI warns that audio has been archived and cannot be audited again;
this path does not promote new speaker evidence or relax guarded export checks.

A new `keep_raw` receipt can preserve the same reading path: before removing the derived
remote WAV, the compactor must verify the live speaker selection and record that WAV's exact
path, size and SHA-256. Afterward the reader requires this binding, the remaining raw files
at their declared sizes, and the unchanged selection and coverage evidence. A legacy
`keep_raw` receipt without proof cannot qualify as current evidence. This does not create
attribution for a session whose selected transcript was aggregate.

Separately, [historical reading](transcript-publication-read-view.md#reading-a-committed-publication-after-an-upgrade)
can show an already committed file when its integrity and review state still match. This
does not validate acoustic evidence, authorize another deletion, or change the 48-hour
minimum, pins, debug protection or any eligibility check.
