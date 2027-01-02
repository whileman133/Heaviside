"""
CircuiTikZ code generator.

generate(schematic) -> str

Pure function: no side effects, no global state. The same Schematic always
produces the same output. Raises ValueError if the schematic violates any
invariant.

Output format (spec §7.1):

    \\begin{circuitikz}
      \\draw
        % wires and components
      ;
    \\end{circuitikz}

Mapping rules (spec §7.2):
  - Two-terminal components  → (x0,y0) to[KIND, LABELS] (x1,y1)
  - Multi-terminal components → (x,y) node[KIND, anchor=A] (NODEID) {LABEL}
  - Single-terminal nodes    → \node[KIND, OPTS] at (x,y) {NODE_TEXT};
  - Wires                    → (x0,y0) -- (x1,y1) -- ...

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Y-AXIS CONVENTION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

The canvas uses Qt's Y-down convention (Y increases downward). CircuiTikZ uses
the standard mathematical Y-up convention. The preview pipeline (build_tex in
app/preview/latex.py) negates all Y coordinates in the generated source before
passing to pdflatex, so the rendered output matches the canvas orientation.

Consequence for rotation: a 90° CW rotation in Qt Y-down space maps vector
(dx,dy) → (-dy, dx). This is the convention used by both component_pin_positions
in the model and _rotate() in this file. They must stay in sync.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
MULTI-TERMINAL COMPONENT PLACEMENT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

CircuiTikZ multi-terminal nodes (op amp, MOSFETs, BJTs) have internal pin
anchors that do not land on the 0.25-GU grid.  Alignment is **scale-only** (§4):
every node is centre-placed and a per-axis ``xscale=…, yscale=…`` lands its
anchors on the grid (pins that can't reach it stay off-grid, reached by the
magnet).  Connecting wires reference each pin's named anchor ``(node.anchor)``.
There are no ``anchor=`` placements and no lead bridges.

These placement/alignment tables (``_MULTI_TERMINAL_KINDS``,
``_MULTI_TERMINAL_EXTRA_OPTS``, ``_PIN_TO_CTIKZ_ANCHOR``)
are **derived** from ``components/definitions.json`` via
``app.components.library.build_codegen_tables`` — they are not hand-maintained.
The canvas (``app/canvas/svgsym.py``) draws the same scaled symbol (baked into the
geometry by ``components/generate_library.py``), so the canvas and the LaTeX agree.
See ``spec/component-pipeline.md``.

Named anchor references
-----------------------
Wire endpoints and two-terminal component terminals that coincide with a
multi-terminal pin are rendered as named anchor references (e.g.
(node_abc.gate)) instead of bare coordinates. This produces cleaner, more
readable LaTeX and makes the connection explicit. The lookup is built in
generate() as pin_coord_to_ref and threaded through _wire_line and
_two_terminal_line.

A **path bipole's extra terminals** (a thyristor ``gate``, a potentiometer
``wiper``, an inductor ``midtap``, the centre-tapped source/transformer windings —
pins[2:], whose pin name IS the CircuiTikZ anchor) are referenced the same way: when
a wire lands on one, the device is given a ``name=node_…`` and the wire emits
``(node_….<anchor>)``. Its two **axial** terminals stay literal ``to[…]``
coordinates — CircuiTikZ's ``.left``/``.right`` are the body edges, not the wire
ends, so there is no clean named anchor for them (and the coordinate is already
explicit in the path). The ``name=`` is added only when a wire actually references
an extra terminal (``named_path_devices``), so unconnected taps add no noise.
"""

from __future__ import annotations

import math
import re
from typing import NamedTuple

from app.components import library as _library
from app.components import controls, resistors
from app.components.model import (
    LABEL_DIRECTIONS,
    RECT_TEXT_PADDING_PT,
    facing_label_anchor,
    label_anchor_for,
    label_gap_offset,
    POSITIONABLE_LABEL_KINDS,
    ArcComponent,
    BipoleComponent,
    CircleComponent,
    DrawingComponent,
    RectComponent,
    TextNodeComponent,
    seven_segment_display,
)
from app.components.registry import REGISTRY
from app.components.shapes import symbol_style
from app.components.style import (
    balance_braces,
    center_stacked_labels,
    color_label,
    color_path_labels,
    compose_style_options,
    protect_label_values,
    rectangle_lines,
    replace_options,
    option_values,
    split_top_level,
)
from app.schematic.model import (
    Component,
    Schematic,
    Wire,
    WireHop,
    _point_strictly_on_segment,
    component_pin_positions,
    junction_points,
    open_endpoints,
    rotate_vector as _rotate_vector,
    unconnected_pins,
    simplify_points,
    wire_crossings,
    wire_point_at_fraction,
)
from app.schematic.validate import validate

import copy as _copy


def _translate_to_origin(schematic: Schematic) -> Schematic:
    """Return a copy of *schematic* shifted so its drawn extent starts near (0,0).

    The canvas places schematics in the middle of a large scene, so stored
    coordinates are typically offset by tens of grid units from the origin. That
    is invisible in the rendered figure (CircuiTikZ output is cropped to its
    bounding box), but it makes the generated source needlessly hard to read and
    hand-edit. This translates every *absolute* coordinate — component
    ``position`` and wire ``points`` — by a whole-GU amount so the schematic's
    minimum corner sits at the origin, while leaving *relative* values
    (``span_override``, ``label_offset``, pin offsets) untouched.

    The shift is computed from component pin positions and wire vertices so a
    component whose body extends left/down of its origin is not pushed negative.
    It is an integer number of GU, so grid alignment is preserved exactly. An
    empty schematic (no coordinates) is returned unchanged.
    """
    xs: list[float] = []
    ys: list[float] = []
    for comp in schematic.components:
        for px, py in component_pin_positions(comp):
            xs.append(px)
            ys.append(py)
        # Components with no named pins (rect/circle/text) still occupy their
        # origin; include it so they anchor the bounding box too.
        xs.append(comp.position[0])
        ys.append(comp.position[1])
    for wire in schematic.wires:
        for px, py in wire.points:
            xs.append(px)
            ys.append(py)

    if not xs:
        return schematic

    # Shift by a whole number of GU so the result stays grid-aligned. floor()
    # guarantees the minimum corner lands at or just above 0 without introducing
    # a fractional offset.
    dx = math.floor(min(xs))
    dy = math.floor(min(ys))
    if dx == 0 and dy == 0:
        return schematic

    shifted = _copy.deepcopy(schematic)
    for comp in shifted.components:
        comp.position = (comp.position[0] - dx, comp.position[1] - dy)
    for wire in shifted.wires:
        wire.points = [(x - dx, y - dy) for (x, y) in wire.points]
    return shifted

# ---------------------------------------------------------------------------
# Component classification
#
# These tables are derived from the component data file (components/definitions.json
# via app/components/library.py), not hand-maintained.  The library carries every
# CircuiTikZ symbol's emission mode, pin→anchor mapping, and alignment (scale /
# lead stubs); the two-terminal annotations open/short are bespoke (no symbol in
# the file) so they are merged in here.  See spec/component-pipeline.md.
# ---------------------------------------------------------------------------

_CODEGEN_TABLES = _library.build_codegen_tables()

# Two-terminal components use to[] path syntax.  open/short are bespoke.
_TWO_TERMINAL_KINDS: frozenset[str] = frozenset(
    _CODEGEN_TABLES["two_terminal_kinds"] | {"open", "short"}
)

# Diode-family bipoles.  CircuiTikZ's default diode body is visually large
# relative to the other bipoles, so it is scaled down by DIODE_SYMBOL_SCALE via
# a picture-scoped ``\ctikzset{diodes/scale=…}``.  The canvas SVG assets are
# exported at the same scale (see components/generate_library.py) so the canvas
# and the rendered output stay in sync (§5.3 / §7.2).
_DIODE_KINDS: frozenset[str] = frozenset(_CODEGEN_TABLES["diode_kinds"])

#: Body-scale factor applied to every diode in both the output and the canvas.
#: Single-sourced in app/components/library.py (re-exported here under the
#: historical public name); the renderer (app/components/generate.py)
#: reads the same constant, so the two cannot drift.
DIODE_SYMBOL_SCALE: float = _library.DIODE_SYMBOL_SCALE

# Multi-terminal components use node[] syntax.
_MULTI_TERMINAL_KINDS: frozenset[str] = frozenset(_CODEGEN_TABLES["multi_terminal_kinds"])

# Single-terminal node components: emitted as \node[kind] at (x,y) {};
_NODE_KINDS: frozenset[str] = frozenset(_CODEGEN_TABLES["node_kinds"])

# Node-style kinds emit ``(x,y) node[<options>] {<node_text>}`` — single- and
# multi-terminal nodes alike. These (and only these) carry a meaningful
# ``node_text`` ({…} slot) and a ``node[…]`` options bracket; path-style ``to[…]``
# components and drawing annotations ignore ``node_text``.
_NODE_STYLE_KINDS: frozenset[str] = _MULTI_TERMINAL_KINDS | _NODE_KINDS


def is_node_style(kind: str) -> bool:
    """True when *kind* is emitted as ``node[…] {…}`` (single- or multi-terminal
    node) — i.e. it supports a ``node_text`` ({…} slot) and a node-options bracket.
    False for path-style ``to[…]`` components and drawing annotations."""
    return kind in _NODE_STYLE_KINDS or bool(kind in REGISTRY and REGISTRY[kind].mode == "node")


def is_single_terminal_node(kind: str) -> bool:
    """True when *kind* is a **single-terminal** node (ground, supply, terminal dot,
    inversion bubble — emitted as a standalone ``\\node[kind, <side>] at (x,y) {…};``).
    These are the kinds for which the placement ``node_side`` (left/right/above/below)
    is meaningful. False for multi-terminal nodes, path-style and drawing kinds."""
    return kind in _NODE_KINDS


# ── Custom-component delegation ────────────────────────────────────────────
# A custom component (app.components.custom) is derived from a base built-in: it
# emits as ``\node[<base>, <extra>]`` / ``to[<base>, <extra>]`` with its scoped
# ``\ctikzset``, and carries its own named anchors. The import-time
# classification frozensets and pin→anchor map need not be rebuilt — codegen simply
# classifies a custom instance by its base kind. (The frozensets are built once at
# import; custom kinds are document-scoped and registered later, see registry.py.)


def _eff_kind(comp: Component) -> str:
    """The kind used to classify *comp* for codegen — its base kind if it is a
    custom component, else its own kind."""
    d = REGISTRY.get(comp.kind)
    base = getattr(d, "base_kind", None) if d is not None else None
    return base or comp.kind


def _custom_extra_options(comp: Component) -> str:
    """The extra CircuiTikZ options a custom component appends after its base
    keyword (appearance-only), or ``""`` for a built-in."""
    if comp.native:
        return comp.native.extra_options
    d = REGISTRY.get(comp.kind)
    if d is not None and getattr(d, "base_kind", None):
        return d.extra_options
    return ""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

#: ``hv unflip x`` / ``hv unflip y``: node/path options that wrap everything *that
#: one* shape prints with ``\pgftext`` in an un-flip, so a mirrored part's own text
#: (flip-flop letters, chip pin numbers, "DSP", φ, …) reads normally (issue #49).
#: The redefinition of PGF's ``\pgf@text`` happens inside the option's code, so it
#: is local to that node's group; ``\csname`` avoids needing ``\makeatletter`` in
#: the user's document. ``y`` raises the ``\ctikzflipy``-ed box by its
#: ``\depth − \height``: that reflects the text about its box centre rather than its
#: baseline, which keeps every label on its original baseline.
TEXT_UNFLIP_DEF = (
    r"  \tikzset{hv unflip/.code={\expandafter\let\csname hvPgfText\expandafter"
    r"\endcsname\csname pgf@text\endcsname\expandafter\def\csname pgf@text\endcsname"
    r"[##1]##2{\csname hvPgfText\endcsname[##1]{#1{##2}}}},"
    r" hv unflip x/.style={hv unflip=\ctikzflipx},"
    r" hv unflip y/.style={hv unflip=\hvFlipY}}"
    "\n"
    r"  \providecommand\hvFlipY[1]{\raisebox{\dimexpr\depth-\height\relax}{\ctikzflipy{#1}}}"
)

