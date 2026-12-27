"""Align supplied words to isolated singing and preserve explicit lyric anchors."""
from __future__ import annotations

import difflib
import logging
import re
import statistics
from collections import defaultdict
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

import pyphen

from .model import AlignedWord, Line, LineTiming, Settings
from .tasks import Task, compute, worker_progress
from .weights import prepare_whisper

log = logging.getLogger(__name__)

WINDOW_TOLERANCE = 3.0      # seconds a word may sit outside its LRC line window
SNAP_LIMIT = 1.5            # max distance (s) a word is moved to reach singing
MIN_VOICED_RATIO = .5       # words with less voiced overlap than this get snapped
MAX_INTERPOLATED = .5       # lines with more guessed words than this use fallback


@lru_cache(maxsize=16)
def _dictionary(language: str) -> pyphen.Pyphen | None:
    code = pyphen.language_fallback("en_US" if language == "en" else language)
    return pyphen.Pyphen(lang=code) if code else None


def syllables(word: str, language: str = "en") -> list[str]:
    """Encode soft syllable joins and retain printed hyphens using '='."""
    dictionary = _dictionary(language)
    parts = word.split("-")
    output = []
    for i, part in enumerate(parts):
        if not part:
            continue
        match = re.fullmatch(r"(\W*)([\w’']+)(\W*)", part)
        pieces = [part]
        if dictionary and match:
            pieces = dictionary.inserted(match[2]).split("-")
            pieces[0] = match[1] + pieces[0]
            pieces[-1] += match[3]
        pieces = [piece + "-" for piece in pieces[:-1]] + [pieces[-1]]
        if i < len(parts) - 1:
            pieces[-1] += "="
        output.extend(pieces)
    return output or [word]


def _from_words(start: float, end: float, text: str, phrase: int) -> list[AlignedWord]:
    words = text.split()
    step = (end - start) / len(words) if words else 0
    return [AlignedWord(start + i * step, start + (i + 1) * step, 60, word, phrase, end)
            for i, word in enumerate(words) if step > .001]


# ---------------------------------------------------------------- voice activity

def _voiced_regions(wave, sr: int, hop: int = 512) -> list[tuple[float, float]]:
    """Return (start, end) seconds where the stem is actually singing."""
    import numpy as np
    import librosa

    rms = librosa.feature.rms(y=wave, hop_length=hop)[0]
    if not rms.size:
        return []
    threshold = max(float(np.percentile(rms, 95)) * .12, 1e-5)
    step = hop / sr
    regions: list[list[float]] = []
    start = None
    for i, active in enumerate(rms > threshold):
        if active and start is None:
            start = i
        elif not active and start is not None:
            regions.append([start * step, i * step])
            start = None
    if start is not None:
        regions.append([start * step, len(rms) * step])
    merged: list[list[float]] = []
    for a, b in regions:                       # close gaps shorter than 150 ms
        if merged and a - merged[-1][1] < .15:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged if b - a >= .05]


def _snap(words: list[tuple[float, float]], regions: list[tuple[float, float]]
          ) -> tuple[list[tuple[float, float]], bool]:
    """Move words that sit over silence into the nearest singing region."""
    if not regions:
        return words, False
    changed = False
    out = []
    previous = 0.
    for a, b in words:
        length = max(b - a, .001)
        voiced = sum(max(0., min(b, rb) - max(a, ra)) for ra, rb in regions)
        if voiced / length >= MIN_VOICED_RATIO:
            out.append((a, b))
            previous = b
            continue
        mid = (a + b) / 2
        best, distance = None, None
        for ra, rb in regions:
            d = 0. if ra <= mid <= rb else min(abs(mid - ra), abs(mid - rb))
            if distance is None or d < distance:
                best, distance = (ra, rb), d
        if best is None or distance > SNAP_LIMIT:
            out.append((a, b))
            previous = b
            continue
        new_a = max(best[0], previous)
        new_b = min(new_a + length, best[1])
        if new_b - new_a < .03:
            out.append((a, b))
            previous = b
            continue
        out.append((new_a, new_b))
        previous = new_b
        changed = True
    return out, changed


# ---------------------------------------------------------------- forced alignment

