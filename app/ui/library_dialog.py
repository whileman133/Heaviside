"""
Manage Component Libraries dialog (spec §5.10).

Lists every library folder with its components. Folders can be added or removed
(removing only forgets the folder; its files stay on disk), and components can be
renamed, copied or moved to another library, or deleted (moved to the Trash). The
component actions reuse the main window's handlers, so they behave exactly like
the palette's right-click menu.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from app.schematic import component_library as complib

_ROLE = Qt.UserRole


class LibraryDialog(QDialog):
    """Add/remove library folders and rename, copy, move or delete components."""

    def __init__(self, window) -> None:  # noqa: ANN001 - the MainWindow
        super().__init__(window)
        self._window = window
        self.setWindowTitle("Component Libraries")
        self.resize(560, 420)

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Each library is a folder with one .hvc file per component. Placing a "
            "library component copies it into the project, so projects never depend "
            "on a library.")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        body = QHBoxLayout()
        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(["Name", "File"])
        self._tree.setColumnWidth(0, 240)
        self._tree.itemSelectionChanged.connect(self._update_buttons)
        body.addWidget(self._tree, 1)

        buttons = QVBoxLayout()
        self._btn_add_folder = self._button(buttons, "Add Folder…", self._add_folder)
        self._btn_remove_folder = self._button(buttons, "Remove Folder", self._remove_folder)
        self._btn_show = self._button(buttons, "Show Folder", self._show_folder)
        buttons.addSpacing(12)
        self._btn_rename = self._button(buttons, "Rename…", self._rename)
        self._btn_copy = self._button(buttons, "Copy To…", lambda: self._transfer(move=False))
        self._btn_move = self._button(buttons, "Move To…", lambda: self._transfer(move=True))
        self._btn_delete = self._button(buttons, "Delete…", self._delete)
        buttons.addStretch(1)
        body.addLayout(buttons)
        layout.addLayout(body, 1)

        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.reload()

    @staticmethod
    def _button(layout: QVBoxLayout, text: str, slot) -> QPushButton:  # noqa: ANN001
        button = QPushButton(text)
        button.clicked.connect(slot)
        layout.addWidget(button)
        return button

    # -- model -----------------------------------------------------------------

    def libraries(self) -> list[complib.Library]:
        return self._window._libraries()

    def reload(self) -> None:
        """Rebuild the tree from disk, keeping the selection where possible."""
        selected = self._selected_path()
        self._tree.clear()
        for index, lib in enumerate(self.libraries()):
            suffix = " (default)" if index == 0 else ""
            suffix += " (read-only)" if lib.read_only else ""
            top = QTreeWidgetItem([lib.name + suffix, str(lib.path)])
            top.setData(0, _ROLE, lib)
            top.setToolTip(1, str(lib.path))
            entries, errors = complib.list_entries(lib)
            for entry in entries:
                child = QTreeWidgetItem([entry.spec.display_name, entry.path.name])
                child.setData(0, _ROLE, entry)
                top.addChild(child)
            for message in errors:
                child = QTreeWidgetItem([message, ""])
                child.setFlags(Qt.NoItemFlags)
                top.addChild(child)
            self._tree.addTopLevelItem(top)
            top.setExpanded(True)
            if selected is not None and selected == lib.path:
                self._tree.setCurrentItem(top)
            for i in range(top.childCount()):
                data = top.child(i).data(0, _ROLE)
                if selected is not None and getattr(data, "path", None) == selected:
                    self._tree.setCurrentItem(top.child(i))
        self._update_buttons()

    def _selection(self):  # noqa: ANN202
        item = self._tree.currentItem()
        return item.data(0, _ROLE) if item is not None else None

    def _selected_path(self) -> Path | None:
        data = self._selection()
        return getattr(data, "path", None)

    def _selected_library(self) -> complib.Library | None:
        data = self._selection()
        if isinstance(data, complib.LibraryEntry):
            return data.library
        return data if isinstance(data, complib.Library) else None

    def _update_buttons(self) -> None:
        data = self._selection()
        lib = self._selected_library()
        is_entry = isinstance(data, complib.LibraryEntry)
        writable = lib is not None and not lib.read_only
        is_default = lib is not None and lib.path == self.libraries()[0].path
        self._btn_remove_folder.setEnabled(isinstance(data, complib.Library) and not is_default)
        self._btn_show.setEnabled(lib is not None)
        self._btn_rename.setEnabled(is_entry and writable)
        self._btn_delete.setEnabled(is_entry and writable)
        self._btn_copy.setEnabled(is_entry and bool(self._targets(lib)))
        self._btn_move.setEnabled(is_entry and writable and bool(self._targets(lib)))

    def _targets(self, source: complib.Library | None) -> list[complib.Library]:
        return [lib for lib in self.libraries()
                if not lib.read_only and source is not None and lib.path != source.path]

    # -- folder actions ----------------------------------------------------------

    def _add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Add component library folder")
        if not folder:
            return
        prefs = self._window._prefs
        prefs.library_folders = [*prefs.library_folders, folder]
        self._window._apply_libraries()
        self.reload()

    def _remove_folder(self) -> None:
        lib = self._selection()
        if not isinstance(lib, complib.Library):
            return
        if QMessageBox.question(
                self, "Remove library folder",
                f"Stop using {lib.name} as a library? The folder and its files stay "
                f"on disk.") != QMessageBox.Yes:
            return
        prefs = self._window._prefs
        prefs.library_folders = [f for f in prefs.library_folders
                                 if Path(f).resolve() != lib.path.resolve()]
        self._window._apply_libraries()
        self.reload()

    def _show_folder(self) -> None:
        lib = self._selected_library()
        if lib is None:
            return
        lib.path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(lib.path)))

    # -- component actions ---------------------------------------------------------

    def _rename(self) -> None:
        entry = self._selection()
        if isinstance(entry, complib.LibraryEntry):
            self._window._on_rename_library_component(entry)
            self.reload()

    def _transfer(self, *, move: bool) -> None:
        entry = self._selection()
        if not isinstance(entry, complib.LibraryEntry):
            return
        targets = self._targets(entry.library)
        if len(targets) == 1:
            target = targets[0]
        else:
            names = [lib.name for lib in targets]
            name, ok = QInputDialog.getItem(
                self, "Move To" if move else "Copy To", "Library:", names, 0, False)
            if not ok:
                return
            target = targets[names.index(name)]
        self._window._on_transfer_library_component(entry, target, move)
        self.reload()

    def _delete(self) -> None:
        entry = self._selection()
        if isinstance(entry, complib.LibraryEntry):
            self._window._on_delete_library_component(entry)
            self.reload()