#: Makes the picture's bounding box include inline node text. PGF draws a node's text
#: box with ``\pgfqboxsynced`` and leaves the bounding box to the shape's outline, so
#: CircuiTikZ text that reaches past its symbol was cropped. This adds the box's
#: corners first (``discard``: nothing is drawn). It is local to the picture and
#: avoids ``#1``, which would break source pasted into a beamer frame. ``\pgftext``
#: shares ``\pgfqboxsynced``, so the test on PGF's node-part loop variable limits this
#: to node text. ``\ifdefined`` prevents endless recursion if figures are nested.
TEXT_BOUNDS_DEF = r"""  % Keep text inside symbols within the figure's bounding box.
  \ifdefined\hvQBox\else\let\hvQBox\pgfqboxsynced\fi
  \def\pgfqboxsynced{\ifcsname pgf@shape@com\endcsname
    \pgfpathrectangle{\pgfpoint{0pt}{-\dp\pgfnodeparttextbox}}%
      {\pgfpoint{\wd\pgfnodeparttextbox}{\ht\pgfnodeparttextbox+\dp\pgfnodeparttextbox}}%
    \pgfusepath{discard}\fi\hvQBox}"""


def generate(
    schematic: Schematic,
    y_flip: bool = False,
    mark_unconnected_pins: bool = False,
    mark_line_hops: bool = False,
) -> str:
    """
    Return a CircuiTikZ environment string for *schematic*.

    Parameters
    ----------
    y_flip:
        When True, all Y coordinates are negated at emission time so the
        output is in CircuiTikZ's Y-up convention (matching the rendered PDF
        orientation).  Use this when generating source for pdflatex.

        When False (default), coordinates are emitted in the canvas Y-down
        convention.  Use this for the source panel display and file export.
    mark_unconnected_pins:
        When True, an open circle (``\\node[ocirc]``) is emitted at every
        component pin that nothing connects to (see ``unconnected_pins``).  This
        is a display preference; it defaults to False so output is unchanged
        unless explicitly requested.
    mark_line_hops:
        When True, a small semicircular bump is drawn on the higher-``z_order``
        wire wherever two wires cross without connecting (see ``wire_crossings``).
        A display preference; defaults to False so output is unchanged unless
        requested (the app passes the user's preference, which defaults on).

    Raises ValueError if the schematic violates any invariant.
    """
    errors = validate(schematic)
    if errors:
        raise ValueError(f"Invalid schematic: {errors[0]}")

    # Shift the schematic so its source coordinates start near the origin rather
    # than wherever it happened to sit on the canvas (the figure is unchanged —
    # CircuiTikZ crops to the bounding box — but the source is far more readable).
    schematic = _translate_to_origin(schematic)

    # When y_flip=True, negate Y at the point of emission so the output is in
    # CircuiTikZ's Y-up convention.  A simple wrapper handles this uniformly.
    def _y(y: float) -> float:
        return -y if y_flip else y

    def _rot(r: int) -> int:
        return -r if y_flip else r

    lines: list[str] = []
    from app.components.blocks import declaration

    declared = set()
    for comp in schematic.components:
        definition = REGISTRY.get(comp.kind)
        if definition and definition.mode in ("node", "path") and definition.tikz_keyword not in declared:
            declared.add(definition.tikz_keyword)
            lines.append(declaration(definition.mode, definition.tikz_keyword, definition.definition))
    lines.append(r"\begin{circuitikz}")

    _style = getattr(schematic, "symbol_style", {}) or {}
    preset = _style.get("preset")
    if preset in controls.PRESETS:
        lines.append(rf"  \ctikzsetstyle{{{preset}}}")

    # Shrink the (visually large) default diode body, scoped to this picture so it
    # never leaks into the user's other figures. The factor is the document's
    # ``diode_scale`` (§5; the inspector control, new-document default 0.6); the canvas draws diode
    # bodies at the same scale so the two stay in sync. Emitted only when a diode is
    # present.
    diode_scale = float(getattr(schematic, "diode_scale", DIODE_SYMBOL_SCALE))
    if any(c.kind in _DIODE_KINDS for c in schematic.components) and "diodes/scale" not in controls.effective_style(_style):
        lines.append(rf"  \ctikzset{{diodes/scale={diode_scale:g}}}")

    # Document symbol style (§5.4): switch a whole family at once (cute/european inductors). Emitted as a picture-scoped `\ctikzset` per axis, but
    # only when a component of that family is actually placed and the chosen style is
    # non-default — so a curated document (whose kinds carry no style axis) is never
    # restyled and an unused family is never emitted.
    for key in controls.document_keys():
        if key in _style:
            lines.append(rf"  \ctikzset{{{key}={_style[key]}}}")
    _placed_axes = {_library.style_axis(c.kind) for c in schematic.components}
    for _axis, _opts_by_value in _library.STYLE_AXES.items():
        if _axis not in _placed_axes:
            continue
        _opts = _opts_by_value.get(_library.style_value(_axis, _style), [])
        if _opts:
            lines.append(rf"  \ctikzset{{{', '.join(_opts)}}}")

    # Document voltage/current label conventions (§4 / §7.2). Applied **per
    # annotated component** as a local `voltage=european` / `current=european`
    # option (see _annotation_style_opts), NOT as a global `\ctikzset`: the global
    # form also restyles some component *symbols*, but Heaviside provides separate
    # american/european symbols as distinct components, so the convention must only
    # affect the v=/i= annotation arrows.
    voltage_european = getattr(schematic, "voltage_style", "american") == "european"
    current_european = getattr(schematic, "current_style", "american") == "european"

    # Line-hops (decoration where wires cross without connecting, §6.4).
    # PROTOTYPE (Option B): each crossing becomes a CircuiTikZ `jump crossing`
    # node placed at the crossing point, and **both** wires are broken to connect
    # to its anchors — the node draws the hop arc on the hopper and the gap on the
    # crossed wire. We build, per crossing: one node record, and a "break" on each
    # of the two wires recording which node + role (hopper/crossed) so the wire
    # emitter can route its arms to the right anchors.
    crossing_nodes = []
    breaks_by_wire: dict[str, list[_Break]] = {}
    for k, hop in enumerate(wire_crossings(schematic, default_on=mark_line_hops)):
        node_id = f"xing{k}"
        rotation = {"h": 0, "v": 90, "d": _rot(45), "u": _rot(-45)}[hop.orientation]
        if not hop.oblique:
            crossing_nodes.append((node_id, hop, rotation))
        breaks_by_wire.setdefault(hop.wire_id, []).append(
            _Break(hop, node_id, "hopper", rotation)
        )
        if hop.crossed_wire_id is not None:
            breaks_by_wire.setdefault(hop.crossed_wire_id, []).append(
                _Break(hop, node_id, "crossed", rotation)
            )

    # Coordinate → node-terminal reference for multi-terminal component pins,
    # e.g. (78.5, 79.5) → "(node_abc123.+)", plus all pin refs per coordinate.
    # Built up front (before the z-layer blocks) so background/foreground wires
    # can use named anchors too. Keys use pre-flip (canvas) coordinates.
    pin_coord_to_ref: dict[tuple[float, float], str] = {}
    all_pin_refs: dict[tuple[float, float], list[str]] = {}
    # Coordinates that can *consume* a named reference: default/foreground-layer wire
    # endpoints (background wires emit absolute coords, see _wire_layer_line) and the
    # standalone single-terminal nodes (terminal markers like circ/ocirc, grounds,
    # rails) emitted as ``\node … at`` after the shared ``\draw`` (z_order == 0; layered
    # ones carry no ref). Used to decide whether to **name** a path bipole so its extra
    # terminal's anchor can be referenced — we add the ``name=`` (and emit the named
    # ref) only when something actually lands on that terminal, so unused devices stay
    # name-free. A marker/wire on a *multi-terminal* node anchor needs no trigger here:
    # those anchors are always in ``pin_coord_to_ref``.
    _ref_endpoints: set[tuple[float, float]] = set()
    for _w in schematic.wires:
        if _w.z_order >= 0 and len(_w.points) >= 2:
            for _p in (_w.points[0], _w.points[-1]):
                _ref_endpoints.add((round(_p[0], 6), round(_p[1], 6)))
    for _c in schematic.components:
        if _in_main_layer(_c) and _c.kind in _NODE_KINDS:
            _pp = component_pin_positions(_c)
            if _pp:
                _ref_endpoints.add((round(_pp[0][0], 6), round(_pp[0][1], 6)))
    named_path_devices: set[str] = set()
    for comp in schematic.components:
        # Only default-layer (z_order == 0) components define named anchors. A
        # re-layered component is emitted in its own \draw before/after the main
        # block, so a named reference to it from a wire in another layer could be a
        # forward reference (compile error). Wires connecting to a layered
        # component fall back to absolute pin coordinates instead, which connect
        # exactly (see the module docstring), so nothing is lost geometrically.
        if not _in_main_layer(comp):
            continue
        node_id = option_values(comp.options).get("name", f"node_{comp.id[:8]}")
        pin_positions = component_pin_positions(comp)
        uses_instance_pins = _library.is_parametric(comp.kind) or _library.accessory_record(comp)
        definition = REGISTRY.get(comp.kind)
        if comp.native:
            anchor_map = _library._pin_anchor_map(comp)
        elif _library.convention_kind(comp.kind, _style) != comp.kind:
            anchor_map = _library._pin_anchor_map(comp)
        elif definition and definition.resizable:
            anchor_map = _library._pin_anchor_map(comp)
        elif definition and definition.pin_anchors:
            anchor_map = definition.pin_anchors
        elif uses_instance_pins:
            anchor_map = _library._pin_anchor_map(comp)
        else:
            anchor_map = _PIN_TO_CTIKZ_ANCHOR.get(_eff_kind(comp))
        # A path bipole's two axial terminals (pins[0]/pins[1]) are the literal
        # ``to[…]`` endpoints — already explicit coordinates, with no clean named
        # anchor (CircuiTikZ's ``.left``/``.right`` are the body edges, not the wire
        # ends). Its **extra** terminals (pins[2:] — ``gate``/``wiper``/``midtap``/…)
        # DO have named anchors equal to the pin name; reference those by name.
        is_path = _eff_kind(comp) in _TWO_TERMINAL_KINDS or definition.mode == "path"
        # A scaled logic gate's pins sit at the true scaled node anchor (no lead
        # stub), so a connecting wire's endpoint — snapped onto that pin by the
        # magnet — is exactly the node anchor and maps to `(node.anchor)` like any
        # other multi-terminal pin.  ``pin_positions`` already carries the scaled
        # (off-grid) coordinate, so the lookup key matches the wire endpoint.
        for i, pin in enumerate(_library.resolved_pins(comp)):
            if i >= len(pin_positions):
                continue
            px, py = pin_positions[i]
            coord = (round(px, 6), round(py, 6))
            if anchor_map and anchor_map.get(pin.name):
                a = anchor_map[pin.name]
                # A `-<sub>.<anchor>` anchor is a *sub-node* anchor (CircuiTikZ
                # composite shapes expose internal nodes, e.g. a transformer's coils
                # `T-L1`/`T-L2`): emit `(node_id-L1.midtap)` rather than the usual
                # `(node_id.anchor)`. The "-" is part of the sub-node name, so no "."
                # separator is inserted before it. (Guarded by the embedded "." so a
                # plain anchor literally named "-" — the op-amp inverting input — is
                # still emitted as `(node_id.-)`.)
                ref = (f"({node_id}{a})" if a.startswith("-") and "." in a
                       else f"({node_id}.{a})")
                if definition.mode == "block":
                    ref = f"({node_id}-{a})"
                elif is_path:
                    named_path_devices.add(comp.id)
                pin_coord_to_ref[coord] = ref
            elif is_path and i >= 2 and coord in _ref_endpoints:
                # Extra terminal of a path bipole reached by a wire: name the device
                # and reference the terminal's CircuiTikZ anchor (= the pin name).
                ref = f"({node_id}.{pin.name})"
                pin_coord_to_ref[coord] = ref
                named_path_devices.add(comp.id)
            else:
                ref = f"({_fmt(px)},{_fmt(_y(py))})"
            all_pin_refs.setdefault(coord, []).append(ref)

    def _wire_layer_line(wire: Wire, *, use_refs: bool) -> str:
        # Background-layer wires are emitted *before* the main \draw block where
        # multi-terminal component nodes (op amp, MOSFET, BJT) are defined, so a
        # named-anchor reference like (node_abc.gate) would point at a node that
        # does not exist yet → a LaTeX compile error. Such wires fall back to
        # absolute coordinates (use_refs=False); the registry pin coords already
        # connect exactly via the scaled anchor (see module docstring), so there
        # is no geometric loss. Foreground wires come after and keep named refs.
        refs = pin_coord_to_ref if use_refs else None
        return _wire_draw_statement(wire, breaks_by_wire.get(wire.id, []), refs, _y)

    def _emit_layer_component(comp: Component) -> list[str]:
        """Layer-block lines for one component: a drawing annotation via its
        standalone-command path, any other (circuit) kind via its own \\draw."""
        if isinstance(comp, DrawingComponent):
            return _drawing_component_lines(comp, _y, y_flip=y_flip)
        return _component_layer_lines(
            comp, _y, _rot,
            voltage_european=voltage_european, current_european=current_european,
            document_style=_style,
        )

    # Crossing nodes (jump crossings) are emitted up front, before any \draw that
    # references their anchors (TikZ has no forward node references). A vertical
    # hopper needs the node rotated 90° so its arc lands on the vertical arm.
    for node_id, hop, rotation in crossing_nodes:
        cx, cy = hop.point
        opts = hop.mode + " crossing" + (f", rotate={rotation}" if rotation else "")
        lines.append(
            rf"  \node[{opts}] ({node_id}) at ({_fmt(cx)},{_fmt(_y(cy))}) {{}};"
        )

    # Background layer (z_order < 0): components (drawing annotations *and* plain
    # circuit kinds) and wires, emitted before \draw so they sit behind the main
    # circuit. Sorted ascending by (z_order, document order) so lower/earlier
    # items render furthest back.
    bg_items: list[tuple[int, int, str, object]] = []
    for i, comp in enumerate(schematic.components):
        if comp.z_order < 0:
            bg_items.append((comp.z_order, i, "c", comp))
    for i, wire in enumerate(schematic.wires):
        if wire.z_order < 0 and len(wire.points) >= 2:
            bg_items.append((wire.z_order, i, "w", wire))
    bg_items.sort(key=lambda t: (t[0], t[1]))
    for _z, _i, _kind, obj in bg_items:
        if _kind == "c":
            lines.extend(_emit_layer_component(obj))
        else:
            # Absolute coords: the multi-terminal nodes aren't defined yet.
            lines.append("  " + _wire_layer_line(obj, use_refs=False))

    # Nodes that need a local \ctikzset (a gate's body height, a cute/european
    # transformer's inductor shape) are emitted first, each in its own group so the
    # setting reverts afterward; their (global) node names then resolve for wires in
    # the main \draw. A re-layered (z_order != 0) node is emitted in its own layer
    # block instead, so skip it here.
    for comp in schematic.components:
        if _in_main_layer(comp) and (_node_group_ctikzset(comp) or comp.native or REGISTRY[comp.kind].mode):
            lines.extend(_node_group_lines(comp, _y, _rot, document_style=_style))

    draw_lines: list[str] = []
    # Single-terminal nodes (grounds, supplies, terminal dots — `_NODE_KINDS`) are
    # emitted as standalone `\node at (...)` commands after the shared \draw, not as
    # path fragments inside it (they connect by coordinate and carry no named anchor).
    # An inversion bubble (ocirc/notcirc) is just such a node; its tangent side comes
    # from the user's `node_side` (a placement key in the bracket), not gate context.
    node_command_lines: list[str] = []
    for comp in schematic.components:
        if not _in_main_layer(comp):
            continue  # emitted in a background/foreground layer block
        if _node_group_ctikzset(comp) or comp.native or REGISTRY[comp.kind].mode:
            continue  # already emitted in its own group above
        if _eff_kind(comp) in _NODE_KINDS:
            node_command_lines.append(rf"  {_node_command(comp, _y, _annotation_style_opts(comp, voltage_european, current_european), pin_coord_to_ref)}")
            continue
        draw_lines.extend(_component_lines(
            comp, pin_coord_to_ref, _y, _rot,
            voltage_european=voltage_european, current_european=current_european,
            named_path_devices=named_path_devices, document_style=_style,
        ))

    # Wires at the default layer (z_order == 0) share the main \draw path;
    # non-zero-z wires are emitted in the background/foreground layers instead.
    styled_wire_lines: list[str] = []
    for wire in schematic.wires:
        # Skip degenerate wires (fewer than two points): they have no segment to
        # draw and would emit a stray lone coordinate in the \draw path.
        if len(wire.points) < 2 or wire.z_order != 0:
            continue
        breaks = breaks_by_wire.get(wire.id, [])
        style = compose_style_options(
            line_style=wire.line_style, line_width=wire.line_width, line_color=wire.line_color
        )
        arrow = _wire_arrow_spec(wire)
        # The arrow spec must lead the option list (``-{Latex}, dashed`` not the
        # reverse) so PGF parses it as the path's arrow specification.
        opts = ", ".join(p for p in (arrow, style) if p)
        if opts:
            # Wires with a style or an endpoint marker are emitted as their own
            # \draw[...] statement so the options apply only to that wire, not
            # the whole shared path.
            styled_wire_lines.append(
                rf"\draw[{opts}] {_wire_path(wire, breaks, pin_coord_to_ref, _y)};"
            )
        else:
            draw_lines.append(_wire_path(wire, breaks, pin_coord_to_ref, _y))

    wired_coords: set[tuple[float, float]] = set()
    for wire in schematic.wires:
        pts = simplify_points(wire.points)
        if pts:
            wired_coords.add((round(pts[0][0], 6), round(pts[0][1], 6)))
            wired_coords.add((round(pts[-1][0], 6), round(pts[-1][1], 6)))

    for coord, refs in all_pin_refs.items():
        if len(refs) >= 2 and coord not in wired_coords:
            named_refs = [r for r in refs if r.startswith("(node_")]
            if len(named_refs) >= 2:
                draw_lines.append(f"{named_refs[0]} -- {named_refs[1]}")

    lines.append(r"  \draw")
    if draw_lines:
        for dl in draw_lines:
            lines.append(f"    {dl}")
    lines.append(r"  ;")

    # Styled wires: each its own \draw[...] statement after the shared path.
    for swl in styled_wire_lines:
        lines.append(f"  {swl}")

    # Single-terminal nodes (grounds, supplies, terminal dots) as standalone commands.
    lines.extend(node_command_lines)

    # Connection dots at junctions (document option, default on).
    if schematic.mark_junctions:
        for x, y in sorted(junction_points(schematic)):
            lines.append(rf"  \node[circ] at ({_fmt(x)},{_fmt(_y(y))}) {{}};")

    # Open-circle nodes at wire endpoints not connected to any component pin
    # (document option, default on).
    if schematic.mark_open_ends:
        for x, y in sorted(open_endpoints(schematic)):
            lines.append(rf"  \node[ocirc] at ({_fmt(x)},{_fmt(_y(y))}) {{}};")

    # Optionally, open-circle nodes at component pins that nothing connects to.
    if mark_unconnected_pins:
        for x, y in sorted(unconnected_pins(schematic)):
            lines.append(rf"  \node[ocirc] at ({_fmt(x)},{_fmt(_y(y))}) {{}};")

    # Text/math labels at wire endpoints (e.g. an arrow terminating into text).
    for wire in schematic.wires:
        for node in _wire_label_nodes(wire, _y):
            lines.append(f"  {node}")

    # Foreground layer, emitted after the draw block so it sits in front of the
    # circuit. Drawing annotations at z_order >= 0 belong here (a drawing
    # annotation is never part of the main \draw, so its 0 baseline is "in front");
    # plain circuit components only when z_order > 0 (z == 0 stays in the main
    # draw). Wires at z_order > 0. Sorted ascending by (z_order, document order).
    fg_items: list[tuple[int, int, str, object]] = []
    for i, comp in enumerate(schematic.components):
        is_drawing = isinstance(comp, DrawingComponent)
        if (is_drawing and comp.z_order >= 0) or (
            not is_drawing and comp.z_order > 0
        ):
            fg_items.append((comp.z_order, i, "c", comp))
    for i, wire in enumerate(schematic.wires):
        if wire.z_order > 0 and len(wire.points) >= 2:
            fg_items.append((wire.z_order, i, "w", wire))
    fg_items.sort(key=lambda t: (t[0], t[1]))
    for _z, _i, _kind, obj in fg_items:
        if _kind == "c":
            lines.extend(_emit_layer_component(obj))
        else:
            # Foreground wires come after the \draw block — named anchors resolve.
            lines.append("  " + _wire_layer_line(obj, use_refs=True))

    deferred = any(key in "vif" for c in schematic.components
                   for key, _, _ in controls.anchor_annotations(c.options))
    if deferred:
        lines.append(r"  \ifdefined\ctikzprocessvif\ctikzprocessvif\fi")
    for comp in schematic.components:
        name = option_values(comp.options).get("name", f"node_{comp.id[:8]}")
        if dot := controls.winding_dot(comp):
            lines.append(rf"  \node[circ] at ({name}.{dot}) {{}};")
        if comp.kind in controls.INDUCTORS and (mutual := option_values(comp.options).get("hv mutual")):
            lines.append(rf"  \node[below] at ({name}.south) {{{balance_braces(mutual)}}};")
        for slot, target, text in controls.anchor_annotations(comp.options):
            suffix = "-" if target[0].isupper() else ""
            note = rf"\node[above] at ({name}{suffix}{target}) {{{balance_braces(text)}}};"
            if slot in "vif":
                lines.append(r"  \ifdefined\ctikzprocessvif\else " + note + r"\fi")
            else:
                lines.append("  " + note)
    lines.append(r"\end{circuitikz}")

    # Define the text un-flip options once, at the top of the picture, only when a
    # mirrored part uses them (scoped to this circuitikz environment).
    if any("hv unflip" in ln for ln in lines):
        lines.insert(lines.index(r"\begin{circuitikz}") + 1, TEXT_UNFLIP_DEF)
    if deferred:
        lines.insert(lines.index(r"\begin{circuitikz}") + 1,
                     r"  \def\HVattach#1#2#3#4{\node[above] at (#1#2) {#3};}")
    if any(_has_inline_text(c) for c in schematic.components):
        lines.insert(lines.index(r"\begin{circuitikz}") + 1, TEXT_BOUNDS_DEF)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Component rendering
