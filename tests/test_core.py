"""Core conventions and regressions exercised without model downloads."""
from pathlib import Path

import mido
import pytest
import numpy as np

from vocalcharter.core.alignment import align, syllables
from vocalcharter.core.chart_export import validate_midi, write_midi
from vocalcharter.core.lyrics import parse_lrc
from vocalcharter.core.model import Chart, Metadata, Note, Settings
from vocalcharter.core.pitch import hz_to_note
from vocalcharter.core.pitch import pitch_notes
from vocalcharter.core.tasks import Cancelled, Task, compute
from vocalcharter.core.tempo import fixed, from_beats, to_seconds, to_tick


def test_lrc_repeated_enhanced_and_offset():
    lines = parse_lrc("[ar:Test]\n[offset:100]\n[00:01.50][00:06.5]<00:01.50>Hi <00:02.230>there")
    assert [line.start for line in lines] == pytest.approx([1.4, 6.4])
    assert lines[1].text == "Hi there"
    assert lines[1].chunks[-1][0] == pytest.approx(7.13)


def test_plain_and_empty_timestamp():
    assert parse_lrc("One\nTwo")[1].start is None
    lines = parse_lrc("[00:01]La\n[00:02]\n[00:06]Oh")
    notes, _ = align(lines, Path(), 8, Settings(alignment="lrc"), Task())
    assert [(n.start, n.end) for n in notes] == [(1, 2), (6, 8)]


def test_enhanced_terminal_and_join():
    notes, _ = align(parse_lrc("[00:00]<00:01>hel<00:01.5>lo <00:02>there<00:03>"),
                     Path(), 10, Settings(), Task())
    assert [(n.start, n.end, n.lyric) for n in notes] == [(1, 1.5, "hel-"), (1.5, 2, "lo"), (2, 3, "there")]


def test_forced_alignment_regroups_words_across_lrc_lines(monkeypatch):
    import sys
    from types import SimpleNamespace

    import librosa

    calls = {}

    class MockModel:
        def __init__(self):
            self.model = self

        def float(self):
            calls["float32"] = True
            return self

        def align(self, wave, text, **kwargs):
            calls.update(text=text, dtype=wave.dtype, options=kwargs)
            words = [SimpleNamespace(start=1.2, end=1.8, word="dont"),
                     SimpleNamespace(start=4.2, end=4.8, word="you")]
            return SimpleNamespace(segments=[SimpleNamespace(words=words)])

    model = MockModel()
    monkeypatch.setitem(sys.modules, "stable_whisper",
                        SimpleNamespace(load_model=lambda *a, **k: model))
    monkeypatch.setattr("vocalcharter.core.alignment.prepare_whisper", lambda size: None)
    monkeypatch.setattr(librosa, "load",
                        lambda *a, **k: (np.ones(8 * 16000, dtype=np.float32), 16000))
    monkeypatch.setattr("vocalcharter.core.alignment.compute",
                        lambda task, func, *args: func(*args))

    lyrics = "[00:01]Don't,\n\n[00:04]you!\n"
    notes, warnings = align(parse_lrc(lyrics), Path("vocals.wav"), 8, Settings(), Task())

    assert calls["float32"]
    assert calls["text"] == "Don't,\nyou!"
    assert calls["dtype"] == np.dtype("float32")
    assert calls["options"]["original_split"] is True
    assert len(notes) == 2
    assert [note.phrase for note in notes] == [0, 1]
    assert [note.start for note in notes] == pytest.approx([1.2, 4.2])
    assert notes[0].lyric.endswith(",") and notes[1].lyric == "you!"
    assert warnings == ["Alignment: 100% of lines aligned, 0 moved onto singing, 0 used LRC spacing."]


def test_syllables_and_compounds():
    parts = syllables("beautiful")
    assert len(parts) > 1 and parts[0].endswith("-")
    assert "".join(parts).replace("-", "") == "beautiful"
    assert syllables("well-lit") == ["well=", "lit"]
    assert syllables("Hi!") == ["Hi!"]


