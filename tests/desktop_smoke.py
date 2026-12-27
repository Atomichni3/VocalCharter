"""Exercise the desktop workflow on the generated sample using the real workers."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

from vocalcharter.core.chart_export import validate_midi
from vocalcharter.core.model import configure_logging
from vocalcharter.ui.app import Window
from vocalcharter.ui.style import style


def run(folder: Path) -> None:
    configure_logging()
    app = QApplication.instance() or QApplication([])
    if os.name == "nt" and not QFontDatabase.families():
        for font in ("Inter-Regular.ttf", "Inter-SemiBold.ttf", "seguisym.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / font))
    style(app)
    w = Window()
    w.show()
    app.processEvents()
    w.grab().save(str(folder / "source.png"))

    def wait():
        deadline = time.monotonic() + 240
        while w.worker and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.015)
        assert w.worker is None, "Desktop job timed out"

    errors = []
    with patch.object(QMessageBox, "information", return_value=QMessageBox.Ok), \
         patch.object(QMessageBox, "critical", side_effect=lambda parent, title, message: errors.append(message)):
        w.open_audio(folder / "Vowel study.wav")
        wait()
        assert w.fields["duration"].value() == 8
        w.to_lyrics.click()
        w.words.setPlainText((folder / "Vowel study.lrc").read_text())
        w.to_analysis.click()
        w.options.model.setCurrentText("htdemucs")
        w.options.out.setText(str(folder / "Desktop exports"))
        w.generate()
        wait()
        assert not errors, errors
        assert w.stack.currentIndex() == 3 and len(w.chart.notes) == 6
        w.editor.roll.setFocus()
        app.processEvents()
        roll = w.editor.roll
        r = roll.rect_for(w.chart.notes[0])
        QTest.mouseClick(roll.viewport(), Qt.LeftButton, pos=r.center().toPoint())
        assert roll.index == 0
        point = r.center().toPoint()
        original_pitch = w.chart.notes[0].pitch
        QTest.mousePress(roll.viewport(), Qt.LeftButton, pos=point)
        delta = point.__class__(0, -roll.row)
        QTest.mouseMove(roll.viewport(), point+delta)
        QTest.mouseRelease(roll.viewport(), Qt.LeftButton, pos=point+delta)
        assert w.chart.notes[0].pitch == original_pitch + 1
        w.editor.history.undo()
        assert w.chart.notes[0].pitch == original_pitch
        w.editor.history.redo()
        w.editor.delete()
        assert len(w.chart.notes) == 5
        w.editor.history.undo()
        w.editor.history.undo()
        edge = roll.rect_for(w.chart.notes[0]).topRight().toPoint()
        edge += point.__class__(-2, 8)
        previous_end = w.chart.notes[0].end
        QTest.mousePress(roll.viewport(), Qt.LeftButton, pos=edge)
        QTest.mouseMove(roll.viewport(), edge-point.__class__(20, 0))
        QTest.mouseRelease(roll.viewport(), Qt.LeftButton, pos=edge-point.__class__(20, 0))
        assert w.chart.notes[0].end < previous_end
        w.editor.history.undo()
        with patch.object(QInputDialog, "getText", return_value=("L|a", True)):
            w.editor.split()
        assert [n.lyric for n in w.chart.notes[:2]] == ["L-", "a"]
        w.editor.history.undo()
        def accept_note():
            dialog = app.activeModalWidget()
            dialog.text.setText("New")
            dialog.pitch.setValue(63)
            dialog.accept()
        QTimer.singleShot(20, accept_note)
        w.editor.add_note(.15, 60)
        assert w.chart.notes[-1].lyric == "New" and w.chart.notes[-1].pitch == 63
        w.editor.history.undo()
        with patch.object(QInputDialog, "getInt", return_value=(-100, True)):
            w.editor.shift()
        assert abs(w.chart.notes[0].start - .9) < .0001
        w.editor.history.undo()
        w.editor.transport.seek(1.2)
        w.grab().save(str(folder / "editor.png"))
        roll.setFocus()
        QTest.keyClick(roll, Qt.Key_Space)
        QTest.qWait(650)
        print("Preview position (ms):", w.editor.transport.players[0].position())
        assert w.editor.transport.players[0].position() > 1200
        assert roll.cursor > 1.2
        QTest.keyClick(roll, Qt.Key_Space)
        assert not w.editor.transport.players[0].isPlaying()
        w.editor.transport.stop()
        w.export()
        wait()
        assert not errors and w.exported and not validate_midi(w.exported / "notes.mid"), errors
        dialog = w.findChild(QMessageBox)
        assert dialog and dialog.windowTitle() == "Song exported" and "6 notes" in dialog.informativeText()
        assert "Open folder" in [b.text() for b in dialog.buttons()]
        dialog.close()
        assert {f.name for f in w.exported.iterdir()} >= {"song.ini", "notes.mid", "song.ogg", "vocals.ogg"}
        assert "vocal_gender" not in (w.exported / "song.ini").read_text()
        w.validate()
        wait()
        assert not errors, errors
        w.start("Pitch", lambda task: cancellable(task), lambda _: None)
        w.cancel()
        wait()
        assert w.message.text() == "Cancelled"
        w.close()
    print("Desktop import, generation, editing, undo/redo, export, validation and cancellation passed.")


def cancellable(task):
    while True:
        task.check()
        time.sleep(.01)


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