# ---------------------------------------------------------------------------

def _component_lines(
    comp: Component,
    pin_coord_to_ref: dict[tuple[float, float], str] | None = None,
    y_fn=lambda y: y,
    rot_fn=lambda r: r,
    *,
    voltage_european: bool = False,
    current_european: bool = False,
    named_path_devices: "set[str] | frozenset[str]" = frozenset(),
    document_style: dict | None = None,
) -> list[str]:
    kind = _eff_kind(comp)  # a custom component classifies as its base kind
    style = _annotation_style_opts(comp, voltage_european, current_european)
    if kind in _TWO_TERMINAL_KINDS:
        return [_two_terminal_line(comp, pin_coord_to_ref, y_fn, style,
                                   named=comp.id in named_path_devices,
                                   document_style=document_style)]
    elif kind in _MULTI_TERMINAL_KINDS:
        return [_multi_terminal_line(comp, y_fn, rot_fn, style)]
    elif kind in _NODE_KINDS:
        # Single-terminal nodes are emitted as standalone ``\node at`` commands, not
        # as path fragments inside the shared ``\draw`` — callers handle them via
        # ``_node_command`` directly (see ``generate`` and ``_component_layer_lines``).
        raise AssertionError(
            f"node kind '{kind}' must be emitted via _node_command, not _component_lines"
        )
    elif isinstance(comp, DrawingComponent):
        # Emitted as standalone commands outside the \draw block; nothing here.
        return []
    else:
        raise ValueError(f"Unknown component kind '{kind}'")


