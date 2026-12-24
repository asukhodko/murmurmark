# Reliable Transcription Route

Status: active product route; durable capture, one-command processing, evidence handoff and guarded
export are complete. Speaker-Preserving Neural Echo v2.17 is the compatible production pre-ASR
baseline. The neural separation experiment stopped before dev on unreliable Target-Me presence
evidence. Local reference alignment is a separate, unqualified hypothesis. Remote Speaker Coverage v3 is promoted with `93.9312%` attributable
remote speech, strong private-reference precision and exact v2-label/word conservation. Residual
Evidence v4 closed with a measured `DO_NOT_PROMOTE`; Speaker-Resolved Transcript Default v1 is
promoted. Lexical Accuracy Reference Corpus v1 closed `REFERENCE_INSUFFICIENT` after measuring the
exact 67-word digital subset at WER/CER `0`. Independent WavLM evidence recovered 53 words /
`23.357s`, missed both coverage gates and closed `DO_NOT_PROMOTE`. The blind residual corpus froze
278 items but closed `REFERENCE_INSUFFICIENT` with 0/53 direct proposal labels. Controlled Remote
Speaker Truth Lab v1 qualified the Coverage v3 control and rejected the WavLM candidate on exact
hard truth. Duration-Aware v2 preserved precision but failed blind hard-v2 recall and boundary gates.
Segment-Context v1 also failed blind hard-v3 boundary, identity and open-set gates. Error
Decomposition v1 measured identity as the dominant axis (`0.351382` gain versus `0.063882` boundary
and `0.036364` overlap/open-set). Stronger Remote Speaker Identity Backend Qualification v1 then
promoted ECAPA only as a lab candidate after hard-v4 F1 `0.948042`, known recall `0.947368`,
precision `1.0`, zero open-set false attribution and exact word conservation. Its real-session shadow
then closed `DO_NOT_PROMOTE_REAL_IDENTITY`: 156 words / 211.100 seconds were proposed, but word
recovery `0.183314` and independent machine-reference precision `0.878788` missed frozen gates.
Shadow Error Decomposition selected interval purification: 93/214 failures and `201.273504s`.
The fixed crop then closed `DO_NOT_ADVANCE` after 2 new words / `4.154556s` and one new reference
error. Session-Local Remote Speaker Enrollment Hardening v1 then closed `DO_NOT_ADVANCE`: 11 new
acceptances, five removed controls and only 4/83 target failures recovered. Direct Truth Seed and
Blind Review are complete: 33 primary and 8 repeat answers, consistency `0.875`. Direct adjudication
then kept Coverage v3 after 3 correct gains, 2 lost correct controls and unsafe accepts 8 -> 13.
Enrollment Purity and Abstention Hardening v2 kept Coverage v3: 7/14 profiles qualified and no
identity was added. Homogeneous enrollment, stronger representations and temporal clustering then
closed without promotion. Disjoint Truth v2 and Cluster Purity Reference v1 localized the remaining
topology defect to mixed boundaries and minority turns. Boundary and Minority-Voice Segmentation v1
then kept Coverage v3 after weak real precision, speaker-count and minority gates. Post-Segmentation
Transcript Rebaseline v1 passed on six fresh sessions and selected measured raw continuity loss as
the first hard residual. Capture Continuity Loss Closure v1 then removed the fixed restart delay,
made unavoidable source gaps native and terminal, and closed `EVIDENCE_BOUND`. Remote Unknown
Evidence Recovery v1 then classified all 547 words but safely recovered only 10 / `4.682812s`, so it
closed `EVIDENCE_BOUND`. Speaker-Resolved Transcript Terminal Gate Instrumentation v1 is complete.
Speaker-Bounded Chronology Evidence Arbitration v1 then classified all 52 order rows, closed 38 /
`255.97s` and left 14 / `89.97s` explicit. Word-Level Chronology Localization v1 then closed 9 more
rows / `52.83s` from actual role-word spans, leaving 5 / `37.14s`. Human-Reviewed Lexical Seed
remains blocked pending direct answers (8/28 as of 2026-12-22).
The [separate diagnostic audit](../research/2026-12-22-lexical-seed-lineage-v1.md) traced
all 24 primary intervals. [Overlap-aware replay](../research/2026-12-22-overlap-aware-asr-chunk-reconciliation-v1.md)
changed no rows across 592 control seams. Test omissions from midpoint filtering against
both tracks before proposing insertions. The 26 inspected moments are not blind labels.
Notes and work proposals remain optional.

