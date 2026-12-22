# Transcription Architecture

Transcription turns the session package into a structured, speaker-aware transcript. It must preserve uncertainty instead of smoothing it away.

## Design Principle

Do not trust one model completely.

Use a primary rich ASR, independent diarization, targeted validators, and strict correction. Keep evidence for disagreements.

```text
session package
  |
  v
preprocess
  |
  +-- echo diagnostics
  +-- optional derived echo suppression
  |
  v
context compiler
  |
  +-- remote -> primary rich ASR
  +-- remote -> independent diarization
  +-- mic_for_asr -> mic ASR
  +-- difficult segments -> validators/alignment
  |
  v
speaker reconciliation
  |
  v
domain correction
  |
  v
transcript.rich.json + quality_report.json
```

## Current MVP Path

The current implemented path is deliberately narrower than the final heavy-local design. It exists so real meetings can already be recorded, processed and audited while the heavier stack remains future work.

Implemented now:

- `scripts/transcribe-simple-whispercpp.py`;
- local `whisper-cli` with `ggml-large-v3-q5_0.bin`;
- optional compact domain prompt through `--prompt-file` (production default: no prompt);
- speech-band mic preparation and loudness-normalized remote preparation;
- 60-second hard windows with up to 5 seconds of context on each side; `hard_window_center_v1` accepts rows by midpoint. [Overlap-aware replay](../contracts/overlap-aware-asr-chunk-reconciliation-v1.md) is research only;
- raw segment cache keyed by model, language, prompt and audio-prep settings;
- candidate utterances, role decisions, clean dialogue and Markdown export;
- `remote` as authoritative `Colleagues`;
- `mic` as candidate `Me`;
- timeline repair for long mic segments crossing remote intervals;
- micro-ASR on short local islands;
- a fail-open post-ASR stability check for short micro-ASR islands: implausible speech rate, a
  baseline result unsupported by canonical mic inputs, or disagreement between raw and filtered mic
  evidence makes the utterance mandatory review instead of silently trusting a successful decode;
- `shadow_v2` no-regression profile with audit artifacts;
- start-of-call repair for short opening turns such as `Привет`, `Меня слышно?`, `Привет, да`;
- corpus-gated `authoritative_boundary_v1`, which freezes selected batch inputs and closes only
  order/boundary rows supported by existing source segments or independent audio evidence;
- corpus-gated `residual_me_evidence_v1`, which applies exact Target-Me, remote-forbidden and local
  micro-ASR evidence to the finite residual queue without rerunning primary ASR;
- shadow-only `residual_audio_arbitration_v1`, which classifies remaining audio-review rows with
  per-session positive/remote-negative calibration. Its current corpus decision is
  `DO_NOT_PROMOTE`, so it cannot replace `residual_me_evidence_v1` through `auto`.

`Colleagues` has a strict provenance invariant: its text may only come from ASR over the `remote`
track. The microphone may provide timing, echo, overlap and confidence evidence, but its recognized
text is never copied into a `Colleagues` utterance. If remote recognition is uncertain, the safe
responses are remote-only micro-ASR or `needs_review`.

Current output root:

```text
derived/transcript-simple/whisper-cpp/resolved/
  raw_segments*.json
  candidate_utterances*.json
  role_decisions*.json
  clean_dialogue*.json
  overlaps*.json
  quality_report*.json
  timeline_repair_report*.json
  timeline_repair_examples*.jsonl
  timeline_audit_examples*.jsonl
  opening_repair_report.shadow_v2.json
  opening_candidates.shadow_v2.jsonl
  opening_patch.shadow_v2.json
  transcript.md
  transcript.shadow_v2.md
  repair_comparison.json
```

Limitations:

- the ordinary auto-selected transcript labels only fingerprint-verified session-local remote
  speakers; unsupported words and incompatible evidence remain aggregate `Colleagues`;
