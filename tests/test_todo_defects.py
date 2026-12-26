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


def test_svg_cosmetic_strokes_are_baked_into_page_coordinates():
    """TODO: SVG line widths were viewer pixels (non-scaling strokes)."""
    from xml.dom import minidom

    from bernardyn.renderers.plot2d import bake_cosmetic_strokes

    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        b'<g stroke-width="2" transform="matrix(10,0,0,-5,1,90)">'
        b'<polyline vector-effect="non-scaling-stroke" points="0,0 1,2 "/>'
        b'<text x="0" y="0">label</text>'
        b'<path vector-effect="non-scaling-stroke" d="M0,0 L1,1 C1,2 2,2 2,1 Z"/>'
        b'<rect vector-effect="non-scaling-stroke" x="0" y="0" width="1" height="1"/>'
        b'<polygon points="0,0 1,0 1,1"/>'
        b"</g></svg>"
    )
    document = minidom.parseString(bake_cosmetic_strokes(svg))
    groups = document.getElementsByTagName("g")

    assert b"non-scaling-stroke" not in document.toxml().encode()
    # Runs keep their order: baked, text (transformed), baked, other (transformed).
    assert [group.getAttribute("transform") for group in groups] == [
        "",
        "matrix(10,0,0,-5,1,90)",
        "",
        "matrix(10,0,0,-5,1,90)",
    ]
    assert all(group.getAttribute("stroke-width") == "2" for group in groups)
    polyline, path, rect_path = (
        document.getElementsByTagName("polyline")[0],
        *document.getElementsByTagName("path"),
    )
    assert polyline.getAttribute("points") == "1,90 11,80"
    assert path.getAttribute("d") == "M1,90 L11,85 C11,80 21,80 21,85 Z"
    assert rect_path.getAttribute("d") == "M1,90 L11,90 L11,85 L1,85 Z"
    assert document.getElementsByTagName("text")[0].parentNode.getAttribute("transform")


GL_PROBE = """
import sys
from dataclasses import replace
import numpy as np
from bernardyn.gui._qt import QApplication, Qt
QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
app = QApplication([])
from bernardyn.core.controller import ApplicationController
from bernardyn.core.models import Dataset
from bernardyn.renderers.opengl import OpenGLPlotWidget
controller = ApplicationController()
graph = controller.workspace.graphs[0]
q = np.linspace(0.01, 0.4, 50)
for k in range(3):
    controller.add_dataset(
        Dataset(q=q, intensity=(k + 1) / q, uncertainty=None, label=f"s{k}"), graph_id=graph.id
    )
graph = replace(controller.workspace.graphs[0], renderer_id="opengl_waterfall")
widgets = []
for _ in range(2):
    widget = OpenGLPlotWidget()
    widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    widget.resize(400, 300)
    widget.show()
    widget.render_graph(graph, controller.snapshots[graph.id])
    widgets.append(widget)
for _ in range(20):
    app.processEvents()
for widget in widgets:
    image = widget.capture_output_image()
    image = image.convertToFormat(image.Format.Format_RGB32)
    pixels = np.frombuffer(image.constBits(), np.uint8).reshape(
        image.height(), image.bytesPerLine() // 4, 4
    )[:, : image.width(), :3].astype(int)
    print(int(((pixels[..., 0] - pixels[..., 2]) > 60).sum()))
"""


@pytest.mark.skipif(
    __import__("sys").platform != "darwin" or bool(__import__("os").environ.get("CI")),
    reason="needs a native OpenGL context (offscreen Qt has none); checked on macOS",
)
def test_two_3d_views_both_draw_their_lines():
    """TODO: with two OpenGL views, the second one's lines failed to draw.

    PyQtGraph compiles each item's shader once, in the first context; the app
    now shares OpenGL contexts (AA_ShareOpenGLContexts), as main() does.
    """
    import os
    import subprocess
    import sys

    environment = {key: value for key, value in os.environ.items() if key != "QT_QPA_PLATFORM"}
    result = subprocess.run(
        [sys.executable, "-c", GL_PROBE],
        capture_output=True,
        text=True,
        env=environment,
        timeout=50,
        check=False,
    )
    counts = [int(line) for line in result.stdout.split()]
    if result.returncode != 0 or len(counts) != 2:
        pytest.skip(f"no native OpenGL context: {result.stderr[-300:]}")
    assert counts[0] > 100 and counts[1] == counts[0]
    assert "Error while drawing item" not in result.stderr


def test_main_shares_opengl_contexts():
    import inspect

    from bernardyn import app

    assert "AA_ShareOpenGLContexts" in inspect.getsource(app.main)


# ------------------------------------------------------------- Q11 GUI items


