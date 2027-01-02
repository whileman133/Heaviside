r"""
Measure a CircuiTikZ symbol (spec: ``spec/component-pipeline.md`` §3).

This is the foundation of the component pipeline: instead of hand-measuring pin
positions and scale/lead corrections off a compiled figure (the brittle
PROJECT_SPEC §5.5 ritual), render the symbol and read its pin **anchors**
automatically.

Three functions, all Qt-free, requiring ``latex`` + ``dvisvgm`` at run time (a
developer-tool dependency, not a shipped-app one):

* :func:`render_svg`        — circuitikz body -> (svg_text, latex_log)
* :func:`parse_geometry`— svg_text -> geometry-style ``{viewBox, paths, glyphs}``
* :func:`measure_anchors` — read ``\pgfpointanchor`` dumps -> ``{name: (gu_x, gu_y)}``
  as a **GU offset** (Qt y-down), directly comparable to a pin position.

This is the single renderer/parser: ``components/generate_library.py`` drives it to
produce both the symbol geometry and the component data file.
"""

from __future__ import annotations

import math
import os
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from app.preview import tools as _tools

# 1 GU == 1 cm in CircuiTikZ; \the\pgf@x reports a TeX-point dimension (1 cm =
# 72.27/2.54 pt).  Anchor dumps are divided by this to get GU.
TEXPT_PER_GU: float = 72.27 / 2.54  # = 28.452756

_HREF = "{http://www.w3.org/1999/xlink}href"

_DOC = r"""\documentclass[border=%(border)dpt]{standalone}
\usepackage[american]{circuitikz}
\begin{document}
\ifdefined\pgfcircversion\typeout{HVCTIKZVERSION \pgfcircversion}\fi
\begin{circuitikz}
%(ctikzset)s
%(body)s
%(dump)s
\end{circuitikz}
\end{document}
"""

# dvisvgm needs Ghostscript (LIBGS) for the filled-path specials some symbols use.
_LIBGS_CANDIDATES = (
    "/opt/homebrew/opt/ghostscript/lib/libgs.dylib",
    "/usr/local/opt/ghostscript/lib/libgs.dylib",
    "/usr/lib/libgs.so",
    "/usr/local/lib/libgs.so",
)


class RenderError(RuntimeError):
    """Raised when ``latex``/``dvisvgm`` fail; carries the captured log."""

    def __init__(self, message: str, log: str = "") -> None:
        super().__init__(message)
        self.log = log


def _render_env() -> dict[str, str]:
    env = dict(os.environ)
    if not env.get("LIBGS"):
        for cand in _LIBGS_CANDIDATES:
            if Path(cand).exists():
                env["LIBGS"] = cand
                break
    return env


def _anchor_dump(node_id: str, anchors: list[str]) -> str:
    if not anchors:
        return ""
    lines = [r"\makeatletter"]
    for name in anchors:
        # A ``-<sub>.<anchor>`` name is a *sub-node* anchor: ``-L1.midtap`` measures
        # the ``midtap`` anchor of the internal node ``<node_id>-L1`` (CircuiTikZ
        # composite shapes such as transformers expose their coils as sub-nodes).
        # The measurement targets the sub-node, but the HVANCHOR key keeps the full
        # ``-L1.midtap`` string so the caller's dict matches the pin's ``anchor``.
        # The embedded "." guards a plain anchor literally named "-" (the op-amp
        # inverting input), which must measure on the node itself.
        if name.startswith("-") and "." in name:
            sub, _, anch = name[1:].partition(".")
            target, coord_anchor = f"{node_id}-{sub}", anch
        else:
            target, coord_anchor = node_id, name
        lines.append(
            rf"\pgfpointanchor{{{target}}}{{{coord_anchor}}}"
            rf"\typeout{{HVANCHOR {name} = \the\pgf@x , \the\pgf@y}}"
        )
    lines.append(r"\makeatother")
    return "\n".join(lines)


