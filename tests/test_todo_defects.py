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


def _load_text(path, *, with_pyirena: bool):
    from unittest import mock

    from bernardyn.io.sources import TextSourceAdapter

    adapter = TextSourceAdapter()
    location = adapter.discover(path)[0]
    if with_pyirena:
        pytest.importorskip("pyirena.io")
        return adapter.load(location)
    with mock.patch.dict("sys.modules", {"pyirena.io": None}):
        return adapter.load(location)


@pytest.mark.parametrize("with_pyirena", [True, False])
def test_zero_and_negative_text_uncertainties_are_estimated(tmp_path, with_pyirena):
    """TODO Q10: through pyIrena they were kept and the curve labelled measured."""
    import numpy as np

    path = tmp_path / "zero.dat"
    path.write_text("# q I e\n0.01 100 1\n0.02 50 0\n0.03 20 -1\n0.04 10 0.5\n", encoding="utf-8")

    record = _load_text(path, with_pyirena=with_pyirena)

    np.testing.assert_allclose(record.uncertainty, [1.0, 2.5, 1.0, 0.5])
    assert record.uncertainty_kind == "partly_estimated"
    assert record.metadata["uncertainties_synthesized"] == 2


@pytest.mark.parametrize("with_pyirena", [True, False])
def test_semicolon_csv_with_decimal_commas(tmp_path, with_pyirena):
    """TODO Q10: Bernardyn's reader failed and miscounted the measured column."""
    import numpy as np

    path = tmp_path / "euro.csv"
    path.write_text("q;I;e\n0,01;100,5;1,5\n0,02;50,1;0,9\n", encoding="utf-8")

    record = _load_text(path, with_pyirena=with_pyirena)

    np.testing.assert_allclose(record.q, [0.01, 0.02])
    np.testing.assert_allclose(record.intensity, [100.5, 50.1])
    np.testing.assert_allclose(record.uncertainty, [1.5, 0.9])
    assert record.uncertainty_kind == "measured"


MCP_FIXTURE = (
    __import__("pathlib").Path(__file__).parents[1] / "testData" / "Al_Mg_Si__40C_0min_0498.h5"
)


def test_mcp_tools_return_structured_errors(qapp, tmp_path, monkeypatch):
    """TODO Q09: tools raised; an unknown graph id was a bare KeyError."""
    from shutil import copy2

    from bernardyn.mcp import tools

    if not MCP_FIXTURE.is_file():
        pytest.skip("testData fixture is not available")
    copy2(MCP_FIXTURE, tmp_path / MCP_FIXTURE.name)
    monkeypatch.setenv("BERNARDYN_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("BERNARDYN_OUTPUT_ROOT", str(tmp_path / "artifacts"))

    created = tools.run_tool(
        tools.create_plot_artifact,
        "unified_fit_residuals",
        result_path=MCP_FIXTURE.name,
        output_name="residuals",
        width_px=320,
        height_px=240,
        dpi=72,
    )
    assert created["ok"] is True and created["package_path"]

    unknown = tools.run_tool(tools.export_plot, created["package_path"], "no-such-graph")
    assert unknown["ok"] is False
    assert unknown["error_type"] == "UnknownGraphError"
    assert created["graph_id"] in unknown["error"]
    assert "bernardyn_describe_package" in unknown["hint"]

    missing = tools.run_tool(tools.inspect_data, "missing.h5")
    assert missing["ok"] is False and missing["hint"]

    recipe = tools.run_tool(tools.create_plot_artifact, "no_such_recipe", input_paths=["x"])
    assert recipe["ok"] is False and "no_such_recipe" in recipe["error"]
    assert "bernardyn_list_plot_recipes" in recipe["hint"]

    again = tools.run_tool(
        tools.create_plot_artifact,
        "unified_fit_residuals",
        result_path=MCP_FIXTURE.name,
        output_name="residuals",
    )
    assert again["ok"] is False and "overwrite=true" in again["hint"]


def test_api_diagnostics_show_readable_units(qapp, tmp_path):
    """TODO Q09: quantities read like "[[cm2/cm3]·(1/angstrom)⁴]"."""
    from bernardyn.api import PlotRequest, ScatteringInput, create_plot

    if not MCP_FIXTURE.is_file():
        pytest.skip("testData fixture is not available")
    created = create_plot(
        PlotRequest(
            recipe_id="porod",
            inputs=(ScatteringInput(MCP_FIXTURE),),
            package_path=tmp_path / "porod.bernardyn.h5",
        )
    )

    (quantity,) = created.diagnostics.quantities
    assert quantity == "Intensity·q⁴ [cm⁻¹·Å⁻⁴] vs q⁴ [Å⁻⁴]"
    assert "angstrom" not in quantity and "[[" not in quantity
