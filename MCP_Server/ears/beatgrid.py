"""Beat grid: one constant tempo and the first downbeat of a whole song.

``rhythm.estimate_tempo`` is good to 0.1 BPM. Over a five-minute song that is
a quarter of a second, far too much for a warp grid. This module fits one grid
to the complete file instead, so it still lands on the beat in the last bar:

1. **Curves.** The file is read in blocks (mono), so length costs no memory.
   Kept are onset curves (spectral flux, 5 ms hop) for the full, low and mid
   range, the energy per millisecond, and a coarse spectrogram.
2. **Tempo.** Autocorrelation gives a first value. Then the song is cut into
   windows of a few bars, and every window is folded onto one bar and compared
   with the average bar. The remaining shift per window is a straight line for
   a wrong tempo and stays at zero for the right one. What is left after the
   fit is reported as ``drift_ms``.
3. **Attack.** The grid is moved to where the energy rises on the beats.
4. **Downbeat.** Kick, backbeat, chord changes and the starts of new sections
   vote for one of the eighths in the bar. Songs usually start on the one, so
   the start of the file counts as well. If the two disagree, the result says
   so in ``downbeat_confidence``.

Everything here is a measurement on audio, not a certainty: rubato, live
drummers and stems without rhythm (pads, vocals) have no usable grid, and the
result says that too (``grid_fit``, ``steady``).
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional

import numpy as np
import soundfile as sf
from scipy import fft as sp_fft
from scipy import signal
from scipy.ndimage import gaussian_filter1d, uniform_filter1d

from ._dsp import next_pow2, num
from .rhythm import HOP_S, spectral_flux

MAX_SONG_S = 1200.0
MIN_BEATS = 8
#: Largest wobble around the fitted grid that still counts as one tempo.
STEADY_MS = 15.0
#: Least share of the rhythmic parts of the song that has to follow the grid.
MIN_GRID_FIT = 0.9

_BLOCK_S = 60.0
_TEMPO_RANGE = (60.0, 200.0)
_SILENT_FLUX = 0.02      # as in rhythm.pick_peaks: below this a band is silent
_MIN_MATCH = 0.4         # correlation a window needs to count as "on the grid"
_MIN_RHYTHM = 0.4        # self-similarity from bar to bar that counts as a rhythm
_ON_GRID_S = 0.015       # how close the file start has to be to a grid line
_BAND_EDGES_HZ = (30, 90, 180, 400, 900, 2000, 4500, 9000, 18000)


# ---------------------------------------------------------------- 1. curves

def _read_curves(path: str) -> Dict:
    try:
        source = sf.SoundFile(path)
    except Exception as exc:  # libsndfile raises its own error types
        # Its message contains the full path; error_string is just the reason.
        reason = getattr(exc, "error_string", type(exc).__name__)
        raise ValueError(f"Could not read the audio file: {reason}") from exc
    with source as f:
        sr, frames = int(f.samplerate), int(f.frames)
        if not 8000 <= sr <= 192000 or not 1 <= f.channels <= 8:
            raise ValueError("Unsupported sample rate or channel count")
        if frames < sr or frames > MAX_SONG_S * sr:
            raise ValueError("Beat grid analysis needs 1 to %d seconds of audio" % MAX_SONG_S)
        hop = max(1, int(round(HOP_S * sr)))
        ms = max(1, int(round(0.001 * sr)))
        step = 10 * hop
        block = max(1, int(_BLOCK_S * sr) // (step * ms)) * step * ms     # whole frames of every curve
        pad = 40 * hop
        bands = {"full": (0.020, 30.0, min(16000.0, sr / 2.0)), "low": (0.040, 20.0, 150.0),
                 "mid": (0.010, 300.0, 6000.0)}
        flux: Dict[str, List[np.ndarray]] = {name: [] for name in bands}
        energy, notes, levels = [], [], []

        n_long = next_pow2(0.15 * sr)
        window = signal.get_window("hann", n_long)
        freqs = sp_fft.rfftfreq(n_long, 1.0 / sr)
        pitch = 69.0 + 12.0 * np.log2(np.maximum(freqs, 1e-9) / 440.0)
        to_notes = np.maximum(0.0, 1.0 - np.abs(pitch - np.arange(43, 97)[:, None]) / 0.75)
        to_notes /= np.maximum(to_notes.sum(axis=1, keepdims=True), 1e-9)
        to_bands = np.array([(freqs >= a) & (freqs < b)
                             for a, b in zip(_BAND_EDGES_HZ, _BAND_EDGES_HZ[1:])], dtype=float)

        for start in range(0, frames, block):
            length = min(block, frames - start)
            a = max(0, start - pad)
            f.seek(a)
            x = f.read(min(frames, start + length + pad) - a, dtype="float32", always_2d=True).mean(axis=1)
            if not np.all(np.isfinite(x)):
                raise ValueError("Audio contains nonfinite samples")
            first, count = (start - a) // hop, int(math.ceil(length / hop))
            for name, (width_s, lo, hi) in bands.items():
                flux[name].append(spectral_flux(x, sr, next_pow2(width_s * sr), hop, lo, hi)[first:first + count])
            y = x[start - a:start - a + length]
            whole = y.size // ms * ms
            energy.append(np.mean(y[:whole].reshape(-1, ms) ** 2, axis=1))
            padded = np.pad(x, n_long // 2)
            offsets = np.arange(start - a, start - a + length, step)
            spectra = np.stack([padded[o:o + n_long] for o in offsets]) * window
            power = np.abs(sp_fft.rfft(spectra, axis=1)) ** 2
            notes.append(power @ to_notes.T)
            levels.append(power @ to_bands.T)

    note_levels = np.log10(np.vstack(notes) + 1e-7)
    return {
        "length_s": frames / sr,
        "fps": sr / hop,
        **{name: np.concatenate(parts) for name, parts in flux.items()},
        "energy": np.concatenate(energy),
        "energy_fps": sr / ms,
        # Only what sticks out of the spectrum: chords, not loudness.
        "notes": note_levels - uniform_filter1d(note_levels, 13, axis=1),
        "levels_db": 10.0 * np.log10(np.vstack(levels) + 1e-7),
        "spectrum_fps": sr / step,
        "spectrum_window_s": n_long / sr,
    }


def _evened(curve: np.ndarray, fps: float) -> np.ndarray:
    """Onset curve with loud and quiet passages evened out; zeros for a silent band."""
    if curve.max() < _SILENT_FLUX:
        return np.zeros_like(curve)
    rms = np.sqrt(uniform_filter1d(curve ** 2, int(8 * fps), mode="reflect"))
    return curve / np.maximum(rms, 0.05 * rms.max())


# ----------------------------------------------------------------- 2. tempo

def _first_tempo(curves: Dict, expected_bpm: Optional[float]) -> Optional[float]:
    """Tempo by autocorrelation.

    Half and double tempo look alike here. ``expected_bpm`` decides between
    them; without it, values around 120 BPM are preferred.
    """
    fps = curves["fps"]
    bpms = np.arange(*_TEMPO_RANGE, 0.02)
    lag = 60.0 / bpms * fps
    score = np.zeros(bpms.size)
    for name in ("full", "low"):
        x = gaussian_filter1d(_evened(curves[name], fps), 2.0)
        x = x - x.mean()
        spec = sp_fft.rfft(x, sp_fft.next_fast_len(2 * x.size))
        ac = sp_fft.irfft(spec * np.conj(spec))[:x.size]
        if ac[0] <= 0:
            continue
        for beats in (1, 2, 4, 8):
            score += np.interp(beats * lag, np.arange(x.size), ac / ac[0], right=0.0)
    if not expected_bpm:
        score *= np.exp(-0.5 * np.log2(bpms / 120.0) ** 2)
    if score.max() <= 0:
        return None
    best = float(bpms[int(np.argmax(score))])
    if expected_bpm:
        best = min((best / 2.0, best, best * 2.0), key=lambda b: abs(math.log2(b / expected_bpm)))
    return best


def _fold(curve: np.ndarray, position: np.ndarray, bins: int) -> np.ndarray:
    """Average ``curve`` over a cyclic ``position`` given in bins."""
    low = np.floor(position).astype(int)
    frac = position - low
    index = np.concatenate([low % bins, (low + 1) % bins])
    weight = np.concatenate([1.0 - frac, frac])
    total = np.bincount(index, weight * np.concatenate([curve, curve]), bins)
    return total / np.maximum(np.bincount(index, weight, bins), 1e-9)


def _repetition(x: np.ndarray, lags: np.ndarray) -> float:
    """How well a curve repeats itself after the best of ``lags``, about 0..1."""
    lags = lags[lags < 0.7 * x.size]
    x = x - x.mean()
    spec = sp_fft.rfft(x, sp_fft.next_fast_len(2 * x.size))
    ac = sp_fft.irfft(spec * np.conj(spec))
    if lags.size == 0 or ac[0] <= 0:
        return 0.0
    return float(np.max(ac[lags] / ac[0] * x.size / (x.size - lags)))


def _circular_match(profiles: np.ndarray, template: np.ndarray) -> np.ndarray:
    """Correlation of every profile with the template, for every shift of the bar."""
    template = template / max(np.linalg.norm(template), 1e-9)
    return sp_fft.irfft(sp_fft.rfft(profiles, axis=1) * np.conj(sp_fft.rfft(template)), template.size, axis=1)


def _fit_grid(curve: np.ndarray, fps: float, bpm: float, beats_per_bar: int, fixed_tempo: bool) -> Dict:
    """Fit ``time = origin + k * period`` to the onset curve of the whole song."""
    period = 60.0 / bpm
    x = gaussian_filter1d(curve, 1.0)
    duration = x.size / fps
    bars = duration / (period * beats_per_bar)
    span = beats_per_bar * int(min(4, max(1, bars // 4))) * period
    centres = np.arange(span / 2.0, max(duration - span / 2.0, span / 2.0) + 1e-6, span / 2.0)
    windows = [np.arange(max(0, int((c - span / 2.0) * fps)), min(x.size, int((c + span / 2.0) * fps)))
               for c in centres]

    # Start where the bars repeat best, then let the fit grow outwards: a tempo
    # that is slightly off has not drifted away yet close to the start.
    bar = int(round(beats_per_bar * period * fps))
    pulse = np.array([_repetition(x[w], np.arange(bar - 2, bar + 3)) for w in windows])
    seed = int(np.argmax(np.convolve(pulse, np.ones(min(5, pulse.size)), "same")))

    origin, away = centres[seed], centres - centres[seed]
    bins = bar
    reach = max(2, int(round(bins / beats_per_bar / 8.0)))       # +- an eighth of a beat
    lags = np.arange(-reach, reach + 1)
    radius = 2
    while True:
        near = np.abs(np.arange(centres.size) - seed) <= radius
        for _ in range(3):
            profiles = np.array([_fold(x[w], (w / fps - origin) / period / beats_per_bar * bins, bins) for w in windows])
            profiles -= profiles.mean(axis=1, keepdims=True)
            profiles /= np.maximum(np.linalg.norm(profiles, axis=1, keepdims=True), 1e-9)
            average = (profiles[near] * np.maximum(pulse[near, None], 0.05)).sum(axis=0)
            match = _circular_match(profiles, average)[:, lags % bins]
            peak = np.argmax(match, axis=1)
            strength = match[np.arange(peak.size), peak]
            shift = lags[peak].astype(float)
            rows = np.flatnonzero((peak > 0) & (peak < lags.size - 1))
            left, mid, right = (match[rows, peak[rows] + d] for d in (-1, 0, 1))
            bend = left - 2.0 * mid + right
            shift[rows] += np.where(bend < 0, 0.5 * (left - right) / np.where(bend < 0, bend, 1.0), 0.0)
            shift *= beats_per_bar * period / bins
            weight = np.where(near, np.maximum(strength - _MIN_MATCH, 0.0), 0.0)
            if np.count_nonzero(weight) < 2:
                break
            if fixed_tempo:
                origin += float(np.average(shift, weights=weight ** 2))
            else:
                slope, offset = np.polyfit(away, shift, 1, w=weight)
                origin += offset + slope * (origin - centres[seed])
                period *= 1.0 + slope
        if radius >= centres.size:
            break
        radius *= 2

    # Which windows really are on this grid? Only those with a rhythm can tell,
    # at whatever tempo. And after a jump inside the song (half a beat too many)
    # they match the bars around the seed far better at another place in the bar.
    smooth = gaussian_filter1d(curve, 3.0)
    wide = int(max(span * fps / 2.0, 1.5 * bar))
    rhythmic = np.array([_repetition(smooth[max(0, int(c * fps) - wide):int(c * fps) + wide],
                                     np.arange(int(0.8 * bar), int(1.25 * bar))) for c in centres]) > _MIN_RHYTHM
    around = _circular_match(profiles, profiles[np.abs(np.arange(centres.size) - seed) <= 2].sum(axis=0))
    here, best = around[:, lags % bins].max(axis=1), around.max(axis=1)
    moved = (best > 0.7) & (1.0 - best < (1.0 - here) / 3.0)
    beats = np.where(moved, np.argmax(around, axis=1) / bins * beats_per_bar, 0.0)
    on_grid = rhythmic & (strength > _MIN_MATCH) & (np.abs(beats - np.round(beats)) <= 0.125)

    # A single odd window (fill, first bar of the drums) says nothing; two do.
    off = np.pad(rhythmic & ~on_grid, 1)
    off = off[1:-1] & (off[:-2] | off[2:])
    wobble = shift[on_grid]
    if wobble.size >= 3:
        padded = np.pad(wobble, 1, mode="reflect")
        wobble = np.median([padded[:-2], padded[1:-1], padded[2:]], axis=0)
    # Whole beats too many or too few leave the grid intact but move the bars.
    turned = np.round(beats)[on_grid] % beats_per_bar != 0
    jumps = 1 + np.flatnonzero((turned[:-3] == turned[1:-2]) & (turned[1:-2] != turned[2:-1])
                               & (turned[2:-1] == turned[3:]))
    return {"period": float(period), "origin": float(origin),
            "grid_fit": 1.0 - np.count_nonzero(off) / np.count_nonzero(rhythmic) if np.count_nonzero(on_grid) >= 2 else 0.0,
            "drift_ms": float(1000.0 * np.max(np.abs(wobble))) if wobble.size else None,
            "bar_jumps_s": [float(t) for t in centres[on_grid][jumps] + span / 4.0]}


# ---------------------------------------------------------------- 3. attack

def _beat_origin(curves: Dict, period: float, origin: float) -> float:
    """Move ``origin`` to the strongest position within the beat, then onto its attack."""
    fps, bins = curves["fps"], int(round(period * curves["fps"])) * 2
    strength = np.zeros(bins)
    for name in ("full", "low"):
        curve = gaussian_filter1d(_evened(curves[name], fps), 1.0)
        profile = _fold(curve, (np.arange(curve.size) / fps - origin) / period * bins, bins)
        if np.ptp(profile) > 0:
            strength += (profile - profile.min()) / np.ptp(profile)
    beat = origin + int(np.argmax(strength)) / bins * period

    # Flux peaks sit a few milliseconds off. The average energy around all beats
    # shows the attack itself: the steepest rise close to the peak.
    energy, rate = curves["energy"], curves["energy_fps"]
    around = np.arange(-60, 61)
    first = math.ceil((0.07 - beat) / period)
    last = math.floor((energy.size / rate - 0.07 - beat) / period)
    index = np.round((beat + np.arange(first, last + 1) * period) * rate).astype(int)[:, None] + around
    index = index[(index[:, 0] >= 0) & (index[:, -1] < energy.size)]
    if index.shape[0] < 2:
        return beat
    level = energy[index]
    rise = np.log10(level[:, 60:75].max(axis=1) + 1e-9) - np.log10(level[:, 30:55].mean(axis=1) + 1e-9)
    mean = np.sqrt(level[rise >= np.median(rise)]).mean(axis=0)
    close = np.exp(-0.5 * (around[:-1] / 12.0) ** 2)
    steepest = int(np.argmax(np.diff(gaussian_filter1d(mean, 1.0)) * close))
    top = mean[steepest:steepest + 15].max()
    floor = mean[max(0, steepest - 15):steepest + 1].min()
    if top <= floor:
        return beat
    threshold = floor + 0.3 * (top - floor)
    j = steepest
    while j > 0 and mean[j] > threshold:
        j -= 1
    fraction = min(1.0, max(0.0, (threshold - mean[j]) / max(mean[j + 1] - mean[j], 1e-12)))
    return beat + (around[j] + fraction) / rate


# -------------------------------------------------------------- 4. downbeat

def _change(values: np.ndarray, times: np.ndarray, span_s: float, curves: Dict) -> np.ndarray:
    """How different the ``span_s`` after each time is from the ``span_s`` before."""
    rate, gap = curves["spectrum_fps"], curves["spectrum_window_s"] / 2.0
    total = np.vstack([np.zeros((1, values.shape[1])), np.cumsum(values, axis=0)])
    n = values.shape[0]

    def cut(seconds):
        return np.clip(np.ceil(seconds * rate).astype(int), 0, n)

    a, b = cut(times - gap - span_s), cut(times - gap)
    c, d = cut(times + gap / 2.0), cut(times + gap + span_s)
    ok = (b - a >= 0.6 * span_s * rate) & (d - c >= 0.6 * span_s * rate)
    out = np.zeros(times.size)
    before = (total[b[ok]] - total[a[ok]]) / (b - a)[ok][:, None]
    after = (total[d[ok]] - total[c[ok]]) / (d - c)[ok][:, None]
    out[ok] = np.linalg.norm(after - before, axis=1)
    return out


def _votes(change: np.ndarray, place: np.ndarray, places: int, reach: int, least: float) -> np.ndarray:
    """Share of the local maxima of ``change`` that falls on each place in the bar."""
    votes = np.zeros(places)
    if change.size == 0:
        return votes
    limit = max(least, 0.35 * change.max())
    for i, value in enumerate(change):
        if value >= limit and value >= change[max(0, i - reach):i + reach + 1].max():
            votes[place[i]] += value ** 2
    # A single vote may be chance; it takes a few to count in full.
    count = np.count_nonzero(change >= limit)
    return votes / votes.sum() * min(1.0, count / 4.0) if votes.sum() > 0 else votes


def _bar_evidence(curves: Dict, period: float, beat: float, beats_per_bar: int) -> np.ndarray:
    """Score for each eighth of the bar (counted from ``beat``) to be the one."""
    places, eighth, fps = 2 * beats_per_bar, period / 2.0, curves["fps"]
    index = np.arange(math.ceil((-0.05 - beat) / eighth), math.floor((curves["length_s"] - beat) / eighth))
    times, place = beat + index * eighth, index % places

    def accents(name):
        curve = _evened(curves[name], fps)
        frames = np.arange(curve.size)
        reach = range(-6, 7)      # +-30 ms
        value = np.max([np.interp(times * fps + d, frames, curve, left=0.0, right=0.0) for d in reach], axis=0)
        mean = np.array([value[place == p].mean() if np.any(place == p) else 0.0 for p in range(places)])
        return mean / mean.max() if mean.max() > 0 else mean

    low, mid = accents("low"), accents("mid")
    score = low.copy()
    if beats_per_bar == 4:        # snare or clap on two and four
        score += 0.5 * (np.roll(mid, -2) + np.roll(mid, -6)) - 0.5 * (mid + np.roll(mid, -4))
    chords = _change(curves["notes"], times, 1.5 * period, curves)
    typical = float(np.median(chords[chords > 0])) if np.any(chords > 0) else 0.0
    score += 1.5 * _votes(chords, place, places, 3, 1.3 * typical)
    # 8 dB: summed over the bands, so an instrument comes in or drops out.
    score += 1.5 * _votes(_change(curves["levels_db"], times, 8.0 * period, curves), place, places, 8, 8.0)
    return score


def _first_sound(curves: Dict) -> float:
    level = 10.0 * np.log10(gaussian_filter1d(curves["energy"], 3.0) + 1e-12)
    return float(np.argmax(level > np.quantile(level, 0.95) - 50.0)) / curves["energy_fps"]


def _find_downbeat(curves: Dict, period: float, beat: float, beats_per_bar: int) -> Dict:
    eighth, places = period / 2.0, 2 * beats_per_bar
    bar = beats_per_bar * period
    evidence = _bar_evidence(curves, period, beat, beats_per_bar)
    first = _first_sound(curves)

    def nearest(t):
        k = round((t - beat) / eighth)
        return int(k) % places, abs(beat + k * eighth - t)

    # Songs start on the one, and stems of one song all start with the file,
    # even if their instrument only comes in later.
    start = np.zeros(places)
    file_place, file_off = nearest(0.0)
    if file_off <= _ON_GRID_S:
        start[file_place] += 3.0 if first > bar else 0.75
    sound_place, sound_off = nearest(first)
    if sound_off <= 2.0 * _ON_GRID_S and first <= bar:
        start[sound_place] += 0.75
    total = evidence + start
    best = int(np.argmax(total))

    def first_bar_line(p):
        line = beat + p * eighth
        after = 0.0 if abs(line / bar - round(line / bar)) * bar <= _ON_GRID_S else first
        return line + math.ceil((after - period / 4.0 - line) / bar) * bar

    ranked = np.argsort(-total)
    clear = total[ranked[0]] - total[ranked[1]] >= 0.75
    # What the music alone says, without the start of the file.
    musical = float(evidence[best] - np.delete(evidence, best).max())
    if clear and musical >= 0.25 and start[best] > 0:
        confidence = "high"
    elif clear and (musical >= 0.25 or (start[best] > 0 and musical > -0.75)):
        confidence = "medium"
    else:
        confidence = "low"
    return {"downbeat_s": float(first_bar_line(best)), "downbeat_confidence": confidence,
            "other_downbeats_s": [num(first_bar_line(int(p)), 3) for p in ranked[1:3]],
            "first_sound_s": first}


# ------------------------------------------------------------------- public

def _round_tempo(bpm: float, length_s: float) -> float:
    """The roundest tempo that hardly differs at the end of the song.

    Whole numbers get more room (10 ms): most songs are made with one, and
    hitting it that closely by chance is unlikely.
    """
    for digits, room_s in ((0, 0.010), (1, 0.004), (2, 0.004), (3, 0.004)):
        rounded = round(bpm, digits)
        if abs(rounded - bpm) / bpm * length_s <= room_s:
            return rounded
    return round(bpm, 4)


def find_beat_grid(path: str, bpm: Optional[float] = None, expected_bpm: Optional[float] = None,
                   beats_per_bar: int = 4) -> Dict:
    """Constant tempo and first downbeat of an audio file (see module docstring).

    Args:
        path: Audio file, 1 second to 20 minutes, anything libsndfile reads.
        bpm: Known tempo; only the position of the beats is measured then.
        expected_bpm: Rough tempo, used to tell 87 from 174 BPM.
        beats_per_bar: Beats per bar, 4 for 4/4.

    Returns a JSON-serialisable dict: ``bpm`` (rounded as far as the song
    length allows) and ``bpm_measured``; ``downbeat_s``, the first bar line
    (slightly negative if the file starts just behind it), with
    ``downbeat_confidence`` ("high", "medium", "low") and the next best
    ``other_downbeats_s``; ``grid_fit`` (0..1, share of the rhythmic parts that
    follow the grid), ``drift_ms`` (largest deviation from it) and ``steady``;
    ``bar_jumps_s``, where a few beats too many or too few move the bar lines.

    Raises ValueError if the file cannot be read or has no measurable beat.
    """
    curves = _read_curves(path)
    first = float(bpm) if bpm else _first_tempo(curves, expected_bpm)
    if not first or curves["length_s"] * first / 60.0 < MIN_BEATS:
        raise ValueError("No beat found (silence, no rhythm, or shorter than %d beats)" % MIN_BEATS)
    fit = _fit_grid(_evened(curves["full"], curves["fps"]), curves["fps"], first, beats_per_bar, bool(bpm))
    period = fit["period"]
    beat = _beat_origin(curves, period, fit["origin"])
    result = _find_downbeat(curves, period, beat, beats_per_bar)
    measured = 60.0 / period
    drift = fit["drift_ms"]
    return {
        "bpm": float(bpm) if bpm else _round_tempo(measured, curves["length_s"]),
        "bpm_measured": num(measured, 4),
        "downbeat_s": num(result["downbeat_s"], 4),
        "downbeat_confidence": result["downbeat_confidence"],
        "other_downbeats_s": result["other_downbeats_s"],
        "grid_fit": num(fit["grid_fit"], 2),
        "drift_ms": num(drift, 1),
        "bar_jumps_s": [num(t, 1) for t in fit["bar_jumps_s"]],
        "steady": bool(drift is not None and drift <= STEADY_MS and fit["grid_fit"] >= MIN_GRID_FIT),
        "first_sound_s": num(result["first_sound_s"], 3),
        "length_s": num(curves["length_s"], 3),
    }