def compile_log(body: str, *, border_pt: int = 2, ctikzset: list[str] | None = None,
                node_id: str = "X", anchors: list[str] | None = None) -> str:
    """Compile a circuitikz ``body`` with ``latex`` only (no ``dvisvgm``) and return
    the latex log. For querying the symbol table — e.g. an ``\\ifcsname`` anchor
    enumeration or a ``\\pgfpointanchor`` dump — where the geometry (SVG) is not
    needed; faster and immune to dvisvgm/Ghostscript failures a shape might hit at
    the rasterisation stage. Raises :class:`RenderError` if latex produces no DVI."""
    doc = _DOC % {
        "border": border_pt,
        "ctikzset": "\n".join(rf"\ctikzset{{{s}}}" for s in (ctikzset or [])),
        "body": body,
        "dump": _anchor_dump(node_id, anchors or []),
    }
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "sym.tex").write_text(doc, encoding="utf-8")
        r = subprocess.run(
            ["latex", "-no-shell-escape", "-interaction=nonstopmode",
             "-output-directory", str(work), "sym.tex"],
            capture_output=True, text=True, cwd=work, timeout=60,
            **_tools.run_kwargs(),
        )
        if not (work / "sym.dvi").exists():
            raise RenderError("latex failed to produce a DVI", r.stdout)
        return r.stdout


def render_svg(body: str, *, border_pt: int = 2, ctikzset: list[str] | None = None,
           node_id: str = "X", anchors: list[str] | None = None) -> tuple[str, str]:
    """Render a circuitikz ``body`` to SVG; return ``(svg_text, latex_log)``."""
    doc = _DOC % {
        "border": border_pt,
        "ctikzset": "\n".join(rf"\ctikzset{{{s}}}" for s in (ctikzset or [])),
        "body": body,
        "dump": _anchor_dump(node_id, anchors or []),
    }
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "sym.tex").write_text(doc, encoding="utf-8")
        r = subprocess.run(
            ["latex", "-no-shell-escape", "-interaction=nonstopmode",
             "-output-directory", str(work), "sym.tex"],
            capture_output=True, text=True, cwd=work, timeout=60,
            **_tools.run_kwargs(),
        )
        if not (work / "sym.dvi").exists():
            raise RenderError("latex failed to produce a DVI", r.stdout)
        svg = work / "sym.svg"
        rs = subprocess.run(
            ["dvisvgm", "--no-fonts", str(work / "sym.dvi"), "-o", str(svg)],
            capture_output=True, text=True, cwd=work, env=_render_env(), timeout=60,
            **_tools.run_kwargs(),
        )
        if not svg.exists() or "0pt x 0pt" in rs.stderr:
            raise RenderError("dvisvgm failed (Ghostscript/LIBGS?)", r.stdout + rs.stderr)
        return svg.read_text(encoding="utf-8"), r.stdout


# Anchor name may contain spaces (logic gates use ``in 1``/``in 2``/…), so capture
# the name non-greedily up to the " = " that precedes the coordinates.
_ANCHOR_RE = re.compile(r"HVANCHOR (.+?) = (-?[\d.]+)pt\s*,\s*(-?[\d.]+)pt")

# The HVCTIKZVERSION line typeset by _DOC's probe (circuitikz's own
# \pgfcircversion macro), and a fallback on the package's log banner for
# versions that predate the macro.
_CTIKZ_VERSION_RE = re.compile(r"HVCTIKZVERSION\s+(\S+)")
_CTIKZ_BANNER_RE = re.compile(r"circuitikz[^\n]*?version\s+([0-9][\w.\-]*)",
                              re.IGNORECASE)


def circuitikz_version(log: str) -> str | None:
    """The CircuiTikZ version a compile *log* reports, or ``None``.

    Every ``_DOC`` compile typesets ``HVCTIKZVERSION <\\pgfcircversion>``; the
    package banner line is the fallback. Used to stamp ``definitions.json``
    with the version the component library was generated against."""
    m = _CTIKZ_VERSION_RE.search(log) or _CTIKZ_BANNER_RE.search(log)
    return m.group(1) if m else None


def measure_anchors(tikz_keyword: str, anchors: list[str], *, border_pt: int = 10,
                    ctikzset: list[str] | None = None) -> dict[str, tuple[float, float]]:
    """Render ``\\node[tikz_keyword] (X) ...`` and measure each anchor (GU, y-down).

    The returned offsets are relative to the node's own origin; negate-y converts
    CircuiTikZ's y-up to the canvas y-down convention.  *ctikzset* applies shape
    settings (e.g. a logic-gate ``…/height`` that must be set before the node).
    """
    body = rf"\node[{tikz_keyword}] (X) at (0,0) {{}};"
    _svg, log = render_svg(body, border_pt=border_pt, node_id="X", anchors=anchors,
                           ctikzset=ctikzset or [])
    return _parse_anchors(log)