Completed repair: **Review-Safe Attributed Handoff v1** preserves compatible attribution through
Me review, separates decision provenance/scope, bounds cancellation and reconciles queue snapshots.
[Publication and storage](2026-12-21-publication-storage.md) now preserve compatible labels and
separate startup from routine archival. [Bounded Evidence Compute v1](../research/2026-12-21-bounded-evidence-compute-v1.md)
did not qualify exact-PCM decode reuse in the producer. Production ASR is unchanged; historical Echo
corpus inputs are incomplete, so a new explicit qualification is required. See the
[repair plan](2026-09-30-transcript-reliability-repair-plan.md).

Consultation synthesis: Gemini, GPT-Pro and Fable converged on deterministic outcomes,
corpus-calibrated gates and explicit review burden before broader repair. Outcome Contract v1,
Reliable Processing UX v1, resumable ASR and durable committed-PCM Live Evidence are implemented.
The stable production path is intentionally boring: `murmurmark meeting` produces a usable
two-track session and final result, or fails explicitly before publication. Order/role
reconciliation classified all `23` auditable
rows and reduced the `15` previous effective blockers to `0` without changing turns. Local-recall
hardening then classified all `118` bounded rows and materialized the causal remote-energy shadow
profile. It reduces aggregate missing `Me` from `2844.88s` to `2166.56s` without increasing
remote-like `Me`, effective order blockers, review burden or per-session token-F1 regressions. The
v2 local-island pass then classified all `40` unresolved rows and reduced missing `Me` to
`1910.79s`, while remote-like `Me` stayed at `108.42s` and effective order blockers stayed at `0`.
Remote-active separation then classified all `19` primary and `16` mixed/double-talk cross-check
rows, accepted `9` primary rows and reduced missing `Me` to `1657.89s` with the same remote, order,
token-F1 and review-burden gates. Their recording-time integration now runs as a bounded latest-only
child after the base live chunk is durable. Paced replay reproduces candidate sets and profile
metrics across all seven sessions; failures and lag affect only the explicit diagnostic shadow. The
runtime now reuses a content-addressed stable prefix and processes only new/invalidated suffix
evidence. Warm equivalence passes `7/7`, and a stride-1 source-time run gives `p95=13.61s` and
maximum `19.16s`. Three fresh real sessions subsequently proved pre-stop execution and zero final
lag. Causal Double-Talk Me Recovery v1 now gives all `16` fixed overlap rows stable outcomes and
safely recovers `4` rows / `11.56s`; aggregate missing `Me` falls to `1639.73s`, remote-like `Me`
stays `108.42s`, order blockers stay `0`, review burden falls to `478.82s`, and runtime p95 is
`23.473s` with final lag `0`. Generalization then produced `963` stable outcomes, preserved all
`832` frozen input hashes and accepted zero of `65` adversarial negative controls. It still returned
`DO_NOT_PROMOTE`: only `268/783` eligible rows reached the expensive candidate stage, all three
holdout runtime replays timed out fail-open, and one holdout gained an effective order blocker. The
follow-up prefilter classified all `783` rows and removed that order regression. All `65` frozen
negative controls remain rejected, but one new candidate is post-hoc probable ASR noise; none of the
three holdouts passed runtime gates, with `20` fail-open timeouts and p95 up to `42.634s`.
Near-realtime output therefore remains shadow-only. The subsequent chronology checks used
source segments and audio evidence to reduce authoritative batch order and boundary review.

A fresh complete group-session revalidation confirmed durable capture, exact chunk completion,
speaker-resolved review materialization and zero actionable review lanes after digital decisions. It
also left roughly 15% of remote speech explicit unknown and reproduced dense-overlap lexical damage.
Three stale-state defects found in that run are now closed: reviewed profiles refresh speaker
selection, reviewed quality no longer inherits cleanup-only harmful seconds, and a recovered deferred
stage clears its old error. That historical run did not cover mixed keep/drop review or changed
remote eligibility. September sessions reproduced publication and lifecycle defects that led to
the publication and storage checks below.

## Why This Exists

MurmurMark is already useful, but it still asks too much from the operator. A user can record a real
meeting and receive a transcript, yet the pipeline may take a long time, require review, block export, or
leave the user unsure whether the transcript can be trusted.

The next product target is not "one more clever cleanup heuristic". The target is a dependable route:

```text
record meeting -> process unattended -> get a speaker-resolved transcript, verdict and exact next action
```

If the result is good, MurmurMark should say so. If the result is risky, it should say exactly why,
how much review remains, and whether the recording is still useful. It must not silently turn a bad
transcript into a confident artifact.

