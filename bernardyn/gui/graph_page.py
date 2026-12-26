"""One graph tab backed by a GraphDocument and renderer."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import numpy as np

from bernardyn.core.models import GraphDocument, PlotSeries
from bernardyn.gui._qt import (
    QApplication,
    QByteArray,
    QColor,
    QDialog,
    QHBoxLayout,
    QImage,
    QLabel,
    QPainter,
    QPalette,
    QPixmap,
    QPrintDialog,
    QPrinter,
    QPushButton,
    QRect,
    QScrollArea,
    QSize,
    Qt,
    QTimer,
    QVBoxLayout,
    QWidget,
    Signal,
)
from bernardyn.io.curve_export import export_displayed_csv, export_displayed_itx
from bernardyn.renderers import (
    OpenGLPlotWidget,
    Plot2DWidget,
    RendererRegistry,
    builtin_renderers,
    opengl_available,
)
from bernardyn.renderers.plot2d import OUTPUT_LAYOUT_DPI

__all__ = [
    "GraphCanvas",
    "GraphPage",
    "OutputPreviewDialog",
    "PreviewPage",
    "print_image",
]

log = logging.getLogger(__name__)


class GraphCanvas(QWidget):
    """Canvas-coloured frame that shows a graph's output page, zoomed to fit.

    The 2-D renderer lays the graph out on its output page in points and
    zooms it uniformly to the space available, so the window always shows
    the output's proportions.  The badge reports that zoom.
    """

    RIGHT_STANDOFF_PX = 12

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._renderer = None
        self._aspect_ratio: float | None = None
        # Page size in points for a 2-D renderer (zoom badge), else None.
        self._page_points: tuple[int, int] | None = None
        self.setAutoFillBackground(True)
        self.size_badge = QLabel(self)
        self.size_badge.setStyleSheet(
            "QLabel { background: rgba(255, 255, 255, 185); color: #444; "
            "border: 1px solid rgba(80, 80, 80, 110); border-radius: 3px; "
            "padding: 2px 5px; }"
        )
        self.size_badge.setToolTip(
            "Zoom of the output page on screen. The graph is drawn exactly as it will be "
            "exported: text, lines and symbols keep their proportions at any window size. "
            "100 % is the output's physical size on this screen. The window size never "
            "changes exported images."
        )
        self.size_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.size_badge.hide()

    def set_renderer(self, renderer) -> None:
        if self._renderer is not None:
            self._renderer.hide()
        self._renderer = renderer
        if renderer is not None:
            renderer.setParent(self)
            renderer.show()
        else:
            self.size_badge.hide()
        self._layout_renderer()

    def set_graph_appearance(self, graph: GraphDocument, *, constrain_aspect: bool) -> None:
        # Plot-area-only backgrounds retain a white outer canvas, matching the
        # renderer's own canvas outside its coloured ViewBox.
        color = graph.background if graph.background_scope == "canvas" else (255, 255, 255, 255)
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor(*color))
        self.setPalette(palette)
        self._aspect_ratio = graph.width_px / graph.height_px if constrain_aspect else None
        self._page_points = Plot2DWidget.output_layout_size(graph) if constrain_aspect else None
        self._layout_renderer()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._layout_renderer()

    def _layout_renderer(self) -> None:
        if self._renderer is None:
            return
        available = self.contentsRect().adjusted(0, 0, -self.RIGHT_STANDOFF_PX, 0)
        if available.width() <= 0 or available.height() <= 0:
            return
        width, height = available.width(), available.height()
        if self._aspect_ratio is not None:
            if width / height > self._aspect_ratio:
                width = round(height * self._aspect_ratio)
            else:
                height = round(width / self._aspect_ratio)
        x = available.x() + (available.width() - width) // 2
        y = available.y() + (available.height() - height) // 2
        self._renderer.setGeometry(QRect(x, y, width, height))
        if self._page_points is not None and isinstance(self._renderer, Plot2DWidget):
            zoom = min(width / self._page_points[0], height / self._page_points[1])
            dpi = self._renderer.logicalDpiX() or 96
            self.size_badge.setText(f"Zoom {round(100 * zoom * OUTPUT_LAYOUT_DPI / dpi)} %")
        else:
            self.size_badge.setText(f"Display: {width} × {height} px")
        self.size_badge.adjustSize()
        self.size_badge.move(x + width - self.size_badge.width() - 6, y + 6)
        self.size_badge.raise_()
        self.size_badge.show()


class OutputPreviewDialog(QDialog):
    """A disposable preview of the exact output raster.

    Its zoom means the same as the graph's Zoom badge: 100 % shows the
    output's physical size on this screen (``width_in`` inches as the OS
    draws an inch), so a graph at Zoom 100 % and this preview at 100 % are
    the same size.  **Fit** scales to the window; **Actual pixels** shows one
    image pixel per screen pixel, for checking pixel detail.
    """

    FIT, PHYSICAL, PIXELS = "fit", "physical", "pixels"

    def __init__(self, image: QImage, title: str, parent=None, *, dpi: int = 300) -> None:
        super().__init__(parent)
        self._image = image
        self._dpi = dpi
        self._mode = self.FIT
        self.setWindowTitle(f"Output preview — {title}")
        self.image_label = QLabel(self)
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll = QScrollArea(self)
        self.scroll.setWidget(self.image_label)
        self.scroll.setWidgetResizable(False)
        self.info = QLabel(self)
        modes = QWidget(self)
        modes_layout = QHBoxLayout(modes)
        modes_layout.setContentsMargins(0, 0, 0, 0)
        self.mode_buttons: dict[str, QPushButton] = {}
        for mode, text, tip in (
            (self.FIT, "Fit", "Scale the image to this window"),
            (
                self.PHYSICAL,
                "100 %",
                "The output's physical size on this screen: the same size as the graph "
                "at Zoom 100 %",
            ),
            (self.PIXELS, "Actual pixels", "One image pixel per screen pixel"),
        ):
            button = QPushButton(text, modes)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setToolTip(tip)
            button.setChecked(mode == self._mode)
            button.toggled.connect(lambda checked, mode=mode: checked and self.set_mode(mode))
            modes_layout.addWidget(button)
            self.mode_buttons[mode] = button
        copy = QPushButton("Copy image", self)
        copy.clicked.connect(lambda: QApplication.clipboard().setImage(self._image))
        print_button = QPushButton("Print…", self)
        print_button.clicked.connect(self._print_image)
        close = QPushButton("Close", self)
        close.clicked.connect(self.close)
        buttons = QHBoxLayout()
        buttons.addWidget(modes)
        buttons.addStretch(1)
        buttons.addWidget(copy)
        buttons.addWidget(print_button)
        buttons.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(self.info)
        layout.addWidget(self.scroll, 1)
        layout.addLayout(buttons)
        self.resize(1050, 760)
        self._refresh_image()
        QTimer.singleShot(0, self._refresh_image)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        if self._mode == self.FIT:
            self._refresh_image()

    def set_mode(self, mode: str) -> None:
        """Show the image fitted, at physical size (100 %) or at actual pixels."""
        self._mode = mode
        self.mode_buttons[mode].setChecked(True)
        self._refresh_image()

    def _physical_width(self) -> float:
        """Logical screen pixels of the output's physical width (Zoom 100 %)."""
        return self._image.width() / self._dpi * (self.logicalDpiX() or 96)

    def _shown_width(self) -> float:
        """Logical pixels the image is shown at in the current mode."""
        image = self._image
        if self._mode == self.PHYSICAL:
            return self._physical_width()
        if self._mode == self.PIXELS:
            return image.width() / self.devicePixelRatioF()
        viewport = self.scroll.viewport().size()
        if viewport.width() <= 0 or viewport.height() <= 0:
            return image.width()
        return min(viewport.width() / image.width(), viewport.height() / image.height()) * (
            image.width()
        )

    def zoom_percent(self) -> float:
        """Shown size relative to the output's physical size, as the Zoom badge."""
        return 100.0 * self._shown_width() / self._physical_width()

    def _refresh_image(self) -> None:
        image = self._image
        ratio = self.devicePixelRatioF()
        # Scale to device pixels and tag the ratio, so the preview stays sharp
        # on high-DPI screens at the logical size the mode asks for.
        width = max(1, round(self._shown_width() * ratio))
        height = max(1, round(width * image.height() / image.width()))
        if (width, height) != (image.width(), image.height()):
            image = image.scaled(
                width,
                height,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(ratio)
        self.image_label.setPixmap(pixmap)
        self.image_label.resize(pixmap.deviceIndependentSize().toSize())
        self.info.setText(
            f"Exact output: {self._image.width()} × {self._image.height()} px "
            f"({self._image.width() / self._dpi:.3g} × {self._image.height() / self._dpi:.3g} in "
            f"at {self._dpi} dpi), shown at {round(self.zoom_percent())} %"
        )

    def _print_image(self) -> None:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        dialog = QPrintDialog(printer, self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        print_image(
            printer, self._image, self._image.width() / self._dpi, self._image.height() / self._dpi
        )


def print_image(printer: QPrinter, image, width_in: float, height_in: float) -> None:
    """Print ``image`` at ``width_in`` × ``height_in``, centred on the page.

    Text sizes are points on the physical page, so the figure is printed at
    its size (12 pt stays 1/6 inch) and only shrunk, keeping its aspect, when
    it does not fit the printable area (review 2026-12, C4).
    """
    target = printer.pageRect(QPrinter.Unit.DevicePixel)
    resolution = printer.resolution()
    size = QSize(max(1, round(width_in * resolution)), max(1, round(height_in * resolution)))
    if size.width() > target.width() or size.height() > target.height():
        size.scale(target.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
    # The painter's origin is the top-left of the printable area.
    rect = QRect(
        (round(target.width()) - size.width()) // 2,
        (round(target.height()) - size.height()) // 2,
        size.width(),
        size.height(),
    )
    painter = QPainter(printer)
    try:
        painter.drawImage(rect, image)
    finally:
        painter.end()


class GraphPage(QWidget):
    powerLawMoved = Signal(str, str, object)
    legendMoved = Signal(str, object)
    statusMessage = Signal(str)
    cursorMoved = Signal(object)

    def __init__(
        self,
        graph: GraphDocument,
        parent=None,
        *,
        renderers: RendererRegistry | None = None,
    ) -> None:
        super().__init__(parent)
        self.graph_id = graph.id
        self._graph = graph
        self._snapshots: dict[str, PlotSeries] = {}
        self.renderers = renderers or builtin_renderers()
        self.renderer = None
        self._renderer_id = ""
        self.fallback_reason: str | None = None
        self.render_warnings: list[str] = []
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.canvas = GraphCanvas(self)
        self._layout.addWidget(self.canvas)
        self._build_renderer(graph)

    def _build_renderer(self, graph: GraphDocument) -> None:
        if self.renderer is not None:
            self.canvas.set_renderer(None)
            self.renderer.deleteLater()
        self.fallback_reason = None
        try:
            if graph.renderer_id.startswith("opengl"):
                available, reason = opengl_available()
                if not available:
                    raise RuntimeError(reason)
            self.renderer = self.renderers.get(graph.renderer_id).create(self.canvas)
            self._renderer_id = graph.renderer_id
        except Exception as exc:
            log.warning("OpenGL renderer unavailable; using the 2-D fallback", exc_info=True)
            self.fallback_reason = str(exc)
            self.renderer = Plot2DWidget(self.canvas)
            self._renderer_id = graph.renderer_id
        self.canvas.set_renderer(self.renderer)
        if isinstance(self.renderer, Plot2DWidget):
            self.renderer.powerLawMoved.connect(
                lambda annotation_id, position: self.powerLawMoved.emit(
                    self.graph_id, annotation_id, position
                )
            )
            self.renderer.statusMessage.connect(self.statusMessage.emit)
            self.renderer.legendMoved.connect(
                lambda offset: self.legendMoved.emit(self.graph_id, offset)
            )
            self.renderer.cursorMoved.connect(self.cursorMoved.emit)
        self.canvas.set_graph_appearance(
            graph, constrain_aspect=isinstance(self.renderer, Plot2DWidget)
        )

    def render_graph(self, graph: GraphDocument, snapshots: Mapping[str, PlotSeries]) -> None:
        self._graph = graph
        self._snapshots = dict(snapshots)
        if graph.renderer_id != self._renderer_id:
            self._build_renderer(graph)
        rendered_snapshots = snapshots
        if graph.renderer_id.startswith("opengl") and not isinstance(
            self.renderer, OpenGLPlotWidget
        ):
            spacing = float(graph.renderer_config.get("spacing", 1.0))
            rendered_snapshots = {
                view.id: replace(snapshot, y=snapshot.y + index * spacing)
                for index, view in enumerate(graph.series)
                if (snapshot := snapshots.get(view.id)) is not None
            }
        # ``apply_graph``, never ``update``: QWidget.update is Qt's repaint
        # slot and every widget has one, so getattr would silently find it.
        refresh = getattr(self.renderer, "apply_graph", None) or self.renderer.render_graph
        refresh(graph, rendered_snapshots)
        self.canvas.set_graph_appearance(
            graph, constrain_aspect=isinstance(self.renderer, Plot2DWidget)
        )
        self.render_warnings = list(getattr(self.renderer, "render_warnings", []))

    def set_preview(self, snapshots, solid=()) -> bool:
        """Show File browser preview curves; False when this renderer cannot."""
        show = getattr(self.renderer, "set_preview", None)
        if show is None:
            return False
        show(snapshots, solid)
        return True

    def capture_preview(self) -> bytes:
        capture = getattr(self.renderer, "capture_snapshot", None)
        return capture() if capture is not None else self.renderer.capture_preview()

    def save_image(self, path: str | Path) -> Path:
        return self.renderer.save_image(path)

    def copy_to_clipboard(self) -> None:
        if hasattr(self.renderer, "copy_to_clipboard"):
            self.renderer.copy_to_clipboard()
            return
        from bernardyn.gui._qt import QApplication

        pixmap = QPixmap()
        pixmap.loadFromData(QByteArray(self.capture_preview()), "PNG")
        QApplication.clipboard().setPixmap(pixmap)

    def output_preview_image(self) -> QImage:
        capture = getattr(self.renderer, "capture_output_image", None)
        if capture is not None:
            return capture()
        image = QImage.fromData(self.capture_preview(), "PNG")
        return image.scaled(
            self._graph.width_px,
            self._graph.height_px,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

    def print_to(self, printer: QPrinter) -> None:
        """Print the full-resolution output image at its physical size."""
        image = self.output_preview_image()
        if image.isNull():
            raise OSError("could not create a printable graph image")
        print_image(printer, image, self._graph.width_in, self._graph.height_in)

    def export_csv(self, path: str | Path, uncertainty_notes=None) -> Path:
        return export_displayed_csv(
            path, self._graph, self._snapshots, uncertainty_notes=uncertainty_notes
        )

    def export_itx(self, path: str | Path, uncertainty_notes=None) -> Path:
        return export_displayed_itx(
            path, self._graph, self._snapshots, uncertainty_notes=uncertainty_notes
        )

    def renderer_data(self) -> dict[str, np.ndarray]:
        if hasattr(self.renderer, "renderer_data"):
            return self.renderer.renderer_data()
        return {}

    def current_renderer_config(self) -> dict | None:
        if not hasattr(self.renderer, "current_camera"):
            return None
        return {"camera": self.renderer.current_camera()}


class PreviewPage(QWidget):
    """Read-only preview for a package newer than this Bernardyn version."""

    def __init__(self, graph_id: str, png: bytes, parent=None) -> None:
        super().__init__(parent)
        self.graph_id = graph_id
        label = QLabel(self)
        label.setScaledContents(False)
        pixmap = QPixmap()
        pixmap.loadFromData(QByteArray(png), "PNG")
        label.setPixmap(pixmap)
        layout = QVBoxLayout(self)
        layout.addWidget(label)
