"""Measure chart timing against synthesized 16 kHz vocals with known transitions."""
import numpy as np
import pytest
import soundfile as sf

from vocalcharter.core.alignment import align
from vocalcharter.core.lyrics import parse_lrc
from vocalcharter.core.model import Note, Settings
from vocalcharter.core.pitch import pitch_notes
from vocalcharter.core.tasks import Task

SR = 16000


def stem(tmp_path, *segments):
    # Each segment gives its duration, MIDI pitch and amplitude. Keep phase
    # continuous so changing pitch doesn't create a spurious energy dip.
    phase = 0.
    samples = []
    for duration, pitch, amplitude in segments:
        n = round(duration * SR)
        step = 2 * np.pi * 440 * 2 ** ((pitch - 69) / 12) / SR
        samples.append(amplitude * np.sin(phase + step * np.arange(n)))
        phase += n * step
    path = tmp_path / "vocal.wav"
    sf.write(path, np.concatenate(samples), SR)
    return path


def test_held_word_follows_vowel_and_stops_at_release(tmp_path):
    wav = stem(tmp_path, (.12, 60, 0), (.85, 60, .4), (.3, 60, 0))
    word = Note(.12, .34, 60, "gloom", 0)
    note, = pitch_notes(wav, [word], Settings())
    assert (note.start, note.lyric, note.pitch) == (.12, "gloom", 60)
    assert note.end == pytest.approx(.97, abs=.025)
    assert pitch_notes(wav, [word], Settings(hold_threshold_ms=800))[0].end == .34


def test_no_extension_across_gap_even_when_same_pitch_returns(tmp_path):
    wav = stem(tmp_path, (.3, 64, .4), (.16, 64, 0), (.6, 64, .4))
    note, = pitch_notes(wav, [Note(0, .30, 60, "go", 0)], Settings())
    assert note.end == .30


def test_four_second_cap_and_next_word_clearance(tmp_path):
    wav = stem(tmp_path, (6., 62, .4))
    words = [Note(.1, .35, 60, "la", 0), Note(1, 1.25, 60, "oh", 1)]
    notes = pitch_notes(wav, words, Settings())
    assert [n.end for n in notes] == pytest.approx([.97, 5.])
    assert [n.start for n in notes] == [.1, 1.]


@pytest.mark.parametrize("tracker", ["pyin", "torchcrepe"])
def test_held_word_with_melisma_keeps_lyric_and_phrase(tmp_path, tracker):
    wav = stem(tmp_path, (.55, 60, .4), (.45, 64, .4), (.52, 62, .4))
    word = Note(0, .30, 60, "oh", 4)
    notes = pitch_notes(wav, [word], Settings(tracker=tracker, device="cpu"))
    assert [(n.pitch, n.lyric, n.phrase) for n in notes] == [(60, "oh", 4), (64, "+", 4), (62, "+", 4)]
    assert [n.start for n in notes] == pytest.approx([0, .55, 1.0], abs=.03)
    assert [n.end for n in notes[:-1]] == [n.start for n in notes[1:]]
    assert notes[-1].end == pytest.approx(1.52, abs=.025)
    unsplit, = pitch_notes(wav, [word], Settings(tracker=tracker, device="cpu", slides=False))
    assert unsplit.lyric == "oh" and unsplit.end == notes[-1].end


def test_same_pitch_neighbor_and_brief_excursion_merge(tmp_path):
    wav = stem(tmp_path, (.3, 69, .4), (.2, 70, .4), (.2, 69, .4), (.04, 72, .4), (.26, 69, .4))
    note, = pitch_notes(wav, [Note(0, 1., 60, "la", 0)], Settings())
    assert (note.start, note.end, note.lyric, note.pitch) == (0, 1., "la", 69)


@pytest.mark.parametrize("cue", ["dip", "pitch change", "none"])
def test_syllable_cut_uses_the_vocal_stem(tmp_path, cue):
    segments = {"dip": [(.26, 69, .4), (.06, 69, .015), (.68, 69, .4)],
                "pitch change": [(.29, 69, .4), (.71, 72, .4)],
                "none": [(1., 69, .4)]}
    wav = stem(tmp_path, *segments[cue])
    notes = pitch_notes(wav, [Note(0, 1, 60, "well-lit", 0)], Settings())
    assert [n.lyric for n in notes] == ["well=", "lit"]
    assert notes[0].end == notes[1].start
    assert notes[1].start == pytest.approx(.5 if cue == "none" else .29, abs=.035)


def test_explicit_lyric_anchors_survive_pitch_analysis(tmp_path):
    wav = stem(tmp_path, (2., 60, .4))
    lines = parse_lrc("[00:00]<00:00>hel<00:00.31>lo<00:01.20>")
    anchors, _ = align(lines, wav, 2., Settings(), Task())
    notes = pitch_notes(wav, anchors, Settings())
    assert [(n.start, n.end, n.lyric) for n in notes] == [(0, .31, "hel-"), (.31, 1.2, "lo")]


def test_whisper_word_extends_up_to_timed_lrc_rest(tmp_path, monkeypatch):
    wav = stem(tmp_path, (2., 62, .4))
    monkeypatch.setattr("vocalcharter.core.alignment.compute",
                        lambda *args: ([(.1, .3, "gloom")], [(0., 2.)]))
    words, _ = align(parse_lrc("[00:00]gloom\n[00:01.25]"), wav, 2., Settings(), Task())
    note, = pitch_notes(wav, words, Settings())
    assert (note.start, note.end, note.pitch, note.lyric) == (.1, 1.25, 62, "gloom")


def test_spoken_noise_and_unvoiced_syllables_are_nonpitched(tmp_path):
    rng = np.random.default_rng(20)
    wav = tmp_path / "speech.wav"
    sf.write(wav, np.r_[.2 * rng.standard_normal(SR // 4), np.zeros(SR // 4)], SR)
    notes = pitch_notes(wav, [Note(0, .22, 60, "hey", 0), Note(.3, .5, 60, "ho", 0)], Settings())
    assert [n.lyric for n in notes] == ["hey#", "ho#"]


def test_fast_unstable_voiced_sweep_is_talky(tmp_path):
    wav = tmp_path / "sweep.wav"
    freq = np.geomspace(150, 650, round(.22 * SR))
    sf.write(wav, .3 * np.sin(2 * np.pi * np.cumsum(freq) / SR), SR)
    note, = pitch_notes(wav, [Note(0, .22, 60, "hey", 0)], Settings())
    assert note.lyric == "hey#"


def test_slide_requires_eight_consecutive_ten_ms_frames():
    from vocalcharter.core.pitch import _syllable_notes

    for length, expected in [(7, [60]), (8, [60, 64, 60])]:
        frames = np.r_[np.full(35, 60.), np.full(length, 64.), np.full(35, 60.)]
        notes = _syllable_notes(0, len(frames) / 100, "oh", 0, frames, True)
        assert [n.pitch for n in notes] == expected
