"""Inspector section tests (offscreen)."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtWidgets import QApplication, QLabel, QSpinBox  # noqa: E402


@pytest.fixture(scope="module")
def _app():
    return QApplication.instance() or QApplication([])


def test_inspector_controls_have_no_ancestor_stylesheet(_app):
    """Regression: a stylesheet on the scroll area or its content forces every
    descendant form control into Qt's compact stylesheet rendering, so the
    text fields / spinboxes / combos render *squished* (non-native). The panel
    must theme the scrollbar on the scrollbar widget itself and get its
    transparency from autoFillBackground — leaving the controls' ancestors free
    of any stylesheet so the controls stay native."""
    from app.ui.properties import PropertiesPanel

    panel = PropertiesPanel()
    # No stylesheet on any ancestor of the form controls.
    assert panel._scroll.styleSheet() == ""
    assert panel._content.styleSheet() == ""
    assert panel._scroll.viewport().styleSheet() == ""
    # Transparency comes from the attribute, not a sheet.
    assert panel._scroll.viewport().autoFillBackground() is False
    assert panel._content.autoFillBackground() is False
    # The scrollbar is still themed — on the scrollbar widget directly.
    assert panel._scroll.verticalScrollBar().styleSheet() != ""


def test_param_section_does_not_leak_labels_on_rebind(_app):
    """Regression: the parametric spinbox section rebinds on every spinner step;
    it must refresh in place, not stack a new "inputs" label each time."""
    from app.ui.properties import ParamSection
    from app.canvas.scene import SchematicScene
    from app.components.model import Component

    sec = ParamSection()
    scene = SchematicScene()
    comp = Component(id="g", kind="american and port", position=(0, 0), rotation=0,
                     options="", params={"inputs": 2})

    for n in range(2, 9):                        # simulate spinner steps across the range
        comp.params["inputs"] = n
        sec.bind(comp, scene)                   # what the inspector does each change

    assert len(sec.findChildren(QLabel)) == 1   # exactly one "Inputs" label
    assert len(sec.findChildren(QSpinBox)) == 1
    assert sec._spins["inputs"].value() == 8

    # Selecting a non-parametric component removes the control entirely.
    sec._load(Component(id="r", kind="R", position=(0, 0), rotation=0, options=""))
    assert sec.findChildren(QLabel) == []


def test_param_section_two_spinboxes_for_mux(_app):
    """A multi-parameter kind (muxdemux) shows one spinbox per parameter — Inputs
    and Selects — both wired to its own param name."""
    from app.ui.properties import ParamSection
    from app.canvas.scene import SchematicScene
    from app.components.model import Component

    sec = ParamSection()
    scene = SchematicScene()
    comp = Component(id="m", kind="muxdemux", position=(0, 0), rotation=0, options="",
                     params={"inputs": 4, "selects": 2})
    sec.bind(comp, scene)
    assert set(sec._spins) == {"inputs", "selects"}
    assert sec._spins["inputs"].value() == 4
    assert sec._spins["selects"].value() == 2
    assert len(sec.findChildren(QSpinBox)) == 2


def test_param_section_applies_only_to_parametric_kinds(_app):
    from app.ui.properties import ParamSection
    from app.components.model import Component

    sec = ParamSection()
    assert sec.applies_to(Component(id="a", kind="american and port", position=(0, 0), rotation=0, options=""))
    assert not sec.applies_to(Component(id="b", kind="R", position=(0, 0), rotation=0, options=""))


def test_multi_select_edits_all_same_kind_components(_app):
    """Binding the panel to several same-kind components edits all of them, as a
    single undo step; a mixed-kind selection falls back to a count."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import OptionsSection, PropertiesPanel

    scene = SchematicScene()
    a = scene.place_component("R", (2.0, 0.0))
    b = scene.place_component("R", (6.0, 0.0))

    panel = PropertiesPanel()
    panel.set_scene(scene)
    panel.show_components([a.id, b.id])
    assert panel._header.text().startswith("2 × ")

    opt = next(s for s in panel._sections if isinstance(s, OptionsSection))
    assert opt._comp_ids == [a.id, b.id]
    opt._fields["l"].setText("$R_x$")
    opt._commit()
    assert all(c.options == "l=$R_x$" for c in scene.schematic.components)

    scene.undo()  # one step reverts both
    assert [c.options for c in scene.schematic.components] == ["l=$R_1$", "l=$R_2$"]


def test_multi_select_mixed_kinds_edits_shared_properties(_app):
    """A mixed-kind selection (resistor + capacitor) exposes the shared,
    kind-independent capability sections (stroke, rotation) and edits them across
    every selected component as one undo step. Kind-specific sections (the
    CircuiTikZ options string) are suppressed."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import (
        OptionsSection,
        StrokeWidthSection,
        TransformSection,
        PropertiesPanel,
    )

    scene = SchematicScene()
    a = scene.place_component("R", (2.0, 0.0))
    c = scene.place_component("capacitor", (6.0, 0.0))
    panel = PropertiesPanel()
    panel.set_scene(scene)
    panel.show_components([a.id, c.id])

    # Header reflects a shared-property multi-edit, not the old count-only fallback.
    assert "shared properties" in panel._header.text()

    stroke = next(s for s in panel._sections if isinstance(s, StrokeWidthSection))
    transform = next(s for s in panel._sections if isinstance(s, TransformSection))
    options = next(s for s in panel._sections if isinstance(s, OptionsSection))

    # A bound section carries the selection's ids; an unbound one is cleared.
    assert stroke._comp_ids == [a.id, c.id]
    assert transform._comp_ids == [a.id, c.id]
    # Kind-specific free-text section is suppressed for a mixed selection.
    assert options._comp_ids == []

    # Editing stroke width hits both kinds as a single undo step.
    stroke._width.setValue(1.2)
    stroke._commit()
    assert all(abs(comp.line_width - 1.2) < 1e-9 for comp in scene.schematic.components)
    scene.undo()
    assert all(abs(comp.line_width - 0.4) < 1e-9 for comp in scene.schematic.components)

    # Rotation likewise applies to both as one step.
    transform._on_rotate(90)
    assert all(comp.rotation == 90 for comp in scene.schematic.components)
    scene.undo()
    assert all(comp.rotation == 0 for comp in scene.schematic.components)


def test_path_length_section_resizes_undoably(_app):
    """The inspector's Length field shows for a two-terminal path symbol and sets its
    length via an undoable command; it is hidden for nodes and 3-pin path devices."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import PathLengthSection, PropertiesPanel

    scene = SchematicScene()
    r = scene.place_component("R", (2.0, 0.0))
    panel = PropertiesPanel()
    panel.set_scene(scene)
    panel.show_component(r.id)
    sec = next(s for s in panel._sections if isinstance(s, PathLengthSection))

    assert sec.applies_to(scene._component_by_id(r.id))
    sec._length.setValue(5.0)
    sec._commit()
    assert scene._component_by_id(r.id).span_override == (5.0, 0.0)
    scene.undo()
    assert scene._component_by_id(r.id).span_override in (None, (2.0, 0.0))

    # Shows for a 3-pin path device (thyristor); hidden for a node (op amp).
    op = scene.place_component("op amp", (10.0, 0.0))
    thy = scene.place_component("thyristor", (16.0, 0.0))
    assert sec.applies_to(scene._component_by_id(thy.id))
    assert not sec.applies_to(scene._component_by_id(op.id))


