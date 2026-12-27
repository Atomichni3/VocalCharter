"""One cancellable desktop task, with queued Qt signals."""
from collections.abc import Callable
import logging

from PySide6.QtCore import QThread, Signal
from vocalcharter.core.tasks import Cancelled, Task


class Worker(QThread):
    progress = Signal(str, int, str)

    def __init__(self, operation: Callable):
        super().__init__()
        self.operation = operation
        self.task = Task(self.progress.emit)
        self.result = None
        self.error = ""
        self.cancelled = False

    def run(self) -> None:
        try:
            self.result = self.operation(self.task)
        except Cancelled:
            self.cancelled = True
        except Exception as exc:
            logging.getLogger(__name__).exception("Desktop task failed")
            self.error = str(exc)