- domain terms are only nudged through the prompt, not guaranteed by a correction layer;
- some long overlaps remain audit risks;
- rich JSON and speaker maps remain separate evidence artifacts; the ordinary Markdown and guarded
  export consume only the promoted default selector, never an unchecked map;
- Markdown is useful for reading, but JSON remains the safer processing target.

### Authoritative boundary profile

`authoritative_boundary_v1` is an isolated derivative of the profile selected at corpus freeze. It
does not rerun ASR and cannot edit `remote` text. Every frozen row receives one disposition:

```text
keep
drop_duplicate_or_noise
split_at_proven_boundary
needs_review
```

A split requires saved mic ASR segments on the proven local sides of a remote turn and zero unique
local-content loss. A drop requires two independent high-confidence audio judges, a whole `Me`
utterance, no protected work marker and no unique `Me` content. Missing or conflicting evidence is
`needs_review`.

The profile is selected only after the corpus report says `PROMOTE_AUTHORITATIVE_BOUNDARY_V1`, the
session is listed in `promoted_sessions`, its own gates pass and all profile artifacts exist. This
keeps stale or partial experimental outputs from becoming authoritative.

### Residual Me evidence profile

`residual_me_evidence_v1` is an isolated derivative of `authoritative_boundary_v1`. It freezes all
`124` remaining rows and gives each one an exact evidence outcome from short mic/remote clips,
speaker-state context, Target-Me enrollment, local faster-whisper word timestamps and
remote-forbidden checks. Safe actions are `keep_me`, `drop_me`, `insert_me`,
`insert_me_partial`, `keep_me_covered` and `keep_me_overlap`; every conflict is `needs_review`.

The promoted result closes `31` rows / `170.589s` and leaves `93` rows / `307.683s`. Selection is
allowed only when the global decision is `PROMOTE_RESIDUAL_ME_EVIDENCE_V1`, the session is listed,
the frozen source hashes still match and the current profile fingerprint equals both per-session and
corpus reports. Any stale or incomplete evidence falls back to `authoritative_boundary_v1`.

### Residual audio arbitration profile

`residual_audio_arbitration_v1` freezes the `66` audio-review rows left by the promoted residual
profile. It compares exact review intervals, whole `Me` utterances and speaker-bounded local islands
across mic raw, mic clean, role-masked and remote audio. Local faster-whisper word timestamps,
stronger-judge transcripts, speaker state, per-session Target-Me calibration and remote-forbidden
checks are recorded in each decision's provenance.

Only a whole `Me` utterance can be kept or dropped. Audio similarity alone cannot delete text;
protected content, unique local continuation, double-talk, weak calibration and conflicting judges
remain explicit. The current corpus safely closes `1/66` rows and `0.640/196.920s`, below the 20%
promotion floor, so the profile remains auditable and `auto` keeps its prior fallback.

## Input

```text
session/
  session.json
  events.jsonl
  audio/mic/*.caf
  audio/remote/*.caf
  domain_pack/
```

Track hints:

- `mic` means local microphone, default role `me`;
- `remote` means meeting app audio, default role `remote_participant`;
- mic track may contain room leakage if the user is not wearing headphones;
- remote track may contain multiple participants mixed by the meeting platform.

## Current Anonymous Remote Evidence

Remote Speaker Evidence Map v1 uses the selected remote utterance boundaries and a local
Resemblyzer d-vector model to publish conservative session-local anonymous clusters. It covers only
major, stable clusters; unsupported intervals remain aggregate `Colleagues`. The frozen corpus
decision is `PROMOTE_AUDIT_ONLY`: attributed-only B-cubed F1 is `0.913884`, but only `50.3892%` of
remote speech is attributed, so this evidence does not replace the selected transcript.

Anonymous Rich Transcript Handoff v1 remains the compatible diagnostic path. Speaker-Resolved
Transcript Default v1 now binds promoted Coverage v3 to the current selected dialogue and exposes it
through ordinary `murmurmark transcript`, Evidence Handoff and guarded export. Stale evidence returns
the exact aggregate Markdown. Reviewed Remote Speaker Naming v1 adds only explicit session-local
labels through `--rich --reviewed-speakers`; participant identity is never inferred from voice.

