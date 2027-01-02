"""
Canvas items — one QGraphicsItem subclass per component type.

Symbols are **not** hand-drawn.  Each component's geometry is translated from
the CircuiTikZ SVG export recorded in ``components/geometry.json``
(see :mod:`app.canvas.svgsym`).  The base :class:`ComponentItem` strokes/fills
the translated :class:`QPainterPath` set; subclasses exist only to provide the
per-``kind`` identity required by :data:`ITEM_CLASSES`, plus any extra terminal
lead stubs needed where a multi-terminal symbol's drawn terminals do not sit
exactly on the registry pin grid points.

Every ComponentItem:
  • Stores a reference to the Component data-model object.
  • Implements boundingRect() from the ComponentDef bbox x GRID_PX.
  • Implements paint() by stroking/filling the SVG-derived QPainterPaths.
  • Draws pin indicator dots at every PinDef offset.
  • Adjusts pen/brush color for normal / selected / hover / ghost states.
  • Renders component labels as typeset math (vector, via app.preview.mathrender),
    placed per-slot on conventional sides; raw text is the fallback (see §5.8).

ITEM_CLASSES at the bottom of this module is registered into
app.components.registry.ITEM_CLASSES so the rest of the application can map a
component kind to its item class without importing Qt everywhere.
"""

from __future__ import annotations

import math
import re

from dataclasses import replace
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPolygonF,
    QTransform,
)
from PySide6.QtWidgets import QGraphicsItem, QGraphicsTextItem
from shiboken6 import isValid

# Colors are read module-qualified (style.COLOR_*) so the light/dark palette
# swap in app/canvas/style.set_dark() takes effect on the next repaint.
from app.canvas import style
from app.canvas.style import (
    GRID_PX,
    LINE_W,
    LINE_W_THICK,
    OPEN_ANNOTATION_OPACITY,
    PIN_R,
    SVG_PT_PER_GU,
)
from app.canvas.svgsym import (
    body_fill_index_for_paths,
    scale_paths,
    PX_PER_PT,
    SymbolPath,
    body_fill_index,
    dash_for_pen,
    effective_color,
    is_thick,
    resistor_paths,
    passive_paths,
    geometry_paths,
    seven_segment_paths,
    symbol_paths,
)
from app.components import controls, resistors
from app.components.model import (
    LABEL_DIRECTIONS,
    RECT_TEXT_PADDING_PT,
    facing_label_anchor,
    label_anchor_for,
    label_gap_offset,
    POSITIONABLE_LABEL_KINDS,
    seven_segment_display,
    seven_segment_mask,
)
from app.components.registry import REGISTRY
from app.components.shapes import symbol_style
from app.components.style import dash_lengths, option_values, parse_tikz_rgb_color, quantity_label, rectangle_lines, shortstack_lines, stacked_lines
from app.schematic.model import HOP_ARC_RADIUS_GU, HOP_HALF_GU
from app.ui.math_edit import pair_text_cursor

if TYPE_CHECKING:
    from app.components.model import BipoleComponent, Component, DrawingComponent, TextNodeComponent


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _pen(color: str, width: float, style: Qt.PenStyle = Qt.SolidLine) -> QPen:
    p = QPen(QColor(color))
    p.setWidthF(width)
    p.setStyle(style)
    p.setCapStyle(Qt.RoundCap)
    p.setJoinStyle(Qt.RoundJoin)
    return p


#: Line-hop geometry in pixels (shared GU source with the LaTeX generator). The
#: hump radius matches the CircuiTikZ ``jump crossing`` arc; ``HOP_HALF_PX`` is
#: the half-width out to its anchors (used only for bounding-box margins).
HOP_R: float = HOP_ARC_RADIUS_GU * GRID_PX
HOP_HALF_PX: float = HOP_HALF_GU * GRID_PX

#: Pixels per SVG point — the symbol geometry's coordinate scale.  ``LINE_W`` and
#: ``LINE_W_THICK`` equal 0.3985·_PX_PER_PT and 0.797·_PX_PER_PT, so the binary
#: thin/thick model already matches a *proportional* stroke at the two common
#: CircuiTikZ widths.  Paths thicker than ``_TRUE_WIDTH_MIN_PT`` (well above the
#: 0.797 pt "thick" body stroke — e.g. the seven-segment spines, cute-switch
#: contacts, battery/source bars) are drawn at their *true* proportional width so
#: they read like the compiled figure instead of being thinned to the body weight.
_PX_PER_PT: float = GRID_PX / SVG_PT_PER_GU
_TRUE_WIDTH_MIN_PT: float = 1.0


def _stroke_px(stroke_width_pt: float, lw_scale: float = 1.0) -> float:
    """Canvas pen width (px) for an SVG stroke of *stroke_width_pt*.

    The two common CircuiTikZ widths (~0.3985 / ~0.797 pt) map to
    ``LINE_W`` / ``LINE_W_THICK`` — which equal those widths scaled by
    ``_PX_PER_PT``, so this is already proportional there.  Art genuinely thicker
    than ``_TRUE_WIDTH_MIN_PT`` (seven-segment spines, cute-switch contacts,
    battery/source bars) keeps its *true* proportional width instead of being
    thinned to the body weight.  ``lw_scale`` is the per-component line-width
    multiplier (relative to the 0.4 pt default)."""
    if stroke_width_pt > _TRUE_WIDTH_MIN_PT:
        return stroke_width_pt * _PX_PER_PT * lw_scale
    return (LINE_W_THICK if is_thick(stroke_width_pt) else LINE_W) * lw_scale
#: Cubic-Bezier control-point offset that makes one cubic approximate a 180°
#: bump whose apex reaches exactly the radius (3/4 · 4/3 = 1).
_HOP_KAPPA: float = 4.0 / 3.0


def _append_hop_bump(
    path: QPainterPath,
    center: QPointF,
    along: QPointF,
    bulge: QPointF,
    r: float,
) -> None:
    """Append a semicircular bump to *path*, centred at *center*.

    *along* is the unit travel direction along the segment; *bulge* the unit
    perpendicular the bump arcs toward. The path's current point must already be
    at ``center - r·along``; on return it is at ``center + r·along``. The bump is
    one cubic Bézier whose apex reaches exactly *r* on the *bulge* side, so no
    Qt arc-angle bookkeeping (and its y-down sign traps) is involved.
    """
    p0 = QPointF(center.x() - r * along.x(), center.y() - r * along.y())
    p3 = QPointF(center.x() + r * along.x(), center.y() + r * along.y())
    c1 = QPointF(p0.x() + _HOP_KAPPA * r * bulge.x(), p0.y() + _HOP_KAPPA * r * bulge.y())
    c2 = QPointF(p3.x() + _HOP_KAPPA * r * bulge.x(), p3.y() + _HOP_KAPPA * r * bulge.y())
    path.lineTo(p0)
    path.cubicTo(c1, c2, p3)


def _hop_normal(orientation: str) -> QPointF:
    diagonal = math.sqrt(0.5)
    return {"h": QPointF(0, -1), "v": QPointF(-1, 0),
            "d": QPointF(diagonal, -diagonal), "u": QPointF(-diagonal, -diagonal)}[orientation]


def _gap_axis(hop) -> QPointF:
    normal = _hop_normal(hop.orientation)
    if not hop.oblique:
        return normal
    crossed = _hop_normal(hop.crossed_orientation)
    axis = QPointF(-crossed.y(), crossed.x())
    return axis if QPointF.dotProduct(axis, normal) > 0 else -axis


def _polyline_with_hops(pts: list[QPointF], hops: list, gaps=()) -> QPainterPath:
    """A polyline through *pts* (px) with a semicircular bump at each hop.

    *hops* is a list of objects carrying a ``.point`` (GU). Each is matched to
    the segment it lies on by coordinate,
    so hops that don't fall on the polyline are ignored — letting callers feed
    committed *or* live-preview geometry with the same hop list. Bumps bulge up
    over a horizontal segment and left over a vertical one, matching the
    CircuiTikZ ``jump crossing``. Diagonal bumps follow the rotated normal. Shared by
    :class:`WireItem` and :class:`WirePreviewItem`.
    """
    path = QPainterPath()
    if not pts:
        return path
    path.moveTo(pts[0])
    decorations = {QPointF(h.point[0] * GRID_PX, h.point[1] * GRID_PX).toTuple(): (h, False) for h in hops}
    decorations.update({(h.point[0] * GRID_PX, h.point[1] * GRID_PX): (h, True) for h in gaps})
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        length = math.hypot(b.x() - a.x(), b.y() - a.y())
        if not length:
            continue
        along = (b - a) / length
        seg = []
        for hx, hy in decorations:
            center = QPointF(hx, hy)
            delta = center - a
            distance = QPointF.dotProduct(delta, along)
            if (0 < distance < length and
                    abs(delta.x() * along.y() - delta.y() * along.x()) < 1e-4):
                seg.append(center)
        seg.sort(key=lambda p: QPointF.dotProduct(p - a, along))
        # Clamp each bump's radius so it never overruns a neighbour/endpoint.
        stops = [a] + seg + [b]
        for k, c in enumerate(seg):
            prev, nxt = stops[k], stops[k + 2]
            gap = min(QPointF.dotProduct(c - prev, along), QPointF.dotProduct(nxt - c, along))
            hop, crossed = decorations[c.toTuple()]
            half = min(hop.half_width * GRID_PX, 0.95 * gap)
            if crossed:
                start, end = ((0.5, 0.3) if hop.mode == "jump" else (0.1, -0.1))
                cross_axis = _gap_axis(hop)
                before, after = c + cross_axis * (half * start), c + cross_axis * (half * end)
                if along.x() * cross_axis.x() + along.y() * cross_axis.y() > 0:
                    before, after = after, before
                path.lineTo(before)
                path.moveTo(after)
            elif hop.mode == "jump":
                _append_hop_bump(path, c, along, _hop_normal(hop.orientation), 0.4 * half)
        path.lineTo(b)
    return path


# ---------------------------------------------------------------------------
# Label child item
# ---------------------------------------------------------------------------

# LaTeX points per grid unit (1 GU = 1 cm). Canvas pixels = pt * GRID_PX / this.
_PT_PER_GU = 28.35

# Vector-math rendering: mathrender returns paths in LaTeX pt at TEMPLATE_PT
# (10 pt).  Multiply by _VEC_SCALE to convert pt -> canvas px (same factor that
# sizes label QFonts), then by font_size/_VEC_TEMPLATE_PT for the actual size.
_VEC_SCALE = GRID_PX / _PT_PER_GU
_VEC_TEMPLATE_PT = 10.0

# Z-value applied to the edited item's parent while in-place LaTeX editing is
# active, so the editor (and its solid backdrop) floats above all other items.
_EDIT_Z = 10_000.0

# Options-label sizing. The label is sized in canvas *pixels* derived from a
# LaTeX point size the same way text-node fonts are (see _fonted_qfont), so the
# on-canvas label matches the proportions of the compiled output rather than
# rendering at a small fixed point size.
_LABEL_FONT_PT = 10.0
_LABEL_FONT_PX = max(1, round(_LABEL_FONT_PT * GRID_PX / _PT_PER_GU))  # ≈ 21 px
_LABEL_LINE_H = _LABEL_FONT_PX + 4   # px height per label row (font + leading)
_LABEL_GAP = 8       # px gap between bbox top edge and bottom of label block
# Padding (px) of the opaque backdrop drawn behind axis-centred labels so the
# annotation line does not appear to run into the text.
_LABEL_BG_PAD = 3.0
# Voltage sources: CircuiTikZ draws these with its source convention, so their
# default (unsuffixed) `v=` label sits on the opposite side from passives (see
# ComponentItem._slot_direction) and their `i=` arrow rides the *entry* lead, not
# the exit lead (see mathrender.current_arrow_placement).  Current sources follow
# the passive defaults and are NOT listed.  Mostly derived from the library (a
# Sources-category symbol whose CircuiTikZ keyword names it a *voltage* source);
# the extras are the voltage-like symbols whose keyword doesn't say so, confirmed
# by compiling each Sources symbol with `v=` and `i=`.
_VOLTAGE_SOURCE_KINDS = frozenset(
    k for k, d in REGISTRY.items()
    if d.category == "Sources" and "voltage" in d.tikz_keyword.lower()
) | frozenset({
    "battery", "battery1", "battery2", "baertty", "dcvsource", "esource",
    "vsourcetri", "pvsource", "pvmodule", "empty controlled source",
})

# Bodyless components: a current (`i=`) arrow is centred on the wire's midpoint
# (like CircuiTikZ) rather than ridden out on the exit lead, since there is no
# body in the middle to clear. ``open`` also centres its label; ``short`` does not.
_CURRENT_CENTERED_KINDS = frozenset({"short", "open"})

# Terminal-marker components (the "Terminals" category: circ/ocirc, diamond/square
# poles, the inversion dot) ARE the connection point, so a pin marker over them is
# redundant and just hides the symbol. We suppress the marker for every such kind
# (the pin still exists for wiring/snapping — only its red indicator is omitted).
# Single source is the Qt-free model predicate (also drives grab-not-wire, the
# placement magnet, and move-follow behaviour).
from app.schematic.model import is_terminal_marker as _is_terminal_marker  # noqa: E402

# Annotation decoration geometry (canvas px) — the CircuiTikZ-style ± signs and
# direction arrows drawn alongside the v=/i= text labels (§5.8). Sizes are in
# screen pixels (the decoration is counter-rotated so ± glyphs stay upright).
_SIGN_LEN = 8.0          # arm length of a drawn + / - glyph
# ± glyph and arrow-shaft strokes track the wire width so they read at the same
# weight as CircuiTikZ's annotations (base line width), not bolder.
_SIGN_STROKE = LINE_W    # ± glyph stroke width
_SIGN_OFFSET = 7.0       # ± glyph clearance off the body, toward the label side
_SIGN_INSET = 0.80       # ± glyphs sit at ±inset·half-span (just inside the pins)
_ARROW_STROKE = LINE_W   # voltage arrow shaft width
_ARROW_HEAD = 8.0        # arrowhead length (european voltage arrow)
_ARROW_HEAD_W = 6.0      # arrowhead full width
# The current (`i=`) arrowhead is drawn larger than the voltage arrow to match
# CircuiTikZ's prominent current-flow arrow.
_CUR_ARROW_HEAD = 13.0   # current arrowhead length
_CUR_ARROW_HEAD_W = 11.0 # current arrowhead full width
_ARROW_SPAN = 0.62       # voltage arrow shaft spans ±span·half-length about centre
# Perpendicular band the european-voltage arrow reserves between the body and its
# text label so the two never overlap.
_DEC_BAND = 13.0
# Current (`i=`) annotation — drawn as a bare arrowHEAD on the wire near the exit
# (second-pin) lead, pointing toward pin1 (the current direction). Only the head
# is drawn (no shaft), so the arrow never overlaps the component body; the value
# label is centred directly over the head. _CUR_ARROW_TIP is the head-tip position
# as a fraction of the half-span (0 = centre, 1 = second pin).
_CUR_ARROW_TIP = 0.82

# Fallback family lists passed to QFont.setFamilies() — Qt walks the list and
# uses the first installed face, so at least one matches on any platform.
_FONT_FAMILY_LISTS: dict[str, list[str]] = {
    "serif": ["Georgia", "Times New Roman", "Times", "DejaVu Serif"],
    "sans":  ["Arial", "Helvetica", "Liberation Sans", "DejaVu Sans"],
    "mono":  ["Courier New", "Courier", "Liberation Mono", "DejaVu Sans Mono"],
}


def _fonted_qfont(comp) -> "QFont":  # noqa: ANN001
    """Build a QFont from a FontedComponent's size/bold/italic/family.

    Font size is converted from LaTeX points to canvas pixels. An empty
    ``font_family`` means the LaTeX document default (serif / Computer Modern),
    so it falls back to the serif list to keep the canvas matching the output.
    """
    font = QFont()
    font.setPixelSize(max(1, round(comp.font_size * GRID_PX / _PT_PER_GU)))
    font.setBold(comp.font_bold)
    font.setItalic(comp.font_italic)
    families = _FONT_FAMILY_LISTS.get(comp.font_family or "serif")
    if families:
        font.setFamilies(families)
    return font


class LabelTextItem(QGraphicsTextItem):
    """In-place editor for a component's raw options string (e.g. ``l=$R_1$``).

    Display of labels is handled by :class:`_SlotLabel` (typeset math, §5.8);
    this item is shown only while editing.  Call :meth:`begin_edit` to activate
    editing; it commits via its callback on focus-loss, Enter, or Return, and
    Escape cancels.  While editing it paints a solid backdrop (see :meth:`paint`)
    and is not draggable.

    (The drag-move and vector-display code below is retained but dormant: the
    item is no longer movable, and slot display lives in :class:`_SlotLabel`.)
    """

    def __init__(self, parent: "ComponentItem") -> None:
        super().__init__(parent)
        self._editing = False
        self._hovered = False
        self._saved_text: str = ""
        self._commit_cb = None  # callable(text: str) -> None
        self._end_cb = None     # callable() -> None, fired when editing ends
        self._move_cb = None    # callable(QPointF) -> None
        self._drag_origin: QPointF | None = None  # pos at mouse-press
        self._saved_parent_z: float | None = None  # parent z restored after edit
        # Vector-math preview: rendered QPainterPath (pt units) for the current
        # displayable fragment, painted instead of raw text when not editing.
        self._vec_path: QPainterPath | None = None
        self._vec_fragment: str | None = None

        self.setTextInteractionFlags(Qt.NoTextInteraction)
        self.setFlag(QGraphicsItem.ItemIsSelectable, False)
        self.setFlag(QGraphicsItem.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges, True)
        self.setAcceptHoverEvents(True)
        f = self.font()
        f.setPixelSize(_LABEL_FONT_PX)
        self.setFont(f)
        self.setDefaultTextColor(QColor(style.COLOR_NORMAL))

    def set_commit_callback(self, cb) -> None:  # noqa: ANN001
        self._commit_cb = cb

    def set_end_callback(self, cb) -> None:  # noqa: ANN001
        """Set a callback fired whenever editing ends (commit *or* cancel)."""
        self._end_cb = cb

    def set_move_callback(self, cb) -> None:  # noqa: ANN001
        """Set callback fired with the final QPointF position after a drag."""
        self._move_cb = cb

    @property
    def is_editing(self) -> bool:
        return self._editing

    def begin_edit(self) -> None:
        """Activate the text editor, selecting all existing text."""
        self._saved_text = self.toPlainText()
        self._editing = True
        # Float the whole component (and this editor) above other items so the
        # editor's solid backdrop isn't painted over by overlapping elements.
        parent = self.parentItem()
        if parent is not None:
            self._saved_parent_z = parent.zValue()
            parent.setZValue(_EDIT_Z)
        self._apply_text_color()
        self.setTextInteractionFlags(Qt.TextEditorInteraction)
        self.setFocus(Qt.MouseFocusReason)
        cursor = self.textCursor()
        cursor.select(cursor.SelectionType.Document)
        self.setTextCursor(cursor)

    def end_edit(self, commit: bool = True) -> None:
        """Deactivate editing, optionally committing the new text."""
        if not self._editing:
            return
        self._editing = False
        new_text = self.toPlainText().strip()
        self.setTextInteractionFlags(Qt.NoTextInteraction)
        self.clearFocus()
        parent = self.parentItem()
        if parent is not None and self._saved_parent_z is not None:
            parent.setZValue(self._saved_parent_z)
        self._saved_parent_z = None
        self._apply_text_color()
        if commit:
            if self._commit_cb is not None:
                self._commit_cb(new_text)
        else:
            self.setPlainText(self._saved_text)
        if self._end_cb is not None:
            self._end_cb()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self.end_edit(commit=True)
        super().focusOutEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if pair_text_cursor(self, event.text()):
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            # Shift+Return inserts a newline (one option per line); plain Return
            # commits.
            if event.modifiers() & Qt.ShiftModifier:
                cursor = self.textCursor()
                cursor.insertText("\n")
                self.setTextCursor(cursor)
                return
            self.end_edit(commit=True)
            return
        if event.key() == Qt.Key_Escape:
            self.end_edit(commit=False)
            return
        super().keyPressEvent(event)

    def _text_qcolor(self) -> QColor:
        """The colour for the label given current hover/edit/selection state."""
        parent = self.parentItem()
        draggable = bool(self.flags() & QGraphicsItem.ItemIsMovable)
        parent_selected = parent is not None and parent.isSelected()
        show_hover = (
            self._hovered
            and draggable
            and not parent_selected
            and not self._editing
        )
        return QColor(style.COLOR_HOVER if show_hover else style.COLOR_NORMAL)

    def _apply_text_color(self) -> None:
        """Set text colour based on current interactive/hover/edit state."""
        self.setDefaultTextColor(self._text_qcolor())
        self.update()  # repaint the vector preview if one is shown

    # ------------------------------------------------------------------
    # Vector-math preview
    # ------------------------------------------------------------------

    def request_vector(self, fragment: str) -> None:
        """Request (async) a vector render of *fragment* to show instead of raw
        text.  No-op if the same fragment is already requested or rendered."""
        fragment = (fragment or "").strip()
        if fragment == (self._vec_fragment or ""):
            return
        self._vec_fragment = fragment or None
        if not fragment:
            self.prepareGeometryChange()
            self._vec_path = None
            self.update()
            return

        from app.preview.mathrender import render_async

        def _on_done(path, frag=fragment):  # noqa: ANN001
            # The delivery is queued: this item's C++ object may have been
            # deleted (scene torn down) by the time it fires.
            if not isValid(self) or frag != (self._vec_fragment or ""):
                return  # deleted, or a newer request superseded this one
            self.prepareGeometryChange()
            self._vec_path = path
            self.update()

        render_async(fragment, _on_done)

    def retypeset(self) -> None:
        """Re-render the current fragment with the active math engine (e.g. after
        the ziamath debug preference changed).  No-op when nothing is shown."""
        frag = self._vec_fragment
        if frag:
            self._vec_fragment = None  # defeat request_vector's same-fragment guard
            self.request_vector(frag)

    def _vec_rect(self) -> QRectF:
        """Scaled bounding rect of the vector path in item coordinates."""
        r = self._vec_path.boundingRect()
        return QRectF(0.0, 0.0, r.width() * _VEC_SCALE, r.height() * _VEC_SCALE)

    def boundingRect(self) -> QRectF:  # noqa: N802
        if self._vec_path is not None and not self._editing:
            return self._vec_rect().adjusted(-2.0, -2.0, 2.0, 2.0)
        return super().boundingRect()

    def paint(self, painter, option, widget=None) -> None:  # noqa: ANN001, N802
        if self._editing:
            # Solid backdrop + border so the raw LaTeX stays readable over any
            # underlying wires, symbols, or other labels.
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setPen(_pen(style.COLOR_SELECTED, 1.0))
            painter.setBrush(QBrush(QColor(style.COLOR_LABEL_BG)))
            painter.drawRoundedRect(
                self.boundingRect().adjusted(0.5, 0.5, -0.5, -0.5), 3.0, 3.0
            )
            painter.restore()
            super().paint(painter, option, widget)
            return
        if self._vec_path is not None:
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.save()
            painter.scale(_VEC_SCALE, _VEC_SCALE)
            painter.fillPath(self._vec_path, QBrush(self._text_qcolor()))
            painter.restore()
            return
        super().paint(painter, option, widget)

    def hoverEnterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self._apply_text_color()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self._apply_text_color()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if not self._editing:
            self._drag_origin = self.pos()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        super().mouseReleaseEvent(event)
        if not self._editing and self._drag_origin is not None:
            new_pos = self.pos()
            if new_pos != self._drag_origin:
                if self._move_cb is not None:
                    self._move_cb(new_pos)
            self._drag_origin = None


# ---------------------------------------------------------------------------
# Per-side annotation label (display only)
# ---------------------------------------------------------------------------

def _reissue_vector_render(item) -> None:  # noqa: ANN001
    """Re-render *item*'s current fragment with the active math engine.

    Shared by the baseline-anchored label items (``_SlotLabel`` / ``_WireEndLabel``
    / ``_WireMidLabel``), which all hold ``_fragment``/``_path`` and a
    ``_reposition``.  Used to refresh labels after the math engine changes (e.g.
    the ziamath debug preference).  No-op when the item shows nothing.
    """
    frag = getattr(item, "_fragment", None)
    if not frag:
        return
    from app.preview.mathrender import render_async

    def _done(path, f=frag):  # noqa: ANN001
        if not isValid(item) or f != (getattr(item, "_fragment", None) or ""):
            return
        item.prepareGeometryChange()
        item._path = path
        item._reposition()
        item.update()

    render_async(frag, _done)


