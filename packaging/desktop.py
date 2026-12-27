"""PyInstaller GUI entry point; dispatch spawned workers before importing Qt."""
import multiprocessing
import os
import sys

if __name__ == "__main__":
    # Windowed builds lack console streams. Model downloaders write progress to stderr.
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = sys.stderr
    multiprocessing.freeze_support()
    from vocalcharter.ui.app import main
    raise SystemExit(main())
