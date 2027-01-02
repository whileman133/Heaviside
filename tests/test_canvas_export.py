"""
Figures drawn from the canvas, for exports without LaTeX (app/canvas/export.py, §8.6).

Labels use the built-in ziamath engine, so nothing here needs a LaTeX install.
"""

from __future__ import annotations

import os
import re

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets", reason="PySide6 not importable")

from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

try:
    _APP = QApplication.instance() or QApplication([])
except Exception as exc:  # pragma: no cover - environment-dependent
    pytest.skip(f"Qt platform unavailable: {exc}", allow_module_level=True)

from app.canvas import style  # noqa: E402
from app.canvas.export import CanvasFigure  # noqa: E402
from app.canvas.scene import SchematicScene  # noqa: E402
from app.components.registry import REGISTRY  # noqa: E402
from app.preview import mathrender  # noqa: E402
from app.schematic.model import Schematic, Wire  # noqa: E402


@pytest.fixture(autouse=True)
def _builtin_math():
    mathrender.set_force_ziamath(True)
    yield
    mathrender.set_force_ziamath(False)
    style.set_dark(False)


def _document(kind: str = "resistor", **fields) -> Schematic:
    scene = SchematicScene()
    scene.auto_number_passives = False
    scene.place_component(kind, (3.0, 3.0))
    for name, value in fields.items():
        setattr(scene.schematic.components[-1], name, value)
    return scene.schematic


def _colored_pixels(image: QImage) -> int:
    """Pixels that are not a shade of grey."""
    rgb = image.convertToFormat(QImage.Format_RGB888)
    data, stride = bytes(rgb.constBits()), rgb.bytesPerLine()
    count = 0
    for y in range(image.height()):
        row = data[y * stride:y * stride + 3 * image.width()]
        if row[0::3] != row[1::3] or row[1::3] != row[2::3]:
            count += sum(r != g or g != b for r, g, b in zip(row[0::3], row[1::3], row[2::3]))
    return count


@pytest.mark.parametrize("dark", [False, True])
def test_no_editing_aids_for_any_component(dark) -> None:
    """Every kind exports black on white: no red pin or connection dots, and no
    dark-mode colours."""
    style.set_dark(dark)
    failures = []
    for kind in REGISTRY:
        doc = _document(kind)
        for comp in doc.components:
            if hasattr(comp, "wire_connections"):
                comp.wire_connections = True
        try:
            image = CanvasFigure(doc).to_image(72)
        except ValueError:             # draws nothing of its own (open, empty text)
            assert kind in {"open", "text_node"}, kind
            continue
        # The bench supply's own symbol has a red terminal.
        if (_colored_pixels(image) and kind != "power") or image.pixelColor(0, 0) != QColor("white"):
            failures.append(kind)
    assert failures == []
    assert style.is_dark() is dark and style.SHOW_EDIT_MARKS


def test_voltage_annotation_has_no_guide_line() -> None:
    """``open`` exports its label and signs, not the canvas's guide line."""
    label = CanvasFigure(_document("open", options="v=$v$"))
    line = CanvasFigure(_document("short"))
    # Scan the row through the terminals: solid for a wire, almost empty for open.
    def longest_run(figure: CanvasFigure) -> int:
        image = figure.to_image(150)
        return max(max(map(len, re.findall(
            "x+", "".join("x" if image.pixelColor(x, y).lightness() < 250 else " "
                          for x in range(image.width()))) or [""]))
            for y in range(image.height()))
    assert longest_run(label) < 0.25 * longest_run(line)


def test_live_canvas_state_stays_out_of_the_figure() -> None:
    """Selecting and hovering on the canvas changes nothing in the figure, and
    drawing it leaves the document and selection alone."""
    scene = SchematicScene()
    comp = scene.place_component("resistor", (3.0, 3.0))
    scene.edit_component_options(comp.id, "l=$R_1$")
    plain = CanvasFigure(scene.schematic).to_png(150)
    item = scene._comp_items[comp.id]
    item.setSelected(True)
    item._set_hovered(True)
    assert CanvasFigure(scene.schematic).to_png(150) == plain
    assert item.isSelected() and scene._comp_items[comp.id] is item


def test_png_is_cropped_at_physical_size() -> None:
    """A 2 GU resistor is 2 cm wide plus the 4 pt margins, whatever its position."""
    figure = CanvasFigure(_document())
    image = figure.to_image(254)                       # 100 px per GU
    assert image.width() == pytest.approx(200 + 2 * 14, abs=4)
    assert image.height() < 100
    assert figure.to_image(508).width() == pytest.approx(2 * image.width(), abs=2)
    assert round(image.dotsPerMeterX() * 0.0254) == 254
    assert figure.to_png(72).startswith(b"\x89PNG")


def test_pdf_and_svg_have_the_same_size() -> None:
    figure = CanvasFigure(_document(options="l=$R_1$"))
    mm = figure._size_mm()

    svg = figure.to_svg().decode()
    width, height = map(float, re.search(r'width="([\d.]+)mm" height="([\d.]+)mm"', svg).groups())
    assert (width, height) == pytest.approx((mm.width(), mm.height()), abs=0.1)
    assert "<path" in svg and "<text" not in svg       # labels are outlines

    from PySide6.QtCore import QBuffer, QByteArray
    from PySide6.QtPdf import QPdfDocument
    data = QByteArray(figure.to_pdf())
    buffer = QBuffer(data)
    buffer.open(QBuffer.ReadOnly)
    pdf = QPdfDocument()
    pdf.load(buffer)
    assert pdf.pageCount() == 1
    points = pdf.pagePointSize(0)
    assert points.width() / 72 * 25.4 == pytest.approx(mm.width(), abs=0.5)
    assert points.height() / 72 * 25.4 == pytest.approx(mm.height(), abs=0.5)


def test_empty_schematic_raises() -> None:
    with pytest.raises(ValueError, match="empty"):
        CanvasFigure(Schematic(version="0.1", name="t"))


def test_wires_and_rect_text_are_drawn() -> None:
    doc = _document("rect", rect_text="Load", line_color="blue")
    doc.wires.append(Wire(id="w", points=[(0.0, 0.0), (0.0, 9.0)]))
    figure = CanvasFigure(doc)
    assert figure._size_mm().height() == pytest.approx(90 + 2.8 + 1.6, abs=0.3)  # + end circles
    assert _colored_pixels(figure.to_image(72))        # the user's own colour is kept


@pytest.mark.parametrize(("label", "needs_latex"), [
    ("$R_1$", False), (r"10\,k$\Omega$", False), (r"$\frac{1}{s}$", False),
    (r"{\,}", False), (r"\$5", False),
    (r"\SI{10}{\kilo\ohm}", True), (r"$\myresistance$", True),
    (r"\shortstack{$C_1$\\10\,nF}", False), ("$x", True),
])
def test_labels_that_need_latex_are_reported(label, needs_latex) -> None:
    figure = CanvasFigure(_document(options=f"l={{{label}}}"))
    assert bool(figure.untypeset) is needs_latex


def test_long_rect_text_is_not_cut_off() -> None:
    """Text wider than its box overflows, as in LaTeX, and widens the crop."""
    def width(text: str) -> float:
        return CanvasFigure(_document("rect", rect_text=text))._size_mm().width()
    assert width("Overflowing") > width("x") + 5
