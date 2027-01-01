"""
Properties Panel (spec §10.3).

The panel is built from **capability-based inspector sections** rather than one
monolithic panel per component type.  Each :class:`InspectorSection` edits one
capability (CircuiTikZ options, font, fill/border, layer, …) and declares which
components it ``applies_to`` (by ``isinstance`` against the model hierarchy and
its capability mixins ``FontedComponent`` / ``StyledComponent``).

``PropertiesPanel`` holds an ordered list of sections in a scroll area.  On
every selection change it walks the list, ``bind``-ing the sections that apply
to the selected component (which shows them) and ``unbind``-ing the rest (which
hides them).  Adding a component type that is, say, "fonted + filled" needs no
new panel — the existing sections compose automatically.

Section → applicability map:
  OptionsSection      – plain circuit components (not DrawingComponent)
  TextContentSection  – text_node
  BipoleLabelSection  – bipole
  VariantSection      – one checkbox per boolean variant the kind declares
                        (e.g. diode "filled", MOSFET "body diode")
  FontSection         – FontedComponent (text_node, bipole)
  FillBorderSection   – drawing blocks and supported symbols — line style, line
                        colour, fill colour (presets + Custom… colour picker)
  WireConnectionsSection – rect/circle: opt-in block-diagram edge wiring
  StrokeWidthSection  – the unified stroke/outline width, every kind but text_node
                        (symbols and blocks share one line_width)
  (Scalable gates/blocks have no Size dropdown — they resize by a corner drag
   handle on the canvas, §6.4.)
  TransformSection    – rotation (all but rect, whose rotation is a codegen no-op)
                        + mirror (circuit + bipole only)
  LayerSection        – DrawingComponent (z-order + move front/back)

All edits funnel through SchematicScene methods, which push undoable commands.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QRegularExpression, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QLabel,
    QLineEdit,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QPushButton,
    QSpinBox,
    QPlainTextEdit,
    QFrame,
    QScrollArea,
    QSizePolicy,
    QButtonGroup,
    QToolButton,
)

from app.canvas.commands import SetDocumentPropertiesCommand
from app.canvas.scene import SchematicScene
from app.codegen.circuitikz import is_node_style, is_single_terminal_node
from app.components import controls, native, passives, resistors
from app.components.style import dash_lengths, option_values, replace_options, split_top_level, stacked_lines
from app.ui.math_edit import MathLineEdit, MathTextEdit
from app.ui import theme
from app.components.library import supports_invert
from app.components.shapes import style_capabilities
from app.components.model import (
    ARC_ARROW_STYLES,
    DEFAULT_LABEL_GAP,
    LABEL_DIRECTIONS,
    POSITIONABLE_LABEL_KINDS,
    SEVEN_SEGMENT_DOTS,
    SEVEN_SEGMENT_VALUES,
    ArcComponent,
    BipoleComponent,
    CircleComponent,
    DrawingComponent,
    FontedComponent,
    RectComponent,
    TextNodeComponent,
)
from app.components.registry import REGISTRY
from app.schematic.model import Component, LABEL_STYLES

_PANEL_WIDTH = 250

# ── Line style ────────────────────────────────────────────────────────────────
_LINE_STYLE_OPTIONS: list[tuple[str, str]] = [
    ("Solid",     ""),
    ("Dashed",    "dashed"),
    ("Dotted",    "dotted"),
    ("Dash-dot",  "dash dot"),
]
_LABEL_TO_TIKZ_STYLE = {label: tikz for label, tikz in _LINE_STYLE_OPTIONS}
_TIKZ_TO_LABEL_STYLE = {tikz: label for label, tikz in _LINE_STYLE_OPTIONS}

# ── Wire endpoint markers ─────────────────────────────────────────────────────
# Custom decorations a user can place at a wire's start/end point — distinct
# from the automatic junction/termination dots. "Arrow" supports block diagrams.
_WIRE_MARKER_OPTIONS: list[tuple[str, str]] = [
    ("None",       ""),
    ("Arrow",      "arrow"),
    ("Stealth",    "stealth"),
    ("Open arrow", "open"),
    ("Bar",        "bar"),
]
_LABEL_TO_MARKER = {label: kind for label, kind in _WIRE_MARKER_OPTIONS}
_MARKER_TO_LABEL = {kind: label for label, kind in _WIRE_MARKER_OPTIONS}

# Endpoint-label placement: UI label ↔ Wire.*_label_placement value. The two
# side options sit beside the wire (perpendicular), tucked at the endpoint: for a
# horizontal wire that reads as above/below; for a vertical wire as left/right.
_WIRE_LABEL_PLACEMENT_OPTIONS: list[tuple[str, str]] = [
    ("Off end",      ""),
    ("Above / left", "above"),
    ("Below / right", "below"),
]
_LABEL_TO_PLACEMENT = {label: val for label, val in _WIRE_LABEL_PLACEMENT_OPTIONS}
_PLACEMENT_TO_LABEL = {val: label for label, val in _WIRE_LABEL_PLACEMENT_OPTIONS}

# ── Fill / line colour ──────────────────────────────────────────────────────
# Presets are plain xcolor names or ``name!pct`` tints (pct% of the colour mixed
# with white), so the export needs no preamble. Anything else — a hand-authored
# value or a "Custom…" pick (stored as ``{rgb,255:red,R;green,G;blue,B}``) — is
# shown as an extra item carrying its raw TikZ value.
_FILL_OPTIONS: list[tuple[str, str]] = [
    ("None",          ""),
    ("White",         "white"),
    ("Light gray",    "gray!15"),
    ("Light yellow",  "yellow!20"),
    ("Light blue",    "cyan!15"),
    ("Light green",   "green!15"),
    ("Light red",     "red!15"),
    ("Light orange",  "orange!20"),
    ("Light violet",  "violet!15"),
    ("Gray",          "gray!50"),
    ("Yellow",        "yellow"),
    ("Orange",        "orange"),
    ("Red",           "red"),
    ("Green",         "green"),
    ("Blue",          "blue"),
    ("Cyan",          "cyan"),
    ("Violet",        "violet"),
    ("Black",         "black"),
]
_LABEL_TO_TIKZ_FILL = {label: tikz for label, tikz in _FILL_OPTIONS}
_TIKZ_FILL_TO_LABEL: dict[str, str] = {tikz: label for label, tikz in _FILL_OPTIONS}

_LINE_COLOR_OPTIONS: list[tuple[str, str]] = [
    ("Default", ""),
    ("Black",   "black"),
    ("Gray",    "gray"),
    ("Red",     "red"),
    ("Orange",  "orange"),
    ("Green",   "green"),
    ("Blue",    "blue"),
    ("Cyan",    "cyan"),
    ("Violet",  "violet"),
    ("Brown",   "brown"),
    ("White",   "white"),
]

_CUSTOM_COLOR_LABEL = "Custom…"


def _pick_color(initial, parent):  # noqa: ANN001, ANN202
    """Open the colour dialog; returns the chosen QColor, or None on cancel.
    A module-level hook so tests can stub the modal dialog."""
    from PySide6.QtWidgets import QColorDialog
    c = QColorDialog.getColor(initial, parent, "Choose colour")
    return c if c.isValid() else None


class _ColorCombo(QComboBox):
    """Preset colours (with swatches) + a trailing **Custom…** entry.

    The model value is the TikZ colour string (:meth:`value` / :meth:`set_value`).
    Choosing Custom… opens a colour picker; the pick becomes an extra item (shown
    as its raw TikZ value, like any unrepresentable loaded value) and emits
    :attr:`valueChanged`. Cancelling restores the previous choice."""

    valueChanged = Signal(str)

    _EXTRA = Qt.UserRole + 1     # item data: True on an extra (non-preset) item

    def __init__(self, options: list[tuple[str, str]]) -> None:
        super().__init__()
        from app.canvas.items import resolve_tikz_color
        self._resolve = resolve_tikz_color
        for label, tikz in options:
            self.addItem(self._swatch(tikz), label, tikz)
        self.addItem(_CUSTOM_COLOR_LABEL, None)
        self._prev = 0
        self.activated.connect(self._on_activated)

    def _swatch(self, tikz: str):  # noqa: ANN202
        from PySide6.QtGui import QIcon, QPixmap, QColor
        pm = QPixmap(12, 12)
        if tikz:
            pm.fill(self._resolve(tikz))
        else:
            pm.fill(QColor(0, 0, 0, 0))     # "None"/"Default": empty swatch
        return QIcon(pm)

    def _custom_index(self) -> int:
        return self.findText(_CUSTOM_COLOR_LABEL)

    def value(self) -> str:
        data = self.currentData()
        return data if isinstance(data, str) else ""

    def set_value(self, value: str) -> None:
        """Select *value* without emitting, inserting it as an extra item (just
        before Custom…) when no preset matches; stale extras are dropped."""
        self.blockSignals(True)
        for i in range(self.count() - 1, -1, -1):
            if self.itemData(i, self._EXTRA) is True:
                self.removeItem(i)
        idx = next(
            (i for i in range(self.count()) if self.itemData(i) == value), -1
        )
        if idx < 0:
            idx = self._custom_index()
            self.insertItem(idx, self._swatch(value), value, value)
            self.setItemData(idx, True, self._EXTRA)
        self.setCurrentIndex(idx)
        self._prev = idx
        self.blockSignals(False)

    def _on_activated(self, index: int) -> None:
        if index == self._custom_index():
            current = self.itemData(self._prev)
            initial = self._resolve(current) if isinstance(current, str) and current else None
            from PySide6.QtGui import QColor
            picked = _pick_color(initial or QColor(Qt.white), self)
            if picked is None:                     # cancelled: restore
                self.blockSignals(True)
                self.setCurrentIndex(self._prev)
                self.blockSignals(False)
                return
            from app.components.style import tikz_rgb_color
            self.set_value(tikz_rgb_color(picked.red(), picked.green(), picked.blue()))
        else:
            self._prev = index
        self.valueChanged.emit(self.value())


def _make_color_row(
    label: str, options: list[tuple[str, str]], on_change: Callable[[str], None]
) -> tuple[QHBoxLayout, _ColorCombo]:
    row = QHBoxLayout()
    row.setSpacing(6)
    row.addWidget(QLabel(label))
    combo = _ColorCombo(options)
    combo.valueChanged.connect(on_change)
    row.addWidget(combo, 1)
    return row, combo

_ROT_BTN_WIDTH = 52
_Z_ORDER_TOOLTIP = "Negative = behind circuit elements; 0 = default; positive = in front"
_DEBOUNCE_MS = 300

# Wire hop_mode ↔ tri-state checkbox: dash (partial) = default, empty = never,
# checked = always.
_HOP_STATE_TO_MODE = {
    Qt.PartiallyChecked: "",
    Qt.Unchecked: "never",
    Qt.Checked: "always",
}
_HOP_MODE_TO_STATE = {mode: state for state, mode in _HOP_STATE_TO_MODE.items()}


class _PreambleEdit(QPlainTextEdit):
    """Multi-line LaTeX editor that commits on focus-out.

    A subclass (not an instance ``focusOutEvent`` override) because PySide6
    dispatches Qt virtuals at the class level — an instance attribute would
    never be called. Emits ``committed`` once focus leaves so the document's
    free-form preamble is pushed as one undo step, not one per keystroke."""

    committed = Signal()

    def focusOutEvent(self, event) -> None:  # noqa: ANN001
        super().focusOutEvent(event)
        self.committed.emit()


class _HopModeCheckBox(QCheckBox):
    """Tri-state checkbox whose click cycles default → never → always.

    Maps `Wire.hop_mode`: partially-checked (dash) = "" (follow the global
    line-hops preference and z-order), unchecked = "never", checked = "always".
    The cycle order on click matches that listing (default → no hops → hops).
    """

    _ORDER = (Qt.PartiallyChecked, Qt.Unchecked, Qt.Checked)

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setTristate(True)

    def nextCheckState(self) -> None:  # noqa: N802
        try:
            i = self._ORDER.index(self.checkState())
        except ValueError:
            i = 0
        self.setCheckState(self._ORDER[(i + 1) % len(self._ORDER)])


# ---------------------------------------------------------------------------
# Small widget factories (shared across sections)
# ---------------------------------------------------------------------------

def _set_row_visible(row: QHBoxLayout, visible: bool) -> None:
    """Show/hide every widget of a ``label: [control]`` row (a layout has no hide)."""
    for i in range(row.count()):
        w = row.itemAt(i).widget()
        if w is not None:
            w.setVisible(visible)


def _make_section_label(text: str) -> QLabel:
    lbl = QLabel(text)
    # Tagged so PropertiesPanel.apply_theme can re-ink it on a light/dark swap
    # (a stylesheet pins the colour, so it would otherwise not follow the theme).
    lbl.setObjectName("sectionLabel")
    lbl.setStyleSheet(f"font-weight: bold; font-size: 11px; color: {theme.ICON};")
    return lbl


def _make_separator() -> QFrame:
    """A sunken horizontal rule used between panel sections."""
    sep = QFrame()
    sep.setFrameShape(QFrame.HLine)
    sep.setFrameShadow(QFrame.Sunken)
    return sep


def _reink_themed_labels(widget: QWidget) -> None:
    """Re-apply the themed colour to every tagged label under *widget* on a
    light/dark swap. A stylesheet pins each label's colour (so it won't follow the
    window palette), so the header / section / hint labels are restyled in place by
    object-name tag. Field-row labels carry no stylesheet and follow the palette."""
    for lbl in widget.findChildren(QLabel):
        name = lbl.objectName()
        if name == "headerLabel":
            lbl.setStyleSheet(f"font-weight: bold; font-size: 13px; color: {theme.TEXT};")
        elif name == "sectionLabel":
            lbl.setStyleSheet(f"font-weight: bold; font-size: 11px; color: {theme.ICON};")
        elif name == "hintLabel":
            lbl.setStyleSheet(f"color: {theme.ICON_MUTED}; font-size: 10px;")


def _make_rotation_row(
    owner: QWidget, on_rotate: Callable[[int], None]
) -> tuple[QGridLayout, dict[int, QPushButton]]:
    """Build the exclusive 45°-increment rotation buttons (0, 45, …, 315°).

    Eight angles are laid out as a **2×4 grid** (right angles on the top row, the
    diagonals on the bottom) so the row doesn't overflow the inspector width.
    Returns the grid layout and the ``{angle: button}`` map. *on_rotate* is invoked
    with the angle when a button is clicked. *owner* parents the QButtonGroup so it
    stays alive.
    """
    grid = QGridLayout()
    grid.setSpacing(4)
    buttons: dict[int, QPushButton] = {}
    group = QButtonGroup(owner)
    group.setExclusive(True)
    # Top row: the four right angles; bottom row: the four 45° diagonals.
    layout_order = [(0, 0, 0), (0, 1, 90), (0, 2, 180), (0, 3, 270),
                    (1, 0, 45), (1, 1, 135), (1, 2, 225), (1, 3, 315)]
    for r, c, angle in layout_order:
        btn = QPushButton(f"{angle}°")
        btn.setCheckable(True)
        btn.setFixedWidth(_ROT_BTN_WIDTH)
        group.addButton(btn)
        buttons[angle] = btn
        btn.clicked.connect(lambda checked, a=angle: on_rotate(a))
        grid.addWidget(btn, r, c)
    return grid, buttons


def _make_combo_row(
    label: str, items: list[str], on_change: Callable[[int], None]
) -> tuple[QHBoxLayout, QComboBox]:
    """Build a ``label: [combo]`` row populated with *items*."""
    row = QHBoxLayout()
    row.setSpacing(6)
    row.addWidget(QLabel(label))
    combo = QComboBox()
    for it in items:
        combo.addItem(it)
    combo.currentIndexChanged.connect(on_change)
    row.addWidget(combo, 1)
    return row, combo


def _make_line_edit_row(
    label: str, placeholder: str, on_change: Callable[[str], None] | None = None
) -> tuple[QHBoxLayout, QLineEdit]:
    """Build a ``label: [line edit]`` row.

    *on_change* (if given) is connected to ``textChanged`` for live updates;
    omit it when the caller wants to commit only on ``editingFinished``.
    """
    row = QHBoxLayout()
    row.setSpacing(6)
    row.addWidget(QLabel(label))
    field = MathLineEdit()
    field.setPlaceholderText(placeholder)
    if on_change is not None:
        field.textChanged.connect(on_change)
    row.addWidget(field, 1)
    return row, field


def _make_line_edit_combo_row(
    label: str, placeholder: str, items: list[str]
) -> tuple[QHBoxLayout, QLineEdit, QComboBox]:
    """Build a ``label: [line edit] [combo]`` row (text + selector side-by-side).

    The caller connects the field's ``editingFinished`` and the combo's
    ``currentIndexChanged`` itself. The field gets the larger stretch.
    """
    row = QHBoxLayout()
    row.setSpacing(6)
    row.addWidget(QLabel(label))
    field = MathLineEdit()
    field.setPlaceholderText(placeholder)
    row.addWidget(field, 2)
    combo = QComboBox()
    for it in items:
        combo.addItem(it)
    row.addWidget(combo, 1)
    return row, field, combo


def _make_double_spin_row(
    label: str, lo: float, hi: float, step: float, decimals: int,
    default: float, on_change: Callable[[float], None] | None = None,
) -> tuple[QHBoxLayout, QDoubleSpinBox]:
    """Build a ``label: [double spinbox]`` row."""
    row = QHBoxLayout()
    row.setSpacing(6)
    row.addWidget(QLabel(label))
    spin = QDoubleSpinBox()
    spin.setRange(lo, hi)
    spin.setSingleStep(step)
    spin.setDecimals(decimals)
    spin.setValue(default)
    if on_change is not None:
        spin.valueChanged.connect(on_change)
    row.addWidget(spin, 1)
    return row, spin


def _set_combo(combo: QComboBox, label: str) -> None:
    """Select *label* in *combo* without emitting signals (falls back to index 0)."""
    combo.blockSignals(True)
    combo.setCurrentIndex(max(0, combo.findText(label)))
    combo.blockSignals(False)


def _set_combo_value(
    combo: QComboBox, value: str, value_to_label: dict[str, str]
) -> None:
    """Select the item matching the model *value* without emitting signals.

    A value the combo's preset list cannot represent (e.g. a hand-authored
    ``fill=red!40`` in the .hv file) is **inserted as an extra item** showing the
    raw value, so a later section commit round-trips it instead of silently
    overwriting it with the index-0 preset. The extra item is removed again when
    the loaded value is representable. Commit paths must map an unknown display
    text back to itself (``mapping.get(text, text)``).
    """
    combo.blockSignals(True)
    # Drop any stale extra item from a previous unrepresentable value.
    for i in range(combo.count() - 1, -1, -1):
        if combo.itemData(i, Qt.UserRole) is True:
            combo.removeItem(i)
    label = value_to_label.get(value)
    if label is None:
        combo.addItem(value)
        idx = combo.count() - 1
        combo.setItemData(idx, True, Qt.UserRole)   # marks the extra item
        combo.setCurrentIndex(idx)
    else:
        combo.setCurrentIndex(max(0, combo.findText(label)))
    combo.blockSignals(False)


# ---------------------------------------------------------------------------
# Shared font-controls widget
# ---------------------------------------------------------------------------

_FF_LABELS = ["", "serif", "sans", "mono"]
_FF_DISPLAY = ["Default", "Serif", "Sans-serif", "Monospace"]
_FF_MAP = {label: i for i, label in enumerate(_FF_LABELS)}


class _FontControls(QWidget):
    """Reusable font-control group: size spinbox, bold/italic checkboxes, family combo.

    Emits ``size_committed(float)`` after a debounce when the size spinbox
    changes, and ``style_committed(bool, bool, str)`` immediately when bold,
    italic, or family changes.  Call :meth:`load` to populate without signals.
    """

    size_committed = Signal(float)
    style_committed = Signal(bool, bool, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        fs_row = QHBoxLayout()
        fs_row.setSpacing(6)
        fs_row.addWidget(QLabel("Size (pt)"))
        self._size_spin = QSpinBox()
        self._size_spin.setRange(4, 72)
        self._size_spin.setValue(12)
        self._size_spin.valueChanged.connect(self._on_size_changed)
        fs_row.addWidget(self._size_spin)
        fs_row.addStretch(1)
        layout.addLayout(fs_row)

        bi_row = QHBoxLayout()
        bi_row.setSpacing(6)
        self._bold_cb = QCheckBox("Bold")
        self._italic_cb = QCheckBox("Italic")
        self._bold_cb.stateChanged.connect(self._emit_style)
        self._italic_cb.stateChanged.connect(self._emit_style)
        bi_row.addWidget(self._bold_cb)
        bi_row.addWidget(self._italic_cb)
        bi_row.addStretch(1)
        layout.addLayout(bi_row)

        ff_row = QHBoxLayout()
        ff_row.setSpacing(6)
        ff_row.addWidget(QLabel("Family"))
        self._family_combo = QComboBox()
        for lbl in _FF_DISPLAY:
            self._family_combo.addItem(lbl)
        self._family_combo.currentIndexChanged.connect(self._emit_style)
        ff_row.addWidget(self._family_combo, 1)
        layout.addLayout(ff_row)

        self._size_timer = QTimer(self)
        self._size_timer.setSingleShot(True)
        self._size_timer.setInterval(_DEBOUNCE_MS)
        self._size_timer.timeout.connect(self._emit_size)

    def load(self, font_size: float, bold: bool, italic: bool, family: str) -> None:
        """Populate controls from model values without emitting signals."""
        self._size_spin.blockSignals(True)
        self._size_spin.setValue(int(round(font_size)))
        self._size_spin.blockSignals(False)

        for cb, val in ((self._bold_cb, bold), (self._italic_cb, italic)):
            cb.blockSignals(True)
            cb.setChecked(val)
            cb.blockSignals(False)

        self._family_combo.blockSignals(True)
        self._family_combo.setCurrentIndex(_FF_MAP.get(family, 0))
        self._family_combo.blockSignals(False)

    def _on_size_changed(self) -> None:
        self._size_timer.start()

    def flush_pending(self) -> None:
        """Commit a debounced size edit that is still pending, if any."""
        if self._size_timer.isActive():
            self._size_timer.stop()
            self._emit_size()

    def _emit_size(self) -> None:
        self.size_committed.emit(float(self._size_spin.value()))

    def _emit_style(self) -> None:
        self.style_committed.emit(
            self._bold_cb.isChecked(),
            self._italic_cb.isChecked(),
            _FF_LABELS[self._family_combo.currentIndex()],
        )


# ---------------------------------------------------------------------------
# Bipole label helpers
# ---------------------------------------------------------------------------

def _is_t_slot(segment: str) -> bool:
    """True when a top-level option *segment* is the bipole ``t=…`` slot."""
    key, eq, _val = segment.partition("=")
    return bool(eq) and key.strip() == "t"


def _extract_bipole_label(options: str) -> str:
    """Return the value of the t= slot in a bipole options string.

    Splits at the **top level** (``split_top_level``) so a label containing a
    comma inside math/braces — e.g. ``t=$f(a,b)$`` — is returned whole rather
    than truncated at the comma.
    """
    for seg in split_top_level(options):
        if _is_t_slot(seg):
            return seg.partition("=")[2].strip()
    return ""


def _strip_bipole_label(options: str) -> str:
    """*options* with the ``t=`` slot removed (top-level comma aware)."""
    rest = [s.strip() for s in split_top_level(options)
            if s.strip() and not _is_t_slot(s)]
    return ", ".join(rest)


def _replace_bipole_label(options: str, label: str) -> str:
    """Replace (or insert) the t= slot in options, returning the new string."""
    stripped = _strip_bipole_label(options)
    if label:
        return f"t={label}" + (f", {stripped}" if stripped else "")
    return stripped


# ---------------------------------------------------------------------------
# Inspector section base
# ---------------------------------------------------------------------------

class InspectorSection(QWidget):
    """Self-contained editor for one capability of a component.

    Subclasses set :attr:`title`, build widgets into ``self.body`` in
    :meth:`_build`, implement :meth:`applies_to` and :meth:`_load`, and wire
    their own controls to scene-write callbacks.  The base owns the binding
    lifecycle: :meth:`bind` populates + shows, :meth:`unbind` hides.

    The leading separator is part of the section (so show/hide toggles it with
    the section) but the owning panel hides it on the first visible section via
    :meth:`set_top_separator_visible` to avoid a double rule under the header.
    """

    title: str | None = None

    # Whether this section is safe to bind across a **mixed-kind** multi-selection
    # (e.g. a resistor + a capacitor). True only for sections that edit a uniform,
    # kind-independent capability field (font, fill/border, stroke, rotation,
    # layer). Sections that edit kind-specific free-text (options, t= label, text
    # content) or kind-structural state (variants, param count) stay False — they
    # bind only when the whole selection shares one kind. See
    # ``PropertiesPanel.show_components``.
    multi_kind_safe: bool = False

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scene: SchematicScene | None = None
        # Bound component id(s). Single-select binds one; multi-select (all of the
        # same kind) binds several and an edit applies to all (see _apply). Reads
        # (_load / _target) use the first as the representative.
        self._comp_ids: list[str] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)
        self._top_sep = _make_separator()
        outer.addWidget(self._top_sep)
        self._title_label = _make_section_label(self.title) if self.title else None
        if self._title_label is not None:
            outer.addWidget(self._title_label)
        self.body = QVBoxLayout()
        self.body.setSpacing(6)
        outer.addLayout(self.body)

        self._build()
        self.hide()

    # --- subclass contract ----------------------------------------------
    def _build(self) -> None:
        """Construct the section's widgets into ``self.body``."""
        raise NotImplementedError

    def applies_to(self, comp: Component) -> bool:
        raise NotImplementedError

    def _load(self, comp: Component) -> None:
        """Populate widgets from *comp* (signals already safe to block)."""
        raise NotImplementedError

    # --- lifecycle ------------------------------------------------------
    def bind(self, comp: Component, scene: SchematicScene) -> None:
        self._scene = scene
        self._comp_ids = [comp.id]
        self._load(comp)
        self.show()

    def bind_multi(self, comps: list[Component], scene: SchematicScene) -> None:
        """Bind several components (all the same kind); edits apply to all of them.

        Widgets load from the first as the representative — values may differ
        across the selection, but editing a field writes it to every component.
        """
        self._scene = scene
        self._comp_ids = [c.id for c in comps]
        self._load(comps[0])
        self.show()

    def unbind(self) -> None:
        # Commit any debounced edit still pending FIRST: clearing _comp_ids
        # before the timer fired would silently drop the user's last keystrokes
        # (and a save could then serialise stale state).
        self.flush_pending_edits()
        self._comp_ids = []
        self.hide()

    def flush_pending_edits(self) -> None:
        """Commit a debounced edit whose timer is still pending, if any.

        The convention across sections is a single-shot ``self._timer`` whose
        timeout calls ``self._commit``; flush by stopping the timer and
        committing immediately. Sections with extra debounced controls (e.g.
        :class:`FontSection`) extend this.
        """
        timer = getattr(self, "_timer", None)
        if timer is not None and timer.isActive():
            timer.stop()
            commit = getattr(self, "_commit", None)
            if callable(commit):
                commit()

    def set_top_separator_visible(self, visible: bool) -> None:
        self._top_sep.setVisible(visible)

    # --- helper for write callbacks -------------------------------------
    def _target(self) -> tuple[SchematicScene, str] | None:
        """Scene + the representative (first) component id, for reads."""
        if self._scene is not None and self._comp_ids:
            return self._scene, self._comp_ids[0]
        return None

    def _apply(self, label: str, fn) -> None:  # noqa: ANN001
        """Apply ``fn(scene, comp_id)`` to every bound component as one undo step.

        Wraps the edits in ``scene.batch`` so a multi-select change is a single
        MacroCommand; for a single-select it is just that one command.
        """
        if self._scene is None or not self._comp_ids:
            return
        with self._scene.batch(label):
            for cid in self._comp_ids:
                fn(self._scene, cid)


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------

