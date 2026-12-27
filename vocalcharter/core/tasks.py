"""Cooperative progress for I/O and interruptible processes for native DSP."""
from __future__ import annotations

import logging
import multiprocessing as mp
import os
import subprocess
import threading
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)
_progress_pipe = None


class Cancelled(Exception):
    """The user requested cancellation."""


class Task:
    def __init__(self, notify: Callable[[str, int, str], None] | None = None):
        self.event = threading.Event()
        self.notify = notify or (lambda stage, percent, message: None)

    def check(self) -> None:
        if self.event.is_set():
            raise Cancelled("Cancelled")

    def report(self, stage: str, percent: int, message: str) -> None:
        self.check()
        self.notify(stage, percent, message)
        log.info("%s %s %s", stage, percent, message)


def worker_progress(stage: str, percent: int, message: str) -> None:
    """Publish progress from an isolated DSP process, if one is in use."""
    if _progress_pipe is not None:
        _progress_pipe.send((None, (stage, percent, message)))


def _entry(pipe: Any, func: Callable, args: tuple) -> None:
    global _progress_pipe
    _progress_pipe = pipe
    try:
        pipe.send((True, func(*args)))
    except BaseException:
        pipe.send((False, traceback.format_exc()))
    finally:
        pipe.close()


def compute(task: Task, func: Callable, *args: Any) -> Any:
    """Run uninterruptible native/model calls in a terminable spawn worker."""
    task.check()
    ctx = mp.get_context("spawn")
    reader, writer = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_entry, args=(writer, func, args))
    process.start()
    writer.close()
    try:
        while True:
            task.check()
            if not reader.poll(.12):
                if not process.is_alive():
                    raise RuntimeError(f"{func.__name__} stopped (exit {process.exitcode}).")
                continue
            try:
                ok, payload = reader.recv()
            except EOFError as exc:
                raise RuntimeError(f"{func.__name__} stopped before returning a result.") from exc
            if ok is not None:
                break
            task.report(*payload)
        if not ok:
            log.error("%s", payload)
            raise RuntimeError(payload.strip().splitlines()[-1])
        return payload
    finally:
        reader.close()
        process.join(.15)
        if process.is_alive():
            process.terminate()
            process.join()
        process.close()


def command(task: Task, args: list[str | Path]) -> bytes:
    task.check()
    try:
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, creationflags=(
                                    subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0))
    except FileNotFoundError as exc:
        raise RuntimeError(f"Install {args[0]} and add its bin folder to PATH.") from exc
    try:
        while True:
            task.check()
            try:
                stdout, stderr = proc.communicate(timeout=.15)
                break
            except subprocess.TimeoutExpired:
                continue
        if proc.returncode:
            raise RuntimeError(stderr.decode(errors="replace")[-2000:] or f"{args[0]} failed")
        return stdout
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()


def ffmpeg(task: Task, source: Path, target: Path, *options: str) -> None:
    command(task, ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", source,
                   "-map", "0:a:0", "-vn", *options, target])
