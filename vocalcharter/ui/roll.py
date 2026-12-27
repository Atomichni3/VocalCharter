"""Virtual piano roll. Only the visible section of the timeline is painted."""
from __future__ import annotations

from dataclasses import replace
import math
from statistics import median

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractScrollArea, QWidget

from vocalcharter.core.model import Chart, Note
from vocalcharter.core.tempo import PPQ, to_seconds, to_tick

KEYS = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"]


class PianoRoll(QAbstractScrollArea):
    selected = Signal(int)
    changed = Signal(int, object)
    edit = Signal(int)
    add = Signal(float, int)
    seek = Signal(float)
    remove = Signal()
    play = Signal()
    view_changed = Signal()
    header, gutter, row = 30, 44, 20

    def __init__(self):
        super().__init__()
        self.chart: Chart | None = None
        self.scale = 125.
        self.grid = 16
        self.snap = True
        self.index = -1
        self.cursor = 0.
        self.top_pitch, self.bottom_pitch = 87, 33
        self.drag: tuple | None = None
        self.ghost: Note | None = None
        self.setMinimumHeight(96)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.horizontalScrollBar().valueChanged.connect(self.viewport().update)
        self.horizontalScrollBar().valueChanged.connect(lambda _: self.view_changed.emit())
        self.verticalScrollBar().valueChanged.connect(self.viewport().update)

    def load(self, chart: Chart) -> None:
        self.chart, self.index, self.cursor = chart, -1, 0.
        self.drag = self.ghost = None
        self.fit_notes()

    def fit_notes(self) -> None:
        if not self.chart:
            return
        voices = [n.pitch for n in self.chart.notes if 36 <= n.pitch <= 84] or [60]
        center = median(voices)
        radius = max(center - min(voices), max(voices) - center) + 3
        height = max(1, self.viewport().height() - self.header)
        self.row = max(2, math.floor(height / (2 * radius + 1)))
        self.top_pitch = max(87, math.ceil(center + radius))
        self.bottom_pitch = min(33, math.floor(center - radius))
        self.scale = 125.
        self.limits()
        self.verticalScrollBar().setValue(round((self.top_pitch - center + .5) * self.row - height/2))
        start = min((n.start for n in self.chart.notes), default=0.)
        self.horizontalScrollBar().setValue(round((start - .25) * self.scale))
        self.view_changed.emit()
        self.viewport().update()

    def limits(self) -> None:
        width, height = self.viewport().width(), self.viewport().height()
        duration = self.chart.meta.duration if self.chart else 0
        self.horizontalScrollBar().setRange(0, max(0, round(duration*self.scale) - width + self.gutter + 30))
        self.horizontalScrollBar().setPageStep(max(1, width - self.gutter))
        rows = self.top_pitch - self.bottom_pitch + 1
        self.verticalScrollBar().setRange(0, max(0, rows*self.row - height + self.header))
        self.verticalScrollBar().setPageStep(max(1, height - self.header))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.limits()
        self.view_changed.emit()

    def x(self, seconds: float) -> float:
        return self.gutter + seconds * self.scale - self.horizontalScrollBar().value()

    def time(self, x: float) -> float:
        return max(0., (x - self.gutter + self.horizontalScrollBar().value()) / self.scale)

    def y(self, pitch: int) -> int:
        return self.header + (self.top_pitch-min(pitch, 84)) * self.row - self.verticalScrollBar().value()

    def pitch(self, y: float) -> int:
        return max(36, min(84, self.top_pitch - int((y-self.header+self.verticalScrollBar().value())//self.row)))

    def zoom(self, factor: float, x: float, y: float, vertical: bool = False) -> None:
        if vertical:
            y = max(self.header, y) - self.header
            bar = self.verticalScrollBar()
            anchor = (y + bar.value()) / self.row
            rows = math.ceil(self.row * factor) if factor > 1 else math.floor(self.row * factor)
            self.row = max(2, min(200, rows))
            self.limits()
            bar.setValue(round(anchor * self.row - y))
        else:
            x = max(self.gutter, x)
            anchor = self.time(x)
            self.scale = max(20., min(1500., self.scale * factor))
            self.limits()
            self.horizontalScrollBar().setValue(round(anchor*self.scale - x + self.gutter))
        self.viewport().update()
        self.view_changed.emit()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            steps = event.angleDelta().y() / 120 or event.pixelDelta().y() / 80
            self.zoom(1.25 ** steps, event.position().x(), event.position().y(),
                      bool(event.modifiers() & Qt.ShiftModifier))
            event.accept()
        else:
            super().wheelEvent(event)

    def snapped(self, sec: float) -> float:
        if not self.chart or not self.snap:
            return sec
        step = 4*PPQ//self.grid
        return to_seconds(self.chart.tempo, round(to_tick(self.chart.tempo, sec)/step)*step)

    def rect_for(self, note: Note) -> QRectF:
        return QRectF(self.x(note.start), self.y(note.pitch)+1,
                      max(3., (note.end-note.start)*self.scale), max(2, self.row-2))

    def hit(self, position: QPointF) -> int:
        if self.chart and position.x() >= self.gutter and position.y() >= self.header:
            for i in range(len(self.chart.notes)-1, -1, -1):
                if self.rect_for(self.chart.notes[i]).contains(position):
                    return i
        return -1

    def set_cursor(self, seconds: float) -> None:
        self.cursor = seconds
        if self.x(seconds) > self.viewport().width()-10 or self.x(seconds) < self.gutter:
            self.horizontalScrollBar().setValue(round(seconds*self.scale - 20))
        self.viewport().update()
        self.view_changed.emit()

    def paintEvent(self, event):
        p = QPainter(self.viewport())
        width, height = self.viewport().width(), self.viewport().height()
        p.fillRect(self.viewport().rect(), QColor("#151a1b"))
        for pitch in range(36, 85):
            y = self.y(pitch)
            if y+self.row <= self.header or y >= height:
                continue
            black = pitch % 12 in (1, 3, 6, 8, 10)
            p.fillRect(self.gutter, y, width-self.gutter, self.row-1,
                       QColor("#192022" if black else "#202829"))
            p.fillRect(0, y, self.gutter-1, self.row-1, QColor("#283130" if black else "#39453f"))
        p.setPen(QColor("#d3e4d8"))
        h = max(self.row, p.fontMetrics().height())
        for pitch in range(36, 85, 12):
            y = self.y(pitch)
            p.drawText(QRectF(2, y + (self.row-h)/2, self.gutter-6, h), Qt.AlignCenter, f"C{pitch//12-1}")
        p.fillRect(0, 0, width, self.header, QColor("#222b29"))
        if not self.chart:
            return
        p.save()
        p.setClipRect(self.gutter, 0, width-self.gutter, height)
        start, end = self.time(self.gutter), self.time(width)
        step = PPQ * 4 // self.grid
        first = max(0, to_tick(self.chart.tempo, start)//step*step)
        last = to_tick(self.chart.tempo, end)+step
        for tick in range(first, last, step):
            x = int(self.x(to_seconds(self.chart.tempo, tick)))
            beat = tick % PPQ == 0
            p.setPen(QColor("#47554b" if beat else "#2c3632"))
            p.drawLine(x, self.header, x, height)
        seconds_step = max(1, round(65/self.scale))
        p.setPen(QColor("#b4c2b9"))
        for sec in range(int(start)//seconds_step*seconds_step, int(end)+1, seconds_step):
            x = int(self.x(sec))
            p.drawText(x+4, 20, f"{sec//60}:{sec%60:02d}")
        p.setClipRect(self.gutter, self.header, width-self.gutter, height-self.header)
        peaks = self.chart.waveform
        if peaks:
            middle = (height+self.header)//2
            gain = (height-self.header)*.42
            count = len(peaks) / self.chart.meta.duration
            p.setPen(QPen(QColor("#364e47"), 1))
            for x in range(self.gutter, width, 2):
                i = int(self.time(x) * count)
                if i < len(peaks):
                    extent = peaks[i]*gain
                    p.drawLine(x, int(middle-extent), x, int(middle+extent))
        issues = self.chart.problem_lines
        for i, note in enumerate(self.chart.notes):
            if self.ghost and i == self.index:
                note = self.ghost
            if note.end < start or note.start > end:
                continue
            rect = self.rect_for(note)
            selected = i == self.index
            color = "#f2c488" if note.lyric.endswith(("#", "^")) else "#94d6ac"
            p.setBrush(QColor("#e2f6e9" if selected else color))
            p.setPen(QPen(QColor("#ffffff" if selected else "#4d8a65"), 2 if selected else 1))
            p.drawRoundedRect(rect, 3, 3)
            issue = issues.get(note.phrase)
            if issue:
                p.setPen(QPen(QColor("#e18e59" if issue == "fallback" else "#8874e6"), 3))
                p.drawLine(rect.bottomLeft(), rect.bottomRight())
            if rect.width() > 12:
                p.setPen(QColor("#163326"))
                p.drawText(rect.adjusted(4, 0, -2, 0), Qt.AlignLeft | Qt.AlignVCenter,
                           note.lyric or "Tap")
        p.restore()
        x = int(self.x(self.cursor))
        if x >= self.gutter:
            p.setPen(QPen(QColor("#f8b36e"), 2))
            p.drawLine(x, 0, x, height)
        p.end()

    def mousePressEvent(self, event):
        if not self.chart or event.button() != Qt.LeftButton:
            return
        self.setFocus()
        pos = event.position()
        if pos.y() < self.header and pos.x() >= self.gutter:
            self.seek.emit(min(self.chart.meta.duration, self.time(pos.x())))
            return
        self.index = self.hit(pos)
        self.selected.emit(self.index)
        if self.index >= 0:
            n = self.chart.notes[self.index]
            r = self.rect_for(n)
            margin = min(6, r.width()/4)
            mode = "right" if pos.x() >= r.right()-margin else "left" if pos.x() <= r.left()+margin else "move"
            self.drag = (pos, n, mode)
        self.viewport().update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        if not self.drag or not self.chart:
            idx = self.hit(pos)
            cursor = Qt.ArrowCursor
            if idx >= 0:
                rect = self.rect_for(self.chart.notes[idx])
                margin = min(6, rect.width()/4)
                cursor = Qt.SizeHorCursor if min(pos.x()-rect.left(), rect.right()-pos.x()) <= margin else Qt.OpenHandCursor
            self.viewport().setCursor(cursor)
            return
        origin, note, mode = self.drag
        if (pos - origin).manhattanLength() < 3 and self.ghost is None:
            return
        dt = (pos.x() - origin.x())/self.scale
        d = self.chart.meta.duration
        if mode == "right":
            self.ghost = replace(note, end=min(d, max(note.start+.01, self.snapped(note.end+dt))))
        elif mode == "left":
            self.ghost = replace(note, start=max(0., min(note.end-.01, self.snapped(note.start+dt))))
        else:
            length = note.end-note.start
            start = max(0., min(d-length, self.snapped(note.start+dt) if abs(dt) > .005 else note.start))
            delta = round((origin.y()-pos.y())/self.row)
            pitch = max(36, min(84, note.pitch+delta)) if note.pitch <= 84 else note.pitch
            self.ghost = replace(note, start=start, end=start+length, pitch=pitch)
        self.viewport().update()

    def mouseReleaseEvent(self, event):
        if self.ghost is not None and self.drag and self.ghost != self.drag[1]:
            self.changed.emit(self.index, self.ghost)
        self.drag = self.ghost = None
        self.viewport().update()

    def mouseDoubleClickEvent(self, event):
        if not self.chart or event.position().y() < self.header or event.position().x() < self.gutter:
            return
        self.drag = self.ghost = None
        index = self.hit(event.position())
        if index < 0:
            self.add.emit(self.snapped(self.time(event.position().x())), self.pitch(event.position().y()))
        else:
            self.edit.emit(index)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.remove.emit()
        elif event.key() == Qt.Key_Space:
            self.play.emit()
        else:
            super().keyPressEvent(event)


class SongOverview(QWidget):
    """Seek anywhere in the song and see the visible part of the roll."""
    def __init__(self, roll: PianoRoll):
        super().__init__()
        self.roll = roll
        self.setFixedHeight(30)
        self.setAccessibleName("Whole song overview")
        self.setToolTip("Click or drag to seek through the song")
        roll.view_changed.connect(self.update)

    def paintEvent(self, event):
        chart = self.roll.chart
        if not chart or chart.meta.duration <= 0:
            return
        p = QPainter(self)
        width, height = self.width(), self.height()
        scale = width / chart.meta.duration
        p.fillRect(self.rect(), QColor("#17211e"))
        if chart.waveform:
            p.setPen(QColor("#729983"))
            for x in range(width):
                i = x * len(chart.waveform) // width
                j = (x + 1) * len(chart.waveform) // width
                peak = max(chart.waveform[i:max(i + 1, j)])
                extent = round(peak * (height / 2 - 2))
                p.drawLine(x, height//2 - extent, x, height//2 + extent)
        left = self.roll.time(self.roll.gutter) * scale
        right = min(width, self.roll.time(self.roll.viewport().width()) * scale)
        rect = QRectF(left, 1, max(2., right-left), height-2)
        p.setPen(QColor("#a4efbb"))
        p.setBrush(QColor(132, 219, 165, 45))
        p.drawRect(rect)
        x = min(width - 1, round(self.roll.cursor * scale))
        p.setPen(QPen(QColor("#f8b36e"), 2))
        p.drawLine(x, 0, x, height)

    def mousePressEvent(self, event):
        if event.buttons() & Qt.LeftButton and self.roll.chart:
            fraction = max(0., min(1., event.position().x() / max(1, self.width())))
            self.roll.seek.emit(fraction * self.roll.chart.meta.duration)

    mouseMoveEvent = mousePressEvent
