"""Frame-level monophonic tracking and stable syllable pitches."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .alignment import syllables
from .model import AlignedWord, Note, Settings
from .tasks import worker_progress


def hz_to_note(hz: float) -> int | None:
    """Round to the nearest semitone and octave-fold into the YARG vocal range."""
    if not math.isfinite(hz) or hz <= 0:
        return None
    return _fold_pitch(round(69 + 12 * math.log2(hz / 440)))


def _fold_pitch(midi: int) -> int:
    if midi < 36:
        midi += 12 * math.ceil((36 - midi) / 12)
    if midi > 84:
        midi -= 12 * math.ceil((midi - 84) / 12)
    return midi


def _frames(y: np.ndarray, settings: Settings) -> np.ndarray:
    import librosa
    from scipy.ndimage import median_filter

    sr, hop = 16000, 160
    if settings.tracker == "torchcrepe":
        import torch
        import torchcrepe
        from .separation import device_name
        tensor = torch.from_numpy(y).unsqueeze(0)
        with torch.inference_mode():
            hz, confidence = torchcrepe.predict(tensor, sr, hop, 55, 1100, model="tiny",
                                                batch_size=256, device=device_name(settings.device),
                                                return_periodicity=True)
        f0 = hz[0].cpu().numpy()
        f0[confidence[0].cpu().numpy() < .35] = np.nan
    else:
        # Bound pYIN's Viterbi working set. Keep context at chunk boundaries.
        count = len(y) // hop + 1
        f0 = np.full(count, np.nan)
        for first in range(0, count, 1500):
            worker_progress("Pitch", 5 + round(85 * first / count), f"Tracking pitch at {first / 100:.0f} s")
            last = min(first + 1500, count)
            left, right = max(0, first - 20), min(count, last + 20)
            segment = y[left * hop:right * hop]
            hz, voiced, _ = librosa.pyin(segment, fmin=55, fmax=1100, sr=sr,
                                         frame_length=1024, hop_length=hop)
            hz[~voiced] = np.nan
            f0[first:last] = hz[first-left:last-left]
    rms = librosa.feature.rms(y=y, frame_length=1024, hop_length=hop)[0]
    f0 = f0[:len(rms)]
    f0[rms[:len(f0)] < max(1e-5, np.percentile(rms, 90) * .025)] = np.nan
    valid = np.isfinite(f0)
    if valid.any() and settings.smoothing > 1:
        positions = np.arange(len(f0))
        filled = np.interp(positions, positions[valid], f0[valid])
        f0[valid] = median_filter(filled, size=settings.smoothing | 1, mode="nearest")[valid]
    return f0



# Both trackers return one centered pitch measurement every 10 ms.
FPS = 100
SLIDE_FRAMES = 8
MAX_HELD_SECONDS = 4.0


def _frame(seconds: float) -> int:
    return math.ceil(seconds * FPS - 1e-8)


def _stable_targets(midi: np.ndarray, dwell: int) -> np.ndarray:
    """Pitch at each window start, or NaN when the voice drops out or wanders."""
    if len(midi) < dwell:
        return np.empty(0)
    windows = np.lib.stride_tricks.sliding_window_view(midi, dwell)
    stable = np.ptp(windows, axis=1) <= 1.2  # tolerate vibrato around one target
    targets = np.full(len(windows), np.nan)
    targets[stable] = np.median(windows[stable], axis=1)
    return targets


def _pitch_changes(targets: np.ndarray) -> list[tuple[int, int]]:
    changes = []
    for index in np.flatnonzero(np.isfinite(targets)):
        pitch = round(float(targets[index]))
        if not changes or abs(pitch - changes[-1][1]) > 1:
            changes.append((int(index), pitch))
    return changes


def _held_end(word: Note, next_start: float, duration: float, midi: np.ndarray,
              energy: np.ndarray, minimum_ms: int) -> float:
    from scipy.ndimage import binary_closing

    limit = min(duration, next_start - .03, word.start + MAX_HELD_SECONDS)
    if isinstance(word, AlignedWord):
        limit = min(limit, word.latest_end)
    if not minimum_ms or limit - word.end + 1e-8 < minimum_ms / 1000:
        return word.end

    first = max(_frame(word.start), _frame(word.end) - SLIDE_FRAMES)
    boundary = _frame(word.end) - first
    tail = midi[first:_frame(limit)].copy()
    if boundary < 2 or boundary >= len(tail):
        return word.end
    rms = energy[first:first + len(tail)]
    # A short RMS window catches rests that the tracker's longer window smears.
    audible = rms >= max(1e-5, .08 * np.median(rms[:boundary]))
    tail[~audible] = np.nan
    targets = _stable_targets(tail, SLIDE_FRAMES)
    if not np.isfinite(targets).any():
        return word.end
    supported = np.convolve(np.isfinite(targets), np.ones(SLIDE_FRAMES), mode="full") > 0
    # A pitched glide between two confirmed plateaus is still one sung vowel.
    transition = binary_closing(supported, structure=np.ones(6))
    voiced = np.isfinite(tail)
    # CREPE may briefly lose periodicity at a pitch step in continuous sound.
    voiced |= binary_closing(voiced, structure=np.ones(3))
    supported |= transition & audible & voiced
    if not supported[max(0, boundary - 3):boundary].all():
        return word.end
    gaps = np.flatnonzero(~supported[boundary:])
    stop = boundary + int(gaps[0]) if gaps.size else len(tail)
    end = min(limit, (first + stop) / FPS)
    return end if end - word.end + 1e-8 >= minimum_ms / 1000 else word.end


def _syllable_bounds(word: Note, count: int, midi: np.ndarray, energy: np.ndarray) -> list[float]:
    from scipy.signal import find_peaks

    bounds = [word.start, word.end]
    if count == 1:
        return bounds
    first, last = _frame(word.start), _frame(word.end)
    rms = energy[first:last]
    candidates = []
    if len(rms) and rms.max() > 1e-5:
        dips, props = find_peaks(-rms / rms.max(), prominence=.16, distance=3)
        candidates.extend(zip(props["prominences"], dips))
    # Shorter plateaus can mark quick articulated syllables as well as long slides.
    changes = _pitch_changes(_stable_targets(midi[first:last], 4))
    for (_, previous), (index, pitch) in zip(changes, changes[1:]):
        candidates.append((min(1., abs(pitch - previous) / 6), index))

    spacing = min(.06, (word.end - word.start) / (2 * count))
    for _, index in sorted(candidates, reverse=True):
        point = (first + index) / FPS
        if min(abs(point - edge) for edge in bounds) >= spacing:
            bounds.append(point)
            if len(bounds) == count + 1:
                break
    bounds.sort()
    # Keep every chosen acoustic boundary and distribute missing cuts within gaps.
    lengths = np.diff(bounds)
    parts = np.ones(len(lengths), dtype=int)
    for _ in range(count - len(lengths)):
        parts[np.argmax(lengths / parts)] += 1
    return [float(t) for a, b, n in zip(bounds, bounds[1:], parts)
            for t in np.linspace(a, b, n, endpoint=False)] + [word.end]


def _syllable_notes(start: float, end: float, lyric: str, phrase: int,
                    midi: np.ndarray, slides: bool) -> list[Note]:
    first = _frame(start)
    frames = midi[first:_frame(end)]
    dwell = min(SLIDE_FRAMES, max(3, len(frames) // 2))
    targets = _stable_targets(frames, dwell)
    stable = np.isfinite(targets)
    coverage = (np.count_nonzero(np.convolve(stable, np.ones(dwell), mode="full"))
                if stable.any() else 0)
    if coverage < max(3, len(frames) * .55):
        return [Note(start, end, 60, lyric + "#", phrase)]

    if slides and end - start >= .5:
        changes = _pitch_changes(targets)
    else:
        changes = []
    if len(changes) < 2:
        # Pick the best-supported sung pitch even when slides are disabled.
        values = np.rint(targets[stable]).astype(int)
        pitches, votes = np.unique(values, return_counts=True)
        changes = [(0, int(pitches[np.argmax(votes)]))]
    result = []
    for i, (offset, pitch) in enumerate(changes):
        a = start if i == 0 else (first + offset) / FPS
        b = (first + changes[i + 1][0]) / FPS if i + 1 < len(changes) else end
        folded = _fold_pitch(pitch)
        if result and abs(result[-1].pitch - folded) <= 1:
            previous = result.pop()
            a, lyric_text, folded = previous.start, previous.lyric, previous.pitch
        else:
            lyric_text = "+" if i else lyric
        result.append(Note(a, b, folded, lyric_text, phrase))
    return result


def pitch_notes(vocals: Path, notes: list[Note], settings: Settings) -> list[Note]:
    import librosa
    from scipy.ndimage import median_filter

    wave, sr = librosa.load(vocals, sr=16000, mono=True)
    pitches = _frames(wave, settings)
    midi = np.full(len(pitches), np.nan)
    voiced = np.isfinite(pitches) & (pitches > 0)
    midi[voiced] = 69 + 12 * np.log2(pitches[voiced] / 440)
    energy = librosa.feature.rms(y=wave, frame_length=320, hop_length=160)[0]
    energy = median_filter(energy, size=3, mode="nearest")
    duration = len(wave) / sr
    worker_progress("Pitch", 92, "Finding held vowels, syllable boundaries and pitch changes")
    result = []
    for index, word in enumerate(notes):
        if word.lyric.endswith(("#", "^")) or word.lyric == "+":
            result.append(Note(word.start, word.end, word.pitch, word.lyric, word.phrase))
            continue
        next_start = notes[index + 1].start if index + 1 < len(notes) else math.inf
        end = _held_end(word, next_start, duration, midi, energy, settings.hold_threshold_ms)
        # An enhanced-LRC timestamp can divide a word. Preserve that explicit join.
        text = word.lyric.removesuffix("-")
        parts = syllables(text, settings.language)
        if word.lyric.endswith("-"):
            parts[-1] += "-"
        bounds = _syllable_bounds(word, len(parts), midi, energy)
        bounds[-1] = end
        for a, b, lyric in zip(bounds, bounds[1:], parts):
            result.extend(_syllable_notes(a, b, lyric, word.phrase, midi, settings.slides))
    return result
