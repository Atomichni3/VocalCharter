"""Command-line entry point for charting, validation and desktop launch."""
from __future__ import annotations

import argparse
import logging
import multiprocessing
import sys
from pathlib import Path

from .core.audio import read_metadata
from .core.chart_export import export_chart, validate_midi
from .core.lyrics import lookup
from .core.model import Settings, configure_logging
from .core.pipeline import analyze
from .core.tasks import Cancelled, Task, compute


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vocalcharter", description=__doc__)
    p.add_argument("audio", type=Path, nargs="?")
    p.add_argument("--gui", action="store_true")
    p.add_argument("--validate", type=Path, metavar="NOTES.MID")
    p.add_argument("--out", type=Path, default=Path("Songs"))
    p.add_argument("--lyrics", type=Path, help="UTF-8 LRC or plain lyrics; otherwise use LRCLIB")
    for key in ("title", "artist", "album", "year", "genre"):
        p.add_argument("--" + key)
    p.add_argument("--model", choices=["htdemucs", "htdemucs_ft", "mdx_extra"], default=Settings.model)
    p.add_argument("--device", choices=["auto", "cpu", "cuda", "mps"], default="auto")
    p.add_argument("--alignment", choices=["auto", "lrc"], default="auto")
    p.add_argument("--language", default="en")
    p.add_argument("--tracker", choices=["pyin", "torchcrepe"], default="pyin")
    p.add_argument("--smoothing", type=int, choices=range(1, 22, 2), default=5)
    p.add_argument("--slides", action=argparse.BooleanOptionalAction, default=Settings.slides,
                   help="Chart sustained pitch changes on held syllables (default: on)")
    p.add_argument("--hold-threshold-ms", type=int, default=Settings.hold_threshold_ms,
                   metavar="MS", help="Minimum stable vocal tail for extension, 0 disables (default: 80)")
    p.add_argument("--bpm", type=float, help="Use a fixed tempo in place of beat detection")
    p.add_argument("--meter", type=int, choices=[2, 3, 4, 5, 6, 7], default=4, help="Quarter notes per bar")
    p.add_argument("--delay", type=int, default=0, help="Audio offset in ms (song.ini)")
    p.add_argument("--difficulty", type=int, choices=range(7), default=3)
    p.add_argument("--gender", choices=["male", "female"])
    p.add_argument("--mix", choices=["full", "instrumental"], default="instrumental")
    p.add_argument("--overdrive", action="store_true")
    p.add_argument("--player2", action="store_true", help="Duplicate phrase boundaries on note 106")
    p.add_argument("--cache", type=Path)
    return p


def main(argv: list[str] | None = None) -> int:
    multiprocessing.freeze_support()
    args = parser().parse_args(argv)
    log_path = configure_logging()
    if args.gui or (not args.audio and not args.validate):
        from .ui.app import main as gui
        return gui(args.audio)
    try:
        if args.validate:
            errors = validate_midi(args.validate)
            print("\n".join(errors) if errors else "Valid vocal chart.")
            return int(bool(errors))
        path = args.audio.resolve()
        task = Task(lambda stage, pct, msg: print(f"[{stage}] {msg}", file=sys.stderr, flush=True))
        meta = read_metadata(path, task)
        for key in ("title", "artist", "album", "year", "genre"):
            if getattr(args, key) is not None:
                setattr(meta, key, getattr(args, key))
        settings = Settings(**{k: v for k, v in vars(args).items() if k in
                               Settings.__dataclass_fields__ and v is not None})
        task.report("Lyrics", 0, "Reading supplied lyrics" if args.lyrics else "Searching LRCLIB")
        if args.lyrics:
            lyrics = args.lyrics.read_text(encoding="utf-8-sig")
        else:
            candidates = compute(task, lookup, meta)
            if not candidates:
                raise ValueError("No lyrics found. Supply --lyrics FILE or edit the title/artist.")
            pick = candidates[0]
            lyrics = pick.text
            print(f"Selected {pick.artist} — {pick.title} ({pick.score:.0f}% match)", file=sys.stderr)
        task.report("Lyrics", 100, "Lyrics ready")
        chart = analyze(path, meta, lyrics, settings, task)
        for warning in chart.warnings:
            print(warning, file=sys.stderr)
        print(export_chart(chart, settings, args.out, task))
        return 0
    except (Cancelled, KeyboardInterrupt):
        print("Cancelled.", file=sys.stderr)
        return 130
    except Exception as exc:
        logging.getLogger(__name__).exception("Command failed")
        print(f"{exc}\nLog: {log_path}", file=sys.stderr)
        return 1
