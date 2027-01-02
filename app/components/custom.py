"""
Custom-component capture pipeline (Qt-free).

A *custom component* is built by the user from a base built-in kind: they supply
scoped ``\\ctikzset`` customisations and extra node/path options, and Heaviside
renders that exact configuration through :mod:`app.components.render` to capture
its drawable geometry and re-measure its anchor positions. The result is a
:class:`~app.components.model.CustomComponentSpec` that is stored on the document
(so it travels with the ``.hv`` and re-renders without LaTeX) and registered at
runtime as an ordinary placeable kind (see :mod:`app.components.registry`).

This is the same render-and-measure pipeline the offline library generator
(``components/generate_library.py``) uses, run on a user-supplied configuration
instead of the manual scrape. Anchor positions come from the installed CircuiTikZ
— never invented.

Phase 1 customises an *existing* kind: the emitted output is still
``\\node[<base>, …]`` / ``to[<base>, …]`` with a scoped ``\\ctikzset``, so the
base's classification and ``tikz_keyword`` carry over unchanged
(codegen delegates via ``ComponentDef.base_kind``). No preamble macros are needed.
"""

from __future__ import annotations

import re

from app.canvas.style import SVG_PT_PER_GU
from app.components import library, render
from app.components.style import option_values
from app.components.model import (
    Component, ComponentDef, CustomComponentSpec, PinDef, SymbolComponent,
)

# These MUST match app/components/generate.py's fixed-bounding-box scheme. The
# ``origin_svg`` constant in components/generated/definitions.json — the single
# SVG point the canvas placement transform (app/canvas/svgsym.local_transform)
# maps every symbol's origin to — was measured with a (-3,-3)..(3,3) bounding box
# and a 2 pt standalone border. Rendering custom geometry the same way lets it
# place through that shared transform with no per-component origin.
_BBOX = 3.0
_BORDER_PT = 2

#: Every custom kind key carries this prefix so it can never collide with a
#: built-in CircuiTikZ keyword.
KIND_PREFIX = "custom:"

#: Default palette category for user-defined custom components. Always shown in the
#: palette (even empty) so its "new custom component" tile is reachable (§5.10).
CUSTOM_CATEGORY = "User Defined"


def is_custom_kind(kind: str) -> bool:
    """True if *kind* is a user-defined custom component (vs. a built-in)."""
    return kind.startswith(KIND_PREFIX)


def make_kind(display_name: str) -> str:
    """A custom kind key derived from a display name (prefixed, whitespace-collapsed)."""
    slug = " ".join(display_name.split()).lower()
    return KIND_PREFIX + (slug or "component")


def _opt_suffix(extra_options: str) -> str:
    """``", <opts>"`` for a non-empty option string, else ``""``."""
    e = extra_options.strip().strip(",").strip()
    return f", {e}" if e else ""


def _tex_coord(off) -> str:
    """Qt (y-down) GU offset -> CircuiTikZ (y-up) coordinate string."""
    return f"({off[0]:g},{-off[1]:g})"


def _render_body(rec: dict, extra_options: str) -> str:
    """The TikZ body for one custom component, in the fixed bounding box."""
    tikz = rec["tikz"]
    bbox = rf"\useasboundingbox ({-_BBOX},{-_BBOX}) rectangle ({_BBOX},{_BBOX});"
    opt = _opt_suffix(extra_options)
    if rec.get("emission") == "path":
        span = rec["pins"][1]["offset"]
        return bbox + "\n" + rf"\draw (0,0) to[{tikz}{opt}] {_tex_coord(span)};"
    return bbox + "\n" + rf"\node[{tikz}{opt}] (X) at (0,0) {{}};"


