# Speaker-Resolved Transcript Default v1 Contract

Status: strict `PROMOTE`; provisional ordinary-read fallback enabled

Speaker-Resolved Transcript Default v1 selects the promoted Remote Speaker Coverage v3 view for a
session only when its complete evidence lineage is current. It never rewrites words, roles,
timestamps or ordering. Unsupported turns remain `remote_speaker_unknown` in attributed
reading views. `Colleagues` denotes the role-only fallback.

## Selection Inputs

The selector reads:

- `derived/readiness/session_readiness.json` and its selected dialogue/transcript profile;
- `policies/speaker-resolved-transcript-default-v1.json`;
- promoted Coverage v3 policy, implementation and frozen corpus manifest;
- a Coverage v3 report, rich transcript and artifact manifest over the same selected dialogue;
- every input and output SHA-256 verified by Coverage v3.
- optional `speaker-roster-v1.json`, whose identity is bound into selection and refresh keys.

The policy pins the strict selector, corpus runner and six-session default manifest. Missing
Python/model runtime, stale policy or implementation, a changed selected profile, missing artifacts
or a failed session gate still prevents a verified selection.

## Output

The selector writes:

```text
derived/transcript-rich/speaker-resolved-default-v1/
  selection.json
  selection.md
  evidence/<refresh-key>/...
  provisional/
    selection.json
    transcript.provisional.json
    transcript.provisional.md
    generations/<content-hash>/transcript.provisional.{json,md}
    evidence/<refresh-key>/...
```

`selection.json` uses `murmurmark.speaker_resolved_transcript_selection/v1` and records:

- selected transcript profile and speaker profile;
- `selected` or `fallback` state;
- exact identities of aggregate transcript, selected dialogue, selected Markdown and v3 report;
- policy identity, fallback reason and deterministic semantic fingerprint;
- session-local identity scope and the prohibition on voice-derived names.

The provisional selection uses `murmurmark.provisional_speaker_transcript_selection/v1`; its rich
payload uses `murmurmark.provisional_speaker_transcript/v1`. It records `provisional` or
`unavailable`, strict failure reasons, attributed duration/count, stable and secondary provisional
anonymous clusters, exact input/output identities and the materializer fingerprint.

## Default Read Rule

For `murmurmark transcript SESSION` with profile `auto`:

1. Validate existing strict/provisional selections with `--verify-only`. Reading never runs inference
   or publishes files. A missing publication is handled by the ordinary aggregate fallback.
2. For `selected`, prefer its verified reading view and otherwise use the v3 Markdown.
3. If the strict selector falls back, use the already published provisional view. Its explicit
   materialization can run current fingerprint-bound v1 evidence with the global coverage floor
   removed, unless `--cached-only` is set. Strict clusters keep their original gates. The read-only
   provisional view may also expose a secondary cluster when a strict cluster already anchors the
   session and the candidate reaches at least 80% of the strict unit and speech-duration floors,
   the full strict span floor, and cohesion `>= max(strict floor, 0.90)`.
   A fail-open v1 row retains its acoustic `cluster` as non-published provenance, so a failed
   session-wide stability or coverage gate cannot erase otherwise locally supported provisional
   assignments.
4. Return a disclaimer-bearing provisional Markdown when at least one locally supported cluster is
   available. The header reports how many secondary clusters are below the strict publication gate.
   Unsupported utterances are labelled `remote_speaker_unknown`.
5. If publication finds no compatible current evidence, it writes an explicit `unavailable` Markdown in which
   every remote utterance is `remote_speaker_unknown`. It must never look like one real person.

For selected or provisional output, the CLI states that `remote_speaker_N` labels are anonymous
session-local acoustic clusters rather than verified people. Provisional Markdown additionally
warns that one person may be split or several people merged and prints attributed coverage. The
warning is also emitted for `--path-only` and `--cat`; `--aggregate` returns the exact role-only view
without speaker claims.

