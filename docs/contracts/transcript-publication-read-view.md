# Transcript Publication Read View

Updated: 2026-12-22. Scope: selected, provisional, unavailable and fallback reading projections.
The frozen strict publisher, primary ASR producer, base dialogue and policies are unchanged.

## Selected Reading Projection

After independently verifying the existing speaker selection, `evaluate-outcome.py` publishes
`derived/transcript-rich/read-view-v1/generations/<digest>/transcript.read.json/.md`. The default
`murmurmark transcript` treats this projection as current only while source identities, current outcome,
queue snapshot and renderer identities agree. For a relocated installation, the read view
checks the complete set of queue scripts by filename and digest in one directory. Session
inputs must still match in place. A supported predecessor of the renderer requires byte-exact
in-memory replay of both outputs. Read commands never write the view or run inference.
The CLI verifies the captured generation ID and opens that immutable file, not a later pointer.
Missing/stale projection falls back to the verified source with an explicit CLI warning.
`--aggregate`, explicit profiles and reviewed-name rich views keep their existing semantics.

If the frozen remote snapshot differs, only intact v1/v2/v3 bundles qualify for a local
projection. The verifier checks the original CAF, prepared remote audio, raw token stream,
enrollment, models, manifests and promotion decisions. It replays word boundaries and turns.
A changed candidate ID alone neither establishes nor invalidates provenance. A changed audio
span or eligibility invalidates its dependent cluster; a text-only edit retains only unique,
time-matched raw words. Unsupported words stay unknown. The provisional receipt records
invalidations and lost word IDs. Strict selection, identity and export policy are unchanged.

`transcript SESSION --historical [--generation SHA256] [--cat|--path-only]` reads a provisional
receipt explicitly. Without a digest it checks the last provisional pointer. Before replacing
a valid pointer the publisher stores its receipt with the immutable generation. The reader
checks the versioned semantic fingerprint, session, profile, canonical paths, rich generation
and both file hashes. It reports historical status and digest on stderr. This checks stored
integrity, not current eligibility, identity or export. Without a receipt there is no recovery
by filename. For attributed publications, `--cat` sends file bytes to stdout and CLI
warnings to stderr. Legacy role-only Markdown still gets an inline warning if capture was incomplete.

### Reading a committed publication after an upgrade

The default reader and `open --kind transcript` prefer the verified current view. If only
its source is readable, a generation verified at compaction may restore review annotations
for that same speaker selection. The display-only `--published-read` verifier recovers a
missing read; it cannot replace a readable selection. A historical result has `publication: historical`,
`published_speaker_state` and `current_evidence: false` in the transcript summary. Each CLI
form warns on stderr. `--path-only` prints only the selected path. No inference, migration,
write, directory search or guess from filenames is permitted. Explicit `--historical` remains
a separate inspection of provisional receipts; it need not refer to the same generation.

* The saved outcome must select this session, profile, source and generation. Verify the
  semantic fingerprint, roster, selected dialogue, aggregate, source JSON/Markdown and
  committed review inputs. A newer decision, changed question, profile or selector blocks
  recovery. A regenerated, unanswered sheet is equivalent only if byte-identical to the
  unchanged template, all ordered question IDs are still pending and the full JSON replays.
* The SHA-256 of the reading JSON names the generation. New outcomes also record
  `transcript_read_view.pointer_sha256`, binding both files to the committed pointer.
  Until the outcome agrees, a new pointer is not a committed pair. For earlier outcomes
  without that digest, reproduce the saved Markdown byte for byte from the bound JSON.
  Historical code identifiers are provenance, never paths to execute.
* Before reading views existed, require a successful compaction receipt retaining the exact
  selected Markdown, session, outcome, readiness and dialogue. Validate the selector and
  companion JSON even when the audio is gone. For non-compacted sessions with a reading
  view, require the recorded tracks at the declared sizes. Never infer deletion from absence.
* If the speaker state is `unavailable`, remote turns, including nested turns, must remain
  `remote_speaker_unknown`. A conflicting assignment blocks archival and historical reading.