def test_transform_section_offers_45_degree_rotations(_app):
    """The inspector's Rotation control exposes all eight 45° orientations, and a
    diagonal button rotates the component to that angle (undoably)."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import TransformSection, PropertiesPanel

    scene = SchematicScene()
    r = scene.place_component("R", (2.0, 0.0))
    panel = PropertiesPanel()
    panel.set_scene(scene)
    panel.show_component(r.id)

    transform = next(s for s in panel._sections if isinstance(s, TransformSection))
    assert set(transform._rot_buttons) == {0, 45, 90, 135, 180, 225, 270, 315}

    transform._on_rotate(135)
    assert scene._component_by_id(r.id).rotation == 135
    # The loaded state checks the active button.
    transform._load(scene._component_by_id(r.id))
    assert transform._rot_buttons[135].isChecked()
    assert not transform._rot_buttons[90].isChecked()
    scene.undo()
    assert scene._component_by_id(r.id).rotation == 0


def test_multi_select_symbol_and_block_share_stroke_width(_app):
    """A symbol + a block (resistor + rectangle) now share the unified stroke
    width: selecting both exposes the Stroke section and a single edit sets the
    width of both as one undo step. Fill & line style now binds both (a rect is
    shaped; the resistor still gets its Line color row), while the options string
    (symbol-only) stays hidden."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import (
        FillBorderSection,
        OptionsSection,
        StrokeWidthSection,
        PropertiesPanel,
    )

    scene = SchematicScene()
    r = scene.place_component("R", (2.0, 0.0))       # symbol
    box = scene.place_component("rect", (6.0, 0.0))  # block
    panel = PropertiesPanel()
    panel.set_scene(scene)
    panel.show_components([r.id, box.id])

    assert "shared properties" in panel._header.text()

    stroke = next(s for s in panel._sections if isinstance(s, StrokeWidthSection))
    fill = next(s for s in panel._sections if isinstance(s, FillBorderSection))
    options = next(s for s in panel._sections if isinstance(s, OptionsSection))

    # Stroke (unified width) and the style section apply to both; the options
    # string (symbol-only) applies to just one, so it's suppressed for the mixed set.
    assert stroke._comp_ids == [r.id, box.id]
    assert fill._comp_ids == [r.id, box.id]
    assert options._comp_ids == []

    stroke._width.setValue(1.6)
    stroke._commit()
    assert all(abs(c.line_width - 1.6) < 1e-9 for c in scene.schematic.components)
    scene.undo()  # one step reverts both
    assert all(abs(c.line_width - 0.4) < 1e-9 for c in scene.schematic.components)


def _style_rows_hidden(section):
    """(line style, line colour, fill) row visibility as ``(shown, shown, shown)``."""
    def shown(row):
        return all(not row.itemAt(i).widget().isHidden() for i in range(row.count()))
    return shown(section._ls_row), shown(section._lc_row), shown(section._fill_row)


def _fill_section(panel):
    from app.ui.properties import FillBorderSection
    return next(s for s in panel._sections if isinstance(s, FillBorderSection))


def test_american_resistor_offers_line_color(_app):
    from app.canvas.scene import SchematicScene
    from app.ui.properties import PropertiesPanel

    scene = SchematicScene()
    r = scene.place_component("R", (2.0, 0.0))
    panel = PropertiesPanel()
    panel.set_scene(scene)
    panel.show_component(r.id)
    sec = _fill_section(panel)
    assert sec._comp_ids == [r.id]
    assert _style_rows_hidden(sec) == (False, True, False)
    assert sec._title_label.text() == "Appearance"


def test_shaped_symbol_and_block_offer_fill_and_style(_app):
    """An op-amp (triangle body) and a rectangle both get line style, colour, fill."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import PropertiesPanel

    scene = SchematicScene()
    amp = scene.place_component("op amp", (2.0, 0.0))
    box = scene.place_component("rect", (6.0, 0.0))
    panel = PropertiesPanel()
    panel.set_scene(scene)
    for comp in (amp, box):
        panel.show_component(comp.id)
        sec = _fill_section(panel)
        assert _style_rows_hidden(sec) == (True, True, True)
        assert sec._title_label.text() == "Appearance"


def test_style_edit_on_mixed_selection_only_writes_applicable_fields(_app):
    """Both symbols take colour. The op amp also takes line style and fill."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import PropertiesPanel, _TIKZ_TO_LABEL_STYLE, _set_combo_value

    scene = SchematicScene()
    r = scene.place_component("resistor", (2.0, 0.0))
    amp = scene.place_component("op amp", (6.0, 0.0))
    panel = PropertiesPanel()
    panel.set_scene(scene)
    panel.show_components([r.id, amp.id])
    sec = _fill_section(panel)
    assert sec._comp_ids == [r.id, amp.id]
    assert _style_rows_hidden(sec) == (True, True, True)

    _set_combo_value(sec._line_style, "dashed", _TIKZ_TO_LABEL_STYLE)
    sec._line_color.set_value("red")
    sec._fill.set_value("yellow")
    sec._commit()
    rc, ac = scene._component_by_id(r.id), scene._component_by_id(amp.id)
    assert (rc.line_color, rc.line_style, rc.fill_color) == ("red", "", "")
    assert (ac.line_color, ac.line_style, ac.fill_color) == ("red", "dashed", "yellow")
    scene.undo()   # one undo step reverts the whole edit
    assert (rc.line_color, rc.line_style, ac.line_color, ac.fill_color) == ("", "", "", "")


