"""
Source Panel (spec §10.4).

A bottom panel showing the current CircuiTikZ source in a read-only
``QPlainTextEdit``.  Updates live (300 ms debounce) after any schematic
change.
"""

from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QFontDatabase, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QToolButton,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPlainTextEdit,
    QSizePolicy,
)

from app.canvas.scene import SchematicScene
from app.codegen.circuitikz import generate
from app.ui import theme

_DEBOUNCE_MS = 300


class SourcePanel(QWidget):
    """Bottom panel with live CircuiTikZ source (spec §10.4)."""

    def __init__(self, parent: QWidget | None = None, preferences=None, *,
                 shortcut_parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self._scene: SchematicScene | None = None
        self._prefs = preferences
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(_DEBOUNCE_MS)
        self._debounce.timeout.connect(self._refresh)

        self.setObjectName("srcPanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Header strip: title with padding + a hairline bottom divider (matches
        # the LaTeX preview panel, §10.5).
        from PySide6.QtWidgets import QLabel
        self._header = QWidget()
        self._header.setObjectName("panelHeader")
        self._header.setFixedHeight(30)   # matches _PreviewPanel._HEADER_H
        header_row = QHBoxLayout(self._header)
        header_row.setContentsMargins(10, 2, 10, 2)
        self._title = QLabel("CircuiTikZ Source")
        header_row.addWidget(self._title)
        header_row.addStretch(1)
        self._copy_button = QToolButton()
        self._copy_button.setText("Copy to clipboard")
        self._copy_button.setCursor(Qt.PointingHandCursor)
        self._copy_button.setToolTip("Copy the entire CircuiTikZ source")
        self._copy_button.clicked.connect(self.copy_all)
        header_row.addWidget(self._copy_button)
        layout.addWidget(self._header)

        # Read-only source text area (the panel frame provides the border).
        self._text = QPlainTextEdit()
        self._text.setReadOnly(True)
        # Soft-wrap long lines to the panel width so nothing scrolls off the right
        # edge (e.g. a node line with chained node text) — the displayed source
        # must always show everything that is rendered.
        self._text.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self._text.setFrameShape(QPlainTextEdit.NoFrame)
        # The platform's real fixed-width font. Asking for a literal
        # "Monospace" family forces Qt to scan every installed font to build
        # its alias table on platforms where no such family exists (macOS:
        # "qt.qpa.fonts: Populating font family aliases took NNN ms").
        mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        mono.setPointSize(10)
        self._text.setFont(mono)
        layout.addWidget(self._text, 1)

        self._copy_shortcut = QShortcut(QKeySequence("Ctrl+Alt+C"), shortcut_parent or self)
        self._copy_shortcut.setContext(Qt.WindowShortcut)
        self._copy_shortcut.activated.connect(self.copy_selection_or_all)

        self.apply_theme()

    def apply_theme(self) -> None:
        """Re-apply the theme-token stylesheets so the panel follows light/dark."""
        self.setStyleSheet(theme.panel_frame_qss("srcPanel"))
        self._header.setStyleSheet(theme.panel_header_qss())
        self._title.setStyleSheet(theme.panel_title_qss())
        self._copy_button.setStyleSheet(theme.icon_button_qss() + f"QToolButton {{ color: {theme.TEXT}; }}")
        self._text.setStyleSheet(
            f"QPlainTextEdit {{ background: {theme.SURFACE}; color: {theme.TEXT}; "
            f"border: none; padding: 4px 6px; }}" + theme.scrollbar_qss()
        )

    def copy_selection_or_all(self) -> None:
        if self._text.textCursor().hasSelection():
            self._text.copy()
        else:
            self.copy_all()

    def copy_all(self) -> None:
        if self._debounce.isActive():
            self._debounce.stop()
            self._refresh()
        QApplication.clipboard().setText(self._text.toPlainText())

    def set_scene(self, scene: SchematicScene) -> None:
        self._scene = scene
        scene.schematic_changed.connect(self._on_changed)
        self._refresh()

    def _on_changed(self) -> None:
        """Debounce source refresh to avoid regenerating on every mouse-move."""
        self._debounce.start()

    def refresh(self) -> None:
        """Regenerate the source immediately (e.g. after a preference change)."""
        self._refresh()

    def _refresh(self) -> None:
        if self._scene is None:
            return
        # Mirror the preview/export codegen flags (mark_unconnected_pins,
        # mark_line_hops) so the displayed source matches what is actually compiled
        # and exported — only the Y convention differs (display uses the canvas Y-down,
        # the compile path negates Y). These are now **document** options (§10.3), read
        # off the schematic so the source tracks the figure.
        sch = self._scene.schematic
        try:
            source = generate(
                sch,
                mark_unconnected_pins=sch.mark_unconnected_pins,
                mark_line_hops=sch.line_hops,
            )
        except Exception as exc:
            source = f"% Error generating source: {exc}"
        self._text.setPlainText(source)