## Reliability Promise

For a supported macOS setup and a complete two-track recording, MurmurMark should produce one of
three outcomes without the user supervising internal stages:

1. **Ready for notes.** Notes and selected evidence are safe enough for ordinary internal follow-up.
2. **Review first.** The transcript is useful, but a short explicit review queue blocks medium-risk
   use or full export.
3. **Do not use without manual review.** The recording or transcript has a clear blocker.

Every outcome must include:

- selected transcript profile;
- quality verdict;
- review burden in seconds and rows;
- exact files to open;
- exact next command;
- reason for export blocking, if any;
- retention state.

## What "Simply Works" Means

The user should not have to watch ASR progress or understand which repair profile won. They should be
able to run:

```bash
murmurmark meeting --target-bundle system
```

The pipeline can still take time. The reliability requirement is that it is resumable, observable and
honest:

- long-running stages show progress and can be resumed from verified ASR chunks;
- already completed stages are reused unless `--force-*` is explicit;
- missing optional models degrade gracefully;
- partial recordings are marked partial and blocked by default;
- silent captures are blocked before ASR and never become empty successful transcripts;
- no derived profile is promoted without corpus gates;
- raw CAF tracks are never modified by processing.

## Current Weak Points

The main remaining blockers are consistent across recent sessions:

- a shared evidence failure still blocks reuse; preserved labels do not certify identity;
- a fixed delay can miss strong local correlation with remote; this is not proof of false `Me`;
- long `Me` turns can cross remote turns and create chronology risk;
- opening and boundary repair does not cover every short greeting/check phrase;
- suggested review can reduce the queue, but not all rows are closable by current local evidence;
- `process` is batch-first and expensive for long meetings;
- several diagnostics exist, but their implications are still scattered across reports.

The completed live-recovery experiment is narrower and measurable:

- all `783` eligible rows now have causal routes, and the earlier order regression is removed;
- all `65` frozen negative controls remain rejected, but one new accepted candidate fails post-hoc
  evaluation as probable ASR noise;
- none of the three holdouts passes every runtime gate; p95 reaches `42.634s` and `20` expensive
  attempts time out fail-open;
- final lag remains zero and normal preview remains disconnected.

## Completed Boundary Work

Authoritative Transcript Boundary and Review Closure v1 is complete. Its frozen operational queue
contained `337` rows / `1731.892s`; source ASR segments, speaker state, review audio and prior
decisions safely closed `213` rows / `1253.620s`. The promoted `authoritative_boundary_v1` profile
keeps the remaining `124` rows / `478.272s` explicit and passes every per-session remote-like `Me`,
order, local-recall, local-content, notes and export gate.

Residual Me Evidence Closure v1 is complete with `PROMOTE_RESIDUAL_ME_EVIDENCE_V1`. It gives every
residual row exact local evidence and safely closes another `31` rows / `170.589s`: `21`
local-recall, `9` order and `1` audio-review row. The selected residual profile leaves `93` rows /
`307.683s` explicit and passes every frozen-input, local-content, order, notes and export gate.

Residual Audio Evidence Arbitration v1 is complete with reproducible `DO_NOT_PROMOTE`. It classified
all `66` audio-review rows / `196.920s`, but independent Target-Me, bounded word-timestamp ASR and
remote-forbidden evidence safely closed only `1` row / `0.640s`. The input
`residual_me_evidence_v1` profile therefore remained the safe input to Residual Local Recall
Closure v1. That pass completed with `PROMOTE_RESIDUAL_LOCAL_RECALL_V1`: all `13` rows / `48.073s`
received stable outcomes, and `9` rows / `26.953s` closed as already covered, paraphrased or
remote-supported. It inserted no speech, preserved all verdicts and note evidence, and left four
ambiguous rows explicit.

Residual Chronology Closure and Speaker-Mode Hardening have since established the remaining
evidence ceiling. Evidence-Backed Me Completion v2 is promoted for its frozen two-session scope:
it safely closes `3/6` local-recall rows / `22.4/35.85s`, repairs one duplicate text tail and turns
all unresolved `Me` text into concrete review lanes. `residual_local_recall_v1` remains fallback
outside that scope. Mixed-Utterance Remote Span Separation v1 then froze `12` mixed `Me` rows /
`54.940s` and classified all of them, but completed with `DO_NOT_PROMOTE`: remote spans were often
visible while the identity of every retained local prefix/tail could not be proven independently.
No transcript edit was applied.