@pytest.fixture
def window(qapp, monkeypatch):
    from bernardyn.gui import main_window

    for name in ("warning", "critical", "information"):
        monkeypatch.setattr(main_window.QMessageBox, name, staticmethod(lambda *args, **kw: None))
    created = main_window.MainWindow()
    yield created
    created.controller.workspace.dirty = False
    created.close()


def _wait_for_loads(qapp, window, timeout_s: float = 20.0) -> None:
    import time

    deadline = time.monotonic() + timeout_s
    while window._workers or window._load_batches:
        window.thread_pool.waitForDone(50)
        qapp.processEvents()
        assert time.monotonic() < deadline, "loading did not finish"
    qapp.processEvents()


def _text_location(path):
    from bernardyn.io.sources import ScatteringLocation

    return ScatteringLocation(path=path, adapter_id="text", display_name=path.name)


def test_import_renders_its_graph_once(qapp, window, tmp_path, monkeypatch):
    """TODO Q11: each import rendered the graph twice."""
    path = tmp_path / "one.dat"
    path.write_text("0.01 10 1\n0.02 5 0.5\n0.03 2 0.2\n", encoding="utf-8")
    rendered = []
    original = window._render_page
    monkeypatch.setattr(
        window,
        "_render_page",
        lambda page, graph: rendered.append(graph.id) or original(page, graph),
    )
    graph_id = window.controller.workspace.graphs[0].id

    window._queue_locations([_text_location(path)], graph_id, "1/A", 0.05)
    _wait_for_loads(qapp, window)

    assert len(window.controller.workspace.graph(graph_id).series) == 1
    assert rendered == [graph_id]


def test_failed_file_can_be_retried(qapp, window, tmp_path, monkeypatch):
    """TODO Q11: the load-error summary had no Retry button."""
    from bernardyn.gui import main_window

    good = tmp_path / "good.dat"
    good.write_text("0.01 10 1\n0.02 5 0.5\n", encoding="utf-8")
    late = tmp_path / "late.dat"  # missing until the user presses Retry
    reports = []

    def warning(parent, title, text, *buttons):
        reports.append((text, buttons))
        if buttons and len(reports) == 1:
            late.write_text("0.01 20 2\n0.02 9 0.9\n", encoding="utf-8")
            return main_window.QMessageBox.StandardButton.Retry
        return main_window.QMessageBox.StandardButton.Close

    monkeypatch.setattr(main_window.QMessageBox, "warning", staticmethod(warning))
    graph_id = window.controller.workspace.graphs[0].id

    window._queue_locations([_text_location(good), _text_location(late)], graph_id, "1/A", 0.05)
    _wait_for_loads(qapp, window)

    assert len(reports) == 1 and "late.dat" in reports[0][0] and reports[0][1]
    labels = [
        view.legend_label or window.controller.workspace.datasets[view.dataset_id].label
        for view in window.controller.workspace.graph(graph_id).series
    ]
    assert len(labels) == 2  # good.dat, then late.dat after Retry


def test_copy_to_new_graph_never_repeats_a_default_title(window):
    """TODO Q11: Copy/Move numbered the new graph len + 1, repeating a title."""
    from bernardyn.core.models import Dataset

    controller = window.controller
    first = controller.workspace.graphs[0]
    controller.new_graph()
    controller.new_graph()  # Scattering plot 1, 2, 3
    controller.close_graph(first.id)  # 2 and 3 remain: len + 1 would give "3" again
    assert [graph.title for graph in controller.workspace.graphs] == [
        "Scattering plot 2",
        "Scattering plot 3",
    ]
    controller.add_dataset(
        Dataset(q=[0.01, 0.02], intensity=[1.0, 2.0], label="d"),
        graph_id=controller.workspace.graphs[0].id,
    )
    assert controller.next_default_title() == "Scattering plot 4"


def test_copy_through_the_window_gets_a_new_title(window, monkeypatch):
    from bernardyn.core.models import Dataset
    from bernardyn.gui import main_window

    controller = window.controller
    first = controller.workspace.graphs[0]
    controller.new_graph()
    controller.new_graph()
    controller.close_graph(first.id)
    source = controller.workspace.graphs[0]
    controller.add_dataset(
        Dataset(q=[0.01, 0.02], intensity=[1.0, 2.0], label="d"), graph_id=source.id
    )
    controller.workspace.active_graph_id = source.id
    window._rebuild_tabs()
    window._refresh_dataset_list()
    window.dataset_list.selectAll()
    monkeypatch.setattr(
        main_window.QInputDialog,
        "getItem",
        staticmethod(lambda *args, **kw: ("Create new 2D graph", True)),
    )

    window._transfer_selected_series(move=False)

    titles = [graph.title for graph in controller.workspace.graphs]
    assert len(titles) == 3 and len(set(titles)) == 3, titles


