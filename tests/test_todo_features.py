"""Tests for the small features of TODO.md section 4 (2026-12 pass)."""

from __future__ import annotations

from pathlib import Path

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


def _saved_package(tmp_path, name="ws.bernardyn.h5"):
    from bernardyn.core.controller import ApplicationController

    controller = ApplicationController()
    controller.add_dataset(_curve(), graph_id=controller.workspace.graphs[0].id)
    return controller.save(tmp_path / name)


def test_is_package_reads_the_format_attribute(tmp_path):
    import h5py

    from bernardyn.io.container import is_package

    package = _saved_package(tmp_path)
    data = tmp_path / "data.h5"
    with h5py.File(data, "w") as handle:
        handle["q"] = [1.0, 2.0]
    (tmp_path / "broken.h5").write_bytes(b"not hdf5")
    assert is_package(package)
    assert not is_package(data)
    assert not is_package(tmp_path / "broken.h5")
    assert not is_package(tmp_path / "missing.h5")


def test_dropped_package_opens_in_a_pristine_window_else_a_new_one(window, tmp_path):
    """TODO N03: a package dropped on the window opens as a workspace."""
    package = _saved_package(tmp_path)
    requested = []
    window.openWorkspaceRequested.connect(requested.append)

    window._dropped_data_paths([package])
    assert window.workspace_path == package.resolve()
    assert not requested

    window.controller.workspace.dirty = True  # no longer pristine
    other = _saved_package(tmp_path, "other.bernardyn.h5")
    window._dropped_data_paths([other])
    assert requested == [other]
    assert window.workspace_path == package.resolve()


def test_command_line_package_opens_instead_of_the_last_workspace(qapp, tmp_path, monkeypatch):
    from bernardyn.app import WorkspaceWindowManager
    from bernardyn.gui import main_window

    for name in ("warning", "critical", "information"):
        monkeypatch.setattr(main_window.QMessageBox, name, staticmethod(lambda *a, **k: None))
    package = _saved_package(tmp_path)
    manager = WorkspaceWindowManager()
    first = manager.new_window()
    restored = []
    monkeypatch.setattr(first, "restore_last_workspace", lambda: restored.append(True))

    manager.open_files([str(package)])
    manager.restore_last_workspace(first)

    assert first.workspace_path == package.resolve()
    assert restored == []  # the last workspace is not reopened over it
    manager.open_files([str(package)])  # already open: same window, no new one
    assert len(manager.windows) == 1
    for created in list(manager.windows):
        created.controller.workspace.dirty = False
        created.close()


def test_cursor_readout_names_the_nearest_point(window):
    """TODO N04: cursor X/Y and the nearest point's series, row and uncertainty."""
    import pyqtgraph as pg

    _window_with_curve(window, _curve("sampleA"))
    window.show()
    page = window._current_page()
    renderer = page.renderer
    view_box = renderer.getPlotItem().getViewBox()
    snapshot = next(iter(renderer._snapshots.values()))
    row = 10
    at_point = view_box.mapViewToScene(
        pg.Point(np.log10(snapshot.x[row]), np.log10(snapshot.y[row]))
    )

    text = renderer.cursor_readout(at_point)

    assert text.startswith("X = ")
    assert f"sampleA, row {row}:" in text
    assert "±" in text and "Å⁻¹" in text
    outside = view_box.sceneBoundingRect().topLeft() - pg.Point(5, 5)
    assert renderer.cursor_readout(outside) is None
    renderer.cursorMoved.emit(text)
    assert window.cursor_indicator.text() == text