Echo Suppression Promotion v1 moved the intervention before ASR and completed with reproducible
`DO_NOT_PROMOTE`. Its best candidate reduced bounded ASR-visible remote-risk by `68.2845%`, but
passed only `3/5` speaker sessions: protected-local retention fell to `45.45%` and chronology recall
to `0%` on the counterexamples.

Neural Residual Echo Suppression v1 reused the signed timeline, exact `local_fir` baseline and
frozen failures with a pinned Microsoft DEC model. It removed all bounded remote-risk in the two
hard sessions, but protected-local recall fell to `45.45%`, chronology and double-talk recall to
`0%`, and incremental runtime reached `52.85%`. The reproducible `DO_NOT_PROMOTE` rules out a
simple pretrained-engine swap.

Speaker-Preserving Echo Adaptation Corpus v1 completed with reproducible `DO_NOT_TRAIN`.
Session-disjoint splits, privacy checks and local-only target coverage passed, but no remote-only
interval passed the frozen confidence gate. Synthetic pairing therefore remained forbidden;
hard-test coverage also stopped at `6s` double-talk and no independently confirmed opening
acknowledgement. Replay matched `414/414` files, no training ran and production stayed on
`local_fir`.

Controlled Echo Supervision Lab v1 supplied the missing evidence and completed with
`READY_FOR_ADAPTATION`. Speaker-Preserving Neural Echo v2 then completed with guarded
`PROMOTE_SPEAKER_PRESERVING_NEURAL_ECHO_V2`. Its personalized hybrid selected candidate audio in
`5/12` sealed corpus sessions, removed `41.940s` and `90` remote-supported tokens, and retained all
candidate local tokens. The other `7/12` sessions used exact fallback. The candidate clean mic is
transcribed directly and downstream deletion receives zero suppression credit. Missing enrollment,
headphones, stale fingerprints or any preservation regression keep `local_fir_role_masked`.

Production Requalification v2.17 subsequently replayed the unchanged selector against the current
incremental transcriber and authoritative ASR cache. Hard passed `3/3`, corpus passed `12/12`, and
the same five candidate sessions retained all local tokens while removing `41.940s` and 90
remote-supported tokens. The active policy now pins v2.17; an incompatible runtime remains a visible
exact FIR fallback.

Reference-Conditioned Target-Me Separation v1 completed with `DO_NOT_PROMOTE`. Oracle and overfit
passed, but two train/dev candidates missed locked source gates. More importantly, one fixed
enrollment and zero independently labelled non-target local-speech rows could not prove semantic
speaker attribution. Hard-test and the sealed corpus remained unopened; Speaker-Preserving Neural
Echo v2 stayed byte-exact.

Target-Me Identifiability Corpus v1 closed that prerequisite with
`READY_FOR_TARGET_CONDITIONED_TRAINING`: `4/2/2` split-disjoint non-target speakers,
`1200/300/300s` full mixtures and `980` paired correct/wrong enrollment queries passed exact replay
and contamination gates. It did not alter `mic_for_asr.wav` or production.

Reference-Conditioned Target-Me Separation v2 has now completed with reproducible
`DO_NOT_PROMOTE`. The paired corpus proved enrollment adherence (`4.991 dB` median query margin,
zero collapse), but the bounded spectral candidate reached only `4.852 dB` Target-Me and
`4.107 dB` non-target SNR. It failed dev before hard access, so the sealed meetings and production
audio remained untouched.

Evidence Notes And Export v2 now binds the selected transcript, verdict, review burden,
evidence-backed notes and export readiness in one fingerprinted product boundary. Its 110-session
corpus has zero referential-integrity, stale-manifest and deterministic-replay failures.
Release-quality CLI then made this boundary installable, upgrade-safe and verifiable from a
packaged release. Reliable Final Handoff v1 separated optional work, added bounded resume and made
terminal review actionable. Product handoff is therefore stable enough to return the critical path
to the earlier audio boundary. Pre-ASR Target-Me Isolation Limit v1 now treats Speaker-Preserving
Neural Echo v2 as the exact production plateau. Its completed residual map selected
`READY_FOR_ALIGNMENT_OR_ECHO_MODEL_V3`: alignment and echo-path capability accounts for
`2443.222s` (`35.567%`) of actionable evidence, ahead of multi-component separation and Target-Me
model work. Alignment/Echo-Path v3 then reached `READY_FOR_MULTI_COMPONENT_SEPARATOR`: it safely
changed 11/32 controlled remote items instead of the required 12 and retained 156/156 protected
items exactly; the required low-leak control changed instead of exact fallback. Hard/sealed data
stayed closed. Multi-Component Residual Separator v1 preserved reconstruction and speaker-query
use but missed four locked dev gates. Stronger Offline Target-Speaker Separator Prerequisites v1
then pinned Apache-2.0 SepFormer, froze a `12/4/4` speaker-disjoint identity plan and passed two
offline resource probes. SepFormer Four-Stem v1 then reached perfect paired assignment on train but
failed presence/absence separation by `-0.253397`, so it ended in
`DO_NOT_ADVANCE_STRONGER_SEPARATOR` without dev, hard, sealed or direct-ASR access. Reopening the
audio frontier requires a separate abstaining Target-Me presence detector. Cold first-pass ASR latency and failed live-recovery
profiles remain secondary constraints, not reasons to accept remote leakage or lose local speech.