def _bbox_from_geometry(geo: dict, pins: list[dict]) -> tuple[float, float, float, float]:
    """Bounding box (GU, Qt y-down) from the captured geometry viewBox + the pins.

    The viewBox is in SVG points; it maps to GU through the same ``origin_svg`` +
    ``SVG_PT_PER_GU`` the canvas transform uses (no y-flip — the SVG y-axis already
    matches Qt's). Unioned with the pin offsets so terminals are always inside the box.
    """
    ox, oy = library.origin_svg()
    xs: list[float] = []
    ys: list[float] = []
    vb = (geo.get("viewBox") or "").split()
    if len(vb) == 4:
        vx, vy, vw, vh = (float(v) for v in vb)
        xs += [(vx - ox) / SVG_PT_PER_GU, (vx + vw - ox) / SVG_PT_PER_GU]
        ys += [(vy - oy) / SVG_PT_PER_GU, (vy + vh - oy) / SVG_PT_PER_GU]
    for p in pins:
        xs.append(float(p["offset"][0]))
        ys.append(float(p["offset"][1]))
    if not xs:
        return (0.0, 0.0, 0.0, 0.0)
    return (round(min(xs), 4), round(min(ys), 4), round(max(xs), 4), round(max(ys), 4))


def _base_pins(rec: dict, extra: str, ctikz: list[str]) -> list[dict]:
    # Re-measure the base's named anchors under the customisation; their
    # positions can move but the names stay fixed. Axial path terminals
    # (anchor=null) keep their base offset and connect by coordinate.
    anchor_names = [p["anchor"] for p in rec["pins"] if (p.get("anchor") or "").strip()]
    keyword = rec["tikz"] + _opt_suffix(extra)
    measured = (render.measure_anchors(keyword, anchor_names, ctikzset=ctikz)
                if anchor_names else {})

    pins: list[dict] = []
    for p in rec["pins"]:
        anchor = p.get("anchor")
        if anchor and anchor in measured:
            mx, my = measured[anchor]
            off = [round(mx, 4), round(my, 4)]
        else:
            off = [float(p["offset"][0]), float(p["offset"][1])]
        pins.append({"name": p["name"], "offset": off, "anchor": anchor})

    return pins