def _component_layer_lines(
    comp: Component,
    y_fn=lambda y: y,
    rot_fn=lambda r: r,
    *,
    voltage_european: bool = False,
    current_european: bool = False,
    document_style: dict | None = None,
) -> list[str]:
    """Standalone LaTeX statement(s) for one circuit component emitted **in its own
    z-layer** (``z_order != 0``), outside the shared ``\\draw`` block.

    A drawing annotation is handled by :func:`_drawing_component_lines`; this is
    its counterpart for plain circuit kinds. A node that needs a local
    ``\\ctikzset`` group (a gate's body height, a cute/european transformer) reuses
    :func:`_node_group_lines` (already a self-contained group); every other kind's
    path fragment is wrapped in its own ``\\draw …;``. Endpoints use **absolute
    coordinates** (no ``pin_coord_to_ref``): a layered component contributes no
    named anchor (see :func:`generate`), and absolute pin coords connect exactly.
    """
    if _node_group_ctikzset(comp) or comp.native or REGISTRY[comp.kind].mode:
        return _node_group_lines(comp, y_fn, rot_fn, document_style=document_style)
    if _eff_kind(comp) in _NODE_KINDS:
        # A single-terminal node is its own standalone `\node at` command, even in a
        # layer block (no `\draw` wrapper).
        style = _annotation_style_opts(comp, voltage_european, current_european)
        return [rf"  {_node_command(comp, y_fn, style)}"]
    frags = _component_lines(
        comp, None, y_fn, rot_fn,
        voltage_european=voltage_european, current_european=current_european,
        document_style=document_style,
    )
    return [rf"  \draw {frag};" for frag in frags]


_TERMINAL_MARKER_SHAPES = {
    "": "",
    "*": "circ",
    "o": "ocirc",
    "d": "diamondpole",
    ".": "rectjoinfill",
}


def _separate_terminal_markers(options: str, start: str, end: str) -> tuple[str, str]:
    """Keep CircuiTikZ's terminal shortcuts out of the styled component scope."""
    parts = split_top_level(options)
    markers: tuple[str, str] | None = None
    remaining = []
    for part in parts:
        left, dash, right = part.strip().partition("-")
        if dash and (left or right) and left in _TERMINAL_MARKER_SHAPES and right in _TERMINAL_MARKER_SHAPES:
            markers = (_TERMINAL_MARKER_SHAPES[left], _TERMINAL_MARKER_SHAPES[right])
        else:
            remaining.append(part)
    if markers is None:
        return options, ""
    nodes = "".join(f" node[{kind}] at {pos} {{}}" for kind, pos in zip(markers, (start, end)) if kind)
    return ",".join(remaining).strip(), nodes


def _two_terminal_line(
    comp: Component,
    pin_coord_to_ref: dict[tuple[float, float], str] | None = None,
    y_fn=lambda y: y,
    style: list[str] = (),
    *,
    named: bool = False,
    document_style: dict | None = None,
) -> str:
    """Render a two-terminal component as: (x0,y0) to[KIND, LABELS] (x1,y1)

    If *pin_coord_to_ref* is provided, either endpoint that coincides with a
    multi-terminal component pin is rendered as a named anchor reference. *named*
    adds a ``name=node_…`` so a wire elsewhere can reference an extra terminal's
    CircuiTikZ anchor (e.g. ``(node_xxxx.gate)``). *y_fn* is applied to all emitted
    Y coordinates (used for Y-flip).
    """
    defn = REGISTRY[comp.kind]
    x0, y0 = comp.position

    base_span = comp.span_override if comp.span_override is not None else defn.default_span
    dx, dy = _rotate(base_span, comp.rotation)
    # Mirror is the canvas global Flip-X applied *after* rotation (negate the
    # rotated world x), matching ``component_pin_positions``. Mirroring before
    # rotation would move the far terminal across the origin at 90°/270° and
    # detach it from connected wires.
    if comp.mirror:
        dx = -dx
    x1 = x0 + dx
    y1 = y0 + dy

    def _ref(x: float, y: float) -> str:
        if pin_coord_to_ref:
            key = (round(x, 6), round(y, 6))
            ref = pin_coord_to_ref.get(key)
            if ref:
                return ref
        return f"({_fmt(x)},{_fmt(y_fn(y))})"

    coord0 = _ref(x0, y0)
    coord1 = _ref(x1, y1)

    label_str = color_path_labels(_label_args(comp), comp.label_color)
    # CircuiTikZ uses baseline-following side anchors within ~5° of vertical.
    if abs(dx) < abs(dy) * math.tan(math.radians(5)):
        label_str = center_stacked_labels(label_str)
    appearance = _symbol_style_opts(comp, document_style)
    terminals = ""
    if appearance:
        label_str, terminals = _separate_terminal_markers(label_str, coord0, coord1)
    _suffix, variant_opts = _library.variant_tikz(comp.kind, comp.variants)
    tikz_kind = defn.tikz_keyword + _suffix
    if comp.kind in controls.MULTIWIRES:
        count = option_values(label_str).get(comp.kind)
        if count:
            tikz_kind += "=" + count
            label_str = replace_options(label_str, {comp.kind: None})

    # The endpoints above already place the bipole on the canvas Flip-X axis with
    # the correct along-axis direction (mirror applied after rotation, §7 Mirror).
    # The CircuiTikZ ``mirror`` key supplies the remaining *perpendicular*
    # reflection, so off-axis features (an LED's emission arrows, a voltage
    # label's side) land where the canvas Flip-X puts them at every rotation.
    # The canvas resolves a single path geometry variant in definition order.
    opts = [tikz_kind, *variant_opts[:1]]
    if not comp.native:
        opts.extend(resistors.tikz_options(comp))
    if comp.invert and _library.supports_invert(comp):
        opts.append("invert")
    _eo = _custom_extra_options(comp)   # custom component appearance options
    if _eo:
        opts.append(_eo)
    notes = list(controls.anchor_annotations(comp.options))
    raw_name = option_values(comp.options).get("name")
    if (named or notes or controls.winding_dot(comp) or "hv mutual" in comp.options) and not raw_name:
        opts.append(f"name=node_{comp.id[:8]}")
    lw = _line_width_opt(comp)
    if lw:
        opts.append(lw)
    opts.extend(style)
    opts.extend(appearance)
    if comp.mirror:
        opts.append("mirror")
        unflip = _library.text_unflip_option(comp.kind, comp.rotation, True)
        if unflip:
            opts.append(unflip)   # keep the symbol's own text readable (issue #49)
    if label_str:
        opts.append(label_str)
    for slot, target, value in notes:
        if slot in "vif":
            suffix = "-" if target[0].isupper() else ""
            opts.append(rf"\ifdefined\ctikzprocessvif vif queue add={{HVattach}}{{{suffix}{target}}}"
                        rf"{{{balance_braces(value)}}}{{}}\fi")

    return f"{coord0} to[{', '.join(opts)}] {coord1}{terminals}"


def _gate_height_setting(comp: Component) -> tuple[str, float] | None:
    """``(height_key, height)`` for a parametric gate that sizes its body, else
    ``None``.  Such a gate is emitted in its own ``{ \\ctikzset{…} \\draw …; }``
    group (so the setting reverts), before the main path so its node name resolves
    for wires."""
    spec = _library.param_spec(comp.kind)
    if spec and spec.get("height_key"):
        nd = _library.param_n_data(comp)
        if nd and "height" in nd:
            # Scale the body height by the per-instance Component.scale so a scaled
            # gate's input pitch (and thus its `.in k` anchors) shrink/grow with
            # it, landing exactly at base_offset*scale (see _multi_terminal_line).
            s = float(getattr(comp, "scale", 1.0))
            return spec["height_key"], nd["height"] * s
    return None


def _gate_size_setting(comp: Component) -> list[str] | None:
    """``\\ctikzset`` ``height``/``width`` settings for a manual-library gate sized via
    the CircuiTikZ body keys (the recommended, stroke-preserving way — §5.6), else
    ``None``. The size is the gate's default key value × the anisotropic resize factors
    (so it matches the canvas, whose pins scale by the same factors): a corner drag (or
    the inspector Size fields) sets ``height = height_default × hf`` and
    ``width = width_default × wf``. Omitted entirely at the natural size (no factors), so
    an unresized gate carries no size override and uses CircuiTikZ's defaults."""
    keys = _library.gate_size_keys(comp.kind)
    if keys is None:
        return None
    from app.schematic.model import node_resize_factors
    nf = node_resize_factors(comp)
    if nf is None:
        return None                             # natural size → CircuiTikZ defaults
    wf, hf = nf
    path = keys["path"]
    return [f"{path}/height={keys['height'] * hf:g}",
            f"{path}/width={keys['width'] * wf:g}"]


def _node_group_ctikzset(comp: Component) -> list[str]:
    """The ``\\ctikzset`` settings a node must be wrapped in its own group with (so
    they revert after) — a manual gate's body height/width, a curated parametric gate's
    body height, or a kind's static ``ctikzset`` (a cute/european transformer's
    ``inductor=…`` shape). Empty when the node needs no group (emitted in the main
    path)."""
    if comp.native:
        return list(comp.native.ctikzset)
    size = _gate_size_setting(comp)
    if size is not None:
        return size
    height = _gate_height_setting(comp)
    if height is not None:
        return [f"{height[0]}={height[1]:g}"]   # full precision (grid alignment)
    # A custom component carries the base's static settings (resolved via the base
    # kind) plus its own user-supplied scoped settings; both are reverted after.
    d = REGISTRY.get(comp.kind)
    if d is not None and getattr(d, "base_kind", None):
        return _library.node_ctikzset(d.base_kind) + list(d.ctikzset)
    return _library.node_ctikzset(comp.kind)


