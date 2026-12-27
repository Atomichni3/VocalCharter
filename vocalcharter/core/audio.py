"""Read audio tags, duration and compact waveform envelopes."""
import json
from pathlib import Path

import mutagen

from .model import Metadata
from .tasks import Task, command

FORMATS = {".mp3", ".wav", ".flac", ".ogg", ".m4a"}


def read_metadata(path: Path, task: Task) -> Metadata:
    task.report("Input", 10, "Reading audio tags")
    if not path.is_file() or path.suffix.lower() not in FORMATS:
        raise ValueError("Choose an MP3, WAV, FLAC, OGG, or M4A audio file.")
    data = mutagen.File(path, easy=True)
    tags = dict((data.tags if data is not None else None) or {})
    # Mutagen reads embedded ID3 in WAV. FFmpeg also exposes RIFF LIST/INFO tags.
    if path.suffix.lower() == ".wav":
        info = json.loads(command(task, ["ffprobe", "-v", "error", "-show_entries",
                                        "format_tags", "-of", "json", path]))
        for key, value in info.get("format", {}).get("tags", {}).items():
            tags.setdefault(key.lower(), value)

    def tag(*keys: str) -> str:
        for key in keys:
            value = tags.get(key)
            if value:
                return str(value[0] if isinstance(value, (list, tuple)) else value)
        return ""

    duration = getattr(getattr(data, "info", None), "length", 0)
    if not duration:
        duration = float(command(task, ["ffprobe", "-v", "error", "-show_entries",
                                       "format=duration", "-of", "csv=p=0", path]))
    if duration <= 0:
        raise ValueError("The audio has no measurable duration.")
    meta = Metadata(tag("title", "TIT2") or path.stem, duration, tag("artist", "TPE1"),
                    tag("album", "TALB"), tag("date", "year", "TDRC")[:4], tag("genre", "TCON"))
    task.report("Input", 100, path.name)
    return meta


def envelope(path: Path, task: Task) -> list[float]:
    import numpy as np
    import soundfile as sf

    with sf.SoundFile(path) as stream:
        block = max(1, stream.samplerate // 40, (len(stream) + 49999) // 50000)
        peaks = []
        for data in stream.blocks(blocksize=block * 256, dtype="float32", always_2d=True):
            task.check()
            mono = np.max(np.abs(data), axis=1)
            padded = np.pad(mono, (0, (-len(mono)) % block))
            peaks.extend(padded.reshape(-1, block).max(axis=1).tolist())
    if peaks:
        # A quiet stem still needs a readable editor envelope. Playback gain is independent.
        reference = max(1e-7, float(np.percentile(peaks, 99)))
        return np.minimum(1., np.asarray(peaks) / reference).tolist()
    return peaks