## Promoted Remote Diarization

Remote Speaker Diarization v2 now applies seeded Resemblyzer evidence to authoritative remote
frames and immutable selected ASR words. It splits supported internal speaker changes, represents
overlap conservatively and assigns each remote word to a session-local anonymous speaker or explicit
`unknown`. Selected words and chronology are immutable. The strict evidence contract retains exact
aggregate fail-open; the ordinary read surface preserves compatible clusters as a disclaimer-bearing
provisional view and renders unsupported speech as `remote_speaker_unknown`.

The six-session corpus passed `PROMOTE`: attributable speech `0.919071`, attributed-only B-cubed F1
`0.960690`, pairwise precision `0.959564`, 5/5 frozen internal-boundary cases and zero selected-word
loss or duplication. Display names remain explicit session review only. The remaining uncertainty,
including a rare participant without enough enrollment, is not force-assigned.

Controlled Remote Speaker Truth Lab v1 adds exact local topology evidence without touching this
production path. Its Coverage v3 seeded-centroid control passed held-out synthetic gates, while the
independent WavLM word-level candidate failed short-word coverage and unseen open-set rejection.
Duration-Aware v2 preserved precision and open-set safety but failed blind hard-v2 recall and
boundary gates. Segment-Context v1 also failed hard-v3. ECAPA passed synthetic hard-v4 but not its
real-session shadow gates; bounded interval and enrollment variants did not advance. The completed
33-primary/8-repeat blind seed rejected the frozen enrollment candidate: three correct gains came
with two lost correct controls and five additional fail-closed unsafe accepts. Coverage v3 remains
authoritative. Purity v2 preserved all labels and control safety but produced zero additions from
7/14 qualified profiles. Homogeneous enrollment, stronger representations and temporal clustering
also closed without promotion. Disjoint truth and cluster-purity evidence now route work to
label-independent boundaries and short minority turns before identity assignment. Synthetic labels
and unqualified candidates never enter a real session.

Mic multi-speaker diarization is a later profile. It starts only after a real multi-person local
scenario and labelled corpus exist, and must distinguish Target-Me, other local speakers and
unknown without weakening current Target-Me protection.

## Heavy-Local v1 Profile

Status: seeded local remote diarization and bounded Coverage v3 are promoted; replacement ASR and
correction components remain target architecture, not current production. Transcript Perfection
Corpus v1 is the frozen measurement baseline. Residual Evidence v4 measured its safe ceiling and
closed `DO_NOT_PROMOTE`; Speaker-Resolved Transcript Default v1 productizes promoted v3, a separate
provisional read tier and an explicit exact aggregate fallback.

Primary:

- remote ASR: VibeVoice-ASR;
- remote diarization: pyannote Community-1;
- mic ASR: GigaAM-v3;
- correction: local LLM with strict JSON/diff policy.

Planned validators:

- Qwen3-ASR for context-heavy re-ASR;
- Qwen3-ForcedAligner for timestamp refinement;
- NeMo Sortformer as optional diarization backend;
- Whisper as fallback/baseline.

## Context Compiler

Status: planned. The current whisper.cpp bridge accepts an optional `prompt_file`, but does not
compile or consume `glossary.yaml`. Production keeps that prompt disabled: default
`--max-context 0` makes it ineffective, and a broad static prompt did not improve a bounded real-audio
A/B. A short topic-specific prompt did repair the targeted terminology when context was enabled, so
the next lexical candidate is session-scoped and evidence-gated rather than a global term dump.

Input sources:

- meeting title and agenda;
- participant list;
- selected domain pack;
- glossary;
- project/service names;
- previous meeting notes;
- relevant tickets/docs when available.

Outputs:

```text
asr_context_short:
  50-150 likely names, services, abbreviations and terms

asr_hotwords:
  terms suitable for ASR hotword/background input

correction_context_full:
  glossary and spelling rules for post-ASR correction

synthesis_context:
  broader domain summary for later notes
```

