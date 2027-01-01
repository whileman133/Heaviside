"""
Tests for the QtPdf-based preview renderer (app/preview/latex.pdf_to_qimage).

These need a Qt application (QImage / QtPdf) and a real compiled PDF, so they
require pdflatex and are skipped without it. No Poppler is involved.
"""

from __future__ import annotations

import os
import re
import shutil

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets", reason="PySide6 not importable")
pytest.importorskip("PySide6.QtPdf", reason="QtPdf not available")

from PySide6.QtWidgets import QApplication  # noqa: E402

try:
    _APP = QApplication.instance() or QApplication([])
except Exception as exc:  # pragma: no cover - environment-dependent
    pytest.skip(f"Qt platform unavailable: {exc}", allow_module_level=True)

from app.codegen.circuitikz import generate  # noqa: E402
from app.preview.latex import (  # noqa: E402
    CompileError,
    build_tex,
    compile_tex,
    pdf_to_qimage,
)
from app.schematic.model import Component, Schematic  # noqa: E402


def _resistor_pdf() -> bytes:
    r = Component(id="r1", kind="R", position=(0.0, 0.0), rotation=0,
                  options="l=$R_1$", mirror=False)
    src = generate(Schematic(version="0.1", name="t", components=[r], wires=[]),
                   y_flip=True)
    return compile_tex(build_tex(src))


pytestmark = pytest.mark.skipif(
    shutil.which("pdflatex") is None, reason="requires pdflatex"
)


def test_pdf_to_qimage_renders_non_null() -> None:
    """A compiled PDF renders to a non-null QImage with sensible dimensions."""
    img = pdf_to_qimage(_resistor_pdf(), dpi=150)
    assert not img.isNull()
    assert img.width() > 10 and img.height() > 10


def test_pdf_to_qimage_dpi_scales_size() -> None:
    """Higher dpi yields a proportionally larger raster (same source page)."""
    pdf = _resistor_pdf()
    low = pdf_to_qimage(pdf, dpi=75)
    high = pdf_to_qimage(pdf, dpi=300)
    # 4x the dpi → ~4x the width (allow rounding slack).
    assert high.width() > low.width() * 3


def test_pdf_to_qimage_bad_pdf_raises() -> None:
    """Garbage input does not crash — it raises a clean error."""
    with pytest.raises((CompileError, RuntimeError)):
        pdf_to_qimage(b"not a pdf at all")


def test_line_hop_jump_crossings_compile() -> None:
    """The `jump crossing` node output (both orientations, and two crossings on
    one wire) compiles under real pdflatex — guards the anchor/rotate wiring."""
    from app.schematic.model import Wire

    wires = [
        # horizontal hopper over a vertical wire
        Wire(id="h", points=[(0.0, 1.0), (4.0, 1.0)], z_order=1),
        Wire(id="v", points=[(2.0, 0.0), (2.0, 3.0)], z_order=0),
        # vertical hopper over a horizontal wire (rotated node)
        Wire(id="vh", points=[(6.0, 0.0), (6.0, 3.0)], z_order=1),
        Wire(id="hh", points=[(5.0, 1.0), (8.0, 1.0)], z_order=0),
        # a second vertical crossing the first hopper -> two crossings on "h"
        Wire(id="v2", points=[(3.0, 0.0), (3.0, 3.0)], z_order=0),
    ]
    src = generate(Schematic(version="0.5", name="x", wires=wires),
                   y_flip=True, mark_line_hops=True)
    assert "jump crossing" in src
    pdf = compile_tex(build_tex(src))           # raises CompileError on failure
    assert pdf[:4] == b"%PDF"


# ---------------------------------------------------------------------------
# Label placement: compiled figure vs. canvas (issues #65 and #66)
# ---------------------------------------------------------------------------

_DPI = 288          # 4 px per pt
_PT_PER_GU = 72 / 2.54


def _ink_center(img, is_ink) -> tuple[float, float]:  # noqa: ANN001
    """Centre (px) of the bounding box of the pixels matching *is_ink(r, g, b)*."""
    hits = [(x, y) for y in range(img.height()) for x in range(img.width())
            if is_ink(*img.pixelColor(x, y).getRgb()[:3])]
    assert hits, "no matching ink"
    xs, ys = [x for x, _ in hits], [y for _, y in hits]
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2


def _is_red(r: int, g: int, b: int) -> bool:
    return r > 150 and g < 110 and b < 110


def _is_blue(r: int, g: int, b: int) -> bool:
    return b > 150 and r < 110 and g < 110