def _node_group_lines(comp: Component, y_fn=lambda y: y, rot_fn=lambda r: r,
                      *, document_style: dict | None = None) -> list[str]:
    """A component needing a local ``\\ctikzset`` group (gate height, a cute/european
    transformer's inductor style, or a custom component's scoped customisations)
    wrapped so the settings revert after.

    Both node-style and path-style components are supported: a path custom component
    (e.g. a customised potentiometer) emits its ``to[…]`` fragment in the group.
    Endpoints use absolute coordinates (the group is emitted before the main ``\\draw``
    and contributes no named anchor); absolute pin coords connect exactly, so wiring
    is unaffected (see :func:`generate`)."""
    definition = REGISTRY[comp.kind]
    if definition.mode == "block":
        from app.components.blocks import block_body
        x, y = comp.position
        horizontal, vertical, rotation = _node_orientation(comp)
        transform = [f"shift={{({_fmt(x)},{_fmt(y_fn(y))})}}", "transform shape"]
        if rotation:
            transform.append(f"rotate={rot_fn(rotation)}")
        if horizontal:
            transform.append("xscale=-1")
        if vertical:
            transform.append("yscale=-1")
        sets = [rf"    \ctikzset{{{s}}}" for s in definition.ctikzset]
        body = block_body(definition, f"node_{comp.id[:8]}", comp.native.extra_options if comp.native else comp.options)
        return [rf"  \begin{{scope}}[{', '.join(transform)}]", *sets, body, r"  \end{scope}"]
    if is_single_terminal_node(comp.kind):
        frag = _node_command(comp, y_fn).strip().removesuffix(";")
        sets = [rf"    \ctikzset{{{c}}}" for c in _node_group_ctikzset(comp)]
        return ["  {", *sets, f"    {frag};", "  }"]
    if _eff_kind(comp) in _TWO_TERMINAL_KINDS or definition.mode == "path":
        frag = _two_terminal_line(comp, None, y_fn, document_style=document_style,
                                  named=bool(comp.native or definition.mode == "path"))
    else:
        frag = _multi_terminal_line(comp, y_fn, rot_fn)
    sets = [rf"    \ctikzset{{{c}}}" for c in _node_group_ctikzset(comp)]
    return ["  {", *sets, rf"    \draw {frag};", "  }"]


def _multi_terminal_line(
    comp: Component,
    y_fn=lambda y: y,
    rot_fn=lambda r: r,
    style: list[str] = (),
) -> str:
    """Render a multi-terminal component.

    *y_fn* and *rot_fn* are applied to all emitted Y coordinates and rotation
    angles respectively (used for Y-flip in preview output).
    """
    defn = REGISTRY[comp.kind]
    node_id = f"node_{comp.id[:8]}"
    pin_positions = component_pin_positions(comp)

    # The node uses the CircuiTikZ *keyword* (e.g. "and port"), which differs from
    # the registry *kind* ("and") for parametric components; the option/anchor
    # tables below are still keyed by kind.
    kind_arg = defn.tikz_keyword
    if (display := seven_segment_display(comp)) and not comp.native:
        mode, value, dot, box = display
        kind_arg = f"seven segment {mode}={value} dot {dot} box {box}"
    _, _variant_opts = _library.variant_tikz(comp.kind, comp.variants)
    for _opt in _variant_opts if not comp.native else ():
        kind_arg = f"{kind_arg}, {_opt}"
    _eo = _custom_extra_options(comp)   # custom component appearance options
    if comp.kind == "bare7seg" and _eo.startswith("seven segment "):
        kind_arg = _eo
    elif _eo:
        kind_arg = f"{kind_arg}, {_eo}"
    # Per-instance **anisotropic** resize factors (span_override) for the kinds that
    # support independent width/height (manual-library gates, digital blocks, the
    # muxdemux — §6.4); ``None`` for uniform (height) gates and non-resizable kinds.
    from app.schematic.model import node_resize_factors
    _nf = node_resize_factors(comp)

    # Parametric kinds (logic gates): append the param option (e.g. "number
    # inputs=4") and use that value's scale; fixed kinds use the static table.
    _param = _library.param_spec(comp.kind)
    if comp.native:
        extra_opts = _library._scale_opts(_nf) if _nf else ""
    elif _param is not None:
        kind_arg = f"{kind_arg}, {_param['option'].format(n=_library.param_value(comp))}"
        if _library.supports_inner_inputs(comp.kind):
            kind_arg += f", inner inputs={_library.inner_input_count(comp)}"
        if _library.gate_size_keys(comp.kind) is not None:
            # Manual gate sized via the CircuiTikZ body height/width keys (in the local
            # \ctikzset group around the node — see _gate_size_setting). No node-level
            # xscale/yscale: the keys redraw the shape at native stroke width.
            extra_opts = ""
        else:
            _nd = _library.param_n_data(comp)
            _scale = list(_nd["scale"]) if (_nd and _nd.get("scale")) else [1.0, 1.0]
            if _nf is not None:              # anisotropic drag-resize
                _scale = [_scale[0] * _nf[0], _scale[1] * _nf[1]]
            extra_opts = _library._scale_opts(_scale)
        # A *uniform* (height) gate sets its body height in a local group around the
        # node (see _gate_height_setting / generate) so the inversion bubble stays
        # round; the per-instance size for those is folded in below.
    elif _library.is_parametric(comp.kind):
        # Multi-parameter measured-pins kinds (mux/demux): the concrete shape
        # option (e.g. "muxdemux def={Lh=8, …, NB=2}") and baked grid-alignment
        # scale are in n_data; fold the resize factors into the scale.
        _nd = _library.param_n_data(comp)
        if _nd and _nd.get("option"):
            kind_arg = f"{kind_arg}, {_nd['option']}"
        _scale = list(_nd["scale"]) if (_nd and _nd.get("scale")) else [1.0, 1.0]
        if _nf is not None:
            _scale = [_scale[0] * _nf[0], _scale[1] * _nf[1]]
        extra_opts = _library._scale_opts(_scale)
    elif _library.is_scalable(comp.kind):
        # Non-parametric scalable blocks (flip-flops, ALU, adder): the baked
        # alignment scale, with the resize factors folded in.
        base = _library.block_scale(comp)
        if _nf is not None:
            base = [base[0] * _nf[0], base[1] * _nf[1]]
        extra_opts = _library._scale_opts(base)
    else:
        extra_opts = _MULTI_TERMINAL_EXTRA_OPTS.get(comp.kind, "")
    # Uniform (height) gates carry a per-instance size via Component.scale (no
    # anisotropic factors): scale x via the node and y via the height (set scaled in
    # the surrounding group), keeping the bubble round. Skipped for the anisotropic
    # kinds (handled by the fold above; their Component.scale is 1).
    if _nf is None and _gate_height_setting(comp) is not None:
        s_user = float(getattr(comp, "scale", 1.0))
        if abs(s_user - 1.0) > 1e-9:
            base = _library.block_scale(comp)
            extra_opts = _library._scale_opts([base[0] * s_user, base[1]])
    if extra_opts:
        kind_arg = f"{kind_arg}, {extra_opts}"
    horizontal, vertical, angle = _node_orientation(comp)
    rotation = rot_fn(angle)
    # PGF applies the node transforms last-listed-first. Reflections go before
    # rotate so they act on the same global axes as the canvas.
    for axis, mirrored in (("xscale", horizontal), ("yscale", vertical)):
        if mirrored:
            if f"{axis}=" in extra_opts:
                kind_arg = re.sub(rf"{axis}=([\d.]+)", rf"{axis}=-\g<1>", kind_arg, count=1)
            else:
                kind_arg += f", {axis}=-1"
    if rotation != 0:
        kind_arg = f"{kind_arg}, rotate={rotation}"
    # A mirrored part with text (flip-flop letters, chip pin numbers) would print
    # it mirror-imaged; un-flip it (TEXT_UNFLIP_DEF, issue #49).
    rotated_numbers = _library.rotated_chip_numbers(comp)
    unflip = _library.text_unflip_option(comp.kind, comp.rotation, comp.mirror,
                                         rotated_numbers=rotated_numbers)
    if unflip:
        kind_arg = f"{kind_arg}, {unflip}"
    # CircuiTikZ quadpole shapes (transformers) flip their internal coils when the
    # node is rotated by an odd 90° (crossing the terminal leads) or mirrored (the
    # coils face outward). Drawing the shape under the node transform (``transform
    # shape``) reorients it rigidly — matching the canvas — without that distortion,
    # and leaves the terminal anchors unchanged so connected wires still meet them.
    if defn.tikz_keyword.startswith("transformer") and (rotation or horizontal or vertical):
        kind_arg = f"{kind_arg}, transform shape"

    # Append user options to the node[] argument.  Logic-port shapes (keyword
    # "<gate> port") don't accept the bipole-style ``l=`` quick key, so a label
    # slot is converted to a CircuiTikZ ``label=above:{…}`` option — placed above
    # the body, matching where the canvas draws the gate's ``l`` slot (above the
    # lead axis; see ComponentItem._slot_direction).  Other slots pass through.
    if defn.tikz_keyword.endswith(" port"):
        user_opts = _gate_label_args(comp)
    else:
        user_opts = _label_args(comp)
    if user_opts:
        kind_arg = f"{kind_arg}, {user_opts}"
    if _library.has_chip_pin_numbers(comp.kind):
        kind_arg += ", rotated numbers" if rotated_numbers else ", straight numbers"
    lw = _line_width_opt(comp)
    if lw:
        kind_arg = f"{kind_arg}, {lw}"
    for s in (*style, *_symbol_style_opts(comp)):
        kind_arg = f"{kind_arg}, {s}"

    # Every multi-terminal node is centre-placed (§4): the node sits at the
    # component position, and its pins connect via their named anchors
    # `(node.anchor)` (see pin_coord_to_ref in generate()) — no anchor= option,
    # no lead stubs.
    x, y = comp.position
    coord = f"({_fmt(x)},{_fmt(y_fn(y))})"
    text = _node_text_arg(comp)
    if text and _separate_node_label(comp):
        node_line = f"{coord} node[{kind_arg}] ({node_id}) {{}}"
        lines = [node_line, _node_label(comp, node_id, text)]
    else:
        if text and rotation and _library.has_chip_pin_numbers(comp.kind):
            text = rf"\rotatebox{{{-rotation}}}{{{text}}}"
        node_line = f"{coord} node[{kind_arg}] ({node_id}) {{{text}}}"
        lines = [node_line]
    # Transformer polarity dots: a filled circle (CircuiTikZ ``circ``) at each
    # checked inner-dot anchor (the dot variants, §5.4).
    for mark in _library.dot_marks(comp):
        lines.append(f"({node_id}.{mark['anchor']}) node[circ]{{}}")
    if len(lines) == 1:
        return node_line  # single-point node / no polarity dots
    return "\n    ".join(lines)


# Alignment tables, all derived from the component data file (see classification
# block above). Every multi-terminal node is centre-placed and aligned by scale
# alone (§4):
#   _MULTI_TERMINAL_EXTRA_OPTS: kind → "xscale=…, yscale=…" per-axis stretch that
#       lands the anchors on grid (e.g. BJT "xscale=0.8929, yscale=0.974").
#   _PIN_TO_CTIKZ_ANCHOR: kind → {registry_pin: ctikz_anchor} for every pin, so a
#       connecting wire references `(node.anchor)`.
_MULTI_TERMINAL_EXTRA_OPTS: dict[str, str] = _CODEGEN_TABLES["extra_opts"]
_PIN_TO_CTIKZ_ANCHOR: dict[str, dict[str, str]] = _CODEGEN_TABLES["pin_to_ctikz"]


# ---------------------------------------------------------------------------
# Startup validation: every multi-terminal kind must have a _PIN_TO_CTIKZ_ANCHOR
# entry so named anchor references are emitted correctly. Missing entries cause
# silent fallback to bare coordinates, producing hard-to-diagnose misalignment.
def _validate_codegen_tables() -> None:
    """Check that every multi-terminal kind in the registry has a
    _PIN_TO_CTIKZ_ANCHOR entry.  Kinds in _MULTI_TERMINAL_KINDS that are not
    yet in the registry are skipped — they may be planned for future use.
    """
    for kind in _MULTI_TERMINAL_KINDS:
        if kind not in REGISTRY:
            continue  # not yet registered; skip
        if kind not in _PIN_TO_CTIKZ_ANCHOR:
            raise RuntimeError(
                f"Multi-terminal kind {kind!r} is in the registry but missing "
                f"from _PIN_TO_CTIKZ_ANCHOR in app/codegen/circuitikz.py. "
                f"Add an entry before using this kind."
            )