def test_no_size_dropdown_section(_app):
    """The discrete Size (scale) dropdown is gone — scalable gates/blocks resize by
    the canvas corner-drag handle (§6.4), so no inspector section provides it."""
    import app.ui.properties as props

    assert not hasattr(props, "ScaleSection")
    panel = props.PropertiesPanel()
    assert not any(type(s).__name__ == "ScaleSection" for s in panel._sections)


def test_multi_wire_select_edits_all_as_one_undo_step(_app):
    """Selecting several wires and editing a property in the inspector applies it to
    every selected wire as a single undo step."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import PropertiesPanel

    scene = SchematicScene()
    a = scene.add_wire([(0.0, 0.0), (3.0, 0.0)])
    b = scene.add_wire([(0.0, 2.0), (3.0, 2.0)])
    panel = PropertiesPanel()
    panel.set_scene(scene)
    panel.show_wires([a.id, b.id])
    assert panel._header.text() == "2 wires selected"
    assert panel._wire_section._wire_ids == [a.id, b.id]

    # Edit line width via the section's debounced commit; applies to both wires.
    panel._wire_section._width.setValue(1.5)
    panel._wire_section._commit()
    assert all(abs(w.line_width - 1.5) < 1e-9 for w in scene.schematic.wires)
    scene.undo()  # one step reverts both
    assert all(abs(w.line_width - 0.4) < 1e-9 for w in scene.schematic.wires)

    # A discrete control (start marker) also applies to both as one step.
    panel._wire_section._start_marker.setCurrentText("Arrow")
    panel._wire_section._on_start_marker()
    assert all(w.start_marker == "arrow" for w in scene.schematic.wires)
    scene.undo()
    assert all(w.start_marker == "" for w in scene.schematic.wires)


def test_apply_theme_reinks_labels(_app):
    """PropertiesPanel.apply_theme re-inks the header / section / hint labels for a
    light↔dark swap (their stylesheets pin the colour, so they would otherwise stay
    light when the toolbar toggle forces dark; §10)."""
    from app.ui.properties import PropertiesPanel
    from app.canvas.scene import SchematicScene
    from app.ui import theme

    try:
        scene = SchematicScene()
        comp = scene.place_component("R", (2.0, 2.0))
        panel = PropertiesPanel()
        panel.set_scene(scene)
        panel.show_component(comp.id)  # populates header + section/hint labels

        theme.set_dark(True)
        panel.apply_theme()
        assert theme._DARK["TEXT"] in panel._header.styleSheet()
        secs = [l for l in panel.findChildren(QLabel) if l.objectName() == "sectionLabel"]
        hints = [l for l in panel.findChildren(QLabel) if l.objectName() == "hintLabel"]
        assert secs and all(theme._DARK["ICON"] in l.styleSheet() for l in secs)
        assert all(theme._DARK["ICON_MUTED"] in l.styleSheet() for l in hints)

        theme.set_dark(False)
        panel.apply_theme()
        assert theme._LIGHT["TEXT"] in panel._header.styleSheet()
    finally:
        theme.set_dark(False)


# ---------------------------------------------------------------------------
# Pending-edit flush (debounced sections)
# ---------------------------------------------------------------------------

def test_unbind_flushes_pending_debounced_edit(_app):
    """Clearing the panel while an options edit is still inside the debounce
    window commits it first instead of dropping the keystrokes."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import OptionsSection, PropertiesPanel

    scene = SchematicScene()
    comp = scene.place_component("R", (2.0, 0.0))
    panel = PropertiesPanel()
    panel.set_scene(scene)
    panel.show_component(comp.id)

    sec = next(s for s in panel._sections if isinstance(s, OptionsSection))
    sec._fields["l"].setText("$R_{42}$")     # starts the 300 ms debounce timer
    assert sec._timer.isActive()

    panel.clear()                        # unbind before the timer fired
    assert scene.schematic.components[0].options == "l=$R_{42}$"
    assert not sec._timer.isActive()


def test_node_text_section_applies_only_to_node_style(_app):
    """NodeTextSection shows for node-style kinds (npn, vcc) and hides for path-style
    (R) and drawing annotations (text_node)."""
    from app.ui.properties import NodeTextSection
    from app.components.model import Component, TextNodeComponent

    sec = NodeTextSection()
    npn = Component(id="q", kind="npn", position=(0, 0), rotation=0, options="")
    vcc = Component(id="v", kind="vcc", position=(0, 0), rotation=0, options="")
    res = Component(id="r", kind="R", position=(0, 0), rotation=0, options="")
    txt = TextNodeComponent(id="t", kind="text_node", position=(0, 0), rotation=0,
                            options="hi")
    assert sec.applies_to(npn) and sec.applies_to(vcc)
    assert not sec.applies_to(res)
    assert not sec.applies_to(txt)


