"""Regression tests for the defects listed in TODO.md section 2 (2026-12 pass)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from bernardyn.core.models import GraphDocument


def _grid_graph(*, log_x: bool, minor: bool) -> GraphDocument:
    graph = GraphDocument()
    return replace(
        graph,
        x_axis=replace(
            graph.x_axis,
            log=log_x,
            grid_major=True,
            grid_minor=minor,
            auto_range=False,
            minimum=0.001 if log_x else 0.0,
            maximum=1.0 if log_x else 10.0,
        ),
        y_axis=replace(
            graph.y_axis,
            log=False,
            grid_major=True,
            grid_minor=minor,
            auto_range=False,
            minimum=0.0,
            maximum=10.0,
        ),
    )


@pytest.mark.parametrize("log_x", [False, True])
def test_minor_grid_lines_follow_axis_spec(qapp, log_x):
    """TODO Q02: ``AxisSpec.grid_minor`` was saved but minor lines always drew."""
    from bernardyn.gui._qt import QImage, QPainter
    from bernardyn.renderers.plot2d import Plot2DWidget

    counts = {}
    for minor in (False, True):
        widget = Plot2DWidget()
        widget.resize(640, 480)
        widget.render_graph(_grid_graph(log_x=log_x, minor=minor), {})
        widget.show()
        qapp.processEvents()
        axis = widget.getPlotItem().getAxis("bottom")
        image = QImage(640, 480, QImage.Format.Format_ARGB32)
        painter = QPainter(image)
        try:
            _axis_spec, ticks, _text = axis.generateDrawSpecs(painter)
        finally:
            painter.end()
        majors = len(axis._last_tick_levels[0][1])
        long_lines = sum(abs((end - start).y()) > 50 for _pen, start, end in ticks)
        counts[minor] = (long_lines, len(ticks), majors)
        widget.close()

    long_off, total_off, majors = counts[False]
    long_on, total_on, _ = counts[True]
    assert total_off == total_on > majors  # minor ticks are still drawn
    assert long_off == majors  # only major ticks span the plot
    assert long_on == total_on  # every tick is a grid line