_validate_codegen_tables()


# ---------------------------------------------------------------------------
# Node rendering (single-terminal: ground, sground, etc.)
# ---------------------------------------------------------------------------

_POWER_RAIL_KINDS: frozenset[str] = frozenset({"vcc", "vdd", "vee", "vss"})


def _node_orientation(comp: Component) -> tuple[bool, bool, int]:
    """Recover the two reflection controls from the folded canvas orientation."""
    vertical = comp.mirror_v
    horizontal = comp.mirror != vertical
    rotation = (comp.rotation - 180) % 360 if vertical else comp.rotation
    return horizontal, vertical, rotation


def _separate_node_label(comp: Component) -> bool:
    return _library.separate_node_label(comp)


def _has_inline_text(comp: Component) -> bool:
    """Whether *comp*'s text goes in the symbol's own ``{…}`` (see TEXT_BOUNDS_DEF)."""
    return (is_node_style(_eff_kind(comp)) and bool(_node_text_arg(comp))
            and not _separate_node_label(comp))


def _node_label(comp: Component, node_id: str, text: str) -> str:
    """Place upright text at the transformed symbol's text anchor."""
    anchor = _library.node_label_anchor(comp)
    position = "text"
    if comp.kind in POSITIONABLE_LABEL_KINDS and comp.label_position != "center":
        position = comp.label_position
    reference = f"{node_id}.{position}"
    if position != "text":
        horizontal, vertical, rotation = _node_orientation(comp)
        dx, dy = label_gap_offset(position, 1.0)
        dx, dy = _rotate((dx, -dy), rotation)
        dx, dy = (-dx if horizontal else dx), (-dy if vertical else dy)
        if comp.label_anchor == "auto":
            anchor = facing_label_anchor(dx, -dy)
        if comp.label_gap:
            reference = (f"[shift={{({_fmt(dx * comp.label_gap)}cm,"
                         f"{_fmt(dy * comp.label_gap)}cm)}}]{reference}")
    options = f"anchor={anchor}"
    colours = {}
    for option in split_top_level(_label_args(comp)):
        key, equals, value = option.partition("=")
        if equals and key.strip() in {"color", "text"}:
            colours[key.strip()] = value.strip()
    _, line_color, _ = symbol_style(comp)
    text_color = colours.get("text") or line_color or colours.get("color")
    if text_color and not comp.label_color:
        options += f", text={text_color}"
    return f"node[{options}] at ({reference}) {{{text}}}"


def _node_command(comp: Component, y_fn=lambda y: y, style: list[str] = (),
                  pin_coord_to_ref: dict[tuple[float, float], str] | None = None) -> str:
    """Render a single-terminal node as the **standalone** command
    ``\\node[kind, options] at (x,y) {};``.

    A single-point node *is* its own pin and connects to wires purely by coordinate
    (it carries no named anchor), so it needs no place in the shared ``\\draw`` path;
    emitting it as its own ``\\node at`` statement matches the junction/open-circle/
    inversion-bubble dots (all standalone ``\\node`` commands) and reads clearly.

    If the node sits on another component's named anchor (a terminal marker dropped on
    a transformer winding, an op-amp pin, a path device's centre tap, …), *its* ``at``
    coordinate is emitted as that anchor reference — ``\\node[circ] at (node_xxxx.A1){}``
    — via *pin_coord_to_ref*, the same map wires use. The marker is emitted after the
    shared ``\\draw`` where those nodes are defined, so the reference resolves.

    The user's ``options`` go into the symbol's bracket. Its label is placed
    separately at the symbol's text anchor.

    ``Component.node_side`` (``left``/``right``/``above``/``below``), when set, is added
    as a TikZ placement key right after the kind, so the symbol sits on that side of its
    coordinate — e.g. an inversion bubble ``\\node[ocirc, left] at (x,y){}`` is tangent
    to a gate input. The side is the user's explicit choice (set in the inspector), not
    inferred from gate context.
    """
    x, y = comp.position
    args = comp.kind
    side = getattr(comp, "node_side", "")
    if side:
        args += f", {side}"
    horizontal, vertical, rotation = _node_orientation(comp)
    if horizontal:
        args += ", xscale=-1"
    if vertical:
        args += ", yscale=-1"
    if rotation:
        args += f", rotate={rotation}"
    user = _label_args(comp)
    if user:
        args += f", {user}"
    for s in (*style, *_symbol_style_opts(comp)):
        args += f", {s}"
    at = pin_coord_to_ref.get((round(x, 6), round(y, 6))) if pin_coord_to_ref else None
    if at is None:
        at = f"({_fmt(x)},{_fmt(y_fn(y))})"
    text = _node_text_arg(comp)
    if text and _separate_node_label(comp):
        node_id = f"node_{comp.id[:8]}"
        label = _node_label(comp, node_id, text)
        return rf"\node[{args}] ({node_id}) at {at} {{}} {label};"
    return rf"\node[{args}] at {at} {{{text}}};"


# ---------------------------------------------------------------------------
# Wire rendering
# ---------------------------------------------------------------------------

def _wire_line(
    wire: Wire,
    pin_coord_to_ref: dict[tuple[float, float], str] | None = None,
    y_fn=lambda y: y,
) -> str:
    """Render a wire as: (x0,y0) -- (x1,y1) -- ...

    *y_fn* is applied to all emitted Y coordinates (used for Y-flip).
    Named anchor substitution applies to endpoints only.
    """
    pts = simplify_points(wire.points)
    refs: list[str] = []
    for i, (x, y) in enumerate(pts):
        if pin_coord_to_ref and (i == 0 or i == len(pts) - 1):
            key = (round(x, 6), round(y, 6))
            ref = pin_coord_to_ref.get(key)
            if ref:
                refs.append(ref)
                continue
        refs.append(f"({_fmt(x)},{_fmt(y_fn(y))})")
    return " -- ".join(refs)


class _Break(NamedTuple):
    hop: WireHop
    node_id: str
    role: str
    rotation: int

    @property
    def point(self):
        return self.hop.point


def _crossing_anchor(brk: _Break, side, center) -> str:
    """Project the arm onto the crossing node's rotated local axes."""
    dx, dy = side[0] - center[0], side[1] - center[1]
    angle = math.radians(brk.rotation)
    if brk.role == "hopper":
        return ".west" if dx * math.cos(angle) + dy * math.sin(angle) < 0 else ".east"
    return ".north" if dy * math.cos(angle) - dx * math.sin(angle) > 0 else ".south"


def _oblique_break(brk: _Break, center, prev, nxt) -> str:
    """A crossing node has perpendicular arms. Draw a 45° intersection in the
    two wire paths so both arms stay on their original lines."""
    x, y = center
    dx, dy = nxt[0] - x, nxt[1] - y
    length = math.hypot(dx, dy)
    ux, uy = dx / length, dy / length
    half = min(brk.hop.half_width, 0.95 * min(length, math.dist(prev, center)))

    def coord(offset):
        return f"({x + ux * offset:.8g},{y + uy * offset:.8g})"

    if brk.role == "hopper":
        if brk.hop.mode != "jump":
            return ""
        radius = 0.4 * half
        angle = math.degrees(math.atan2(uy, ux))
        direction = 1 if math.cos(math.radians(angle - brk.rotation)) > 0 else -1
        return (f" -- {coord(-radius)} arc[start angle={_fmt(angle + 180)},"
                f"end angle={_fmt(angle + 180 - direction * 180)},radius={radius:.8g}cm]")
    start, end = (0.5, 0.3) if brk.hop.mode == "jump" else (0.1, -0.1)
    angle = math.radians(brk.rotation)
    if uy * math.cos(angle) - ux * math.sin(angle) > 0:
        start, end = end, start
    else:
        start, end = -start, -end
    return f" -- {coord(start * half)} {coord(end * half)}"


def _wire_line_with_crossings(
    wire: Wire,
    breaks: list[_Break],
    pin_coord_to_ref: dict[tuple[float, float], str] | None,
    y_fn=lambda y: y,
) -> str:
    """Break the path at crossing anchors or draw an oblique crossing inline."""
    pts = simplify_points(wire.points)

    def ref_for(i: int, x: float, y: float) -> str:
        if pin_coord_to_ref and (i == 0 or i == len(pts) - 1):
            r = pin_coord_to_ref.get((round(x, 6), round(y, 6)))
            if r:
                return r
        return f"({_fmt(x)},{_fmt(y_fn(y))})"

    out = ref_for(0, pts[0][0], pts[0][1])
    for i in range(len(pts) - 1):
        ax, ay = pts[i]
        bx, by = pts[i + 1]
        seg = [b for b in breaks if _point_strictly_on_segment(b.point, (ax, ay), (bx, by))]
        seg.sort(key=lambda b: math.dist((ax, ay), b.point))
        stops = [(ax, ay)] + [b.point for b in seg] + [(bx, by)]
        for k, brk in enumerate(seg):
            cx, cy = brk.point
            center = (cx, y_fn(cy))
            prev, nxt = stops[k], stops[k + 2]
            prev = (prev[0], y_fn(prev[1]))
            nxt = (nxt[0], y_fn(nxt[1]))
            if brk.hop.oblique:
                out += _oblique_break(brk, center, prev, nxt)
                continue
            a_in = _crossing_anchor(brk, prev, center)
            a_out = _crossing_anchor(brk, nxt, center)
            # End the incoming sub-path at the node, resume on the far side (the
            # space before the second coordinate starts a fresh sub-path).
            out += f" -- ({brk.node_id}{a_in}) ({brk.node_id}{a_out})"
        out += " -- " + ref_for(i + 1, bx, by)
    return out


def _wire_path(
    wire: Wire,
    breaks: list[_Break],
    pin_coord_to_ref: dict[tuple[float, float], str] | None,
    y_fn=lambda y: y,
) -> str:
    """Wire path string, broken at jump-crossing nodes when *breaks* is non-empty."""
    if breaks:
        return _wire_line_with_crossings(wire, breaks, pin_coord_to_ref, y_fn)
    return _wire_line(wire, pin_coord_to_ref, y_fn)


def _wire_draw_statement(
    wire: Wire,
    breaks: list[_Break],
    pin_coord_to_ref: dict[tuple[float, float], str] | None,
    y_fn=lambda y: y,
) -> str:
    r"""A standalone ``\draw[...] <path>;`` for one wire (used for z-layered wires)."""
    style = compose_style_options(line_style=wire.line_style, line_width=wire.line_width, line_color=wire.line_color)
    arrow = _wire_arrow_spec(wire)
    opts = ", ".join(p for p in (arrow, style) if p)
    path = _wire_path(wire, breaks, pin_coord_to_ref, y_fn)
    return rf"\draw[{opts}] {path};" if opts else rf"\draw {path};"


def _drawing_component_lines(comp: Component, y_fn, *, y_flip: bool) -> list[str]:
    """The indented LaTeX line(s) for one DrawingComponent (z-layer block)."""
    out: list[str] = []
    if isinstance(comp, TextNodeComponent):
        out.append("  " + _text_node_line(comp, y_fn))
    elif isinstance(comp, RectComponent):
        out.append("  " + _rect_line(comp, y_fn))
        tl = _centered_text_line(comp, y_fn)
        if tl:
            out.append("  " + tl)
        if comp.rect_text:
            out.append("  " + _rectangle_inside_text(comp, y_fn))
    elif isinstance(comp, CircleComponent):
        out.append("  " + _circle_line(comp, y_fn))
        tl = _centered_text_line(comp, y_fn)
        if tl:
            out.append("  " + tl)
    elif isinstance(comp, ArcComponent):
        out.append("  " + _arc_line(comp, y_fn, y_flip=y_flip))
    elif isinstance(comp, BipoleComponent):
        out.append("  " + _bipole_node_line(comp, y_fn))
    return out


