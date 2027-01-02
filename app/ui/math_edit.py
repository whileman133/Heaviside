"""Paired LaTeX delimiters for inspector and in-place text editing."""

from PySide6.QtWidgets import QLineEdit, QPlainTextEdit

from app.components.style import paired_input


def pair_text_cursor(editor, key: str) -> bool:
    """Apply the same delimiter shortcuts to multiline and canvas editors."""
    if key not in ("$", "{", "}"):
        return False
    cursor = editor.textCursor()
    pos = cursor.position()
    value = editor.toPlainText()
    edit = paired_input(key, value[:pos], value[pos:], cursor.selectedText())
    if edit is None:
        return False
    text, offset = edit
    if text:
        cursor.insertText(text)
    if offset:
        cursor.setPosition(cursor.position() + offset)
    editor.setTextCursor(cursor)
    return True


class MathLineEdit(QLineEdit):
    """Pair inline math delimiters in the options and individual slot editors."""

    def keyPressEvent(self, event) -> None:  # noqa: N802, ANN001
        pos = self.cursorPosition()
        edit = paired_input(event.text(), self.text()[:pos], self.text()[pos:], self.selectedText())
        if edit is None:
            super().keyPressEvent(event)
            return
        text, offset = edit
        if text:
            self.insert(text)
        self.setCursorPosition(self.cursorPosition() + offset)


class MathTextEdit(QPlainTextEdit):
    def keyPressEvent(self, event) -> None:  # noqa: N802, ANN001
        if not pair_text_cursor(self, event.text()):
            super().keyPressEvent(event)
