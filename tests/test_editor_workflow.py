"""Regressions for alignment review, desktop navigation and stage retries."""
from pathlib import Path
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QDesktopServices, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from vocalcharter.core.alignment import align
from vocalcharter.core.chart_export import export_chart
from vocalcharter.core.lyrics import parse_lrc
from vocalcharter.core.model import Chart, LineTiming, Metadata, Note, Settings
from vocalcharter.core.pipeline import AnalysisRun
from vocalcharter.core.tasks import Task
from vocalcharter.core.tempo import fixed
from vocalcharter.ui.app import Window


def test_alignment_records_snap_fallback_and_explicit_anchors(monkeypatch):
    words = [(.3, .6, "one")]
    monkeypatch.setattr("vocalcharter.core.alignment.compute", lambda *args: (words, [(1., 2.)]))
    timings = []
    _, warnings = align(parse_lrc("[00:00]one\n[00:03]two\n[00:05]<00:05>three<00:06>"),
                        Path(), 7, Settings(), Task(), timings)
    assert [(t.text, t.status) for t in timings] == [
        ("one", "snapped"), ("two", "fallback"), ("three", "anchored")]
    assert any("1 moved onto singing" in message for message in warnings)
    assert any("Line 2" in message for message in warnings)


def test_retry_pitch_keeps_isolation_and_alignment(monkeypatch):
    vocals = Path("vocals.wav")
    note = Note(1, 2, 62, "one", 0)
    separate = Mock(return_value=(vocals, vocals))
    alignment = Mock(return_value=([note], ["Timing report"]))
    pitch = Mock(side_effect=[RuntimeError("tracker failed"), [note]])
    monkeypatch.setattr("vocalcharter.core.pipeline.separate", separate)
    monkeypatch.setattr("vocalcharter.core.pipeline.align", alignment)
    monkeypatch.setattr("vocalcharter.core.pipeline.compute", pitch)
    monkeypatch.setattr("vocalcharter.core.pipeline.envelope", lambda *args: [])
    run = AnalysisRun(vocals, Metadata("test", 4), "one", Settings(bpm=120))
    with pytest.raises(RuntimeError, match="tracker failed"):
        run.run(Task())
    chart = run.run(Task())
    separate.assert_called_once()
    alignment.assert_called_once()
    assert pitch.call_count == 2 and chart.notes == [note] and chart.warnings == ["Timing report"]


@pytest.fixture
def window(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    w = Window()
    w.show()
    app.processEvents()
    yield w
    w.close()
    app.processEvents()


def test_controls_and_phase_navigation(window, monkeypatch):
    editor = window.editor
    options = window.options
    assert options.settings().gender is None and options.settings().bpm is None
    options.auto_bpm.setChecked(False)
    options.bpm.setValue(143)
    assert options.bpm.isEnabled() and options.settings().bpm == 143
    chart = Chart(Path(), Path(), Path(), Metadata("test", 100),
                  [Note(20, 21, 60, "one", 0), Note(30, 31, 65, "two", 1),
                   Note(42, 43, 67, "three", 2)], fixed(120), [.1, .5],
                  ["Alignment: sample summary", "LRC timestamps look late."],
                  [LineTiming("one", "fallback"), LineTiming("two", "aligned"), LineTiming("three", "snapped")])
    monkeypatch.setattr(editor.transport, "load", lambda *args: None)
    window.chart = chart
    window.go(3)
    editor.load(chart, 16)
    QApplication.processEvents()
    roll = editor.roll
    assert roll.gutter <= roll.x(20) < roll.gutter + 45
    assert roll.header <= roll.y(70) and roll.y(57) < roll.viewport().height()
    assert editor.banner.isVisible() and editor.offset.isVisible()
    editor.details_link.linkActivated.emit("details")
    assert editor.details.isVisible() and "Line 2 · Aligned · two" in editor.details.toPlainText()
    assert not editor.report_window.isModal()
    editor.report_window.close()
    window.activateWindow()
    QApplication.processEvents()
    editor.next_problem.click()
    assert roll.index == 0
    editor.next_problem.click()
    assert (roll.index, roll.cursor) == (2, 42)
    editor.previous_problem.click()
    assert (roll.index, roll.cursor) == (0, 20)
    QTest.keyClick(roll, Qt.Key_Right)
    assert roll.cursor == 30
    QTest.keyClick(roll, Qt.Key_Left)
    assert roll.cursor == 20
    for modifier, vertical in [(Qt.ControlModifier, False), (Qt.ControlModifier | Qt.ShiftModifier, True)]:
        original = roll.row if vertical else roll.scale
        event = QWheelEvent(QPointF(160, 120), QPointF(160, 120), QPoint(), QPoint(0, 120),
                            Qt.NoButton, modifier, Qt.NoScrollPhase, False)
        QApplication.sendEvent(roll.viewport(), event)
        assert (roll.row if vertical else roll.scale) > original
    QTest.mouseClick(editor.overview, Qt.LeftButton, pos=editor.overview.rect().center())
    assert roll.cursor == pytest.approx(50, abs=.3)


def test_failed_worker_retries_from_footer(window):
    from PySide6.QtCore import QEventLoop, QTimer

    attempts = []
    results = []
    def job(task):
        attempts.append(True)
        task.report("Pitch", 50, "Tracking")
        if len(attempts) == 1:
            raise ValueError("test failure")
        return 42

    def wait():
        loop = QEventLoop()
        window.worker.finished.connect(loop.quit)
        QTimer.singleShot(3000, loop.quit)
        loop.exec()
        QApplication.processEvents()
        assert window.worker is None

    window.start("Pitch", job, results.append)
    wait()
    assert window.retry_button.isVisible() and "test failure" in window.message.text()
    assert "!" in window.stage_labels["Pitch"].text() and not window.findChildren(QMessageBox)
    window.retry_button.click()
    wait()
    assert results == [42] and not window.retry_button.isVisible()


def test_export_summary_opens_the_published_folder(window, tmp_path, monkeypatch):
    chart = Chart(Path(), Path(), Path(), Metadata("Song", 3), [Note(1, 2, 62, "one", 0)],
                  fixed(115), [], ["LRC timestamps look 1.3s late compared with the vocal."])
    monkeypatch.setattr("vocalcharter.core.chart_export.ffmpeg",
                        lambda task, source, target, *args: target.touch())
    path = export_chart(chart, Settings(gender="female"), tmp_path, Task())
    assert "vocal_gender = female" in (path / "song.ini").read_text()
    open_url = Mock()
    monkeypatch.setattr(QDesktopServices, "openUrl", open_url)
    window.show_export(path, chart)
    dialog = window.findChild(QMessageBox)
    assert dialog.text() == str(path)
    assert "115.0 BPM" in dialog.informativeText() and "1 warning" in dialog.informativeText()
    next(b for b in dialog.buttons() if b.text() == "Open folder").click()
    assert Path(open_url.call_args.args[0].toLocalFile()) == path