## Route To Reliability

### 1. Make The Outcome Contract First-Class

Current v1 creates one stable "transcription outcome" contract for every processed session:

```text
ready_for_notes | review_first | blocked | partial
```

`ready_for_notes` is the stable v1 enum value kept for compatibility. Its product meaning is
"selected transcript ready for ordinary use"; note generation is optional and has its own readiness
field. Renaming the enum without a schema migration would create churn without improving the
transcription path.

It is derived from existing readiness, quality verdict, review progress, export blockers and the
latest pipeline report. `status`, `next`, `report`, `finish`, `outcome` and `report corpus --refresh`
now expose or refresh the same next action. Guarded export still uses readiness/export blockers as
the hard safety gate and should continue converging on the same contract.

Acceptance:

- no conflicting recommendation between `status`, `next`, `finish` and corpus report;
- every blocker has a remediation command or an explicit "manual review required";
- no command suggests export when export blockers remain.

Concrete v1 artifacts:

```text
derived/outcome/
  outcome.json
  outcome.md
  review_plan.json
  next_command.txt
```

`outcome.json` separates:

- transcript readiness;
- optional notes readiness;
- export readiness;
- retention status, currently conservative until retention planning runs;
- selected transcript/audio profiles and any optional notes profile;
- gate reasons;
- review lanes and estimated minutes;
- pipeline/resume state.

If required inputs are missing or a stage failed, the route still writes an outcome with
`pipeline_failed`/`blocked` and a resume or inspection command. The user should never be left reading
raw logs to know what happened.

CLI entry points:

```bash
murmurmark outcome SESSION|latest
murmurmark outcome SESSION|latest --refresh
```

`murmurmark process` writes the artifacts automatically at the end of a run. `murmurmark report` and
`murmurmark next --refresh` refresh them together with `session_readiness`.

`murmurmark export` and `murmurmark finish` must obey the same contract. A normal export is allowed
only when `outcome.json` says `ready_for_notes` and `export_status: allowed`; otherwise the export
writes a blocked report with the exact next command from the outcome contract. `--force` remains a
debugging escape hatch, not the normal product path.

### 2. Reduce Mandatory Review At The Root

Downstream cleanup helps, but it is expensive. The strongest path is still to reduce remote-derived
words before they become `Me` text.

Near-term work:

- keep `local_fir` as default;
- keep `coverage_v2_remote_gate_local_fir` shadow-only;
- widen ASR-positive echo-candidate validation over more real sessions;
- compare token leakage, local word recall, order risk and review burden;
- define promotion, rollback and inspection rules before any default change.

Acceptance:

- corpus report explains every improved, blocked and not-applicable session;
- local recall never regresses silently;
- candidate cannot become default while any gate is unknown.

Important guardrail from the consultation: do not promote because audio metrics look cleaner. Promote
only if ASR-visible remote leakage decreases, local speech recall does not regress, order risk does
not grow and the downstream outcome improves.

### 3. Close More Review Rows Automatically, But Only With Evidence

The local stronger audio judge and Target-Me evidence are useful because they can protect real `Me`
speech and identify obvious remote duplicates.

Near-term work:

- route all review rows through the same evidence matcher;
- make `review suggested apply` cumulative and safe by default;
- add targeted local judges only where they can reduce the queue;
- keep uncertain rows explicit.

Acceptance:

- suggested closure never rewrites rows that are already reviewed;
- generated decisions carry source audit IDs;
- auto-closed rows lower review burden without increasing lost-Me or order risk.

Review lanes should be outcome-facing, not just diagnostic. The first useful lane set is:

```text
critical
order
me_role_risk
notes_impacting
overlap_review
local_recall
low_priority
```