def _arc_line(comp: ArcComponent, y_fn, *, y_flip: bool) -> str:
    x, y = comp.position
    start = comp.start_angle - comp.rotation
    end = comp.end_angle - comp.rotation
    if comp.mirror:
        start, end = 180 - start, 180 - end
    if not y_flip:
        start, end = -start, -end
    style = compose_style_options(line_width=comp.line_width, line_color=comp.line_color)
    options = ", ".join(filter(None, (f"-{{{comp.arrow_style}}}", style)))
    path = (rf"\draw[{options}] ({_fmt(x)},{_fmt(y_fn(y))}) arc["
            f"start angle={_fmt(start)}, end angle={_fmt(end)}, radius={comp.radius:g}];")
    if not comp.node_text:
        return path
    dx, dy = comp.center_offset(start)
    cx, cy = round(x + dx, 6) or 0, round(y_fn(y) + dy, 6) or 0
    return path + "\n" + rf"  \node at ({cx:.12g},{cy:.12g}) {{{_node_text_arg(comp)}}};"


# Map a custom endpoint marker kind to its TikZ ``arrows.meta`` tip name. These
# require ``\usetikzlibrary{arrows.meta}`` (loaded by the standalone template and
# documented in the snippet preamble — see app/preview/latex.py). ``""`` (no
# marker) maps to an empty tip.
_MARKER_TIP: dict[str, str] = {
    "": "",
    "arrow": "Latex",
    "stealth": "Stealth",
    "open": "Latex[open]",
    "bar": "Bar",
}


def _wire_arrow_spec(wire: Wire) -> str:
    r"""Compose a TikZ arrow specification for a wire's endpoint markers.

    Returns an ``arrows.meta`` spec such as ``"-{Latex}"`` (end only),
    ``"{Latex}-"`` (start only), or ``"{Stealth}-{Latex}"`` (both, possibly
    different tips), or ``""`` when neither end has a marker. The start/end tips
    correspond to ``points[0]`` / ``points[-1]`` — the same order
    :func:`_wire_line` emits coordinates — and ``arrows.meta`` tips auto-orient
    to point outward from the path at each end.
    """
    start = _MARKER_TIP.get(wire.start_marker, "")
    end = _MARKER_TIP.get(wire.end_marker, "")
    if not start and not end:
        return ""
    start_tip = f"{{{start}}}" if start else ""
    end_tip = f"{{{end}}}" if end else ""
    return f"{start_tip}-{end_tip}"


#: Gap (GU) between a wire endpoint and its label node, so the label clears the
#: wire end / arrow tip. The node's own inner sep adds a little more.
_WIRE_LABEL_GAP: float = 0.1


def _first_distinct(pts: list[tuple[float, float]], from_end: bool) -> tuple[float, float]:
    """The first vertex distinct from the terminal one, scanning inward.

    Used to find the direction of a wire's terminal segment. *from_end* picks the
    last point (and scans backward); otherwise the first point (scanning forward).
    Falls back to the opposite terminal for a degenerate all-coincident list.
    """
    if from_end:
        anchor = pts[-1]
        for p in reversed(pts[:-1]):
            if p != anchor:
                return p
        return pts[0]
    anchor = pts[0]
    for p in pts[1:]:
        if p != anchor:
            return p
    return pts[-1]


def _wire_label_nodes(wire: Wire, y_fn=lambda y: y) -> list[str]:
    r"""Emit ``\node[anchor=…] at (x,y) {text};`` lines for a wire's end labels.

    The label sits just beyond its endpoint, on the far side from the wire, so
    an arrow marker reads as terminating into the text. The anchor is derived
    from the terminal segment's outward direction **in emitted space** (after
    *y_fn*), so it stays correct under the preview's Y-flip; a small outward gap
    clears the wire end / arrow tip.

    ``inner sep=0`` strips the node's default padding (~3.3 pt) so the visible
    gap is exactly ``_WIRE_LABEL_GAP`` (0.1 GU) — matching the canvas, whose
    label clearance (``_WIRE_LABEL_GAP_PX`` = 6 px = 0.1 GU) has no such padding.
    """
    pts = wire.points
    if len(pts) < 2:
        return []
    lines: list[str] = []
    ends = (
        (wire.start_label, pts[0], _first_distinct(pts, from_end=False),
         wire.start_label_placement),
        (wire.end_label, pts[-1], _first_distinct(pts, from_end=True),
         wire.end_label_placement),
    )
    for text, tip, neighbour, placement in ends:
        if not text:
            continue
        ex, ey = tip
        nx, ny = neighbour
        dx = ex - nx
        dy = y_fn(ey) - y_fn(ny)  # outward Y in emitted (post-flip) space
        if placement in ("above", "below"):
            # Tuck the label beside the wire at the endpoint, extending *inward*
            # (back along the terminal segment) so it never crosses the endpoint
            # into a connected rect/circle. box_x / box_y are the ±1 directions
            # the text box extends from the endpoint; the anchor is the opposite
            # corner so a one-gap offset clears the wire and the endpoint.
            if abs(dx) >= abs(dy):
                # Horizontal segment: along-x inward; side is up/down.
                box_x = -1.0 if dx >= 0 else 1.0
                box_y = 1.0 if placement == "above" else -1.0  # emitted +Y = up
            else:
                # Vertical segment: along-y inward; side is left/right
                # (above → left, below → right).
                box_x = -1.0 if placement == "above" else 1.0
                box_y = -1.0 if dy >= 0 else 1.0
            anchor = (
                ("south" if box_y > 0 else "north")
                + " "
                + ("west" if box_x > 0 else "east")
            )
            px = ex + box_x * _WIRE_LABEL_GAP
            py = y_fn(ey) + box_y * _WIRE_LABEL_GAP
        else:
            # Off the end: along the terminal segment's outward direction.
            if abs(dx) >= abs(dy):
                # Horizontal terminal segment: label left/right of the endpoint.
                if dx >= 0:
                    anchor, ox, oy = "west", _WIRE_LABEL_GAP, 0.0
                else:
                    anchor, ox, oy = "east", -_WIRE_LABEL_GAP, 0.0
            else:
                # Vertical terminal segment: label above/below (emitted +Y = up).
                if dy >= 0:
                    anchor, ox, oy = "south", 0.0, _WIRE_LABEL_GAP
                else:
                    anchor, ox, oy = "north", 0.0, -_WIRE_LABEL_GAP
            px = ex + ox
            py = y_fn(ey) + oy
        lines.append(
            rf"\node[anchor={anchor}, inner sep=0] at ({_fmt(px)},{_fmt(py)}) "
            rf"{{{balance_braces(text)}}};"
        )

    # Mid-wire label: centred *over* the wire with an opaque (white) backdrop so
    # the line does not run through the text. Placed at the fractional position.
    if wire.mid_label:
        mx, my = wire_point_at_fraction(pts, wire.mid_label_pos)
        lines.append(
            rf"\node[fill=white, inner sep=1pt] at "
            rf"({_fmt(mx)},{_fmt(y_fn(my))}) {{{balance_braces(wire.mid_label)}}};"
        )
    return lines


# ---------------------------------------------------------------------------
# Drawing annotation rendering
# ---------------------------------------------------------------------------

_FONT_FAMILY_CMD: dict[str, str] = {
    "serif": r"\rmfamily",
    "sans":  r"\sffamily",
    "mono":  r"\ttfamily",
}


def _font_opts_bracket(comp) -> str:  # noqa: ANN001
    r"""Return the font node option as ``[font=...]``, or ``""`` when all-default.

    Shared by :func:`_text_node_line` and :func:`_rect_text_line` (a FontedComponent
    is assumed; default size is 12 pt).
    """
    has_size  = comp.font_size != 12.0
    has_style = comp.font_bold or comp.font_italic or bool(comp.font_family)
    if not (has_size or has_style):
        return ""
    parts: list[str] = []
    if has_size:
        fs = comp.font_size
        leading = round(fs * 1.2, 2)
        leading_str = (
            str(int(leading)) if leading == int(leading)
            else f"{leading:.1f}" if (leading * 10 == int(leading * 10))
            else f"{leading:.2f}"
        )
        parts.append(rf"\fontsize{{{_fmt(fs)}}}{{{leading_str}}}\selectfont")
    if comp.font_bold:
        parts.append(r"\bfseries")
    if comp.font_italic:
        parts.append(r"\itshape")
    family_cmd = _FONT_FAMILY_CMD.get(comp.font_family, "")
    if family_cmd:
        parts.append(family_cmd)
    return r"[font=" + "".join(parts) + "]"


def _text_node_line(comp: "TextNodeComponent", y_fn=lambda y: y) -> str:
    r"""Render a text annotation as \node[...] at (x,y) {text};

    Font size (``font_size``), bold (``font_bold``), italic (``font_italic``),
    and family (``font_family``) are all encoded into the ``font=`` node option
    when any of them is set.
    """
    x, y = comp.position
    # Brace-balance: a stray unmatched ``}`` must not escape the node's {…}
    # argument and inject raw TeX into the document (see balance_braces).
    text = color_label(balance_braces(comp.options), comp.label_color)

    opts = _font_opts_bracket(comp)

    # Negate rotation: stored rotation follows CW-visually convention (matching
    # circuit components on canvas), but TikZ rotate= is CCW (standard math).
    tikz_rotation = (-comp.rotation) % 360
    rotate_opt = f", rotate={tikz_rotation}" if tikz_rotation else ""
    if rotate_opt:
        if opts:
            opts = opts[:-1] + rotate_opt + "]"
        else:
            opts = f"[rotate={tikz_rotation}]"

    return rf"\node{opts} at ({_fmt(x)},{_fmt(y_fn(y))}) {{{text}}};"


def _rect_line(comp: Component, y_fn=lambda y: y) -> str:
    r"""Render a rectangle annotation as \draw[style] (x1,y1) rectangle (x2,y2);

    The draw style (line style, line width, fill) comes from the
    StyledComponent fields.  The second corner is computed from
    ``comp.span_override`` (falling back to ``default_span`` from the registry).
    """
    defn = REGISTRY[comp.kind]
    x1, y1 = comp.position
    so = comp.span_override if comp.span_override is not None else defn.default_span
    dx, dy = so
    x2, y2 = x1 + dx, y1 + dy

    style = compose_style_options(
        fill_color=comp.fill_color,
        fill_opacity=comp.fill_opacity,
        line_width=comp.line_width,
        line_style=comp.line_style,
        line_color=comp.line_color,
    )
    style_arg = f"[{style}]" if style else ""

    return (
        rf"\draw{style_arg} ({_fmt(x1)},{_fmt(y_fn(y1))}) "
        rf"rectangle ({_fmt(x2)},{_fmt(y_fn(y2))});"
    )


def _centered_text_line(comp: Component, y_fn=lambda y: y) -> str | None:
    r"""Render a box annotation's centred text as \node[font=...] at (cx,cy) {text};

    Shared by ``rect`` and ``circle``.  Returns ``None`` when the box has no text
    (``comp.options`` empty) so it emits only its outline (and a text-free rect
    stays byte-identical to the pre-text-feature output). Rectangles can place
    the separate label at any of the bounding box anchors.
    """
    text = comp.options
    if not text:
        return None
    text = color_label(balance_braces(text), comp.label_color)
    x, y, width, height = _box_bounds(comp, y_fn)
    position = comp.label_position if comp.kind == "rect" else "center"
    fx, fy = LABEL_DIRECTIONS[position]
    dx, dy = label_gap_offset(position, comp.label_gap)
    cx, cy = x + width * fx + dx, y - height * fy - dy
    opts = _font_opts_bracket(comp)
    anchor = label_anchor_for(comp.label_anchor, position) if comp.kind == "rect" else "center"
    if anchor != "center":
        font = f", {opts[1:-1]}" if opts else ""
        opts = f"[anchor={anchor}{font}]"
    return rf"\node{opts} at ({_fmt(cx)},{_fmt(cy)}) {{{text}}};"