class _SlotLabel(QGraphicsItem):
    """Non-interactive, baseline-anchored vector render of one annotation slot.

    The parent :class:`ComponentItem` positions it on a side of the component
    body (via :meth:`configure`) and applies a counter-rotation so the text
    stays upright.  It shows nothing until its async render lands; the path is
    baseline-normalised (baseline at y=0), so siblings on the same side share a
    baseline.
    """

    def __init__(self, parent: "ComponentItem") -> None:
        super().__init__(parent)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setAcceptHoverEvents(True)
        self._path: QPainterPath | None = None
        self._fragment: str | None = None
        # Placement geometry (screen-relative to the item origin), set by the
        # parent in _layout_slots and applied once the path is known.
        self._dir = QPointF(0.0, -1.0)        # unit offset direction (screen)
        self._center_rel = QPointF(0.0, 0.0)  # comp centre, screen-rel to origin
        self._base_dist = 0.0                 # clearance from centre along _dir
        self._step = 0.0                      # stacking offset along _dir
        self._inv = QTransform()              # screen-rel -> parent-local
        self._centered = False                # centre on the axis vs. beside it
        self._label_anchor: tuple[float, float] | None = None
        self._slot_color = ""
        self._text_shift: tuple[float, float, float] | None = None
        self._opaque_bg = True                # opaque backdrop behind a centred label

    def set_opaque_background(self, opaque: bool) -> None:
        """Whether a *centred* label paints an opaque backdrop behind its text.

        On by default (so an axis-centred annotation label is legible over the
        line it sits on). Turned off for node text, which should be transparent to
        match CircuiTikZ (which draws no backdrop behind a node's ``{…}`` text)."""
        self._opaque_bg = opaque

    def retypeset(self) -> None:
        """Re-render with the active math engine (see _reissue_vector_render)."""
        _reissue_vector_render(self)

    def configure(
        self,
        fragment: str,
        direction: QPointF,
        center_rel: QPointF,
        base_dist: float,
        step: float,
        inv: QTransform,
        centered: bool = False,
        label_anchor: tuple[float, float] | None = None,
        text_shift: tuple[float, float, float] | None = None,
    ) -> None:
        """Set this slot's text and screen-space offset direction/placement.

        When ``centered`` is set the label centre is pinned to ``center_rel``
        (offset only by ``step`` for stacking), so it sits *over* the axis
        rather than clearing it by half the label's extent.

        ``text_shift`` places the text's baseline-left point at ``center_rel``,
        moved right per unit of its width and up per unit of its height and depth
        (``ComponentDef.inline_text``).
        """
        self._dir = direction
        self._center_rel = center_rel
        self._base_dist = base_dist
        self._step = step
        self._inv = inv
        self._centered = centered
        self._label_anchor = label_anchor
        self._text_shift = text_shift
        if fragment != (self._fragment or ""):
            self._fragment = fragment or None
            if not fragment:
                self.prepareGeometryChange()
                self._path = None
            else:
                from app.preview.mathrender import render_async

                def _done(path, frag=fragment):  # noqa: ANN001
                    if not isValid(self) or frag != (self._fragment or ""):
                        return
                    self.prepareGeometryChange()
                    self._path = path
                    self._reposition()
                    self.update()

                from app.preview import mathrender
                if (lines := shortstack_lines(fragment)) and mathrender._active_engine() == "ziamath":
                    mathrender.render_lines_async(lines, "center", _done)
                elif fragment.startswith(r"\begin{tabular}") and mathrender._active_engine() == "ziamath":
                    align = fragment.split("@{}")[1]
                    content = fragment.split("@{}}", 1)[1].split(r"\end{tabular}")[0]
                    mathrender.render_lines_async(content.split(r"\\{}"),
                                                  {"l": "left", "c": "center", "r": "right"}[align], _done)
                else:
                    render_async(fragment, _done)
        self._reposition()
        self.update()

    def _reposition(self) -> None:
        if self._path is None:
            return
        r = self._path.boundingRect()
        s = _VEC_SCALE
        w, h = r.width() * s, r.height() * s
        if self._label_anchor is not None:
            fx, fy = self._label_anchor
            anchor = QPointF(r.left() * s + fx * w, r.top() * s + fy * h)
            self.setPos(self._inv.map(self._center_rel - anchor))
            return
        if self._text_shift is not None:
            kw, kh, kd = self._text_shift
            height, depth = max(0.0, -r.top() * s), max(0.0, r.bottom() * s)
            self.setPos(self._inv.map(
                self._center_rel + QPointF(kw * w, -(kh * height + kd * depth))))
            return
        u = self._dir
        # Project the offset onto the label's own axes, including diagonal text.
        screen = self.transform() * self.parentItem().transform()
        local = screen.inverted()[0].map(u)
        label_half = abs(local.x()) * w / 2.0 + abs(local.y()) * h / 2.0
        # Centred labels sit on the axis (no half-extent clearance); otherwise
        # clear the body/centre by the label's half-extent plus the base gap.
        dist = self._step if self._centered else self._base_dist + label_half + self._step
        # Label centre, screen-relative to the item origin.
        cx = self._center_rel.x() + u.x() * dist
        cy = self._center_rel.y() + u.y() * dist
        # Anchor (baseline-left of the upright text) = centre - (w/2, midY).
        anchor = QPointF(cx, cy) - screen.map(r.center() * s)
        self.setPos(self._inv.map(anchor))

    def _scaled_rect(self) -> QRectF:
        """The rendered glyph bounds in item-local px (path bounds × scale)."""
        r = self._path.boundingRect()
        s = _VEC_SCALE
        return QRectF(r.left() * s, r.top() * s, r.width() * s, r.height() * s)

    def boundingRect(self) -> QRectF:  # noqa: N802
        if self._path is None:
            return QRectF()
        pad = _LABEL_BG_PAD if self._centered else 1.0
        return self._scaled_rect().adjusted(-pad, -pad, pad, pad)

    def hoverEnterEvent(self, event) -> None:  # noqa: N802
        parent = self.parentItem()
        if hasattr(parent, "_set_hovered"):
            parent._set_hovered(True)
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:  # noqa: N802
        parent = self.parentItem()
        if hasattr(parent, "_set_hovered"):
            parent._set_hovered(False)
        super().hoverLeaveEvent(event)

    def paint(self, painter, option, widget=None) -> None:  # noqa: ANN001, N802
        if self._path is None:
            return
        parent = self.parentItem()
        color = parent._label_color() if hasattr(parent, "_label_color") else QColor(style.COLOR_NORMAL)
        if self._slot_color:
            color = _resolve_tikz_color(self._slot_color)
        if (self is getattr(parent, "_node_text_item", None) and not parent.component.label_color
                and parent.component.kind != "arc"):
            color = parent._symbol_ink()
        painter.setRenderHint(QPainter.Antialiasing, True)
        # Axis-centred labels (e.g. the voltage annotation) sit on top of the
        # line, so give them an opaque backdrop with a little padding to keep
        # the line from appearing to run into the text. Node text opts out
        # (transparent, to match CircuiTikZ).
        if self._centered and self._opaque_bg and style.SHOW_EDIT_MARKS:
            painter.fillRect(
                self._scaled_rect().adjusted(
                    -_LABEL_BG_PAD, -_LABEL_BG_PAD, _LABEL_BG_PAD, _LABEL_BG_PAD
                ),
                QColor(style.COLOR_LABEL_BG),
            )
        painter.save()
        painter.scale(_VEC_SCALE, _VEC_SCALE)
        painter.fillPath(self._path, QBrush(color))
        painter.restore()


# ---------------------------------------------------------------------------
# Voltage / current decoration (display only)
# ---------------------------------------------------------------------------

class _AnnotationDecoration(QGraphicsItem):
    """CircuiTikZ-style voltage/current decoration for one annotation slot (§5.8).

    Draws, in the component's on-screen frame:

      * ``v`` (american voltage) — a ``+`` and ``−`` glyph at the two terminals
        (``+`` at the first-traversed pin, ``−`` at the second), matching the
        compiled (Y-flipped) CircuiTikZ output that the canvas mirrors.
      * ``v`` (european voltage) — a shaft+arrow alongside the body, pointing
        from the ``+`` terminal toward the ``−`` (first → second pin).
      * ``i`` (current) — a shaft+arrow along the lead axis in the traversal
        (first → second pin) direction.

    Like :class:`_SlotLabel` it is counter-rotated so the ± glyphs stay upright;
    the arrows follow the on-screen lead axis. The text value itself is rendered
    separately by the slot's :class:`_SlotLabel`, stacked just outside this
    decoration's perpendicular band.
    """

    def __init__(self, parent: "ComponentItem") -> None:
        super().__init__(parent)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self._voltage_options = {}
        self._body_half = 0
        self._mode = ""                  # "" | "v_american" | "v_european" | "current"
        self._axis = QPointF(1.0, 0.0)   # unit vector, first→second pin (screen)
        self._side = QPointF(0.0, -1.0)  # unit vector toward the annotation side
        self._half_len = 0.0             # half the on-screen terminal span
        self._perp = 0.0                 # distance from the lead axis to the glyphs
        self._reversed = False           # `<` modifier: flip current dir / v polarity
        self._centered = False           # current arrow centred on the line (open)
        self._at_entry = False           # current arrow on the entry (first-pin) lead

    def configure(
        self,
        mode: str,
        axis_unit: QPointF,
        half_len: float,
        side: QPointF,
        perp: float,
        center_rel: QPointF,
        inv: QTransform,
        reversed: bool = False,
        centered: bool = False,
        at_entry: bool = False,
    ) -> None:
        """Place this decoration. ``center_rel`` is the component centre and
        ``inv`` the screen→parent-local transform (both from ``_slot_geometry``);
        the decoration is counter-rotated and pinned at the centre, drawing its
        glyphs at screen-space offsets from there. ``reversed`` flips the current
        arrow direction / the voltage polarity (the CircuiTikZ ``<`` modifier);
        ``centered`` draws the current arrowhead at the line's midpoint (the
        ``open`` annotation) instead of out on a lead, and ``at_entry`` puts it on
        the entry lead instead of the exit lead (see ``current_arrow_placement``)."""
        self.prepareGeometryChange()
        self._mode = mode
        self._axis = axis_unit
        self._half_len = half_len
        self._side = side
        self._perp = perp
        self._reversed = reversed
        self._centered = centered
        self._at_entry = at_entry
        self._arrow_scale = 1.0
        self._along = None
        self.setTransform(inv)
        self.setPos(inv.map(center_rel))
        self.setVisible(bool(mode))
        self.update()

    def boundingRect(self) -> QRectF:  # noqa: N802
        if not self._mode:
            return QRectF()
        ext = (self._half_len + self._perp + _DEC_BAND
               + max(_ARROW_HEAD, _CUR_ARROW_HEAD) + 4.0)
        return QRectF(-ext, -ext, 2.0 * ext, 2.0 * ext)

    def _draw_plus(self, painter: QPainter, c: QPointF) -> None:
        h = _SIGN_LEN / 2.0
        painter.drawLine(QPointF(c.x() - h, c.y()), QPointF(c.x() + h, c.y()))
        painter.drawLine(QPointF(c.x(), c.y() - h), QPointF(c.x(), c.y() + h))

    def _draw_minus(self, painter: QPainter, c: QPointF) -> None:
        h = _SIGN_LEN / 2.0
        painter.drawLine(QPointF(c.x() - h, c.y()), QPointF(c.x() + h, c.y()))

    def _draw_arrowhead(self, painter: QPainter, color: QColor,
                        tip: QPointF, ux: float, uy: float, *,
                        length: float = _ARROW_HEAD,
                        width: float = _ARROW_HEAD_W) -> None:
        """Filled triangular arrowhead at *tip*, pointing along unit (ux, uy)."""
        px, py = -uy, ux  # perpendicular
        base = QPointF(tip.x() - ux * length, tip.y() - uy * length)
        hw = width / 2.0
        left = QPointF(base.x() + px * hw, base.y() + py * hw)
        right = QPointF(base.x() - px * hw, base.y() - py * hw)
        head_path = QPainterPath(tip)
        head_path.lineTo(left)
        head_path.lineTo(right)
        head_path.closeSubpath()
        painter.fillPath(head_path, QBrush(color))

    def _draw_sign(self, painter, pos, sign):
        options = self._voltage_options
        glyph = options.get("voltage/american " + sign)
        font = options.get("voltage/american font", "")
        if glyph is None and not font:
            (self._draw_plus if sign == "plus" else self._draw_minus)(painter, pos)
            return
        if glyph is None:
            glyph = "$+$" if sign == "plus" else "$-$"
        if glyph == "{}":
            return
        fragment = "{" + font + " " + glyph + "}"
        if not hasattr(self, "_signs"):
            self._signs = {}
        if fragment not in self._signs:
            from app.preview.mathrender import render_async
            self._signs[fragment] = None

            def done(path):
                if isValid(self):
                    self._signs[fragment] = path
                    self.update()

            render_async(fragment, done)
        if path := self._signs[fragment]:
            painter.save()
            painter.translate(pos)
            painter.scale(_VEC_SCALE, _VEC_SCALE)
            painter.translate(-path.boundingRect().center())
            painter.fillPath(path, painter.pen().color())
            painter.restore()

    def _draw_curved_arrow(self, painter: QPainter, color: QColor, head_color: QColor,
                           tail: QPointF, head: QPointF, ctrl: QPointF) -> None:
        """A quadratic-Bézier arc from *tail* to *head* bowing through *ctrl*, with
        a filled arrowhead at *head* tangent to the curve — CircuiTikZ's european
        voltage arrow shape."""
        pen = QPen(color)
        pen.setWidthF(_ARROW_STROKE)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        path = QPainterPath(tail)
        path.quadTo(ctrl, head)
        painter.drawPath(path)
        d = head - ctrl  # tangent at the head end
        ln = math.hypot(d.x(), d.y()) or 1.0
        self._draw_arrowhead(painter, head_color, head, d.x() / ln, d.y() / ln)

    def paint(self, painter, option, widget=None) -> None:  # noqa: ANN001, N802
        if not self._mode:
            return
        parent = self.parentItem()
        color = (parent._label_color() if hasattr(parent, "_label_color")
                 else QColor(style.COLOR_NORMAL))
        painter.setRenderHint(QPainter.Antialiasing, True)
        head_color = parent._symbol_ink() if hasattr(parent, "_symbol_ink") else color
        a, s, L = self._axis, self._side, self._half_len
        off = QPointF(s.x() * self._perp, s.y() * self._perp)

        # Voltage polarity follows the compiled (Y-flipped) CircuiTikZ output,
        # which is the canvas's visual ground truth: the `+` sits at the
        # first-traversed pin (pin0, at -axis) and the `−` at the second (pin1,
        # at +axis). The european arrow runs from `+` to `−` (pin0 → pin1).
        if self._mode == "v_american":
            pen = QPen(color)
            pen.setWidthF(_SIGN_STROKE)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            d = _SIGN_INSET * L
            if "voltage/distance from node" in self._voltage_options:
                fraction = controls.numeric(self._voltage_options, "voltage/distance from node", 0.5)
                d = L - (L - min(L, self._body_half)) * fraction
            first = QPointF(-a.x() * d + off.x(), -a.y() * d + off.y())   # first pin
            second = QPointF(a.x() * d + off.x(), a.y() * d + off.y())    # second pin
            # Default polarity: + at the first pin, − at the second. `v<` (reversed)
            # swaps them, matching CircuiTikZ.
            self._draw_sign(painter, second if self._reversed else first, "plus")
            self._draw_sign(painter, first if self._reversed else second, "minus")
        elif self._mode in ("v_european", "v_straight"):
            # CircuiTikZ draws the european voltage as a curved arc bowing toward
            # the label side, the arrowhead at the head end (toward the − terminal;
            # `v<` reverses it). The endpoints sit near the body and the arc bows
            # out to the decoration's perpendicular depth (`self._perp`) at the
            # middle.
            span = _ARROW_SPAN * L
            if "voltage/distance from node" in self._voltage_options:
                fraction = controls.numeric(self._voltage_options, "voltage/distance from node", 0.5)
                span = L - (L - min(L, self._body_half)) * fraction
            perp_end = self._perp * 0.4                 # endpoints near the body
            end_off = QPointF(s.x() * perp_end, s.y() * perp_end)
            bump_a = controls.numeric(self._voltage_options, "voltage/bump a", 1.2)
            bump_b = controls.numeric(self._voltage_options, "voltage/bump b", 1.5)
            ctrl_perp = (2.0 * self._perp - perp_end) * bump_a / 1.2 * bump_b / 1.5     # quad midpoint -> self._perp
            ctrl = QPointF(s.x() * ctrl_perp, s.y() * ctrl_perp)
            p_first = QPointF(-a.x() * span + end_off.x(), -a.y() * span + end_off.y())
            p_second = QPointF(a.x() * span + end_off.x(), a.y() * span + end_off.y())
            if self._mode == "v_straight":
                p_first, p_second = off - a * span, off + a * span
                ctrl = off
            if self._reversed:
                self._draw_curved_arrow(painter, color, head_color, p_second, p_first, ctrl)
            else:
                self._draw_curved_arrow(painter, color, head_color, p_first, p_second, ctrl)
        elif self._mode == "flow":
            sign = -1 if self._reversed else 1
            length = 0.7 * GRID_PX
            tip = off + a * (sign * length / 2)
            painter.setPen(_pen(head_color.name(), _ARROW_STROKE))
            painter.drawLine(off - a * (sign * length / 2), tip)
            self._draw_arrowhead(painter, head_color, tip, sign * a.x(), sign * a.y(),
                                 length=_ARROW_HEAD * self._arrow_scale,
                                 width=_ARROW_HEAD_W * self._arrow_scale)
        elif self._mode == "current":
            # A bare arrowhead on the wire (no shaft, so it never overlaps the
            # body). Default: near the exit lead, pointing toward the second pin.
            # _at_entry moves it to the entry lead and _reversed flips it toward
            # the first pin; the `open` annotation centres the head on the line
            # instead (_centered). The label is centred over the head (see
            # _layout_slots). The head covers the same stretch of lead whichever
            # way it points: an inward-pointing head (toward the body) has its tip
            # one head-length in from the outward tip position.
            sign = -1.0 if self._reversed else 1.0
            if self._along is not None:
                along = self._along + sign * _CUR_ARROW_HEAD * self._arrow_scale / 2
            elif self._centered:
                along = sign * _CUR_ARROW_HEAD / 2.0
            else:
                outward = -1.0 if self._at_entry else 1.0
                along = outward * _CUR_ARROW_TIP * L
                if sign != outward:
                    along -= outward * _CUR_ARROW_HEAD
            tip = QPointF(a.x() * along + off.x(), a.y() * along + off.y())
            self._draw_arrowhead(painter, head_color, tip, sign * a.x(), sign * a.y(),
                                 length=_CUR_ARROW_HEAD * self._arrow_scale, width=_CUR_ARROW_HEAD_W * self._arrow_scale)


# ---------------------------------------------------------------------------
# Base class
# ---------------------------------------------------------------------------

