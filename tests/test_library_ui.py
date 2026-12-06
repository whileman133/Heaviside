"""
Component libraries in the UI (spec §5.10): the palette's per-source sections,
placing from a library, adding to a library, the clash prompts, the library-only
actions, the folder preference, and the management dialog.

Run headless:  QT_QPA_PLATFORM=offscreen pytest
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets", reason="PySide6 not importable")

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox  # noqa: E402

try:
    _app = QApplication.instance() or QApplication([])
except Exception as exc:  # pragma: no cover - depends on host GL/EGL libs
    pytest.skip(f"Qt platform unavailable: {exc}", allow_module_level=True)

import app.ui.mainwindow as mw  # noqa: E402
from app.components import custom  # noqa: E402
from app.components.model import CustomComponentSpec  # noqa: E402
from app.components.registry import REGISTRY, reset_runtime_components  # noqa: E402
from app.schematic import component_library as complib  # noqa: E402
from app.ui.mainwindow import MainWindow  # noqa: E402
from app.ui.palette import CUSTOM_CATEGORY, _LibraryTile, _ComponentTile  # noqa: E402
from app.ui.preferences import Preferences  # noqa: E402


@pytest.fixture(autouse=True)
def _quiet_window(monkeypatch):
    monkeypatch.setattr(mw, "check_dependencies", lambda: [])
    monkeypatch.setattr(mw.MainWindow, "_maybe_check_for_updates_on_startup", lambda self: None)
    yield
    from app.canvas import style as _style
    from app.ui import theme as _theme
    _style.set_dark(False)
    _theme.set_dark(False)
    reset_runtime_components()


def _spec(display_name: str = "My Amp", extra_options: str = "") -> CustomComponentSpec:
    return CustomComponentSpec(
        name=custom.make_kind(display_name), display_name=display_name,
        category=custom.CUSTOM_CATEGORY, base_kind="R",
        ctikzset=[], extra_options=extra_options,
        pins=[{"name": "in", "offset": [0.0, 0.0], "anchor": None},
              {"name": "out", "offset": [2.0, 0.0], "anchor": None}],
        bbox=(0.0, -0.25, 2.0, 0.25), default_span=(2.0, 0.0),
        geometry={"viewBox": "0 0 1 1", "paths": [
            {"d": "M0 0L10 0", "stroke_width": 0.4, "fill": "none", "stroke": "#000"}],
            "glyphs": []},
        ctikz_version="1.6.7",
    )


@pytest.fixture
def win(tmp_path, monkeypatch):
    """A MainWindow with isolated preferences and a temp default library."""
    monkeypatch.setattr(mw, "default_library_path", lambda: tmp_path / "My components")
    window = MainWindow()
    window._prefs = Preferences(QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))
    window._apply_libraries()
    placed: list[str] = []
    monkeypatch.setattr(window._scene, "start_placement", placed.append)
    window.placed = placed
    yield window
    window._modified = False
    window.close()


def _default(win) -> complib.Library:
    return win._libraries()[0]


def _answer(monkeypatch, label: str | None) -> None:
    """Make the next clash prompt pick the button labelled *label* (None = cancel)."""
    def ask(self, title, text, keep_label):  # noqa: ANN001
        return {None: None, "keep": "keep", "replace": "replace", "both": "both"}[label]
    monkeypatch.setattr(MainWindow, "_ask_clash", ask)


def _tiles(widget, cls):
    return widget.findChildren(cls)


# -- palette ------------------------------------------------------------------------

def test_custom_category_has_a_section_per_source(win):
    complib.add(_default(win), _spec("Lib Amp"))
    win._install_custom_component(_spec("Project Amp"), rebuild=False)
    palette = win._palette
    palette.refresh_libraries()
    palette._select_category(CUSTOM_CATEGORY)
    body = palette._active
    titles = [label.text() for label in body.findChildren(mw.QLabel)]
    assert "THIS PROJECT" in titles and "MY COMPONENTS" in titles
    assert [t.entry.spec.display_name for t in _tiles(body, _LibraryTile)] == ["Lib Amp"]
    assert "custom:project amp" in [t._kind for t in _tiles(body, _ComponentTile)]


def test_project_and_library_can_share_a_name(win):
    complib.add(_default(win), _spec(extra_options="thick"))
    win._install_custom_component(_spec(), rebuild=False)
    win._palette.refresh_libraries()
    win._palette._select_category(CUSTOM_CATEGORY)
    body = win._palette._active
    assert len(_tiles(body, _LibraryTile)) == 1
    assert "custom:my amp" in [t._kind for t in _tiles(body, _ComponentTile)]


def test_tile_menus_are_not_drawn_by_the_stylesheet_style(win, monkeypatch):
    """Regression: a menu under the palette's stylesheets is drawn by Qt's
    stylesheet style, which on macOS hides the hovered item's text. Every tile
    menu must sit under the (unstyled) main window instead."""
    complib.add(_default(win), _spec("Lib Amp"))
    win._install_custom_component(_spec("Project Amp"), rebuild=False)
    win._palette.refresh_libraries()
    win._palette._select_category(CUSTOM_CATEGORY)
    body = win._palette._active
    project_tile = next(t for t in _tiles(body, _ComponentTile)
                        if t._kind == "custom:project amp")
    menus = [project_tile._build_menu(), _tiles(body, _LibraryTile)[0]._build_menu()]
    for menu in menus:
        assert menu.parentWidget() is win
        chain, widget = [], menu
        while widget is not None:
            chain.append(widget.styleSheet())
            widget = widget.parentWidget()
        assert not any(chain), "menu inherits a stylesheet"
    labels = [[a.text() for a in m.actions()] for m in menus]
    assert "Remove from Project" in labels[0] and "Place" in labels[1]


def test_library_thumbnail_never_touches_the_registry(win):
    win._install_custom_component(_spec(), rebuild=False)
    before = dict(REGISTRY)
    complib.add(_default(win), _spec(extra_options="thick"))
    win._palette.refresh_libraries()
    win._palette._select_category(CUSTOM_CATEGORY)
    assert dict(REGISTRY) == before
    assert REGISTRY["custom:my amp"].extra_options == ""   # the project version


def test_search_finds_library_components(win):
    complib.add(_default(win), _spec("Library Widget"))
    win._palette.refresh_libraries()
    win._palette._search.setText("widget")
    tiles = _tiles(win._palette._results, _LibraryTile)
    assert [t.entry.spec.display_name for t in tiles] == ["Library Widget"]
    win._palette._search.setText("")


def test_folder_changes_are_watched(win):
    complib.add(_default(win), _spec())
    win._refresh_libraries()
    assert str(_default(win).path) in win._library_watcher.directories()


# -- placing from a library -------------------------------------------------------------

def _entry(win, name="My Amp"):
    entries = complib.list_entries(_default(win))[0]
    return next(e for e in entries if e.spec.display_name == name)


def test_placing_copies_the_definition_into_the_project(win):
    complib.add(_default(win), _spec())
    win._on_place_library_component(_entry(win))
    project = win._scene.schematic.custom_components
    assert complib.same_definition(project["custom:my amp"], _spec())
    assert win.placed == ["custom:my amp"]
    assert win._modified


def test_placing_an_identical_component_does_not_ask(win, monkeypatch):
    complib.add(_default(win), _spec())
    win._install_custom_component(_spec(), rebuild=False)
    monkeypatch.setattr(MainWindow, "_ask_clash", lambda *a: pytest.fail("asked"))
    win._on_place_library_component(_entry(win))
    assert win.placed == ["custom:my amp"]


@pytest.mark.parametrize("choice, extra, placed", [
    ("keep", "", "custom:my amp"),
    ("replace", "thick", "custom:my amp"),
    (None, "", None),
])
def test_placing_a_different_component_asks(win, monkeypatch, choice, extra, placed):
    complib.add(_default(win), _spec(extra_options="thick"))
    win._install_custom_component(_spec(), rebuild=False)
    _answer(monkeypatch, choice)
    win._on_place_library_component(_entry(win))
    assert win._scene.schematic.custom_components["custom:my amp"].extra_options == extra
    assert win.placed == ([placed] if placed else [])


def test_placing_keep_both_adds_a_renamed_copy(win, monkeypatch):
    complib.add(_default(win), _spec(extra_options="thick"))
    win._install_custom_component(_spec(), rebuild=False)
    _answer(monkeypatch, "both")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("My Amp 2", True))
    win._on_place_library_component(_entry(win))
    project = win._scene.schematic.custom_components
    assert project["custom:my amp"].extra_options == ""
    assert project["custom:my amp 2"].extra_options == "thick"
    assert win.placed == ["custom:my amp 2"]


# -- adding to a library ----------------------------------------------------------------

def test_add_to_library_writes_a_file(win):
    win._install_custom_component(_spec(), rebuild=False)
    win._on_add_to_library("custom:my amp", _default(win))
    assert complib.find(_default(win), "My Amp") is not None


def test_adding_an_identical_component_does_nothing(win, monkeypatch):
    path = complib.add(_default(win), _spec())
    stamp = path.stat().st_mtime_ns
    win._install_custom_component(_spec(), rebuild=False)
    monkeypatch.setattr(MainWindow, "_ask_clash", lambda *a: pytest.fail("asked"))
    win._on_add_to_library("custom:my amp", _default(win))
    assert path.stat().st_mtime_ns == stamp


@pytest.mark.parametrize("choice, extra", [("keep", ""), ("replace", "thick"), (None, "")])
def test_adding_a_different_component_asks(win, monkeypatch, choice, extra):
    path = complib.add(_default(win), _spec())
    win._install_custom_component(_spec(extra_options="thick"), rebuild=False)
    _answer(monkeypatch, choice)
    win._on_add_to_library("custom:my amp", _default(win))
    assert complib.read_component(path).extra_options == extra


def test_adding_keep_both_saves_under_a_new_name(win, monkeypatch):
    complib.add(_default(win), _spec())
    win._install_custom_component(_spec(extra_options="thick"), rebuild=False)
    _answer(monkeypatch, "both")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("My Amp v2", True))
    win._on_add_to_library("custom:my amp", _default(win))
    assert complib.read_component(complib.find(_default(win), "My Amp v2")).extra_options == "thick"
    assert complib.read_component(complib.find(_default(win), "My Amp")).extra_options == ""


def test_keep_both_rejects_a_taken_name(win, monkeypatch):
    complib.add(_default(win), _spec())
    complib.add(_default(win), _spec("Taken"))
    win._install_custom_component(_spec(extra_options="thick"), rebuild=False)
    _answer(monkeypatch, "both")
    answers = iter([("taken", True), ("Fresh", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(answers))
    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: told.append(a))
    win._on_add_to_library("custom:my amp", _default(win))
    assert told and complib.find(_default(win), "Fresh") is not None


# -- library-only actions -----------------------------------------------------------------

def test_delete_from_library_moves_the_file_to_the_trash(win, monkeypatch):
    path = complib.add(_default(win), _spec())
    win._install_custom_component(_spec(), rebuild=False)
    trashed = []

    def trash(name):  # noqa: ANN001
        trashed.append(name)
        os.remove(name)
        return True

    monkeypatch.setattr(mw.QFile, "moveToTrash", trash)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    win._on_delete_library_component(_entry(win))
    assert trashed == [str(path)]
    assert "custom:my amp" in win._scene.schematic.custom_components   # project keeps its copy


def test_delete_from_library_reports_a_failed_trash(win, monkeypatch):
    path = complib.add(_default(win), _spec())
    monkeypatch.setattr(mw.QFile, "moveToTrash", lambda name: False)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a))
    win._on_delete_library_component(_entry(win))
    assert warned and path.exists()


def test_rename_and_move_between_libraries(win, monkeypatch, tmp_path):
    second = tmp_path / "Shared"
    win._prefs.library_folders = [str(second)]
    win._apply_libraries()
    complib.add(_default(win), _spec())
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Fast Amp", True))
    win._on_rename_library_component(_entry(win))
    assert complib.find(_default(win), "Fast Amp") is not None
    shared = win._libraries()[1]
    win._on_transfer_library_component(_entry(win, "Fast Amp"), shared, True)
    assert complib.find(_default(win), "Fast Amp") is None
    assert complib.find(shared, "Fast Amp") is not None


def test_remove_from_project_leaves_the_library_alone(win, monkeypatch):
    path = complib.add(_default(win), _spec())
    win._install_custom_component(_spec(), rebuild=False)
    asked = []
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **k: asked.append(a) or QMessageBox.Yes)
    win._on_delete_custom_component("custom:my amp")
    assert "custom:my amp" not in win._scene.schematic.custom_components
    assert path.exists()
    assert "Remove" in asked[0][1]


# -- folders --------------------------------------------------------------------------------

def test_library_folders_preference_round_trips_and_sanitizes(tmp_path):
    prefs = Preferences(QSettings(str(tmp_path / "p.ini"), QSettings.IniFormat))
    assert prefs.library_folders == []
    prefs.library_folders = ["/a", "/b", "/a", ""]
    assert prefs.library_folders == ["/a", "/b"]
    prefs._settings.setValue("libraries/folders", "{not json")
    assert prefs.library_folders == []
    prefs._settings.setValue("libraries/folders", '[1, "/c"]')
    assert prefs.library_folders == ["/c"]


def test_default_library_comes_first_and_duplicates_are_dropped(win, tmp_path):
    win._prefs.library_folders = [str(tmp_path / "My components"), str(tmp_path / "x"),
                                  str(tmp_path / "x" / ".." / "x")]
    names = [lib.name for lib in win._libraries()]
    assert names == ["My components", "x"]


def test_manage_dialog_lists_libraries_and_removes_a_folder(win, monkeypatch, tmp_path):
    from app.ui.library_dialog import LibraryDialog

    second = tmp_path / "Shared"
    win._prefs.library_folders = [str(second)]
    win._apply_libraries()
    complib.add(_default(win), _spec())
    dialog = LibraryDialog(win)
    tree = dialog._tree
    assert tree.topLevelItemCount() == 2
    assert tree.topLevelItem(0).child(0).text(0) == "My Amp"

    tree.setCurrentItem(tree.topLevelItem(0).child(0))
    assert dialog._btn_rename.isEnabled() and dialog._btn_move.isEnabled()
    tree.setCurrentItem(tree.topLevelItem(0))
    assert not dialog._btn_remove_folder.isEnabled()     # the default stays
    tree.setCurrentItem(tree.topLevelItem(1))
    assert dialog._btn_remove_folder.isEnabled()

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    dialog._remove_folder()
    assert win._prefs.library_folders == []
    assert tree.topLevelItemCount() == 1
    dialog.close()
