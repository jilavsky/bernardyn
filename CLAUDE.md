# Bernardyn — notes for coding agents

Publication-oriented plotting workbench for SAXS/USAXS/WAXS data (PySide6 +
PyQtGraph). Graphs and their data live in portable HDF5 graph packages.
`AGENTS.md` points here; this file is the one to edit.

## Where things are

| Path | What |
|---|---|
| `bernardyn/core/` | Models (`models.py`), view transforms (`transforms.py`, the Irena formulas), units, colour presets, `ApplicationController` (`controller.py`). numpy only, no Qt. |
| `bernardyn/io/` | Readers (`sources.py` via pyIrena, `results.py` for saved pyIrena results, `result_batch.py`), graph packages (`container.py`), exports, File browser listing. No Qt. |
| `bernardyn/renderers/` | `plot2d.py` (PyQtGraph 2-D renderer, page/point scaling, SVG/PNG export), `opengl.py` (3-D). |
| `bernardyn/gui/` | `main_window.py` plus its mixins `loading.py`, `preview.py`, `workspace_lock.py`; `workers.py`, `undo_commands.py`, `window_support.py`; `dialogs.py` (incl. `DataSelectorWidget`), `inspector.py`, `file_browser_panel.py`, `graph_page.py`. |
| `bernardyn/api.py`, `cli.py`, `mcp/` | Headless recipes: Python API, `bernardyn-plot`, local MCP server. |
| `bernardyn/schemas/`, `docs/reference/graph-package-v3.md` | Graph package format. |
| `TODO.md` | The single list of open work. `CHANGELOG.md` records what shipped. |
| `docs/` | Sphinx/MyST user, reference and developer docs. |
| `testData/` | Real data files used by tests and doc screenshots. |

## Commands

```sh
conda env create -f environment.yml        # env "bernardyn"; expects ../pyirena next to this repo
QT_QPA_PLATFORM=offscreen python -m pytest -q -p no:cacheprovider
python -m ruff check bernardyn tests
python -m ruff format --check bernardyn tests
python ~/GitHub/pyirena/scripts/sync_raised_buttons.py   # vendored button style, check for drift
/opt/miniconda3/envs/bernardyn/bin/sphinx-build -W --keep-going -b html docs /tmp/bernardyn-docs
```

Build the docs with the `bernardyn` env's `sphinx-build` (`environment.yml`
installs `docs/requirements.txt` there), not a separate docs env: the API
pages import `bernardyn`. The pins need Python 3.13; if `sphinx-build` is
missing, run `/opt/miniconda3/envs/bernardyn/bin/python -m pip install -r docs/requirements.txt`.

## Rules that are easy to break

- **Qt only through `bernardyn/gui/_qt.py`.** PySide6, never PyQt6.
  `core/`, `io/`, `template/`, `api.py`, `cli.py` and `mcp/` must import without
  Qt; `tests/test_housekeeping.py` enforces it.
- **Never edit `gui/raised_buttons.py`**: it is a byte-identical copy of
  pyIrena's; change pyIrena's and run the sync script.
- **Saved packages stay readable.** Never change the package format without
  asking; `from_dict()` defaults every field; `MIN_READER_VERSION` and the
  schema version in `io/container.py` change only with a format change.
- **Numbers match Irena.** View formulas and uncertainties are validated
  against Igor Irena; a rewrite that shifts a value is a regression.
- **File reads are serialised** by `io.access.SOURCE_ACCESS_LOCK`
  (concurrent HDF5 opens fail over SSHFS-Win). GUI code reads files off the
  GUI thread: `DataSelectorWidget.read_files()` and `MainWindow._start_job()`.
- **Units:** Q in Å⁻¹; intensity in cm⁻¹ only when the file says so,
  otherwise `arb` ("arb. units"), never assumed.
- **Physical page:** text, lines and symbols are points on a page of
  `width_in` inches; on screen and in exports alike (`renderers/plot2d.py`).

## Tests

- A modal dialog in a test hangs the run (the 60 s watchdog in
  `tests/conftest.py` then dumps stacks). Patch `QMessageBox`, `QInputDialog`
  and `QFileDialog` methods first.
- Background reads: call `selector.wait_for_reads()` or
  `window.wait_for_jobs()` before checking results.
- The tests set `BERNARDYN_HOME` to a temporary folder, so they never touch
  the real `~/.bernardyn` (state, logs, templates).
- OpenGL needs a native platform; offscreen Qt has none, so 3-D tests that
  need it skip there.

## Releases

Version lives in `pyproject.toml`, `bernardyn/__init__.py` and
`recipe/meta.yaml` (a test checks they agree). Publishing a GitHub Release
uploads to PyPI (`docs/developer/releasing.md`).