def build_custom(name: str, display_name: str, category: str, base_kind: str,
                 ctikzset: list[str] | None, extra_options: str, *, instance: bool = False) -> CustomComponentSpec:
    """Render *base_kind* with the user's customisation and capture it as a spec.

    Raises :class:`app.components.render.RenderError` if the configuration does not
    compile (the caller surfaces the LaTeX log), or :class:`ValueError` if
    *base_kind* is not a known built-in.
    """
    rec = library.load_library().get(base_kind)
    if rec is None:
        raise ValueError(f"Unknown base kind: {base_kind!r}")
    ctikz = [s for s in (ctikzset or []) if s.strip()]
    extra = (extra_options or "").strip()

    # Drawable geometry — rendered in the fixed bbox so the shared origin_svg
    #    transform places it (parse_geometry returns SVG-point paths/glyphs).
    body = _render_body(rec, extra)
    if base_kind == "rotaryswitch":
        match = re.search(r"rotary switch\s*(<-|->|<->)?\s*=\s*(\d+)\s+in\s+([\d.]+)\s+wiper\s+([\d.]+)", extra)
        if match:
            arrow, channels, angle, wiper = match.groups()
            direction = {None: "none", "<-": "ccw", "->": "cw", "<->": "both"}[arrow]
            ctikz.extend(f"multipoles/rotary/{key}={value}" for key, value in
                         (("channels", channels), ("angle", angle), ("wiper", wiper), ("arrow", direction)))
            extra = (extra[:match.start()] + extra[match.end():]).strip(" ,")
            body = _render_body(rec, extra)
    if base_kind == "bare7seg" and extra.startswith("seven segment "):
        body = body.replace("bare7seg, seven segment ", "seven segment ")
    text_anchor = None
    if base_kind in ("dipchip", "qfpchip", "rotaryswitch"):
        values = option_values(", ".join([*ctikz, extra]))
        if base_kind == "rotaryswitch":
            count = int(values.get("multipoles/rotary/channels", 5))
            if not 2 <= count <= 128:
                raise ValueError("Choose 2–128 rotary switch channels.")
            anchors = ["in", *(f"out {i}" for i in range(1, count + 1))]
        else:
            count = int(values.get("num pins", values.get(f"multipoles/{base_kind}/num pins", 8)))
            step = 2 if base_kind == "dipchip" else 4
            if not step <= count <= 512 or count % step:
                raise ValueError(f"Choose a multiple of {step} up to 512 pins.")
            anchors = [f"pin {i}" for i in range(1, count + 1)]
        svg, log = render.render_svg(body, border_pt=_BORDER_PT, ctikzset=ctikz, anchors=anchors)
        measured = render._parse_anchors(log)
        if len(measured) != len(anchors) or any(line.startswith("!") for line in log.splitlines()):
            raise render.RenderError("Could not measure all pins", log)
        pins = [{"name": key, "offset": list(offset), "anchor": key} for key, offset in measured.items()]
    elif rec["tikz"] == "muxdemux":
        svg, log, measured = render.render_mux_pins(body, border_pt=_BORDER_PT, ctikzset=ctikz)
        # Stable side/index names match the keys in muxdemux label, even if
        # the user changes the printed text or hides an earlier pin.
        pins = [
            {"name": anchor[0].upper() + anchor.split()[1], "offset": list(offset), "anchor": anchor}
            for anchor, offset in measured.items()
        ]
    elif instance and rec.get("emission") == "node":
        options = option_values(extra)
        variants = {v["name"]: True for v in library.variant_specs(base_kind)
                    if all(options.get(key) == value for key, value in option_values(v["token"]).items())}
        accessory = library._accessory_record(base_kind, variants)
        source_pins = accessory.get("pins", rec["pins"])
        anchors = [pin["anchor"] for pin in source_pins if pin.get("anchor")]
        if base_kind in ("bjtnpn", "bjtpnp"):
            counts = option_values(extra)
            anchors = ["B", "C", "E"]
            for letter, key in (("C", "collectors"), ("E", "emitters")):
                count = int(counts.get(key, 1))
                if not 1 <= count <= 64:
                    raise ValueError("Choose 1–64 " + key)
                if count > 1:
                    anchors.extend(letter + str(i) for i in range(1, count + 1))
        if base_kind.endswith(" port") and "number inputs" in options:
            count = int(options["number inputs"])
            if not 2 <= count <= 128:
                raise ValueError("Choose 2–128 inputs.")
            anchors = ["out", *(f"in {i}" for i in range(1, count + 1))]
            if base_kind.startswith("ieeestd ") or (library.convention_axis(base_kind) == "logic ports"
                                                       and option_values(", ".join(ctikz)).get("logic ports") == "ieee"):
                inner = int(options.get("inner inputs", count)) or count
                if not 2 <= inner <= count:
                    raise ValueError("Choose between 2 and the total number of inputs.")
                anchors.extend(["bout", *(f"bin {i}" for i in range(1, count + 1))])
        if base_kind in ("diodetube", "triode", "tetrode", "pentode", "pentode suppressor to cathode", "matube"):
            flags = option_values(", ".join([*ctikz, extra]))
            if base_kind == "matube":
                count = int(flags.get("tubes/anodes", flags.get("anodes", 3)))
                if not 1 <= count <= 128:
                    raise ValueError("Choose 1–128 anodes.")
                nixie = "tubes/nixieanode" in flags or "nixieanode" in flags
                prefix = "nixie k" if nixie else "anode "
                anchors = [prefix + str(i) for i in range(1, count + 1)]
                anchors.extend(["nixie a" if nixie else "cathode", "control"])
            if "tubes/nocathode" in flags or "nocathode" in flags:
                anchors = [key for key in anchors if not key.startswith("cathode")]
            if "tubes/filament" in flags or "filament" in flags:
                anchors.extend(["filament 1", "filament 2"])
            if "tubes/nogrid" in flags or "nogrid" in flags:
                anchors = [key for key in anchors if not key.startswith(("control", "grid"))]
        if base_kind == "bare7seg" and "dot none" in extra:
            anchors = [a for a in anchors if not a.startswith("dot")]
        if base_kind in ("vcc", "vee", "vdd", "vss") or rec.get("text_anchor"):
            anchors.append("text")
        if ("bulk" in options or base_kind.endswith("fetebulk")) and "bulk" not in anchors:
            anchors.append("bulk")
        svg, log = render.render_svg(body, border_pt=_BORDER_PT, ctikzset=ctikz, anchors=anchors)
        measured = render._parse_anchors(log)
        text_anchor = measured.pop("text", None)
        names = {pin["anchor"]: pin["name"] for pin in source_pins if pin.get("anchor")}
        pins = [dict(pin) for pin in source_pins if not pin.get("anchor")]
        pins.extend({"name": names.get(key, key), "offset": list(offset), "anchor": key}
                    for key, offset in measured.items())
    elif instance and rec.get("emission") == "path" and len(rec["pins"]) > 2:
        # Named bipoles expose their auxiliary pins on the shape, not on the endpoints.
        body = body.replace("] (", ", name=X] (", 1)
        names = {pin.get("anchor") or pin["name"]: pin["name"] for pin in rec["pins"][2:]}
        anchors = list(names)
        if base_kind in ("oosourcetrans", "oosourceatrans") and "oo upper winding" in option_values(extra):
            anchors.append("centerupper")
        svg, log = render.render_svg(body, border_pt=_BORDER_PT, ctikzset=ctikz, anchors=anchors)
        measured = render._parse_anchors(log)
        pins = [dict(pin) for pin in rec["pins"][:2]]
        pins.extend({"name": names.get(key, key), "offset": list(offset), "anchor": key}
                    for key, offset in measured.items())
    else:
        svg, log = render.render_svg(body, border_pt=_BORDER_PT, ctikzset=ctikz)
        pins = _base_pins(rec, extra, ctikz)
    if instance and any(line.startswith("!") for line in log.splitlines()):
        raise render.RenderError("Could not render the component", log)
    geo = render.parse_geometry(svg)
    if instance and not (geo["paths"] or geo["glyphs"]):
        raise render.RenderError("The symbol has no drawable geometry", log)
    version = render.circuitikz_version(log)

    if rec.get("emission") == "path" and len(pins) >= 2:
        (x0, y0), (x1, y1) = pins[0]["offset"], pins[1]["offset"]
        default_span = (round(x1 - x0, 4), round(y1 - y0, 4))
    else:
        default_span = (0.0, 0.0)

    from app.components.generate import compute_bbox

    return CustomComponentSpec(
        name=name,
        display_name=display_name,
        category=category,
        base_kind=base_kind,
        ctikzset=ctikz,
        extra_options=extra,
        pins=pins,
        bbox=tuple(compute_bbox(geo, library.origin_svg(), pins)) if instance else _bbox_from_geometry(geo, pins),
        default_span=default_span,
        geometry=geo,
        ctikz_version=version,
        text_anchor=text_anchor,
    )