class ComponentItem(QGraphicsItem):
    """
    Base for all component graphics items.

    Painting is fully data-driven: the symbol geometry comes from the SVG
    geometry via :func:`app.canvas.svgsym.symbol_paths`.  Subclasses only set
    the component ``kind`` (implicitly, via the Component they wrap).

    A single child :class:`LabelTextItem` shows the component's raw options
    string (e.g. ``l=$R_1$, v=$V_s$``) above the bbox when non-empty.
    Double-clicking the label or the component body activates in-place editing.
    """

    def __init__(self, component: "Component", parent: QGraphicsItem | None = None):
        super().__init__(parent)
        self._component = component
        self._defn = REGISTRY[component.kind]

        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges, True)
        self.setAcceptHoverEvents(True)

        self._hovered = False
        self._ghost = False   # True during placement preview

        x, y = component.position
        self.setPos(x * GRID_PX, y * GRID_PX)
        # Apply rotation and optional horizontal mirror via QTransform.
        # QTransform.scale/rotate pre-multiply the coordinate system, so for a
        # *point* the operations apply in reverse of the call order: the point is
        # rotated first, then the global Flip-X (scale(-1,1)). Mirror is thus a
        # global horizontal flip of the already-rotated component — the
        # rotate-then-mirror order that component_pin_positions and the code
        # generator match, keeping a mirrored vertical bipole's terminals in place
        # (§7 Mirror).
        t = QTransform()
        if component.mirror:
            t.scale(-1.0, 1.0)
        t.rotate(component.rotation)
        self.setTransform(t)

        # Layer: every component carries a z_order (front/back). Drawing
        # annotations sit on the shared wire/component z-stack; plain circuit
        # symbols default to 0 and move only when sent to front/back.
        self.setZValue(component.z_order)

        # The LabelTextItem is now the in-place *editor* only (double-click);
        # display is handled by per-side _SlotLabel children.  It is hidden when
        # not editing and is not draggable (labels auto-place on their sides).
        self._options_item = LabelTextItem(self)
        self._options_item.setFlag(QGraphicsItem.ItemIsMovable, False)
        self._options_item.set_commit_callback(self._on_options_commit)
        self._slot_items: list[_SlotLabel] = []
        self._decoration_items: list[_AnnotationDecoration] = []
        # The node-style {…} slot text (node_text), rendered centred on the node
        # anchor. A single reusable label, hidden when there is no node text (the
        # common case, and always for path-style / ghost components). Transparent
        # backdrop, to match CircuiTikZ (no fill behind a node's {…} text).
        self._node_text_item = _SlotLabel(self)
        self._node_text_item.set_opaque_background(False)
        # A second in-place editor (alongside _options_item) for the node text,
        # opened by double-clicking the node-text label. So a node element has two
        # editable text boxes on the canvas: its options and its node text.
        self._node_text_editor = LabelTextItem(self)
        self._node_text_editor.setFlag(QGraphicsItem.ItemIsMovable, False)
        self._node_text_editor.set_commit_callback(self._on_node_text_commit)
        self._node_text_editor.set_end_callback(self._sync_options_item)
        self._sync_options_item()

    # ------------------------------------------------------------------
    # component property — setter syncs the options child item
    # ------------------------------------------------------------------

    @property
    def component(self) -> "Component":
        return self._component

    # Instance-resolved geometry/pins/bbox — identical to the registry defaults
    # for a fixed kind, but vary with the parameter value for a parametric kind
    # (logic gates).  Painting, hit-testing, and labels go through these.
    def _resolved_pins(self) -> list:
        from app.components import library
        return library.resolved_pins(self._component)

    def _instance_bbox(self) -> tuple:
        from app.components import library
        if self._component.native:
            bbox = self._component.native.bbox
            if self._component.invert and library.supports_invert(self._component):
                x0, y0, x1, y1 = bbox
                span = self._defn.default_span[0]
                return span - x1, y0, span - x0, y1
            return bbox
        nd = (library.seven_segment_record(self._component) or library.accessory_record(self._component)
              or library.param_n_data(self._component))
        bbox = tuple(nd["bbox"]) if nd else self._defn.bbox
        fixed = library.convention_kind(self._component.kind, self._document_symbol_style())
        if fixed != self._component.kind:
            from dataclasses import replace
            actual = replace(self._component, kind=fixed)
            data = library.param_n_data(actual) or library.load_library()[fixed]
            bbox = tuple(data["bbox"])
        sx, sy, _ = resistors.body_transform(self._component)
        if self._component.kind in controls.CAPACITORS | controls.INDUCTORS:
            sx, sy, _ = controls.dimensions(self._component, self._document_symbol_style().get("inductors", "american"))
        if self._component.kind not in controls.CAPACITORS | controls.INDUCTORS | resistors.KINDS:
            sx = sy = controls.class_scale(self._component)
        if (sx, sy) != (1.0, 1.0):
            x0, y0, x1, y1 = bbox
            center = self._defn.default_span[0] / 2
            bbox = (min(x0, center + (x0 - center) * sx), min(y0, y0 * sy),
                    max(x1, center + (x1 - center) * sx), max(y1, y1 * sy))
        if self._component.invert and library.supports_invert(self._component):
            x0, y0, x1, y1 = bbox
            span = self._defn.default_span[0]
            return span - x1, y0, span - x0, y1
        return bbox

    def _diode_body_scale(self) -> tuple[float, float, float, float] | None:
        """For a diode whose document ``diode_scale`` differs from the baked
        ``DIODE_SYMBOL_SCALE``, return ``(ratio, cx_px, cy_px, lead_w_px)`` to scale the
        **body** about its centre so the canvas matches the exported
        ``\\ctikzset{diodes/scale=…}``; ``None`` for non-diodes / no scene / ratio 1.

        The body is everything except the full-span axial **lead** (the widest path —
        the lead runs terminal-to-terminal *under* the body, so scaling the body about
        the lead's midpoint leaves no gap). Paths at/above ``0.9·lead_w`` are leads and
        are left unscaled; narrower paths (triangle, bar, arrows) scale by ``ratio``."""
        from app.components import library
        if self._component.native or not library.is_diode(self._component.kind):
            return None
        sc = self.scene()
        sch = getattr(sc, "schematic", None) if sc is not None else None
        doc = getattr(sch, "diode_scale", None)
        if doc is not None:
            doc = controls.numeric(self._document_symbol_style(), "diodes/scale", doc)
        if doc is None:
            return None
        ratio = float(doc) / library.DIODE_SYMBOL_SCALE
        if abs(ratio - 1.0) < 1e-9:
            return None
        paths = symbol_paths(self._geometry_kind())
        if not paths:
            return None
        widths = [p.path.boundingRect().width() for p in paths]
        lead = paths[widths.index(max(widths))].path.boundingRect()
        return (ratio, lead.center().x(), lead.center().y(), max(widths))

    def _span_extension(self) -> tuple[float, float, float] | None:
        """For a **length-resized** two-terminal path symbol, return ``(half_px,
        len_px, default_len_px)`` along the local x axis, else ``None``.

        The symbol body is drawn shifted by ``half_px`` so it re-centres on the new
        midpoint, and straight stub leads bridge each pin to the (translated) symbol
        end — so the body keeps its natural size while the leads extend, matching
        CircuiTikZ's ``to[…]`` between two coordinates. ``None`` for a non-resizable
        kind, an unset/zero/natural span, or a non-horizontal axis (path symbols are
        defined horizontally; rotation is the item transform)."""
        defn = self._defn
        so = self._component.span_override
        if so is None or not defn.resizable:
            return None
        dl = defn.default_span
        if abs(dl[1]) > 1e-9 or abs(dl[0]) < 1e-9:
            return None
        l0, l = dl[0], so[0]
        if abs(l - l0) < 1e-9:
            return None
        return ((l - l0) * GRID_PX / 2.0, l * GRID_PX, l0 * GRID_PX)

    def _node_side_offset_px(self) -> tuple[float, float]:
        """Canvas render shift (scene px) for a single-terminal node's placement
        ``node_side`` (left/right/above/below): the symbol is drawn on that side of its
        coordinate, mirroring CircuiTikZ's placement key (``left`` ⇒ ``anchor=east`` ⇒
        the body sits left, its near edge touching the point). ``(0, 0)`` when no side
        is set. Only the drawing shifts; the model position (the pin, where wires
        connect) stays on the coordinate.

        The shift is measured from the **actual drawn symbol extent** (the union of its
        paths), not the registry ``bbox`` — the bbox is a loose snap bound (an ``ocirc``
        is ±0.1 GU but the visible circle is ≈0.056 GU), so using it would leave a gap
        between the symbol edge and the point. The path extent puts the near edge exactly
        on the point, matching CircuiTikZ's anchor (which lies on the shape boundary)."""
        side = getattr(self._component, "node_side", "")
        if not side:
            return (0.0, 0.0)
        rect = None
        for sym in symbol_paths(self._geometry_kind()):
            br = sym.path.boundingRect()
            rect = br if rect is None else rect.united(br)
        if rect is None or rect.isEmpty():
            return (0.0, 0.0)
        scale = controls.class_scale(self._component)
        rect = QTransform().scale(scale, scale).mapRect(rect)
        # Place the near edge of the symbol on the point (the opposite of the side).
        if side == "left":            # node sits left → its right (east) edge at point
            return (-rect.right(), 0.0)
        if side == "right":           # node sits right → its left (west) edge at point
            return (-rect.left(), 0.0)
        if side == "above":           # node sits above → its bottom (south) edge at point
            return (0.0, -rect.bottom())
        if side == "below":           # node sits below → its top (north) edge at point
            return (0.0, -rect.top())
        return (0.0, 0.0)

    def _document_symbol_style(self) -> dict:
        """The document's symbol-style map (family → value). An explicit
        ``_style_override`` wins (set by the palette so its thumbnails follow the
        document style, since a thumbnail item has no scene); otherwise read from the
        scene's schematic. Empty → all-american."""
        override = getattr(self, "_style_override", None)
        if override is not None:
            return override
        sc = self.scene()
        sch = getattr(sc, "schematic", None) if sc is not None else None
        return controls.effective_style(getattr(sch, "symbol_style", None) or {})

    def _geometry_kind(self) -> str:
        """Geometry key for this instance: kind + parametric suffix + variant suffix,
        plus the document symbol-style suffix for a style-sensitive family (§5.4)."""
        from app.components import library
        from app.canvas.svgsym import symbol_paths
        c = self._component
        if display := seven_segment_display(c):
            _, _, dot, box = display
            key = f"bare7seg:display:{dot}:{box}"
            if symbol_paths(key):
                return key
        fixed = library.convention_kind(c.kind, self._document_symbol_style())
        base = fixed + library.param_geometry_suffix(c) + library.variant_geometry_suffix(
            c.kind, library.effective_variants(c))
        axis = library.style_axis(c.kind)
        if axis:
            value = library.style_value(axis, self._document_symbol_style())
            if value != library.STYLE_DEFAULT.get(axis) and symbol_paths(f"{base}:{value}"):
                return f"{base}:{value}"
        return base

    def _multiwire_paths(self, paths):
        values = option_values(self._component.options)
        if "bipoles/multiwire/spacing" not in values or len(paths) < 2:
            return paths
        spacing = controls.numeric(values, "bipoles/multiwire/spacing", 0.05) * GRID_PX * 1.4
        count = controls.MULTIWIRES.index(self._component.kind) + 1
        slash = QPainterPath()
        for i in range(count):
            slash.moveTo(GRID_PX * 0.86 + i * spacing, GRID_PX * 0.28)
            slash.lineTo(GRID_PX + i * spacing, -GRID_PX * 0.28)
        slash.moveTo(GRID_PX * 0.86, 0)
        slash.lineTo(GRID_PX * 1.14, 0)
        return paths[:1] + (replace(paths[1], path=slash),) + paths[2:]

    def _paths_with_gate_inputs(self, paths: tuple[SymbolPath, ...]) -> tuple[SymbolPath, ...]:
        data = _library.param_n_data(self._component)
        if not data or "input_leads" not in data:
            return paths
        left = data["input_leads"][0][0] * GRID_PX
        # The two-input asset includes its leads. Replace just those strokes.
        body = []
        for symbol in paths:
            box = symbol.path.boundingRect()
            if not symbol.filled and abs(box.left() - left) < 0.05 and box.right() < 0:
                continue
            body.append(symbol)

        def strokes(segments, width: float) -> SymbolPath:
            path = QPainterPath()
            for x0, y0, x1, y1 in segments:
                path.moveTo(x0 * GRID_PX, y0 * GRID_PX)
                path.lineTo(x1 * GRID_PX, y1 * GRID_PX)
            return SymbolPath(path, width, False)

        return (strokes(data["input_leads"], 0.3985), *body,
                strokes(data["input_rack"], 0.797))

    def _gate_scale(self) -> float:
        """The body size multiplier (``Component.scale``) for a scalable kind — a
        logic gate or digital block; 1.0 for every other kind. The body is scaled
        about the placement origin (a gate's ``out`` pin, a block's centre)."""
        from app.components import library
        c = self._component
        return float(getattr(c, "scale", 1.0)) if library.is_scalable(c.kind) else 1.0

    @component.setter
    def component(self, comp: "Component") -> None:
        if self._options_item.is_editing:
            self._options_item.end_edit(commit=False)
        self.prepareGeometryChange()
        self._component = comp
        self.setZValue(comp.z_order)   # keep the canvas layer in sync (front/back)
        self._sync_options_item()

    def _on_options_commit(self, text: str) -> None:
        """Called by the LabelTextItem when the user commits an in-place edit."""
        scene = self.scene()
        if scene is not None and hasattr(scene, "edit_component_options"):
            scene.edit_component_options(
                self._component.id, self._options_from_editable(text)
            )

    def _on_node_text_commit(self, text: str) -> None:
        """Called by the node-text editor when the user commits an in-place edit.
        The node text is stored verbatim (no per-slot conversion)."""
        scene = self.scene()
        if scene is not None and hasattr(scene, "edit_component_node_text"):
            scene.edit_component_node_text(self._component.id, text)

    # Options are edited one slot per line for readability; converted to/from the
    # stored comma-separated form. TextNodeItem overrides these to identity.
    def _options_to_editable(self, options: str) -> str:
        from app.preview.mathrender import options_to_editable
        return options_to_editable(options)

    def _options_from_editable(self, text: str) -> str:
        from app.components import passives
        from app.preview.mathrender import editable_to_options

        return passives.expand_annotation(self._component.kind, editable_to_options(text))

    def _editor_center_pos(self) -> QPointF:
        """Local pos that centres the in-place editor over the component body."""
        p0, p1 = self._lead_terminals_local()
        center_local = QPointF((p0.x() + p1.x()) / 2.0, (p0.y() + p1.y()) / 2.0)
        t = self.transform()
        inv, _ = t.inverted()
        er = self._options_item.boundingRect()
        target = t.map(center_local)
        anchor = QPointF(target.x() - er.width() / 2.0, target.y() - er.height() / 2.0)
        return inv.map(anchor)

    def _label_counter_transform(self) -> QTransform:
        """Inverse of this item's own transform, so labels stay horizontal."""
        inv, _ = self.transform().inverted()
        return inv

    def apply_transform(self, t: QTransform) -> None:
        """Set this item's transform and re-lay out the labels."""
        self.setTransform(t)
        self._sync_options_item()

    def _sync_options_item(self) -> None:
        """Hide the editors (unless active) and lay out the per-side slot labels."""
        if self._options_item.is_editing or self._node_text_editor.is_editing:
            return
        self._options_item.setVisible(False)
        self._node_text_editor.setVisible(False)
        self._layout_slots()

    def _labels_centered_on_axis(self) -> bool:
        """Whether annotation labels sit *over* the lead axis instead of beside it.

        Default: labels clear the body on their conventional side.  Resizable
        annotation lines (open) override this so the label is centred on the
        middle of the line, matching where CircuiTikZ places the arrow label.
        """
        return False

    def _doc_styles(self) -> tuple[str, str]:
        """The document's (voltage_style, current_style) — `american`/`european`
        (§7.2). Defaults to american when there is no scene/schematic yet (ghosts,
        thumbnails), matching the codegen default."""
        scene = self.scene()
        sch = getattr(scene, "schematic", None) if scene is not None else None
        v = getattr(sch, "voltage_style", "american") or "american"
        i = getattr(sch, "current_style", "american") or "american"
        return v, i

    def _decoration_mode(self, key: str, centered: bool,
                         v_style: str, i_style: str) -> str:
        """The voltage decoration to draw for a non-current slot key: the american
        ± signs / european arrow for a `v=` slot, nothing otherwise. Drawn for both
        side-placed voltages and the centred `open` annotation (which shows ± at
        its terminals, like CircuiTikZ's ``to[open, v=…]``); the value label stays
        centred on the line either way. Current (`i=`) is handled directly in
        ``_layout_slots`` (its arrow is drawn even for `open`), so it never reaches
        here."""
        if key.startswith("v"):
            return "v_european" if v_style in ("european", "curved", "straight") else "v_american"
        return ""

    def _layout_slots(self) -> None:
        """Render each annotation slot on its conventional side of the body.

        Placement is perpendicular to the component's *on-screen* lead axis, so
        labels land on the correct side regardless of rotation/mirror.  Voltage
        (`v=`) and current (`i=`) slots also get a CircuiTikZ-style decoration —
        ± signs / a voltage arrow / a current arrow (:class:`_AnnotationDecoration`).

        **Node-style** components show **no** option slot labels on the canvas: their
        ``node[…]`` options are raw CircuiTikZ edited only through the inspector's
        *Node options* field, so rendering them here (alongside the node text) reads
        as clutter. Only their node text is drawn on the canvas.
        """
        from app.codegen.circuitikz import is_node_style
        from app.preview.mathrender import (
            _slot_family, current_arrow_placement, slot_fragments, slot_reversed,
        )

        if self._ghost or is_node_style(self._component.kind):
            slots = []
        else:
            slots = slot_fragments(self._component.options)
            if self._component.kind in controls.MULTIWIRES:
                count = option_values(self._component.options).get(self._component.kind)
                if count and not any(key.startswith("l") for key, _ in slots):
                    slots.append(("l", count))
        while len(self._slot_items) < len(slots):
            self._slot_items.append(_SlotLabel(self))
        while len(self._decoration_items) < len(slots):
            self._decoration_items.append(_AnnotationDecoration(self))

        geom = self._slot_geometry()
        counter = self._label_counter_transform()
        centered = self._labels_centered_on_axis()
        v_style, i_style = self._doc_styles()
        options = {**(self._component.document_style or {}), **option_values(self._component.options)}
        v_style = options.get("voltage", v_style)
        def number(name, default):
            try:
                value = float(options.get(name, default))
                return value if math.isfinite(value) else default
            except ValueError:
                return default

        arrow_scale = 16 / max(1, number("current arrow scale", 16))
        # Per-direction running "outer edge" so stacked labels never overlap: a
        # slot clears the body, but is always pushed out far enough to clear any
        # sibling already placed on the same side (so two `above` labels stack
        # instead of colliding). Current (`i=`) is the exception — it is placed
        # off-centre over the exit lead (see below), so it does not participate.
        outer_edge: dict[tuple[float, float], float] = {}
        for idx, item in enumerate(self._slot_items):
            dec = self._decoration_items[idx]
            if idx >= len(slots):
                item.configure("", geom["left"], geom["center_rel"], 0.0, 0.0, geom["inv"])
                item.setVisible(False)
                dec.configure("", geom["axis_unit"], geom["half_len"],
                              geom["left"], 0.0, geom["center_rel"], geom["inv"])
                continue

            key, latex = slots[idx]
            family = _slot_family(key)
            styling = controls.slot_style(options, family)
            item._slot_color = styling.get("text", styling.get("color", ""))
            if key.startswith(("l2", "a2")) and (lines := stacked_lines(latex)):
                align = options.get(key[:2] + " halign", "l" if family == "l" else "r")
                if align not in ("l", "c", "r"):
                    align = "l"
                latex = rf"\begin{{tabular}}{{@{{}}{align}@{{}}}}{lines[0]}\\{{}}{lines[1]}\end{{tabular}}"
            else:
                latex = quantity_label(latex)
            if family in "vif" and family + " label" in options:
                latex = options[family + " label"]
                if latex == "{}":
                    latex = ""
            if latex and styling.get("font"):
                latex = "{" + styling["font"] + " " + latex + "}"
            direction = self._slot_direction(key, geom)
            item.setTransform(counter)

            if family == "f":
                axis = geom["axis_unit"]
                half = geom["half_len"]
                before = len(key) > 2 and key[1] in "<>"
                body = min(half, self._body_half_width())
                if self._component.kind == "short":
                    start, end = -half, half
                elif before:
                    start, end = -half, -body
                else:
                    start, end = body, half
                along = start + (end - start) * number("flow/distance", 0.5)
                center = geom["center_rel"] + axis * along
                offset = number("flow/offset", 0.2) * 1.4 * GRID_PX
                item.configure(latex, direction, center, offset + _LABEL_GAP + _ARROW_HEAD_W / 2,
                               0, geom["inv"])
                item.setVisible(bool(latex))
                dec.configure("" if "no f symbols" in options else "flow", axis, half,
                              direction, offset, center, geom["inv"],
                              reversed=slot_reversed(key), at_entry=before)
                dec._arrow_scale = arrow_scale
                continue

            if family == "i":
                # CircuiTikZ draws `i=` as an arrowhead on the wire, with the label
                # centred over that head. The head sits on the thin lead (perp
                # offset 0), so the label clears the ARROWHEAD, not the component
                # body (using body half-thickness floated it above the wire). The
                # key's modifiers (and whether this is a voltage source) pick the
                # lead and direction — see current_arrow_placement; for the centred
                # `open` annotation it stays on the midpoint and only flips
                # direction (label always above the head).
                at_entry, rev = current_arrow_placement(
                    key, self._component.kind in _VOLTAGE_SOURCE_KINDS and options.get("bipole/override source vif") != "true")
                sign = -1.0 if at_entry else 1.0
                axis = geom["axis_unit"]
                # Bodyless parts (short/open) centre the arrow on the midpoint;
                # a component with a body rides the entry/exit lead.
                cur_centered = self._component.kind in _CURRENT_CENTERED_KINDS
                along = 0.0 if cur_centered else sign * _CUR_ARROW_TIP * geom["half_len"]
                if "current/distance" in options and not cur_centered:
                    fraction = number("current/distance", 0.5)
                    body = min(geom["half_len"], self._body_half_width())
                    along = (-geom["half_len"] + (geom["half_len"] - body) * fraction
                             if at_entry else body + (geom["half_len"] - body) * fraction)
                cur_center = QPointF(geom["center_rel"].x() + axis.x() * along,
                                     geom["center_rel"].y() + axis.y() * along)
                item.configure(latex, direction, cur_center,
                               _CUR_ARROW_HEAD_W / 2.0 + _LABEL_GAP, 0.0,
                               geom["inv"], False)
                item.setVisible(bool(latex))
                dec.configure("" if "no i symbols" in options else "current", geom["axis_unit"], geom["half_len"],
                              direction, 0.0, geom["center_rel"], geom["inv"],
                              reversed=rev, centered=cur_centered,
                              at_entry=at_entry)
                dec._arrow_scale = arrow_scale
                if "current/distance" in options:
                    dec._along = along
                continue

            mode = self._decoration_mode(key, centered, v_style, i_style)
            if family == "v" and "no v symbols" in options:
                mode = ""
            elif mode and v_style == "straight":
                mode = "v_straight"

            dk = (round(direction.x(), 3), round(direction.y(), 3))
            preferred = 0.0 if centered else geom["perp_thickness"] + _LABEL_GAP
            base = max(preferred, outer_edge.get(dk, 0.0))
            # A european voltage arrow reserves a perpendicular band between the
            # body and its text; american ± signs sit at the terminals (no band).
            if family in "la":
                distance = options.get("label distance" if family == "l" else "annotation distance", "0")
                if distance.endswith("pt"):
                    try:
                        base += float(distance[:-2]) * PX_PER_PT
                    except ValueError:
                        pass
                align = options.get("label/align", "smart")
                axis = geom["axis_unit"]
                if align == "rotate" or (align == "smart" and abs(axis.x() * axis.y()) > 0.3):
                    angle = math.degrees(math.atan2(axis.y(), axis.x()))
                    item.setTransform(QTransform(counter).rotate((angle + 90) % 180 - 90))
            band = _DEC_BAND if mode in ("v_european", "v_straight") else 0.0
            if mode:
                distance_key = "voltage/" + ("american" if mode == "v_american" else
                                              "straight" if mode == "v_straight" else "european") + " label distance"
                band += (number(distance_key, 1.4) - 1.4) * 0.2 * GRID_PX
            label_base = base + band
            outer_edge[dk] = label_base + _LABEL_LINE_H
            # A european voltage label sits *beside* its curved arrow, even on the
            # otherwise axis-centred `open` annotation (where an american label
            # stays centred on the line between the ± signs).
            label_centered = centered and mode not in ("v_european", "v_straight")
            if family == "v" and options.get("open voltage position") == "legacy":
                label_centered = False
                label_base = max(label_base, _LABEL_GAP)
            item.configure(latex, direction, geom["center_rel"],
                           label_base, 0.0, geom["inv"], label_centered)
            item.setVisible(bool(latex))
            if mode == "v_american":
                # `open` has no body, so the ± signs sit just off the line (at its
                # terminals); a real component clears its body's perpendicular edge.
                perp = (_SIGN_OFFSET if centered
                        else geom["perp_thickness"] + _SIGN_OFFSET)
            elif mode in ("v_european", "v_straight"):
                perp = base + band / 2.0
            if mode:
                shift = number("voltage shift", 0)
                if self._component.kind in _VOLTAGE_SOURCE_KINDS:
                    shift *= number("voltage shift sources adjust", 0.5)
                perp += (shift + number("voltage/distance from line", 0.08) - 0.08) * 1.4 * GRID_PX
                if v_style == "raised":
                    perp += 0.15 * GRID_PX
            else:
                perp = 0.0
            dec.configure(mode, geom["axis_unit"], geom["half_len"],
                          direction, perp, geom["center_rel"], geom["inv"],
                          reversed=controls.voltage_reversed(key, self._component.kind, options,
                                                             self._component.kind in _VOLTAGE_SOURCE_KINDS))
            dec._voltage_options = options
            dec._body_half = self._body_half_width()

        self._layout_notes(geom, counter, slots)
        self._layout_node_text(geom, counter)

    def _layout_notes(self, geom, counter, slots):
        if not hasattr(self, "_note_items"):
            self._note_items = []
        notes = list(controls.anchor_annotations(self._component.options)) if slots else []
        if self._component.kind in controls.INDUCTORS and not self._ghost:
            if mutual := option_values(self._component.options).get("hv mutual"):
                notes.append(("", "mutual", mutual))
        while len(self._note_items) < len(notes):
            self._note_items.append(_SlotLabel(self))
        for item in self._note_items:
            item.hide()
        for item, (key, target, text) in zip(self._note_items, notes):
            if target == "mutual":
                item.setTransform(counter)
                item.configure(text, geom["right"], geom["center_rel"], geom["perp_thickness"] + _LABEL_GAP,
                               0, geom["inv"])
                item.show()
                continue
            index = next((i for i, (slot, _) in enumerate(slots) if slot.startswith(key)), None)
            if index is None:
                continue
            label = self._slot_items[index]
            dec = self._decoration_items[index]
            position = label._center_rel + label._dir * (label._base_dist + _LABEL_LINE_H)
            if target[0].isupper() and target != "Vlab":
                pos = self.transform().map(dec.pos())
                position = pos + dec._side * dec._perp
                if key == "i":
                    along = dec._along if dec._along is not None else (
                        0 if dec._centered else (-1 if dec._at_entry else 1) * _CUR_ARROW_TIP * dec._half_len)
                    position += dec._axis * along
                if target.endswith(("from", "to")):
                    sign = -1 if target.endswith("from") else 1
                    if dec._reversed:
                        sign *= -1
                    position += dec._axis * (sign * (dec._half_len * _ARROW_SPAN if key == "v" else 0.25 * GRID_PX))
            item.setTransform(counter)
            item.configure(text, QPointF(0, -1), position, _LABEL_GAP, 0, geom["inv"])
            item.show()

    def _node_text_anchor_rel(self) -> QPointF:
        """The node's measured CircuiTikZ text anchor in screen-relative pixels
        (for inline text, the point its size-dependent shift starts from)."""
        tx, ty = self._defn.text_anchor
        if self._node_text_fraction() is None and self._defn.inline_text is not None:
            tx, ty = self._defn.inline_text[:2]
        comp = self._component
        if comp.native and comp.native.text_anchor is not None:
            tx, ty = comp.native.text_anchor
        if comp.kind in POSITIONABLE_LABEL_KINDS and comp.label_position != "center":
            positions = _library.load_library()[comp.kind].get("label_positions", {})
            tx, ty = positions.get(comp.label_position, (tx, ty))
        scale = controls.class_scale(comp)
        tx, ty = tx * scale, ty * scale
        if comp.kind in POSITIONABLE_LABEL_KINDS:
            gx, gy = label_gap_offset(comp.label_position, comp.label_gap)
            tx, ty = tx + gx, ty + gy
        dx, dy = self._node_side_offset_px()
        return self.transform().map(QPointF(tx * GRID_PX + dx, ty * GRID_PX + dy))

    def _layout_node_text(self, geom: dict, counter: QTransform) -> None:
        """Render upright node-style text at the node's ``text`` anchor.

        Hidden when there is no node text, while the node-text editor is open, and
        for ghosts (placement previews show the bare symbol). Path-style components
        never set node_text, so their label stays hidden."""
        editing = self._node_text_editor.is_editing
        text = "" if (self._ghost or editing) else (self._component.node_text or "")
        if self._component.kind == "twoport" and not self._ghost:
            text = option_values(self._component.options).get("t", "")
            self._node_text_item.setTransform(counter)
            self._node_text_item.configure(
                text, QPointF(1, 0), geom["center_rel"], 0, 0, geom["inv"], centered=True,
            )
            self._node_text_item.setVisible(bool(text))
            return
        self._node_text_item.setTransform(counter)
        fraction = self._node_text_fraction()
        if fraction is None:
            # Inline text, shifted by its own size as CircuiTikZ does. Without a
            # measured shift, its left edge sits at the text anchor.
            inline = self._defn.inline_text
            self._node_text_item.configure(
                text, QPointF(1.0, 0.0), self._node_text_anchor_rel(),
                0.0, 0.0, geom["inv"], False,
                text_shift=inline[2:] if inline is not None else None,
            )
        else:
            self._node_text_item.configure(
                text, QPointF(1.0, 0.0), self._node_text_anchor_rel(),
                0.0, 0.0, geom["inv"], centered=True, label_anchor=fraction,
            )
        self._node_text_item.setVisible(bool(text))

    def _body_half_width(self) -> float:
        comp = self._component
        if comp.kind in resistors.KINDS:
            return 0.56 * GRID_PX * resistors.body_transform(comp)[0]
        if comp.kind in controls.CAPACITORS | controls.INDUCTORS:
            style = self._document_symbol_style().get("inductors", "american")
            sx, _, _ = controls.dimensions(comp, style)
            width = 0.2 if comp.kind in controls.CAPACITORS else 0.6 if style == "cute" else 0.8
            return width * 0.7 * GRID_PX * sx
        return self._defn.default_span[0] * GRID_PX / 4

    def _slot_direction(self, key: str, geom: dict) -> QPointF:
        """Screen-space offset direction for a slot, relative to the lead axis.

        Every family (`l`/`v`/`i`/`a`) is placed on its *traversal-relative*
        side: the ``^`` (and default-`l`) form sits left of the lead direction,
        the ``_`` (and default-`v`/`a`) form sits right.  Because the preview's
        Y-flip makes the rendered PDF a faithful visual match of the canvas, the
        on-screen left/right side equals the side CircuiTikZ draws the
        annotation on — for both horizontal and rotated elements alike.
        :func:`slot_side` encodes the per-family default (`l` above, `v`/`a` below)
        and the ``^``/``_`` overrides.

        Exception: a **voltage source** places its *default* (unsuffixed) ``v``
        label on the opposite side from passives — CircuiTikZ's source voltage
        convention (the ``+`` terminal leads).  The explicit ``v^``/``v_`` forms
        are component-independent, so only the bare ``v`` is flipped.
        """
        from app.preview.mathrender import slot_side

        left, right = geom["left"], geom["right"]
        side = slot_side(key)
        if key == "v" and self._component.kind in _VOLTAGE_SOURCE_KINDS and option_values(self._component.options).get("bipole/override source vif") != "true":
            side = "above"
        return left if side == "above" else right

    def _lead_terminals_local(self) -> tuple[QPointF, QPointF]:
        """The component's two lead terminals in local px (origin + endpoint).

        Used to centre slot labels and derive the lead axis.  Resizable
        components (open/short/bipole) override this so the centre tracks the
        *actual* span, not the default registry bbox.
        """
        # A scaled logic gate's visible body shrinks about its origin, so the
        # label-centring terminals scale with it.
        s = self._gate_scale()
        pins = self._defn.pins
        if len(pins) >= 2:
            (x0, y0), (x1, y1) = pins[0].offset, pins[1].offset
            return (
                QPointF(x0 * GRID_PX * s, y0 * GRID_PX * s),
                QPointF(x1 * GRID_PX * s, y1 * GRID_PX * s),
            )
        bx0, by0, bx1, by1 = self._defn.bbox
        c = QPointF((bx0 + bx1) / 2 * GRID_PX * s, (by0 + by1) / 2 * GRID_PX * s)
        return c, QPointF(c.x() + GRID_PX * s, c.y())

    def _slot_geometry(self) -> dict:
        """Screen-space placement basis for the slot labels.

        Returns the component centre (screen-relative to the item origin), unit
        vectors for the left/right sides of the on-screen lead axis, the body's
        half-thickness perpendicular to the leads, and the inverse transform
        mapping screen-relative points back to parent-local.
        """
        t = self.transform()  # rotation + mirror (no translation)
        inv, _ = t.inverted()
        x0, y0, x1, y1 = self._instance_bbox()

        # Centre and lead axis from the *actual* terminals (tracks resize).
        p0, p1 = self._lead_terminals_local()
        center_local = QPointF((p0.x() + p1.x()) / 2.0, (p0.y() + p1.y()) / 2.0)
        center_rel = t.map(center_local)
        axis = t.map(QPointF(p1.x() - p0.x(), p1.y() - p0.y()))
        if axis.x() == 0.0 and axis.y() == 0.0:
            axis = QPointF(1.0, 0.0)
        alen = (axis.x() ** 2 + axis.y() ** 2) ** 0.5 or 1.0
        ax, ay = axis.x() / alen, axis.y() / alen
        # Left/right of the traversal direction (screen, y-down).
        left = QPointF(ay, -ax)
        right = QPointF(-ay, ax)

        # Half-thickness perpendicular to the *registry* lead direction — the
        # bbox half-height for horizontal leads, half-width for vertical ones —
        # so resizable/rotated bodies stay tight (the default bbox width is not
        # projected onto the perpendicular).
        s = self._gate_scale()
        hw, hh = (x1 - x0) / 2 * GRID_PX * s, (y1 - y0) / 2 * GRID_PX * s
        pins = self._defn.pins
        vertical_leads = (
            len(pins) >= 2
            and abs(pins[1].offset[1] - pins[0].offset[1])
            > abs(pins[1].offset[0] - pins[0].offset[0])
        )
        perp_thickness = hw if vertical_leads else hh
        return {
            "center_rel": center_rel,
            "left": left,
            "right": right,
            "perp_thickness": perp_thickness,
            "inv": inv,
            # Unit lead axis (first→second pin, screen-space) and half the
            # terminal span — used to place the voltage/current decorations.
            "axis_unit": QPointF(ax, ay),
            "half_len": alen / 2.0,
        }

    def begin_options_edit(self) -> None:
        """Show and activate in-place editing of the full options string.

        The editor shows one option per line and is centred over the component
        body, regardless of where the slot labels sit.
        """
        if self._options_item.is_editing:
            return
        for it in self._slot_items:
            it.setVisible(False)
        self._options_item.setPlainText(self._options_to_editable(self._component.options))
        self._options_item.setTransform(self._label_counter_transform())
        self._options_item.setPos(self._editor_center_pos())
        self._options_item.setVisible(True)
        self._options_item.begin_edit()

    def begin_node_text_edit(self) -> None:
        """Show and activate in-place editing of the node text (the ``{…}`` slot),
        west-anchored at the node's text anchor where the label renders. The node
        text is edited verbatim (unlike options, which are shown one slot per line)."""
        if self._node_text_editor.is_editing:
            return
        self._node_text_item.setVisible(False)
        self._node_text_editor.setPlainText(self._component.node_text)
        self._node_text_editor.setTransform(self._label_counter_transform())
        self._node_text_editor.setPos(self._node_text_editor_pos())
        self._node_text_editor.setVisible(True)
        self._node_text_editor.begin_edit()

    def _node_text_editor_pos(self) -> QPointF:
        """Local position aligning the editor with the rendered node label."""
        t = self.transform()
        inv, _ = t.inverted()
        er = self._node_text_editor.boundingRect()
        target = self._node_text_anchor_rel()
        fraction = self._node_text_fraction()
        if fraction is None and self._defn.inline_text is not None:
            # The rendered label's shift, for text of the editor's size (no depth).
            _, _, kw, kh, _ = self._defn.inline_text
            fraction = (-kw, 1.0 + kh)
        fx, fy = fraction or LABEL_DIRECTIONS["west"]
        return inv.map(target - QPointF(er.width() * fx, er.height() * fy))

    def _node_text_fraction(self) -> tuple[float, float] | None:
        """Where the node-text label is pinned to its anchor, as a fraction of the
        label's box: the separate label's compass anchor (the export's ``anchor=``),
        the centre for a chip's inline label, or ``None`` for other inline text,
        which is placed by ``ComponentDef.inline_text``."""
        comp = self._component
        if _library.separate_node_label(comp):
            anchor = _library.node_label_anchor(comp)
            if comp.kind in POSITIONABLE_LABEL_KINDS and comp.label_anchor == "auto":
                dx, dy = label_gap_offset(comp.label_position, 1.0)
                direction = self.transform().map(QPointF(dx, dy))
                anchor = facing_label_anchor(direction.x(), direction.y())
            return LABEL_DIRECTIONS[anchor]
        if _library.has_chip_pin_numbers(comp.kind):
            return LABEL_DIRECTIONS["center"]
        return None

    # ------------------------------------------------------------------
    # State helpers
    # ------------------------------------------------------------------

    def set_label_interactive(self, interactive: bool) -> None:
        """No-op: labels auto-place on their sides and are not draggable."""
        return

    def set_ghost(self, ghost: bool) -> None:
        self._ghost = ghost
        self._options_item.setVisible(False)
        self._sync_options_item()  # re-lay out (slots hidden while ghost)
        self.update()

    def hoverEnterEvent(self, event):  # noqa: N802
        self._set_hovered(True)
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):  # noqa: N802
        self._set_hovered(False)
        super().hoverLeaveEvent(event)

    def _set_hovered(self, hovered: bool) -> None:
        """Set hover state and repaint the body and all slot labels together,
        so hovering the component or any of its labels highlights the group."""
        if self._hovered == hovered:
            return
        self._hovered = hovered
        self.update()
        for it in self._slot_items:
            it.update()
        self._node_text_item.update()

    # ------------------------------------------------------------------
    # Color selection
    # ------------------------------------------------------------------

    def _label_color(self) -> QColor:
        """Colour for the per-side slot labels: hover-highlight with the body."""
        if self._ghost:
            return QColor(style.COLOR_GHOST)
        if self._hovered:
            return QColor(style.COLOR_HOVER)
        return self._custom_label_color(style.COLOR_NORMAL)

    def _custom_label_color(self, fallback: str) -> QColor:
        color = self._component.label_color
        return _resolve_tikz_color(color) if color else QColor(fallback)

    def _symbol_ink(self) -> QColor:
        state_color = self._body_color()
        _, line_color, _ = symbol_style(self._component)
        if line_color and state_color == style.COLOR_NORMAL:
            return _resolve_tikz_color(line_color)
        return self._label_color()

    def _body_color(self) -> str:
        if self._ghost:
            return style.COLOR_GHOST
        if self.isSelected():
            return style.COLOR_SELECTED
        if self._hovered:
            return style.COLOR_HOVER
        return style.COLOR_NORMAL

    def _pin_pen(self) -> QPen:
        if self._ghost:
            return _pen(style.COLOR_GHOST, 1.0)
        return _pen(style.COLOR_PIN, 1.0)

    def _pin_brush(self) -> QBrush:
        if self._ghost:
            return QBrush(QColor(style.COLOR_GHOST))
        # Translucent fill (the solid ring comes from _pin_pen) so a one-pin symbol
        # under the marker — a junction dot, a ground — isn't hidden by a red blob.
        c = QColor(style.COLOR_PIN)
        c.setAlphaF(style.PIN_FILL_ALPHA)
        return QBrush(c)

    # ------------------------------------------------------------------
    # Vector-math label preview (shared by inline-label items)
    # ------------------------------------------------------------------
    #
    # Items that draw their label *inline* (TextNodeItem, BipoleItem) render the
    # label's LaTeX to a QPainterPath and paint it instead of raw text once it is
    # ready.  Defaults live on the class so they exist during __init__, which
    # calls _sync_options_item before any subclass body runs.

    _vec_path: QPainterPath | None = None
    _vec_fragment: str | None = None

    def _vec_scale(self) -> float:
        """pt -> px factor for this item's font size against the template size."""
        return self._component.font_size * _VEC_SCALE / _VEC_TEMPLATE_PT

    def _request_vector(self, fragment: str) -> None:
        """Request (async) a vector render of *fragment* for inline painting."""
        fragment = (fragment or "").strip()
        if fragment == (self._vec_fragment or ""):
            return
        self._vec_fragment = fragment or None
        if not fragment:
            self.prepareGeometryChange()
            self._vec_path = None
            self.update()
            return

        from app.preview.mathrender import render_async

        def _on_done(path, frag=fragment):  # noqa: ANN001
            # Queued delivery: guard against the item being deleted meanwhile.
            if not isValid(self) or frag != (self._vec_fragment or ""):
                return
            self.prepareGeometryChange()
            self._vec_path = path
            self.update()

        render_async(fragment, _on_done)

    def retypeset(self) -> None:
        """Re-render the inline label with the active math engine (e.g. after the
        ziamath debug preference changed).  No-op when nothing is shown."""
        frag = self._vec_fragment
        if frag:
            self._vec_fragment = None  # defeat _request_vector's same-fragment guard
            self._request_vector(frag)

    # ------------------------------------------------------------------
    # QGraphicsItem interface
    # ------------------------------------------------------------------

    def boundingRect(self) -> QRectF:
        x0, y0, x1, y1 = self._instance_bbox()
        s = self._gate_scale()
        if s != 1.0:
            # Scaled gate: the body shrinks about the origin, but the scaled pins
            # may sit just outside the scaled body — include them so nothing is
            # clipped.
            from app.components import library
            x0, y0, x1, y1 = x0 * s, y0 * s, x1 * s, y1 * s
            gate = library.gate_layout(self._component)
            if gate is not None:
                xs = [g["pin_offset"][0] for g in gate] + [x0, x1]
                ys = [g["pin_offset"][1] for g in gate] + [y0, y1]
                x0, x1 = min(xs), max(xs)
                y0, y1 = min(ys), max(ys)
        margin = LINE_W_THICK * max(1.0, self._component.line_width / 0.4)
        rect = QRectF(
            x0 * GRID_PX - margin,
            y0 * GRID_PX - margin,
            (x1 - x0) * GRID_PX + 2 * margin,
            (y1 - y0) * GRID_PX + 2 * margin,
        )
        bdx, bdy = self._node_side_offset_px()           # cover the placement shift, if any
        if bdx or bdy:
            rect = rect.united(rect.translated(bdx, bdy))
        diode = self._diode_body_scale()                 # cover a grown diode body
        if diode is not None and diode[0] > 1.0:
            grown = QTransform().translate(diode[1], diode[2]).scale(
                diode[0], diode[0]).translate(-diode[1], -diode[2]).mapRect(rect)
            rect = rect.united(grown)
        ext = self._span_extension()                     # cover a stretched path symbol
        if ext is not None:
            half, lpx, _l0 = ext
            lo, hi = min(0.0, lpx), max(0.0, lpx)
            rect = rect.united(QRectF(lo - margin, -margin,
                                      (hi - lo) + 2 * margin, 2 * margin))
            rect = rect.united(rect.translated(half, 0.0))
        return rect

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ANN001
        painter.setRenderHint(QPainter.Antialiasing, True)
        color = self._body_color()
        from app.components import library

        # Per-component stroke width scales the canvas pen relative to the
        # CircuiTikZ default (0.4 pt), mirroring the emitted `line width=` option.
        lw_scale = self._component.line_width / 0.4
        s = self._gate_scale()
        gate = library.gate_layout(self._component)

        # --- symbol body: stroke/fill each SVG-derived path ---------------
        # A scaled logic gate draws its body shrunk about the origin (out pin);
        # its pins sit at the true scaled anchor (no lead stubs — a wire connects
        # there directly via the magnet).
        ext = self._span_extension()        # (half_px, len_px, default_len_px) | None
        painter.save()
        _bdx, _bdy = self._node_side_offset_px()
        if _bdx or _bdy:
            painter.translate(_bdx, _bdy)   # node_side → symbol drawn on the chosen side
        if ext is not None:
            painter.translate(ext[0], 0.0)  # re-centre the body on the stretched midpoint
        if s != 1.0:
            painter.scale(s, s)
        diode = self._diode_body_scale()    # (ratio, cx, cy, lead_w) or None
        _ls, _lc, _fc = symbol_style(self._component, self._document_symbol_style())
        geometry_kind = self._geometry_kind()
        native = self._component.native
        if native:
            if getattr(self, "_native_geometry", None) is not native.geometry:
                self._native_geometry = native.geometry
                self._native_paths = geometry_paths(native.geometry)
            plain = self._native_paths
        else:
            plain = symbol_paths(geometry_kind)
        syms = symbol_paths(geometry_kind, filled=True) if _fc and not native else plain
        fill_index = None
        if _fc and not any(sym.fill_color == "user" for sym in syms):
            if native:
                fill_index = body_fill_index_for_paths(syms)
            else:
                fill_index = body_fill_index(geometry_kind)
        if not native and self._component.kind in resistors.KINDS:
            sx, sy, wiper = resistors.body_transform(self._component)
            zigs = int(resistors.value(self._component, "resistor_zigs"))
            if geometry_kind.endswith(":european") or "european" in self._component.kind:
                zigs = 3
            stub = resistors.value(self._component, "resistor_stub")
            internal = resistors.value(self._component, "resistor_internal") / 0.8
            if (sx, sy, wiper, zigs, stub, internal) != (1.0, 1.0, 0.0, 3, 0.0, 1.0):
                syms = resistor_paths(
                    geometry_kind, self._defn.default_span[0] * GRID_PX,
                    sx, sy, wiper * GRID_PX, zigs, filled=bool(_fc), stub=stub, internal=internal,
                )
        if not native and self._component.kind in controls.CAPACITORS | controls.INDUCTORS:
            syms = passive_paths(self._component, geometry_kind, syms)
        if not native and self._component.kind in controls.MULTIWIRES:
            syms = self._multiwire_paths(syms)
        class_scale = controls.class_scale(self._component)
        if (class_scale != 1 and not native
                and self._component.kind not in controls.CAPACITORS | controls.INDUCTORS | resistors.KINDS):
            span = self._defn.default_span[0] * GRID_PX if self._defn.resizable else 0
            syms = scale_paths(syms, class_scale, span)
        fill_path = syms[fill_index] if fill_index is not None else None
        display = seven_segment_display(self._component)
        if not native and display and geometry_kind.startswith("bare7seg:display:"):
            mode, value, _, _ = display
            syms = seven_segment_paths(geometry_kind, seven_segment_mask(mode, value), filled=bool(_fc))
        if not native:
            syms = self._paths_with_gate_inputs(syms)
        # A two-port block's inner symbol stays upright like CircuiTikZ's (the box
        # and leads turn with the item; the A/D diagonal, waves, text do not).
        inner = twoport_inner_paths(self._component.kind, [sp.path for sp in syms],
                                    self.transform())
        base = inner if inner is not None else [sp.path for sp in syms]
        # Then text reads like the rendered output (issue #49): each label turned
        # upright / un-mirrored about its own centre, at the position set above.
        upright: dict[int, QPainterPath] = {}
        idx = [i for i, sp in enumerate(syms) if sp.glyph]
        # Shape from the upright local glyph, position from the two-port step.
        fixed = readable_glyphs(self._component.kind, [syms[i].path for i in idx],
                                self.transform(), self._component.rotation,
                                placed=[base[i] for i in idx],
                                rotated_numbers=library.rotated_chip_numbers(self._component)
                                ) if idx else None
        if fixed is not None:
            upright = dict(zip(idx, fixed))
        _ink = _resolve_tikz_color(_lc).name() if (_lc and color == style.COLOR_NORMAL) else color
        from app.codegen.circuitikz import is_node_style

        base_kind = self._defn.base_kind or self._component.kind
        path_symbol = not is_node_style(self._component.kind) and not is_node_style(base_kind) and self._defn.mode != "block"
        span = self._defn.default_span[0] * GRID_PX
        inverted = self._component.invert and library.supports_invert(self._component)
        if inverted:
            painter.translate(span, 0.0)
            painter.scale(-1.0, 1.0)
        for _i, sym in enumerate(syms):
            path = upright.get(_i, base[_i])
            pen_w = _stroke_px(sym.stroke_width, lw_scale) / s
            if not native and is_thick(sym.stroke_width):
                settings = self._component.document_style
                cls = controls.class_name(self._component.kind)
                family = "bipoles" if path_symbol else "quadpoles" if cls == "inductors" else "tripoles"
                pen_w *= controls.numeric(settings, cls + "/thickness",
                                          controls.numeric(settings, family + "/thickness", 2)) / 2
                if _i >= 2 and cls in controls.MODIFIER_CLASSES:
                    key = cls + "/modifier thickness"
                    local = option_values(self._component.options)
                    pen_w *= controls.numeric(local, key, controls.numeric(settings, key, 1))
            if native and sym.stroke_width > 0:
                pen_w = sym.stroke_width * PX_PER_PT * lw_scale / s
            if self._component.kind == "bare7seg" and sym.stroke_width > 3:
                pen_w = sym.stroke_width * PX_PER_PT / s
            bounds = sym.path.boundingRect()
            # Path-symbol leads touch an axial terminal. CircuiTikZ draws them
            # outside the symbol, with the surrounding circuit's stroke.
            lead = (path_symbol and bounds.width() > 0
                    and abs(bounds.top()) < 0.01 and bounds.height() < 0.01
                    and (abs(bounds.left()) < 0.01 or abs(bounds.right() - span) < 0.01))
            pen = _styled_symbol_pen(
                effective_color(sym.stroke_color, color), pen_w,
                "" if lead else _ls, "" if lead else _lc, color,
                dash_for_pen(sym.dash, PX_PER_PT, pen_w) if sym.dash else None)
            painter.setPen(Qt.NoPen if display and sym.stroke_color == "none" else pen)
            if _fc and (sym.fill_color == "user" or sym is fill_path):
                painter.setBrush(QBrush(_resolve_tikz_color(_fc)))
            elif sym.filled and self._component.kind in controls.POLES:
                settings = self._component.document_style or {}
                pole = "open" if self._component.kind.startswith("o") else "full"
                fill = _resolve_tikz_color(settings["open poles fill"]) if pole == "open" and "open poles fill" in settings else QColor(style.COLOR_BACKGROUND if pole == "open" else _ink)
                fill.setAlphaF(max(0, min(1, controls.numeric(settings, f"poles/{pole} fill opacity", 1))))
                painter.setBrush(QBrush(fill))
            elif sym.filled:
                fill = (style.COLOR_BACKGROUND if sym.fill_bg
                        else effective_color(sym.fill_color, _ink))
                painter.setBrush(QBrush(QColor(fill)))
            else:
                painter.setBrush(Qt.NoBrush)
            # A diode's body (everything but the full-span lead) scales about its centre
            # to the document's diode_scale; the lead spans terminal-to-terminal and is
            # left as-is, so the body shrinks/grows on the continuous lead (no gap).
            body_scaled = (diode is not None
                           and path.boundingRect().width() < 0.9 * diode[3])
            if body_scaled:
                painter.save()
                painter.translate(diode[1], diode[2])
                painter.scale(diode[0], diode[0])
                painter.translate(-diode[1], -diode[2])
            if sym.clip is not None:
                # Clip to the wedge dvisvgm used so full-circle wavefronts (RF
                # antennas) paint only as the visible arcs.
                painter.save()
                painter.setClipPath(sym.clip)
                painter.drawPath(path)
                painter.restore()
            else:
                painter.drawPath(path)
            if body_scaled:
                painter.restore()
        painter.restore()

        # --- extended leads (length-resized path symbol) -----------------
        # Straight stubs from each pin to the (translated) symbol ends; the body
        # kept its natural size, so these continue its baked leads seamlessly.
        if ext is not None:
            half, lpx, l0px = ext
            painter.setPen(_pen(color, LINE_W * lw_scale))
            painter.drawLine(QPointF(0.0, 0.0), QPointF(half, 0.0))
            painter.drawLine(QPointF(l0px + half, 0.0), QPointF(lpx, 0.0))

        if dot := controls.winding_dot(self._component):
            dx, dy = controls.dot_offset(self._component, dot)
            center = sum(p.x() for p in self._lead_terminals_local()) / 2
            x, y = center + dx * GRID_PX, dy * GRID_PX
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(QPointF(x, y), 0.056 * GRID_PX, 0.056 * GRID_PX)

        # --- transformer polarity dots -----------------------------------
        # A checked dot variant (§5.4) draws a filled circle (CircuiTikZ ``circ``)
        # at its inner-dot anchor; the offsets are in GU at the symbol's scale.
        marks = library.dot_marks(self._component)
        if marks:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(color)))
            for m in marks:
                dx, dy = m["offset"]
                x = dx * GRID_PX * s
                painter.drawEllipse(QPointF(span - x if inverted else x, dy * GRID_PX * s),
                                    PIN_R, PIN_R)
            painter.setPen(Qt.NoPen)

        # --- pin indicator dots ------------------------------------------
        if (style.SHOW_EDIT_MARKS and not self._ghost
                and not _is_terminal_marker(self._component.kind)):
            painter.setPen(self._pin_pen())
            painter.setBrush(self._pin_brush())
            # Use the snapped grid pins for a scaled gate, else the base offsets.
            if gate is not None:
                pin_offsets = [g["pin_offset"] for g in gate]
            else:
                pin_offsets = [pdef.offset for pdef in self._resolved_pins()]
            if ext is not None:
                # A length-resized path symbol: the far terminal (1) sits at the
                # stretched endpoint; body-relative pins (≥2: gate/wiper/midtap) shift
                # by half the length increase; the near terminal (0) is fixed (§5.7).
                half_px, lpx, _l0 = ext
                pin_px = []
                for i, (dx, dy) in enumerate(pin_offsets):
                    if i == 1:
                        pin_px.append(QPointF(lpx, 0.0))
                    elif i >= 2:
                        pin_px.append(QPointF(dx * GRID_PX + half_px, dy * GRID_PX))
                    else:
                        pin_px.append(QPointF(dx * GRID_PX, dy * GRID_PX))
            else:
                pin_px = [QPointF(dx * GRID_PX, dy * GRID_PX) for dx, dy in pin_offsets]
            for pt in pin_px:
                painter.drawEllipse(pt, PIN_R, PIN_R)
            if path_symbol and len(pin_px) >= 2:
                for pt, pole in zip(pin_px, controls.poles(self._component.options)):
                    if pole in controls.POLES and pole != "none":
                        painter.save()
                        painter.translate(pt)
                        settings = self._component.document_style or {}
                        radius = controls.numeric(settings, "nodes width", 0.04) / 0.04
                        radius *= controls.numeric(settings, "bipoles/length", 1.4) / 1.4
                        painter.scale(radius, radius)
                        for sym in symbol_paths(pole):
                            painter.setPen(_pen(color, LINE_W))
                            fill = QColor(style.COLOR_BACKGROUND if sym.fill_bg else color)
                            if sym.fill_bg and "open poles fill" in settings:
                                fill = _resolve_tikz_color(settings["open poles fill"])
                            state = "open" if sym.fill_bg else "full"
                            fill.setAlphaF(max(0, min(1, controls.numeric(settings, f"poles/{state} fill opacity", 1))))
                            painter.setBrush(fill if sym.filled else Qt.NoBrush)
                            painter.drawPath(sym.path)
                        painter.restore()


