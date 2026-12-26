"""Tests for the small features of TODO.md section 4 (2026-12 pass)."""

from __future__ import annotations

import numpy as np
import pytest

from bernardyn.core.models import Dataset


@pytest.fixture
def window(qapp, monkeypatch):
    from bernardyn.gui import main_window

    for name in ("warning", "critical", "information"):
        monkeypatch.setattr(main_window.QMessageBox, name, staticmethod(lambda *args, **kw: None))
    created = main_window.MainWindow()
    created.resize(1200, 800)
    yield created
    created.controller.workspace.dirty = False
    created.close()


def _curve(label: str = "s", scale: float = 1.0) -> Dataset:
    q = np.geomspace(0.005, 0.5, 40)
    return Dataset(q=q, intensity=scale / q**2, uncertainty=0.05 * scale / q**2, label=label)


def _window_with_curve(window, *datasets):
    graph_id = window.controller.workspace.graphs[0].id
    for dataset in datasets or (_curve(),):
        window.controller.add_dataset(dataset, graph_id=graph_id)
    window._rebuild_tabs()
    return graph_id


def test_use_zoom_stores_the_view_as_fixed_limits(window):
    """TODO N02: a mouse zoom was lost on save/reopen and absent from exports."""
    graph_id = _window_with_curve(window)
    page = window._current_page()
    view_box = page.renderer.getPlotItem().getViewBox()
    view_box.setRange(xRange=(np.log10(0.01), np.log10(0.1)), yRange=(2, 4), padding=0)

    window._use_zoom_as_limits()

    graph = window.controller.workspace.graph(graph_id)
    assert not graph.x_axis.auto_range and not graph.y_axis.auto_range
    assert graph.x_axis.minimum == pytest.approx(0.01) and graph.x_axis.maximum == pytest.approx(
        0.1
    )
    assert graph.y_axis.minimum == pytest.approx(100) and graph.y_axis.maximum == pytest.approx(1e4)
    window.undo_stack.undo()
    assert window.controller.workspace.graph(graph_id).x_axis.auto_range
