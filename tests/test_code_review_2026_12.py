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
