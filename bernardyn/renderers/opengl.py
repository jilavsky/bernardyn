"""Isolated PyQtGraph OpenGL waterfall and surface renderer."""

from __future__ import annotations

import logging
import math
import os
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

import numpy as np

from bernardyn.core.models import GraphDocument, PlotSeries
from bernardyn.gui._qt import (
    QBuffer,
    QByteArray,
    QColor,
    QImage,
    QImageWriter,
    QIODevice,
    QLabel,
    QMatrix4x4,
    Qt,
    QVBoxLayout,
    QWidget,
)

__all__ = [
    "BOX_X",
    "BOX_Z",
    "OpenGLPlotWidget",
    "opengl_available",
]

log = logging.getLogger(__name__)

#: Size of the box the data are drawn in, in scene units: X (Q) spans
#: -BOX_X/2 … BOX_X/2 over the grid and Z (intensity) 0 … BOX_Z along the
#: axis item, whatever the data units.  Raw plot coordinates (a curve 10⁴
#: tall and 0.3 wide on linear axes) put the data outside a camera at
#: distance 40 (review 2026-12, M19).  ``renderer_data`` keeps plot units.
BOX_X = 20.0
BOX_Z = 10.0


_OPENGL_CONTEXT_PROBE = """
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from pyqtgraph import opengl as gl

app = QApplication([])
view = gl.GLViewWidget()
view.resize(16, 16)
view.show()

def finish():
    context = view.context()
    ready = bool(view.isValid() and context is not None and context.isValid())
    print("BERNARDYN_OPENGL_READY" if ready else "BERNARDYN_OPENGL_UNAVAILABLE")
    app.exit(0 if ready else 1)

QTimer.singleShot(100, finish)
raise SystemExit(app.exec())
"""


