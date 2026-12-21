#!/usr/bin/env python3
"""Known-PCM regressions. No corpus, ASR model or capture permissions required."""
from pathlib import Path
import runpy
import tempfile
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

import adaptive_reference_alignment as alignment
from adaptive_reference_alignment import HOP, RATE, TAPS, anchor, apply

THRESHOLDS = dict(mic_threshold_db=-60, remote_threshold_db=-55, median_delay_ms=0)
REPORT = dict(summary=THRESHOLDS, profile="conservative", role_policy="preserve_local",
              parameters=dict(sample_rate=RATE, hop_sec=2, window_sec=8, fit_tail_ms=80,
                              regularization=0.01, delay_samples=0))


def trial(offsets):
    rng = np.random.default_rng(7)
    remote = rng.normal(0, 0.1, len(offsets) * HOP).astype("float32")
    mic = np.empty_like(remote)
    segments = []
    for i, lag in enumerate(offsets):
        start = i * HOP
        mic[start:start + HOP] = 0.2 * np.roll(remote, lag)[start:start + HOP]
        segments.append(dict(index=i, start_sec=2*i, end_sec=2*i+2, state="remote_only",
                             role_action="pass_mild_fir_flag_remote_active", strength=1.0,
                             fit_window_index=-(i + 1)))
    mic += rng.normal(0, 0.0004, len(mic))
    return mic, remote, mic.copy(), REPORT, segments


def production_positive_control():
    # A true 5 ms lead exceeds what a causal filter at the median can undo.
    runner = runpy.run_path(str(Path(__file__).with_name("qualify-adaptive-reference-alignment.py")))
    rng = np.random.default_rng(128)
    remote = rng.normal(0, 0.1, RATE * 54).astype("float32")
    remote[:RATE*10] = remote[-RATE*10:] = 0
    mic = 0.2 * np.roll(remote, 1600)
    mic[RATE*32:] = 0.2 * np.roll(remote, 1520)[RATE*32:]
    mic += rng.normal(0, 0.0004, len(remote))
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp)
        wavfile.write(dest/"near.wav", RATE, mic)
        wavfile.write(dest/"far.wav", RATE, remote)
        base, test, _, stats, log = runner["run_pair"](dest, dest/"near.wav", dest/"far.wav")
        assert stats["delay_ms"] == 100 and not stats["new_clips"], stats
        assert log[16]["reason"] == "jump"
        assert all(r["reason"] == "applied" and r["offset"] == -80 for r in log[17:21])
        assert base[:RATE*34].tobytes() == test[:RATE*34].tobytes()
        region = slice(RATE * 34, RATE * 42)
        assert runner["ratio_db"](base[region], test[region]) > 8.0


def decision_controls():
    runner = runpy.run_path(str(Path(__file__).with_name("qualify-adaptive-reference-alignment.py")))
    dev = dict(role="dev", new_clips=0, remote_sec=30, median_db=1.0, p10_db=-0.5,
               timings=[dict(cost_ratio=t) for t in (1.1, 1.2, 1.3)],
               protected={key: dict(changed=0) for key in runner["CONTROL"]},
               openings=[dict(changed=0)])
    controls = dict(disconnected=dict(new_clips=0, changed=0),
                    mixed=dict(new_clips=0, worst_si_sdr_delta=-0.2))
    development = dict(sessions={"development": dev}, controls=controls)
    hard = dict(dev, role="hard_test")

    def passes(**overrides):
        return all(runner["gates"](development, dict(hard, **overrides)).values())

    assert passes()
    assert not passes(remote_sec=29.99)
    assert not passes(median_db=0.99)
    assert not passes(p10_db=-0.51)
    assert not passes(protected={})
    assert not passes(openings=[])
    assert not passes(openings=[dict(changed=1)])
    assert not passes(new_clips=1)
    dev["timings"] = [dict(cost_ratio=1.21)] * 3
    assert not passes()