class OptionsSection(InspectorSection):
    """Edit path slots individually and keep the remaining raw CircuiTikZ options."""

    title = "CircuiTikZ options"

    def _build(self) -> None:
        self._family = None
        self._changed = set()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_DEBOUNCE_MS)
        self._timer.timeout.connect(self._commit)

        self._slots = QWidget()
        layout = QFormLayout(self._slots)
        layout.setContentsMargins(0, 0, 0, 0)
        self._fields = {}
        self._details = {}
        self._stacked = {}
        self._modifiers = {}
        self._slot_styles = {}
        self._slot_style_changes = set()
        self._notes = {}
        for key, title in passives.SLOTS.items():
            field = MathLineEdit()
            field.setAccessibleName(title)
            field.textChanged.connect(lambda _, k=key: self._modified(k))
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 6, 0)
            field.setMinimumWidth(40)
            row.addWidget(field, 1)
            button = QToolButton()
            button.setMinimumSize(28, 26)
            button.setText("…")
            button.setCheckable(True)
            button.setToolTip(f"{title} placement and style")
            row.addWidget(button)
            layout.addRow(title, row)
            self._fields[key] = field
            details = QWidget()
            self._details[key] = details
            details.hide()
            button.toggled.connect(details.setVisible)
            layout.addRow(details)
            self._build_details(key, details)
        self._twoport = MathLineEdit()
        self._twoport.setPlaceholderText("$z^{-1}$")
        self._twoport.textChanged.connect(lambda _: self._modified("t"))
        layout.insertRow(0, "Text (t=)", self._twoport)
        self._fields["a"].editingFinished.connect(self._finish_annotation)
        self.body.addWidget(self._slots)

        self._field = MathLineEdit()
        self._field.setPlaceholderText("e.g. l=$R_1$, v=$V_s$")
        self._field.textChanged.connect(lambda _: self._modified("other"))
        self.body.addWidget(self._field)

        self._hint = QLabel()
        self._hint.setObjectName("hintLabel")
        self._hint.setStyleSheet(f"color: {theme.ICON_MUTED}; font-size: 10px;")
        self._hint.setWordWrap(True)
        self.body.addWidget(self._hint)

    def _build_details(self, key: str, details: QWidget) -> None:
        form = QFormLayout(details)
        form.setContentsMargins(0, 0, 0, 0)
        controls = self._modifiers[key] = {}
        style_fields = self._slot_styles[key] = {}
        color = _ColorCombo(_LINE_COLOR_OPTIONS)
        color.valueChanged.connect(lambda _, k=key: self._style_changed(k))
        form.addRow("Color", color)
        style_fields["text"] = color
        for name, label in (("font", "Font"), ("extra", "Style")):
            field = MathLineEdit()
            field.setPlaceholderText(r"\small" if name == "font" else "e.g. italic, draw")
            field.textEdited.connect(lambda _, k=key: self._style_changed(k))
            form.addRow(label, field)
            style_fields[name] = field
        if key == "v":
            for name in ("plus", "minus", "font"):
                field = MathLineEdit()
                field.textChanged.connect(lambda _, k=key: self._modified(k))
                form.addRow("Sign " + name, field)
                style_fields["voltage/american " + name] = field
        from app.components.controls import ANNOTATION_TARGETS
        anchor = QComboBox()
        anchor.addItems(ANNOTATION_TARGETS[key])
        note = MathLineEdit()
        note.setPlaceholderText("Optional")
        anchor.activated.connect(lambda _, k=key: self._modified(k))
        note.textChanged.connect(lambda _, k=key: self._modified(k))
        form.addRow("Attach to", anchor)
        form.addRow("Extra text", note)
        self._notes[key] = anchor, note
        choices = {"Side": ("Default", "Above", "Below")}
        if key in "vif":
            choices["Direction"] = ("Default", "Forward", "Reverse")
            choices["Show"] = ("Both", "Text only", "Symbol only")
        if key in "if":
            choices["Lead"] = ("Default", "Entry", "Exit")
        if key in "la":
            second = MathLineEdit()
            second.textChanged.connect(lambda _: self._modified(key))
            form.addRow("Second line", second)
            self._stacked[key] = second
            choices["Align"] = ("Default", "Left", "Center", "Right")
        for name, values in choices.items():
            combo = QComboBox()
            combo.addItems(values)
            combo.activated.connect(lambda _, k=key: self._modified(k))
            form.addRow(name, combo)
            controls[name] = combo

    def _style_changed(self, key):
        self._slot_style_changes.add(key)
        self._modified(key)

    def _load_details(self, key: str, raw: str, options: dict[str, str]) -> None:
        from app.components.controls import SLOT_STYLES, slot_style

        fields = self._slot_styles[key]
        style = slot_style(options, key)
        fields["text"].set_value(style.get("text", style.get("color", "")))
        self._load_field(fields["font"], style.get("font", ""))
        self._load_field(fields["extra"], replace_options(
            options.get(SLOT_STYLES[key], "").removeprefix("{").removesuffix("}"),
            {"text": None, "color": None, "font": None}))
        for name, field in fields.items():
            if name.startswith("voltage/"):
                self._load_field(field, options.get(name, ""))
        anchor, note = self._notes[key]
        anchor.setCurrentIndex(max(0, anchor.findText(options.get("hv anchor " + key, ""))))
        self._load_field(note, options.get("hv note " + key, ""))
        controls = self._modifiers[key]
        controls["Side"].setCurrentIndex(1 if "^" in raw else 2 if "_" in raw else 0)
        if key in "vif":
            controls["Direction"].setCurrentIndex(1 if ">" in raw else 2 if "<" in raw else 0)
            controls["Show"].setCurrentIndex(1 if f"no {key} symbols" in options
                                             else 2 if options.get(key + " label") == "{}" else 0)
        if key in "if":
            lead = 0 if len(raw) < 3 else 1 if raw[1] in "<>" else 2
            controls["Lead"].setCurrentIndex(lead)
        if key in "la":
            align = options.get(key + "2 halign", "")
            controls["Align"].setCurrentIndex({"l": 1, "c": 2, "r": 3}.get(align, 0))

    def _slot_edit(self, key: str, value: str, other: dict) -> tuple[str, str]:
        fields = self._slot_styles[key]
        if key in self._slot_style_changes:
            style = replace_options(fields["extra"].text(), {
                "text": fields["text"].value() or None,
                "font": fields["font"].text().strip() or None,
            })
            other[controls.SLOT_STYLES[key]] = "{" + style + "}" if style else None
            self._slot_style_changes.discard(key)
        for name, field in fields.items():
            if name.startswith("voltage/"):
                other[name] = field.text().strip() or None
        anchor, note = self._notes[key]
        other["hv note " + key] = note.text().strip() or None
        other["hv anchor " + key] = anchor.currentText() if note.text().strip() else None
        controls_for_slot = self._modifiers[key]
        side = ("", "^", "_")[controls_for_slot["Side"].currentIndex()]
        direction = ""
        if key in "vif":
            direction = ("", ">", "<")[controls_for_slot["Direction"].currentIndex()]
            show = controls_for_slot["Show"].currentIndex()
            other[f"no {key} symbols"] = "" if show == 1 and value else None
            other[key + " label"] = "{}" if show == 2 else None
            if show == 2 and not value:
                value = r"{\,}"
        if note.text().strip() and not value:
            value = r"{\,}"
        if key in "if" and (lead := controls_for_slot["Lead"].currentIndex()):
            side = side or "^"
            direction = direction or ">"
            if lead == 1:
                side, direction = direction, side
        if key in "la":
            second = self._stacked[key].text().strip()
            align = controls_for_slot["Align"].currentIndex()
            other[key + "2 halign"] = "lcr"[align - 1] if second and align else None
            if second:
                key += "2"
                value = "{" + value + " and " + second + "}"
            elif key == "a" and self._family:
                value = passives.annotation(self._family, value)
        return key + side + direction, value

    def _modified(self, key: str) -> None:
        self._changed.add(key)
        self._timer.start()

    def applies_to(self, comp: Component) -> bool:
        return not isinstance(comp, DrawingComponent) and REGISTRY[comp.kind].mode != "block"

    def _load(self, comp: Component) -> None:
        self._family = passives.annotation_family(comp.kind)
        self._has_slots = not is_node_style(comp.kind) and bool(REGISTRY[comp.kind].label_slots)
        self._slots.setVisible(self._has_slots)
        self._slots.layout().setRowVisible(self._twoport, comp.kind == "twoport")
        options = comp.options
        if self._has_slots:
            slots, options = passives.split_options(options)
            if comp.kind == "twoport":
                self._load_field(self._twoport, _extract_bipole_label(options))
                options = _strip_bipole_label(options)
            values = option_values(options)
            for key, field in self._fields.items():
                raw, value = slots.get(key, (key, ""))
                if key in "la":
                    lines = stacked_lines(value) if raw.startswith(key + "2") else None
                    if lines:
                        value = lines[0]
                    self._load_field(self._stacked[key], lines[1] if lines else "")
                self._load_field(field, value)
                self._load_details(key, raw, values)
            self._fields["a"].setPlaceholderText({"R": "100 or 10k", "C": "68p", "L": "2m", "V": "6 or 12m", "A": "6 or 12m"}.get(self._family, ""))
        self._load_field(self._field, options)
        node_style = is_node_style(comp.kind)
        self._title_label.setText("Node options" if node_style else self.title)
        slots = [] if node_style or self._has_slots else REGISTRY[comp.kind].label_slots
        self._hint.setText("Slots: " + ", ".join(slots) if slots else "")
        self._hint.setVisible(bool(self._hint.text()))

    @staticmethod
    def _load_field(field: QLineEdit, value: str) -> None:
        if not field.hasFocus():
            with QSignalBlocker(field):
                field.setText(value)

    def _finish_annotation(self) -> None:
        if self._family and self._comp_ids and not self._stacked["a"].text():
            field = self._fields["a"]
            with QSignalBlocker(field):
                field.setText(passives.annotation(self._family, field.text().strip()))
            self.flush_pending_edits()

    def _commit(self) -> None:
        self._timer.stop()
        changed, self._changed = self._changed, set()
        if not self._has_slots:
            text = self._field.text().strip()
            self._apply("Options", lambda s, cid: s.edit_component_options(cid, text))
            return
        other = {}
        slots = {key: self._slot_edit(key, field.text().strip(), other)
                 for key, field in self._fields.items() if key in changed}

        def apply(scene, cid):
            comp = scene._component_by_id(cid)
            if comp is None:
                return
            current, extra = passives.split_options(comp.options)
            if "other" in changed:
                more, extra = passives.split_options(self._field.text().strip())
                current.update(more)
            current.update(slots)
            options = passives.join_options(current, replace_options(extra, other))
            if comp.kind == "twoport":
                if "t" in changed:
                    options = _replace_bipole_label(options, self._twoport.text().strip())
                elif "other" in changed and not _extract_bipole_label(options):
                    options = _replace_bipole_label(options, _extract_bipole_label(comp.options))
            if "other" in changed:
                options = passives.expand_annotation(comp.kind, options)
            if options != comp.options:
                scene.edit_component_options(cid, options)

        self._apply("Options", apply)