# ---------------------------------------------------------------------------
# Passives, diodes, amplifiers, sources, BJTs, grounds, and rails need no
# special item behaviour — the base ``ComponentItem`` paints any kind from its
# geometry, and ``ITEM_CLASSES.get(kind, ComponentItem)`` falls back to it.  Only
# kinds that override behaviour (MOSFETs, resizable annotations, drawing
# primitives) get a dedicated subclass below and an explicit ``ITEM_CLASSES`` row.
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# MOSFET (extends boundingRect when the body_diode variant is active)
# ---------------------------------------------------------------------------

# Extra x1 extent (GU) added to the bounding rect when body_diode is enabled.
# The body diode symbol adds ~11 pt = 0.39 GU; rounded up to 0.45 GU for margin.
_BODYDIODE_EXTRA_X = 0.45


class _MosfetItem(ComponentItem):
    """Base for MOSFET items — extends boundingRect when body_diode is active."""

    def boundingRect(self) -> QRectF:
        if _library.accessory_record(self.component):
            return super().boundingRect()
        x0, y0, x1, y1 = self._defn.bbox
        if self.component.variants.get("body_diode"):
            x1 = x1 + _BODYDIODE_EXTRA_X
        margin = LINE_W_THICK
        return QRectF(
            x0 * GRID_PX - margin,
            y0 * GRID_PX - margin,
            (x1 - x0) * GRID_PX + 2 * margin,
            (y1 - y0) * GRID_PX + 2 * margin,
        )


# ---------------------------------------------------------------------------
# Annotations
# ---------------------------------------------------------------------------

#: Size of the square endpoint drag handle in pixels (half-side).
_HANDLE_HALF = 5.0