def test_tick_label_styles_per_axis(qapp):
    """TODO N05: 10ⁿ on log axes, a common ×10ⁿ on linear axes, or plain numbers."""
    from dataclasses import replace

    from bernardyn.core.models import GraphDocument
    from bernardyn.renderers.plot2d import Plot2DWidget

    graph = GraphDocument()
    graph = replace(
        graph,
        x_axis=replace(
            graph.x_axis,
            log=True,
            auto_range=False,
            minimum=0.001,
            maximum=1.0,
            tick_labels="power",
        ),
        y_axis=replace(
            graph.y_axis,
            log=False,
            auto_range=False,
            minimum=0.0,
            maximum=50000.0,
            tick_labels="power",
        ),
    )
    widget = Plot2DWidget()
    widget.resize(640, 480)
    widget.render_graph(graph, {})
    x_axis = widget.getPlotItem().getAxis("bottom")
    y_axis = widget.getPlotItem().getAxis("left")

    assert x_axis.logTickStrings([-2.0, -1.0, 0.0], 1.0, 1.0) == ["10⁻²", "10⁻¹", "10⁰"]
    assert y_axis._common_exponent == 4
    assert "×10⁴" in y_axis.labelString()
    assert y_axis.tickStrings([0.0, 10000.0, 20000.0], 1.0, 10000.0) == ["0", "1", "2"]

    plain = replace(
        graph,
        x_axis=replace(graph.x_axis, tick_labels="plain"),
        y_axis=replace(graph.y_axis, tick_labels="plain"),
    )
    widget.render_graph(plain, {})
    assert x_axis.logTickStrings([-3.0, 0.0, 4.0], 1.0, 1.0) == ["0.001", "1", "10000"]
    assert y_axis.tickStrings([0.0, 20000.0], 1.0, 20000.0) == ["0", "20000"]
    assert "×10" not in y_axis.labelString()
    auto = replace(graph, x_axis=replace(graph.x_axis, tick_labels="something-newer"))
    widget.render_graph(auto, {})
    assert x_axis.tick_style == "auto"
    widget.close()


def test_inspector_tick_style_edits_the_axis(window):
    graph_id = _window_with_curve(window)
    inspector = window.inspector
    inspector.y_tick_style.setCurrentIndex(inspector.y_tick_style.findData("plain"))
    graph = window.controller.workspace.graph(graph_id)
    assert graph.y_axis.tick_labels == "plain"
    assert graph.x_axis.tick_labels == "auto"


def test_edits_apply_to_all_selected_series_as_one_undo_step(window):
    """TODO N06: style, multiplier, offset and range for every selected series."""
    from dataclasses import replace

    graph_id = _window_with_curve(window, _curve("a"), _curve("b", 2.0), _curve("c", 3.0))
    controller = window.controller
    graph = controller.workspace.graph(graph_id)
    # Different symbols, which a line-width edit must keep.
    styled = [
        replace(view, style=replace(view.style, symbol=symbol))
        for view, symbol in zip(graph.series, ("o", "s", "t"), strict=True)
    ]
    controller.update_graph(graph.replace_series(styled))
    window._sync_inspector()
    inspector = window.inspector
    window._refresh_dataset_list()
    window.dataset_list.selectAll()
    assert "3 series selected" in inspector.mixed_note.text()
    assert "symbol" in inspector.mixed_note.text()
    steps = window.undo_stack.count()

    inspector.line_width.setValue(4.0)
    inspector._finish_live_edit(inspector._edit_style)
    graph = controller.workspace.graph(graph_id)
    assert [view.style.line_width for view in graph.series] == [4.0, 4.0, 4.0]
    assert [view.style.symbol for view in graph.series] == ["o", "s", "t"]
    assert window.undo_stack.count() == steps + 1

    inspector.multiplier.setValue(10.0)
    inspector._finish_live_edit(inspector._edit_series_transform)
    inspector.q_min.setText("0.01")
    inspector.q_min.editingFinished.emit()
    graph = controller.workspace.graph(graph_id)
    assert [view.multiplier for view in graph.series] == [10.0, 10.0, 10.0]
    assert [view.q_range[0] for view in graph.series] == [0.01, 0.01, 0.01]
    assert all(view.q_range[1] is None for view in graph.series)

    window.undo_stack.undo()  # the Q range, for all three at once
    graph = controller.workspace.graph(graph_id)
    assert all(view.q_range[0] is None for view in graph.series)


