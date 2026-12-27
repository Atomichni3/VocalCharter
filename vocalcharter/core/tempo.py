"""Tempo anchors preserve beat phase and variable tempo in 480-PPQ MIDI."""
from __future__ import annotations

from bisect import bisect_right
from pathlib import Path

from .model import TempoPoint
from .tasks import worker_progress

PPQ = 480


def fixed(bpm: float) -> list[TempoPoint]:
    if not 20 <= bpm <= 400:
        raise ValueError("Fixed BPM must be between 20 and 400.")
    return [TempoPoint(0, 0., round(60_000_000 / bpm))]


def from_beats(beats: list[float]) -> list[TempoPoint]:
    if len(beats) < 2:
        raise ValueError("At least two beat anchors are required.")
    intervals = [b - a for a, b in zip(beats, beats[1:])]
    if beats[0] < 0 or min(intervals) <= 0:
        raise ValueError("Beat times must increase.")
    tick, elapsed = 0, 0.
    points = []
    segments = [(1, gap) for gap in intervals]
    if beats[0] > .00001:
        lead_beats = max(1, round(beats[0] / intervals[0]))
        segments.insert(0, (lead_beats, beats[0] / lead_beats))
    for count, seconds_per_beat in segments:
        us = max(1, min(0xFFFFFF, round(seconds_per_beat * 1_000_000)))
        if not points or points[-1].us != us:
            points.append(TempoPoint(tick, elapsed, us))
        tick += count * PPQ
        elapsed += count * us / 1_000_000
    return points


def to_tick(points: list[TempoPoint], seconds: float) -> int:
    p = points[max(0, bisect_right(points, seconds, key=lambda p: p.seconds) - 1)]
    return p.tick + round((seconds - p.seconds) * PPQ * 1_000_000 / p.us)


def to_seconds(points: list[TempoPoint], tick: int) -> float:
    p = points[max(0, bisect_right(points, tick, key=lambda p: p.tick) - 1)]
    return p.seconds + (tick - p.tick) * p.us / (PPQ * 1_000_000)


def detect(source: Path) -> tuple[list[TempoPoint], str]:
    import librosa
    y, sr = librosa.load(source, sr=22050, mono=True)
    worker_progress("Tempo", 30, "Tracking beat onsets")
    _, beats = librosa.beat.beat_track(y=y, sr=sr, units="time", trim=False)
    if len(beats) < 2:
        return fixed(120), "Too few beats detected. Using 120 BPM; a fixed BPM can be entered."
    return from_beats(beats.tolist()), ""
