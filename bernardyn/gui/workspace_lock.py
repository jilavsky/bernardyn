"""Workspace edit locks: one window edits a package at a time.

A mixin of :class:`bernardyn.gui.main_window.MainWindow`, split out of
that module unchanged (TODO Q04).
"""

from __future__ import annotations

from pathlib import Path

from bernardyn.gui._qt import (
    QApplication,
    QLockFile,
    QMessageBox,
)

__all__ = [
    "WorkspaceLockMixin",
]


class WorkspaceLockMixin:
    """Workspace edit locks: one window edits a package at a time."""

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
                isinstance(widget, WorkspaceLockMixin)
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