def test_view_parameters_show_value_unit_origin_and_can_be_edited(window):
    """TODO N07: I₀ and Rg per series in the inspector, with unit and origin."""
    from dataclasses import replace

    dataset = _curve("gel")
    dataset = replace(
        dataset,
        metadata={"I0": 50.0, "Rg": 25.0, "pyirena_simple_fit": {"model": "Guinier"}},
    )
    graph_id = _window_with_curve(window, dataset)
    window.controller.set_transform(graph_id, "dimensionless_kratky", {"I0": 50.0, "Rg": 25.0})
    window._rebuild_tabs()
    inspector = window.inspector

    details = {
        d.id: d
        for d in window.controller.view_parameter_details(
            graph_id, window.controller.workspace.graph(graph_id).series[0].id
        )
    }
    assert details["I0"].value == 50.0 and details["I0"].unit == "1/cm"
    assert details["Rg"].unit == "angstrom"
    assert details["Rg"].origin == "pyIrena Simple Fits Guinier result"
    assert not inspector.parameters_box.isHidden()
    assert set(inspector._parameter_inputs) == {"I0", "Rg"}

    box = inspector._parameter_inputs["Rg"]
    box.setValue(30.0)
    box.editingFinished.emit()
    view = window.controller.workspace.graph(graph_id).series[0]
    assert view.transform_parameters["Rg"] == 30.0
    rg = next(
        d for d in window.controller.view_parameter_details(graph_id, view.id) if d.id == "Rg"
    )
    assert rg.origin == "entered"


def test_dragged_legend_place_is_kept(window, qapp):
    """TODO N08: the legend's dragged position is stored and used again."""
    from dataclasses import replace

    graph_id = _window_with_curve(window)
    window.show()
    qapp.processEvents()
    renderer = window._current_page().renderer
    graph = window.controller.workspace.graph(graph_id)
    placed = replace(graph, legend=replace(graph.legend, offset=(40.0, -30.0)))
    window.controller.update_graph(placed)
    window._render_graph(graph_id)
    qapp.processEvents()
    assert renderer._legend_offset(renderer._legend) == pytest.approx((40.0, -30.0), abs=0.2)

    moved = []
    renderer.legendMoved.connect(moved.append)

    class Finished:
        def isFinish(self):
            return True

        def button(self):
            return None

    renderer._legend.mouseDragEvent(Finished())
    assert moved and moved[0] == pytest.approx((40.0, -30.0), abs=0.2)
    window._move_legend(graph_id, (60.0, 20.0))
    assert window.controller.workspace.graph(graph_id).legend.offset == (60.0, 20.0)
    window.undo_stack.undo()
    assert window.controller.workspace.graph(graph_id).legend.offset == (40.0, -30.0)


def test_legend_offset_survives_save_and_old_documents_open(tmp_path):
    from bernardyn.core.models import GraphDocument, LegendSpec

    graph = GraphDocument()
    data = graph.to_dict()
    assert data["legend"]["offset"] is None
    data["legend"]["offset"] = [12.5, -7]
    assert GraphDocument.from_dict(data).legend.offset == (12.5, -7.0)
    del data["legend"]["offset"]  # a document from before the field existed
    assert GraphDocument.from_dict(data).legend.offset is None
    assert LegendSpec(offset=(float("nan"), 1)).offset is None


def test_open_symbols_and_more_shapes(window, qapp):
    """TODO N09: open symbols (outline only) and more shapes."""
    from dataclasses import replace

    from bernardyn.gui._qt import Qt

    graph_id = _window_with_curve(window)
    inspector = window.inspector
    assert inspector.symbol.findData("star") >= 0 and inspector.symbol.findData("x") >= 0
    assert inspector.symbol.findData("t1") >= 0
    inspector.symbol.setCurrentIndex(inspector.symbol.findData("star"))
    inspector.symbol_filled.setChecked(False)
    style = window.controller.workspace.graph(graph_id).series[0].style
    assert style.symbol == "star" and style.symbol_filled is False
    item = next(iter(window._current_page().renderer._curve_items.values()))
    assert item.opts["symbol"] == "star"
    assert item.opts["symbolBrush"].style() == Qt.BrushStyle.NoBrush
    graph = window.controller.workspace.graph(graph_id)
    data = graph.to_dict()
    del data["series"][0]["style"]["symbol_filled"]  # an older document
    assert replace(graph).series[0].style.symbol_filled is False
    from bernardyn.core.models import GraphDocument

    assert GraphDocument.from_dict(data).series[0].style.symbol_filled is True