Evidence Handoff v2 and guarded export continue to consume only strict `selected` or exact aggregate
bytes; provisional evidence cannot silently become a verified external claim. The ordinary
`transcript`, `status`, `outcome` and meeting handoff use the provisional read view when strict
selection fails and expose its state, coverage and strict fallback reason. Only the human-facing
transcript readers additionally check a [historical publication](transcript-publication-read-view.md#reading-a-committed-publication-after-an-upgrade)
before falling back to aggregate. A stored speaker state is not a current selection.

The meeting lifecycle refreshes this selector after readiness changes and automatic review. The
refresh uses the final selected transcript profile; it runs before `outcome` is rebuilt. If the
profile changes, byte-stale evidence is not treated as a verified selection. A separate review-compatible
projection may retain v1 clusters or v3 word turns as provisional output when remote utterance IDs,
text, roles, timestamps and source intervals/order match. The current backends do not depend on Me
rows, so Me deletion does not invalidate this projection. All IDs must be nonempty and unique.
Remote quality matches except review annotations (`human_review`, `agent_review`, `review_evidence`,
`transcript_order_review`, `audit_cleanup`). Derived `overlap_ids` links and speaker output fields
are excluded; all other remote fields, including nested word times, corrections and newly introduced
input fields, must match. `needs_review: true -> false` may retain prior labels under
`eligibility_basis: frozen_nonexpanding`; the reverse transition is rejected. No newly eligible
interval receives a label or becomes an enrollment sample through this reuse path.
Raw remote audio, prepared audio, installed model, roster, implementation and artifact manifests are
verified. V3 additionally retains promoted v2/v3 provenance and raw word timestamps. Reuse with a
consensus model is conservatively unsupported in this version. Any mismatch blocks reuse.
`evidence_reuse` records schema `murmurmark.speaker_evidence_reuse/v1`, `kind: v1|v3`, source profile,
source dialogue identity and projection SHA-256. The strict selector and its policy remain unchanged.
For v3, `acoustic_evidence_status: verified_compatible` and the Markdown disclaimer identify labels
retained from checked v3 evidence. Publication remains `provisional`, not newly promoted: the strict
full-document fingerprint differs. Current review warnings are preserved, with no expansion of labels.
Other quality changes invalidate reuse. This narrowly defined compatibility is not a general
permission to ignore quality, alter a model, change cluster topology or refresh strict qualification.
New provisional selection points to two fully written immutable generation files. Repeated reads and
diagnostic-only strict fallback-reason changes cannot trigger inference or rewrite the selection.
An explicit publication with missing evidence produces `remote_speaker_unknown`. If no valid
publication exists at all, readers return the exact aggregate with a fallback warning; they never
start inference to repair it. The aggregate is also available by explicit request and to strict
handoff/export consumers.

When a user provides a current roster count, v1 may repair exactly one acoustically split major
cluster through the separately documented two-backend consensus rule. The roster does not map
human names to voices. Changing or removing it invalidates the previous selection. See
[`Roster-Constrained Remote Speaker Evidence v1`](roster-constrained-remote-speaker-evidence-v1.md).

`--rich` remains a compatible diagnostic path. Human names remain opt-in and require a complete,
fingerprint-bound review decision for the current session. The default path never derives a human
identity from voice and never links speakers across sessions.

## Promotion Evidence

The frozen corpus contains two 1x1 and four group calls. All six selected v3, published 14 expected
session-local speakers and passed:

- exact dialogue, selected text, roles, `Me`, word timestamps and chronological order;
- word conservation, raw-audio preservation and anonymous session-local identity;
- 5/5 internal speaker-boundary controls;
- deterministic replay and frozen artifact identities.

Coverage remains `93.9312%` on the original frozen aggregate. The default qualification preserves
the honest residual: 851 words / `597.800s` remain aggregate `Colleagues` in the refreshed current
profiles.

## Safety Boundary

- Capture, Echo Guard, audio selection, primary ASR and selected dialogue are unchanged.
- No unsupported word receives a speaker ID; it is marked `remote_speaker_unknown`.
- Strict publication gates never change. A secondary provisional cluster is read-only, explicitly
  counted in the disclaimer, requires a strict anchor cluster, and cannot enter Evidence Handoff or
  guarded export.
- No human name is inferred from voice.
- No local mic multi-speaker or cross-session identity claim is introduced.
- Aggregate fallback is byte-identical through transcript, handoff and export.
- Batch remains authoritative; Live Shadow is not a speaker source.