def test_node_text_section_edits_node_text_undoably(_app):
    """Editing the Node text field commits node_text via an undoable command."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import NodeTextSection, PropertiesPanel

    scene = SchematicScene()
    scene.auto_number_passives = False
    comp = scene.place_component("npn", (2.0, 2.0))
    panel = PropertiesPanel()
    panel.set_scene(scene)
    panel.show_component(comp.id)

    sec = next(s for s in panel._sections if isinstance(s, NodeTextSection))
    assert sec._comp_ids == [comp.id]            # bound for a node-style kind
    sec._field.setText("$Q_1$")
    panel.flush_pending_edits()
    assert scene._component_by_id(comp.id).node_text == "$Q_1$"

    scene.undo()
    assert scene._component_by_id(comp.id).node_text == ""


def test_node_placement_section_applies_only_to_single_terminal_nodes(_app):
    """NodePlacementSection shows for single-terminal node kinds (ground, vcc) and
    hides for multi-terminal nodes (npn), path-style (R), and drawing annotations."""
    from app.ui.properties import NodePlacementSection
    from app.components.model import Component, TextNodeComponent

    sec = NodePlacementSection()
    gnd = Component(id="g", kind="ground", position=(0, 0), rotation=0, options="")
    vcc = Component(id="v", kind="vcc", position=(0, 0), rotation=0, options="")
    npn = Component(id="q", kind="npn", position=(0, 0), rotation=0, options="")
    res = Component(id="r", kind="R", position=(0, 0), rotation=0, options="")
    txt = TextNodeComponent(id="t", kind="text_node", position=(0, 0), rotation=0,
                            options="hi")
    assert sec.applies_to(gnd) and sec.applies_to(vcc)
    assert not sec.applies_to(npn)               # multi-terminal node
    assert not sec.applies_to(res)
    assert not sec.applies_to(txt)


def test_node_placement_section_edits_node_side_undoably(_app):
    """Choosing a side in the Placement dropdown commits node_side via an undoable
    command, and the combo loads the component's current side."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import NodePlacementSection, PropertiesPanel

    scene = SchematicScene()
    comp = scene.place_component("ground", (2.0, 2.0))
    panel = PropertiesPanel()
    panel.set_scene(scene)
    panel.show_component(comp.id)

    sec = next(s for s in panel._sections if isinstance(s, NodePlacementSection))
    assert sec._comp_ids == [comp.id]            # bound for a single-terminal node
    sec._combo.setCurrentIndex(sec._VALUES.index("left"))
    assert scene._component_by_id(comp.id).node_side == "left"

    scene.undo()
    assert scene._component_by_id(comp.id).node_side == ""


def test_node_size_section_edits_height_width_as_factors(_app, monkeypatch):
    """The Size section (manual gates with CircuiTikZ height/width keys) shows the key
    values (default × factor) and writes them back as anisotropic resize factors via an
    undoable command. ('muxdemux' — an anisotropic resizable node — stands in, with
    its size keys monkeypatched in.)"""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import NodeSizeSection, PropertiesPanel
    from app.components import library
    from app.schematic.model import node_resize_factors

    monkeypatch.setattr(library, "gate_size_keys",
                        lambda k: {"path": "tripoles/x", "height": 0.8, "width": 1.1}
                        if k == "muxdemux" else None)
    scene = SchematicScene()
    comp = scene.place_component("muxdemux", (2.0, 2.0))
    panel = PropertiesPanel()
    panel.set_scene(scene)
    panel.show_component(comp.id)

    sec = next(s for s in panel._sections if isinstance(s, NodeSizeSection))
    assert sec._comp_ids == [comp.id]                       # shown for a size-key kind
    assert sec._height.value() == pytest.approx(0.8)        # defaults at natural size
    assert sec._width.value() == pytest.approx(1.1)

    sec._height.setValue(1.6)                               # 2 × default → hf = 2.0
    panel.flush_pending_edits()
    assert node_resize_factors(scene._component_by_id(comp.id)) == pytest.approx((1.0, 2.0))

    scene.undo()
    assert node_resize_factors(scene._component_by_id(comp.id)) is None


def test_node_size_section_hidden_without_size_keys(_app):
    """The Size section does not bind for a kind with no CircuiTikZ size keys."""
    from app.ui.properties import NodeSizeSection
    from app.components.model import Component

    sec = NodeSizeSection()
    assert not sec.applies_to(Component(id="r", kind="R", position=(0, 0), rotation=0, options=""))
    assert not sec.applies_to(Component(id="m", kind="muxdemux", position=(0, 0), rotation=0, options=""))


def test_options_section_relabels_for_node_style(_app):
    """For a node-style kind the options field is the node[…] bracket, so its title
    reads 'Node options'; a path-style kind keeps 'CircuiTikZ options'."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import OptionsSection
    from app.components.model import Component

    sec = OptionsSection()
    scene = SchematicScene()
    sec.bind(Component(id="q", kind="npn", position=(0, 0), rotation=0, options=""), scene)
    assert sec._title_label.text() == "Node options"
    sec.bind(Component(id="r", kind="R", position=(0, 0), rotation=0, options=""), scene)
    assert sec._title_label.text() == "CircuiTikZ options"


def test_panel_flush_pending_edits_commits_every_section(_app):
    """PropertiesPanel.flush_pending_edits commits a pending debounced edit
    immediately (what MainWindow calls before save/export)."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import OptionsSection, PropertiesPanel

    scene = SchematicScene()
    comp = scene.place_component("R", (2.0, 0.0))
    panel = PropertiesPanel()
    panel.set_scene(scene)
    panel.show_component(comp.id)

    sec = next(s for s in panel._sections if isinstance(s, OptionsSection))
    sec._fields["l"].setText("$R_x$")
    assert sec._timer.isActive()
    panel.flush_pending_edits()
    assert scene.schematic.components[0].options == "l=$R_x$"
    # Section stays bound after a flush (unlike unbind).
    assert sec._comp_ids == [comp.id]


def test_wire_section_unbind_flushes_pending_edit(_app):
    """The wire inspector flushes its debounced line-width edit on unbind too."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import PropertiesPanel

    scene = SchematicScene()
    wire = scene.add_wire([(0.0, 0.0), (3.0, 0.0)])
    panel = PropertiesPanel()
    panel.set_scene(scene)
    panel.show_wire(wire.id)
    panel._wire_section._width.setValue(2.5)     # debounced
    assert panel._wire_section._timer.isActive()
    panel.clear()
    assert abs(scene.schematic.wires[0].line_width - 2.5) < 1e-9


# ---------------------------------------------------------------------------
# Focus guards on programmatic reloads
# ---------------------------------------------------------------------------

def test_options_load_does_not_clobber_focused_field(_app):
    """A programmatic reload while the user is typing must not replace the
    field text (which would also jump the cursor to the end)."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import OptionsSection

    scene = SchematicScene()
    comp = scene.place_component("R", (2.0, 0.0))
    sec = OptionsSection()
    sec.bind(comp, scene)
    sec._fields["l"].hasFocus = lambda: True           # simulate active typing
    sec._fields["l"].setText("$R_{half-typed")
    sec._timer.stop()                            # isolate the load behaviour

    sec._load(comp)                              # concurrent re-bind
    assert sec._fields["l"].text() == "$R_{half-typed"

    sec._fields["l"].hasFocus = lambda: False          # focus left → load applies
    sec._load(comp)
    assert sec._fields["l"].text() == "$R_1$"