def test_api_cli_per_input_q_unit_error_fraction_and_csv(qapp, tmp_path, capsys):
    """TODO N10: q_unit/error_fraction per input, bernardyn-plot --version, CSV output."""
    from bernardyn import __version__
    from bernardyn.api import PlotRequest, ScatteringInput, create_plot
    from bernardyn.cli import main

    first = tmp_path / "nm.dat"
    second = tmp_path / "a.dat"
    first.write_text("0.1 10\n0.2 5\n", encoding="utf-8")  # Q in 1/nm, no uncertainty
    second.write_text("0.01 10\n0.02 5\n", encoding="utf-8")  # Q in 1/A
    result = create_plot(
        PlotRequest(
            "raw_iq",
            inputs=(
                ScatteringInput(first, q_unit="1/nm", error_fraction=0.10),
                ScatteringInput(second, error_fraction=0.02),
            ),
            csv_path=tmp_path / "shown.csv",
        )
    )
    datasets = [result.controller.workspace.datasets[v.dataset_id] for v in result.graph.series]
    np.testing.assert_allclose(datasets[0].q, [0.01, 0.02])  # 1/nm converted to 1/A
    np.testing.assert_allclose(datasets[0].uncertainty, [1.0, 0.5])
    np.testing.assert_allclose(datasets[1].uncertainty, [0.2, 0.1])
    assert (tmp_path / "shown.csv").read_text(encoding="utf-8").count("\n") > 4
    with pytest.raises(ValueError, match="Q unit"):
        ScatteringInput(first, q_unit="furlongs")

    with pytest.raises(SystemExit):
        main(["--version"])
    assert __version__ in capsys.readouterr().out
    code = main(
        [
            "create",
            "--recipe",
            "raw_iq",
            "--input",
            str(first),
            "--input",
            str(second),
            "--q-unit",
            "1/nm",
            "--q-unit",
            "1/A",
            "--error-percent",
            "10",
            "--csv",
            str(tmp_path / "cli.csv"),
        ]
    )
    assert code == 0 and (tmp_path / "cli.csv").is_file()
    assert (
        main(
            [
                "create",
                "--recipe",
                "raw_iq",
                "--input",
                str(first),
                "--input",
                str(second),
                "--q-unit",
                "1/nm",
                "--q-unit",
                "1/A",
                "--q-unit",
                "1/A",
                "--csv",
                str(tmp_path / "bad.csv"),
            ]
        )
        == 2
    )


def test_watch_folder_lists_new_files_and_rereads_changed_ones(qapp, tmp_path):
    """TODO N11: auto-refresh of the File browser while data are collected."""
    import os

    from bernardyn.gui._qt import Qt
    from bernardyn.gui.file_browser_panel import FileBrowserPanel

    first = tmp_path / "a.dat"
    first.write_text("0.01 1 0.1\n", encoding="utf-8")
    calls = []

    def discover(path):
        from bernardyn.io.sources import ScatteringLocation

        calls.append(path.name)
        return [ScatteringLocation(path=path, adapter_id="text", display_name=path.name)]

    panel = FileBrowserPanel(discover, {}, {"folder": str(tmp_path)})
    assert not panel.watch_box.isChecked()  # off by default
    panel.start()
    selector = panel.selector
    selector.file_list.setCurrentItem(
        selector.file_list.findItems("a.dat", Qt.MatchFlag.MatchExactly)[0]
    )
    selector.wait_for_reads()

    def check():
        assert selector.check_folder()
        selector.wait_for_listing()
        qapp.processEvents()
        selector.wait_for_reads()

    check()  # baseline
    (tmp_path / "b.dat").write_text("0.01 2 0.2\n", encoding="utf-8")
    first.write_text("0.01 1 0.1\n0.02 0.5 0.05\n", encoding="utf-8")
    os.utime(first, ns=(first.stat().st_atime_ns, first.stat().st_mtime_ns + 10**9))
    check()

    names = [selector.file_list.item(i).text() for i in range(selector.file_list.count())]
    assert names == ["a.dat", "b.dat"]
    assert selector.current_path == first  # selection kept
    assert calls.count("a.dat") == 2  # the changed current file was read again
    assert "1 new file" in panel.message.text() and "1 changed" in panel.message.text()
    assert panel.state()["watch"] is False
    panel.close()


