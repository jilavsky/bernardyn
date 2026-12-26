"""Loading data: discovery, load batches, background reads.

A mixin of :class:`bernardyn.gui.main_window.MainWindow`, split out of
that module unchanged (TODO Q04).
"""

from __future__ import annotations

import logging
from pathlib import Path

from bernardyn.core.controller import (
    metadata_parameter,
)
from bernardyn.gui._qt import (
    QApplication,
    QInputDialog,
    QMessageBox,
)
from bernardyn.gui.dialogs import (
    HDFMappingDialog,
    LocationDialog,
    SeriesTransformParameterDialog,
)
from bernardyn.gui.undo_commands import (
    DatasetImportCommand,
)
from bernardyn.gui.window_support import (
    _edit_error_text,
    log_failure,
)
from bernardyn.gui.workers import (
    BackgroundJob,
    SourceLoadWorker,
)
from bernardyn.io.access import preload_readers

__all__ = [
    "LoadingMixin",
]

log = logging.getLogger(__name__)


class LoadingMixin:
    """Loading data: discovery, load batches, background reads."""

    def _open_data_paths(self, paths: list[Path], *, use_preferred: bool) -> None:
        graph = self._current_graph()
        if graph is None:
            return
        q_unit = "1/A"
        error_fraction = 0.05
        text_paths = [path for path in paths if path.suffix.lower() in (".dat", ".txt", ".csv")]
        if text_paths:
            q_unit, ok = QInputDialog.getItem(
                self,
                "Text data Q unit",
                "Q unit for selected text data:",
                ["1/A", "1/nm", "1/pm", "1/um", "1/mm"],
                0,
                False,
            )
            if not ok:
                return
            error_percent, ok = QInputDialog.getDouble(
                self,
                "Missing text uncertainty",
                "Synthesized intensity uncertainty for selected text data (%):",
                5.0,
                0.0001,
                100.0,
                3,
            )
            if not ok:
                return
            error_fraction = error_percent / 100.0
        if paths:
            self.user_state.set("last_data_folder", str(paths[0].parent))
            self.user_state.save()
        discover = self.controller.sources.discover_path

        def read(is_cancelled):
            found: dict[Path, object] = {}
            for path in paths:
                if is_cancelled():
                    return None
                try:
                    found[path] = discover(path)
                except Exception as exc:
                    found[path] = exc
            return found

        def finish(found) -> None:
            if found is not None:
                self._open_discovered(
                    paths, found, graph.id, q_unit, error_fraction, use_preferred=use_preferred
                )

        # Discovery reads every file; do it off the GUI thread (TODO B13).
        self._start_job(read, finish, "Reading data files")

    def _open_discovered(
        self,
        paths: list[Path],
        found: dict,
        graph_id: str,
        q_unit: str,
        error_fraction: float,
        *,
        use_preferred: bool,
    ) -> None:
        """Ask about unknown layouts and multi-curve files, then load (Open data)."""
        locations_to_load = []
        for path in paths:
            try:
                locations = found[path]
                if isinstance(locations, Exception):
                    raise locations
            except Exception as exc:
                if path.suffix.lower() in (".h5", ".hdf5", ".hdf", ".nxs"):
                    try:
                        dialog = HDFMappingDialog(path, self)
                    except OSError as error:
                        # Truncated, or still being written: report it and
                        # go on with the rest of the batch.
                        QMessageBox.warning(self, "Data discovery", f"{path.name}: {error}")
                        continue
                    if dialog.exec() != dialog.DialogCode.Accepted:
                        continue
                    locations = [dialog.location()]
                else:
                    QMessageBox.warning(self, "Data discovery", str(exc))
                    continue
            if use_preferred:
                locations = self.controller.sources.select_preferred_locations(locations)
            elif len(locations) > 1:
                dialog = LocationDialog(locations, self)
                if dialog.exec() != dialog.DialogCode.Accepted:
                    continue
                locations = dialog.selected()
            locations_to_load.extend(locations)
        self._queue_locations(locations_to_load, graph_id, q_unit, error_fraction)

    def _queue_locations(
        self,
        locations,
        graph_id: str,
        q_unit: str,
        error_fraction: float,
        *,
        replace_series_ids: tuple[str, ...] | None = None,
    ) -> None:
        locations = list(locations)
        if not locations:
            return
        self._next_load_batch_id += 1
        batch_id = self._next_load_batch_id
        batch = {
            "workspace_id": self.controller.workspace.id,
            "workspace_generation": self.controller.workspace_generation,
            "graph_id": graph_id,
            "workers": set(),
            "finished": set(),
            "records": {},
            "failures": [],
            "failed_locations": [],
            "replace_series_ids": replace_series_ids,
            # Kept so the failure report can offer Retry with the same choices.
            "locations": locations,
            "q_unit": q_unit,
            "error_fraction": error_fraction,
        }
        self._load_batches[batch_id] = batch
        preload_readers()  # first imports on the GUI thread, never in a worker
        for ordinal, location in enumerate(locations):
            worker = SourceLoadWorker(
                self.controller,
                location,
                graph_id,
                q_unit,
                error_fraction,
                batch["workspace_id"],
                batch["workspace_generation"],
                batch_id,
                ordinal,
            )
            batch["workers"].add(worker)
            worker.signals.loaded.connect(self._source_loaded)
            worker.signals.failed.connect(
                lambda message, source=worker: self._source_failed(message, source)
            )
            worker.signals.finished.connect(self._worker_finished)
            self._workers.add(worker)
            self.thread_pool.start(worker)
        self.statusBar().showMessage("Loading data…")

    def _source_loaded(self, record, worker: SourceLoadWorker) -> None:
        batch = self._load_batches.get(worker.batch_id)
        if batch is None or worker.cancelled:
            return
        # Defer mutations until every selected source completes.  This keeps
        # selection order and makes the batch a single undoable operation.
        batch["records"][worker.ordinal] = record

    def _source_failed(self, message: str, worker: SourceLoadWorker) -> None:
        """Record a failed file in its batch; reported once when the batch ends.

        Failures after Cancel loading are dropped (review 2026-12, L3).
        """
        batch = self._load_batches.get(worker.batch_id)
        if batch is None or worker.cancelled:
            return
        batch.setdefault("failures", []).append(message)
        location = getattr(worker, "location", None)
        if location is not None:
            batch.setdefault("failed_locations", []).append(location)

    def _worker_finished(self, worker) -> None:
        self._workers.discard(worker)
        batch = self._load_batches.get(worker.batch_id)
        message = None
        if batch is not None:
            batch["finished"].add(worker)
            if batch["finished"] == batch["workers"]:
                message = self._finish_batch(worker, batch)
        self._finish_idle_loading(message)

    def _finish_batch(self, worker: SourceLoadWorker, batch: dict) -> str | None:
        """Import a completed batch as one undo step; return the status text."""
        self._load_batches.pop(worker.batch_id, None)
        failures: list[str] = batch.get("failures", [])
        current = self.controller.workspace
        graph_id = batch["graph_id"]
        graph_open = (
            current.id == batch["workspace_id"]
            and self.controller.workspace_generation == batch["workspace_generation"]
            and any(graph.id == graph_id for graph in current.graphs)
        )
        retry = (
            self._report_load_failures(batch, can_retry=graph_open and not worker.cancelled)
            if failures
            else None
        )
        failed_note = f"; {len(failures)} file(s) failed" if failures else ""
        if worker.cancelled:
            return "Loading cancelled"
        if not graph_open:
            # Say so instead of dropping the data silently.
            return "Loaded data discarded: its graph or workspace was closed during loading"
        if retry and batch.get("replace_series_ids"):
            # Replace pairs files with series by position; it needs the whole
            # selection, so the whole batch is loaded again.
            self._requeue(batch, retry)
            return f"Loading {len(retry)} file(s) again"
        if retry:
            self._requeue(batch, retry)
            failed_note = f"; loading {len(retry)} failed file(s) again"
        if not batch["records"]:
            return f"Nothing loaded{failed_note}"
        datasets = [batch["records"][ordinal].to_dataset() for ordinal in sorted(batch["records"])]
        try:
            accepted, parameters = self._ask_transform_parameters(datasets, graph_id)
            if not accepted:
                return "Data import cancelled"
            replace_ids = batch["replace_series_ids"]
            if replace_ids:
                self.controller.validate_series_replacement(
                    graph_id, replace_ids, datasets, transform_parameters=parameters
                )
                command = DatasetImportCommand(
                    self, datasets, graph_id, parameters, replace_series_ids=replace_ids
                )
                done = f"Replaced {len(datasets)} series"
            else:
                self.controller.validate_add_datasets(
                    datasets, graph_id=graph_id, transform_parameters=parameters
                )
                command = DatasetImportCommand(self, datasets, graph_id, parameters)
                done = f"Loaded {len(datasets)} dataset(s)"
            # The command renders the graph; nothing is left for later.
            self.undo_stack.push(command)
            return done + failed_note
        except Exception as exc:
            log_failure("Load error", exc)
            QMessageBox.warning(self, "Load error", _edit_error_text(exc))
            return None

    def _report_load_failures(self, batch: dict, *, can_retry: bool) -> list | None:
        """Show a batch's failed files once; return the locations to load again.

        Retry is offered when the files can be loaded again into the same
        graph: the failed ones for Add, the whole selection for Replace.
        """
        failures: list[str] = batch.get("failures", [])
        shown = failures[:12] + ([f"… and {len(failures) - 12} more"] if len(failures) > 12 else [])
        text = f"{len(failures)} file(s) could not be loaded:\n\n" + "\n".join(shown)
        if batch.get("replace_series_ids"):
            candidates = list(batch.get("locations") or ())
            hint = "Retry loads the whole selection again (Replace needs every file)."
        else:
            candidates = list(batch.get("failed_locations") or ())
            hint = "Retry loads the failed file(s) again, for example after a drive reconnects."
        if not (can_retry and candidates and "q_unit" in batch):
            QMessageBox.warning(self, "Load error", text)
            return None
        answer = QMessageBox.warning(
            self,
            "Load error",
            f"{text}\n\n{hint}",
            QMessageBox.StandardButton.Retry | QMessageBox.StandardButton.Close,
            QMessageBox.StandardButton.Close,
        )
        return candidates if answer == QMessageBox.StandardButton.Retry else None

    def _requeue(self, batch: dict, locations: list) -> None:
        self._queue_locations(
            locations,
            batch["graph_id"],
            batch["q_unit"],
            batch["error_fraction"],
            replace_series_ids=batch.get("replace_series_ids"),
        )

    def _finish_idle_loading(self, message: str | None = None) -> None:
        """Once no load is running, refresh the lists and show *message*.

        Each batch's import command renders its own graph, once.  (A set of
        graphs to render again here made every import render twice, and a
        stale id in it once broke all later loads, review 2026-12 M1.)
        """
        if self._workers:
            return
        self._refresh_dataset_list()
        self._sync_inspector()
        if message:
            self.statusBar().showMessage(message, 5000)
        else:
            self.statusBar().showMessage("Ready", 2000)

    def _ask_transform_parameters(self, datasets, graph_id: str) -> tuple[bool, list | None]:
        """View parameters for incoming data: (accepted, per-dataset rows or None).

        Values carried by the data are used as they are; the user is asked
        only when the graph's view needs one that some dataset lacks.
        """
        transform = self.controller.transforms.get(
            self.controller.workspace.graph(graph_id).view_transform_id
        )
        parameter_rows = []
        needs_prompt = False
        for dataset in datasets:
            initial = {
                parameter.id: value
                for parameter in transform.parameters
                if (value := metadata_parameter(dataset, parameter.id)) is not None
            }
            needs_prompt |= any(
                parameter.required and parameter.id not in initial
                for parameter in transform.parameters
            )
            parameter_rows.append((dataset.id, dataset.label, initial))
        if not needs_prompt:
            return True, None
        dialog = SeriesTransformParameterDialog(transform, parameter_rows, self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return False, None
        values = dialog.values()
        return True, [values[dataset.id] for dataset in datasets]

    def _start_job(self, work, on_done, label: str) -> BackgroundJob:
        preload_readers()  # first imports on the GUI thread, never in a worker
        job = BackgroundJob(work, on_done, label)
        job.signals.done.connect(self._job_done)
        job.signals.failed.connect(self._job_failed)
        self._jobs[job] = (self.controller.workspace.id, self.controller.workspace_generation)
        self.statusBar().showMessage(f"{label}…")
        self.thread_pool.start(job)
        return job

    def _job_still_wanted(self, job: BackgroundJob) -> bool:
        started = self._jobs.pop(job, None)
        return (
            started is not None
            and not job.cancelled
            and started == (self.controller.workspace.id, self.controller.workspace_generation)
        )

    def _job_done(self, job: BackgroundJob, result) -> None:
        if self._job_still_wanted(job):
            self.statusBar().clearMessage()
            job.on_done(result)

    def _job_failed(self, job: BackgroundJob, message: str) -> None:
        if self._job_still_wanted(job):
            self.statusBar().clearMessage()
            QMessageBox.warning(self, job.label, message)

    def wait_for_jobs(self, msecs: int = 30000) -> bool:
        """Block until background reads end and their results are applied (tests)."""
        remaining = msecs
        while self._jobs and remaining > 0:
            self.thread_pool.waitForDone(20)
            QApplication.processEvents()
            remaining -= 20
        return not self._jobs

    def _cancel_loading(self) -> None:
        for worker in self._workers:
            worker.cancelled = True
        for job in self._jobs:
            job.cancelled = True
        self.files_panel.selector.cancel_reads()
        self.statusBar().showMessage("Cancelling data loads…", 3000)
