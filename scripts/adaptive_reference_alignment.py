"""Shadow-only reference alignment. No reading or writing production session paths."""
from __future__ import annotations

import importlib.util
import math
from pathlib import Path

import numpy as np
from scipy import signal

from echo_promotion_timeline import gcc_phat_signed


def _load_fir():
    spec = importlib.util.spec_from_file_location(
        "baseline_fir", Path(__file__).with_name("echo-guard-session-local-fir.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fir = _load_fir()
RATE = 16_000
HOP = 2 * RATE
TAPS = 1280
MS = RATE // 1000
MAX_OFFSET = 12 * MS


def conditioned(path: Path) -> np.ndarray:
    rate, pcm = fir.read_wav_float(path)
    data = fir.highpass(fir.resample_if_needed(pcm, rate, RATE), RATE, 120.0)
    return fir.limit_sparse_input_overrange(data, RATE)[0]


def periodic(ref: np.ndarray) -> bool:
    # PHAT can pick a unique peak from the taper of an otherwise ambiguous tone.
    centered = ref.astype(np.float64) - np.mean(ref)
    corr = signal.correlate(centered, centered, mode="full", method="fft")[len(ref) - 1:]
    return np.max(np.abs(corr[MS:2 * MAX_OFFSET + 1])) >= 0.94 * corr[0]


def local_burst(mic: np.ndarray, aligned: np.ndarray) -> bool:
    # A short reply can be invisible in the one-second correlation. Veto a
    # sudden mic/remote level rise with little support from the aligned signal.
    frames = 40 * MS
    n = len(mic) // frames * frames
    x = aligned[:n].astype(np.float64).reshape(-1, frames)
    y = mic[:n].astype(np.float64).reshape(-1, frames)
    xx = np.mean(x * x, axis=1) + 1e-12
    yy = np.mean(y * y, axis=1) + 1e-12
    ratio = yy / xx
    corr = np.abs(np.mean(x * y, axis=1)) / np.sqrt(xx * yy)
    return bool(np.any((yy > 10 ** -5.5) & (corr < 0.5)
                       & ((xx < 10 ** -5.5) | (ratio > 4 * np.median(ratio)) | (ratio > 0.25))))


def anchor(mic: np.ndarray, fixed: np.ndarray, thresholds: dict) -> dict:
    """Estimate a correction in samples relative to the already delayed reference."""
    if len(mic) != HOP or len(fixed) != HOP:
        return {"reason": "partial"}
    if not np.isfinite(mic).all() or not np.isfinite(fixed).all():
        return {"reason": "nonfinite"}
    offsets = []
    for start in (0, RATE):
        y = mic[start:start + RATE]
        x = fixed[start:start + RATE]
        if (fir.rms_db(x) < thresholds["remote_threshold_db"]
                or fir.rms_db(y) < thresholds["mic_threshold_db"]):
            return {"reason": "weak"}
        estimate = gcc_phat_signed(y, x, RATE, -24, 24, second_peak_radius_ms=0.5)
        lag, confidence = estimate["delay_ms"], estimate["confidence"]
        if lag is None or not math.isfinite(lag) or not math.isfinite(confidence) or confidence < 1.5:
            return {"reason": "ambiguous"}
        if abs(lag) > 12:
            return {"reason": "out_of_range"}
        offsets.append(round(lag * MS))
    if abs(offsets[0] - offsets[1]) > MS // 2:
        return {"reason": "disagreement"}
    offset = round(sum(offsets) / 2)
    if not offset:
        return {"reason": "already_aligned", "offset": 0}
    # Both halves must confirm the SAME correction on common unpadded samples.
    gains, scores = [], []
    for start in (0, RATE):
        lo, hi = start + MAX_OFFSET, start + RATE - MAX_OFFSET
        x, y = fixed[lo - offset:hi - offset], mic[lo:hi]
        if periodic(x):
            return {"reason": "periodic"}
        score = abs(fir.normalized_corr(x, y))
        scores.append(score)
        gains.append(score - abs(fir.normalized_corr(fixed[lo:hi], y)))
    stats = dict(offset=offset, correlation=round(min(scores), 6), gain=round(min(gains), 6))
    if min(scores) < 0.25 or min(gains) < 0.05:
        return dict(stats, reason="weak_gain")
    if local_burst(mic[MAX_OFFSET:-MAX_OFFSET], fixed[MAX_OFFSET-offset:HOP-MAX_OFFSET-offset]):
        return dict(stats, reason="local_burst")
    return dict(stats, reason="supported")


def refit(mic: np.ndarray, context: np.ndarray) -> np.ndarray | None:
    """Repeat the production per-hop fit and its stability checks without sharing taps."""
    ref = context[-HOP:]
    weights = fir.fit_local_fir(ref, mic, TAPS, 0.01)
    echo = signal.lfilter(weights, [1.0], context.astype(np.float64))[-HOP:]
    clean = mic.astype(np.float64) - echo
    if (not np.isfinite(clean).all() or np.max(np.abs(clean)) > 0.99
            or np.mean(clean ** 2) > 1.2 * np.mean(mic.astype(np.float64) ** 2)
            or abs(fir.normalized_corr(ref, clean)) > max(0.98 * abs(fir.normalized_corr(ref, mic)), 0.12)):
        return None
    return clean


def apply(mic: np.ndarray, remote: np.ndarray, baseline: np.ndarray,
          report: dict, segments: list[dict]) -> tuple[np.ndarray, list[dict]]:
    """Return a lab copy of the role-masked ASR input plus a per-hop decision log."""
    params, thresholds = report["parameters"], report["summary"]
    if not (report["profile"] == "conservative" and report["role_policy"] == "preserve_local"
            and params["sample_rate"] == RATE and params["hop_sec"] == 2 and params["window_sec"] == 8
            and params["fit_tail_ms"] == 80 and params["regularization"] == 0.01
            and len(baseline) == len(mic) == len(remote) and baseline.dtype == np.float32
            and len(segments) == math.ceil(len(mic) / HOP)):
        raise ValueError("incompatible FIR baseline")
    fixed_delay = params["delay_samples"]
    out = baseline.copy()
    decisions = []
    for index, row in enumerate(segments):
        start, end = index * HOP, (index + 1) * HOP
        if row["index"] != index or row["start_sec"] != start / RATE or row["end_sec"] != round(min(end, len(mic)) / RATE, 3):
            raise ValueError("segment timeline mismatch")
        if (row["state"] != "remote_only" or row["fit_window_index"] != -(index + 1)
                or row["strength"] != 1.0 or row["role_action"] != "pass_mild_fir_flag_remote_active"):
            result = {"reason": "protected"}
        elif thresholds["median_delay_ms"] is None:
            result = {"reason": "no_anchor"}
        elif (end > len(mic) or start - fixed_delay < TAPS + MAX_OFFSET
              or end - fixed_delay + MAX_OFFSET > len(remote)):
            result = {"reason": "edge"}
        else:
            result = anchor(mic[start:end], remote[start - fixed_delay:end - fixed_delay], thresholds)
        decisions.append(dict(index=index, **result))

    # Context and protected output edges belong to this hop only. Reject both
    # sides of a discontinuity; never interpolate across a missing observation.
    jumps = set()
    for left, right in zip(decisions, decisions[1:]):
        if (left["reason"] in {"supported", "already_aligned"}
                and right["reason"] in {"supported", "already_aligned"}
                and abs(left["offset"] - right["offset"]) > MS):
            jumps.update((left["index"], right["index"]))
    weight = np.zeros(HOP)
    weight[TAPS:-TAPS] = signal.windows.tukey(HOP - 2 * TAPS, alpha=0.025)
    for decision in decisions:
        if decision["reason"] != "supported":
            continue
        i = decision["index"]
        if i in jumps:
            decision["reason"] = "jump"
            continue
        start, end = i * HOP, (i + 1) * HOP
        delay = fixed_delay + decision["offset"]
        context = remote[start - delay - TAPS + 1:end - delay]
        local = mic[start:end]
        try:
            proposal = refit(local, context)
        except (ValueError, FloatingPointError, RuntimeError, np.linalg.LinAlgError):
            proposal = None
        if proposal is None or not np.isfinite(proposal).all():
            decision["reason"] = "fit_failed"
            continue
        base = baseline[start:end]
        test = (base + weight * (proposal - base)).astype(np.float32)
        if np.sum(test.astype(np.float64) ** 2) >= np.sum(base.astype(np.float64) ** 2):
            decision["reason"] = "no_reduction"
            continue
        out[start + TAPS:end - TAPS] = test[TAPS:-TAPS]
        decision["reason"] = "applied"
    return out, decisions