def test_apply_only_a_templates_style(window, tmp_path, monkeypatch):
    """TODO N12: apply a template's style without its title, labels, view or notes."""
    from dataclasses import replace

    from bernardyn.core.controller import ApplicationController
    from bernardyn.core.models import Annotation, AnnotationKind
    from bernardyn.gui import main_window
    from bernardyn.template.graph_templates import (
        STYLE_PARTS,
        apply_template,
        save_template,
        template_document,
    )

    source = ApplicationController()
    source.add_dataset(_curve("t"), graph_id=source.workspace.graphs[0].id)
    source.set_transform(source.workspace.graphs[0].id, "kratky")
    styled = source.workspace.graphs[0]
    styled = replace(
        styled,
        title="Template title",
        notes="template notes",
        annotations=(Annotation(kind=AnnotationKind.TEXT, position=(0.1, 1.0), text="hi"),),
        series=(
            replace(styled.series[0], style=replace(styled.series[0].style, color=(1, 2, 3, 255))),
        ),
        x_axis=replace(styled.x_axis, grid_minor=True, label="kratky x"),
        typography=replace(styled.typography, title_size=30),
    )
    document = template_document(styled, "style")

    graph_id = _window_with_curve(window, _curve("mine"))
    graph = window.controller.workspace.graph(graph_id)
    after = apply_template(graph, document, STYLE_PARTS)

    assert after.series[0].style.color == (1, 2, 3, 255)
    assert after.x_axis.grid_minor and after.typography.title_size == 30
    assert after.title == graph.title and after.notes == graph.notes
    assert after.annotations == graph.annotations
    assert after.view_transform_id == graph.view_transform_id == "raw"
    assert after.x_axis.label == graph.x_axis.label and after.x_axis.log == graph.x_axis.log

    path = save_template(tmp_path / "style", styled, "style")
    monkeypatch.setattr(window, "_choose_template", lambda title: path)

    class Dialog:
        DialogCode = main_window.ChecklistDialog.DialogCode

        def __init__(self, *args, checked_ids=None, **kwargs):
            self.ids = sorted(checked_ids)

        def exec(self):
            return self.DialogCode.Accepted

        def selected_ids(self):
            return self.ids

    monkeypatch.setattr(main_window, "ChecklistDialog", Dialog)
    window._apply_template_parts()
    applied = window.controller.workspace.graph(graph_id)
    assert applied.series[0].style.color == (1, 2, 3, 255)
    assert applied.title == graph.title


def test_live_edits_merge_into_one_undo_step(window, monkeypatch):
    """TODO N13: holding a spin-box arrow is one Undo step, not one per redraw."""
    from bernardyn.gui import undo_commands

    graph_id = _window_with_curve(window)
    inspector = window.inspector
    clock = [100.0]
    monkeypatch.setattr(undo_commands.time, "monotonic", lambda: clock[0])
    steps = window.undo_stack.count()
    for width in (2.0, 2.5, 3.0):
        inspector.line_width.setValue(width)
        inspector._finish_live_edit(inspector._edit_style)
        clock[0] += 0.2
    assert window.undo_stack.count() == steps + 1
    clock[0] += 5.0  # a pause: the next edit is a new step
    inspector.line_width.setValue(4.0)
    inspector._finish_live_edit(inspector._edit_style)
    assert window.undo_stack.count() == steps + 2

    window.undo_stack.undo()
    assert window.controller.workspace.graph(graph_id).series[0].style.line_width == 3.0
    window.undo_stack.undo()
    assert window.controller.workspace.graph(graph_id).series[0].style.line_width == 1.5


def test_result_summary_in_the_inspector(window):
    """TODO N14: χ², timestamp, program and key values of a saved result."""
    from pathlib import Path

    fixture = Path(__file__).parents[1] / "testData" / "Al_Mg_Si__40C_0min_0498.h5"
    if not fixture.is_file():
        pytest.skip("testData fixture is not available")
    window._import_result_selection([fixture], {"unified_fit": ("residuals",)})
    window.wait_for_jobs()
    window._sync_inspector()
    note = window.inspector.result_note
    assert not note.isHidden()
    text = note.text()
    assert text.startswith("Unified Fit, pyirena, 2026-09-15")
    assert "χ² = 7275" in text and "L1 Rg = 5060" in text

    from bernardyn.io.results import result_summary

    assert result_summary({}) is None  # a plain curve has no result summary


