"""Constants and helpers shared by the main window and its mixins."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from bernardyn._docs import docs_url
from bernardyn.core.models import GraphDocument
from bernardyn.gui._qt import (
    QUrl,
)
from bernardyn.io.result_batch import survey_results

__all__ = [
    "DATA_SELECTOR_KEY",
    "FILES_PANEL_KEY",
    "LAST_EXPORT_FOLDER_KEY",
    "LAST_WORKSPACE_PATH_KEY",
    "RECENT_WORKSPACES_KEY",
    "RECENT_WORKSPACES_LIMIT",
    "log_failure",
]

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


_failure_log = logging.getLogger("bernardyn.gui")


def log_failure(action: str, exc: BaseException) -> None:
    """Write a failure that a dialog reports, with its traceback, to the log.

    The dialog shows only the message.  On Windows the GUI has no console, so
    the log file (``~/.bernardyn/logs``) is the only record of where it came
    from (TODO Q06).
    """
    _failure_log.warning(
        "%s failed: %s", action, exc, exc_info=(type(exc), exc, exc.__traceback__)
    )