class BlockParametersSection(InspectorSection):
    title = "Subcircuit"

    def _build(self):
        self._button = QPushButton("Edit parameters…")
        self._button.clicked.connect(self._edit)
        self.body.addWidget(self._button)

    def applies_to(self, comp):
        return REGISTRY[comp.kind].mode == "block"

    def _load(self, comp):
        self._button.setEnabled(bool(REGISTRY[comp.kind].extra_options) and len(self._comp_ids) == 1)

    def _edit(self):
        from app.ui.block_dialog import edit_parameters

        if target := self._target():
            scene, cid = target
            edit_parameters(self, scene, scene._component_by_id(cid))


class NativeSymbolSection(InspectorSection):
    """Capture the native configuration of a placed symbol, including its new pins."""

    def _build(self) -> None:
        self._configure = QPushButton("Configure symbol…")
        self._configure.clicked.connect(self._open)
        self.body.addWidget(self._configure)
        self._reset = QPushButton("Reset symbol configuration")
        self._reset.clicked.connect(self._clear)
        self.body.addWidget(self._reset)

    def applies_to(self, comp: Component) -> bool:
        return not isinstance(comp, DrawingComponent) and bool(native.controls(comp.kind))

    def _load(self, comp: Component) -> None:
        self._reset.setVisible(comp.native is not None)
        self._configure.setEnabled(len(self._comp_ids) == 1)

    def _open(self) -> None:
        from app.ui.custom_component_dialog import CustomComponentDialog
        from PySide6.QtWidgets import QDialog

        if target := self._target():
            scene, cid = target
            comp = scene._component_by_id(cid)
            dialog = CustomComponentDialog(instance=comp, editing=comp.native,
                                           dark=theme.is_dark(), parent=self)
            if dialog.exec() == QDialog.Accepted:
                scene.configure_symbol(cid, dialog.result_spec())

    def _clear(self) -> None:
        self._apply("Reset symbol", lambda scene, cid: scene.configure_symbol(cid, None))


class PathOptionsSection(InspectorSection):
    """Local path settings. The options string remains the source of truth."""

    title = "Path settings"

    def _build(self) -> None:
        self._rows = {}
        self._poles = []
        for name in ("Start pole", "End pole"):
            row, combo = _make_combo_row(name, list(controls.POLES), self._edit_poles)
            self.body.addLayout(row)
            self._poles.append(combo)
        self._dot_row, self._dot = _make_combo_row(
            "Polarity dot", list(controls.DOTS), lambda index: self._edit(
                "hv winding dot", controls.DOTS[index] if index else None))
        self.body.addLayout(self._dot_row)
        self._mutual_row, self._mutual = _make_line_edit_row("Mutual inductance", "e.g. $M$")
        self._mutual.editingFinished.connect(lambda: self._edit("hv mutual", self._mutual.text().strip() or None))
        self.body.addLayout(self._mutual_row)
        self._core_row, self._core = _make_combo_row(
            "Choke core", ["One line", "Two lines"], lambda index: self._edit(
                "twolineschoke", "" if index else None))
        self.body.addLayout(self._core_row)
        self._count_row, self._count = _make_line_edit_row("Conductors", "Default")
        self._count.setValidator(QRegularExpressionValidator(QRegularExpression("[1-9][0-9]*")))
        self._count.editingFinished.connect(self._edit_count)
        self.body.addLayout(self._count_row)
        settings = dict(controls.LABEL_CONTROLS)
        for kind in sorted(controls.CAPACITORS | controls.INDUCTORS):
            for style in ("american", "cute"):
                settings.update(controls.body_controls(kind, style))
        settings["bipoles/multiwire/spacing"] = ("Spacing", (0.05, 0, 1, ""))
        for key, (name, spec) in settings.items():
            if isinstance(spec[0], str):
                row, field = _make_combo_row(
                    name, ["Default", *spec],
                    lambda index, k=key, choices=spec: self._edit(k, choices[index - 1] if index else None),
                )
            else:
                default, minimum, maximum, unit = spec
                row, field = _make_double_spin_row(name, minimum, maximum, 0.05, 3, default)
                field.setKeyboardTracking(False)
                if key in ("inductors/coils", "current arrow scale"):
                    field.setDecimals(0)
                    field.setSingleStep(1)
                field.setSuffix(unit)
                field.valueChanged.connect(
                    lambda value, k=key, u=unit: self._edit(k, f"{value:g}{u}")
                )
            self.body.addLayout(row)
            self._rows[key] = row, field, spec

    def applies_to(self, comp: Component) -> bool:
        return not isinstance(comp, DrawingComponent) and REGISTRY[comp.kind].mode != "block" and not is_node_style(comp.kind)

    def _load(self, comp: Component) -> None:
        values = option_values(comp.options)
        for combo, pole in zip(self._poles, controls.poles(comp.options)):
            _set_combo(combo, pole)
        winding = comp.kind in controls.INDUCTORS
        _set_row_visible(self._dot_row, comp.kind in ("L", "sL"))
        _set_row_visible(self._mutual_row, winding)
        _set_combo(self._dot, controls.winding_dot(comp) or "none")
        self._mutual.setText(values.get("hv mutual", ""))
        _set_row_visible(self._core_row, comp.kind == "cute choke" and not comp.native)
        with QSignalBlocker(self._core):
            self._core.setCurrentIndex(int("twolineschoke" in values))
        multi = comp.kind in controls.MULTIWIRES
        _set_row_visible(self._count_row, multi)
        if multi:
            self._count.setText(values.get(comp.kind, ""))
        active = controls.label_controls(comp.options)
        if comp.kind != "open":
            active.pop("open voltage position", None)
        style = comp.document_style.get("inductors", "american")
        if not comp.native:
            active.update(controls.body_controls(comp.kind, style))
        for key, (row, field, spec) in self._rows.items():
            _set_row_visible(row, key in active or (multi and key == "bipoles/multiwire/spacing"))
            with QSignalBlocker(field):
                if isinstance(field, QComboBox):
                    field.setCurrentIndex(max(0, field.findText(values.get(key, ""))))
                else:
                    if key in active:
                        spec = active[key][1]
                        field.setRange(spec[1], spec[2])
                    field.setValue(controls.numeric(values, key, spec[0]))

    def _edit_poles(self, _index: int) -> None:
        start, end = (combo.currentText() for combo in self._poles)
        self._edit("bipole nodes", None if start == end == "none" else f"{{{start}}}{{{end}}}")

    def _edit_count(self) -> None:
        if target := self._target():
            scene, cid = target
            self._edit(scene._component_by_id(cid).kind, self._count.text() or None)

    def _edit(self, key: str, value: str | None) -> None:
        def apply(scene, cid):
            comp = scene._component_by_id(cid)
            if comp is not None:
                options = replace_options(comp.options, {key: value})
                if options != comp.options:
                    scene.edit_component_options(cid, options)

        self._apply(self.title, apply)