The report should show review burden by lane, hide low-priority noise by default, and keep exact
commands for the first lane that blocks the chosen outcome.

### 4. Treat Transcript Order As A Product Blocker

Many remaining risks are not "bad ASR" but "wrong sequence". The product must not pretend a reply is
chronologically safe when a long `Me` segment crosses a remote reply.

Near-term work:

- strengthen order repair for source-backed splits;
- make uncertain order rows the first review lane;
- add corpus regression cases for known long-Me-crosses-remote patterns;
- keep "needs review" when split evidence is insufficient.

Acceptance:

- `transcript_order_risk` is either repaired, reviewed or remains an explicit blocker;
- no long cross-role overlap can silently pass as clean transcript.

### 5. Make Long Processing Less Fragile

Batch processing remains authoritative, but the user should not feel that a long ASR stage is a
black box.

Near-term work:

- keep ASR chunk cache and rebuild checks as hard gates;
- preflight explicit cache reuse and rebuild legacy or incompatible caches before expensive
  timeline work;
- add deterministic timeline/micro-ASR checkpoints: current raw-cache reuse still spends about
  four minutes on a 31-minute 1x1 and ten minutes on a 98-minute group session;
- expand chunk-cache coverage over the real corpus;
- keep `--live-pipeline` quarantined until the async bounded segment queue proves capture-safety;
- do not collect real live-pipeline meetings while live capture-safety and parity evidence is missing;
- after the proof, compare live draft to batch output through corpus gates.

Acceptance:

- interrupted processing can be resumed with one command and reused chunks are visible in reports;
- `process` explains whether it is recomputing or reusing cache, and distinguishes validated raw
  cache from downstream timeline work;
- live mode never weakens batch readiness gates.

Minimum run-state contract:

```text
derived/run/pipeline_run.json
```

Current v1 contains step ids, status, timestamps, durations, outcome, next command, session-level
resume command, expected output checkpoints, missing output count and a basic stuck-state summary.
Chunked/Resumable Processing v1 adds stable ASR cache metadata, verified chunk rebuilds and
process-level failure/`Ctrl-C` resume. The remaining hardening work is broader corpus coverage and,
later, a capture-safe near-realtime redesign before live chunks can again be studied as a batch-grade
cache source.

## Gate Model v1

The gate evaluator should be a deterministic function:

```text
metrics + artifacts + policy -> outcome
```

Use monotonic gates first. Avoid learned blended scores until there is enough labeled data.

Gate layers:

```text
hard gates
risk gates
review burden gates
notes gates
export/retention gates
```

Recommended hard gates:

- capture artifacts exist and raw CAF is readable;
- selected `clean_dialogue` exists and has a compatible schema;
- notes evidence IDs all exist;
- selected profile is internally consistent;
- `unrepaired_long_mic_crossings_count == 0`;
- `golden_phrase_fail_count == 0`;
- critical transcript-order failures are zero.

If a required metric cannot be computed, the outcome should degrade to `review_first` or `blocked`,
never improve.

The five primary readiness metrics should be:

1. `harmful_remote_in_me_sec`: remaining probable duplicate, high-confidence remote leak and ASR
   noise inside `Me`;
2. `order_risk`: unrepaired long crossings, critical order count and conflict seconds;
3. `local_recall`: local-only island recall, short local island recall and possible lost local speech;
4. `review_burden`: estimated review seconds/minutes by lane;
5. `notes_evidence_integrity`: selected note evidence ids still point to existing utterances.

Other metrics can stay diagnostic.

## Corpus v0 And Labels

Reliable gates need a small labeled operating corpus. Start with 12-20 real sessions, not synthetic
fixtures only:

- 1x1 meetings;
- group meetings;
- noisy/open-space meetings;
- sessions with heavy short acknowledgements;
- sessions with known remote leak/order risks.

Each review decision should be preserved as labels, not thrown away after one session. The labels
store should capture:

```text
attribution_correct
text_usable
order_correct
local_speech_deleted_or_missing
remote_duplicate_or_leak
review_decision
source_audit_ids
```

This is the flywheel: review burden produces the data needed to reduce future review burden.

Residual Transcript Integrity Hardening v1 closed the mechanical text debt before the subsequent
speaker-boundary work. Its promoted isolated profile repaired 10 of 19 duplicate/repetition
candidates on three sessions, left nine ambiguous rows explicit, preserved roles/timestamps/raw and
is selected only while every source/output hash and the qualified algorithm hash remain current.

## Current Executable Goal

