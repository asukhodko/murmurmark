# Meeting Cheat Sheet

Updated: 2026-12-21

## Update A Packaged Release

```bash
shasum -a 256 -c murmurmark-<version>-<commit>.tar.gz.sha256
tar -xzf murmurmark-<version>-<commit>.tar.gz
cd murmurmark-<version>-<commit>
./install.sh --python /absolute/path/to/python3
export PATH="$HOME/.local/bin:$PATH"

cd "$HOME/murmurmark-workspace"
export MURMURMARK_PYTHON=/absolute/path/to/python3
murmurmark doctor --strict
murmurmark self-test
```

## Update A Developer Checkout

```bash
cd murmurmark
git pull
source .venv/bin/activate
scripts/install-local.sh
export PATH="$HOME/.local/bin:$PATH"

murmurmark config init
murmurmark doctor --strict
murmurmark self-test
```

## Ordinary Meeting

```bash
murmurmark meeting --target-bundle system
```

Stop recording with `Ctrl-C`. Keep the terminal open while processing continues. The final block
prints the selected transcript and whether manual review remains.

`transcript_available` is the first batch text. If `attributed_transcript_available` follows,
open that path in a second terminal to read the first verified version with speaker labels.
`provisional` means some assignments are uncertain. The final selection can change; use
`murmurmark transcript "$SESSION" --cat` after processing. Neither message clears review.

Ordinary reading shows session-local labels such as `remote_speaker_01` when available.
`remote_speaker_unknown` means the speaker of that turn is uncertain. `Colleagues` is the
role-only fallback. No extra `--rich` command or model run is required.

The first authoritative result does not wait for optional Neural Echo enrichment. If its budget is
exhausted, the summary records `deferred_work` and still returns the baseline result. A terminal
`human_decision_required` line includes the exact bounded item count and seconds; inspect
`derived/meeting-lifecycle/report.md` rather than rerunning `status` in a loop.

If enrichment exhausted its budget, the printed `meeting --resume` command retries it with a fresh
budget. Successful enrichment or review automatically reconciles the selected profile, speaker
attribution, readiness, outcome and the remaining review queue. No separate internal refresh
commands are required.

Automatic review uses existing evidence and a prepared preview; it does not rerun judges during apply.
Preview closure is a projection, not a completed review or export approval. For explicit diagnostics:

```bash
murmurmark review suggested "$SESSION" --skip-targeted-judge --skip-target-me
murmurmark review suggested apply "$SESSION" --prepared-only
```

Use the same explicit session path for both commands. A stale-preview error requires a fresh preview,
not `--force-asr`. Stronger-judge run records remain under
`derived/audit/audio-review-pack/faster_whisper_judge_runs/`; they measure that judge only, not all ASR.

Run `meeting` as the foreground command by itself. Do not paste the status/transcript command block
into that terminal while capture or processing is still active: the shell buffers that input and may
execute it later against an incomplete or different lifecycle. Wait until `meeting` returns, then run
read-only accessors if they are still useful.

The setup checks above are repeated after an update or environment change, not before every
meeting.

After capture is finalized, a new meeting may be started in another terminal even while this one is
still being processed. MurmurMark releases ScreenCaptureKit before post-processing. Processing
sessions may coexist; any second simultaneous active recording is forbidden.

If `meeting` exits with an error before it prints a final result, stop there. Do not run a pasted
tail of `status`, `outcome`, `notes` and `transcript` commands against that path: a failed startup
does not have `session.json`. MurmurMark now bounds ScreenCaptureKit startup and releases the
recording lock on this path.

## Meeting With Live Shadow

```bash
murmurmark meeting \
  --target-bundle system \
  --experiment live-shadow-v1
```

The live draft is advisory. Batch processing after `Ctrl-C` remains authoritative.

## Resume Processing

If processing was stopped with a second `Ctrl-C`, use the exact command printed by MurmurMark:

```bash
murmurmark meeting --resume sessions/<session-id>
```