class LabelTextSection(InspectorSection):
    def _build_placement(self) -> None:
        self._placement = {}
        for field, label in (("label_anchor", "Anchor"), ("label_position", "Position")):
            directions = list(LABEL_DIRECTIONS)
            if field == "label_anchor":
                directions.insert(0, "auto")

            def change(index, choices=directions, name=field, undo_label=label):
                if index >= 0:
                    self._apply(undo_label, lambda scene, cid:
                                scene.edit_label_placement(cid, name, choices[index]))

            row, combo = _make_combo_row(label, [direction.title() for direction in directions], change)
            self._placement[field] = row, combo
            self.body.addLayout(row)
        self._gap_row, self._gap = _make_double_spin_row(
            "Gap", 0, 100, 0.05, 2, DEFAULT_LABEL_GAP,
            lambda v: self._apply("Label gap", lambda s, cid: s.edit_label_setting(cid, "label_gap", v)),
        )
        self._gap.setSuffix(" cm")
        self.body.addLayout(self._gap_row)

    def _load_placement(self, comp: Component) -> None:
        enabled = comp.kind in POSITIONABLE_LABEL_KINDS
        for field, (row, combo) in self._placement.items():
            _set_row_visible(row, enabled)
            if enabled:
                with QSignalBlocker(combo):
                    combo.setCurrentText(getattr(comp, field).title())
        _set_row_visible(self._gap_row, enabled)
        with QSignalBlocker(self._gap):
            self._gap.setValue(comp.label_gap)


class LabelColorSection(InspectorSection):
    def applies_to(self, comp: Component) -> bool:
        return True

    def _build(self) -> None:
        row, self._color = _make_color_row(
            "Label color", _LINE_COLOR_OPTIONS,
            lambda value: self._apply("Label color", lambda s, cid: s.edit_label_setting(cid, "label_color", value)),
        )
        self.body.addLayout(row)

    def _load(self, comp: Component) -> None:
        self._color.set_value(comp.label_color)


class RectangleTextSection(InspectorSection):
    title = "Text inside rectangle"

    def _build(self) -> None:
        self._field = MathTextEdit()
        self._field.setPlaceholderText("Text inside the box")
        self._field.setFixedHeight(65)
        self.body.addWidget(self._field)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_DEBOUNCE_MS)
        self._timer.timeout.connect(self._commit)
        self._field.textChanged.connect(self._timer.start)
        row, self._color = _make_color_row(
            "Text color", _LINE_COLOR_OPTIONS, lambda value: self._edit("rect_text_color", value),
        )
        self.body.addLayout(row)

        self._combos = {}
        for field, label, choices in (
            ("rect_text_anchor", "Anchor", tuple(LABEL_DIRECTIONS)),
            ("rect_text_align", "Align", ("left", "center", "right")),
        ):
            row, combo = _make_combo_row(
                label, [choice.title() for choice in choices],
                lambda i, name=field, values=choices: self._edit(name, values[i]) if i >= 0 else None,
            )
            self.body.addLayout(row)
            self._combos[field] = combo

    def applies_to(self, comp: Component) -> bool:
        return isinstance(comp, RectComponent)

    def _load(self, comp: RectComponent) -> None:
        if not self._field.hasFocus():
            with QSignalBlocker(self._field):
                self._field.setPlainText(comp.rect_text)
        self._color.set_value(comp.rect_text_color)
        for field, combo in self._combos.items():
            _set_combo(combo, getattr(comp, field).title())

    def _commit(self) -> None:
        self._edit("rect_text", self._field.toPlainText().strip())

    def _edit(self, name: str, value: str) -> None:
        self._apply(self.title, lambda s, cid: s.edit_label_setting(cid, name, value))


class NodeTextSection(LabelTextSection):
    """Node text — the ``{…}`` slot of a node-style component (e.g. a transistor's
    ``$Q_1$`` or a power rail's ``$V_{cc}$``). Distinct from the node[…] options
    bracket (OptionsSection)."""

    title = "Node text"

    def _build(self) -> None:
        self._field = MathLineEdit()
        self._field.setPlaceholderText("e.g. $Q_1$")
        self._field.textChanged.connect(lambda _t: self._timer.start())
        self.body.addWidget(self._field)
        self._build_placement()

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_DEBOUNCE_MS)
        self._timer.timeout.connect(self._commit)

    def applies_to(self, comp: Component) -> bool:
        # Arcs share the node text editor for their separate centre label.
        return isinstance(comp, ArcComponent) or (
            not isinstance(comp, DrawingComponent) and is_node_style(comp.kind)
        )

    def _load(self, comp: Component) -> None:
        self._load_placement(comp)
        self._title_label.setText("Label" if isinstance(comp, ArcComponent) else self.title)
        # Same focus guard as OptionsSection: don't clobber in-progress typing.
        if not self._field.hasFocus():
            self._field.blockSignals(True)
            self._field.setText(comp.node_text)
            self._field.blockSignals(False)

    def _commit(self) -> None:
        text = self._field.text().strip()
        self._apply("Node Text", lambda s, cid: s.edit_component_node_text(cid, text))


class NodePlacementSection(InspectorSection):
    """Placement for a **single-terminal** node — which side of its coordinate the
    symbol sits on (a TikZ placement key emitted in the ``node[…]`` bracket). This is
    how an inversion bubble (``ocirc``/``notcirc``) is made tangent to a gate's input/
    output: the user picks ``Left``/``Right``/``Above``/``Below`` (or ``Center``), it is
    not inferred from gate context."""

    title = "Placement"

    # Display label → stored node_side value.
    _LABELS = ["Center", "Left", "Right", "Above", "Below"]
    _VALUES = ["", "left", "right", "above", "below"]

    def _build(self) -> None:
        row, self._combo = _make_combo_row("Side", self._LABELS, self._on_change)
        self.body.addLayout(row)

    def applies_to(self, comp: Component) -> bool:
        # Single-terminal node kinds only (grounds, supplies, terminal dots, bubbles).
        return (not isinstance(comp, DrawingComponent)
                and is_single_terminal_node(comp.kind))

    def _load(self, comp: Component) -> None:
        side = getattr(comp, "node_side", "")
        idx = self._VALUES.index(side) if side in self._VALUES else 0
        self._combo.blockSignals(True)
        self._combo.setCurrentIndex(idx)
        self._combo.blockSignals(False)

    def _on_change(self, idx: int) -> None:
        side = self._VALUES[idx] if 0 <= idx < len(self._VALUES) else ""
        self._apply("Placement", lambda s, cid: s.edit_component_node_side(cid, side))


class NodeSizeSection(InspectorSection):
    """Body **Height**/**Width** for a manual-library logic gate sized via the CircuiTikZ
    ``\\ctikzset{tripoles/<kw>/height=…, …/width=…}`` keys (the recommended way — it
    redraws the symbol at native stroke width instead of stretching it). The fields show
    the CircuiTikZ key values (default × the resize factors); editing them, like dragging
    a corner handle, writes the ``(wf, hf)`` factors back through ResizeNodeCommand. Only
    shown for gates that support the keys (american/european and/or/nand/nor/xnor; not the
    fixed not/buffer or the ieeestd family)."""

    title = "Size"

    def _build(self) -> None:
        h_row, self._height = _make_double_spin_row(
            "Height", 0.1, 20.0, 0.1, 2, 0.8, lambda _v: self._timer.start())
        w_row, self._width = _make_double_spin_row(
            "Width", 0.1, 20.0, 0.1, 2, 1.1, lambda _v: self._timer.start())
        self.body.addLayout(h_row)
        self.body.addLayout(w_row)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_DEBOUNCE_MS)
        self._timer.timeout.connect(self._commit)

    def _defaults(self, comp: Component) -> dict | None:
        from app.components import library
        return library.gate_size_keys(comp.kind)

    def applies_to(self, comp: Component) -> bool:
        return self._defaults(comp) is not None

    def _load(self, comp: Component) -> None:
        from app.schematic.model import node_resize_factors
        keys = self._defaults(comp) or {"height": 1.0, "width": 1.0}
        nf = node_resize_factors(comp) or (1.0, 1.0)
        for spin, val in ((self._height, keys["height"] * nf[1]),
                          (self._width, keys["width"] * nf[0])):
            if not spin.hasFocus():
                spin.blockSignals(True)
                spin.setValue(val)
                spin.blockSignals(False)

    def _commit(self) -> None:
        target = self._target()
        if target is None:
            return
        scene, cid = target
        comp = scene._component_by_id(cid)
        keys = self._defaults(comp) if comp is not None else None
        if keys is None:
            return
        wf = self._width.value() / keys["width"]
        hf = self._height.value() / keys["height"]
        self._apply("Size", lambda s, c: s.set_node_resize_factors(c, wf, hf))


class PathLengthSection(InspectorSection):
    """**Length** (GU) of a length-resizable two-terminal path symbol (R, C, L, diode,
    source, …). Shows the current length along the component axis (``span_override`` or
    the natural span); editing it, like dragging an end handle, lengthens the device via
    ``ResizeCommand`` (body fixed, leads extend). Floored at the natural length."""

    title = "Length"

    def _build(self) -> None:
        row, self._length = _make_double_spin_row(
            "Length (GU)", 0.25, 50.0, 0.25, 2, 2.0, lambda _v: self._timer.start())
        self.body.addLayout(row)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_DEBOUNCE_MS)
        self._timer.timeout.connect(self._commit)

    def applies_to(self, comp: Component) -> bool:
        from app.components import library
        return library.is_length_resizable(comp.kind)

    def _natural(self, comp: Component) -> float:
        from app.components.registry import REGISTRY
        dl = REGISTRY[comp.kind].default_span
        return (dl[0] ** 2 + dl[1] ** 2) ** 0.5

    def _load(self, comp: Component) -> None:
        so = comp.span_override
        cur = ((so[0] ** 2 + so[1] ** 2) ** 0.5) if so is not None else self._natural(comp)
        self._length.setMinimum(round(self._natural(comp), 2))
        if not self._length.hasFocus():
            self._length.blockSignals(True)
            self._length.setValue(round(cur, 2))
            self._length.blockSignals(False)

    def _commit(self) -> None:
        self._apply("Length",
                    lambda s, cid: s.set_component_length(cid, self._length.value()))


class TextContentSection(LabelTextSection):
    """Text content (stored in ``options``) for text_node and rect."""

    title = "Text content"

    def _build(self) -> None:
        self._field = MathLineEdit()
        self._field.setPlaceholderText("Your text here")
        self._field.textChanged.connect(lambda _t: self._timer.start())
        self.body.addWidget(self._field)
        self._build_placement()

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_DEBOUNCE_MS)
        self._timer.timeout.connect(self._commit)

    def applies_to(self, comp: Component) -> bool:
        return isinstance(comp, (TextNodeComponent, RectComponent, CircleComponent))

    def _load(self, comp: Component) -> None:
        self._load_placement(comp)
        self._title_label.setText("Label" if comp.kind == "rect" else self.title)
        self._field.setPlaceholderText("Rectangle label" if comp.kind == "rect" else "Your text here")
        # Same focus guard as OptionsSection: don't clobber in-progress typing.
        if not self._field.hasFocus():
            self._field.blockSignals(True)
            self._field.setText(comp.options)
            self._field.blockSignals(False)

    def _commit(self) -> None:
        text = self._field.text().strip()
        self._apply("Options", lambda s, cid: s.edit_component_options(cid, text))


