"""Chart editing, undo history and audio transport."""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QUndoCommand, QUndoStack
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout, QFrame, QHBoxLayout, QInputDialog, QLineEdit, QMessageBox, QPlainTextEdit,
                               QSpinBox, QVBoxLayout, QWidget)

from vocalcharter.core.model import Chart, Note
from .roll import PianoRoll, SongOverview
from .style import button, label
from .transport import Transport


def seconds(value: float, duration: float) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setDecimals(3)
    box.setRange(0, duration)
    box.setSingleStep(.01)
    box.setSuffix(" s")
    box.setValue(value)
    return box


class NoteDialog(QDialog):
    def __init__(self, note: Note, duration: float, parent: QWidget):
        super().__init__(parent)
        self.setWindowTitle("Note properties")
        form = QFormLayout(self)
        self.text = QLineEdit(note.lyric.rstrip("#^"))
        self.start, self.end = seconds(note.start, duration), seconds(note.end, duration)
        self.pitch = QSpinBox(minimum=36, maximum=84, value=min(84, note.pitch))
        self.phrase = QSpinBox(minimum=1, maximum=100000, value=note.phrase+1)
        self.kind = QComboBox()
        self.kind.addItems(["Pitched", "Non-pitched  #", "Lenient talky  ^", "Percussion  96", "Hidden percussion  97"])
        kind = 3 if note.pitch == 96 else 4 if note.pitch == 97 else 1 if note.lyric.endswith("#") else 2 if note.lyric.endswith("^") else 0
        self.kind.setCurrentIndex(kind)
        for title, w in [("Lyric", self.text), ("Type", self.kind), ("MIDI pitch", self.pitch),
                         ("Start", self.start), ("End", self.end), ("Phrase", self.phrase)]:
            form.addRow(title, w)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        form.addRow(box)

    def note(self) -> Note:
        kind = self.kind.currentIndex()
        pitch = {3: 96, 4: 97}.get(kind, self.pitch.value())
        text = self.text.text().strip() + {1: "#", 2: "^"}.get(kind, "")
        return Note(self.start.value(), self.end.value(), pitch, text if kind < 3 else "", self.phrase.value()-1)

    def accept(self) -> None:
        n = self.note()
        if n.start >= n.end or (n.pitch < 96 and not self.text.text().strip()):
            QMessageBox.warning(self, "Check note", "Enter a lyric and set the end after the start.")
            return
        super().accept()


class NoteChange(QUndoCommand):
    def __init__(self, editor: Editor, text: str, after: list[Note], selection: int):
        super().__init__(text)
        self.editor = editor
        self.before = editor.chart.notes
        self.after = after
        self.indices = (editor.roll.index, selection)

    def redo(self) -> None:
        self.editor.apply(self.after, self.indices[1])

    def undo(self) -> None:
        self.editor.apply(self.before, self.indices[0])