Resume does not start another recording.

After `ready` or `ready_with_review`, `meeting` automatically removes reproducible primary-ASR
WAV windows, independently of export. The summary shows `working_set_cleanup`. This light cleanup
keeps raw CAF, review audio, prepared inputs and ASR JSON caches; pins and `--keep-debug-artifacts`
disable it. A busy processing lock or exhausted cleanup budget is harmless and may leave some files.
Successful `finish` archival is broader and can delete raw only after 48 hours; see the
[retention contract](../contracts/retention-policy.md). No extra cleanup commands are needed per meeting.

Each new recording also attempts to archive eligible sessions at least 48 hours after capture ended, even
with pending review and ample free space. Raw and derived audio are deleted; transcripts, JSON and
review decisions stay. Pins and persisted `--keep-debug-artifacts` protect automatic cleanup.
There is no timer: the next recording start triggers it. Busy work and a partial cleanup budget
defer remaining sessions until a later start. Keep or pin audio needed for further development.

Normally archiving starts after capture. Below minimum reserve recovery gets 15 seconds before
the disk check is repeated. For slow starts compare `elapsed_sec.storage_preflight` and
`elapsed_sec.capture_startup` in the meeting report. Inspect the last completed maintenance run:

```bash
jq '{created_at,status,elapsed_sec,budget_sec,candidate_session_count,checked:(.sessions|length),
     blocked:[.sessions[]|select(.status=="blocked")|{session_id,blockers}]}' \
  sessions/_reports/retention-compaction/recording_storage_preflight.json
```

A blocked archive is skipped on subsequent attempts until tracked inputs change or the retry
delay expires. Inspect `recording_storage_queue.json` in the same directory for the cursor.
After a supported update MurmurMark automatically checks whether the saved JSON and Markdown
can be reproduced. A successful check alone does not override pins, debug mode or the 48-hour window.
`read_view_inputs_changed` means the saved publication no longer matches its inputs, for example
after a review edit. Inspect the selected transcript, outcome and review queue before republishing.
`read_view_speaker_unverified` or `read_view_implementation_unknown` means the evidence or
publisher could not be verified. `read_view_unexpected_speaker` means a supposedly unattributed
publication contains speaker assignments. Keep the audio. Do not edit hashes or remove the pointer.

After an update or audio cleanup, start with `murmurmark transcript "$SESSION" --cat`.
If only the earlier verified file is available, all forms warn on stderr. The summary shows
`publication: historical` and `current_evidence: false`. Use `outcome` for the current review
and export decision. There is no need to run `meeting --resume` or install a model for reading.

To inspect a particular preserved provisional version separately:
`murmurmark transcript "$SESSION" --historical --cat`. The generation digest is on stderr.
Add `--generation SHA256` for a specific saved receipt. This does not select or export it.

For existing archives, `murmurmark retention maintain plan archive` lists totals without writing.
Use `murmurmark retention maintain apply archive` to compress large JSON diagnostics without
changing the paths or bytes of transcripts or deleting additional audio.

## Open The Result

The final lifecycle summary already prints the paths. The low-level accessors remain available:

```bash
SESSION="sessions/<session-id>"

murmurmark status "$SESSION"
murmurmark outcome "$SESSION"
murmurmark transcript "$SESSION"
murmurmark notes "$SESSION"
murmurmark transcript "$SESSION" --cat
```

## Low-Level Recovery

Use this only for sessions recorded before `meeting` or for stage diagnostics:

```bash
SESSION="sessions/<session-id>"

murmurmark inspect "$SESSION"
murmurmark process "$SESSION"
murmurmark enrich "$SESSION"
murmurmark report "$SESSION"
murmurmark next "$SESSION"
murmurmark finish "$SESSION"
```

Do not add `--force-asr`, `--allow-partial` or `--full` to the ordinary path.

For corpus-level lifecycle diagnostics:

```bash
murmurmark corpus lifecycle all --require-frozen-inputs --require-passing-gates
```