class _ResizableTwoTerminalItem(ComponentItem):
    """Base for resizable two-terminal components (open, short).

    Subclasses inherit span tracking, resize handle rendering, and live-drag
    preview.  They only need to implement :meth:`_draw_body`.
    """

    def _effective_span(self) -> tuple[float, float]:
        so = self._component.span_override
        return so if so is not None else self._defn.default_span

    def _endpoint_px(self) -> QPointF:
        dx, dy = self._effective_span()
        return QPointF(dx * GRID_PX, dy * GRID_PX)

    def _lead_terminals_local(self) -> tuple[QPointF, QPointF]:
        # Centre slot labels on the *actual* span, not the default registry bbox.
        return QPointF(0.0, 0.0), self._endpoint_px()

    def boundingRect(self) -> QRectF:
        ep = self._endpoint_px()
        x0, y0 = min(0.0, ep.x()), min(0.0, ep.y())
        x1, y1 = max(0.0, ep.x()), max(0.0, ep.y())
        m = _HANDLE_HALF + LINE_W_THICK
        return QRectF(x0 - m, y0 - m, (x1 - x0) + 2 * m, (y1 - y0) + 2 * m)

    def shape(self) -> QPainterPath:
        ep = self._endpoint_px()
        stroker = QPainterPathStroker()
        stroker.setWidth(8.0)
        line = QPainterPath()
        line.moveTo(QPointF(0.0, 0.0))
        line.lineTo(ep)
        path = stroker.createStroke(line)
        h = QPainterPath()
        h.addRect(ep.x() - _HANDLE_HALF - 2, ep.y() - _HANDLE_HALF - 2,
                  (_HANDLE_HALF + 2) * 2, (_HANDLE_HALF + 2) * 2)
        return path.united(h)

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ANN001
        painter.setRenderHint(QPainter.Antialiasing, True)
        color = self._body_color()
        ep = self._endpoint_px()
        self._draw_body(painter, color, ep)
        if style.SHOW_EDIT_MARKS and not self._ghost:
            painter.setPen(self._pin_pen())
            painter.setBrush(self._pin_brush())
            for pt in (QPointF(0.0, 0.0), ep):
                painter.drawEllipse(pt, PIN_R, PIN_R)
        if style.SHOW_EDIT_MARKS and self.isSelected() and not self._ghost:
            painter.setPen(_pen(style.COLOR_SELECTED, 1.0))
            painter.setBrush(QBrush(QColor(style.COLOR_SELECTED)))
            handles = [ep]
            if self._origin_draggable():
                handles.append(QPointF(0.0, 0.0))
            for h in handles:
                painter.drawRect(
                    h.x() - _HANDLE_HALF, h.y() - _HANDLE_HALF,
                    _HANDLE_HALF * 2, _HANDLE_HALF * 2,
                )

    def _draw_body(self, painter: QPainter, color: str, ep: QPointF) -> None:
        raise NotImplementedError

    def _origin_draggable(self) -> bool:
        """Whether the *origin* endpoint can be dragged independently.

        True for line annotations (open / short / bipole), whose two endpoints
        are symmetric — either may be grabbed and moved while the other stays
        put. Boxes (rect / circle) resize as an anchored scale about their fixed
        corner and expose only the terminal handle, so they override to False.
        """
        return True

    def set_preview_span(self, span: tuple[float, float]) -> None:
        import dataclasses
        self._component = dataclasses.replace(self._component, span_override=span)
        self.prepareGeometryChange()
        self.update()

    def terminal_handle_hit(self, local_pt: QPointF) -> bool:
        ep = self._endpoint_px()
        return (abs(local_pt.x() - ep.x()) <= _HANDLE_HALF + 2 and
                abs(local_pt.y() - ep.y()) <= _HANDLE_HALF + 2)

    def endpoint_handle_index_at(self, local_pt: QPointF) -> int | None:
        """Return which resize handle *local_pt* is over: 1 = terminal, 0 = origin
        (only when :meth:`_origin_draggable`), or None. The terminal wins a tie at
        a zero-length annotation so a fresh annotation can still be stretched out."""
        if self.terminal_handle_hit(local_pt):
            return 1
        if self._origin_draggable() and (
            abs(local_pt.x()) <= _HANDLE_HALF + 2
            and abs(local_pt.y()) <= _HANDLE_HALF + 2
        ):
            return 0
        return None


class OpenItem(_ResizableTwoTerminalItem):
    """Voltage annotation — translucent line between two resizable endpoints.

    Drawn as a mostly-opaque (translucent) solid line rather than dashed so it
    is not confused with a dashed wire; the annotation label is centred over
    the middle of the line (see :meth:`_labels_centered_on_axis`) to mirror the
    LaTeX output, where the voltage/current arrow sits across the element.
    """

    def _draw_body(self, painter: QPainter, color: str, ep: QPointF) -> None:
        if not style.SHOW_EDIT_MARKS:      # CircuiTikZ draws nothing for ``open``
            return
        painter.save()
        painter.setOpacity(OPEN_ANNOTATION_OPACITY)
        painter.setPen(_pen(color, LINE_W))
        painter.setBrush(Qt.NoBrush)
        painter.drawLine(QPointF(0.0, 0.0), ep)
        painter.restore()

    def _labels_centered_on_axis(self) -> bool:
        return True


class ShortItem(_ResizableTwoTerminalItem):
    """Current annotation — solid line between two resizable endpoints."""

    def _draw_body(self, painter: QPainter, color: str, ep: QPointF) -> None:
        painter.setPen(_pen(color, LINE_W))
        painter.setBrush(Qt.NoBrush)
        painter.drawLine(QPointF(0.0, 0.0), ep)


# ---------------------------------------------------------------------------
# Nodes (single-terminal ground symbols)
# ---------------------------------------------------------------------------

# Grounds and power rails (single-terminal nodes) need no special behaviour —
# their boundingRect is exactly the base ``ComponentItem``'s — so they fall back
# to it via ``ITEM_CLASSES.get(kind, ComponentItem)``.


# ---------------------------------------------------------------------------
# Wire item
# ---------------------------------------------------------------------------

#: Clearance (px) between a wire endpoint and the near edge of its label, so the
#: label clears the wire end / arrow tip. Mirrors codegen's ``_WIRE_LABEL_GAP``.
_WIRE_LABEL_GAP_PX = 6.0


class _WireEndLabel(QGraphicsItem):
    """Async-rendered text/math label sitting just beyond a wire endpoint.

    A child of :class:`WireItem`. Mirrors :class:`_SlotLabel`: it shows nothing
    until its vector render lands, then places its (baseline-normalised) path so
    the near edge clears the endpoint by ``_WIRE_LABEL_GAP_PX`` along the wire's
    outward direction.  All coordinates are parent-local pixels.
    """

    def __init__(self, parent: "WireItem", end: str = "end") -> None:
        super().__init__(parent)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.IBeamCursor)     # hint: double-click to edit
        self.end = end                     # "start" or "end" (which wire endpoint)
        self._path: QPainterPath | None = None
        self._fragment: str | None = None
        self._center = QPointF(0.0, 0.0)   # endpoint, parent-local px
        self._out = QPointF(1.0, 0.0)      # unit outward direction (canvas)
        self._placement = ""               # "" = off-end, "above", "below"

    def retypeset(self) -> None:
        """Re-render with the active math engine (see _reissue_vector_render)."""
        _reissue_vector_render(self)

    def configure(
        self, fragment: str, center: QPointF, out: QPointF, placement: str = ""
    ) -> None:
        """Set the label text, its endpoint, the outward direction, and placement.

        *placement* is ``""`` (off the end, along *out*), ``"above"``, or
        ``"below"`` — the latter two centre the label over/under the endpoint.
        """
        self._center = center
        self._out = out
        self._placement = placement or ""
        if fragment != (self._fragment or ""):
            self._fragment = fragment or None
            if not fragment:
                self.prepareGeometryChange()
                self._path = None
            else:
                from app.preview.mathrender import render_async

                def _done(path, frag=fragment):  # noqa: ANN001
                    if not isValid(self) or frag != (self._fragment or ""):
                        return
                    self.prepareGeometryChange()
                    self._path = path
                    self._reposition()
                    self.update()

                from app.preview import mathrender
                if (lines := shortstack_lines(fragment)) and mathrender._active_engine() == "ziamath":
                    mathrender.render_lines_async(lines, "center", _done)
                elif fragment.startswith(r"\begin{tabular}") and mathrender._active_engine() == "ziamath":
                    align = fragment.split("@{}")[1]
                    content = fragment.split("@{}}", 1)[1].split(r"\end{tabular}")[0]
                    mathrender.render_lines_async(content.split(r"\\{}"),
                                                  {"l": "left", "c": "center", "r": "right"}[align], _done)
                else:
                    render_async(fragment, _done)
        self._reposition()
        self.update()

    def _reposition(self) -> None:
        if self._path is None:
            return
        r = self._path.boundingRect()
        s = _VEC_SCALE
        w, h = r.width() * s, r.height() * s
        if self._placement in ("above", "below"):
            # Tuck the label beside the wire at the endpoint, extending inward
            # (back along the terminal segment), so it never crosses the endpoint
            # into a connected rect/circle. Mirrors codegen; canvas Y is down.
            out = self._out
            gap = _WIRE_LABEL_GAP_PX
            if abs(out.x()) >= abs(out.y()):
                # Horizontal segment: inward along x; side is up/down.
                box_x = -1.0 if out.x() >= 0 else 1.0
                box_y = -1.0 if self._placement == "above" else 1.0  # up = -Y
            else:
                # Vertical segment: inward along y; side left/right
                # (above → left, below → right).
                box_x = -1.0 if self._placement == "above" else 1.0
                box_y = -1.0 if out.y() >= 0 else 1.0
            # Anchor the box corner at the endpoint+gap, ink centre half a box away.
            px = self._center.x() + box_x * gap
            py = self._center.y() + box_y * gap
            cx = px + box_x * w / 2.0
            cy = py + box_y * h / 2.0
        else:
            u = self._out
            # Half-extent of the label along the outward direction (it is axis-
            # aligned, so only one of |u.x|, |u.y| is 1).
            half = abs(u.x()) * w / 2.0 + abs(u.y()) * h / 2.0
            dist = _WIRE_LABEL_GAP_PX + half
            cx = self._center.x() + u.x() * dist
            cy = self._center.y() + u.y() * dist
        # Position so the path's ink centre maps to (cx, cy) after painter.scale.
        self.setPos(QPointF(cx - r.center().x() * s, cy - r.center().y() * s))

    def _scaled_rect(self) -> QRectF:
        r = self._path.boundingRect()
        s = _VEC_SCALE
        return QRectF(r.left() * s, r.top() * s, r.width() * s, r.height() * s)

    def boundingRect(self) -> QRectF:  # noqa: N802
        if self._path is None:
            return QRectF()
        return self._scaled_rect().adjusted(-1.0, -1.0, 1.0, 1.0)

    def paint(self, painter, option, widget=None) -> None:  # noqa: ANN001, N802
        if self._path is None:
            return
        parent = self.parentItem()
        color = parent.label_color() if hasattr(parent, "label_color") else QColor(style.COLOR_NORMAL)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.save()
        painter.scale(_VEC_SCALE, _VEC_SCALE)
        painter.fillPath(self._path, QBrush(color))
        painter.restore()


class _WireMidLabel(QGraphicsItem):
    """Async-rendered text/math label centred *over* a wire, with an opaque
    backdrop so the line does not run through it.

    A child of :class:`WireItem`. The drag along the wire is driven by the scene
    (see ``_mid_label_drag``); double-clicking it edits in place. Coordinates are
    parent-local pixels. A non-None ``_preview_center`` (set during a drag) is
    painted instead of the committed centre.
    """

    def __init__(self, parent: "WireItem") -> None:
        super().__init__(parent)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.SizeAllCursor)   # hint: drag along the wire
        self._path: QPainterPath | None = None
        self._fragment: str | None = None
        self._center = QPointF(0.0, 0.0)        # committed centre, parent-local px
        self._preview_center: QPointF | None = None

    def retypeset(self) -> None:
        """Re-render with the active math engine (see _reissue_vector_render)."""
        _reissue_vector_render(self)

    def configure(self, fragment: str, center: QPointF) -> None:
        self._center = center
        if fragment != (self._fragment or ""):
            self._fragment = fragment or None
            if not fragment:
                self.prepareGeometryChange()
                self._path = None
            else:
                from app.preview.mathrender import render_async

                def _done(path, frag=fragment):  # noqa: ANN001
                    if not isValid(self) or frag != (self._fragment or ""):
                        return
                    self.prepareGeometryChange()
                    self._path = path
                    self._reposition()
                    self.update()

                from app.preview import mathrender
                if (lines := shortstack_lines(fragment)) and mathrender._active_engine() == "ziamath":
                    mathrender.render_lines_async(lines, "center", _done)
                elif fragment.startswith(r"\begin{tabular}") and mathrender._active_engine() == "ziamath":
                    align = fragment.split("@{}")[1]
                    content = fragment.split("@{}}", 1)[1].split(r"\end{tabular}")[0]
                    mathrender.render_lines_async(content.split(r"\\{}"),
                                                  {"l": "left", "c": "center", "r": "right"}[align], _done)
                else:
                    render_async(fragment, _done)
        self._reposition()
        self.update()

    def set_preview_center(self, center: QPointF) -> None:
        self._preview_center = center
        self._reposition()
        self.update()

    def clear_preview_center(self) -> None:
        self._preview_center = None
        self._reposition()
        self.update()

    def _reposition(self) -> None:
        if self._path is None:
            return
        r = self._path.boundingRect()
        s = _VEC_SCALE
        c = self._preview_center if self._preview_center is not None else self._center
        self.setPos(c.x() - r.center().x() * s, c.y() - r.center().y() * s)

    def _scaled_rect(self) -> QRectF:
        r = self._path.boundingRect()
        s = _VEC_SCALE
        return QRectF(r.left() * s, r.top() * s, r.width() * s, r.height() * s)

    def boundingRect(self) -> QRectF:  # noqa: N802
        if self._path is None:
            return QRectF()
        return self._scaled_rect().adjusted(
            -_LABEL_BG_PAD, -_LABEL_BG_PAD, _LABEL_BG_PAD, _LABEL_BG_PAD
        )

    def paint(self, painter, option, widget=None) -> None:  # noqa: ANN001, N802
        if self._path is None:
            return
        parent = self.parentItem()
        color = parent.label_color() if hasattr(parent, "label_color") else QColor(style.COLOR_NORMAL)
        painter.setRenderHint(QPainter.Antialiasing, True)
        # Opaque backdrop so the wire doesn't run through the text.
        painter.fillRect(
            self._scaled_rect().adjusted(
                -_LABEL_BG_PAD, -_LABEL_BG_PAD, _LABEL_BG_PAD, _LABEL_BG_PAD
            ),
            QColor(style.COLOR_LABEL_BG),
        )
        painter.save()
        painter.scale(_VEC_SCALE, _VEC_SCALE)
        painter.fillPath(self._path, QBrush(color))
        painter.restore()


#: Half-length (px) of each arm of the red ✕ drawn for a degenerate (single-point)
#: wire — see WireItem._paint_degenerate.
_DEGEN_X_R = 7.0


class WireItem(QGraphicsItem):
    """A polyline wire drawn as a Manhattan path.

    Points are stored in *schematic grid units*; paint() converts to pixels.

    A **degenerate** wire — one with fewer than two points (no segment to draw) —
    should never be created by the editor (the move/split/vertex commands all drop
    or refuse a wire that collapses to a point). As a safety net for an old or
    hand-edited file that still contains one, a single-point wire is drawn as a red
    ✕ marker that is selectable and deletable, so the user can find and remove it.
    """

    def __init__(self, wire, parent: QGraphicsItem | None = None):  # noqa: ANN001
        super().__init__(parent)
        self.wire = wire
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.setZValue(wire.z_order)             # layer per z_order (spec §6.4)
        self._hovered = False
        # Indices of vertices that are NOT draggable (endpoints on a pin). The
        # scene updates this on rebuild so the handles match the live model.
        self.locked_indices: set[int] = set()
        # Line-hops this wire owns (bumps where it arcs over a crossing wire).
        # The scene recomputes and assigns this on every rebuild, like
        # locked_indices; empty when line-hops are disabled or none apply.
        self.hops: list = []
        self.gaps: list = []
        # Live drag preview: when set, painted instead of self.wire.points.
        self._preview_points: list[tuple[float, float]] | None = None
        # Text/math labels at each end (children); configured by refresh_labels.
        self._start_label_item = _WireEndLabel(self, end="start")
        self._end_label_item = _WireEndLabel(self, end="end")
        # Mid-wire label drawn over the line with a solid backdrop.
        self._mid_label_item = _WireMidLabel(self)
        # Shared in-place editor for the labels (hidden unless editing), mirroring
        # ComponentItem/TextNodeItem's options editor.
        self._label_editor = LabelTextItem(self)
        self._label_editor.setFlag(QGraphicsItem.ItemIsMovable, False)
        self._label_editor.set_commit_callback(self._on_label_commit)
        self._label_editor.set_end_callback(self._on_label_edit_end)
        self._label_editor.setVisible(False)
        self._editing_end: str | None = None
        self.refresh_labels()

    # -- drag preview -----------------------------------------------------

    def set_preview_points(self, points: list[tuple[float, float]]) -> None:
        self.prepareGeometryChange()
        self._preview_points = list(points)
        self.refresh_labels()
        self.update()

    def clear_preview_points(self) -> None:
        self.prepareGeometryChange()
        self._preview_points = None
        self.refresh_labels()
        self.update()

    @property
    def preview_points(self) -> list[tuple[float, float]] | None:
        """The current preview point list, or None if no preview is active."""
        return self._preview_points

    def _draw_points(self) -> list[tuple[float, float]]:
        return self._preview_points if self._preview_points is not None else self.wire.points

    # -- endpoint labels --------------------------------------------------

    def label_color(self) -> QColor:
        """Current paint colour for endpoint labels (follows selection/hover)."""
        if self.isSelected():
            return QColor(style.COLOR_SELECTED)
        if self._hovered:
            return QColor(style.COLOR_HOVER)
        return QColor(style.COLOR_NORMAL)

    @staticmethod
    def _outward(tip: tuple[float, float], neighbour: tuple[float, float]) -> QPointF:
        """Unit direction (canvas px space) pointing outward from *neighbour*."""
        dx = tip[0] - neighbour[0]
        dy = tip[1] - neighbour[1]
        length = math.hypot(dx, dy)
        if length < 1e-9:
            return QPointF(1.0, 0.0)
        return QPointF(dx / length, dy / length)

    def refresh_labels(self) -> None:
        """Re-bind the start/end/mid label children to the wire's geometry."""
        pts = self._draw_points()
        start_text = getattr(self.wire, "start_label", "")
        end_text = getattr(self.wire, "end_label", "")
        mid_text = getattr(self.wire, "mid_label", "")
        if len(pts) < 2:
            self._start_label_item.configure("", QPointF(), QPointF(1.0, 0.0))
            self._end_label_item.configure("", QPointF(), QPointF(1.0, 0.0))
            self._mid_label_item.configure("", QPointF())
            return
        start_nb = next((p for p in pts[1:] if p != pts[0]), pts[-1])
        end_nb = next((p for p in reversed(pts[:-1]) if p != pts[-1]), pts[0])
        self._start_label_item.configure(
            start_text,
            QPointF(pts[0][0] * GRID_PX, pts[0][1] * GRID_PX),
            self._outward(pts[0], start_nb),
            getattr(self.wire, "start_label_placement", ""),
        )
        self._end_label_item.configure(
            end_text,
            QPointF(pts[-1][0] * GRID_PX, pts[-1][1] * GRID_PX),
            self._outward(pts[-1], end_nb),
            getattr(self.wire, "end_label_placement", ""),
        )
        self._mid_label_item.configure(mid_text, self._mid_center_px(pts))

    def _mid_center_px(self, pts: list[tuple[float, float]]) -> QPointF:
        from app.schematic.model import wire_point_at_fraction
        mx, my = wire_point_at_fraction(pts, getattr(self.wire, "mid_label_pos", 0.5))
        return QPointF(mx * GRID_PX, my * GRID_PX)

    def preview_mid_label(self, frac: float) -> None:
        """Live-preview the mid-label at fractional position *frac* (during drag)."""
        pts = self._draw_points()
        if len(pts) < 2:
            return
        from app.schematic.model import wire_point_at_fraction
        mx, my = wire_point_at_fraction(pts, frac)
        self._mid_label_item.set_preview_center(QPointF(mx * GRID_PX, my * GRID_PX))

    def clear_mid_label_preview(self) -> None:
        self._mid_label_item.clear_preview_center()

    def itemChange(self, change, value):  # noqa: ANN001, N802
        if change == QGraphicsItem.ItemSelectedChange:
            self._start_label_item.update()
            self._end_label_item.update()
            self._mid_label_item.update()
        return super().itemChange(change, value)

    # -- inline label editing ---------------------------------------------

    def begin_label_edit(self, which: str) -> None:
        """Start in-place editing of the *which* label ("start"/"end"/"mid").

        Shows the raw LaTeX fragment in a text editor positioned at the label,
        mirroring how a component's rendered label opens its options editor.
        """
        pts = self._draw_points()
        if len(pts) < 2:
            return
        ed = self._label_editor
        ed.setTransform(QTransform())

        if which == "mid":
            text = getattr(self.wire, "mid_label", "")
            self._mid_label_item.setVisible(False)
            ed.setPlainText(text)
            er = ed.boundingRect()
            center = self._mid_center_px(pts)
            ed.setPos(center.x() - er.width() / 2.0, center.y() - er.height() / 2.0)
        else:
            if which == "start":
                tip = pts[0]
                neighbour = next((p for p in pts[1:] if p != pts[0]), pts[-1])
                text = getattr(self.wire, "start_label", "")
                self._start_label_item.setVisible(False)
            else:
                tip = pts[-1]
                neighbour = next((p for p in reversed(pts[:-1]) if p != pts[-1]), pts[0])
                text = getattr(self.wire, "end_label", "")
                self._end_label_item.setVisible(False)
            out = self._outward(tip, neighbour)
            ed.setPlainText(text)
            er = ed.boundingRect()
            tip_px = QPointF(tip[0] * GRID_PX, tip[1] * GRID_PX)
            x = tip_px.x() + out.x() * _WIRE_LABEL_GAP_PX
            y = tip_px.y() + out.y() * _WIRE_LABEL_GAP_PX
            # The editor box grows right/down from its top-left, so shift it so the
            # edge facing the wire sits at the gap, and centre it across the wire.
            if out.x() < 0:
                x -= er.width()
            if out.y() < 0:
                y -= er.height()
            if abs(out.x()) >= abs(out.y()):
                y -= er.height() / 2.0
            else:
                x -= er.width() / 2.0
            ed.setPos(x, y)

        self._editing_end = which
        ed.setVisible(True)
        ed.begin_edit()

    def _on_label_commit(self, text: str) -> None:
        scene = self.scene()
        if scene is None or self._editing_end is None:
            return
        if self._editing_end == "start" and hasattr(scene, "set_wire_start_label"):
            scene.set_wire_start_label(self.wire.id, text)
        elif self._editing_end == "end" and hasattr(scene, "set_wire_end_label"):
            scene.set_wire_end_label(self.wire.id, text)
        elif self._editing_end == "mid" and hasattr(scene, "set_wire_mid_label"):
            scene.set_wire_mid_label(self.wire.id, text)

    def _on_label_edit_end(self) -> None:
        # Fired on commit and cancel; restore the display labels and re-bind.
        self._editing_end = None
        self._label_editor.setVisible(False)
        self._start_label_item.setVisible(True)
        self._end_label_item.setVisible(True)
        self._mid_label_item.setVisible(True)
        self.refresh_labels()

    # -- style ------------------------------------------------------------

    def _line_width_px(self) -> float:
        """Pen width in px, proportional to ``line_width`` (0.4 pt -> LINE_W)."""
        return LINE_W * (getattr(self.wire, "line_width", 0.4) / 0.4)

    def _line_pen_style(self) -> Qt.PenStyle:
        return _resolve_pen_style(getattr(self.wire, "line_style", ""))

    #: Endpoint-marker geometry (px): length back from the tip and half the base
    #: width. Mirrors the relative proportions of the exported arrows.meta tips.
    ARROW_LEN: float = 9.0
    ARROW_HALF_W: float = 4.0

    def _draw_markers(self, painter: QPainter, pts: list[QPointF], color: QColor) -> None:
        """Paint custom endpoint markers for the wire, one per marked end.

        The on-canvas glyphs approximate the exported ``arrows.meta`` tips:
        ``arrow`` → filled triangle (Latex), ``stealth`` → concave filled
        (Stealth), ``open`` → outlined triangle (Latex[open]), ``bar`` → a
        perpendicular terminal bar (Bar).
        """
        if len(pts) < 2:
            return
        ends = (
            (getattr(self.wire, "start_marker", ""), pts[0], pts[0] - pts[1]),
            (getattr(self.wire, "end_marker", ""), pts[-1], pts[-1] - pts[-2]),
        )
        for marker, tip, outward in ends:
            if marker:
                self._paint_marker(painter, marker, tip, outward, color)

    def _paint_marker(
        self, painter: QPainter, kind: str, tip: QPointF, outward: QPointF, color: QColor
    ) -> None:
        """Paint a single endpoint marker of *kind* at *tip*, aimed along *outward*."""
        length = math.hypot(outward.x(), outward.y())
        if length < 1e-9:
            return
        ux, uy = outward.x() / length, outward.y() / length  # unit, outward
        px, py = -uy, ux  # unit perpendicular
        L, W = self.ARROW_LEN, self.ARROW_HALF_W
        base = QPointF(tip.x() - ux * L, tip.y() - uy * L)
        left = QPointF(base.x() + px * W, base.y() + py * W)
        right = QPointF(base.x() - px * W, base.y() - py * W)

        if kind == "bar":
            # A perpendicular terminal bar centred on the endpoint.
            a = QPointF(tip.x() + px * W, tip.y() + py * W)
            b = QPointF(tip.x() - px * W, tip.y() - py * W)
            painter.setPen(_pen(color, self._line_width_px()))
            painter.drawLine(a, b)
            return

        if kind == "open":
            # Outlined triangle (no fill).
            painter.setPen(_pen(color, self._line_width_px()))
            painter.setBrush(Qt.NoBrush)
            painter.drawPolygon(QPolygonF([tip, left, right]))
            return

        painter.setPen(_pen(color, 1.0))
        painter.setBrush(QBrush(color))
        if kind == "stealth":
            # Filled triangle with a notch in its back edge, recessed toward the
            # tip — the sharper Stealth silhouette.
            notch = QPointF(tip.x() - ux * (L * 0.55), tip.y() - uy * (L * 0.55))
            painter.drawPolygon(QPolygonF([tip, left, notch, right]))
            return

        # Default ("arrow"): filled triangle (Latex).
        painter.drawPolygon(QPolygonF([tip, left, right]))

    # -- events -----------------------------------------------------------

    def hoverEnterEvent(self, event):  # noqa: N802
        self._hovered = True
        self.update()
        self._start_label_item.update()
        self._end_label_item.update()
        self._mid_label_item.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):  # noqa: N802
        self._hovered = False
        self.update()
        self._start_label_item.update()
        self._end_label_item.update()
        self._mid_label_item.update()
        super().hoverLeaveEvent(event)

    def boundingRect(self) -> QRectF:
        pts = self._draw_points()
        if not pts:
            return QRectF()
        if len(pts) == 1:  # degenerate: a red ✕ marker around the lone point
            cx, cy = pts[0][0] * GRID_PX, pts[0][1] * GRID_PX
            m = _DEGEN_X_R + self.HIT_TOL + 2.0
            return QRectF(cx - m, cy - m, 2 * m, 2 * m)
        xs = [p[0] * GRID_PX for p in pts]
        ys = [p[1] * GRID_PX for p in pts]
        # +HOP_R so a hop bump (which bulges perpendicular to the wire) is never
        # clipped from the repaint region.
        radius = max((hop.half_width * GRID_PX * 0.4 for hop in self.hops), default=HOP_R)
        margin = max(LINE_W, self._line_width_px()) + max(PIN_R, self.ARROW_LEN) + 3 + radius
        return QRectF(
            min(xs) - margin,
            min(ys) - margin,
            max(xs) - min(xs) + 2 * margin,
            max(ys) - min(ys) + 2 * margin,
        )

    def _build_wire_path(self, pts: list[QPointF]) -> QPainterPath:
        """Polyline through *pts* (px), with a semicircular bump at each hop.

        Shared by paint() and shape() so the clickable band follows the bumps.
        Hops are applied to whatever geometry is being drawn (committed *or*
        live preview): each hop is matched to its segment by coordinate, so a
        stale hop that no longer lies on the polyline is simply skipped — the
        scene keeps ``self.hops`` in sync with the preview during a drag.
        """
        return _polyline_with_hops(pts, self.hops, self.gaps)

    #: Half-width (px) of the clickable band around each wire segment.
    HIT_TOL: float = 6.0

    def shape(self) -> QPainterPath:
        """Clickable region = a thin band along the segments (not the bbox).

        QGraphicsItem's default hit area is ``boundingRect``, which for a wire
        is the whole rectangle spanning its endpoints — that overlaps nearby
        components and steals their clicks. Returning a stroked path along the
        actual polyline (plus the draggable vertex handles) makes the wire
        selectable only near the line itself.
        """
        pts_gu = self._draw_points()
        if len(pts_gu) == 1:  # degenerate: clickable disc around the ✕ marker
            cx, cy = pts_gu[0][0] * GRID_PX, pts_gu[0][1] * GRID_PX
            path = QPainterPath()
            path.addEllipse(QPointF(cx, cy), _DEGEN_X_R + self.HIT_TOL, _DEGEN_X_R + self.HIT_TOL)
            return path
        if len(pts_gu) < 2:
            return QPainterPath()
        pts = [QPointF(x * GRID_PX, y * GRID_PX) for x, y in pts_gu]
        line = self._build_wire_path(pts)

        stroker = QPainterPathStroker()
        stroker.setWidth(self.HIT_TOL * 2.0)
        hit = stroker.createStroke(line)

        # Include the draggable vertex handles so they remain grabbable even if
        # a handle sticks slightly outside the stroked band.
        for i, pt in enumerate(pts):
            if i in self.locked_indices:
                continue
            handle = QPainterPath()
            handle.addEllipse(pt, PIN_R + 1.0, PIN_R + 1.0)
            hit = hit.united(handle)
        return hit

    def _paint_degenerate(self, painter: QPainter, pt_gu: tuple[float, float]) -> None:
        """Draw a red ✕ for a degenerate single-point wire (see the class doc)."""
        painter.setRenderHint(QPainter.Antialiasing, True)
        cx, cy = pt_gu[0] * GRID_PX, pt_gu[1] * GRID_PX
        r = _DEGEN_X_R
        if self.isSelected():
            color = style.COLOR_SELECTED
        elif self._hovered:
            color = style.COLOR_HOVER
        else:
            color = style.COLOR_PIN          # red, theme-aware
        pen = QPen(QColor(color))
        pen.setWidthF(2.0)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawLine(QPointF(cx - r, cy - r), QPointF(cx + r, cy + r))
        painter.drawLine(QPointF(cx - r, cy + r), QPointF(cx + r, cy - r))

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ANN001
        pts_gu = self._draw_points()
        if len(pts_gu) == 1:
            if style.SHOW_EDIT_MARKS:
                self._paint_degenerate(painter, pts_gu[0])
            return
        if len(pts_gu) < 2:
            return
        painter.setRenderHint(QPainter.Antialiasing, True)
        if self.isSelected():
            color = style.COLOR_SELECTED
        elif self._hovered:
            color = style.COLOR_HOVER
        else:
            color = style.COLOR_NORMAL
        if self.wire.line_color and not self.isSelected() and not self._hovered:
            color = _resolve_tikz_color(self.wire.line_color).name()
        pen = _pen(color, self._line_width_px(), self._line_pen_style())
        if lengths := dash_lengths(self.wire.line_style):
            pen.setDashPattern([n * PX_PER_PT / pen.widthF() for n in lengths])
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        pts = [QPointF(x * GRID_PX, y * GRID_PX) for x, y in pts_gu]
        painter.drawPath(self._build_wire_path(pts))
        for hop in self.gaps:
            if not (hop.vertical_color or hop.vertical_dash or hop.vertical_thickness != 1):
                continue
            center = QPointF(hop.point[0] * GRID_PX, hop.point[1] * GRID_PX)
            axis = _gap_axis(hop)
            span = axis * (hop.half_width * GRID_PX)
            painter.save()
            painter.setPen(_pen(style.COLOR_BACKGROUND, pen.widthF() + 1))
            painter.drawLine(center - span, center + span)
            cross = QPen(pen)
            if hop.vertical_color and hop.vertical_color != "default":
                cross.setColor(_resolve_tikz_color(hop.vertical_color))
            cross.setWidthF(pen.widthF() * hop.vertical_thickness)
            if hop.vertical_dash and hop.vertical_dash != "default":
                cross.setStyle(_resolve_pen_style(hop.vertical_dash))
            painter.setPen(cross)
            a, b = (0.5, 0.3) if hop.mode == "jump" else (0.1, -0.1)
            painter.drawLine(center + span, center + span * a)
            painter.drawLine(center + span * b, center - span)
            painter.restore()

        # Custom endpoint markers (e.g. arrowheads for block diagrams).
        self._draw_markers(painter, pts, color)

        # Draw draggable vertex handles when the wire is selected or hovered,
        # so the user can see which nodes can be moved. Locked endpoints (on a
        # pin) are not drawn as grab handles.
        if style.SHOW_EDIT_MARKS and (self.isSelected() or self._hovered):
            painter.setPen(_pen(style.COLOR_SELECTED, 1.0))
            painter.setBrush(QBrush(QColor(style.COLOR_LABEL_BG)))
            for i, pt in enumerate(pts):
                if i in self.locked_indices:
                    continue
                painter.drawEllipse(pt, PIN_R, PIN_R)