def test_text_and_bipole_loads_guard_focus(_app):
    from app.canvas.scene import SchematicScene
    from app.ui.properties import BipoleLabelSection, TextContentSection

    scene = SchematicScene()
    text_comp = scene.place_component("text_node", (2.0, 0.0))
    sec = TextContentSection()
    sec.bind(text_comp, scene)
    sec._field.hasFocus = lambda: True
    sec._field.setText("typing…")
    sec._timer.stop()
    sec._load(text_comp)
    assert sec._field.text() == "typing…"

    bip = scene.place_component("bipole", (6.0, 0.0))
    bsec = BipoleLabelSection()
    bsec.bind(bip, scene)
    bsec._label_field.hasFocus = lambda: True
    bsec._label_field.setText("half")
    bsec._timer.stop()
    bsec._load(bip)
    assert bsec._label_field.text() == "half"


# ---------------------------------------------------------------------------
# Comma-safe bipole t= parsing (regression: t=$f(a,b)$)
# ---------------------------------------------------------------------------

def test_bipole_label_extract_and_replace_survive_math_commas(_app):
    from app.ui.properties import (
        _extract_bipole_label,
        _replace_bipole_label,
        _strip_bipole_label,
    )

    opts = "t=$f(a,b)$, l=$H(s)$"
    assert _extract_bipole_label(opts) == "$f(a,b)$"
    assert _strip_bipole_label(opts) == "l=$H(s)$"
    # Round-trip: replacing with the same label reproduces the string.
    assert _replace_bipole_label(opts, "$f(a,b)$") == "t=$f(a,b)$, l=$H(s)$"
    # Braced commas survive too.
    opts2 = "t={a, b}, color=red"
    assert _extract_bipole_label(opts2) == "{a, b}"
    assert _replace_bipole_label(opts2, "{a, b}") == "t={a, b}, color=red"
    # Removing the label keeps the rest.
    assert _replace_bipole_label(opts, "") == "l=$H(s)$"


def test_bipole_section_round_trips_comma_label(_app):
    """Loading then committing t=$f(a,b)$ through the section leaves it intact
    (the old [^,]+ regex mangled it)."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import BipoleLabelSection

    scene = SchematicScene()
    bip = scene.place_component("bipole", (2.0, 0.0))
    scene.edit_component_options(bip.id, "t=$f(a,b)$, l=$H(s)$")
    live = next(c for c in scene.schematic.components if c.id == bip.id)

    sec = BipoleLabelSection()
    sec.bind(live, scene)
    assert sec._label_field.text() == "$f(a,b)$"
    assert sec._opts_field.text() == "l=$H(s)$"
    sec._commit()                                # commit without changes
    comp = scene.schematic.components[0]
    assert comp.options == "t=$f(a,b)$, l=$H(s)$"


# ---------------------------------------------------------------------------
# Unrepresentable combo values are preserved
# ---------------------------------------------------------------------------

def test_fill_combo_preserves_hand_authored_value(_app):
    """A fill the preset list can't represent (fill=red!40) round-trips through
    an unrelated section commit instead of being overwritten."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import _FILL_OPTIONS, FillBorderSection

    scene = SchematicScene()
    comp = scene.place_component("rect", (2.0, 0.0))
    comp = scene.schematic.components[0]
    comp.fill_color = "red!40"                   # hand-authored in the .hv

    sec = FillBorderSection()
    sec.bind(comp, scene)
    assert sec._fill.currentText() == "red!40"   # shown as an extra item

    sec._commit()                                # unrelated commit
    assert scene.schematic.components[0].fill_color == "red!40"

    # Loading a representable value removes the extra item again.
    comp.fill_color = "white"
    sec._load(comp)
    assert sec._fill.currentText() == "White"
    assert sec._fill.count() == len(_FILL_OPTIONS) + 1   # presets + Custom…


def test_wire_line_style_combo_preserves_unknown_value(_app):
    from app.canvas.scene import SchematicScene
    from app.ui.properties import PropertiesPanel

    scene = SchematicScene()
    wire = scene.add_wire([(0.0, 0.0), (3.0, 0.0)])
    scene.schematic.wires[0].line_style = "loosely dashed"   # hand-authored

    panel = PropertiesPanel()
    panel.set_scene(scene)
    panel.show_wire(wire.id)
    sec = panel._wire_section
    assert sec._line_style.currentText() == "loosely dashed"
    sec._commit()
    assert scene.schematic.wires[0].line_style == "loosely dashed"


# ---------------------------------------------------------------------------
# Document properties through the undo stack
# ---------------------------------------------------------------------------

def test_document_panel_change_is_undoable(_app):
    """The Document tab pushes an undoable command; undo restores the styles and
    refresh() reloads the combos."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import DocumentPropertiesPanel

    scene = SchematicScene()
    panel = DocumentPropertiesPanel()
    panel.set_scene(scene)

    panel._voltage.setCurrentIndex(panel._voltage.findData("european"))
    assert scene.schematic.voltage_style == "european"
    assert scene.undo_stack.can_undo()

    scene.undo()
    assert scene.schematic.voltage_style == "american"
    panel.refresh()
    assert panel._voltage.currentData() == "american"

    scene.redo()
    assert scene.schematic.voltage_style == "european"


def test_document_panel_display_and_diode_undoable(_app):
    """The Document tab's display options (mark unconnected pins, line-hops) and the
    diode-scale spinbox push undoable commands; undo restores them."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import DocumentPropertiesPanel

    scene = SchematicScene()
    panel = DocumentPropertiesPanel()
    panel.set_scene(scene)

    assert scene.schematic.mark_unconnected_pins is False
    panel._marks.setChecked(True)
    assert scene.schematic.mark_unconnected_pins is True
    scene.undo()
    assert scene.schematic.mark_unconnected_pins is False

    assert scene.schematic.line_hops is True
    panel._hops.setChecked(False)
    assert scene.schematic.line_hops is False
    scene.undo()
    assert scene.schematic.line_hops is True

    assert scene.schematic.mark_open_ends is True
    panel._open_ends.setChecked(False)
    assert scene.schematic.mark_open_ends is False
    scene.undo()
    assert scene.schematic.mark_open_ends is True

    assert scene.schematic.mark_junctions is True
    panel._junctions.setChecked(False)
    assert scene.schematic.mark_junctions is False
    scene.undo()
    assert scene.schematic.mark_junctions is True

    assert scene.schematic.diode_scale == 0.6          # new-document default (§5)
    panel._diode.setValue(0.5)
    assert scene.schematic.diode_scale == 0.5
    scene.undo()
    assert scene.schematic.diode_scale == 0.6
    panel.refresh()
    assert panel._diode.value() == 0.6


