"""Draw a schematic as a clean figure straight from the canvas (spec §8.6).

The image exports normally go through ``pdflatex``. Without it, the canvas items
can draw the figure themselves: the symbols are CircuiTikZ's own outlines, and the
labels are typeset by the bundled ziamath engine.

:class:`CanvasFigure` draws a private copy of the document, so the live canvas (its
selection, hover, and edits in progress) never shows up in the figure. UI thread only.
"""

from __future__ import annotations

import copy

from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QRectF, QSize, QSizeF, Qt
from PySide6.QtGui import QImage, QPageLayout, QPageSize, QPainter, QPdfWriter, QTransform
from PySide6.QtSvg import QSvgGenerator

from app.canvas import style
from app.canvas.scene import SchematicScene
from app.canvas.style import GRID_PX
from app.preview import mathrender
from app.schematic.model import Schematic

_MM_PER_GU = 10.0                       # 1 GU is 1 cm, as in the compiled figure
_MARGIN_PX = 4 / 72.27 * 2.54 * GRID_PX  # 4 pt, the LaTeX template's border
_MAX_MASK_PX = 4000                     # longest side of the image used for cropping
_MAX_IMAGE_PX = 20000                   # longest side of an exported raster


class _FigureScene(SchematicScene):
    """A scene without the paper and grid."""

    def drawBackground(self, painter, rect) -> None:  # noqa: ANN001, N802
        pass


class CanvasFigure:
    """The figure of *schematic*, cropped to its ink.

    The document must be the one open in the app: its custom components and label
    preamble are registered globally when it is opened. ``untypeset`` lists the
    labels the built-in math engine cannot typeset fully. Raises :class:`ValueError`
    if there is nothing to draw."""

    def __init__(self, schematic: Schematic) -> None:
        with style.figure_mode(), mathrender.render_inline() as untypeset:
            self._scene = _FigureScene(copy.deepcopy(schematic))
            self._scene._rebuild_items()
            self._rect = self._ink_rect()
        self.untypeset: list[str] = list(dict.fromkeys(untypeset))

    def _ink_rect(self) -> QRectF:
        """What is actually drawn, plus the margin. Item bounding rects are too
        large (they include handles and hidden editors), so find the painted pixels."""
        rough = QRectF()
        for item in self._scene.items():
            if item.isVisible() and not item.boundingRect().isEmpty():
                rough = rough.united(item.sceneBoundingRect())
        if rough.isEmpty():
            raise ValueError("The schematic is empty.")
        rough.adjust(-GRID_PX, -GRID_PX, GRID_PX, GRID_PX)
        scale = min(2.0, _MAX_MASK_PX / max(rough.width(), rough.height()))
        mask = QImage(max(1, round(rough.width() * scale)),
                      max(1, round(rough.height() * scale)), QImage.Format_ARGB32)
        mask.fill(Qt.transparent)
        self._paint(mask, QRectF(mask.rect()), rough)
        mask = mask.convertToFormat(QImage.Format_Alpha8)
        rows = _ink_span(mask)
        if rows is None:
            raise ValueError("The schematic is empty.")
        columns = _ink_span(mask.transformed(QTransform().rotate(90)))
        return QRectF(
            rough.left() + columns[0] / scale, rough.top() + rows[0] / scale,
            (columns[1] - columns[0]) / scale, (rows[1] - rows[0]) / scale,
        ).adjusted(-_MARGIN_PX, -_MARGIN_PX, _MARGIN_PX, _MARGIN_PX)

    def _paint(self, device, target: QRectF, source: QRectF) -> None:  # noqa: ANN001
        painter = QPainter(device)
        try:
            painter.setRenderHint(QPainter.Antialiasing, True)
            with style.figure_mode():
                self._scene.render(painter, target, source, Qt.IgnoreAspectRatio)
        finally:
            painter.end()

    def _size_mm(self) -> QSizeF:
        return self._rect.size() * (_MM_PER_GU / GRID_PX)

    def to_image(self, dpi: int) -> QImage:
        """The figure on white at *dpi*, at the compiled figure's physical size."""
        size = self._size_mm() * (dpi / 25.4)
        shrink = min(1.0, _MAX_IMAGE_PX / max(size.width(), size.height()))
        image = QImage(max(1, round(size.width() * shrink)),
                       max(1, round(size.height() * shrink)), QImage.Format_RGB32)
        if image.isNull():
            raise ValueError("The figure is too large for this resolution.")
        image.fill(Qt.white)
        dots = round(dpi * shrink / 0.0254)
        self._paint(image, QRectF(image.rect()), self._rect)
        image.setDotsPerMeterX(dots)     # after painting: it would rescale the fonts
        image.setDotsPerMeterY(dots)
        return image

    def to_png(self, dpi: int) -> bytes:
        buffer = _write_buffer()
        if not self.to_image(dpi).save(buffer, "PNG"):
            raise ValueError("Could not encode the image.")
        return bytes(buffer.data())

    def to_pdf(self) -> bytes:
        """A one-page vector PDF of the figure's size."""
        buffer = _write_buffer()
        writer = QPdfWriter(buffer)
        writer.setResolution(1200)
        writer.setPageLayout(QPageLayout(
            QPageSize(self._size_mm(), QPageSize.Millimeter, "", QPageSize.ExactMatch),
            QPageLayout.Portrait, QMarginsF(0, 0, 0, 0)))
        self._paint(writer, QRectF(0, 0, writer.width(), writer.height()), self._rect)
        return bytes(buffer.data())

    def to_svg(self) -> bytes:
        """An SVG with a transparent background, like the LaTeX export's."""
        buffer = _write_buffer()
        generator = QSvgGenerator()
        generator.setOutputDevice(buffer)
        generator.setTitle("Schematic")
        generator.setDescription("Drawn by Heaviside")
        # The size attribute is size / resolution: 1270 dpi is 50 units per mm.
        generator.setResolution(1270)
        size = self._size_mm() * 50
        generator.setSize(QSize(round(size.width()), round(size.height())))
        view = QRectF(0, 0, self._rect.width(), self._rect.height())
        generator.setViewBox(view)
        self._paint(generator, view, self._rect)
        return bytes(buffer.data())


def _write_buffer() -> QBuffer:
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    return buffer


def _ink_span(mask: QImage) -> tuple[int, int] | None:
    """The first and one-past-last row of an Alpha8 *mask* with any ink."""
    stride, width = mask.bytesPerLine(), mask.width()
    data = bytes(mask.constBits())
    inked = [y for y in range(mask.height())
             if any(data[y * stride:y * stride + width])]
    return (inked[0], inked[-1] + 1) if inked else None