# ---------------------------------------------------------------------------
# Wire preview ghost (WIRE mode)
# ---------------------------------------------------------------------------

class WirePreviewItem(QGraphicsItem):
    """Semi-transparent preview of a wire being routed in WIRE mode.

    Paints, in ghost colour:
      • the already-committed in-progress legs (``self.points``), and
      • the pending leg from the last committed vertex to the cursor.

    A marker is drawn at the snap end: a hollow ring when the cursor is snapped
    to a component pin, or a small filled dot for a bare grid-node anchor.
    Vertex dots mark each committed anchor so multi-leg routes read clearly.

    All coordinates are stored in **schematic grid units** and converted to
    pixels at paint time, matching :class:`WireItem`.
    """

    def __init__(self, parent: QGraphicsItem | None = None):
        super().__init__(parent)
        self.points: list[tuple[float, float]] = []   # committed vertices (GU)
        self.cursor: tuple[float, float] | None = None  # pending endpoint (GU)
        self.cursor_is_pin: bool = False
        # Live line-hops where the in-progress wire crosses existing wires; the
        # scene recomputes these as the cursor moves (set before set_path so the
        # geometry-change covers the bumps).
        self.hops: list = []
        self.gaps: list = []
        self.setZValue(1000)               # above components, like the place ghost
        self.setAcceptedMouseButtons(Qt.NoButton)  # never steal clicks

    # -- update API -------------------------------------------------------

    def set_path(
        self,
        points: list[tuple[float, float]],
        cursor: tuple[float, float] | None,
        cursor_is_pin: bool = False,
    ) -> None:
        self.prepareGeometryChange()
        self.points = list(points)
        self.cursor = cursor
        self.cursor_is_pin = cursor_is_pin
        self.update()

    # -- geometry ---------------------------------------------------------

    def _all_pts_px(self) -> list[QPointF]:
        pts = list(self.points)
        if self.cursor is not None:
            pts = pts + [self.cursor]
        return [QPointF(x * GRID_PX, y * GRID_PX) for x, y in pts]

    def boundingRect(self) -> QRectF:
        pts = self._all_pts_px()
        if not pts:
            return QRectF()
        xs = [p.x() for p in pts]
        ys = [p.y() for p in pts]
        margin = LINE_W + PIN_R + 4 + HOP_R          # +HOP_R so a bump isn't clipped
        return QRectF(
            min(xs) - margin,
            min(ys) - margin,
            max(xs) - min(xs) + 2 * margin,
            max(ys) - min(ys) + 2 * margin,
        )

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ANN001
        painter.setRenderHint(QPainter.Antialiasing, True)

        # --- the polyline (committed legs + pending leg) ------------------
        pts = self._all_pts_px()
        if len(pts) >= 2:
            pen = _pen(style.COLOR_GHOST, LINE_W, Qt.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(_polyline_with_hops(pts, self.hops))

        # --- committed vertex anchors (small ghost dots) ------------------
        if self.points:
            painter.setPen(_pen(style.COLOR_GHOST, 1.0))
            painter.setBrush(QBrush(QColor(style.COLOR_GHOST)))
            for x, y in self.points:
                painter.drawEllipse(QPointF(x * GRID_PX, y * GRID_PX), PIN_R, PIN_R)

        # --- snap-end marker ---------------------------------------------
        if self.cursor is not None:
            cx, cy = self.cursor[0] * GRID_PX, self.cursor[1] * GRID_PX
            if self.cursor_is_pin:
                # Hollow ring: snapping to a pin.
                painter.setPen(_pen(style.COLOR_SELECTED, LINE_W))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(QPointF(cx, cy), PIN_R + 2.5, PIN_R + 2.5)
            else:
                # Small filled dot: a bare grid-node anchor.
                painter.setPen(_pen(style.COLOR_GHOST, 1.0))
                painter.setBrush(QBrush(QColor(style.COLOR_GHOST)))
                painter.drawEllipse(QPointF(cx, cy), PIN_R, PIN_R)


# ---------------------------------------------------------------------------
# Pin-alignment guide
# ---------------------------------------------------------------------------

class AlignmentGuideItem(QGraphicsItem):
    """Faint full-span guide line(s) marking the x and/or y of a component pin a
    wire end has snapped onto (an "artificial grid line" extending from a pin).

    Drawn while routing or dragging a wire whose end lands *off the 0.25 GU grid*
    but **collinear with a pin** — the guide shows *why* it went off-grid (it is
    lined up with that pin), like a CAD alignment guide. ``guide_x``/``guide_y``
    are the snapped coordinates in grid units (either may be ``None``); the lines
    span the whole scene rect so the alignment reads across the canvas.
    Non-interactive and painted below the wire ghosts.
    """

    def __init__(self, parent: QGraphicsItem | None = None):
        super().__init__(parent)
        self.guide_x: float | None = None
        self.guide_y: float | None = None
        self.setZValue(40)                         # below ghosts/junctions, above wires
        self.setAcceptedMouseButtons(Qt.NoButton)  # never steal clicks

    def set_guides(self, gx: float | None, gy: float | None) -> None:
        self.prepareGeometryChange()
        self.guide_x = gx
        self.guide_y = gy
        self.update()

    def _scene_rect_px(self) -> QRectF:
        sc = self.scene()
        return sc.sceneRect() if sc is not None else QRectF()

    def boundingRect(self) -> QRectF:
        return self._scene_rect_px()

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ANN001
        rect = self._scene_rect_px()
        if rect.isEmpty():
            return
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.setPen(_pen(style.COLOR_GUIDE, 1.0, Qt.DashLine))
        if self.guide_x is not None:
            x = self.guide_x * GRID_PX
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        if self.guide_y is not None:
            y = self.guide_y * GRID_PX
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))


# ---------------------------------------------------------------------------
# Junction dot
# ---------------------------------------------------------------------------

class JunctionItem(QGraphicsItem):
    """A solid connection dot drawn where 3+ wires (or a pin + 2 wires) meet.

    Non-interactive (it carries no selection / hit area) and drawn above wires
    so it reads clearly. Position is set by the scene in scene coordinates; the
    dot is painted at the item origin.
    """

    R: float = PIN_R + 1.0   # slightly larger than a pin dot, for visibility
    HOVER_GROW: float = 2.5  # extra radius when hovered (matches JunctionDragItem)

    def __init__(self, parent: QGraphicsItem | None = None):
        super().__init__(parent)
        self.setZValue(50)                       # above wires, below ghosts
        self.setAcceptedMouseButtons(Qt.NoButton)
        # Hover feedback: the dot grows + highlights to signal it's draggable.
        self.setAcceptHoverEvents(True)
        self._hover = False

    def _radius(self) -> float:
        return self.R + (self.HOVER_GROW if self._hover else 0.0)

    def hoverEnterEvent(self, event) -> None:  # noqa: ANN001, N802
        self._hover = True
        self.prepareGeometryChange()
        self.update()

    def hoverLeaveEvent(self, event) -> None:  # noqa: ANN001, N802
        self._hover = False
        self.prepareGeometryChange()
        self.update()

    def boundingRect(self) -> QRectF:
        m = self.R + self.HOVER_GROW + 1.0
        return QRectF(-m, -m, 2 * m, 2 * m)

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ANN001
        painter.setRenderHint(QPainter.Antialiasing, True)
        color = style.COLOR_SELECTED if self._hover else style.COLOR_NORMAL
        painter.setPen(_pen(color, 1.0))
        fill = QColor(color)
        fill.setAlphaF(getattr(self, "fill_opacity", 1.0))
        painter.setBrush(QBrush(fill))
        painter.drawEllipse(QPointF(0.0, 0.0), self._radius(), self._radius())


class JunctionDragItem(QGraphicsItem):
    """A highlighted, enlarged junction dot shown while a junction is being
    dragged — makes it clear the junction (with all its wires) is moving."""

    R: float = JunctionItem.R + 2.5   # noticeably bigger than a resting dot

    def __init__(self, parent: QGraphicsItem | None = None):
        super().__init__(parent)
        self.setZValue(1100)                     # above wires, ghosts, dots
        self.setAcceptedMouseButtons(Qt.NoButton)

    def boundingRect(self) -> QRectF:
        m = self.R + 1.0
        return QRectF(-m, -m, 2 * m, 2 * m)

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ANN001
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(_pen(style.COLOR_SELECTED, 1.0))
        painter.setBrush(QBrush(QColor(style.COLOR_SELECTED)))
        painter.drawEllipse(QPointF(0.0, 0.0), self.R, self.R)


# ---------------------------------------------------------------------------
# Open-circle node (unconnected wire endpoint)
# ---------------------------------------------------------------------------

class OpenCircleItem(QGraphicsItem):
    """An open circle drawn at a wire endpoint that is not connected to any pin.

    Mirrors the CircuiTikZ \\node[ocirc] marker. Non-interactive (no selection /
    hit area); drawn above wires. Position is set by the scene in scene
    coordinates; the circle is painted at the item origin.
    """

    R: float = PIN_R + 1.0   # same radius as JunctionItem for visual consistency

    def __init__(self, parent: QGraphicsItem | None = None):
        super().__init__(parent)
        self.setZValue(50)                       # above wires, below ghosts
        self.setAcceptedMouseButtons(Qt.NoButton)

    def boundingRect(self) -> QRectF:
        m = self.R + 1.0
        return QRectF(-m, -m, 2 * m, 2 * m)

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ANN001
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(_pen(style.COLOR_NORMAL, LINE_W))
        fill = _resolve_tikz_color(self.fill_color) if getattr(self, "fill_color", "") else QColor(style.COLOR_BACKGROUND)
        fill.setAlphaF(getattr(self, "fill_opacity", 1.0))
        painter.setBrush(fill)
        painter.drawEllipse(QPointF(0.0, 0.0), self.R, self.R)


# ---------------------------------------------------------------------------
# Drawing annotations (non-circuit visual elements)
# ---------------------------------------------------------------------------

class _DrawingAnnotationBase(ComponentItem):
    """Base for drawing annotations (text_node, rect, circle, bipole).

    A thin marker subclass: z_order → Qt z-value is now handled by the base
    :class:`ComponentItem` (every component carries a layer), so this only exists
    to group the drawing-annotation kinds and host their shared style helpers.
    """

    def _set_fill_brush(self, painter: QPainter) -> None:
        comp = self._component
        if self._ghost or not comp.fill_color:
            painter.setBrush(Qt.NoBrush)
            return
        fill = _resolve_tikz_color(comp.fill_color)
        fill.setAlphaF(comp.fill_opacity)
        painter.setBrush(QBrush(fill))