def test_document_panel_has_no_help_text(_app):
    """The Document inspector carries no muted hint/help labels (they were removed —
    the controls are self-explanatory)."""
    from PySide6.QtWidgets import QLabel
    from app.canvas.scene import SchematicScene
    from app.ui.properties import DocumentPropertiesPanel

    panel = DocumentPropertiesPanel()
    panel.set_scene(SchematicScene())
    assert not [lbl for lbl in panel.findChildren(QLabel)
                if lbl.objectName() == "hintLabel"]


def test_document_panel_preamble_settings_undoable(_app):
    """The siunitx checkbox and custom-preamble editor push undoable commands;
    undo restores them and refresh() reloads the controls."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import DocumentPropertiesPanel

    scene = SchematicScene()
    panel = DocumentPropertiesPanel()
    panel.set_scene(scene)

    # siunitx defaults on, so toggle it off and confirm undo restores it.
    assert scene.schematic.siunitx is True
    panel._siunitx.setChecked(False)
    assert scene.schematic.siunitx is False
    assert scene.undo_stack.can_undo()
    scene.undo()
    assert scene.schematic.siunitx is True
    panel.refresh()
    assert panel._siunitx.isChecked() is True

    # The preamble editor commits on focus-out (committed signal); drive it
    # directly rather than simulating focus.
    panel._preamble.setPlainText(r"\usepackage{mathtools}")
    panel._preamble.committed.emit()
    assert scene.schematic.preamble == r"\usepackage{mathtools}"
    scene.undo()
    assert scene.schematic.preamble == ""
    panel.refresh()
    assert panel._preamble.toPlainText() == ""


def test_transform_section_vertical_mirror_checkbox(_app):
    """Mirror (vertical) is its own checkbox: it flips every selected component
    as one undo step, and the horizontal checkbox and rotation buttons keep
    showing the user's own values (not the folded-in flip)."""
    from app.canvas.scene import SchematicScene
    from app.ui.properties import TransformSection, PropertiesPanel

    scene = SchematicScene()
    a = scene.place_component("op amp", (0.0, 0.0))
    b = scene.place_component("R", (4.0, 0.0))
    panel = PropertiesPanel()
    panel.set_scene(scene)
    panel.show_components([a.id, b.id])
    transform = next(s for s in panel._sections if isinstance(s, TransformSection))

    transform._mirror_v_cb.setChecked(True)
    for cid in (a.id, b.id):
        live = scene._component_by_id(cid)
        assert (live.rotation, live.mirror, live.mirror_v) == (180, True, True)
    transform._load(scene._component_by_id(a.id))
    assert transform._mirror_v_cb.isChecked()
    assert not transform._mirror_cb.isChecked()      # user's horizontal: off
    assert transform._rot_buttons[0].isChecked()     # user's rotation: 0
    scene.undo()
    for cid in (a.id, b.id):
        live = scene._component_by_id(cid)
        assert (live.rotation, live.mirror, live.mirror_v) == (0, False, False)

    t = scene.place_component("text_node", (8.0, 0.0))
    panel.show_component(t.id)
    assert transform._mirror_v_cb.isHidden()


# ---------------------------------------------------------------------------
# Issue #49: line colour, custom colour picker, opt-in box wiring
# ---------------------------------------------------------------------------

def test_fill_border_line_color_and_custom_pick(_app, monkeypatch):
    """Line colour is its own combo; Custom… opens the picker and stores the
    pick as an xcolor {rgb,255:…} value; cancelling restores the old choice."""
    from PySide6.QtGui import QColor
    from app.canvas.scene import SchematicScene
    from app.ui import properties
    from app.ui.properties import FillBorderSection, _CUSTOM_COLOR_LABEL

    scene = SchematicScene()
    comp = scene.place_component("rect", (0.0, 0.0))
    sec = FillBorderSection()
    sec.bind(scene._component_by_id(comp.id), scene)

    # Preset line colour.
    sec._line_color.setCurrentIndex(sec._line_color.findText("Red"))
    sec._line_color.activated.emit(sec._line_color.currentIndex())
    sec._commit()
    assert scene._component_by_id(comp.id).line_color == "red"
    assert scene._component_by_id(comp.id).fill_color == ""

    # Custom fill via the (stubbed) picker.
    monkeypatch.setattr(properties, "_pick_color", lambda init, parent: QColor(10, 20, 30))
    custom = sec._fill.findText(_CUSTOM_COLOR_LABEL)
    sec._fill.setCurrentIndex(custom)
    sec._fill.activated.emit(custom)
    assert sec._fill.value() == "{rgb,255:red,10;green,20;blue,30}"
    sec._commit()
    assert scene._component_by_id(comp.id).fill_color == "{rgb,255:red,10;green,20;blue,30}"

    # Cancelling the picker keeps the previous value.
    monkeypatch.setattr(properties, "_pick_color", lambda init, parent: None)
    custom = sec._fill.findText(_CUSTOM_COLOR_LABEL)
    sec._fill.setCurrentIndex(custom)
    sec._fill.activated.emit(custom)
    assert sec._fill.value() == "{rgb,255:red,10;green,20;blue,30}"

    scene.undo()   # one step per commit
    assert scene._component_by_id(comp.id).fill_color == ""


def test_wire_connections_section_toggles_box_wiring(_app):
    from app.canvas.scene import SchematicScene
    from app.ui.properties import PropertiesPanel, WireConnectionsSection

    scene = SchematicScene()
    box = scene.place_component("rect", (0.0, 0.0))
    r = scene.place_component("R", (6.0, 0.0))
    panel = PropertiesPanel()
    panel.set_scene(scene)
    sec = next(s for s in panel._sections if isinstance(s, WireConnectionsSection))

    panel.show_component(r.id)
    assert sec.isHidden()                       # circuit symbols: not applicable
    panel.show_component(box.id)
    assert not sec.isHidden()
    assert not sec._cb.isChecked()              # new boxes default off
    sec._cb.setChecked(True)
    assert scene._component_by_id(box.id).wire_connections is True
    scene.undo()
    assert scene._component_by_id(box.id).wire_connections is False


