"""Shared chart data. All editable positions are seconds on the source timeline."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from logging.handlers import RotatingFileHandler
from pathlib import Path


def data_dir() -> Path:
    return Path(os.environ.get("VOCALCHARTER_HOME") or
                Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".cache") / "VocalCharter")


def configure_logging() -> Path:
    path = data_dir() / "vocalcharter.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    log = logging.getLogger("vocalcharter")
    if not log.handlers:
        handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
    return path


@dataclass
class Metadata:
    title: str
    duration: float
    artist: str = ""
    album: str = ""
    year: str = ""
    genre: str = ""


@dataclass(frozen=True)
class Line:
    text: str
    start: float | None = None
    # Enhanced chunks can contain a word, a syllable, or several words.
    chunks: tuple[tuple[float, str], ...] = ()


@dataclass(frozen=True)
class Note:
    start: float
    end: float
    pitch: int
    lyric: str
    phrase: int


@dataclass(frozen=True)
class AlignedWord(Note):
    """Word anchor passed to pitch analysis, including any explicit LRC end limit."""
    latest_end: float


@dataclass(frozen=True)
class TempoPoint:
    tick: int
    seconds: float
    us: int


@dataclass
class Settings:
    model: str = "htdemucs_ft"
    device: str = "auto"
    alignment: str = "auto"
    language: str = "en"
    tracker: str = "pyin"
    smoothing: int = 5
    slides: bool = True
    bpm: float | None = None
    meter: int = 4
    delay: int = 0
    grid: int = 16
    difficulty: int = 3
    gender: str | None = None
    mix: str = "instrumental"
    overdrive: bool = False
    player2: bool = False
    cache: Path = field(default_factory=lambda: data_dir() / "stems")
    hold_threshold_ms: int = 80

    def __post_init__(self) -> None:
        if not 0 <= self.hold_threshold_ms <= 4000:
            raise ValueError("Minimum held tail must be between 0 and 4000 milliseconds.")


@dataclass
class LineTiming:
    text: str
    status: str


@dataclass
class Chart:
    audio: Path
    vocals: Path
    instrumental: Path
    meta: Metadata
    notes: list[Note]
    tempo: list[TempoPoint]
    waveform: list[float]
    warnings: list[str] = field(default_factory=list)
    line_timings: list[LineTiming] = field(default_factory=list)

    @property
    def problem_lines(self) -> dict[int, str]:
        return {i: line.status for i, line in enumerate(self.line_timings)
                if line.status in {"snapped", "fallback"}}
