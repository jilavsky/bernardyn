"""One lock for every read of a source file, across threads.

Concurrent HDF5 opens over an SSHFS-Win network drive fail with spurious
"group not found" errors, which is why the window loads data on a one-thread
pool.  Discovery, result surveys and File-browser previews also open files,
some on the GUI thread, so they could still overlap a load running in that
pool.  Every entry point that opens a source file holds this lock for the
whole operation, so at most one source file is open at a time.  It is
re-entrant, so nested readers do not deadlock.

The GUI thread may wait for one file read in progress; that is the price of
never reading two files at once.
"""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable
from typing import ParamSpec, TypeVar

__all__ = ["READER_MODULES", "SOURCE_ACCESS_LOCK", "preload_readers", "serialized"]

SOURCE_ACCESS_LOCK = threading.RLock()

P = ParamSpec("P")
R = TypeVar("R")


#: pyIrena modules the readers import on first use.  Some pull in SciPy
#: (pyIrena Modeling imports scipy.stats).
READER_MODULES = (
    "pyirena.io",
    "pyirena.io.hdf5",
    "pyirena.io.results",
    "pyirena.io.schema",
    "pyirena.io.nxcansas_sizes",
    "pyirena.io.nxcansas_modeling",
    "pyirena.io.nxcansas_simple_fits",
    "pyirena.io.nxcansas_waxs_peakfit",
    "pyirena.io.nxcansas_carbon_fit",
)
_preloaded = False


def preload_readers() -> None:
    """Import the reader modules now, on the calling (GUI) thread.

    The first import of SciPy's extension modules in a background thread,
    while the GUI thread runs Qt's event loop, crashed the process
    (segmentation fault, seen when importing saved results).  The GUI calls
    this before it starts any background read, so worker threads only use
    modules that are already imported.  Cheap after the first call; a module
    that is missing (older pyIrena) is skipped, its reader reports that.
    """
    global _preloaded
    if _preloaded:
        return
    import importlib

    for name in READER_MODULES:
        try:
            importlib.import_module(name)
        except Exception:  # an optional reader; its use reports the problem
            continue
    _preloaded = True


def serialized(function: Callable[P, R]) -> Callable[P, R]:
    """Run ``function`` while holding :data:`SOURCE_ACCESS_LOCK`."""

    @functools.wraps(function)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        with SOURCE_ACCESS_LOCK:
            return function(*args, **kwargs)

    return wrapper