def _label_offset(comp: Component, *, siunitx: bool = False,
                  reference: str | None = None) -> tuple[float, float]:
    """Centre of *comp*'s (red) label in the compiled figure, in GU right of and
    below *reference* (a TikZ coordinate; by default where the component is placed)."""
    comp.label_color = "red"
    src = generate(Schematic(version="0.1", name="t", components=[comp], wires=[]),
                   y_flip=True)
    if reference is None:
        reference = re.search(r"\(-?[\d.]+,-?[\d.]+\)", src).group(0)
    end = r"\end{circuitikz}"
    # The padding keeps text outside the symbol's own bounding box on the page.
    src = src.replace(end, rf"\fill[blue] {reference} circle (1pt);"
                      rf"\path {reference} +(-2,-2) rectangle +(2,2);" + end)
    img = pdf_to_qimage(compile_tex(build_tex(src, siunitx=siunitx)), dpi=_DPI)
    (lx, ly), (rx, ry) = _ink_center(img, _is_red), _ink_center(img, _is_blue)
    px_per_gu = _PT_PER_GU * _DPI / 72
    return (lx - rx) / px_per_gu, (ly - ry) / px_per_gu


@pytest.mark.parametrize("siunitx", [False, True])
@pytest.mark.parametrize("rotation", [90, 270])
@pytest.mark.parametrize("slot", ["l", "l_", "a"])
def test_stacked_label_is_centred_beside_a_vertical_component(slot, rotation, siunitx) -> None:
    """Issue #65: a two-line label is centred on the component's axis."""
    comp = Component(id="c1", kind="capacitor", position=(0.0, 0.0), rotation=rotation,
                     options=rf"{slot}={{\shortstack{{$C_1$\\10\,nF}}}}")
    src = generate(Schematic(version="0.1", name="t", components=[comp], wires=[]),
                   y_flip=True)
    (x0, y0), (x1, y1) = [tuple(map(float, p)) for p in
                          re.findall(r"\((-?[\d.]+),(-?[\d.]+)\)", src)[:2]]
    mid = f"({(x0 + x1) / 2},{(y0 + y1) / 2})"
    dx, dy = _label_offset(comp, siunitx=siunitx, reference=mid)
    assert abs(dx) > 0.3                        # beside the body
    assert abs(dy) < 1.5 / _PT_PER_GU           # it was 8 pt too high


@pytest.mark.parametrize("kind", [
    "op amp",                    # -0.6 of the width
    "american and port", "ALU", "flipflop D", "npn",
    "adder", "vcc", "vee",       # moved vertically by the text height
    "transformer",
])
def test_inline_node_text_matches_the_compiled_figure(kind, monkeypatch) -> None:
    """Issue #66: the canvas puts inline node text where CircuiTikZ typesets it."""
    from app.canvas.scene import SchematicScene
    from app.canvas.style import GRID_PX
    from app.preview import mathrender

    def render_now(text, done):  # noqa: ANN001, ANN202
        done(mathrender.render_path(text, "latex"))

    if mathrender.render_path("U1A", "latex") is None:
        pytest.skip("canvas LaTeX rendering unavailable")
    monkeypatch.setattr(mathrender, "render_async", render_now)

    scene = SchematicScene()
    comp = scene.place_component(kind, (3.0, 3.0))
    scene.edit_component_node_text(comp.id, "U1A")
    item = scene._comp_items[comp.id]
    label = item._node_text_item
    centre = label.mapToScene(label._scaled_rect().center()) - item.scenePos()

    placed = Component(id="n1", kind=kind, position=(3.0, 3.0), rotation=0,
                       options="", node_text="U1A")
    dx, dy = _label_offset(placed)
    assert centre.x() / GRID_PX == pytest.approx(dx, abs=1 / _PT_PER_GU)
    assert centre.y() / GRID_PX == pytest.approx(dy, abs=1 / _PT_PER_GU)


@pytest.mark.parametrize("kind", ["npn", "transformer", "adder", "vcc"])
def test_inline_node_text_is_not_cropped(kind) -> None:
    """Text reaching past its symbol stays on the page, and is not moved by the
    definition that keeps it there."""
    from app.codegen.circuitikz import TEXT_BOUNDS_DEF

    comp = Component(id="n1", kind=kind, position=(0.0, 0.0), rotation=0, options="",
                     node_text="U1A $y_g$", label_color="red")
    src = generate(Schematic(version="0.1", name="t", components=[comp], wires=[]),
                   y_flip=True)
    end = r"\end{circuitikz}"
    padded = src.replace(end, r"\path (-2,-4) rectangle (4,2);" + end)

    def render(source: str):  # noqa: ANN202
        return pdf_to_qimage(compile_tex(build_tex(source)), dpi=144)

    def text_box(img) -> tuple[int, int, int, int]:  # noqa: ANN001
        """Left, top, width and height (px) of the red ink."""
        hits = [(x, y) for y in range(img.height()) for x in range(img.width())
                if (c := img.pixelColor(x, y)).red() > 150
                and c.green() < 110 and c.blue() < 110]
        assert hits, "no text on the page"
        xs, ys = zip(*hits)
        return min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1

    plain = render(padded.replace(TEXT_BOUNDS_DEF, ""))     # all text, no definition
    assert render(padded) == plain
    assert text_box(render(src))[2:] == pytest.approx(text_box(plain)[2:], abs=1)