@pytest.mark.parametrize(("hz", "pitch"), [(440, 69), (261.6256, 60), (220, 57),
                                          (27.5, 45), (1760, 81), (0, None), (float("nan"), None)])
def test_pitch(hz, pitch):
    assert hz_to_note(hz) == pitch


def test_tempo_anchors():
    beats = [.4, .9, 1.45, 2.05]
    tempo = from_beats(beats)
    for i, b in enumerate(beats, start=1):
        assert to_tick(tempo, b) == i * 480
        assert to_seconds(tempo, i * 480) == pytest.approx(b)


def test_export_roundtrip(tmp_path):
    notes = [Note(.4, .9, 60, "Hé-", 0), Note(.9, 1.45, 62, "+", 0),
             Note(1.45, 2.05, 60, "llo^", 1), Note(3, 3.1, 96, "", 2),
             Note(4, 4.1, 97, "", 3)]
    chart = Chart(Path(), Path(), Path(), Metadata("Song", 5), notes, from_beats([.4, .9, 1.45, 2.05]), [])
    path = tmp_path / "notes.mid"
    write_midi(chart, Settings(player2=True, overdrive=True), path)
    assert validate_midi(path) == []
    midi = mido.MidiFile(path, charset="utf-8")
    assert midi.type == 1 and midi.ticks_per_beat == 480
    assert midi.tracks[0][1].type == "time_signature"
    tick, lyrics, pitches = 0, [], []
    for m in midi.tracks[1]:
        tick += m.time
        if m.type == "lyrics":
            lyrics.append((tick, m.text))
        if m.type == "note_on":
            pitches.append(m.note)
    assert lyrics == [(480, "Hé-"), (960, "+"), (1440, "llo^")]
    assert set(pitches) == {60, 62, 96, 97, 105, 106, 116}


def test_bad_midi_diagnostics(tmp_path):
    path = tmp_path / "bad.mid"
    chart = Chart(Path(), Path(), Path(), Metadata("test", 5),
                  [Note(1, 2, 60, "la", 0), Note(1.5, 2.5, 61, "da", 0)], fixed(120), [])
    write_midi(chart, Settings(), path)
    mid = mido.MidiFile(path)
    track = mid.tracks[1]
    for m in track:
        if m.type == "lyrics":
            m.text = ""
        if m.type == "note_off" and m.note == 105:
            m.note = 87
    track.append(mido.Message("note_on", note=85))
    mid.save(path)
    errors = " ".join(validate_midi(path)).lower()
    for reason in ["missing lyric", "unclosed phrase", "outside vocal range", "overlapping vocal"]:
        assert reason in errors


def test_voiced_runs_slide_and_unvoiced_talky(monkeypatch):
    import librosa
    monkeypatch.setattr(librosa, "load", lambda *a, **k: (np.zeros(32000), 16000))
    frames = np.r_[np.full(50, 440.), np.full(50, 523.25), np.full(100, np.nan)]
    monkeypatch.setattr("vocalcharter.core.pitch._frames", lambda *a: frames)
    notes = pitch_notes(Path(), [Note(0, 1, 60, "Oh", 0), Note(1, 2, 60, "hey", 1)],
                        Settings(slides=True))
    assert [(n.start, n.end, n.pitch, n.lyric) for n in notes] == [
        (0, .5, 69, "Oh"), (.5, 1, 72, "+"), (1, 2, 60, "hey#")]


def test_cancel_terminates_native_worker():
    import multiprocessing
    import threading
    import time
    children = {p.pid for p in multiprocessing.active_children()}
    task = Task()
    trigger = threading.Timer(.2, task.event.set)
    trigger.start()
    try:
        with pytest.raises(Cancelled):
            compute(task, time.sleep, 30)
        assert {p.pid for p in multiprocessing.active_children()} <= children
    finally:
        trigger.cancel()