def _parse_anchors(log: str) -> dict[str, tuple[float, float]]:
    out: dict[str, tuple[float, float]] = {}
    for name, xs, ys in _ANCHOR_RE.findall(log):
        out[name] = (round(float(xs) / TEXPT_PER_GU, 4), round(-float(ys) / TEXPT_PER_GU, 4))
    return out


# Query the saved node macros in the same render as the SVG. CircuiTikZ uses
# these lists to draw the leads. A hidden pin still has an anchor on the body,
# so testing whether an anchor exists would include hidden pins.
_MUX_PIN_DUMP = r"""
\makeatletter
\pgf@sh@ma@X
\def\hvMuxPins#1#2#3{%
  \pgf@circ@count@a=1
  \pgfmathloop
  \ifnum\pgf@circ@count@a<\numexpr#2+1\relax
    \pgf@circ@if@num@in@list#3\pgf@circ@count@a{%
      \pgfpointanchor{X}{#1pin \the\pgf@circ@count@a}%
      \typeout{HVANCHOR #1pin \the\pgf@circ@count@a\space= \the\pgf@x , \the\pgf@y}%
    }{}%
    \advance\pgf@circ@count@a by 1
  \repeatpgfmathloop
}
\hvMuxPins{l}{\NL}{\pgf@circ@Lpins@list}
\hvMuxPins{r}{\NR}{\pgf@circ@Rpins@list}
\hvMuxPins{t}{\NT}{\pgf@circ@Tpins@list}
\hvMuxPins{b}{\NB}{\pgf@circ@Bpins@list}
\typeout{HVMUXDONE}
\makeatother
"""


def render_mux_pins(body: str, *, border_pt: int, ctikzset: list[str]) -> tuple[str, str, dict]:
    """Render a muxdemux node named X and measure its visible pins in GU."""
    svg, log = render_svg(body + _MUX_PIN_DUMP, border_pt=border_pt, ctikzset=ctikzset)
    if "HVMUXDONE" not in log or any(line.startswith("!") for line in log.splitlines()):
        raise RenderError("Could not measure muxdemux pins", log)
    return svg, log, _parse_anchors(log)


#: Text boxes typeset by :func:`measure_inline_text`, as (node position, (width,
#: height, depth) in pt): an empty one for the base point, one per dimension, and an
#: empty one elsewhere to catch shapes whose text placement depends on the position.
_TEXT_PROBES = (("(0,0)", (0, 0, 0)), ("(0,0)", (20, 0, 0)), ("(0,0)", (0, 10, 0)),
                ("(0,0)", (0, 0, 10)), ("(2,1)", (0, 0, 0)))

_TEXT_POS_RE = re.compile(
    r"HVTEXT (\d+)-(\d) = " + ", ".join([r"(-?[\d.]+)pt"] * 4))


