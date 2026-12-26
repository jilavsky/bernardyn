"""Controller-driven Bernardyn desktop workbench."""

from __future__ import annotations

import base64
import json
import logging
import re
from dataclasses import replace
from pathlib import Path

from bernardyn import __version__
from bernardyn._docs import docs_url
from bernardyn.core.colorscales import COLOR_SCALES, apply_series_preset
from bernardyn.core.controller import (
    PALETTE,
    ApplicationController,
    describe_uncertainty,
    metadata_parameter,
)
from bernardyn.core.models import AxisSpec, GenericCurve, GraphDocument
from bernardyn.core.units import axis_label
from bernardyn.gui import raised_buttons
from bernardyn.gui._qt import (
    QAbstractItemView,
    QAction,
    QApplication,
    QCloseEvent,
    QComboBox,
    QDesktopServices,
    QDockWidget,
    QEvent,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QKeySequence,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QLockFile,
    QMainWindow,
    QMenu,
    QMessageBox,
    QObject,
    QPrintDialog,
    QPrinter,
    QPushButton,
    QRunnable,
    QStandardPaths,
    Qt,
    QTabWidget,
    QThreadPool,
    QTimer,
    QUndoCommand,
    QUndoStack,
    QUrl,
    QVBoxLayout,
    QWidget,
    Signal,
)
from bernardyn.gui.dataset_filters import (
    DATASET_FILTERS,
    dataset_category_label,
    graph_curve_categories,
    graph_takes_iq,
    matches_dataset_filter,
    result_curve_category,
)
from bernardyn.gui.dialogs import (
    FILE_BROWSER_MIME_TYPE,
    ChecklistDialog,
    DataFileSelectorDialog,
    GraphSelectionDialog,
    HDFMappingDialog,
    LocationDialog,
    SeriesTransformParameterDialog,
)
from bernardyn.gui.file_browser_panel import FileBrowserPanel
from bernardyn.gui.graph_page import GraphPage, OutputPreviewDialog, PreviewPage
from bernardyn.gui.inspector import InspectorWidget
from bernardyn.io.container import ensure_package_suffix, load_package
from bernardyn.io.igor import export_datasets_to_h5xp
from bernardyn.io.result_batch import IQ_KIND, ResultBatch, load_result_batch, survey_results
from bernardyn.renderers import builtin_renderers
from bernardyn.state import UserState
from bernardyn.template.graph_templates import (
    TEMPLATE_SUFFIX,
    apply_template,
    load_template,
    rename_template,
    save_template,
    template_file_name,
    template_folder,
    template_summary,
)

log = logging.getLogger(__name__)

LAST_WORKSPACE_PATH_KEY = "last_workspace_path"
RECENT_WORKSPACES_KEY = "recent_workspace_paths"
RECENT_WORKSPACES_LIMIT = 10
FILES_PANEL_KEY = "files_panel"
DATA_SELECTOR_KEY = "data_selector"


def _documentation_url() -> QUrl:
    """Return the online documentation home page on Read the Docs."""
    return QUrl(docs_url("home"))


_UNDO_OVERRIDE_PREFIX = re.compile(r"^Error calling Python override of \w+::\w+\(\): ")


def _edit_error_text(exc: BaseException) -> str:
    """Return the message of an exception raised inside an undo command.

    PySide re-raises such exceptions with a prefix naming the C++ override,
    which is noise to a user.
    """
    return _UNDO_OVERRIDE_PREFIX.sub("", str(exc))


LAST_EXPORT_FOLDER_KEY = "last_export_folder"


def _safe_file_stem(text: str, fallback: str) -> str:
    """A file name made from a title: ``/`` or ``:`` must not become a path."""
    safe = "".join(char if char.isalnum() or char in "-_ ." else "_" for char in text).strip(" .")
    return safe or fallback


def _same_graph(first: GraphDocument, second: GraphDocument) -> bool:
    """Compare two graph documents; anything not comparable counts as changed.

    The graph dataclasses hold no arrays, but ``renderer_config`` and
    ``extras`` are free-form mappings and might.
    """
    try:
        return bool(first == second)
    except (TypeError, ValueError):
        return False


def _results_in_file(path: Path) -> dict[str, tuple[str, tuple[str, ...]]]:
    """Saved pyIrena results in one file, {analysis: (title, kinds)}, for the selector."""
    (found,) = survey_results([path]).files
    if found.error is not None:
        raise ValueError(found.error)
    return {
        analysis: (descriptor.title, found.kinds[analysis])
        for analysis, descriptor in found.descriptors.items()
    }


def _skipped_text(skipped) -> str:
    lines = [f"{path.name}: {reason}" for path, reason in skipped[:12]]
    if len(skipped) > 12:
        lines.append(f"… and {len(skipped) - 12} more")
    return "\n".join(lines)


class WorkerSignals(QObject):
    loaded = Signal(object, object)
    failed = Signal(str)
    finished = Signal(object)


class SourceLoadWorker(QRunnable):
    def __init__(
        self, controller, location, graph_id, q_unit, error_fraction,
        workspace_id, workspace_generation, batch_id, ordinal,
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
            self.signals.failed.emit(self.token, str(exc) or type(exc).__name__)
            return
        self.signals.loaded.emit(self.token, items)


class GraphEditCommand(QUndoCommand):
    def __init__(self, window, before: GraphDocument, after: GraphDocument, recompute: bool, text: str):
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


class DatasetListWidget(QListWidget):
    """Dataset list that keeps internal reordering and accepts local file drops."""

    pathsDropped = Signal(object)
    #: Files dragged from the File browser; added with its current choices.
    browserPathsDropped = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        # QAbstractItemView receives external drops through this scroll
        # area's viewport, not through the QListWidget itself.  This matters
        # especially when the list has no rows yet.
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)

    @staticmethod
    def _local_paths(event) -> list[Path]:
        mime_data = event.mimeData()
        if not mime_data.hasUrls():
            return []
        return [Path(url.toLocalFile()) for url in mime_data.urls() if url.isLocalFile()]

    def _handle_external_drop(self, event) -> bool:
        paths = self._local_paths(event)
        if not paths:
            return False
        if event.type() == QEvent.Type.Drop:
            if event.mimeData().hasFormat(FILE_BROWSER_MIME_TYPE):
                self.browserPathsDropped.emit(paths)
            else:
                self.pathsDropped.emit(paths)
        event.acceptProposedAction()
        return True

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._handle_external_drop(event):
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._handle_external_drop(event):
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._handle_external_drop(event):
            return
        super().dropEvent(event)

    def viewportEvent(self, event) -> bool:  # noqa: N802 - Qt API
        if event.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            if self._handle_external_drop(event):
                return True
        return super().viewportEvent(event)