def _forced(path: Path, text: str, language: str, device: str
            ) -> tuple[list[tuple[float, float, str]], list[tuple[float, float]]]:
    """Align the whole lyric text as one block; return flat words plus voiced regions."""
    import librosa
    import stable_whisper
    from .separation import device_name

    selected = device_name(device)
    size = "small" if str(selected).startswith("cuda") else "base"
    prepare_whisper(size)
    worker_progress("Alignment", -1, f"Aligning supplied lyrics with Whisper {size}")
    # float32 everywhere: GTX 16-series cards have unreliable fp16.
    model = stable_whisper.load_model(size, device=selected).float()
    wave, sr = librosa.load(path, sr=16000, mono=True)
    lang = language.split("_")[0].split("-")[0]
    result = model.align(wave, text, language=lang, original_split=True,
                         regroup=False, verbose=None)
    if result is None:
        raise RuntimeError("The aligner could not place the lyrics in this audio.")
    words = [(float(w.start), float(w.end), w.word.strip())
             for seg in result.segments for w in seg.words]
    return words, _voiced_regions(wave, sr)


def _norm(word: str) -> str:
    return re.sub(r"[\W_]+", "", word.lower().replace("’", "'"))


def _match(supplied: list[str], heard: list[tuple[float, float, str]]
           ) -> list[tuple[float, float] | None]:
    """Map every supplied word to a heard (start, end), or None when unmatched."""
    a = [_norm(w) for w in supplied]
    b = [_norm(w[2]) for w in heard]
    out: list[tuple[float, float] | None] = [None] * len(a)
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            for k in range(i2 - i1):
                out[i1 + k] = (heard[j1 + k][0], heard[j1 + k][1])
    return out


def _regroup(tokens: list[str], owner: list[int], heard, voiced,
             windows: list[tuple[float, float, str]], synced: bool, duration: float
             ) -> tuple[list[list[tuple[float, float, str]]], list[str]]:
    """Rebuild per-line rows from flat words. Never depends on the aligner's segment count."""
    spans = _match(tokens, heard)
    guessed: set[int] = set()
    n = len(tokens)
    i = 0
    while i < n:                               # interpolate unmatched runs
        if spans[i] is not None:
            i += 1
            continue
        j = i
        while j < n and spans[j] is None:
            j += 1
        lo = spans[i - 1][1] if i else 0.
        hi = spans[j][0] if j < n else duration
        hi = min(max(hi, lo + .05 * (j - i)), lo + .5 * (j - i))   # guessed words stay short
        step = (hi - lo) / (j - i)
        for k in range(i, j):
            spans[k] = (lo + (k - i) * step, lo + (k - i + 1) * step)
            guessed.add(k)
        i = j

    by_line: dict[int, list[int]] = defaultdict(list)
    for k, line_index in enumerate(owner):
        by_line[line_index].append(k)

    rows: list[list[tuple[float, float, str]]] = [[] for _ in windows]
    status = ["fallback"] * len(windows)
    bound_prev = 0.
    for li, (s, e, _text) in enumerate(windows):
        idx = by_line.get(li, [])
        if not idx:
            continue
        words = [spans[k] for k in idx]
        adjusted = False
        if synced:                             # LRC times are soft constraints only
            lo, hi = max(0., s - WINDOW_TOLERANCE), min(duration, e + WINDOW_TOLERANCE)
            clamped = [(min(max(a, lo), hi), min(max(b, lo), hi)) for a, b in words]
            adjusted |= clamped != words
            words = clamped
        words, snapped = _snap(words, voiced)
        fixed, bound = [], bound_prev
        for a, b in words:
            a = max(a, bound)
            b = max(b, a + .02)
            fixed.append((a, b))
            bound = b
        share = sum(k in guessed for k in idx) / len(idx)
        if bound > duration + .05 or share > MAX_INTERPOLATED:
            continue                           # this line only uses fallback timing
        bound_prev = bound
        rows[li] = [(a, b, tokens[k]) for (a, b), k in zip(fixed, idx)]
        status[li] = "snapped" if snapped else "interpolated" if share else "adjusted" if adjusted else "aligned"
    return rows, status


# ---------------------------------------------------------------- public entry point

