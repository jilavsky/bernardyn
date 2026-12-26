"""GUI application entry point."""

from __future__ import annotations

import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from bernardyn import __version__
from bernardyn.gui import raised_buttons
from bernardyn.gui._qt import QApplication, QEvent, QObject, Qt, QTimer
from bernardyn.gui.icon import set_app_icon
from bernardyn.gui.main_window import MainWindow
from bernardyn.io.container import is_package
from bernardyn.state import user_folder

__all__ = [
    "LOG_FILE_NAME",
    "LOG_FOLDER_NAME",
    "WorkspaceWindowManager",
    "configure_logging",
    "install_exception_hooks",
    "main",
]


class _FileOpenFilter(QObject):
    """Receives macOS "open this file" events (double-click, Open With, Dock drop)."""

    def __init__(self, manager: WorkspaceWindowManager) -> None:
        super().__init__()
        self.manager = manager

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
        if event.type() == QEvent.Type.FileOpen:
            path = event.file() or event.url().toLocalFile()
            if path:
                self.manager.open_files([path])
                return True
        return False


class WorkspaceWindowManager:
    """Own every top-level window in this process and route workspace opens."""

    def __init__(self) -> None:
        self.windows: list[MainWindow] = []
        #: Set once a file arrives from the command line or the system, so
        #: the last workspace is not also reopened at startup.
        self.files_requested = False

    def _make_window(self) -> MainWindow:
        window = MainWindow()
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        window.newWindowRequested.connect(self.new_window)
        window.openWorkspaceRequested.connect(self.open_workspace)
        window.destroyed.connect(lambda *_: self._forget_window(window))
        self.windows.append(window)
        return window

    def _forget_window(self, window: MainWindow) -> None:
        if window in self.windows:
            self.windows.remove(window)

    @staticmethod
    def _activate(window: MainWindow) -> None:
        window.show()
        window.raise_()
        window.activateWindow()

    def new_window(self) -> MainWindow:
        window = self._make_window()
        window.show()
        return window

    def open_files(self, paths) -> None:
        """Open packages and data files handed over by the system (TODO N03).

        Packages open in a pristine window, the window that already has them,
        or a new window; other files are imported into the active window like
        a drop.
        """
        paths = [Path(path).expanduser() for path in paths]
        paths = [path for path in paths if path.exists()]
        if not paths:
            return
        self.files_requested = True
        data = []
        for path in paths:
            if is_package(path):
                target = path.resolve()
                if any(window.workspace_path == target for window in self.windows):
                    self.open_workspace(target)
                    continue
                pristine = next((window for window in self.windows if window.is_pristine), None)
                if pristine is not None:
                    self._activate(pristine)
                    pristine.open_workspace(target)
                else:
                    self.open_workspace(target)
            else:
                data.append(path)
        if data:
            window = self._active_window() or self.new_window()
            self._activate(window)
            window._dropped_data_paths(data)

    def _active_window(self) -> MainWindow | None:
        active = QApplication.activeWindow()
        if isinstance(active, MainWindow) and active in self.windows:
            return active
        return self.windows[-1] if self.windows else None

    def restore_last_workspace(self, window: MainWindow) -> None:
        """Reopen the last workspace, unless files were opened at startup."""
        if not self.files_requested and window in self.windows:
            window.restore_last_workspace()

    def open_workspace(self, path: str | Path) -> MainWindow | None:
        target = Path(path).expanduser().resolve()
        for window in self.windows:
            if window.workspace_path == target:
                self._activate(window)
                return window
        window = self._make_window()
        if not window.open_workspace(target):
            window.deleteLater()
            return None
        self._activate(window)
        return window


#: Log folder inside :func:`bernardyn.state.user_folder`.
LOG_FOLDER_NAME = "logs"
LOG_FILE_NAME = "bernardyn.log"
log = logging.getLogger("bernardyn")