* If these checks fail, use the normal verified fallback or the role-only transcript.
  Both `open --kind transcript` and `transcript` resolve that fallback from the profile's
  canonical filename inside the session. A readiness output path cannot reopen a rejected
  generation or another session. Do not follow symlinks to an aggregate transcript.
  `status`, `outcome`, review, processing, retention and guarded export do not use this
  historical fallback. Matching bytes prove continuity of a publication, not speaker identity.

[Corpus check and limitations](../project/2026-12-22-durable-attributed-transcript.md).

### Current review annotations

The projection uses every currently pending question from the fingerprint-bound review snapshot,
including questions created after the original source quality flags. Markdown links each question
to its independent ID/reason in an appendix. A current-profile question without matching utterances
also gets a standalone audio-review marker when it has a valid interval. The marker does not invent
text or a speaker, and retains its independent question ID. Invalid-time questions remain explicitly
unplaced in the appendix. Unresolved historical decisions from older profiles are retained there
with their original profile, never attached to current utterances just because IDs match.
A closed question is not recreated from a historical source flag. `needs_review` is an answered but
still unresolved question; open-question totals are not the progress command's unanswered totals.
Missing/stale queue means unknown completeness, not zero remaining work. Display-time conflicts
remain separate warnings even if the review queue is empty.

The header exposes outcome, use/export gate, speaker state/fallback and deferred checks separately.
Source `utterances`, text, labels and speaker eligibility are unchanged. Strict attribution does not
certify lexical accuracy. Publication cannot close a question or unblock export. JSON/Markdown are
written before an atomic selection pointer; interrupted publication preserves the previous pointer.

## Source And Display

`utterances` retain source text, roles, timestamps and quality. Additive `display_turns` contain
`utterance_id`, `parent_position`, `turn_index`, `speaker_label`, `text`, `start`, `end`,
`source_interval`, `interval_provenance`, `time_basis` and `review_reasons`. Markdown renders those same rows.
The concatenated child text must exactly match its parent; otherwise the parent text is rendered
with a speaker warning. A bad child interval invalidates timing precision for the whole parent,
preserving word order and labels. Known display starts are sorted globally so an intervening Me
turn can appear between two remote turns. Missing time is `??:??`, never an invented zero.

`time_basis` distinguishes `speaker_turn`, `utterance`, `parent_interval`, `unknown`,
`acoustic_lower_bound`, `unsupported_audio_time` and `point_interval`. A nonempty point interval
gets `zero_duration_text_interval` and an approximate locator, never an invented duration. A
nonempty zero-duration child invalidates timing precision for the whole parent. Parent fallback and sound bounds are
approximate. Parent fallback is shown as `~start-end`, never a precise repeated start. Intersections
link the involved utterance IDs without claiming simultaneous speech or exact word ordering.
None modifies source timing, overlap gates, speaker eligibility or primary ASR.

## Acoustic Bound

`murmurmark.acoustic_timing_read_view/v1` inspects only a canonical single remote CAF with known
source bounds, at most 120 seconds per utterance. A prefix of at least two seconds of exact zeros
on every channel can show that a phrase cannot precede the first nonzero sample. The original
ASR source prefix is checked too: earlier audio invalidates this proof. Nonzero background sound,
quiet speech and opposite-phase stereo are not silence. This is not VAD, speech onset, word
alignment, role verification or evidence that every word is correct.

Each finding includes original and checked intervals, first nonzero frame, sample rate and
`word_alignment_established=false`. An all-silent window keeps the source time with a warning;
it does not move or delete the text. Missing, unreadable or multi-file raw leaves the display
unchanged. Audio hashes before/after must agree; changes invalidate the finding.

## Review And Provenance

Open quality reasons appear next to the affected words, with separate text/role/speaker/time
facets. `cleared` subtrees are historical, not open issues. A short micro-ASR segment extending
outside its target by more than 250ms cannot establish ownership of the full context phrase;
complete selected-word bounds can support ownership, not voice identity or lexical accuracy.
Agreement between raw and filtered mic does not override a scope conflict. No automatic text
replacement, deletion or role change follows from these warnings.

