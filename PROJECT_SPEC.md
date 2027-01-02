# Heaviside — Specification

**Version:** 0.7  
**Status:** Draft (alpha — interfaces, file format, and architecture may change)  
**Author:** Wes H.

**Related specifications:** focused per-feature specs live in [`spec/`](spec/)
and are indexed in [`spec/README.md`](spec/README.md). This document remains the
master; the feature specs expand on sections referenced inline (e.g. §5.5 →
[`spec/component-pipeline.md`](spec/component-pipeline.md)).

---

## Contents

- [0. Spec Maintenance (Mandatory)](#0-spec-maintenance-mandatory)
- [1. Purpose and Scope](#1-purpose-and-scope)
- [2. Glossary](#2-glossary)
- [3. Grid and Coordinate System](#3-grid-and-coordinate-system)
- [4. Data Model](#4-data-model)
- [5. Component Registry and Painting](#5-component-registry-and-painting)
- [6. Canvas Behavior](#6-canvas-behavior)
- [7. Code Generation](#7-code-generation)
- [8. Preview and Export](#8-preview-and-export)
- [9. File Format](#9-file-format)
- [10. UI Layout](#10-ui-layout)
- [11. Project Structure](#11-project-structure)
- [12. Package Management and Development Environment](#12-package-management-and-development-environment)
- [13. Test Specification and Acceptance Criteria](#13-test-specification-and-acceptance-criteria)
- [14. Out of Scope (v1)](#14-out-of-scope-v1)

---

## 0. Spec Maintenance (Mandatory)

**This specification is a living document and must stay in sync with the implementation at all times.**

Whenever a feature is **added, changed, or removed** — by a human or an AI agent — the same change set MUST also update this specification so that the spec always describes the software as it actually behaves. A change is not complete until the spec reflects it. Specifically:

- **Adding a feature:** document its behavior in the relevant section(s) (data model, canvas behavior, code generation, UI, etc.), add or update any affected invariants, commands, keyboard shortcuts, and acceptance criteria, and add corresponding test entries in Section 13.
- **Changing a feature:** edit every section that describes the old behavior so no stale description remains. Search the whole document for affected terms.
- **Removing a feature:** delete its description (do not leave orphaned references) and move it to Section 14 (Out of Scope) if it is deferred rather than abandoned.
- **Version bump:** increment the spec **Version** field for any substantive behavioral change, and note new behavior under the appropriate section. Keep the spec **Version** aligned with the project version carried in `pyproject.toml`, `heaviside.spec`, and `CHANGELOG.md` (see `docs/releasing.md`).
- **Changelog:** record user-facing additions, changes, fixes, and removals under the `## [Unreleased]` heading in `CHANGELOG.md` in the same change set.

AI agents working on this project are explicitly required to follow this rule on every task that touches behavior. If a requested change would make the code and spec disagree, update both in the same change; if that is not possible, flag the discrepancy rather than silently letting them diverge. (Process notes for implementing this project with an AI assistant live in [`docs/ai-development.md`](docs/ai-development.md), separate from this behavior specification.)

---

## 1. Purpose and Scope

This document specifies a graphical editor for creating publication-quality circuit diagrams that output valid CircuiTikZ LaTeX markup. The tool targets researchers and engineers who author documents in LaTeX or LyX and require schematics with typeset mathematical annotations (e.g., component labels containing equations).

### 1.1 Goals

- Provide a grid-disciplined, fixed-component-size canvas for schematic entry
- Emit clean, human-readable CircuiTikZ source as the primary output format
- Support lossless save/load via a JSON schematic format
- Support arbitrary CircuiTikZ options strings on components (e.g. labels, colors, styles)
- Provide a rendered PDF preview of the current schematic
- Support wire-to-wire connectivity with automatic junction (connection) dots
- Be extensible: adding a new component type requires adding one registry entry and one `ComponentItem` subclass

### 1.2 Non-Goals (v1)

- Netlist export or circuit simulation
- PCB layout or component footprints
- SPICE integration
- LyX/LaTeX editor plugin or inset integration
- Round-trip parsing of existing CircuiTikZ source into the visual canvas
- Arbitrary free-rotation (components orient in **45° increments** only: 0°, 45°, …, 315°)
- Hierarchical or multi-sheet schematics
- Bus wiring

---

## 2. Glossary

| Term | Definition |
|------|------------|
| **Grid unit (GU)** | The fundamental spatial unit of the canvas. 1 GU = 1 CircuiTikZ coordinate unit. All coordinates, component positions, and wire endpoints are integer multiples of 0.25 GU (the minor grid, §3.1). |
| **Component** | A placed instance of a component type on the canvas (e.g., a specific resistor at a specific location). |
| **ComponentDef** | A static definition of a component type: its CircuiTikZ keyword, bounding box, pin locations, and label slots. Lives in the component registry. |
| **ComponentItem** | A `QGraphicsItem` subclass responsible for painting one component type on the canvas using `QPainter`. One subclass per component type. |
| **Pin** | A named connection point on a component, located at a fixed offset from the component origin (every pin offset is a multiple of 0.25 GU). Its absolute position is on the 0.25 GU grid whenever the component is. |
| **Wire** | A polyline connecting pins, other wires, and/or open grid points. Segments are horizontal, vertical, or 45° — Manhattan routing by default, La Plata (45°) when that style is selected (§6.4). |
| **Junction** | A coordinate where wires/pins are electrically tied together such that a connection must be marked — defined by the degree rule in §6.4. Rendered as a solid dot on the canvas and emitted as `\node[circ]` in the output. |
| **Open endpoint** | A wire endpoint that does not coincide with any *connecting* component pin. Rendered as an open circle on the canvas and emitted as `\node[ocirc]` in the output. Interior wire vertices are never open endpoints. A voltage annotation (`open`) pin does not connect, so a wire ending on one is still open (see `NON_CONNECTING_KINDS`). |
| **Options string** | A raw CircuiTikZ option string stored on a component, passed verbatim into the `to[]` or `node[]` *bracket* (e.g. `l=$R_1$, v=$V_s$, color=red`). Replaces the former per-slot label dict. For a **node-style** component the trailing `{…}` text is a separate field — see **Node text**. |
| **Node text** | The text in the trailing `{…}` of a node-style component's emitted node — a multi-terminal `(x,y) node[…] {TEXT}` in the shared `\draw`, or a single-terminal `\node[…] at (x,y) {TEXT};` standalone command (`Component.node_text`), e.g. a transistor's `$Q_1$` or a power rail's `$V_{cc}$`. Distinct from the options string (the `[…]` bracket). Meaningful only for node-style kinds (`is_node_style`); path-style `to[…]` components and drawing annotations ignore it. |
| **Node side** | A **single-terminal** node's placement keyword (`Component.node_side`: `""`/`left`/`right`/`above`/`below`), emitted as a TikZ placement key in the `node[…]` bracket so the symbol sits on that side of its coordinate (`left` ⇒ `anchor=east`). The user picks it in the inspector **Placement** dropdown; it makes an inversion bubble (`ocirc`/`notcirc`) tangent to a gate input/output. Default `""` = centred. Meaningful only for single-terminal node kinds (`is_single_terminal_node`). |
| **Schematic** | The complete logical description of a circuit: a list of components, a list of wires, and metadata. |
| **Registry** | The global static dictionary mapping CircuiTikZ keywords to `ComponentDef` objects. |
| **Origin** | The canvas coordinate (0, 0), located at the top-left of the canvas grid. Y increases downward, consistent with Qt's coordinate system. |
| **GRID_PX** | The number of screen pixels per grid unit at 1:1 zoom. All `QPainter` drawing coordinates are expressed as multiples of this constant. |

---

## 3. Grid and Coordinate System

### 3.1 Grid Definition

- The canvas grid has spacing of **1.0 GU**.
- All component placements, wire vertices, and junctions snap to **0.25 GU** increments — the *minor grid* (`SNAP_GU = 0.25`). This lets components be centred a quarter-cell off the half-grid (e.g. the IGFET MOSFET, whose body does not sit on the half-grid) while every connected wire stays grid-valid in any direction; arrow keys nudge one minor cell (0.25 GU). **One snapping exception:** a single-point **terminal marker** (a junction/inversion dot) snaps to the **union of the 0.25 GU grid and the connection points** (component pins + wire vertices/segments, off-grid included) — whichever is **nearest** the cursor (ties to the pin). So it still snaps to the grid everywhere it isn't near a connection point, but where the cursor is closest to an **off-grid** pin it lands exactly on that pin (the dot is meant to sit *on* a connection point, and the library's symbols / scaled gates carry off-grid pins, §5.4). This holds both while **placing** (`SchematicScene._place_target`) and while **dragging** a lone marker (the move handler and `commit_component_drag` use `_marker_drag_snap`); `_marker_drop_position` computes the union via `wire_snap_target` vs. the nearest grid node. The dragged marker's **own** pins are excluded from the magnet (the schematic still holds it at its pre-drag position during the gesture, which would otherwise pin it back to where it started). A pure grid snap made off-grid pins unreachable (the dense grid pull dominated the small pin magnet); a pure free-float lost the grid; the union is the wanted behaviour. `place_component` keeps a terminal marker's snapped (possibly off-grid) position rather than re-snapping to the grid. Every other kind (and a multi-component group drag) snaps to the grid only.
- **Off-grid pins & pin-axis alignment (one exception).** A scaled logic gate's pins — and the manual library's native anchors generally (§5.4) — sit at the true anchor (`base × scale`), usually off the 0.25 GU grid. A wire endpoint may rest off-grid when it coincides with such a pin (the magnet snaps it there, §6.4); the Manhattan corner routing into it may carry the pin's off-grid coordinate. **Beyond the pin itself, a wire end may also sit off-grid when it is *collinear* with any pin:** each pin's off-grid x and y act as an *artificial grid line* extending across the canvas, so an end (or routing corner) can align to a pin's column/row without landing on the pin. When resolving a wire end the scene snaps each axis to the **nearer** of the 0.25 GU grid or any pin's off-grid axis line (`_all_offgrid_pin_axes` / `_axis_snap`; the magnet still wins when the cursor is closer to an actual pin/wire than to a line — `_resolve_wire_end`). This applies both while **drawing** a wire and while **dragging** a wire vertex/junction (preview and commit share `_resolve_wire_end`, so they agree). Validation therefore allows an off-grid wire coordinate when it lies on one of the off-grid pin's **lines**: its **axis** (the same off-grid x, or the same off-grid y — the Manhattan lead), **or** its **45° diagonal** (the same `x − y` or `x + y` — the La Plata lead off a 45°-rotated / off-grid pin, §6.4); any other off-grid value is still an error. When an end snaps to a pin **axis** line, a faint **alignment guide** (a full-span dashed line in the selection colour) is drawn through that pin (`AlignmentGuideItem`, `_show_guides`) so it is clear *why* the end went off-grid; it clears when the cursor leaves every pin axis or the gesture ends. Interior wire geometry stays on the grid otherwise.
- The grid is rendered as a **dotted lattice** in the canvas background (a dot at each grid intersection rather than full ruled lines, so the grid orients the eye without competing with the schematic ink). The integer-GU intersections carry slightly larger/stronger dots; the 0.25 GU minor intersections get small faint dots that are drawn **only when zoomed in far enough** to read as distinct (skipped when the on-screen cell is too small, keeping zoomed-out views clean and cheap). Dots are stroked at a constant **device** size (a round-cap pen, drawn with world-matrix disabled) so they stay crisp and small at every zoom level instead of scaling with the view transform.
- Proximity radii for snapping/grabbing (`PIN_SNAP_GU` = 0.125, `VERTEX_HIT_GU` / `PIN_GRAB_GU` = 0.15) are kept below half the 0.25 spacing so a click is never ambiguous between adjacent nodes.

### 3.2 Coordinate Convention

- X increases to the right.
- Y increases downward (Qt native convention).
- Component position is defined as the location of its **origin pin** (the `in` or leftmost pin for two-terminal devices) in grid coordinates.
- All pin offsets in `ComponentDef` are relative to the component origin, before rotation is applied.

### 3.3 Rotation

- Rotation is restricted to **0°, 90°, 180°, 270°** (multiples of 90°).
- Rotation is applied about the component origin pin.
- Pin positions are rotated accordingly at placement time.
- CircuiTikZ direction keywords (`right`, `up`, `left`, `down`) are derived from the rotation angle at code generation time.

### 3.4 Zoom and Pan

- The canvas supports continuous zoom via scroll wheel and pinch gesture.
- Pan via middle-mouse drag or spacebar + left-mouse drag.
- A "fit to schematic" action (`Ctrl+0`) zooms to show all placed components with a fixed margin. It frames the union of the **visible** items' scene bounds, **not** `QGraphicsScene.itemsBoundingRect()` — the latter includes invisible/empty helper items pinned at the scene origin (hidden inline label editors, empty wire-label items), which would inflate the rect from `(0,0)` to a schematic placed far from the origin and zoom the view way out (regression `test_view_fit_ignores_origin_helper_items`). Opening a schematic from disk (**File → Open**) runs the same fit automatically so the loaded circuit is framed in the view (deferred one event-loop tick so the viewport has its final size before `fitInView` runs).
- Zoom does not affect grid unit size or snap behavior — those remain in schematic coordinates.

---

## 4. Data Model

All persistent state is represented by plain Python dataclasses. The UI layer holds no schematic state independently; it derives all display from the model.

### 4.1 `ComponentDef`

Defined once per component type in the registry. Never instantiated per placed component.

```python
@dataclass(frozen=True)
class PinDef:
    name: str                        # e.g. "in", "out", "plus", "minus"
    offset: tuple[float, float]      # (dx, dy) from component origin, in GU

@dataclass(frozen=True)
class ComponentDef:
    kind: str                        # CircuiTikZ keyword, e.g. "R", "C", "op amp"
    display_name: str                # Human-readable, e.g. "Resistor"
    category: str                    # palette group, e.g. "Resistors", "Diodes", "Transistors"
    bbox: tuple[float, float, float, float]  # (x0, y0, x1, y1) relative to origin, in GU
    pins: list[PinDef]
    label_slots: list[str]           # valid slot names for this kind, shown as UI hint
    tikz_keyword: str                # CircuiTikZ node/path keyword
    default_span: tuple[float, float]  # (dx, dy) from origin to terminal pin, in GU
    resizable: bool = False          # True → terminal pin drag handle shown at instance
    component_class: type = Component  # Component subclass to instantiate for placed instances
```

`component_class` defaults to `Component` on the dataclass, but the library (`components/library.py`) and custom components (`components/custom.py`) set it to **`SymbolComponent`** for every CircuiTikZ symbol, including diodes and MOSFETs (whose `filled`/`body_diode` are generic `variants`, §5.4) — a `Component` that also carries the `StyledComponent` appearance fields (§4.2, §7.8). It is overridden for the bespoke drawing kinds that carry extra per-instance state: `TextNodeComponent` for `text_node`, `RectComponent` for `rect`, `CircleComponent` for `circle`, `BipoleComponent` for `bipole`. All of the last group extend the `DrawingComponent` base and compose capability mixins (`FontedComponent`, `StyledComponent`) for font and fill/border state respectively (`text_node` is font-only; `rect`, `circle`, and `bipole` carry both). The deserializer in `schematic/io.py` uses this pointer to construct the correct subclass without a type-discriminator field in the JSON.

### 4.2 `Component` hierarchy

One instance per placed component. `Component` is the base; subclasses add kind-specific fields.

```python
@dataclass
class Component:                        # circuit components (R, C, L, op amp, …)
    id: str                             # UUID, assigned at placement
    kind: str                           # Must exist as key in REGISTRY
    position: tuple[float, float]       # (x, y) of origin pin in schematic coordinates
    rotation: int                       # a 45° multiple: 0, 45, 90, …, 315 degrees
    options: str                        # raw CircuiTikZ option string, e.g. "l=$R_1$, v=$V_s$"
    mirror: bool = False                # global horizontal mirror, applied after rotation (§7 Mirror)
    mirror_v: bool = False              # user's vertical mirror, folded into mirror/rotation (§6.5; format 0.12)
    label_offset: tuple[float, float] | None = None  # legacy; persisted but no longer affects display (§5.8)
    span_override: tuple[float, float] | None = None  # custom span for resizable components
    variants: dict[str, bool] = field(default_factory=dict)  # active boolean variants (§5.4)
    line_width: float = 0.4             # UNIFIED stroke/outline width (pt) for every drawable kind —
                                        #   circuit-symbol stroke AND block-component (rect/circle/bipole)
                                        #   outline. One field on the base (a defaulted mixin field can't
                                        #   precede the required base fields); there is no border_width.
                                        #   Canvas scales by line_width/0.4; codegen emits `line width=<w>pt`
                                        #   (symbols via _line_width_opt, blocks via compose_style_options).
    z_order: int = 0                    # layer (front/back), shared by EVERY component and wire.
                                        #   <0 behind / >0 in front of the z=0 circuit baseline. Maps to the
                                        #   canvas setZValue; in LaTeX a z≠0 component is emitted in its own
                                        #   \draw before/after the main block (§7.6). Persisted only when ≠ 0.
    scale: float = 1.0                  # LOGIC GATES ONLY (kinds whose CircuiTikZ keyword ends in " port").
                                        #   Uniform body multiplier about the `out` pin; pins sit at the true
                                        #   scaled anchor (base × scale, generally off-grid; no leads — §5.4).
                                        #   Gates default to 1.0 (full size) at placement, like other kinds. Persisted
                                        #   only when ≠ 1.0; absent → 1.0 (back-compat).

# Diodes and MOSFETs are plain Components: their `filled` / `body_diode` toggles
# are generic `variants` entries (the kind declares them in definitions.json).

@dataclass
class DrawingComponent(Component):      # marker base for text_node, rect, circle, bipole
    pass                                # no extra fields — z_order now lives on Component;
                                        # routes these kinds through the drawing-annotation paths

# Capability mixins — standalone dataclasses, never instantiated alone.
# CRITICAL: concrete classes must list mixins BEFORE DrawingComponent, or
# dataclass reverse-MRO field ordering raises "non-default argument follows
# default argument" at import.
@dataclass
class FontedComponent:                  # mixed into text_node, rect, circle, and bipole
    font_size: float = 12.0             # points; emitted as \fontsize{N} in LaTeX
    font_bold: bool = False             # \bfseries
    font_italic: bool = False           # \itshape
    font_family: str = ""               # "" = default, "serif"/"sans"/"mono"

@dataclass
class StyledComponent:                  # mixed into rect, circle, bipole, and SymbolComponent
    fill_color: str = ""                # TikZ fill color, e.g. "yellow!20"; "" = transparent
    line_style: str = ""                # raw TikZ line-style tokens, e.g. "dashed"; "" = solid
    line_color: str = ""                # outline colour: draw=<c> on blocks, \draw[<c>] on symbols; "" = default ink (format 0.12)
    # outline WIDTH is the unified Component.line_width (shared with symbols) — no separate field

@dataclass
class TextNodeComponent(FontedComponent, DrawingComponent):
    pass

@dataclass
class RectComponent(FontedComponent, StyledComponent, DrawingComponent):  # span_override = (w,h)
    wire_connections: bool = False      # opt-in block-diagram edge wiring (format 0.12; legacy files → True)
                                        # options holds the centred text label

@dataclass
class CircleComponent(FontedComponent, StyledComponent, DrawingComponent):  # span_override = (w,h)
    wire_connections: bool = False      # as rect; when on, only N/S/E/W connect (a sibling, not a subclass)

@dataclass
class BipoleComponent(FontedComponent, StyledComponent, DrawingComponent):
    font_size: float = 7.0              # override: smaller box default

@dataclass
class SymbolComponent(StyledComponent, Component):   # every CircuiTikZ library / custom symbol
    pass                                # carries fill_color / line_style / line_color (format 0.13);
                                        # which of them apply is decided by components/shapes.py (§7.8)
```

`label_offset` is a **legacy** field. Labels now auto-place on their conventional sides and are not draggable (§5.8), so `label_offset` no longer affects display. It is still round-tripped in the file format (a two-element JSON array; absent or `null` loads as `None`) and set by `MoveOptionsLabelCommand` for back-compat, but the canvas ignores it.

### 4.3 `Wire`

```python
@dataclass
class Wire:
    id: str                          # UUID
    points: list[tuple[float, float]]  # Ordered Manhattan path vertices, in schematic coords
    line_style: str = ""             # raw TikZ line-style tokens (e.g. "dashed"); "" = solid
    line_width: float = 0.4          # pt (TikZ default 0.4); drawn proportionally on canvas
    no_junction_dots: bool = False   # exclude this wire from junction-dot placement (§6.4)
    no_termination_dots: bool = False  # suppress open-circle terminals at this wire's free ends (§6.4)
    hop_mode: str = ""               # per-wire line-hop override: ""/"never"/"always" (§6.4)
    start_marker: str = ""           # custom decoration at points[0]; "" = none (see WIRE_MARKER_KINDS)
    end_marker: str = ""             # custom decoration at points[-1]; "" = none (see WIRE_MARKER_KINDS)
    start_label: str = ""            # text/math label just beyond points[0]; "" = none
    end_label: str = ""              # text/math label just beyond points[-1]; "" = none
    start_label_placement: str = ""  # "" = off-end, "above", "below" (start label)
    end_label_placement: str = ""    # "" = off-end, "above", "below" (end label)
    mid_label: str = ""              # text/math label drawn over the wire (solid bg); "" = none
    mid_label_pos: float = 0.5       # mid_label position as a fraction of arc-length (0..1)
    z_order: int = 0                 # layer (front/back) + hop priority at a crossing (§6.4)
    # All vertices lie on 0.25 GU boundaries
    # All consecutive segment pairs are strictly horizontal or vertical
    # The point list is kept minimal: no consecutive duplicates and no
    # redundant collinear interior vertices (see §6.4 "Wire Simplification")
```

`no_junction_dots` flags a wire as an *annotation* rather than a real electrical connection: when set, the wire is skipped entirely by `junction_points()` (§6.4), so the solid `circ` dots it would otherwise create (where it meets other wires/pins) are suppressed — other wires/pins at the same coordinate still count, so a dot they independently justify is unaffected. Useful e.g. for leads into a voltage annotation. It does not change connectivity for code generation otherwise.

`no_termination_dots` likewise excludes the wire from `open_endpoints()` (§6.4), suppressing the `ocirc` open-circle markers at the wire's own dangling ends. It still counts toward *other* wires' connection detection (an endpoint of another wire landing on it stays connected), so only this wire's free ends lose their terminals. The **drag-time** open-circle preview (`DragController.update_ocirc_preview`) applies the *same* opt-outs as `open_endpoints()` — `no_termination_dots` and a custom end marker both suppress the auto terminal — so dragging any component/wire never resurrects a suppressed terminal.

`hop_mode` is a per-wire override of line-hop behaviour (§6.4 "Line-hops"), one of `WIRE_HOP_MODES = ("", "never", "always")`: `""` (**default**) follows the global line-hops preference (§10.8) and the `z_order` priority; `"never"` means this wire never draws a hop bump but **may still be hopped over** by a crossing wire; `"always"` means it always hops at its crossings, overriding both the global preference and `z_order`. Independent of the dot-suppression flags; connectivity is unaffected. Edited from the inspector as a tri-state checkbox (§10.3).

**Custom endpoint markers.** `start_marker` (at `points[0]`) and `end_marker` (at `points[-1]`) place a *user-chosen* decoration at a wire end — distinct from the topology-derived `circ`/`ocirc` dots above. The valid kinds are listed in `WIRE_MARKER_KINDS`: `""` (none), `"arrow"` (filled `Latex` tip), `"stealth"` (sharp filled `Stealth` tip), `"open"` (outlined `Latex[open]` tip), and `"bar"` (a perpendicular `Bar` terminal). All exist primarily to draw **block diagrams**, and each end chooses independently. A marker is the user's explicit choice, so an end bearing one is **excluded from `open_endpoints()`** — the marker replaces the automatic open-circle terminal at that specific end (the other end is unaffected, and the marked end still counts as a connection for other wires). Markers do not interact with `junction_points()`. The arrow tips come from TikZ's `arrows.meta` library, which the export pipeline loads (§8.4).

**Endpoint labels.** `start_label` (beyond `points[0]`) and `end_label` (beyond `points[-1]`) place a text/math caption at a wire end — e.g. an arrow marker terminating *into* `$y(t)$`. Each is a raw LaTeX fragment (same convention as a text annotation's content): `$…$` typesets as math, plain text renders verbatim. **Label placement.** Each endpoint label has an independent placement — `start_label_placement` / `end_label_placement` ∈ `WIRE_LABEL_PLACEMENTS` = `("", "above", "below")` — controlling where it sits relative to the endpoint:
- `""` (default) — *off the end*: on the far side of the endpoint along the terminal segment, with a small gap (`_WIRE_LABEL_GAP` ≈ 0.1 GU) clearing the wire end / arrow tip. The anchor is derived from the terminal segment's outward direction *in emitted (post-Y-flip) space*, so it stays on the correct side under the preview flip (horizontal segment → `west`/`east`; vertical → `south`/`north`).
- `"above"` / `"below"` — tuck the label **beside the wire at the endpoint**, extending *inward* (back along the terminal segment) so its outward edge sits one gap inside the endpoint and it **never crosses the endpoint** into a connected rect/circle; it is also offset one gap to the side so it **never overlaps the wire**. The side depends on the terminal segment's orientation: a **horizontal** segment reads literally — `"above"` = above the wire, `"below"` = below; a **vertical** segment reads as **left**/**right** — `"above"` = left of the wire, `"below"` = right. Emitted as a *corner* anchor (`south east`/`south west`/`north east`/`north west`) placed one gap inward-and-aside of the endpoint, so the box grows away from both the endpoint and the wire.

`"above"`/`"below"` exist so a label on a wire meeting a **block-diagram shape** (rect/circle) — where the off-end direction points *into* the shape — sits cleanly beside the wire without overlapping the shape or the line. Labels are orthogonal to markers and to the automatic dots — they do **not** suppress an `ocirc` (a labelled open terminal is allowed; the arrow marker, if present, is what suppresses it). In the LaTeX output each non-empty label is a `\node[anchor=…, inner sep=0] at (x,y) {…};` whose anchor is set per the placement above. `inner sep=0` strips the node's default ~3.3 pt padding so the visible gap equals the 0.1 GU offset and matches the canvas (whose label clearance has no padding). On the canvas the label is typeset math (via the shared async `render_async` path, §8.4) positioned just beyond the endpoint. **Double-clicking a rendered label** opens an in-place editor — the shared `LabelTextItem` (`QGraphicsTextItem`) pre-filled with the raw LaTeX fragment, positioned at the label; **Enter** or focus-loss commits via `set_wire_start_label`/`set_wire_end_label`, **Escape** cancels, mirroring component-label editing (§5.8). The display label is hidden while editing and restored when editing ends (commit *or* cancel, via `LabelTextItem`'s end-callback). A label can also be **started from a bare endpoint**: double-clicking *any* wire endpoint (no label yet) — free **or connected to a component pin / drawing element** — opens the same editor for that end (§6.4), so no inspector trip is needed to add one.

**Layer / hop priority.** `z_order` layers the wire exactly like `Component.z_order` (positive = front, negative = behind, 0 = default) and additionally decides **which wire hops** where two wires cross without connecting: the higher-`z_order` wire arcs over the other (ties broken by position in the wire list). See §6.4 "Line-hops". On the canvas it maps to the wire item's `setZValue`; in the LaTeX output a `z_order < 0` wire is emitted before the main `\draw` block (behind) and a `z_order > 0` wire after it (in front), interleaved with re-layered components by z-order; `z_order == 0` wires stay in the shared `\draw` path (§7.6).

**Mid-wire label.** `mid_label` is a text/math caption drawn **over** the wire — centred on the wire at the fractional arc-length position `mid_label_pos` ∈ [0, 1] (`wire_point_at_fraction`), with an **opaque (white) backdrop** so the line does not run through the text. Same LaTeX-fragment convention as the endpoint labels. Use for captioning a signal/bus mid-run. It is **draggable along the wire** on the canvas: pressing the rendered label and dragging projects the cursor onto the polyline (`wire_fraction_at_point`) and, on release, commits the new fractional position via `set_wire_mid_label_pos` (`SetWireMidLabelPosCommand`); the position is a fraction of arc-length, so it survives reshaping the wire. Double-clicking the label opens the same in-place editor (`begin_label_edit("mid")`). A mid-label is added through the inspector's **Middle** field (it appears at the midpoint), then dragged/edited on the canvas. In the LaTeX output it is a `\node[fill=white, inner sep=1pt] at (x,y) {…};` emitted after the wire draw so it paints on top.

`line_style` / `line_width` / `no_junction_dots` / `no_termination_dots` / `hop_mode` / `start_marker` / `end_marker` / `start_label` / `end_label` / `start_label_placement` / `end_label_placement` / `mid_label` / `mid_label_pos` / `z_order` are edited via the wire property inspector (§10.3) and the canvas, and are undoable (`SetWireLineStyleCommand` / `SetWireLineWidthCommand` / `SetWireNoJunctionDotsCommand` / `SetWireNoTerminationDotsCommand` / `SetWireHopModeCommand` / `SetWireStartMarkerCommand` / `SetWireEndMarkerCommand` / `SetWireStartLabelCommand` / `SetWireEndLabelCommand` / `SetWireStartLabelPlacementCommand` / `SetWireEndLabelPlacementCommand` / `SetWireMidLabelCommand` / `SetWireMidLabelPosCommand` / `SetWireZOrderCommand`). All are persisted only when non-default, so plain wires' JSON is unchanged; old files without them load as solid / 0.4 pt / no markers. On the canvas the pen width is proportional (`LINE_W × line_width/0.4`, so the 0.4 pt default renders at `LINE_W` — the CircuiTikZ-matched thin weight, ≈0.84 px at 1:1), and endpoint markers render at the wire ends as on-canvas approximations of their export tips (filled/concave/outlined triangles, or a bar). In the LaTeX output a wire that has a non-default style **or** an endpoint marker is emitted as its own `\draw[<spec>] (…) -- (…);` statement (default wires stay in the shared `\draw` path); the arrow spec (an `arrows.meta` form such as `-{Latex}`, `{Latex}-`, or `{Stealth}-{Latex}`) leads the option list, followed by any style options. See §8.

**Connectivity.** Wires connect to component pins, to other wires, and to bare
grid points purely by **coincident coordinates** — there is no explicit
endpoint-reference field. Two wires are electrically joined wherever they share
a vertex coordinate, and a wire is connected to a pin when one of its vertices
equals that pin's coordinate. Connection (junction) dots are derived from this
geometry, not stored (see §6.4 "Junctions and segment splitting" and §7.6).

### 4.4 `Schematic`

The root document object.

```python
@dataclass
class Schematic:
    version: str                     # File-format version (§9.4), e.g. "0.4"; normalised on save
    name: str                        # User-visible schematic name
    components: list[Component]
    wires: list[Wire]
    metadata: dict[str, Any]         # Arbitrary key-value store for future use
    voltage_style: str = "american"  # document voltage-label style: "american"/"european" (§7.2)
    current_style: str = "american"  # document current-label style: "american"/"european" (§7.2)
    symbol_style: dict[str, str] = {}  # document symbol style per family (§5.4): {"resistors":…,"inductors":…}; empty = american
    siunitx: bool = True             # load siunitx via CircuiTikZ for unit macros in labels; default on (§7.2/§8.3)
    preamble: str = ""               # free-form LaTeX spliced into the document preamble (§7.2/§8.3)
    custom_components: dict[str, CustomComponentSpec] = {}  # user-defined custom components (§5.10), keyed by kind
```

Document-level **symbol style** (`symbol_style`) switches whole
CircuiTikZ *families* at once — `library.STYLE_AXES` defines the axes: **resistors**
(american/european) and **inductors** (american/cute/european, also driving
transformers). American/european/cute symbol variants are this per-document style
axis, **not** separate kinds: the generator auto-detects which components respond to
each axis (rendering under the axis's `\ctikzset` and keeping the geometry where it
changes), stores the per-style geometry under `geometry_key(kind):<value>`, and tags
the component `style_axis`. The canvas appends the document style for a tagged
component (`items._geometry_kind`), codegen emits the matching global `\ctikzset`
(only when a component of that family is placed), and the map is saved in the `.hv`
`config` (absent → all-american). Edited in the Document tab; the section shows
whenever the library declares any style axis (it always does).

Document-level `voltage_style` / `current_style` (`LABEL_STYLES = ("american",
"european")`) select the CircuiTikZ arrow convention for `v=`/`i=` labels for the
whole figure; they are edited in the inspector's **Document** tab (§10.3/§10.9)
and saved in the `.hv` `config` object (§9.2). Codegen applies the european
convention as a **local** `voltage=european` / `current=european` option on each
component that carries a `v=` / `i=` annotation — **not** a global `\ctikzset`,
which also restyles some component *symbols*. Because Heaviside provides separate
american/european *symbols* as distinct components, the convention must only
affect the annotation arrows (§7.2).

Document-level **preamble settings** travel with the same `config` object.
`siunitx` (**default on**) adds the option to CircuiTikZ's own option list
(`\usepackage[american,siunitx]{circuitikz}`) so unit macros — `\qty{10}{\ohm}`,
`\unit{\ampere}` — work in any label; this is how CircuiTikZ integrates siunitx
(loading it that way rather than as a separate `\usepackage`). It defaults on
because siunitx is cheap to load and most schematics use units at some point, so
a new document supports `\qty` out of the box; a pre-0.5 file (no `siunitx` key)
also loads with it on. `preamble`
(default `""`) is free-form LaTeX spliced **verbatim** into the document preamble,
just before `\begin{document}` and after the fixed packages so it can override
them — the escape hatch for packages, macros, colours, or `\ctikzset` the
inspector has no dedicated control for. Both are edited in the **Document** tab
(§10.3) and applied to the preview and every export (§8.3/§8.5). As raw LaTeX
from the `.hv` file they carry the same trust as label text and are defended by
the same `-no-shell-escape` compile (§8.4).

**On-canvas labels.** The canvas typesets labels through a separate, isolated
renderer (`app/preview/mathrender.py`, §5.8) — not the pdflatex preview — so a
`\qty{10}{\ohm}` label would render *nothing* unless siunitx is loaded there too.
The `siunitx` flag is therefore mirrored into that renderer
(`mathrender.set_label_preamble`, driven by `SchematicScene.sync_label_preamble`
on document load and on a live toggle, followed by a `retypeset_labels`). The
result is consistent with export: siunitx **off** → `\qty` renders nothing on
canvas *and* fails to export; **on** → it renders in both. The free-form
`preamble` is **not** forwarded to the canvas renderer — it may contain
circuitikz-only commands (`\ctikzset`, the circuitikz package option form) that
the bare label document cannot compile, which would blank *every* label — so a
`\newcommand` defined there shows in the export but not on canvas (only the
LaTeX label engine is affected; the ziamath fallback cannot load siunitx at all).

### 4.5 Invariants

The following must hold at all times for a valid schematic:

1. All `Component.kind` values exist as keys in `REGISTRY`.
2. All `Component.rotation` values are a 45° multiple (`{0, 45, 90, 135, 180, 225, 270, 315}`). A 45° orientation puts the component's pins off the 0.25 grid, reached by the wire magnet / pin-axis alignment (§3.1).
3. All `Wire.points` vertices lie on 0.25 GU boundaries (the minor grid, §3.1) — **except** an off-grid coordinate that lies on one of an off-grid component pin's **lines**: its axis (the same off-grid x or y — a scaled gate's terminal, or a Manhattan corner collinear with it) or its 45° diagonal (the same `x − y` or `x + y` — a La Plata lead off a 45°-rotated / off-grid pin, §6.4). Otherwise, because every pin offset is a multiple of 0.25 and components snap to the 0.25 grid, a wire endpoint that follows a moved pin stays on grid.
4. Every wire segment is horizontal, vertical, or exactly 45° (`|dx| == |dy|`) — Manhattan or La Plata routing (§6.4); any other slant is invalid.
5. No two components share the same `id`; no two wires share the same `id`.
6. Every wire has **at least two points** (`len(points) ≥ 2`) — enforced by
   `validate()` (and therefore rejected on load, §9.3). A degenerate 0/1-point
   wire draws nothing and breaks the canvas/codegen paths that assume
   `points[0]`/`points[-1]` exist.

Note: distinct wires **may** share vertex coordinates — that is how connections
and multi-wire junctions are formed (see §6.4). Sharing a coordinate is a valid
connection, not an id collision.

**Connectivity convention — `point_key`.** Coordinate-coincidence comparisons
go through the **single** connectivity convention `point_key(pt)`
(`app/schematic/model.py`): a 6-decimal-place rounding of both coordinates.
Every wire↔pin and wire↔wire coincidence test — junctions, open endpoints,
wire-following on move/resize/rotate, splits, merges, and the canvas's
decoration dict/set keys — compares through this key, so float noise from
off-grid pins (a scaled logic gate's terminals) can never silently detach a
wire. Stored geometry stays **unrounded**; only comparisons use the key.

---

## 5. Component Registry and Painting

### 5.1 Registry Structure

The registry is a module-level dictionary:

```python
REGISTRY: dict[str, ComponentDef] = { ... }
```

It is populated at import time from the generated library
(`components/generated/definitions.json`) in the data file's **manual order**
(`generate_library` sorts by manual source position). A **bespoke kind** (`open`,
`short`, `rect`, `circle`, `text_node`, `bipole`) **overrides** any same-named library
kind and takes that kind's **position** (an in-place override): so `short` keeps its
manual slot at the front of Resistors rather than drifting to the end, and `open` (no
library entry) is anchored right after it (`registry._BESPOKE_AFTER`). The purely-bespoke
kinds with no library counterpart (`rect`/`circle`/`text_node`/`bipole`) append at the
end, forming their trailing Drawing/Misc categories. No runtime mutation.

### 5.2 ComponentItem and Painting

Each component type has a corresponding `QGraphicsItem` subclass that implements `paint()` using `QPainter`. All drawing coordinates are expressed in pixels, derived from a shared set of constants defined in `app/canvas/style.py`:

```python
GRID_PX  = 60     # pixels per grid unit at 1:1 zoom
LINE_W   ≈ 0.84   # stroke width for bodies/wires — matched to the CircuiTikZ
                  #   thin stroke: GRID_PX * 0.3985pt / SVG_PT_PER_GU
PIN_R    = 3.0    # radius of pin indicator dot
LEAD_LEN = 15     # length of lead-in/lead-out wire stubs, in pixels
```

All `ComponentItem` subclasses import these constants, ensuring consistent proportions across all component types regardless of zoom level (Qt's `QGraphicsView` scales the painter automatically).

#### Symbol Source — SVG Reference Files

**All component symbols must be derived from CircuiTikZ SVG exports.** Hand-drawn symbols are prohibited — they will inevitably diverge from what CircuiTikZ actually renders and produce previews that don't match the canvas.

Symbols come from **CircuiTikZ renders** produced by the single deterministic Python pipeline `components/generate_library.py`, which scrapes the CircuiTikZ manual for component definitions and renders each. It renders each component (and variant) with `latex` + `dvisvgm` (`[american]` option), in a fixed bounding box at the symbol's true CircuiTikZ size (no grid-alignment scale baked), and writes two files into `components/generated/`: the **self-contained** `geometry.json` (symbol geometry, read by `app/canvas/svgsym.py`) and `definitions.json` (registry/codegen data + the single `origin_svg` placement constant + a `circuitikz_version` stamp recording the CircuiTikZ release the library was generated against, measured via the package's own `\pgfcircversion` macro; see [`spec/component-pipeline.md`](spec/component-pipeline.md)). **The application reads only those two files at run time** (`app.resources.component_lib_dir()` always returns `components/generated/`). Output is byte-stable (dvisvgm writes no timestamp), so re-running on the same toolchain reproduces identical files.

Each component declares an **`emission`** type in `components/generated/definitions.json` that selects which CircuiTikZ syntax renders it (and later generates — §5.6); this is independent of its palette `category`. There are exactly two emission types, named for the syntax they produce:

| `emission` | LaTeX syntax | Examples |
|------------|----------------|---------|
| `path` | `\draw (0,0) to[kind] (2,0);` | R, C, L, D |
| `node` | `\node[kind] at (0,0) {};` (single point, standalone command), or `(0,0) node[kind, anchor=…] (X) {} <leads>` in the shared `\draw` (multi-terminal) | ground, vcc, … (single point); op amp, nigfete, npn (multi-terminal) |

A **`node`** element comes in two flavours, distinguished by the *data* rather than a third emission type: a **single-point** node (grounds, power rails — pins carry no CircuiTikZ anchor) placed at one coordinate, and a **multi-terminal** node (op amps, transistors, logic gates — at least one pin maps to a CircuiTikZ anchor) placed **centre-at-origin** and aligned by a per-axis scale (`library.is_multi_terminal_entry`; §4 of [`spec/component-pipeline.md`](spec/component-pipeline.md)). Its pins sit at their native (mostly off-grid) anchor positions and are reached by the canvas wire magnet / off-grid snap. The component set is exactly what the registry uses (every entry in `definitions.json`, plus the 6 bespoke kinds).

**Geometry schema.** Each entry is keyed by component name and holds `kind`, `name`, `viewBox`, `width_pt`/`height_pt`, and two geometry lists (both in SVG point coordinates):

- **`paths`** — the stroked/filled body geometry: `{d, stroke_width, fill, stroke}`.
- **`glyphs`** — text marks (the `+`/`−` of sources, a flip-flop's D/Q/CLK). dvisvgm emits these as `<use>` references into `<defs>`; the pipeline **resolves them at build time** into `{d, matrix, stroke_width}`, where `matrix` is the composed affine (enclosing-group matrix ∘ `<use>` translation). This is why the geometry is self-contained — no `<use>`/`<defs>` indirection survives, so the app needs no SVG access. A TeX **rule** (e.g. the overline of `\ctikztextnot{Q}` — the flip-flop's Q̄) is emitted as a `<rect>`; `render.parse_geometry` captures it as a glyph too (a closed rectangle path + the rect's transform), so the bar paints on the canvas rather than being dropped (regression: `test_parse_geometry_captures_rect_as_glyph`). `svgsym.symbol_paths` paints each glyph as a filled body via `QTransform(*matrix)` then the component transform.

**Resistor properties.** Individual resistors can override body width and
scale. American zigzag shapes also support a zigzag count, and potentiometers
accept a fractional wiper position from 0 to 1. The values use the existing
integer `params` map, with fractional values stored in thousandths. Export
uses local CircuiTikZ options and preserves the document-wide resistor style.
Changing the wiper position moves its attached wires.

**Diode body scale (a document property).** CircuiTikZ's default diode body is visually large next to the other bipoles (the manual recommends shrinking it), so the diode body size is a **per-document** setting, `Schematic.diode_scale`, edited from the Document inspector's **Diode scale** field (§10.3) and **defaulting to 0.6** for a new document (the manual's recommended value). A pre-0.9 file that predates the field still loads at the baked baseline **0.8**, so its diodes are unchanged (`io.load`). The code generator emits a picture-scoped `\ctikzset{diodes/scale=<diode_scale>}` for any schematic containing a diode-family symbol. **What counts as a diode** is decided by `library.is_diode` (and its generator twin `generate.is_diode`): a **two-terminal member of the `Diodes` category** (`category == "Diodes"`, `emission == "path"`, exactly two pins) — the set CircuiTikZ's `diodes/scale` key actually resizes. This is keyed off category/emission/pin-count rather than a `filled` variant name, because the library encodes diode fill in distinct `empty`/`full`/`stroke` *kinds* with no variant, so a variant-name test would miss them. **Tripoles in the family (thyristor/triac/GTO/PUT) are excluded**: their gate anchor moves with `diodes/scale`, which would desync the canvas pin from the export. The geometry pipeline **bakes** the canvas SVG assets at `DIODE_SYMBOL_SCALE` (0.8) — the baseline (`generate.is_diode` gates that baking, so the runtime and generator diode sets must stay identical) — and the canvas reflects a *different* document scale by drawing the diode **body** scaled about its centre by `diode_scale / 0.8` (`ComponentItem._diode_body_scale`): the body is every path except the full-span axial **lead** (which runs terminal-to-terminal *under* the body, so scaling the body leaves no gap), matching CircuiTikZ, which shrinks only the body while the leads auto-extend (the 2-GU span and pin positions are unchanged). It does not affect the MOSFET body-diode (a tripole shape). `DIODE_SYMBOL_SCALE` in `app/components/library.py` (the baked baseline) and `DIODE_SCALE` in the export script must match.

**Two-port blocks keep their inner symbol upright.** CircuiTikZ's boxed path blocks (`\pgfcirc@define@twoports` in `pgfcircquadpoles.tex`: the filters, `adc`/`dac`, `dsp`/`fft`, attenuators, phase shifters, the nonlinear blocks, and the ac/dc converters; `library.TWOPORT_UPRIGHT_INNER`) turn the box and leads with the path but **counter-rotate everything inside** by the path direction snapped to a quarter turn (`\@@rotation`, reproduced with its truncating thresholds by `library.twoport_inner_rotation`). A vertical `to[adc]` therefore still shows a `/` diagonal with upright letters, and a filter's waves stay horizontal. A mirrored block is still a reflection: the `mirror` key's perpendicular flip is applied before the counter-rotation, so a mirrored `adc` shows a `\` diagonal at every rotation. For a "backwards" path (counter-rotation ≥ 145°, a path heading left or up), the A/D-style blocks (`adc`, `dac`, `twoportsplit`, and the single- and three-phase ac↔dc converters; `library.TWOPORT_SWAP_ANCHORS`) also **swap their two halves**: the content in the upper-left and lower-right corners trades places without turning. The canvas reproduces this in `items.twoport_inner_paths`. The baked geometry is the block on a rightward path. The function keeps the lead (the widest, full-span path), moves each half to the point reflection of its anchor when the halves swap, and turns every other path about the box centre by the counter-rotation, worked out from the item transform's local +x axis (rotation and mirror) mapped into TikZ y-up (`items.twoport_inner_rotation_for`). The square box maps onto itself. The detector (`…@norotate`) and the amplifier triangles are not in the set: they turn rigidly with the path, like every other symbol.

The library is regenerated from the CircuiTikZ manual by re-running `components/generate_library.py` (see [`spec/component-pipeline.md`](spec/component-pipeline.md)). The registry, codegen tables, and canvas all derive from the generated data; the canvas item falls back to the generic `ComponentItem`, and the palette shows every kind automatically (it has no manual display-order list). No `ITEM_CLASSES` entry or `svgsym.py` anchor is required (placement is the single `origin_svg` constant). Only a component needing special item behaviour (custom `boundingRect`/hit-testing/resize) also needs a `ComponentItem` subclass + `ITEM_CLASSES` row.

To implement a new `ComponentItem`, look up the component in `geometry.json`, read the `paths` (and `glyphs`) arrays, and translate each path `d` string into `QPainterPath` calls:

| SVG command | `QPainterPath` equivalent |
|-------------|--------------------------|
| `M x y` | `path.moveTo(x, y)` |
| `L x y` | `path.lineTo(x, y)` |
| `H x` | `path.lineTo(x, path.currentPosition().y())` |
| `V y` | `path.lineTo(path.currentPosition().x(), y)` |
| `C x1 y1 x2 y2 x y` | `path.cubicTo(x1, y1, x2, y2, x, y)` |
| `Z` | `path.closeSubpath()` |

Coordinates are scaled from SVG pt units to `GRID_PX` by dividing by the SVG `viewBox` height and multiplying by the component's height in pixels. The SVG y-axis matches Qt's (y-down), so no axis flip is required.

**Fill rule.** dvisvgm emits a solid body (the filled diode triangle, transistor/LED arrowheads, …) as a **bare** `<path>` — no `stroke` and no `fill` attribute — which in SVG is the default **black fill**; the body's outline is a separate `fill='none'` stroke path. The export pipeline records a bare path's fill as `#000` (the SVG default), so `svgsym.symbol_paths` treats a path as **filled** unless its fill is the explicit `none`. (An earlier version recorded the absent attribute as `none`, which made `D` and `D*` — and every other solid body — render identically; the regression test is `test_filled_diode_body_is_filled`.) `stroke_width` values in the geometry are relative — thin strokes (≈0.4pt) map to `LINE_W`; thick strokes (≈0.8pt) map to `LINE_W * 2`. Those two mappings equal the stroke scaled by `_PX_PER_PT` (`GRID_PX / SVG_PT_PER_GU`), so the binary weights are already *proportional* at the two common widths; art **genuinely thicker** than `_TRUE_WIDTH_MIN_PT` (≈1 pt — the seven-segment segment spines, cute-switch contacts, battery/source bars) keeps its **true proportional width** (`stroke_width × _PX_PER_PT`) instead of being thinned to the body weight, so it matches the compiled figure (`items._stroke_px`; `test_items_stroke.py`). The `glyphs` list is always filled.

**Clipping.** dvisvgm clips some art with a `<clipPath>` — e.g. an RF antenna's wavefronts are drawn as **full circles** clipped to a wedge so only the arcs show. `render.parse_geometry` captures a clipped path's `clip-path='url(#id)'` reference, resolves it to the clip region's `d`, and stores it on the path (`"clip"`); `svgsym.SymbolPath` parses it into a clip `QPainterPath`, and `ComponentItem.paint` clips to it before drawing, so the canvas shows the arcs rather than whole circles (`test_parse_geometry_captures_clip_path`, `test_symbol_path_carries_clip`).

The mapping from `kind` to item class is:

```python
ITEM_CLASSES: dict[str, type[ComponentItem]] = {
    "R":       ResistorItem,
    "C":       CapacitorItem,
    "L":       InductorItem,
    "D":       DiodeItem,
    "op amp":  OpAmpItem,
    "nigfete": NigfeteItem,
    "V":       VoltageSourceItem,
    "I":       CurrentSourceItem,
    "vsource": AcVoltageSourceItem,
    "isource": AcCurrentSourceItem,
    "cV":      VcvsItem,
    "cI":      VccsItem,
}
```

Each `ComponentItem` subclass:

- Implements `boundingRect()` based on `ComponentDef.bbox` scaled by `GRID_PX`.
- Implements `paint()` drawing the component symbol as `QPainterPath` geometry translated from the SVG reference.
- Renders pin indicator dots at all `PinDef` offsets.
- Adjusts pen color and style based on item state: normal, selected (highlight color), hover, and ghost (semi-transparent, used during placement).
- Renders `Component.options` as **typeset math**, not raw LaTeX. The options string is parsed into annotation slots (`l`/`v`/`i`/`a` families) and each slot's value is rendered to a vector `QPainterPath` and drawn on its conventional side of the body (see §5.8). Child items are never clipped by the parent's bounding rect.

The on-canvas label system (§5.8) is:

- **Display** — one `_SlotLabel` child per non-empty annotation slot, placed above/below the body and counter-rotated to stay upright. Slot labels are non-interactive (display only). Each slot has a preferred clearance from the lead axis — currents (`i`) hug the wire, other slots clear the body's perpendicular thickness — but when several slots share a side (e.g. a label `l` and a current `i`, both defaulting above) they are **stacked outward** so they never overlap: a running outer edge per side pushes each successive slot at least one label-row height beyond the previous one, even when their preferred clearances differ.
- **Editing** — double-clicking a component (or any of its slot labels) activates a single child `LabelTextItem` (`QGraphicsTextItem`) that edits the options string. The editor is **centred over the component body** (regardless of where the slot labels sit) and shows the options **one slot per line** (`options_to_editable()` splits top-level commas to newlines; `editable_to_options()` joins them back with `, ` on commit). Commas inside `$...$`/`{...}` or escaped as a LaTeX control sequence (e.g. `\,`) are *not* split. **Enter** commits, **Shift+Enter** inserts a newline, **Escape** cancels. While editing, the slot labels are hidden and the editor shows a solid white rounded backdrop with a blue border; the whole component is raised to `_EDIT_Z` so nothing overlaps the editor. `TextNodeItem` edits its free text verbatim (no comma/newline conversion).
- **No dragging** — labels auto-place on their sides and are not draggable. `set_label_interactive()` is a no-op. (`Component.label_offset` and `MoveOptionsLabelCommand` remain in the model/command layer for file back-compat but no longer affect display.)
- **`text_node` and `bipole`** label text is rendered inline (centred) by the item's own `paint()` using the same vector renderer, with raw-text fallback.

**User line style, line colour and fill (circuit symbols).** Both symbol painters use the effective appearance from `symbol_style(comp)` (§7.8). The outline and internal marks take the selected colour; normal path leads and annotation text retain the theme ink. CircuiTikZ's voltage and current arrowheads and a node's own `{…}` text take the symbol colour. Selection and hover retain their usual tints. `svgsym.body_fill_index(kind)` locates the largest closed, non-text outline with an aspect ratio of at least 0.3. Only that path is painted with the selected fill.

### 5.3 Palette Thumbnails

The component palette renders each component's thumbnail by instantiating its `ComponentItem` and painting it into a `QPixmap` at a fixed small scale. No separate thumbnail assets are needed.

### 5.4 v1 Component Set

#### Bipoles

**Passives** — two-terminal components with pins `in` (0,0) and `out` (2,0), default span (2,0), label slots `l`, `l_`, `v`, `v^`, `i`, `i_`:

| Kind | Display Name |
|------|-------------|
| `R` | Resistor |
| `C` | Capacitor |
| `L` | Inductor |

**Diodes** — all share pins `anode` (0,0) and `cathode` (2,0), default span (2,0), and label slots `l`, `l_`, `v`, `v^`, `i`, `i_`. Each declares a `filled` variant (§5.4): when `Component.variants["filled"]` is `True` the canvas uses the `*` SVG and the codegen emits `KIND*`.

| Kind | Display Name | Filled variant |
|------|-------------|----------------|
| `D` | Diode | `D*` |
| `zD` | Zener Diode | `zD*` |
| `sD` | Schottky Diode | `sD*` |
| `tD` | Tunnel Diode | `tD*` |
| `zzD` | TVS Diode | `zzD*` |
| `leD` | LED | `leD*` |

**Sources (Fixed)** — pins `+` (0,0) and `-` (0,2), default span (0,2):

| Kind | Display Name | Label Slots |
|------|-------------|-------------|
| `V` | Voltage Source | `l`, `l_`, `v`, `v^` |
| `I` | Current Source | `l`, `l_`, `i`, `i_` |
| `vsourcesin` | AC Voltage Source | `l`, `l_`, `v`, `v^` |
| `isourcesin` | AC Current Source | `l`, `l_`, `i`, `i_` |

**Sources (Dependent)** — pins `+` (0,0) and `-` (0,2), default span (0,2):

| Kind | Display Name | Label Slots |
|------|-------------|-------------|
| `cV` | VCVS | `l`, `l_`, `v`, `v^` |
| `cI` | VCCS | `l`, `l_`, `i`, `i_` |

The **Generic Bipole** (`bipole`) component appears in the **Misc** group — see §7.7.

Each component's `bbox` is **computed**, not hand-chosen: `components/generate_library.py` takes the extent of the rendered ink (paths + glyphs) unioned with the pin positions and rounds it outward to 0.05 GU (`generate.compute_bbox`; see [`spec/component-pipeline.md`](spec/component-pipeline.md) §3). So every box is snug to the actual symbol — the resistor/inductor stay tight perpendicular to the leads (≈±0.25 around the zigzag/humps), the capacitor reaches its plates (±0.45), and the LED's box follows its emission arrows (asymmetric, y0=−0.6, y1=0.3). This drives label clearance (§5.8) and the hit/selection region (§5.4), so the box tracks the drawn symbol rather than a typed constant.

**Variants (per-instance boolean attributes).** A component's *kind* may declare boolean variants in `components/generated/definitions.json` (`{name, token, mode}`); the active set is stored generically in `Component.variants` (a `{name: bool}` map). The Properties panel's `VariantSection` auto-generates one checkbox per declared variant, and toggling pushes an undoable `SetVariantCommand`. A `suffix`-mode variant appends a keyword suffix (diode `filled` → `KIND*` and the `*` SVG); an `option`-mode variant adds a node option (MOSFET `body_diode` → `bodydiode` and the `*_bodydiode` SVG, e.g. `node[nigfete, bodydiode, anchor=gate]`). This generalises the former hardcoded `filled`/`body_diode` fields. In the `.hv` file only active variants are stored (`"variants": {"filled": true}`); legacy `filled`/`body_diode` keys are still read for back-compat (§9).

#### Tripoles

**Amplifiers:**

| Kind | Display Name | Pins | Label Slots |
|------|-------------|------|-------------|
| `op amp` | Op-Amp | `+` (-1.5,0.5), `-` (-1.5,-0.5), `out` (1.5,0) | `l` |

**MOSFETs:**

| Kind | Display Name | Pins | Label Slots |
|------|-------------|------|-------------|
| `nigfete` | NMOS | `gate` (0,0), `drain` (1.0,-1.0), `source` (1.0,0.5) | `l` |
| `nigfetd` | NMOS (depletion) | `gate` (0,0), `drain` (1.0,-1.0), `source` (1.0,0.5) | `l` |
| `pigfete` | PMOS | `gate` (0,0), `source` (1.0,-0.5), `drain` (1.0,1.0) | `l` |
| `pigfetd` | PMOS (depletion) | `gate` (0,0), `source` (1.0,-0.5), `drain` (1.0,1.0) | `l` |

All four MOSFET variants share the same pin x-offset (≈0.98 GU from gate, bridged to the 1.0 GU registry pin with a lead wire). N-channel symbols have `drain` at the top (`-1.0` Qt y) and `source` at the bottom (`+0.5` Qt y); P-channel symbols are mirrored with `source` at top (`-0.5` Qt y) and `drain` at bottom (`+1.0` Qt y). Enhancement mode = three channel dashes; depletion mode = solid channel line.

**BJTs:**

| Kind | Display Name | Pins | Label Slots |
|------|-------------|------|-------------|
| `npn` | NPN BJT | `base` (0,0), `collector` (1.0,−1.0), `emitter` (1.0,1.0) | `l` |
| `pnp` | PNP BJT | `base` (0,0), `emitter` (1.0,−1.0), `collector` (1.0,1.0) | `l` |

Both BJTs are placed with `anchor=B` (base pin) at `Component.position` and **scaled** (`xscale=1.1905, yscale=1.2987`, computed from the measured anchors) so the collector/emitter land exactly on the (1.0, ±1.0) GU registry pins — the symbol is stretched onto the grid rather than bridged with a diagonal stub (see [`spec/component-pipeline.md`](spec/component-pipeline.md) §4; MOSFETs are scaled likewise, with one small residual lead for the source's sub-grid y). For NPN: collector at top-right (Qt y = −1.0), emitter at bottom-right (Qt y = +1.0). For PNP: emitter at top-right, collector at bottom-right.

#### Digital blocks (flip-flops, multiplexers, ALU)

Digital MIPS-datapath blocks in the **Logic** category, drawn with native CircuiTikZ shapes — `flipflop` (the `flipflop D/SR/JK/T` presets) and the configurable `muxdemux` (also exposed by the predefined `ALU`, `demux`, and `one bit adder` styles). Each is a **centre-placed** multi-terminal node (like the op amp), rendered at its true CircuiTikZ size with no grid-alignment scale baked. The native anchors are off the 0.25-GU grid (e.g. ±0.56, ±0.84, ±0.98), so a wire snaps onto each pin via the magnet (§5.4, §6.4). No lead bridges: pins sit at their native anchors. They carry **no `l` label slot** — the raw pgf shapes reject the bipole `l=` quick key and are self-labelled by their pin glyphs (D/Q/CLK, A/B, …).

#### Extended component library (build-out)

**Anchor-exposure policy.** The library exposes **every anchor the manual documents** as a wireable pin — electrical terminals, body-border anchors (`bin`/`bout`/`bgate`/`bpin N`/`bup`/`bdown`), the polarity-dot marks, the **geometric** anchors (`north`/`center`/`left`/`right`/…, and their `circle …`/`tube …` variants), the internal centres and body-diode/circle taps, and the option-state `no…` anchors — on the principle that CircuiTikZ documents an anchor because it's useful to wire to or align with. The manual's bare scrape (`scrape_manual`) under-reports anchors for some shapes, so the generator merges in the fuller per-keyword list from `extract_doc_anchors.extract(keep_geo=True)` (the parser the discovery tool uses). Two filters apply, both deliberately narrow:
- **`generate_library._is_doc_anchor`** (the documented path) drops only the label/decoration *draw-positions* (`label`/`text` — already used for node-text placement — and `tip`/`arrows`) and the non-referenceable `<anchor>.<direction>` compass sub-anchors (`out.n`; genuine internal sub-nodes like `L1.midtap` come through `_extra_subnode_anchors`). **`_is_terminal`** is the stricter variant used only for the **render-probe fallback** (under-documented shapes): it additionally drops the geographical set, so the engine's generic compass never leaks onto every probed shape — geometric anchors reach the library only when the manual *explicitly* documents them.

Two structural rules keep the result sane: (1) **single-point symbols stay single-point** — a node whose documented anchors are *all* geographic (a ground, supply rail, terminal marker) is not promoted to a multi-terminal node (that would break its standalone `\node[…] at` emission and scatter a compass rose); geometric anchors are additive only on a node that also carries a real terminal (a BNC's `left`/`right`/`center` beside `hot`/`zero`/`shield`). (2) Within a kind, **named terminals are ordered before geometric** ones so a coincidence resolves in the terminal's favour (a 7-seg's middle segment `g` wins over `center`); remaining coincidences (`anode`/`cathode` over `in`/`out`, FET-name aliases on a BJT) collapse via `_dedupe_by_position`, so no duplicate pins appear. A node whose documented anchors are all *option-conditional* (e.g. `pnp`, documented only on its body-diode variant) unions in the probe's base terminals so `B`/`C`/`E` aren't lost behind a variant-only list. Consequence: a richly-documented shape carries many pins (e.g. `npn` → B/C/E + 4 body-diode + 5 circle anchors). The one documented set still not surfaced is the parametric `muxdemux`'s body-border anchors (`blpin`/`bbpin`/`brpin`), which would require extending the parametric mux builder. Run `components/extract_doc_anchors.py` to audit coverage (`[ok]`/`[MISSING]` per kind).

Beyond the families above, the library covers a broad set of additional CircuiTikZ symbols, all produced by the single data-driven pipeline (`components/generate_library.py`, which scrapes the manual and verifies every keyword compiles against the installed CircuiTikZ). They use the existing emission machinery, so no new model/canvas/codegen code is needed:

- **Two-terminal bipoles** (`emission: "path"`): more resistors/sensors (`varistor`, `photoresistor`, NTC/PTC `thermistor`), capacitors (`vC`, `feC`, `cC`, `sC`, `piezoelectric`), inductors (`vL`, `sL`), thyristors (`thyristor`/SCR, `triac`), sources (`dcvsource`, `dcisource`, `vsourcesquare`, `vsourcetri`, `vsourceN`), switches (`spst`, `cute open/closed switch`, `reed`, `toggle switch`), instruments (`oscope`, `rmeter`), transducers (`loudspeaker`, `mic`, `buzzer`), signal-processing/RF **Blocks** (`amp`, `adc`, `dac`, `lowpass`/`highpass`/`bandpass`/`allpass`, `phaseshifter`, `detector`, `vco`), and misc (`afuse`, `squid`, `bulb`).
  - **Thyristor/triac gate (an off-axis pin on a path device).** `thyristor` and `triac` are two-terminal `to[…]` devices that additionally carry a third **`gate`** pin. Unlike the two anode/cathode terminals (which lie on the device axis), the gate sticks out perpendicular to it, at the native CircuiTikZ `gate` anchor (offset ≈ `(1.7, −0.77)` GU — off the 0.25 grid, so magnet-connected). No codegen change is needed: the device is still emitted as an anonymous `to[…]` (the gate stub is part of the symbol), and a wire connects to the gate **by coordinate**, because `component_pin_positions` transforms the gate offset with the *same* rotate-then-mirror transform CircuiTikZ uses to place the drawn stub — verified to coincide at all eight rotation×mirror cases (`test_codegen.test_thyristor_gate_pin_coincides_with_circuitikz_anchor`). The gate is `pins[2]`, so the axial terminal stays `pins[1]` for the resize/`default_span` machinery; `thyristor`/`triac` join the off-grid-pin invariant exemption.
  - **Potentiometer wiper (an off-axis terminal on a path device).** A potentiometer is a *three*-terminal device; `pR` (american potentiometer) and the variable resistor `vR` carry a third **`wiper`** pin in addition to the two axial terminals (fixed American and European versions have separate palette entries). Exactly like the thyristor gate, the wiper is the CircuiTikZ `wiper` anchor (off-axis, off the 0.25 grid → magnet-connected), kept as `pins[2]`, with `anchor: null` so a wire connects to it **by coordinate** (no codegen change; coincidence verified at all eight rotation×mirror cases by `test_codegen.test_potentiometer_wiper_pin_coincides_with_circuitikz_anchor`).

**Length-resizable path symbols.** Every path (`to[…]`) symbol with two axial terminals (R, capacitor, diode, source, **and** the extra-pin devices: thyristor/triac, potentiometer, inductor) is **length-resizable** (`library.is_length_resizable`, `ComponentDef.resizable`): the user drags either end handle — or sets the inspector **Length** field (§10.3) — to lengthen the device. The **body keeps its natural size and the leads extend**, exactly as CircuiTikZ renders `to[…]` between two coordinates that are farther apart. Implementation: the length is stored in `span_override` as `(length, 0)` in the component's local frame; `component_pin_positions` places the far terminal at `position + rotate((length, 0))` (off-grid when rotated), the near terminal stays, and any **body-relative pin** (index ≥ 2 — a gate, wiper, or midtap) **shifts by half the length increase** so it stays attached to the body centred on the new midpoint. Codegen's `_two_terminal_line` emits the stretched axial endpoints (zero codegen change); the extra pin's wire connects at its shifted coordinate / named anchor, which CircuiTikZ draws at the same body-relative spot. The canvas reuses the resizable-annotation item infrastructure via `_ResizablePathItem` (a `_ResizableTwoTerminalItem` that paints the real SVG **symbol** instead of a line): `ComponentItem.paint`/`boundingRect` become span-aware (`_span_extension` — translate the whole symbol to the new midpoint, draw straight stub leads to each terminal, and draw the body-relative pin dots shifted to match). **Length only, along the component's existing axis** (orientation still comes from the rotation, §6.x), and **lengthen-only** (floored at the natural length — shrinking below it would overflow the body past the pins). The dragged end uses a **grid magnet** (`DragController._axis_pin` → `_snap_axis_length`): it snaps to the nearest 0.25-GU grid node **that lies on the axis** within `_GRID_MAGNET_GU`, else lands free off-grid ("snaps to grid but not required"). So an axis-aligned device snaps every 0.25, while a 45° device snaps to the diagonal grid crossings it actually passes through (spacing 0.25·√2) — not to 0.25 length steps. The raw cursor is plumbed through `preview_endpoint_drag`/`commit_endpoint_drag`; connected wires follow the moved pin (the existing `ResizeCommand` reshape). **Excluded**: nodes, grounds, and the bespoke annotations/boxes (which have their own resize). Helps draw, e.g., the 45°-diode bridge rectifier of [#38](https://github.com/whileman133/Heaviside/issues/38) (rotate to 45°, then lengthen to close the diamond).
  - **Centre taps (an on-axis third terminal on a path device).** Some devices document a centre tap on the device *axis*, between the two endpoints — distinct from the off-axis gate/wiper. The **inductor `midtap`** (at the body centre `(1.0, 0)`) is the canonical case; the centre-tapped source windings (`ioosource`/`voosource`/`oosourcetrans` → `centerprim`/`centersec`, and the AC-coupled `tacdc`/`tdcac`/`tacac` → `ac mid in`/`ac mid out`) carry the same kind of tap. The generator surfaces these by an explicit **name allowlist** (`generate_library._MIDSPAN_TAP_ANCHORS`) rather than a geometric "on-axis but not an endpoint" rule, because several devices document on-axis anchors that are merely *aliases* of the two main terminals (`anode`/`cathode`) or internal body points (`bin`/`bout`) — those stay folded into in/out. A centre tap is `pins[2]`, `anchor: null`, connected **by coordinate** (coincidence at all 8 cases: `test_codegen.test_inductor_midtap_pin_coincides_with_circuitikz_anchor`).
- **Centre-placed transistor-family nodes** (true-size, native anchors, like the BJTs): IGBTs (`nigbt`/`pigbt`), simplified MOS (`nmos`/`pmos`/`nmosd`/`pmosd`), and `isfet`. Their off-axis pins sit at the native off-grid anchors and connect via the magnet.
- **Centre-placed multi-terminal nodes** (like the digital blocks): electron **Tubes** (`triode`, `diodetube`, `pentode`, `tetrode` — the multi-grid tubes expose the extra grid taps: `tetrode` adds a `screen` grid, `pentode` adds `screen` + `suppressor`), the fully-differential op-amp (`fd op amp`), the Schmitt triggers (`schmitt`/`invschmitt`), the `gyrator`, and the **SPDT/rotary switches** (`cute spdt up/down/mid`, `rotaryswitch`). These render at their true CircuiTikZ size and keep their native (off-grid) anchors, connected by the pin magnet (§5.4/§6.4); the meaningful grid guarantee is the two-terminal-axial-pins invariant (`tests/test_registry.test_two_terminal_axial_pins_on_quarter_grid`), which the multi-terminal nodes are not subject to.
- **Single-terminal node**: `antenna` (placed at its feed point, like a ground).

Not included (out of scope for the data-driven pipeline — they need parametric pin layout / new canvas items): the configurable IC packages (`dipchip`/`qfpchip`) and the multi-port RF/DSP block library (`mixer`, `circulator`, `oscillator`, …).

Like a logic gate, every digital block is **scalable** (`library.is_scalable`): the inspector **Size** control (§10.3) sets a per-instance size factor that scales the symbol in the emitted node options (and the canvas transform). At natural size the pins sit at their native anchors; resizing moves them, and the magnet connects wherever they land.

| Kind | Display Name | CircuiTikZ shape | Pins |
|------|-------------|------------------|------|
| `flipflop D` | D Flip-Flop | `flipflop D` | `D`, `clk`, `Q`, `Qbar` |
| `flipflop SR` | SR Flip-Flop | `flipflop SR` | `S`, `R`, `Q`, `Qbar` |
| `flipflop JK` | JK Flip-Flop | `flipflop JK` | `J`, `clk`, `K`, `Q`, `Qbar` |
| `flipflop T` | T Flip-Flop | `flipflop T` | `T`, `clk`, `Q`, `Qbar` |
| `mux` | Multiplexer | `muxdemux` (parametric) | `in0…in{N-1}`, `out`, `sel0…sel{M-1}` |
| `demux` | Demultiplexer | `muxdemux` (parametric) | `in`, `out0…out{N-1}`, `sel0…sel{M-1}` |
| `ALU` | ALU | `ALU` (notched trapezoid) | `A`, `B`, `result`, `op0`, `op1`, `zero` |
| `adder` | Adder | `one bit adder` | `A`, `B`, `sum`, `cin` |

The fixed-geometry kinds (flip-flops, ALU, adder), like every other component, are generated by [`components/generate_library.py`](components/generate_library.py); re-run it after a CircuiTikZ upgrade.

**Parametric mux/demux (two parameters).** The `mux` and `demux` are **multi-parameter** kinds: a data-line count (`inputs`/`outputs`, 2–16) and a select-line count (`selects`, 1–4), each a spinbox in the inspector (§10.3). The configurable `muxdemux` trapezoid is rendered for **every value combination** (`generate.render_muxdemux`, driven by the entry's `muxdemux` recipe + `params` list) — `Lh`/`Rh` track the data count (2× keeps the data-pin pitch constant), `w` tracks the select count. Because the trapezoid's anchors don't sit on the grid and shift per combo, each combo's pins are **measured** and baked into `n_data["<data>,<select>"]["pins"]` along with the concrete `muxdemux def` option codegen re-emits; geometry is keyed `mux:<data>:<select>`. This is the general multi-parameter mechanism (logic gates are the single-parameter case, §5.6); see §10.3 for the inspector and §4.2 for `Component.params`.

#### Transformers (quadpoles)

Two-winding transformers in the **Transformers** category, drawn with CircuiTikZ's **quadpole** shapes — `transformer` (air-core) and `transformer core` (iron-core). The coil shape (american/cute/european) is **not** a separate kind: it follows the document **inductor symbol style** axis (§4.4/§5.4), driven by the CircuiTikZ `inductor=american`/`cute`/`european` choice; because the `european` value only takes effect as a *scoped* `\ctikzset` (a node option reaches `cute` but not the european rectangle), the affected entries carry a static `ctikzset` field (`library.node_ctikzset`) and codegen wraps the node in its own `{ \ctikzset{inductor=…} \draw …; }` group so the setting reverts — the same group mechanism a parametric gate's body-height uses (`circuitikz._node_group_lines`). The terminals/dots are identical across the styles. Like the op amp and the digital blocks, each is a **centre-placed** multi-terminal node rendered at true CircuiTikZ size (no baked scale): the winding terminals sit at their native anchors — primary `A1`/`A2` (left) and secondary `B1`/`B2` (right) — off the 0.25 grid, magnet-connected. Each coil is a CircuiTikZ **sub-node** (`L1` primary, `L2` secondary) that inherits the inductor `midtap` centre tap, so the transformer also exposes **`L1.midtap`**/**`L2.midtap`** pins reached via the **sub-node anchor ref** `(node-L1.midtap)` — the one place codegen emits the `-`-prefixed sub-node form instead of `(node.anchor)` (`circuitikz` pin-ref builder; `test_codegen.test_transformer_centre_taps_emit_subnode_anchor_refs`, and coincidence in `…_centre_tap_pin_coincides_with_circuitikz_anchor`). The generator injects these documented coil taps via `generate_library._extra_subnode_anchors` (the manual lists `midtap` on the inductor, not on the transformer's own anchor list). They are **not user-scalable** (no Size control — they behave like the other passive symbols, rendered at native size) and carry **no `l` label slot** (the raw quadpole rejects the bipole `l=` key) — caption a transformer with a nearby text annotation. **Rotation and mirroring** are emitted with **`transform shape`**: a CircuiTikZ quadpole flips its internal coils when its node is rotated by an odd 90° (crossing the terminal leads) or mirrored (the coils face outward), whereas `transform shape` reorients the shape rigidly — matching the canvas — without changing the terminal anchors (so connected wires still meet them); codegen adds it only for `transformer*` kinds when the instance is rotated or mirrored.

**Polarity dots.** A transformer's winding-polarity dots are a per-instance choice: independent **`dot` variants** surface as checkboxes in the inspector (`VariantSection`, §10.3). A `dot` variant is unlike the `suffix`/`option` variants — it changes neither the node keyword nor the geometry key (`variant_tikz`/`variant_geometry_suffix` skip it); instead it is a separate mark: codegen emits `(node.<inner dot A1…>) node[circ]{}` for each checked dot, and the canvas paints a filled circle at the dot's measured `offset` (`library.dot_marks`). So the base (dot-less) symbol is rendered once and the chosen dots are overlaid. Like every component, the transformers and their dot anchors are produced by [`components/generate_library.py`](components/generate_library.py); re-run after a CircuiTikZ upgrade.

#### Nodes (single-terminal)

Single-terminal components emit standalone `\node … at …` commands. They have
one pin at their origin and connect to wires by coordinate. A power rail's
voltage name is stored in `node_text`. The loader migrates legacy `l=` rail
labels into that field (§9).

**Node text.** An upright, unmirrored node keeps its text inline in the
symbol's `{…}`, so existing drawings are unchanged. CircuiTikZ typesets it at the
shape's `text` anchor, which for many shapes depends on the size of the text: an op
amp's text moves left by 0.6 of its width, a logic gate's by half, and a `vcc`
label also moves up by half its height. The measured `inline_text` of each kind
(`ComponentDef.inline_text`) holds the base point and these factors, and the canvas
label and its editor apply them (`ComponentItem._layout_node_text`). The CircuiTikZ 1.8.5 measurements include `oscillator` and `gridnode`.
A rotated or mirrored node would turn or mirror
inline text with it, so it emits an empty text argument and a separate upright
label at `(node_id.text)` instead (`library.separate_node_label`). That label's
`anchor=` faces away from the symbol (`library.node_label_anchor`): the compass
point opposite the direction from the node centre to its transformed text
anchor, e.g. `east` for a mirrored transistor, `north` for one rotated 90°,
`south` for a supply rail, and `center` when the text anchor is central (an op
amp). The terminal kinds with label placement controls always use a separate
label at their chosen anchor. DIP and QFP chips keep their label inline with
counter-rotation unless mirrored, when they use a separate centred label. The
measured per-kind `text_anchor` positions this separate canvas label and its
editor with the same anchor. See §7.4 for the emitted syntax.

| Kind | Display Name | Canvas Symbol | Label Slots |
|------|-------------|--------------|-------------|
| `ground` | Ground | Three horizontal bars of decreasing width | — |
| `sground` | Signal Ground | Downward-pointing triangle | — |
| `cground` | Chassis Ground | Horizontal bar with three diagonal ticks | — |
| `rground` | Reference Ground | Single horizontal bar | — |
| `nground` | Noiseless Ground | Wider horizontal bars | — |
| `pground` | Protective Earth | Bar with diagonal ticks | — |
| `eground` | Earth Ground | Protective earth variant | — |
| `vcc` | VCC | Upward-pointing triangle with bar | `l` |
| `vdd` | VDD | Upward-pointing triangle | `l` |
| `vee` | VEE | Downward-pointing triangle with bar | `l` |
| `vss` | VSS | Downward-pointing triangle | `l` |

**Power rails** (`vcc`, `vdd`, `vee`, `vss`) support an optional `l=` label slot. The label is emitted as `label=right:{value}`, placing the voltage name to the right of the symbol bar — the conventional schematic position for power-rail net names.

#### Annotations

| Kind | Display Name | Pins | Default Span | Resizable | Label Slots |
|------|-------------|------|-------------|-----------|-------------|
| `open` | Voltage Annotation | `in` (0,0), `out` (2,0) | (2,0) | Yes | `v`, `v^`, `v_`, `i`, `i_` |

`open`/`short` are bespoke kinds (not CircuiTikZ commands derived from the library); in the palette they appear under the **Resistors** category — the section the CircuiTikZ manual documents them in ("Resistive bipoles") — rather than an invented "Annotations" group with no manual counterpart. (This subsection groups them by *behaviour*; their palette home is Resistors.)

The `open` component renders a **translucent** (mostly-opaque) solid line between its two endpoints — drawn at `OPEN_ANNOTATION_OPACITY` (0.5) so it is visually distinct from both solid and dashed wires — with a voltage/current annotation from the options string. Unlike other components, its annotation **value label** is **centred over the middle of the line** rather than offset to a side, while its decoration — a current arrowhead centred on the line, or `±` voltage signs at the terminals — is drawn like CircuiTikZ's `to[open, …]` (see §5.8).

**Placed by a two-click span gesture** (click the origin, then the terminal) rather than the single-click ghost-follow used by other components — see §6.2.

**Both endpoints are draggable.** When selected, square drag handles appear at both endpoints, and a press on **either** handle starts an endpoint drag (`SchematicScene` press-handler precedence, ahead of vertex drag and SELECT-mode wire auto-start, so clicking-and-holding an endpoint that coincides with a connectable pin — e.g. a current annotation's — drags the endpoint instead of starting a wire). The two endpoints are symmetric: whichever is grabbed follows the cursor while the **other stays fixed**. Dragging the **terminal** handle holds the origin fixed and changes `span_override` only (undoable via `ResizeCommand`); dragging the **origin** handle holds the terminal fixed, shifting `Component.position` to the new origin and adjusting `span_override` so the terminal does not move (undoable via `MoveEndpointCommand`, the mirror image of `ResizeCommand`). Either way the dragged endpoint follows the cursor on the **0.25 GU grid** — the same node grid as placement and wire vertices, with **no dead-zone** (the handle is not sticky on pickup and does not freeze near the other endpoint) — and connected wires follow the moved endpoint (the terminal's wires stay put during an origin drag, and vice-versa). The origin handle is offered only by **line** annotations (`open`/`short`/`bipole`); boxes (`rect`/`circle`) resize as an anchored scale about their fixed first corner and expose only the terminal handle (`_ResizableTwoTerminalItem._origin_draggable`).

**Drag-resize (corner handle).** Resizable multi-terminal symbols expose a square **corner handle** when selected and are resized by dragging it — there is **no discrete Size dropdown**. The drag is **item-driven**: the resizable item supplies a small protocol (`resize_handle_at` / `resize_value` / `resize_from_local` / `apply_resize_preview` / `resize_command`) and the scene's drag controller is kind-agnostic (`drag.resize_handle_at` / `preview_resize` / `commit_resize`, routed like an endpoint resize). The cursor is mapped into the component's local frame (undoing rotation/mirror), the item computes the new size from the local-frame corner offset, the preview is shown live, and **connected wires follow each relocated pin**. Two flavours:

The split is by whether the kind is sized via a CircuiTikZ body-**height** key (`library.gate_uses_height`), assigned automatically by a load-time loop over the library (no per-kind listing):

- **Anisotropic** (`items._ResizableNodeItem`, `model.is_resizable_node` = `is_scalable` ∧ not height-keyed — the non-height-keyed gates, the digital blocks, and the muxdemux): independent width/height factors `(wf, hf)` stored in `span_override` (reusing the field — **no `.hv` format change**; default unset = no scaling; a legacy uniform `Component.scale` is read as `(s, s)` for old documents), multiplying the symbol geometry and every pin offset about the origin (`model.node_resize_factors`, applied in `component_pin_positions`). The item scales the path *coordinates* (pen weight and pin-dot radius stay constant, so a stretch never ovalises the *dots*; a gate's inversion *bubble* does follow the x/y stretch, as expected for independent scaling). The corner drag is **continuous** (each axis independently), with a gentle magnet at the factors that land a pin on the grid (`model.snap_resize_factor`: a factor `f` grid-aligns a pin at offset `o` when `o·f` is a 0.25-GU multiple; among the pins within `RESIZE_SNAP_GU` = 0.05 GU of alignment the nearest pull wins, else the raw factor stands), floored at 0.25. Commits via `ResizeNodeCommand` (reshaping connected wires through one **simultaneous** old→new pin map, so densely-spaced pins never cross-assign). **Codegen** emits the size one of two ways: a **gate with CircuiTikZ body keys** (`library.gate_size_keys` — the american/european and/or/nand/nor/xnor families) is sized with `\ctikzset{tripoles/<kw>/height=H, …/width=W}` (`H = height_default × hf`, `W = width_default × wf`) in its local node group — the CircuiTikZ-recommended way, which **redraws the symbol at native stroke width** rather than stretching it like `xscale`/`yscale` (`circuitikz._gate_size_setting`); the height/width keys move each pin to `base × factor`, exactly matching the canvas (whose pins scale by the same factors), so canvas and export stay in sync. Every **other** anisotropic kind (the digital blocks, the muxdemux, the ieeestd / not / buffer gates that don't expose the keys) emits the resize factors directly as the node `xscale`/`yscale`. A handle sits at **each of the four body corners**; the hit-test records the grabbed corner (`_active_corner`) and the drag-start factors/position. The resize holds the diagonally-**opposite** corner fixed (`geometry.anchored_resize_factors`): because the model only scales about the origin, anchoring the opposite corner means the origin **shifts**, so `ResizeNodeCommand` also carries a new `position`. The shift is stored **exactly** (not grid-snapped) so the body stays precisely where the live preview showed it — the anchor corner does not move on release. The origin may therefore land off-grid; that is fine, as its pins become off-grid pins that wires connect to via the magnet, exactly like a scaled gate's (the off-grid-pin invariant exemption). Anchoring makes the grabbed corner track the cursor at the **same rate from any corner**, regardless of where the origin sits inside the body (e.g. a gate's output-pin origin no longer makes the near corners scale faster). The scene drag controller measures the cursor against the *original* origin captured at grab time (the previewed origin moves), so the anchor can't drift. The live preview translates the **item** (`setPos`) to the anchored origin, not just the model, so the body sits where it will commit — without it the origin shift would appear only on the commit rebuild (a jump on release).
- **Uniform** (`items._ResizableGateItem`, the **height-keyed gates**): one factor driving the per-instance `Component.scale`, continuous with the same pin-grid magnet (`snap_resize_factor` over every pin coordinate, since the single scale moves both axes) and floored at `MIN_GATE_SCALE`. Four corner handles with the same opposite-corner anchoring as above (the larger axis ratio drives the single scale); `SetComponentScaleCommand` likewise carries the exact (non-snapped) position shift. These must lock aspect — the height key carries the y-size and keeps the inversion bubble a **circle** in the export; an `xscale`≠`yscale` node transform would oval it (the baked geometry is not pre-stretched, so the export would also diverge from the canvas). Codegen scales x via the node and y via the scaled `\ctikzset{…/height=…}` group. Commits via `SetComponentScaleCommand` (which already follows wires).

#### Drawing Annotations

Drawing annotations are non-circuit visual elements that appear in the palette under the **Drawing** category. They have no *named* circuit pins. `text_node` does not participate in connectivity at all; `rect` and `circle` are special cases that support **opt-in block-diagram wiring** — when the shape's **`wire_connections`** flag is on (inspector **Wiring ▸ Wires connect to edges**), wires connect to grid points on their boundary (the rect's full perimeter; the circle's four cardinal points) and follow when the shape is moved or resized, but those connection points are never junction-dot sites. The flag is **off for a newly placed shape** (issue #49: most boxes enclose or group part of a circuit, and edge snap targets there stole wire snaps meant for nearby pins); with it off the shape has **no** connection points, dots, snap targets or wire auto-start, and a wire ending on its edge is an ordinary open end. A file saved before format 0.12 loads with it **on** for every box, so existing block diagrams stay wired. Drawing annotations are emitted as standalone LaTeX commands around the main `\draw` block in the generated output.

| Kind | Display Name | Pins | Default Span | Resizable | Inspector Controls |
|------|-------------|------|-------------|-----------|-------------------|
| `text_node` | Text | none | (0,0) | No | Text content field, Font size spinbox (6–72 pt), Bold/Italic checkboxes, Font family combo, Z-order spinbox, Rotation buttons (0°/90°/180°/270°) |
| `rect` | Rectangle | none by default; with `wire_connections` on, edge grid points (any 0.25 GU point on the perimeter) | (1,1) | Yes (corner drag) | Text content field, Font size spinbox, Bold/Italic checkboxes, Font family combo, Line style combo, Border width spinbox (pt), Fill color combo, Move to front/back buttons, Z-order spinbox |
| `circle` | Circle | none by default; with `wire_connections` on, four cardinal points (N/S/E/W = bounding-box edge midpoints) | (0.5,0.5) | Yes (corner drag) | Text content field, Font size spinbox, Bold/Italic checkboxes, Font family combo, Line style combo, Border width spinbox (pt), Fill color combo, Move to front/back buttons, Z-order spinbox |

#### Bipole Component (`bipole`)

The `bipole` kind is a generic labelled rectangular box representing an arbitrary two-terminal subsystem (named "Generic Bipole" to the user; it sits in the **Misc** palette category). Wires connect to its left (`in`) and right (`out`) pins. Although two-terminal, it is **not** emitted via the CircuiTikZ `to[...]` path syntax — it is rendered as a standalone `\node` (see Code generation below), like the other `DrawingComponent` kinds.

| Kind | Display Name | Category | Pins | Default Span | Resizable |
|------|-------------|----------|------|-------------|-----------|
| `bipole` | Generic Bipole | Misc | `in` (0,0), `out` (1,0) | (1,0) | Yes (either endpoint drag) |

**Model:** `BipoleComponent(FontedComponent, StyledComponent, DrawingComponent)` — composes both capability mixins (gains `font_*` for the label and `fill_color`/`line_style` for the box, plus the unified `Component.line_width` for the outline) over the `DrawingComponent` base (`z_order`). `options` holds a CircuiTikZ-style option string; the `t=` slot sets the label inside the box. Other slots (`l=`, `v=`, `i=`) are stored in options but not rendered in the LaTeX output (they don't apply to a standalone TikZ node).

**Canvas rendering (`BipoleItem`):** Extends both `_DrawingAnnotationBase` (for z-order) and `_ResizableTwoTerminalItem` (for span/resize). Draws a rectangle of half-height `_BIPOLE_HALF_H` (0.25 GU) centered on the connecting line, from the origin pin to the terminal pin, using the `fill_color` and `line_style` from the StyledComponent fields and the unified `line_width` for the outline. The pen style is resolved from `line_style` via the shared `_resolve_pen_style()` helper (same mapping as `RectItem`), so dashed/dotted borders render on the canvas. The `t=` label is drawn centered inside the rectangle. Pin dots appear at both endpoints. A square resize handle at the terminal (right) endpoint is shown when selected. The hit region is the full rectangle interior plus the resize handle.

**Resizing:** Dragging the **right (terminal)** endpoint handle changes `span_override` (committed via `ResizeCommand`); dragging the **left (origin)** handle moves the bipole's left end while holding the right fixed (committed via `MoveEndpointCommand`, see the `open` annotation note above). Either resize directly controls the box width in both the canvas preview and the LaTeX output.

**Properties inspector:** The capability sections that apply to a bipole are `BipoleLabelSection` (label `t=` + other options), `FontSection`, `FillBorderSection` (line style + fill), `StrokeWidthSection` (the unified outline width, shared with symbols), `TransformSection` (rotation + mirror), and `LayerSection` (front/back + z-order). See §10.3 for the section architecture. `line_style` is edited through the shared `FillBorderSection` (the same control rect uses), so bipoles support dashed/dotted borders.

**Inline label editing:** Double-clicking a `BipoleItem` activates an inline text editor centred inside the box showing only the `t=` label text (not the full options string). On commit the edited text is spliced back into `options` using `_replace_bipole_label`, preserving all other slots. The painted label is suppressed while the editor is active.

**Fill color, line style, outline width** — fill and line style are carried by the shared `StyledComponent` mixin (same fields as rect): `fill_color: str` (default `""`, TikZ color e.g. `"yellow!20"`, empty = transparent), `line_color: str` (default `""` = the theme ink on canvas / TikZ default black on export; emitted `draw=<c>` so it colours only the stroke), and `line_style: str` (default `""` = solid, raw TikZ tokens e.g. `"dashed"`). The **outline width** is the unified `Component.line_width` (default `0.4` pt) — the same field circuit symbols use for their stroke, so there is no separate `border_width`. Each is saved in JSON only when non-default and rendered on canvas (`_resolve_tikz_color` for fill and line colour — the outline uses `line_color` only in the normal state, so the selection/hover tint still shows; pixel-equivalent width for the outline). **Colour values:** the inspector offers presets (fill: None, White, light tints `gray!15`/`yellow!20`/`cyan!15`/`green!15`/`red!15`/`orange!20`/`violet!15`, `gray!50`, and full yellow/orange/red/green/blue/cyan/violet/black; line: Default, black/gray/red/orange/green/blue/cyan/violet/brown/white) plus **Custom…**, which opens a colour dialog and stores the pick as the xcolor expression `{rgb,255:red,R;green,G;blue,B}` (`style.tikz_rgb_color` / `parse_tikz_rgb_color`) — braced so its commas survive option parsing, and readable by xcolor with no preamble. `_resolve_tikz_color` understands xcolor's base names (with xcolor's RGB values, e.g. `orange` = (255,128,0), so the canvas matches the render), `name!pct` tints, and the `{rgb,255:…}` form. A value no preset matches (hand-authored or custom) shows as an extra combo item carrying the raw TikZ value. Edited via per-field undoable commands (`SetFillColorCommand`, `SetLineColorCommand`, `SetComponentLineWidthCommand`, `SetLineStyleCommand`).

**Code generation:** Bipole is NOT in `_TWO_TERMINAL_KINDS`. It is handled in the same background/foreground drawing-annotation passes as `rect` and `text_node`, via `_bipole_node_line()`. Emits a standalone TikZ node whose dimensions are derived from `span_override` so the box exactly fills the pin-to-pin space (example with a 3 cm custom span):
```latex
\node[draw, minimum width=3cm, minimum height=0.5cm] at (1.5,0) {Processor};
% with fill and outline (line) width:
\node[draw, minimum width=3cm, minimum height=0.5cm, ..., fill=yellow!20, line width=1.5pt] at (1.5,0) {Processor};
% with rotation:
\node[draw, minimum width=3cm, minimum height=0.5cm, rotate=-90] at (0,1.5) {Processor};
% empty label:
\node[draw, minimum width=3cm, minimum height=0.5cm] at (1.5,0) {};
```
`minimum width` = `span_override` length in GU (= cm in CircuiTikZ's default coordinate system); `minimum height` = 0.5 cm (2 × `_BIPOLE_HALF_H_GU` = 2 × 0.25 GU, matching standard bipole height). The TikZ `rotate=` value is the negated canvas rotation (TikZ is CCW, canvas is CW). The style tokens (`line_style`, then `line width=`, then `fill=`) are composed by the shared `compose_style_options()` helper (`app/components/style.py`) and appended when non-default — the same helper used for `rect`. Wires whose endpoints coincide with the bipole's `in`/`out` pin coordinates connect naturally at the node's left/right edges.

**Text node (`text_node`):**  
`TextNodeComponent.position` is the `at` coordinate of the `\node`. `TextNodeComponent.options` is the text content (the `{…}` argument). The following fields on `TextNodeComponent` control text appearance:
- `font_size: float` (default `12.0`) — font size in points; emits `\fontsize{N}` in the `font=` option when it differs from the default.
- `font_bold: bool` (default `False`) — emits `\bfseries` in the `font=` option.
- `font_italic: bool` (default `False`) — emits `\itshape`.
- `font_family: str` (default `""`) — `"serif"` → `\rmfamily`, `"sans"` → `\sffamily`, `"mono"` → `\ttfamily`; empty = document default.

The canvas item draws the text centered at the position using a QFont with matching bold/italic/StyleHint settings so the preview closely matches the LaTeX output. When options is empty a dashed placeholder box with "Text" hint is shown. **Double-clicking** a text node activates inline editing: the drawn text is replaced by a `LabelTextItem` editor centred on the component body, styled with the same font; committing (Enter, Return, or focus-loss) fires the normal `edit_component_options` command; Escape cancels. The properties inspector shows a **Text content** field, **Font size (pt)** spinbox, **Bold** and **Italic** checkboxes, and a **Font family** combo (Default / Serif / Sans-serif / Monospace). Font size changes are undoable via `SetFontSizeCommand`; bold/italic/family changes are undoable via `SetTextStyleCommand`. Code generation emits:
```latex
\node[font=\fontsize{SIZE}{LEADING}\selectfont\bfseries\itshape\sffamily] at (x,y) {text};
% or, when no styling is applied:
\node at (x,y) {text};
```

**Rectangle (`rect`):**  
`RectComponent.position` is the first corner (top-left when span is positive). `RectComponent.span_override` (or `default_span` = (2,2) when not set) gives the offset `(dx, dy)` to the opposite corner. The draw style is carried by the shared `StyledComponent` fields — `line_style` (e.g. `dashed`, `dotted`, `dash dot`) and `fill_color` — plus the unified `Component.line_width` (pt) for the outline, and composed into the `\draw[…]` argument by `compose_style_options()` (the same helper used for `bipole`). The canvas item draws the rectangle with the selected style and shows a square drag handle at the far corner when selected (no circuit pin dots). Resizing via the corner handle is undoable via `ResizeCommand`; style edits via the per-field `SetFillColorCommand` / `SetComponentLineWidthCommand` / `SetLineStyleCommand`.

**Text (block-diagram label).** `RectComponent.options` holds a raw LaTeX text fragment (same convention as a `text_node`: `$…$` typesets as math, plain text renders verbatim) centred inside the box by default. **Anchor** chooses the point on the label, and **Position** chooses the point on the rectangle. Each offers the eight compass directions and Center. Auto anchoring faces the rectangle, and Gap offsets the label outward from an edge. Appearance is controlled by the `FontedComponent` fields (`font_size` default 12 pt, `font_bold`, `font_italic`, `font_family`). On the canvas the fragment is typeset via the shared async `render_async` path (`RectItem._request_vector` → positioned `_vec_path`, raw-text fallback until it renders), mirroring `TextNodeItem`/`BipoleItem`. **Double-clicking** a rect activates an in-place editor (the shared `LabelTextItem`) at the label placement, pre-filled with `options`; **Enter** or focus-loss commits via `edit_component_options` (`EditCommand`), **Escape** cancels — the painted text is suppressed while editing. The text is edited verbatim (no comma↔newline conversion). The **Text content** inspector field edits the same `options`.

**Rectangle interior text.** Properties edits this separately from the
rectangle label. Interior text wraps to the available width, supports left,
center, and right alignment, and stays within the rectangle. Its Text color is
independent of the external label color. Lines are joined with `\\{}` so a
line that starts with `[` is not read as a line-break length, and an empty line
becomes a `\strut`. The canvas draws interior text as plain text (it is not
typeset), so math shows as its source there. The fill opacity
applies only to the background. Label color is independent of the outline and
fill. Circuit-node text and path labels also support independent label color.

**Edge wire connections (opt-in).** When `wire_connections` is on, every 0.25 GU grid point on the rectangle's perimeter (`rect_perimeter_points`, empty when the flag is off) is a wire-connection point — exposed through `component_connection_points` (which returns the perimeter for a rect, named pins otherwise). A wire endpoint landing on an edge is **connected** (no open-circle terminal; see §6.4) and **follows the rectangle** when it is moved (uniform translation) or **resized** (an anchored scale about the fixed corner: a connection point P maps to `position + (P − position)·(new_span/old_span)`, snapped to 0.25 GU, so each edge point stays on its corresponding edge). Move-follow reuses the shared `reshape_wire_points`; resize-follow is computed by `reshape.compute_box_resize_reshape` (applied by `ResizeCommand`, and ghosted from the same function by the live preview in `drag.py`). Rect edge points do **not** trigger junction dots, but **are** offered as wire-drawing snap targets (`nearest_connection_point`) and as **SELECT-mode wire auto-start** targets: clicking an *unconnected* edge point (tightly, within `PIN_GRAB_GU`) starts a new wire there, exactly like clicking a free component pin (`unconnected_pin_at` uses `nearest_connection_point`). The connection points are drawn as small **muted-red dots** around the perimeter (`RectItem._connection_dots_local`, `_CONN_DOT_COLOR`/`_CONN_DOT_R` — smaller and more translucent than a component pin) so the connection rail is visible without being obtrusive (no dots when the flag is off — `_draw_connection_dots`); clicking the rect *interior* (not on a dot) still selects/drags it. `RectComponent.options` holds the rect's centred text, loaded verbatim; its draw style lives in the dedicated `StyledComponent` fields (see §9.4).

New rects default to `z_order = -10` (behind circuit elements). TikZ color strings in `fill=` (e.g. `yellow!20`, `gray!15`) are resolved to Qt colors using the `color!percent` mixing formula (percent% of the named color blended with white) before rendering on the Qt canvas. The hit region for selection is the full rectangle interior (not just a band along the diagonal), so clicking anywhere inside the rect selects it.

**Layering applies to every component and wire.** `z_order` lives on the base `Component` (not just `DrawingComponent`) and on `Wire`, so *any* element can be sent to front/back. The `LayerSection` of the inspector — shared by all `DrawingComponent` kinds (text_node, rect, circle, bipole) — shows **Move to front** and **Move to back** buttons, and wires have the **same buttons** in `WireStyleSection` (§10.3); plain circuit components are layered through the **right-click context menu** (§6.9). All paths drive the shared scene methods `bring_to_front(obj_id)` / `send_to_back(obj_id)`, which operate over **one combined z-stack** of every z-ordered object (every component **and** wire — they share the canvas `setZValue` and the codegen background/foreground blocks): "Move to front" sets `z_order` to `max(all other z-ordered objects' z_orders, 0) + 1`; "Move to back" to `min(…, 0) - 1`. The `0` baseline guarantees front is `≥ 1` (in front of the plain circuit elements at z 0) and back is `≤ -1` (behind them). Each dispatches to `set_wire_z_order` or `set_component_z_order` by id, so the move is undoable (`SetWireZOrderCommand` / `SetZOrderCommand`) and updates the Z-order spinbox. Code generation emits:
```latex
\draw[dashed, line width=1.5pt, fill=yellow!20] (x1,y1) rectangle (x2,y2);
% solid with no extra options:
\draw (x1,y1) rectangle (x2,y2);
% with centred text (emitted as a separate node at the rect centre, after the
% rectangle; default font → no [font=...] bracket):
\draw (0,0) rectangle (4,2);
\node at (2,1) {$H(s)$};
% styled text reuses the text_node font option:
\node[font=\fontsize{10}{12}\selectfont\bfseries\sffamily] at (2,1) {$H(s)$};
```
A text-free rect emits only its `\draw … rectangle …` line (byte-identical to pre-0.4 output); the centred `\node` is added only when `options` is non-empty (`_centered_text_line`, which shares `_font_opts_bracket` with `_text_node_line`).

**Circle (`circle`):**  
`CircleComponent` behaves **exactly like `rect`** — same `StyledComponent` draw style, same `FontedComponent` centred text in `options` (inline edit, inspector Text content + Font sections), same `span_override` = (width, height) bounding box, same corner-drag resize, same default `z_order = -10` — with two differences:
1. **Shape.** `CircleItem` (a subclass of `RectItem` overriding only the outline paint and the hit `shape()`) draws an **ellipse inscribed in the bounding box** — a true circle when width == height, otherwise an ellipse. Code generation emits `\draw[style] (cx,cy) circle (r);` when square, else `\draw[style] (cx,cy) ellipse (rx and ry);` (centre = box centre; `rx = |dx|/2`, `ry = |dy|/2`), via `_circle_line`; a centred text `\node` follows (the shared `_centered_text_line`) when `options` is non-empty.
2. **Connection points.** Only the **four cardinal points** N/S/E/W — the bounding-box edge midpoints (`circle_connection_points`, surfaced through `component_connection_points`) — accept wires, versus the rect's full perimeter. They are drawn as the same muted-red connection dots (`CircleItem._connection_dots_local` returns just the four), are wire-drawing snap targets, and auto-start a wire when an unconnected one is clicked (like rect edges, above). They follow on move (uniform translation) and resize (the same anchored-scale mapping, which keeps each cardinal point on its edge: N/S on the vertical centre line, E/W on the horizontal centre line). `CircleComponent` is a **sibling** of `RectComponent` (not a subclass) so code generation and painting distinguish the two shapes.

**Z-order (`Component.z_order`):** An integer field on the base `Component` (default 0), stored in the JSON file (omitted when 0 for backward compat). Applies to **every** component (plain circuit symbols and the drawing kinds) and, identically, to `Wire`. On the Qt canvas, maps to `QGraphicsItem.setZValue()` for all component items (set in `ComponentItem.__init__` and kept in sync by the `component` setter). In the LaTeX output, controls emission order:
- `z_order < 0` → emitted **before** the main `\draw` block (behind circuit elements in the PDF).
- `z_order > 0` → emitted **after** the `\draw` block and junction/open-endpoint nodes (in front).
- `z_order == 0` → the default layer: a plain circuit component stays in the shared `\draw` path; a drawing annotation is emitted after the block (it is never part of the shared path, so its 0 baseline reads as "in front").

A re-layered (`z_order ≠ 0`) circuit component is emitted in **its own** `\draw …;` statement (or, for a `\ctikzset`-group node like a gate or transformer, its own group) via `_component_layer_lines`. To keep the output compilable, only `z_order == 0` components contribute **named anchors** (`pin_coord_to_ref`); a wire connecting to a re-layered multi-terminal node therefore falls back to **absolute pin coordinates** (geometrically exact — see §7.6) instead of a possibly forward `(node.anchor)` reference. Changed via `SetZOrderCommand` (undoable) through `scene.set_component_z_order()`.

**SetFontSizeCommand:** An undoable command that sets `TextNodeComponent.font_size`.

**SetTextStyleCommand:** An undoable command that sets `font_bold`, `font_italic`, and `font_family` together on a `TextNodeComponent`. All three values are stored and restored atomically so a single undo reverts the entire style change.

**SetZOrderCommand:** An undoable command that sets `Component.z_order` (any component).

The palette shows the **library's own categories** — the CircuiTikZ manual's sections (e.g. Resistors, Cap/Ind, Diodes, Sources, Grounds, Transistors, Tubes, Amplifiers, Blocks, Switches, Logic, Flip-flops, Mux/Demux, Chips, Instruments, Transformers, Misc) in the manual's section order (`_CATEGORY_DOC` in `app/ui/palette.py`), with the bespoke **Drawing** category appended at the end (the bespoke `open`/`short` fold into **Resistors**, the manual section they're documented in, at the **front** where the manual lists them — `short` overrides its library slot in place, `open` is anchored right after it — rather than an invented "Annotations" group). The palette does **not** refine or split the registry categories: there is no engineer-facing remap, no Logic→gates/blocks split, and no Sources→Supplies split — the category a component carries in the data file is the category it appears under. A category the palette has no entry for still appears (after the documented ones), so a new category never silently hides its components. **Within** a category the components are in the **manual's own order**. The generator sorts every component by its **source position** in the manual (`scrape_manual` records each component's `pos`; `generate_library` sorts by it) — the scrape's separate node (`\circuitdesc`) and path (`\circuitdescbip`) passes would otherwise interleave a category's symbols — so `definitions.json`, and hence `REGISTRY`, lists each category's components in the sequence the manual presents them. The palette buckets `REGISTRY` by category (preserving that order) and orders the categories themselves by `_CATEGORY_DOC`.

**Resistors and document symbol style.** The generic resistor, variable
resistor, potentiometer, resistive sensor, and light-dependent resistor
(`R`, `vR`, `pR`, `sR`, and `ldR`) follow the document's `resistors`
style. Fixed American and European counterparts may be mixed in the same
schematic and use explicit CircuiTikZ keywords. European versions of these
parts support fill. Older files retain their component kinds, style, and
connections. The `inductors` axis selects American, cute, or European geometry
for inductors and transformers. The generator stores alternate geometry under
`geometry_key(kind):<value>` and export scopes the settings to the picture.

**Input counts and accessories.** Variable-input gates expose **Number inputs**
in Properties. The IEEE family also exposes **Inner inputs**, where **All**
exports `inner inputs=0`. Up to 32 IEEE inputs are supported. Outer inputs
extend onto a rack, and wires reference the appropriate instance anchors.
Transistor accessory checkboxes compose with the **Source arrow**, **Circle**,
and **Gate options** dropdowns where applicable. **Default** emits no option
for its group. The library stores native combination geometry and measured
accessory pin positions. DIP and QFP chips default to **Straight numbers**,
which can be toggled per instance.

**Logic-gate size (`Component.scale`).** Logic gates (every kind whose CircuiTikZ
keyword ends in `` port``) carry a per-instance uniform size multiplier,
`Component.scale`, edited from the inspector's **Size** dropdown
(`library.gate_scale_options`: 25 %–200 %, floored at 25 %) and **defaulting to
1.0** at placement (`library.default_scale` / `DEFAULT_GATE_SCALE`) — full size, to
match the digital blocks (§5.4). The body scales
about the `out` pin (the origin), and each pin sits at its **true scaled anchor**
(`base × scale`), generally **off the 0.25-GU grid** (`library.gate_layout`
returns `pin_offset == anchor_offset` — no snapping). There is **no lead stub**:
a wire connects at the pin directly, because a wire endpoint **snaps onto a
component pin even when that pin is off-grid** (the pin magnet, §6.4) and that
connection is an ordinary, **styleable** wire. The canvas draws the scaled body
and pin dots at the scaled anchors (`ComponentItem.paint`); `component_pin_positions`
returns the scaled anchors, so wiring/connectivity/component-follow use them. In
the LaTeX output a scaled multi-input gate scales its body **height** (× `scale`,
in the surrounding `\ctikzset` group) and **xscale** (× `scale`, no yscale), which
lands each `.in k` anchor exactly at `base × scale`, so a connecting wire attaches
at the named `(node.in k)` anchor with no bridge lead (§8). Single-input gates
(`not`/`buffer`) have both pins on the x-axis, so they scale by `xscale`/`yscale`
directly. At scale 1.0 gates are unchanged (base pins on the grid).

Because pins are at the true scaled anchor, **any** scale is wire-connectable —
there is no even-input parity constraint and the scale list is no longer
restricted to grid-aligning values. The only off-grid coordinates this introduces
are component pins and the Manhattan corners that route into them; validation
permits those specifically (§3.1).

**Wires follow the pins when the geometry changes.** Both a **scale** change
(`SetComponentScaleCommand`, pins move to `base × scale`) and an **input-count**
change (`SetParamCommand`, the inputs redistribute about the output) relocate a
gate's pins, so connected wires **follow** them — exactly as a move/resize does
(§6.6) — via the shared `_follow_pins`: each connected wire's terminal approach is
re-routed from its last on-grid vertex to the pin's new position with
`route_pin_aware` (the off-grid-aware router, §6.4), keeping the wire valid (only
the pin and its pin-aligned corner are off-grid). Pin identity is by **name** for
a param change: a surviving pin moves to its new position, while a pin that is
**removed** (fewer inputs) leaves its wire snapped to the grid — a valid,
disconnected end the user can rewire. A follow that collapses a wire to a point
removes it; **undo** restores the original wiring (and any removed wire) verbatim,
geometry and style/labels. Without this the wire would keep its old endpoint —
now off-grid and on no pin — making the schematic invalid and the CircuiTikZ
export fail.

**Circuit styles.** The Document panel's **Circuit style** dialog stores explicit
overrides in `config.symbol_style`. It supports the legacy, romano and example
presets, class scale, fill and thickness, modifier thickness, reference length,
border margin, pole settings, crossing defaults and conventions. Class thickness
is a multiplier independent of the per-symbol stroke in points. The preset is
applied before explicit settings in the picture. Local settings take precedence.
The shared resistor and inductor style axes still select the generic shapes.
Generic diodes, logic ports and gas-filled surge arresters resolve their
geometry and pin maps from the fixed shape selected by the document convention.
The corresponding fixed symbols keep their own variants.

**Native symbol settings.** Properties → **Configure symbol…** → **Symbol settings…**
edits scoped CircuiTikZ keys and options. Render measures the SVG and pins before
acceptance. A configuration is stored with the individual part, so another
instance can use the original geometry. Reset restores the library variant.
Surviving pins are matched by native anchor name, including mux/demux side pins.
The normal inspector provides direct controls for passive dimensions and coils.
The symbol settings target CircuiTikZ 1.8.5. Standalone AC and DC symbols,
multi-anode tubes and remeasured transistor records carry their own version
independent of the original library. Transistor accessory combinations can
share a measured pin set. Path endpoints and internal contacts have distinct
names even when the native shape uses the same anchor name. A free wire
end aligned with a moved pin returns to the nearest grid point when its old
alignment is no longer valid. Undo restores the original wire.

### 5.5 Multi-Terminal Pin Geometry — Alignment Procedure

> **Superseded.** This manual procedure no longer applies to the running app.
> Every CircuiTikZ symbol's pins, geometry, and placement are now
> generated by `components/generate_library.py` (which scrapes the CircuiTikZ
> manual and renders each symbol in a **fixed bounding box** with a single constant
> placement origin, at the symbol's true CircuiTikZ size with no grid-alignment
> scale baked) into `components/generated/definitions.json` + `geometry.json`,
> and `REGISTRY`, the codegen tables, and the `svgsym` canvas transform are all
> built from that data. Pins sit at their native (mostly off-grid) anchors;
> wires reach them via the canvas magnet. See
> [`spec/component-pipeline.md`](spec/component-pipeline.md) — that is the
> authoritative reference for the pipeline. The
> detailed steps that once lived here (measure CTikZ anchors → snap to 0.25 GU →
> scale-correct or bridge-lead → re-export SVGs) are now the generator's job.
> Off-grid pins and how a wire still connects to them are specified in
> §3.1 (off-grid exception) and §5.4.

### 5.6 Extensibility

The CircuiTikZ component library is regenerated wholesale:

1. Run `components/generate_library.py` to scrape the CircuiTikZ manual, render each symbol's geometry into `components/generated/geometry.json`, and build `components/generated/definitions.json`. `REGISTRY`, the codegen tables, and the `svgsym` placement all build from this data — no `registry.py`/`circuitikz.py`/`svgsym.py` constants are edited (see [`spec/component-pipeline.md`](spec/component-pipeline.md)).
2. *(Only if a component needs special canvas behaviour.)* Add a `ComponentItem` subclass + an `ITEM_CLASSES` row in `app/canvas/items.py` — for a custom `boundingRect`, hit-testing, or resize. Plain symbols need nothing here: the lookup is `ITEM_CLASSES.get(kind, ComponentItem)`, and the base class paints any kind from its geometry. The palette shows every kind automatically — there is no display-order list to edit.
3. No changes to the schematic model, code generator, or UI layout are required.

(The bespoke non-CircuiTikZ kinds — `open`/`short`/`bipole`/`rect`/`circle`/`text_node` — instead keep a hand-written `ComponentDef` literal in `registry.py`.)

### 5.7 Component Symbol Conventions

All canvas symbols follow **American/IEEE style**, matching the `[american]` CircuiTikZ option used to generate the SVG reference files. This ensures pixel-accurate visual correspondence between the canvas and the compiled LaTeX output.

#### General Drawing Rules

- All symbols are drawn as `QPainterPath` geometry translated from `components/generated/geometry.json`. No external image assets are used.
- Stroke width is `LINE_W` for normal strokes and `LINE_W * 2` for thick strokes (e.g. gate electrodes). At palette thumbnail scale (`_THUMB_SIZE`px), stroke width is reduced to `LINE_W_THIN` to prevent fine detail from filling in.
- Pin indicator dots of radius `PIN_R` are drawn at every `PinDef` offset. They are visible in normal and selected states; suppressed in ghost (placement preview) state.
- No label text is drawn inside palette thumbnails. Component identity is conveyed by shape alone.
- Each symbol is scaled so its bounding box fills the `ComponentDef.bbox` area with consistent padding on all sides.

#### Junction (Connection) Dots

A solid filled dot (radius slightly larger than `PIN_R`) is drawn on the canvas
at every junction coordinate derived per §6.4 (degree ≥ 3). Junction dots are
non-interactive overlay items, drawn above wires, and correspond exactly to the
`\node[circ]` connection nodes emitted by the code generator (§7.6). They are
recomputed from wire/pin geometry whenever the schematic changes; they are not
stored in the model.

Because junction (and open-circle) overlay items are keyed by coordinate, they
are destroyed and recreated whenever geometry changes (e.g. a group rotate),
unlike component/wire items which persist across rebuilds. To avoid a
use-after-free during painting, the scene sets `QGraphicsScene.NoIndex`: the
default BSP index defers item removal, but `_rebuild_items` drops the last
reference to a removed overlay item immediately (PySide then frees the C++
object), so a deferred index would later paint a dangling pointer. `NoIndex`
keeps the scene's item list consistent synchronously with `removeItem`.

#### Open-Circle Nodes (Unconnected Wire Endpoints)

An open circle (same radius as a junction dot, unfilled) is drawn on the canvas
at every wire endpoint that does not coincide with any component pin. Open-circle
nodes are non-interactive overlay items drawn above wires, and correspond exactly
to the `\node[ocirc]` nodes emitted by the code generator (§7.6). Only the first
and last point of each wire are candidates; interior vertices are never open
endpoints. Like junction dots, they are recomputed whenever the schematic changes
and are not stored in the model. During a **live drag preview** (vertex drag or
component drag), open-circle items track the previewed endpoint positions in
real time — they do not wait for the drag to be committed.

#### Open-Circle Nodes (Unconnected Component Pins)

When the **Mark unconnected component pins** display preference (§10.8) is on,
the canvas also draws an open circle (the same `OpenCircleItem`) at every
component pin that nothing connects to — the canvas counterpart of
`generate(..., mark_unconnected_pins=True)` (§7.6), derived from
`unconnected_pins()`. These are kept in a separate `_pin_circle_items` map so
they never collide with the wire-endpoint circles, and are reconciled in
`_rebuild_items` on every schematic change. `SchematicScene.set_mark_unconnected_pins()`
toggles the preference and rebuilds immediately. During a **live drag preview**,
`DragPreviewController.update_pin_circle_preview()` recomputes them from the
dragged components' live positions and previewed wire points so the markers
follow the gesture (e.g. a pin that picks up or loses a wire mid-drag) rather
than waiting for commit. When the preference is off, no such items exist.

### 5.8 On-Canvas Math Rendering (WYSIWYM labels)

Component labels, `text_node` content, and `bipole` box text are shown as
**typeset vector math** (`app/preview/mathrender.py`), so they stay crisp at every
zoom (no raster step). A fragment follows the convention that plain text renders
verbatim and `$…$` spans typeset as math. Two engines produce a baseline-normalised
`QPainterPath`, so labels place identically regardless of which ran:

- **`latex`** (the reference) reuses the symbol toolchain (§5.2): wrap in a
  `standalone` doc → `latex → dvisvgm → SVG` → parse. It passes **`-no-shell-escape`**
  (§8.1) — and this is the **most exposed** LaTeX path, because a label is typeset
  the instant a `.hv` file is *opened*, with no preview/export gesture. Covered by
  `tests/test_latex_security.py`.
- **`ziamath`** is a pure-Python, **no-install** fallback (bundled STIX Two Math /
  DejaVu Sans fonts) that renders a subset, not pixel-exact to LaTeX. It needs no
  `latex`/`dvisvgm`, so packaged builds show labels even where TeX is absent. Its
  fonts and `latex2mathml`'s symbol table load at import time, so the frozen bundle
  must ship all three packages' data (guarded by `test_mathrender.py`); a missing
  module/data degrades to raw text with a one-time warning rather than crashing.
  `ziamath.Text` prints text outside `$…$` verbatim, so before typesetting,
  `_text_mode_for_ziamath` makes those parts read as LaTeX text mode does:
  unescaped grouping braces are removed, `~` and the spacing commands (`\,` `\;`
  `\:` `\ ` `\quad` `\qquad` `\enspace` `\thinspace`) become a space, `\!` nothing;
  `$…$` spans and escapes (`\$`, `\{`) are untouched. A fragment with nothing
  visible left (`v^={\,}`, a voltage with no name) renders nothing, as with
  `latex`, while its slot still draws the `+`/`−` or arrow. Previously the
  fallback printed the literal `{\,}` (pinned by `test_mathrender.py`'s
  `…ziamath_renders_blank_text_as_nothing` and `…text_mode_for_ziamath`).

**Engine selection.** Auto: `latex` when `latex`+`dvisvgm` are on `PATH`, else
`ziamath`. A debug preference (§10.8) forces `ziamath`; toggling it re-typesets all
labels via `SchematicScene.retypeset_labels()`.

**Document label preamble.** The renderer is otherwise document-agnostic, so the
active document's `siunitx` setting (§7.2) is mirrored into it via
`set_label_preamble`, which splices `\usepackage{siunitx}` into the label
template's preamble (the `%PREAMBLE%` slot) and folds the preamble string into
both the disk and in-memory cache keys (so siunitx and non-siunitx renders of the
same fragment never collide; a change clears the memo). `SchematicScene` calls it
on document load (`set_schematic`) and on a live toggle (then `retypeset_labels`).
Only the `latex` engine honours it — `ziamath` has no preamble and cannot load
siunitx. See §7.2 for why the free-form custom preamble is *not* forwarded.

**Per-side placement (orientation-aware).** The options string is parsed into the
side-placed slot families (`l`/`v`/`i`/`a`; the in-body `t=` and styling flags are
excluded). Each slot is placed **traversal-relative** to the component's on-screen
lead axis: a per-family default side (`l`/`i` above, `v`/`a` below) with `^`/`_` overriding
it, centred on the component and cleared past the body. Because the preview's Y-flip
makes the rendered PDF match the canvas, the on-screen side equals the side
CircuiTikZ draws — for rotated/mirrored bodies too. Resizable components
(open/short/bipole) track their actual span, not the registry bbox. A **voltage
source** flips its default (unsuffixed) `v=` to the opposite side (CircuiTikZ's
source convention); explicit `v^`/`v_` are not flipped. "Voltage source" means the
`_VOLTAGE_SOURCE_KINDS` set in `app/canvas/items.py`: every Sources symbol whose
keyword names a voltage source, plus the voltage-like symbols whose keyword does not
(batteries, `dcvsource`, `esource`, `vsourcetri`, `pvsource`, `pvmodule`,
`empty controlled source`), as measured by compiling each one. Slot labels are
counter-rotated upright and stack outward when several share a side.

**Voltage/current decorations.** Each `v=`/`i=` slot draws a CircuiTikZ-style mark
beside its text: for `v=`, american `+`/`−` signs at the two terminals or, when the
document `voltage_style` is european, a curved voltage arrow; for `i=`, a bare
arrowhead riding a lead (centred on the line for bodyless `open`/`short`). By
default it rides the exit lead in the traversal direction. The lead and direction
follow CircuiTikZ (`mathrender.current_arrow_placement`): `<` reverses the
direction; with both a direction and a side modifier, their order picks the lead
(`i^>`/`i_<` exit, `i>^`/`i<_` entry); otherwise `i<` rides the entry lead. A
**voltage source** puts every arrow without a side-then-direction key on the *entry*
lead, and a plain `i`/`i^`/`i_` there points toward the first pin. The `^`/`_` side
modifiers pick the label side independently. The document `voltage_style`/`current_style`
(§7.2) selects american vs european; changing it calls
`SchematicScene.relayout_annotations()`. This is a convention-faithful
representation, not a pixel-exact copy of CircuiTikZ's geometry. A component may opt
to centre its label *over* the lead axis (the `open` annotation does, with an opaque
backdrop so the line doesn't run through the text); centred labels draw no ±/arrow
decoration.

**Hover association.** Hovering the body or any of its slot labels highlights the
whole group, so it is clear the labels belong to that component.

**Caching & async.** Renders are cached in-process and (for LaTeX) on disk, keyed
by content with a version prefix; only successes are cached, so a transient failure
is retried rather than poisoning a fragment. `render_async` runs the compile off the
UI thread on a small pool and delivers the result back on the UI thread; until it
arrives the item shows raw text, so the canvas never blocks. **A worker produces
only the Qt-free SVG string** (`_render_svg`: ziamath's in-process generator, or the
disk-cached `latex`); the **`QPainterPath` is built on the UI thread** in the
dispatcher (`_path_from_svg`). This matters: constructing Qt objects on a worker
while the UI thread garbage-collects corrupts the heap (a cross-thread segfault that
hit rendering-heavy sessions, reliably on aarch64 — Raspberry Pi). Building the path
only on the UI thread removes Qt-object creation from workers entirely (verified:
0/30 vs ~1/15 crashes on aarch64). All results flow through one process-lifetime
dispatcher created on the UI thread (a per-request QObject would be destroyed
off-thread — a separate Qt-undefined-behaviour segfault class pinned by
`test_mathrender.py`); ziamath layout is serialised behind a lock.

### 5.9 Quarter-Grid Placement

The minor grid is **0.25 GU** (§3.1). This granularity exists because some
CircuiTikZ shapes are not symmetric about a half-grid point — most notably the
IGFET MOSFET (`nigfete`/`nigfetd` and the p-channel variants), whose gate sits
≈0.27 GU below the drain–source centre. Anchored at its (grid-aligned) gate pin,
the transistor body lands ~0.25 GU off from where a symmetric 2 GU bipole
(source, R, C) centres; nudging it one minor cell (0.25 GU) lines its body up
with the neighbouring bipoles.

Because pins, wire vertices, and junctions **all** live on the same 0.25 grid,
this needs no special-casing:

- Arrow keys nudge the selection one minor cell (0.25 GU) in any direction via
  the normal `MoveCommand`; connected wires follow (§6.6) and an auto-elbow lands
  on a 0.25 node, so the result is grid-valid regardless of direction — there is
  no "perpendicular-to-a-lead" failure and no nudge is ever rejected.
- A plain **click** (press+release with no drag) preserves the component's
  position — `commit_component_drag` detects that the item never left its start
  position and pushes no move. A real **drag** re-snaps to the 0.25 grid (the
  component is live-snapped during `mouseMoveEvent`).

### 5.10 Custom Components

A **custom component** lets the user add a component that the bundled library does
not provide, by *customising a base built-in*. The user picks a base kind (e.g.
`transformer`), supplies scoped `\ctikzset` settings and extra CircuiTikZ options,
and Heaviside renders that exact configuration through the same measure-and-parse
pipeline the offline generator uses (`app/components/render.py`) — capturing the
drawable geometry and measuring the named anchors under the customisation.
Most kinds retain the base pin list. For **custom muxdemux** nodes, Heaviside
reads the rendered node's counts and active pin lists from CircuiTikZ. It
measures only the selected leads, including ranges in the four `draw only … pins`
options. The logical names (`L1`, `R2`, `T1`, `B1`, etc.) retain their side and
index when labels change. Re-render an older definition in **Edit** to refresh
its stored pin list. The creator/editor dialog
(`app/ui/custom_component_dialog.py`) has a **searchable** base picker (an editable,
contains-match combo over the ~400 base kinds). Capture is an **explicit Render step**:
**Render** runs `build_custom` *and* compiles a literal LaTeX raster in a background
thread (so the UI stays responsive) and shows **two side-by-side previews** — the
**canvas representation** (the captured symbol with its **anchor points marked**) and the
**rendered TeX** image — so the result is reviewed before accepting. **OK** is enabled only
once a render has succeeded for the current inputs, so accepting is instant (no capture
lag). `latex`/`dvisvgm` are required to *create or edit* a component but **not** to open
a file containing one (the captured geometry is stored).

**Creating, editing, deleting (§10.2).** New components are created from **Edit ▸ New
Custom Component…** or the **+** tile in the palette's always-present **User Defined**
category (the default category name, `custom.CUSTOM_CATEGORY`; `ComponentPalette` emits
`new_custom_requested`). Each custom tile carries a right-click
**Edit…**/**Add to Library**/**Remove from Project** menu (`edit_custom_requested`/
`add_to_library_requested`/`delete_custom_requested`). Editing
opens the dialog pre-filled and **keeps the component's kind**, so the new definition
replaces the old in place and every placed instance is rebuilt with the updated
geometry/anchors (`scene.reload_components`, which preserves the undo stack). Removal from the project is
**blocked while the component is placed** on the canvas (the user removes those instances
first — an undoable canvas edit); custom-component CRUD is itself **not** on the undo
stack (it mutates `Schematic.custom_components` directly and marks the document modified).

**Libraries.** Custom components can be shared between projects through **component
libraries** (`app/schematic/component_library.py`, Qt-free). A library is a **folder on
disk** holding **one `.hvc` file per component**: the same JSON as a
`custom_components` entry in a `.hv` file, plus the file-format `version`, which is
gated exactly like a `.hv` (a file from a newer build is skipped and listed as
unreadable rather than loaded and stripped on a later write). Files are written
atomically (temp file, then rename) as indented JSON so a library can live in git.

- **Folders.** The default library, **My components**, lives in the app data directory
  (`preferences.default_library_path()`) and is created on first use; it is always
  listed first and cannot be removed. Other folders (a git repository, a shared drive)
  are added in the management dialog; the settings store **only their paths**
  (`Preferences.library_folders`, `libraries/folders`). A folder the user cannot write
  is **read-only**: it can be placed from and copied out of, but not changed. The main
  window watches the folders (`QFileSystemWatcher`) and re-reads a library when its
  folder changes on disk.
- **Copies, never links.** Placing a library component **copies its definition into the
  project** and starts placement, so a `.hv` never depends on a library and no new
  fields are saved. A project's components appear only under **This project**; adding
  one to a library is always the explicit **Add to Library** action (no silent import).
- **Names.** Names are unique **within a library**, compared on the filename without
  case: `My Amp` is stored as `my-amp.hvc` (`component_library.file_stem`). A project
  and a library may each hold a component with the same name; the palette shows each in
  its own section. Only when one would **replace** the other (placing a library
  component whose kind the project already has, or adding a project component to a
  library that already has its name) are the definitions compared
  (`same_definition`, every saved field): identical means nothing happens (the existing
  copy is used); different asks the user to **keep the existing one**, **replace it**
  (replacing a project component rebuilds its placed instances), or **keep both** under
  a new name (prompted until the name is free).
- **Two deletes.** **Remove from Project** drops the project's copy (blocked while
  placed, above) and leaves libraries alone. **Delete from Library…** moves the file to
  the **Trash** (`QFile.moveToTrash`; a failure is reported and the file kept);
  projects keep their copies.
- **Palette.** The User Defined category shows a **This project** section (with the
  **+** tile) and then one section per library, in order, marked read-only where it
  applies; an empty library shows a hint. Library tiles render from the file's own
  definition, registered under a private kind only for the duration of the thumbnail
  render, so they never shadow or replace a project component of the same name.
  A library tile's menu offers **Place**, **Rename…**, **Copy to ▸**, **Move to ▸**,
  **Delete from Library…**, and **Manage Libraries…**. Search also matches library
  components by display name.
- **Management.** **Edit ▸ Manage Component Libraries…** (also the palette's **Manage
  Libraries…** link) opens `app/ui/library_dialog.py`: a tree of libraries and their
  components (unreadable files are listed by message), with **Add Folder…**,
  **Remove Folder** (forgets the folder; files stay on disk), **Show Folder**,
  **Rename…**, **Copy To…**, **Move To…**, and **Delete…**, which reuse the main
  window's handlers. None of the library actions are on the undo stack.

**Data.** A `CustomComponentSpec` (`app/components/model.py`) holds the base kind,
the scoped `ctikzset`, the `extra_options`, the re-measured `pins` (name / offset /
anchor), the `bbox`, the `default_span`, and the captured `geometry`. Specs live on
the document (`Schematic.custom_components`, §4.4) so they travel with the `.hv` file
(format 0.11, §9.4). `app/components/custom.py` builds a spec (`build_custom`) and
converts it to a runtime `ComponentDef` (`spec_to_component_def`) whose
`tikz_keyword`/`label_slots` are inherited from the base and whose `base_kind`,
`ctikzset`, `extra_options`, and `geometry` carry the customisation.

**Loading and validation.** The reader constructs custom symbols from the
document's definitions before validating wires. Validation uses the saved
pin offsets with the instance's rotation and mirror, including the off-grid
pin lines in §3.1. This works before runtime registration and when another
open document defines a different part under the same name.

**Runtime registration.** Custom components are document-scoped, so they are injected
into the registry at runtime rather than baked into the bundled library.
`registry.sync_runtime_components(schematic)` (called by `scene.set_schematic`, which
fires `document_replaced` for the palette) scrubs the previous document's customs and
registers the current document's; `register_runtime_component` adds the def to
`REGISTRY` and the captured geometry to the canvas store
(`svgsym.set_runtime_geometry`, consulted by `symbol_paths` ahead of the bundled
geometry). The captured geometry is rendered in the **same fixed bounding box** as
the bundled library, so it places through the shared `origin_svg` transform with no
per-component origin. The palette lists custom kinds in the **User Defined** category
(`refresh_registry`).

**Codegen.** A custom component takes its classification and
`tikz_keyword` from its **base kind** — codegen resolves an *effective kind*
(`_eff_kind`) so the import-time classification tables need no rebuild. Its
`extra_options` are appended to the node/path bracket, and its scoped `ctikzset` is
emitted in a local group (`{ \ctikzset{…} \draw …; }`) — both node-style and
path-style — so the settings do not leak to other components. Codegen uses the
captured pin-to-anchor map for named references, including a transformer center tap
(`(node_id-L1.midtap)`, §7.6). No preamble macros are needed (Phase 1 customises an
existing kind; a future raw-TikZ mode would add them).

**Cross-document copy (§6.7).** The copy/paste clipboard carries the *definitions* of any
custom components in the copied selection (`scene._clipboard_custom_specs`, captured in
`copy_selection`). The clipboard survives a document swap (`set_schematic` does not clear
it), so copying a placed custom component in one document and pasting it into another works:
`paste` first imports any clipboard custom definitions the target document lacks
(`_import_clipboard_custom_components` — adds them to `Schematic.custom_components`,
registers them at runtime, and emits `custom_components_changed` so the palette refreshes),
then the pasted instances resolve against the registry. A same-named definition already in
the target is kept (not overwritten). Like all custom CRUD this import is off the undo stack
(an undo of the paste removes the pasted instances but leaves the imported definition).

**Stroke colour and dashes.** Captured geometry carries each path's stroke colour and
dash pattern (`render.parse_geometry` records `stroke` and `stroke-dasharray`;
`svgsym.SymbolPath` carries `stroke_color`/`fill_color`/`dash`), so a custom component
drawn with `color=…`/`dash=…` renders faithfully on the canvas and in the creator preview.
A **default-black** stroke maps to the theme ink (so ordinary symbols still follow
light/dark mode, `svgsym.effective_color`); an explicit colour is honoured verbatim. Dash
lengths (SVG-pt) are converted to `QPen` dash units — multiples of the pen width — by
`svgsym.dash_for_pen`. Built-in symbols are solid black and carry neither, so they are
unaffected. On the canvas a user-set line colour / line style (§7.8) takes precedence over
these captured values; in the generated LaTeX the symbol's own `color=`/`dash=` options
(inside `to[…]`) are more specific than the outer `\draw[…]` and win, so for a custom
component that sets its own colour the user's line colour is not visible in the output.

**Validation.** Invariant 1 (§4.5) accepts a `Component.kind` that the document
declares in `custom_components` even when its runtime registration is not in effect,
so a saved document is self-describing.

---

## 6. Canvas Behavior

**Reusable subcircuits and declared shapes.** Edit → **Create subcircuit from
selection…** captures built-in parts and wires in a single relative path.
The dialog proposes free pins and wire ends as external terminals. Blank
names omit a terminal. Properties → **Edit parameters…** changes the instance's
label values, indexed by part order. Edit → **Import declared shape…** accepts
a supported PGF node or CircuiTikZ bipole declaration and named anchors.
Path endpoints are implicit. The renderer checks the drawing and terminal map
before registration. These definitions travel with the document as custom
components and use the existing runtime registry and clipboard workflow.

### 6.1 Interaction Modes

The canvas operates in one of the following mutually exclusive modes at any time:

| Mode | Trigger | Cursor |
|------|---------|--------|
| **Select** | Default; press `S` or `Escape`; click ↖ in tool ribbon | Arrow |
| **Place** | Click a palette entry, or press a component key (§10.2) | Crosshair (+ ghost component) |
| **Wire** | Press `W`; click ⌁ in tool ribbon | Crosshair |
| **Pan** | Press `P`; click ✋ in tool ribbon; or hold `Space` + drag (transient) | Open/closed hand |

**Select**, **Wire**, and **Pan** are the three primary tools and are always accessible via the tool ribbon (§10.7). **Place** is entered automatically by clicking a palette entry and exits to **Select** on `Escape` or right-click. The tool ribbon buttons stay in sync with keyboard-driven mode changes.

The view sets the cursor from the current mode (`SchematicView._apply_mode_cursor`, driven by `mode_changed`): a **crosshair** (`Qt.CrossCursor`) while **wiring or placing** — both are click-on-canvas-to-add modes, and Wire in particular has no ghost to signal itself, so the cursor is the affordance — an **open hand** for pan (closed while dragging), and the default **arrow** for select. A transient `Space`-pan restores the mode's cursor on release (so wiring stays a crosshair), and per-item hover cursors (a wire's move cursor, a text node's I-beam) still take precedence when the pointer is over them.

**Wheel navigation.** The unmodified mouse wheel zooms. Shift + wheel pans
vertically and Ctrl + wheel pans horizontally.

### 6.2 Component Placement

1. User clicks a component in the palette → canvas enters **Place** mode.
2. A ghost (semi-transparent) rendering of the component follows the cursor, snapping to 0.25 GU. The ghost is built at the kind's **default placement scale** (`library.default_scale` — compact for logic gates, §5.4), so the preview matches what `place_component` will commit.
3. Left-click places the component at the snapped position and records an undoable `PlaceCommand`.
4. Right-click or `Escape` cancels placement and returns to **Select** mode. `Escape` is registered as a **window-level shortcut** so it fires regardless of which widget (palette, canvas, etc.) currently holds keyboard focus — clicking a palette entry to start placement does not require a subsequent click on the canvas before Escape works.
5. After placement, the canvas remains in **Place** mode for rapid repeated placement of the same component type.

**Automatic references.** By default, placing a resistor, capacitor, inductor, transistor or diode
assigns the next label in its family, including variants of the same part.
Each family has its own sequence. Resistors, capacitors, inductors and diodes
use the path label with prefixes R, C, L and D. Transistors use node text with
prefix Q. The first resistor gets `l=$R_1$`. Multi-digit
subscripts use braces. The sequence uses the current document's count and
highest existing reference. Pasting a numbered part assigns a fresh reference
while preserving custom labels. Undo and redo restore the stored references.
The **Appearance** preference affects future placements and pastes only.

**Drag-to-place by length (path symbols, issue #49).** For a length-resizable path
symbol (`library.is_length_resizable`: R, C, L, diodes, sources, …) the press that
places it also starts a **drag gesture**, like drawing `(0,0) to[R] (5,0)` in
CircuiTikZ: holding the button and dragging lays the part from the press point
toward the cursor, and the release commits it.
- The press places the default part as above (`PlaceCommand`); a **release without a drag** (or a drag shorter than `_STRETCH_MIN_GU` = 0.5 GU, so jitter doesn't rotate it) keeps it.
- During the drag the placed item is hidden and the ghost previews the stretched part (`_update_place_stretch`). The far end magnet-snaps like a span placement (`_span_snap_target`: pin/wire, else grid).
- **Rotation** is the 45° step whose axis is closest to the drag (`_stretch_params`, found by trial through `component_pin_positions`, so it honours the placement mirror); **length** is the drag projected on that axis, floored at the natural length (lengthen-only, §5.7), stored in `span_override` unrounded so a 45° drag lands exactly on its end point.
- On release the default placement is undone and the stretched one placed (`place_component(…, rotation, span_override=(length, 0))`), so the gesture is **one undo step**; Place mode re-arms with the normal ghost. **Escape** mid-drag keeps the default placement (and un-hides it).

**Rectangle placement.** Press at one corner and drag to the opposite corner.
The ghost previews the signed horizontal and vertical offsets on the minor grid.
Release commits one rectangle in one undo step and re-arms placement. A click
or a drag with zero width or height uses the default size. Escape cancels the
uncommitted rectangle.

**Two-click span placement (voltage/current annotations).** The `open` (voltage)
and `short` (current) annotations — the resizable two-terminal line kinds in
`_SPAN_PLACE_KINDS` — are placed by a **two-click span gesture** instead of the
single-click ghost-follow above, because their geometry *is* a span the user
draws:
- Choosing one in the palette enters **Place** mode but shows **no ghost yet**.
- The **first** left-click anchors the **origin** and spawns the ghost, which then stretches from the origin to the cursor (via `set_preview_span`).
- The **second** left-click sets the **terminal**; the annotation is committed with `position` = origin and `span_override` = end − origin (a `PlaceCommand`), then the gesture re-arms (Place mode stays active) for the next one.
- **Endpoints magnet-snap to pins/wires.** Each click (and the live ghost) snaps through `_span_snap_target` — the **same magnet wire drawing uses** (`wire_snap_target`): onto a nearby component pin or wire if one is in range, else the 0.25 GU grid node. So a voltage/current annotation can be drawn exactly across a component's two pins. (A pin landing may be off-grid — a scaled gate pin — which is fine: `validate()` constrains wire vertices to the grid, not component positions.)
- A zero-length second click (end == origin) is ignored, so a double-click never drops a degenerate annotation. **`Escape`** abandons the gesture and returns to Select; a **right-click** mid-gesture abandons the in-progress span (re-arming), and a right-click while awaiting the first click leaves Place mode. Rotation/mirror keys do not apply during a span placement — the orientation comes from the two clicks. Both endpoints (placement and later resize) use the 0.25 GU node grid.

### 6.3 Component Selection and Movement

- Left-click a component to select it (deselects others). Pressing on a
  component's **body** selects/drags it; pressing on a free pin instead starts a
  wire (see §6.4 "Auto-enter wire mode").
- **`Shift+click`** (or `Ctrl`/`Cmd+click`) adds an item to — or toggles it in —
  the selection, building a multi-selection. (Qt's own additive modifier is
  Ctrl-only, so the scene handles this explicitly in `mousePressEvent` to also
  honour Shift.) The hit-tested item is resolved by `_selectable_item_at`, which
  mirrors a plain click: it returns the top-most item whose **own** shape is under
  the cursor and is directly selectable, and does **not** climb from a
  non-selectable child (a slot label / annotation decoration) to its parent. This
  matters where an `open`/`short` annotation's arrow and label float across the
  elements it measures — a modifier-click on such an element selects the element
  beneath, exactly as a plain click would, rather than the annotation.
- Rubber-band drag (drag on empty canvas) selects all components and wire segments within the rectangle.
- `Ctrl+A` selects all.
- Selected components can be dragged; the component item snaps to 0.25 GU **during** the drag (not only on release), so the visual position always lands on a grid point. Movement records a `MoveCommand`. Component drag/selection is enabled **only in Select mode** — in Place/Wire/Pan modes component items are non-movable and non-selectable so a stray press cannot desync an item from its model position.
- **Pin-to-pin alignment (off-grid, §5.9).** While a **single** component is dragged, its origin also snaps so one of its pins lands on another component's **off-grid pin axis line** — the same "artificial grid line" mechanism wire ends use (`_all_offgrid_pin_axes`). So a resistor can be lined up exactly with a transistor's off-grid collector/base, eliminating the tiny jog a 0.25-grid-only snap would leave. `scene._resolve_component_origin` builds the candidate origins (for each pin offset and each other component's off-grid axis, `axis − offset`) and picks the nearer of those or the plain grid node (ties → the grid, so it is not sticky); a faint **guide line** (`_show_guides`) marks the axis the pin landed on. The component never aligns to its own pins (the dragged id is excluded). The resolver runs in both the live preview (`mouseMoveEvent`) and the commit (`commit_component_drag`) so they agree — the resulting origin may be **off-grid**, which is valid (only wire vertices are grid-constrained, §4.5 invariant 3). Group drags keep the plain grid snap.
- **Wires follow the components they connect to.** When a component moves (by drag or by arrow-key nudge), any wire endpoint coinciding with one of its pins moves by the same delta — **provided that pin is the wire's sole lead.** A connected endpoint that would leave its adjacent segment diagonal gets an auto-elbow inserted to stay Manhattan; if both ends of a wire ride the same move, the whole polyline translates rigidly. **Junction re-stretch rule.** If a moving pin sits on a coordinate where **two or more wire endpoints** coincide (a junction — e.g. a component pin dragged onto a node where a rail is split), those wires do **not** follow (only a pin that is the *unique* wire endpoint at its coordinate carries its lead — the `endpoint_count == 1` gate). Dragging every stub off the node would tear the rail apart and leave overlapping segments and a phantom junction dot. Instead the component **stays connected**: the move reshape (`reshape.compute_move_reshape`, applied by `MoveCommand`) grows a fresh **re-stretch lead** from the node (the pin's pre-move coordinate) to the pin's new position — a `route()`-shaped 2-segment Manhattan wire with a new id, captured for exact undo (removed on undo, re-added on redo). So dragging a component onto a junction (its single lead collapses and is removed) and back **fully restores the original topology** — the lead re-grows identically. The live drag preview ghosts these leads (`DragPreviewController._update_restretch_preview`, throwaway non-interactive `WireItem`s) so the preview matches the committed result rather than showing a momentarily-disconnected component. (The all-components-moved and explicitly-selected-wire cases below still translate rigidly regardless, and create no re-stretch leads.) **When all components in the schematic are moved together (select-all drag), every wire translates rigidly regardless of connectivity** — free (open-circle) endpoints move with the rest of the circuit instead of being left behind. **Explicitly-selected wires** (rubber-band selection includes wire items) are also translated rigidly as part of the drag — the scene passes the selected wire IDs to `MoveCommand` via the `wire_ids` parameter, and the preview treats those wires the same way. The reshape is part of the same `MoveCommand` and is fully reversed on undo. A live ghost of the reshaped, simplified wires is shown during the drag.
- **Whole-wire drag (move a wire).** Pressing a wire's **body** (not a vertex handle, mid-label, or endpoint handle — those gestures take priority) and dragging translates the whole wire. The pressed wire is selected if it wasn't, and every selected wire translates together; the scene drives this through `DragPreviewController.preview_wire_drag` (live ghost) and commits a `MoveCommand([], delta, wire_ids=…)`. **Junction taps follow.** Any *other* wire joined to a translated wire at a shared vertex or segment point has that shared point move by the same delta and reshapes Manhattan to stay connected, while its far (e.g. pinned) end stays put — so dragging a bus repositions it without detaching its taps. (Implemented in `reshape.compute_move_reshape`: a non-explicit wire endpoint that lies on a translated wire's pre-move polyline, `_point_on_polyline`, is treated as a hit.) The whole move is one undoable step.
- `Ctrl+R` rotates the selection CW around the bounding-box centroid of the selected component positions (snapped to 0.25 GU) in **45° steps**; records a `GroupRotateCommand`. When a single component is selected the centroid equals its own position, so it spins in place. **The step falls back to 90° when a wire is part of the selection** — rotating free wire vertices by 45° would leave them off-grid on no pin axis (invalid); a components-only rotation steps 45° and reshapes connected wires to follow (an internal wire is re-routed between the moved pins; a boundary wire reshapes; both stay valid). Connected wires are reshaped or rotated according to whether their other endpoint is inside or outside the selection (see §6.6 `GroupRotateCommand` note). `Component.label_offset` is cleared for each rotated component so the label auto-repositions. In **Place** mode `Ctrl+R` cycles the ghost's rotation by 45° instead.
- Arrow keys nudge selected components by `NUDGE_GU` (0.25 GU, one minor-grid cell) per keypress, in any direction. Connected wires follow (§6.6) and stay grid-valid.
- `Delete` or `Backspace` deletes the current selection — components (and any wires connected to their pins) **and** any directly-selected wires; records a `DeleteCommand`.

### 6.4 Wire Routing

A wire is an ordered list of Manhattan-routed points (§4.3). The whole feature is
built on **one** routing primitive and **one** simplification pass, reused by
every code path (drawing preview, drawing commit, vertex drag, component
follow). Duplicating the corner/elbow math across paths is the historical source
of preview-vs-commit disagreement and accumulating vertices, and is prohibited.

The same single-source rule applies one level up. The wire-follow/reshape rules
for component moves, whole-wire drags, box resizes, terminal-pin drags, and
vertex drags are defined **once**, as pure Qt-free functions in
`app/schematic/reshape.py` (`compute_move_reshape`, `compute_pin_drag_reshape`,
`compute_box_resize_reshape`, `reshape_wire_points`, `move_vertex_points`,
`reshape_junction_wire`). They mutate nothing and return a `WireReshapeResult`
(new point lists plus collapsed/contained/re-stretch side-effect info); the
undoable commands **apply** the result (keeping their verbatim-undo
bookkeeping) and the drag previews **render** the same result as ghosts, so a
preview cannot disagree with the committed outcome. `tests/test_drag_parity.py`
pins this with end-to-end gesture scenarios asserting that the last-frame ghost
geometry equals the post-commit model exactly — re-forking a rule fails those
tests.

#### The routing primitive

`route(a, b)` returns the Manhattan path between two points as either `[a, b]`
(when they already share an x or y) or `[a, corner, b]` (one auto-corner). The
corner orientation defaults to **dominant axis** (`vfirst=None`): travel along the
longer axis first — horizontal-first when `|bx − ax| ≥ |by − ay|`, otherwise
vertical-first. A caller may pass `vfirst` to force the orientation. An "elbow"
inserted to keep a shifted segment Manhattan is simply `route(a, b)` with the
corner orientation the caller needs — the same function, never a re-implementation.

**Drawing uses a heading memory.** While a wire is being drawn, the scene passes
`route_pin_aware` (and thus `route`) a `vfirst` derived from the cursor's **locked
out-direction**: the first leg keeps the axis the cursor first went out along
(`SchematicScene._update_wire_heading` locks it once the cursor leaves the last
vertex by ≥ 0.5 GU with a clear dominant axis; reset at each committed vertex).
So if you go out horizontally and then drag down, the elbow stays *right-then-down*
instead of flipping to *down-then-right* once the vertical leg grows longer — the
wire traces the path the cursor took. There is still no modifier key; the user
steers by dropping intermediate vertices, and the memory just makes the default
elbow match the gesture. (A **single-axis** off-grid pin's lead direction still
overrides the heading — the adjacent leg keeps the pin's lone off-grid coordinate
so the wire continues along the lead. But a pin off-grid in **both** axes — the
thyristor/triac gate — has no single lead axis, so it follows the heading: *either*
orientation keeps a valid corner because the corner inherits one of the pin's own
off-grid coordinates, so you can route up/down from the gate exactly as you route
left/right. See `route_pin_aware`, §5.4.)

#### Routing styles — Manhattan and La Plata (45°)

Wires are drawn in one of two **routing styles** (`model.ROUTING_STYLES`), selected
from the wiring quick-bar (§10.x — two mutually-exclusive tiles, the active style
shown checked):

- **Manhattan** (default) — the axis-only elbow described above.
- **La Plata** — adds a **45°** leg (octilinear routing), for the diagonal
  connections the CircuiTikZ manual uses in a few figures. `route_diagonal(a, b)`
  returns `[a, b]` for an axis run or a clean single diagonal (`|dx| == |dy|`), else
  `[a, corner, b]` with an **axis-first** corner: a straight axis leg leaves `a` along
  the longer axis, then a 45° leg angles into `b` (the diagonal sits at the target end,
  matching the manual's "run straight, then angle in" figures).

**No new grid is needed.** A 45° leg has slope ±1, so between two 0.25-GU lattice
points it threads a grid node at every 0.25 step — the corner is automatically
on-grid. The lattice and the snapping (§3.1, including pin-axis alignment) are
unchanged; the style only changes the leg *shape*. The scene's `_route` picks the
style from `SchematicScene._wire_routing` (set by `set_wire_routing`), so the draw
preview and the commit agree. Validation invariant 4 accepts a segment that is
horizontal, vertical, **or** exactly 45° (`|dx| == |dy|`); any other slant is still
an error.

The routing style is **editor state, not document data** — it shapes the router, not
the stored geometry (a diagonal segment is self-describing in `Wire.points`), so it
is **not** persisted and the `.hv` format is unchanged. (A file that *contains* a La
Plata wire will not load in a build without 45° support — its validator rejects the
diagonal — but a Manhattan-only file stays fully cross-compatible.)

**Off-grid pins.** La Plata routing also works **off an off-grid pin** — a scaled gate
or a **45°-rotated component** — and the 45° leg comes *straight off the pin* with no
Manhattan jog (`route_pin_aware` → `_route_diagonal_pin_aware`): drawing **from** an
off-grid pin uses a **diagonal-first** elbow (`_route_diagonal_first`, the mirror of
`route_diagonal`), so the diagonal touches the pin; ending **on** one uses the
diagonal-last `route_diagonal`. The elbow corner lands on the off-grid pin's **45° line**
(`x − y` or `x + y` constant) — an "artificial 45° grid line" through the pin — which
validation permits (§3.1), so the wire is valid without bridging onto the grid. (For a
45°-rotated component whose pin sits on a grid-threading diagonal, the corner is simply
on-grid; otherwise it rests on the pin's diagonal.)

**v1 limitations** (documented, not silent): (a) **line-hops are not drawn on
diagonal segments** — `_axis_segments` only yields horizontal/vertical segments, so a
crossing involving a 45° leg produces no hop; (b) **mid-segment T-junctions onto a
diagonal are not offered** as a snap target (`nearest_wire_segment_point` stays
axis-only) — a diagonal wire is still connectable at its vertices.

#### Drawing

A wire-in-progress is an ordered list of committed vertices. The first comes
from the starting click; the live **wire ghost** previews `route(last_vertex,
cursor)` from the last committed vertex to the snapped cursor and updates on
every move.

1. In **Wire** mode, left-click a pin, an existing wire, or any grid point to begin a wire (the first vertex).
2. Move cursor → the ghost shows the `route()` L from the last committed vertex to the cursor, oriented by the cursor's locked out-direction (the heading memory above).
3. Left-click on an empty grid point **commits the previewed L** — both its auto-corner (if any) and the clicked point become committed vertices — and routing continues from there. This is how the user places intermediate corners and steers the path.
4. Left-click on a pin, an existing wire vertex, or a wire segment **finalizes** the wire (committing the previewed L to that target) and returns to **Select** mode (see "Finalizing").
5. Double-click finalizes the wire at the cursor and **exits Wire** mode (returns to **Select**) — whether the cursor lands on a connectable target or on an empty grid point (which becomes a free open endpoint).
6. `Escape` discards the wire in progress (clearing the ghost) without leaving Wire mode.

On finalize the committed point list is passed through `simplify_points`; if it
collapses to fewer than two distinct points the wire is **discarded** (no
degenerate zero-length wire is created). A committed wire is recorded as a
`WireCommand` (or a `MacroCommand` when a split is also required).

#### Snapping

The snapped cursor target is resolved (within `PIN_SNAP_GU` = 0.125 GU) with this priority:

1. **Component pin** — connects to the pin, **even when the pin is off the 0.25 GU
   grid** (a scaled logic gate's terminal). The pin pass measures from the **raw
   (unsnapped) cursor** (`wire_snap_target(raw_gu=…)`), because an off-grid pin's
   nearest grid node can fall outside `PIN_SNAP_GU`; the wire endpoint then rests
   on the exact pin coordinate. The wire/vertex/segment passes (2–3) and the grid
   fallback (4) still use the grid-snapped cursor.
2. **Existing wire vertex** — connects to that wire, forming a junction.
3. **Point on an existing wire segment** — connects mid-segment (see "Junctions and segment splitting").
4. Otherwise the bare **0.25 GU grid node** under the cursor.

Priorities 1–3 are **connectable** targets; the ghost's end marker distinguishes
a connectable snap (ring) from a plain grid-node anchor (dot), and connectable
targets are what finalize the wire. When a leg routes **from or into an off-grid
pin** (a scaled gate's terminal), the leg adjacent to the pin is oriented to keep
the pin's off-grid coordinate (`SchematicScene._route`), so the wire extends from
the pin along its own lead line and only *then* elbows onto the grid — instead of
jumping to the grid immediately at the pin. The corner inherits the pin's off-grid
coordinate (validation permits a wire coordinate that lines up with a pin, §3.1);
with neither endpoint off-grid the corner is kept on the grid as usual.

The same off-grid handling applies to **dragging an existing wire vertex**
(`SchematicScene._vertex_drag_target`, used by both the live preview and the
commit so they agree). From the raw (unsnapped) cursor: a nearby pin / wire vertex
/ wire segment may win (the magnet — so the vertex can connect, including onto an
off-grid pin); otherwise each axis snaps independently to the grid **or to an
off-grid pin axis line of the dragged wire** (`_wire_offgrid_pin_axes`). When both
a magnet target and the axis snap exist, the one the raw cursor is **closer** to
wins (ties → the magnet), so a pin stays grabbable without capturing a position
the cursor is nearer to — in particular the on-grid line *between* two adjacent
off-grid pins (one `PIN_SNAP_GU` from each) stays reachable. The
effect is that a vertex collinear with an off-grid pin can be slid *along that
pin's axis* — its off-grid coordinate is preserved so the segment into the pin
stays straight — while its other coordinate snaps to the grid; dragging away from
the axis snaps fully to the grid. `move_wire_vertex` / `move_junction` apply the
same rule (`_snap_vertex_target`) so a direct call snaps consistently. The
click-vs-drag test also considers genuine raw-cursor movement (a drop onto an
off-grid pin whose nearest grid node equals the press node still reads as a drag).

#### Finalizing and mode transitions

- In **Select** mode, left-clicking an **unconnected** pin (a pin with no wire endpoint on it) auto-switches to **Wire** mode and begins a wire there. Clicking a connected pin, or a component body, does normal selection/drag instead. The auto-start uses a tight grab radius so a press near a component's centre still selects/drags the component. **A resizable line-annotation endpoint handle takes priority over this auto-start:** because the endpoint-drag check runs first in the press handler, pressing-and-holding an `open`/`short`/`bipole` endpoint drags that endpoint (§11 Annotations) even when it coincides with a connectable pin (a `short`'s endpoints connect), rather than starting a wire. **A single-point terminal marker is also excepted:** a connection dot whose symbol *is* its own pin — a Terminals-category dot (`circ`/`ocirc`/`diamondpole`/…) **or** a marker *kind* like the Logic-category inversion dot `notcirc` (`model.TERMINAL_MARKER_KINDS`) — would make an auto-start impossible to select; a press whose matched pin belongs to such a marker (`SchematicScene._pin_belongs_to_terminal_marker`) falls through to normal selection/drag so the dot can be moved or deleted (wire from it by entering Wire mode first). So an `ocirc`/`notcirc` drops onto a gate's `bout`/`bin` **body anchors** (exposed as pins) to form a NAND/NOR/inverted input, shows no red pin marker, is grab-selectable, and rides along when the gate moves; its tangent side is `Component.node_side` (§10.3) — seeded with a smart default pointing away from the gate body when placed on a body anchor (`model.gate_body_anchor_side`), then freely changed in the inspector **Placement** control; the canvas draws the symbol shifted to that side (§5.4) while the pin stays on the anchor. The magnet snaps the marker (centre pin) **onto** the anchor — both **while placing** (`_place_target`, §3.1) and **during/after a drag** (the move handler and `commit_component_drag` snap a lone dragged marker onto the nearest connection point) — using the same magnet wire drawing uses, so the dot lands exactly on a terminal even off-grid (the library's symbols, scaled gates). A terminal marker snaps to the **union of the grid and the connection points** (§3.1): away from any pin/wire it snaps to the nearest grid node, but where the cursor is closest to an off-grid pin it lands on that pin, so it both keeps grid snapping and can reach off-grid terminals (its own pins are excluded from the magnet while it is dragged). It also **follows the component it sits on**: when a component moves, any terminal marker whose pin coincides with one of the moving component's pins rides along by the same delta (`MoveCommand`, previewed in `drag.py`, undone together). The shared predicate is `model.is_terminal_marker` (`TERMINAL_MARKER_CATEGORIES` ∪ `TERMINAL_MARKER_KINDS`) — the single source the red-pin-dot suppression, grab-not-wire, placement-magnet, and move-follow all use.

  **Inversion bubble (user-set tangent side, smart default).** An `ocirc`/`notcirc` (`model.INVERSION_BUBBLE_KINDS`) dropped on a gate body anchor sits centred on that anchor (its pin coincides — it move-follows the gate, §6.x). The **tangent side** is stored in `Component.node_side` (one of `""`/`left`/`right`/`above`/`below`) and is the user's to change in the inspector **Placement** dropdown (§10.3); it is **not** consulted at code-generation time as an inference (the old `gate_body_anchor_attachment` + `_tikz_side` codegen inference, fragile under rotation/mirror, is gone). **Smart default:** when a bubble is *placed* on a gate body anchor, `place_component` seeds `node_side` from `model.gate_body_anchor_side` — the side pointing **away** from the gate body at that anchor (`bin*` inputs face out the input side, `bout` the output side; rotated/mirrored with the gate), so it lands tangent without manual setup. This runs only at placement (a convenience default), never at export. On the **canvas** the symbol is drawn **shifted to `node_side`** (`ComponentItem._node_side_offset_px`, measured from the **actual drawn symbol extent** — the union of its paths — *not* the registry bbox, which is a loose snap bound that would leave a gap), so the symbol's near edge lands exactly on the point and the preview shows the bubble tangent on the chosen side, while its pin (the model position, where wires connect) stays on the anchor; with no side it draws centred. On **export** the bubble is just a single-terminal node like any other: `\node[ocirc, <node_side>] at (x,y) {};`, where CircuiTikZ's placement key (`left` ⇒ `anchor=east`, …) offsets the circle tangent. No gate-anchor reference, no post-`\draw` special pass — one uniform single-terminal-node path (§7.x Nodes).
- In **Select** mode, a **double-click on blank canvas** (no wire or component hit) enters **Wire** mode, starting a free wire from the snapped 0.25 GU grid point.
- In **Select** mode, **double-clicking a wire's rendered label** — an endpoint label (`_WireEndLabel`) or the mid-wire label (`_WireMidLabel`) — opens its in-place text editor (§4.3) instead of routing. These checks run **before** the wire-body check so a rendered label isn't shadowed by the "double-click wire → edit mid-label" gesture. The **mid-wire label is also draggable**: a left-press on it (handled in the scene's `mousePressEvent`, ahead of vertex-drag/selection) starts a drag that slides it along the wire; `mouseMoveEvent` previews and `mouseReleaseEvent` commits the new fractional position. A no-movement press falls through to the double-click edit.
- In **Select** mode, **double-clicking a wire endpoint** (any first/last vertex, via `wire_vertex_at` — endpoints are draggable, including connected ones) opens that endpoint's label editor (§4.3) — so a label can be started even when none is set yet and there is no rendered label to click. This applies to free endpoints **and endpoints connected to a component pin or a drawing element**. Interior vertices and the segment body fall through to the wire-body (split-and-start) gesture below. This check runs after the rendered-label check and before the wire-body check.
- In any mode, **`Tab` while the cursor hovers a wire** cycles styling at the cursor without selecting (handled in `SchematicView.event()`, ahead of Qt's focus navigation, via `SchematicScene.cycle_at`), by what the cursor is over, in priority order: (1) a rendered **endpoint label** (`_WireEndLabel`) → cycle that label's **placement** (`WIRE_LABEL_PLACEMENTS`: off-end → above/left → below/right → off-end); (2) a wire **endpoint** (free *or* connected — connected endpoints are draggable so `wire_vertex_at` returns them) → cycle that end's **marker** (`WIRE_MARKER_CYCLE`: none → arrow → stealth → open → bar → none), so an arrowhead *into* a block-diagram shape is cyclable with Tab; (3) a **wire body** (or interior vertex) → cycle the **line style** (`WIRE_LINE_STYLE_CYCLE`: solid → dashed → dotted → dash-dot → solid). **`Shift+Tab`** steps backward. Each step is an undoable `set_wire_*` command. When a label editor is focused, `Tab` is left to the editor. If the cursor is over nothing, `Tab` keeps its normal focus-navigation behaviour.
- In **Select** mode, **double-clicking on a wire body or interior vertex** (no modifier) **splits the wire there and starts a new wire** from that point: it snaps to the nearest point on the wire (`_wire_snap_point`) and enters **Wire** mode routing from it; the target wire is split when the new wire commits (the split is bundled into the commit). **Alt + double-click** on a wire instead opens its **mid-label inline editor** (`begin_label_edit("mid")`) — add or edit the over-the-wire "Middle" caption (§4.3). (Double-clicking an *endpoint* edits that endpoint's label instead, per the rule above.) The wire check takes priority over the component double-click check so that wires near or inside a component's bounding box remain reachable.
- A wire that terminates on a **connectable** target — a pin, an existing wire vertex, or a wire segment — finalizes and returns to **Select** mode.
- A **double-click** ends the wire and **exits Wire** mode (returns to **Select**), regardless of where it lands: on a connectable target the end connects there; on an empty grid node the end becomes an open `ocirc` endpoint. (Previously a double-click in empty space stayed in Wire mode for continued routing; it now exits.)
- **Sticky wire style.** New wires inherit a remembered style (`SchematicScene._new_wire_style`: `line_style`, `line_width`, `start_marker`, `end_marker`), applied in `add_wire`. The template is updated whenever the user **touches a wire's style** — selecting a single wire (`_on_selection_changed` captures all four fields), **or editing a field** via the inspector / Tab-cycle (each `set_wire_line_style` / `set_wire_line_width` / `set_wire_start_marker` / `set_wire_end_marker` records the new value into `_new_wire_style`). So the user can pick a template wire (e.g. one with an arrow endpoint), or just cycle/set a style, and keep drawing wires in it. It resets to the defaults (solid / 0.4 pt / no markers) for a new document (a fresh scene).

#### Junctions and segment splitting

- Where wires (and pins) meet, a solid **connection dot** is drawn and emitted as `\node[circ]` (see §7.6). The dot rule is based on the **degree** of a coordinate — the number of wire segment-ends meeting there (an endpoint counts 1, a pass-through/interior vertex counts 2) plus 1 for a coincident pin. **Degree ≥ 3 → dot.** A straight pass-through, a lone corner, two wires meeting end-to-end, and a pin with a single wire all have degree 2 and get no dot. (In this model coincident wire points are electrically joined; a true non-connecting **crossing** — one wire's segment passing through another's with *no shared vertex* — is never a connection, and is the case the optional **line-hop** decoration marks, see "Line-hops" below.) A wire with `no_junction_dots=True` (§4.3) is **excluded from the degree count entirely**, so annotation leads do not create dots; other wires/pins at the coordinate are still counted normally. A **degenerate single-point wire** (`len(points) < 2`, which can linger in an old file) connects nothing and is likewise excluded — both by the static `junction_points()` and by the **live drag preview** (`DragPreviewController.update_junction_preview`), which must skip it too or a sub-cell drag (whose rounded pin lands back on the point) would push the degree to 3 and flash a phantom dot. Such a wire should **never** be created by the editor (see the no-degenerate-half guard below), but as a safety net for an old/hand-edited file `WireItem` paints a single-point wire as a **red ✕ marker** (`_DEGEN_X_R`) that is **selectable and deletable** — so a stray one is visible and removable rather than an invisible source of phantom dots.
- Wire endpoints that do not coincide with any component pin are drawn as **open circles** and emitted as `\node[ocirc]` (see §7.6). Only the first and last point of each wire are candidates; interior vertices are never open endpoints. A wire with `no_termination_dots=True` (§4.3) is **excluded from `open_endpoints()`**, so its free ends get no terminal — while it still counts as a connection for other wires ending on it. An end carrying a **custom marker** (`start_marker`/`end_marker`, §4.3) is likewise excluded at that specific end, so the marker (e.g. an arrowhead) replaces the automatic open-circle terminal there. The connecting-pin set used here is `component_connection_points` (not the bare named pins), so a wire end on a **rect edge** (§5.4, any 0.25 GU perimeter point) or a **circle cardinal point** (N/S/E/W) counts as connected and gets no open circle. Those box connection points do **not** contribute to the junction degree count above (no spurious dot where a wire meets a box boundary).
- When a wire connects to the **middle of another wire's segment** or to an existing wire's **intermediate (corner) vertex** — whether by drawing a new wire onto it, by dragging an existing wire vertex onto it, or by **placing or moving a component** such that one of its pins lands mid-segment — the target wire is **split into two independent wire objects** at the connection point so each half is separately selectable and deletable, and a junction dot is drawn. Connecting at an existing *endpoint* (first or last vertex) does not split. The split is bundled with the triggering command (`WireCommand`, `MoveWireVertexCommand`, `PlaceCommand`, or `MoveCommand`) inside a `MacroCommand` so it is one undoable action. Component operations that trigger splits: initial placement, drag-drop, arrow-key nudge, and paste. **No-degenerate-half guard.** A split's `(index, point)` is computed against the wire's *pre-move* geometry, but applied **after** the bundled `MoveCommand` reshaped that wire — which can have moved the wire's own endpoint onto the split point. `SplitWireCommand` therefore re-checks at `do()` time: it treats the corner-split case only for a *genuine intermediate* vertex (`0 < idx < len−1`), no-ops when the point now coincides with an endpoint, and refuses any split that would carve off a `< 2`-point half. This is the single place a degenerate single-point wire could otherwise be created — every other wire-mutating command (`Move`/`Resize`/`GroupRotate`/`MoveWireVertex`/`MoveJunction`) already **removes** a wire that collapses to a point, and `add_wire` rejects a `< 2`-point input.
  - **Fully-contained wire (a second degenerate class).** A wire whose entire polyline lies on top of other wires' segments (collinear overlap) is **redundant** — it draws nothing new and forms no connection — so it is removed. The move reshape runs `wire_contained_by_others()` (a pure per-segment collinear-coverage test in `model.py`; coverage and collinearity use the same 6-decimal tolerance as `point_key` — both derive from one constant, `_KEY_DECIMALS`/`KEY_EPS` — so float noise from off-grid pins cannot hide a contained wire) over the wires *it touched* (reshaped or re-stretched) after a move, and drops any now fully covered by the others (captured for exact undo); processing is sequential so one of a coincident/duplicate pair survives. This catches e.g. a lead dragged collinearly onto the rail it connects to. Only move-touched wires are candidates, so an unrelated redundant wire elsewhere is left alone.
- When a wire is **deleted** and the deletion dissolves a T-junction (a free endpoint now has exactly two remaining wire neighbors and is not a component pin), those two stubs are automatically **merged** into a single wire. The merge is bundled with the `DeleteCommand` inside a `MacroCommand` so delete + merge is one undoable action. Undoing restores the deleted wire and re-splits the merged wire back into its two halves.

#### Line-hops

A **line-hop** marks one wire jumping over another where they cross *without connecting*, so the crossing reads unambiguously as "no connection". In the LaTeX output a perpendicular crossing uses a CircuiTikZ **`jump crossing` node** (see §7.6); on the canvas it is an approximation of that node's hop arc. Like junction dots and open circles it is **pure decoration, derived and never stored** — computed by `wire_crossings(schematic, default_on)` (returns a list of `WireHop(point, wire_id, orientation, seg_index, crossed_wire_id)`, where `crossed_wire_id` is the *other* (hopped-over) wire; `default_on` is the global preference, see "Toggle" below).

- **Where.** A hop is placed where two nonparallel segments of different wires cross **strictly interior to both** segments, with **no vertex** of either wire at the point (and, defensively, the point is not a junction or component connection point). Because the editor splits a wire whenever another wire's *endpoint* lands mid-segment, by render time every genuine connection already shares a vertex — so such a vertex-free crossing is provably non-connecting. Horizontal, vertical and 45° legs all participate.
- **Which wire hops.** At a crossing, a wire may hop only if its `hop_mode` allows it there: `"never"` can never hop (but may be hopped *over*), `"always"` can always hop, `""` (default) can hop only when the global preference is on. Among the wires allowed to hop, the winner is chosen by **tier** (`"always"` outranks default), then higher `z_order`, then later position in `schematic.wires`. If neither may hop, no crossing is drawn. So `"always"` forces a hop even with the global preference off or a lower `z_order`, and `"never"` cleanly hands the hop to the crossing wire. The hopping wire carries the arc and the crossed wire the gap — on the canvas the arc bulges upward for a horizontal hopper and **left** for a vertical one, matching the CircuiTikZ `jump crossing` node (which is rotated 90° for a vertical hopper, §7.6).
- **Excluded wires.** A wire with `no_junction_dots=True` (an annotation lead, not a real connection) is excluded from hops in **either** role — neither hopping nor hopped over — paralleling its exclusion from junction dots. (This is distinct from `hop_mode="never"`, which still allows the wire to be hopped over.)
- **Toggle.** Drawing hops is a **display preference** (`display/line_hops`, §10.8), **on by default** (the schematic-drawing convention). It is passed as the `default_on` argument of `wire_crossings()` — governing only default-mode (`hop_mode==""`) wires, so per-wire `"always"`/`"never"` overrides still apply when it is off. The scene flag `_line_hops` (set via `SchematicScene.set_line_hops`) and `generate(..., mark_line_hops=…)` therefore **always** run the detector and feed each wire item / the LaTeX output its hops (§7.6) — the preference no longer gates the call, only the default-mode wires. In export, each crossing becomes a `jump crossing` node and both wires break to its anchors (§7.6). On the canvas, the hopping wire paints a semicircular arc approximating that node, sized to match it: the half-width to the node anchors is `HOP_HALF_GU` (0.14 GU — **measured** from CircuiTikZ's default `bipoles/crossing/size`, so the on-screen hop lines up with the export) and the arc radius is `HOP_ARC_RADIUS_GU` (0.4·half). The crossed wire's sub-pixel gap is omitted on canvas (the node draws it in export). Each hop is matched to the segment it lies on **by coordinate**, so a hop that no longer falls on the polyline is simply skipped — the same hop list works for committed and live-preview geometry.
- **Live during gestures.** Hops update *live* while a gesture is in flight, not just on commit: `SchematicScene._refresh_preview_hops()` recomputes `wire_crossings` against the **in-progress** geometry — each wire's drag-preview points where a reshape is active (component move, wire-vertex/junction drag, endpoint resize), plus any transient `extra_wires`. It is called after each drag-preview frame in `mouseMoveEvent` (parallel to the live junction/open-circle previews in `DragPreviewController`), and reassigns every wire item's `.hops`. When **drawing** a new wire, `_draw_preview_hops` feeds the in-progress polyline as a synthetic `extra_wire`; its hops paint on the dashed `WirePreviewItem` (a higher-`z_order` existing wire it crosses shows the bump instead). Discarding the in-progress wire (`_cancel_wire`) recomputes committed hops so any preview bump clears.

Connectivity is **purely geometric and never stored**: two coordinates are
electrically joined precisely when they are equal under the `point_key`
convention (6-dp rounding, §4.5 — stored geometry is unrounded; only
comparisons are rounded, so off-grid pin float noise cannot detach a wire).
Junction dots, open-circle
ends, and which wires follow a moved component are all *derived* from point
coincidence whenever the schematic changes — so dragging an endpoint onto a pin
connects it and dragging it away disconnects it, with no bookkeeping. The set of
"connecting" coordinates for a component is `component_connection_points`: the
named-pin coordinates for ordinary components, the full 0.25 GU perimeter for a
`rect`, and the four cardinal points for a `circle` (so block-diagram boxes
connect along their boundary, §5.4). The companion `component_pin_positions`
(named pins only) is used where boundary points must *not* expand the set —
junction-dot degree counting, the resize terminal pin, unconnected-pin detection,
pin-dot drawing, and SELECT-mode wire auto-start.

#### Editing existing wires

- In **Select** mode **every** wire vertex is draggable and shows a grab handle — intermediate corners, free endpoints, **and endpoints connected to a component pin or drawing element**. Dragging one moves that vertex, re-routing each adjacent segment through `route()` to stay Manhattan and simplifying afterward; recorded as a `MoveWireVertexCommand`. The **live drag preview** mirrors this exactly — segments are re-routed and `simplify_points` is applied on every mouse-move, so the ghost never shows redundant collinear vertices and no diagonal segments appear before the mouse is released. A dropped vertex snaps to a connectable target (pin / other wire) just like a drawn endpoint. **Dragging a junction drags every wire that meets there, preserving each wire's orientation into the junction.** When the grabbed vertex coincides with other wires' vertices (a junction), the drag captures the whole coincident group (`_coincident_vertices`) and moves them together via `move_junction` → a single **`MoveJunctionCommand`** (plus any split of a third wire the junction lands on). Each wire is reshaped by `reshape_junction_wire`, which **keeps the orientation of the segment entering the junction**: a wire arriving vertically still arrives vertically, one arriving horizontally still horizontally. It does this by *relocating the adjacent corner* along the terminal axis (when the junction neighbour is an interior corner) or inserting an orientation-preserving elbow (when the neighbour is the far endpoint of a 2-point wire) — rather than the plain horizontal-first elbow used for an ordinary single-vertex move, which would flip the approach to the wrong side. The live preview mirrors this exactly. **During the drag** a highlighted, enlarged dot (`JunctionDragItem`) follows the cursor and the resting junction dot at the origin is hidden (`DragPreviewController._show_junction_preview` / `clear_junction_preview`), so it is clear the whole junction — not just one wire end — is moving. A lone vertex is a group of one (the ordinary single-vertex move via `MoveWireVertexCommand` / `_move_vertex_points`; horizontal-first elbows, no highlight dot). **Junction dots also grow and highlight on hover** (`JunctionItem` accepts hover events) to signal they are draggable. **Dragging a connected endpoint off its pin/edge disconnects it** (the endpoint no longer coincides with the pin, so it becomes a free `ocirc` terminal and the pin becomes unconnected); component-follow still moves a connected endpoint when the *component* is moved (handled by `MoveCommand`, independent of direct vertex dragging). A press exactly on a connected endpoint therefore starts a wire-vertex drag (to disconnect) rather than selecting/dragging the component — grab the component by its body instead. If a drag collapses the wire to a single point (its simplified path drops below two vertices), the wire is **removed** rather than left as a degenerate single-point wire — and `undo` restores it. (This mirrors `MoveCommand`'s handling of a collapsed wire-following.)
- A vertex grab is a **drag** only if the cursor moves to a different snapped grid node between press and release; otherwise it is a plain **click** that **selects the wire** (and pushes no command). The click/drag test is on cursor *movement*, **not** on whether the snapped cursor differs from the vertex's old position — a vertex may be grabbed from up to `VERTEX_HIT_GU` away, so a stationary click whose snapped position differs from the vertex must not be misread as a drag (which would teleport the vertex onto the cursor, e.g. onto a pin, spuriously inserting a junction dot). This also makes a short wire — whose vertex-grab zones can cover most of its length — selectable and deletable by clicking near its ends, where a free open-circle endpoint sits.
- Wire **selection hit-testing** uses a thin band along the actual segments (and the vertex handles), not the wire's bounding rectangle, so a wire does not steal clicks from nearby components.
- A click that lands at an **intermediate vertex** (an L-corner shared by two adjacent segments of the same wire) is treated as an interior hit (rank 0), not an endpoint touch, so that wire wins selection over an adjacent wire stub whose endpoint happens to coincide with the corner.

#### Wires follow the components they connect to

When a component moves (drag or arrow-key nudge), every wire endpoint coincident
with one of its pins shifts by the same delta. If only one end of a wire moves,
its adjacent segment is re-routed through `route()` (an auto-corner is inserted
if it would otherwise go diagonal); if both ends share the delta the whole
polyline translates rigidly. A wire that collapses to a single point is removed.
The reshape is part of the same `MoveCommand` and is fully reversed on undo (see
§6.3).

#### Wire Simplification

Wire point lists are kept minimal at all times via the single `simplify_points`
pass: consecutive duplicate points are removed and redundant collinear interior
vertices are collapsed (e.g. `(0,0)–(2,0)–(5,0)` becomes `(0,0)–(5,0)`).
Simplification runs when a wire is created, when an endpoint follows a moved
component, and when a vertex is dragged; the code generator also simplifies
defensively so output is always minimal.

Wires do not auto-route around components in v1 — the user routes manually.

Right-click an intersection to choose **Crossing → Automatic**, **Plain gap**
or **Jump**. The override is keyed by the two wire IDs and the intersection
coordinate. The canvas derives the gap and arc from the reference length and
crossing size. A wire can carry its own color and on/off dash lengths.

### 6.5 Component Properties

- **Double-clicking the options label** on the canvas (the `LabelTextItem` child) activates in-place text editing of the full options string. Committing with **Enter**, **Return**, or by clicking away (focus loss) fires an `EditCommand`; committing empty text clears the options. **Escape** cancels without changes. The label double-click check runs before the component check.
- **Double-clicking a node-style component** edits its **node text** in place (`ComponentItem._node_text_editor`, a sibling `LabelTextItem` centred where the node text renders, pre-filled with the verbatim `node_text`, committing via `edit_component_node_text` / `EditNodeTextCommand`; Enter/focus-loss commits, Escape cancels). A node-style component's **`node[…]` options are not shown on the canvas and are not editable there** — they are raw CircuiTikZ edited only through the inspector's *Node options* field (showing them beside the node text reads as clutter). So double-clicking either the node body or the node-text label opens the node-text editor; for a **non-node-style** component the body/label still opens the **options** editor (the scene routes by whether `is_node_style(kind)`).
- **Dragging the options label** repositions it freely within the parent component's coordinate system. On mouse release a `MoveOptionsLabelCommand` is pushed, storing the new `(dx, dy)` component-local pixel offset as `Component.label_offset`. The drag is only possible in **Select** mode.
- **Double-clicking the component body** in **Select** mode opens an in-place editor **and** emits `SchematicScene.component_double_clicked(component_id)` to open the **Properties Panel** simultaneously. It opens the **options** editor — except for a **node-style component**, where it opens the **node-text** editor (a node's `node[…]` options are inspector-only, never edited on the canvas; §5.4). While editing, all key events (Backspace, Delete, arrows, Escape) are routed to the editor rather than the canvas hotkeys.
- **CircuiTikZ options** edits the raw options string. For resistors, capacitors
  and inductors the panel separates **Label**, **Annotation**, **Voltage** and
  **Current** (`l`, `a`, `v`, `i`) from the remaining options. Editing a field keeps existing
  side and direction modifiers and leaves other fields alone, including when
  editing multiple parts. A bare number with an optional SI prefix in Annotation
  expands using the part's unit. With `siunitx` enabled, examples include
  `a=100 <\ohm>`, `a=68 <\pF>` and `a=2 <\mH>`. The canvas and coloured
  labels use the corresponding `\qty` command. The stored options remain
  ordinary CircuiTikZ text.
- In the options and in-place editors, typing `$` inserts `$$` with the cursor
  between the delimiters. Typing `$` before the closing delimiter advances past
  it. A selection is wrapped in math delimiters and `\$` inserts a literal dollar.
- Rotation and mirror controls are also in this panel: rotation buttons, **Mirror (horizontal)** and **Mirror (vertical)** (issue #49). A vertical mirror flips the component top-to-bottom about its position (an op amp's +/− inputs swap — CircuiTikZ `yscale=-1`). Because a top-to-bottom flip equals a horizontal mirror plus a 180° turn, it is **folded into the effective orientation**: `rotation`/`mirror` always hold the component's actual orientation (which all geometry — pins, canvas, export — reads unchanged), and `mirror_v` records the user's intent. `MirrorVerticalCommand` sets `mirror_v` and, when it changes, toggles `mirror` and adds 180° to `rotation` (one undo step, exact restore). The inspector shows the user's own values — rotation `rotation − 180°·mirror_v`, horizontal mirror `mirror ≠ mirror_v` — and `scene.rotate_component` / `scene.mirror_component` take user values and fold the flip back in, so e.g. turning the vertical mirror off after rotating returns exactly to the user's rotation and horizontal mirror.
- **Readable text on mirrored parts** (issue #49). A part's own printed text — flip-flop letters (D/Q/Q̄/CLK/J/K/S/R/T), chip pin numbers, "DSP"/"FFT", adc/dac's A/D, a phase shifter's φ, a thermistor's ϑ — is drawn by CircuiTikZ in the shape's frame, so a reflection prints it mirror-imaged or upside down. `library.TEXT_UNFLIP` lists the kinds whose text needs un-flipping, with how CircuiTikZ treats it: **`upright`** (CircuiTikZ already turns it upright under rotation: flip-flops, latch, dipchip, qfpchip, dsp, fft, adc, dac, phaseshifter, vphaseshifter) or **`body`** (it turns with the part: thRn, thRp). Deliberately absent: text symmetric under a mirror (± of sources and amplifiers, a meter's A/V/Ω, a varistor's U), the en amp's ▷ (it should follow the signal direction), and the European gates (CircuiTikZ already keeps `&`/`≥1`/`=1` unmirrored).
  - *Export:* a mirrored listed part gets a `hv unflip x` or `hv unflip y` node/path option (`library.text_unflip_option`), defined once at the top of the picture only when used (`circuitikz.TEXT_UNFLIP_DEF`). The option redefines PGF's `\pgf@text` *inside that node's option group* (so it is local to that one shape, and needs no `\makeatletter` thanks to `\csname`) to wrap everything the shape prints: `x` in `\ctikzflipx`; `y` in `\ctikzflipy` raised by the flipped box's `\depth − \height` (`\hvFlipY`). That raise reflects the text about its box **centre** rather than its **baseline**: CircuiTikZ centres each flip-flop/chip label box on its pin with a fixed strut (height 1em, depth 0.4em), and a baseline reflection left every label 0.6em off its original baseline after the shape's own flip (verified by overlaying plain and mirrored flip-flops/chips in pdflatex: the labels now coincide). The two wraps both un-mirror the text and differ only by a half-turn (a flip in x after a flip in y is a 180° rotation), so the one used is whichever leaves the text closest to upright — chosen by rendering every listed kind at 0/90/180/270° × each wrap: `upright` text needs `y` at 0°/180° and `x` at 90°/270° (and 45°-family); `body` text needs `x` near 0° (0/45/315°) and `y` otherwise (at the sideways 90°/270° tie `y` matches the unmirrored orientation).
  - *Canvas:* glyph paths are tagged (`SymbolPath.glyph`) and grouped into printed labels (`items._glyph_clusters`: two glyphs belong together when their gap is ≤ `GLYPH_LABEL_GAP` = 0.6 × the taller one's height — letters within a label sit ≤ ~0.4× apart (DSP's S–P, a two-digit qfpchip number, Q̄'s overline), separate labels ≥ 0.8× (adc's A and D); every listed kind's label count is pinned by a test). `items.readable_glyphs` then draws `upright` labels upright (each pre-transformed by the inverse of the item's rotation/mirror about its own centre, `upright_glyphs`) and, for a mirrored `body` part, flips each label in place by the local x- or y-flip that is most upright with the same tie-break as the export (`unmirrored_glyphs`). For the boxed two-port blocks (adc, dac, dsp, fft, phase shifters, …) the inner symbol is first placed the way CircuiTikZ draws it (`items.twoport_inner_paths`, §5.2); each label then keeps its **upright local shape** at the **centre** that step gave it (`upright_glyphs(…, placed=…)`). Re-uprighting the already-placed glyph instead would leave the two-port counter-rotation on it (sideways DSP at 90°); pinned by `test_twoport_inner.test_twoport_text_stays_upright_at_the_twoport_position`. Known difference: at 45° CircuiTikZ turns `upright` text sideways while the canvas keeps it upright.
- **Appearance** offers line style, line colour, and fill when the current
  symbol or variant supports them. The arc inspector exposes its start and end
  angles, radius, and arrow tip. The arc's draw colour is under **Appearance**.
  **Label** places an upright LaTeX fragment at the centre of the circle.
  Its offset from the start point in TikZ coordinates is `(-r cos(a), -r sin(a))`
  for start angle `a` and radius `r`. The canvas and the separate exported
  `\node` follow moves, rotation, reflection and radius changes. An empty label
  emits no node. Double-click the arc to edit the label on the canvas.
- **Fill opacity** appears with Fill and accepts values from 0 to 1. New fills default to 1. Rectangles,
  circles and drawing bipoles use TikZ's `fill opacity`. CircuiTikZ symbols
  mix the chosen colour with white, so blue at 0.3 exports as `fill=blue!30`.
  Existing tints and custom RGB colours are mixed proportionally. The canvas
  uses the same fill, leaving the stroke and label independent.
- **Invert** reflects a path symbol along its axis. Its axial endpoints stay
  fixed and wires attached to auxiliary pins follow them. This is a separate
  undoable setting from the two mirror controls. Node exports use
  `yscale=-1` for vertical mirroring, with the user's rotation emitted separately.
- Changes are applied immediately (300 ms debounce) and record an `EditCommand`.

### 6.6 Undo / Redo

- Full undo/redo stack using the **Command pattern**.
- `Ctrl+Z` undoes the last command; `Ctrl+Shift+Z` or `Ctrl+Y` redoes.
- The undo stack is per-session and is not persisted to the JSON save file.
- Commands:

| Command | Inverse |
|---------|---------|
| `PlaceCommand` | Remove component |
| `DeleteCommand` | Restore component(s) and removed wires (connected and directly-selected) |
| `MoveCommand` | Move component(s) back and restore reshaped wires' original points |
| `WireCommand` | Remove wire |
| `SplitWireCommand` | Remove the two half-wires and restore the original wire |
| `MergeWireCommand` | Split the merged wire back into the two original halves |
| `MoveWireVertexCommand` | Restore the wire's original point list (or re-add the wire if the drag collapsed it to a point) |
| `EditCommand` | Restore previous options string |
| `MoveOptionsLabelCommand` | Restore previous `label_offset` value |
| `RotateCommand` | Restore previous rotation value |
| `MirrorCommand` | Restore previous mirror state |
| `GroupRotateCommand` | Restore component positions, rotations, label offsets, and all affected wire points (re-adding any boundary wire that collapsed and was removed) |
| `SetDocumentPropertiesCommand` | Restore the previous document voltage/current styles (§10.9) |
| `MacroCommand` | Composite of the above (e.g. a split + add, or a multi-component move) |

Notes:

- `MoveCommand` also drags connected wire endpoints with the component and captures each affected wire's original points so undo restores them exactly (see §6.3).
- `SplitWireCommand` replaces a wire with two independent halves when another wire connects mid-segment; it is normally bundled with the triggering `WireCommand` / `MoveWireVertexCommand` in a `MacroCommand` so the connection is one undoable action (see §6.4). The split site is resolved from the stored *point* against the wire's **current** geometry at `do()` time — the constructor's index is only a hint and never trusted, because an earlier command in the same macro (a move or nudge) may already have reshaped/simplified the wire, and an index computed against the pre-move geometry would corrupt the polyline. When the point is no longer on the wire, or sits at one of its endpoints, the command (and its undo) is a clean no-op.
- `MergeWireCommand` merges two wire stubs that share a free endpoint into one wire; it is bundled after a `DeleteCommand` inside a `MacroCommand` when the deletion dissolves a T-junction (see §6.4). The two wires are **re-resolved at `do()` time**: if a referenced wire id no longer exists (an earlier merge in the same macro consumed it — deleting both taps of a bus dissolves two junctions that share the rail), the merge falls back to whichever wire currently ends at the merge point, so sequential merges compose into one wire instead of silently no-opping.
- `DeleteCommand` accepts both component ids and wire ids, removing components, the wires connected to their pins, and any directly-selected wires.
- Commands that **remove** a wire as a side effect (a `Resize`/`MoveWireVertex`/`MoveJunction`/`GroupRotate` collapse, a redundant fully-contained wire after a move) capture the pristine `Wire` object and its list position, so undo restores the wire **verbatim** — labels, markers, line style, and stacking position included — at its original index.
- `GroupRotateCommand` is used by `rotate_selected_cw()` for all rotations (single or multi-component). It takes a **`step`** angle (a 45° multiple; the action passes **45°** for a components-only selection, **90°** when wires are selected). It rotates positions around the bounding-box centroid of the selection (`rotate_vector`, shared with the pin transform; 90° multiples land exactly on-grid, a 45° step may land off-grid which is allowed), increments each component's `rotation` by the step, clears `label_offset` (reset to auto), and handles wires: at a **90° step** it rotates all selected and internal wire vertices and reshapes boundary wires (one endpoint on a selected pin, one not) with the same elbow logic as `MoveCommand`; at a **45° step** an internal wire (both ends on moving pins) is **re-routed** between the new pin positions (`route_pin_aware`, whose corner lands on the pins' axes → valid) since rotating its vertices 45° would be off-grid-invalid, and boundary wires reshape as before. If a boundary wire's reshape collapses it to a single point (its moving end folds onto its fixed end), the wire is **removed** rather than left as a degenerate single-point wire — and `undo` re-adds it (same guard `MoveCommand` applies to wire-following). For a **mirrored** component the rotation field steps by **−step instead of +step**: the mirror is applied *outermost* (after rotation, §4.2/§7.2), so `R·M·R(r) = M·R(r−step)` — using +step would send the pins to the mirror-image of where the geometric rotation moved the wires and detach them. (`_rot90cw` remains as the exact 90° reference; the generalized `_rot` rotates by `step`.)
- `MacroCommand.do()` **unwinds on failure**: if a child command raises, the already-executed children are undone in reverse order before the exception propagates, so a failed composite (e.g. a multi-component inspector edit) never leaves a half-applied document. `UndoStack.push` records nothing when `do()` raises.
- The stack is `UndoStack` (`app/canvas/commands.py`). Besides `push` (apply + record) it offers `record()` — record an **already-applied** command without re-executing it, used by `scene.batch()`, which applies each command immediately at push time (so later commands in the batch compute against the **live** document state) and records the wrapping `MacroCommand` once at the end. The stack also tracks the **save point**: `mark_save_point()` records the history position at each successful save/load/new, and `is_modified()` is true iff the current position differs from it — so undoing back to the saved state clears the window's dirty marker, while divergent edits (undo past the save point, then a new push) make the saved state unreachable and the document stays modified until the next save. The main window derives its modified state and the **Undo/Redo actions' enabled state** (`can_undo()` / `can_redo()`, synced after every command/undo/redo) from the stack.

### 6.7 Cut / Copy / Paste

An **internal clipboard** (`SchematicScene._clipboard_components` / `_clipboard_wires`, deep-copied; not the system `QClipboard`) backs these:

- **Copy** (`Ctrl+C`, `copy_selection`) — deep-copies the selected components and selected wires into the clipboard. No-op when nothing is selected; not itself undoable (it only fills the clipboard).
- **Cut** (`Ctrl+X`, `cut_selection`) — `copy_selection` followed by `delete_selected`, so it lands as the **single** undoable delete step. No-op when nothing is selected.
- **Paste** has two entries that share one commit primitive, `paste(at=…)`:
  - **Interactive (`Ctrl+V` / Edit-menu, `begin_paste`)** — the clipboard group becomes **cursor-following ghosts** (a sub-state of PLACE mode): one `set_ghost` `ComponentItem` per copied component and a static `WirePreviewItem` polyline per copied wire, translated rigidly so the group's **bounding-box top-left** (the clipboard min corner, `_paste_anchor_gu`) sits at the snapped cursor. A **left-click** commits at the cursor; **Escape** or a **right-click** cancels with nothing pasted. This lets the user position pasted pins instead of pasting blind, so a paste no longer silently splits a wire or connects to whatever sat under a fixed offset. Ghost state (`_paste_anchor_gu`, `_paste_ghosts`) is torn down by `_cancel_placement`, so any mode change (Escape, tool switch) cancels cleanly.
  - **Context-menu "paste here" (§6.9)** — passes the right-click point straight to `paste(at=…)`, committing immediately at that deliberate point (no ghost step).
- The commit primitive `paste(at)` re-instantiates the clipboard with **new UUIDs**, pushes one `MacroCommand("Paste")`, returns to SELECT mode, and selects the pasted items; pins landing on an existing wire split it (bundled into the same command). The group is anchored so its bounding-box top-left lands at *at* (a grid-snapped point), so pasted geometry stays grid-valid. Called with no *at* it falls back to a fixed **(1, 1) GU** offset (programmatic/legacy path; no UI uses it). No-op when the clipboard is empty.

All three are also on the menu-bar **Edit** menu (Cut/Copy/Paste, standard shortcuts) and the right-click context menu (§6.9). The Edit-menu Paste `QAction` is connected through an argument-swallowing lambda (`lambda: scene.begin_paste()`), **never** directly to a slot that takes a positional argument: `QAction.triggered` emits a `checked` boolean that — when the slot was `scene.paste` — bound to `paste`'s `at` parameter, took the "paste here" branch, and subscripted a bool (regression [#33](https://github.com/whileman133/Heaviside/issues/33)). Cut/Copy take no arguments, so they may connect directly.

### 6.8 Graphics Item Lifetime (Memory-Safety Invariant)

Because PySide ties a `QGraphicsItem`'s C++ lifetime to its Python reference
count, the C++ object is freed the instant its last Python reference is dropped.
If the scene still holds a raw pointer to that item, the next paint dereferences
freed memory and the process segfaults. To make this class of bug structurally
impossible, the scene observes the following invariants:

- **Single removal chokepoint.** Every item leaves the scene through
  `SchematicScene._remove_item(...)` — including the drag-preview ghosts in
  `drag.py`. Callers pass `dict.pop(key)` directly, so the tracking-dict entry
  and the scene item are dropped together, and the item is always detached from
  the scene (`removeItem`) *before* its last reference dies. `removeItem`
  synchronously clears the scene's other internal pointers (selection, focus,
  mouse grabber, hover).
- **Grab-safe removal.** Before `removeItem`, `_remove_item` checks whether the
  scene's current `mouseGrabberItem()` is the item being removed *or any of its
  descendants* and explicitly `ungrabMouse()`s it first (defence in depth over
  Qt's own cleanup), so a command pushed mid-gesture can never leave Qt holding
  a grab on a freed item. Code ordering inside event handlers ("push only after
  `super().mouseReleaseEvent()`") is therefore no longer load-bearing for
  memory safety.
- **Re-entrant rebuilds coalesce.** `_rebuild_items` is a guarded wrapper: a
  call arriving while a rebuild is already running (e.g. a `selectionChanged`
  handler pushing a command mid-rebuild) logs a warning, sets a pending flag,
  and returns; the outer invocation loops until the model and items are
  reconciled. The outermost call still returns synchronously with the items
  up to date.
- **No lingering references.** Nothing retains a reference to an item after it
  has been removed; conversely, every live item is owned by exactly one tracking
  structure (`_comp_items`, `_wire_items`, `_junction_items`,
  `_open_circle_items`, `_ghost`, or `_wire_preview`).
- **`NoIndex` item method.** The scene uses `QGraphicsScene.NoIndex` rather than
  the default BSP tree. The BSP index *defers* item removal, which would let a
  freed item linger in the index until the next paint; `NoIndex` keeps the item
  list consistent synchronously with `removeItem`. (This class of frequently
  mutated scene gains nothing from the BSP index anyway.)

These invariants are guarded by `test_no_index_method` (deterministic), by a
randomized paint-after-every-mutation fuzz test (probabilistic — a use-after-free
only faults nondeterministically, so it cannot be checked deterministically
without a native memory sanitizer), and by the structural-guard tests in
`test_scene.py` (`test_push_during_grab_ungrabs_before_removal`,
`test_remove_item_ungrabs_grabbing_child`,
`test_remove_item_keeps_unrelated_grab`, `test_reentrant_rebuild_coalesces`,
`test_push_during_rebuild_signal_is_safe`). See §13.

### 6.9 Right-Click Context Menu

In **Select** mode, right-clicking opens a context menu
(`SchematicScene.contextMenuEvent`, delivered to the scene by the view's default
`contextMenuEvent` forwarding). The menu offers **Cut**, **Copy**, **Paste**
(§6.7), **Delete**, and **Bring to Front** / **Send to Back** (§9.4 Z-order — the
per-item entry point to the layering that every component and wire supports).
Behaviour:

- **Target resolution.** Right-clicking an item that is **not** already selected
  makes it the **sole** selection first (standard desktop behaviour); right-clicking
  **inside an existing multi-selection** keeps the whole selection, so the action
  applies to the entire group. Right-clicking **empty space keeps the current
  selection** and still raises the menu (so Paste is reachable); only a non-Select
  mode falls through to the default handler.
- **Action enablement.** Cut / Copy / Delete / Bring to Front / Send to Back are
  enabled only when something is selected; Paste only when the clipboard is
  non-empty.
- **Paste here.** The menu's Paste passes the right-click point to `paste(at=…)`,
  anchoring the clipboard group's top-left at the snapped cursor (§6.7), unlike the
  fixed-offset keyboard paste.
- **Layering action.** `_layer_selection` brings every target id (mixed components
  **and** wires) to the front, or sends them to back, as **one undoable step**
  (`scene.batch`), driving the shared `bring_to_front` / `send_to_back` methods.
  Items are processed in current-z order so their **relative stacking is preserved**
  within the moved group.
- A Select-mode **right-button press is swallowed** in `mousePressEvent` so the
  default handler cannot alter the selection out from under the menu (the menu is
  raised by the separately delivered context-menu event).

---

## 7. Code Generation

### 7.1 Output Format

The code generator produces a self-contained `circuitikz` environment:

```latex
\begin{circuitikz}
  \draw
    % wires and components
  ;
\end{circuitikz}
```

### 7.2 Mapping Rules

#### Document label styles (voltage / current)

At the top of the `circuitikz` environment, `generate()` emits a picture-scoped
`\ctikzset{voltage=european}` and/or `current=european` **only for the
non-default (european) values** of the schematic's `voltage_style`/`current_style`
(§4). So an american document (the default) produces byte-for-byte the same
output as before this feature, and a european document carries its own style
inside the source — making the `.tex` snippet self-contained regardless of the
host document's preamble. (The standalone preview template still sets
`voltage=american, current=american` globally; the picture-scoped setting
overrides it per figure.)

#### Two-Terminal Components (R, C, L, D, sources)

Each two-terminal component with origin at `(x0, y0)` and terminal pin at `(x1, y1)` (after rotation) maps to:

```latex
(x0, y0) to[KIND, LABELS] (x1, y1)
```

Where `OPTIONS` is the component's options string, e.g.:

```latex
(0,0) to[R, l=$R_1$, v=$V_R$] (2,0)
```

**Mirror.** A mirrored component (`Component.mirror`) is the canvas Flip-X —
`scale(-1, 1)` applied **after** rotation, i.e. a global horizontal flip of the
already-rotated component (the canvas `QTransform` applies `scale` outermost; see
§4.2). The far terminal is therefore the **rotated** span with its world *x*
negated about the component origin — the same `rotate-then-mirror` order used by
`component_pin_positions` and `local_span_to_world`. Consequences for a bipole:

- *Rotation ≡ 0 (mod 180)* — the bipole lies along the Flip-X direction, so the
  far terminal flips across the origin (the span reverses).
- *Rotation ≡ 90 (mod 180)* — the bipole lies **on** the Flip-X axis, so both
  terminals stay on their grid cells (the span is unchanged from the unmirrored
  component). This is what keeps a mirrored vertical bipole — e.g. the boost
  converter's load resistor — attached to its wires instead of detaching when the
  far terminal flips to the wrong side.

`to[…]` emits the bipole between those two terminal coordinates (in their natural
order) plus the CircuiTikZ `mirror` key, which supplies the reflection
*perpendicular* to the axis so off-axis features (an LED's emission arrows, a
voltage label's side) land where the canvas Flip-X puts them at every rotation.
The key is emitted only when `mirror` is set; unmirrored output is unchanged.
**Mirrored nodes.** Node-style components (op amps, transistors, flip-flops,
mux/demux, transformers, …) flip via `xscale=-1` (or the negated baked
`xscale=-s`) instead, and it is emitted **before** `rotate=` in the option list:
`node[op amp, xscale=-1, rotate=-90]`. PGF applies a node's transform options
last-listed-first, so this order rotates and *then* reflects — the canvas's global
Flip-X after rotation. The reverse order (`rotate=…, xscale=-1`, used before
issue #49) reflects in the node's own frame first, which agrees only at 0°/180°;
at 90°/270° and the diagonals the export was flipped about the other axis, so a
mirrored node's anchors, and the wires drawn to them, landed away from the canvas
pins. The **bipole** box likewise places its far terminal rotate-then-mirror
(`_bipole_node_line`); mirroring first put a mirrored 90°/270° box a span away from
its own pins. Pinned by `test_codegen.test_node_transform_puts_anchors_on_canvas_pins`
(composes the emitted options PGF's way and checks every pin lands on the canvas
pin, for op amp / npn / nmos / flip-flops / mux × 8 rotations × mirror) and
`…test_mirrored_bipole_box_is_centred_between_its_pins`; the composition order was
confirmed against pdflatex by printing each anchor's position from TikZ.

**Value protection.** The options string is mostly passed through verbatim, but
each `key=value` label slot whose *value* contains a **comma** (`v=$\phi(0,0)$` →
`v={$\phi(0,0)$}`) **or an equals sign** (`l=$v=2$` → `l={$v=2$}`) is brace-wrapped
by `protect_label_values()` (in `app/components/style.py`). TikZ's pgfkeys parser
splits the `to[]`/`node[]` option list on commas and then on the *first* `=` of
each entry, and — unlike the canvas parser — does **not** treat `$...$` as
protecting either delimiter, so an unwrapped comma *or* inner `=` inside a math
label is read as a bogus key and fails compilation (the `=` case manifests as a
"forgotten `$`" error). Values already enclosed in a single `{...}` group are left
untouched. The shared `split_top_level()` splitter (commas not inside
`$...$`/`{...}` or escaped) is the single source of truth for this, used by both
the code generator and the canvas label parser (§5.8).

**Stacked side labels.** CircuiTikZ places the `l`/`a` label of a vertical path
component by its text baseline, which for a `\shortstack` is the bottom line, so
the stack would sit too high. When the component is within 5° of vertical and the
label contains a `\\` line break, `center_stacked_labels()`
(`app/components/style.py`) emits it as `l={$\vcenter{\hbox{…}}$}`, which centres it
as on the canvas. One-line labels, horizontal components, and `v`/`i` labels are
emitted unchanged.

**Brace balancing (TeX-injection containment).** Every user text the generator
emits inside a `{…}` brace group — the options string, node/text content, wire
endpoint/mid labels, the bipole `t=` label, centred box text — is first passed
through `balance_braces()` (`app/components/style.py`): stray unmatched `}`
characters are neutralised so they cannot close the enclosing group early and
splice raw TeX into the rest of the document, and unmatched `{` are closed so
the group still compiles. Balanced (and escaped `\{`/`\}`) braces pass through
untouched, so legitimate LaTeX is unchanged. The options string is
brace-balanced *before* comma protection. The companion helper
`contains_dangerous_latex()` (same module) detects high-risk commands
(`\write18`, `\input`, `\include`, `\openout`, …) and powers the load-time
warning (§10.1); it is detection only — labels are never rewritten beyond
brace balancing. Exported documents and snippets additionally carry a security
header comment (§8.4/§8.5). Covered by `tests/test_latex_security.py` and the
containment cases in `tests/test_codegen.py`.

**Diode scale.** When the schematic contains any diode-family component
(a two-terminal member of the `Diodes` category — `library.is_diode`, §5.3),
the generator emits a picture-scoped
`\ctikzset{diodes/scale=<diode_scale>}` as the first line inside `\begin{circuitikz}`
— the **document's** `diode_scale` (the inspector control, §5; new documents default
to **0.6**, the manual's recommendation). The canvas draws the diode body at the same
scale (relative to the baked `DIODE_SYMBOL_SCALE` baseline, 0.8, in
`app/components/library.py`), so the canvas symbol and the emitted LaTeX can never
disagree. This shrinks CircuiTikZ's oversized default
diode to match the canvas SVGs (§5.3) and the user's exported snippet alike;
being inside the environment's group it never leaks into the user's other
figures. The line is omitted entirely when no diode is present.

#### Multi-Terminal Components (Tripoles)

These map to CircuiTikZ `node` syntax, **centre-placed** at the component origin:

```latex
(cx, cy) node[KIND, OPTS] (NODEID) {LABEL}
```

Where `(cx, cy)` is the component's origin coordinate and `NODEID` is
`node_<first8charsofUUID>`.

Each symbol renders at its **true CircuiTikZ size** — no grid-alignment scale is
baked, so no `xscale=`/`yscale=` stretch and no bridge leads are emitted. The pins
therefore sit at the symbol's native anchors, which do not land on the 0.25-GU grid;
a connecting wire references the named anchor `(node_id.<anchor>)` (see below) and is
reached on-canvas by the pin magnet (§5.4). The canvas geometry carries the same
true-size symbol, so the two agree.

```latex
% npn (centre-placed, true size): pins at native anchors, no scale, no leads
(0,1) node[npn] (node_id) {}
% a wire connects to a terminal by its named anchor:
(node_id.C) -- (...)
```

#### Named Anchor References

Wire endpoints and two-terminal component terminals that coincide with a
multi-terminal pin are rendered as named anchor references instead of bare
coordinates:

```latex
(78.5,80) to[R] (node_abc123.gate)
(node_abc123.out) -- (node_def456.+)
```

This makes connections explicit and produces cleaner output. **Scaled logic gates** are no exception: a scaled gate's pins sit at the true `.in k`/`.out` anchor (sized via the body height/xscale so the anchor lands at `base × scale`, §5.4), so a wire ending on such a pin is emitted as the named `(node.in k)` reference like any other multi-terminal pin — there is no lead stub and no off-grid/snapped mismatch.

**Path bipoles' extra terminals** are referenced by name too. A path bipole's two axial terminals (`pins[0]`/`pins[1]`) are the literal `to[…]` endpoints — already explicit coordinates with no clean named anchor (CircuiTikZ's `.left`/`.right` are the body *edges*, ≈ `(0.44,0)`/`(1.56,0)`, not the wire ends at `(0,0)`/`(2,0)`). But its **extra** terminals (`pins[2:]` — a thyristor `gate`, a potentiometer `wiper`, an inductor `midtap`, the centre-tapped source windings, whose pin name *is* the CircuiTikZ anchor) do have named anchors. When a wire (or a terminal marker, below) lands on one, codegen **names the device** (`to[L, name=node_xxxx]`) and emits `(node_xxxx.midtap)` instead of an opaque coordinate. The `name=` is added only when something actually references the extra terminal (`generate.named_path_devices`), so the common case — an inductor with no centre-tap connection — stays name-free (no noise). Like every named reference, this is suppressed for re-layered (`z_order ≠ 0`) devices and background-layer wires (which would be forward references). Tests: `test_codegen.test_path_bipole_extra_terminal_emits_named_anchor_ref` / `…_unconnected_extra_terminal_leaves_device_unnamed`.

**Terminal markers placed on an anchor** use the anchor name as well. A single-terminal node — a junction/open dot (`circ`/`ocirc`/…), a ground, a supply rail — is emitted as a standalone `\node[kind, …] at (coord) {…}` after the shared `\draw` (§7.x). When its position coincides with another component's named anchor, that `at` coordinate is emitted as the anchor reference: a `circ` dropped on a transformer winding becomes `\node[circ] at (node_xxxx.A1) {};`, and on an inductor centre tap `\node[circ] at (node_xxxx.midtap) {};` (naming the inductor on demand). This reuses the same `pin_coord_to_ref` map (and the single-terminal-node positions join the wire endpoints as the "reference consumers" that trigger on-demand naming of a path device); `_node_command` resolves the `at` through it. Because the markers are emitted after the `\draw` that defines those nodes, the references resolve. Test: `test_codegen.test_terminal_marker_on_component_anchor_uses_named_anchor_ref`.

#### Wires

Each wire maps to a bare `\draw` path. The wire's point list is **simplified**
(consecutive duplicates and redundant collinear vertices removed) before output,
so a straight run is always emitted as a single segment:

```latex
(x0, y0) -- (x1, y1) -- ... -- (xn, yn)
```

A wire with a non-default style (§4.3) or a custom endpoint marker is instead
emitted as its **own** `\draw[<spec>] (…) -- (…);` statement. The option `<spec>`
is built as the arrow specification first, followed by the style options
(`compose_style_options`). The arrow spec is an `arrows.meta` form
`{<start-tip>}-{<end-tip>}` where each tip comes from the marker kind
(`arrow`→`Latex`, `stealth`→`Stealth`, `open`→`Latex[open]`, `bar`→`Bar`); an
absent marker omits its tip, so an end-only arrow is `-{Latex}` and a start-only
one is `{Latex}-`. The end tip lands on the last point and the start tip on the
first; `arrows.meta` tips auto-orient to point outward. The library is loaded by
the export template (§8.4) and listed in the snippet preamble (§8.5).

A non-empty `mid_label` (§4.3) additionally emits `\node[fill=white, inner sep=1pt]
at (x,y) {…};` at the point `wire_point_at_fraction(points, mid_label_pos)` — after
the wire draw, so the opaque fill paints over the line behind the text.

**Annotation controls.** Path slots `l`, `a`, `v`, `i`, `f` support independent
placement, text style and color. Direction and side modifiers retain their
order. Stacked labels and annotations use `l2` and `a2`. A slot can suppress
symbols or text. Extra annotations reference a named label or arrow location.
Heaviside removes its internal note and winding keys from the bracket and
emits the corresponding nodes after the path. Rectangle interior text uses
a wrapped LaTeX paragraph. With ziamath, the canvas lays out individual
fragments for stacked labels and rectangle lines, including blank lines.
Voltage, current and flow notes use the native deferred queue when available.

**Measured and reusable symbols.** Per-instance settings are scoped to the
symbol. A subcircuit exports a `\ctikzsubcircuitdef` and activation with a
distinct instance name. Its terminals use `(instance-terminal)` references.
Imported shapes use their declared keyword and anchor names. The renderer
and the export use the same settings and definitions.

### 7.3 Coordinate Output

- Coordinates are output as decimal numbers rounded to 2 decimal places.
- If all coordinates are integers or half-integers, they are output without trailing zeros (e.g., `2` not `2.00`, `1.5` not `1.50`).
- **Normalisation toward the origin.** Before emission, `generate()` translates the schematic so its drawn bounding box starts near `(0,0)` (`_translate_to_origin`). The canvas places schematics in the middle of a large scene, so stored coordinates are typically offset by tens of GU; this shift makes the generated source start near the origin and far more readable, with no change to the rendered figure (CircuiTikZ crops to the bounding box). The shift is `floor(min)` over all component pin positions and wire vertices — a **whole number of GU**, so grid alignment is preserved exactly — applied only to *absolute* coordinates (component `position`, wire `points`); *relative* values (`span_override`, `label_offset`, pin offsets) are unchanged. A schematic already at the origin is emitted unchanged. The translation is internal to codegen: the saved `.hv` file and the on-canvas coordinates are untouched.

### 7.4 Node Labels

- The CircuiTikZ node name for a multi-terminal component is derived from its UUID prefix: `node_<first8charsofUUID>`.
- Wire endpoints that connect to named pins reference these node names.
- An upright, unmirrored node keeps its label inline in its own `{…}`. A
  rotated or mirrored node (and a terminal with label placement controls)
  leaves its own text argument empty and places the label in a separate
  `node[anchor=<a>] at (node_id.text) {…}`, keeping it upright; `<a>` faces
  away from the symbol (e.g. `east` for a mirrored transistor), see §5 Node
  text. DIP and QFP chip labels counter-rotate inline, with mirrored chip
  labels using a separate centred node to stay readable. Pin numbering is
  independent.
- PGF leaves a node's text out of the picture's bounding box, so inline text
  reaching past its symbol would be cropped. When any component has inline text,
  the picture starts with `circuitikz.TEXT_BOUNDS_DEF`, which makes PGF count node
  text toward the bounding box without moving it. The definition is local to the
  picture, so it also works in snippets, and it contains no `#`, so the source can
  be pasted into a beamer frame.
- Path inversion emits `invert` in the component's `to[…]` options. Node
  vertical mirror emits a negative `yscale` while preserving scale magnitude.

### 7.5 Code Generator Interface

```python
def generate(schematic: Schematic) -> str:
    """
    Pure function. Takes a Schematic and returns a CircuiTikZ string.
    Raises ValueError if the schematic violates any invariant.
    """
```

No side effects. No global state. The same `Schematic` always produces the same output.

### 7.6 Junction and Open-Endpoint Nodes

After the `\draw` path, the generator emits standalone node statements — first
junction dots, then open-endpoint circles — before `\end{circuitikz}`.

**Junction dots** — one per coordinate with degree ≥ 3 (§6.4):

```latex
\node[circ] at (x, y) {};
```

**Open-endpoint circles** — one per wire endpoint not coinciding with any
*connecting* component pin (§6.4). Pins of `NON_CONNECTING_KINDS` (the `open`
voltage annotation, which renders as `to[open]` — an open circuit) do **not**
connect a wire end, so a wire that only touches one stays open:

```latex
\node[ocirc] at (x, y) {};
```

**Degenerate wires** (fewer than two points) have no segment and connect
nothing: connectivity helpers (`open_endpoints`, `unconnected_pins`,
`junction_points`) ignore them, and `generate()` skips them so they emit no stray
lone coordinate in the `\draw` path. (Such a single-point wire previously made a
real endpoint at the same coordinate look connected, hiding its circle.)

Both sets of nodes are placed after the path's terminating `;`. Coordinates use
the same formatting rules as §7.3. Both sets are **derived** from the schematic
geometry at generation time — they are not stored in the model.

**Unconnected-pin circles** (optional) — when `generate()` is called with
`mark_unconnected_pins=True`, an additional `\node[ocirc]` is emitted at every
*component pin* that nothing connects to (`unconnected_pins()` in
`app/schematic/model.py`: a pin with no wire vertex on its coordinate and no
second connecting component pin sharing it). Pins of `NON_CONNECTING_KINDS` —
currently the `open` **voltage annotation**, which renders as `to[open]` (an
open circuit that draws nothing) — are ignored entirely: they form no
connection, so they neither suppress a real pin's circle nor get one of their
own. The current annotation `short` is a real closed wire and is *not* in this
set, so it does connect. This is the pin-side counterpart of the open-endpoint
circles above, and the two sets are disjoint by construction. The
flag is driven by the **Mark unconnected component pins** display preference
(§10.8) and defaults to `False`, so output is unchanged unless requested. All
call sites that should honor the preference (source panel, preview compilation,
and the PDF/EPS/TeX exports) pass the current preference value through. The Qt
canvas mirrors the same markers — see §10.5.

**Line-hops** (optional) — when `generate()` is called with `mark_line_hops=True`, each perpendicular crossing returned by `wire_crossings()` (§6.4) is emitted as a CircuiTikZ **`jump crossing` node** (the package's native crossing, used as the maintainers intend): `\node[jump crossing] (xingK) at (x,y) {};`, rotated `90°` when the hopper is **vertical** so the arc lands on the vertical arm. Diagonal pairs rotate the node by ±45° according to the slope and Y flip. At a mixed 45° crossing, the exporter draws the arc and gap directly along the two wire paths so each arm follows its own slope. The nodes are emitted **up front**, before any `\draw` (TikZ has no forward node references). **Both** wires at the crossing then break to the node's anchors — the hopper to `.west`/`.east` (the arm carrying the arc), the crossed wire to `.north`/`.south` (the gapped arm) — so a wire's path reads `… -- (xingK.west) (xingK.east) -- …` (the space starts a fresh sub-path), leaving the crossing itself for the node to draw. The anchor for each arm is chosen by its position relative to the crossing (`_crossing_anchor`), validated against the shape; multiple crossings on one wire chain (`(xing0.east) -- (xing1.west)`). Node positions pass through the same `_y` Y-flip as the rest of the figure. The default `bipoles/crossing/size` is used (no `\ctikzset` override); its measured anchor offset (0.14 GU) is `HOP_HALF_GU`, which the canvas matches. The flag is driven by the **Draw line-hops** display preference (§10.8), defaults to `False` at the `generate()` layer (the app passes the preference, which defaults on), so output is unchanged unless requested. *Limitation:* CircuiTikZ crossing nodes are fixed-size, so two crossings closer than ~0.28 GU (rare — adjacent grid cells) can visually overlap; there is no auto-shrink (unlike the former hand-drawn bump).

**Wire and component z-layering** — wires **and every component** participate in one z-order stack (§7.7): an object with `z_order < 0` is emitted in the **background** block (before the shared path, sorted ascending by z-order), `z_order > 0` in the **foreground** block (after), and `z_order == 0` stays at the default layer (a circuit component in the shared `\draw` path / a drawing annotation after the block) — so default output is unchanged. A re-layered **circuit** component is emitted as its own `\draw …;` statement (`_component_layer_lines`), a `\ctikzset`-group node (gate/transformer) as its own group, and a drawing annotation via its standalone-command path. **Layer-block wires and any wire connecting to a re-layered node use absolute coordinates, not named anchors.** A multi-terminal node (op amp, MOSFET, BJT) defined in a layer block (or the main `\draw`) must not be referenced by name from elsewhere if that reference could precede the definition (a LaTeX compile error). The generator therefore builds `pin_coord_to_ref` from **only `z_order == 0` components**, and the background-layer wire emit passes `pin_coord_to_ref=None`; affected endpoints fall back to bare coordinates, which connect exactly via the node's scale / bridge leads (see the codegen module docstring), so there is no geometric loss.

### 7.7 Drawing Annotation Commands

After junction and open-endpoint nodes, the generator emits standalone commands for drawing annotations (`text_node`, `rect`, `circle`). These produce nothing inside the `\draw` path block — `_component_lines()` returns `[]` for drawing kinds. (A re-layered **circuit** component — `z_order ≠ 0` — is likewise lifted out of the shared `\draw` block into its own `\draw …;` statement in the matching background/foreground layer; see §7.6 "Wire and component z-layering" and `_component_layer_lines`.)

**Text nodes** (`text_node`):

```latex
\node[font=\fontsize{SIZE}{LEADING}\selectfont, rotate=R] at (x,y) {text};
% when span_override is None and rotation is 0:
\node at (x,y) {text};
```

`LEADING` = `SIZE × 1.2`, formatted with the same rules as §7.3. `rotate=R` is emitted only when `Component.rotation != 0`; when both font and rotate options are present they appear together in the same `[…]` option list.

**Rotation direction:** `Component.rotation` stores the angle as Qt applies it on the canvas. TikZ `rotate=` uses the opposite convention (CCW, standard math), so the emitted angle is `(-rotation) % 360`. For example, `Component.rotation=90` → `rotate=270`.

**Rectangles** (`rect`):

```latex
\draw[STYLE] (x1,y1) rectangle (x2,y2);
% when the style is default (solid):
\draw (x1,y1) rectangle (x2,y2);
% when the rect has centred text, a second node follows at the box centre:
\draw (0,0) rectangle (4,2);
\node at (2,1) {$H(s)$};
```

`(x2,y2) = (x1+dx, y1+dy)` where `(dx,dy)` is `span_override` when set, or `default_span = (2,2)` otherwise. `STYLE` is composed by `compose_style_options()` from `line_style`, the unified `line_width`, `line_color` (as `draw=<c>`), and `fill_color`, in that order — the bracket is omitted when all are default. When `Component.options` (the centred text) is non-empty, `_centered_text_line` appends a separate `\node[font=…] at (cx,cy) {text};` at the selected compass position on the rectangle (the centre by default), with an `anchor=` option for a non-centred label anchor; the font option reuses `_text_node_line`'s composition (omitted at the default 12 pt / no styling), and a text-free rect emits only the `\draw` line. The `y_flip` transform applies to all coordinates.

**Terminal labels.** For `circ`, `ocirc`, `diamondpole`, `odiamondpole`,
`squarepole`, and `osquarepole`, the separate label node uses the selected
`anchor=` and references the symbol's selected compass anchor. Center
references the existing `.text` anchor.

**Seven-segment displays.** Properties exposes Box, Dot, Val, and Bits for
`bare7seg`. Export uses CircuiTikZ's `seven segment val=… dot … box …` or
`seven segment bits=… dot … box …` key. Val and Bits are mutually exclusive.
Val accepts 0–15, A–F, and minus. Bits accepts seven binary digits in a–g
order. Clearing the Dot checkbox selects `none`. With Dot enabled, choose
`empty`, `off`, or `on`.

**Circles** (`circle`):

```latex
\draw[STYLE] (cx,cy) circle (r);
% non-square bounding box → ellipse:
\draw[STYLE] (cx,cy) ellipse (rx and ry);
% with centred text, a node follows (shared with rect):
\draw (1,1) circle (1);
\node at (1,1) {$\Sigma$};
```

Centre `(cx,cy) = (x0+dx/2, y0+dy/2)`, radii `rx = |dx|/2`, `ry = |dy|/2` (`_circle_line`). `circle (r)` is emitted when `rx == ry`, otherwise `ellipse (rx and ry)`. `STYLE` and the centred text `\node` work exactly as for rect (the latter via the shared `_centered_text_line`).

**Arc.** A TikZ drawing annotation starts at the placement point and emits
`\draw[-{Stealth}, draw=red] (x,y) arc[start angle=0, end angle=300, radius=0.5];`
for the defaults and a red line. The end tip can also be Latex, Triangle, To,
Bar, Circle, or Diamond. The canvas and export both follow the stored sweep
and the component transform.

### 7.8 Symbol Style (line style, line colour, fill)

Circuit symbols store `line_style`, `line_color` and `fill_color` (§4.2).
`app/components/shapes.py` provides the shared capability tables and resolves the
effective fields for the inspector, canvas and generator. Most kinds take colour.
Fill is available for symbols with fillable bodies, such as boxes, sources, meters,
gates and op amps. The generated library also captures CircuiTikZ's native
regions for European resistors, capacitors, empty and stroke diodes, and other
supported variants. American resistors and full IGCT have line colour only.
Most node symbols and boxed two-port path symbols take dashed outlines. Drawing
blocks retain all three controls, and custom components inherit their base kind's
capabilities. Unsupported stored fields are preserved in the file and ignored when
painting and exporting.

To regenerate the tables, run `uv run python scripts/find_fillable_kinds.py` with
`pdflatex`, CircuiTikZ, `pdftoppm` and Pillow. The script renders each library kind
unmodified and with each style inside its component options. It measures colour
and dash changes and requires a compact yellow region for fill (at least 12 pixels
at 60 dpi with a bounding-box aspect ratio of at least 0.3). The generator applies
compatibility exclusions for the fallback capability table. For the explicitly
listed fill examples, the library generator captures the native painted
regions, including multipart and open-outline geometry, and stores supported
styles and variants with their assets.

The exporter appends supported options to the component's `to[…]` or `node[…]`
bracket, in line style, `color=…`, `fill=…` order. Styling preserves the component's
layer and named anchors. For styled path components, terminal shortcuts such as
`o-o` emit separately scoped endpoint nodes so they retain their usual appearance.

```latex
\draw (0,0) to[generic, color=red, fill=yellow, l=$Z$, v=$v$] (2,0)
      (4,0) node[op amp, dashed, color=red, fill=yellow] (node_9aadb6d0) {};
```

---

## 8. Preview and Export

### 8.1 Full Schematic Preview

A rendered PDF preview of the complete schematic is produced by:

1. Wrapping the generated CircuiTikZ in a minimal `.tex` document.
2. Running `pdflatex` in a temporary directory via `subprocess`. The argument
   vector is always passed as a list (never `shell=True`) and includes
   `-no-shell-escape`: because a `.hv` file may originate from an untrusted third
   party and label/text fields are emitted verbatim into the generated LaTeX,
   disabling shell-escape explicitly guarantees a crafted label can never invoke
   `\write18` / external commands, independent of the local TeX installation's
   default. Covered by `tests/test_latex_security.py`. On Windows every tool
   subprocess (pdflatex, latex, dvisvgm, pdftocairo/inkscape) is additionally
   launched with `CREATE_NO_WINDOW` (`tools.run_kwargs()`): the app ships as a
   windowed (no-console) executable, so a console child would otherwise flash
   its own console window over the app on every render.
3. Rendering the output PDF page to a `QImage` with Qt's own PDF engine
   (`PySide6.QtPdf.QPdfDocument`) — `pdf_to_qimage()` loads the PDF bytes from an
   in-memory `QBuffer` and renders page 0 at the worker's DPI. No external
   process and no Poppler dependency. (The `QByteArray` backing the buffer is
   held in a local for the buffer's lifetime — `QBuffer` references it without
   copying.)
4. Displaying the image in the preview panel.

The preview is triggered by:
- A **Compile** button (toolbar)
- Automatically, with a 500 ms debounce (`_SCHEMATIC_DEBOUNCE_MS`), after any schematic edit. The short delay is practical because the render step is now Qt-native (QtPdf, §8.4) and turns around quickly; the debounce only needs to coalesce a burst of rapid edits.

Compilation runs in a `QThread` (`PreviewWorker`). The main thread is never blocked. While compiling, a spinner is shown in the preview panel. If `pdflatex` returns a non-zero exit code, the error log is shown in the preview panel in place of the image. An exception raised while *refreshing* the source/preview (e.g. generation failing on an invalid intermediate state) is reported in the **status bar** ("Preview update failed: …") rather than swallowed silently.

The worker thread is always stopped before the application exits: `PreviewWorker` connects its (idempotent) `shutdown()` to `QApplication.aboutToQuit`, and the main window's `closeEvent` also calls it. This covers every exit path (window close, `app.quit()`, or a teardown that bypasses the window) and prevents Qt's "QThread destroyed while still running" abort.

> **Threading invariant — never construct Qt objects on a worker thread.**
> No `QImage`, `QPixmap`, `QPainter`, `QPainterPath`, `QColor`, `QTransform`,
> `QFont`, or any `QObject` may be created (or have its last reference dropped) on
> a thread other than the UI/main thread. Worker threads (the preview `QThread`,
> the `render_async` `QThreadPool`, the auto-export pool, any future `QRunnable`)
> must produce only **plain Python/Qt-free data** — strings, `bytes`, dataclasses,
> file paths — and hand it back to the UI thread (a queued signal), which builds
> the Qt objects. *Why:* constructing a Qt object off the UI thread mutates
> shiboken's wrapper bookkeeping; if the UI thread garbage-collects at the same
> moment, the two race and corrupt the heap — a non-deterministic crash, reliable
> on aarch64 (Raspberry Pi) and intermittent elsewhere. This bit two render paths
> (label `QPainterPath`, §5.8; preview `QImage`, here) and is the rule that keeps
> it from recurring. **Established Qt-free worker → UI-thread-builds pattern:**
> the `render_async` pool emits an SVG string and `_dispatch` builds the
> `QPainterPath` (§5.8); the preview worker emits PDF `bytes` and
> `PreviewWorker._on_pdf_ready` builds the `QImage`; the auto-export worker
> (`_run_auto_export_job`) writes the Qt-free formats and returns the PDF `bytes`
> in its `_AutoExportResult`, and `MainWindow._on_auto_export_finished` renders the
> PNG `QImage` on the UI thread. No worker thread constructs a Qt object.

### 8.2 Equation Preview

The Properties Panel does not provide per-field equation previews. Component annotations are rendered as typeset math directly on the canvas (§5.8); the full schematic preview (§8.1) remains the authoritative rendered view of the complete diagram.

### 8.3 Options Label Auto-Placement (legacy)

> **Superseded by §5.8.** Labels now render as per-slot vector math auto-placed on conventional sides of the body; they are not draggable and do not use `label_offset`. A legacy single-label overlap-avoidance pass still runs once (setting `label_offset` via a `MoveOptionsLabelCommand` bundled into the edit) so old files and the undo stack round-trip, but the canvas ignores the result. The `label_offset` field itself is documented in §4.2.

### 8.4 LaTeX Template

The minimal template used for full schematic preview:

```latex
% Generated by Heaviside.
% SECURITY: label and text fields below are raw LaTeX taken verbatim from the
% schematic (.hv) file. If that file came from an untrusted source, compile
% WITHOUT shell-escape (the default; e.g. `pdflatex -no-shell-escape`) so a
% crafted label can never execute external commands via \write18.
\documentclass[border=4pt]{standalone}
\usepackage[american]{circuitikz}
\usetikzlibrary{arrows.meta}
\ctikzset{voltage=american, current=american, resistor=american}
\begin{document}
% CIRCUITIKZ_SOURCE
\end{document}
```

Every full generated document begins with the `_SECURITY_HEADER` comment block
shown above (and the snippet header, §8.5, carries the same warning): label and
text fields flow verbatim into the LaTeX, so anyone re-compiling the exported
source by hand must not enable shell-escape on a file from an untrusted source.
Heaviside's own compiles always pass `-no-shell-escape` (§8.1). The **dark
preview template** (`_SCHEMATIC_TEMPLATE_DARK`, used by `build_tex(dark=True)`
for the on-screen preview only, §10.1) adds a `\pagecolor`/`\color` pair whose
colours are **derived from the canvas dark palette**
(`app/canvas/style._DARK`: `COLOR_BACKGROUND` / `COLOR_NORMAL`) so the canvas
and the dark preview can never drift apart; exports always use the light
template.

`\usetikzlibrary{arrows.meta}` provides the named arrow tips (`Latex`,
`Stealth`, `Latex[open]`, `Bar`) used by wire endpoint markers (§4.3, §7.2). The
includable snippet (§8.5) lists the same library in its required-preamble
comment so host documents load it too.

The string `% CIRCUITIKZ_SOURCE` is replaced verbatim by the output of
`generate(schematic, y_flip=True)`.  Two conventions govern the two call sites:

- **Source panel** — calls `generate(schematic)` (Y-down, matching Qt canvas
  convention) so the source is human-readable and consistent with what the user
  sees on screen.
- **Preview compilation** — calls `generate(schematic, y_flip=True)` to negate
  all Y coordinates before passing the source to `build_tex()`.  Using
  `yscale=-1` on the TikZ environment would flip the visual output but leave
  path *directions* unchanged, causing polarised components (voltage sources,
  diodes, etc.) to render with inverted polarity markers.  Negating Y in the
  coordinates themselves corrects both orientation and path direction.
- **American style** — `\usepackage[american]{circuitikz}` plus
  `\ctikzset{voltage=american, current=american, resistor=american}` ensures
  component symbols match the canvas (§5.6).

The `border=4pt` option on `standalone` provides a small uniform margin.

**Document preamble settings (§7.2).** `build_tex(siunitx=…, extra_preamble=…)`
and `build_snippet(…)` accept the schematic's two preamble settings. At their
defaults (siunitx off, empty preamble) the output is **byte-for-byte unchanged**.
With `siunitx` on, the CircuiTikZ load becomes
`\usepackage[american,siunitx]{circuitikz}` (the option list, not a separate
package). A non-empty `preamble` is spliced verbatim just before
`\begin{document}`, under a `% --- Custom preamble (from this document's
settings) ---` marker. The preview worker captures both settings on the UI
thread before each compile (`PreviewWorker.set_preamble`, alongside `set_dark`),
and the auto-export job snapshots them with the source. `_apply_preamble_options`
performs both edits as plain string replacements on the chosen template, so the
splice is identical for the light and dark templates.

### 8.5 Export to TeX

**File → Export to TeX…** (`Ctrl+E`) writes the schematic as an includable
CircuiTikZ `.tex` snippet, chosen via a save dialog (default filename derived
from the current document, defaulting to `untitled.tex`). The output is produced
by `build_snippet()` in `app/preview/latex.py`:

```latex
% CircuiTikZ schematic exported from Heaviside.
% Include in your document with \input{<this file>}.
% Your document preamble must contain:
%   \usepackage[american]{circuitikz}
%   \usetikzlibrary{arrows.meta}
%   \ctikzset{voltage=american, current=american, resistor=american}
% SECURITY: label and text fields below are raw LaTeX taken verbatim from the
% schematic (.hv) file. If that file came from an untrusted source, compile
% WITHOUT shell-escape (the default; e.g. `pdflatex -no-shell-escape`).
\begin{circuitikz}
  ...
\end{circuitikz}
```

The snippet is a bare `circuitikz` environment preceded by a comment listing the
preamble packages the host document must load, plus the same shell-escape
security warning the full document template carries (§8.4) — it deliberately omits
`\documentclass` and `\begin{document}` so it can be `\input` into an existing
document rather than compiled on its own. The source is generated with
`generate(schematic, y_flip=True)` (Y-up convention, like preview compilation in
§8.4) so the included figure renders in the same orientation as the canvas. When
the document's preamble settings (§7.2) are non-default, the comment block
reflects them: `siunitx` changes the listed CircuiTikZ option to
`[american,siunitx]`, and a custom `preamble` is listed (commented) for the user
to copy into their own preamble — a snippet is `\input` into a body and cannot
add packages itself.

### 8.6 Export to PDF / EPS

**File → Export to PDF…**, **File → Export to EPS…**, and **File → Export to
SVG…** write a compiled image of the schematic, suitable for `\includegraphics`
in a LaTeX document (or any other consumer). All reuse the §8.1 compile pipeline:

1. `generate(schematic, y_flip=True)` → `build_tex()` → `compile_tex()` yields
   PDF bytes (run synchronously on the UI thread; the status bar shows
   "Compiling…").
2. **PDF export** writes those bytes directly.
3. **EPS export** converts them with `pdf_to_eps()`, which runs
   `pdftocairo -eps`. The `-eps` flag emits Encapsulated PostScript with a tight
   bounding box derived from the PDF crop box.
4. **SVG export** converts them with `pdf_to_svg()`, which runs
   `pdftocairo -svg` — the same Poppler tool as EPS, so SVG adds **no dependency**
   beyond the one EPS already requires. The standalone PDF is already cropped
   tight, so the SVG inherits that extent. Both share the `_pdf_to_vector` helper.

   **Converter selection (`vector_converter()`).** Both EPS and SVG pick their
   converter the same way: `pdftocairo` when it resolves (preferred — Poppler
   is lightweight and starts instantly), otherwise **Inkscape** (1.x CLI:
   `inkscape <pdf> --export-type=<eps|svg> --export-filename=<out>`), so users
   who already have Inkscape installed need no Poppler at all. Inkscape is a
   first-class tool in `tools.TOOLS` (Preferences → Tools override, §10.8) and
   resolution additionally checks its well-known install locations
   (`_EXTRA_TOOL_CANDIDATES`: the macOS `.app` binary and Windows
   `Program Files\Inkscape\bin`), because Inkscape's installers do not put the
   CLI on `PATH`. With neither converter available, `_pdf_to_vector` raises a
   `CompileError` naming both install options.

5. **PNG export** renders the compiled PDF to a `QImage` via `pdf_to_qimage`
   (QtPdf — no extra dependency) at the **PNG resolution** preference (default 300
   dpi, §10.8) and saves it with `QImage.save`.

**Without LaTeX.** When `pdflatex` is missing (`check_dependencies()`), the PDF,
SVG and PNG exports, auto-export, and Copy as Image draw the figure from the canvas
instead (`app/canvas/export.py`, `CanvasFigure`). With `pdflatex` present they always
use the compile pipeline. EPS always needs LaTeX, since Qt cannot write it.

- The figure is drawn by a private scene holding a copy of the document, so the
  selection, hover, and edits in progress never appear. Labels are typeset
  synchronously (`mathrender.render_inline`).
- `style.figure_mode()` switches to the light palette and turns `SHOW_EDIT_MARKS` off
  while drawing; rectangle text then overflows its box, as in LaTeX, instead of being
  clipped. Items must check that flag before painting anything that is not
  part of the figure: pin and connection dots, the `open` guide line and its label
  backdrop, the empty-text placeholder, and the degenerate-wire ✕. The scene paints
  no paper or grid.
- The figure is cropped to its painted pixels plus 4 pt, at 1 GU = 1 cm like the
  compiled figure. PNG uses the PNG-resolution preference on white; PDF
  (`QPdfWriter`) and SVG (`QSvgGenerator`) are vector.
- The status bar says the figure was drawn without LaTeX. Labels that ziamath would
  print as raw source (`\SI`, `\shortstack`, preamble macros; `CanvasFigure.untypeset`)
  are named in a warning after the file is written or copied, or in the status bar
  for auto-export.

Unlike the §8.5 `.tex` snippet, the compiled formats require `pdflatex` at export
time (and `pdftocairo` for EPS/SVG), but the result is a self-contained
image that does not need the host document to load `circuitikz`. Compile or
conversion failures are reported in a dialog (the `pdflatex` log is included for
compile errors) and leave no file behind. For a `pdflatex`/`lualatex` workflow,
PDF is the natural choice; EPS is for `latex`+`dvips` PostScript workflows; SVG
suits the web and vector editors (Inkscape, Illustrator); PNG is a portable
raster for slides/docs.

**Copy to clipboard.** **Edit ▸ Copy as Image** (`Ctrl+Shift+C`), and a Copy
PNG icon button in the LaTeX preview header (§10.5), place the compiled figure on
the clipboard as a raster image (`pdf_to_qimage` at the PNG-resolution preference →
`clipboard().setImage`) for pasting into slides/docs/chat. **Only PNG is offered**:
the common paste targets (Word, PowerPoint, Google Docs) rasterize a pasted figure
regardless of the source flavor, so the earlier Copy PDF / Copy SVG (with macOS
pasteboard-UTI vector flavors) were dropped as misleading — vector output stays
available via **Export** (PDF/EPS/SVG). The copied figure always uses the **light**
export template (`build_tex` without `dark`), so dark mode never affects what is
pasted. Without `pdflatex` the image is drawn from the canvas, as above; failures
report as for export.

### 8.7 Dependencies

- `pdflatex` is needed for the **PDF preview pane** (§8.1) and **EPS export**, and is used for the other image exports when present; without it they are drawn from the canvas (§8.6). Its presence is checked by `check_dependencies`. When it is missing, **no dialog is shown** — instead the preview pane itself displays a light, centred "LaTeX not found" notice (an info icon, an explanation that `pdflatex` is not on the `PATH`, and an OS-specific install recommendation linking MacTeX / MiKTeX / TeX Live, plus a pointer to Preferences ▸ Tools). The notice is set at startup when the tool is absent and refreshed on every compile attempt (`_PreviewPanel.show_no_latex()`), so configuring a path or installing LaTeX clears it on the next compile. Genuine compile *errors* (LaTeX present, document fails) still use the red error strip.
- **Tool discovery.** Which binary runs for each external tool (`pdflatex`, `latex`, `dvisvgm`, `pdftocairo`, `inkscape`) is resolved by `app/preview/tools.py`: an explicit **user-configured path** (Preferences → Tools, §10.8) wins when it points at a runnable file, otherwise the tool is looked up on the `PATH` (augmented on macOS with common install dirs a Finder/Dock launch would not inherit), and finally any well-known install locations for that tool (`_EXTRA_TOOL_CANDIDATES` — Inkscape's macOS `.app` and Windows `Program Files` binaries). The UI pushes the configured paths into `tools.set_tool_paths()` at startup and when preferences change; `tools` has no Qt dependency, so the codegen/preview modules never touch `QSettings`.
- **On-canvas equation labels need no LaTeX.** They render via the bundled, pure-Python **ziamath** engine when `latex`/`dvisvgm` are absent (§8.4); when those are present the higher-fidelity LaTeX engine is used instead. So drawing, typeset canvas labels, CircuiTikZ source generation, and the `.tex` export and the PDF/SVG/PNG exports (§8.6) all work with no LaTeX install — only the PDF preview and EPS export require it.
- The PDF preview is rendered by the `QtPdf` module that ships with PySide6 — no external process and no Poppler. There is no `pdf2image`/Poppler dependency for the preview.
- A PDF→vector converter — `pdftocairo` (Poppler, preferred) **or** `inkscape` (automatic fallback) — is required **only** for EPS and SVG export (§8.6). It is checked on demand in `pdf_to_eps`/`pdf_to_svg` (not at startup), so users who never export EPS or SVG are not warned about a missing converter.
- The `circuitikz` LaTeX package must be installed in the TeX distribution (for the preview and image exports).

---

## 9. File Format

### 9.1 Save Format

Schematics are saved as UTF-8 JSON files (no byte-order mark) with the extension `.hv`.

Saving **validates first**: `save()` runs `validate()` (§4.5) on the in-memory
document and raises `SchematicSaveError` — writing **nothing** — when it is
invalid, so a corrupted in-memory state can never overwrite a good file on
disk. Serialisation uses `allow_nan=False`, so a stray NaN/Infinity in a
numeric field also fails the save cleanly instead of producing a file the
loader would reject.

Saving is **atomic and durable**: the JSON is written to a sibling
**per-process** temporary file (`<name>.tmp.<pid>`, so two processes saving
the same path cannot collide), **fsync'd**, and then renamed over the target
via `os.replace`, so an interrupted or failed write never corrupts an existing
file (the temp file is removed on failure). Before the rename, an existing
destination is copied to a **`<name>.bak`** sibling (e.g. `circuit.hv.bak`) as
a one-deep backup of the file being replaced; the copy is best-effort and a
failure to write the `.bak` never blocks the save itself.

### 9.2 Schema

```json
{
  "version": "0.9",
  "name": "My Schematic",
  "config": {
    "voltage_style": "american",
    "current_style": "american",
    "symbol_style": {},
    "siunitx": true,
    "preamble": "",
    "mark_unconnected_pins": false,
    "line_hops": true,
    "mark_open_ends": true,
    "mark_junctions": true,
    "diode_scale": 0.6
  },
  "components": [
    {
      "id": "3f2a1b4c-...",
      "kind": "R",
      "position": [0.0, 0.0],
      "rotation": 0,
      "mirror": false,
      "options": "l=$R_1$, v=$V_R$"
    }
  ],
  "wires": [
    {
      "id": "9a8b7c6d-...",
      "points": [[0.0, 0.0], [2.0, 0.0], [2.0, 2.0]]
    }
  ],
  "metadata": {}
}
```

The top-level **`config`** object (added in format 0.2) holds document-level
CircuiTikZ conventions: `voltage_style` and `current_style`, each `"american"`
or `"european"` (§4 / §7.2). A 0.1 file has no `config`; it loads with american
defaults, and an unrecognised style value is coerced to american rather than
failing the load. `save` always writes the object at the current version.

A component may also carry optional keys when non-default: `span_override`,
`z_order`, the unified `line_width` (stroke/outline width), **`node_text`** (the
`{…}` slot text of a node-style component, written only when non-empty, §5.4),
**`node_side`** (a single-terminal node's placement keyword `left`/`right`/`above`/
`below`, written only when non-empty — format 0.8, §5.4), style fields
(`fill_color`/`line_color`/`line_style` — on circuit symbols as well as blocks from format 0.13, §9.4 — and the font fields), and for `rect`/`circle` the
**`wire_connections`** flag (always written from format 0.12; absent ⇒ legacy ⇒ on), and **`variants`** — a `{name: true}`
map of active boolean variants
(§5.4), e.g. `"variants": {"filled": true}`. Only active variants are written.
For back-compat the loader also reads the legacy top-level `filled` /
`body_diode` keys (written by pre-variants builds) into the variants map; the
saver writes only the `variants` map. This is an additive, back-compatible change
that does not bump the format version (§9.4).

**Kind stability across CircuiTikZ re-generations.** A component stores only its
`kind` string — never its geometry, pins, or bbox, all of which are looked up
fresh from the registry at load time. So re-running `components/generate_library.py`
against a new CircuiTikZ library is safe by construction: appearance/alignment
changes flow into old files automatically, and the `kind` (a separate field from
the CircuiTikZ `tikz` keyword) is the stable identifier. The *one* thing that can
break an old file is a **renamed/removed kind**; `_KIND_ALIASES` in `schematic/io.py`
(`{old_kind: current_kind}`, applied before the registry lookup) migrates those so
old files keep loading. An unmapped unknown kind is rejected with a clear
validation error (§9.3), never silently corrupted.

### 9.3 Validation on Load

On file load, the application:

1. Refuses an implausibly large file **before reading it**: anything over
   `_MAX_FILE_BYTES` (32 MB; a real schematic is a few hundred KB at most) is
   rejected via `stat()` so a hostile/corrupt file cannot exhaust memory.
2. Parses the JSON with the `NaN`/`Infinity`/`-Infinity` literals **rejected**
   (`parse_constant`); as belt-and-braces, every numeric field is additionally
   checked finite (`_finite`) during deserialisation — a non-finite coordinate
   would otherwise poison geometry math far from the load site.
3. Validates JSON schema structure. Every typed field rejects a
   wrong-typed value with a descriptive `SchematicLoadError` (never a raw
   `TypeError`/`ValueError`/`KeyError`). Type checks are strict where it
   matters: a boolean is **not** accepted for an integer field (e.g.
   `z_order`), while a `rotation` stored as an **integral float** (`90.0`) is
   accepted and normalised to `int` (a tolerance for hand-edited files).
4. Verifies the `version` field is a known file-format version (§9.4).
5. Validates all invariants listed in Section 4.5 — including that every wire
   has at least two points, so a degenerate wire in a corrupt file fails the
   load instead of crashing the canvas/codegen later.
6. On validation failure, shows an error dialog with a description of the first failing check and does not load the file.
7. The loader validates each saved subcircuit path and imported shape definition
   before registering it. After a successful load, the main window scans labels,
   options, and each custom or configured symbol's definition, settings and
   extra options with `contains_dangerous_latex()` (§7.2) and shows a **warning**
   when any contains potentially dangerous LaTeX commands (`\write18`,
   `\input`, …) — the file still opens (labels are typeset with
   `-no-shell-escape` regardless, §8.1), but the user is told before
   re-compiling the export by hand (§10.1).

### 9.4 Versioning

The JSON `version` field is the **file-format version** (`_FORMAT_VERSION` in `schematic/io.py`), tracked **independently of both the application version and the spec version**. It changes *only* when the on-disk format changes — not on every app release — so it remains a reliable answer to the one question it exists for: "can this build read this file?" (Most app releases ship UI, component, or bug-fix changes that leave the format untouched, and such a release must not restamp saved files with a new format number.) The loader accepts any version in `_KNOWN_VERSIONS` (`{"0.1", …, "0.18"}`); `save` always writes the **current** format version (`0.18`). The bumps are backward-compatible (older files still open with defaults for the missing fields) — `save` then re-stamps them at the current version. A file whose `version` is not recognised is rejected with a descriptive error that tells the user the file was likely saved by a newer release and to update Heaviside.

Format versions:

- **0.1** — the initial (pre-1.0) format. The on-disk shape is **not yet stable**: while the project is in its early (alpha) phase it may change between releases without migration support, so a `.hv` file is not guaranteed to load in a later version. There are no earlier formats, so the loader performs no migration; it validates the file against the current schema and rejects anything it does not recognise. Once the format stabilises it will be promoted to `1.0` and later changes will document migration rules.
- **0.2** — added the top-level `config` object (document voltage/current label styles, §9.2). A 0.1 file loads unchanged with american defaults.
- **0.3** — covers the optional wire/component fields accumulated since 0.2 (`start_marker`/`end_marker`, the endpoint/mid labels and placements, `hop_mode`, `z_order`, `line_width`, `scale`, `params`, `variants`, `span_override`), so an **older build that would silently strip them refuses the file** instead of corrupting it on its next save. 0.1/0.2 files load unchanged; new documents declare 0.3.
- **0.4** — extends `z_order` from drawing annotations to **every component** (any component can be sent to front/back, §9.4 Z-order). A 0.3 build would silently strip a plain component's `z_order` on save, so the bump makes it refuse the newer file. 0.1–0.3 files load unchanged (an absent `z_order` defaults to 0); new documents declare 0.4.
- **0.5** — adds the document **preamble settings** to `config` (`siunitx` flag and free-form `preamble` string, §7.2). A 0.4 build would silently strip them on save, so the bump makes it refuse the newer file. 0.1–0.4 files load unchanged — an absent `siunitx` key defaults **on** (the new-document default) and `preamble` to empty; new documents declare 0.5.
- **0.6** — adds a per-component **`node_text`** (the `{…}` slot of a node-style component, §5.4). A 0.5 build would silently strip it on save, so the bump makes it refuse the newer file. 0.1–0.5 files load unchanged — an absent `node_text` defaults to empty, and a **legacy power-rail `l=` slot is migrated into `node_text` on load** (the rail's voltage name now renders from the `{…}` slot; other options in the bracket are preserved). New documents declare 0.6.
- **0.7** — adds the document **`symbol_style`** map to `config` (per-family symbol style: american/european resistors, cute/american/european inductors — §5.4). A 0.6 build would silently strip it on save, so the bump makes it refuse the newer file. 0.1–0.6 files load unchanged — an absent `symbol_style` defaults to empty (all american). New documents declare 0.7.
- **0.8** — adds a per-component **`node_side`** (a single-terminal node's placement keyword left/right/above/below — the user-set inversion-bubble side, §5.4). A 0.7 build would silently strip it on save, so the bump makes it refuse the newer file. 0.1–0.7 files load unchanged — an absent `node_side` defaults to empty (centred).
- **0.9** — adds three document **`config`** fields: **`mark_unconnected_pins`** and **`line_hops`** (the display options moved out of app Preferences, §10.3) and **`diode_scale`** (the CircuiTikZ `diodes/scale` body size, §5). A 0.8 build would silently strip them on save, so the bump makes it refuse the newer file. 0.1–0.8 files load unchanged — defaults: marks off, line-hops on, diode scale 0.8. New documents declare 0.9.
- **0.10** — adds two document **`config`** fields: **`mark_open_ends`** (draw `ocirc` terminals at dangling wire ends) and **`mark_junctions`** (draw `circ` dots at wire junctions), both default **on** (§6.4/§10.3). A 0.9 build would silently strip them on save, so the bump makes it refuse the newer file. 0.1–0.9 files load unchanged — both default on, preserving the prior always-draw behaviour. New documents declare 0.10.
- **0.11** — adds the document **`custom_components`** map to `config` (user-defined custom components, §5.10: base kind, scoped `ctikzset`, extra options, re-measured pins, and captured geometry — keyed by custom kind). A 0.10 build would silently strip them on save (and could not draw a placed custom component), so the bump makes it refuse the newer file. 0.1–0.10 files load unchanged — an absent `custom_components` defaults to empty; a malformed entry is skipped rather than failing the load. New documents declare 0.11.
- **0.12** — adds three component fields (issue #49): **`mirror_v`** (the user's vertical mirror, folded into the effective `mirror`/`rotation`; written only when on, §6.5), **`line_color`** on rect/circle/bipole (outline colour, written only when non-empty) and **`wire_connections`** on rect/circle (opt-in block-diagram edge wiring, always written). A 0.11 build would silently strip them on save, so the bump makes it refuse the newer file. 0.1–0.11 files load unchanged — no vertical mirror, no line colour, and `wire_connections` **on** for every box (every box edge was connectable before 0.12, so existing block-diagram wires stay attached). New documents declare 0.12.
- **0.13** — circuit symbols may now carry the `StyledComponent` appearance fields **`line_style`**, **`line_color`** and **`fill_color`** (§4.2, §7.8), each written only when non-empty (previously only rect / circle / bipole did). A 0.12 build would silently strip them on save, so the bump makes it refuse the newer file. 0.1–0.12 files load unchanged — an absent field defaults to empty, i.e. no style change. New documents at that revision declare 0.13.
- **0.14** — stores path inversion (`invert`) and the `arc` drawing kind
  (`start_angle`, `end_angle`, `radius`, `arrow_style`, plus the existing
  `line_color`). Transistor accessories and chip numbering use the existing
  `variants` map. IEEE gate input settings use the existing `params` map.
  Rectangles and the six terminal symbols store non-centre `label_anchor` and
  `label_position` settings. Seven-segment controls use the existing `variants`
  and `params` maps.
  The document resistor style remains valid in earlier versions and in 0.14.
- **0.15** — stores independent label color and gap, plus rectangle interior
  text, color, anchor, alignment, and fill opacity.
- **0.16** — extends `fill_opacity` to styled components. Fills in this format default
  to 0.5. Earlier files with a fill and no saved opacity retain 1.0. Arc labels
  use the existing `node_text` and `label_color` fields. Earlier files retain their original fills.
- **0.17** — wires can store `line_color`. A configured symbol stores `native`,
  a measured component specification scoped to its instance.
- **0.18** — `config.crossing_modes` holds per-intersection overrides. Custom
  specifications may include `mode`, `definition` and `text_anchor`.
- **0.19** — crossing keys use the sorted wire IDs and the intersection index
  along the first wire. The loader converts position keys in 0.18 files. Moving
  either wire preserves its crossing style while the pair still intersects.
  An edit that removes the crossing clears its override. Undo restores both.
  Filled components store opacity explicitly. Missing opacity means 0.5 for
  formats 0.16–0.18 and 1.0 otherwise. Bundled examples use 0.19.

### 9.5 Bundled Examples

Example schematics live under `examples/` as `.hv` files, grouped into
**category sub-folders** (e.g. `examples/Battery Models/…`, `examples/Power
Electronics/…`). They are bundled into the app recursively, preserving that
structure (the PyInstaller spec adds `examples/**/*.hv` with each file's parent
as its destination; the co-located `.pdf`/`.eps` exports are regenerable and not
bundled or tracked). **File → Open Example ▸** mirrors the folders: each
sub-directory becomes a **category submenu** of its `.hv` files, and any `.hv`
placed directly in `examples/` is listed (uncategorised) at the top level
(resolved via `resource_path("examples")`, so it works from a source checkout and
when frozen). Selecting an example loads it as a *template*: it is opened and the
view is fit to it (§5), but `_current_path` is left unset so **Save** prompts for
a new location rather than overwriting the read-only bundled file. If no examples
are present the submenu shows a disabled placeholder.

Because the examples ship inside the app, they must always load under the
**current** file-format version (§9.4): a version bump that leaves them on an old
version would ship examples the app's own loader rejects. Whenever
`_FORMAT_VERSION` changes, every example under `examples/` must be re-saved to the
new version (load + `io.save`, which normalises the version). `tests/test_examples.py`
enforces this — it loads every bundled example and asserts each declares
`_FORMAT_VERSION` and generates without error.

---

## 10. UI Layout

### 10.1 Main Window

```
┌─────────────────────────────────────────────────────────────┐
│  Menu Bar: File | Edit | View | Tools | Help                │
├─────────────────────────────────────────────────────────────┤
│  Toolbar: New | Open | Open Recent | Save | Undo | Redo | …  │
├────┬─────────┬───────────────────────────┬──────────────────┤
│Tool│ Palette │                           │  Properties      │
│ ↖  │         │        Canvas             │  Panel           │
│ ⌁  │Resistors│   (QGraphicsView)         │                  │
│ ✋  │Diodes   │                           │  (context-       │
│    │Transist…│                           │   sensitive)     │
│    │Sources  ├──────────────┬────────────┴──────────────────┤
│    │ (full   │ Source Panel │  LaTeX Preview (draggable)     │
│    │ height) │ (CircuiTikZ) │                                │
├────┴─────────┴──────────────┴────────────────────────────────┤
│  Status bar: cursor coords | zoom level | compile status    │
└─────────────────────────────────────────────────────────────┘
```

**Open Recent** on the toolbar and in the **File** menu lists up to ten
distinct schematic paths, newest first. Successful opens and saves move the
file to the top. The list persists across sessions in QSettings under
`files/recent`. Opening an example as a template leaves the list untouched.
Selecting a file uses the standard unsaved-changes prompt and load-error dialog.

The **View** menu toggles the component palette, Properties and Document tabs,
CircuiTikZ source, and LaTeX preview individually. The palette and both bottom
panels also have a hide button. Hiding both bottom panels frees the entire strip.
**F11** hides all four panels and the wiring quick-bar, then restores the previous
visibility settings on the next press. **Ctrl+F** reveals the palette for search.
**Ctrl+Alt+C** works even when the source panel is hidden.

The **palette spans the full window height** on the left; the canvas + properties
and, beneath them, the source/preview strip occupy the region to its right (so the
source and preview no longer run underneath the palette). A slim **wiring quick-bar**
(`palette.WiringQuickBar`) is docked to the **right edge of the canvas** — a vertical
strip of icon tiles for the most common wiring gestures, a single click from the
canvas. Top to bottom: the two **wire routing-mode** tiles — **Manhattan** (a
stepped-line glyph, 90°) and **La Plata** (a 45° step glyph) — a **mutually-exclusive**
pair (a `QButtonGroup`) whose **checked** tile marks the active routing style (§6.4);
clicking either sets the scene's style (`set_wire_routing`) and enters Wire mode (like
the left tool ribbon / `W`). Then the **current** and **voltage**
annotations — `short` and `open`, drawn with italic *i* / *v* letter glyphs (the same
i/v mnemonics as their placement keys) and starting placement on click — then, below a
divider, the **Terminals** connection markers (filled/open dots `circ`/`ocirc`, diamond
and square poles), which also start placement on click. The routing-mode + i/v tools are
always present; the markers are sourced by category (`WIRING_CATEGORY = "Terminals"`),
so that group tracks the library and is empty where there are none. The wire glyphs and
the i/v letters are hand-drawn pixmaps (`_wire_quick_pixmap`, `_laplata_quick_pixmap`,
`_letter_pixmap`), not component thumbnails, so the bar reads as tools rather than
symbols. The bar owns the routing selection and pushes it to each scene it is bound to
(`set_scene`), so the active mode survives a document switch. These markers *are*
the connection point, so the canvas suppresses their red pin indicator
(`items._NO_PIN_MARKER_CATEGORIES`); the pin still exists for wiring/snapping.

**Visual language.** A single flat theme unifies the chrome with the component
palette, defined as colour tokens + stylesheet fragments in `app/ui/theme.py`
(import the tokens; don't hard-code colours). The deliberately-flat chrome —
toolbars (hairline divider, `theme.ICON`-tinted icons, soft-blue `theme.ACCENT`
active-tool fill), palette tiles, the palette search box, side panels, and their
scrollbars — is themed by scoped stylesheet/tokens; native **form controls**
(line edits, spin boxes, combos, checkboxes, dialogs, tooltips) keep the
platform-native look and follow the colour scheme directly.

**Theme — light / dark.** Both the chrome (`app/ui/theme.py`) and the canvas
(`app/canvas/style.py` — `COLOR_*`) carry a switchable two-palette design; canvas
items read the colours module-qualified and re-read them each repaint, so a swap
takes effect on the next `update()`. A **System / Light / Dark** radio group on
the toolbar selects the mode; **System** tracks the OS appearance live, **Light**/
**Dark** pin it (driving `QGuiApplication.styleHints().setColorScheme`). The choice
**persists across launch** (`Preferences.dark_override`, resolved before the UI is
built). On platforms that ignore `setColorScheme` (Qt's `offscreen`, bare Linux
sessions), an explicit application palette built from the theme tokens is installed
as a fallback so the chrome still themes; on swap, `_apply_theme` re-tints toolbar
icons, re-inks the stylesheet-pinned inspector/palette labels (which don't follow
the palette), and repaints the canvas. The **on-screen LaTeX preview follows the
theme** (dark mode recompiles with a dark `\pagecolor` via `build_tex(dark=True)`);
**all exports stay light** — the PDF/EPS/SVG/PNG path and `build_snippet` never
pass `dark`, so the distributed figure is always white-paper/black-ink.

**Welcome screen.** The canvas slot is a `QStackedWidget`: page 0 is a painted
`_WelcomeScreen`, page 1 is the live `SchematicView`. Before any document is
active the welcome screen shows **only** the Heaviside unit step function H(t)
as a centred diagram. The screen is replaced (one-way) by the live view as soon
as a document is created/opened or component placement begins.

**Help dialog.** The full shortcut and gesture reference lives in
`_HelpDialog`, opened from **Help ▸ Keyboard Shortcuts & Gestures** (shortcut
`F1`, `QKeySequence.HelpContents`) **or the right-aligned help (`?`) button on
the toolbar** (both trigger the shared `self._act_help` action). It is a
scrollable (`QScrollArea`) dialog with two titled sections — **Keyboard
Shortcuts** and **Mouse & Gestures** — each rendered as a `_RefTable` (a
read-only two-column `QTableWidget`: keys/gesture | description). The
**description column wraps** onto multiple lines and the table auto-sizes its
height to its content (its own scrollbars are off; `_RefTable.resizeEvent`
re-wraps and re-measures, pinning a fixed height so the outer scroll area
scrolls everything). Rows are grouped under full-width bold header bands, built
from the module-level `_HELP_SHORTCUT_GROUPS` / `_HELP_GESTURE_GROUPS` tables.
The shortcut groups are File, Edit, View, Tools & canvas, and a
*Tab — cycle the item under the cursor* group documenting each implemented
hover-cycle target (label position, endpoint marker, wire line style) plus
`Shift+Tab` reverse. The gesture groups are Selecting, Moving & resizing,
Wiring, Editing text, and Navigating. The descriptions are full sentences and
must stay in sync with the actual shortcuts (§10.6) and gestures (§6.4). The
**Help menu** also contains *Report a Bug…* and *About Heaviside* (`_AboutDialog`).

**Report a bug.** **Help ▸ Report a Bug…** and a **bug (🐞) toolbar button** next
to the help (`?`) button (both the shared `self._act_report_bug` action) open the
project's GitHub issues page (`_ISSUES_URL` =
`https://github.com/whileman133/Heaviside/issues`) in the user's default browser
via `QDesktopServices.openUrl`, so users can file a report without leaving the app.

**Save flow, modified state, and unsaved changes.** The window's modified state
**derives from the undo stack's save point** (§6.6): `_is_modified()` is
`undo_stack.is_modified()` (OR'd with a small manual-dirty flag for non-command
mutations), and `_mark_saved()` calls `mark_save_point()` after every successful
save/open/new — so **undoing back to the saved state clears the dirty marker**,
rather than any edit pinning it until the next save. The **Undo/Redo actions'
enabled state tracks the stack** (`can_undo()`/`can_redo()`, re-synced after
every command, undo, or redo), so the menu items grey out when there is nothing
to do. Any action that would discard a modified document (New, Open, Open
Example, OS "open with", window close) goes through `_confirm_discard()`, which
shows the standard **Save / Don't Save / Cancel** triad with **Save as the
default button**: *Save* runs the normal save (prompting for a path if needed —
a cancelled or failed save is treated as Cancel, so work is never silently
dropped), *Don't Save* discards, *Cancel* aborts the triggering action. Before
the prompt — and before every Save / Save As / export — the window calls
`_flush_inspector_edits()` so a pending debounced inspector edit lands in the
document first (§10.3). A `SchematicSaveError` from `save()` (an invalid
document, §9.1) is reported in an error dialog and the existing file is left
untouched. After a successful **Open**, the window warns if any label/text
field contains potentially dangerous LaTeX (`_warn_dangerous_latex`, §9.3).

**Crash guard.** `main.py` installs `sys.excepthook` and `threading.excepthook`
handlers (`_install_excepthooks`): an uncaught exception is **logged** —
appended with a timestamp to `heaviside-errors.log` in the user **app-data
directory** (`QStandardPaths.AppDataLocation`, falling back to the temp dir) —
echoed to stderr, and (on the GUI thread, once a `QApplication` exists)
reported in a dialog that names the log file. The handler deliberately does
**not** exit: the user keeps the session and can save their work. Every step of
the handler is individually guarded so it can never raise itself.

### 10.2 Component Palette

The left panel opens at 340px. Drag the splitter to resize or collapse it. The tile grid reflows with the available width. A search box at the top
(focus with `Ctrl+F`), then a **scrolling region** holding the Categories /
active-category / search-results sections, and a **pinned bottom region**
holding "in use in document". The two regions **scroll independently** (each has
its own `QScrollArea`), so the placed kinds stay reachable at the bottom no
matter how far the categories are scrolled. The sections are
`_CollapsibleSection`s:

- **In use in document** — icon tiles for the distinct kinds already placed,
  ordered by category. Lives in the **pinned bottom panel** (a hairline divider
  above it; height capped at `_IN_USE_MAX_H` ≈ three tile rows, scrolling within
  itself past that). Rebuilt on `schematic_changed`; the whole bottom panel is
  hidden when the document is empty (or while a search is active).
- **CircuiTikZ** / **TikZ** — the category cards, split into **two** collapsible
  sections: **CircuiTikZ** (header "CIRCUITIKZ") holds every CircuiTikZ component
  category, **TikZ** holds our own vanilla-TikZ drawing-primitive categories (the
  **Drawing** group — rectangle, circle, text — `_VANILLA_CATEGORIES`; future custom
  drawing categories are added there). Both sections share one selection model: a
  card in either makes its category the single **active** one. The TikZ section is
  hidden when it has no categories. Each is a **3-column grid** of cards, filled
  left-to-right by `_build_category_grid`. Each card shows the
  **actual symbol of a representative component** for that category (`_category_rep` → rendered by
  `_category_pixmap`, so the icons always match the components rather than using a
  decorative stand-in) and the category name. Clicking a card makes
  it the **active** category (highlighted). The card order follows the **manual's
  own section sequence** (`list(_CATEGORY_DOC)`, authored in manual order — the
  registry/`definitions.json` order is not the manual order), with the bespoke
  **Drawing** category (no manual section) falling after; the
  default-open category is the first **CircuiTikZ** one. The palette shows the
  registry `category` **as-is** — it does not split the Logic or Sources categories
  (there is no engineer-facing remap and no separate Gates/Supplies groups).
- **&lt;active category&gt;** — the components in the active category. Its header
  shows the category's **full manual section name** (e.g. "RESISTIVE BIPOLES" for
  the **Resistors** card — the cards keep the short tag to fit the grid, the open
  category has room for the long name), falling back to the short name where there
  is no manual section. Section titles are **word-wrapping labels**
  (`_CollapsibleSection` uses an arrow toggle beside a wrapping `_ClickableLabel`,
  the arrow and link top-aligned), so a long name wraps to multiple lines within
  the palette pane instead of clipping; clicking the title still collapses the
  section. When the category maps to a CircuiTikZ manual section, a
  small **documentation-link** button (an "external link" glyph,
  `palette._doc_link_icon`) appears next to the section title; clicking it opens
  that section of the online manual
  (`palette._MANUAL_BASE_URL` — the "The components: list" page — plus the
  section's `#sec:…` fragment anchor) in the browser via `QDesktopServices`. The
  button's tooltip is the **full manual section name** (e.g. "Resistive bipoles"
  for the short **Resistors** card). The mapping (`palette._CATEGORY_DOC`, keyed by
  category) covers the library's manual sections; the bespoke **Drawing** category (no manual
  section) shows no link. The `#sec:…` anchors are the manual's own LaTeX labels
  (stable across builds), kept in one place for easy refresh.

Components are **icon-only tiles**: a thumbnail rendered from the component's own
`ComponentItem` (`_THUMB_SIZE`=48 in a `_TILE_SIZE`=64 tile, `_ITEM_COLS`=4 columns —
enlarged for readability, cached), with the `display_name` + kind shown as a hover
**tooltip** rather than inline. Clicking a tile calls `scene.start_placement(kind)`
(enters **Place** mode). The scroll area uses the shared **`theme.scrollbar_qss`**
(a clean rounded handle, no arrow buttons) — needed because once a stylesheet is
active on a scroll widget Qt stops drawing its scrollbars natively. The same
style is applied to the source panel (§10.4) and to the **properties inspector**
scroll area — the inspector's body is made transparent (so it shows the tab pane,
not an opaque white box, §10.3), and a scoped stylesheet on a scroll widget
de-natives its scrollbars, so it uses the same clean themed scrollbar. (Its
**form controls** stay native and follow the colour scheme.) It also reserves a
right margin so the scrollbar doesn't cover the fields.

**Component placement shortcuts.** Besides clicking a card then a tile, a single
key can start placing a component directly. The dispatch lives in one method,
`SchematicView.handle_placement_key` (§6, [view.py](app/canvas/view.py)), called
both from the view's own `keyPressEvent` (canvas focused) **and** from
`MainWindow.keyPressEvent` for any key that bubbles up unconsumed from another
widget — so the shortcuts are **window-wide**, not canvas-focus-scoped. They are
plain keys (no modifier); the handler **skips a focused text input (`QLineEdit` /
`QPlainTextEdit` / `QAbstractSpinBox`) and the in-place label editor**, so typing
into the search box, an options field, or a label is never hijacked. A mapped key
acts in **Select** mode (place) and in **Place** mode — where it **swaps the
active ghost** to the new kind — but stays inert while routing a wire or panning,
so it never interrupts those. A hit calls `scene.start_placement(kind)` exactly
like a tile click (annotations spawn their two-click span gesture; a same-kind
press just restarts the ghost). The map is
**configurable** in Preferences ▸ Shortcuts
(§10.8); the built-in defaults are `DEFAULT_COMPONENT_SHORTCUTS`
(`r`→resistor, `c`→capacitor, `l`→inductor, `d`→diode, `g`→ground,
`t`→npn transistor, `v`→voltage annotation `open`, `i`→current annotation
`short`). `s`/`w`/`p` are **reserved** for the Select/Wire/Pan tools and cannot be
bound. **Rotate is `Ctrl+R`** (⌘R on macOS) — a window-level `QShortcut`
(`MainWindow._rotate_shortcut` → `scene.rotate_selected_cw`, which rotates the
selection or the placement ghost), deliberately a *modified* key so the plain
letters stay free for placement (including swapping the ghost with `r`). The only
other palette key is `Ctrl+F` (focus the search box, a window-level `QShortcut`).

A non-empty **search** replaces the categories/active/in-use sections with a flat
**Search results** grid of every component whose `kind` or `display_name` matches
(across all categories); clearing the box restores the normal view.

### 10.3 Properties Panel

- Right panel, resizable from a minimum width of 250px, hosting **two tabs** (a **native** `QTabWidget`, no custom stylesheet): **Properties** (the per-object inspector described here) and **Document** (per-document settings, §10.9). With nothing selected the inspector surfaces the **Document** tab; selecting any object switches to **Properties** (`_on_selection_changed` sets the current tab). The tab bar, form controls, and scrollbar are **native** and follow the light/dark colour scheme (§10) — they are deliberately not restyled.
- **Properties tab:** header showing the `ComponentDef.display_name` and `kind`, followed by a vertical scroll area of **capability sections**. The scroll viewport/content are made **transparent** via object-name-scoped stylesheet rules (`#inspViewport`/`#inspContent`, so the transparency doesn't cascade onto the native form controls) so the body shows the tab pane like the Document tab, rather than the `QScrollArea`'s opaque `Base` fill (which on the native style read as a distinct white/inset box). A scoped stylesheet de-natives a scroll widget's scrollbars, so the inspector's scrollbar is themed with the shared `theme.scrollbar_qss()` (a clean rounded handle, like the source panel) and re-applied on a light/dark swap (`_apply_scroll_style`).
- Empty when nothing is selected.
- Selecting a single **wire** shows the wire inspector instead of the component sections (header "Wire").
- **Multi-select bulk edit.** When **several components** are selected (no wires), the panel binds editor sections that load values from the first component; **editing any field applies it to every selected component as one undo step**. The bind is via `InspectorSection.bind_multi`, and each write goes through `InspectorSection._apply`, which wraps the per-component commands in `scene.batch()` (one `MacroCommand`, §6). Two cases:
  - **Same kind** — every section that applies to the kind is shown (header `N × <name>`), so the full per-kind editor is available across the selection.
  - **Mixed kinds** (e.g. a resistor + a capacitor) — only the *shared*, kind-independent capability sections are shown (header `N items selected (M types — shared properties)`), and only those that apply to **every** selected component. A section is eligible iff its `multi_kind_safe` class flag is set: `FontSection`, `FillBorderSection`, `StrokeWidthSection`, `TransformSection`, `LayerSection`. Kind-specific sections (`OptionsSection`, `NodeTextSection`, `NodePlacementSection`, `NodeSizeSection`, `PathLengthSection`, `TextContentSection`, `BipoleLabelSection`, `VariantSection`, `ParamSection`) stay `multi_kind_safe = False` because their value (a free-text options/node-text/label string, or a kind-structural variant/param) has a different meaning per kind, so they bind only when the whole selection shares one kind.

  A mixed selection that shares **no** eligible section (e.g. a path symbol whose stroke/rotation apply, plus a `rect` for which neither does), or any selection that includes wires, falls back to a count-only view (`show_multi_select`).

**Architecture — capability sections.** The panel is composed of `InspectorSection` widgets rather than one monolithic panel per component type. Each section edits one capability and declares which components it `applies_to` (by `isinstance` against the model hierarchy and the `FontedComponent` / `StyledComponent` mixins). On selection the panel walks an ordered section list, `bind`-ing (showing) the sections that apply and `unbind`-ing (hiding) the rest; the first visible section's leading separator is suppressed. Adding a component type that combines existing capabilities needs no new panel — the sections compose. Section → applicability:

| Section | Applies to | Controls |
|---------|-----------|----------|
| `OptionsSection` | plain circuit (not `DrawingComponent`) | options field + slot hint, or separate path slots and remaining options; for a node-style kind the title/hint read **Node options** (it is the `node[…]` bracket only — the `{…}` text is in `NodeTextSection`) |
| `NodeTextSection` | node-style kinds (`is_node_style` — single- and multi-terminal nodes) | **Node text** field (`node_text`, the `{…}` slot); `EditNodeTextCommand`. Also editable in place by double-clicking the node-text label on the canvas (§6.5) |
| `NodePlacementSection` | single-terminal node kinds (`is_single_terminal_node`) | **Placement** dropdown (Center/Left/Right/Above/Below → `node_side`); `EditNodeSideCommand`. Emits the TikZ placement key in the `node[…]` bracket so the symbol (e.g. an inversion bubble) sits tangent on the chosen side |
| `NodeSizeSection` | manual gates with CircuiTikZ body keys (`library.gate_size_keys`) | **Size**: numeric **Height**/**Width** fields (the `\ctikzset` key values = default × resize factor). Writes the `(wf, hf)` factors back via `ResizeNodeCommand` (`scene.set_node_resize_factors`) — the same factors a corner drag sets |
| `TextContentSection` | `text_node`, `rect`, `circle` | text-content field (stored in `options`) |
| `BipoleLabelSection` | `bipole` | `t=` label field + other-options field + hint |
| `VariantSection` | any kind that declares variants in `definitions.json` | one checkbox per declared boolean variant (e.g. diode **Filled**, MOSFET **Body diode**, a transformer's four **polarity-dot** `dot` variants); auto-generated (uses the variant's `label` if present), `SetVariantCommand` |
| `ParamSection` | any parametric kind (`library.is_parametric`) | one spinbox per declared parameter — a logic gate's **Inputs** (`param`), a mux/demux's **Inputs**/**Outputs** + **Selects** (`params`); auto-generated, `SetParamCommand` per name |
| `FontSection` | `FontedComponent` (text_node, rect, circle, bipole) | size / bold / italic / family |
| `FillBorderSection` | Drawing blocks and circuit symbols with a supported appearance field | **Appearance** shows line style, line colour and fill according to `shapes.style_capabilities` (§7.8). Colour controls include presets and a **Custom…** picker. For a multi-selection, each field is visible if any selected component supports it. Editing a field updates its supported targets as one undo step. |
| `WireConnectionsSection` | `rect`, `circle` | **Wiring ▸ Wires connect to edges** checkbox (`wire_connections`, off for new shapes); `SetWireConnectionsCommand` |
| `StrokeWidthSection` | every drawable kind except `text_node` (symbols **and** blocks) | the unified stroke/outline width (`line_width`, pt); `SetComponentLineWidthCommand` |
| `NodeSizeSection` | scalable kinds (`library.is_scalable` — logic gates **and** the digital blocks: flip-flops, mux/demux, ALU, adder) | **Size** Height/Width factors (for gates with CircuiTikZ body keys) or the uniform size factor; resizes the symbol about its origin, pins follow; `ResizeNodeCommand` / `SetComponentScaleCommand` (§5.4, §6.4) |
| `TransformSection` | all but `rect`/`circle` (their rotation is a codegen no-op) | rotation buttons; **Mirror (horizontal)** and **Mirror (vertical)** checkboxes (circuit + bipole only), showing the user's rotation/mirror with a vertical mirror's 180° folded out (§6.5) |
| `LayerSection` | `DrawingComponent` (text_node, rect, circle, bipole) | move front/back buttons + z-order spinbox |

Path labels and annotations follow diagonal leads by default on the canvas.
The explicit alignment option controls the orientation. Vertical `\shortstack`
labels use a baseline adjustment when generating LaTeX for the mid anchors.
Inline amplifier text uses the measured text width for its horizontal offset.
The generic `twoport` has a dedicated `t=` text field. Numeric annotations on
voltage and current sources expand to volts and amperes with optional SI prefixes.
Typing `$` or `{` in a label editor inserts a pair with the cursor between
the delimiters. The matching closing key advances past the closing delimiter.

`WireStyleSection` is a section for **wires** (not Components, so it is outside the component `applies_to` loop). When a single wire is selected, `PropertiesPanel.show_wire(wire_id)` unbinds the component sections and binds it via `bind_wire`. **Multi-wire bulk edit:** when **several wires** are selected (no components), `show_wires(wire_ids)` binds them via `bind_wires` (header `N wires selected`), loading the controls from the first wire; **editing any field applies it to every selected wire as one undo step** — each write goes through `WireStyleSection._apply_wires`, which wraps the per-wire scene setters in `scene.batch()` (one `MacroCommand`, §6). The panel header already reads **Wire**, so the section has no title of its own; its controls are grouped under bold sub-headers for clarity:

- **Line** — **Style** (solid/dashed/dotted/dash-dot) and **Width (pt)**.
- **Endpoint arrows** — **Start** / **End** marker combos (None/Arrow/Stealth/Open arrow/Bar).
- **Endpoint labels (text / $math$)** — **Start** and **End** rows, each a label text field with its **position** combo (Off end / Above-left / Below-right) **side-by-side on one row** (the text field gets the larger stretch); then a **Middle** text field.
- **Connection dots** — **No junction dots** and **No termination dots** checkboxes.
- **Layer** — **Move to front** / **Move to back** buttons (the shared `bring_to_front` / `send_to_back` scene methods, §5.4 — they span the combined wire + drawing-component z-stack), a **Z-order** spinbox (layers the wire and sets its hop priority, §4.3/§6.4), and a tri-state **Line hops** checkbox (`_HopModeCheckBox`) that cycles `hop_mode` on click: dash = default (follow the global preference and z-order), unchecked = never, checked = always (§6.4).

These write through `set_wire_line_style` / `set_wire_line_width` / `set_wire_start_marker` / `set_wire_end_marker` / `set_wire_start_label` / `set_wire_end_label` / `set_wire_start_label_placement` / `set_wire_end_label_placement` / `set_wire_mid_label` / `set_wire_no_junction_dots` / `set_wire_no_termination_dots` / `set_wire_z_order` / `set_wire_hop_mode` (the line-style combo/width spinbox debounce 300 ms; the checkboxes, marker combos, and placement combos commit immediately; the label fields commit on `editingFinished` — Enter or focus-out — *not* per keystroke, so a re-bind can't jerk the cursor mid-edit, and `bind_wires` additionally skips a label field that currently has focus). *Off end* placement sits the label beyond the endpoint; the side options tuck it beside the wire at the endpoint (above/below a horizontal wire, left/right of a vertical one). The endpoint markers are independent of the automatic junction/termination dots and exist mainly to draw block diagrams (the arrowhead, also Tab-cyclable on the canvas); the endpoint labels caption signal lines; the **Middle** field adds an over-the-wire mid-label (§4.3) that is then dragged/edited on the canvas (or edited by double-clicking the wire). Selection routing (`MainWindow`) queries both `selected_component_ids()` and `selected_wire_ids()` to choose single component / single wire / multi-component bulk edit / **multi-wire bulk edit** (`show_wires`) / count-only multi-select / empty.

All section edits funnel through `SchematicScene` methods that push undoable commands. Text/options fields and the fill/border controls debounce commits 300 ms; checkboxes, rotation, mirror, and z-order commit immediately.

**Pending debounced edits are flushed, never dropped.** Every section exposes
`flush_pending_edits()`, which commits a debounced edit whose timer is still
running; it is called when a section **unbinds/rebinds** (selection change),
and the panel-level `PropertiesPanel.flush_pending_edits()` is called by the
main window (`_flush_inspector_edits`) before **Save, Save As, every export,
and the unsaved-changes prompt** — so text typed just inside the debounce
window still lands in the saved file. Conversely, a **programmatic reload**
(re-binding after an external change) skips any field that currently has
focus, so a refresh can never clobber in-progress typing, and combo loads
preserve a hand-authored fill/line-style value that does not match a preset
instead of snapping it to the nearest entry. Each multi-edit write computes
its per-object commands against the **live** document state inside
`scene.batch()` (commands apply at push time, §6.6), and a composite that
fails part-way is unwound by `MacroCommand` rather than half-applied.

The bottom strip (height 260px) holds the source panel and preview panel side by
side in a horizontal `QSplitter`. Because the generated CircuiTikZ lines are
short, the preview gets the larger initial share of the width (initial sizes
≈ 440 / 840); the user can drag the handle to rebalance, and neither pane is
collapsible.

Both bottom-strip panels share a consistent **card** look: a rounded, bordered
frame (`theme.panel_frame_qss`) with a **header strip** — a padded title and a
hairline bottom divider (`theme.panel_header_qss` / `panel_title_qss`, header
object name `panelHeader`). The two headers use the **same fixed height**
(`_PreviewPanel._HEADER_H` = 30px) so their title bars line up. Both follow the
light/dark theme via `apply_theme`.

### 10.4 Source Panel

- Left pane of the bottom strip; card frame with a "CircuiTikZ Source" header.
- Read-only, frameless `QPlainTextEdit` showing the current generated CircuiTikZ
  source (the card supplies the border), in the platform's fixed-width font
  (`QFontDatabase.systemFont(FixedFont)` — requesting a literal "Monospace"
  family made Qt scan every installed font on platforms without one).
- Updates live (debounced 300ms) as the schematic changes.
- **Copy to clipboard** in the header copies the full source as plain text.
  `Ctrl+Alt+C` copies the selection when present and the full source otherwise.
  Full copies apply any pending refresh first. Both use the source panel's
  Y-down coordinates.
- **Reflects what is compiled and exported.** The panel calls `generate()` with
  the same display flags as the preview/export paths — `mark_unconnected_pins`
  *and* `mark_line_hops` (§7.6) — so a line-hop bump or an unconnected-pin circle
  shown in the figure also appears in the source. The **only** intended
  difference is the Y convention: the panel uses the canvas Y-down for
  readability while the compile path emits Y-up (`y_flip=True`); the emitted
  primitives are otherwise identical. A preference change refreshes the panel
  (`refresh()`), so toggling line-hops updates the displayed source immediately.
- Syntax is not highlighted in v1.

### 10.5 Preview Panel

- Right pane of the bottom strip; card frame matching the source panel, resizable
  via the splitter (minimum width ~240px), and re-renders to fit on resize.
- Header: a "LaTeX Preview" title with a single **Copy PNG** flat **icon-only**
  `QToolButton` (`fa5s.image`, `theme.icon_button_qss`) inline on the right (§8.6).
- The image area uses the figure's page colour (`style.COLOR_BACKGROUND`) so the
  rendered schematic blends in. Compilation failures replace the image with
  a read-only log that scrolls vertically and horizontally. The view starts
  at the first TeX diagnostic beginning with `!` when one is available.
  Select text and use the standard Copy shortcut for an excerpt. **Copy log**
  copies the entire message, including lines outside the visible area.
- Manual export and custom component rendering use the same log viewer for
  compiler diagnostics. Export opens a resizable dialog. The custom component
  editor displays the log below its previews and hides it on the next edit.
- The panel is always visible; content appears after first compile.

### 10.6 Keyboard Shortcuts

| Action | Shortcut |
|--------|----------|
| New schematic | `Ctrl+N` |
| Open | `Ctrl+O` |
| Save | `Ctrl+S` |
| Save As | `Ctrl+Shift+S` |
| Export to TeX | `Ctrl+E` |
| Undo | `Ctrl+Z` |
| Redo | `Ctrl+Shift+Z` |
| Copy | `Ctrl+C` |
| Hide all menus and previews or restore the previous layout | `F11` |
| Copy selected CircuiTikZ text or the full source | `Ctrl+Alt+C` |
| Paste | `Ctrl+V` |
| Delete | `Delete` / `Backspace` |
| Select All | `Ctrl+A` |
| Preferences | `Ctrl+,` |
| Select mode | `S` |
| Wire mode | `W` |
| Pan mode (persistent) | `P` |
| Rotate selection / placement ghost 45° CW — 90° when a wire is selected (§10.2) | `Ctrl+R` (⌘R on macOS) |
| Place a component by its key — or swap the active ghost (configurable, §10.2) | `r`/`c`/`l`/`d`/`g`/`t`/`v`/`i`, … |
| Focus palette search | `Ctrl+F` |
| Cycle, while hovering: endpoint-label position (over a label) / endpoint marker (over any endpoint) / line style (over the body) | `Tab` / `Shift+Tab` |
| Cancel / Select mode | `Escape` |
| Pan (transient) | `Space` + drag |
| Compile preview | `Ctrl+Return` |
| Fit to schematic | `Ctrl+0` |
| Zoom in / out | `Ctrl++` / `Ctrl+-` |
| Keyboard Shortcuts & Gestures (Help dialog) | `F1` |

### 10.7 Tool Ribbon

A narrow vertical ribbon toolbar is docked on the **left edge** of the window (Qt `LeftToolBarArea`), between the window edge and the component palette. It contains three exclusive checkable buttons:

| Button | Symbol | Mode | Shortcut |
|--------|--------|------|----------|
| Select | ↖ | Select | `S` / `Escape` |
| Wire | ⌁ | Wire | `W` |
| Pan | ✋ | Pan | `P` |

- The buttons form an exclusive group — exactly one is checked at all times (Place mode leaves the last-active tool highlighted).
- Clicking a button invokes the corresponding `enter_*_mode()` on the scene.
- The scene's `mode_changed` signal keeps the buttons in sync when mode changes originate from the keyboard.
- The ribbon is non-movable (cannot be dragged to another dock area).

### 10.8 Preferences

**Edit → Preferences…** (`Ctrl+,`) opens a modal `PreferencesDialog`
(`app/ui/preferences.py`). **On macOS** the action carries
`QAction.PreferencesRole` so Qt relocates it to the standard application menu
(Heaviside ▸ Preferences). **Off macOS** the action carries `QAction.NoRole`
(so a desktop with a global/unified menu bar that honours menu roles cannot pull
it out of the in-window menu into a non-existent application menu, leaving it
unreachable) and is added to **both the Edit and File menus** — the File
duplicate matching where Windows/Linux users commonly look. Both branches are
guarded by tests in `tests/test_mainwindow.py`. Settings are persisted via
`QSettings` (keyed by the organization/application names set in `main.py`) and
accessed through the typed `Preferences` wrapper rather than raw string keys.
The dialog reads current values on open and writes them back only on **OK**;
**Cancel** discards changes. Accepting the dialog refreshes the source panel and
recompiles the preview so a display change (e.g. marking unconnected pins) is
reflected immediately. Settings are organised into tabs — **Export**
(default open and save directories, auto-export-on-save formats, and PNG resolution), **Appearance** (Display and
Rendering options), **Shortcuts** (the component placement keymap, §10.2),
**Tools** (external-tool paths), and **Updates** (the
startup update check, §11.2) — so the dialog stays compact as options grow.

The **Shortcuts** tab edits the key → component placement map (§10.2) as a
two-column table (Key, Component) with **Add** / **Remove selected** / **Restore
defaults**. On **OK** the table is validated *before* anything is persisted: a
non-letter key, a reserved tool key (`s`/`w`/`p`), or a duplicate key shows a
warning and keeps the dialog open. The map is stored as JSON under
`keybindings/component_shortcuts` and **sanitised on every read/write**
(`_sanitize_shortcuts` — drops non-letter/reserved keys and unknown kinds), so a
corrupt or hand-edited value can never bind a reserved key or a missing
component; an unset value yields `DEFAULT_COMPONENT_SHORTCUTS`. `MainWindow`
pushes the map to the view via `SchematicView.set_placement_shortcuts` at startup
and again whenever the dialog is accepted, so a rebind takes effect without a
restart.

Current settings:

| Setting | Key | Default | Effect |
|---------|-----|---------|--------|
| Default opened directory | `export/default_open_directory` | empty | Starts Open Schematic in the chosen folder. An empty or missing folder uses the normal Qt dialog location. |
| Default save directory | `export/default_save_directory` | empty | Opens new saves, Save As, and manual exports in the chosen folder. Clearing the preference restores the usual file dialogs. Saving an already named schematic writes to its existing path. Automatic exports always go beside the schematic, never here: an `\includegraphics` of the sibling file must keep updating, and two same-named schematics in different folders must not overwrite each other's exports. |
| Auto-export TeX on save | `export/auto_tex_on_save` | **on** | After a successful save of `<name>.hv`, also write the includable `<name>.tex` snippet (§8.5) beside the schematic. On by default: the `.tex` fragment is the primary output for the LaTeX/Overleaf/LyX audience (`\input` it into a paper), and unlike SVG/EPS it is pure Python — it needs no `pdflatex` or converter, so it always succeeds. With PDF + PNG it forms the default sibling set; EPS/SVG stay opt-in. |
| Auto-export PDF on save | `export/auto_pdf_on_save` | **on** | After a successful save of `<name>.hv`, also write `<name>.pdf` beside the schematic. On by default: PDF is the figure format LyX/Overleaf/pdflatex include natively, and it needs nothing beyond the pdflatex compile the preview already requires. |
| Auto-export EPS on save | `export/auto_eps_on_save` | off | After a successful save, also write `<name>.eps` beside the schematic. |
| Auto-export SVG on save | `export/auto_svg_on_save` | **off** | After a successful save, also write `<name>.svg` beside the schematic. Off by default: SVG serves non-LaTeX destinations and is the only format needing a PDF→vector converter (pdftocairo or Inkscape, §8.6) — defaulting it on made converter-less saves fail the export with a status-bar notice on every save. A missing tool still fails this export non-fatally (status bar), never the save. |
| Auto-export PNG on save | `export/auto_png_on_save` | **on** | After a successful save, also write `<name>.png` (rendered at the PNG-resolution preference) beside the schematic. |
| PNG resolution | `export/png_dpi` | **300** | Dots-per-inch for **Copy as Image** and **PNG export / auto-export** (300 dpi is publication grade). A spin box (72–1200) in the Auto-export group. The accessor **clamps the stored value to 72–1200 on read**, so a corrupt or hand-edited settings file cannot drive a pathological render size. |
| Automatically label and number resistors, capacitors, inductors, transistors and diodes | `appearance/auto_number_passives` | on | Assign references on placement and paste (§6.2). |
| Force built-in (ziamath) renderer | `render/force_ziamath` | off | Typeset on-canvas equation labels with the bundled pure-Python ziamath engine even when system LaTeX is present (§8.4). A debug aid; ziamath is used automatically anyway when LaTeX is absent. Toggling re-typesets existing labels (`retypeset_labels`). |
| Tool paths | `tools/pdflatex`, `tools/latex`, `tools/dvisvgm`, `tools/pdftocairo`, `tools/inkscape` | empty (auto-detect) | Explicit path to each external tool (§8.7). Blank = discover on `PATH`. A **Tools** group in the dialog provides a field + **Browse…** per tool with live status (found-on-PATH / will-use-this-path / not-found). Applied via `tools.set_tool_paths()` on accept, then the dependency check, label re-typeset, and recompile re-run. |
| Component placement shortcuts | `keybindings/component_shortcuts` | `DEFAULT_COMPONENT_SHORTCUTS` (`r`/`c`/`l`/`d`/`g`/`t`/`v`/`i`) | The key → component-kind placement map (§10.2), edited in the **Shortcuts** tab and stored as JSON. Sanitised on read/write (reserved `s`/`w`/`p`, non-letter keys, and unknown kinds dropped). Applied to the canvas via `SchematicView.set_placement_shortcuts` at startup and on accept. |

When any is enabled, `_do_save()` calls `_auto_export()`. The `.tex` snippet is
generated directly (`generate()` → `build_snippet()`, pure Python — **no LaTeX
install required**); the image formats share a **single** compile (reusing the
§8.6 pipeline), with the one PDF converted via `pdf_to_eps()` / `pdf_to_svg()` /
`pdf_to_qimage()` (PNG) as requested. This keeps an `\input{<name>.tex}` or `\includegraphics{<name>.pdf}`
(or `.eps`/`.svg`) in a LaTeX document in sync with the schematic without a manual
export step. Enabling only TeX auto-export therefore works with no `pdflatex` present.

Auto-export never blocks or aborts the save: it runs only *after* the `.hv`
is written, and any failure (invalid schematic, missing `pdflatex`/`pdftocairo`,
or a `pdflatex` error) is reported in the status bar only — not as a modal
dialog, which would be intrusive on every save; a failure in one format does
not block the others. The export runs on a **background worker**: at save time
the UI thread captures an immutable `_AutoExportJob` (the generated source,
target paths, and enabled formats — the worker never reads the live document),
which `_AutoExportTask` (a `QRunnable` on the global `QThreadPool`) executes
off-thread, delivering its status-bar message back via a queued signal
(`_AutoExportSignals.finished`). So **saving never freezes the UI** while
LaTeX runs. Jobs are **single-flight**: a save while an export is still
running queues (and replaces) one pending job, which runs when the current
one finishes — rapid saves coalesce instead of piling up compiles.

### 10.9 Document properties (inspector "Document" tab)

The **Document** tab of the inspector (§10.3, `DocumentPropertiesPanel`) holds the
*per-document* settings (stored in the `.hv` `config`, §9.2, so they travel with the
file rather than the application). It carries **no help text** — the controls are
self-explanatory. Sections:

- **CircuiTikZ conventions** — the **voltage** and **current** label styles
  (american / european, §7.2) and the **diode scale** spinbox (`diode_scale`, §5;
  the `\ctikzset{diodes/scale=…}` body size, new-document default 0.6).
- **Symbol style** — the resistor/inductor family switches (§5.4).
- **Display** — **Mark unconnected pins**, **Draw line-hops**, **Mark open wire ends**,
  and **Draw junction dots** checkboxes. The first two **moved here from app Preferences**
  (they affect the figure and belong with it). **Mark open wire ends**
  (`Schematic.mark_open_ends`, default **on**) toggles the `ocirc` open-circle terminals
  auto-drawn at dangling wire ends, and **Draw junction dots** (`Schematic.mark_junctions`,
  default **on**) toggles the solid `circ` dots auto-drawn where wires/pins are tied
  (§6.4) — turning either off suppresses that whole class of automatic dots document-wide
  (per-wire `no_termination_dots` / `no_junction_dots` opt-outs remain independent). The
  scene renders all four straight off the `Schematic` fields, and `generate()` / the
  source panel read the same fields, so canvas and export agree.
- **LaTeX preamble** — an **SI units (siunitx)** checkbox and a free-form **custom
  preamble** editor (committed when the editor loses focus).

It **replaced the former modal Edit ▸ Document Settings… dialog**. Edits apply **live
and are undoable**: any control pushes a single `SetDocumentPropertiesCommand` (§6.6)
— carrying old/new values for the styles, `siunitx`/`preamble`, the symbol style, the
two display options, and `diode_scale` — onto the scene's undo stack (so `_push` /
undo / redo each `_rebuild_items()`, refreshing markers/hops/diode rendering) and emits
`DocumentPropertiesPanel.document_changed`, which the main window
(`_on_document_props_changed`) turns into `SchematicScene.relayout_annotations()` +
a repaint. The panel reloads its controls from the document via `refresh()` on
New / Open / Open-Example.

---

## 11. Project Structure

```
heaviside/
├── main.py                        # Entry point; constructs QApplication and MainWindow
├── heaviside.spec                 # PyInstaller build spec (see §11.1)
├── scripts/
│   ├── build.py                   # Cross-platform PyInstaller build helper (+ .dmg on macOS)
│   ├── make_icons.py              # Regenerate assets/icon.ico + icon.icns from icon.png
│   ├── make_dmg_background.py     # Generate the macOS .dmg "drag to Applications" art
│   ├── make_dmg.py                # Build the macOS .dmg (dmgbuild + packaging/dmg_settings.py)
│   ├── make_installer.py          # Build the Windows installer (iscc + packaging/heaviside.iss)
│   ├── find_fillable_kinds.py     # Measure colour, fill and dash support by rendering (§7.8)
│   └── render_screenshots.py      # Render the README example gallery (offscreen Qt → docs/images/examples/)
├── packaging/
│   ├── entitlements.plist         # macOS hardened-runtime entitlements (signing)
│   ├── dmg_settings.py            # dmgbuild layout for the drag-to-Applications image
│   └── heaviside.iss              # Inno Setup script for the Windows installer (§11.1)
├── components/
│   ├── generate_library.py        # Manual-scraping batch renderer CLI (→ generated/{geometry,definitions}.json)
│   └── generated/
│       ├── geometry.json          # Generated symbol geometry (bundled runtime resource)
│       └── definitions.json       # Generated per-component registry/codegen data + origin_svg
├── examples/                      # Bundled example .hv schematics in category sub-folders (File → Open Example, §9.5)
├── app/
│   ├── resources.py               # resource_path(): frozen-safe bundled-file resolution
│   ├── update.py                  # Opt-out update notifier (GitHub Releases check, §11.2)
│   ├── canvas/
│   │   ├── scene.py               # SchematicScene(QGraphicsScene) + interaction state machine
│   │   ├── geometry.py            # Pure geometry helpers (snap/coord conversion, span
│   │   │                          #   rotation mapping, segment proximity) — no Qt scene state
│   │   ├── wiregeometry.py        # WireGeometry: wire snapping / hit-testing queries over
│   │   │                          #   the schematic (stateless; used by the scene)
│   │   ├── drag.py                # DragPreviewController: drag state + live drag previews
│   │   │                          #   (component move, vertex drag, endpoint resize)
│   │   ├── view.py                # SchematicView(QGraphicsView)
│   │   ├── items.py               # ComponentItem subclasses, WireItem, WirePreviewItem,
│   │   │                          #   JunctionItem, ITEM_CLASSES map
│   │   ├── svgsym.py              # SVG-geometry → QPainterPath symbol geometry loader
│   │   ├── style.py               # GRID_PX, LINE_W, PIN_R, LEAD_LEN, colors, and constants
│   │   └── commands.py            # Undo/redo command classes
│   ├── components/
│   │   ├── model.py               # ComponentDef, PinDef, Component (+ variants) dataclasses
│   │   ├── registry.py            # REGISTRY: bespoke literals + library-derived kinds
│   │   ├── library.py             # loads components/generated/definitions.json → ComponentDefs,
│   │   │                          #   codegen tables, origin_svg, variant helpers
│   │   ├── shapes.py              # Shared appearance capability tables and effective style (§7.8)
│   │   ├── render.py              # render a symbol + measure pin anchors (latex/dvisvgm)
│   │   └── generate.py            # Qt-free shared render/measure/alignment helpers
│   │                              #   (spec/component-pipeline.md; used by generate_library.py)
│   ├── schematic/
│   │   ├── model.py               # Component, Wire, Schematic dataclasses + geometry helpers
│   │   │                          #   (simplify_points, component_pin_positions,
│   │   │                          #    junction_points, wire_splits_at)
│   │   ├── io.py                  # save(schematic, path) and load(path) → Schematic
│   │   └── validate.py            # validate(schematic) → list[str] (error messages)
│   ├── codegen/
│   │   └── circuitikz.py          # generate(schematic) → str
│   ├── preview/
│   │   ├── worker.py              # PreviewWorker(QThread)
│   │   ├── tools.py               # external-tool path resolution (pdflatex/latex/dvisvgm/pdftocairo/inkscape)
│   │   ├── mathrender.py          # on-canvas math labels → QPainterPath (latex or ziamath engine)
│   │   └── latex.py               # build_tex / build_snippet / pdf_to_eps / pdf_to_svg, helpers
│   └── ui/
│       ├── mainwindow.py          # MainWindow(QMainWindow)
│       ├── palette.py             # ComponentPalette(QWidget)
│       ├── properties.py          # PropertiesPanel(QWidget)
│       ├── theme.py               # shared design tokens + flat stylesheet fragments
│       ├── preferences.py         # Preferences (QSettings), PreferencesDialog
│       └── sourcepanel.py         # SourcePanel(QWidget)
└── tests/
    ├── test_model.py              # model + validation + geometry helpers (simplify,
    │                              #   junctions, splits, point_key)
    ├── test_validate.py           # validate() invariants exercised directly (wire ≥ 2 points)
    ├── test_transforms.py         # transform-consistency tripwire (rotate-then-mirror copies agree)
    ├── test_codegen.py            # code generation incl. junction \node[circ]
    ├── test_custom.py             # custom components (§5.10): capture, runtime registry, codegen, io
    ├── test_component_library.py  # component library folders (§5.10): .hvc files, names, rename/copy/move
    ├── test_library_ui.py         # library palette sections, place/add flows, clash prompts, dialog
    ├── test_io.py
    ├── test_registry.py
    ├── test_commands.py           # undo/redo for all command classes
    ├── test_geometry.py           # pure canvas geometry helpers (no Qt scene)
    ├── test_wiregeometry.py       # WireGeometry snapping / hit-testing (no Qt scene)
    ├── test_scene.py              # SchematicScene/SchematicView interaction (offscreen Qt)
    ├── test_drag_parity.py        # drag-preview ghost geometry == committed result (offscreen Qt)
    ├── test_preferences.py        # Preferences (QSettings) + dialog
    ├── test_sourcepanel.py        # source panel reflects compiled output (line-hops/pin display flags)
    ├── test_update.py             # update notifier: version compare + release selection + async
    ├── test_theme.py              # light/dark palette swap (canvas style + chrome theme)
    ├── test_palette.py            # component palette: cards, active category, search, in-use (offscreen Qt)
    ├── test_tools.py              # external-tool path resolution (override vs PATH)
    ├── test_mainwindow.py         # MainWindow auto-export + label re-typeset (offscreen Qt)
    ├── test_welcome.py            # welcome screen + Help dialog reference tables (offscreen Qt)
    ├── test_preview_render.py     # QtPdf preview rendering (offscreen Qt + pdflatex)
    ├── test_mathrender.py         # on-canvas math vector rendering + slot parsing (offscreen Qt; LaTeX render gated, ziamath/engine tests ungated)
    ├── test_svgsym.py             # symbol geometry incl. glyph (+/-) reconstruction
    ├── test_shapes.py             # which symbols have a fillable body; symbol fill painting (offscreen Qt)
    ├── test_twoport_inner.py      # two-port blocks keep their inner symbol upright like CircuiTikZ (offscreen Qt)
    ├── test_components_library.py # definitions.json → registry/codegen reconstruction
    ├── test_render.py             # symbol render + automatic anchor measurement (gated)
    ├── test_latex_security.py     # LaTeX-pipeline security: -no-shell-escape + no shell=True (mathrender, preview, component render)
    ├── test_generate.py           # component pipeline core: data entries, alignment, validation, store
    ├── test_screenshots.py        # README example-gallery renderer: manifest/README sync + framed render (offscreen Qt)
    ├── test_packaging.py          # Linux AppImage assets + AppDir assembly + host-arch ARCH selection (pure)
    └── test_version.py            # runtime version resolution (source + frozen fallback + spec bundling tripwire)
```

Note: the `assets/components/` directory has been removed. All component rendering is handled programmatically via `ComponentItem.paint()`.

`scratch_canvas.py` was a temporary development harness used during Phases 5–8 and has been removed now that the full UI shell (Phase 9) is in place.

### 11.1 Packaging (PyInstaller)

The app ships as a self-contained bundle built with PyInstaller from
[`heaviside.spec`](heaviside.spec) via the cross-platform `scripts/build.py`
(`uv run python scripts/build.py`). Output is `dist/Heaviside.app` on macOS (a
proper `.app` bundle with the `.icns` icon and a `.hv` document-type
association), and `dist/Heaviside/` on Windows/Linux (the Windows `.exe` carries
the `.ico` icon). `build/` and `dist/` are git-ignored.

**Opening a `.hv` from the OS.** `main.py` opens a `.hv` given to it by the OS
file association: on **Windows** the installer's association invokes
`Heaviside.exe "<file>"`, so the path arrives as `argv` (`_schematic_arg`); on
**macOS** Finder delivers a `QFileOpenEvent`, routed by an application event
filter (`_FileOpenFilter`); on **Linux** the AppImage's `.desktop` entry
(`Exec=heaviside %f`) and its `.hv` MIME definition let a file manager pass the
path as `argv`, also handled by `_schematic_arg`. All call the shared
`MainWindow.load_path`. At launch there is nothing to discard; a runtime macOS
"open with" first guards unsaved work (`_confirm_discard`).

**`--no-latex` launch flag (testing/debug).** Passing `--no-latex` makes
`main.py` call `tools.set_forced_missing({"pdflatex", "latex", "dvisvgm"})`, which
short-circuits `tools.resolve` to return `None` for those tools ahead of any
override or PATH hit. This simulates a machine with no TeX install on one that
has it, so the no-LaTeX experience — the preview's "LaTeX not found" notice
(§8.7) and the ziamath canvas-label fallback (§8.4) — can be exercised. It is a
developer aid, not part of the file-association path; `_schematic_arg` ignores it
(it is not a `.hv` path).

**Component library.** There is a single component library, generated from the
CircuiTikZ manual by `components/generate_library.py` and living in
`components/generated/`. Plain `python main.py` loads it
(`app.resources.component_lib_dir()` always returns that directory); there is no
library-selection flag or environment variable. The registry is built from this
library at import time (§5.1).

**Release artifacts.** Each platform ships its conventional installer in addition
to a portable archive, all assembled by `scripts/` helpers and the release
workflow (mechanics in `docs/releasing.md`): Windows — an Inno Setup
`HeavisideSetup.exe` (per-user, registers the `.hv` association) plus a `.zip`;
macOS — a drag-to-Applications signed/notarized `.dmg` plus a zip; Linux — a
self-contained **AppImage** built for **x64 and arm64** plus a `.tar.gz`. The
Linux binaries are built on the oldest runner each architecture allows, because a
binary requires the glibc of the system it was built on: **x64** on Ubuntu 22.04
(**glibc ≥ 2.35**: Ubuntu 22.04+, Debian 12+) and **arm64** on Ubuntu 24.04
(**glibc ≥ 2.39**, set by PySide6, whose Linux aarch64 wheels are
`manylinux_2_39` only). Both use uv's portable Python, never the runner's. The
release workflow enforces each ceiling with `scripts/check_glibc.py` (the glibc
versions every bundled binary requires, from `readelf`'s version-needs section;
its parser is pinned by `tests/test_check_glibc.py`) and smoke-tests each
AppImage on the oldest distro it supports (Debian 12 / Debian 13) on a real X11
display (Xvfb, Qt's `xcb` platform plugin, not the headless `offscreen` one, which
never loads the X11 plugin): it must still be running after 20 s. That plugin
needs a set of X11 extension libraries (`libxcb-cursor0`, `libxkbcommon-x11-0`,
`libxcb-icccm4`, …; Qt's "X11 Requirements" list) that many systems lack, so the
build runners install the whole list and PyInstaller bundles them. The smoke-test
container is bare (only Xvfb, which brings libX11/libxcb, and the basic graphics
libraries every desktop has, with the extension libraries asserted absent), and
before running the app the step runs `ldd` on the bundled xcb plugin against the
bundle: any "not found" fails the build and names the library. (Pre-installing
"the usual" X11 libraries in the test container once masked a missing
`libxkbcommon-x11`, found by the AppImage catalog's test.) Older distros run from
source. The app icon derives from the single `assets/icon.png`
(`scripts/make_icons.py` → `.ico`/`.icns`). The README's example gallery
(`docs/images/examples/*.png`) is generated by `scripts/render_screenshots.py`
(offscreen `MainWindow` grabs of two bundled examples, both dark mode — the
README's light-theme view is the demo GIF hero), regenerated on each version tag;
its `SHOTS` manifest is the single source tested in `test_screenshots.py`. The
shots include the live LaTeX preview, so the runner installs the TeX packages the
examples need (`texlive-science` for siunitx, which every example turns on), and a
preview compile error **fails the run** (`render_screenshots.PreviewError`, quoting
LaTeX's `!` lines) rather than publishing a screenshot of the error; pinned by
`test_screenshots.test_preview_error_fails_the_screenshot_run` (needs pdflatex).

**Runtime resources.** Four resources are read at runtime and must be bundled:
`assets/icon.png`, `components/generated/geometry.json` (symbol geometry),
`components/generated/definitions.json` (per-component registry/codegen data + the
`origin_svg` placement constant — read by `app/components/library.py`), and
`pyproject.toml` (the runtime version source — `app/version.py` reads it via
`resource_path`. PyInstaller does not bundle the package's dist-info metadata, so
`importlib.metadata` cannot resolve the version inside the frozen app and this
bundled file is its only version source. A frozen build without this file reports
**0.0.0** and the update notifier nags on every launch — the v0.3.0
Windows-release bug. As defence in depth,
`MainWindow._maybe_check_for_updates_on_startup` skips the automatic probe
when the version resolves to the `0.0.0` sentinel). The
geometry is **self-contained** — it bakes in every symbol's geometry, including
the resolved `+`/`−` glyph marks (as `glyphs` entries with a baked affine matrix;
see §5.3), so `svgsym.py` reads only the geometry plus the single
`origin_svg` constant. Because a frozen app cannot resolve `__file__`-relative
paths the way a source checkout does, all call sites (`main.py`,
`app/ui/mainwindow.py`, `app/canvas/style.py`, `app/components/library.py`) go
through `resource_path()` in `app/resources.py`, which roots paths at
`sys._MEIPASS` when frozen and at the project root otherwise.

**Bundled package data.** `heaviside.spec` additionally collects the font data
shipped by three dependencies via `collect_data_files`: `qtawesome` (toolbar/ribbon
icon fonts) and `ziamath`/`ziafont` (STIX Two Math + DejaVu Sans, loaded at import
time for the no-LaTeX math fallback — omitting these silently breaks that fallback
in the frozen app; see §5.8). The whole `licenses/` folder is bundled too, so the
required third-party notices (Qt/PySide6 LGPLv3, plus the SIL OFL 1.1 / Apache-2.0
/ MIT / CC-BY texts for the bundled fonts) travel inside the distributed
application. The About dialog (Help → About) surfaces a **Third-Party Licenses…**
button that opens this folder, and a one-line attribution summary, so the
acknowledgements are discoverable from the GUI as well as on disk.

**Not bundled.** `pdflatex` (with `circuitikz`) remains an external
user-installed dependency (§8.4) — bundling a TeX distribution is impractical.
The PDF preview is rendered by the bundled `QtPdf` module (PySide6), so the
bundle needs no Poppler for normal use; `pdftocairo` (Poppler) is only needed if
you export EPS. Editing, source generation, preview, and `.tex`/PDF export work
with just `pdflatex`; the startup dependency check (§8.4) warns when it is
absent.

**macOS PATH augmentation.** A GUI app launched from Finder/Dock inherits only a
minimal `PATH` (`/usr/bin:/bin:/usr/sbin:/sbin`), so TeX/Poppler tools installed
under `/Library/TeX/texbin` or `/opt/homebrew/bin` appear "missing" even when
present. `app/preview/latex.py` therefore calls `_ensure_tool_dirs_on_path()`
(idempotent; macOS-only; appends the standard tool directories that exist)
before every `pdflatex`/`pdftocairo` lookup in `check_dependencies`,
`compile_tex`, and `pdf_to_eps`. This makes a Finder-launched bundle behave the
same as a terminal launch. The list of directories is `_MAC_TOOL_DIRS`.

### 11.2 Update Notifier

Heaviside does **not** self-update. `app/update.py` is an opt-out *notifier*:
when enabled (the default, `Preferences.check_updates_on_startup`), the app makes
a single read-only HTTPS request to the GitHub Releases API on startup, compares
the newest published release to the running `__version__`, and — if a newer one
exists — shows a non-blocking prompt offering to open the download page in the
browser. Nothing is downloaded or installed automatically, and no information
about the user is sent.

Behaviour and invariants:

- **Default on, opt-out in Preferences ▸ Updates.** The startup check runs
  silently unless it finds a newer release (no dialog announces that the check is
  happening). Help ▸ **Check for Updates** runs the same check on demand and
  always reports a result (including "you're up to date").
- **Pre-releases are considered.** The probe queries the releases *list*
  (`/releases?per_page=…`), not `/releases/latest` — the latter silently omits
  pre-releases, which alpha builds are tagged as (§docs/releasing.md). Drafts are
  always ignored; the newest by version wins (`is_newer`, a hand-rolled
  comparison so no `packaging` dependency is bundled).
- **Fail-silent.** Any network/parse error (offline, rate-limited, malformed)
  yields "no update found" — never an error dialog. The probe runs on a worker
  thread (`check_async`); only the UI prompt touches widgets.
- **Skip a version.** The startup prompt offers "Skip This Version"
  (`Preferences.skipped_update_version`) so a declined update does not re-prompt
  every launch; a manual check ignores the skip.
- **The release URL is validated before opening.** The download link in the
  prompt comes from the GitHub API response, so it is treated as untrusted:
  `_safe_release_url` passes through only `https` URLs whose host is
  `github.com` (or a subdomain) and **falls back to the official releases page**
  (`RELEASES_PAGE_URL`) for anything else — a compromised or spoofed API
  response cannot steer the user's browser to an arbitrary URL.

The version logic and release selection (`check_for_update`, injectable `fetch`)
are pure and unit-tested without a network or event loop; see §13 and
`tests/test_update.py`.

---

## 12. Package Management and Development Environment

### 12.1 Tool: uv

All Python dependency management uses **uv**. No `pip`, `virtualenv`, or `conda` commands are used directly. uv manages the virtual environment, dependency resolution, and script execution.

Install uv (once, system-wide):

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

### 12.2 Project Initialization

The project uses a standard `pyproject.toml` as its single source of truth for metadata and dependencies. To initialize a fresh clone:

```bash
uv sync
```

This creates `.venv/` in the project root, resolves all dependencies from `pyproject.toml`, and installs them. No further setup is required.

### 12.3 `pyproject.toml`

```toml
[project]
name = "heaviside"
version = "0.1.0"
description = "Graphical editor for CircuiTikZ circuit diagrams"
requires-python = ">=3.12"
dependencies = [
    "PySide6>=6.5",
    "pydantic>=2.0",
    "qtawesome>=1.4.2",
]

[project.scripts]
heaviside = "main:main"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["app"]          # the package, plus the top-level entry module below
include = ["main.py"]
dev-mode-dirs = ["."]       # editable install exposes `main` + keeps resource_path valid

[dependency-groups]
dev = [
    "pytest>=7.0",
    "pytest-qt>=4.2",
    "pytest-cov>=4.0",
    "pyinstaller>=6.20.0",
    "pillow>=12.2.0",
]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "--cov=app --cov-report=term-missing"

[tool.coverage.run]
omit = [
    "app/ui/*",
    "app/canvas/scene.py",
    "app/canvas/view.py",
    "app/canvas/items.py",
]
```

The `[build-system]` makes the project an installable (Hatchling) package, so uv
installs it **editable** into `.venv` and the `heaviside` console script works
(`uv run heaviside`). The wheel ships only the `app` package and the top-level
`main` entry module; `dev-mode-dirs = ["."]` points the editable install at the
repo root so both import and `resource_path` keeps resolving bundled data from the
checkout. The frozen build is unaffected — PyInstaller drives `main.py` directly
and reads the version from the bundled `pyproject.toml` (§11.1).

### 12.4 Common Commands

| Task | Command |
|------|---------|
| Install / sync environment | `uv sync` |
| Install including dev dependencies | `uv sync --group dev` |
| Run the application | `uv run heaviside` |
| Run all tests | `uv run pytest` |
| Run tests, no coverage | `uv run pytest --no-cov` |
| Add a new dependency | `uv add <package>` |
| Add a dev-only dependency | `uv add --group dev <package>` |
| Upgrade all dependencies | `uv sync --upgrade` |

### 12.5 Offscreen Testing

Integration tests that instantiate Qt widgets require a virtual display. Set the following environment variable to use Qt's offscreen platform, which requires no display server:

```bash
QT_QPA_PLATFORM=offscreen uv run pytest
```

This is the expected invocation in any headless environment (e.g., a remote machine without a desktop session).

### 12.6 Python Version

The project targets **Python 3.12** or later, enforced by the `requires-python` field in `pyproject.toml` and pinned for the bundled build by `.python-version` (3.12). uv raises an error if the active interpreter is older.

**Why 3.12, not 3.11.** PySide6 6.11.1's C bindings have a refcount bug that over-decrements `None` across ordinary Qt widget operations (observed building the component palette — `QToolButton.setText`). On **Python 3.11** `None` is mortal, so the leak eventually drives its refcount to 0 and the interpreter aborts (`none_dealloc`) — deterministically on aarch64 (Raspberry Pi), intermittently on x86_64 (hence flaky CI). On **3.12+** `None` is immortal (PEP 683): decref/incref are no-ops, so the same leak is harmless and the process never crashes. Requiring 3.12 makes the third-party bug benign rather than papering over it. The bundled binaries ship their own 3.12 interpreter, so downloaders are unaffected regardless of their system Python.

### 12.7 System Dependencies

The following must be installed separately from uv — they are not Python packages:

| Dependency | Purpose | Install |
|------------|---------|---------|
| `pdflatex` | Compiling LaTeX previews | TeX Live (`texlive-full`) or MiKTeX |
| `circuitikz` | LaTeX package for circuit diagrams | Included in `texlive-science` or MiKTeX package manager |
| `pdftocairo` *(optional)* | PDF→EPS/SVG conversion for **EPS and SVG export only** (preferred converter) | Poppler (`poppler-utils` on Debian/Ubuntu) |
| `inkscape` *(optional)* | PDF→EPS/SVG conversion fallback when Poppler is absent (Inkscape ≥ 1.0) | [inkscape.org](https://inkscape.org/) |

The PDF preview is rendered by the `QtPdf` module bundled with PySide6, so no Poppler is needed for normal use. The application checks for `pdflatex` on the system `PATH` at startup and shows a warning dialog if it is missing; `pdftocairo` is checked only when EPS or SVG export is invoked.

---

## 13. Test Specification and Acceptance Criteria

The recent-file tests in `test_preferences.py` and `test_mainwindow.py` cover
the ten-file limit, ordering, duplicate paths, persistence, empty history,
failed opens and cancellation when the current drawing has unsaved changes.

Automatic reference tests in `test_scene.py` cover separate sequences, paste,
undo, redo and inline editing. `test_properties.py` checks field isolation,
SI prefixes, modifier preservation, multi-selection and paired math delimiters.
`test_preferences.py` covers the Appearance toggle and `test_codegen.py` covers
coloured quantities.

The crossing tests cover La Plata intersections, reversed wire directions, Y
flips and mixed-angle gaps. Inspector and canvas tests cover source units,
two-port text, diagonal labels and amplifier anchors. The main-window test
resizes both panels, restores the collapsed palette and checks the placement
buttons after a long edit. Vertical shortstack tests verify that the generated
source adjusts the baseline while keeping the stored label intact.

Custom component tests in `test_custom.py` check that wired off-grid pins
survive reopening with an empty registry or a conflicting active definition.
They also check rotated and mirrored pins and reject stray off-grid vertices.

The custom muxdemux tests in `test_custom.py` cover eight visible 555 pins,
hidden leads, scoped pin counts, ranges, zero-width leads, and named wire
references after an `.hv` round trip.

Rectangle placement tests in `test_scene.py` cover all four drag directions,
preview, cancellation, default size and undo. `test_mainwindow.py` checks
individual panel visibility, F11 restoration, hidden source copying and search.

`test_customization.py` covers document defaults and overrides, stacked
labels, flow, moving coil taps, crossing modes, colored and dashed wires,
multiwire counts, measured chips and switches, reusable blocks and declared
shape validation. Native cases compile with the installed CircuiTikZ and
skip when the required tools are unavailable.

### 13.1 Philosophy

Tests are organized into three tiers: **unit tests** covering pure logic with no UI or filesystem dependencies, **integration tests** covering interactions between layers, and **acceptance criteria** defining the conditions under which v1 is considered complete. The UI layer (canvas painting, mouse interaction) is not unit-tested; it is covered by the acceptance criteria via manual verification.

### 13.2 Unit Tests

All unit tests live in `tests/` and are run with `pytest`. They must pass with no network access, no display server, and no LaTeX installation.

**Slow tests (`--run-slow`).** A test marked `@pytest.mark.slow` is **skipped by default** and runs only with `pytest --run-slow` (see `tests/conftest.py`). There are currently no slow tests: the former curated-library reproduction check (`test_render_store_reproduces_committed_files`, which re-rendered every symbol through `latex`/`dvisvgm` to verify the committed curated `components/*.json`) was removed along with the curated library and its batch-store I/O. The library is now generated by `components/generate_library.py`, which owns its own write path.

**Render-pool drain (autouse).** `tests/conftest.py` defines an autouse fixture that, after each test, waits for the async label-render `QThreadPool` (`mathrender._pool`) to finish and flushes the queued results. The cross-thread render segfault itself is fixed in `mathrender` (workers emit only SVG; the UI thread builds the `QPainterPath` — §5.8); this fixture is **hygiene** on top of that: it keeps a worker's queued result from being delivered across a test boundary during pytest-qt teardown and silences "QThread destroyed while running" noise. It mirrors the app's own `aboutToQuit` pool drain and is a no-op when the pool was never used.

The individual test functions are the authoritative, self-documenting list of
unit-level behavior; this section summarises what each test file covers rather
than enumerating every function (which would duplicate the suite and inevitably
drift out of date). Read the named file in `tests/` for the exact assertions.

#### Model and Validation (`test_model.py`)

Covers the data-model dataclasses, the mixin composition that defines which
components carry font/style/drawing capabilities (guarding the base-ordering that
dataclass field inheritance is sensitive to), and the `validate()` invariants:
known `kind`, allowed rotations (45° multiples), positions and wire vertices on
the 0.25 GU grid, Manhattan-only wire segments, and unique component ids. Also
covers the block-diagram connection-point helpers — `rect_perimeter_points`,
`circle_connection_points`, and `component_connection_points` — and how a wire
ending on a rect edge or circle cardinal point counts as connected. The
**`point_key` connectivity convention** (§4.5) is pinned here: the key rounds
float noise away, and `junction_points` / `wire_splits_at` tolerate
float-noise coordinates from off-grid pins instead of missing the coincidence.

#### Schematic Validation (`test_validate.py`)

Exercises `validate()` directly (no Qt, no LaTeX), separate from the
load-path consequences covered in `test_io.py`: the **wire ≥ 2 points**
invariant (§4.5) — an empty or single-point `Wire.points` is flagged with a
descriptive message and a two-point wire is accepted — alongside the existing
invariant checks.

#### Transform Consistency (`test_transforms.py`)

A **tripwire** for the clockwise-rotate-then-mirror transform, which is
implemented independently in several places: `component_pin_positions` (model
connectivity), `local_span_to_world` / `world_delta_to_local` (endpoint-drag
math), `GroupRotateCommand._rot90cw` (group rotation), and the canvas
`QTransform` built by `ComponentItem`. The module asserts **pairwise
agreement for every rotation × mirror combination**, so a sign drift in any
one copy — which would silently detach wires or paint components away from
their pins — fails CI immediately. (The Qt-dependent checks run offscreen.)

#### Code Generation (`test_codegen.py`)

The largest unit file: verifies the `Schematic → CircuiTikZ` mapping end to end —
the `to[…]`/`node[…]` syntax (centre-placed, true-size nodes; named-anchor pin
references), the document voltage/current styles, `generate()` determinism, coordinate formatting
and origin normalisation (§7.3), the Y-flip convention, junction/open-endpoint
emission with every suppression rule, wire styling and z-layering (shared vs.
standalone `\draw`, background/foreground ordering, named-anchor-vs-absolute
fallback), **line-hops as `jump crossing` nodes** (node emission + rotation for a
vertical hopper, both wires breaking to the right anchors, Y-flip of the node
position; the real-pdflatex compile is in `test_preview_render.py`),
markers/labels and their Y-flip-aware anchoring, drawing annotations,
and the `build_tex`/`build_snippet`/EPS/SVG helpers. The **brace-balancing
containment** security rule (§7.2) is pinned at each emission site, along with
generation-time degenerate-wire rejection and the dark-preview template colours.
Label colour (path label values, node text, and rejection of values that are
not colours), the label gap and auto anchor, rectangle interior text (clip,
wrap, colour, and line breaks that survive a leading `[` or a blank line), fill
opacity, and the per-resistor CircuiTikZ options are pinned too.
The **node-style `{…}` text** (`node_text`, §5.4) is pinned: it is emitted in the
node's own `{…}` for both multi-terminal (`node[npn] (id) {$Q_1$}`, in the shared
`\draw`) and single-terminal nodes (the standalone `\node[vcc] at (x,y) {$V_{cc}$};`,
`test_single_terminal_node_uses_standalone_node_at_syntax`); a single-terminal node
also renders its options in the `node[…]` bracket (no `label=right:` legacy hack), a
path-style `to[…]` component ignores `node_text`, and the slot text is brace-balanced. The **source-matches-render invariant** is pinned by
`test_node_text_always_present_in_source` (node text appears in the generated source
for every node-style kind) and, at the panel level, by `test_source_panel_shows_node_text`
and `test_source_panel_soft_wraps` in `test_sourcepanel.py` (the source view soft-wraps
so chained node text is never scrolled off-screen). **Off-axis / extra-anchor pins** (§5.4) are
pinned: the thyristor/triac gate, the potentiometer (`pR`/`vR`) wiper, and the inductor
`midtap` centre tap coincide with their CircuiTikZ anchors at all eight rotation×mirror cases
(`test_thyristor_gate_pin_coincides_with_circuitikz_anchor`,
`test_potentiometer_wiper_pin_coincides_with_circuitikz_anchor`,
`test_inductor_midtap_pin_coincides_with_circuitikz_anchor` — connected by coordinate). The
transformer primary/secondary centre taps are reached via **sub-node anchors**
(`test_transformer_centre_taps_emit_subnode_anchor_refs`,
`test_transformer_centre_tap_pin_coincides_with_circuitikz_anchor`).

#### File I/O (`test_io.py`)

Covers `save`/`load` round-trips for every component and wire field, the document
`config` (voltage/current styles; american default for `0.1`; the `siunitx` flag
— on by default, so an absent key in a pre-`0.5` file loads on, but an explicit
`false` is honored — and the free-form `preamble`), the omit-defaults
rule, and load-time validation: typed fields reject the wrong type, unknown
versions and malformed/invalid JSON raise descriptive errors, and invariant
violations are caught on load. The save/load hardening (§9) is pinned: the current
format round-trips and older versions still load; an invalid schematic raises
`SchematicSaveError` and writes nothing (the existing file is never clobbered); a
`.bak` of the previous file is kept; `save` is atomic UTF-8/no-BOM leaving no
`.tmp`; NaN/Infinity and oversized files are refused; and rotation/`z_order`
integral-float-vs-bool strictness. Several per-field round-trip cases are
parametrized tables; the silent-data-loss guard (a serialized field added without
a `_FORMAT_VERSION` bump) is what they protect (see CLAUDE.md).

#### Custom Components (`test_custom.py`)

Covers the §5.10 feature with a hand-authored `CustomComponentSpec` fixture (so the
registry/codegen/io/validate behaviour runs **without LaTeX**): `spec_to_component_def`
inherits the base's `tikz_keyword` while carrying `base_kind`/`ctikzset`/`extra_options`/
`geometry`; runtime registration round-trips (`register`/`reset`, geometry injected into
and cleared from the canvas store); `sync_runtime_components` scrubs the previous
document's customs with **no cross-document leak**; codegen scopes the `ctikzset` in a
group and appends the extra options for both node and path bases, and emits a
**base-delegated** sub-node anchor ref (`(node-L1.midtap)`) for a transformer tap;
`validate` accepts a custom kind the document declares but rejects an undeclared one;
and the `.hv` round-trips (custom components arrived in format `0.11`), skipping a malformed entry. Qt-only tests
cover the palette (the User Defined category is always present; a registered custom appears
after `refresh_registry`) and the searchable base picker (partial text yields no base,
an exact item resolves to its kind). The capture pipeline (`build_custom`), the dialog
**Render → OK** flow, and **edit mode** (kind preserved) are exercised in tests **gated
on `latex`/`dvisvgm`** — geometry/anchors are captured and a re-measured anchor matches
a direct `measure_anchors` call under the same `\ctikzset`. The main-window CRUD handlers
(`test_mainwindow.py`) cover install/register, delete-and-scrub, and the in-use deletion
guard. A cross-document paste test copies a placed custom component, switches documents,
and asserts the definition is imported + registered and the instance resolves; a
preview-hover hit-test confirms anchor names reveal only near the cursor.

#### Component Libraries (`test_component_library.py`, `test_library_ui.py`)

The Qt-free file layer: kebab-case filenames; a written `.hvc` carries the format
`version`, matches the `.hv` entry JSON, and leaves no temp files; a missing folder
lists empty and is created on first add; names clash on the filename ignoring case
and spacing, and `replace` keeps the existing filename; listing sorts by name and
skips (with a message) broken files, files from a newer format, dotfiles and other
suffixes; a file without a `version` is rejected; rename changes the display name,
kind and filename (including a case-only rename) and refuses a taken name; copy and
move between libraries (and a same-library move is a no-op); `same_definition`
compares every saved field; and a read-only folder refuses writes. The UI tests cover
the palette's This project / per-library sections, a project and a library sharing a
name, library thumbnails leaving `REGISTRY` untouched, search over library components,
the folder watcher, placing (copy into the project, identical reuse without a prompt,
keep / replace / cancel / keep both on a clash), adding to a library (the same four
outcomes, plus re-prompting for a taken name), Delete from Library moving the file to
the Trash (and a failed trash keeping it), rename and move between libraries, Remove
from Project leaving library files alone, the `library_folders` preference
(round trip, dedupe, corrupt values), the default library listed first with duplicate
folders dropped, tile right-click menus parented to the unstyled main window
(so the stylesheet style, which hides hovered items on macOS, never draws them),
and the management dialog (tree contents, button states, removing a folder).

#### Registry (`test_registry.py`)

Cross-checks registry integrity: every `kind` resolves to a `ComponentItem` —
explicit `ITEM_CLASSES` entry or the generic fallback (`test_all_kinds_resolve_to_a_component_item`);
every two-terminal path device's two **axial** terminals lie on the 0.25 GU grid
(`test_two_terminal_axial_pins_on_quarter_grid` — the multi-terminal symbols keep
their native off-grid anchors, reached by the magnet, so the old blanket every-pin
grid invariant no longer holds);
two-terminal `default_span` equals the terminal pin offset, no duplicate kinds,
and that `circle` is registered like `rect` (Drawing category, no pins,
resizable, `CircleComponent`).

#### Geometry Helpers (`test_model.py`)

Covers the pure geometry/connectivity helpers in `app/schematic/model.py`:
`simplify_points` (collinear/duplicate collapse, no input mutation),
`junction_points` (degree ≥ 3 dot rule), the complementary `open_endpoints` /
`unconnected_pins` dangling-terminal sets and all their suppression rules
(pin-connected, `NON_CONNECTING_KINDS`, degenerate wire, custom marker,
`no_junction_dots`/`no_termination_dots`), `wire_crossings` line-hop placement
(higher-`z_order` wire, `hop_mode` overrides), the split-site helpers, and
`component_pin_positions` (rotate-then-mirror).

#### Canvas Geometry (`test_geometry.py`)

The pure, Qt-scene-free helpers in `app/canvas/geometry.py` are unit-tested directly: `snap_gu` rounding; `scene_to_gu`/`gu_to_scene` round-trip; `snap_point_gu`; the `local_span_to_world` / `world_delta_to_local` rotation mapping (round-trip across all four rotations and both mirror states, plus known clockwise/mirror values); `dist2_to_segment` interior-vs-endpoint and degenerate cases; and `wire_proximity_key` (empty polyline → None, interior hit outranks endpoint touch, intermediate-vertex hit promoted to rank 0).

#### Wire Geometry (`test_wiregeometry.py`)

`WireGeometry` (wire snapping / hit-testing over a `Schematic`, no Qt scene) is unit-tested directly: `nearest_pin` radius behavior; `all_pin_positions`; `wire_snap_target` priority (pin over wire), grid fallback, snap-onto-segment, and own-wire exclusion; `vertex_is_draggable` (every in-range vertex draggable, incl. a connected endpoint — drag to disconnect); `wire_vertex_at` (returns a connected endpoint); `unconnected_pin_at` (free pin detected, connected pin skipped); and `click_select_wire_id` preferring a pass-through wire over the grabbed stub.

#### Commands (`test_commands.py`)

The pure (Qt-free) command layer is unit-tested directly (undo/redo behaviour also exercised via §13.3). Coverage spans every command class — `MoveCommand` (wire-following: endpoint-follow, rigid translate, auto-elbow, re-stretch lead off a multi-wire junction, whole-wire move with junction taps), `Split`/`MergeWireCommand`, `MoveWireVertexCommand` (reshape/simplify, collapse-removes-wire), `DeleteCommand`, `MacroCommand` (composition and failure-unwinding), `MoveOptionsLabelCommand`, the `ResizeCommand`/`MoveEndpointCommand` span/position math, the `Set*` attribute setters, and `GroupRotateCommand` (centroid rotation, boundary-wire reshape, mirrored −step; 90° and 45° steps). The **45° rotation** (components orient in 45° increments, §6.x) is pinned in `test_model.py` (`test_component_45_degree_rotation_is_valid`, `test_rotate_vector_right_angles_are_exact`/`…_45_uses_trig`, `test_component_pin_positions_at_45`), `test_codegen.test_bipole_at_45_emits_diagonal_endpoints`, `test_scene.py` (`test_rotate_action_steps_45_for_component_only_selection`, `test_rotate_action_steps_90_when_a_wire_is_selected`), and the inspector control `test_properties.test_transform_section_offers_45_degree_rotations` (all eight 45° buttons; a diagonal button rotates undoably). **Length-resizable path symbols** (§5.7) are pinned by `test_components_library.test_path_symbols_are_length_resizable` (R/capacitor/diode/source **and** the extra-pin L/thyristor/pot resize; nodes, grounds, and bespoke annotations do not), `test_model.test_resized_path_symbol_shifts_body_relative_pins` (the inductor midtap / thyristor gate shift by half the length increase), `test_codegen.test_resized_path_symbol_emits_stretched_coords` (the stretched `to[…]` endpoints), `test_scene.py` (`test_set_component_length_lengthens_path_symbol` — inspector path, far-pin move, valid, undo, natural-length floor; `test_path_symbol_endpoint_drag_grid_magnet_and_offgrid` — magnet snaps near a node, lands free off-grid otherwise; `test_path_symbol_lengthens_along_its_45_degree_axis` — axis-projected), and `test_properties.test_path_length_section_resizes_undoably` (the Length field shows for R and the thyristor, hidden for op amp, sets length undoably). The non-trivial invariants are the focus: exact undo, **decoration preservation** across split/merge/collapse with **verbatim restore at the original list index**, block-diagram rect-edge / circle-cardinal connections following move and anchored-scale resize, execution-time split-index resolution (clean no-op when bundled reshapes move the point), `point_key` float-noise tolerance (§4.5), and the `UndoStack` save-point / `record()` semantics.

#### Preview Worker (`test_worker.py`)

`PreviewWorker` thread lifecycle: `shutdown()` stops the background `QThread`; it is idempotent (safe to call from both `closeEvent` and `aboutToQuit`); and emitting `QApplication.aboutToQuit` stops the thread even when the window's `closeEvent` never fired.

#### Preview Render (`test_preview_render.py`)

`pdf_to_qimage` (QtPdf): a compiled schematic PDF renders to a non-null `QImage`; a higher DPI yields a proportionally larger raster (same source page); garbage input raises cleanly (`CompileError`/`RuntimeError`) rather than crashing. Requires `pdflatex`; no Poppler involved.

#### Math Render (`test_mathrender.py`)

On-canvas math rendering and option-slot parsing (§5.8). Pure-logic tests always
run (slot splitting/side-mapping, `label_display_latex`, and the
`current_arrow_placement` table of every `i` modifier combination on a passive and a
voltage source, measured against CircuiTikZ); LaTeX-render tests are
gated on `latex`+`dvisvgm`; the bundled **ziamath** fallback tests need no LaTeX.
Covers engine selection (LaTeX when present else ziamath, `force_ziamath`
override), baseline-normalised `QPainterPath` output, math-delimiter handling,
disk-cache behaviour and hardening (failures not memoised, corrupt entries
recompiled, per-user private cache dir), the single-dispatcher async-delivery
invariant (results on the UI thread; no per-request QObject), the **document
label preamble** (§7.2: the preamble folds into the cache key so siunitx/non-
siunitx renders don't collide, `_label_document` splices it before
`\begin{document}`, and `set_label_preamble` swaps the global and clears the
memo), and packaging guards that the bundled fonts + `latex2mathml` data stay in
the frozen bundle. The scene→renderer wiring (siunitx mirrored on
`set_schematic`) is covered in `test_scene.py`.

#### Symbol Geometry (`test_svgsym.py`)

`symbol_paths` glyph reconstruction from the self-contained geometry (§5.3 —
glyph marks like `cV`'s `+`/`−` are baked in, no run-time `.svg` access), the fill
rule (§5.2 — `D*` filled, stroke-only `R`/`L`/`C` not), and library-integrity
tripwires: every kind/variant/parametric-value resolves to geometry, and
`geometry_key` is a single re-exported definition so canvas and codegen mappings
cannot drift. `resistor_paths` scales the resistor body about its centre, redraws
the zigzag count, keeps the leads on the terminals, and matches the native asset
at default settings.

#### Two-Port Inner Symbol (`test_twoport_inner.py`)

`items.twoport_inner_paths` against the compiled export (§5.2, "Two-port blocks keep their inner symbol upright"):
the `adc` diagonal direction and `A` corner at every 90° rotation, mirrored or not
(read off the pdflatex render), `dac`'s matching swap, horizontal `lowpass` waves at
every rotation, the lead left untouched, non-two-port path symbols (`R`, `detector`,
`amp`, `bipole`) untouched, the `\@@rotation` snap thresholds including the 45°
ties, and a tripwire that every two-port kind's geometry is one full-span lead plus
a centred square box (the assumption that lets the box turn onto itself).

#### LaTeX Security (`test_latex_security.py`)

The LaTeX-pipeline security guarantees (§7.2, §8.1, §8.4): every compile path —
the preview/export pipeline, the on-canvas math-label renderer, and the
offline component renderer — passes `-no-shell-escape` with the argument
vector as a list (never `shell=True`); `balance_braces` neutralises stray
open *and* close braces while leaving balanced and escaped braces untouched;
`contains_dangerous_latex` flags the high-risk commands and accepts benign
label text (and `None`); and both `build_tex` and `build_snippet` carry the
SECURITY header comment in their output. The **document preamble settings**
(§7.2/§8.3, issue #29) are also covered here: at their defaults `build_tex`
output is byte-for-byte unchanged; `siunitx=True` extends CircuiTikZ's option
list to `[american,siunitx]` (light, dark, and snippet paths); a non-empty
`extra_preamble` is spliced before `\begin{document}` (and listed as comments in
a snippet); and a blank preamble is a no-op.

#### Preferences (`test_preferences.py`)

Directory tests cover browsing, persistence, clearing, and rejecting an invalid
folder before saving either preference. Main window tests check the Open dialog's
starting folder and its fallback. Source panel tests exercise the shortcut, the
full-copy button, and copying during a pending refresh.

The `Preferences` wrapper and `PreferencesDialog` (§10.8), exercised against an
isolated `QSettings` backed by a temp INI file (never touching the real user
store): **TeX/PDF/PNG auto-export default on and EPS/SVG off**
(`test_export_defaults` — the defaults need no converter: TeX needs nothing, PDF/PNG only pdflatex);
TeX/PDF/EPS/SVG/PNG and the
`force_ziamath` render flag round-trip and persist across
new `Preferences` instances over the
same backing file; `_to_bool` normalizes the string booleans `QSettings` may
return; the **per-tool path** accessors default to empty and round-trip (trimmed);
and the dialog persists all checkbox state **and the tool-path fields** on accept
and discards them on cancel. The **update preferences** default correctly
(`check_updates_on_startup` **on**, `skipped_update_version` empty) and round-trip.
The **component placement shortcuts** (§10.2) default to `DEFAULT_COMPONENT_SHORTCUTS`
(with `v`/`i` → the annotations) and round-trip; the map is **sanitised** (reserved
`s`/`w`/`p`, non-letter/multi-char keys, and unknown kinds dropped) and a non-JSON
stored value falls back to the defaults; the **Shortcuts** tab builds one row per
binding, **Restore defaults** repopulates, accept persists the edited map, and a
duplicate or reserved key is **rejected** (a warning, dialog stays open, nothing
written).

#### Update Notifier (`test_update.py`)

The opt-out update notifier (§11.2). Pure version logic: `is_newer` compares
numerically (`0.10.0` > `0.9.0`), ranks a final release above its own
pre-release (`1.0.0` > `1.0.0-alpha`), tolerates a leading `v`, and treats an
unparseable remote as not-newer. Release selection (`check_for_update` with an
injected `fetch`): picks the newest release including pre-releases by default,
excludes them on request, ignores drafts, returns `None` when up to date / only
older / the list is empty / the fetch failed, skips malformed entries, and
truncates the notes. **URL validation** (§11.2): `_safe_release_url` passes
`https` github.com URLs through and falls back to the releases page for
non-https schemes, foreign hosts, and look-alike domains. Network handling:
`_fetch_releases` returns `None` on an
`urlopen` error or non-JSON body (mocked). Async: `check_async` delivers its
result on the Qt event loop (offscreen).

#### External tools (`test_tools.py`)

`app/preview/tools` resolution (§8.7), pure (no Qt): the override → `PATH` →
well-known-location tiers, `is_runnable` validation, and `set_tool_paths`
behaviour. The EPS/SVG converter selection (§8.6 — `pdftocairo` preferred,
Inkscape 1.x fallback, error naming both) and the Windows console suppression
(§8.1 — `CREATE_NO_WINDOW`) are pinned alongside (some in `test_codegen.py`).

#### README gallery screenshots (`test_screenshots.py`)

The release-time README gallery renderer (§11.1 "README gallery screenshots"),
offscreen Qt: the `SHOTS` manifest names exactly two bundled examples that all
exist on disk, with unique output names and **all dark mode** (the README's
light-theme view is the demo GIF hero); the README references the demo GIF **and**
every output file (manifest↔README drift guard); and an actual script run (in a
**subprocess** — the script redirects QSettings
globally, which must not leak into the test process; importing the module is
asserted side-effect-free by the same arrangement) captures the full dark-mode
editor window: the PNG is exactly `WINDOW_SIZE`, predominantly dark, and shows
real UI structure rather than a blank fill or a canvas-only crop.

#### Linux AppImage packaging (`test_packaging.py`)

The AppImage packaging assets and assembly logic (§11.1 "Linux AppImage"),
pure (no Qt, no appimagetool): the `.desktop` entry is well-formed (Exec takes
`%f`, advertises the `application/x-heaviside` MIME type matching the MIME XML
glob `*.hv` and the AppStream metainfo); `_render_icon` produces a square RGBA
PNG; `_build_appdir` assembles the AppDir tree (onedir under
`usr/bin/Heaviside/`, executable `AppRun`, root `.desktop`+icon, `usr/share`
integration files); `make_appimage` is a no-op off Linux; and the **ARCH
appimagetool embeds follows the build host** (`platform.machine()`, explicit
`ARCH` env still wins) — regression for the x64/arm64 release matrix, where a
hardcoded arch would mislabel the other runner's image.

#### Component palette (`test_palette.py`)

The redesigned palette (§10.2), offscreen Qt: a category card is built per
registry category and a default active category is selected; selecting a card
makes it active and retitles the active section; the **in use** panel (pinned at
the bottom, §10.2) is hidden for an empty document and appears once a kind is
placed; a non-empty search hides the categories/active sections and shows the
flat results grid (restored on clear); and clicking a tile calls
`scene.start_placement(kind)`.

#### Main window (`test_mainwindow.py`)

Error-log tests cover scrolling in both directions, copying the full preview
and export diagnostics, and switching back to the image. Custom component
tests check that renderer output reaches the clipboard and clears on editing.

`MainWindow` behaviours against an isolated `QSettings` and offscreen Qt. Covers:
auto-export (TeX snippet without invoking the compiler; nothing written when all
formats are off; runs off the UI thread, single-flight, one format's failure
doesn't block others); the startup update-nag guard for an unresolved `0.0.0`
version (resolution itself in `test_version.py`); the explicit-palette dark/light
fallback and the toolbar theme radio group (§10.1); the save/load flow
(`_confirm_discard` triad, `SchematicSaveError` without clobbering, Undo/Redo and
modified-state tracking, dangerous-LaTeX warning on load); clipboard copy-as
PNG/PDF/SVG flavors with the no-`text/plain` Office-paste guard (§8.6); the
Document inspector tab and Properties/Document tab switching (§10.9); the
cross-platform Preferences menu placement (§10.8); and the no-LaTeX preview notice
(§8.7). `retypeset_labels()` is exercised for the math-engine-change path.

#### Welcome screen & Help dialog (`test_welcome.py`)

The Help dialog's reference tables (`_HELP_SHORTCUT_GROUPS` /
`_HELP_GESTURE_GROUPS`, §10.1) are well-formed `(title, [(keys, description),…])`
groups whose descriptions are full sentences (end with `.`); a few anchor
shortcuts (`S`/`W`/`P`/`Ctrl+R`/`Ctrl+N`/`Ctrl+S`/`Ctrl+Z`/`Ctrl+Shift+Z`) and the
three `Tab (over…)` hover-cycle rows plus `Shift+Tab` are present; anchor
gestures (drag-endpoint, double-click, scroll-to-zoom) are present; `_HelpDialog`
builds with a `QScrollArea` (its `_RefTable`s wrap descriptions) and paints
without error; and the (diagram-only) `_WelcomeScreen` paints at typical and
small sizes. `test_help_action_wired_to_toolbar_and_menu` checks the help action
is on the toolbar with the bug-report button just after it (last);
`test_report_bug_opens_github_issues` checks **Report a Bug** is on the toolbar
and in a menu and that triggering it opens `_ISSUES_URL` via
`QDesktopServices.openUrl`.

**Issue #49 editing improvements.** *Vertical mirror:* `test_scene.test_mirror_vertical_reflects_pins_top_to_bottom` (every pin reflects across the horizontal line through the position from each starting rotation × mirror; one undo step restores all three fields), `…keeps_user_rotation_and_horizontal_mirror` (rotation / horizontal mirror set while vertically mirrored act on user values; turning it off returns to them), `test_properties.test_transform_section_vertical_mirror_checkbox` (multi-select is one undo step; the other controls show user values; hidden where mirror doesn't apply), and `test_io.test_mirror_v_roundtrips_and_is_omitted_when_off`. *Readable mirrored text:* `test_codegen.test_mirrored_text_gets_the_measured_unflip` (the measured `x`/`y` choice per category and rotation, and the definition emitted with it), `…unflip_only_when_mirrored_and_only_for_listed_text` (no option or definition for unmirrored parts, a text-less `flipflop`, symmetric signs, the en amp, European gates), `…text_unflip_table_names_real_kinds`, `…vertical_mirror_uses_the_flipy_unflip`, and the slow `…mirrored_text_unflip_compiles` (every listed kind, both wraps, node and path options, through pdflatex; skipped without it); `test_items_stroke.test_upright_glyph_cancels_item_rotation_and_mirror`, `…body_text_unmirrors_and_stays_most_upright`, `…glyphs_group_into_printed_labels` (label count per listed kind), `…text_kinds_have_tagged_glyphs`, and `…every_text_kind_paints_mirrored` (paints each listed kind mirrored by direct call, since PySide only prints an exception raised inside a paint it calls itself). *Mirrored-node export:* `test_codegen.test_node_transform_puts_anchors_on_canvas_pins` (the emitted `xscale`/`rotate` options, composed last-listed-first as PGF does, carry every pin's local anchor onto its canvas pin; op amp / npn / nmos / flip-flop D / latch / muxdemux × 8 rotations × mirror — fails 36 cases with the old `rotate, xscale` order) and `…test_mirrored_bipole_box_is_centred_between_its_pins` (§7 Mirror). *Opt-in box wiring:* `test_scene.test_new_box_has_no_wire_connections_until_enabled` (a new rect/circle has no connection points, auto-start or attachment; enabling it is undoable and restores them), `test_properties.test_wire_connections_section_toggles_box_wiring`, and `test_io.test_line_color_and_wire_connections_roundtrip` / `…test_legacy_box_without_key_loads_connectable` (pre-0.12 boxes load connectable); the existing block-diagram tests opt in explicitly. *Colours:* `test_codegen.test_line_color_emits_draw_key_before_fill` (rect/circle/bipole `draw=<c>` with a custom `{rgb,255:…}` fill), `…test_tikz_rgb_color_round_trips_and_clamps`, `test_items_stroke.test_resolve_tikz_color_custom_rgb_and_xcolor_names`, and `test_properties.test_fill_border_line_color_and_custom_pick` (preset line colour; Custom… with a stubbed `_pick_color` stores the rgb form; cancel keeps the old value). *Drag-to-place:* `test_scene.test_drag_to_place_sets_length_from_endpoints` (pins land on the press/release points, one undo step, Place mode stays), `…takes_rotation_from_drag_direction` (±x, ±y, 45°), `…click_and_short_drag_keep_default`, `…not_for_nodes`, and `…escape_mid_drag_keeps_default_visible`.

**Symbol line style, line colour and fill (§7.8).** `test_shapes.py` verifies the capability tables against the registry and checks canvas fill pixels. `test_codegen.test_symbol_style_stays_in_component_options` checks option placement and unsupported styles. `test_styled_node_keeps_its_named_wire_anchor` covers anchor preservation. The slow `test_annotated_symbol_fill_stays_inside_body` compiles american and european annotation cases with `pdflatex` and compares raster colours. `test_properties.py` covers row visibility and capability-aware bulk edits with undo. `test_io.py` covers the appearance round trip and format 0.13 compatibility.

**Format 0.19.** The IO tests cover default opacity migration, explicit
opacity on save and invalid subcircuit paths. The crossing tests cover legacy
keys, movement of both wires, multiple crossings and loss of intersection.
Main-window tests check warnings for definitions, settings and options on
both custom components and configured symbols.

**Format 0.14 and component controls.** Regression tests cover loading a
European-styled 0.13 drawing with a wired wiper, saving in the current format, and preserving
its document setting and component kind on export. The example test verifies every bundled example
uses the current format. The arc tests cover label placement, rotation,
reflection, undo and persistence. The style and IO tests cover opacity
controls, colour mixing, old fills and round trips. Targeted tests cover arrow tips,
inversion with attached wires, configurable chip numbering and upright labels,
native fill variants, transistor dropdown combinations, and the IEEE 32-input
rack. The scene tests cover both wheel pan axes.

### 13.3 Integration Tests

Integration tests run against `SchematicScene` / `SchematicView` (file `test_scene.py`). They require Qt with an offscreen platform (`QT_QPA_PLATFORM=offscreen`) but no LaTeX installation. In a headless environment Qt's platform plugin needs the system GL/EGL libraries present; if Qt cannot initialise, the scene tests skip rather than fail. As with §13.2, `test_scene.py` is the authoritative list; this is a summary of coverage.

**Preview↔commit parity** (`test_drag_parity.py`) drives real drag gestures offscreen, captures the last-frame ghost geometry (including re-stretch lead ghosts), commits, and asserts the committed model equals the preview exactly. The matrix covers: a straight drag pulling a connected wire, a component+wire co-drag where a junction tap follows, a re-stretch lead, contained-wire removal, a box resize with attached wires, and vertex drags that merge or collapse. These tests exist to fail if the shared reshape rules in `app/schematic/reshape.py` (§6.4) are ever forked between preview and commit again. **Scene memory-safety guards** (§6.8) are pinned in `test_scene.py`: removal ungrabs a grabbing item or descendant (and leaves unrelated grabs alone), a command pushed mid-grab is safe, and re-entrant `_rebuild_items` calls coalesce. **Float-noise containment** is pinned in `test_model.py` (`test_wire_contained_tolerates_float_noise`, `test_key_eps_derived_from_point_key_decimals`).

These exercise the full editor on a live scene: component placement, move, delete, and label editing each updating the model and being undoable (including a 20-deep undo/redo stack returning to the empty state), 0.25 GU snapping (including mid-drag, not just on release), and that items are movable only in SELECT mode. They cover the wiring state machine end to end — the in-progress wire ghost and its cursor-tracking snap markers, dominant-axis corner routing, the auto-enter/auto-exit transitions between SELECT and WIRE mode, intermediate-anchor drops, and the various double-click behaviors (entering WIRE mode from blank canvas or a wire body, the Alt+double-click mid-label editor, and per-end label editors on free and connected endpoints). Vertex and junction dragging is covered: reshaping stays Manhattan and simplified in the live preview, connected endpoints drag off their pin to disconnect, junctions drag all coincident wires together while preserving each wire's orientation into the junction, with the drag highlight/affordance items. The Tab-cycle family is covered per target (endpoint-label placement, endpoint markers, and body/interior line style, each with correct priority and wrap/reverse), as are new-wire style inheritance, block-diagram rect-edge and circle-cardinal connection dots and auto-start, open-circle and unconnected-pin item tracking, the canvas line-hop bumps (population, toggling, z-order/`hop_mode` hopper selection, and live preview during draw/drag), combined wire+component z-ordering (`bring_to_front`/`send_to_back` with a z=0 baseline, undoable) — now spanning **every** component, including plain circuit symbols (their canvas z-value tracks the model), reached through the **right-click context menu** (target resolution against the selection, front/back as one undoable batch preserving relative order, the swallowed right-button press) as well as the inspector buttons; the context menu's **Cut/Copy/Paste** (§6.7) is covered too — cut copies-then-deletes in one undoable step, paste-at-cursor anchors the group's top-left at the click while the keyboard paste keeps its fixed 1 GU offset, both no-op on an empty selection/clipboard, and an empty-space right-click still raises the menu; plus the thin-band wire hit area, and split-on-join / merge-on-delete connectivity (mid-segment and L-corner splits as single undoable actions). Two regressions are pinned as memory-safety guards for the §6.8 graphics-item-lifetime invariant: `test_no_index_method` / `test_group_rotate_then_delete_then_paint_does_not_crash` (the scene uses `QGraphicsScene.NoIndex` so a freed coordinate-keyed dot cannot leave a dangling BSP-index pointer) and `test_random_mutation_sequences_never_crash_paint` (randomized place/wire/rotate/delete/undo/redo sequences painting through a real view after every step). The **`scene.batch()`** grouping is covered: several edits inside a batch collapse into one MacroCommand (a single undo reverts them all), and a one-command batch is pushed directly. The **slot labels & annotation decorations** (§5.8) are covered: per-side slot labels appear/hide with the options string and land on the correct (traversal-relative) sides under rotation, with the voltage-source default-`v` flip and same-side stacking; a `v=` slot draws the american ± signs by default and the european arrow when the document `voltage_style` is european (updating live via `relayout_annotations`), an `i=` slot draws a current arrow, a plain `l=` and the centred `open` annotation draw none, and the decoration axis follows the on-screen traversal direction (vertical on a 90°-rotated body). The **dotted-grid** background paints onto a device-space painter without error. Newer scene regressions pin: off-grid-pin routing and vertex drags (the first jog stays on the pin's lead line, a dragged vertex lands on — or slides along the axis of — an off-grid pin, and the spot between two adjacent off-grid pins stays reachable); a drag does **not** resurrect a suppressed termination dot (the live preview honours the same junction/termination opt-outs as the committed render, `test_open_endpoints_overrides_match_committed`); wires follow a gate's pins when its scale or input count changes; whole-wire drags translate the wire with junction taps following; releasing a resize/endpoint handle without moving leaves no stale preview; and a line annotation is draggable from **either** endpoint — the origin handle (`open`/`short`/`bipole`, not boxes) holds the terminal fixed while moving the component (`MoveEndpointCommand`), a `short`'s origin press drags rather than auto-starting a wire, and connected wires follow the dragged origin. The **component placement shortcuts** (§10.2) are covered at the view: a mapped plain key (incl. `v`/`i` → the annotations) starts placement from the Select tool; pressing a key while a ghost is up (Place mode) **swaps** it to the new kind; plain `r` places a resistor rather than rotating (it no longer rotates — rotate moved to `Ctrl+R`); and the keys are inert in Wire mode. The **window-wide** delegation and the **`Ctrl+R` rotate** shortcut are covered in `test_mainwindow.py` (a key bubbling up to `MainWindow` still places; a Ctrl-chord and a focused text input are ignored; `_rotate_shortcut` is bound to `Ctrl+R` and rotates the selection; and the **Edit-menu Paste action** starts the cursor-follow paste (`begin_paste`) without crashing — the regression guard for [#33](https://github.com/whileman133/Heaviside/issues/33), where `QAction.triggered`'s `checked` bool reached `paste`'s `at` parameter). The **cursor-follow paste** itself (§6.7) is covered in `test_scene.py`: `begin_paste` spawns one ghost per clipboard component and defers the commit, a left-click commits the group's min-corner at the cursor (matching the ghost), and a right-click / Escape cancels with nothing pasted (empty clipboard is a no-op). The **mode cursor** (§6.1) is covered: the view shows a crosshair in Wire/Place mode, an open hand in Pan, the arrow in Select, and a transient `Space`-pan restores the crosshair on release.

The **inspector** (`test_properties.py`) additionally covers **multi-select bulk edit**: `PropertiesPanel.show_components` over several same-kind components binds the sections (`bind_multi`) and an `OptionsSection` edit applies to all of them as one undo step; over a **mixed-kind** selection it binds only the shared `multi_kind_safe` sections — a resistor + capacitor edit a shared stroke-width and rotation as one undo step (`OptionsSection` suppressed), and a resistor + rectangle (a symbol + a block) edit the **unified** stroke/outline width together via the single `StrokeWidthSection` while symbol-only options are suppressed and fill applies to the rectangle. **Logic-gate size** is covered by the `NodeSizeSection` Height/Width tests (`test_node_size_section_edits_height_width_as_factors` / `…_hidden_without_size_keys`, see the gate body-size keys below), with the geometry/codegen side tested elsewhere: the full-size placement default (`test_logic_gate_placed_full_size` and the placement-ghost default scale `test_placement_ghost_uses_default_scale` in `test_scene.py`), the `scale` round-trip + back-compat (`test_component_scale_roundtrip` in `test_io.py`, `test_set_component_scale_is_undoable` in `test_scene.py`), and the body-size-key sizing with **no lead stubs** even for even-input gates (`test_scaled_gate_scales_via_body_size_keys_no_leads` in `test_codegen.py`). The **off-grid pin magnet** is covered in `test_wiregeometry.py` (`test_wire_snap_target_grabs_offgrid_gate_pin_via_raw_cursor`, `test_unconnected_pin_at_grabs_offgrid_gate_pin`), the **validation relaxation** in `test_model.py` (`test_wire_endpoint_on_offgrid_gate_pin_is_valid`, `test_wire_offgrid_vertex_not_on_a_pin_is_invalid`, `test_wire_corner_aligned_with_offgrid_pin_is_valid`), and the **on-grid corner routing** in `test_scene.py` (`test_route_offgrid_pin_extends_along_pin_lead_then_elbows`). The **pin-axis alignment** (a wire end snapping off-grid because it is collinear with any pin, plus the alignment guide, §3.1) is covered in `test_scene.py` by `test_all_offgrid_pin_axes_collects_every_pin` (every component pin's off-grid x/y becomes a snap line), `test_resolve_wire_end_aligns_to_foreign_pin_axis` (an end aligns to a pin it does not connect to and reports a guide), `test_resolve_wire_end_on_grid_reports_no_guide`, and the end-to-end `test_drawing_wire_snaps_endpoint_to_pin_axis_and_shows_guide` (the previewed end carries the pin column and a guide appears, then clears when the cursor leaves every pin axis). **La Plata (45°) routing** (§6.4) is covered in `test_model.py` (`test_route_diagonal_*` for the primitive's axis-run / pure-diagonal / diagonal-first-elbow / sign cases and on-grid corner validity, `test_route_pin_aware_laplata_uses_diagonal_between_grid_points`, and the **off-grid pin** routing `test_route_pin_aware_laplata_off_one_axis_offgrid_pin` / `…_off_both_axes_offgrid_pin` — the 45° leg comes straight off the pin, no jog), `test_validate`/`test_model` (`test_wire_45_degree_is_valid`, `test_wire_non_45_diagonal_is_invalid`, and the diagonal exemption `test_wire_corner_on_offgrid_pin_diagonal_is_valid` / `test_wire_offgrid_vertex_off_every_pin_line_is_invalid`), `test_scene.py` (`test_scene_route_uses_active_wire_routing`, `test_laplata_drawing_commits_a_45_degree_wire`, `test_laplata_draws_off_an_offgrid_pin`, `test_laplata_draws_off_a_45_degree_rotated_component`), `test_codegen.test_wire_laplata_diagonal` (a 45° leg emits as a plain `--` segment), and `test_palette.py` (`test_wiring_quickbar_routing_modes_are_exclusive_and_set_scene` — the two mode tiles are mutually exclusive, set the scene style, and enter Wire mode). **Multi-wire bulk edit** is covered by `test_multi_wire_select_edits_all_as_one_undo_step` (`show_wires` over several wires binds them and a line-width or marker edit applies to all as one undo step). The **node-text inspector** (§10.3) is covered in `test_properties.py`: `NodeTextSection` binds for node-style kinds (npn, vcc) and not for path-style (R) or drawing annotations; editing the field commits `node_text` via an undoable `EditNodeTextCommand`; and `OptionsSection` relabels its title to **Node options** for a node-style kind (and back to **CircuiTikZ options** for a path-style one). The **Placement** control (§10.3, single-terminal `node_side`) is covered by `test_node_placement_section_applies_only_to_single_terminal_nodes` (shows for ground/vcc, hidden for the multi-terminal npn, path-style R, and drawing kinds) and `test_node_placement_section_edits_node_side_undoably` (choosing a side commits `node_side` via an undoable `EditNodeSideCommand`); codegen emits the side keyword (`test_node_side_emits_placement_keyword`, `test_node_side_default_emits_no_keyword`) and it round-trips in `test_io.test_node_side_roundtrips_and_omitted_when_empty`. The **smart default** is covered by `test_model.test_gate_body_anchor_side_returns_outward_side` (the helper returns the outward side at a body anchor, "" elsewhere) and `test_scene.test_inversion_bubble_placement_gets_default_side_on_body_anchor` (placement seeds `node_side`); the **canvas offset** by `test_scene.test_node_side_offsets_canvas_symbol` (a node with a side draws shifted that way and its boundingRect grows). The **gate body-size keys** (§5.6) are covered by `test_generated_library.test_logic_gates_carry_ctikzset_size_keys` (american/european families bake `size_keys`; not/buffer/ieeestd don't), `test_codegen.test_gate_size_setting_emits_height_and_width` (a size-key gate emits `tripoles/<kw>/height=…, …/width=…` = default × factor, none at natural size or for a keyless kind), and `test_properties.test_node_size_section_edits_height_width_as_factors` / `…_hidden_without_size_keys` (the **Size** Height/Width fields show default × factor and write the `(wf, hf)` factors back undoably; hidden for keyless kinds). The on-canvas `{…}` label is covered in `test_scene.py` (`test_node_text_renders_on_canvas_for_node_style`: the label appears when node_text is set and hides when cleared; `test_node_text_anchor_uses_measured_offset`: it is anchored at the measured per-kind `text_anchor`, and `test_node_text_label_extends_away_from_the_body` checks it extends right of that anchor for an upright transistor and left of it when mirrored, matching the export's `anchor=` (`test_codegen.test_transformed_node_text_is_an_upright_label_away_from_the_body`, `…_test_mirrored_node_text_uses_an_upright_label`), with the measured offsets themselves pinned by `test_node_text_anchor_measured_per_kind` in `test_components_library.py`), as is its **in-place editor** (`test_node_text_inline_editor_commits_separately_from_options` — the node-text editor commits to `node_text` verbatim, independent of the options editor — and `test_node_text_editor_cancel_keeps_value`) and the **double-click behaviour** (`test_double_click_node_edits_node_text_not_options`: a node-style component always edits its node text on the canvas, even with options set) and that **node options are not shown on the canvas** (`test_node_style_options_show_no_slot_labels`: a node-style component renders no option slot labels, while a path-style one still does). The **source-matches-render invariant** is pinned in `test_codegen.py` (`test_node_text_always_present_in_source`, parametrized over node-style kinds). The round-trip + legacy power-rail `l=`→`node_text` migration is in `test_io.py`. The inspector's **edit-loss guards** (§10.3) are pinned in `test_properties.py`: unbinding a section (or calling the panel-level `flush_pending_edits`) commits a pending debounced edit instead of dropping it; a programmatic reload does not clobber a focused field; a bipole `t=` label whose math contains commas (`$f(a,b)$`) survives extraction and round-trips; combo loads preserve hand-authored fill/line-style values that match no preset; and a Document-tab style change is undoable (`test_document_panel_change_is_undoable`). The **Document inspector's display options + diode scale** (§10.3) are covered in `test_properties.py`: `test_document_panel_display_and_diode_undoable` (the Mark-unconnected-pins / Draw-line-hops / **Mark-open-wire-ends** / **Draw-junction-dots** checkboxes and the Diode-scale spinbox push undoable `SetDocumentPropertiesCommand`s) and `test_document_panel_has_no_help_text` (the panel carries no `hintLabel`s); they round-trip in `test_io.test_display_and_diode_settings_roundtrip` and `test_io.test_mark_open_ends_and_junctions_roundtrip`, codegen reads the document's diode scale (`test_codegen.test_diode_scale_uses_document_value`), and the canvas reflects it (`test_scene.test_diode_body_scales_with_document_diode_scale`). The **open-end / junction toggles** suppress their dots in both the export (`test_codegen.test_mark_open_ends_off_suppresses_ocirc_nodes`, `…_test_mark_junctions_off_suppresses_circ_nodes`) and the canvas (`test_scene.test_set_mark_open_ends_toggles_ocircs`, `…_test_set_mark_junctions_toggles_dots`). **Which kinds count as diodes** (category-based, two-terminal) is pinned by `test_components_library.test_diode_kinds_golden` (a representative set of the library's `full`/`empty`/`stroke` diode kinds) and `…_test_diode_kinds_exclude_tripoles` (thyristor/triac stay out). The source panel mirrors the document's line-hops (`test_sourcepanel.test_source_panel_shows_line_hops_when_doc_on` / `…_omits_line_hops_when_doc_off`).

### 13.4 Acceptance Criteria

The following criteria define v1 completion. Each must be verified manually by the author against a working build on the development machine.

#### AC-1: Component Placement
- [ ] Every registered component type appears in the palette, grouped by category.
- [ ] Each component can be placed on the canvas by clicking the palette entry and clicking the canvas.
- [ ] Placed components snap to the 0.25 GU grid visibly and consistently.
- [ ] A ghost preview follows the cursor during placement.
- [ ] Dragging a rectangle between opposite corners previews and commits the snapped size in one undo step.
- [ ] F11 hides the side panels, wiring quick-bar and bottom strip, then restores the previous layout.
- [ ] Press-dragging while placing a resistor (or any path symbol) from one point to another places it with its terminals on those points; a plain click places it at the default length.
- [ ] Pressing `Escape` cancels placement without modifying the schematic.

#### AC-2: Canvas Interaction
- [ ] Components can be selected by clicking and deselected by clicking elsewhere.
- [ ] Multiple components can be selected with rubber-band drag and `Ctrl+click`.
- [ ] Selected components can be moved by dragging; movement snaps to 0.25 GU.
- [ ] Arrow key nudging moves selected components by 0.25 GU per keypress, in any direction.
- [ ] Delete key removes selected components and their connected wires.
- [ ] Canvas pan and zoom work via scroll wheel and middle-mouse drag.
- [ ] "Fit to schematic" correctly frames all placed components.
- [ ] Opening a schematic from disk fits the view to the loaded circuit.

#### AC-3: Wiring
- [ ] Pressing `W` enters wire mode.
- [ ] Clicking a pin starts a wire anchored to that pin.
- [ ] The wire preview (ghost) shows a two-segment Manhattan path following the cursor.
- [ ] The preview corner orientation follows the dominant axis (longer leg first); clicking empty space drops an intermediate vertex to steer the route.
- [ ] Double-clicking terminates the wire and exits Wire mode (returns to Select); clicking a second pin also terminates it.
- [ ] The resulting wire is rendered correctly on the canvas.
- [ ] `Escape` cancels a wire in progress without adding it to the schematic.
- [ ] Clicking an empty grid point mid-wire drops an intermediate anchor and continues routing.
- [ ] Clicking a free pin in Select mode auto-enters Wire mode; terminating on a pin returns to Select mode.
- [ ] Wires snap to existing wire vertices and to points on existing wire segments.
- [ ] Connecting to the middle of a wire splits it and shows a solid junction dot; the same dot appears wherever 3+ wire ends (or a pin + a pass-through wire) meet.
- [ ] Two wires that cross without sharing a vertex show a line-hop bump on the higher-`z_order` wire (on by default); the bump appears **live** while drawing a new wire across another or dragging an existing wire into a crossing. Changing a wire's z-order in the inspector flips which one hops, and the Preferences toggle hides/shows the bumps everywhere (canvas, source, preview, export).
- [ ] The inspector's tri-state **Line hops** checkbox sets a wire to **never** (it yields the bump to the crossing wire) or **always** (it hops even with the global preference off / a lower z-order), or back to **default** (dash).
- [ ] Dragging a wire's vertex reshapes it while staying Manhattan; dragging a connected endpoint off its pin/edge disconnects it.
- [ ] Moving a component drags its connected wire endpoints along (with a live ghost during the drag).
- [ ] A directly-selected wire can be deleted with `Delete`.
- [ ] Clicking near a wire selects it only when near the line itself, not anywhere in its bounding box.

#### AC-4: Properties
- [ ] Double-clicking a component opens the Properties Panel.
- [ ] The options fields show the component's current options, with separate slots for passive parts.
- [ ] Typing a LaTeX string (e.g., `$R_1$`) into a label field updates the canvas label display.
- [ ] The full schematic preview updates shortly after any change (500 ms debounce).
- [ ] Rotation and mirror controls change the component orientation on the canvas immediately.

#### AC-5: Undo / Redo
- [ ] `Ctrl+Z` undoes the last action for all command types (place, move, delete, wire, edit).
- [ ] `Ctrl+Shift+Z` redoes the last undone action.
- [ ] Undo and redo work correctly through a sequence of at least 10 mixed operations.

#### AC-6: Code Generation
- [ ] The source panel shows valid CircuiTikZ source at all times.
- [ ] The source updates within 300ms of any schematic change.
- [ ] The generated source compiles without error in a standard TeX Live installation with `circuitikz` installed.
- [ ] Component labels containing LaTeX math (e.g., `$\frac{V}{2}$`) appear correctly in the compiled output.

#### AC-7: Preview
- [ ] Pressing `Ctrl+Return` or the Compile button triggers a preview render.
- [ ] The rendered PDF preview appears in the preview panel within ~1 second of a change on a standard machine (500 ms debounce + a fast pdflatex/QtPdf turnaround).
- [ ] The preview matches the source panel output visually.
- [ ] A LaTeX compilation error is reported in the preview panel with the relevant error text visible.
- [ ] The main UI remains responsive during compilation (main thread not blocked).

#### AC-8: Save and Load
- [ ] `Ctrl+S` saves the schematic to a `.hv` file.
- [ ] The saved file is valid UTF-8 JSON readable in a text editor.
- [ ] Loading a saved file restores all components, wires, labels, rotations, and mirror states exactly.
- [ ] Loading a corrupted or invalid file shows an error dialog and leaves the current schematic unchanged.

#### AC-9: End-to-End Smoke Test
The following scenario must complete without error:
1. Launch the application.
2. Place a voltage source, two resistors, an op-amp, and connecting wires to form a simple inverting amplifier circuit.
3. Assign LaTeX labels to all components, including at least one equation of the form `$\frac{R_2}{R_1}$`.
4. Compile the preview and verify it matches the intended circuit visually.
5. Save the schematic to a `.hv` file.
6. Close and relaunch the application.
7. Load the saved file and verify all components, wires, and labels are restored identically.
8. Compile the preview again and verify it matches the pre-save output.

### 13.5 Test Coverage Target

- Unit tests: **≥ 90% line coverage** on `app/schematic/`, `app/components/`, and `app/codegen/`.
- Integration tests: **≥ 70% line coverage** on `app/canvas/commands.py`.
- The UI layer (`app/ui/`, `app/canvas/scene.py`, `app/canvas/view.py`, `app/canvas/items.py`) is excluded from coverage requirements and covered by acceptance criteria only.

Coverage is measured with `pytest-cov` and reported as part of the test run:

```bash
pytest --cov=app --cov-report=term-missing
```

---

## 14. Out of Scope (v1)

The following are explicitly deferred to future versions:

- LyX/LaTeX editor integration
- Round-trip parsing of existing `.tex` files into the canvas
- Free-angle rotation
- Auto-routing wires around placed components
- Bus wiring and net labels
- Circuit simulation or netlist export
- Component parameter sweep or annotation from simulation results
- Dark mode
- Collaborative editing
- Printing directly from the application
- Native (LaTeX-free) rendering and SVG export — see §14.1

### 14.1 Native (LaTeX-free) rendering — future work

**Not committed; an idea recorded for later.** Today the live preview and the
PDF/EPS/SVG exports all require a full LaTeX/CircuiTikZ install (gigabytes via TeX
Live / MiKTeX), which is the main install-friction point. A *native* renderer
could produce the preview and an SVG export with no LaTeX on the user's machine,
keeping the LaTeX→PDF path as the canonical, pixel-perfect reference and offline
fallback. This is a "fast/offline mode," **not** a replacement for the LaTeX path.

What already supports this (no new work):

- **Symbols are already LaTeX-free at runtime.** `components/generated/geometry.json` bakes
  each symbol's SVG path data at *build* time (the one-time generator needs
  `latex`+`dvisvgm`); the canvas renders it purely from that store via
  `app/canvas/svgsym.py` (§5.3). Wires, junction/open dots, and label *text
  placement* are native too.

What is missing, in increasing difficulty:

1. **Scene → SVG emitter** (bounded). No `canvas → SVG` serializer exists; the
   canvas paints to Qt internally. Since the geometry is already `QPainterPath`s
   in known coordinates, emitting `<path>` elements is mechanical. Good first
   slice to validate fidelity against the circuitikz SVG: symbols + wires + dots +
   plainly-placed labels, **without** voltage/current arrows yet.
2. **CircuiTikZ annotation parity** (the real work; *partially done*). The canvas
   now draws a native, convention-faithful representation of the voltage/current
   annotations alongside the `l=`/`v=`/`i=` text: american ± signs, european
   voltage arrows, and current direction arrows (`_AnnotationDecoration`, §5.8),
   honouring the document `voltage_style`/`current_style`, the pin-traversal
   polarity, and the `^`/`_` side overrides. It is **not** a pixel-exact
   reproduction of circuitikz's arrow geometry, and direction modifiers beyond the
   common slots (`invert`, `i<`/`i>`, free-form styling) are not interpreted — the
   codegen path (`app/codegen/circuitikz.py`) still passes `comp.options` verbatim
   into `to[…]` for the exported/compiled output. A higher-fidelity route reuses
   the build-time measurement (the machinery that produced `geometry.json`):
   render sample annotated components, measure circuitikz's arrow paths and label
   anchors, and **bake the annotation geometry** so the native renderer merely
   *places* pre-measured circuitikz geometry — high fidelity, no runtime LaTeX.
3. **Math labels** (hardest to make truly LaTeX-free). The canvas currently shells
   out to `latex`+`dvisvgm` (cached, optional, falls back to raw text — see
   `app/preview/mathrender.py`). **KaTeX does not solve the export case**: it emits
   HTML+MathML+CSS, not SVG, so it cannot be cleanly embedded in a standalone
   `.svg`. For export, prefer **MathJax's SVG output** (bundled as a JS asset — a
   few MB vs. gigabytes of TeX) or a font-glyph renderer.

Design stance: keep LaTeX as canonical; define the supported-options subset
explicitly; warn/fall back at its boundary rather than render silently-wrong
output; sequence the work behind the item-1 scene→SVG spike so fidelity is
validated before committing to the annotation-parity tail.