Do not pass the entire knowledge base to ASR. Short, relevant context is safer. Human-reviewed
real-meeting lexical truth and multi-session no-regression gates are prerequisites for promotion.

## Long Meetings

Do not treat a 60-minute model limit as a product limit.

Use:

- global session timeline;
- ASR windows of 35-50 minutes;
- overlap of 2-5 minutes;
- preferred cuts at silence or speaker turn boundaries;
- automatic smaller windows after model failure;
- overlap reconciliation;
- global speaker reconciliation.

Example:

```text
00:00-120:00 remote.caf
00:00-120:00 mic.caf

windows:
  w001 00:00-48:00
  w002 45:00-93:00
  w003 90:00-120:00
```

ASR window labels are local. Never assume `speaker_1` in two windows is the same person until mapped to global clusters.

## Speaker Reconciliation

Inputs:

- VibeVoice speaker/time/text segments;
- pyannote exclusive diarization intervals;
- optional Sortformer intervals;
- track hints;
- optional participant list;
- optional local voiceprints;
- manual mapping.

Algorithm:

```text
for each ASR utterance:
  find overlapping independent diarization intervals

  if one speaker covers >= 80%:
      assign canonical speaker cluster
  else if multiple speakers overlap:
      split utterance at diarization boundaries
      re-run ASR on split slices when needed
  else:
      mark speaker_uncertain

  keep ASR speaker label and diarization evidence
```

Identity mapping is conservative:

- prefer manual confirmation;
- use meeting participants as candidates;
- use local voiceprint only with confidence;
- leave `Speaker 2` when uncertain.

Wrong attribution is worse than unresolved attribution.

## Mic Leakage

MurmurMark records the physical mic, not necessarily what was transmitted into the meeting. If the user is muted in Teams/Zoom but speaks in the room, the mic track may contain private/local speech.

Design requirements:

- `Pause mic capture`;
- `Stop and delete last N seconds` later if feasible;
- `mic_segment.local_only_possible` quality flag;
- notes policy can exclude local-only/private mic segments;
- documentation must warn that mic capture is local microphone speech.

Leakage detection:

```text
1. Run VAD on mic and remote.
2. Compare nearby mic and remote text.
3. Compare audio envelope similarity.
4. If mic segment resembles remote audio and is much quieter, mark probable leakage.
```

## Echo Guard

Echo Guard is the dedicated preprocess layer for remote audio that leaks into the microphone track.

Its job is not to overwrite or "fix" the raw mic. Its job is to:

- keep `audio/mic/*.caf` unchanged;
- detect where mic resembles delayed remote audio;
- produce derived working audio under `derived/preprocess/`;
- choose `mic_for_asr.wav` conservatively;
- mark transcript segments that should not be treated as `me`.

Default posture:

```yaml
echo_mode: clean
echo_engine: local_fir
mic_asr_policy: use_role_mask_only_after_quality_gate
role_policy: preserve_local
```

See [Echo Guard Architecture](echo-suppression.md) for the derived file contract, quality gates and engine options.

## Domain Correction

Correction is not summarization.

Allowed:

- fix term spelling;
- normalize acronyms;
- restore punctuation;
- normalize service names;
- correct ASR errors supported by glossary/context.

Forbidden:

- add facts;
- remove inconvenient phrases;
- change meaning;
- assign speaker identity without confidence;
- make the speaker sound more certain or polite.

Correction output must include `from`, `to`, `reason`, `confidence`, and `meaning_changed`.

## Outputs

```text
derived/transcript/
  raw/
    vibevoice.remote.json
    gigaam.mic.json
  diarization/
    pyannote.remote.json
  resolved/
    transcript.rich.json
    transcript.corrected.json
    speaker_map.json
    corrections.jsonl
    quality_report.json
  export/
    transcript.md
    transcript.vtt
```

JSON is source of truth. Markdown and VTT are exports.
