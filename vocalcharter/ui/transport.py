"""Two-stem preview with shared transport and independent gains."""
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QTimer, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QHBoxLayout, QSlider, QWidget

from .style import button, label


def clock_text(ms: int) -> str:
    return f"{ms // 60000}:{ms // 1000 % 60:02d}.{ms // 100 % 10}"


class Transport(QWidget):
    position = Signal(float)
    error = Signal(str)

    def __init__(self):
        super().__init__()
        self.players = [QMediaPlayer(self), QMediaPlayer(self)]
        self.outputs = [QAudioOutput(self), QAudioOutput(self)]
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.play_button = button("▶  Play", self.toggle)
        layout.addWidget(self.play_button)
        self.clock = label("0:00.0", "muted")
        layout.addWidget(self.clock)
        layout.addStretch()
        for player, output, name in zip(self.players, self.outputs, ["Vocals", "Instrumental"]):
            player.setAudioOutput(output)
            player.errorOccurred.connect(lambda error, msg: self.error.emit(msg) if msg else None)
            slider = QSlider(Qt.Horizontal)
            slider.setAccessibleName(f"{name} volume")
            slider.setFixedWidth(70)
            slider.setRange(0, 100)
            slider.setValue(75)
            output.setVolume(.75)
            slider.valueChanged.connect(lambda value, out=output: out.setVolume(value / 100))
            layout.addWidget(label(name))
            layout.addWidget(slider)
        self.players[0].positionChanged.connect(self._position)
        self.players[0].playbackStateChanged.connect(self._state)
        self.sync = QTimer(self, interval=750)
        self.sync.timeout.connect(self._sync)

    def _state(self, state: QMediaPlayer.PlaybackState) -> None:
        playing = state == QMediaPlayer.PlayingState
        self.play_button.setText("Ⅱ  Pause" if playing else "▶  Play")
        if playing:
            self.sync.start()
        else:
            self.sync.stop()

    def _position(self, ms: int) -> None:
        self.clock.setText(clock_text(ms))
        self.position.emit(ms / 1000)

    def _sync(self) -> None:
        vocal, backing = self.players
        if abs(vocal.position() - backing.position()) > 75:
            backing.setPosition(vocal.position())

    def load(self, vocals: Path, backing: Path) -> None:
        self.stop()
        for player, path in zip(self.players, (vocals, backing)):
            player.setSource(QUrl.fromLocalFile(str(path.resolve())))

    def seek(self, seconds: float) -> None:
        for player in self.players:
            player.setPosition(round(seconds * 1000))
        self._position(round(seconds * 1000))

    def stop(self) -> None:
        for player in self.players:
            player.stop()

    def toggle(self) -> None:
        if self.players[0].playbackState() == QMediaPlayer.PlayingState:
            for player in self.players:
                player.pause()
        else:
            if self.players[0].mediaStatus() == QMediaPlayer.EndOfMedia:
                self.seek(0)
            for player in self.players:
                player.play()
