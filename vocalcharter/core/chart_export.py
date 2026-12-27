"""YARG MIDI serialization, independent read-back validation and atomic export."""
from __future__ import annotations

import re
import tempfile
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path

import mido

from .model import Chart, Settings
from .tasks import Task, ffmpeg
from .tempo import PPQ, to_tick


def write_midi(chart: Chart, settings: Settings, path: Path) -> None:
    midi = mido.MidiFile(type=1, ticks_per_beat=PPQ, charset="utf-8")
    conductor = midi.add_track("TEMPO")
    conductor.append(mido.MetaMessage("time_signature", numerator=settings.meter, denominator=4))
    previous = 0
    for point in chart.tempo:
        conductor.append(mido.MetaMessage("set_tempo", tempo=point.us, time=point.tick - previous))
        previous = point.tick
    track = midi.add_track("PART VOCALS")
    events = []
    phrases: dict[int, list[tuple[int, int]]] = defaultdict(list)

    def span(start: int, end: int, pitch: int, priority: int) -> None:
        events.append((start, priority, mido.Message("note_on", note=pitch, velocity=96)))
        events.append((end, 0, mido.Message("note_off", note=pitch, velocity=0)))

    for note in chart.notes:
        if not (0 <= note.start < note.end <= chart.meta.duration + .002):
            raise ValueError(f"Note outside song bounds at {note.start:.3f} seconds.")
        if note.pitch not in {96, 97} and not 36 <= note.pitch <= 84:
            raise ValueError(f"Invalid vocal pitch {note.pitch}.")
        a = to_tick(chart.tempo, note.start)
        b = max(a + 1, to_tick(chart.tempo, note.end))
        if note.pitch not in (96, 97):
            events.append((a, 2, mido.MetaMessage("lyrics", text=note.lyric)))
        span(a, b, note.pitch, 3)
        phrases[note.phrase].append((a, b))
    ordered = sorted((min(a for a, _ in group), max(b for _, b in group))
                     for group in phrases.values())
    for i, (a, b) in enumerate(ordered):
        span(a, b, 105, 1)
        if settings.player2:
            span(a, b, 106, 1)
        if settings.overdrive and i % 4 == 3:
            span(a, b, 116, 1)
    previous = 0
    for tick, _, msg in sorted(events, key=lambda e: e[:2]):
        track.append(msg.copy(time=tick - previous))
        previous = tick
    midi.save(path)


def validate_midi(path: Path) -> list[str]:
    """Inspect serialized events including velocity-zero note-offs and phrase bounds."""
    midi = mido.MidiFile(path, charset="utf-8")
    errors = []
    if midi.ticks_per_beat != PPQ:
        errors.append(f"Expected {PPQ} ticks per quarter note.")
    if not any(m.type == "set_tempo" for m in midi.tracks[0]):
        errors.append("Missing tempo track.")
    tracks = [t for t in midi.tracks if t.name == "PART VOCALS"]
    if len(tracks) != 1:
        return errors + ["Expected exactly one PART VOCALS track."]
    active: dict[int, int] = {}
    lyrics: Counter[int] = Counter()
    starts: Counter[int] = Counter()
    notes, phrases = [], []
    tick = 0
    for msg in tracks[0]:
        tick += msg.time
        if msg.type in ("lyrics", "text") and msg.text.strip() and not msg.text.startswith("["):
            lyrics[tick] += 1
        if msg.type not in ("note_on", "note_off"):
            continue
        p = msg.note
        if msg.type == "note_on" and msg.velocity:
            if p in active:
                errors.append(f"Overlapping note {p} at tick {tick}.")
            active[p] = tick
            if 36 <= p <= 84:
                starts[tick] += 1
            elif p not in {96, 97, 105, 106, 116}:
                errors.append(f"Pitch {p} outside vocal range at tick {tick}.")
            continue
        a = active.pop(p, None)
        if a is None:
            errors.append(f"Unmatched note-off {p} at tick {tick}.")
        elif a >= tick:
            errors.append(f"Zero-length note {p} at tick {tick}.")
        elif p in (105, 106):
            phrases.append((a, tick))
        elif 36 <= p <= 84 or p in (96, 97):
            notes.append((a, tick, p))
    for p, a in active.items():
        kind = "phrase" if p in (105, 106, 116) else "note"
        errors.append(f"Unclosed {kind} {p} at tick {a}.")
    for t in starts - lyrics:
        errors.append(f"Missing lyric at tick {t}.")
    for t in lyrics - starts:
        errors.append(f"Unpaired lyric at tick {t}.")
    if not any(p != 97 for _, _, p in notes):
        errors.append("No playable vocal notes.")
    if not phrases:
        errors.append("No closed lyric phrases.")
    ranges = sorted(set(phrases))
    end = -1
    for a, b in ranges:
        if a < end:
            errors.append(f"Overlapping phrases at tick {a}.")
        end = max(b, end)
    previous, i = -1, 0
    for a, b, _ in sorted(notes):
        if a < previous:
            errors.append(f"Overlapping vocal notes at tick {a}.")
        previous = max(previous, b)
        while i < len(ranges) and ranges[i][1] <= a:
            i += 1
        if i == len(ranges) or not (ranges[i][0] <= a and b <= ranges[i][1]):
            errors.append(f"Note outside a phrase at tick {a}.")
    return errors


def _folder_name(text: str) -> str:
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text)[:110].strip(" .") or "Untitled"
    if re.match(r"(?i)^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", clean):
        clean = "_" + clean
    return clean


def export_chart(chart: Chart, settings: Settings, root: Path, task: Task) -> Path:
    """Publish a complete folder in one rename. Preserve previous exports on reruns."""
    task.report("Export", 3, "Writing MIDI")
    root.mkdir(parents=True, exist_ok=True)
    name = _folder_name(" - ".join(filter(None, [chart.meta.artist, chart.meta.title])))
    with tempfile.TemporaryDirectory(dir=root, prefix=".vocalcharter-") as temp:
        staging = Path(temp) / "song"
        staging.mkdir()
        write_midi(chart, settings, staging / "notes.mid")
        errors = validate_midi(staging / "notes.mid")
        if errors:
            raise ValueError("\n".join(errors[:20]))
        fields = asdict(chart.meta)
        fields["name"] = fields.pop("title")
        fields["song_length"] = round(fields.pop("duration") * 1000)
        fields.update(delay=settings.delay, diff_vocals=settings.difficulty, charter="VocalCharter")
        if settings.gender:
            fields["vocal_gender"] = settings.gender
        with (staging / "song.ini").open("w", encoding="utf-8") as ini:
            ini.write("[song]\n")
            for key, value in fields.items():
                ini.write(f"{key} = {' '.join(str(value).splitlines())}\n")
        for pct, filename, source in [(20, "song", chart.audio if settings.mix == "full" else chart.instrumental),
                                      (65, "vocals", chart.vocals)]:
            task.report("Export", pct, f"Encoding {filename}.ogg")
            ffmpeg(task, source, staging / f"{filename}.ogg", "-c:a", "libvorbis", "-q:a", "5")
        task.check()
        index = 1
        while True:
            dest = root / (name if index == 1 else f"{name} ({index})")
            if not dest.exists():
                try:
                    staging.rename(dest)
                    break
                except OSError:
                    if not dest.exists():
                        raise
            index += 1
    # Commit has succeeded even if cancellation arrives at this instant.
    task.notify("Export", 100, str(dest))
    return dest
