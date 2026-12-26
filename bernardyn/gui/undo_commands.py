"""Undo commands of the main window."""

from __future__ import annotations

import logging

from bernardyn.core.models import GraphDocument
from bernardyn.gui._qt import (
    QUndoCommand,
)

__all__ = [
    "DatasetImportCommand",
    "GraphEditCommand",
    "WorkspaceEditCommand",
]

log = logging.getLogger(__name__)


class GraphEditCommand(QUndoCommand):
    def __init__(
        self, window, before: GraphDocument, after: GraphDocument, recompute: bool, text: str
    ):
        super().__init__(text)
        self.window = window
        self.before = before
        self.after = after
        self.recompute = recompute
        # The resolved arrays shown before the edit.  Undo puts these back
        # exactly instead of recomputing them, so undoing an edit never turns
        # archived older-version snapshots into current-version data.
        self.before_snapshots: dict | None = None

    def redo(self) -> None:
        controller = self.window.controller
        snapshots = dict(controller.snapshots.get(self.after.id, {}))
        try:
            self.window._commit_graph(self.after, self.recompute)
        except Exception:
            # update_graph validates before mutating, so nothing changed.
            # An obsolete command is dropped by QUndoStack.push instead of
            # leaving an undo entry for an edit that never happened.
            self.setObsolete(True)
            raise
        if self.before_snapshots is None:
            self.before_snapshots = snapshots

    def undo(self) -> None:
        if self.before_snapshots is None:  # pragma: no cover - redo always runs first
            self.window._commit_graph(self.before, self.recompute)
            return
        controller = self.window.controller
        controller.workspace.replace_graph(self.before)
        controller.snapshots[self.before.id] = dict(self.before_snapshots)
        self.window._render_graph(self.before.id)
        self.window._refresh_dataset_list()
        self.window._sync_inspector()


class DatasetImportCommand(QUndoCommand):
    """One undoable import preserves both graph views and the dataset catalog.

    With ``replace_series_ids`` the datasets replace those series' data
    instead of being added (File browser "Replace selected series").
    """

    def __init__(
        self,
        window,
        datasets,
        graph_id: str,
        transform_parameters=None,
        series_styles=None,
        *,
        replace_series_ids: tuple[str, ...] | None = None,
    ) -> None:
        super().__init__("Replace datasets" if replace_series_ids else "Import datasets")
        self.window = window
        self.datasets = tuple(datasets)
        self.graph_id = graph_id
        self.transform_parameters = transform_parameters
        self.series_styles = series_styles
        self.replace_series_ids = replace_series_ids
        self.series_ids: tuple[str, ...] = ()
        self.before = None
        self.after = None

    def redo(self) -> None:
        if self.after is None:
            self.before = self.window._controller_state()
            try:
                if self.replace_series_ids:
                    views = self.window.controller.replace_series_datasets(
                        self.graph_id,
                        self.replace_series_ids,
                        self.datasets,
                        transform_parameters=self.transform_parameters,
                    )
                else:
                    views = self.window.controller.add_datasets(
                        self.datasets,
                        graph_id=self.graph_id,
                        transform_parameters=self.transform_parameters,
                        series_styles=self.series_styles,
                    )
            except Exception:
                self.window._restore_controller_state(self.before)
                self.setObsolete(True)
                raise
            self.series_ids = tuple(view.id for view in views)
            self.after = self.window._controller_state()
        else:
            self.window._restore_controller_state(self.after)
        self.window._render_graph(self.graph_id)
        self.window._refresh_dataset_list()
        # Selecting what just arrived sets up the File browser's correction
        # loop: a wrong file is fixed with "next file, Replace selected series".
        self.window._select_series(self.series_ids)
        self.window._sync_inspector()

    def undo(self) -> None:
        self.window._restore_controller_state(self.before)
        self.window._render_graph(self.graph_id)
        self.window._refresh_dataset_list()
        self.window._sync_inspector()


class WorkspaceEditCommand(QUndoCommand):
    """Undoable graph-tab lifecycle operation with snapshot restoration."""

    def __init__(self, window, text: str, action) -> None:
        super().__init__(text)
        self.window = window
        self.action = action
        self.before = None
        self.after = None

    def redo(self) -> None:
        if self.after is None:
            self.before = self.window._controller_state()
            try:
                self.action()
            except Exception:
                # A multi-step action may fail after earlier steps succeeded
                # (e.g. a later graph of a result import).  Roll all of it back.
                self.window._restore_controller_state(self.before)
                self.window._rebuild_tabs()
                self.setObsolete(True)
                raise
            self.after = self.window._controller_state()
        else:
            self.window._restore_controller_state(self.after)
        self.window._rebuild_tabs()

    def undo(self) -> None:
        self.window._restore_controller_state(self.before)
        self.window._rebuild_tabs()
