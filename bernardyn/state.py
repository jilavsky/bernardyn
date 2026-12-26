"""Small, development-friendly user state stored outside graph packages."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

__all__ = [
    "USER_FOLDER_ENV",
    "UserState",
    "user_folder",
]

#: Environment variable naming another folder for Bernardyn's own files.
USER_FOLDER_ENV = "BERNARDYN_HOME"


def user_folder() -> Path:
    """Return the folder for Bernardyn's own files.

    It holds ``state.json``, ``logs/`` and ``templates/``.  The default is
    ``~/.bernardyn``; the ``BERNARDYN_HOME`` environment variable names
    another folder (used by the tests so they never touch the real one).
    """
    override = os.environ.get(USER_FOLDER_ENV, "").strip()
    return Path(override).expanduser() if override else Path.home() / ".bernardyn"


class UserState:
    """Persist non-scientific UI choices in ``state.json`` in :func:`user_folder`.

    This state is intentionally separate from portable graph packages. A bad
    or manually edited file is treated as an empty state rather than blocking
    application startup.
    """

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else user_folder() / "state.json"
        self.values: dict[str, Any] = self._read()
        # Keys set since the last save.  Several windows (each with its own
        # UserState) share one file: save() writes only these keys over what
        # is on disk now, so one window no longer wipes another's recent
        # workspaces or File-browser settings (review 2026-12, M13).
        self._changed: set[str] = set()

    def _read(self) -> dict[str, Any]:
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return value if isinstance(value, dict) else {}

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self.values[key] = value
        self._changed.add(key)

    def reload(self) -> None:
        """Re-read the file, keeping values set here and not yet saved.

        Call before a read-modify-write of a shared value (the recent
        workspace list), so another window's additions are kept.
        """
        self.values = {**self._read(), **{key: self.values[key] for key in self._changed}}

    def save(self) -> None:
        temporary: Path | None = None
        self.reload()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, name = tempfile.mkstemp(
                prefix=f".{self.path.name}.", suffix=".tmp", dir=self.path.parent, text=True
            )
            temporary = Path(name)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(self.values, stream, indent=2, sort_keys=True)
            os.replace(temporary, self.path)
            self._changed.clear()
        except OSError:
            # Preferences must never prevent opening or saving scientific data.
            if temporary is not None:
                temporary.unlink(missing_ok=True)