class ArcItem(_DrawingAnnotationBase):
    """A circular annotation with an end marker tangent to the arc."""

    def _node_text_anchor_rel(self) -> QPointF:
        comp = self._component
        dx, dy = comp.center_offset(comp.start_angle)
        return self.transform().map(QPointF(dx * GRID_PX, -dy * GRID_PX))

    def _node_text_fraction(self) -> tuple[float, float]:
        return LABEL_DIRECTIONS["center"]

    def _paths(self) -> tuple[QPainterPath, QPainterPath]:
        comp = self._component
        radius = comp.radius * GRID_PX
        sweep = comp.end_angle - comp.start_angle
        dx, dy = comp.center_offset(comp.start_angle)
        cx, cy = dx * GRID_PX, -dy * GRID_PX
        circle = QRectF(cx - radius, cy - radius, 2 * radius, 2 * radius)
        curve = QPainterPath()
        curve.arcMoveTo(circle, comp.start_angle)
        if abs(sweep) >= 360:
            turn = math.copysign(360.0, sweep)
            curve.arcTo(circle, comp.start_angle, turn)
            sweep = math.fmod(sweep, 360.0)
        curve.arcTo(circle, comp.start_angle, sweep)

        tip = QPainterPath()
        if comp.start_angle == comp.end_angle:
            return curve, tip
        size = 7.0 + self._stroke_width()
        arrow = comp.arrow_style
        if arrow == "Circle":
            tip.addEllipse(QRectF(-size, -size / 2, size, size))
        elif arrow == "Bar":
            tip.moveTo(0, -size / 2)
            tip.lineTo(0, size / 2)
        elif arrow == "To":
            tip.moveTo(-size * 0.8, -size / 2)
            tip.quadTo(-size * 0.5, 0, 0, 0)
            tip.quadTo(-size * 0.5, 0, -size * 0.8, size / 2)
        else:
            tip.moveTo(0, 0)
            if arrow == "Diamond":
                tip.lineTo(-size / 2, -size * 0.4)
                tip.lineTo(-size, 0)
                tip.lineTo(-size / 2, size * 0.4)
            else:
                tip.lineTo(-size, -size * 0.4)
                inset = {"Stealth": 0.59, "Latex": 0.8}.get(arrow, 1.0)
                tip.lineTo(-size * inset, 0)
                tip.lineTo(-size, size * 0.4)
            tip.closeSubpath()
        tangent = -comp.end_angle + (-90 if comp.end_angle > comp.start_angle else 90)
        end = curve.currentPosition()
        transform = QTransform().translate(end.x(), end.y()).rotate(tangent)
        return curve, transform.map(tip)

    def _stroke_width(self) -> float:
        return LINE_W * self._component.line_width / 0.4

    def shape(self) -> QPainterPath:
        curve, tip = self._paths()
        stroker = QPainterPathStroker()
        stroker.setWidth(max(8.0, self._stroke_width() + 2.0))
        hit = stroker.createStroke(curve).united(stroker.createStroke(tip)).united(tip)
        if hit.isEmpty():
            hit.addEllipse(QRectF(-4, -4, 8, 8))
        return hit

    def boundingRect(self) -> QRectF:
        return self.shape().boundingRect().united(QRectF(-4, -4, 8, 8))

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ANN001
        color = self._body_color()
        if self._component.line_color and not self._ghost:
            color = _resolve_tikz_color(self._component.line_color).name()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(_pen(color, self._stroke_width()))
        painter.setBrush(Qt.NoBrush)
        curve, tip = self._paths()
        painter.drawPath(curve)
        if self._component.arrow_style not in ("To", "Bar"):
            painter.setBrush(QBrush(QColor(color)))
        painter.drawPath(tip)
        if style.SHOW_EDIT_MARKS and self.isSelected() and not self._ghost:
            painter.setPen(_pen(style.COLOR_SELECTED, 1.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(curve.pointAtPercent(0), 2.5, 2.5)


_RECT_STYLE_MAP: dict[str, Qt.PenStyle] = {
    "":               Qt.SolidLine,
    "solid":          Qt.SolidLine,
    "dashed":         Qt.DashLine,
    "dotted":         Qt.DotLine,
    "dash dot":       Qt.DashDotLine,
}


def _resolve_pen_style(line_style: str) -> Qt.PenStyle:
    """Map a StyledComponent ``line_style`` token to a Qt pen style.

    Shared by RectItem and BipoleItem so both render the same line styles
    (unknown/empty → solid).
    """
    return _RECT_STYLE_MAP.get(line_style.strip().lower(), Qt.SolidLine)


class TextNodeItem(_DrawingAnnotationBase):
    """Text annotation placed at a point on the canvas.

    ``component.options`` holds the text string; ``component.font_size``
    overrides the font size in points (default 12 pt).  No circuit pins —
    invisible to the connectivity model.
    """

    def _build_font(self) -> QFont:
        from app.components.model import TextNodeComponent
        comp = self._component
        assert isinstance(comp, TextNodeComponent)
        return _fonted_qfont(comp)

    # Text-node content is free text, not key=value options — edit it verbatim
    # (no comma<->newline conversion).
    def _options_to_editable(self, options: str) -> str:
        return options

    def _options_from_editable(self, text: str) -> str:
        return text

    def _sync_options_item(self) -> None:
        # When not editing: text is drawn inline in paint(); hide the label.
        if not self._options_item.is_editing:
            self._options_item.setVisible(False)
        if not self._ghost:
            self._request_vector(self._component.options)

    def begin_options_edit(self) -> None:
        """Activate inline editing of the text content on the canvas body."""
        if self._options_item.is_editing:
            return
        font = self._build_font()
        self._options_item.setFont(font)
        self._options_item.setPlainText(self._component.options)
        # Position at item centre, no counter-rotation (editor rotates with body).
        rect = self.boundingRect()
        self._options_item.setTransform(QTransform())
        # Centre the editor within the bounding rect.
        er = self._options_item.boundingRect()
        self._options_item.setPos(
            rect.center().x() - er.width() / 2,
            rect.center().y() - er.height() / 2,
        )
        self._options_item.setVisible(True)
        self._options_item.begin_edit()

    def boundingRect(self) -> QRectF:
        from app.components.model import TextNodeComponent
        comp = self._component
        assert isinstance(comp, TextNodeComponent)
        if self._vec_path is not None and not self._options_item.is_editing:
            scale = self._vec_scale()
            r = self._vec_path.boundingRect()
            w, h = r.width() * scale, r.height() * scale
            m = 2.0
            return QRectF(-w / 2.0 - m, -h / 2.0 - m, w + 2 * m, h + 2 * m)
        text = comp.options or "T"
        fs_px = max(1, round(comp.font_size * GRID_PX / _PT_PER_GU))
        bold_factor = 1.08 if comp.font_bold else 1.0
        approx_w = max(fs_px * 2.0, len(text) * fs_px * 0.65 * bold_factor)
        h = fs_px * 1.8
        return QRectF(-approx_w / 2.0, -h / 2.0, approx_w, h)

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ANN001
        painter.setRenderHint(QPainter.Antialiasing, True)
        color = self._body_color()

        painter.setFont(self._build_font())

        text = self._component.options
        rect = self.boundingRect()

        # Suppress drawn text while the inline editor is active.
        if self._options_item.is_editing:
            painter.setPen(_pen(color, LINE_W, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(rect)
        elif text and self._vec_path is not None:
            # Vector math preview, centred on the item origin.  The path is
            # baseline-normalised, so centre its ink bbox (offset by r.center()).
            scale = self._vec_scale()
            r = self._vec_path.boundingRect()
            painter.save()
            painter.scale(scale, scale)
            painter.translate(-r.center().x(), -r.center().y())
            painter.fillPath(self._vec_path, QBrush(self._custom_label_color(color)))
            painter.restore()
        elif text:
            painter.setPen(QPen(self._custom_label_color(color)))
            painter.setBrush(Qt.NoBrush)
            painter.drawText(rect, Qt.AlignCenter, text)
        elif style.SHOW_EDIT_MARKS:
            # Empty text: draw a dashed placeholder box with "Text" hint.
            painter.setPen(_pen(color, LINE_W, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(rect)
            if not self._ghost:
                painter.drawText(rect, Qt.AlignCenter, "Text")

        if style.SHOW_EDIT_MARKS and self.isSelected() and not self._ghost:
            painter.setPen(_pen(style.COLOR_SELECTED, 1.0, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(rect)


# xcolor's base colour names (the set TikZ always has), as 0–255 RGB. The canvas
# must agree with what LaTeX renders, so these are xcolor's values, not Qt/SVG's
# (xcolor ``orange`` is (1, 0.5, 0), not SVG's (255, 165, 0)).
_XCOLOR_NAMED: dict[str, tuple[int, int, int]] = {
    "white":     (255, 255, 255),
    "black":     (0,   0,   0),
    "gray":      (128, 128, 128),
    "lightgray": (191, 191, 191),
    "darkgray":  (64,  64,  64),
    "red":       (255, 0,   0),
    "green":     (0,   255, 0),
    "blue":      (0,   0,   255),
    "cyan":      (0,   255, 255),
    "magenta":   (255, 0,   255),
    "yellow":    (255, 255, 0),
    "orange":    (255, 128, 0),
    "violet":    (128, 0,   128),
    "purple":    (191, 0,   64),
    "brown":     (191, 128, 64),
    "pink":      (255, 191, 191),
    "lime":      (191, 255, 0),
    "olive":     (128, 128, 0),
    "teal":      (0,   128, 128),
}


#: Two glyphs belong to the same printed label when the gap between their boxes is
#: at most this fraction of the taller one's height. Measured over every kind with
#: text: letters within a label sit up to ~0.4× apart (DSP's S–P, a two-digit
#: qfpchip pin number, Q̄'s overline above its Q), separate labels ≥0.8× (adc's A
#: and D), so 0.6 has margin both ways (tests pin every kind's label count).
GLYPH_LABEL_GAP = 0.6


def _glyph_clusters(rects: list[QRectF]) -> list[list[int]]:
    """Group glyph indices into printed labels (see :data:`GLYPH_LABEL_GAP`) — e.g.
    the letters of "CLK", or a Q and the separate overline rule that makes it Q̄."""
    def gap(a: QRectF, b: QRectF) -> float:
        dx = max(b.left() - a.right(), a.left() - b.right(), 0.0)
        dy = max(b.top() - a.bottom(), a.top() - b.bottom(), 0.0)
        return max(dx, dy)

    groups: list[list[int]] = []
    for i, r in enumerate(rects):
        hits = [g for g in groups if any(
            gap(r, rects[j]) <= GLYPH_LABEL_GAP * max(r.height(), rects[j].height())
            for j in g)]
        groups = [g for g in groups if g not in hits] + [[i] + [j for g in hits for j in g]]
    return groups


def upright_glyphs(paths: list[QPainterPath], item_xform: QTransform,
                   placed: list[QPainterPath] | None = None) -> list[QPainterPath]:
    """*paths* (glyphs, item-local px) re-oriented so that, drawn under the item's
    *item_xform*, each label reads upright and unmirrored, still centred where
    the item transform puts it.

    Glyphs are first grouped into labels (:func:`_glyph_clusters` — a letter and
    its overline bar are separate glyphs), and each label is pre-transformed by
    the inverse of the item's rotation/mirror about the label's own centre, so
    the item transform cancels out for its shape but still carries its position.
    Used for text CircuiTikZ keeps upright (flip-flop letters, chip pin numbers,
    "DSP"; issue #49).

    *placed* (same length) gives each glyph's **position** when an earlier step
    already moved it — a two-port block's inner text, which
    :func:`twoport_inner_paths` swaps and counter-rotates. The label's shape is
    then still taken from *paths* (the upright local glyph), only its centre
    from *placed*: re-uprighting the already-turned glyph would leave the
    two-port counter-rotation on it."""
    lin = QTransform(item_xform.m11(), item_xform.m12(),
                     item_xform.m21(), item_xform.m22(), 0.0, 0.0)
    inv, ok = lin.inverted()
    if not ok or not paths:
        return list(paths)
    placed = paths if placed is None else placed
    rects = [p.boundingRect() for p in paths]
    prects = [p.boundingRect() for p in placed]
    out = list(paths)
    for group in _glyph_clusters(rects):
        box, pbox = rects[group[0]], prects[group[0]]
        for j in group[1:]:
            box = box.united(rects[j])
            pbox = pbox.united(prects[j])
        c, pc = box.center(), pbox.center()
        t = QTransform.fromTranslate(-c.x(), -c.y()) * inv * QTransform.fromTranslate(pc.x(), pc.y())
        for j in group:
            out[j] = t.map(paths[j])
    return out


def unmirrored_glyphs(paths: list[QPainterPath], item_xform: QTransform,
                      rotation: int) -> list[QPainterPath]:
    """*paths* (glyphs, item-local px) with each label flipped in place so that,
    under a **mirroring** *item_xform*, it reads un-mirrored while still turning
    with the body — for text that rotates with its symbol (a thermistor's ϑ).

    A local flip in x or in y both cancel the reflection; they differ by a
    half-turn, so the one leaving the label closest to upright is used, and at a
    sideways tie the one matching the unmirrored text at this *rotation* — the
    same choice :func:`app.components.library.text_unflip_option` makes for the
    export. Labels are grouped as in :func:`upright_glyphs`. Unchanged when the
    item transform does not mirror."""
    import math
    lin = QTransform(item_xform.m11(), item_xform.m12(),
                     item_xform.m21(), item_xform.m22(), 0.0, 0.0)
    if lin.determinant() >= 0 or not paths:
        return list(paths)

    def angle(t: QTransform) -> float:
        return math.degrees(math.atan2(t.m12(), t.m11()))

    def off(a: float, b: float) -> float:
        return abs((a - b + 180.0) % 360.0 - 180.0)

    best = None
    for f in (QTransform.fromScale(-1.0, 1.0), QTransform.fromScale(1.0, -1.0)):
        a = angle(f * lin)
        key = (round(off(a, 0.0), 6), off(a, float(rotation)))
        if best is None or key < best[0]:
            best = (key, f)
    flip = best[1]
    rects = [p.boundingRect() for p in paths]
    out = list(paths)
    for group in _glyph_clusters(rects):
        box = rects[group[0]]
        for j in group[1:]:
            box = box.united(rects[j])
        c = box.center()
        t = QTransform.fromTranslate(-c.x(), -c.y()) * flip * QTransform.fromTranslate(c.x(), c.y())
        for j in group:
            out[j] = t.map(paths[j])
    return out


def readable_glyphs(kind: str, paths: list[QPainterPath], item_xform: QTransform,
                    rotation: int,
                    placed: list[QPainterPath] | None = None, *,
                    rotated_numbers: bool = False) -> list[QPainterPath] | None:
    """Canvas counterpart of the export's text un-flip (issue #49): the glyph
    *paths* re-oriented so *kind*'s text reads like the rendered output, or
    ``None`` when *kind* has no text needing it (:data:`library.TEXT_UNFLIP`).
    *placed*: glyph positions already moved by an earlier step (see
    :func:`upright_glyphs`)."""
    from app.components import library
    cat = library.text_unflip_category(kind, rotated_numbers=rotated_numbers)
    if cat == "upright":
        return upright_glyphs(paths, item_xform, placed)
    if cat == "body":
        return unmirrored_glyphs(paths, item_xform, rotation)
    return None


def upright_glyph(path: QPainterPath, item_xform: QTransform) -> QPainterPath:
    """Single-glyph form of :func:`upright_glyphs`."""
    return upright_glyphs([path], item_xform)[0]


def _styled_symbol_pen(stroke: str, width: float, line_style: str, line_color: str,
                       state_color: str, dash: list[float] | None = None) -> QPen:
    """Pen for one circuit-symbol path: the symbol's own *stroke* colour and *dash*,
    overridden by the user's Line colour / Line style (see ``symbol_style``) the way
    CircuiTikZ's ``color=`` / ``dashed`` override them. Selection/hover tints win over
    the line colour so the user can still see what is selected. Shared by every item
    class that paints symbol paths so they cannot drift apart."""
    if line_color and state_color == style.COLOR_NORMAL:
        stroke = _resolve_tikz_color(line_color).name()
    pen = _pen(stroke, width)
    user = _resolve_pen_style(line_style)
    if user != Qt.SolidLine:
        pen.setStyle(user)
    elif dash:
        pen.setDashPattern(dash)
    return pen


def _outline_color(comp, state_color: str) -> str:  # noqa: ANN001
    """Pen colour for a styled box/bipole outline: its ``line_color`` when set
    and the item is in its normal state. Selection/hover/ghost tints win, so the
    user can still see what is selected."""
    lc = getattr(comp, "line_color", "")
    if lc and state_color == style.COLOR_NORMAL:
        return _resolve_tikz_color(lc).name()
    return state_color


def twoport_inner_rotation_for(item_xform: QTransform) -> int:
    """CircuiTikZ's two-port inner counter-rotation (degrees CCW, TikZ y-up) for
    a path symbol drawn under *item_xform*: the emitted path runs along the item's
    local +x axis, so its TikZ direction is that axis mapped to the scene with y
    negated (:func:`app.components.library.twoport_inner_rotation`)."""
    from app.components import library
    v = item_xform.map(QPointF(1.0, 0.0)) - item_xform.map(QPointF(0.0, 0.0))
    return library.twoport_inner_rotation(math.degrees(math.atan2(-v.y(), v.x())))


def twoport_inner_paths(kind: str, paths: list[QPainterPath],
                        item_xform: QTransform) -> list[QPainterPath] | None:
    """*paths* (a path symbol's geometry, item-local px) with the inner symbol
    re-oriented the way CircuiTikZ draws a two-port block on a path, or ``None``
    when *kind* is not one (:data:`app.components.library.TWOPORT_UPRIGHT_INNER`).

    The baked geometry is the block on a rightward path. CircuiTikZ turns the box
    and leads with the path but counter-rotates everything inside by the path
    direction snapped to 90° (``\\@@rotation``), and for a backwards path swaps
    the two halves of an A/D-style symbol (:data:`~app.components.library.
    TWOPORT_SWAP_ANCHORS`). Here the lead (the widest, full-span path) is kept;
    every other path is swapped if needed, then turned by the counter-rotation
    about the box centre — the square box maps onto itself — so that under
    *item_xform* (rotation and mirror) the canvas matches the export."""
    from app.components import library
    kw = library.twoport_tikz(kind)
    if kw is None or len(paths) < 2:
        return None
    rects = [p.boundingRect() for p in paths]
    lead = max(range(len(paths)), key=lambda i: rects[i].width())
    box = None
    for i, r in enumerate(rects):
        if i != lead:
            box = r if box is None else box.united(r)
    c = box.center()
    half = box.width() / 2.0
    rot = twoport_inner_rotation_for(item_xform)
    swap = library.TWOPORT_SWAP_ANCHORS.get(kw) if rot >= 145 else None
    # TikZ CCW rotation by `rot` in y-up coordinates is a Qt rotate(-rot) in the
    # item's y-down local frame.
    turn = (QTransform.fromTranslate(-c.x(), -c.y()) * QTransform().rotate(-rot)
            * QTransform.fromTranslate(c.x(), c.y()))
    eps = 0.05 * half
    out = list(paths)
    for i, p in enumerate(paths):
        if i == lead:
            continue
        if swap is not None:
            dy = rects[i].center().y() - c.y()
            anchor = swap[0] if dy < -eps else swap[1] if dy > eps else None
            if anchor is not None:   # point-reflect the half's anchor (TikZ y-up)
                p = QTransform.fromTranslate(-2.0 * anchor[0] * half,
                                             2.0 * anchor[1] * half).map(p)
        out[i] = turn.map(p)
    return out


def _resolve_tikz_color(tikz: str) -> QColor:
    """Convert a TikZ color string (e.g. ``"yellow!20"``) to a :class:`QColor`.

    Handles xcolor's named colours, the ``color!percent`` mixing-with-white
    syntax of the preset palettes, and the ``{rgb,255:red,R;green,G;blue,B}``
    form a custom pick is stored as.  Falls back to Qt's own parser for
    any string it doesn't recognise.
    """
    tikz = tikz.strip()
    rgb = parse_tikz_rgb_color(tikz)       # a custom-picked {rgb,255:…} colour
    if rgb is not None:
        return QColor(*rgb)
    if "!" in tikz:
        parts = tikz.split("!", 1)
        base_name = parts[0].strip().lower()
        try:
            pct = float(parts[1].strip()) / 100.0
        except ValueError:
            pct = 1.0
        base = _XCOLOR_NAMED.get(base_name, (0, 0, 0))
        # Mix base color with white: result = white*(1-pct) + base*pct
        r = int(round(255 * (1 - pct) + base[0] * pct))
        g = int(round(255 * (1 - pct) + base[1] * pct))
        b = int(round(255 * (1 - pct) + base[2] * pct))
        return QColor(r, g, b)
    lower = tikz.lower()
    if lower in _XCOLOR_NAMED:
        return QColor(*_XCOLOR_NAMED[lower])
    c = QColor(tikz)
    return c if c.isValid() else QColor(Qt.white)


#: Public name for the inspector's colour swatches.
resolve_tikz_color = _resolve_tikz_color


# Connection-point dots drawn around rect/circle perimeters: smaller and more
# muted than a component pin (PIN_R), to read as a subtle "connection rail".
_CONN_DOT_R = PIN_R * 0.55
_CONN_DOT_COLOR = QColor(200, 60, 60, 120)   # translucent red


class RectItem(_DrawingAnnotationBase, _ResizableTwoTerminalItem):
    """Rectangle drawing element.

    ``component.position`` is the first corner; ``component.span_override`` (or
    ``default_span``) gives the offset (dx, dy) to the opposite corner.
    Fill and line style come from the StyledComponent fields (``fill_color``,
    ``line_style``); the outline width is the unified ``Component.line_width``.
    No circuit pins.
    """

    def _origin_draggable(self) -> bool:
        # A box resizes as an anchored scale about its first corner, so only the
        # opposite-corner (terminal) handle is draggable.
        return False

    def _sync_options_item(self) -> None:
        # The centred text label (component.options) is drawn inline in
        # _draw_body(); hide the floating editor child unless it is active.
        if not self._options_item.is_editing:
            self._options_item.setVisible(False)
        if not self._ghost:
            self._request_vector(self._component.options)

    # Rect text is free text, not key=value options — edit it verbatim
    # (no comma<->newline conversion), like TextNodeItem.
    def _options_to_editable(self, options: str) -> str:
        return options

    def _options_from_editable(self, text: str) -> str:
        return text

    def _label_rect(self, width: float, height: float) -> QRectF:
        box = QRectF(QPointF(), self._endpoint_px()).normalized()
        comp = self._component
        position = comp.label_position if comp.kind == "rect" else "center"
        fx, fy = LABEL_DIRECTIONS[position]
        ax, ay = LABEL_DIRECTIONS[label_anchor_for(comp.label_anchor, position)]
        gx, gy = label_gap_offset(position, comp.label_gap)
        x = box.left() + fx * box.width() - ax * width + gx * GRID_PX
        y = box.top() + fy * box.height() - ay * height + gy * GRID_PX
        return QRectF(x, y, width, height)

    def _label_size(self) -> tuple[float, float]:
        if self._vec_path is not None:
            bounds = self._vec_path.boundingRect()
            scale = self._vec_scale()
            return bounds.width() * scale, bounds.height() * scale
        metrics = QFontMetricsF(_fonted_qfont(self._component))
        return metrics.horizontalAdvance(self._component.options), metrics.height()

    def begin_options_edit(self) -> None:
        """Activate inline editing at the label placement."""
        if self._options_item.is_editing:
            return
        self._options_item.setFont(_fonted_qfont(self._component))
        self._options_item.setTransform(QTransform())
        self._options_item.setPlainText(self._component.options)
        er = self._options_item.boundingRect()
        self._options_item.setPos(self._label_rect(er.width(), er.height()).topLeft() - er.topLeft())
        self._options_item.setVisible(True)
        self._options_item.begin_edit()

    def boundingRect(self) -> QRectF:
        base = super().boundingRect()
        if self._component.options and not self._options_item.is_editing and not self._ghost:
            text_rect = self._label_rect(*self._label_size()).adjusted(-2, -2, 2, 2)
            return base.united(text_rect)
        return base

    def _set_shape_style(self, painter: QPainter, color: str) -> None:
        comp = self._component
        # Convert pt to pixels: 1 pt ≈ 1.333 px at 96 dpi; keep proportional.
        line_width_px = comp.line_width * 1.333
        painter.setPen(_pen(_outline_color(comp, color), line_width_px, _resolve_pen_style(comp.line_style)))
        self._set_fill_brush(painter)

    def shape(self) -> QPainterPath:
        """Full rectangle area (interior + border) as the hit region.

        The base class returns a stroked path along the diagonal (treating the
        rect like a two-terminal wire), which makes only a narrow strip near the
        centre line selectable.  Override to include the entire rectangle so the
        user can click anywhere inside or on the border.
        """
        ep = self._endpoint_px()
        x0 = min(0.0, ep.x())
        y0 = min(0.0, ep.y())
        x1 = max(0.0, ep.x())
        y1 = max(0.0, ep.y())
        rect = QRectF(x0, y0, x1 - x0, y1 - y0)

        # Stroked border band.
        stroker = QPainterPathStroker()
        stroker.setWidth(8.0)
        border = QPainterPath()
        border.addRect(rect)
        path = stroker.createStroke(border)

        # Include the interior so clicking anywhere inside selects the rect.
        interior = QPainterPath()
        interior.addRect(rect)
        path = path.united(interior)

        # Include the resize handle at the far corner.
        handle = QPainterPath()
        handle.addRect(
            ep.x() - _HANDLE_HALF - 2, ep.y() - _HANDLE_HALF - 2,
            (_HANDLE_HALF + 2) * 2, (_HANDLE_HALF + 2) * 2,
        )
        return path.united(handle)

    def _draw_shape(self, painter: QPainter, color: str, rect: QRectF) -> None:
        """Stroke/fill the outline shape. Overridden by CircleItem (ellipse)."""
        self._set_shape_style(painter, color)
        painter.drawRect(rect)

    def _draw_body(self, painter: QPainter, color: str, ep: QPointF) -> None:
        x0 = min(0.0, ep.x())
        y0 = min(0.0, ep.y())
        x1 = max(0.0, ep.x())
        y1 = max(0.0, ep.y())
        rect = QRectF(x0, y0, x1 - x0, y1 - y0)

        self._draw_shape(painter, color, rect)
        if self._component.kind == "rect" and self._component.rect_text and not self._ghost:
            self._draw_inside_text(painter, color, rect)

        # Separate label (component.options); typeset math when rendered,
        # raw text otherwise.  Suppressed while the inline editor is active.
        text = self._component.options
        if text and not self._ghost and not self._options_item.is_editing:
            label = self._label_rect(*self._label_size())
            if self._vec_path is not None:
                scale = self._vec_scale()
                pr = self._vec_path.boundingRect()
                painter.save()
                painter.translate(label.topLeft())
                painter.scale(scale, scale)
                painter.translate(-pr.topLeft())
                painter.fillPath(self._vec_path, QBrush(self._custom_label_color(color)))
                painter.restore()
            else:
                painter.setFont(_fonted_qfont(self._component))
                painter.setPen(QPen(self._custom_label_color(color)))
                painter.setBrush(Qt.NoBrush)
                painter.drawText(label, Qt.AlignCenter | Qt.TextDontClip, text)

    def _inside_path(self, width: float) -> QPainterPath | None:
        from app.preview.mathrender import render_async

        comp = self._component
        align = {"left": r"\raggedright", "center": r"\centering", "right": r"\raggedleft"}
        font = (r"\bfseries" if comp.font_bold else "") + (r"\itshape" if comp.font_italic else "")
        lines = rectangle_lines(comp.rect_text)
        fragment = (rf"\parbox{{{width / GRID_PX:.6f}cm}}{{\fontsize{{{comp.font_size:g}}}"
                    rf"{{{comp.font_size * 1.2:g}}}\selectfont{font}"
                    rf"{align[comp.rect_text_align]} {lines}}}")
        if fragment != getattr(self, "_inside_fragment", None):
            self._inside_fragment = fragment
            self._inside_vector = None

            def ready(path):
                if isValid(self) and fragment == self._inside_fragment:
                    self._inside_vector = path
                    self.update()

            from app.preview import mathrender
            if mathrender._active_engine() == "ziamath":
                mathrender.render_lines_async(comp.rect_text.splitlines(), comp.rect_text_align, ready,
                                              size=comp.font_size, width=width / _VEC_SCALE)
            else:
                render_async(fragment, ready)
        return self._inside_vector

    def _draw_inside_text(self, painter: QPainter, color: str, box: QRectF) -> None:
        comp = self._component
        padding = RECT_TEXT_PADDING_PT * PX_PER_PT
        area = box.adjusted(padding, padding, -padding, -padding)
        if area.isEmpty():
            return
        horizontal = {"left": Qt.AlignLeft, "center": Qt.AlignHCenter, "right": Qt.AlignRight}
        _, fy = LABEL_DIRECTIONS[comp.rect_text_anchor]
        vertical = {0: Qt.AlignTop, 0.5: Qt.AlignVCenter, 1: Qt.AlignBottom}
        painter.save()
        flags = horizontal[comp.rect_text_align] | vertical[fy] | Qt.TextWordWrap
        if style.SHOW_EDIT_MARKS:
            painter.setClipRect(area, Qt.IntersectClip)
        else:                      # LaTeX lets long text run past the box
            flags |= Qt.TextDontClip
        painter.setFont(_fonted_qfont(comp))
        ink = _resolve_tikz_color(comp.rect_text_color) if comp.rect_text_color else QColor(color)
        painter.setPen(ink)
        path = self._inside_path(area.width())
        if path is not None and not path.isEmpty():
            bounds = path.boundingRect()
            x = area.left() + (area.width() - bounds.width() * _VEC_SCALE) * {
                "left": 0, "center": 0.5, "right": 1,
            }[comp.rect_text_align]
            y = area.top() + (area.height() - bounds.height() * _VEC_SCALE) * fy
            painter.translate(x, y)
            painter.scale(_VEC_SCALE, _VEC_SCALE)
            painter.translate(-bounds.topLeft())
            painter.fillPath(path, ink)
        else:
            painter.drawText(area, flags, comp.rect_text)
        painter.restore()

    def _connection_dots_local(self) -> list[QPointF]:
        """Local-px connection points to mark with dots — the full perimeter at
        0.25 GU (overridden by :class:`CircleItem` to the four cardinal points)."""
        ep = self._endpoint_px()
        x0, y0 = min(0.0, ep.x()), min(0.0, ep.y())
        x1, y1 = max(0.0, ep.x()), max(0.0, ep.y())
        step = 0.25 * GRID_PX
        nx = max(1, round((x1 - x0) / step))
        ny = max(1, round((y1 - y0) / step))
        seen: set[tuple[float, float]] = set()
        out: list[QPointF] = []

        def add(x: float, y: float) -> None:
            k = (round(x, 3), round(y, 3))
            if k not in seen:
                seen.add(k)
                out.append(QPointF(x, y))

        for i in range(nx + 1):
            x = x0 + i * step
            add(x, y0)
            add(x, y1)
        for j in range(ny + 1):
            y = y0 + j * step
            add(x0, y)
            add(x1, y)
        return out

    def _draw_connection_dots(self, painter: QPainter) -> None:
        if not style.SHOW_EDIT_MARKS:
            return
        # No dots on a ghost, or on a box whose wire connections are off (the
        # default: an enclosure, not a block-diagram node).
        if self._ghost or not getattr(self.component, "wire_connections", False):
            return
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(_CONN_DOT_COLOR))
        for p in self._connection_dots_local():
            painter.drawEllipse(p, _CONN_DOT_R, _CONN_DOT_R)

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ANN001
        painter.setRenderHint(QPainter.Antialiasing, True)
        color = self._body_color()
        ep = self._endpoint_px()
        self._draw_body(painter, color, ep)
        # Muted connection-point dots around the perimeter (where wires attach).
        self._draw_connection_dots(painter)
        # Resize handle at the far corner when selected.
        if style.SHOW_EDIT_MARKS and self.isSelected() and not self._ghost:
            painter.setPen(_pen(style.COLOR_SELECTED, 1.0))
            painter.setBrush(QBrush(QColor(style.COLOR_SELECTED)))
            painter.drawRect(
                ep.x() - _HANDLE_HALF, ep.y() - _HANDLE_HALF,
                _HANDLE_HALF * 2, _HANDLE_HALF * 2,
            )


class CircleItem(RectItem):
    """Circle/ellipse drawing element — a :class:`RectItem` that draws an ellipse
    inscribed in the (width, height) bounding box (a circle when square).

    Everything else — centred text, inline editing, fill/border, resize handle,
    boundingRect — is inherited from :class:`RectItem`.  Only the painted outline
    and the selection hit region differ.  Wire connections are restricted to the
    four cardinal points (N/S/E/W) by the model (`circle_connection_points`),
    not by this item.
    """

    def _draw_shape(self, painter: QPainter, color: str, rect: QRectF) -> None:
        self._set_shape_style(painter, color)
        painter.drawEllipse(rect)

    def shape(self) -> QPainterPath:
        """Ellipse interior + resize handle as the hit region."""
        ep = self._endpoint_px()
        x0 = min(0.0, ep.x())
        y0 = min(0.0, ep.y())
        x1 = max(0.0, ep.x())
        y1 = max(0.0, ep.y())
        path = QPainterPath()
        path.addEllipse(QRectF(x0, y0, x1 - x0, y1 - y0))
        handle = QPainterPath()
        handle.addRect(
            ep.x() - _HANDLE_HALF - 2, ep.y() - _HANDLE_HALF - 2,
            (_HANDLE_HALF + 2) * 2, (_HANDLE_HALF + 2) * 2,
        )
        return path.united(handle)

    def _connection_dots_local(self) -> list[QPointF]:
        """Only the four cardinal points (N/S/E/W) — the circle's connections."""
        ep = self._endpoint_px()
        x0, y0 = min(0.0, ep.x()), min(0.0, ep.y())
        x1, y1 = max(0.0, ep.x()), max(0.0, ep.y())
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        return [
            QPointF(cx, y0),   # N
            QPointF(cx, y1),   # S
            QPointF(x1, cy),   # E
            QPointF(x0, cy),   # W
        ]


# ---------------------------------------------------------------------------
# Bipole element
# ---------------------------------------------------------------------------


_BIPOLE_HALF_H = 0.25  # half-height of bipole body in GU (matches standard bipole height)


def _extract_bipole_label(options: str) -> str:
    """Extract the t= value from a bipole options string."""
    m = re.search(r'\bt\s*=\s*([^,]+)', options)
    return m.group(1).strip() if m else ""


class BipoleItem(_DrawingAnnotationBase, _ResizableTwoTerminalItem):
    """Generic labelled bipole: a resizable rectangle with centered label text.

    The body spans from the origin pin (left midpoint) to the terminal pin
    (right midpoint) with a fixed half-height of ``_BIPOLE_HALF_H`` GU above
    and below the connecting line.  The ``t=`` option value is drawn centred
    inside the rectangle.
    """

    def _sync_options_item(self) -> None:
        # Label text is drawn inline; hide the floating options child unless editing.
        if not self._options_item.is_editing:
            self._options_item.setVisible(False)
        if not self._ghost:
            self._request_vector(_extract_bipole_label(self._component.options))

    def begin_options_edit(self) -> None:
        """Activate inline editing of the t= label text centred inside the box."""
        if self._options_item.is_editing:
            return
        from app.components.model import BipoleComponent as _BipoleComponent
        comp = self._component
        assert isinstance(comp, _BipoleComponent)
        font = _fonted_qfont(comp)
        self._options_item.setFont(font)
        self._options_item.setTransform(QTransform())
        label = _extract_bipole_label(comp.options)
        self._options_item.setPlainText(label)
        ep = self._endpoint_px()
        h = _BIPOLE_HALF_H * GRID_PX
        x0 = min(0.0, ep.x())
        x1 = max(0.0, ep.x())
        cx = (x0 + x1) / 2
        er = self._options_item.boundingRect()
        self._options_item.setPos(cx - er.width() / 2, -er.height() / 2)
        self._options_item.setVisible(True)
        self._options_item.begin_edit()

    def _on_options_commit(self, text: str) -> None:
        """Wrap the edited label text back into the full options string."""
        scene = self.scene()
        if scene is None or not hasattr(scene, "edit_component_options"):
            return
        old_opts = self._component.options
        # Replace (or insert) the t= slot; preserve all other slots.
        stripped = re.sub(r'\bt\s*=\s*[^,]+(,\s*)?', '', old_opts).strip(', ')
        new_opts = (f"t={text}" + (f", {stripped}" if stripped else "")) if text else stripped
        scene.edit_component_options(self._component.id, new_opts)

    def boundingRect(self) -> QRectF:
        ep = self._endpoint_px()
        h = _BIPOLE_HALF_H * GRID_PX
        m = _HANDLE_HALF + LINE_W_THICK
        x0 = min(0.0, ep.x()) - m
        x1 = max(0.0, ep.x()) + m
        return QRectF(x0, -h - m, x1 - x0, 2 * h + 2 * m)

    def shape(self) -> QPainterPath:
        ep = self._endpoint_px()
        h = _BIPOLE_HALF_H * GRID_PX
        x0 = min(0.0, ep.x())
        x1 = max(0.0, ep.x())
        rect = QRectF(x0, -h, x1 - x0, 2 * h)
        path = QPainterPath()
        path.addRect(rect)
        handle = QPainterPath()
        handle.addRect(
            ep.x() - _HANDLE_HALF - 2, ep.y() - _HANDLE_HALF - 2,
            (_HANDLE_HALF + 2) * 2, (_HANDLE_HALF + 2) * 2,
        )
        return path.united(handle)

    def _draw_body(self, painter: QPainter, color: str, ep: QPointF) -> None:
        from app.components.model import BipoleComponent as _BipoleComponent
        h = _BIPOLE_HALF_H * GRID_PX
        x0 = min(0.0, ep.x())
        x1 = max(0.0, ep.x())
        rect = QRectF(x0, -h, x1 - x0, 2 * h)
        comp = self._component
        assert isinstance(comp, _BipoleComponent)
        bw_px = comp.line_width * GRID_PX / _PT_PER_GU
        painter.setPen(_pen(_outline_color(comp, color), bw_px, _resolve_pen_style(comp.line_style)))
        self._set_fill_brush(painter)
        painter.drawRect(rect)
        label = _extract_bipole_label(self._component.options)
        if label and not self._ghost and not self._options_item.is_editing:
            if self._vec_path is not None:
                scale = self._vec_scale()
                pr = self._vec_path.boundingRect()
                painter.save()
                painter.translate(rect.center().x(), rect.center().y())
                painter.scale(scale, scale)
                painter.translate(-pr.center().x(), -pr.center().y())
                painter.fillPath(self._vec_path, QBrush(self._custom_label_color(color)))
                painter.restore()
            else:
                from app.components.model import BipoleComponent as _BipoleComponent
                comp = self._component
                assert isinstance(comp, _BipoleComponent)
                painter.setFont(_fonted_qfont(comp))
                painter.setPen(QPen(self._custom_label_color(color)))
                painter.drawText(rect, Qt.AlignCenter, label)

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ANN001
        painter.setRenderHint(QPainter.Antialiasing, True)
        color = self._body_color()
        ep = self._endpoint_px()
        self._draw_body(painter, color, ep)
        if style.SHOW_EDIT_MARKS and not self._ghost:
            painter.setPen(self._pin_pen())
            painter.setBrush(self._pin_brush())
            for pt in (QPointF(0.0, 0.0), ep):
                painter.drawEllipse(pt, PIN_R, PIN_R)
        if style.SHOW_EDIT_MARKS and self.isSelected() and not self._ghost:
            painter.setPen(_pen(style.COLOR_SELECTED, 1.0))
            painter.setBrush(QBrush(QColor(style.COLOR_SELECTED)))
            handles = [ep]
            if self._origin_draggable():
                handles.append(QPointF(0.0, 0.0))
            for h in handles:
                painter.drawRect(
                    h.x() - _HANDLE_HALF, h.y() - _HANDLE_HALF,
                    _HANDLE_HALF * 2, _HANDLE_HALF * 2,
                )


# ---------------------------------------------------------------------------
# ITEM_CLASSES mapping — registered into the component registry
# ---------------------------------------------------------------------------

# Only kinds whose item overrides base behaviour are listed; every other
# registry kind (passives, diodes, sources, amplifiers, BJTs, grounds, rails)
# resolves to the base ``ComponentItem`` via ``ITEM_CLASSES.get(kind, ComponentItem)``
# at the lookup sites (scene.py, palette.py).  Adding a plain CircuiTikZ symbol
# therefore needs no entry here — just a ``definitions.json`` record.
class _ResizableNodeItem(ComponentItem):
    """A multi-terminal node resizable by an independent-axis **2D scale** (§6.4).

    Covers every scalable symbol — logic gates, the digital blocks (flip-flops,
    ALU, adder) and the muxdemux. The per-instance ``span_override = (wf, hf)``
    factors scale the symbol geometry and every pin offset (independently in x/y)
    about the origin; the pen weight and the pin-dot radius stay constant (so a
    stretch never ovalises the *dots* or distorts strokes — a gate's inversion
    *bubble* does follow the x/y stretch, as expected for independent scaling). A
    square handle at the body corner farthest from the origin drives the drag (the
    scene routes it like an endpoint resize). Membership = ``library.is_scalable``.
    """

    def _resize_factors(self) -> tuple[float, float]:
        from app.schematic.model import node_resize_factors
        return node_resize_factors(self._component) or (1.0, 1.0)

    #: The corner grabbed in the current drag (unscaled GU coords), set by
    #: ``resize_handle_at`` and read by ``resize_from_local`` so the grabbed corner
    #: tracks the cursor. ``None`` → fall back to the farthest corner.
    _active_corner: tuple[float, float] | None = None

    def _corners_gu(self) -> list[tuple[float, float]]:
        """The four unscaled body corners (the drag handles)."""
        x0, y0, x1, y1 = self._instance_bbox()
        return [(x0, y0), (x1, y0), (x0, y1), (x1, y1)]

    def _corner_gu(self) -> tuple[float, float]:
        """The unscaled body corner farthest from the origin — the default resize
        reference when no specific corner is grabbed (e.g. tests). For a centre-placed
        block a true corner; for a gate (origin at the output pin) the input-side
        extreme."""
        x0, y0, x1, y1 = self._instance_bbox()
        return (x0 if abs(x0) >= abs(x1) else x1,
                y0 if abs(y0) >= abs(y1) else y1)

    def boundingRect(self) -> QRectF:
        wf, hf = self._resize_factors()
        x0, y0, x1, y1 = self._instance_bbox()
        xs = sorted((x0 * wf, x1 * wf))
        ys = sorted((y0 * hf, y1 * hf))
        m = LINE_W_THICK + _HANDLE_HALF + 2
        return QRectF(xs[0] * GRID_PX - m, ys[0] * GRID_PX - m,
                      (xs[1] - xs[0]) * GRID_PX + 2 * m,
                      (ys[1] - ys[0]) * GRID_PX + 2 * m)

    def _handle_positions(self) -> list[QPointF]:
        """The four drag handles, at the scaled body corners (item-local px)."""
        wf, hf = self._resize_factors()
        return [QPointF(cx * wf * GRID_PX, cy * hf * GRID_PX)
                for cx, cy in self._corners_gu()]

    def _opposite_corner(self, corner: tuple[float, float]) -> tuple[float, float]:
        """The body corner diagonally opposite *corner* (the fixed resize anchor)."""
        x0, y0, x1, y1 = self._instance_bbox()
        gx, gy = corner
        return (x0 if gx == x1 else x1, y0 if gy == y1 else y1)

    def resize_handle_at(self, local_pt: QPointF) -> bool:
        """Hit-test the four corner handles; records the grabbed corner and the
        drag-start state so the resize holds the *opposite* corner fixed."""
        for (cx, cy), hp in zip(self._corners_gu(), self._handle_positions()):
            if (abs(local_pt.x() - hp.x()) <= _HANDLE_HALF + 2 and
                    abs(local_pt.y() - hp.y()) <= _HANDLE_HALF + 2):
                self._active_corner = (cx, cy)
                self._resize_start_factors = self._resize_factors()
                self._resize_start_pos = self._component.position
                return True
        return False

    # --- resize protocol (driven by the scene drag controller) -----------
    def resize_value(self):
        # (factors, position) — position too, since an anchored resize shifts the
        # origin to keep the opposite corner fixed.
        return (self._component.span_override, self._component.position)

    def resize_from_local(self, ldx: float, ldy: float):
        """New ``((wf, hf), position)`` from the local-frame cursor offset (GU,
        relative to the *original* origin). The grabbed corner tracks the cursor while
        the diagonally-opposite corner stays fixed (so the rate is the same from any
        corner). Factors get the continuous pin-grid magnet (per axis); the position
        shifts to hold the anchor, and is grid-snapped at commit (by the command)."""
        from app.schematic.model import snap_resize_factor
        from app.canvas.geometry import anchored_resize_factors, local_span_to_world
        grabbed = self._active_corner or self._corner_gu()
        opp = self._opposite_corner(grabbed)
        f0 = getattr(self, "_resize_start_factors", None) or self._resize_factors()
        p0 = getattr(self, "_resize_start_pos", None) or self._component.position
        wf, hf = anchored_resize_factors((ldx, ldy), grabbed, opp, f0)
        pins = self._resolved_pins()
        wf = snap_resize_factor(wf, [p.offset[0] for p in pins])
        hf = snap_resize_factor(hf, [p.offset[1] for p in pins])
        # Shift the origin so the anchor (opposite corner) holds with these factors.
        dloc = ((f0[0] - wf) * opp[0], (f0[1] - hf) * opp[1])
        wdx, wdy = local_span_to_world(dloc, self._component.rotation,
                                       self._component.mirror)
        return ((wf, hf), (p0[0] + wdx, p0[1] + wdy))

    def apply_resize_preview(self, value) -> None:
        import dataclasses
        factors, pos = value
        self._component = dataclasses.replace(self._component, span_override=factors,
                                              position=pos)
        # Move the item too, not just the model: the anchored resize shifts the
        # origin to hold the opposite corner, so the preview must translate the item
        # there (else the anchor only snaps into place on the commit rebuild — a jump).
        self.setPos(pos[0] * GRID_PX, pos[1] * GRID_PX)
        self.prepareGeometryChange()
        self.update()

    def resize_command(self, new_value, old_value):
        from app.canvas.commands import ResizeNodeCommand
        (new_f, new_p), (old_f, old_p) = new_value, old_value
        return ResizeNodeCommand(self._component.id, new_f, old_f,
                                 new_position=new_p, old_position=old_p)

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ANN001
        painter.setRenderHint(QPainter.Antialiasing, True)
        color = self._body_color()
        lw_scale = self._component.line_width / 0.4
        wf, hf = self._resize_factors()
        t = QTransform()
        t.scale(wf, hf)
        # Symbol body — scale the path *coordinates* (not the painter) so the pen
        # weight stays uniform under an anisotropic resize.
        plain = symbol_paths(self._geometry_kind())
        syms = self._paths_with_gate_inputs(plain)
        upright: dict[int, QPainterPath] = {}
        # Text (flip-flop letters, chip pin numbers) reads like the rendered output.
        idx = [i for i, sp in enumerate(syms) if sp.glyph]
        fixed = readable_glyphs(self._component.kind, [t.map(syms[i].path) for i in idx],
                                self.transform(), self._component.rotation,
                                rotated_numbers=_library.rotated_chip_numbers(self._component)
                                ) if idx else None
        if fixed is not None:
            upright = dict(zip(idx, fixed))
        _ls, _lc, _fc = symbol_style(self._component)
        _fill_idx = body_fill_index(self._geometry_kind()) if _fc else None
        fill_path = plain[_fill_idx] if _fill_idx is not None else None
        _ink = _resolve_tikz_color(_lc).name() if (_lc and color == style.COLOR_NORMAL) else color
        for _i, sym in enumerate(syms):
            pen_w = _stroke_px(sym.stroke_width, lw_scale)
            painter.setPen(_styled_symbol_pen(
                effective_color(sym.stroke_color, color), pen_w, _ls, _lc, color,
                dash_for_pen(sym.dash, PX_PER_PT, pen_w) if sym.dash else None))
            if _fc and sym is fill_path:
                painter.setBrush(QBrush(_resolve_tikz_color(_fc)))
            elif sym.filled and self._component.kind in controls.POLES:
                settings = self._component.document_style or {}
                pole = "open" if self._component.kind.startswith("o") else "full"
                fill = _resolve_tikz_color(settings["open poles fill"]) if pole == "open" and "open poles fill" in settings else QColor(style.COLOR_BACKGROUND if pole == "open" else _ink)
                fill.setAlphaF(max(0, min(1, controls.numeric(settings, f"poles/{pole} fill opacity", 1))))
                painter.setBrush(QBrush(fill))
            elif sym.filled:
                fill = (style.COLOR_BACKGROUND if sym.fill_bg
                        else effective_color(sym.fill_color, _ink))
                painter.setBrush(QBrush(QColor(fill)))
            else:
                painter.setBrush(Qt.NoBrush)
            path = upright[_i] if _i in upright else t.map(sym.path)
            if sym.clip is not None:
                painter.save()
                painter.setClipPath(t.map(sym.clip))
                painter.drawPath(path)
                painter.restore()
            else:
                painter.drawPath(path)
        # Pin markers at the scaled offsets, constant radius.
        if (style.SHOW_EDIT_MARKS and not self._ghost
                and not _is_terminal_marker(self._component.kind)):
            painter.setPen(self._pin_pen())
            painter.setBrush(self._pin_brush())
            for pdef in self._resolved_pins():
                dx, dy = pdef.offset
                painter.drawEllipse(QPointF(dx * GRID_PX * wf, dy * GRID_PX * hf),
                                    PIN_R, PIN_R)
        # Resize handles at all four corners (when selected).
        if style.SHOW_EDIT_MARKS and self.isSelected() and not self._ghost:
            painter.setPen(_pen(style.COLOR_SELECTED, 1.0))
            painter.setBrush(QBrush(QColor(style.COLOR_SELECTED)))
            for hp in self._handle_positions():
                painter.drawRect(hp.x() - _HANDLE_HALF, hp.y() - _HANDLE_HALF,
                                 _HANDLE_HALF * 2, _HANDLE_HALF * 2)


class _ResizableGateItem(ComponentItem):
    """A **uniformly** drag-resizable gate — the curated logic gates, which size
    their body via a CircuiTikZ ``height`` key (§6.4). Anisotropic scaling would
    oval their inversion bubble in the export (the height keeps it round), so these
    lock aspect: the corner drag drives one ``Component.scale``, committed via
    ``SetComponentScaleCommand`` (which follows wires). The base :class:`ComponentItem`
    already paints/bounds the body at ``Component.scale``; this adds the handle."""

    _MIN = 0.25   # mirrors library.MIN_GATE_SCALE

    #: The corner grabbed in the current drag (unscaled GU); see ``_ResizableNodeItem``.
    _active_corner: tuple[float, float] | None = None

    def _corners_gu(self) -> list[tuple[float, float]]:
        x0, y0, x1, y1 = self._instance_bbox()
        return [(x0, y0), (x1, y0), (x0, y1), (x1, y1)]

    def _corner_gu(self) -> tuple[float, float]:
        x0, y0, x1, y1 = self._instance_bbox()
        return (x0 if abs(x0) >= abs(x1) else x1,
                y0 if abs(y0) >= abs(y1) else y1)

    def _handle_positions(self) -> list[QPointF]:
        s = self._gate_scale()
        return [QPointF(cx * GRID_PX * s, cy * GRID_PX * s)
                for cx, cy in self._corners_gu()]

    def boundingRect(self) -> QRectF:
        m = _HANDLE_HALF + 2
        return super().boundingRect().adjusted(-m, -m, m, m)

    def _opposite_corner(self, corner: tuple[float, float]) -> tuple[float, float]:
        x0, y0, x1, y1 = self._instance_bbox()
        gx, gy = corner
        return (x0 if gx == x1 else x1, y0 if gy == y1 else y1)

    def resize_handle_at(self, local_pt: QPointF) -> bool:
        for (cx, cy), hp in zip(self._corners_gu(), self._handle_positions()):
            if (abs(local_pt.x() - hp.x()) <= _HANDLE_HALF + 2 and
                    abs(local_pt.y() - hp.y()) <= _HANDLE_HALF + 2):
                self._active_corner = (cx, cy)
                self._resize_start_scale = self._gate_scale()
                self._resize_start_pos = self._component.position
                return True
        return False

    def resize_value(self):
        return (float(getattr(self._component, "scale", 1.0)),
                self._component.position)

    def resize_from_local(self, ldx: float, ldy: float):
        """Uniform ``(scale, position)`` from the local-frame cursor offset (GU): the
        larger axis ratio drives the single scale while the diagonally-opposite corner
        holds fixed (so the rate is the same from any corner). Continuous, with the
        pin-grid magnet; floored at the minimum size; position shifts to hold the
        anchor (grid-snapped at commit)."""
        from app.schematic.model import snap_resize_factor
        from app.canvas.geometry import anchored_resize_factors, local_span_to_world
        grabbed = self._active_corner or self._corner_gu()
        opp = self._opposite_corner(grabbed)
        s0 = getattr(self, "_resize_start_scale", None) or self._gate_scale()
        p0 = getattr(self, "_resize_start_pos", None) or self._component.position
        wf, hf = anchored_resize_factors((ldx, ldy), grabbed, opp, (s0, s0))
        offsets = [c for p in self._resolved_pins() for c in p.offset]
        s = snap_resize_factor(max(wf, hf), offsets, minimum=self._MIN)
        dloc = ((s0 - s) * opp[0], (s0 - s) * opp[1])
        wdx, wdy = local_span_to_world(dloc, self._component.rotation,
                                       self._component.mirror)
        return (s, (p0[0] + wdx, p0[1] + wdy))

    def apply_resize_preview(self, value) -> None:
        import dataclasses
        scale, pos = value
        self._component = dataclasses.replace(self._component, scale=scale,
                                              position=pos)
        # Translate the item to the anchored origin too (see _ResizableNodeItem).
        self.setPos(pos[0] * GRID_PX, pos[1] * GRID_PX)
        self.prepareGeometryChange()
        self.update()

    def resize_command(self, new_value, old_value):
        from app.canvas.commands import SetComponentScaleCommand
        (new_s, new_p), (old_s, old_p) = new_value, old_value
        return SetComponentScaleCommand(self._component.id, new_s, old_s,
                                        new_position=new_p, old_position=old_p)

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ANN001
        super().paint(painter, option, widget)
        if style.SHOW_EDIT_MARKS and self.isSelected() and not self._ghost:
            painter.setPen(_pen(style.COLOR_SELECTED, 1.0))
            painter.setBrush(QBrush(QColor(style.COLOR_SELECTED)))
            for hp in self._handle_positions():
                painter.drawRect(hp.x() - _HANDLE_HALF, hp.y() - _HANDLE_HALF,
                                 _HANDLE_HALF * 2, _HANDLE_HALF * 2)


class _ResizablePathItem(_ResizableTwoTerminalItem):
    """A length-resizable two-terminal **path symbol** (R, C, L, diode, source, …).

    Unlike the line annotations, it paints the real SVG **symbol** (via the
    span-aware ``ComponentItem`` painter — fixed body, extended leads) and adds the
    two endpoint handles. It reuses ``_ResizableTwoTerminalItem``'s endpoint
    helpers (so the drag controller and ``ResizeCommand`` find its handles
    unchanged); the length-only / grid-magnet drag behaviour lives in
    ``DragController`` (it special-cases this item via :meth:`endpoint_snap_is_soft`)."""

    def endpoint_snap_is_soft(self) -> bool:
        """The dragged end uses a grid **magnet** (snaps near a node, free off-grid),
        not a hard 0.25 snap — so the scene passes the raw cursor (§5.7/§6.4)."""
        return True

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ANN001
        ComponentItem.paint(self, painter, option, widget)   # span-aware symbol + pins
        if style.SHOW_EDIT_MARKS and self.isSelected() and not self._ghost:
            painter.setPen(_pen(style.COLOR_SELECTED, 1.0))
            painter.setBrush(QBrush(QColor(style.COLOR_SELECTED)))
            for h in (QPointF(0.0, 0.0), self._endpoint_px()):
                painter.drawRect(h.x() - _HANDLE_HALF, h.y() - _HANDLE_HALF,
                                 _HANDLE_HALF * 2, _HANDLE_HALF * 2)

    def boundingRect(self) -> QRectF:  # noqa: N802
        rect = ComponentItem.boundingRect(self)              # span-aware symbol bbox
        m = _HANDLE_HALF + LINE_W
        for h in (QPointF(0.0, 0.0), self._endpoint_px()):
            rect = rect.united(QRectF(h.x() - m, h.y() - m, 2 * m, 2 * m))
        return rect

    def shape(self) -> QPainterPath:
        # The whole symbol body (not just the axis line) is clickable.
        p = QPainterPath()
        p.addRect(self.boundingRect())
        return p


ITEM_CLASSES: dict[str, type[ComponentItem]] = {
    "nigfete":   _MosfetItem,   # extends boundingRect for the body_diode variant
    "nigfetd":   _MosfetItem,
    "pigfete":   _MosfetItem,
    "pigfetd":   _MosfetItem,
    "nfet":      _MosfetItem,
    "pfet":      _MosfetItem,
    "open":      OpenItem,      # resizable two-terminal annotations
    "short":     ShortItem,
    "text_node": TextNodeItem,  # drawing primitives
    "rect":      RectItem,
    "circle":    CircleItem,
    "arc":       ArcItem,
    "bipole":    BipoleItem,
    "muxdemux":  _ResizableNodeItem,   # 2D (anisotropic) drag-resize (§6.4)
}

# Every scalable multi-terminal symbol gets a corner drag-resize. Resolved against
# the active library, so this covers all the gate/flip-flop/ALU/adder variants
# without listing each: gates sized by a CircuiTikZ height key scale **uniformly**
# (_ResizableGateItem, to keep the inversion bubble round); the rest — manual-library
# gates, digital blocks, the muxdemux — scale **anisotropically** (_ResizableNodeItem).
from app.components import library as _library  # noqa: E402
for _kind in REGISTRY:
    if _kind in ITEM_CLASSES or not _library.is_scalable(_kind):
        continue
    ITEM_CLASSES[_kind] = (_ResizableGateItem if _library.gate_uses_height(_kind)
                           else _ResizableNodeItem)

# Length-resizable two-terminal path symbols (R, C, L, diode, source, …) get the
# endpoint-handle item. ``resizable`` is set on exactly these kinds (a 2-pin path
# symbol); the bespoke annotations/boxes are already mapped above, so skip those.
for _kind, _defn in REGISTRY.items():
    if _kind in ITEM_CLASSES or not _defn.resizable:
        continue
    ITEM_CLASSES[_kind] = _ResizablePathItem

# Push into the registry so other modules can look up item classes without
# importing Qt (they import ITEM_CLASSES from app.components.registry).
from app.components.registry import ITEM_CLASSES as _REG_ITEM_CLASSES  # noqa: E402
_REG_ITEM_CLASSES.update(ITEM_CLASSES)