class BipoleLabelSection(InspectorSection):
    """Bipole ``t=`` label + other CircuiTikZ options, recomposed into ``options``."""

    title = "Bipole label (t=)"

    def _build(self) -> None:
        self._label_field = MathLineEdit()
        self._label_field.setPlaceholderText("e.g. Processor")
        self._label_field.textChanged.connect(lambda _t: self._timer.start())
        self.body.addWidget(self._label_field)

        self._opts_sublabel = _make_section_label("Other CircuiTikZ options")
        self.body.addWidget(self._opts_sublabel)
        self._opts_field = MathLineEdit()
        self._opts_field.setPlaceholderText("e.g. l=$H(s)$, v=$V_o$")
        self._opts_field.textChanged.connect(lambda _t: self._timer.start())
        self.body.addWidget(self._opts_field)

        self._hint = QLabel("Slots: l, l_, v, v^, i, i_")
        self._hint.setObjectName("hintLabel")
        self._hint.setStyleSheet(f"color: {theme.ICON_MUTED}; font-size: 10px;")
        self.body.addWidget(self._hint)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_DEBOUNCE_MS)
        self._timer.timeout.connect(self._commit)

    def applies_to(self, comp: Component) -> bool:
        return isinstance(comp, BipoleComponent)

    def _load(self, comp: Component) -> None:
        label = _extract_bipole_label(comp.options)
        other = _strip_bipole_label(comp.options)
        for field, val in ((self._label_field, label), (self._opts_field, other)):
            # Same focus guard as OptionsSection: don't clobber in-progress typing.
            if field.hasFocus():
                continue
            field.blockSignals(True)
            field.setText(val)
            field.blockSignals(False)

    def _commit(self) -> None:
        options = _replace_bipole_label(
            self._opts_field.text().strip(), self._label_field.text().strip()
        )
        self._apply("Label", lambda s, cid: s.edit_component_options(cid, options))


class SevenSegmentSection(InspectorSection):
    title = "Seven segment"

    def applies_to(self, comp: Component) -> bool:
        return comp.kind == "bare7seg"

    def _build(self) -> None:
        self._checks = {}
        self._controls = {}
        for name, label in (("seven_box", "Box"), ("seven_dot", "Dot"),
                            ("seven_val", "Val"), ("seven_bits", "Bits")):
            row = QHBoxLayout()
            check = QCheckBox(label)
            check.toggled.connect(lambda enabled, key=name: self._toggle(key, enabled))
            self._checks[name] = check
            row.addWidget(check)
            if name in {"seven_dot", "seven_val"}:
                control = QComboBox()
                choices = (tuple(dot.title() for dot in SEVEN_SEGMENT_DOTS)
                           if name == "seven_dot" else SEVEN_SEGMENT_VALUES)
                control.addItems(choices)
                control.currentIndexChanged.connect(lambda index, key=name: self._set_value(key, index))
            elif name == "seven_bits":
                control = MathLineEdit()
                control.setValidator(QRegularExpressionValidator(QRegularExpression("[01]{7}"), control))
                control.setMaxLength(7)
                control.setToolTip("Seven binary digits in segment order a–g")
                control.editingFinished.connect(self._commit_bits)
            else:
                control = None
            if control is not None:
                self._controls[name] = control
                row.addWidget(control, 1)
            self.body.addLayout(row)

    def _load(self, comp: Component) -> None:
        for name, check in self._checks.items():
            enabled = comp.variants.get(name, False)
            with QSignalBlocker(check):
                check.setChecked(enabled)
            control = self._controls.get(name)
            if control is not None:
                control.setEnabled(enabled)
                value = comp.params.get(name, 0)
                with QSignalBlocker(control):
                    if isinstance(control, QComboBox):
                        control.setCurrentIndex(max(0, min(value, control.count() - 1)))
                    elif not control.hasFocus() or not control.isModified():
                        control.setText(f"{max(0, min(value, 127)):07b}")

    def _toggle(self, name: str, enabled: bool) -> None:
        values = {name: enabled}
        if enabled and name in {"seven_val", "seven_bits"}:
            other = "seven_bits" if name == "seven_val" else "seven_val"
            values[other] = False
        self._apply_display(lambda scene, cid: scene.set_component_accessories(cid, values))
        if target := self._target():
            scene, cid = target
            comp = next((c for c in scene.schematic.components if c.id == cid), None)
            if comp is not None:
                self._load(comp)

    def _set_value(self, name: str, value: int) -> None:
        if value >= 0:
            self._apply_display(lambda scene, cid: scene.set_component_param(cid, name, value))

    def _apply_display(self, fn):
        from app.components.render import RenderError
        from PySide6.QtWidgets import QMessageBox
        try:
            self._apply(self.title, fn)
        except (OSError, RenderError, ValueError) as exc:
            QMessageBox.warning(self, "Could not update display", str(exc))
            if target := self._target():
                scene, cid = target
                self._load(scene._component_by_id(cid))

    def _commit_bits(self) -> None:
        field = self._controls["seven_bits"]
        if field.hasAcceptableInput() and field.isModified():
            field.setModified(False)
            self._set_value("seven_bits", int(field.text(), 2))


class VariantSection(InspectorSection):
    """A checkbox per boolean variant the component's *kind* declares.

    Generic over any variant in ``components/definitions.json`` (e.g. a diode's
    ``filled``, a MOSFET's ``body_diode``).  The checkboxes are rebuilt on
    :meth:`_load` because the set of variants depends on the component's kind.
    """

    title = None

    def _build(self) -> None:
        self._checks: dict[str, "QCheckBox"] = {}
        self._accessory_rows: list[QWidget] = []
        self._container = QVBoxLayout()
        self._container.setSpacing(6)
        self.body.addLayout(self._container)

    def applies_to(self, comp: Component) -> bool:
        from app.components import library
        return library.has_chip_pin_numbers(comp.kind) or (comp.native is None and bool(library.variant_specs(comp.kind)))

    def _load(self, comp: Component) -> None:
        from app.components import library
        for cb in self._checks.values():
            cb.setParent(None)
            cb.deleteLater()
        self._checks.clear()
        for widget in self._accessory_rows:
            widget.setParent(None)
            widget.deleteLater()
        self._accessory_rows.clear()
        grouped = set()
        for group in library.accessory_groups(comp.kind):
            choices = group["choices"]
            names = {name for choice in choices for name in choice["options"]}
            grouped.update(names)
            row, combo = _make_combo_row(
                group["label"], [choice["label"] for choice in choices],
                lambda index, cs=choices, ns=names: self._pick_accessory(index, cs, ns),
            )
            combo.blockSignals(True)
            combo.setCurrentIndex(choices.index(library.selected_accessory_choice(group, comp.variants)))
            combo.blockSignals(False)
            widget = QWidget()
            row.setContentsMargins(0, 0, 0, 0)
            widget.setLayout(row)
            self._container.addWidget(widget)
            self._accessory_rows.append(widget)
        if library.has_chip_pin_numbers(comp.kind):
            cb = QCheckBox("Straight numbers")
            cb.setChecked(not library.rotated_chip_numbers(comp))
            cb.toggled.connect(lambda checked: self._on_changed("rotated_numbers", not checked))
            self._container.addWidget(cb)
            self._checks["straight_numbers"] = cb
        for v in library.variant_specs(comp.kind):
            name = v["name"]
            if name in grouped:
                continue
            cb = QCheckBox(v.get("label") or name.replace("_", " ").capitalize())
            cb.setChecked(bool(comp.variants.get(name)))
            cb.stateChanged.connect(lambda state, n=name: self._on_changed(n, state))
            self._container.addWidget(cb)
            self._checks[name] = cb

    def _pick_accessory(self, index: int, choices: list[dict], names: set[str]) -> None:
        if 0 <= index < len(choices):
            selected = choices[index]["options"]
            values = {name: name in selected for name in names}
            self._apply("Accessory", lambda s, cid: s.set_component_accessories(cid, values))

    def _on_changed(self, name: str, state: int) -> None:
        on = bool(state)
        self._apply("Variant", lambda s, cid: s.set_component_variant(cid, name, on))


class ParamSection(InspectorSection):
    """One spinbox per integer parameter a *parametric* kind declares — a logic
    gate's input count, or a mux/demux's data-line and select-line counts.
    Generic over the ``param``/``params`` block(s) in
    ``components/definitions.json``; rebuilt on :meth:`_load` per kind."""

    title = None

    def _build(self) -> None:
        # One spinbox per parameter, keyed by parameter name.
        self._spins: "dict[str, QSpinBox]" = {}
        self._rows: "list[QWidget]" = []
        self._kind: str | None = None
        self._container = QVBoxLayout()
        self._container.setSpacing(6)
        self.body.addLayout(self._container)

    def applies_to(self, comp: Component) -> bool:
        from app.components import library
        return comp.native is None and library.is_parametric(comp.kind)

    def _load(self, comp: Component) -> None:
        from app.components import library
        specs = library.param_specs(comp.kind)
        if not specs:
            self._teardown()
            return
        values = library.param_values(comp)
        if library.supports_inner_inputs(comp.kind):
            specs = [*specs, {"name": "inner_inputs", "min": 0, "max": values["inputs"]}]
            values["inner_inputs"] = library.inner_input_count(comp)
        # Same kind: just refresh the values.  Rebuilding on every re-bind (which
        # happens after each spinner step, via the SetParamCommand) would leak
        # duplicate labels/spinboxes each time.
        if self._kind == comp.kind and self._spins:
            for spec in specs:
                name = spec["name"]
                spin = self._spins[name]
                spin.blockSignals(True)
                spin.setMaximum(spec["max"])
                spin.setValue(values[name])
                spin.blockSignals(False)
            return
        self._teardown()
        self._kind = comp.kind
        for spec in specs:
            name = spec["name"]
            row_w = QWidget()
            row = QHBoxLayout(row_w)
            row.setContentsMargins(0, 0, 0, 0)
            label = name.replace("_", " ").capitalize()
            if name == "inputs" and library.is_logic_gate(comp.kind):
                label = "Number inputs"
            row.addWidget(QLabel(label))
            spin = QSpinBox()
            spin.setRange(int(spec["min"]), int(spec["max"]))
            spin.setSingleStep(int(spec.get("step", 1)))   # even-only DIP, ×4 QFP, …
            spin.setValue(values[name])
            if name == "inner_inputs":
                spin.setSpecialValueText("All")
                spin.setToolTip("Inputs on the gate body. The rest sit on the input rack.")
            spin.valueChanged.connect(lambda v, nm=name: self._on_changed(nm, v))
            row.addWidget(spin)
            self._container.addWidget(row_w)
            self._rows.append(row_w)
            self._spins[name] = spin

    def _teardown(self) -> None:
        for row in self._rows:
            row.setParent(None)
            row.deleteLater()
        self._rows = []
        self._spins = {}
        self._kind = None

    def _on_changed(self, name: str, value: int) -> None:
        from app.components import library
        spec = next((s for s in library.param_specs(self._kind) if s["name"] == name), None)
        n = library._clamp_param(spec, value) if spec else value   # snap typed values to the step grid
        if n != value and name in self._spins:
            spin = self._spins[name]
            spin.blockSignals(True)
            spin.setValue(n)
            spin.blockSignals(False)
        self._apply(name.replace("_", " ").capitalize(),
                    lambda s, cid: s.set_component_param(cid, name, n))


class FontSection(InspectorSection):
    """Font controls for any FontedComponent (text_node, bipole)."""

    title = "Font"
    multi_kind_safe = True

    def _build(self) -> None:
        self._font = _FontControls()
        self._font.size_committed.connect(self._on_size)
        self._font.style_committed.connect(self._on_style)
        self.body.addWidget(self._font)

    def applies_to(self, comp: Component) -> bool:
        return isinstance(comp, FontedComponent)

    def _load(self, comp: Component) -> None:
        self._font.load(comp.font_size, comp.font_bold, comp.font_italic, comp.font_family)

    def flush_pending_edits(self) -> None:
        # The debounce lives inside _FontControls (size spinbox), not a
        # section-level _timer; flush it while _comp_ids is still bound.
        if self._comp_ids:
            self._font.flush_pending()

    def _on_size(self, size: float) -> None:
        self._apply("Font size", lambda s, cid: s.set_font_size(cid, size))

    def _on_style(self, bold: bool, italic: bool, family: str) -> None:
        self._apply("Font style", lambda s, cid: s.set_font_style(cid, bold, italic, family))


class ArcSection(InspectorSection):
    title = "Arc"

    def _build(self) -> None:
        self._numbers = {}
        for field, label, low, high, step, decimals in (
            ("start_angle", "Start angle", -3600, 3600, 5, 2),
            ("end_angle", "End angle", -3600, 3600, 5, 2),
            ("radius", "Radius", 0.001, 500, 0.05, 3),
        ):
            row, spin = _make_double_spin_row(
                label, low, high, step, decimals, getattr(ArcComponent, field),
            )
            spin.editingFinished.connect(lambda f=field, widget=spin: self._edit(f, widget.value()))
            self.body.addLayout(row)
            self._numbers[field] = spin
        row, self._arrow = _make_combo_row(
            "Arrow style", list(ARC_ARROW_STYLES),
            lambda index: self._edit("arrow_style", ARC_ARROW_STYLES[index]),
        )
        self.body.addLayout(row)

    def applies_to(self, comp: Component) -> bool:
        return isinstance(comp, ArcComponent)

    def _load(self, comp: ArcComponent) -> None:
        for field, spin in self._numbers.items():
            spin.setValue(getattr(comp, field))
        _set_combo(self._arrow, comp.arrow_style)

    def _edit(self, field: str, value: float | str) -> None:
        self._apply("Edit arc", lambda scene, cid: scene.edit_arc(cid, field, value))


class ResistorSection(InspectorSection):
    title = "Resistor"

    def _build(self) -> None:
        self._rows = {}
        for name, (label, low, high, default, units, _) in resistors.SETTINGS.items():
            if units == 1:
                row = QHBoxLayout()
                row.addWidget(QLabel(label))
                spin = QSpinBox()
                spin.setRange(low, high)
                row.addWidget(spin, 1)
            else:
                row, spin = _make_double_spin_row(label, low, high, 0.05, 3, default)
            if name == "resistor_width":
                spin.setToolTip("Body width as a fraction of the CircuiTikZ reference length")
            elif name == "resistor_wiper":
                spin.setToolTip("Position along the body from 0 (start) to 1 (end)")
            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(
                lambda value, field=name, factor=units: self._edit(field, round(value * factor)),
            )
            self.body.addLayout(row)
            self._rows[name] = row, spin

    def applies_to(self, comp: Component) -> bool:
        return comp.native is None and comp.kind in resistors.KINDS

    def _load(self, comp: Component) -> None:
        fields = resistors.fields(comp.kind)
        for name, (row, spin) in self._rows.items():
            _set_row_visible(row, name in fields and not (
                name in ("resistor_zigs", "resistor_stub")
                and self._scene and self._scene.schematic.symbol_style.get("resistors") == "european"
                and comp.kind in resistors.FAMILIES
            ))
            with QSignalBlocker(spin):
                current = resistors.value(comp, name)
                spin.setValue(int(current) if isinstance(spin, QSpinBox) else current)

    def flush_pending_edits(self) -> None:
        if self._comp_ids:
            for _, spin in self._rows.values():
                spin.interpretText()

    def _edit(self, name: str, value: int) -> None:
        self._apply(self.title, lambda scene, cid: scene.set_component_param(cid, name, value))