def configure_logging(level: str = "INFO", directory: Path | None = None) -> Path | None:
    """Log to stderr (when there is one) and to a rotating file.

    ``bernardyn`` is a GUI script: on Windows it has no console, so without
    the file an error that only reaches the log would vanish.  Returns the
    log file path, or None when it cannot be created (read-only home).
    """
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    if sys.stderr is not None and not any(
        isinstance(handler, logging.StreamHandler) and not isinstance(handler, logging.FileHandler)
        for handler in root.handlers
    ):
        stream = logging.StreamHandler()
        stream.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        root.addHandler(stream)
    folder = directory or user_folder() / LOG_FOLDER_NAME
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / LOG_FILE_NAME
        if not any(
            isinstance(handler, RotatingFileHandler) and Path(handler.baseFilename) == path
            for handler in root.handlers
        ):
            handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
            handler.setFormatter(formatter)
            root.addHandler(handler)
        return path
    except OSError:
        log.warning("could not create the log file in %s", folder, exc_info=True)
        return None


def install_exception_hooks(log_path: Path | None) -> None:
    """Log every uncaught exception and show it, instead of losing it.

    PySide routes exceptions raised in slots through ``sys.excepthook``;
    without a hook they are printed to a console a Windows GUI process does
    not have.  Worker-thread exceptions are logged only (no dialogs off the
    GUI thread).
    """
    showing = False

    def report(kind, value, traceback) -> None:
        nonlocal showing
        if issubclass(kind, KeyboardInterrupt):
            sys.__excepthook__(kind, value, traceback)
            return
        log.critical("Uncaught exception", exc_info=(kind, value, traceback))
        app = QApplication.instance()
        if app is None or showing or threading.current_thread() is not threading.main_thread():
            return
        showing = True
        try:
            from bernardyn.gui._qt import QMessageBox

            details = f"\n\nDetails were written to {log_path}." if log_path else ""
            QMessageBox.critical(
                None,
                "Bernardyn error",
                f"An unexpected error occurred:\n\n{kind.__name__}: {value}{details}\n\n"
                "Your work has not been saved automatically; consider saving under a new name.",
            )
        finally:
            showing = False

    def report_thread(arguments: threading.ExceptHookArgs) -> None:
        log.critical(
            "Uncaught exception in thread %s",
            getattr(arguments.thread, "name", "?"),
            exc_info=(arguments.exc_type, arguments.exc_value, arguments.exc_traceback),
        )

    sys.excepthook = report
    threading.excepthook = report_thread


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 1 and args[0] in {"--version", "-version", "--v", "-V"}:
        print(f"Bernardyn {__version__}")
        return 0
    # BERNARDYN_LOG_LEVEL=DEBUG turns on the per-annotation placement trace
    # and the renderer's coordinate diagnostics.
    level = os.environ.get("BERNARDYN_LOG_LEVEL", "INFO").upper()
    log_path = configure_logging(level)
    install_exception_hooks(log_path)
    log.info("Bernardyn %s starting", __version__)
    if QApplication.instance() is None:
        # PyQtGraph compiles each 3-D item's shader program once, in the first
        # OpenGL context, and reuses it in every view.  Without shared
        # contexts a second 3-D graph gets glUseProgram "invalid value" and
        # its lines do not draw.  Must be set before QApplication exists.
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication.instance() or QApplication([sys.argv[0], *args])
    app.setApplicationName("Bernardyn")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("Bernardyn")
    raised_buttons.install(app)  # shared raised-button look (vendored from pyIrena)
    set_app_icon(app)  # Dock / taskbar / title-bar icon for every workspace window
    windows = WorkspaceWindowManager()
    file_open_filter = _FileOpenFilter(windows)
    app.installEventFilter(file_open_filter)
    window = windows.new_window()
    # Packages or data files named on the command line (or by a file
    # association) open instead of the last workspace.
    files = [arg for arg in args if not arg.startswith("-") and Path(arg).exists()]
    if files:
        QTimer.singleShot(0, lambda: windows.open_files(files))
    # Run after the window is visible so a stored dock layout can be restored
    # along with the saved workspace.  On macOS a double-clicked package
    # arrives as a FileOpen event just after start; wait for it briefly.
    delay = 300 if sys.platform == "darwin" else 0
    QTimer.singleShot(delay, lambda: windows.restore_last_workspace(window))
    exit_code = app.exec()
    app.removeEventFilter(file_open_filter)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
