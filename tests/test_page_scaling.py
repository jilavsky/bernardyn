"""One page, measured in points: the window looks like the exported image.

The 2-D renderer lays every graph out on its output page in points.  The
exported image scales that page to the output pixels and the on-screen plot
zooms it to fit the window, so text, line widths and symbols take the same
fraction of the graph in both, at any window size and any DPI.  These tests
measure that from rendered pixels.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from bernardyn.core.controller import ApplicationController
from bernardyn.core.models import Dataset

pytest.importorskip("PySide6")


def _graph(**changes):
    """A flat series with large symbols, a thick x axis and a large title."""
    controller = ApplicationController()
    graph = controller.workspace.graphs[0]
    q = np.linspace(0.05, 0.45, 5)
    controller.add_dataset(
        Dataset(q=q, intensity=np.ones_like(q), uncertainty=None, label="s"), graph_id=graph.id
    )
    graph = controller.workspace.graphs[0]
    view = graph.series[0]
    graph = replace(
        graph,
        title="HHHHHHHH",
        series=(replace(view, style=replace(view.style, line_style="none", symbol_size=20.0)),),
        x_axis=replace(graph.x_axis, log=False, thickness=3.0, grid_major=False),
        y_axis=replace(graph.y_axis, log=False, grid_major=False),
        typography=replace(graph.typography, title_size=24),
        **changes,
    )
    return graph, controller.snapshots[graph.id]


def _pixels(image):
    from bernardyn.gui._qt import QImage

    image = image.convertToFormat(QImage.Format.Format_RGB32)
    width, height = image.width(), image.height()
    data = np.frombuffer(image.constBits(), np.uint8).reshape(height, image.bytesPerLine() // 4, 4)
    return data[:, :width, :3].astype(int)  # B, G, R


def _longest_run(mask: np.ndarray) -> tuple[int, int]:
    """Length and start of the longest run of True in a 1-D mask."""
    padded = np.concatenate(([False], mask, [False])).astype(np.int8)
    edges = np.flatnonzero(np.diff(padded))
    starts, ends = edges[::2], edges[1::2]
    if not len(starts):
        return 0, -1
    best = int(np.argmax(ends - starts))
    return int(ends[best] - starts[best]), int(starts[best])


def _measure(image) -> dict[str, float]:
    """Title cap height, x-axis line width and symbol diameter / image width.

    Each measurement looks only where its feature is, so fonts that differ
    between platforms cannot leak into another feature's measurement:

    - title: the first block of dark rows from the top;
    - line: the x axis, the only line across most of the image, searched in
      the lower half (below the title); antialiased partial rows count
      partially;
    - symbol: the longest vertical run of series blue in any column, in the
      band where the flat series sits (the legend sample is above it).

    ``details`` explains the numbers in an assertion message.
    """
    pixels = _pixels(image)
    height, width = pixels.shape[:2]
    dark = pixels.mean(axis=2) < 128
    rows = np.flatnonzero(dark.any(axis=1))
    first = last = rows[0]
    while last + 1 < height and dark[last + 1].any():
        last += 1
    coverage = (1 - pixels.mean(axis=2) / 255).mean(axis=1)
    lower = coverage[height // 2 :]
    line_rows = np.flatnonzero(lower > 0.3)
    line = lower[line_rows].sum() / lower[line_rows].max() if len(line_rows) else 0.0
    blue = (pixels[..., 0] - pixels[..., 2]) > 60
    band = slice(round(0.35 * height), round(0.85 * height))
    runs = [(*_longest_run(blue[band, column]), column) for column in range(width)]
    symbol, symbol_start, symbol_column = max(runs)
    return {
        "title": (last - first + 1) / width,
        "line": line / width,
        "symbol": symbol / width,
        "details": (
            f"{width}x{height}px: title rows {first}-{last}; line rows "
            f"{(line_rows + height // 2).tolist()} coverage "
            f"{np.round(lower[line_rows], 2).tolist()}; symbol run {symbol}px at column "
            f"{symbol_column}, rows from {band.start + symbol_start}"
        ),
    }


def _screen_image(qapp, graph, snapshots, size):
    from bernardyn.renderers import Plot2DWidget

    widget = Plot2DWidget()
    widget.resize(*size)
    widget.render_graph(graph, snapshots)
    widget.settle_layout()
    image = widget.grab().toImage()
    zoom = widget.zoom
    widget.close()
    return image, zoom


def test_screen_shows_the_output_proportions_at_any_window_size(qapp):
    from bernardyn.renderers import Plot2DWidget

    graph, snapshots = _graph()
    output = Plot2DWidget(output_layout=True)
    output.render_graph(graph, snapshots)
    exported = _measure(output.capture_output_image())
    output.close()
    page_width = round(graph.width_in * 72)
    for size in ((700, 485), (1100, 762)):
        image, zoom = _screen_image(qapp, graph, snapshots, size)
        assert zoom == pytest.approx(size[0] / page_width, rel=0.01)
        screen = _measure(image)
        for name in ("title", "line", "symbol"):
            assert screen[name] == pytest.approx(exported[name], rel=0.15), (
                name,
                size,
                screen["details"],
                exported["details"],
            )


def test_exported_line_widths_are_points_at_any_dpi(qapp):
    """A 3 pt axis is 3/72 in wide: 12.5 px at 300 dpi, 6.25 px at 150 dpi."""
    from bernardyn.renderers import Plot2DWidget

    measured = {}
    for dpi in (150, 300):
        graph, snapshots = _graph(dpi=dpi, width_px=round(6.5 * dpi), height_px=round(4.5 * dpi))
        widget = Plot2DWidget(output_layout=True)
        widget.render_graph(graph, snapshots)
        image = widget.capture_output_image()
        widget.close()
        assert image.width() == round(6.5 * dpi)
        measured[dpi] = _measure(image)
        assert measured[dpi]["line"] * image.width() == pytest.approx(3 * dpi / 72, rel=0.15), (
            measured[dpi]["details"]
        )
    for name in ("title", "line", "symbol"):
        assert measured[150][name] == pytest.approx(measured[300][name], rel=0.1), (
            name,
            measured[150]["details"],
            measured[300]["details"],
        )


def test_restyling_a_zoomed_plot_keeps_sizes_in_points(qapp):
    """A style-only edit on screen must apply the zoom to the new sizes too."""
    graph, snapshots = _graph()
    from bernardyn.renderers import Plot2DWidget

    widget = Plot2DWidget()
    widget.resize(936, 648)  # zoom 2 on the 468 x 324 pt page
    widget.render_graph(graph, snapshots)
    widget.settle_layout()
    assert widget.zoom == pytest.approx(2.0, rel=0.01)
    view = graph.series[0]
    restyled = replace(
        graph,
        series=(replace(view, style=replace(view.style, line_style="solid", line_width=2.5)),),
    )
    widget.apply_graph(restyled, snapshots)
    item = widget._curve_items[view.id]
    assert item.opts["pen"].widthF() == pytest.approx(5.0, rel=0.01)
    assert item.opts["symbolSize"] == pytest.approx(40.0, rel=0.01)
    # Export scales the same sizes to the image, then the zoom comes back.
    widget.capture_output_image()
    assert item.opts["pen"].widthF() == pytest.approx(5.0, rel=0.01)
    widget.close()


def test_svg_has_the_png_proportions_and_physical_size(qapp, tmp_path):
    """SVG axes were replayed at output-DPI scale (giant tick labels)."""
    import re

    from bernardyn.gui._qt import QColor, QImage, QPainter, QSvgRenderer
    from bernardyn.renderers import Plot2DWidget

    graph, snapshots = _graph()
    widget = Plot2DWidget(output_layout=True)
    widget.render_graph(graph, snapshots)
    png = widget.capture_output_image()
    path = widget.save_image(tmp_path / "graph.svg")
    widget.close()
    text = path.read_text(encoding="utf-8")
    width_mm = float(re.search(r'<svg[^>]*\swidth="([\d.]+)mm"', text).group(1))
    assert width_mm == pytest.approx(graph.width_in * 25.4, rel=0.01)
    image = QImage(png.width(), png.height(), QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    QSvgRenderer(str(path)).render(painter)
    painter.end()
    vector, raster = _measure(image), _measure(png)
    # Qt writes cosmetic pens as non-scaling strokes, drawn in each viewer's
    # screen pixels; save_image bakes them into page coordinates instead.
    assert "non-scaling-stroke" not in text
    for name in ("title", "line", "symbol"):
        assert vector[name] == pytest.approx(raster[name], rel=0.15), (
            name,
            vector["details"],
            raster["details"],
        )


def test_output_preview_100_percent_is_the_graph_at_zoom_100(qapp):
    """Preview zoom and the graph's Zoom badge mean the same thing.

    Fit used to be the only scaled mode, and "100 %" meant actual pixels
    (300 dpi at screen pixels: 3-4x the graph at Zoom 100 %).
    """
    from bernardyn.gui._qt import QColor, QImage
    from bernardyn.gui.graph_page import OutputPreviewDialog

    image = QImage(1950, 1350, QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    dialog = OutputPreviewDialog(image, "test", dpi=300)
    dpi = dialog.logicalDpiX()
    dialog.set_mode(dialog.PHYSICAL)
    # The graph at Zoom 100 % is width_in * logical DPI wide (see the badge).
    assert dialog.image_label.width() == pytest.approx(6.5 * dpi, abs=1)
    assert dialog.zoom_percent() == pytest.approx(100)
    assert "shown at 100 %" in dialog.info.text()
    dialog.set_mode(dialog.PIXELS)
    assert dialog.zoom_percent() == pytest.approx(100 * 300 / (dpi * dialog.devicePixelRatioF()))
    dialog.set_mode(dialog.FIT)
    viewport = dialog.scroll.viewport().size()
    assert dialog.image_label.width() <= viewport.width() + 1
    assert dialog.image_label.height() <= viewport.height() + 1
    dialog.close()


def test_resizing_restyles_once_the_zoom_settles(qapp):
    """Line widths follow a window resize after a short delay, not per step."""
    import time

    from bernardyn.renderers import Plot2DWidget
    from bernardyn.renderers.plot2d import DEVICE_SCALE_DELAY_MS

    graph, snapshots = _graph()
    view = graph.series[0]
    graph = replace(
        graph,
        series=(replace(view, style=replace(view.style, line_style="solid", line_width=2.0)),),
    )
    widget = Plot2DWidget()
    widget.resize(468, 324)  # zoom 1
    widget.render_graph(graph, snapshots)
    widget.settle_layout()
    item = widget._curve_items[view.id]
    assert item.opts["pen"].widthF() == pytest.approx(2.0, rel=0.01)
    for width in (600, 750, 936):  # a drag: zoom 2 at the end
        widget.resize(width, round(width * 324 / 468))
        qapp.processEvents()
    assert widget.zoom == pytest.approx(2.0, rel=0.01)
    assert item.opts["pen"].widthF() == pytest.approx(2.0, rel=0.01)  # not yet
    deadline = time.monotonic() + 5 * DEVICE_SCALE_DELAY_MS / 1000
    while item.opts["pen"].widthF() < 3.9 and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert item.opts["pen"].widthF() == pytest.approx(4.0, rel=0.01)
    assert item.opts["symbolSize"] == pytest.approx(40.0, rel=0.01)
    widget.close()


def test_closing_during_a_resize_drops_the_pending_restyle(qapp):
    """Closing a graph within the restyle delay must not restyle dismantled axes.

    PyQtGraph sets a closed axis's label to None; the pending restyle then
    raised AttributeError in the Qt event loop (an error dialog in the app).
    """
    import time

    from bernardyn.renderers import Plot2DWidget
    from bernardyn.renderers.plot2d import DEVICE_SCALE_DELAY_MS

    graph, snapshots = _graph()
    widget = Plot2DWidget()
    widget.resize(468, 324)
    widget.render_graph(graph, snapshots)
    widget.settle_layout()
    widget.resize(936, 648)
    qapp.processEvents()
    assert widget._device_scale_timer.isActive()
    widget.close()
    assert not widget._device_scale_timer.isActive()
    widget._apply_pending_device_scale()  # a timeout already queued is harmless
    deadline = time.monotonic() + 2 * DEVICE_SCALE_DELAY_MS / 1000
    while time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)


def test_pdf_page_is_the_figure_and_tiff_keeps_the_dpi(qapp, tmp_path):
    """TODO N01: vector PDF on a page of width_in x height_in; LZW TIFF at the DPI."""
    import re

    from bernardyn.gui._qt import QImage
    from bernardyn.renderers import Plot2DWidget

    graph, snapshots = _graph()
    widget = Plot2DWidget(output_layout=True)
    widget.render_graph(graph, snapshots)
    pdf = widget.save_image(tmp_path / "graph.pdf")
    tif = widget.save_image(tmp_path / "graph.tif")
    widget.close()

    data = pdf.read_bytes()
    assert data.startswith(b"%PDF")
    box = [float(v) for v in re.search(rb"/MediaBox \[([^\]]*)\]", data).group(1).split()]
    assert box[2] == pytest.approx(graph.width_in * 72, abs=0.5)
    assert box[3] == pytest.approx(graph.width_in * 72 * graph.height_px / graph.width_px, abs=0.5)
    image = QImage(str(tif))
    assert (image.width(), image.height()) == (graph.width_px, graph.height_px)
    assert round(image.dotsPerMeterX() * 0.0254) == graph.dpi
