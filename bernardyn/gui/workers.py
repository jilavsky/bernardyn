"""Background workers of the main window (all on its one-thread pool)."""

from __future__ import annotations

import logging
from pathlib import Path

from bernardyn.gui._qt import (
    QObject,
    QRunnable,
    Signal,
)
from bernardyn.io.result_batch import load_result_batch, survey_results

__all__ = [
    "BackgroundJob",
    "BackgroundJobSignals",
    "PreviewLoadWorker",
    "PreviewSignals",
    "SourceLoadWorker",
    "WorkerSignals",
]

log = logging.getLogger(__name__)


class WorkerSignals(QObject):
    loaded = Signal(object, object)
    failed = Signal(str)
    finished = Signal(object)


class SourceLoadWorker(QRunnable):
    def __init__(
        self,
        controller,
        location,
        graph_id,
        q_unit,
        error_fraction,
        workspace_id,
        workspace_generation,
        batch_id,
        ordinal,
    ) -> None:
        super().__init__()
        self.controller = controller
        self.location = location
        self.graph_id = graph_id
        self.q_unit = q_unit
        self.error_fraction = error_fraction
        self.workspace_id = workspace_id
        self.workspace_generation = workspace_generation
        self.batch_id = batch_id
        self.ordinal = ordinal
        self.signals = WorkerSignals()
        self.cancelled = False

    def run(self) -> None:
        try:
            if self.cancelled:
                return
            record = self.controller.sources.load_location(
                self.location,
                q_unit=self.q_unit,
                error_fraction=self.error_fraction,
            )
            if not self.cancelled:
                self.signals.loaded.emit(record, self)
        except Exception as exc:
            log.warning("Could not load %s", self.location.display_name, exc_info=True)
            self.signals.failed.emit(f"{self.location.display_name}: {exc}")
        finally:
            self.signals.finished.emit(self)


class BackgroundJobSignals(QObject):
    # (job, result)
    done = Signal(object, object)
    # (job, message)
    failed = Signal(object, str)


class BackgroundJob(QRunnable):
    """Runs ``work(is_cancelled)`` on the window's one-thread pool.

    For file reads that used to run on the GUI thread (TODO B13).  The window
    hands the result to ``on_done`` on the GUI thread, unless Cancel loading
    or a workspace change came first.
    """

    def __init__(self, work, on_done, label: str) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.work = work
        self.on_done = on_done
        self.label = label
        self.cancelled = False
        self.signals = BackgroundJobSignals()

    def run(self) -> None:
        if self.cancelled:
            self.signals.done.emit(self, None)
            return
        try:
            result = self.work(lambda: self.cancelled)
        except Exception as exc:
            log.warning("%s failed", self.label, exc_info=True)
            self.signals.failed.emit(self, str(exc) or type(exc).__name__)
            return
        self.signals.done.emit(self, result)


class PreviewSignals(QObject):
    # (token, loaded records)
    loaded = Signal(int, object)
    # (token, message)
    failed = Signal(int, str)


class PreviewLoadWorker(QRunnable):
    """Loads the File browser's current file for preview curves.

    Emits ``(dataset, solid)`` pairs: I(Q) data and saved result curves, with
    fits flagged to be drawn solid.  Runs on the window's one-thread pool,
    like every data load: concurrent HDF5 opens over SSHFS-Win fail.
    """

    def __init__(
        self, controller, path, locations, results, q_unit, error_fraction, token: int
    ) -> None:
        super().__init__()
        # The window keeps the worker until it ends, so a queued one can be
        # taken back with QThreadPool.tryTake when the user moves on.
        self.setAutoDelete(False)
        self.controller = controller
        self.path = Path(path)
        self.locations = tuple(locations)
        # {analysis: kinds} of saved results to show
        self.results = dict(results)
        self.q_unit = q_unit
        self.error_fraction = error_fraction
        self.token = token
        self.signals = PreviewSignals()

    def run(self) -> None:
        try:
            items = [
                (
                    self.controller.sources.load_location(
                        location, q_unit=self.q_unit, error_fraction=self.error_fraction
                    ).to_dataset(),
                    False,
                )
                for location in self.locations
            ]
            if self.results:
                survey = survey_results([self.path])
                for analysis, kinds in self.results.items():
                    batch = load_result_batch(survey, analysis, kinds)
                    if batch.skipped and not (batch.iq or batch.curves):
                        raise ValueError(batch.skipped[0][1])
                    for _, bundle in batch.iq:
                        for record in bundle.records:
                            role = record.metadata["bernardyn_result"]["role"]
                            items.append((record.to_dataset(), role == "fit"))
                    for curves in batch.curves.values():
                        items.extend((bundle.curve, False) for _, bundle in curves)
        except Exception as exc:
            log.debug("Could not preview %s", self.path, exc_info=True)
            self.signals.failed.emit(self.token, str(exc) or type(exc).__name__)
            return
        self.signals.loaded.emit(self.token, items)