def test_batch_intent_says_what_add_and_replace_will_do(window, qapp, tmp_path):
    """TODO §4: show file count, eligible data, target graph and Replace pairing."""
    for name in ("x1.dat", "x2.dat"):
        (tmp_path / name).write_text("0.01 1 0.1\n0.02 2 0.2\n", encoding="utf-8")
    graph_id = _window_with_curve(window, _curve("old1"), _curve("old2"))
    selector = window.files_panel.selector
    selector.set_folder(tmp_path)
    selector.file_list.selectAll()
    window._update_batch_intent()  # reads the selection ahead, in the background
    assert "reading" in window.files_panel.intent.text()
    selector.wait_for_reads()
    window._update_batch_intent()
    title = window.controller.workspace.graph(graph_id).title
    text = window.files_panel.intent.text()
    assert text.startswith(f"Add 2 file(s) to “{title}”: 2 I(Q) data set(s)")
    assert "Replace" not in text

    window.dataset_list.selectAll()
    window._update_batch_intent()
    text = window.files_panel.intent.text()
    assert "Replace: x1.dat → old1; x2.dat → old2" in text

    window.dataset_list.clearSelection()
    window.dataset_list.item(0).setSelected(True)
    window._update_batch_intent()
    assert "Replace needs one data set per selected series: 1 series, 2" in (
        window.files_panel.intent.text()
    )


def _distribution(label="dist"):
    from bernardyn.core.models import CurveRole, GenericCurve

    return GenericCurve(
        x=np.geomspace(10, 1000, 20),
        y=np.ones(20),
        label=label,
        role=CurveRole.DISTRIBUTION,
        x_semantic="particle_radius",
        y_semantic="volume_fraction_density_per_radius",
        x_unit="angstrom",
        y_unit="1/angstrom",
    )


def _residual(label="res"):
    from bernardyn.core.models import CurveRole, GenericCurve

    return GenericCurve(
        x=np.geomspace(0.005, 0.5, 20),
        y=np.zeros(20),
        label=label,
        role=CurveRole.RESIDUAL,
        x_semantic="scattering_q",
        y_semantic="normalised_residual",
        x_unit="1/angstrom",
        y_unit="",
    )


def test_one_compatibility_rule_for_add_copy_move_and_replace():
    """TODO §4: shared graph-compatibility rules (X meaning must match)."""
    from bernardyn.core.compatibility import incompatibility, replacement_incompatibility
    from bernardyn.core.controller import ApplicationController
    from bernardyn.core.models import GraphDocument

    controller = ApplicationController()
    iq_graph = controller.workspace.graphs[0].id
    controller.add_dataset(_curve("sample"), graph_id=iq_graph)
    controller.add_dataset(_residual(), graph_id=iq_graph)  # same X (Q): allowed, as before

    with pytest.raises(ValueError, match="one X axis cannot show both particle radius and Q"):
        controller.add_dataset(_distribution(), graph_id=iq_graph)

    other = controller.new_graph()
    controller.add_dataset(_distribution(), graph_id=other.id)
    sample_view = controller.workspace.graph(iq_graph).series[0]
    with pytest.raises(ValueError, match="one X axis"):
        controller.transfer_series(iq_graph, other.id, [sample_view.id], move=False)
    controller.transfer_series_to_new_graph(
        iq_graph, GraphDocument(title="new"), [sample_view.id], move=False
    )  # a new graph takes it

    with pytest.raises(ValueError, match="cannot replace"):
        controller.replace_series_datasets(iq_graph, [sample_view.id], [_residual("r2")])
    assert replacement_incompatibility(_curve("a"), _curve("b")) is None
    assert incompatibility(GraphDocument(), {}, [_distribution(), _curve()]) is not None


def test_presets_colour_a_result_files_curves_alike(window):
    """TODO §4: recolour by sample/result group (data, fit, components one colour)."""
    from pathlib import Path

    fixture = Path(__file__).parents[1] / "testData" / "Al_Mg_Si__40C_0min_0498.h5"
    if not fixture.is_file():
        pytest.skip("testData fixture is not available")
    graph_id = _window_with_curve(window, _curve("plain"))
    window._import_result_selection([fixture], {"unified_fit": ("iq",)})
    window.wait_for_jobs()
    graph = window.controller.workspace.graph(graph_id)
    assert len(graph.series) >= 3  # plain curve, measured data and the fit

    window._apply_series_preset("color")
    graph = window.controller.workspace.graph(graph_id)
    colours = [view.style.color for view in graph.series]
    assert len(set(colours[1:])) == 1  # the file's data and fit share a colour
    assert colours[0] != colours[1]

    window._apply_series_preset("rainbow")  # a scale spans the two groups
    from bernardyn.core.colorscales import sample_scale

    graph = window.controller.workspace.graph(graph_id)
    assert graph.series[0].style.color == sample_scale("rainbow", 2)[0]
    assert {view.style.color for view in graph.series[1:]} == {sample_scale("rainbow", 2)[1]}