def main():
    decision_controls()
    production_positive_control()
    mic, remote, base, report, rows = trial([-74, -70, -66, -62, -58])
    before = base.copy()
    result, log = apply(mic, remote, base, report, rows)
    assert [r["offset"] for r in log[1:-1]] == [-70, -66, -62], log
    assert all(r["reason"] == "applied" for r in log[1:-1]), log
    assert np.linalg.norm(result[HOP:-HOP]) < 0.4 * np.linalg.norm(base[HOP:-HOP])
    assert np.array_equal(before, base)
    assert result.tobytes() == apply(mic, remote, base, report, rows)[0].tobytes()
    for i in range(1, len(rows)):
        edge = slice(i*HOP-TAPS, i*HOP+TAPS)
        assert base[edge].tobytes() == result[edge].tobytes()

    x = remote[:HOP]
    # A perfect scaled copy can leave a tiny but highly correlated residual.
    ref = remote[HOP + 70:2*HOP + 70]
    assert alignment.refit(0.2 * ref, remote[HOP + 70 - TAPS + 1:2*HOP + 70]) is None
    for lag in (-192, -11, 33, 158, 192):
        estimate = anchor(np.roll(x, lag) * 0.2, x, THRESHOLDS)
        assert (estimate["reason"], estimate["offset"]) == ("supported", lag), estimate
    assert anchor(np.roll(x, 200), x, THRESHOLDS)["reason"] == "out_of_range"
    assert anchor(np.roll(x, 2), x, THRESHOLDS)["reason"] == "supported"
    assert anchor(x, x, THRESHOLDS)["reason"] == "already_aligned"
    assert anchor(x, x * 1e-5, THRESHOLDS)["reason"] == "weak"
    assert anchor(np.zeros_like(x), x, THRESHOLDS)["reason"] == "weak"
    assert anchor(x[:-1], x, THRESHOLDS)["reason"] == "partial"
    assert anchor(np.full_like(x, np.nan), x, THRESHOLDS)["reason"] == "nonfinite"
    tone = np.sin(np.arange(HOP) * 2 * np.pi * 440 / RATE)
    assert anchor(np.roll(tone, 54), tone, THRESHOLDS)["reason"] != "supported"
    competing = np.roll(x, -70) + np.roll(x, 70)
    assert anchor(competing, x, THRESHOLDS)["reason"] == "ambiguous"
    jump = np.concatenate((np.roll(x, 25)[:RATE], np.roll(x, 36)[RATE:]))
    assert anchor(jump, x, THRESHOLDS)["reason"] == "disagreement"

    for offsets in ([0, -70, -20, 0], [0, 0, 50, 0]):
        args = trial(offsets)
        guarded, log = apply(*args)
        assert guarded.tobytes() == args[2].tobytes() and log[2]["reason"] == "jump"
    for state in ("double_talk", "local_only", "silence", "remote_only_level"):
        protected = [dict(row, state=state) for row in rows]
        assert apply(mic, remote, base, report, protected)[0].tobytes() == base.tobytes()
    interruption = mic.copy()
    interruption[HOP+15100:HOP+16600] += remote[0:1500]
    guarded, log = apply(interruption, remote, base, report, rows)
    assert log[1]["reason"] == "local_burst" and guarded[HOP:2*HOP].tobytes() == base[HOP:2*HOP].tobytes()
    lost = remote.copy()
    lost[2*HOP:3*HOP] = 0
    guarded, log = apply(mic, lost, base, report, rows)
    assert log[2]["reason"] == "weak" and guarded[2*HOP:3*HOP].tobytes() == base[2*HOP:3*HOP].tobytes()
    with patch.object(alignment.fir, "fit_local_fir", side_effect=ValueError("injected")):
        guarded, log = apply(mic, remote, base, report, rows)
        assert guarded.tobytes() == base.tobytes() and log[2]["reason"] == "fit_failed"
    print("adaptive reference alignment synthetic checks passed")


if __name__ == "__main__":
    main()