def align(lines: list[Line], path: Path, duration: float, settings: Settings,
          task: Task, line_timings: list[LineTiming] | None = None) -> tuple[list[AlignedWord], list[str]]:
    """Return word-sized notes. Pitch analysis resolves their acoustic syllable boundaries."""
    task.report("Alignment", 5, "Reading lyric timing anchors")
    synced = lines[0].start is not None
    starts = [line.start if line.start is not None else duration * i / len(lines)
              for i, line in enumerate(lines)] + [duration]
    windows = [(max(0., s), min(duration, e), line.text) for line, s, e in
               zip(lines, starts, starts[1:]) if line.text and min(duration, e) > s]
    active = [line for line, s, e in zip(lines, starts, starts[1:])
              if line.text and min(duration, e) > s]
    if not windows:
        raise ValueError("No lyric lines fall within the audio duration.")
    warnings: list[str] = []
    rows: list[list[tuple[float, float, str]]] | None = None
    status: list[str] = []
    if settings.alignment == "auto" and not all(line.chunks for line in active):
        task.report("Alignment", -1, "Aligning supplied lyrics with stable-ts")
        try:
            tokens, owner = [], []
            for i, (_s, _e, text) in enumerate(windows):
                for word in text.split():
                    tokens.append(word)
                    owner.append(i)
            text_block = "\n".join(w[2] for w in windows)
            heard, voiced = compute(task, _forced, path, text_block,
                                    settings.language, settings.device)
            if not heard:
                raise ValueError("The aligner returned no words.")
            rows, status = _regroup(tokens, owner, heard, voiced, windows, synced, duration)
        except (RuntimeError, ValueError) as exc:
            rows, status = None, []
            warnings.append(f"Using distributed lyric timings. Forced alignment failed: {exc}")

    status = [("anchored" if line.chunks else status[i] if rows is not None else "fallback")
              for i, line in enumerate(active)]
    if line_timings is not None:
        line_timings[:] = [LineTiming(line.text, state) for line, state in zip(active, status)]
    if rows is not None or "fallback" in status:
        total = len(status)
        fallback = [i for i, s in enumerate(status) if s == "fallback"]
        adjusted = status.count("snapped")
        pct = 100 * (total - len(fallback)) / total
        spacing = "LRC spacing" if synced else "distributed timing"
        warnings.append(f"Alignment: {pct:.0f}% of lines aligned, {adjusted} moved onto "
                        f"singing, {len(fallback)} used {spacing}.")
        for i, state in enumerate(status):
            if state in {"fallback", "snapped"}:
                reason = "uses distributed timing" if state == "fallback" else "was moved onto singing"
                warnings.append(f"Line {i + 1} {reason}: {active[i].text}")
        if synced and rows is not None:
            offsets = [row[0][0] - w[0] for row, w, st in zip(rows, windows, status)
                       if row and st not in {"fallback", "anchored"}]
            if offsets:
                median = statistics.median(offsets)
                if abs(median) > .3:
                    warnings.append(f"LRC timestamps look {abs(median):.1f}s "
                                    f"{'early' if median > 0 else 'late'} compared with the vocal.")
        for i, ((s, e, text), st) in enumerate(zip(windows, status)):
            log.info("alignment line %d [%s] %.2f-%.2f %s", i + 1, st, s, e, text)
    if rows is None and not synced:
        warnings.append("Plain lyrics are spread across the recording. Review their timing in the editor.")

    rest_starts = {line.start for line in lines if not line.text and line.start is not None}
    notes = []
    for i, ((start, end, text), line) in enumerate(zip(windows, active)):
        task.check()
        if line.chunks:
            for j, (a, chunk) in enumerate(line.chunks):
                b = line.chunks[j + 1][0] if j + 1 < len(line.chunks) else end
                spans = _from_words(max(start, a), min(end, b), chunk, i)
                if (spans and j + 1 < len(line.chunks) and line.chunks[j+1][1]
                        and not chunk[-1].isspace() and not line.chunks[j+1][1][0].isspace()):
                    spans[-1] = replace(spans[-1], lyric=spans[-1].lyric + "-")
                notes.extend(spans)
        elif rows is not None and rows[i]:
            for a, b, word in rows[i]:
                notes.append(AlignedWord(a, b, 60, word, i, end if end in rest_starts else duration))
        else:
            notes.extend(_from_words(start, end, text, i))
    if not notes:
        raise ValueError("No usable syllable intervals. Check the lyric timestamps.")
    task.report("Alignment", 100, f"{len(notes)} aligned words or lyric chunks")
    return notes, warnings