**[Modern Remote Diarization v1](current-goal.md)** compares anonymous remote speaker attribution
at fixed words, timestamps and Me. [Acoustic Me Ownership](../research/2026-12-24-acoustic-me-ownership-v1.md)
reproduced both ownership failures, but only one meeting qualified as new. No role changes shipped.
[Boundary recovery](../research/2026-12-24-boundary-centered-asr-recovery-v1.md) did not qualify.
[Archive recovery](2026-12-22-durable-attributed-transcript.md)
restored all 73 missing publications, but does not measure whether the assignments were correct.

The [archive compatibility check](2026-12-21-archive-compatibility.md) verified 19 unchanged
publications and rejected one with changed review inputs. It does not certify attribution.
Audit lost words between raw ASR and publication separately from acoustic
loss. Protect short answers, conditions and changes of speaker. Coverage is not minority recall.

[Adaptive Reference Alignment v1](../research/2026-12-21-adaptive-reference-alignment-v1.md)
measured 0 dB gain on dev and hard_test. Keep the fixed median before FIR.

The earlier frozen result was `TERMINAL_GATE_INSTRUMENT_READY` and product `NOT_READY`:
publication and review burden passed on that set only. Five dimensions remained bounded and
lexical accuracy is still blocked.
The two chronology evidence layers now contribute initial `345.94s`, safely closed `308.8s` and
remaining `37.14s` through separate fingerprint-bound sources.

Remote Speaker Attribution Error Decomposition v1 завершён
`ADVANCE_STRONGER_SPEAKER_IDENTITY` на 393 words и 64 boundaries.
Speaker-Resolved Transcript Default v1 завершён `PROMOTE`: strict handoff/export выбирают v3 либо
exact aggregate, а ordinary read при строгом отказе показывает disclaimer-bearing provisional
clusters и explicit unknown. Transcript Perfection Corpus остаётся
общим no-regression gate: exact generated lexical subset измерен, real meetings остаются
`real_meeting_reference_insufficient`.
Local mic multi-speaker остаётся условной веткой и открывается только после реального сценария и
размеченного материала. Производные workflows остаются optional.

## Dependent Milestones

1. **Remote Unknown Evidence Recovery v1** is complete with `EVIDENCE_BOUND`; Coverage v3 remains
   authoritative and explicit unknown remains valid abstention.
2. **Terminal Gate Instrumentation v1** is complete and materializes the independent evidence map.
3. **Speaker-Bounded Chronology Evidence Arbitration v1** is complete; 38/52 rows closed.
4. **Word-Level Chronology Localization v1** is complete with a bound; 9/14 residual rows closed and 5 remain.
5. **Review-Safe Attributed Handoff v1** is complete; compatible labels and honest review scope survive bounded follow-up.
6. **Publication & Storage Reliability v1** is complete. Current and historical reads remain distinct.
7. **Adaptive Reference Alignment v1** closed with `DO_NOT_PROMOTE`. All 11 ASR inputs were unchanged.
8. **Bounded Evidence Compute v1** and **Overlap-Aware ASR Chunk Reconciliation v1** closed with
   `DO_NOT_PROMOTE`. Neither end-to-end speedup nor reader-visible duplicate removal was established.
9. **Durable Attributed Transcript & Archive Recovery v1** is complete. Verified historical publications
   are readable without authorizing stale evidence for processing or export.
10. **Boundary-Centered ASR Recovery v1** closed with `DO_NOT_PROMOTE`: one proposed insertion on six controls.
11. **Acoustic Me Ownership v1** closed with `REFERENCE_INSUFFICIENT`. Both errors remain open.
12. **Modern Remote Diarization v1** is current. Start with **Transcript Quality Benchmark v1**: hold out entire
    meetings, separate direct human evidence from diagnostics and include unflagged speech.
    Compare overlap, cluster purity, minority recall and false assignments at fixed words and timing.
13. **Local ASR Engine Comparison v1** compares word accuracy and timing on identical inputs. Without
    human references, throughput can be measured but accuracy cannot be claimed.
14. **Engineering Vocabulary & Context v1** assesses technical names, acronyms and substitutions.
15. **Human-Reviewed Lexical Seed v1** remains independently resumable; model agreement cannot fill its gaps.
16. **Session-Scoped Lexical Context v1** stays blocked on direct truth and requires a frozen multi-session A/B.
17. **Speaker-Resolved Transcript Terminal Gate v1** requires the North Star across capture, local
    preservation, words, order, roles, anonymous speakers, explicit unknown and exact fallback.

