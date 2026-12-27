import multiprocessing
import os
import runpy
import sys

if __name__ == "__main__":
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = sys.stderr
    multiprocessing.freeze_support()
    runpy.run_module("vocalcharter", run_name="__main__", alter_sys=True)