class FillBorderSection(InspectorSection):
    """Edit the appearance fields supported by the selected components."""

    title = "Appearance"
    multi_kind_safe = True

    def _build(self) -> None:
        self._ls_row, self._line_style = _make_combo_row(
            "Line style", [lbl for lbl, _ in _LINE_STYLE_OPTIONS], lambda _i: self._timer.start()
        )
        self.body.addLayout(self._ls_row)

        self._lc_row, self._line_color = _make_color_row(
            "Line color", _LINE_COLOR_OPTIONS, lambda _v: self._timer.start()
        )
        self.body.addLayout(self._lc_row)

        self._fill_row, self._fill = _make_color_row(
            "Fill", _FILL_OPTIONS, lambda _v: self._timer.start()
        )
        self.body.addLayout(self._fill_row)

        self._opacity_row, self._opacity = _make_double_spin_row(
            "Fill opacity", 0, 1, 0.05, 2, 0.5,
            lambda v: self._apply("Fill opacity", lambda s, cid: s.edit_label_setting(cid, "fill_opacity", v)),
        )
        self.body.addLayout(self._opacity_row)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_DEBOUNCE_MS)
        self._timer.timeout.connect(self._commit)

    def applies_to(self, comp: Component, scene: SchematicScene | None = None) -> bool:
        return any(self._capabilities(comp, scene))

    @staticmethod
    def _capabilities(comp: Component, scene: SchematicScene | None):
        return style_capabilities(comp, scene.schematic.symbol_style if scene else None)

    def _bound(self, representative: Component) -> list[Component]:
        comps = [representative]
        if self._scene is not None:
            for cid in self._comp_ids:
                if cid != representative.id:
                    comp = self._scene._component_by_id(cid)
                    if comp is not None:
                        comps.append(comp)
        return comps

    def _load(self, comp: Component) -> None:
        comps = [(c, self._capabilities(c, self._scene)) for c in self._bound(comp)]
        fillable = next((c for c, support in comps if support[2]), None)
        _set_row_visible(self._opacity_row, fillable is not None)
        if fillable is not None:
            with QSignalBlocker(self._opacity):
                self._opacity.setValue(fillable.fill_opacity)
        fields = (
            ("line_style", self._ls_row),
            ("line_color", self._lc_row),
            ("fill_color", self._fill_row),
        )
        values = []
        for index, (field, row) in enumerate(fields):
            first = next((c for c, support in comps if support[index]), None)
            _set_row_visible(row, first is not None)
            values.append(getattr(first, field, ""))

        _set_combo_value(self._line_style, values[0], _TIKZ_TO_LABEL_STYLE)
        self._line_color.set_value(values[1])
        self._fill.set_value(values[2])
        self._loaded_style = tuple(values)

    def _commit(self) -> None:
        self._timer.stop()
        style_text = self._line_style.currentText()
        values = (_LABEL_TO_TIKZ_STYLE.get(style_text, style_text),
                  self._line_color.value(), self._fill.value())
        changed = tuple(old != new for old, new in zip(self._loaded_style, values))
        self._loaded_style = values

        def apply(scene, cid):  # noqa: ANN001
            comp = scene._component_by_id(cid)
            if comp is None:
                return
            setters = (scene.set_line_style, scene.set_line_color, scene.set_fill_color)
            for setter, value, supported, edited in zip(
                setters, values, self._capabilities(comp, scene), changed,
            ):
                if supported and edited:
                    setter(cid, value)

        self._apply("Style", apply)


class WireConnectionsSection(InspectorSection):
    """Opt-in block-diagram wiring for rect/circle (issue #49).

    Off by default, so a box drawn to enclose or group part of a circuit has no
    connection dots and doesn't catch wire snaps meant for nearby pins. Turn it
    on for a block-diagram box whose edges wires should attach to."""

    title = "Wiring"
    multi_kind_safe = True

    def _build(self) -> None:
        self._cb = QCheckBox("Wires connect to edges")
        self._cb.setToolTip(
            "Rectangle: any grid point on the edge. Circle: the four N/S/E/W points."
        )
        self._cb.stateChanged.connect(self._on_toggle)
        self.body.addWidget(self._cb)

    def applies_to(self, comp: Component) -> bool:
        return isinstance(comp, (RectComponent, CircleComponent))

    def _load(self, comp: Component) -> None:
        self._cb.blockSignals(True)
        self._cb.setChecked(bool(comp.wire_connections))
        self._cb.blockSignals(False)

    def _on_toggle(self, state: int) -> None:
        on = bool(state)
        self._apply("Wire connections", lambda s, cid: s.set_wire_connections(cid, on))


class StrokeWidthSection(InspectorSection):
    """Unified stroke/outline width (``line_width``, pt) for any drawable kind.

    This is the single width control for **both** circuit symbols and block
    components (rect/circle/bipole) — `border_width` was merged into
    ``line_width`` — so a mixed selection of, say, a resistor and a rectangle can
    set their widths together. It applies to every kind except pure text
    (``text_node``), which has no stroke.
    """

    title = "Stroke"
    multi_kind_safe = True

    def _build(self) -> None:
        sw_row, self._width = _make_double_spin_row(
            "Stroke width (pt)", 0.1, 10.0, 0.2, 1, 0.4, lambda _v: self._timer.start()
        )
        self.body.addLayout(sw_row)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_DEBOUNCE_MS)
        self._timer.timeout.connect(self._commit)

    def applies_to(self, comp: Component) -> bool:
        return not isinstance(comp, TextNodeComponent)

    def _load(self, comp: Component) -> None:
        self._width.blockSignals(True)
        self._width.setValue(comp.line_width)
        self._width.blockSignals(False)

    def _commit(self) -> None:
        width = self._width.value()
        self._apply(
            "Stroke width", lambda s, cid: s.set_component_line_width(cid, width)
        )