class MainWindow(QMainWindow):
    newWindowRequested = Signal()
    openWorkspaceRequested = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Bernardyn")
        self.resize(1500, 900)
        self.controller = ApplicationController()
        self.renderers = builtin_renderers()
        # Source files load one at a time.  h5py already serializes HDF5 calls,
        # so parallel loads gain nothing, and opening a whole series at once
        # over an SSHFS-Win network drive makes every file after the first
        # fail with a spurious "HDF5 group not found".
        self.thread_pool = QThreadPool(self)
        self.thread_pool.setMaxThreadCount(1)
        # Background file reads (BackgroundJob), with the workspace they were
        # started for: (workspace id, generation).
        self._jobs: dict[BackgroundJob, tuple[str, int]] = {}
        self._workers: set[SourceLoadWorker] = set()
        self._load_batches: dict[int, dict] = {}
        self._next_load_batch_id = 0
        self._output_previews: list[OutputPreviewDialog] = []
        # File browser preview: the newest request wins; older results are dropped.
        self._preview_token = 0
        self._preview_worker: PreviewLoadWorker | None = None
        self._preview_page: GraphPage | None = None
        self._preview_datasets: list = []
        self._refreshing_dataset_list = False
        self._startup_restore_pending = True
        self.user_state = UserState()
        self._lock_failure: str | None = None
        self._workspace_lock: QLockFile | None = None
        self._locked_workspace_path: Path | None = None
        self.undo_stack = QUndoStack(self)
        # Whether the document differs from the last saved package is derived
        # from content, never restored from an Undo snapshot (see
        # _sync_dirty_with_saved).  None: nothing on disk matches any state.
        self._saved_signature = self._content_signature()
        self.undo_stack.indexChanged.connect(self._sync_dirty_with_saved)
        self.tabs = QTabWidget(self)
        self.tabs.setTabsClosable(True)
        self.tabs.currentChanged.connect(self._active_tab_changed)
        self.tabs.tabCloseRequested.connect(self._close_tab)
        # Files dropped on a tab go to that graph (see eventFilter).
        self.tabs.tabBar().setAcceptDrops(True)
        self.tabs.tabBar().installEventFilter(self)
        self.setCentralWidget(self.tabs)
        self.dataset_list = DatasetListWidget(self)
        self.dataset_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.dataset_list.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.dataset_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.dataset_list.setDragEnabled(True)
        self.dataset_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.dataset_list.pathsDropped.connect(self._dropped_data_paths)
        self.dataset_list.browserPathsDropped.connect(self._add_from_files_panel)
        self.dataset_list.customContextMenuRequested.connect(self._dataset_context_menu)
        self.dataset_list.model().rowsMoved.connect(
            lambda *_: QTimer.singleShot(0, self._dataset_list_reordered)
        )
        self.inspector = InspectorWidget(self.controller.transforms, self)
        self.inspector.graphChanged.connect(self._queue_graph_change)
        self.inspector.seriesListChanged.connect(
            lambda graph, recompute, text: self._queue_graph_change(
                graph, recompute, text, series_edit=True
            )
        )
        self.inspector.transformRequested.connect(self._set_transform)
        self.inspector.resetRequested.connect(self._reset_graph_defaults)
        self.inspector.outputPreviewRequested.connect(self._preview_output)
        self.inspector.autoscaleRequested.connect(self._autoscale_current_graph)
        self._build_docks()
        self._build_actions()
        self._build_menus()
        self.version_indicator = QLabel(f"Bernardyn {__version__}", self)
        self.version_indicator.setObjectName("versionIndicator")
        self.statusBar().addPermanentWidget(self.version_indicator)
        self.workspace_indicator = QLabel(self)
        self.workspace_indicator.setObjectName("workspaceIndicator")
        self.statusBar().addPermanentWidget(self.workspace_indicator)
        self._update_workspace_indicator()
        self.statusBar().showMessage("Ready")
        self._rebuild_tabs()
        # The remembered folder may be on a network drive; list it only once
        # the window exists, so an unreachable drive cannot delay startup.
        QTimer.singleShot(
            0, lambda: self.files_panel.start(self.user_state.get("last_data_folder"))
        )

    def _build_docks(self) -> None:
        # Qt's default allows tabbing panels but not nesting, so the File
        # browser and the Data browser could be placed side by side only by
        # code (Reset panel layout), never by dragging.  Tabs go on top, where
        # a panel tabbed behind another is easy to see.
        self.setDockOptions(
            QMainWindow.DockOption.AnimatedDocks
            | QMainWindow.DockOption.AllowTabbedDocks
            | QMainWindow.DockOption.AllowNestedDocks
        )
        self.setTabPosition(Qt.DockWidgetArea.AllDockWidgetAreas, QTabWidget.TabPosition.North)
        self.datasets_dock = QDockWidget("Data browser — active graph", self)
        self.datasets_dock.setObjectName("datasetsDock")
        data_widget = QWidget(self.datasets_dock)
        layout = QVBoxLayout(data_widget)
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Show:", data_widget))
        self.dataset_filter = QComboBox(data_widget)
        for label, filter_id in DATASET_FILTERS:
            self.dataset_filter.addItem(label, filter_id)
        self.dataset_filter.setToolTip("Filter the data shown in this graph without changing the graph.")
        self.dataset_filter.currentIndexChanged.connect(self._refresh_dataset_list)
        filter_row.addWidget(self.dataset_filter, 1)
        layout.addLayout(filter_row)
        # Both entry points open the same data selector, which lists I(Q) data
        # and saved pyIrena results side by side; the catalog reuses anything
        # already loaded.
        open_button = QPushButton("Add data…", data_widget)
        open_button.setToolTip("Choose files, then add their I(Q) data, saved pyIrena results, or both.")
        open_button.clicked.connect(self._open_data)
        open_folder_button = QPushButton("Open folder…", data_widget)
        open_folder_button.setToolTip(
            "Browse, sort, and filter a folder, then add I(Q) data, saved pyIrena results, or both."
        )
        open_folder_button.clicked.connect(self._open_folder)
        add_catalog_button = QPushButton("Add from workspace…", data_widget)
        add_catalog_button.setToolTip("Add data or results already loaded in this workspace.")
        add_catalog_button.clicked.connect(self._add_from_workspace)
        remove_button = QPushButton("Remove selected from graph", data_widget)
        remove_button.clicked.connect(self._remove_datasets)
        raised_buttons.set_role(remove_button, "stop")
        cancel_button = QPushButton("Cancel loading", data_widget)
        cancel_button.clicked.connect(self._cancel_loading)
        raised_buttons.set_role(cancel_button, "stop")
        button_grid = QGridLayout()
        button_grid.addWidget(open_button, 0, 0)
        button_grid.addWidget(open_folder_button, 0, 1)
        button_grid.addWidget(add_catalog_button, 1, 0, 1, 2)
        layout.addLayout(button_grid)
        layout.addWidget(self.dataset_list, 1)
        action_grid = QGridLayout()
        action_grid.addWidget(remove_button, 0, 0)
        action_grid.addWidget(cancel_button, 0, 1)
        layout.addLayout(action_grid)
        self.datasets_dock.setWidget(data_widget)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.datasets_dock)

        self.files_dock = QDockWidget("File browser", self)
        self.files_dock.setObjectName("fileBrowserDock")
        self.files_panel = FileBrowserPanel(
            self.controller.sources.discover_path,
            self.user_state.get(DATA_SELECTOR_KEY, {}),
            self.user_state.get(FILES_PANEL_KEY, {}),
            self.files_dock,
            discover_results=_results_in_file,
        )
        self.files_panel.addRequested.connect(self._add_from_files_panel)
        self.files_panel.replaceRequested.connect(
            lambda paths: self._add_from_files_panel(paths, replace_selected=True)
        )
        self.files_panel.stateChanged.connect(self._save_files_panel_state)
        self.files_panel.previewRequested.connect(self._preview_file)
        self.files_dock.setWidget(self.files_panel)
        self.files_dock.setMinimumWidth(300)
        self._place_files_dock()

        self.inspector_dock = QDockWidget("Graph inspector", self)
        self.inspector_dock.setObjectName("graphInspectorDock")
        inspector_widget = QWidget(self.inspector_dock)
        inspector_layout = QVBoxLayout(inspector_widget)
        inspector_layout.setContentsMargins(6, 6, 6, 0)
        self.documentation_button = QPushButton("Documentation", inspector_widget)
        self.documentation_button.setToolTip(
            "Open local documentation (or GitHub documentation after PyPI installation)"
        )
        raised_buttons.set_role(self.documentation_button, "help")
        self.documentation_button.clicked.connect(self._open_documentation)
        inspector_layout.addWidget(
            self.documentation_button, 0, Qt.AlignmentFlag.AlignRight
        )
        inspector_layout.addWidget(self.inspector, 1)
        self.inspector_dock.setWidget(inspector_widget)
        self.inspector_dock.setMinimumWidth(340)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.inspector_dock)
        # A floating panel is a macOS tool window, which the system hides
        # whenever Bernardyn is not the active app.  Keep torn-off panels
        # visible beside other apps (Finder, Matilda).  No effect elsewhere.
        for dock in (self.files_dock, self.datasets_dock, self.inspector_dock):
            dock.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow, True)

    def _action(self, text, slot, shortcut=None) -> QAction:
        action = QAction(text, self)
        action.triggered.connect(slot)
        if shortcut:
            action.setShortcut(shortcut)
        return action

    def _build_actions(self) -> None:
        self.new_workspace_action = self._action("New workspace", self._new_workspace, QKeySequence.StandardKey.New)
        self.new_window_action = self._action("New window", self.newWindowRequested.emit)
        self.open_data_action = self._action("Add data…", self._open_data, QKeySequence.StandardKey.Open)
        self.open_folder_action = self._action("Open folder…", self._open_folder, "Ctrl+Shift+F")
        self.browse_datasets_action = self._action("Browse data sets…", self._browse_datasets)
        self.workspace_properties_action = self._action(
            "Workspace properties…", self._workspace_properties
        )
        self.open_package_action = self._action("Open package…", self._open_package, "Ctrl+Shift+O")
        self.open_package_new_window_action = self._action(
            "Open workspace in new window…", self._open_package_in_new_window
        )
        self.import_graph_action = self._action("Import graph from package…", self._import_graph)
        self.save_action = self._action("Save", self._save, QKeySequence.StandardKey.Save)
        self.save_as_action = self._action("Save workspace package as…", self._save_workspace_as, QKeySequence.StandardKey.SaveAs)
        self.save_graph_action = self._action("Save graph package…", self._save_graph)
        self.export_image_action = self._action("Export image…", self._export_image, "Ctrl+E")
        self.output_preview_action = self._action("Preview output…", self._preview_output)
        self.print_action = self._action("Print graph…", self._print_graph, QKeySequence.StandardKey.Print)
        self.export_csv_action = self._action("Export displayed data as CSV…", self._export_csv)
        self.export_itx_action = self._action("Export displayed data as Igor ITX…", self._export_itx)
        self.export_h5xp_action = self._action("Export canonical data to Igor h5xp…", self._export_h5xp)
        self.copy_action = self._action("Copy graph image", self._copy_graph, QKeySequence.StandardKey.Copy)
        self.new_2d_action = self._action(
            "New 2D graph", lambda: self._new_graph("plot2d"), "Ctrl+Shift+N"
        )
        self.new_waterfall_action = self._action("New 3D waterfall", lambda: self._new_graph("opengl_waterfall"))
        self.new_surface_action = self._action("New 3D surface", lambda: self._new_graph("opengl_surface"))
        self.duplicate_graph_action = self._action("Duplicate graph", self._duplicate_graph)
        self.remove_unused_data_action = self._action(
            "Remove unused data from workspace…", self._remove_unused_data
        )
        self.recompute_action = self._action("Recompute with current version", self._recompute_graph)
        self.reset_graph_action = self._action("Reset graph to defaults…", self._reset_graph_defaults)
        self.color_preset_action = self._action(
            "Color preset", lambda: self._apply_series_preset("color")
        )
        self.bw_preset_action = self._action(
            "Black and white preset", lambda: self._apply_series_preset("bw")
        )
        self.scale_preset_actions = {
            key: self._action(label, lambda _=False, k=key: self._apply_series_preset(k))
            for key, label in COLOR_SCALES.items()
        }
        self.save_template_action = self._action("Save graph template…", self._save_template)
        self.apply_template_action = self._action("Apply graph template…", self._apply_template)
        self.rename_template_action = self._action("Rename graph template…", self._rename_template)
        self.delete_template_action = self._action("Delete graph template…", self._delete_template)
        self.undo_action = self.undo_stack.createUndoAction(self, "Undo")
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.redo_action = self.undo_stack.createRedoAction(self, "Redo")
        self.redo_action.setShortcut(QKeySequence.StandardKey.Redo)
        self.reopen_data_browser_action = self._action(
            "Open Data Browser", lambda: self._reopen_dock(self.datasets_dock, Qt.DockWidgetArea.LeftDockWidgetArea)
        )
        self.reopen_inspector_action = self._action(
            "Open Graph Inspector", lambda: self._reopen_dock(self.inspector_dock, Qt.DockWidgetArea.RightDockWidgetArea)
        )
        self.open_file_browser_action = self._action(
            "Open File Browser", self._show_files_dock, "Ctrl+Shift+B"
        )
        self.reset_panels_action = self._action("Reset panel layout", self._reset_all_panels)
        self.about_action = self._action("About Bernardyn", self._show_about)
        self.about_action.setMenuRole(QAction.MenuRole.AboutRole)

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        for action in (
            self.new_workspace_action, self.new_window_action, self.workspace_properties_action,
            self.open_data_action, self.open_folder_action, self.browse_datasets_action,
            self.open_package_action, self.open_package_new_window_action,
        ):
            file_menu.addAction(action)
        self.recent_workspaces_menu = file_menu.addMenu("Recent workspaces")
        self.recent_workspaces_menu.aboutToShow.connect(self._populate_recent_workspaces_menu)
        file_menu.addSeparator()
        for action in (
            self.import_graph_action, None, self.save_action, self.save_as_action,
            self.save_graph_action, None, self.export_image_action, self.copy_action,
            self.print_action, self.output_preview_action, self.export_csv_action,
            self.export_itx_action, self.export_h5xp_action,
        ):
            file_menu.addSeparator() if action is None else file_menu.addAction(action)
        edit_menu = self.menuBar().addMenu("&Edit")
        edit_menu.addActions([self.undo_action, self.redo_action, self.copy_action])
        edit_menu.addSeparator()
        edit_menu.addAction(self.remove_unused_data_action)
        graph_menu = self.menuBar().addMenu("&Graph")
        graph_menu.addActions(
            [
                self.new_2d_action,
                self.new_waterfall_action,
                self.new_surface_action,
                self.duplicate_graph_action,
                self.recompute_action,
                self.output_preview_action,
                self.reset_graph_action,
            ]
        )
        preset_menu = graph_menu.addMenu("Series presets")
        preset_menu.addActions([self.color_preset_action, self.bw_preset_action])
        preset_menu.addSeparator()
        preset_menu.addActions(list(self.scale_preset_actions.values()))
        template_menu = self.menuBar().addMenu("&Templates")
        template_menu.addActions(
            [
                self.save_template_action,
                self.apply_template_action,
                self.rename_template_action,
                self.delete_template_action,
            ]
        )
        view_menu = self.menuBar().addMenu("&View")
        view_menu.addActions(
            [
                self.open_file_browser_action,
                self.reopen_data_browser_action,
                self.reopen_inspector_action,
                self.reset_panels_action,
            ]
        )
        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction(self.about_action)

    def _show_about(self) -> None:
        QMessageBox.about(self, "About Bernardyn", f"Bernardyn {__version__}")

    def _reopen_dock(self, dock: QDockWidget, area: Qt.DockWidgetArea) -> None:
        """Recover a panel that was closed or floated beyond a screen edge."""
        dock.setFloating(False)
        self.addDockWidget(area, dock)
        dock.show()
        dock.raise_()

    def _reset_panel_layout(self) -> None:
        """Put the two essential controls back if they are hidden or floating.

        A docked, visible panel is left where it is, so restoring a workspace
        keeps the File browser and the Data browser side by side.
        """
        for dock, area in (
            (self.datasets_dock, Qt.DockWidgetArea.LeftDockWidgetArea),
            (self.inspector_dock, Qt.DockWidgetArea.RightDockWidgetArea),
        ):
            if dock.isFloating() or dock.isHidden():
                self._reopen_dock(dock, area)

    def _reset_all_panels(self) -> None:
        """View → Reset panel layout: every panel back to its default place."""
        self._reopen_dock(self.datasets_dock, Qt.DockWidgetArea.LeftDockWidgetArea)
        self._reopen_dock(self.inspector_dock, Qt.DockWidgetArea.RightDockWidgetArea)
        self._place_files_dock()

    def _place_files_dock(self) -> None:
        """Dock the File browser at the left of the Data browser."""
        self.files_dock.setFloating(False)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.files_dock)
        if (
            not self.datasets_dock.isFloating()
            and self.dockWidgetArea(self.datasets_dock) == Qt.DockWidgetArea.LeftDockWidgetArea
        ):
            self.splitDockWidget(self.files_dock, self.datasets_dock, Qt.Orientation.Horizontal)
        self.files_dock.show()

    @staticmethod
    def _on_some_screen(widget: QWidget) -> bool:
        frame = widget.frameGeometry()
        return any(screen.availableGeometry().intersects(frame) for screen in QApplication.screens())

    def _show_files_dock(self) -> None:
        """Show the File browser where it was last, unless it floats off every screen."""
        if self.files_dock.isFloating() and not self._on_some_screen(self.files_dock):
            self._place_files_dock()
        self.files_dock.show()
        self.files_dock.raise_()
        if self.files_dock.isFloating():
            self.files_dock.activateWindow()
        self.files_panel.selector.file_list.setFocus()

    def _open_documentation(self) -> None:
        documentation_url = _documentation_url()
        if not QDesktopServices.openUrl(documentation_url):
            QMessageBox.warning(
                self,
                "Documentation",
                f"Could not open documentation:\n{documentation_url.toString()}",
            )

    def _current_page(self):
        return self.tabs.currentWidget()

    def _current_graph(self) -> GraphDocument | None:
        page = self._current_page()
        if page is None or not hasattr(page, "graph_id"):
            return None
        try:
            return self.controller.workspace.graph(page.graph_id)
        except KeyError:
            return None

    @property
    def workspace_path(self) -> Path | None:
        """The editable package associated with this window, if it has one."""
        return self.controller.package_path

    def _update_workspace_indicator(self) -> None:
        """Show the editable workspace in the persistent status-bar area."""
        if (path := self.workspace_path) is not None:
            self.workspace_indicator.setText(f"Workspace: {path.name}")
            self.workspace_indicator.setToolTip(f"Current workspace:\n{path}")
            return
        title = self.controller.workspace.title.strip() or "Untitled workspace"
        self.workspace_indicator.setText(f"Workspace: {title} (unsaved)")
        self.workspace_indicator.setToolTip("Current workspace has not been saved yet.")

    def _try_lock_workspace(self, path: str | Path) -> tuple[QLockFile | None, bool]:
        """Acquire an edit lock, returning whether this call acquired it."""
        target = Path(path).expanduser().resolve()
        if self._locked_workspace_path == target and self._workspace_lock is not None:
            return self._workspace_lock, False
        lock = QLockFile(f"{target}.lock")
        # Never stale by age.  QLockFile still clears a lock whose process has
        # died on this computer, but it cannot see processes on other hosts:
        # with an age limit, a second machine on a shared beamline disk would
        # take over a live lock after that time.  A lock left by a crash
        # elsewhere is broken explicitly (see _lock_or_ask).
        lock.setStaleLockTime(0)
        self._lock_failure = None
        if lock.tryLock(0):
            return lock, True
        # A read-only share cannot hold a lock file at all; that is not
        # "open in another window" and breaking the lock cannot help
        # (review 2026-12, M14).
        self._lock_failure = (
            "permission" if lock.error() == QLockFile.LockError.PermissionError else "held"
        )
        return None, False

    def _activate_window_with(self, target: Path) -> bool:
        """Bring forward another window of this process that holds ``target``'s lock.

        Offering to break a lock held by Bernardyn's own process makes no
        sense; the user wants that window.
        """
        for widget in QApplication.topLevelWidgets():
            if (
                isinstance(widget, MainWindow)
                and widget is not self
                and widget._workspace_lock is not None
                and widget._locked_workspace_path == target
            ):
                QMessageBox.information(
                    self,
                    "Workspace already open",
                    f"{target.name} is open in another Bernardyn window, which is brought "
                    "to the front.",
                )
                widget.show()
                widget.raise_()
                widget.activateWindow()
                return True
        return False

    @staticmethod
    def _lock_owner(target: Path) -> str:
        # PySide6 returns (pid, hostname, appname), or a falsy value when the
        # lock file cannot be read.
        info = QLockFile(f"{target}.lock").getLockInfo()
        if not info or len(info) != 3 or not info[0]:
            return "another program"
        pid, host, application = info
        return f"{application or 'a program'} (process {pid}) on {host or 'an unknown computer'}"

    def _ask_break_lock(self, target: Path, owner: str) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Workspace already open")
        box.setText(self._workspace_locked_message(target))
        box.setInformativeText(
            f"It is locked by {owner}.\n\n"
            "If that program is no longer running, for example after a crash on another "
            "computer, you can break the lock. If it is still running, whichever copy is "
            "saved last will overwrite the other."
        )
        box.addButton(QMessageBox.StandardButton.Cancel)
        breaker = box.addButton("Break lock", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        return box.clickedButton() is breaker

    def _lock_or_ask(
        self, target: Path, *, read_only_ok: bool = False
    ) -> tuple[QLockFile | None, bool]:
        """Acquire the edit lock, offering to break a lock held elsewhere.

        With ``read_only_ok`` a folder where no lock file can be created is
        not reported; the caller opens the package without a lock.
        """
        lock, acquired = self._try_lock_workspace(target)
        if lock is not None:
            return lock, acquired
        if self._lock_failure == "permission":
            if not read_only_ok:
                QMessageBox.critical(
                    self,
                    "Folder not writable",
                    f"Bernardyn cannot create the lock file {target.name}.lock: "
                    f"the folder {target.parent} is not writable.",
                )
            return None, False
        if self._activate_window_with(target):
            return None, False
        if not self._ask_break_lock(target, self._lock_owner(target)):
            return None, False
        try:
            Path(f"{target}.lock").unlink(missing_ok=True)
        except OSError as exc:
            QMessageBox.critical(self, "Workspace already open", f"Could not break the lock: {exc}")
            return None, False
        return self._try_lock_workspace(target)

    def _release_workspace_lock(self) -> None:
        if self._workspace_lock is not None:
            self._workspace_lock.unlock()
        self._workspace_lock = None
        self._locked_workspace_path = None

    def _workspace_locked_message(self, path: Path) -> str:
        return (
            f"{path.name} is already open for editing in another Bernardyn window or process.\n\n"
            "To prevent one save from silently overwriting the other, Bernardyn will not open "
            "a second editable copy. Open a different workspace or use Save As to make a copy."
        )

    def open_workspace(
        self,
        path: str | Path,
        *,
        remember: bool = True,
        restore_layout: bool = True,
        show_errors: bool = True,
    ) -> bool:
        """Open one package after acquiring its lifetime edit lock."""
        target = Path(path).expanduser().resolve()
        lock, acquired = (
            self._lock_or_ask(target, read_only_ok=True)
            if show_errors
            else self._try_lock_workspace(target)
        )
        read_only_folder = lock is None and self._lock_failure == "permission"
        if lock is None and not read_only_folder:
            if not show_errors:
                self.statusBar().showMessage(f"Previous workspace is already open: {target.name}", 5000)
            return False
        try:
            loaded = self.controller.open_package(target)
        except Exception as exc:
            if acquired:
                lock.unlock()
            if show_errors:
                QMessageBox.critical(self, "Open package", str(exc))
                return False
            raise
        previous_lock = self._workspace_lock
        previous_path = self._locked_workspace_path
        if loaded.future_schema or read_only_folder:
            # Written by a newer Bernardyn: shown as archived previews only.
            # The controller has no package path, so Save asks for a new
            # file and this one can never be overwritten; no edit lock either.
            # A package in a read-only folder is opened the same way.
            if acquired:
                lock.unlock()
            self.controller.package_path = None
            self._workspace_lock = None
            self._locked_workspace_path = None
            if previous_lock is not None:
                previous_lock.unlock()
        else:
            self._workspace_lock = lock
            self._locked_workspace_path = target
            if previous_lock is not None and previous_lock is not lock and previous_path != target:
                previous_lock.unlock()
        self.undo_stack.clear()
        self._mark_saved()
        self._rebuild_tabs()
        self._update_workspace_indicator()
        if remember and not loaded.future_schema:
            self._remember_workspace(target)
        if loaded.future_schema:
            QMessageBox.warning(
                self,
                "Package from a newer Bernardyn",
                f"{target.name} was written by a newer version of Bernardyn "
                f"({'; '.join(loaded.messages)}).\n\n"
                "Its embedded previews are shown, but its graphs cannot be edited here. "
                "The file is left untouched: Save will ask for a new file name.",
            )
        elif loaded.messages:
            QMessageBox.warning(self, "Package warnings", "\n".join(loaded.messages))
        if read_only_folder and not loaded.future_schema and show_errors:
            QMessageBox.information(
                self,
                "Read-only folder",
                f"{target.name} is in a folder that cannot be written. It is open for "
                "viewing and editing, but Save will ask for a new file name.",
            )
        if restore_layout:
            self._restore_layout()
        return True

    def _new_workspace(self) -> None:
        if not self._confirm_discard():
            return
        self._release_workspace_lock()
        self.controller.new_workspace()
        self.undo_stack.clear()
        self._mark_saved()
        self._rebuild_tabs()
        self._update_workspace_indicator()

    def _remember_workspace(self, path: str | Path) -> None:
        """Store the last full workspace without putting it in the package."""
        resolved = str(Path(path).resolve())
        self.user_state.reload()
        existing = self.user_state.get(RECENT_WORKSPACES_KEY, [])
        paths = existing if isinstance(existing, list) else []
        recent = [resolved]
        # Stored entries were resolved when they were added; resolving them
        # again would touch every (possibly unmounted) drive.
        for item in paths:
            if isinstance(item, str) and item and item != resolved and item not in recent:
                recent.append(item)
        self.user_state.set(LAST_WORKSPACE_PATH_KEY, resolved)
        self.user_state.set(RECENT_WORKSPACES_KEY, recent[:RECENT_WORKSPACES_LIMIT])
        self.user_state.save()

    def _populate_recent_workspaces_menu(self) -> None:
        """List recent workspaces without touching the file system.

        Entries are never pruned here: a workspace on a beamline drive that is
        not mounted yet must not be forgotten, and checking each path would
        block the GUI on an unreachable drive (review 2026-12, M15).  A
        missing entry is offered for removal when it is picked.
        """
        self.recent_workspaces_menu.clear()
        self.user_state.reload()
        saved = self.user_state.get(RECENT_WORKSPACES_KEY, [])
        entries: list[Path] = []
        for item in saved if isinstance(saved, list) else []:
            if isinstance(item, str) and item and Path(item) not in entries:
                entries.append(Path(item))
        if not entries:
            empty = self.recent_workspaces_menu.addAction("No recent workspaces")
            empty.setEnabled(False)
            return
        for path in entries:
            action = self.recent_workspaces_menu.addAction(f"{path.name} — {path.parent}")
            action.setToolTip(str(path))
            action.triggered.connect(
                lambda _checked=False, selected=path: self._open_recent_workspace(selected)
            )
        self.recent_workspaces_menu.addSeparator()
        self.recent_workspaces_menu.addAction("Clear recent workspaces", self._clear_recent_workspaces)

    def _open_recent_workspace(self, path: Path) -> None:
        if path.is_file():
            self.openWorkspaceRequested.emit(path)
            return
        answer = QMessageBox.question(
            self,
            "Recent workspace not found",
            f"{path} was not found. Its drive may not be mounted.\n\n"
            "Remove it from the recent workspaces?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.user_state.reload()
        saved = self.user_state.get(RECENT_WORKSPACES_KEY, [])
        remaining = [item for item in (saved if isinstance(saved, list) else []) if item != str(path)]
        self.user_state.set(RECENT_WORKSPACES_KEY, remaining)
        if self.user_state.get(LAST_WORKSPACE_PATH_KEY) == str(path):
            self.user_state.set(LAST_WORKSPACE_PATH_KEY, "")
        self.user_state.save()

    def _clear_recent_workspaces(self) -> None:
        self.user_state.set(RECENT_WORKSPACES_KEY, [])
        self.user_state.set(LAST_WORKSPACE_PATH_KEY, "")
        self.user_state.save()

    def restore_last_workspace(self) -> None:
        """Open the last successfully saved or opened workspace at startup."""
        if not self._startup_restore_pending:
            return
        self._startup_restore_pending = False
        saved_path = self.user_state.get(LAST_WORKSPACE_PATH_KEY)
        if not saved_path:
            return
        path = Path(saved_path).expanduser()
        if not path.is_file():
            # Kept for the next start: the drive may not be mounted yet.
            # Only a package that fails to open is forgotten (below).
            self.statusBar().showMessage(f"Previous workspace not found: {path}", 8000)
            return
        try:
            if self.open_workspace(path, remember=True, restore_layout=True, show_errors=False):
                self.statusBar().showMessage(f"Reopened {path.name}", 5000)
        except Exception:
            # A corrupt or unsupported package should never make every launch
            # fail. Forget it and leave the normal empty workspace available.
            log.warning("could not reopen last workspace %s", path, exc_info=True)
            self.user_state.set(LAST_WORKSPACE_PATH_KEY, "")
            self.user_state.save()
            self.statusBar().showMessage("Could not reopen the previous workspace.", 5000)

    def _workspace_properties(self) -> None:
        title, ok = QInputDialog.getText(
            self,
            "Workspace properties",
            "Package title:",
            text=self.controller.workspace.title,
        )
        if not ok:
            return
        description, ok = QInputDialog.getMultiLineText(
            self,
            "Workspace properties",
            "Package description:",
            self.controller.workspace.description,
        )
        if not ok:
            return
        def action() -> None:
            self.controller.workspace.title = title
            self.controller.workspace.description = description
            self.controller.workspace.dirty = True

        self._push_edit(
            WorkspaceEditCommand(self, "Workspace properties", action), "Workspace properties"
        )
        self._update_workspace_indicator()

    def _new_graph(self, renderer_id: str) -> None:
        self._push_edit(
            WorkspaceEditCommand(self, "New graph", lambda: self.controller.new_graph(renderer_id)),
            "New graph",
        )

    def _close_tab(self, index: int) -> None:
        page = self.tabs.widget(index)
        if not isinstance(page, GraphPage):
            self.tabs.removeTab(index)
            return
        self._push_edit(
            WorkspaceEditCommand(
                self, "Close graph", lambda: self.controller.close_graph(page.graph_id)
            ),
            "Close graph",
        )

    def _active_tab_changed(self, index: int) -> None:
        page = self.tabs.widget(index)
        if isinstance(page, GraphPage):
            self.controller.workspace.active_graph_id = page.graph_id
        self._refresh_dataset_list()
        self._sync_inspector()
        # The preview belongs to the graph you are looking at.
        if self._preview_page is not None:
            self.files_panel.schedule_preview()

    def _rebuild_tabs(self) -> None:
        # Removing and adding tabs emits currentChanged, which records each
        # passing tab as active; keep the intended one (e.g. a new graph).
        active = self.controller.workspace.active_graph_id
        while self.tabs.count():
            widget = self.tabs.widget(0)
            self.tabs.removeTab(0)
            widget.deleteLater()
        if not self.controller.workspace.graphs and self.controller.previews:
            for graph_id, png in self.controller.previews.items():
                self.tabs.addTab(PreviewPage(graph_id, png, self), "Archived preview")
        else:
            for graph in self.controller.workspace.graphs:
                try:
                    self.renderers.get(graph.renderer_id)
                    unknown_renderer = False
                except KeyError:
                    unknown_renderer = True
                    if graph.id in self.controller.previews:
                        self.controller.preview_only_graphs.add(graph.id)
                if graph.id in self.controller.preview_only_graphs and graph.id in self.controller.previews:
                    page = PreviewPage(graph.id, self.controller.previews[graph.id], self)
                    self.tabs.addTab(page, f"{graph.title} (preview)")
                else:
                    if unknown_renderer:
                        self.statusBar().showMessage(
                            f"Unknown renderer {graph.renderer_id!r}; no embedded preview was available"
                        )
                    page = GraphPage(graph, self, renderers=self.renderers)
                    page.powerLawMoved.connect(self._move_power_law)
                    page.statusMessage.connect(self.statusBar().showMessage)
                    self.tabs.addTab(page, graph.title)
                    self._render_page(page, graph)
            for index in range(self.tabs.count()):
                if getattr(self.tabs.widget(index), "graph_id", None) == active:
                    self.tabs.setCurrentIndex(index)
                    self.controller.workspace.active_graph_id = active
                    break
        self._refresh_dataset_list()
        self._sync_inspector()

    def _render_page(self, page: GraphPage, graph: GraphDocument) -> None:
        page.render_graph(graph, self.controller.snapshots.get(graph.id, {}))
        messages: list[str] = []
        if page.fallback_reason:
            messages.append(f"OpenGL unavailable; showing 2D fallback: {page.fallback_reason}")
        # Curves, annotations and axis ranges are drawn independently.  Report
        # anything the renderer could not draw: Qt swallows exceptions raised
        # inside slots, so an unreported failure just looks like missing work.
        messages.extend(page.render_warnings)
        if messages:
            log.warning("; ".join(messages))
            self.statusBar().showMessage(" | ".join(messages))

    def _render_graph(self, graph_id: str) -> None:
        graph = self.controller.workspace.graph(graph_id)
        for index in range(self.tabs.count()):
            page = self.tabs.widget(index)
            if isinstance(page, GraphPage) and page.graph_id == graph_id:
                self._render_page(page, graph)
                self.tabs.setTabText(index, graph.title)
                return

    def _move_power_law(
        self, graph_id: str, annotation_id: str, position: tuple[float, float]
    ) -> None:
        """Persist a finished drag as an undoable annotation edit."""
        graph = self.controller.workspace.graph(graph_id)
        annotations = tuple(
            replace(annotation, position=position)
            if annotation.id == annotation_id
            else annotation
            for annotation in graph.annotations
        )
        if annotations == graph.annotations:
            return
        self._queue_graph_change(
            replace(graph, annotations=annotations), False, "Move power-law slope"
        )

    def _controller_state(self):
        """Capture immutable graph/data state for dataset-import undo."""
        return self._copied_state(
            (
                self.controller.workspace,
                self.controller.snapshots,
                self.controller._graph_warnings,
                self.controller.previews,
                self.controller.renderer_data,
                self.controller.read_only_graphs,
                self.controller.preview_only_graphs,
            )
        )

    @staticmethod
    def _copied_state(state):
        """Copy the mutable containers of a controller state.

        Graph and dataset objects are immutable and shared, so content
        signatures still compare by identity.  The containers must be copied
        on capture *and* on restore: otherwise, after a Redo, the live
        workspace would be the command's stored "after" state and the next
        command would change it in place (code review 2026-12, H1).
        """
        (
            workspace,
            snapshots,
            graph_warnings,
            previews,
            renderer_data,
            read_only_graphs,
            preview_only_graphs,
        ) = state
        return (
            replace(workspace, datasets=dict(workspace.datasets), graphs=list(workspace.graphs)),
            {graph_id: dict(values) for graph_id, values in snapshots.items()},
            {graph_id: list(values) for graph_id, values in graph_warnings.items()},
            dict(previews),
            {graph_id: dict(values) for graph_id, values in renderer_data.items()},
            set(read_only_graphs),
            set(preview_only_graphs),
        )

    def _content_signature(self):
        """Identify the saved-document content of the current workspace.

        Graphs and datasets are immutable and replaced on every edit, so the
        objects themselves identify their content; Undo restores the very same
        objects.  Snapshot versions cover "Recompute with current version".
        """
        workspace = self.controller.workspace
        return (
            workspace.title,
            workspace.description,
            tuple(workspace.graphs),
            tuple(workspace.datasets.items()),
            tuple(
                sorted(
                    (graph_id, view_id, snapshot.transform_version)
                    for graph_id, values in self.controller.snapshots.items()
                    for view_id, snapshot in values.items()
                )
            ),
        )

    @staticmethod
    def _same_content(first, second) -> bool:
        if first is None or second is None:
            return False
        title, description, graphs, datasets, versions = first
        return (
            (title, description, versions) == (second[0], second[1], second[4])
            and len(graphs) == len(second[2])
            and all(a is b for a, b in zip(graphs, second[2], strict=True))
            and len(datasets) == len(second[3])
            and all(
                key == other_key and value is other_value
                for (key, value), (other_key, other_value) in zip(datasets, second[3], strict=True)
            )
        )

    def _mark_saved(self) -> None:
        """Record the current content as what the workspace package holds."""
        self.undo_stack.setClean()
        self._saved_signature = (
            None if self.controller.workspace.dirty else self._content_signature()
        )

    def _sync_dirty_with_saved(self, *_args) -> None:
        """After any Undo-stack move, compare content with the last save."""
        self.controller.workspace.dirty = not self._same_content(
            self._content_signature(), self._saved_signature
        )
        # Undo/Redo can change the workspace title shown there.
        self._update_workspace_indicator()

    def _restore_controller_state(self, state) -> None:
        (
            workspace,
            snapshots,
            graph_warnings,
            previews,
            renderer_data,
            read_only_graphs,
            preview_only_graphs,
        ) = self._copied_state(state)
        self.controller.workspace = workspace
        self.controller.snapshots = snapshots
        self.controller._graph_warnings = graph_warnings
        self.controller.previews = previews
        self.controller.renderer_data = renderer_data
        self.controller.read_only_graphs = read_only_graphs
        self.controller.preview_only_graphs = preview_only_graphs

    def _autoscale_current_graph(self) -> None:
        """Refit an already-auto graph after the user has zoomed it manually."""
        graph = self._current_graph()
        if graph is None:
            return
        for index in range(self.tabs.count()):
            page = self.tabs.widget(index)
            if isinstance(page, GraphPage) and page.graph_id == graph.id:
                autoscale = getattr(page.renderer, "autoscale", None)
                if autoscale is not None:
                    autoscale()
                return

    def _sync_inspector(self) -> None:
        graph = self._current_graph()
        self.files_panel.selector.set_iq_results_allowed(
            graph is not None and graph.view_transform_id == "raw"
        )
        warnings = self.controller.graph_warnings(graph.id) if graph else self.controller.warnings
        self.inspector.set_graph(
            graph,
            self.controller.workspace.datasets,
            warnings,
            snapshots=self.controller.snapshots.get(graph.id, {}) if graph else {},
            read_only=bool(
                graph
                and graph.id
                in (self.controller.read_only_graphs | self.controller.preview_only_graphs)
            ),
        )
        self._refresh_preview()

    def _queue_graph_change(
        self, graph: GraphDocument, recompute: bool, text: str, *, series_edit: bool = False
    ) -> None:
        try:
            before = self.controller.workspace.graph(graph.id)
            # Controller/API callers can update a graph while the inspector is
            # open.  Presentation controls must not turn that stale, empty
            # inspector copy into an accidental series deletion.  An explicit
            # series edit (Remove) may legitimately empty the graph.
            if before.series and not graph.series and not series_edit:
                graph = replace(graph, series=before.series)
            if _same_graph(graph, before):
                # Leaving a field without typing: no undo step, no "unsaved"
                # mark, no recompute (code review 2026-12, H4).
                return
            self.controller.validate_graph_update(graph, recompute=recompute)
            self.undo_stack.push(GraphEditCommand(self, before, graph, recompute, text))
        except Exception as exc:
            QMessageBox.warning(self, "Graph change", _edit_error_text(exc))
            self._sync_inspector()

    def _push_edit(self, command: QUndoCommand, title: str) -> bool:
        """Push an undoable edit, reporting a failure instead of raising.

        A command whose first redo fails marks itself obsolete, so the stack
        holds no entry for it and the workspace is unchanged.
        """
        try:
            self.undo_stack.push(command)
        except Exception as exc:
            QMessageBox.warning(self, title, _edit_error_text(exc))
            self._sync_inspector()
            return False
        return True

    def _commit_graph(self, graph: GraphDocument, recompute: bool) -> None:
        self.controller.update_graph(graph, recompute=recompute)
        self._render_graph(graph.id)
        self._refresh_dataset_list()
        self._sync_inspector()

    def _set_transform(self, transform_id: str) -> None:
        graph = self._current_graph()
        if graph is None:
            return
        transform = self.controller.transforms.get(transform_id)
        parameters: dict[str, dict[str, float]] = {item.id: {} for item in graph.series}
        if transform.parameters and graph.series:
            rows = []
            for item in graph.series:
                dataset = self.controller.workspace.datasets[item.dataset_id]
                initial = {
                    parameter.id: value
                    for parameter in transform.parameters
                    if (value := metadata_parameter(dataset, parameter.id))
                    is not None
                }
                rows.append((item.id, dataset.label, initial))
            dialog = SeriesTransformParameterDialog(transform, rows, self)
            if dialog.exec() != dialog.DialogCode.Accepted:
                self._sync_inspector()
                return
            parameters = dialog.values()
        before = graph
        x_label, y_label = self.controller.axis_labels(
            transform_id,
            self.controller.workspace.datasets[graph.series[0].dataset_id] if graph.series else None,
        )
        series = tuple(
            replace(
                item,
                transform_id=transform_id,
                transform_parameters=parameters.get(item.id, {}),
            )
            for item in graph.series
        )
        after = replace(
            graph,
            view_transform_id=transform_id,
            series=series,
            x_axis=replace(graph.x_axis, label=x_label, log=transform.default_x_log, auto_range=True),
            y_axis=replace(graph.y_axis, label=y_label, log=transform.default_y_log, auto_range=True),
        )
        try:
            self.controller.validate_graph_update(after, recompute=True)
            self.undo_stack.push(GraphEditCommand(self, before, after, True, f"Set {transform.name} view"))
        except Exception as exc:
            QMessageBox.warning(self, "Graph change", _edit_error_text(exc))
            self._sync_inspector()

    def _open_data(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Add data",
            str(self.user_state.get("last_data_folder", "")),
            "Scattering data (*.h5 *.hdf5 *.hdf *.nxs *.dat *.txt *.csv);;All files (*)",
        )
        if not paths:
            return
        selected_paths = [Path(value) for value in paths]
        self._open_file_selector(selected_paths[0].parent, selected_paths)

    def _browse_datasets(self) -> None:
        """Explicitly choose non-default SASdata groups from individual files."""
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Browse scattering data sets",
            str(self.user_state.get("last_data_folder", "")),
            "Scattering data (*.h5 *.hdf5 *.hdf *.nxs *.dat *.txt *.csv);;All files (*)",
        )
        if paths:
            self._open_data_paths([Path(value) for value in paths], use_preferred=False)

    def _open_folder(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            "Open folder containing scattering data",
            str(self.user_state.get("last_data_folder", "")),
        )
        if not selected:
            return
        self._open_file_selector(Path(selected))

    def _add_from_workspace(self) -> None:
        graph = self._current_graph()
        if graph is None:
            return
        present = {view.dataset_id for view in graph.series}
        catalog = self.controller.workspace.datasets
        # Results (fits, residuals, distributions) are catalog data too.  Typed
        # non-I(Q) curves can join only a graph in the General I(Q) view.
        compatible = [
            dataset
            for dataset in catalog.values()
            if dataset.id not in present
            and (graph.view_transform_id == "raw" or not isinstance(dataset, GenericCurve))
        ]
        choices = [
            (
                dataset.id,
                f"{dataset.label}  — {dataset_category_label(dataset)}, {dataset.point_count:,} points",
            )
            for dataset in compatible
        ]
        if not choices:
            self.statusBar().showMessage(
                "No other loaded data can be added to this graph's view.", 4000
            )
            return
        dialog = ChecklistDialog(
            "Add from workspace", "Loaded data to add to this graph:", choices, parent=self
        )
        if dialog.exec() != dialog.DialogCode.Accepted or not dialog.selected_ids():
            return
        datasets = tuple(catalog[dataset_id] for dataset_id in dialog.selected_ids())
        try:
            self.controller.validate_add_datasets(datasets, graph_id=graph.id)
            self.undo_stack.push(DatasetImportCommand(self, datasets, graph.id))
        except Exception as exc:
            QMessageBox.warning(self, "Add from workspace", _edit_error_text(exc))

    def _duplicate_graph(self) -> None:
        graph = self._current_graph()
        if graph is None:
            return
        self._push_edit(
            WorkspaceEditCommand(
                self, "Duplicate graph", lambda: self.controller.duplicate_graph(graph.id)
            ),
            "Duplicate graph",
        )

    def _remove_unused_data(self) -> None:
        unused = self.controller.unused_dataset_ids()
        if not unused:
            self.statusBar().showMessage("Every loaded dataset is used by a graph.", 4000)
            return
        catalog = self.controller.workspace.datasets
        names = "\n".join(catalog[dataset_id].label for dataset_id in unused[:15])
        if len(unused) > 15:
            names += f"\n… and {len(unused) - 15} more"
        answer = QMessageBox.question(
            self,
            "Remove unused data",
            f"Remove {len(unused)} loaded dataset(s) that no graph uses from this workspace?\n\n"
            f"{names}\n\nSource files are not changed, and this can be undone.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._push_edit(
            WorkspaceEditCommand(self, "Remove unused data", self.controller.remove_unused_datasets),
            "Remove unused data",
        )

    def _dataset_context_menu(self, position) -> None:
        item = self.dataset_list.itemAt(position)
        if item is not None and not item.isSelected():
            self.dataset_list.clearSelection()
            item.setSelected(True)
        if not self.dataset_list.selectedItems():
            return
        menu = QMenu(self.dataset_list)
        menu.addAction("Copy selected to…", lambda: self._transfer_selected_series(move=False))
        menu.addAction("Move selected to…", lambda: self._transfer_selected_series(move=True))
        menu.exec(self.dataset_list.mapToGlobal(position))

    def _transfer_selected_series(self, *, move: bool) -> None:
        source = self._current_graph()
        series_ids = {
            item.data(Qt.ItemDataRole.UserRole) for item in self.dataset_list.selectedItems()
        }
        if source is None or not series_ids:
            return
        choices = [
            (f"{index}. {graph.title}", graph.id)
            for index, graph in enumerate(self.controller.workspace.graphs, start=1)
            if graph.id != source.id
        ]
        choices.insert(0, ("Create new 2D graph", None))
        verb = "Move" if move else "Copy"
        selected, accepted = QInputDialog.getItem(
            self,
            f"{verb} selected datasets",
            "Destination graph:",
            [label for label, _ in choices],
            0,
            False,
        )
        if not accepted:
            return
        target_id = next(graph_id for label, graph_id in choices if label == selected)
        try:
            if target_id is None:
                target = GraphDocument(title=self.controller.next_default_title())
                self.controller.validate_series_transfer(source.id, target, series_ids, move=move)

                def action() -> None:
                    self.controller.transfer_series_to_new_graph(
                        source.id, target, series_ids, move=move
                    )
            else:
                target = self.controller.workspace.graph(target_id)
                self.controller.validate_series_transfer(source.id, target, series_ids, move=move)

                def action() -> None:
                    self.controller.transfer_series(
                        source.id, target.id, series_ids, move=move
                    )
            self.undo_stack.push(WorkspaceEditCommand(self, f"{verb} datasets", action))
        except Exception as exc:
            QMessageBox.warning(self, f"{verb} datasets", _edit_error_text(exc))

    def _import_result_selection(
        self, paths: list[Path], selection: dict[str, tuple[str, ...]]
    ) -> None:
        """Load the checked result kinds from every file that stores them.

        All analyses arrive as one Undo step; a file that contributes nothing
        is reported afterwards.
        """
        graph = self._current_graph()
        if graph is None or not paths or not selection:
            return
        graph_id = graph.id
        selection = dict(selection)

        def read(is_cancelled):
            survey = survey_results(paths)
            batches = []
            for analysis, kinds in selection.items():
                if is_cancelled():
                    return None
                batches.append(load_result_batch(survey, analysis, kinds))
            return survey, batches

        def finish(result) -> None:
            if result is not None and any(item.id == graph_id for item in self.controller.workspace.graphs):
                self._finish_result_import(paths, selection, graph_id, *result)

        # Surveying and reading results takes a file read per file (TODO B13).
        self._start_job(read, finish, "Reading pyIrena results")

    def _finish_result_import(
        self, paths: list[Path], selection: dict[str, tuple[str, ...]], graph_id: str, survey, batches
    ) -> None:
        """Add result batches read in the background as one Undo step."""
        graph = self.controller.workspace.graph(graph_id)
        batches = [batch for batch in batches if batch.iq or batch.curves]
        contributed = {
            bundle.descriptor.path
            for batch in batches
            for bundle in [item for _, item in batch.iq]
            + [item for items in batch.curves.values() for _, item in items]
        }
        reasons: dict[Path, str] = {}
        for analysis, kinds in selection.items():
            for path, reason in survey.skipped(analysis, kinds):
                reasons.setdefault(path, reason)
        skipped = [
            (path, reasons.get(path, "none of the checked results are stored"))
            for path in (Path(value).expanduser().resolve() for value in paths)
            if path not in contributed
        ]
        if not batches:
            QMessageBox.warning(
                self, "pyIrena results", "No checked results could be added.\n\n" + _skipped_text(skipped)
            )
            return

        # A kind the active graph already compares (say a Volume distribution
        # graph from an earlier import) joins it instead of a new graph.
        joinable = graph_curve_categories(graph, self.controller.workspace.datasets)

        def action() -> None:
            new_graph_ids: list[str] = []
            joined = False
            for batch in batches:
                created, joined_here = self._add_result_batch(graph_id, batch, joinable)
                new_graph_ids.extend(created)
                joined |= joined_here
            # Stay on the graph that received curves; otherwise show the first
            # comparison graph the import created.
            any_iq = any(batch.iq for batch in batches)
            self.controller.workspace.active_graph_id = (
                graph_id if any_iq or joined or not new_graph_ids else new_graph_ids[0]
            )

        if not self._push_edit(WorkspaceEditCommand(self, "Import pyIrena results", action), "pyIrena results"):
            return
        if skipped:
            QMessageBox.information(
                self, "pyIrena results", "No checked results were found in:\n\n" + _skipped_text(skipped)
            )

    def _add_result_batch(
        self, graph_id: str, batch: ResultBatch, joinable: set[str] = frozenset()
    ) -> tuple[list[str], bool]:
        """Add a loaded result batch: I(Q) to the graph, one new graph per other kind.

        A non-I(Q) kind whose category is in *joinable* (the graph already
        compares it) is added to the graph instead of a new one.  Returns the
        new graph ids and whether any kind joined the graph.

        Across several files each file keeps one colour; within one file,
        components get their own colours as before.
        """
        graph = self.controller.workspace.graph(graph_id)
        if batch.iq:
            datasets = []
            styles = []
            several = len(batch.iq) > 1
            base = len(graph.series)
            for file_index, bundle in batch.iq:
                has_measured = bundle.records[0].metadata["bernardyn_result"]["role"] == "measured"
                for index, (record, style) in enumerate(zip(bundle.records, bundle.styles, strict=True)):
                    if several:
                        # Role is shown by style: symbols for data, a solid
                        # line for the fit, dashes for components.
                        color = PALETTE[(base + file_index) % len(PALETTE)]
                        if record.metadata["bernardyn_result"]["role"] not in ("measured", "fit"):
                            style = replace(style, line_style="dash")
                    else:
                        color = PALETTE[(base + max(0, index - int(has_measured))) % len(PALETTE)]
                    datasets.append(record.to_dataset())
                    styles.append(replace(style, color=color))
            if not graph.series and all(
                bundle.descriptor.analysis == "waxs_peakfit" for _, bundle in batch.iq
            ):
                self.controller.update_graph(replace(
                    graph,
                    x_axis=replace(graph.x_axis, log=False),
                    y_axis=replace(graph.y_axis, log=False),
                ))
            self.controller.add_datasets(datasets, graph_id=graph.id, series_styles=styles)
        new_graph_ids = []
        joined = False
        for kind, items in batch.curves.items():
            if result_curve_category(batch.analysis, kind) in joinable:
                existing = self.controller.workspace.graph(graph_id)
                base = len(existing.series)
                self.controller.add_datasets(
                    tuple(bundle.curve for _, bundle in items),
                    graph_id=graph_id,
                    series_styles=tuple(
                        replace(bundle.style, color=PALETTE[(base + position) % len(PALETTE)])
                        for position, (_, bundle) in enumerate(items)
                    ),
                )
                joined = True
                continue
            first = items[0][1]
            target = self.controller.new_graph(title=first.graph_title)
            new_graph_ids.append(target.id)
            target = replace(
                target,
                x_axis=AxisSpec(label=axis_label(first.curve.x_label, first.curve.x_unit), log=first.x_log),
                y_axis=AxisSpec(label=axis_label(first.curve.y_label, first.curve.y_unit), log=first.y_log),
            )
            self.controller.update_graph(target)
            # One curve per file: colour by file.  Several per file (Modeling
            # populations): colour each curve so they stay distinguishable.
            by_file = len({file_index for file_index, _ in items}) == len(items)
            self.controller.add_datasets(
                tuple(bundle.curve for _, bundle in items),
                graph_id=target.id,
                series_styles=tuple(
                    replace(bundle.style, color=PALETTE[(file_index if by_file else position) % len(PALETTE)])
                    for position, (file_index, bundle) in enumerate(items)
                ),
            )
        return new_graph_ids, joined

    def _dropped_data_paths(self, dropped: list[Path]) -> None:
        """Open dropped files/folders through the normal profile-aware importer."""
        paths = [path for path in dropped if path.exists()]
        if not paths:
            self.statusBar().showMessage("No accessible files or folders were dropped.", 5000)
            return
        files_by_folder: dict[Path, list[Path]] = {}
        folders: list[Path] = []
        for path in paths:
            if path.is_dir():
                folders.append(path)
            elif path.is_file():
                files_by_folder.setdefault(path.parent, []).append(path)
        # The selector persists the chosen 1-D datasets by file layout.  A
        # selected file can therefore load immediately for a known layout,
        # while unfamiliar multi-dataset files always ask the user to choose.
        for folder in folders:
            self._open_file_selector(folder)
        for folder, files in files_by_folder.items():
            self._open_file_selector(folder, files)

    def _open_file_selector(self, folder: Path, paths: list[Path] | None = None) -> None:
        dialog = DataFileSelectorDialog(
            folder,
            self.controller.sources.discover_path,
            self.user_state.get("data_selector", {}),
            paths,
            self,
            discover_results=_results_in_file,
            iq_results_allowed=(graph := self._current_graph()) is not None
            and graph.view_transform_id == "raw",
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        self.user_state.set("last_data_folder", str(folder))
        self.user_state.set(DATA_SELECTOR_KEY, dialog.preferences())
        self.user_state.save()
        self.files_panel.selector.adopt_shared_preferences(dialog.preferences())
        graph = self._current_graph()
        if graph is None:
            return
        locations = dialog.selected_locations()
        if locations:
            self._queue_locations(
                locations,
                graph.id,
                dialog.q_unit.currentText(),
                dialog.error_fraction.value() / 100.0,
            )
        results = dialog.selected_results()
        if results:
            self._import_result_selection(dialog.selected_paths(), results)

    def _add_from_files_panel(self, paths: list[Path], *, replace_selected: bool = False) -> None:
        """Add files chosen in the File browser to the active graph, without a dialog.

        With ``replace_selected`` their I(Q) data replace the series selected in
        the Data browser instead (pairwise, in graph order), keeping each
        series' style and position.  Saved results are not used by Replace.
        """
        panel = self.files_panel
        selector = panel.selector
        paths = [Path(path) for path in paths]

        def report(text: str) -> None:
            panel.show_message(text)
            self.statusBar().showMessage(text, 6000)

        graph = self._current_graph()
        if graph is None:
            report("Create or select a graph first.")
            return
        if not paths:
            report("Select one or more files in the File browser.")
            return
        self._remember_files_choices(paths[0].parent)
        # Read every file's contents off the GUI thread first; the checks
        # below then use what was read (TODO B13).  Cancel loading stops it.
        if not selector.read_files(
            paths, lambda: self._add_from_files_panel(paths, replace_selected=replace_selected)
        ):
            report(f"Reading {len(paths)} file(s)…")
            return
        q_unit = selector.q_unit.currentText()
        error_fraction = selector.error_fraction.value() / 100.0
        if replace_selected:
            series_ids = self._selected_series_ids()
            if not series_ids:
                report("Select the series to replace in the Data browser.")
                return
            if unresolved := selector.unresolved_paths(paths):
                report(f"Check the I(Q) data to use from {unresolved[0].name}.")
                return
            locations = selector.selected_locations(paths)
            if not locations:
                report("Check the I(Q) data to use, then press Replace again.")
                return
            if len(locations) != len(series_ids):
                report(
                    f"{len(series_ids)} series are selected in the Data browser, but "
                    f"{len(locations)} I(Q) data sets are chosen; Replace needs one for each."
                )
                return
            panel.show_message("")
            self._end_preview()
            self._queue_locations(
                locations, graph.id, q_unit, error_fraction, replace_series_ids=series_ids
            )
            return
        if problem := selector.selection_problem(paths):
            report(problem[1])
            return
        panel.show_message("")
        self._end_preview()
        locations = selector.selected_locations(paths)
        if locations:
            self._queue_locations(locations, graph.id, q_unit, error_fraction)
        results = selector.selected_results(paths)
        if results:
            self._import_result_selection(paths, results)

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

    def _remember_files_choices(self, folder: Path) -> None:
        """Share the File browser's choices with the data dialog and keep its place."""
        shared = dict(self.user_state.get(DATA_SELECTOR_KEY, {}))
        preferences = self.files_panel.selector.preferences()
        for key in ("dataset_profiles", "result_kinds", "q_unit", "error_percent"):
            shared[key] = preferences[key]
        self.user_state.set(DATA_SELECTOR_KEY, shared)
        self.user_state.set("last_data_folder", str(folder))
        self._save_files_panel_state()

    def _save_files_panel_state(self) -> None:
        self.user_state.set(FILES_PANEL_KEY, self.files_panel.state())
        self.user_state.save()
        self.files_panel.settings_changed = False

    def _selected_series_ids(self) -> tuple[str, ...]:
        """Series selected in the Data browser, in graph order."""
        graph = self._current_graph()
        if graph is None:
            return ()
        chosen = {item.data(Qt.ItemDataRole.UserRole) for item in self.dataset_list.selectedItems()}
        return tuple(series.id for series in graph.series if series.id in chosen)

    def _select_series(self, series_ids) -> None:
        if not series_ids:
            return
        wanted = set(series_ids)
        for index in range(self.dataset_list.count()):
            item = self.dataset_list.item(index)
            item.setSelected(item.data(Qt.ItemDataRole.UserRole) in wanted)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
        drag_events = (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop)
        if watched is self.tabs.tabBar() and event.type() in drag_events:
            mime_data = event.mimeData()
            if mime_data.hasUrls():
                if event.type() == QEvent.Type.Drop:
                    index = watched.tabAt(event.position().toPoint())
                    if index >= 0:
                        self.tabs.setCurrentIndex(index)
                    paths = [Path(url.toLocalFile()) for url in mime_data.urls() if url.isLocalFile()]
                    if mime_data.hasFormat(FILE_BROWSER_MIME_TYPE):
                        self._add_from_files_panel(paths)
                    else:
                        self._dropped_data_paths(paths)
                event.acceptProposedAction()
                return True
        return super().eventFilter(watched, event)

    def _open_data_paths(self, paths: list[Path], *, use_preferred: bool) -> None:
        graph = self._current_graph()
        if graph is None:
            return
        q_unit = "1/A"
        error_fraction = 0.05
        text_paths = [path for path in paths if path.suffix.lower() in (".dat", ".txt", ".csv")]
        if text_paths:
            q_unit, ok = QInputDialog.getItem(
                self, "Text data Q unit", "Q unit for selected text data:",
                ["1/A", "1/nm", "1/pm", "1/um", "1/mm"], 0, False,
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
        for ordinal, location in enumerate(locations):
            worker = SourceLoadWorker(
                self.controller, location, graph_id, q_unit, error_fraction,
                batch["workspace_id"], batch["workspace_generation"], batch_id, ordinal,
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

    def _refresh_dataset_list(self) -> None:
        graph = self._current_graph()
        selected = {item.data(Qt.ItemDataRole.UserRole) for item in self.dataset_list.selectedItems()}
        filter_id = self.dataset_filter.currentData()
        self.dataset_list.setDragEnabled(filter_id == "all")
        self._refreshing_dataset_list = True
        try:
            self.dataset_list.clear()
            if graph is None:
                return
            for index, series in enumerate(graph.series, start=1):
                dataset = self.controller.workspace.datasets[series.dataset_id]
                if not matches_dataset_filter(dataset, filter_id):
                    continue
                item = QListWidgetItem(f"{index}. {dataset.label}  ({dataset.point_count:,} points)")
                item.setData(Qt.ItemDataRole.UserRole, series.id)
                item.setToolTip(
                    (
                        "Drag to change plot order. Select and remove to hide this data from the graph."
                        if filter_id == "all"
                        else "Select to copy, move, or remove this filtered dataset from the graph."
                    )
                    + "\n"
                    + describe_uncertainty(dataset)
                )
                self.dataset_list.addItem(item)
                if series.id in selected:
                    item.setSelected(True)
        finally:
            self._refreshing_dataset_list = False

    def _remove_datasets(self) -> None:
        graph = self._current_graph()
        series_ids = {item.data(Qt.ItemDataRole.UserRole) for item in self.dataset_list.selectedItems()}
        if graph is None or not series_ids:
            return
        retained = tuple(series for series in graph.series if series.id not in series_ids)
        self._push_edit(
            GraphEditCommand(self, graph, replace(graph, series=retained), True, "Remove datasets"),
            "Remove datasets",
        )

    def _dataset_list_reordered(self) -> None:
        if self._refreshing_dataset_list:
            return
        graph = self._current_graph()
        if graph is None:
            return
        order = [
            self.dataset_list.item(index).data(Qt.ItemDataRole.UserRole)
            for index in range(self.dataset_list.count())
        ]
        if set(order) != {series.id for series in graph.series}:
            return
        reordered = tuple(
            next(series for series in graph.series if series.id == series_id) for series_id in order
        )
        if reordered == graph.series:
            return
        if not self._push_edit(
            GraphEditCommand(self, graph, graph.replace_series(reordered), False, "Reorder datasets"),
            "Reorder datasets",
        ):
            self._refresh_dataset_list()

    def _open_package(self) -> None:
        previous = self.user_state.get(LAST_WORKSPACE_PATH_KEY, "")
        initial_folder = str(Path(previous).expanduser().parent) if previous else ""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Bernardyn package",
            initial_folder,
            "Bernardyn (*.bernardyn.h5);;HDF5 (*.h5)",
        )
        if not path or not self._confirm_discard():
            return
        self.open_workspace(path)

    def _open_package_in_new_window(self) -> None:
        previous = self.user_state.get(LAST_WORKSPACE_PATH_KEY, "")
        initial_folder = str(Path(previous).expanduser().parent) if previous else ""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Bernardyn package in new window",
            initial_folder,
            "Bernardyn (*.bernardyn.h5);;HDF5 (*.h5)",
        )
        if path:
            self.openWorkspaceRequested.emit(Path(path))

    def _import_graph(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import graph", "", "Bernardyn (*.bernardyn.h5);;HDF5 (*.h5)")
        if not path:
            return
        try:
            package = load_package(path)
            if package.future_schema or not package.workspace.graphs:
                raise ValueError(
                    "; ".join(package.messages) if package.future_schema
                    else "the package contains no editable graphs"
                )
            dialog = GraphSelectionDialog(
                [(graph.id, graph.title) for graph in package.workspace.graphs], self
            )
            if dialog.exec() != dialog.DialogCode.Accepted:
                return
            selected = dialog.selected_ids()
            if not selected:
                return
        except Exception as exc:
            QMessageBox.critical(self, "Import graph", str(exc))
            return
        # Catalog, snapshots, warnings and archival status are all part of
        # the controller state the command captures and restores.  The package
        # already read for the selection is reused, not read a second time.
        if self._push_edit(
            WorkspaceEditCommand(
                self, "Import graph", lambda: self.controller.import_from_package(package, selected)
            ),
            "Import graph",
        ) and package.messages:
            QMessageBox.warning(self, "Package warnings", "\n".join(package.messages))

    def _collect_artifacts(self, *, update_workspace: bool = True):
        """Previews, renderer data and the 3-D cameras to save.

        With ``update_workspace`` (a full save) changed cameras are written
        into the workspace; otherwise (a graph package) they are returned as
        ``graph_updates`` for the file only, so saving a graph package no
        longer marks the workspace unsaved (review 2026-12, L4).
        """
        previews = dict(self.controller.previews)
        renderer_data = dict(self.controller.renderer_data)
        graph_updates: dict[str, GraphDocument] = {}
        for index in range(self.tabs.count()):
            page = self.tabs.widget(index)
            if isinstance(page, GraphPage):
                try:
                    update = page.current_renderer_config()
                    if update:
                        graph = self.controller.workspace.graph(page.graph_id)
                        config = {**graph.renderer_config, **update}
                        if config != graph.renderer_config:
                            changed = replace(graph, renderer_config=config)
                            if update_workspace:
                                self.controller.update_graph(changed)
                            else:
                                graph_updates[graph.id] = changed
                    previews[page.graph_id] = page.capture_preview()
                    data = page.renderer_data()
                    if data:
                        renderer_data[page.graph_id] = data
                except Exception:
                    log.exception("could not capture graph preview")
        state = {
            "window_state": base64.b64encode(self.saveState()).decode("ascii"),
            "geometry": base64.b64encode(self.saveGeometry()).decode("ascii"),
        }
        if update_workspace:
            self.controller.workspace.layout_state = json.dumps(state)
        return previews, renderer_data, graph_updates

    def _save(self) -> bool:
        if self.controller.package_path is None:
            return self._save_workspace_as()
        return self._save_to(self.controller.package_path)

    def _save_workspace_as(self) -> bool:
        # The open package, or a name made from the workspace title in the
        # last workspace's folder: never the previous workspace's own file
        # name, which Enter plus "Replace?" would overwrite (review L1).
        if self.controller.package_path is not None:
            initial_path = str(self.controller.package_path)
        else:
            previous = self.user_state.get(LAST_WORKSPACE_PATH_KEY, "")
            folder = Path(previous).expanduser().parent if previous else Path.home()
            title = self.controller.workspace.title.strip() or "workspace"
            initial_path = str(folder / f"{_safe_file_stem(title, 'workspace')}.bernardyn.h5")
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save workspace package",
            initial_path,
            "Bernardyn (*.bernardyn.h5)",
        )
        return bool(path) and self._save_to(path)

    def _save_graph(self) -> bool:
        graph = self._current_graph()
        if graph is None:
            return False
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save graph package",
            self._export_default(graph.title, ".bernardyn.h5"),
            "Bernardyn (*.bernardyn.h5)",
        )
        if path:
            self._remember_export_folder(path)
        return bool(path) and self._save_to(path, graph_ids=[graph.id])

    def _export_default(self, title: str, suffix: str) -> str:
        """Default export path: the last export folder and a name from the title."""
        stored = self.user_state.get(LAST_EXPORT_FOLDER_KEY, "")
        folder = Path(stored) if isinstance(stored, str) and stored else Path.home()
        return str(folder / f"{_safe_file_stem(title, 'graph')}{suffix}")

    def _remember_export_folder(self, path: str | Path) -> None:
        self.user_state.set(LAST_EXPORT_FOLDER_KEY, str(Path(path).parent))
        self.user_state.save()

    def _current_graph_title(self) -> str:
        graph = self._current_graph()
        return graph.title if graph is not None else "graph"

    def _save_to(self, path, graph_ids=None) -> bool:
        target = ensure_package_suffix(path).resolve()
        package_path = self.controller.package_path
        if (
            target != Path(path).expanduser().resolve()
            and target.exists()
            and target != package_path
        ):
            # The dialog's "Replace?" prompt was about the name typed, not
            # the corrected one (review 2026-12, L17).
            answer = QMessageBox.question(
                self,
                "Replace package",
                f"{target.name} already exists. Replace it?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        if graph_ids is not None and package_path is not None and target == package_path.resolve():
            # Saving one graph onto the open workspace file would replace the
            # whole workspace package with that graph, while the window still
            # believed the workspace was saved there.
            QMessageBox.warning(
                self,
                "Save graph package",
                f"{target.name} is the open workspace. Choose a different file for the graph "
                "package, or use Save to save the whole workspace.",
            )
            return False
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.critical(self, "Save package", str(exc))
            return False
        lock, acquired = self._lock_or_ask(target)
        if lock is None:
            return False
        try:
            previews, renderer_data, graph_updates = self._collect_artifacts(
                update_workspace=graph_ids is None
            )
            saved = self.controller.save(
                target,
                graph_ids=graph_ids,
                previews=previews,
                renderer_data=renderer_data,
                graph_updates=graph_updates,
            )
            if graph_ids is None:
                self._mark_saved()
                previous_lock = self._workspace_lock
                previous_path = self._locked_workspace_path
                self._workspace_lock = lock
                self._locked_workspace_path = saved
                if previous_lock is not None and previous_lock is not lock and previous_path != saved:
                    previous_lock.unlock()
                self._remember_workspace(saved)
                self._update_workspace_indicator()
            elif acquired:
                lock.unlock()
            self.statusBar().showMessage(f"Saved {saved.name}", 5000)
            return True
        except Exception as exc:
            if acquired:
                lock.unlock()
            QMessageBox.critical(self, "Save package", str(exc))
            return False

    def _export_image(self) -> None:
        page = self._current_page()
        if not isinstance(page, GraphPage):
            return
        graph = self._current_graph()
        is_3d = bool(graph and graph.renderer_id.startswith("opengl"))
        filter_value = "Images (*.png *.jpg *.jpeg)" if is_3d else "Images (*.png *.jpg *.jpeg *.svg)"
        path, _ = QFileDialog.getSaveFileName(
            self, "Export graph image", self._export_default(self._current_graph_title(), ".png"),
            filter_value,
        )
        if path:
            if not Path(path).suffix:
                # Linux file dialogs do not add the suffix of the filter.
                path = f"{path}.png"
            self._remember_export_folder(path)
            try:
                page.save_image(path)
            except Exception as exc:
                QMessageBox.critical(self, "Export image", str(exc))

    def _copy_graph(self) -> None:
        page = self._current_page()
        if isinstance(page, GraphPage):
            page.copy_to_clipboard()
            self.statusBar().showMessage("Graph image copied to the clipboard", 3000)

    def _preview_output(self) -> None:
        page = self._current_page()
        graph = self._current_graph()
        if not isinstance(page, GraphPage) or graph is None:
            return
        try:
            image = page.output_preview_image()
        except Exception as exc:
            QMessageBox.critical(self, "Preview output", str(exc))
            return
        dialog = OutputPreviewDialog(image, graph.title, self, dpi=graph.dpi)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.destroyed.connect(
            lambda *_: self._output_previews.remove(dialog)
            if dialog in self._output_previews
            else None
        )
        self._output_previews.append(dialog)
        dialog.show()

    def _print_graph(self) -> None:
        page = self._current_page()
        if not isinstance(page, GraphPage):
            return
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        dialog = QPrintDialog(printer, self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        try:
            page.print_to(printer)
        except Exception as exc:
            QMessageBox.critical(self, "Print graph", str(exc))

    def _reset_graph_defaults(self) -> None:
        graph = self._current_graph()
        if graph is None:
            return
        answer = QMessageBox.question(
            self,
            "Reset graph to defaults",
            "Reset graph settings, axes, legend, annotations, and background?\n"
            "Loaded datasets and their curve styles will be kept.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        defaults = GraphDocument(
            id=graph.id,
            title=graph.title,
            renderer_id=graph.renderer_id,
            series=graph.series,
            description=graph.description,
            notes=graph.notes,
        )
        # Reset presentation only: keep the scientific view and label the axes
        # for the data actually plotted, not for a default I(Q) graph.
        first = (
            self.controller.workspace.datasets[graph.series[0].dataset_id] if graph.series else None
        )
        x_label, y_label = self.controller.axis_labels(graph.view_transform_id, first)
        if isinstance(first, GenericCurve):
            x_log, y_log = graph.x_axis.log, graph.y_axis.log
        else:
            transform = self.controller.transforms.get(graph.view_transform_id)
            x_log, y_log = transform.default_x_log, transform.default_y_log
        defaults = replace(
            defaults,
            view_transform_id=graph.view_transform_id,
            x_axis=replace(defaults.x_axis, label=x_label, log=x_log),
            y_axis=replace(defaults.y_axis, label=y_label, log=y_log),
        )
        self._push_edit(
            GraphEditCommand(self, graph, defaults, True, "Reset graph to defaults"),
            "Reset graph to defaults",
        )

    def _export_csv(self) -> None:
        page = self._current_page()
        if not isinstance(page, GraphPage):
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export displayed data",
            self._export_default(self._current_graph_title(), ".csv"), "CSV (*.csv)",
        )
        if path:
            self._remember_export_folder(path)
            try:
                page.export_csv(
                    path, uncertainty_notes=self.controller.estimated_uncertainty_notes(page.graph_id)
                )
            except Exception as exc:
                QMessageBox.critical(self, "Export data", str(exc))

    def _export_itx(self) -> None:
        page = self._current_page()
        if not isinstance(page, GraphPage):
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export displayed data",
            self._export_default(self._current_graph_title(), ".itx"), "Igor Text (*.itx)",
        )
        if path:
            self._remember_export_folder(path)
            try:
                page.export_itx(
                    path, uncertainty_notes=self.controller.estimated_uncertainty_notes(page.graph_id)
                )
            except Exception as exc:
                QMessageBox.critical(self, "Export data", str(exc))

    def _export_h5xp(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export canonical data to Igor",
            self._export_default(self.controller.workspace.title or "bernardyn_data", ".h5xp"),
            "Igor HDF5 experiment (*.h5xp)",
        )
        if path:
            self._remember_export_folder(path)
            try:
                export_datasets_to_h5xp(path, self.controller.workspace)
            except Exception as exc:
                QMessageBox.critical(self, "Igor export", str(exc))

    def _recompute_graph(self) -> None:
        graph = self._current_graph()
        if graph is None:
            return
        self._push_edit(
            WorkspaceEditCommand(
                self,
                "Recompute with current version",
                lambda: self.controller.recompute_graph(graph.id),
            ),
            "Recompute graph",
        )

    def _apply_series_preset(self, preset: str) -> None:
        graph = self._current_graph()
        if graph is None:
            return
        # Continuous scales span first to last series, so they are sampled for
        # the current series count (re-apply the preset after adding data).
        changed = apply_series_preset(graph.series, preset, PALETTE)
        after = graph.replace_series(changed)
        self._push_edit(
            GraphEditCommand(self, graph, after, False, "Apply series preset"), "Series preset"
        )

    def _template_folder(self) -> Path:
        # Templates moved from Qt's application-data folder to the user
        # folder (next to state.json and logs) in 1.4; copy older ones once.
        previous = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
        return template_folder(Path(previous) / "templates" if previous else None)

    def _save_template(self) -> None:
        graph = self._current_graph()
        if graph is None:
            return
        name, ok = QInputDialog.getText(self, "Save template", "Template name:", text=graph.title)
        if not ok or not name.strip():
            return
        destination = self._template_folder() / template_file_name(name)
        # Different names can map to one file name; never replace one silently.
        if destination.exists() and QMessageBox.question(
            self,
            "Save template",
            f"A template saved as {destination.name} already exists. Replace it?",
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            save_template(destination, graph, name.strip())
        except OSError as exc:
            QMessageBox.warning(self, "Save template", str(exc))

    def _choose_template(self, title: str) -> Path | None:
        templates = sorted(self._template_folder().glob(f"*{TEMPLATE_SUFFIX}"))
        if not templates:
            QMessageBox.information(self, title, "No saved templates are available.")
            return None
        labels = []
        for path in templates:
            try:
                document = load_template(path)
                labels.append(f"{document.get('name') or path.name} — {template_summary(document)}")
            except Exception as exc:
                labels.append(f"{path.name} — unreadable ({exc})")
        selected, ok = QInputDialog.getItem(self, title, "Template:", labels, 0, False)
        if not ok:
            return None
        return templates[labels.index(selected)]

    def _apply_template(self) -> None:
        graph = self._current_graph()
        path = self._choose_template("Apply template")
        if graph is None or path is None:
            return
        try:
            after = apply_template(graph, load_template(path))
        except Exception as exc:
            QMessageBox.warning(self, "Apply template", f"{path.name}: {exc}")
            return
        self._push_edit(GraphEditCommand(self, graph, after, True, "Apply graph template"), "Apply template")

    def _rename_template(self) -> None:
        path = self._choose_template("Rename template")
        if path is None:
            return
        try:
            current = str(load_template(path).get("name") or path.name)
        except Exception as exc:
            QMessageBox.warning(self, "Rename template", f"{path.name}: {exc}")
            return
        name, ok = QInputDialog.getText(self, "Rename template", "New name:", text=current)
        if not ok or not name.strip() or name.strip() == current:
            return
        try:
            rename_template(path, name)
        except Exception as exc:
            QMessageBox.warning(self, "Rename template", str(exc))

    def _delete_template(self) -> None:
        path = self._choose_template("Delete template")
        if path is not None and QMessageBox.question(self, "Delete template", f"Delete {path.name}?") == QMessageBox.StandardButton.Yes:
            try:
                path.unlink()
            except OSError as exc:
                QMessageBox.warning(self, "Delete template", str(exc))

    def _restore_layout(self) -> None:
        if not self.controller.workspace.layout_state:
            self._reset_panel_layout()
            return
        try:
            state = json.loads(self.controller.workspace.layout_state)
            self.restoreState(base64.b64decode(state["window_state"]))
            self.restoreGeometry(base64.b64decode(state["geometry"]))
        except Exception:
            log.warning("could not restore saved window layout", exc_info=True)
        finally:
            # A floating dock may have been left on a disconnected display, or
            # hidden with its close button.  Its location is convenience state,
            # not workspace data, so never let it make the primary controls
            # disappear on the next launch.
            self._reset_panel_layout()
            # The File browser may stay closed, but never stranded off-screen.
            if self.files_dock.isFloating() and not self._on_some_screen(self.files_dock):
                self._place_files_dock()

    def _confirm_discard(self) -> bool:
        if not self.controller.workspace.dirty:
            return True
        answer = QMessageBox.question(
            self,
            "Unsaved changes",
            "Save the current workspace before continuing?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        if answer == QMessageBox.StandardButton.Save:
            return self._save()
        return True

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.files_panel.settings_changed:
            self._save_files_panel_state()
        if self._confirm_discard():
            # Only once the close is accepted: Close, then Cancel, must not
            # silently drop a running load (review 2026-12, L2).
            for worker in self._workers:
                worker.cancelled = True
            for job in self._jobs:
                job.cancelled = True
            self.files_panel.selector.cancel_reads()
            self._release_workspace_lock()
            event.accept()
        else:
            event.ignore()