@lru_cache(maxsize=1)
def _opengl_context_available() -> tuple[bool, str]:
    """Probe the actual Qt OpenGL widget in a disposable child process.

    A missing GLX framebuffer configuration can make Qt abort the whole
    process while it creates a ``QOpenGLWidget``.  That cannot be caught by a
    Python ``try`` block, so deliberately exercise the same widget in a short
    lived child process before creating one in Bernardyn itself.
    """
    try:
        probe = subprocess.run(
            [sys.executable, "-c", _OPENGL_CONTEXT_PROBE],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, "OpenGL context check timed out"
    except OSError as exc:
        return False, f"could not run OpenGL context check: {exc}"

    if probe.returncode == 0 and "BERNARDYN_OPENGL_READY" in probe.stdout:
        return True, "PyOpenGL, PyQtGraph, and a Qt OpenGL context are available"

    detail = " ".join(
        line.strip()
        for line in probe.stderr.splitlines()
        if line.strip() and not line.startswith("QStandardPaths")
    )
    if detail:
        detail = f" ({detail[-500:]})"
    return False, "Qt could not create a usable OpenGL/GLX context" + detail


def opengl_available() -> tuple[bool, str]:
    try:
        import OpenGL  # noqa: F401
        import pyqtgraph.opengl  # noqa: F401
    except Exception as exc:
        return False, str(exc)
    return _opengl_context_available()


def _projection_view_class(gl):
    class ProjectionView(gl.GLViewWidget):
        projection_mode = "perspective"

        def projectionMatrix(self, region, viewport):  # noqa: N802 - Qt API name
            if self.projection_mode != "orthographic":
                return super().projectionMatrix(region, viewport)
            x0, y0, width, height = viewport
            distance = float(self.opts["distance"])
            half_width = distance * math.tan(0.5 * math.radians(float(self.opts["fov"])))
            half_height = half_width * height / width
            left = half_width * ((region[0] - x0) * (2.0 / width) - 1)
            right = half_width * ((region[0] + region[2] - x0) * (2.0 / width) - 1)
            bottom = half_height * ((region[1] - y0) * (2.0 / height) - 1)
            top = half_height * ((region[1] + region[3] - y0) * (2.0 / height) - 1)
            matrix = QMatrix4x4()
            matrix.ortho(left, right, bottom, top, -distance * 1000, distance * 1000)
            return matrix

    return ProjectionView


class OpenGLPlotWidget(QWidget):
    renderer_id = "opengl"

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        from pyqtgraph import opengl as gl

        self._gl = gl
        self.view = _projection_view_class(gl)(self)
        self.caption = QLabel(self)
        self.caption.setStyleSheet("font-weight: bold; padding: 4px")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.caption)
        layout.addWidget(self.view, 1)
        self._items: list[object] = []
        self._graph: GraphDocument | None = None
        self._snapshots: dict[str, PlotSeries] = {}
        self._renderer_data: dict[str, np.ndarray] = {}
        self.render_warnings: list[str] = []

    def render_graph(self, graph: GraphDocument, snapshots: Mapping[str, PlotSeries]) -> None:
        self._graph = graph
        self._snapshots = dict(snapshots)
        # The 3D renderers draw no annotations.  Say so rather than dropping
        # them without a word: a missing label otherwise looks like a bug in
        # the annotation itself.
        self.render_warnings = (
            [
                f"{len(graph.annotations)} annotation(s) are not drawn by the "
                f"3D renderer; switch the graph to the 2D plot to see them"
            ]
            if graph.annotations
            else []
        )
        for item in self._items:
            try:
                self.view.removeItem(item)
            except (RuntimeError, ValueError):
                pass
        self._items.clear()
        self._renderer_data.clear()
        self.caption.setText(graph.title)
        # pg.mkColor reads a tuple as 0-255 channels: the former 0-1 floats
        # made every 3-D background (nearly) black.
        self.view.setBackgroundColor(QColor(*graph.background[:3]))
        camera = graph.renderer_config.get("camera", {})
        self.view.projection_mode = str(graph.renderer_config.get("projection", "perspective"))
        self.view.setCameraPosition(
            distance=float(camera.get("distance", 40.0)),
            elevation=float(camera.get("elevation", 25.0)),
            azimuth=float(camera.get("azimuth", -45.0)),
        )
        # These are plain strings from a combo box, never enum members, so
        # they are compared with == and are not exposed to the str-enum trap
        # documented above AnnotationKind in core/models.py.  An unrecognised
        # value still silently drew a waterfall, so report it instead.
        mode = graph.renderer_config.get(
            "mode", "surface" if graph.renderer_id == "opengl_surface" else "waterfall"
        )
        if mode not in ("surface", "waterfall"):
            message = f"Unknown 3D mode {mode!r}; drawing a waterfall instead"
            log.warning(message)
            self.render_warnings.append(message)
        visible = [
            (view, snapshots[view.id])
            for view in graph.series
            if view.visible and view.id in snapshots and len(snapshots[view.id].x)
        ]
        if mode == "surface" and len(visible) >= 2:
            self._render_surface(graph, visible)
        else:
            if mode == "surface" and visible:
                self.render_warnings.append(
                    "A 3D surface needs at least two visible curves; drawing a waterfall instead"
                )
            self._render_waterfall(graph, visible)
        if bool(graph.renderer_config.get("show_grid", True)):
            self._add_axes(len(visible), graph.x_axis.color)

    # Deliberately not named ``update``: that is Qt's own repaint slot.
    apply_graph = render_graph

    def _display_coordinates(
        self, graph: GraphDocument, snapshot: PlotSeries
    ) -> tuple[np.ndarray, np.ndarray]:
        x = np.asarray(snapshot.x)
        z = np.asarray(snapshot.y)
        normalization = graph.renderer_config.get("normalization", "none")
        if normalization == "maximum":
            maximum = np.nanmax(np.abs(z))
            if maximum > 0:
                z = z / maximum
        elif normalization == "area" and len(x) > 1:
            order = np.argsort(x)
            area = abs(np.trapezoid(z[order], x[order]))
            if area > 0:
                z = z / area
        x = np.log10(x) if graph.x_axis.log else x
        z = np.log10(z) if graph.y_axis.log else z
        return x, z

    @staticmethod
    def _box_mapping(coordinates) -> tuple:
        """Functions taking plot X and Z to the drawing box (see ``BOX_X``)."""

        def mapping(values: list[np.ndarray], low_box: float, high_box: float):
            finite = [value[np.isfinite(value)] for value in values]
            finite = [value for value in finite if len(value)]
            if not finite:
                return lambda value: value
            low = min(float(np.min(value)) for value in finite)
            high = max(float(np.max(value)) for value in finite)
            if not high > low:
                middle = 0.5 * (low_box + high_box)
                return lambda value: np.asarray(value, dtype=float) - low + middle
            scale = (high_box - low_box) / (high - low)
            return lambda value: (np.asarray(value, dtype=float) - low) * scale + low_box

        x_map = mapping([x for x, _ in coordinates], -BOX_X / 2, BOX_X / 2)
        z_map = mapping([z for _, z in coordinates], 0.0, BOX_Z)
        return x_map, z_map

    @staticmethod
    def _series_positions(graph: GraphDocument, visible) -> np.ndarray:
        spacing = float(graph.renderer_config.get("spacing", 1.0))
        configured = graph.renderer_config.get("series_positions", {})
        return np.asarray(
            [
                float(configured.get(view.id, index)) * spacing
                for index, (view, _) in enumerate(visible)
            ],
            dtype=float,
        )

    def _render_waterfall(self, graph, visible) -> None:
        series_positions = self._series_positions(graph, visible)
        coordinates = [self._display_coordinates(graph, snapshot) for _, snapshot in visible]
        x_map, z_map = self._box_mapping(coordinates)
        y_center = float(np.mean(series_positions)) if len(series_positions) else 0.0
        positions: list[np.ndarray] = []
        for series_position, (series_view, _), (x, z) in zip(
            series_positions, visible, coordinates, strict=True
        ):
            pos = np.column_stack((x, np.full_like(x, series_position), z))
            drawn = np.column_stack(
                (x_map(x), np.full_like(x, series_position - y_center), z_map(z))
            )
            rgba = tuple(channel / 255 for channel in series_view.style.color)
            rgba = (*rgba[:3], rgba[3] * series_view.style.opacity)
            item = self._gl.GLLinePlotItem(
                pos=drawn,
                color=rgba,
                width=max(1.0, series_view.style.line_width),
                antialias=True,
                mode="line_strip",
            )
            self.view.addItem(item)
            self._items.append(item)
            positions.append(pos)
        if positions:
            self._renderer_data["waterfall_positions"] = np.concatenate(positions)
            self._renderer_data["waterfall_lengths"] = np.asarray(
                [len(value) for value in positions], dtype=np.int64
            )
            self._renderer_data["series_axis"] = series_positions

    def _render_surface(self, graph, visible) -> None:
        coordinates = [self._display_coordinates(graph, snapshot) for _, snapshot in visible]
        lower = max(np.nanmin(x) for x, _ in coordinates)
        upper = min(np.nanmax(x) for x, _ in coordinates)
        if not np.isfinite(lower) or not np.isfinite(upper) or lower >= upper:
            self.render_warnings.append(
                "The curves share no common Q range for a 3D surface; drawing a waterfall instead"
            )
            self._render_waterfall(graph, visible)
            return
        samples = max(16, min(4096, int(graph.renderer_config.get("surface_samples", 512))))
        grid = np.linspace(lower, upper, samples)
        rows: list[np.ndarray] = []
        for x, z in coordinates:
            order = np.argsort(x)
            unique_x, unique_indices = np.unique(x[order], return_index=True)
            unique_z = z[order][unique_indices]
            rows.append(np.interp(grid, unique_x, unique_z))
        y = self._series_positions(graph, visible)
        surface = np.asarray(rows).T
        x_map, z_map = self._box_mapping([(grid, surface)])
        y_center = float(np.mean(y)) if len(y) else 0.0
        colors = np.empty((*surface.shape, 4), dtype=float)
        for column, (series_view, _) in enumerate(visible):
            rgba = np.asarray(series_view.style.color, dtype=float) / 255.0
            rgba[3] *= series_view.style.opacity
            colors[:, column, :] = rgba
        item = self._gl.GLSurfacePlotItem(
            x=x_map(grid),
            y=y - y_center,
            z=z_map(surface),
            # Flattened per vertex: PyQtGraph 0.14 documents (len(x), len(y),
            # 4) but hands the array to MeshData unflattened, and every
            # surface failed with an IndexError while painting.
            colors=colors.reshape(-1, 4),
            smooth=False,
            computeNormals=False,
        )
        item.setGLOptions("translucent" if np.any(colors[..., 3] < 1) else "opaque")
        self.view.addItem(item)
        self._items.append(item)
        self._renderer_data.update(
            surface_x=grid,
            surface_y=y,
            surface_z=surface,
            surface_colors=colors,
        )

    def _add_axes(self, count: int, color=(30, 30, 30, 255)) -> None:
        grid = self._gl.GLGridItem()
        grid.setSize(x=BOX_X, y=max(10, count * 2), z=1)
        # The axis colour, faint: PyQtGraph's default grid is white, which
        # vanished on the (default) white background.
        grid.setColor(QColor(*color[:3], 90))
        self.view.addItem(grid)
        self._items.append(grid)
        axis = self._gl.GLAxisItem()
        axis.setSize(x=BOX_X / 2, y=max(5, count), z=BOX_Z)
        self.view.addItem(axis)
        self._items.append(axis)

    def capture_output_image(self, width: int | None = None) -> QImage:
        """The scene at the document's pixel size (or ``width`` with its aspect).

        The view is resized to the output size while grabbing, and the grab
        (twice the size on a Retina display) is scaled to the exact pixels,
        so exports, previews and clipboard copies have the document's size
        and aspect ratio rather than the window's (review 2026-12, M19).
        """
        graph = self._graph
        image_width = width or (graph.width_px if graph else 1600)
        image_height = (
            max(1, round(image_width * graph.height_px / graph.width_px)) if graph else 1000
        )
        ratio = self.view.devicePixelRatioF() or 1.0
        old_size = self.view.size()
        self.view.resize(max(1, round(image_width / ratio)), max(1, round(image_height / ratio)))
        try:
            image = self.view.grabFramebuffer()
        finally:
            self.view.resize(old_size)
        if image.isNull():
            return image
        if (image.width(), image.height()) != (image_width, image_height):
            image = image.scaled(
                image_width,
                image_height,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        return image

    def capture_preview(self, width: int = 1600) -> bytes:
        image = self.capture_output_image(width)
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        return bytes(data)

    capture_snapshot = capture_preview

    def save_image(self, path: str | Path, width: int | None = None) -> Path:
        """Write the output image atomically, like the 2-D renderer."""
        destination = Path(path)
        if not destination.parent.is_dir():
            raise FileNotFoundError(f"output directory does not exist: {destination.parent}")
        image = self.capture_output_image(width)
        if image.isNull():
            raise OSError(f"could not save OpenGL image to {destination}")
        if self._graph is None:
            dpi = 300.0
        else:
            dpi = image.width() / self._graph.width_in
        image.setDotsPerMeterX(round(dpi / 0.0254))
        image.setDotsPerMeterY(round(dpi / 0.0254))
        image_format = destination.suffix.lstrip(".").upper() or "PNG"
        if image_format in {"SVG", "PDF"}:
            raise ValueError("3-D graphs are exported as PNG, JPEG or TIFF, not SVG or PDF")
        handle = tempfile.NamedTemporaryFile(
            prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent, delete=False
        )
        temporary = Path(handle.name)
        handle.close()
        try:
            quality = 95 if image_format in {"JPG", "JPEG"} else -1
            if image_format in {"TIF", "TIFF"}:
                writer = QImageWriter(str(temporary), b"tiff")
                writer.setCompression(1)  # LZW, as the 2-D renderer
                written = writer.write(image)
                del writer
            else:
                written = image.save(str(temporary), image_format, quality)
            if not written:
                raise OSError(f"could not save OpenGL image to {destination}")
            os.replace(temporary, destination)
        except Exception:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return destination

    def renderer_data(self) -> dict[str, np.ndarray]:
        return dict(self._renderer_data)

    def current_camera(self) -> dict[str, float]:
        return {
            "distance": float(self.view.opts["distance"]),
            "elevation": float(self.view.opts["elevation"]),
            "azimuth": float(self.view.opts["azimuth"]),
        }
