"""Constants and helpers shared by the main window and its mixins."""

from __future__ import annotations

import re
from pathlib import Path

from bernardyn._docs import docs_url
from bernardyn.core.models import GraphDocument
from bernardyn.gui._qt import (
    QUrl,
)
from bernardyn.io.result_batch import survey_results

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
