"""Regression tests for the code review of December 24, 2026.

Each test names its finding (H1-H4, M1-M22, L1-L23, C1-C14 for the "cheap
improvements"; the review is summarized in CHANGELOG.md) and checks the
invariant rather than the implementation.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from bernardyn.core.controller import ApplicationController
from bernardyn.core.models import Dataset

Q = np.geomspace(0.005, 0.3, 50)
I = 100.0 * np.exp(-((Q * 30.0) ** 2) / 3.0) + 0.01


def _dataset(label: str = "sample", scale: float = 1.0) -> Dataset:
    return Dataset(q=Q, intensity=scale * I, uncertainty=0.05 * scale * I, label=label)


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    from bernardyn.gui import main_window
    from bernardyn.state import UserState

    for name in ("warning", "critical", "information"):
        monkeypatch.setattr(main_window.QMessageBox, name, staticmethod(lambda *args, **kw: None))
    created = main_window.MainWindow()
    created.user_state = UserState(tmp_path / "state.json")
    yield created
    created.controller.workspace.dirty = False
    created.close()


def _simulate_save(window) -> None:
    window.controller.workspace.dirty = False
    window._mark_saved()
    window.undo_stack.clear()


def _shape(window) -> tuple[int, list[int], int]:
    workspace = window.controller.workspace
    return (
        len(workspace.graphs),
        [len(graph.series) for graph in workspace.graphs],
        len(workspace.datasets),
    )


# ------------------------------------------------------------------ H1 undo


def test_h1_redo_does_not_bring_back_undone_data(window):
    from bernardyn.gui.main_window import DatasetImportCommand

    graph_id = window._current_graph().id
    stack = window.undo_stack
    stack.push(DatasetImportCommand(window, [_dataset("A")], graph_id))
    stack.undo()
    stack.redo()
    stack.push(DatasetImportCommand(window, [_dataset("B", 2.0)], graph_id))
    stack.undo()
    stack.undo()
    stack.redo()
    assert _shape(window) == (1, [1], 1)
    (dataset,) = window.controller.workspace.datasets.values()
    assert dataset.label == "A"


def test_h1_new_graph_undo_redo_sequence(window):
    stack = window.undo_stack
    window._new_graph("plot2d")
    stack.undo()
    stack.redo()
    window._new_graph("plot2d")
    stack.undo()
    stack.undo()
    stack.redo()
    assert len(window.controller.workspace.graphs) == 2
    assert window.tabs.count() == 2


# ---------------------------------------------- H4 empty inspector edits


def test_h4_unchanged_graph_pushes_no_undo_step(window):
    window.controller.add_dataset(_dataset(), graph_id=window._current_graph().id)
    _simulate_save(window)
    graph = window._current_graph()
    window._queue_graph_change(replace(graph), True, "Change title")
    assert window.undo_stack.count() == 0
    assert not window.controller.workspace.dirty
    window._queue_graph_change(replace(graph, title="New"), False, "Change title")
    assert window.undo_stack.count() == 1


def test_h4_leaving_inspector_fields_without_typing(window):
    window.controller.add_dataset(_dataset(), graph_id=window._current_graph().id)
    window._sync_inspector()
    _simulate_save(window)
    inspector = window.inspector
    for widget in (
        inspector.title,
        inspector.x_label,
        inspector.width_in,
        inspector.dpi,
    ):
        widget.editingFinished.emit()
    assert window.undo_stack.count() == 0
    assert not window.controller.workspace.dirty


# ----------------------------------------------------- M1 pending renders


def test_m1_pending_render_for_a_missing_graph_is_skipped(window):
    window._pending_graph_renders.add("0" * 32)
    window._finish_idle_loading()
    assert window._pending_graph_renders == set()
    # A later load (here: the idle step alone) no longer raises.
    window._finish_idle_loading()


def test_m1_open_workspace_clears_pending_renders(window, tmp_path):
    controller = ApplicationController()
    controller.add_dataset(_dataset(), graph_id=controller.workspace.graphs[0].id)
    path = controller.save(tmp_path / "other.bernardyn.h5")
    window._pending_graph_renders.add("0" * 32)
    assert window.open_workspace(path, remember=False, restore_layout=False)
    assert window._pending_graph_renders == set()


# --------------------------------------------------- M2 untouched window


def test_m2_untouched_window_and_new_workspace_are_saved(window, monkeypatch):
    from bernardyn.gui import main_window

    assert not window.controller.workspace.dirty
    assert not ApplicationController().workspace.dirty
    monkeypatch.setattr(
        main_window.QMessageBox,
        "question",
        staticmethod(lambda *args, **kw: main_window.QMessageBox.StandardButton.Discard),
    )
    window._new_workspace()
    assert not window.controller.workspace.dirty
    window._new_graph("plot2d")
    assert window.controller.workspace.dirty
    window.undo_stack.undo()
    assert not window.controller.workspace.dirty


# ------------------------------------------- H3 Simple Fits model check


@pytest.mark.parametrize(
    ("model", "params", "expected"),
    [
        ("Guinier", {"I0": 5.0, "Rg": 30.0}, {"I0": 5.0, "Rg": 30.0}),
        ("Guinier Sheet", {"I0": 5.0, "Rg": 30.0}, {}),
        ("Guinier Rod", {"I0": 5.0, "Rc": 30.0}, {}),
        ("Debye Polymer Chain", {"Scale": 5.0, "Rg": 30.0}, {"Rg": 30.0}),
        ("Guinier", {"I0": float("nan"), "Rg": 30.0}, {"Rg": 30.0}),
    ],
)
def test_h3_simple_fit_parameters_only_from_matching_models(
    monkeypatch, tmp_path, model, params, expected
):
    pytest.importorskip("pyirena.io.nxcansas_simple_fits")
    import pyirena.io.nxcansas_simple_fits as simple_fits

    from bernardyn.io import sources

    monkeypatch.setattr(
        simple_fits,
        "load_simple_fit_results",
        lambda path: {"model": model, "params": dict(params), "derived": {"I0": 7.0}},
    )
    path = tmp_path / "x.h5"
    path.write_bytes(b"")
    metadata = sources._pyirena_fit_metadata(path, "")
    assert {key: metadata[key] for key in ("I0", "Rg") if key in metadata} == expected
    if expected:
        assert metadata["pyirena_simple_fit"]["model"] == model
    else:
        assert metadata == {}


def test_h3_note_names_the_fitted_model():
    controller = ApplicationController()
    graph_id = controller.workspace.active_graph_id
    controller.set_transform(graph_id, "dimensionless_kratky")
    dataset = replace(
        _dataset(),
        metadata={"I0": 100.0, "Rg": 30.0, "pyirena_simple_fit": {"model": "Guinier"}},
    )
    controller.add_dataset(dataset, graph_id=graph_id)
    (note,) = controller.parameter_source_notes(graph_id)
    assert "Simple Fits Guinier result" in note


# ---------------------------------------------- M20 non-finite parameters


def test_m20_non_finite_parameter_is_refused():
    from bernardyn.core.models import SeriesView
    from bernardyn.core.transforms import builtin_transforms

    transform = builtin_transforms().get("dimensionless_kratky")
    dataset = _dataset()
    view = SeriesView(dataset_id=dataset.id, transform_id=transform.id)
    for bad in (float("nan"), float("inf")):
        with pytest.raises(ValueError, match="finite"):
            transform.apply(
                dataset, replace(view, transform_parameters={"I0": bad, "Rg": 30.0})
            )


def test_m20_non_finite_metadata_counts_as_missing():
    from bernardyn.core.controller import metadata_parameter

    dataset = replace(_dataset(), metadata={"I0": float("nan"), "Rg": 30.0})
    assert metadata_parameter(dataset, "I0") is None
    assert metadata_parameter(dataset, "Rg") == 30.0


# ------------------------------------------------ H2 narrow log axes


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [
        (0.02, 0.08, ["0.03", "0.04", "0.05", "0.06", "0.07"]),
        (1.5, 3.0, ["1.5", "2", "2.5", "3"]),
        (99.0, 101.0, ["99", "99.5", "100", "100.5", "101"]),
    ],
)
def test_h2_log_axis_narrower_than_a_decade_has_labels(qapp, low, high, expected):
    import math

    from bernardyn.renderers.plot2d import PublicationAxisItem

    axis = PublicationAxisItem("bottom")
    axis.setLogMode(True)
    levels = axis.logTickValues(math.log10(low), math.log10(high), 400, [])
    assert axis.logTickStrings(levels[0][1], 1.0, None) == expected


def test_h2_decade_labels_are_unchanged(qapp):
    from bernardyn.renderers.plot2d import PublicationAxisItem

    axis = PublicationAxisItem("bottom")
    axis.setLogMode(True)
    levels = axis.logTickValues(-5.0, -1.0, 400, [])
    assert levels[0][1] == [-5.0, -4.0, -3.0, -2.0, -1.0]
    assert axis.logTickStrings(levels[0][1], 1.0, 1.0) == ["10⁻⁵", "0.0001", "0.001", "0.01", "0.1"]


def test_h2_narrow_fixed_log_range_renders_tick_labels(qapp):
    from bernardyn.core.models import AxisSpec, GraphDocument, SeriesView
    from bernardyn.core.transforms import builtin_transforms, resolve_series
    from bernardyn.renderers.plot2d import Plot2DWidget

    dataset = _dataset()
    view = SeriesView(dataset_id=dataset.id)
    graph = GraphDocument(
        series=(view,),
        x_axis=AxisSpec(label="q", log=True, minimum=0.02, maximum=0.08, auto_range=False),
    )
    snapshot = resolve_series(dataset, view, builtin_transforms())
    widget = Plot2DWidget(output_layout=True)
    widget.render_graph(graph, {view.id: snapshot})
    widget.settle_layout()
    axis = widget.getPlotItem().getAxis("bottom")
    (low, high) = widget.getPlotItem().getViewBox().viewRange()[0]
    labelled = axis.tickValues(low, high, axis.width())[0][1]
    assert len(labelled) >= 2
    widget.close()


# ------------------------------------------- M3 log error bars below zero


def test_m3_log_error_bar_reaching_zero_runs_to_the_axis_bottom(qapp):
    from bernardyn.core.models import GraphDocument, PlotSeries, SeriesStyle, SeriesView
    from bernardyn.renderers.plot2d import Plot2DWidget

    x = np.array([0.01, 0.02, 0.03])
    y = np.array([10.0, 0.5, 2.0])
    dy = np.array([1.0, 0.6, 0.1])
    style = SeriesStyle(show_error_bars=True)
    view = SeriesView(dataset_id="1" * 32, style=style)
    snapshot = PlotSeries(
        series_id=view.id, dataset_id=view.dataset_id, label="s", x=x, y=y, dy=dy
    )
    graph = GraphDocument(series=(view,))
    widget = Plot2DWidget(output_layout=True)
    widget.render_graph(graph, {view.id: snapshot})
    (bars,) = widget._error_items[view.id]
    assert len(bars.opts["x"]) == 3  # the y = 0.5 ± 0.6 point keeps its bar
    assert bars.opts["bottom"][1] > 10  # down past any sensible view
    y_range = widget.getPlotItem().getViewBox().viewRange()[1]
    assert y_range[0] > np.log10(0.5) - 0.5  # and the view is not stretched
    widget.close()


# ------------------------------------------------- M4 unsorted X


def test_m4_descending_x_is_not_clipped_to_view(qapp):
    from bernardyn.renderers.plot2d import _ascending

    assert _ascending([0.1, 0.2, np.nan, 0.3])
    assert not _ascending([10.0, 1.0, 0.1])


# --------------------------------------------------- M7 label escaping


def test_m7_labels_are_shown_as_typed():
    from bernardyn.renderers.plot2d import rich_text

    assert rich_text("T<100C & x>3") == "T&lt;100C &amp; x&gt;3"
    assert rich_text("a<b>c") == "a&lt;b&gt;c"
    assert rich_text("I<sup>2</sup> cm<sup>-1</sup>") == "I<sup>2</sup> cm<sup>-1</sup>"
    assert rich_text(None) == ""


def _rendered(graph_kwargs=None, **view_kwargs):
    from bernardyn.core.models import GraphDocument, SeriesView
    from bernardyn.core.transforms import builtin_transforms, resolve_series
    from bernardyn.renderers.plot2d import Plot2DWidget

    dataset = _dataset()
    view = SeriesView(dataset_id=dataset.id, **view_kwargs)
    graph = GraphDocument(series=(view,), **(graph_kwargs or {}))
    widget = Plot2DWidget(output_layout=True)
    widget.render_graph(graph, {view.id: resolve_series(dataset, view, builtin_transforms())})
    return widget, view


# ------------------------------------------------ M5 legend click


def test_m5_clicking_a_legend_sample_does_not_hide_the_curve(qapp):
    widget, view = _rendered()
    sample, _ = widget._legend.items[0]

    class Click:
        ignored = False

        def button(self):
            from bernardyn.gui._qt import Qt

            return Qt.MouseButton.LeftButton

        def ignore(self):
            self.ignored = True

        def accept(self):
            pass

    event = Click()
    sample.mouseClickEvent(event)
    assert widget._curve_items[view.id].isVisible()
    assert event.ignored
    widget.close()


# ------------------------------------------------- M6 SVG background


def test_m6_svg_keeps_the_canvas_background(qapp, tmp_path):
    widget, _ = _rendered({"background": (10, 20, 30, 255)})
    path = widget.save_image(tmp_path / "dark.svg")
    assert "#0a141e" in path.read_text(encoding="utf-8").lower()
    widget.close()


# ------------------------------------------------ group 4: inspector


def _window_with_data(window):
    window.controller.add_dataset(_dataset(), graph_id=window._current_graph().id)
    window._sync_inspector()
    _simulate_save(window)
    return window.inspector


def test_m9_size_edit_keeps_an_uninstalled_font_family(window):
    inspector = _window_with_data(window)
    graph = window._current_graph()
    stored = replace(graph, typography=replace(graph.typography, family="No Such Font Family"))
    window.controller.update_graph(stored)
    window._sync_inspector()
    inspector.title_font_size.setValue(stored.typography.title_size + 2)
    inspector.title_font_size.editingFinished.emit()
    typography = window._current_graph().typography
    assert typography.title_size == stored.typography.title_size + 2
    assert typography.family == "No Such Font Family"


def test_m10_unrelated_edit_does_not_round_axis_limits(window):
    from bernardyn.core.models import AxisSpec

    inspector = _window_with_data(window)
    graph = window._current_graph()
    window.controller.update_graph(
        replace(
            graph,
            x_axis=AxisSpec(
                label="q", log=True, minimum=0.00123456789, maximum=0.987654321, auto_range=False
            ),
        )
    )
    window._sync_inspector()
    inspector.x_grid.toggle()
    x_axis = window._current_graph().x_axis
    assert (x_axis.minimum, x_axis.maximum) == (0.00123456789, 0.987654321)


def test_m11_wheel_over_an_unfocused_combo_does_not_change_it(window):
    from bernardyn.gui._qt import QApplication, QPointF, Qt, QtCore, QtGui

    inspector = _window_with_data(window)
    combo = inspector.transform
    before = combo.currentIndex()
    event = QtGui.QWheelEvent(
        QPointF(5, 5), QPointF(5, 5), QtCore.QPoint(0, 0), QtCore.QPoint(0, -120),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase, False,
    )
    QApplication.sendEvent(combo, event)
    assert combo.currentIndex() == before
    assert combo.focusPolicy() == Qt.FocusPolicy.StrongFocus


def test_l5_leaving_an_inch_box_keeps_the_pixel_size(window):
    inspector = _window_with_data(window)
    graph = window._current_graph()
    window.controller.update_graph(
        replace(graph, dpi=1200, width_px=2001, width_in=2001 / 1200)
    )
    window._sync_inspector()
    inspector.width_in.editingFinished.emit()
    assert window._current_graph().width_px == 2001
    inspector.dpi.setValue(600)
    inspector.dpi.editingFinished.emit()
    changed = window._current_graph()
    assert changed.width_in == pytest.approx(2001 / 1200)
    assert changed.width_px == round(2001 / 1200 * 600)


# ------------------------------------------------- M12 Map HDF5 arrays


def _mapped_file(path: Path) -> Path:
    import h5py

    with h5py.File(path, "w") as handle:
        group = handle.create_group("entry")
        group["Q"] = Q
        group["I"] = I
        group["s"] = 0.05 * I
        group["short"] = np.arange(3.0)
    return path


def test_m12_mapping_dialog_preselects_and_validates(qapp, tmp_path, monkeypatch):
    from bernardyn.gui import dialogs

    monkeypatch.setattr(dialogs.QMessageBox, "warning", staticmethod(lambda *args: None))
    dialog = dialogs.HDFMappingDialog(_mapped_file(tmp_path / "m.h5"))
    assert dialog.q.currentText() == "/entry/Q"
    assert dialog.intensity.currentText() == "/entry/I"
    assert dialog.uncertainty.currentText() == "/entry/s"
    assert dialog.problem() is None
    dialog.intensity.setCurrentText("/entry/Q")
    assert "different arrays" in dialog.problem()
    dialog.intensity.setCurrentText("/entry/short")
    assert "different lengths" in dialog.problem()
    dialog.accept()
    assert dialog.result() != dialog.DialogCode.Accepted


def test_m12_not_present_uncertainty_is_not_guessed(qapp, tmp_path):
    from bernardyn.gui.dialogs import HDFMappingDialog
    from bernardyn.io.sources import builtin_sources

    dialog = HDFMappingDialog(_mapped_file(tmp_path / "m.h5"))
    dialog.uncertainty.setCurrentIndex(0)
    record = builtin_sources().load_location(dialog.location(), q_unit="1/angstrom")
    assert record.uncertainty is None


def test_m12_unreadable_file_raises_oserror_not_inside_the_slot(qapp, tmp_path):
    from bernardyn.gui.dialogs import HDFMappingDialog

    broken = tmp_path / "broken.h5"
    broken.write_bytes(b"\x89HDF\r\n\x1a\n truncated")
    with pytest.raises(OSError):
        HDFMappingDialog(broken)


# ----------------------------------------------------- M17 file browser


def test_m17_ties_sort_by_name_and_hidden_files_are_skipped(tmp_path):
    from bernardyn.io.file_browser import _order, files_in_folder, sort_paths

    for name in ("b_x.dat", "a_x.dat", "c_5.dat", "._c_5.dat", ".hidden.dat", "s_²_x.dat"):
        (tmp_path / name).write_text("1 1\n")
    listed = files_in_folder(tmp_path)
    assert sorted(path.name for path in listed) == ["a_x.dat", "b_x.dat", "c_5.dat", "s_²_x.dat"]
    order_up = 6  # "Order number ↑"
    assert [path.name for path in sort_paths(listed, order_up)] == [
        "c_5.dat", "a_x.dat", "b_x.dat", "s_²_x.dat"
    ]
    assert _order("s_²_x.dat") == float("inf")


def test_c2_glob_filters_match(tmp_path):
    from bernardyn.io.file_browser import make_file_matcher

    assert make_file_matcher("*.h5")("sample.h5")
    assert not make_file_matcher("*.h5")("sample.dat")
    assert make_file_matcher("*_25C")("sample_25C.h5")
    assert make_file_matcher("_25C")("sample_25C.h5")


# --------------------------------------------- M22 unitless intensity


def test_m22_text_data_are_arbitrary_units(tmp_path):
    from bernardyn.io.sources import builtin_sources

    path = tmp_path / "s.dat"
    np.savetxt(path, np.c_[Q, I, 0.05 * I])
    sources = builtin_sources()
    (location,) = sources.select_preferred_locations(sources.discover_path(path))
    dataset = sources.load_location(location, q_unit="1/A", error_fraction=0.05).to_dataset()
    assert dataset.intensity_unit == "arb"
    assert dataset.metadata["intensity_unit_missing"] is True
    controller = ApplicationController()
    graph_id = controller.workspace.graphs[0].id
    controller.add_dataset(dataset, graph_id=graph_id)
    assert controller.workspace.graph(graph_id).y_axis.label == "Intensity [arb. units]"
    controller.add_dataset(_dataset("calibrated"), graph_id=graph_id)
    assert any("unit" in warning.lower() for warning in controller.graph_warnings(graph_id))


@pytest.mark.parametrize("units", [None, "1/cm"])
def test_m22_hdf5_intensity_unit_follows_the_file(tmp_path, units):
    import h5py

    from bernardyn.io.sources import builtin_sources

    path = tmp_path / "plain.h5"
    with h5py.File(path, "w") as handle:
        group = handle.create_group("data")
        group["q"] = Q
        group["q"].attrs["units"] = "1/angstrom"
        group["intensity"] = I
        if units:
            group["intensity"].attrs["units"] = units
    sources = builtin_sources()
    (location,) = sources.select_preferred_locations(sources.discover_path(path))
    dataset = sources.load_location(location, q_unit="1/A").to_dataset()
    assert dataset.intensity_unit == (units or "arb")
    assert dataset.metadata.get("intensity_unit_missing", False) is (units is None)


# ------------------------------------------------ M16 DPI override


def test_m16_dpi_alone_keeps_the_physical_page():
    from bernardyn.core.models import GraphDocument

    graph = GraphDocument()  # 6.5 x 4.5 in, 1950 x 1350 px, 300 dpi
    sharper = graph.with_output_size(dpi=600)
    assert (sharper.width_in, sharper.height_in) == (6.5, 4.5)
    assert (sharper.width_px, sharper.height_px) == (3900, 2700)
    sized = graph.with_output_size(width_px=1600, height_px=1000, dpi=250)
    assert (sized.width_in, sized.height_in) == (6.4, 4.0)
    assert graph.with_output_size() is graph


# ------------------------------------------------ group 6: state, locks


def test_m13_two_windows_keep_each_others_state(tmp_path):
    from bernardyn.state import UserState

    first = UserState(tmp_path / "state.json")
    second = UserState(tmp_path / "state.json")
    second.set("recent_workspace_paths", ["/x/B.bernardyn.h5"])
    second.save()
    first.set("files_panel", {"folder": "/data"})
    first.save()
    stored = UserState(tmp_path / "state.json")
    assert stored.get("recent_workspace_paths") == ["/x/B.bernardyn.h5"]
    assert stored.get("files_panel") == {"folder": "/data"}


@pytest.mark.skipif(
    __import__("sys").platform == "win32" or __import__("os").geteuid() == 0,
    reason="POSIX permissions",
)
def test_m14_package_in_a_read_only_folder_opens_without_a_lock(window, tmp_path):
    import os

    folder = tmp_path / "share"
    folder.mkdir()
    controller = ApplicationController()
    controller.add_dataset(_dataset(), graph_id=controller.workspace.graphs[0].id)
    path = controller.save(folder / "shared.bernardyn.h5")
    os.chmod(folder, 0o555)
    try:
        assert window.open_workspace(path, remember=False, restore_layout=False)
        assert window.controller.package_path is None  # Save asks for a new file
        assert window._workspace_lock is None
        assert len(window.controller.workspace.datasets) == 1
    finally:
        os.chmod(folder, 0o755)


def test_m15_recent_workspaces_on_a_missing_drive_are_kept(window, tmp_path):
    from bernardyn.gui.main_window import LAST_WORKSPACE_PATH_KEY, RECENT_WORKSPACES_KEY

    missing = str(tmp_path / "unmounted" / "w.bernardyn.h5")
    window.user_state.set(RECENT_WORKSPACES_KEY, [missing])
    window.user_state.set(LAST_WORKSPACE_PATH_KEY, missing)
    window.user_state.save()
    window._populate_recent_workspaces_menu()
    actions = [action.text() for action in window.recent_workspaces_menu.actions()]
    assert any("w.bernardyn.h5" in text for text in actions)
    window._startup_restore_pending = True
    window.restore_last_workspace()
    assert window.user_state.get(RECENT_WORKSPACES_KEY) == [missing]
    assert window.user_state.get(LAST_WORKSPACE_PATH_KEY) == missing


# ------------------------------------------------ M19 3-D scene scale


def test_m19_3d_data_are_drawn_in_a_fixed_box():
    from bernardyn.renderers.opengl import BOX_X, BOX_Z, OpenGLPlotWidget

    x = np.linspace(0.001, 0.3, 50)
    z = 1e4 * np.exp(-x * 30)
    x_map, z_map = OpenGLPlotWidget._box_mapping([(x, z), (x, 2 * z)])
    assert x_map(x).min() == pytest.approx(-BOX_X / 2)
    assert x_map(x).max() == pytest.approx(BOX_X / 2)
    assert z_map(2 * z).max() == pytest.approx(BOX_Z)
    assert z_map(z).min() >= 0
    constant_x, _ = OpenGLPlotWidget._box_mapping([(np.full(3, 5.0), np.ones(3))])
    assert np.all(np.isfinite(constant_x(np.full(3, 5.0))))


# ------------------------------------------------------- low findings


def test_l1_save_as_does_not_offer_the_previous_workspace_file(window, tmp_path, monkeypatch):
    from bernardyn.gui import main_window
    from bernardyn.gui.main_window import LAST_WORKSPACE_PATH_KEY

    window.user_state.set(LAST_WORKSPACE_PATH_KEY, str(tmp_path / "old.bernardyn.h5"))
    window.controller.workspace.title = "Beamtime: Dec/2026"
    offered = []
    monkeypatch.setattr(
        main_window.QFileDialog,
        "getSaveFileName",
        staticmethod(lambda parent, caption, path, *rest: offered.append(path) or ("", "")),
    )
    window._save_workspace_as()
    assert offered == [str(tmp_path / "Beamtime_ Dec_2026.bernardyn.h5")]


def test_l3_failures_after_cancel_are_dropped_and_batched(window):
    window._load_batches[1] = {"failures": []}

    class Worker:
        batch_id = 1
        cancelled = False

    worker = Worker()
    window._source_failed("a.dat: broken", worker)
    worker.cancelled = True
    window._source_failed("b.dat: broken", worker)
    assert window._load_batches[1]["failures"] == ["a.dat: broken"]


def test_l17_package_suffix_is_not_doubled():
    from bernardyn.io.container import ensure_package_suffix

    for name in ("foo", "foo.h5", "foo.hdf5", "foo.bernardyn", "foo.bernardyn.h5"):
        assert ensure_package_suffix(name).name == "foo.bernardyn.h5"


def test_l6_annotation_dialog_keeps_values_and_extras(qapp):
    from bernardyn.core.models import Annotation, AnnotationKind
    from bernardyn.gui.dialogs import AnnotationDialog

    original = Annotation(
        kind=AnnotationKind.POWER_LAW, position=(0.01, 10.0), slope=3.66667891,
        line_width=0.05, font_size=4, extras={"future_field": 1},
    )
    value = AnnotationDialog(original).value()
    assert (value.slope, value.line_width, value.font_size) == (3.66667891, 0.05, 4)
    assert value.extras == {"future_field": 1}
    assert value.id == original.id


def test_l8_arrow_steps_have_no_float_noise(qapp):
    from bernardyn.gui.widgets import ScientificSpinBox

    box = ScientificSpinBox()
    box.setValue(1.0)
    box.stepBy(1)
    box.stepBy(1)
    assert box.value() == 1.2


def test_l9_remove_acts_on_every_selected_series(window):
    graph_id = window._current_graph().id
    for index in range(3):
        window.controller.add_dataset(_dataset(f"s{index}"), graph_id=graph_id)
    window._sync_inspector()
    inspector = window.inspector
    for row in range(inspector.series_list.count()):
        inspector.series_list.item(row).setSelected(row < 2)
    inspector._remove_series()
    assert len(window._current_graph().series) == 1


@pytest.mark.parametrize("text", ["nan", "inf", "abc"])
def test_l10_q_range_refuses_non_numbers_with_a_message(window, text):
    inspector = _window_with_data(window)
    inspector.series_list.setCurrentRow(0)
    inspector.q_min.setText(text)
    inspector.q_min.editingFinished.emit()
    assert window._current_graph().series[0].q_range == (None, None)
    assert "not a finite number" in inspector.range_message.text()
    inspector.q_min.setText("0,01")  # decimal comma
    inspector.q_min.editingFinished.emit()
    assert window._current_graph().series[0].q_range == (0.01, None)
    assert inspector.range_message.isHidden()


def test_l11_case_only_template_rename(tmp_path):
    from bernardyn.core.models import GraphDocument
    from bernardyn.template.graph_templates import rename_template, save_template

    path = save_template(tmp_path / "mytemplate", GraphDocument(), "mytemplate")
    renamed = rename_template(path, "MyTemplate")
    assert renamed.name.startswith("MyTemplate")
    assert [item.name for item in tmp_path.iterdir()] == [renamed.name]


def test_l13_doctor_refuses_pyside6_below_the_floor():
    from bernardyn.diagnostics import _pyside6_supported

    assert not _pyside6_supported("6.7.3")
    assert not _pyside6_supported("6.9.1")
    assert not _pyside6_supported("6.10.0")
    assert _pyside6_supported("6.9.3")


def test_l16_bw_preset_keeps_symbol_only_series_and_c5_scales_visible_series():
    from bernardyn.core.colorscales import apply_series_preset, sample_scale
    from bernardyn.core.controller import PALETTE
    from bernardyn.core.models import SeriesStyle, SeriesView

    points = SeriesView(dataset_id="1" * 32, style=SeriesStyle(line_style="none", symbol="o"))
    line = SeriesView(dataset_id="2" * 32, style=SeriesStyle(symbol=None))
    first, second = apply_series_preset([points, line], "bw", PALETTE)
    assert first.style.line_style == "none" and first.style.symbol == "o"
    assert second.style.symbol is None
    hidden = replace(line, visible=False)
    shown = SeriesView(dataset_id="3" * 32)
    result = apply_series_preset([points, hidden, shown], "viridis", PALETTE)
    assert [view.style.color for view in (result[0], result[2])] == sample_scale("viridis", 2)
    assert result[1].style.color == hidden.style.color


def test_l19_headless_render_does_not_leave_the_platform_variable(monkeypatch, tmp_path):
    import os

    from bernardyn.api import render_2d_image

    # A QApplication already exists in the test process; the variable must
    # not be changed when one does.
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    from bernardyn.core.models import GraphDocument

    render_2d_image(GraphDocument(), {}, tmp_path / "x.png")
    assert "QT_QPA_PLATFORM" not in os.environ


def test_l20_itx_strings_and_non_finite_numbers():
    from bernardyn.io.curve_export import _igor_number, _igor_string

    assert _igor_string('a\\b "q"\nnext') == "a\\\\b 'q' next"
    assert [_igor_number(v) for v in (float("nan"), float("inf"), -float("inf"))] == [
        "NaN", "INF", "-INF",
    ]


def test_l22_corrupt_snapshot_is_recomputed(tmp_path):
    import h5py

    from bernardyn.io.container import load_package

    controller = ApplicationController()
    graph_id = controller.workspace.graphs[0].id
    controller.add_dataset(_dataset(), graph_id=graph_id)
    path = controller.save(tmp_path / "p.bernardyn.h5")
    series_id = controller.workspace.graphs[0].series[0].id
    with h5py.File(path, "r+") as handle:
        del handle[f"graphs/{graph_id}/series/{series_id}"].attrs["dataset_id"]
    loaded = load_package(path)
    assert any("snapshot unreadable" in warning for warning in loaded.warnings)
    reopened = ApplicationController()
    reopened.open_package(path)
    assert series_id in reopened.snapshots[graph_id]


def test_l23_cli_refuses_one_parameter_set_for_several_inputs(tmp_path):
    from bernardyn.cli import _request_from_args, build_parser

    args = build_parser().parse_args(
        ["create", "--recipe", "dimensionless_kratky", "--input", "a.dat", "--input", "b.dat",
         "--parameter", "I0=1", "--parameter", "Rg=30"]
    )
    with pytest.raises(ValueError, match="one sample"):
        _request_from_args(args)


def test_c1_simple_fit_result_is_read_once_per_file_version(monkeypatch, tmp_path):
    pytest.importorskip("pyirena.io.nxcansas_simple_fits")
    import pyirena.io.nxcansas_simple_fits as simple_fits

    from bernardyn.io import sources

    calls = []
    monkeypatch.setattr(
        simple_fits,
        "load_simple_fit_results",
        lambda path: calls.append(path) or {"model": "Guinier", "params": {"I0": 1.0, "Rg": 2.0}},
    )
    path = tmp_path / "x.h5"
    path.write_bytes(b"a")
    for _ in range(3):
        sources._pyirena_fit_metadata(path, "")
    assert len(calls) == 1
    path.write_bytes(b"changed")
    sources._pyirena_fit_metadata(path, "")
    assert len(calls) == 2