def update_display(comp, *, variants=None, params=None):
    """Re-measure the selected display state using the instance's current palette."""
    from dataclasses import replace
    from app.components.model import seven_segment_display

    spec = comp.native
    modified = replace(comp, variants={**comp.variants, **(variants or {})},
                       params={**comp.params, **(params or {})})
    display = seven_segment_display(modified)
    options = ""
    if display:
        mode, value, dot, box = display
        options = f"seven segment {mode}={value} dot {dot} box {box}"
    return build_custom(spec.name, spec.display_name, spec.category, comp.kind,
                        spec.ctikzset, options, instance=True)


def spec_to_component_def(spec: CustomComponentSpec) -> ComponentDef:
    """Build a runtime :class:`ComponentDef` from a stored spec.

    ``tikz_keyword`` and ``label_slots`` are inherited from the base kind so the
    options inspector and codegen behave as they do for the built-in; codegen
    resolves classification via ``base_kind``.
    """
    base = library.load_library().get(spec.base_kind, {})
    pins = [PinDef(name=p["name"], offset=tuple(p["offset"])) for p in spec.pins]
    return ComponentDef(
        kind=spec.name,
        display_name=spec.display_name,
        category=spec.category,
        bbox=tuple(spec.bbox),  # type: ignore[arg-type]
        pins=pins,
        pin_anchors={p["name"]: p["anchor"] for p in spec.pins if p.get("anchor")},
        label_slots=list(base.get("labels", [])),
        tikz_keyword=base.get("tikz", spec.base_kind),
        default_span=tuple(spec.default_span),  # type: ignore[arg-type]
        resizable=False,  # Phase 1: geometry is captured at a fixed size
        component_class=SymbolComponent,
        inline_text=tuple(base["inline_text"]) if "inline_text" in base else None,  # type: ignore[arg-type]
        base_kind=spec.base_kind,
        ctikzset=tuple(spec.ctikzset),
        extra_options=spec.extra_options,
        geometry=spec.geometry,
        mode=spec.mode, definition=spec.definition,
        text_anchor=spec.text_anchor or (0, 0),
    )
