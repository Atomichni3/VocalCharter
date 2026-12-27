# VocalCharter

Turn a recording and its lyrics into a playable lead-vocal chart for Yet Another Rhythm Game. The PySide6 desktop editor and the headless CLI use the same analysis, MIDI writer, and validator.

## Try the example in YARG

Copy the entire `examples/VocalCharter - Vowel study` directory into a song library that YARG scans. In YARG’s song settings, add the parent library if necessary, then rescan songs. Select **Vowel study** by **VocalCharter** and choose lead vocals. The example contains six synthesized sung vowel tones over eight seconds. Its MIDI was loaded with YARG’s own chart reader during development.

## Install from source

Use **64-bit Python 3.11 or 3.12** with the pinned PyTorch generation. Install FFmpeg and put its `bin` directory on PATH. Both `ffmpeg -version` and `ffprobe -version` should work in a new terminal. On macOS, Homebrew provides `brew install ffmpeg`. On Debian/Ubuntu, use `sudo apt install ffmpeg`. [FFmpeg downloads](https://ffmpeg.org/download.html)

From the project directory in Windows PowerShell, create an isolated environment. The commands below install the CUDA 12.1 wheels for a compatible NVIDIA driver and work without activation.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\python -m pip install torch==2.5.1 torchaudio==2.5.1 --index-url https://download.pytorch.org/whl/cu121
.\.venv\Scripts\python -m pip install -e .
.\.venv\Scripts\python -m vocalcharter
```

For a CPU build on Windows, use `https://download.pytorch.org/whl/cpu` in the PyTorch install command. On Apple Silicon install the matching torch and torchaudio versions from PyPI. On macOS/Linux use `.venv/bin/python`. Device selection tries CUDA, Apple MPS, then CPU. The device selector also allows an explicit choice. [PyTorch wheel matrix](https://pytorch.org/get-started/previous-versions/)

On first use, Isolation shows the download for each checkpoint of the selected Demucs model (default `htdemucs_ft`). Automatic alignment downloads multilingual Whisper **small** on CUDA and **base** on CPU or MPS. Alignment uses float32. The app shows percentages when the server provides the file size. An unavailable Demucs download stops isolation with retry instructions. An unavailable Whisper download appears in the timing report and the existing lyric-spacing fallback applies. Cached weights and local lyrics support offline use. Both pYIN and the alternate torchcrepe tracker are included. [Demucs](https://github.com/facebookresearch/demucs) · [stable-ts forced alignment](https://github.com/jianfch/stable-ts#alignment)

## Desktop workflow

1. **Audio source** — Drop an MP3, WAV, FLAC, OGG or M4A into the window, or choose a file. Review the tags and duration. Metadata edits apply to the exported song.
2. **Lyrics** — Search LRCLIB, select a candidate and review its editable preview. The score uses title, artist, album and duration. Synced results receive a ranking preference. Import UTF-8 LRC or text, or paste directly into the preview. Network lookup sends metadata to LRCLIB. [LRCLIB API](https://lrclib.net/docs)
3. **Analysis** — Choose the model, device, alignment language, tracker, smoothing window, beat settings and export options. Generate the chart. Auto-detect follows the recording’s beats. Clear it to enter a fixed BPM. The footer shows the active stage, elapsed time and a stage ETA when progress is measurable. **Retry from here** reuses completed analysis stages for the same inputs. Cancel stops the active job.
4. **Chart editor** — Use **Details** to inspect the alignment report. Orange underlines mark distributed timing and purple underlines mark lines moved onto singing. **Previous problem line** and **Next problem line** select and seek to those phrases. Click the timeline ruler or the whole-song overview to seek. Play both stems and use the two volume sliders to adjust the balance. The waveform shows the isolated vocal with its display amplitude normalized. Click a note to select it, drag its body to move it in time or pitch, and drag either edge to resize it. Double-click a note for precise lyric, time, pitch, type and phrase controls. Double-click empty space to add a note there, or use **Add note** at the playhead.
5. Use **Split** with `|` between syllables, **Delete** to remove a note, and **Shift all** to move the chart in milliseconds. Snap uses the local tempo map with eighth-, sixteenth- or thirty-second-note spacing. Switch Snap off for free timing. Undo/redo covers manual note edits and global shifts. **Fit to notes** returns to the first note and fits the pitch range. Ctrl+wheel zooms time and Ctrl+Shift+wheel zooms pitch around the pointer. In the editor, Space toggles playback and Left/Right seek by phrase.
6. **Export song** writes a song folder under the export location selected on the Analysis page. **Validate chart** reloads the last exported MIDI. After further editing, export again to validate that revision. The completion dialog shows the folder, note and phrase counts, tempo and warnings. **Open folder** opens the result. Repeated exports receive numbered folder names. Each published folder contains a complete chart and both stems.

## CLI

After activating the environment, the installed commands are on PATH. Without activation, prefix each command with the environment’s Scripts or bin directory. Bare `vocalcharter` opens the desktop app.

```console
vocalcharter song.mp3 --out ./Songs/
vocalcharter song.flac --lyrics song.lrc --artist "Example Artist" --out ./Songs/
vocalcharter song.wav --lyrics words.txt --device cpu --language en --bpm 108 --meter 3 --delay 40 --slides --out ./Songs/
vocalcharter --validate "./Songs/Example Artist - Song/notes.mid"
vocalcharter --help
```

The headless workflow picks the top-ranked LRCLIB candidate and prints its identity. Supply `--lyrics` to specify the lyrics exactly. Use `--alignment lrc` for timestamp-only analysis, `--tracker torchcrepe` to use the optional neural tracker, `--mix full` for the full recording, `--overdrive` for phrase-based overdrive, or `--player2` for duplicate versus phrase markers. Ctrl+C cancels a CLI job. Validation returns a nonzero exit code on failure.

## Timing, export format and assumptions

Whisper supplies word starts. A word can extend through a continuously voiced tail, up to four seconds from its start and ending at least 30 ms before the next word when extending. **Minimum held tail** sets the amount of stable singing required beyond the aligned end (default 80 ms). The CLI equivalent is `--hold-threshold-ms 80`. Set it to zero to turn extension off. Explicit enhanced-LRC boundaries and timed rests limit extension.

Within a multisyllable word, the tracker looks for energy dips and sustained pitch changes to place the syllable breaks. It distributes any remaining breaks within the intervals between those cues. Syllables with little stable voicing receive the non-pitched lyric marker.

| Output | Behavior |
| --- | --- |
| `notes.mid` conductor | Type 1 Standard MIDI File, 480 ticks per quarter note, initial time signature and tempo. Detected beats anchor quarter-note boundaries, including the lead-in before the first detected beat. A fixed BPM starts at time zero. Fewer than two detected beats trigger a reported 120 BPM fallback. |
| `PART VOCALS` | Each sung syllable has one note in MIDI 36–84 and a lyric meta event at its starting tick. Note-offs precede new starts at a shared tick. Octave folding preserves pitch class. Low voicing coverage or unstable pitch produces a non-pitched note. |
| Lyric markup | A trailing `-` joins syllables. A trailing `=` preserves a printed hyphen. On syllables lasting at least 0.5 s, a pitch change held for 80 ms can produce a connected `+` note. Neighboring pitches within one semitone merge. Clear **Detect sustained pitch changes** or pass `--no-slides` to disable slides. `#` marks non-pitched lyrics and `^` marks a lenient talky. |
| Phrase and percussion events | Marker 105 spans the notes belonging to each lyric line. In the note editor, the Phrase field controls membership. Marker 106 optionally duplicates those bounds for player two. Every fourth phrase can receive marker 116 for overdrive. Add a percussion note manually for an intended mic tap, 96 for displayed and 97 for hidden. |
| `song.ini` | Name, artist, album, year, genre, length in milliseconds, audio delay in milliseconds, vocal gender, vocal difficulty (0–6) and charter. Vocal gender defaults to Unset. Selecting male or female adds the field to the export. |
| `song.ogg`, `vocals.ogg` | FFmpeg encodes Vorbis. The default backing is instrumental so the two stems combine for playback. Full-mix mode includes the original voice in the backing as well as the separate vocal stem. Playing both at full volume in this mode doubles the vocal. |

The playable range, percussion scan and phrase bounds were checked against YARG’s scanner and vocal loader. The shared MIDI format documents the original Rock Band player-two phrases, hidden percussion and lyric punctuation. Clone Hero supports lyric display and has different playable-instrument support. [YARG vocal scanner](https://github.com/YARC-Official/YARG.Core/blob/master/YARG.Core/Song/MidiPreparsers/MidiVocalPreparser.cs) · [YARG vocal loader](https://github.com/YARC-Official/YARG.Core/blob/master/YARG.Core/Chart/Loaders/MoonSong/MoonSongLoader.Vocals.cs) · [Guitar Game Chart Formats](https://solamint.github.io/GuitarGame_ChartFormats/Chart-File-Formats/mid-format/Tracks/Vocals/) · [Clone Hero FAQ](https://wiki.clonehero.net/books/general-info/page/frequently-asked-questions)

**Musical limitations.** This workflow charts a single melody. Layered voices, backing singers, vibrato, octave jumps and bleed can confuse monophonic tracking. Dictionary hyphenation approximates sung syllables. Review the result in the editor. Enhanced LRC anchors take precedence. Timed blank lines and terminal enhanced timestamps can mark rests. Line LRC without a known end extends to the next line or the audio end. If forced alignment fails, timed lines use even word spacing. Plain lyrics without usable alignment span the recording, including intros and instrumental breaks.

The default meter is 4/4. The user can set a different numerator over quarter notes. Meter changes and downbeats require author judgment. Beat detection can select half or double tempo. The fixed BPM override bypasses detection. The editor’s **Shift all** changes MIDI event times. The separate audio delay value is written once to `song.ini`. Editor playback uses source-audio time. Vocal difficulty is metadata for one lead-vocal part. Harmony transcription and project-file reopening are outside this version.

## Code and cache

- `vocalcharter/core/` contains the data model, lyrics, separation, alignment, pitch, tempo, pipeline and chart export/validation.
- `vocalcharter/cli.py` provides the headless entry point.
- `vocalcharter/ui/` contains the wizard, worker, transport and undoable piano roll.
- `tests/` contains unit tests, an original sample generator and a desktop smoke test.
- `VocalCharter.spec` builds the Windows executable from `launch.py`.

On Windows, logs and cached WAV stems live in `%LOCALAPPDATA%\VocalCharter`. Elsewhere the default is `~/.cache/VocalCharter`. The file log rotates. Set `VOCALCHARTER_HOME` to relocate both, or use CLI `--cache` for stems alone. The cache key includes the source bytes and Demucs model. PyTorch and Whisper keep their own model caches, configurable via `TORCH_HOME` and `XDG_CACHE_HOME`. A distributor can set `VOCALCHARTER_USER_AGENT` to include a project URL or contact address for LRCLIB.

## Test

```powershell
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python tests\make_sample.py .smoke
.\.venv\Scripts\vocalcharter ".smoke\Vowel study.wav" --lyrics ".smoke\Vowel study.lrc" --out .smoke\Songs
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python tests\desktop_smoke.py .smoke
Remove-Item Env:QT_QPA_PLATFORM
```

The unit tests run offline without model weights. The integration sample runs the real separator, tracker, tempo detector, MIDI writer and Vorbis encoder. The desktop smoke test exercises worker completion, transport, editing, history, export, read-back validation and cancellation.

## Package for Windows

Use the isolated Windows environment from **Install from source**. The spec packages its installed PyTorch build, torchcrepe checkpoints, and wheel DLL directories. Build the console version first to see startup errors. Arguments after the standalone `--` select the launch mode in the spec.

```powershell
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m PyInstaller VocalCharter.spec -- --console
.\dist\VocalCharter\VocalCharter.exe
.\dist\VocalCharter\VocalCharter.exe --validate ".\examples\VocalCharter - Vowel study\notes.mid"

# Release build in a separate output directory
.\.venv\Scripts\python -m PyInstaller --distpath dist\release VocalCharter.spec -- --windowed
```

Distribute the entire `dist\release\VocalCharter` folder, including `_internal`. Install FFmpeg and FFprobe on the destination’s PATH. Neural network weights download on first use. Hardware acceleration depends on the PyTorch build and target driver.
OR Download from latest release
## LICENSE
MIT License

Copyright (c) [2026] [Atomichni3]

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
