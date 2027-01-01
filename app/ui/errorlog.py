"""Scrollable, selectable compiler diagnostics for preview and export."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QPlainTextEdit, QPushButton,
    QVBoxLayout, QWidget,
)

from app.ui import theme


class ErrorLog(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.text.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.text.setAccessibleName("Error log")
        layout.addWidget(self.text, 1)
        self.copy_button = QPushButton("Copy log")
        self.copy_button.clicked.connect(self.copy_log)
        layout.addWidget(self.copy_button, 0, Qt.AlignRight)
        self.apply_theme()

    def apply_theme(self) -> None:
        self.text.setStyleSheet(
            f"QPlainTextEdit {{ background: {theme.SURFACE}; color: {theme.TEXT}; "
            f"border: none; padding: 4px 8px; }}" + theme.scrollbar_qss()
        )
        self.copy_button.setStyleSheet(theme.flat_button_qss())

    def set_log(self, log: str) -> None:
        self.text.setPlainText(log)
        # TeX lists loaded packages before its first diagnostic. Start there
        # while allowing the user to scroll back through the complete log.
        for line in log.splitlines():
            if line.startswith("!"):
                if self.text.find(line):
                    self.text.centerCursor()
                    cursor = self.text.textCursor()
                    cursor.clearSelection()
                    self.text.setTextCursor(cursor)
                break

    def copy_log(self) -> None:
        QApplication.clipboard().setText(self.text.toPlainText())


def show_error_log(parent: QWidget, title: str, message: str) -> None:
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(680, 400)
    layout = QVBoxLayout(dialog)
    log = ErrorLog(dialog)
    log.set_log(message)
    layout.addWidget(log)
    buttons = QDialogButtonBox(QDialogButtonBox.Close)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.exec()
    dialog.deleteLater()
