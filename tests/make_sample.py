"""Generate a short original pitched-vowel and drum fixture; no downloads required."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import soundfile as sf


def make_sample(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    sr = 44100
    t = np.arange(sr * 8) / sr
    track = np.zeros_like(t)
    for index, (start, midi) in enumerate(zip([1, 2, 3, 5, 6, 7], [60, 64, 67, 65, 64, 60])):
        mask = (t >= start) & (t < start + .8)
        u = t[mask] - start
        f = 440 * 2 ** ((midi - 69) / 12)
        phase = 2 * np.pi * f * u + .2 * np.sin(2 * np.pi * 5 * u)
        vowel = np.zeros_like(u)
        for h in range(1, 25):
            gain = sum(np.exp(-((h * f - formant) / width) ** 2)
                       for formant, width in [(720, 125), (1200, 160), (2500, 250)])
            vowel += (.18 + gain) / h * np.sin(h * phase)
        track[mask] += .55 * vowel * np.minimum(1, np.minimum(u, .8-u) * 18)
    phase = t % .5
    drums = .17 * np.exp(-phase * 35) * np.sin(2 * np.pi * (63 * phase + 1 - np.exp(-phase * 55)))
    file = folder / "Vowel study.wav"
    sf.write(file, np.column_stack((track + drums, track + .7 * drums)), sr)
    file.with_suffix(".lrc").write_text(
        "[00:01.00]<00:01.00>La <00:02.00>la <00:03.00>la<00:03.80>\n"
        "[00:05.00]<00:05.00>Oh <00:06.00>oh <00:07.00>oh<00:07.80>\n", encoding="utf-8")
    return file


if __name__ == "__main__":
    print(make_sample(Path(sys.argv[1])))