def _key(widget, key, modifiers=None):
    from bernardyn.gui._qt import QEvent, QKeyEvent, Qt

    event = QKeyEvent(QEvent.Type.KeyPress, key, modifiers or Qt.KeyboardModifier.NoModifier)
    widget.keyPressEvent(event)


def test_data_browser_is_the_one_curve_list(window):
    """PLAN step 1: the Data browser lists, shows/hides, orders and removes curves."""
    from bernardyn.gui._qt import QItemSelectionModel, Qt

    graph_id = _window_with_curve(window, _curve("a"), _curve("b", 2.0), _curve("c", 3.0))
    browser = window.dataset_list
    labels = lambda: [  # noqa: E731
        view.legend_label for view in window.controller.workspace.graph(graph_id).series
    ]
    assert browser.count() == 3 and "SAS data" in browser.item(0).text()
    assert not hasattr(window.inspector, "series_list")
    # The first curve is current (the inspector shows it) but not selected.
    assert window.inspector.current_series_id() is not None
    assert window._selected_series_ids() == ()

    browser.clearSelection()
    browser.item(1).setSelected(True)
    browser.item(2).setSelected(True)
    browser.setCurrentItem(browser.item(1), QItemSelectionModel.SelectionFlag.NoUpdate)
    assert [view.legend_label for view in window.inspector._selected_series()] == ["b", "c"]

    _key(browser, Qt.Key.Key_Space)  # hide the selection
    graph = window.controller.workspace.graph(graph_id)
    assert [view.visible for view in graph.series] == [True, False, False]
    assert browser.item(1).checkState() == Qt.CheckState.Unchecked

    _key(browser, Qt.Key.Key_Up, Qt.KeyboardModifier.ControlModifier)
    assert labels() == ["b", "c", "a"]

    browser.item(2).setCheckState(Qt.CheckState.Unchecked)  # the check box hides "a"
    assert not window.controller.workspace.graph(graph_id).series[2].visible

    _key(browser, Qt.Key.Key_Delete)
    assert labels() == ["a"]
    window.undo_stack.undo()
    assert labels() == ["b", "c", "a"]


def test_window_fits_a_laptop_screen(window, qapp, monkeypatch):
    """PLAN step 1: 1366 x 768 with every panel open; compact default layout."""
    from bernardyn.gui._qt import Qt

    window.COMPACT_SCREEN_WIDTH = 10**6  # as on a 1366 px screen
    window._compact_docks_if_narrow()
    _window_with_curve(window)
    window.show()
    qapp.processEvents()
    hint = window.minimumSizeHint()
    assert hint.width() <= 1366 and hint.height() <= 768, hint
    assert window.dockWidgetArea(window.datasets_dock) == Qt.DockWidgetArea.RightDockWidgetArea
    assert window.dockWidgetArea(window.inspector_dock) == Qt.DockWidgetArea.RightDockWidgetArea
    inspector = window.inspector
    assert [inspector.tabs.tabText(i) for i in range(3)] == ["Series", "Axes", "Page"]
    assert inspector._more_sections and not any(t.isChecked() for t in inspector._more_sections)
    assert inspector.opacity.isHidden() or not inspector.opacity.isVisibleTo(inspector)


RESULT_FIXTURE = Path(__file__).parents[1] / "testData" / "Al_Mg_Si__40C_0min_0498.h5"


