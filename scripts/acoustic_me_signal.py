"""Paired, signed-lag acoustic evidence for offline mic ownership, not a speaker ID."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass

import numpy as np
from scipy import fft, ndimage, signal
import soundfile as sf

from acoustic_me_corpus import CLEAN, MIC_ASR, RAW, local, require

RATE = 8000
HOP = 160  # 20 ms
FRAME = 2 * HOP
BLOCK = RATE * 10
MARGIN = RATE // 2
HP = signal.butter(2, 170, fs=RATE, btype="highpass", output="sos").astype("f")
TAPER = np.hanning(FRAME).astype("f")


def power_db(x):
    return 10 * np.log10(np.maximum(x, 1e-12))


def lag(mic, remote):
    """GCC-PHAT peak, mic time minus digital time. A negative capture offset is valid."""
    n = fft.next_fast_len(len(mic) + len(remote))
    cross = fft.rfft(mic, n) * fft.rfft(remote, n).conj()
    phase = cross / np.maximum(np.abs(cross), np.abs(cross).max() * 1e-4 + 1e-10)
    corr = np.abs(fft.irfft(phase, n))
    peaks = np.r_[corr[-MARGIN:], corr[:MARGIN]]
    index = int(peaks.argmax())
    ratio = float(peaks[index] / max(float(peaks.std()), 1e-6))
    return index - MARGIN, ratio


def channel(source, start, count):
    require(source.samplerate % RATE == 0 and source.channels in (1, 2), "unsupported_pcm")
    scale = source.samplerate // RATE
    source.seek(start * scale)
    samples = source.read(count * scale, dtype="float32", always_2d=True)
    require(len(samples) == count * scale and np.isfinite(samples).all(), "invalid_pcm")
    mono = signal.resample_poly(samples.mean(axis=1), 1, scale)
    return signal.sosfilt(HP, mono)


def similarity(spectra):
    """Test whether adjacent digital spectra explain the same speech despite level changes."""
    def normalized(spec):
        magnitude = np.abs(spec[:, 7:142])
        return magnitude / np.maximum(np.linalg.norm(magnitude, axis=1, keepdims=True), 1e-8)

    raw, digital, clean = map(normalized, spectra)
    padded = np.pad(digital, ((2, 2), (0, 0)))

    def best(target):
        return np.maximum.reduce([np.sum(target * padded[i:i + len(target)], axis=1) for i in range(5)])

    return np.stack((best(raw), best(clean)), axis=1)


def features(tracks, start, stop):
    """Use context only to estimate delay. Centre all evidence on the mic clock."""
    mic, remote = tracks[:2]
    shift, ratio = lag(mic, remote)
    at = np.arange(start, stop, HOP)
    positions = at - shift
    valid = (positions >= 0) & (positions + FRAME <= len(remote))
    frames = []
    for i, track in enumerate(tracks):
        index = positions.clip(0, len(remote) - FRAME) if i == 1 else at
        frames.append(np.lib.stride_tricks.sliding_window_view(track, FRAME)[index])
    raw, digital, residual, _ = frames
    levels = power_db(np.stack([np.mean(x * x, axis=1) for x in frames], axis=1))
    # Silence over *all* allowed lags and tails needs no correlation peak.
    unshifted = np.lib.stride_tricks.sliding_window_view(remote, FRAME)[at]
    reference = power_db(np.mean(unshifted * unshifted, axis=1))

    # Local coherence must be at the measured lag, not just anywhere inside the word.
    spectra = [fft.rfft(x * TAPER) for x in (raw, digital, residual)]
    cross = spectra[0] * spectra[1].conj()
    peak = np.max(np.abs(cross), axis=1, keepdims=True)
    corr = np.abs(fft.irfft(cross / np.maximum(np.abs(cross), peak * 0.002 + 1e-9)))
    sync = np.maximum(corr[:, :25].max(1), corr[:, -24:].max(1))
    # A voiced residual must have pitch structure as well as energy.
    padded = fft.rfft(residual * TAPER, n=2 * FRAME)
    auto = fft.irfft(np.abs(padded) ** 2)
    pitch = auto[:, 20:107].max(1) / np.maximum(auto[:, 0], 1e-8)
    bands = np.stack([power_db((np.abs(x[:, 8:136]).reshape(-1, 8, 16) ** 2).mean(2))
                      for x in spectra], axis=1)
    confidence = valid & (ratio >= 12)
    crest = np.max(np.abs(residual), axis=1) / np.maximum(np.sqrt(np.mean(residual ** 2, axis=1)), 1e-8)
    return levels, sync, pitch, bands, confidence, np.full(len(at), shift), reference, similarity(spectra), crest


@dataclass
class Evidence:
    levels: np.ndarray
    shift: np.ndarray
    valid: np.ndarray
    masks: dict[str, np.ndarray]
    calibration: dict

    def interval(self, start_ms, end_ms):
        """Count only centres inside the requested half-open interval, never expand a short word."""
        if start_ms < 0 or start_ms >= end_ms or end_ms > (len(self.shift) + 1) * 20:
            return None
        a, b = max(0, (start_ms - 1) // 20), (end_ms - 1) // 20
        if b <= a:
            return None
        valid = self.valid[a:b]
        delays = self.shift[a:b][valid]
        return {"frames": b - a, "aligned": int(valid.sum()),
                "lag_ms": float(np.median(delays) / 8) if len(delays) else None,
                "level_db": [round(float(v), 1) if i != 1 or valid.all() else None
                             for i, v in enumerate(power_db(np.mean(10 ** (self.levels[a:b] / 10), 0)))],
                **{name: int(mask[a:b].sum()) for name, mask in self.masks.items()}}


def classify(levels, sync, pitch, bands, valid, shift, reference, likeness, crest):
    mic, remote, clean, _ = levels.T
    # Calibrate on coherent playback in this recording, not on role decisions or ASR text.
    playback = valid & (remote > -55)
    coherent = playback & (sync >= 0.19) & (mic > -62)
    floor = float(np.clip(np.percentile(clean, 10), -65, -46))
    coupled = playback & (likeness[:, 0] >= 0.88)
    anchors = coherent & coupled & (remote > -38)
    calibrated = int(anchors.sum()) >= 80
    voice = (clean > max(-53, floor + 9)) & (pitch > 0.36)
    voice &= ndimage.uniform_filter1d(voice.astype(float), 5, mode="constant") >= 0.39
    # Allow for echo tails and abstain if the alignment is missing around a transition.
    guard = ndimage.maximum_filter1d(remote, size=9, mode="nearest")
    floor_guard = ndimage.maximum_filter1d(reference, size=61, mode="constant", cval=0)
    stable = ndimage.minimum_filter1d(valid.astype(int), size=9, mode="constant") == 1
    gap = (stable & (guard < -61)) | (floor_guard < -61)
    extra = np.zeros(len(valid), dtype=bool)
    if calibrated:
        # Relative transfer in eight speech bands. Compare both raw and FIR residual
        # against a conservative in-session upper envelope of coupled playback.
        envelope = []
        for i in (0, 2):
            levels_db = bands[:, i] - bands[:, 1]
            budget = np.percentile(levels_db[anchors], 75, axis=0)
            envelope.append(levels_db > budget + 7)
        extra = (envelope[0] & envelope[1]).sum(1) >= 2
    # A pass-through FIR interval can still be pure echo. High residual level
    # alone is not independent speech, even if the sound is strongly voiced.
    novel = voice & (likeness[:, 1] < 0.86)
    independent = (voice & gap) | (novel & playback & extra)
    independent &= ndimage.uniform_filter1d(independent.astype(float), 5, mode="constant") >= 0.39
    masks = {"playback": playback, "gap": gap, "echo": coherent, "voice": voice,
             "coupled": coupled, "novel": novel,
             "impulse": (crest >= 6) & (pitch < 0.36) & (clean > floor + 3),
             "attenuated": mic - clean > 8, "local": independent,
             "double": independent & playback, "quiet": clean < floor + 5}
    return Evidence(levels, shift, valid, masks, {"noise_db": round(floor, 1),
                    "echo_anchors": int(anchors.sum()), "calibrated": calibrated})


def measure(session):
    blocks = []
    with ExitStack() as stack:
        sources = [stack.enter_context(sf.SoundFile(local(session, path))) for path in (*RAW, CLEAN, MIC_ASR)]
        lengths = [s.frames * RATE // s.samplerate for s in sources]
        require(max(lengths) - min(lengths) <= RATE and min(lengths) >= RATE * 2, "unaligned_tracks")
        stop = min(lengths) - FRAME + 1
        for offset in range(0, stop, BLOCK):
            left = max(0, offset - RATE)
            right = min(min(lengths), offset + BLOCK + RATE)
            tracks = [channel(s, left, right - left) for s in sources]
            blocks.append(features(tracks, offset - left, min(offset + BLOCK, stop) - left))
    return classify(*(np.concatenate(parts) for parts in zip(*blocks)))
