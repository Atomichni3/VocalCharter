"""Orchestrate audio-to-chart analysis from both desktop and CLI."""
from dataclasses import dataclass, field
from pathlib import Path

from .alignment import align
from .audio import envelope
from .lyrics import parse_lrc
from .model import AlignedWord, Chart, LineTiming, Metadata, Note, Settings
from .pitch import pitch_notes
from .separation import separate
from .tasks import Task, compute
from .tempo import detect, fixed


@dataclass
class AnalysisRun:
    """One input snapshot. Keep successful stages available for a desktop retry."""
    path: Path
    meta: Metadata
    lyrics: str
    settings: Settings
    stems: tuple[Path, Path] | None = field(default=None, init=False)
    words: list[AlignedWord] | None = field(default=None, init=False)
    notes: list[Note] | None = field(default=None, init=False)
    warnings: list[str] = field(default_factory=list, init=False)
    line_timings: list[LineTiming] = field(default_factory=list, init=False)

    def run(self, task: Task) -> Chart:
        lines = parse_lrc(self.lyrics)
        if self.stems is None:
            self.stems = separate(self.path, self.settings, task)
        vocals, instrumental = self.stems
        if self.words is None:
            task.report("Alignment", -1, "Reading lyrics")
            self.words, self.warnings = align(lines, vocals, self.meta.duration,
                                              self.settings, task, self.line_timings)
        if self.notes is None:
            task.report("Pitch", -1, f"Tracking the isolated vocal with {self.settings.tracker}")
            self.notes = compute(task, pitch_notes, vocals, self.words, self.settings)
            task.report("Pitch", 100, f"{len(self.notes)} notes")
        task.report("Tempo", -1, "Mapping beats to MIDI ticks")
        warnings = self.warnings.copy()
        if self.settings.bpm is not None:
            tempo = fixed(self.settings.bpm)
        else:
            tempo, warning = compute(task, detect, self.path)
            if warning:
                warnings.append(warning)
        waveform = envelope(vocals, task)
        task.report("Tempo", 100, f"{len(tempo)} tempo events")
        return Chart(self.path, vocals, instrumental, self.meta, self.notes, tempo, waveform,
                     warnings, self.line_timings)


def analyze(path: Path, meta: Metadata, lyrics: str, settings: Settings, task: Task) -> Chart:
    return AnalysisRun(path, meta, lyrics, settings).run(task)
