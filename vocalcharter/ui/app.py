"""VocalCharter desktop workspace."""
from __future__ import annotations

import multiprocessing
import shutil
import sys
from time import monotonic
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMainWindow,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
                               QSizePolicy, QSpinBox, QStackedWidget, QVBoxLayout, QWidget)

from vocalcharter.core.audio import FORMATS, read_metadata
from vocalcharter.core.chart_export import export_chart, validate_midi
from vocalcharter.core.lyrics import Candidate, lookup, parse_lrc
from vocalcharter.core.model import Chart, Metadata, configure_logging
from vocalcharter.core.pipeline import AnalysisRun
from vocalcharter.core.tasks import Task, compute
from .editor import Editor
from .settings import Options, panel
from .style import WaveMark, button, label, style
from .worker import Worker

STAGES = ("Input", "Lyrics", "Isolation", "Alignment", "Pitch", "Tempo", "Export")


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("VocalCharter")
        self.setMinimumSize(820, 610)
        desktop = self.screen().availableGeometry()
        self.resize(min(1180, desktop.width() - 20), min(860, desktop.height() - 55))
        self.setAcceptDrops(True)
        self.audio: Path | None = None
        self.chart: Chart | None = None
        self.exported: Path | None = None
        self.candidates: list[Candidate] = []
        self.worker: Worker | None = None
        self.closing = False
        self.stage = "Input"
        self.analysis_key: tuple = ()
        self._on_success: Callable | None = None
        self._operation: Callable | None = None
        self._started = self._stage_started = 0.
        self._percent = -1
        self.progress_clock = QTimer(self, interval=500)
        self.progress_clock.timeout.connect(self.show_timing)
        base = QWidget()
        self.setCentralWidget(base)
        frame = QVBoxLayout(base)
        frame.setContentsMargins(0, 0, 0, 0)
        frame.setSpacing(0)
        mast = QFrame(objectName="mast")
        top = QHBoxLayout(mast)
        top.setContentsMargins(20, 12, 22, 12)
        top.addWidget(WaveMark())
        top.addWidget(label("VocalCharter", "brand"))
        top.addStretch()
        self.file_label = label("No audio loaded", "muted")
        top.addWidget(self.file_label)
        frame.addWidget(mast)
        body = QHBoxLayout()
        body.setSpacing(0)
        frame.addLayout(body, 1)
        rail = QFrame(objectName="rail")
        rail.setFixedWidth(172)
        nav = QVBoxLayout(rail)
        nav.setContentsMargins(12, 22, 12, 16)
        nav.setSpacing(5)
        body.addWidget(rail)
        nav.addWidget(label("WORKFLOW", "caps"))
        nav.addSpacing(5)
        self.buttons = []
        group = QButtonGroup(self)
        for index, name in enumerate(["Audio source", "Lyrics", "Analysis", "Chart editor"]):
            btn = QPushButton(name, objectName="nav", checkable=True)
            btn.clicked.connect(lambda checked, n=index: self.go(n))
            self.buttons.append(btn)
            group.addButton(btn)
            nav.addWidget(btn)
        nav.addStretch()
        nav.addWidget(label("PIPELINE", "caps"))
        nav.addSpacing(6)
        self.stage_labels = {}
        for name in STAGES:
            status = label("○   " + name, "muted")
            self.stage_labels[name] = status
            nav.addWidget(status)
        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)
        self.pages = []
        self.layouts = []
        for name, subtitle in [
                ("Audio source", "Load a recording and review its song information."),
                ("Lyrics", "Choose a match or paste the words you want to chart."),
                ("Analysis", "Set how the vocal is separated, timed, and charted."),
                ("Chart editor", "Audition the stems and refine your vocal chart.")]:
            page = QWidget(objectName="page")
            box = QVBoxLayout(page)
            box.setContentsMargins(24, 22, 24, 16)
            box.setSpacing(12)
            box.addWidget(label(name, "title"))
            cap = label(subtitle, "muted")
            cap.setWordWrap(True)
            box.addWidget(cap)
            if name == "Chart editor":
                self.stack.addWidget(page)
            else:
                scroll = QScrollArea(widgetResizable=True)
                scroll.setWidget(page)
                self.stack.addWidget(scroll)
            self.pages.append(page)
            self.layouts.append(box)
        self._input_page()
        self._lyrics_page()
        self.options = Options()
        analysis_scroll = self.stack.widget(2)
        analysis_scroll.viewport().installEventFilter(self.options)
        analysis_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.layouts[2].addWidget(self.options)
        self.layouts[2].addStretch()
        self.layouts[2].addWidget(button("Generate vocal chart", self.generate, True), 0, Qt.AlignRight)
        self.edit_notice = label("", "muted")
        self.edit_notice.setWordWrap(True)
        self.layouts[3].addWidget(self.edit_notice)
        self.editor = Editor()
        self.layouts[3].addWidget(self.editor, 1)
        self.editor.export.connect(self.export)
        self.editor.validate.connect(self.validate)
        self.editor.audio_error.connect(lambda msg: self.message.setText("Playback error · " + msg))
        self.editor.modified.connect(self._edited)
        status = QHBoxLayout()
        status.setContentsMargins(24, 8, 32, 8)
        self.message = label("Ready", "muted")
        self.message.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.progress = QProgressBar(textVisible=False)
        self.progress.setFixedWidth(100)
        self.cancel_button = button("Cancel", self.cancel)
        self.retry_button = button("Retry from here", self.retry)
        self.timing = label("", "muted")
        status.addWidget(self.timing)
        status.addWidget(self.progress)
        status.addWidget(self.cancel_button)
        status.addWidget(self.retry_button)
        status.addWidget(self.message, 1)
        frame.addLayout(status)
        self.progress.hide()
        self.cancel_button.hide()
        self.retry_button.hide()
        self.timing.hide()
        self.words.textChanged.connect(self.invalidate_retry)
        for widget in [*self.fields.values(), *self.options.findChildren(QWidget)]:
            if isinstance(widget, QLineEdit):
                widget.textChanged.connect(self.invalidate_retry)
            elif isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(self.invalidate_retry)
            elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                widget.valueChanged.connect(self.invalidate_retry)
            elif isinstance(widget, QCheckBox):
                widget.toggled.connect(self.invalidate_retry)
        self.go(0)

    def _input_page(self) -> None:
        box = self.layouts[0]
        drop = QFrame(objectName="drop")
        row = QHBoxLayout(drop)
        row.setContentsMargins(23, 18, 23, 18)
        row.setSpacing(16)
        row.addWidget(WaveMark(True))
        words = QVBoxLayout()
        self.drop_title = label("Drop an audio file here", "section")
        self.drop_title.setWordWrap(True)
        words.addWidget(self.drop_title)
        words.addWidget(label("MP3  /  WAV  /  FLAC  /  OGG  /  M4A", "caps"))
        row.addLayout(words, 1)
        row.addWidget(button("Choose audio…", self.choose_audio))
        box.addWidget(drop)
        card, detail = panel("Song information")
        grid = QGridLayout()
        grid.setSpacing(9)
        self.fields = {}
        for i, (key, name) in enumerate([("title","Title"), ("artist","Artist"), ("album","Album"),
                                          ("year","Year"), ("genre","Genre"), ("duration","Duration")]):
            r, c = divmod(i, 2)
            grid.addWidget(label(name, "muted"), r*2, c)
            if key == "duration":
                field = QDoubleSpinBox(decimals=3, maximum=86400, suffix=" s")
            else:
                field = QLineEdit()
            field.setEnabled(False)
            self.fields[key] = field
            grid.addWidget(field, r*2+1, c)
        detail.addLayout(grid)
        box.addWidget(card)
        box.addStretch()
        self.to_lyrics = button("Continue to lyrics  →", lambda: self.go(1), True)
        box.addWidget(self.to_lyrics, 0, Qt.AlignRight)

    def _lyrics_page(self) -> None:
        box = self.layouts[1]
        top = QHBoxLayout()
        top.addWidget(button("Search LRCLIB", self.search, True))
        top.addWidget(button("Import lyrics…", self.import_lyrics))
        top.addStretch()
        box.addLayout(top)
        self.matches = QListWidget()
        self.matches.setMaximumHeight(122)
        self.matches.setAccessibleName("Ranked lyrics matches")
        self.matches.currentRowChanged.connect(self.pick)
        self.matches.hide()
        box.addWidget(self.matches)
        box.addWidget(label("Lyrics preview", "section"))
        self.words = QPlainTextEdit()
        self.words.setPlaceholderText("Paste plain lyrics or timestamped LRC here…")
        self.words.setMinimumHeight(180)
        self.words.textChanged.connect(self._navigation)
        box.addWidget(self.words, 1)
        self.to_analysis = button("Continue to analysis  →", self.accept_lyrics, True)
        box.addWidget(self.to_analysis, 0, Qt.AlignRight)

    def _navigation(self) -> None:
        busy = self.worker is not None
        has_audio = self.audio is not None
        has_words = has_audio and bool(self.words.toPlainText().strip())
        for btn, enabled in zip(self.buttons, [True, has_audio, has_words, self.chart is not None]):
            btn.setEnabled(enabled and not busy)
        self.to_lyrics.setEnabled(has_audio)
        self.to_analysis.setEnabled(has_words)
        self.stack.setEnabled(not busy)

    def go(self, i: int) -> None:
        self.stack.setCurrentIndex(i)
        self.buttons[i].setChecked(True)
        self._navigation()
        if i == 3 and self.chart:
            self.edit_notice.setText("Lyrics or analysis settings changed. Generate again to apply them."
                                     if self._key() != self.analysis_key else "")
            self.edit_notice.setVisible(bool(self.edit_notice.text()))
        if i != 3:
            self.editor.transport.stop()

    def metadata(self) -> Metadata:
        return Metadata(**{key: w.value() if key == "duration" else w.text().strip()
                           for key, w in self.fields.items()})

    def _key(self) -> tuple:
        s = self.options.settings()
        return (self.words.toPlainText(), self.metadata().duration, s.model, s.device, s.alignment,
                s.language, s.tracker, s.smoothing, s.slides, s.hold_threshold_ms, s.bpm)

    def ask_discard(self) -> bool:
        if self.chart and not self.editor.history.isClean():
            return QMessageBox.question(self, "Discard chart edits?", "Continue and discard unexported note edits?",
                                        QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Cancel) == QMessageBox.Discard
        return True

    def choose_audio(self) -> None:
        name, _ = QFileDialog.getOpenFileName(self, "Choose recording", "", "Audio (*.mp3 *.wav *.flac *.ogg *.m4a)")
        if name:
            self.open_audio(Path(name))

    def open_audio(self, path: Path) -> None:
        if self.worker or not self.ask_discard():
            return
        def loaded(meta: Metadata) -> None:
            self.audio = path.resolve()
            self.chart = self.exported = None
            self.editor.history.clear()
            self.editor.transport.stop()
            self.candidates.clear()
            self.matches.clear()
            self.matches.hide()
            self.words.clear()
            for key, w in self.fields.items():
                w.setEnabled(True)
                if key == "duration":
                    w.setValue(meta.duration)
                else:
                    w.setText(getattr(meta, key))
            for stage in STAGES:
                self.stage_status(stage, "done" if stage == "Input" else "pending")
            self.file_label.setText(path.name)
            self.drop_title.setText(path.name)
            self.go(0)
        self.start("Input", lambda t: read_metadata(path, t), loaded)

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if not self.worker and len(urls) == 1 and Path(urls[0].toLocalFile()).suffix.lower() in FORMATS:
            event.acceptProposedAction()

    def dropEvent(self, event):
        if not self.worker:
            self.open_audio(Path(event.mimeData().urls()[0].toLocalFile()))
            event.acceptProposedAction()

    def search(self) -> None:
        meta = self.metadata()
        if not meta.title:
            QMessageBox.warning(self, "Song title", "Enter a song title on the Audio source page.")
            return
        def found(items: list[Candidate]) -> None:
            self.candidates = items
            self.matches.clear()
            self.matches.addItems([f"{c.score:.0f}%   ·   {c.artist} — {c.title}   ·   {c.album}   ·   "
                                   f"{c.duration:.0f} s   ·   {'Synced LRC' if c.synced else 'Plain lyrics'}"
                                   for c in items])
            self.matches.setVisible(bool(items))
            if items:
                self.matches.setCurrentRow(0)
            else:
                self.message.setText("No matches. Import an LRC file or paste lyrics.")
        self.start("Lyrics", lambda t: compute(t, lookup, meta), found)

    def pick(self, row: int) -> None:
        if 0 <= row < len(self.candidates):
            self.words.setPlainText(self.candidates[row].text)

    def import_lyrics(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import lyrics", "", "Lyrics (*.lrc *.txt)")
        if path:
            self.start("Lyrics", lambda t: Path(path).read_text(encoding="utf-8-sig"), self.words.setPlainText)

    def accept_lyrics(self) -> None:
        try:
            parse_lrc(self.words.toPlainText())
        except ValueError as exc:
            QMessageBox.warning(self, "Check lyrics", str(exc))
            return
        self.stage_status("Lyrics", "done")
        self.go(2)

    def generate(self) -> None:
        if not self.ask_discard():
            return
        path, meta = self.audio, self.metadata()
        lyrics, settings = self.words.toPlainText(), self.options.settings()
        if meta.duration <= 0 or (settings.bpm is not None and settings.bpm < 20):
            QMessageBox.warning(self, "Check timing", "Set a positive duration and a fixed BPM of at least 20, or use beat detection.")
            return
        key = self._key()
        for s in STAGES[2:]:
            self.stage_status(s, "pending")
        self.stage_status("Lyrics", "done")
        def ready(chart: Chart) -> None:
            self.chart, self.exported, self.analysis_key = chart, None, key
            self.go(3)
            self.editor.load(chart, settings.grid)
            self.editor.validate_button.setEnabled(False)
            self.message.setText(f"{len(chart.notes)} notes ready")
        run = AnalysisRun(path, meta, lyrics, settings)
        self.start("Isolation", run.run, ready)

    def _edited(self) -> None:
        self.invalidate_retry()
        self.message.setText("Chart edited · export to save changes")
        self.stage_status("Export", "pending")

    def export(self) -> None:
        if not self.chart:
            return
        if not self.options.out.text().strip():
            self.options.browse()
            if not self.options.out.text().strip():
                return
        out = Path(self.options.out.text()).expanduser()
        chart, settings = self.chart, self.options.settings()
        from dataclasses import replace
        chart = replace(chart, meta=self.metadata())
        self.editor.transport.stop()
        def saved(path: Path) -> None:
            self.exported = path
            self.editor.history.setClean()
            self.editor.validate_button.setEnabled(True)
            self.message.setText(f"Exported to {path}")
            self.show_export(path.resolve(), chart)
        self.start("Export", lambda t: export_chart(chart, settings, out, t), saved)

    def show_export(self, path: Path, chart: Chart) -> None:
        bpms = [60_000_000 / point.us for point in chart.tempo]
        bpm = f"{min(bpms):.1f}" if min(bpms) == max(bpms) else f"{min(bpms):.1f}–{max(bpms):.1f}"
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Song exported")
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText(str(path))
        warnings = [w for w in chart.warnings if not w.startswith("Alignment:")]
        warning_text = "No warnings."
        if warnings:
            warning_text = f"{len(warnings)} warning{'s' if len(warnings) != 1 else ''} · {warnings[0]}"
        dialog.setInformativeText(f"{len(chart.notes)} notes · {len({n.phrase for n in chart.notes})} phrases · {bpm} BPM\n"
                                  + warning_text)
        if chart.warnings:
            dialog.setDetailedText("\n".join(chart.warnings))
        open_folder = dialog.addButton("Open folder", QMessageBox.ActionRole)
        dialog.addButton(QMessageBox.Close)
        dialog.buttonClicked.connect(lambda clicked: QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
                                     if clicked == open_folder else None)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.open()

    def validate(self) -> None:
        if self.exported:
            path = self.exported / "notes.mid"
            def check(task: Task) -> None:
                errors = compute(task, validate_midi, path)
                if errors:
                    raise ValueError("\n".join(errors[:25]))
            self.start("Export", check, lambda _: QMessageBox.information(
                self, "Valid vocal chart", f"Checked the exported MIDI.\n\n{path}"))

    def stage_status(self, name: str, status: str) -> None:
        mark, color = {"pending": ("○", "#84938c"), "working": ("●", "#f2bb82"),
                       "done": ("✓", "#a4efbb"), "error": ("!", "#f2a49c")}[status]
        self.stage_labels[name].setText(f"{mark}   {name}")
        self.stage_labels[name].setStyleSheet(f"color:{color}")

    def start(self, stage: str, operation: Callable, success: Callable) -> None:
        if self.worker:
            return
        self.worker = Worker(operation)
        self._operation = operation
        self._on_success = success
        self.worker.progress.connect(self.update_progress)
        self.worker.finished.connect(self.finished)
        self._navigation()
        self.retry_button.hide()
        self.message.setStyleSheet("")
        self._started = self._stage_started = monotonic()
        self.timing.show()
        self.progress_clock.start()
        self.cancel_button.show()
        self.cancel_button.setEnabled(True)
        self.progress.show()
        self.update_progress(stage, -1, f"{stage} in progress")
        self.worker.start()

    def update_progress(self, stage: str, percent: int, message: str) -> None:
        if stage != self.stage or (percent >= 0 and percent < self._percent):
            self._stage_started = monotonic()
        self.stage = stage
        self._percent = percent
        self.message.setText(message)
        self.message.setToolTip(message)
        self.stage_status(stage, "done" if percent == 100 else "working")
        self.progress.setRange(0, 0 if percent < 0 else 100)
        self.progress.setValue(max(0, percent))
        self.show_timing()

    def show_timing(self) -> None:
        def clock(seconds: float) -> str:
            minutes, sec = divmod(max(0, int(seconds)), 60)
            return f"{minutes}:{sec:02d}"
        now = monotonic()
        percent = f" {self._percent}%" if self._percent >= 0 else ""
        eta = "—"
        if 0 < self._percent <= 100:
            eta = clock((now - self._stage_started) * (100 - self._percent) / self._percent)
        self.timing.setText(f"{self.stage}{percent}   ·   Elapsed {clock(now-self._started)}   ·   Stage ETA {eta}")

    def invalidate_retry(self) -> None:
        if not self.retry_button.isHidden():
            self.retry_button.hide()
            self._operation = self._on_success = None
            self.message.setStyleSheet("")
            self.message.setText("Inputs changed")

    def retry(self) -> None:
        if self._operation and self._on_success:
            self.start(self.stage, self._operation, self._on_success)

    def cancel(self) -> None:
        if self.worker:
            self.worker.task.event.set()
            self.cancel_button.setEnabled(False)
            self.message.setText("Cancelling…")

    def finished(self) -> None:
        worker, self.worker = self.worker, None
        self.progress_clock.stop()
        self.timing.hide()
        self.progress.hide()
        self.cancel_button.hide()
        self._navigation()
        worker.deleteLater()
        if self.closing:
            QTimer.singleShot(0, self.close)
            return
        if worker.cancelled:
            self.stage_status(self.stage, "pending")
            self.message.setText("Cancelled")
        elif worker.error:
            self.stage_status(self.stage, "error")
            self.message.setStyleSheet("color:#f2a49c")
            self.message.setText(f"{self.stage} failed · {worker.error}")
            self.message.setToolTip(worker.error)
            self.retry_button.show()
            return
        else:
            self.stage_status(self.stage, "done")
            self.message.setText(f"{self.stage} complete")
            self._on_success(worker.result)
        self._operation = self._on_success = None

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self.closing and not self.ask_discard():
            event.ignore()
            return
        self.closing = True
        if self.worker:
            self.cancel()
            event.ignore()
        else:
            self.editor.transport.stop()
            event.accept()


def main(path: Path | None = None) -> int:
    multiprocessing.freeze_support()
    configure_logging()
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("VocalCharter")
    style(app)
    missing = [tool for tool in ("ffmpeg", "ffprobe") if shutil.which(tool) is None]
    if missing:
        QMessageBox.critical(None, "FFmpeg installation required",
                             f"Missing from PATH: {', '.join(missing)}.\n\n"
                             "Install FFmpeg from https://ffmpeg.org/download.html. "
                             "On Windows, extract the archive and add its bin folder to your "
                             "user Path. Open a new terminal, run ffmpeg -version and "
                             "ffprobe -version, then restart VocalCharter.")
        return 1
    window = Window()
    window.show()
    if path:
        QTimer.singleShot(0, lambda: window.open_audio(path))
    return app.exec()