def measure_inline_text(
    nodes: dict[str, tuple[str, list[str]]],
) -> dict[str, tuple[float, float, float, float, float]]:
    r"""Measure where each node's inline ``{…}`` text is typeset.

    *nodes* maps a kind to ``(node options, ctikzset settings)``. Returns, per kind,
    ``(x, y, width, height, depth)``: the baseline-left point of empty text (GU,
    y-down, from the node position), then how far it moves right per unit of text
    width, and **up** per unit of text height and depth.

    The text's page position is recorded from a real compile. Dumping the ``text``
    anchor afterwards (:func:`measure_anchors`) misses the size terms, and is wrong
    for shapes that don't define that anchor themselves (flip-flops) or that compute
    it from settings local to the node (``ALU``). Position marks need two
    ``pdflatex`` runs; all nodes share one document.

    A shape is left out if its text moves with the node’s position in the drawing."""
    kinds = list(nodes)
    body: list[str] = []
    for i, kind in enumerate(kinds):
        options, settings = nodes[kind]
        for j, (at, (w, h, d)) in enumerate(_TEXT_PROBES):
            tag = f"{i}-{j}"
            body.append(
                r"\noindent\begin{circuitikz}"
                + "".join(rf"\ctikzset{{{s}}}" for s in settings)
                + rf"\path {at} node[inner sep=0pt]{{\pgfsys@markposition{{hvo{tag}}}}};"
                + rf"\path {at} node[{options}]{{\pgfsys@markposition{{hvt{tag}}}"
                + rf"\vrule width {w}pt height {h}pt depth {d}pt}};"
                + rf"\end{{circuitikz}}\hvreport{{{tag}}}\par")
    doc = "\n".join([
        r"\documentclass{article}\usepackage[american]{circuitikz}\makeatletter",
        r"\def\hvreport#1{\pgfsys@getposition{hvo#1}\hvo\pgfsys@getposition{hvt#1}\hvt",
        r"\ifx\hvo\relax\else\ifx\hvt\relax\else",
        r"\hvo\edef\hvo{\the\pgf@x, \the\pgf@y}\hvt",
        r"\typeout{HVTEXT #1 = \hvo, \the\pgf@x, \the\pgf@y}\fi\fi}",
        r"\begin{document}", *body, r"\end{document}"])
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "text.tex").write_text(doc, encoding="utf-8")
        for _ in range(2):
            r = subprocess.run(
                ["pdflatex", "-no-shell-escape", "-interaction=nonstopmode", "text.tex"],
                capture_output=True, text=True, errors="replace", cwd=work, timeout=300,
                **_tools.run_kwargs(),
            )
    pos: dict[tuple[int, int], tuple[float, float]] = {}
    for i, j, ox, oy, tx, ty in _TEXT_POS_RE.findall(r.stdout):
        pos[int(i), int(j)] = (float(tx) - float(ox), float(ty) - float(oy))
    out: dict[str, tuple[float, float, float, float, float]] = {}
    for i, kind in enumerate(kinds):
        if any((i, j) not in pos for j in range(len(_TEXT_PROBES))):
            continue
        (x, y), (xw, _), (_, yh), (_, yd) = (pos[i, j] for j in range(4))
        if math.dist(pos[i, 0], pos[i, 4]) > 0.1:
            continue
        # ``+ 0.0`` normalises -0.0; the ratios are exact to the pt rounding.
        out[kind] = (round(x / TEXPT_PER_GU, 3) + 0.0, round(-y / TEXPT_PER_GU, 3) + 0.0,
                     round((xw - x) / 20, 2) + 0.0, round((yh - y) / 10, 2) + 0.0,
                     round((yd - y) / 10, 2) + 0.0)
    return out


_NO_SUCH_ANCHOR = "hv__no_such_anchor__"


def discover_terminals(tikz_keyword: str, candidates: list[str], *,
                       border_pt: int = 10) -> dict[str, tuple[float, float]]:
    """Discover a shape's wireable terminals from a *candidates* anchor list.

    CircuiTikZ/pgf exposes no machine-readable terminal list: an undefined anchor
    name resolves to the shape **centre** (the fallback) rather than erroring, and
    aliases (``B``/``base``/``G``/``gate``) collapse to one point.  So we measure
    all candidates plus a sentinel, drop any that land on the sentinel's fallback
    point, and de-duplicate by position — keeping the first candidate name that
    reaches each distinct terminal.  Returns ``{anchor_name: (gu_x, gu_y)}``.

    The candidate *order* picks the canonical name per terminal (put your preferred
    names first).  Intended for offline import/discovery, not the runtime hot path.
    """
    probe = list(candidates) + [_NO_SUCH_ANCHOR]
    try:                                              # fast path: one render
        measured = measure_anchors(tikz_keyword, probe, border_pt=border_pt)
    except RenderError:                               # strict shape: probe one-by-one
        measured = {}
        for anchor in probe:
            try:
                measured.update(measure_anchors(tikz_keyword, [anchor], border_pt=border_pt))
            except RenderError:
                pass
    fallback = measured.get(_NO_SUCH_ANCHOR)
    by_pos: dict[tuple[float, float], str] = {}
    for name in candidates:                           # candidate order => canonical name
        pos = measured.get(name)
        if pos is None or pos == fallback:
            continue
        by_pos.setdefault(pos, name)
    return {name: pos for pos, name in by_pos.items()}


# ---------------------------------------------------------------------------
# SVG geometry parsing
# ---------------------------------------------------------------------------