def _box_bounds(comp: Component, y_fn) -> tuple[float, float, float, float]:
    x, y = comp.position
    dx, dy = comp.span_override or REGISTRY[comp.kind].default_span
    first_y, last_y = y_fn(y), y_fn(y + dy)
    return min(x, x + dx), max(first_y, last_y), abs(dx), abs(last_y - first_y)


def _rectangle_inside_text(comp: RectComponent, y_fn) -> str:
    anchor = comp.rect_text_anchor
    fx, fy = LABEL_DIRECTIONS[anchor]
    x, y, width, height = _box_bounds(comp, y_fn)
    # TikZ's text width excludes both sides of inner sep (TeX pt per cm).
    text_width = max(0.01, width - 2 * RECT_TEXT_PADDING_PT / (72.27 / 2.54))
    align = comp.rect_text_align
    font = _font_opts_bracket(comp)
    opts = [f"anchor={anchor}", f"align={align}", f"text width={_fmt(text_width)}cm",
            f"inner sep={RECT_TEXT_PADDING_PT}pt", "outer sep=0pt"]
    if font:
        opts.append(font[1:-1])
    text = rectangle_lines(comp.rect_text, comp.rect_text_color)
    return "\n  ".join((
        r"\begin{scope}",
        rf"\clip ({_fmt(x)},{_fmt(y)}) rectangle ({_fmt(x + width)},{_fmt(y - height)});",
        rf"\node[{', '.join(opts)}] at ({_fmt(x + width * fx)},{_fmt(y - height * fy)}) {{{text}}};",
        r"\end{scope}",
    ))


def _circle_line(comp: Component, y_fn=lambda y: y) -> str:
    r"""Render a circle/ellipse annotation centred on its bounding box.

    Emits ``\draw[style] (cx,cy) circle (r);`` when the box is square, otherwise
    ``\draw[style] (cx,cy) ellipse (rx and ry);``.  Style (line style, width,
    fill) comes from the StyledComponent fields; the box is ``position`` →
    ``position + (span_override or default_span)``.
    """
    defn = REGISTRY[comp.kind]
    x0, y0 = comp.position
    so = comp.span_override if comp.span_override is not None else defn.default_span
    dx, dy = so
    cx, cy = x0 + dx / 2.0, y0 + dy / 2.0
    rx, ry = abs(dx) / 2.0, abs(dy) / 2.0

    style = compose_style_options(
        fill_color=comp.fill_color,
        fill_opacity=comp.fill_opacity,
        line_width=comp.line_width,
        line_style=comp.line_style,
        line_color=comp.line_color,
    )
    style_arg = f"[{style}]" if style else ""

    if rx == ry:
        shape = rf"circle ({_fmt(rx)})"
    else:
        shape = rf"ellipse ({_fmt(rx)} and {_fmt(ry)})"
    return rf"\draw{style_arg} ({_fmt(cx)},{_fmt(y_fn(cy))}) {shape};"


_BIPOLE_HALF_H_GU = 0.25  # must match canvas/items.py _BIPOLE_HALF_H


def _bipole_node_line(comp: "BipoleComponent", y_fn=lambda y: y) -> str:
    r"""Render a bipole element as \node[draw, minimum width=W, minimum height=H] at (cx,cy) {label};

    The node dimensions are derived from ``span_override`` so the box exactly
    fills the space between the two pin coordinates — resizing the component on
    the canvas directly controls the box size in the output.

    Label text is taken from the ``t=`` slot in ``comp.options``; other slots
    are stored in options but are not rendered on the standalone node.
    """
    defn = REGISTRY[comp.kind]
    x0, y0 = comp.position
    so = comp.span_override if comp.span_override is not None else defn.default_span

    # Span length is invariant under rotation and mirror.
    span_len = math.hypot(so[0], so[1])

    # Terminal offset: rotate, THEN mirror (the canvas's global Flip-X after
    # rotation, as component_pin_positions does). Mirroring first only agrees at
    # 0°/180°; at 90°/270°/45° it put the box a span away from its own pins.
    rdx, rdy = _rotate(so, comp.rotation)
    if comp.mirror:
        rdx = -rdx
    x1, y1 = x0 + rdx, y0 + rdy

    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    height_gu = _BIPOLE_HALF_H_GU * 2  # 0.5 GU = 0.5 cm

    # TikZ rotation is CCW; canvas rotation is CW.
    tikz_rot = (-comp.rotation) % 360
    rotate_opt = f", rotate={tikz_rot}" if tikz_rot else ""

    m = re.search(r'\bt\s*=\s*([^,]+)', comp.options)
    label = color_label(balance_braces(m.group(1).strip()), comp.label_color) if m else ""

    fs = comp.font_size
    leading = round(fs * 1.2, 1)
    leading_str = str(int(leading)) if leading == int(leading) else f"{leading:.1f}"
    fs_str = str(int(fs)) if fs == int(fs) else f"{fs:.1f}"
    font_cmds = rf"\fontsize{{{fs_str}}}{{{leading_str}}}\selectfont"
    if comp.font_bold:
        font_cmds += r"\bfseries"
    if comp.font_italic:
        font_cmds += r"\itshape"
    if comp.font_family in _FONT_FAMILY_CMD:
        font_cmds += _FONT_FAMILY_CMD[comp.font_family]
    font_opt = rf", font={font_cmds}"

    style = compose_style_options(
        fill_color=comp.fill_color,
        fill_opacity=comp.fill_opacity,
        line_width=comp.line_width,
        line_style=comp.line_style,
        line_color=comp.line_color,
    )
    extra_opts = f", {style}" if style else ""

    return (
        rf"\node[draw, minimum width={_fmt(span_len)}cm, "
        rf"minimum height={_fmt(height_gu)}cm{rotate_opt}{font_opt}{extra_opts}] "
        rf"at ({_fmt(cx)},{_fmt(y_fn(cy))}) {{{label}}};"
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _rotate(span: tuple[float, float], rotation: int) -> tuple[float, float]:
    """
    Apply a clockwise rotation of *rotation* degrees to vector *span*, in Qt's
    Y-down coordinate system — the **same** transform as
    ``model.rotate_vector`` / ``component_pin_positions`` (90° multiples exact;
    45° multiples via trig), so the emitted bipole span and the canvas pins agree.

    In Y-down space, CW rotation maps e.g.:
      0°:   (dx, dy)  →  ( dx,  dy)
      90°:  (dx, dy)  →  (-dy,  dx)
      180°: (dx, dy)  →  (-dx, -dy)
      270°: (dx, dy)  →  ( dy, -dx)
    """
    return _rotate_vector(span[0], span[1], rotation)


def _node_text_arg(comp: Component) -> str:
    """The brace-balanced text for a node-style component's trailing ``{…}`` slot
    (``comp.node_text``). Brace-balanced so an unmatched ``}`` cannot escape the
    ``{…}`` group (LaTeX-injection containment, §7.3). Empty string when unset."""
    return color_label(balance_braces(comp.node_text), comp.label_color)


def _label_args(comp: Component) -> str:
    """Return comp.options for the ``to[]`` / ``node[]`` argument.

    Label values containing a comma (e.g. ``v=$\\phi(0,0)$``) or an equals sign
    (e.g. ``l=$v=2$``) are brace-protected so TikZ's pgfkeys parser does not
    mis-split them into bogus keys (§7.3). The options are brace-balanced first so
    an unmatched ``}`` cannot escape the ``to[…]``/``node[…]`` bracket group
    (LaTeX-injection containment)."""
    options = comp.options
    if comp.native and options:
        from app.components import native

        overrides = option_values(", ".join([*comp.native.ctikzset, comp.native.extra_options]))
        controlled = native.captured_keys(comp.kind, comp.document_style)
        options = replace_options(options, {key: None for key in option_values(options)
                                             if key in overrides or key in controlled})
    if "hv " in options:
        options = ", ".join(entry for entry in split_top_level(options)
                            if not entry.strip().startswith(("hv note ", "hv anchor ", "hv winding dot", "hv mutual")))
    return protect_label_values(balance_braces(options))


def _line_width_opt(comp: Component) -> str:
    """``line width=<w>pt`` for a symbol component whose stroke differs from the
    CircuiTikZ default (0.4 pt); empty otherwise. Block components (rect/circle/
    bipole) emit the same unified ``line_width`` through ``compose_style_options``
    in their own draw/node options, so they are skipped here to avoid emitting it
    twice."""
    if isinstance(comp, DrawingComponent) or abs(comp.line_width - 0.4) < 1e-6:
        return ""
    return f"line width={comp.line_width:g}pt"


def _symbol_style_opts(comp: Component, document_style: dict | None = None) -> list[str]:
    """Effective appearance options for a symbol’s own to or node bracket."""
    ls, lc, fc = symbol_style(comp, document_style)
    opts: list[str] = []
    if ls:
        opts.append(ls)
    if lc:
        opts.append(f"color={lc}")
    if fc and getattr(comp, "fill_color", ""):
        opts.append(f"fill={fc}")
    return opts


def _in_main_layer(comp: Component) -> bool:
    return comp.z_order == 0


def _annotation_style_opts(comp: Component, voltage_european: bool,
                           current_european: bool) -> list[str]:
    """Local ``voltage=european`` / ``current=european`` options for a component
    whose options carry a ``v=`` / ``i=`` annotation, when the document uses the
    european style. Applied **per component** (not as a global ``\\ctikzset``) so it
    only restyles the annotation arrow, never the component symbol — Heaviside
    provides separate american/european *symbols* as distinct components."""
    if not (voltage_european or current_european):
        return []
    has_v = has_i = False
    for seg in split_top_level(comp.options):
        key = seg.split("=", 1)[0].strip()
        fam = key.rstrip("^_<>")[:1] if key else ""
        if fam == "v":
            has_v = True
        elif fam == "i":
            has_i = True
    opts: list[str] = []
    local = option_values(comp.options)
    if has_v and voltage_european and "voltage" not in local:
        opts.append("voltage=european")
    if has_i and current_european and "current" not in local:
        opts.append("current=european")
    return opts


def _gate_label_args(comp: Component) -> str:
    r"""Like :func:`_label_args` but for logic-port shapes, which reject the
    bipole ``l=`` quick key.  Any ``l=`` slot is rewritten to ``label=above:{…}``
    (the option CircuiTikZ accepts on a node), placing the label above the gate
    body to match the canvas.  Remaining slots are passed through unchanged."""
    out: list[str] = []
    for seg in split_top_level(balance_braces(comp.options)):
        key, eq, val = seg.partition("=")
        if eq and key.strip() == "l" and val.strip():
            out.append(f"label=above:{{{val.strip()}}}")
        elif seg.strip():
            out.append(seg.strip())
    return protect_label_values(", ".join(out))


def _fmt(value: float) -> str:
    """
    Format a coordinate value per spec §7.3:
    - Integers output without decimal point (e.g. 2, not 2.0).
    - Half-integers output without trailing zero (e.g. 1.5, not 1.50).
    - Other values rounded to 2 decimal places.
    """
    # Check if it's an integer value.
    if value == int(value):
        return str(int(value))
    # Check if it's a half-integer (multiple of 0.5).
    doubled = value * 2
    if doubled == int(doubled):
        # Format with one decimal place, no trailing zero needed.
        return f"{value:.1f}"
    # General case: 2 decimal places.
    return f"{value:.2f}"
