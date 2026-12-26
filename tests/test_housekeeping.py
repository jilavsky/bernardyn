"""Repository contracts: versions agree, entry points agree, layers stay Qt-free."""

from __future__ import annotations

import pkgutil
import re
import subprocess
import sys
from pathlib import Path

import pytest

tomllib = pytest.importorskip("tomllib")  # Python 3.11+

import bernardyn

ROOT = Path(__file__).resolve().parents[1]

#: Modules allowed to import Qt, PyQtGraph or OpenGL when imported (TODO Q05).
QT_LAYERS = ("bernardyn.gui", "bernardyn.renderers", "bernardyn.app", "bernardyn.__main__")
#: ``bernardyn.gui`` itself and modules that are pure Python by design.
QT_FREE_IN_GUI = ("bernardyn.gui", "bernardyn.gui.dataset_filters", "bernardyn.gui.raised_buttons")
GRAPHICS_MODULES = ("PySide6", "pyqtgraph", "OpenGL", "matplotlib")


def _pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def _recipe() -> str:
    return (ROOT / "recipe" / "meta.yaml").read_text(encoding="utf-8")


def test_version_is_the_same_in_pyproject_package_and_conda_recipe():
    version = _pyproject()["project"]["version"]
    recipe = re.search(r'{%\s*set version\s*=\s*"([^"]+)"\s*%}', _recipe())
    assert bernardyn.__version__ == version
    assert recipe is not None and recipe.group(1) == version


def test_conda_recipe_installs_every_entry_point():
    project = _pyproject()["project"]
    declared = {**project.get("scripts", {}), **project.get("gui-scripts", {})}
    listed = dict(re.findall(r"^\s*-\s*([\w-]+)\s*=\s*([\w.:]+)\s*$", _recipe(), re.MULTILINE))
    assert listed == declared


def test_conda_recipe_excludes_the_same_pyside6_releases():
    pyside = next(
        dependency
        for dependency in _pyproject()["project"]["dependencies"]
        if dependency.lower().startswith("pyside6")
    )
    excluded = set(re.findall(r"!=\s*([\d.*]+)", pyside))
    recipe_line = re.search(r"^\s*-\s*pyside6\s+(.+)$", _recipe(), re.MULTILINE | re.IGNORECASE)
    assert recipe_line is not None
    assert set(re.findall(r"!=\s*([\d.*]+)", recipe_line.group(1))) == excluded


def _qt_free_modules() -> list[str]:
    names = [info.name for info in pkgutil.walk_packages(bernardyn.__path__, "bernardyn.")]
    return [
        name
        for name in names
        if name in QT_FREE_IN_GUI
        or not any(name == layer or name.startswith(layer + ".") for layer in QT_LAYERS)
    ]


@pytest.mark.parametrize("module", _qt_free_modules())
def test_core_io_api_and_mcp_layers_do_not_import_graphics(module):
    """Core, io, template, api, cli and MCP import without Qt (house layering rule)."""
    code = (
        f"import sys, {module}\n"
        f"print(','.join(n for n in {GRAPHICS_MODULES!r} if n in sys.modules))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT, check=False
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "", f"{module} imports {result.stdout.strip()}"


def test_user_folder_follows_bernardyn_home(tmp_path, monkeypatch):
    from bernardyn.state import UserState, user_folder

    monkeypatch.setenv("BERNARDYN_HOME", str(tmp_path / "home"))
    assert user_folder() == tmp_path / "home"
    assert UserState().path == tmp_path / "home" / "state.json"
    monkeypatch.delenv("BERNARDYN_HOME")
    assert user_folder() == Path.home() / ".bernardyn"


def test_templates_from_the_previous_folder_are_copied_once(tmp_path, monkeypatch):
    from bernardyn.core.controller import ApplicationController
    from bernardyn.template.graph_templates import (
        MIGRATION_MARKER,
        save_template,
        template_file_name,
        template_folder,
    )

    monkeypatch.setenv("BERNARDYN_HOME", str(tmp_path / "home"))
    graph = ApplicationController().workspace.graphs[0]
    previous = tmp_path / "AppData" / "templates"
    old = save_template(previous / template_file_name("old"), graph, "old")
    clash = save_template(previous / template_file_name("both"), graph, "previous both")
    target = tmp_path / "home" / "templates"
    kept = save_template(target / template_file_name("both"), graph, "current both")
    kept_text = kept.read_text(encoding="utf-8")

    folder = template_folder(previous)

    assert folder == target
    assert (target / old.name).read_text(encoding="utf-8") == old.read_text(encoding="utf-8")
    assert kept.read_text(encoding="utf-8") == kept_text  # never replaced
    assert old.exists() and clash.exists()  # the previous folder is left alone
    assert (target / MIGRATION_MARKER).exists()
    # A template deleted after the copy does not come back.
    (target / old.name).unlink()
    template_folder(previous)
    assert not (target / old.name).exists()