def _tag(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _parse_matrix(transform: str | None):
    if transform:
        m = re.search(
            r"matrix\(\s*([-\d.eE]+)\s+([-\d.eE]+)\s+([-\d.eE]+)\s+"
            r"([-\d.eE]+)\s+([-\d.eE]+)\s+([-\d.eE]+)\s*\)", transform)
        if m:
            return tuple(float(v) for v in m.groups())
    return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


_CLIP_URL_RE = re.compile(r"url\(#([^)]+)\)")


def parse_geometry(svg_text: str) -> dict:
    """Parse a dvisvgm SVG into ``{viewBox, width_pt, height_pt, paths, glyphs}``."""
    root = ET.fromstring(svg_text)
    glyph_defs = {el.get("id"): el.get("d", "")
                  for el in root.iter() if _tag(el) == "path" and el.get("id")}
    # clipPath id -> its (first) path ``d``. dvisvgm clips e.g. the RF antenna's
    # wavefronts (full circles) to a wedge so only the arcs show; without honouring
    # the clip the canvas would draw whole circles. Captured per clipped path below.
    clip_defs: dict[str, str] = {}
    for cp in root.iter():
        if _tag(cp) == "clipPath" and cp.get("id"):
            d = next((g.get("d", "") for g in cp.iter() if _tag(g) == "path"), "")
            if d:
                clip_defs[cp.get("id")] = d
    paths: list[dict] = []
    glyphs: list[dict] = []

    def _clip_d(el: ET.Element, inherited_clip: str | None) -> str | None:
        ref = el.get("clip-path") or inherited_clip
        if not ref:
            return None
        m = _CLIP_URL_RE.search(ref)
        return clip_defs.get(m.group(1)) if m else None

    def walk(el: ET.Element, inherited: str | None, inherited_clip: str | None) -> None:
        for child in el:
            tag = _tag(child)
            if tag == "g":
                walk(child, child.get("transform", inherited),
                     child.get("clip-path") or inherited_clip)
            elif tag == "path":
                d = child.get("d", "")
                if child.get("id") or not re.match(r"^\s*[Mm]", d):
                    continue
                sw = child.get("stroke-width")
                entry = {
                    "d": d,
                    "stroke_width": float(sw) if sw is not None else 0.3985,
                    "fill": child.get("fill") if child.get("fill") is not None else "#000",
                    "stroke": child.get("stroke", "#000"),
                }
                # Dashed strokes (a custom component's ``dash=…``): dvisvgm emits a
                # ``stroke-dasharray`` of on/off lengths in SVG points. Capture them
                # so the canvas can reproduce the dash (built-in symbols are solid and
                # carry none).
                da = child.get("stroke-dasharray")
                if da and da.strip().lower() != "none":
                    nums = [float(x) for x in re.split(r"[,\s]+", da.strip()) if x]
                    if nums:
                        entry["dash"] = nums
                clip = _clip_d(child, inherited_clip)
                if clip:
                    entry["clip"] = clip
                paths.append(entry)
            elif tag == "use":
                ref = (child.get(_HREF) or child.get("href") or "").lstrip("#")
                d = glyph_defs.get(ref)
                if not d:
                    continue
                ux, uy = float(child.get("x", "0")), float(child.get("y", "0"))
                a, b, c, dd, e, f = _parse_matrix(child.get("transform", inherited))
                glyphs.append({"d": d, "matrix": [a, b, c, dd, a * ux + c * uy + e, b * ux + dd * uy + f],
                               "stroke_width": 0.3985})
            elif tag == "rect":
                # dvisvgm emits a TeX rule (e.g. the overline of \ctikztextnot{Q} —
                # the flip-flop's Q̄) as a <rect> with its own transform. Capture it
                # as a filled glyph (a closed rectangle path + that matrix) so the
                # canvas paints it; otherwise the bar is silently dropped.
                x, y = float(child.get("x", "0")), float(child.get("y", "0"))
                w, h = float(child.get("width", "0")), float(child.get("height", "0"))
                a, b, c, dd, e, f = _parse_matrix(child.get("transform", inherited))
                rect_d = f"M{x} {y}L{x + w} {y}L{x + w} {y + h}L{x} {y + h}Z"
                glyphs.append({"d": rect_d, "matrix": [a, b, c, dd, e, f],
                               "stroke_width": 0.3985})

    walk(root, None, None)
    return {
        "viewBox": root.get("viewBox", ""),
        "width_pt": root.get("width", ""),
        "height_pt": root.get("height", ""),
        "paths": paths,
        "glyphs": glyphs,
    }