def test_terminal_and_rectangle_label_placement(_app, tmp_path):
    from app.canvas.scene import SchematicScene
    from app.codegen.circuitikz import _translate_to_origin, generate
    from app.components.model import LABEL_DIRECTIONS, POSITIONABLE_LABEL_KINDS
    from app.schematic.io import load, save
    from app.ui.properties import NodeTextSection, TextContentSection

    scene = SchematicScene()
    for i, kind in enumerate(sorted(POSITIONABLE_LABEL_KINDS)):
        comp = scene.place_component(
            kind, (i * 4, 0), options="Block" if kind == "rect" else "",
            span_override=(2, 2) if kind == "rect" else None,
        )
        section = TextContentSection() if kind == "rect" else NodeTextSection()
        comp = scene._component_by_id(comp.id)
        section.bind(comp, scene)
        _, anchor = section._placement["label_anchor"]
        _, position = section._placement["label_position"]
        assert anchor.currentText() == "Auto"
        assert position.currentText() == "Center"
        assert {anchor.itemText(i).lower() for i in range(anchor.count())} == {*LABEL_DIRECTIONS, "auto"}
        anchor.setCurrentText("North West")
        position.setCurrentText("South East")
        section._gap.setValue(0)
        assert comp.label_anchor == "north west"
        assert comp.label_position == "south east"
        scene.undo()  # gap
        scene.undo()  # position
        assert comp.label_position == "center"
        scene.redo()
        scene.redo()
        if kind == "rect":
            rect = comp
        else:
            scene.edit_component_node_text(comp.id, "Terminal")

    path = tmp_path / "placement.hv"
    save(scene.schematic, path)
    loaded = load(path)
    src = generate(loaded, y_flip=True)
    for comp in loaded.components:
        assert comp.label_anchor == "north west"
        assert comp.label_position == "south east"
        if comp.kind != "rect":
            assert f"node[anchor=north west] at (node_{comp.id[:8]}.south east) {{Terminal}}" in src
    exported_rect = next(c for c in _translate_to_origin(loaded).components if c.id == rect.id)
    x, y = map(int, exported_rect.position)
    assert rf"\draw ({x},{-y}) rectangle ({x + 2},{-y - 2});" in src
    assert rf"\node[anchor=north west] at ({x + 2},{-y - 2}) {{Block}};" in src
    assert rf"\node[anchor=north west] at ({x + 2},{y}) {{Block}};" in generate(loaded)


def test_seven_segment_controls_drive_export_and_canvas(_app, tmp_path):
    from app.canvas.scene import SchematicScene
    from app.canvas.svgsym import seven_segment_paths
    from app.codegen.circuitikz import generate
    from app.components.model import SEVEN_SEGMENT_VALUES
    from app.schematic.io import load, save
    from app.ui.properties import SevenSegmentSection

    scene = SchematicScene()
    placed = scene.place_component("bare7seg", (0, 0))
    comp = scene._component_by_id(placed.id)
    section = SevenSegmentSection()
    section.bind(comp, scene)
    assert "node[bare7seg]" in generate(scene.schematic)
    assert not any(check.isChecked() for check in section._checks.values())
    section._checks["seven_box"].setChecked(True)
    section._checks["seven_val"].setChecked(True)
    section._checks["seven_dot"].setChecked(True)
    section._controls["seven_val"].setCurrentIndex(SEVEN_SEGMENT_VALUES.index("A"))
    section._controls["seven_dot"].setCurrentIndex(1)
    assert "seven segment val=A dot off box on" in generate(scene.schematic)

    section._checks["seven_bits"].setChecked(True)
    assert not section._checks["seven_val"].isChecked()
    bits = section._controls["seven_bits"]
    bits.setText("0011101")
    bits.setModified(True)
    bits.editingFinished.emit()
    section._checks["seven_dot"].setChecked(False)
    section._checks["seven_box"].setChecked(False)
    assert "seven segment bits=0011101 dot none box off" in generate(scene.schematic)

    key = scene._comp_items[comp.id]._geometry_kind()
    assert key == "bare7seg:display:none:off"
    segments = seven_segment_paths(key, "0011101")
    assert [segments[i].stroke_color for i in range(0, 21, 3)] == [
        "#e6e6e6", "#e6e6e6", "#f00", "#f00", "#f00", "#e6e6e6", "#f00",
    ]
    path = tmp_path / "display.hv"
    save(scene.schematic, path)
    assert "seven segment bits=0011101 dot none box off" in generate(load(path))


def test_resistor_controls_move_a_connected_wiper_and_round_trip(_app, tmp_path):
    from app.canvas.scene import SchematicScene
    from app.codegen.circuitikz import generate
    from app.schematic.io import load, save
    from app.schematic.model import component_pin_positions
    from app.ui.properties import ResistorSection

    scene = SchematicScene()
    placed = scene.place_component("pR", (0, 0))
    comp = scene._component_by_id(placed.id)
    wiper = component_pin_positions(comp)[2]
    scene.add_wire([wiper, (wiper[0], -2)])
    section = ResistorSection()
    section.bind(comp, scene)
    for name, value in (("width", 0.5), ("scale", 1.5), ("zigs", 4), ("wiper", 0.25)):
        section._rows[f"resistor_{name}"][1].setValue(value)

    pins = component_pin_positions(comp)
    assert pins[:2] == [(0, 0), (2, 0)]
    assert pins[2] == pytest.approx((0.7375, -0.84))
    assert scene.schematic.wires[0].points[0] == pins[2]
    scene.undo()
    assert scene.schematic.wires[0].points[0] == pytest.approx((1, -0.84))
    scene.redo()
    path = tmp_path / "resistor.hv"
    save(scene.schematic, path)
    source = generate(load(path))
    assert "to[pR, resistors/width=0.5, resistors/scale=1.5, resistors/zigs=4, wiper pos=0.25," in source
    assert f"(node_{comp.id[:8]}.wiper)" in source