Separately test bounded computation during recording. Measure time to first
attributed text separately from later checks and queueing. Never substitute a live draft for batch.
Combine these results in a single conversation timeline only after independent regression checks.
Count review decisions separately from unique listening time and mark unavailable evidence.
Local mic multi-speaker work requires a real scenario and labelled audio.

## Current Evidence Boundary

Lexical Accuracy Reference Corpus v1 answers the previous design questions. It separates
`exact_generated`, `human_reviewed`, `scripted_expected` and `independent_machine`, keeps private
text out of tracked artifacts and aligns weak references by authoritative intervals. The result is
`REFERENCE_INSUFFICIENT`: 67 exact generated words pass at WER/CER `0`, but no real-meeting lexical
claim is allowed before two human-reviewed sessions cover 1x1/group, both roles and two acoustic
modes.

The current domain glossary is therefore not a production ASR control. `glossary.yaml` is not
consumed by the whisper.cpp bridge, and the normal `--max-context 0` makes the current prompt path
ineffective. A bounded diagnostic A/B found that a broad static prompt did not improve a hard real
interval, while a short topic-specific context materially repaired the targeted terminology when
context was enabled. This is promising evidence for Session-Scoped Lexical Context, not permission
to enable a global prompt. Production keeps `prompt_file: null` until direct human truth and
multi-session no-regression gates exist.

The independent-backend experiment is complete. Pinned WavLM recovered 53 words / `23.357s`, but
missed both `20%` gates. The subsequent blind corpus froze all 851 residual words, 278 bounded items
and all 53 proposals; structural gates pass, while direct truth remains 0/53. That stage therefore
closed `REFERENCE_INSUFFICIENT` without changing Coverage v3.

Exact scripted evidence is now complete. The Coverage v3 control passed hard at B-cubed `0.983505`,
pairwise precision `1.0`, boundaries `16/16` and zero open-set errors. The WavLM candidate failed at
`0.834325`, `0.950920`, `10/16` and two false attributions. Duration-Aware v2 then opened a separate
hard-v2 once: fusion kept precision `1.0` and zero open-set errors but reached B-cubed `0.499381`,
known recall `0.551402` and boundaries `9/28`. Segment-Context v1 then failed hard-v3 at B-cubed
`0.475586`, known recall `0.445087`, boundaries `0/20` and two open-set false attribution. Error
Decomposition selected identity, after which ECAPA passed the one-shot disjoint hard-v4 with
B-cubed `0.948042`, known recall `0.947368`, precision `1.0` and zero open-set false attribution.
The real-session shadow nevertheless failed its fixed word-recovery and independent-reference
precision gates. Synthetic and machine-reference evidence still cannot replace blind review of
real-session proposals.

Direct Truth Seed v1 сделал первый review конечным: 33 primary items / 116 words / `90.100820s`,
8 hidden repeats, 41 opaque slots и 355 inherited production guards. Direct adjudication и все
последующие fixed-window/temporal candidates сохранили Coverage v3.

Disjoint Truth v2 затем добавил независимые 72 primary + 12 repeat slots: 21 attributed, 28
unknown, 4 mixed и 19 unusable, repeat consistency `1.0`. Pinned ERes2NetV2 был заморожен до их
раскрытия и однократно получил 12/21 correct identities, precision `0.631579`, recall `0.571429`,
zero wrong-known-speaker substitutions и семь unsafe special accepts. Controlled hard остался
perfect, но real-session safety и truth-v1 controls не прошли. Результат `KEEP_COVERAGE_V3` закрывает
эту model route.

Cluster Purity Reference v1 затем использовал отдельную приватную машинную расшифровку групповой
встречи как диагностическое, не identity-truth evidence. При alignment `0.928157` он сопоставил 10
reference remote voices с четырьмя опубликованными acoustic clusters: weighted purity `0.898106`,
девять merged speakers и minority recall `0`. Результат `ADVANCE_SEGMENTATION` локализует следующий
вопрос в границах и сохранении редких голосов до identity assignment. Имена и item-level alignment
остаются private; ordinary speaker IDs остаются session-local acoustic clusters, а exact aggregate
handoff доступен через `murmurmark transcript SESSION --aggregate`.

Frozen Boundary and Minority-Voice Segmentation v1 затем сохранил все слова, но получил real
boundary precision `0.044688`, speaker-count ratio `0.5`, minority recall `0.017161` и timing-shift
partition ARI `0.289387`. Итог `KEEP_COVERAGE_V3` закрывает это семейство без post-terminal tuning.