# ------------------------------------------------- B13 reads off the GUI thread


def _recording_discover(calls, delay: float = 0.0):
    import threading
    import time

    from bernardyn.io.sources import ScatteringLocation

    def discover(path):
        calls.append((path.name, threading.current_thread() is threading.main_thread()))
        time.sleep(delay)
        return [ScatteringLocation(path=path, adapter_id="text", display_name=path.name)]

    return discover


def test_selector_reads_the_current_file_off_the_gui_thread(qapp, tmp_path):
    """TODO B13: selecting a file read it on the GUI thread."""
    from bernardyn.gui._qt import Qt
    from bernardyn.gui.dialogs import DataSelectorWidget

    for name in ("a.dat", "b.dat"):
        (tmp_path / name).write_text("0.01 1 0.1\n", encoding="utf-8")
    calls = []
    selector = DataSelectorWidget(tmp_path, _recording_discover(calls, delay=0.05))
    files = selector.file_list

    files.setCurrentItem(files.findItems("a.dat", Qt.MatchFlag.MatchExactly)[0])
    assert selector.data_status.text() == "Reading a.dat…"
    assert selector.wait_for_reads()

    assert calls == [("a.dat", False)]
    assert selector.data_list.count() == 1
    selector.close()


def test_add_reads_selected_files_off_the_gui_thread_and_can_be_cancelled(qapp, window, tmp_path):
    """TODO B13: Add read every selected file on the GUI thread."""
    for index in range(4):
        (tmp_path / f"f{index}.dat").write_text("0.01 1 0.1\n0.02 2 0.2\n", encoding="utf-8")
    calls = []
    selector = window.files_panel.selector
    selector._discover = _recording_discover(calls, delay=0.05)
    selector.set_folder(tmp_path)
    paths = sorted(tmp_path.glob("*.dat"))

    window._add_from_files_panel(paths)
    assert "Reading 4 file(s)" in window.files_panel.message.text()
    window._cancel_loading()
    selector.wait_for_reads()
    window.thread_pool.waitForDone(5000)
    qapp.processEvents()
    assert not window._current_graph().series  # cancelled before anything was added
    assert not any(on_main for _name, on_main in calls)

    window._add_from_files_panel(paths)
    selector.wait_for_reads()
    _wait_for_loads(qapp, window)
    assert len(window._current_graph().series) == 4
    assert not any(on_main for _name, on_main in calls)


def test_result_import_reads_files_off_the_gui_thread(qapp, window, tmp_path, monkeypatch):
    import threading

    from bernardyn.gui import main_window

    threads = []
    real_survey = main_window.survey_results

    def survey(paths):
        threads.append(threading.current_thread() is threading.main_thread())
        return real_survey(paths)

    monkeypatch.setattr(main_window, "survey_results", survey)
    window._import_result_selection([tmp_path / "missing.h5"], {"unified_fit": ("residuals",)})
    assert window.wait_for_jobs()
    assert threads == [False]


def test_open_data_discovers_files_off_the_gui_thread(qapp, window, tmp_path, monkeypatch):
    from bernardyn.gui import main_window

    path = tmp_path / "one.dat"
    path.write_text("0.01 1 0.1\n0.02 2 0.2\n", encoding="utf-8")
    calls = []
    window.controller.sources.discover_path = _recording_discover(calls)
    # Text data ask for the Q unit and the missing-uncertainty fraction first.
    monkeypatch.setattr(
        main_window.QInputDialog, "getItem", staticmethod(lambda *a, **k: ("1/A", True))
    )
    monkeypatch.setattr(
        main_window.QInputDialog, "getDouble", staticmethod(lambda *a, **k: (5.0, True))
    )

    window._open_data_paths([path], use_preferred=True)
    assert window.wait_for_jobs()
    _wait_for_loads(qapp, window)
    assert calls == [("one.dat", False)]
    assert len(window._current_graph().series) == 1


def test_unreadable_saved_results_are_reported_not_hidden(qapp, tmp_path):
    """TODO Q06: a results read failure showed as "No saved pyIrena results"."""
    from bernardyn.gui._qt import Qt
    from bernardyn.gui.dialogs import DataSelectorWidget

    (tmp_path / "broken.h5").write_bytes(b"not hdf5")

    def results(path):
        raise OSError("unable to open file (truncated)")

    selector = DataSelectorWidget(tmp_path, _recording_discover([]), discover_results=results)
    files = selector.file_list
    files.setCurrentItem(files.findItems("broken.h5", Qt.MatchFlag.MatchExactly)[0])
    selector.wait_for_reads()

    assert "Could not read the saved results" in selector.results_status.text()
    assert "truncated" in selector.results_status.text()
    selector.close()