`interval_provenance` separately records original source bounds, the recognition slice (including
micro-ASR padding where available), selected bounds and source candidate/repair. The legacy
`display_turns.source_interval` keeps its previous meaning; it must not be mistaken for the original
ASR interval. Missing metadata stays null, not an invented time.

The shared `interval_ownership_v2` check covers ordinary Me and remote candidates, even with empty
repair metadata and `quality.needs_review=false`. Nonempty point intervals always require review.
A refinement exceeding 250ms without complete
selected-word support requires review when there are at least four words and either more than
24 non-space normalized characters/second, or a duration reduction of at least one third with
five or more words/second. There is no 1.25-second cutoff. These are conservative triage thresholds,
not acoustic truth. Ordinary silence trimming and short acknowledgements do not automatically
become review tasks. Provenance remains visible even when the heuristic raises no warning.

The same `text_interval_narrowed_without_word_support` reason reaches JSON, Markdown and the full
text-review queue. Suggested keep/drop cannot close that question; preserving a hypothesis is not
verification of its time ownership. Remote questions never gain an automatic deletion action.

Exact contiguous token matches between overlapping Me and remote intervals create conservative
context-review evidence. It records both token ranges and unmatched local words, not proof of echo
or word ownership. Genuine short answers are not flagged by similarity alone. These questions
permit keep/review/skip, not whole-Me deletion; neither lexical agreement nor shared decoder PCM
is an independent acoustic vote. An unanswered ownership question also vetoes an automatic drop
from another review lane for the same session/profile/Me utterance; the pending question itself is
not marked answered. Reused-v3 voice-window conflicts are also warnings only: labels
and strict eligibility remain unchanged. See `docs/project/2026-10-13-word-ownership-and-recovery.md`.

Publication fingerprints include renderer, micro/interval evidence helpers, acoustic helper and raw identity.
Both immutable JSON and Markdown are written before the selection pointer. Verification rejects
stale code/audio and ordinary read commands do not run inference or rewrite session artifacts.
Coverage remains label coverage, not measured accuracy. Strict promotion/export gates are unchanged.

After verified `transcript_only` or `keep_raw` archival, the default `transcript` command may display the exact
generation verified before audio deletion. It checks the compaction receipt, retained identities,
current review inputs and publication hashes, and warns that playback is not a new audio audit.
Preliminary labels remain preliminary; this receipt is not used by processing or export.

## Complete Review Queue

`operational_readiness_report.json.review_queue` includes every deduplicated mandatory row, after
the existing low-materiality exclusions. `--max-review-items` limits only `review_queue_preview`
and Markdown; summary fields `review_queue_preview_items` and `review_queue_preview_omitted`
make the difference explicit. A limit of zero hides the preview, not the work.

`build-review-plan.py --max-clusters` likewise limits only the Markdown preview. `clusters`,
`review_decisions.template.jsonl`, lane totals and listening totals cover the complete queue.
`cluster_preview_count` is separate from `cluster_count`. A preview is never an input to closure.

Queue snapshot provenance includes the readiness and plan producers as well as the progress reader,
template, decisions and selected dialogue. Snapshots from the old truncated producers are stale until
explicit reconciliation. Rebuilding can increase the visible remaining count without changing audio
or text. Sum of question intervals and union of audio intervals remain distinct metrics.

## Shared Listening

The workspace includes `listening_contexts`: overlapping questions within the same session and
input profile share playback, not decisions. Each retains its question ID, source interval,
utterance IDs and allowed answers. Source/recognition context is included when it fits within
45 seconds; broader original candidates stay in provenance and use bounded target playback.
A single long question is not silently split. Closed questions are omitted without closing their
neighbours. Mic, remote and available cleaned tracks are offered separately.

`build-review-workspace.py --metadata-only` writes `review_listening_contexts.json/.md` without
rebuilding audio or replacing the full workspace and answer sheets. This index cannot be applied
as an answer sheet. Full workspace construction remains available for explicit review.