def test_label_color_gap_and_rectangle_text_round_trip(_app, tmp_path):
    from app.canvas.scene import SchematicScene
    from app.codegen.circuitikz import generate
    from app.components.style import tikz_rgb_color
    from app.schematic.io import load, save
    from app.ui.properties import LabelColorSection, NodeTextSection, RectangleTextSection

    scene = SchematicScene()
    rect = scene.place_component("rect", (0, 0), options="Outside", span_override=(5, 4))
    node = scene.place_component("ocirc", (7, 0))
    resistor = scene.place_component("R", (0, 6), options=r"l=$4\Omega$")
    color = tikz_rgb_color(97, 53, 131)

    rect_text = RectangleTextSection()
    rect_text.bind(scene._component_by_id(rect.id), scene)
    rect_text._field.setPlainText("Inside\nSecond line")
    rect_text.flush_pending_edits()
    rect_text._combos["rect_text_anchor"].setCurrentText("South")
    rect_text._combos["rect_text_align"].setCurrentText("Right")
    rect_text._color.setCurrentText("Blue")
    rect_text._color.activated.emit(rect_text._color.currentIndex())
    scene.edit_label_placement(rect.id, "label_position", "west")
    scene.edit_label_setting(rect.id, "label_gap", 1)
    scene.set_fill_color(rect.id, "gray!15")
    scene.edit_label_setting(rect.id, "fill_opacity", 0.2)

    node_text = NodeTextSection()
    node_text.bind(scene._component_by_id(node.id), scene)
    node_text._placement["label_position"][1].setCurrentText("East")
    node_text._gap.setValue(0.4)
    scene.edit_component_node_text(node.id, "$V$")
    scene.set_line_color(node.id, "green")

    label_color = LabelColorSection()
    for placed in (node, rect, resistor):
        comp = scene._component_by_id(placed.id)
        label_color.bind(comp, scene)
        label_color._color.set_value(color)
        label_color._color.valueChanged.emit(color)

    path = tmp_path / "labels.hv"
    save(scene.schematic, path)
    loaded = load(path)
    src = generate(loaded, y_flip=True)
    assert r"fill=gray!15, fill opacity=0.2" in src
    assert rf"\textcolor{color}{{Outside}}" in src
    assert r"node[anchor=south, align=right, text width=" in src
    assert r"{\textcolor{blue}{Inside}\\{}\textcolor{blue}{Second line}}" in src
    assert r"\begin{scope}" in src and r"\clip" in src
    assert "node[anchor=west] at ([shift=" in src
    assert "node[ocirc, color=green]" in src
    assert f"[shift={{(0.40cm,0cm)}}]node_{node.id[:8]}.east" in src
    assert rf"\textcolor{color}{{$V$}}" in src
    assert rf"l={{\textcolor{color}{{$4\Omega$}}}}" in src


@pytest.mark.parametrize(("kind", "value", "expected"), [
    ("R", "100", r"100 <\ohm>"),
    ("capacitor", "68p", r"68 <\pF>"),
    ("L", "2.2m", r"2.2 <\mH>"),
    ("vR", "10k", r"10 <\kilo\ohm>"),
    ("ecapacitor", "4.7µ", r"4.7 <\uF>"),
    ("L", "$L_x$", "$L_x$"),
])
def test_passive_options_fields_preserve_modifiers_and_extras(_app, kind, value, expected):
    from app.canvas.scene import SchematicScene
    from app.ui.properties import OptionsSection

    scene = SchematicScene()
    comp = scene.place_component(kind, (0, 0), options="l_=$X$, v^=$V$, i<=$I$, dashed")
    sec = OptionsSection()
    sec.bind(comp, scene)
    assert sec._fields["l"].text() == "$X$"
    assert sec._field.text() == "dashed"
    sec._fields["a"].setText(value)
    sec._fields["v"].setText("$V_2$")
    sec._fields["i"].setText("$I_2$")
    sec.flush_pending_edits()
    options = scene.schematic.components[0].options
    assert "l_=$X$" in options and "v^=$V_2$" in options and "i<=$I_2$" in options
    assert f"a={expected}" in options and "dashed" in options
    scene.undo()
    assert scene.schematic.components[0].options == comp.options


def test_passive_multi_edit_and_math_pairing(_app):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from app.canvas.scene import SchematicScene
    from app.ui.properties import OptionsSection

    scene = SchematicScene()
    parts = [scene.place_component("R", (0, y)) for y in (0, 2)]
    sec = OptionsSection()
    sec.bind_multi(parts, scene)
    field = sec._fields["v"]
    QTest.keyClick(field, Qt.Key_Dollar, Qt.ShiftModifier)
    assert field.text() == "$$" and field.cursorPosition() == 1
    QTest.keyClicks(field, "V")
    QTest.keyClick(field, Qt.Key_Dollar, Qt.ShiftModifier)
    assert field.text() == "$V$" and field.cursorPosition() == 3
    sec._fields["a"].setText("100")
    sec.flush_pending_edits()
    assert [c.options for c in scene.schematic.components] == [
        r"l=$R_1$, a=100 <\ohm>, v=$V$", r"l=$R_2$, a=100 <\ohm>, v=$V$",
    ]
    scene.undo()
    assert [c.options for c in scene.schematic.components] == ["l=$R_1$", "l=$R_2$"]


def test_twoport_and_source_fields(_app):
    from app.ui.properties import OptionsSection
    from app.canvas.scene import SchematicScene

    scene = SchematicScene()
    section = OptionsSection()
    port = scene.place_component("twoport", (0, 0), options="l=$H$, dashed")
    section.bind(port, scene)
    section._twoport.setText("$z^{-1}$")
    section.flush_pending_edits()
    assert scene._component_by_id(port.id).options == "t=$z^{-1}$, l=$H$, dashed"
    for kind, unit in (("american voltage source", "V"), ("european current source", "A")):
        source = scene.place_component(kind, (4, 4))
        section.bind(source, scene)
        section._fields["a"].setText("6")
        section.flush_pending_edits()
        assert scene._component_by_id(source.id).options == rf"a=6 <\{unit}>"


def test_wire_endpoint_math_and_braces(_app):
    from PySide6.QtTest import QTest
    from app.ui.properties import WireStyleSection

    field = WireStyleSection()._start_label
    QTest.keyClicks(field, "$x_{12}$")
    assert field.text() == "$x_{12}$"
    assert field.cursorPosition() == len(field.text())
