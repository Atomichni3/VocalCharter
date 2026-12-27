"""Analysis and export options shared with the CLI model."""
from pathlib import Path

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import (QBoxLayout, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QFrame, QHBoxLayout, QLineEdit, QSpinBox, QVBoxLayout, QWidget)

from vocalcharter.core.model import Settings
from .style import button, label


def choice(items: list[str]) -> QComboBox:
    w = QComboBox()
    w.addItems(items)
    return w


def panel(title: str) -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(19, 15, 19, 17)
    layout.setSpacing(12)
    layout.addWidget(label(title, "section"))
    return card, layout


class Options(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.model = choice(["htdemucs", "htdemucs_ft", "mdx_extra"])
        self.model.setCurrentText(Settings.model)
        self.device = choice(["auto", "cuda", "mps", "cpu"])
        self.alignment = choice(["Forced alignment + LRC fallback", "LRC / distributed timing"])
        self.lang = QLineEdit("en")
        self.lang.setPlaceholderText("Language code")
        self.tracker = choice(["pyin", "torchcrepe"])
        self.smoothing = choice([str(i) for i in range(1, 22, 2)])
        self.smoothing.setCurrentText("5")
        self.slides = QCheckBox("Detect sustained pitch changes")
        self.slides.setChecked(Settings.slides)
        self.hold_threshold = QSpinBox(minimum=0, maximum=4000, suffix=" ms")
        self.hold_threshold.setValue(Settings.hold_threshold_ms)
        self.hold_threshold.setSpecialValueText("Off")
        self.hold_threshold.setToolTip("Minimum continuous, stable singing after an aligned word end.")
        self.auto_bpm = QCheckBox("Auto-detect")
        self.auto_bpm.setChecked(True)
        self.bpm = QDoubleSpinBox(minimum=20, maximum=400, decimals=2, value=120)
        self.bpm.setEnabled(False)
        self.auto_bpm.toggled.connect(self.bpm.setDisabled)
        self.meter = choice([f"{v}/4" for v in (4, 2, 3, 5, 6, 7)])
        self.grid = choice(["1/8", "1/16", "1/32"])
        self.grid.setCurrentText("1/16")
        self.delay = QSpinBox(minimum=-60000, maximum=60000, suffix=" ms")
        self.diff = choice(["0 · Warmup", "1 · Apprentice", "2 · Solid", "3 · Moderate",
                            "4 · Challenging", "5 · Nightmare", "6 · Impossible"])
        self.diff.setCurrentIndex(3)
        self.gender = choice(["Unset", "female", "male"])
        self.mix = choice(["Instrumental", "Full mix"])
        self.od = QCheckBox("Overdrive every fourth phrase")
        self.p2 = QCheckBox("Duplicate player 2 phrases")
        sections = [
            ("Vocal analysis", [("Demucs model", self.model), ("Device", self.device),
              ("Alignment", self.alignment), ("Language", self.lang), ("Tracker", self.tracker),
              ("Smoothing (frames)", self.smoothing), ("Minimum held tail", self.hold_threshold),
              ("", self.slides)]),
            ("Timing & chart", [("Tempo", self.auto_bpm), ("BPM", self.bpm), ("Time signature", self.meter),
              ("Editor grid", self.grid), ("Audio delay", self.delay), ("Difficulty", self.diff),
              ("Vocal gender", self.gender), ("", self.od), ("", self.p2)])]
        hints = {self.tracker: "pYIN estimates the melody. Torchcrepe uses a neural pitch tracker.",
                 self.smoothing: "More frames soften pitch jitter and can hide quick changes.",
                 self.alignment: "Forced alignment follows the vocal. LRC mode uses the supplied timestamps."}
        self.cards = QBoxLayout(QBoxLayout.TopToBottom)
        layout.addLayout(self.cards)
        for title, rows in sections:
            card, box = panel(title)
            form = QFormLayout()
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            for title, w in rows:
                if title:
                    form.addRow(title, w)
                else:
                    form.addRow(w)
                if w in hints:
                    hint = label(hints[w], "muted")
                    hint.setWordWrap(True)
                    form.addRow(hint)
            box.addLayout(form)
            box.addStretch()
            self.cards.addWidget(card, 1)
        card, box = panel("Song folder")
        form = QFormLayout()
        form.addRow("Backing audio", self.mix)
        row = QHBoxLayout()
        self.out = QLineEdit(str(Path.home() / "Music" / "VocalCharter"))
        row.addWidget(self.out, 1)
        row.addWidget(button("Browse…", self.browse))
        form.addRow("Export location", row)
        box.addLayout(form)
        layout.addWidget(card)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            self.cards.setDirection(QBoxLayout.LeftToRight if event.size().width() >= 900
                                    else QBoxLayout.TopToBottom)
        return super().eventFilter(watched, event)

    def browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose song library", self.out.text())
        if path:
            self.out.setText(path)

    def settings(self) -> Settings:
        return Settings(model=self.model.currentText(), device=self.device.currentText(),
                        alignment="auto" if self.alignment.currentIndex() == 0 else "lrc",
                        language=self.lang.text().strip() or "en", tracker=self.tracker.currentText(),
                        smoothing=int(self.smoothing.currentText()), slides=self.slides.isChecked(),
                        hold_threshold_ms=self.hold_threshold.value(),
                        bpm=None if self.auto_bpm.isChecked() else self.bpm.value(), meter=int(self.meter.currentText()[0]),
                        delay=self.delay.value(), grid=int(self.grid.currentText().split("/")[1]),
                        difficulty=self.diff.currentIndex(), gender=self.gender.currentText() if self.gender.currentIndex() else None,
                        mix="full" if self.mix.currentIndex() else "instrumental",
                        overdrive=self.od.isChecked(), player2=self.p2.isChecked())
