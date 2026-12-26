"""File browser preview: temporary curves in the active graph.

A mixin of :class:`bernardyn.gui.main_window.MainWindow`, split out of
that module unchanged (TODO Q04).
"""

from __future__ import annotations

from pathlib import Path

from bernardyn.core.models import GraphDocument
from bernardyn.gui.dataset_filters import (
    graph_curve_categories,
    graph_takes_iq,
    result_curve_category,
)
from bernardyn.gui.graph_page import GraphPage
from bernardyn.gui.workers import (
    PreviewLoadWorker,
)
from bernardyn.io.access import preload_readers
from bernardyn.io.result_batch import IQ_KIND

__all__ = [
    "PreviewMixin",
]


class PreviewMixin:
    """File browser preview: temporary curves in the active graph."""

    def _preview_file(self, path: Path | None) -> None:
        """Show *path*'s checked I(Q) data as a temporary curve in the active graph."""
        self._preview_token += 1
        if self._preview_worker is not None:
            self.thread_pool.tryTake(self._preview_worker)
            self._preview_worker = None
        panel = self.files_panel
        page = self._current_page()
        graph = self._current_graph()
        if path is None or not isinstance(page, GraphPage) or graph is None:
            self._clear_preview()
            if path is not None:
                panel.show_message("Preview needs a graph.")
            return
        path = Path(path)
        selector = panel.selector
        if not selector.read_files(
            [path], lambda: self._preview_file(path) if selector.current_path == path else None
        ):
            panel.show_message(f"Preview: reading {path.name}…")
            return
        catalog = self.controller.workspace.datasets
        # I(Q) data (plain or Data + fit) only into an I(Q) graph; residuals
        # and distributions only into a graph that already compares them.
        takes_iq = graph_takes_iq(graph, catalog)
        compared = graph_curve_categories(graph, catalog)
        locations = selector.selected_locations([path]) if takes_iq else []
        checked_results = selector.selected_results([path])
        results = {
            analysis: shown
            for analysis, kinds in checked_results.items()
            if (
                shown := tuple(
                    kind
                    for kind in kinds
                    if (kind == IQ_KIND and takes_iq)
                    or (kind != IQ_KIND and result_curve_category(analysis, kind) in compared)
                )
            )
        }
        if not locations and not results:
            self._clear_preview()
            reasons = []
            if takes_iq and selector.unresolved_paths([path]):
                reasons.append(f"check the I(Q) data to show from {path.name}.")
            if checked_results:
                reasons.append(
                    "checked results show in a graph that already compares that kind "
                    "(Data + fit: in an I(Q) graph)."
                )
            if not takes_iq:
                reasons.append(
                    "this graph shows residuals or distributions; I(Q) data preview in an I(Q) graph."
                )
            if not reasons:
                reasons.append(f"{path.name} has nothing checked to show.")
            panel.show_message("Preview: " + " Also, ".join(reasons))
            return
        worker = PreviewLoadWorker(
            self.controller,
            path,
            locations,
            results,
            selector.q_unit.currentText(),
            selector.error_fraction.value() / 100.0,
            self._preview_token,
        )
        worker.signals.loaded.connect(self._preview_loaded)
        worker.signals.failed.connect(self._preview_failed)
        self._preview_worker = worker
        preload_readers()  # first imports on the GUI thread, never in a worker
        panel.show_message(f"Preview: loading {Path(path).name}…")
        self.thread_pool.start(worker)

    def _preview_loaded(self, token: int, items) -> None:
        if token != self._preview_token:
            return
        self._preview_worker = None
        page = self._current_page()
        graph = self._current_graph()
        if not isinstance(page, GraphPage) or graph is None:
            return
        if self._preview_page is not page:
            self._clear_preview()
        self._preview_datasets = list(items)
        if self._show_preview(page, graph):
            names = ", ".join(dataset.label for dataset, _ in self._preview_datasets)
            self.files_panel.show_message(f"Preview: {names}. Add or Replace to keep it.")

    def _show_preview(self, page: GraphPage, graph: GraphDocument) -> bool:
        """Draw the loaded preview data in *graph*'s current view."""
        datasets = [dataset for dataset, _ in self._preview_datasets]
        solid = [flag for _, flag in self._preview_datasets]
        try:
            snapshots = self.controller.preview_series(graph.id, datasets)
        except ValueError as exc:
            self._clear_preview()
            self.files_panel.show_message(f"Preview not available in this view: {exc}")
            return False
        if not page.set_preview(snapshots, solid):
            self._preview_datasets = []
            self.files_panel.show_message("Preview works in 2D graphs.")
            return False
        self._preview_page = page
        return True

    def _refresh_preview(self) -> None:
        """Follow view and axis changes of the previewed graph without reloading."""
        page = self._current_page()
        graph = self._current_graph()
        if page is self._preview_page and graph is not None and self._preview_datasets:
            self._show_preview(page, graph)

    def _end_preview(self) -> None:
        """The real series replaces the preview of the same data."""
        self._preview_token += 1
        self._clear_preview()

    def _preview_failed(self, token: int, message: str) -> None:
        if token != self._preview_token:
            return
        self._preview_worker = None
        self._clear_preview()
        self.files_panel.show_message(f"Preview failed: {message}")

    def _clear_preview(self) -> None:
        self._preview_datasets = []
        if self._preview_page is not None:
            try:
                self._preview_page.set_preview(())
            except RuntimeError:
                pass  # the tab was closed and its widgets deleted
            self._preview_page = None