def test_residual_panel_headless_render_and_package(qapp, tmp_path):
    """PLAN step 2: residuals in a linked panel under the graph."""
    from dataclasses import replace

    from bernardyn.api import PlotRequest, Presentation, ResultInput, create_plot
    from bernardyn.io.container import load_package
    from bernardyn.renderers.plot2d import Plot2DWidget

    if not RESULT_FIXTURE.is_file():
        pytest.skip("testData fixture is not available")
    result = create_plot(
        PlotRequest(
            "unified_fit_data_fit",
            result=ResultInput(RESULT_FIXTURE, "unified_fit"),
            presentation=Presentation(residual_panel=True),
            package_path=tmp_path / "panel",
            image_path=tmp_path / "panel.png",
        )
    )
    graph = result.graph
    snapshots = result.controller.snapshots[graph.id]
    assert graph.residual_panel.visible
    residual_ids = {
        sid for sid, snapshot in snapshots.items() if snapshot.y_semantic == "normalised_residual"
    }
    assert len(residual_ids) == 1 and len(graph.series) == 3
    residual = snapshots[next(iter(residual_ids))]
    # Resolved on a linear Y: negative residuals are kept, no units warning.
    assert np.any(residual.y < 0)
    assert not any("log" in w or "units differ" in w for w in residual.warnings)

    widget = Plot2DWidget(output_layout=True)
    widget.render_graph(graph, snapshots)
    widget.settle_layout()
    assert widget._panel_ids == residual_ids
    panel = widget._residual_plot
    assert panel is not None
    residual_item = widget._curve_items[next(iter(residual_ids))]
    assert residual_item in panel.listDataItems()
    main, lower = widget.getPlotItem().getAxis("left"), panel.getAxis("left")
    assert main.width() == pytest.approx(lower.width())  # plots line up
    assert not widget.getPlotItem().getAxis("bottom").style["showValues"]
    assert panel.getViewBox().linkedView(0) is widget.getPlotItem().getViewBox()

    off = replace(graph, residual_panel=replace(graph.residual_panel, visible=False))
    widget.render_graph(off, snapshots)
    assert widget._residual_plot is None and widget._panel_ids == set()
    assert widget.getPlotItem().getAxis("bottom").style["showValues"]
    widget.close()

    loaded = load_package(result.package_path)
    reopened = loaded.workspace.graphs[0]
    assert reopened.residual_panel.visible
    archived = loaded.snapshots[reopened.id]
    assert {s.y_semantic for s in archived.values()} >= {"normalised_residual"}


def test_inspector_toggles_the_residual_panel(window):
    graph_id = _window_with_curve(window)
    inspector = window.inspector
    inspector.residual_panel.setChecked(True)
    assert window.controller.workspace.graph(graph_id).residual_panel.visible
    inspector.residual_height.setValue(40)
    inspector._finish_live_edit(inspector._edit_residual_panel)
    assert window.controller.workspace.graph(graph_id).residual_panel.height_fraction == 0.4


def test_legend_markers_follow_the_series_size_with_a_minimum(window):
    """The legend's markers follow each curve's symbol size (at least 4 pt)."""
    from dataclasses import replace

    from bernardyn.core.models import LEGEND_MIN_SYMBOL_PT, GraphDocument

    graph_id = _window_with_curve(window, _curve("a"), _curve("b", 2.0))
    renderer = window._current_page().renderer

    def items():
        return [
            renderer._curve_items[v.id] for v in window.controller.workspace.graph(graph_id).series
        ]

    assert [item.opts["legend_symbol_size"] for item in items()] == [6.0, 6.0]

    inspector = window.inspector
    window.dataset_list.setCurrentRow(0)
    inspector.symbol_size.setValue(1.0)  # the case reported: tiny data markers
    inspector._finish_live_edit(inspector._edit_style)
    window.dataset_list.clearSelection()
    window.dataset_list.setCurrentRow(1)
    inspector.symbol_size.setValue(12.0)
    inspector._finish_live_edit(inspector._edit_style)
    assert [item.opts["legend_symbol_size"] for item in items()] == [LEGEND_MIN_SYMBOL_PT, 12.0]

    inspector.legend_symbol_mode.setCurrentIndex(inspector.legend_symbol_mode.findData("fixed"))
    graph = window.controller.workspace.graph(graph_id)
    assert graph.legend.symbol_size_mode == "fixed" and inspector.legend_symbol_size.isEnabled()
    assert [item.opts["legend_symbol_size"] for item in items()] == [8.0, 8.0]

    # A document from before the setting keeps its fixed legend markers.
    data = replace(graph, legend=replace(graph.legend, symbol_size_mode="series")).to_dict()
    del data["legend"]["symbol_size_mode"]
    assert GraphDocument.from_dict(data).legend.symbol_size_mode == "fixed"