class Editor(QWidget):
    export = Signal()
    validate = Signal()
    modified = Signal()
    audio_error = Signal(str)

    def __init__(self):
        super().__init__()
        self.chart: Chart | None = None
        self.history = QUndoStack(self)
        self.history.setUndoLimit(150)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        self.banner = QFrame(objectName="card")
        report_layout = QVBoxLayout(self.banner)
        report_layout.setContentsMargins(12, 6, 12, 6)
        report_layout.setSpacing(4)
        self.summary = label("")
        self.summary.setWordWrap(True)
        report_layout.addWidget(self.summary)
        self.offset = label("", "muted")
        self.offset.setWordWrap(True)
        report_layout.addWidget(self.offset)
        actions = QHBoxLayout()
        self.details_link = label("")
        self.details_link.setTextFormat(Qt.RichText)
        self.details_link.setText('<a href="details" style="color:#a4efbb">Details</a>')
        self.details_link.setTextInteractionFlags(Qt.TextBrowserInteraction)
        actions.addWidget(self.details_link)
        actions.addStretch()
        self.previous_problem = button("Previous problem line", lambda: self.jump(-1, True))
        self.next_problem = button("Next problem line", lambda: self.jump(1, True))
        actions.addWidget(self.previous_problem)
        actions.addWidget(self.next_problem)
        report_layout.addLayout(actions)
        self.report_window = QDialog(self)
        self.report_window.setWindowTitle("Alignment report")
        self.report_window.resize(600, 370)
        report_body = QVBoxLayout(self.report_window)
        self.details = QPlainTextEdit(readOnly=True)
        self.details.setAccessibleName("Alignment report")
        report_body.addWidget(self.details)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.report_window.close)
        report_body.addWidget(close)
        self.details_link.linkActivated.connect(self.show_report)
        self.banner.hide()
        layout.addWidget(self.banner)
        tools = QHBoxLayout()
        self.add_button = button("Add note", self.add_at_cursor)
        self.edit_button = button("Edit", self.edit_selected)
        self.split_button = button("Split", self.split)
        self.delete_button = button("Delete", self.delete)
        for w in (self.add_button, self.edit_button, self.split_button, self.delete_button):
            tools.addWidget(w)
        tools.addStretch()
        for name, create, key in [("Undo", self.history.createUndoAction, QKeySequence.Undo),
                                  ("Redo", self.history.createRedoAction, QKeySequence.Redo)]:
            action = create(self, name)
            action.setShortcuts(QKeySequence.keyBindings(key))
            self.addAction(action)
            btn = button(name, action.trigger)
            btn.setEnabled(False)
            action.enabledChanged.connect(btn.setEnabled)
            tools.addWidget(btn)
        tools.addWidget(button("Shift all…", self.shift))
        layout.addLayout(tools)
        self.roll = PianoRoll()
        self.roll.changed.connect(self.update_note)
        self.roll.edit.connect(self.edit_note)
        self.roll.add.connect(self.add_note)
        self.roll.selected.connect(self.set_selection)
        self.roll.remove.connect(self.delete)
        layout.addWidget(self.roll, 1)
        self.overview = SongOverview(self.roll)
        layout.addWidget(self.overview)
        below = QHBoxLayout()
        self.selection_label = label("No note selected", "muted")
        below.addWidget(self.selection_label, 1)
        snap = QCheckBox("Snap")
        snap.setChecked(True)
        snap.toggled.connect(lambda checked: setattr(self.roll, "snap", checked))
        below.addWidget(snap)
        self.grid = QComboBox()
        self.grid.addItems(["1/8", "1/16", "1/32"])
        self.grid.setCurrentIndex(1)
        self.grid.currentTextChanged.connect(self.set_grid)
        below.addWidget(self.grid)
        below.addWidget(button("Fit to notes", self.roll.fit_notes))
        below.addWidget(button("−", lambda: self.zoom(.8)))
        below.addWidget(button("+", lambda: self.zoom(1.25)))
        layout.addLayout(below)
        self.transport = Transport()
        self.transport.position.connect(self.roll.set_cursor)
        self.transport.error.connect(self.audio_error)
        self.roll.seek.connect(self.transport.seek)
        self.roll.play.connect(self.transport.toggle)
        for key, action in [(Qt.Key_Space, self.transport.toggle),
                            (Qt.Key_Left, lambda: self.jump(-1)), (Qt.Key_Right, lambda: self.jump(1))]:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(action)
        layout.addWidget(self.transport)
        foot = QHBoxLayout()
        hint = label("Drag a note to move it. Drag an edge to resize.", "muted")
        hint.setWordWrap(True)
        foot.addWidget(hint, 1)
        self.validate_button = button("Validate chart", self.validate.emit)
        foot.addWidget(self.validate_button)
        foot.addWidget(button("Export song…", self.export.emit, True))
        layout.addLayout(foot)
        self.set_selection(-1)

    def zoom(self, factor: float) -> None:
        self.roll.zoom(factor, self.roll.gutter, self.roll.header)

    def show_report(self) -> None:
        self.report_window.show()
        self.report_window.raise_()
        self.report_window.activateWindow()

    def jump(self, direction: int, problems_only: bool = False) -> None:
        if not self.chart:
            return
        starts = {}
        issues = self.chart.problem_lines
        for i, note in enumerate(self.chart.notes):
            if not problems_only or note.phrase in issues:
                starts[note.phrase] = min(starts.get(note.phrase, (float("inf"), i)), (note.start, i))
        order = sorted(starts.values(), reverse=direction < 0)
        if not order:
            return
        cursor = self.roll.cursor
        threshold = -.002 if problems_only and self.roll.index < 0 else .002
        destination = next((entry for entry in order if direction * (entry[0] - cursor) > threshold),
                           order[0] if problems_only else order[-1])
        sec, i = destination
        self.transport.seek(sec)
        if problems_only:
            self.set_selection(i)
            rect = self.roll.rect_for(self.chart.notes[i])
            if rect.top() < self.roll.header or rect.bottom() > self.roll.viewport().height():
                bar = self.roll.verticalScrollBar()
                bar.setValue(bar.value() + round(rect.center().y() - (self.roll.viewport().height()+self.roll.header)/2))
        self.roll.setFocus()

    def set_grid(self, text: str) -> None:
        self.roll.grid = int(text.split("/")[1])
        self.roll.viewport().update()

    def load(self, chart: Chart, grid: int) -> None:
        self.history.clear()
        self.chart = chart
        self.report_window.close()
        summary = next((s for s in chart.warnings if s.startswith("Alignment:")), "")
        offset = next((s for s in chart.warnings if s.startswith("LRC timestamps")), "")
        self.summary.setText(summary or (chart.warnings[0] if chart.warnings else ""))
        self.offset.setText(offset)
        self.offset.setVisible(bool(offset))
        descriptions = {"aligned": "Aligned", "adjusted": "Adjusted to the LRC window",
                        "interpolated": "Includes interpolated words", "anchored": "Enhanced LRC timing",
                        "snapped": "Moved onto singing", "fallback": "Distributed timing"}
        report = [w for w in chart.warnings if not chart.line_timings or not w.startswith("Line ")]
        report.extend(f"Line {i} · {descriptions[line.status]} · {line.text}"
                      for i, line in enumerate(chart.line_timings, 1))
        self.details.setPlainText("\n".join(report))
        self.banner.setVisible(bool(chart.warnings))
        for btn in (self.previous_problem, self.next_problem):
            btn.setVisible(bool(chart.problem_lines))
        self.banner.setToolTip("Orange underline: distributed timing. Purple underline: moved onto singing.")
        self.roll.load(chart)
        self.grid.setCurrentText(f"1/{grid}")
        self.transport.load(chart.vocals, chart.instrumental)
        self.transport.seek(min((n.start for n in chart.notes), default=0.))
        self.layout().activate()
        self.roll.fit_notes()
        self.set_selection(-1)
        self.history.setClean()

    def set_selection(self, i: int) -> None:
        self.roll.index = i
        for w in (self.edit_button, self.split_button, self.delete_button):
            w.setEnabled(i >= 0)
        if i >= 0 and self.chart:
            n = self.chart.notes[i]
            self.selection_label.setText(f"{n.lyric or 'Tap'}   ·   MIDI {n.pitch}   ·   {n.start:.3f}–{n.end:.3f} s")
        else:
            self.selection_label.setText("No note selected")
        self.roll.viewport().update()

    def apply(self, notes: list[Note], i: int) -> None:
        self.chart.notes = notes
        self.set_selection(i)
        self.modified.emit()

    def update_note(self, i: int, n: Note) -> None:
        notes = self.chart.notes.copy()
        notes[i] = n
        self.history.push(NoteChange(self, "Edit note", notes, i))

    def edit_note(self, i: int) -> None:
        dlg = NoteDialog(self.chart.notes[i], self.chart.meta.duration, self)
        if dlg.exec():
            self.update_note(i, dlg.note())

    def edit_selected(self) -> None:
        if self.roll.index >= 0:
            self.edit_note(self.roll.index)

    def add_at_cursor(self) -> None:
        self.add_note(self.roll.cursor, 60)

    def add_note(self, start: float, pitch: int) -> None:
        if not self.chart:
            return
        d = self.chart.meta.duration
        start = max(0., min(d-.02, start))
        previous = [n for n in self.chart.notes if n.start <= start]
        phrase = max(previous, key=lambda n: n.start).phrase if previous else 0
        dlg = NoteDialog(Note(start, min(d, start+.25), pitch, "la", phrase), d, self)
        if dlg.exec():
            notes = self.chart.notes + [dlg.note()]
            self.history.push(NoteChange(self, "Add note", notes, len(notes)-1))

    def delete(self) -> None:
        i = self.roll.index
        if i >= 0:
            notes = self.chart.notes.copy()
            notes.pop(i)
            self.history.push(NoteChange(self, "Delete note", notes, -1))

    def split(self) -> None:
        i = self.roll.index
        if i < 0:
            return
        n = self.chart.notes[i]
        if n.pitch > 84:
            return
        raw, ok = QInputDialog.getText(self, "Split syllable", "Separate syllables with |",
                                       text=n.lyric.rstrip("#^"))
        if not ok:
            return
        parts = [s.strip() for s in raw.split("|")]
        if len(parts) < 2 or not all(parts):
            QMessageBox.warning(self, "Split syllable", "Enter two or more syllables separated by |.")
            return
        length = (n.end-n.start)/len(parts)
        suffix = n.lyric[-1] if n.lyric.endswith(("#", "^")) else ""
        changes = [replace(n, start=n.start+j*length, end=n.start+(j+1)*length,
                           lyric=part + ("-" if j+1 < len(parts) else "") + suffix)
                   for j, part in enumerate(parts)]
        notes = self.chart.notes.copy()
        notes[i:i+1] = changes
        self.history.push(NoteChange(self, "Split syllable", notes, i))

    def shift(self) -> None:
        if not self.chart or not self.chart.notes:
            return
        notes = self.chart.notes
        import math
        lo = math.ceil(-min(n.start for n in notes)*1000 - 1e-6)
        hi = math.floor((self.chart.meta.duration-max(n.end for n in notes))*1000 + 1e-6)
        ms, ok = QInputDialog.getInt(self, "Shift all notes", "Move notes and phrases by milliseconds", 0, lo, hi)
        if ok and ms:
            self.history.push(NoteChange(self, "Shift all notes",
                              [replace(n, start=n.start+ms/1000, end=n.end+ms/1000) for n in notes], self.roll.index))