class WireStyleSection(InspectorSection):
    """All properties of a selected wire, grouped into labelled blocks.

    Wires are not Components, so this section binds to a wire id explicitly via
    :meth:`bind_wire` (managed by the panel) rather than the component loop. The
    panel header already reads "Wire", so this section has no separate title and
    organises its controls under sub-headers: Line, Endpoint arrows, Endpoint
    labels, Connection dots.
    """

    title = None  # panel header already says "Wire"; use sub-headers below

    _PLACEMENT_TOOLTIP = (
        "Where the label sits: Off end (beyond the endpoint along the wire), or "
        "tucked beside the wire at the endpoint — above/below a horizontal wire, "
        "left/right of a vertical wire."
    )

    def _build(self) -> None:
        marker_labels = [lbl for lbl, _ in _WIRE_MARKER_OPTIONS]
        placement_labels = [lbl for lbl, _ in _WIRE_LABEL_PLACEMENT_OPTIONS]

        # The line-style combo and width spinbox debounce; labels commit on
        # editingFinished (Enter / focus-out), and combos/checkboxes immediately.
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_DEBOUNCE_MS)
        self._timer.timeout.connect(self._commit)

        # — Line —
        self.body.addWidget(_make_section_label("Line"))
        ls_row, self._line_style = _make_combo_row(
            "Style", [lbl for lbl, _ in _LINE_STYLE_OPTIONS],
            lambda _i: self._timer.start(),
        )
        self.body.addLayout(ls_row)
        lw_row, self._width = _make_double_spin_row(
            "Width (pt)", 0.1, 10.0, 0.2, 1, 0.4, lambda _v: self._timer.start()
        )
        self.body.addLayout(lw_row)
        color_row, self._color = _make_color_row(
            "Line color", _LINE_COLOR_OPTIONS,
            lambda value: self._apply_wires("Wire color", lambda scene, wid: scene.set_wire_line_color(wid, value)),
        )
        self.body.addLayout(color_row)
        dash_row, self._dash = _make_line_edit_row("Dash (pt)", "3 2")
        self._dash.setToolTip("Alternating on and off lengths in points, e.g. 3 2 1 2")
        self._dash.editingFinished.connect(self._edit_dash)
        self.body.addLayout(dash_row)

        # — Endpoint arrows —
        self.body.addWidget(_make_section_label("Endpoint arrows"))
        start_row, self._start_marker = _make_combo_row(
            "Start", marker_labels, lambda _i: self._on_start_marker()
        )
        self.body.addLayout(start_row)
        end_row, self._end_marker = _make_combo_row(
            "End", marker_labels, lambda _i: self._on_end_marker()
        )
        self.body.addLayout(end_row)
        for combo in (self._start_marker, self._end_marker):
            combo.setToolTip(
                "Arrowhead/terminal at this wire end — independent of the "
                "automatic junction/termination dots. Use Arrow for block "
                "diagrams. Tab on the canvas cycles it (incl. ends on a rect/"
                "circle)."
            )

        # — Endpoint labels — (text + position selector side-by-side)
        self.body.addWidget(_make_section_label("Endpoint labels (text / $math$)"))
        srow, self._start_label, self._start_label_pos = _make_line_edit_combo_row(
            "Start", "e.g. $x(t)$", placement_labels
        )
        self._start_label.editingFinished.connect(self._on_start_label)
        self._start_label_pos.currentIndexChanged.connect(
            lambda _i: self._on_start_label_placement()
        )
        self._start_label_pos.setToolTip(self._PLACEMENT_TOOLTIP)
        self.body.addLayout(srow)

        erow, self._end_label, self._end_label_pos = _make_line_edit_combo_row(
            "End", "e.g. $y(t)$", placement_labels
        )
        self._end_label.editingFinished.connect(self._on_end_label)
        self._end_label_pos.currentIndexChanged.connect(
            lambda _i: self._on_end_label_placement()
        )
        self._end_label_pos.setToolTip(self._PLACEMENT_TOOLTIP)
        self.body.addLayout(erow)

        mid_row, self._mid_label = _make_line_edit_row("Middle", "e.g. $V_{bus}$")
        self._mid_label.setToolTip(
            "Label drawn over the wire with a solid background; drag it along the "
            "wire on the canvas to reposition (or double-click the wire to edit)."
        )
        self._mid_label.editingFinished.connect(self._on_mid_label)
        self.body.addLayout(mid_row)

        # — Connection dots —
        self.body.addWidget(_make_section_label("Connection dots"))
        self._no_dots = QCheckBox("No junction dots")
        self._no_dots.setToolTip(
            "Don't draw connection dots where this wire meets others — use for "
            "annotation wires that aren't real electrical connections."
        )
        self._no_dots.stateChanged.connect(self._on_no_dots)
        self.body.addWidget(self._no_dots)

        self._no_term = QCheckBox("No termination dots")
        self._no_term.setToolTip(
            "Don't draw open-circle terminals at this wire's unconnected ends."
        )
        self._no_term.stateChanged.connect(self._on_no_term)
        self.body.addWidget(self._no_term)

        # — Layer —
        self.body.addWidget(_make_section_label("Layer"))
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self._front_btn = QPushButton("Move to front")
        self._front_btn.clicked.connect(lambda: self._move(to_front=True))
        self._back_btn = QPushButton("Move to back")
        self._back_btn.clicked.connect(lambda: self._move(to_front=False))
        btn_row.addWidget(self._front_btn)
        btn_row.addWidget(self._back_btn)
        self.body.addLayout(btn_row)

        z_row = QHBoxLayout()
        z_row.setSpacing(6)
        z_row.addWidget(QLabel("Z-order"))
        self._z_spin = QSpinBox()
        self._z_spin.setRange(-99, 99)
        self._z_spin.setToolTip(
            _Z_ORDER_TOOLTIP
            + ". Also decides which wire hops at a crossing: the higher z-order "
            "wire arcs over the other."
        )
        self._z_spin.valueChanged.connect(self._on_z_changed)
        z_row.addWidget(self._z_spin)
        z_row.addStretch(1)
        self.body.addLayout(z_row)

        self._hop_mode = _HopModeCheckBox("Line hops")
        self._hop_mode.setToolTip(
            "Per-wire line-hops (click to cycle):\n"
            "• Dash — follow the global Line-hops preference and z-order (default)\n"
            "• Unchecked — never hop (a crossing wire may still hop over this one)\n"
            "• Checked — always hop over crossing wires (ignores the global "
            "preference and z-order)"
        )
        self._hop_mode.stateChanged.connect(self._on_hop_mode)
        self.body.addWidget(self._hop_mode)

        # Bound wire id(s). Single-select binds one; multi-select binds several
        # and an edit applies to all of them as one undo step (see _apply_wires).
        # Reads (bind_wires / _move) use the first as the representative.
        self._wire_ids: list[str] = []

    def applies_to(self, comp: Component) -> bool:
        return False  # bound explicitly for wires, not via the component loop

    def _load(self, comp: Component) -> None:  # pragma: no cover - never called
        pass

    def _apply_wires(self, label: str, fn) -> None:  # noqa: ANN001
        """Apply ``fn(scene, wire_id)`` to every bound wire as one undo step."""
        if self._scene is None or not self._wire_ids:
            return
        with self._scene.batch(label):
            for wid in self._wire_ids:
                fn(self._scene, wid)

    def bind_wire(self, wire, scene: SchematicScene) -> None:  # noqa: ANN001
        self.bind_wires([wire], scene)

    def bind_wires(self, wires: list, scene: SchematicScene) -> None:  # noqa: ANN001
        """Bind one or more wires; edits apply to all of them. Widgets load from
        the first wire as the representative (values may differ across the
        selection, but editing a field writes it to every bound wire)."""
        self._scene = scene
        self._wire_ids = [w.id for w in wires]
        wire = wires[0]
        self._color.set_value(wire.line_color)
        if not self._dash.hasFocus():
            self._dash.setText(" ".join(f"{n:g}" for n in dash_lengths(wire.line_style)))
        _set_combo_value(self._line_style, wire.line_style, _TIKZ_TO_LABEL_STYLE)
        self._width.blockSignals(True)
        self._width.setValue(wire.line_width)
        self._width.blockSignals(False)
        self._no_dots.blockSignals(True)
        self._no_dots.setChecked(wire.no_junction_dots)
        self._no_dots.blockSignals(False)
        self._no_term.blockSignals(True)
        self._no_term.setChecked(wire.no_termination_dots)
        self._no_term.blockSignals(False)
        self._z_spin.blockSignals(True)
        self._z_spin.setValue(wire.z_order)
        self._z_spin.blockSignals(False)
        self._hop_mode.blockSignals(True)
        self._hop_mode.setCheckState(
            _HOP_MODE_TO_STATE.get(wire.hop_mode, Qt.PartiallyChecked)
        )
        self._hop_mode.blockSignals(False)
        _set_combo(self._start_marker, _MARKER_TO_LABEL.get(wire.start_marker, "None"))
        _set_combo(self._end_marker, _MARKER_TO_LABEL.get(wire.end_marker, "None"))
        # Don't clobber a label field the user is actively editing — re-setting
        # its text would jump the cursor to the end. A re-bind while typing can
        # be triggered by any concurrent schematic change, not just our own.
        if not self._start_label.hasFocus():
            self._start_label.setText(wire.start_label)
        if not self._end_label.hasFocus():
            self._end_label.setText(wire.end_label)
        if not self._mid_label.hasFocus():
            self._mid_label.setText(wire.mid_label)
        _set_combo(
            self._start_label_pos,
            _PLACEMENT_TO_LABEL.get(wire.start_label_placement, "Off end"),
        )
        _set_combo(
            self._end_label_pos,
            _PLACEMENT_TO_LABEL.get(wire.end_label_placement, "Off end"),
        )
        self.set_top_separator_visible(False)
        self.show()

    def unbind(self) -> None:
        # Flush a pending debounced edit before the wire ids are cleared (same
        # data-loss guard as the component sections).
        self.flush_pending_edits()
        self._wire_ids = []
        self.hide()

    def flush_pending_edits(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
            self._commit()

    def _commit(self) -> None:
        style_text = self._line_style.currentText()
        style = _LABEL_TO_TIKZ_STYLE.get(style_text, style_text)
        width = self._width.value()

        def fn(s, wid):  # noqa: ANN001
            s.set_wire_line_style(wid, style)
            s.set_wire_line_width(wid, width)

        self._apply_wires("Wire style", fn)

    def _edit_dash(self) -> None:
        lengths = self._dash.text().split()
        if not lengths:
            if self._line_style.currentText().startswith("dash pattern="):
                self._apply_wires("Wire dash", lambda scene, wid: scene.set_wire_line_style(wid, ""))
            return
        if len(lengths) % 2:
            return
        pattern = "dash pattern=" + " ".join(
            f"on {a}pt off {b}pt" for a, b in zip(lengths[::2], lengths[1::2])
        )
        if dash_lengths(pattern):
            self._apply_wires("Wire dash", lambda scene, wid: scene.set_wire_line_style(wid, pattern))

    def _on_no_dots(self, state: int) -> None:
        # Checkbox commits immediately (no debounce), like other boolean toggles.
        self._apply_wires(
            "No junction dots",
            lambda s, wid: s.set_wire_no_junction_dots(wid, bool(state)),
        )

    def _on_no_term(self, state: int) -> None:
        self._apply_wires(
            "No termination dots",
            lambda s, wid: s.set_wire_no_termination_dots(wid, bool(state)),
        )

    def _on_z_changed(self, value: int) -> None:
        self._apply_wires("Z-order", lambda s, wid: s.set_wire_z_order(wid, value))

    def _move(self, *, to_front: bool) -> None:
        if self._scene is None or not self._wire_ids:
            return
        new_z = 0
        with self._scene.batch("Move to front" if to_front else "Move to back"):
            for wid in self._wire_ids:
                new_z = (
                    self._scene.bring_to_front(wid)
                    if to_front
                    else self._scene.send_to_back(wid)
                )
        self._z_spin.blockSignals(True)
        self._z_spin.setValue(new_z)
        self._z_spin.blockSignals(False)

    def _on_hop_mode(self, _state: int) -> None:
        mode = _HOP_STATE_TO_MODE.get(self._hop_mode.checkState(), "")
        self._apply_wires("Line hops", lambda s, wid: s.set_wire_hop_mode(wid, mode))

    def _on_start_marker(self) -> None:
        # Combo selection is a discrete action — commit immediately (no debounce).
        kind = _LABEL_TO_MARKER.get(self._start_marker.currentText(), "")
        self._apply_wires("Start marker", lambda s, wid: s.set_wire_start_marker(wid, kind))

    def _on_end_marker(self) -> None:
        kind = _LABEL_TO_MARKER.get(self._end_marker.currentText(), "")
        self._apply_wires("End marker", lambda s, wid: s.set_wire_end_marker(wid, kind))

    def _on_start_label(self) -> None:
        # editingFinished fires on Enter or focus-out; the scene setter is a
        # no-op when the text is unchanged, so the double-fire is harmless.
        text = self._start_label.text()
        self._apply_wires("Start label", lambda s, wid: s.set_wire_start_label(wid, text))

    def _on_end_label(self) -> None:
        text = self._end_label.text()
        self._apply_wires("End label", lambda s, wid: s.set_wire_end_label(wid, text))

    def _on_mid_label(self) -> None:
        text = self._mid_label.text()
        self._apply_wires("Middle label", lambda s, wid: s.set_wire_mid_label(wid, text))

    def _on_start_label_placement(self) -> None:
        # Combo selection is discrete — commit immediately (no debounce).
        val = _LABEL_TO_PLACEMENT.get(self._start_label_pos.currentText(), "")
        self._apply_wires(
            "Start label placement",
            lambda s, wid: s.set_wire_start_label_placement(wid, val),
        )

    def _on_end_label_placement(self) -> None:
        val = _LABEL_TO_PLACEMENT.get(self._end_label_pos.currentText(), "")
        self._apply_wires(
            "End label placement",
            lambda s, wid: s.set_wire_end_label_placement(wid, val),
        )


class TransformSection(InspectorSection):
    """Rotation buttons and controls for inversion and mirroring.

    Rotation applies to everything except rect (whose rotation is a codegen
    no-op).  Mirror is only meaningful for path-emitted circuit components and
    the bipole node, so it is shown for those and hidden otherwise.
    """

    title = "Rotation"
    multi_kind_safe = True

    def _build(self) -> None:
        rot_row, self._rot_buttons = _make_rotation_row(self, self._on_rotate)
        self.body.addLayout(rot_row)

        self._invert_cb = QCheckBox("Invert")
        self._invert_cb.setToolTip("Reverse the symbol along its path while keeping its endpoints in place.")
        self._invert_cb.toggled.connect(self._on_invert)
        self.body.addWidget(self._invert_cb)

        self._mirror_cb = QCheckBox("Mirror (horizontal)")
        self._mirror_cb.stateChanged.connect(self._on_mirror)
        self.body.addWidget(self._mirror_cb)

        self._mirror_v_cb = QCheckBox("Mirror (vertical)")
        self._mirror_v_cb.setToolTip("Flip top-to-bottom (CircuiTikZ yscale=-1).")
        self._mirror_v_cb.stateChanged.connect(self._on_mirror_v)
        self.body.addWidget(self._mirror_v_cb)

    def applies_to(self, comp: Component) -> bool:
        # rect and circle are axis-aligned boxes — rotation is a codegen no-op.
        return not isinstance(comp, (RectComponent, CircleComponent))

    @staticmethod
    def _mirror_applies(comp: Component) -> bool:
        return not isinstance(comp, DrawingComponent) or isinstance(comp, BipoleComponent)

    def _load(self, comp: Component) -> None:
        for angle, btn in self._rot_buttons.items():
            btn.blockSignals(True)
            # The user's rotation: a vertical mirror's 180° is not theirs.
            btn.setChecked(angle == (comp.rotation - (180 if comp.mirror_v else 0)) % 360)
            btn.blockSignals(False)

        self._invert_cb.setVisible(supports_invert(comp))
        self._invert_cb.blockSignals(True)
        self._invert_cb.setChecked(comp.invert)
        self._invert_cb.blockSignals(False)

        if self._mirror_applies(comp):
            self._mirror_cb.show()
            self._mirror_cb.blockSignals(True)
            self._mirror_cb.setChecked(comp.mirror != comp.mirror_v)
            self._mirror_cb.blockSignals(False)
            self._mirror_v_cb.show()
            self._mirror_v_cb.blockSignals(True)
            self._mirror_v_cb.setChecked(comp.mirror_v)
            self._mirror_v_cb.blockSignals(False)
        else:
            self._mirror_cb.hide()
            self._mirror_v_cb.hide()

    def _on_invert(self, enabled: bool) -> None:
        self._apply("Invert", lambda s, cid: s.invert_component(cid, enabled))

    def _on_rotate(self, angle: int) -> None:
        self._apply("Rotate", lambda s, cid: s.rotate_component(cid, angle))

    def _on_mirror(self, state: int) -> None:
        on = bool(state)
        self._apply("Mirror", lambda s, cid: s.mirror_component(cid, on))

    def _on_mirror_v(self, state: int) -> None:
        on = bool(state)
        self._apply("Mirror vertical", lambda s, cid: s.mirror_component_vertical(cid, on))


class LayerSection(InspectorSection):
    """Z-order spinbox + move-to-front/back buttons for any DrawingComponent."""

    title = "Layer"
    multi_kind_safe = True

    def _build(self) -> None:
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self._front_btn = QPushButton("Move to front")
        self._front_btn.clicked.connect(lambda: self._move(to_front=True))
        self._back_btn = QPushButton("Move to back")
        self._back_btn.clicked.connect(lambda: self._move(to_front=False))
        btn_row.addWidget(self._front_btn)
        btn_row.addWidget(self._back_btn)
        self.body.addLayout(btn_row)

        z_row = QHBoxLayout()
        z_row.setSpacing(6)
        z_row.addWidget(QLabel("Z-order"))
        self._z_spin = QSpinBox()
        self._z_spin.setRange(-99, 99)
        self._z_spin.setToolTip(_Z_ORDER_TOOLTIP)
        self._z_spin.valueChanged.connect(self._on_z_changed)
        z_row.addWidget(self._z_spin)
        z_row.addStretch(1)
        self.body.addLayout(z_row)

    def applies_to(self, comp: Component) -> bool:
        return isinstance(comp, DrawingComponent)

    def _load(self, comp: Component) -> None:
        self._z_spin.blockSignals(True)
        self._z_spin.setValue(comp.z_order)
        self._z_spin.blockSignals(False)

    def _on_z_changed(self, value: int) -> None:
        self._apply("Z-order", lambda s, cid: s.set_component_z_order(cid, value))

    def _move(self, *, to_front: bool) -> None:
        t = self._target()
        if not t:
            return
        scene = t[0]
        new_z = 0
        with scene.batch("Move to front" if to_front else "Move to back"):
            for cid in self._comp_ids:
                new_z = scene.bring_to_front(cid) if to_front else scene.send_to_back(cid)
        self._z_spin.blockSignals(True)
        self._z_spin.setValue(new_z)
        self._z_spin.blockSignals(False)


# ---------------------------------------------------------------------------
# Document properties (per-document CircuiTikZ conventions)
# ---------------------------------------------------------------------------

_STYLE_LABELS = {"american": "American", "european": "European"}


class DocumentPropertiesPanel(QWidget):
    """Per-document properties — the CircuiTikZ voltage/current **label styles**
    (american / european), stored on the :class:`Schematic` and travelling with
    the ``.hv`` file (spec §10.3 / §7.2).

    Replaces the former modal *Document Settings* dialog: edits apply **live**
    (each change mutates the schematic and emits :attr:`document_changed`, which
    the main window turns into a relayout + recompile). It is the second tab of
    the inspector, shown automatically when nothing is selected.
    """

    document_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(_PANEL_WIDTH)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self._scene: SchematicScene | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(6)

        self._header = QLabel("Document")
        self._header.setObjectName("headerLabel")
        self._header.setStyleSheet(
            f"font-weight: bold; font-size: 13px; color: {theme.TEXT};"
        )
        outer.addWidget(self._header)
        outer.addWidget(_make_separator())

        # The body scrolls (like PropertiesPanel) so the controls and the preamble
        # editor never overlap when the content is taller than the panel. Same
        # transparency/scrollbar handling — see _apply_scroll_style.
        scroll = QScrollArea()
        self._scroll = scroll
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.viewport().setObjectName("inspViewport")
        outer.addWidget(scroll)

        content = QWidget()
        self._content = content
        content.setObjectName("inspContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 10, 0)   # room for the overlay scrollbar
        body.setSpacing(6)

        body.addWidget(_make_section_label("CircuiTikZ conventions"))
        form = QFormLayout()
        form.setSpacing(8)
        self._voltage = self._style_combo()
        self._current = self._style_combo()
        self._diode = QDoubleSpinBox()
        self._diode.setRange(0.1, 2.0)
        self._diode.setSingleStep(0.1)
        self._diode.setDecimals(2)
        self._diode.setValue(0.6)   # new-document default; refresh() reloads from the doc
        form.addRow("Voltage labels", self._voltage)
        form.addRow("Current labels", self._current)
        form.addRow("Diode scale", self._diode)
        body.addLayout(form)

        # --- Symbol style ---------------------------------------------------
        # Switches a whole CircuiTikZ family at once (cute/american/european inductors). The library carries the per-style
        # geometry on a style axis per family.
        from app.components import library as _lib
        self._style_combos: dict[str, QComboBox] = {}
        if _lib.STYLE_AXES:
            body.addWidget(_make_separator())
            body.addWidget(_make_section_label("Symbol style"))
            sform = QFormLayout()
            sform.setSpacing(8)
            for axis, values in _lib.STYLE_AXES.items():
                combo = QComboBox()
                for value in values:
                    combo.addItem(value.capitalize(), value)
                self._style_combos[axis] = combo
                sform.addRow(axis.capitalize(), combo)
            body.addLayout(sform)

        self._defaults = QPushButton("Circuit style…")
        self._defaults.clicked.connect(self._edit_defaults)
        body.addWidget(self._defaults)

        # --- Display options (moved here from app Preferences) --------------
        body.addWidget(_make_separator())
        body.addWidget(_make_section_label("Display"))
        self._marks = QCheckBox("Mark unconnected pins")
        self._hops = QCheckBox("Draw line-hops")
        self._open_ends = QCheckBox("Mark open wire ends")
        self._junctions = QCheckBox("Draw junction dots")
        body.addWidget(self._marks)
        body.addWidget(self._hops)
        body.addWidget(self._open_ends)
        body.addWidget(self._junctions)

        # --- Preamble settings (LaTeX packages / macros) --------------------
        body.addWidget(_make_separator())
        body.addWidget(_make_section_label("LaTeX preamble"))

        self._siunitx = QCheckBox("SI units (siunitx)")
        body.addWidget(self._siunitx)

        body.addWidget(_make_section_label("Custom preamble"))
        self._preamble = _PreambleEdit()
        self._preamble.setPlaceholderText(
            "\\usepackage{...}\n\\ctikzset{...}\n\\newcommand{...}"
        )
        self._preamble.setFixedHeight(96)
        body.addWidget(self._preamble)

        body.addStretch(1)
        scroll.setWidget(content)
        self._apply_scroll_style()

        self._voltage.currentIndexChanged.connect(self._on_change)
        self._current.currentIndexChanged.connect(self._on_change)
        self._diode.valueChanged.connect(self._on_change)
        for combo in self._style_combos.values():
            combo.currentIndexChanged.connect(self._on_change)
        self._siunitx.toggled.connect(self._on_change)
        self._marks.toggled.connect(self._on_change)
        self._hops.toggled.connect(self._on_change)
        self._open_ends.toggled.connect(self._on_change)
        self._junctions.toggled.connect(self._on_change)
        # Commit free-form preamble edits when focus leaves the editor, like the
        # other text fields in the inspector (avoids an undo step per keystroke).
        self._preamble.committed.connect(self._on_change)

    def _apply_scroll_style(self) -> None:
        """Transparent body + themed scrollbar, mirroring PropertiesPanel (no
        stylesheet on the scroll area/content, which would squish the native
        controls). Re-applied on a theme swap so the scrollbar colours follow."""
        for w in (self._scroll, self._scroll.viewport(), self._content):
            w.setAutoFillBackground(False)
        self._scroll.verticalScrollBar().setStyleSheet(theme.scrollbar_qss())
        self._scroll.horizontalScrollBar().setStyleSheet(theme.scrollbar_qss())

    def _style_combo(self) -> QComboBox:
        combo = QComboBox()
        for style in LABEL_STYLES:
            combo.addItem(_STYLE_LABELS.get(style, style), style)
        return combo

    def set_scene(self, scene: SchematicScene) -> None:
        self._scene = scene
        self.refresh()

    def refresh(self) -> None:
        """Reload the combos from the current document (e.g. after New/Open)."""
        if self._scene is None:
            return
        sch = self._scene.schematic
        for combo, value in ((self._voltage, sch.voltage_style),
                             (self._current, sch.current_style)):
            combo.blockSignals(True)
            idx = combo.findData(value if value in LABEL_STYLES else "american")
            combo.setCurrentIndex(max(0, idx))
            combo.blockSignals(False)
        self._siunitx.blockSignals(True)
        self._siunitx.setChecked(sch.siunitx)
        self._siunitx.blockSignals(False)
        for chk, val in ((self._marks, sch.mark_unconnected_pins),
                         (self._hops, sch.line_hops),
                         (self._open_ends, sch.mark_open_ends),
                         (self._junctions, sch.mark_junctions)):
            chk.blockSignals(True)
            chk.setChecked(val)
            chk.blockSignals(False)
        self._diode.blockSignals(True)
        self._diode.setValue(sch.diode_scale)
        self._diode.blockSignals(False)
        if self._style_combos:
            from app.components import library as _lib
            for axis, combo in self._style_combos.items():
                combo.blockSignals(True)
                combo.setCurrentIndex(max(0, combo.findData(
                    _lib.style_value(axis, sch.symbol_style))))
                combo.blockSignals(False)
        # Only reset the editor text when it actually differs, so reloading the
        # document mid-edit does not move the user's cursor.
        if self._preamble.toPlainText() != sch.preamble:
            self._preamble.setPlainText(sch.preamble)

    def apply_theme(self) -> None:
        _reink_themed_labels(self)
        self._apply_scroll_style()

    def _edit_defaults(self):
        from app.ui.document_style import DocumentStyleDialog

        if self._scene is None:
            return
        sch = self._scene.schematic
        dialog = DocumentStyleDialog(sch.symbol_style, sch.diode_scale, self)
        if dialog.exec():
            self._on_change(defaults=dialog.result_style())
            self.refresh()

    def _on_change(self, *, defaults=None) -> None:
        if self._scene is None:
            return
        from app.components import library as _lib
        sch = self._scene.schematic
        voltage = self._voltage.currentData()
        current = self._current.currentData()
        siunitx = self._siunitx.isChecked()
        preamble = self._preamble.toPlainText()
        marks = self._marks.isChecked()
        hops = self._hops.isChecked()
        open_ends = self._open_ends.isChecked()
        junctions = self._junctions.isChecked()
        diode = round(self._diode.value(), 6)
        # Non-default values only (a value == its axis default is dropped), so an
        # all-american document keeps an empty map — matching the stored convention.
        source = sch.symbol_style if defaults is None else defaults
        symbol_style = {key: value for key, value in source.items() if key not in self._style_combos}
        for axis, combo in self._style_combos.items():
            value = combo.currentData()
            inherited = _lib.style_value(axis, symbol_style)
            if value != inherited and (defaults is None or axis in source):
                symbol_style[axis] = value
        if (voltage == sch.voltage_style and current == sch.current_style
                and siunitx == sch.siunitx and preamble == sch.preamble
                and symbol_style == sch.symbol_style
                and marks == sch.mark_unconnected_pins and hops == sch.line_hops
                and open_ends == sch.mark_open_ends
                and junctions == sch.mark_junctions
                and diode == round(sch.diode_scale, 6)):
            return
        # Undoable, like every other edit: route through the scene's stack (so
        # Ctrl+Z reverts it and the modified-state tracking sees it) instead of
        # mutating the schematic directly.
        self._scene._push(SetDocumentPropertiesCommand(
            new_voltage=voltage,
            new_current=current,
            old_voltage=sch.voltage_style,
            old_current=sch.current_style,
            new_siunitx=siunitx,
            old_siunitx=sch.siunitx,
            new_preamble=preamble,
            old_preamble=sch.preamble,
            new_symbol_style=symbol_style,
            old_symbol_style=dict(sch.symbol_style),
            new_mark_unconnected_pins=marks,
            old_mark_unconnected_pins=sch.mark_unconnected_pins,
            new_line_hops=hops,
            old_line_hops=sch.line_hops,
            new_mark_open_ends=open_ends,
            old_mark_open_ends=sch.mark_open_ends,
            new_mark_junctions=junctions,
            old_mark_junctions=sch.mark_junctions,
            new_diode_scale=diode,
            old_diode_scale=sch.diode_scale,
        ))
        self.document_changed.emit()


# ---------------------------------------------------------------------------
# Outer container
# ---------------------------------------------------------------------------

class PropertiesPanel(QWidget):
    """
    Right-panel properties editor (spec §10.3).

    Header label + a scrollable column of capability sections.  On selection the
    sections that apply to the component are bound (shown) and the rest unbound
    (hidden); see module docstring for the section → applicability map.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(_PANEL_WIDTH)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)

        self._scene: SchematicScene | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(6)

        self._header = QLabel("No selection")
        self._header.setObjectName("headerLabel")
        self._header.setStyleSheet(
            f"font-weight: bold; font-size: 13px; color: {theme.TEXT};"
        )
        self._header.setWordWrap(True)
        outer.addWidget(self._header)

        outer.addWidget(_make_separator())

        # Scrollable column of sections. The QScrollArea otherwise paints an
        # opaque `Base` fill (white on the native style) for its viewport, which
        # reads as a distinct inset box; we keep it "clear" (the Document tab uses
        # the same transparent-scroll treatment). We make the viewport
        # and content transparent and theme the scrollbar — but **without a
        # stylesheet on the scroll area or its content**: a stylesheet on any
        # ancestor switches the whole descendant subtree to Qt's stylesheet
        # rendering, which draws the form controls compact/non-native (they look
        # squished). Object-name scoping does NOT prevent that — the mere presence
        # of the sheet does it. So transparency comes from autoFillBackground and
        # the scrollbar is themed on the scrollbar widget itself (_apply_scroll_style).
        scroll = QScrollArea()
        self._scroll = scroll
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.viewport().setObjectName("inspViewport")
        outer.addWidget(scroll)

        content = QWidget()
        self._content = content
        content.setObjectName("inspContent")
        col = QVBoxLayout(content)
        # Reserve room on the right so the vertical scrollbar never overlaps the
        # section fields (macOS overlay scrollbars float over the content).
        col.setContentsMargins(0, 0, 10, 0)
        col.setSpacing(6)

        # Ordered section list — order is the visual order in the panel.
        self._sections: list[InspectorSection] = [
            OptionsSection(),
            PathOptionsSection(),
            NativeSymbolSection(),
            BlockParametersSection(),
            NodeTextSection(),
            NodePlacementSection(),
            NodeSizeSection(),
            PathLengthSection(),
            TextContentSection(),
            BipoleLabelSection(),
            LabelColorSection(),
            RectangleTextSection(),
            VariantSection(),
            SevenSegmentSection(),
            ParamSection(),
            FontSection(),
            ArcSection(),
            ResistorSection(),
            FillBorderSection(),
            WireConnectionsSection(),
            StrokeWidthSection(),
            TransformSection(),
            LayerSection(),
        ]
        for sec in self._sections:
            col.addWidget(sec)

        # Wire inspector — managed separately (wires are not Components).
        self._wire_section = WireStyleSection()
        col.addWidget(self._wire_section)

        col.addStretch(1)
        scroll.setWidget(content)
        self._apply_scroll_style()

    def _apply_scroll_style(self) -> None:
        """Theme the scrollbar and make the body transparent (so it shows the tab
        pane like the Document tab) **without putting a stylesheet on the scroll
        area or its content** — a stylesheet on any ancestor of the form controls
        forces them into Qt's compact stylesheet rendering (they look squished).
        So: transparency via ``autoFillBackground(False)``, and the scrollbar
        styled on the scrollbar widget itself. Re-applied on a theme swap so the
        scrollbar colours follow."""
        for w in (self._scroll, self._scroll.viewport(), self._content):
            w.setAutoFillBackground(False)
        self._scroll.verticalScrollBar().setStyleSheet(theme.scrollbar_qss())
        self._scroll.horizontalScrollBar().setStyleSheet(theme.scrollbar_qss())

    def set_scene(self, scene: SchematicScene) -> None:
        self._scene = scene

    def flush_pending_edits(self) -> None:
        """Commit every section's pending debounced edit immediately.

        Called by MainWindow before save / export / the unsaved-changes check so
        an edit typed within the debounce window is never lost or serialised
        stale (§10.3).
        """
        for sec in self._sections:
            sec.flush_pending_edits()
        self._wire_section.flush_pending_edits()

    def apply_theme(self) -> None:
        """Re-ink the inspector's themed text and refresh the scroll style for a
        light/dark swap (called by MainWindow._apply_theme)."""
        _reink_themed_labels(self)
        self._apply_scroll_style()

    def show_component(self, comp_id: str) -> None:
        """Bind every section that applies to the selected component; hide the rest."""
        comp = None
        if self._scene is not None:
            comp = next(
                (c for c in self._scene.schematic.components if c.id == comp_id), None
            )
        if comp is None or self._scene is None:
            self.clear()
            return

        self._wire_section.unbind()
        defn = REGISTRY[comp.kind]
        self._header.setText(f"{defn.display_name}\n({comp.kind})")

        first_visible = True
        for sec in self._sections:
            applies = (sec.applies_to(comp, self._scene) if isinstance(sec, FillBorderSection)
                       else sec.applies_to(comp))
            if applies:
                sec.bind(comp, self._scene)
                sec.set_top_separator_visible(not first_visible)
                first_visible = False
            else:
                sec.unbind()

    def show_components(self, comp_ids: list[str]) -> None:
        """Bind the inspector to several selected components; edits hit them all.

        Two cases, both editing every selected component as one undo step (see
        ``InspectorSection._apply``):

        * **Same kind** — every section that applies to the kind is shown, so the
          full per-kind editor is available across the selection.
        * **Mixed kinds** (e.g. a resistor + a capacitor) — only the *shared*,
          kind-independent capability sections (``multi_kind_safe``: font,
          fill/border, stroke, rotation, layer) are shown, and only those that
          apply to **every** selected component. Kind-specific sections (options,
          labels, variants, param count) are suppressed because their value has a
          different meaning per kind.

        Widgets load from the first component as the representative. Falls back to
        a count-only view if the scene/components are unavailable, or for a mixed
        selection that shares no editable capability.
        """
        if self._scene is None:
            self.clear()
            return
        by_id = {c.id: c for c in self._scene.schematic.components}
        comps = [by_id[cid] for cid in comp_ids if cid in by_id]
        if len(comps) < 2:
            self.show_multi_select(len(comp_ids))
            return

        kinds = {c.kind for c in comps}
        same_kind = len(kinds) == 1

        def applicable(sec: InspectorSection) -> bool:
            if isinstance(sec, FillBorderSection):
                return any(sec.applies_to(c, self._scene) for c in comps)
            if same_kind:
                return sec.applies_to(comps[0])
            return sec.multi_kind_safe and all(sec.applies_to(c) for c in comps)

        # A mixed selection with no shared capability has nothing to edit.
        if not same_kind and not any(applicable(sec) for sec in self._sections):
            self.show_multi_select(len(comps))
            return

        self._wire_section.unbind()
        if same_kind:
            defn = REGISTRY[comps[0].kind]
            self._header.setText(
                f"{len(comps)} × {defn.display_name}\n({comps[0].kind})"
            )
        else:
            self._header.setText(
                f"{len(comps)} items selected\n({len(kinds)} types — shared properties)"
            )

        first_visible = True
        for sec in self._sections:
            if applicable(sec):
                sec.bind_multi(comps, self._scene)
                sec.set_top_separator_visible(not first_visible)
                first_visible = False
            else:
                sec.unbind()

    def show_wire(self, wire_id: str) -> None:
        """Bind the wire-style inspector for the selected wire."""
        wire = None
        if self._scene is not None:
            wire = next(
                (w for w in self._scene.schematic.wires if w.id == wire_id), None
            )
        if wire is None or self._scene is None:
            self.clear()
            return
        for sec in self._sections:
            sec.unbind()
        self._header.setText("Wire")
        self._wire_section.bind_wire(wire, self._scene)

    def show_wires(self, wire_ids: list[str]) -> None:
        """Bind the wire-style inspector to several selected wires; an edit applies
        to all of them as one undo step. Widgets load from the first wire."""
        if self._scene is None:
            self.clear()
            return
        by_id = {w.id: w for w in self._scene.schematic.wires}
        wires = [by_id[wid] for wid in wire_ids if wid in by_id]
        if len(wires) < 2:
            self.show_multi_select(len(wire_ids))
            return
        for sec in self._sections:
            sec.unbind()
        self._header.setText(f"{len(wires)} wires selected")
        self._wire_section.bind_wires(wires, self._scene)

    def clear(self) -> None:
        """Show 'No selection' state."""
        self._header.setText("No selection")
        for sec in self._sections:
            sec.unbind()
        self._wire_section.unbind()

    def show_multi_select(self, count: int) -> None:
        self._header.setText(f"{count} items selected")
        for sec in self._sections:
            sec.unbind()
        self._wire_section.unbind()
