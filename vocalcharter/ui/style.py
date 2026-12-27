"""Studio palette and shared desktop controls."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPalette
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget


def style(app: QApplication) -> None:
    app.setStyle("Fusion")
    palette = QPalette()
    for role, hexcode in [(QPalette.Window, "#141819"), (QPalette.Base, "#111516"),
                          (QPalette.AlternateBase, "#1b2122"), (QPalette.Text, "#e3ebe7"),
                          (QPalette.WindowText, "#e3ebe7"), (QPalette.Button, "#22292a"),
                          (QPalette.ButtonText, "#e3ebe7"), (QPalette.Highlight, "#82eab5"),
                          (QPalette.HighlightedText, "#10281c"), (QPalette.ToolTipBase, "#232c29"),
                          (QPalette.ToolTipText, "#e3ebe7")]:
        palette.setColor(role, QColor(hexcode))
    app.setPalette(palette)
    app.setFont(QFont("Inter", 10))
    app.setStyleSheet("""
    QWidget { color: #e4ebe7; }
    QMainWindow, QWidget#page { background: #171b1c; }
    QFrame#rail, QFrame#mast { background: #101415; }
    QFrame#mast { border-bottom: 1px solid #303938; }
    QFrame#rail { border-right: 1px solid #303938; }
    QFrame#card { background: #202627; border: 1px solid #343d3b; border-radius: 10px; }
    QFrame#drop { background: #1a2823; border: 1px dashed #57846c; border-radius: 12px; }
    QLabel { background: transparent; }
    QLabel#title { font-size: 29px; font-weight: 650; }
    QLabel#brand { font-size: 19px; font-weight: 700; }
    QLabel#section { font-size: 17px; font-weight: 650; }
    QLabel#muted { color: #a5b3ad; }
    QLabel#caps { color: #93afa0; font-size: 11px; font-weight: 650; }
    QPushButton { background: #293031; border: 1px solid #404a46; border-radius: 6px;
                  padding: 7px 13px; font-weight: 550; }
    QPushButton:hover { background: #323d37; border-color: #779686; }
    QPushButton:pressed { background: #385044; }
    QPushButton:disabled, QLineEdit:disabled { color: #69756e; background: #202526; }
    QPushButton#primary { background: #a4efbb; color: #11271a; border-color: #a4efbb; }
    QPushButton#primary:hover { background: #bcf8cc; }
    QPushButton#primary:disabled { background: #36473b; color: #a0afa3; border-color: #465649; }
    QPushButton#nav { text-align: left; padding: 11px 13px; border: 0; background: transparent; }
    QPushButton#nav:checked { background: #24382d; color: #b1f3c6; }
    QPushButton#nav:hover { background: #232d29; }
    QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox, QPlainTextEdit, QListWidget {
        background: #151a1b; border: 1px solid #384340; border-radius: 5px; padding: 6px; }
    QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus { border-color: #97d9b0; }
    QProgressBar { border: 0; border-radius: 3px; background: #35403b; max-height: 6px; }
    QProgressBar::chunk { background: #9fe6b7; border-radius: 3px; }
    QScrollArea { border: none; background: transparent; }
    QScrollBar:horizontal, QScrollBar:vertical { background: #181e1e; }
    QScrollBar::handle { background: #4b5851; border-radius: 4px; min-height: 16px; min-width: 16px; }
    QToolTip { background: #2c3630; color: #e8f4ee; }
    """)


def label(text: str, role: str = "") -> QLabel:
    w = QLabel(text)
    w.setObjectName(role)
    w.setTextFormat(Qt.PlainText)
    return w


def button(text: str, action, primary: bool = False) -> QPushButton:
    w = QPushButton(text)
    if primary:
        w.setObjectName("primary")
    w.clicked.connect(action)
    return w


class WaveMark(QWidget):
    """A small amplitude mark shared by the header and file intake."""
    def __init__(self, large: bool = False):
        super().__init__()
        self.large = large
        self.setFixedSize(92 if large else 33, 48 if large else 33)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#263d30"))
        p.drawRoundedRect(self.rect(), 8, 8)
        p.setPen(QPen(QColor("#a4efbb"), 3, Qt.SolidLine, Qt.RoundCap))
        heights = [5, 10, 17, 7, 12, 20, 12, 6, 15, 9, 4] if self.large else [4, 10, 6, 12, 5]
        step = 6 if self.large else 4
        for i, h in enumerate(heights):
            x = self.width() // 2 + (i - len(heights)//2) * step
            p.drawLine(x, self.height()//2 - h, x, self.height()//2 + h)
        p.end()
