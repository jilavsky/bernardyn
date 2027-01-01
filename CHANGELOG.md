# Changelog

This file records user-visible changes in Bernardyn. Update it, together with
the relevant user documentation, whenever a feature is added or an existing
behavior changes.

## Unreleased

- Docs: Anisa added to the family navbar.

## 1.4.0 — 2026-12-26

Minor release. The Data browser becomes the graph's curve list and the Graph
inspector is reorganised by task (Series, Axes, Page); residuals can be drawn
in a linked panel under the graph; PDF/TIFF export and the TODO §2–§4 items
(see below). Saved packages gain optional fields only (schema v3): 1.3 opens
them, draws its defaults for the new settings and keeps them on save.

- **Python 3.11 or newer is required** (was 3.10), the same floor as pyIrena, Aida and Anisa. Python 3.10 reached end of life in October 2026, and current NumPy and SciPy need 3.11. `requires-python` has no upper bound; the conda environment still caps Python below 3.14.

### Changed

- **Legend markers follow their curve's symbol size** (at least 4 pt so tiny
  data markers stay readable); **Page → Legend → Symbol size → Fixed** gives
  one size for all, as before. Graphs saved before 1.4 keep their fixed size.
- **The Data browser is the one list of a graph's curves**, with visibility
  check boxes, Check/Uncheck selected, Move up/down, Remove, Copy/Move and
  keys (Space, Delete, Ctrl+↑/↓). The Graph inspector has no list of its
  own: it edits the curves selected in the Data browser.
- **Graph inspector tabs by task**: **Series** (first), **Axes**, **Page**
  (title, fonts, legend, output size), **Annotations**, **3D**; rarely used
  controls are in a collapsed **More** section on each tab.
- **Laptop screens**: below 1600 px the Data browser opens above the
  inspector, so a 1366 × 768 window keeps most of its width for the graph.
- **Series presets colour by sample**: the data, fit and components of one
  saved result file get one colour (B/W: one line style), and continuous
  scales span the samples, not the curves.
- **One graph-compatibility rule**: Add, Copy/Move and Add from workspace
  refuse a curve whose X axis means something else (a radius distribution
  into a Q graph), with the reason; Replace needs data of the same kind.
  Residuals next to their data and model are still allowed.
- **One Undo step per live edit**: holding a spin-box arrow or several quick
  edits of one kind (within 1.5 s) undo together.
- **Files are read in the background.** Selecting a file in the File browser
  or the data dialog, Add and Replace, the preview, importing saved results
  and **File ▸ Open data** no longer freeze the window on a slow network
  drive; the lists show **Reading …** meanwhile, and **Cancel loading** stops
  it. Reads stay one at a time, as SSHFS-Win needs.
- **Minor grid lines follow the graph's setting.** With the grid on, lines
  were drawn at every minor tick, although the saved setting (off by default)
  said otherwise. Graphs with a grid now show major lines only; check
  **Graph inspector ▸ Grid ▸ Minor lines** for the previous look.
- **Graph templates are kept in `~/.bernardyn/templates`**, next to
  Bernardyn's settings and log (they were in the system's application-data
  folder). Existing templates are copied there once; the old folder is left
  as it was.
- **MCP tools return errors instead of raising.** A failed call returns
  `{"ok": false, "error", "error_type", "hint"}`, and every reply carries
  `ok`. An unknown `graph_id` names the package's graph ids. Diagnostics'
  `quantities` read like the axis labels (`Intensity·q⁴ [cm⁻¹·Å⁻⁴] vs q⁴ [Å⁻⁴]`).
- **A saved-results file that cannot be read says so** ("Could not read the
  saved results: …") instead of "No saved pyIrena results in this file".
- Errors reported in a dialog are also written, with their traceback, to
  `~/.bernardyn/logs/bernardyn.log`.

### Added

- **Residuals in a panel below the graph** (Axes → More): residual curves in a
  linked panel sharing the X axis, aligned with the main plot, with a zero
  line and adjustable height; one figure on screen and in every export.
  Headless: `Presentation(residual_panel=True)` (data_fit recipes add the
  residuals), `--residual-panel`, MCP `residual_panel`.
- **What Add and Replace will do** is shown above the File browser buttons:
  file and data counts, the target graph, and Replace's file → series pairing.
- **Result summary in the inspector** for curves from saved pyIrena results:
  χ², time, program and key values (Unified Fit levels, volume fraction, Rg,
  Simple Fits parameters …), also kept in saved packages.
- **Apply template, choose parts…**: apply only a template's style (series
  styles, axis appearance, page) or any chosen parts, keeping the graph's
  title, labels, view and annotations.
- **Watch folder** in the File browser (off by default): new and changed
  files appear every 5 s while data are collected, selection kept.
- **Headless options**: per-input Q unit and missing-uncertainty fraction
  (`ScatteringInput(q_unit=, error_fraction=)`, `--q-unit`, `--error-percent`,
  MCP `q_units`, `error_fractions`), displayed-data CSV output (`csv_path`,
  `--csv`, MCP `csv_output`), and `bernardyn-plot --version`.
- **Open symbols and more shapes**: a **Filled** checkbox (uncheck for outline
  symbols), triangles in four directions, pentagon, hexagon, star and cross.
- **Free legend position**: a dragged legend keeps its place, saved with the
  graph and used in exports; choosing a corner puts it back.
- **View parameters in the inspector**: each series' I₀ and Rg (dimensionless
  Kratky) with unit and origin, editable per series.
- **Edit several series at once**: with several rows selected in the
  inspector, style, colour, multiplier, offset and Q-range edits apply to all
  of them (only the changed value), one Undo step; a note lists differing values.
- **Tick style per axis** (Auto, 10ⁿ / ×10ⁿ, Plain): powers of ten on log axes
  or a common ×10ⁿ after a linear axis label. Auto keeps today's labels.
- **Cursor read-out** in the status bar: X and Y under the mouse and the
  nearest point's series, source row, values and uncertainty.
- **Open a package by dropping it on the window or from the command line**
  (`bernardyn sample.bernardyn.h5`; on macOS also double-click / Open With).
  It opens in an empty window, otherwise in its own window.
- **Use zoom**: store a mouse zoom as the graph's fixed axis limits (inspector
  button, **Graph → Use current zoom as axis limits**, Ctrl+Shift+L), so it
  is saved and exported; **Graph → Autoscale axes** (Ctrl+Shift+A) resets.
- **PDF and TIFF export.** PDF is vector, on a page of exactly the figure's
  output size; TIFF is LZW-compressed at the graph's DPI (3-D graphs: TIFF,
  not PDF). Also in the Python API, `bernardyn-plot` and the MCP tools.
- **Retry** in the load-error summary: loads the failed files again (Replace:
  the whole selection), with the same Q unit and uncertainty choices.
- Text data with semicolons between columns and decimal commas (European
  spreadsheet CSV) are read.
- `BERNARDYN_HOME` names another folder for Bernardyn's settings, logs and
  templates.

### Fixed

- **SVG line widths are points.** They were written as viewer pixels
  ("non-scaling strokes"), so lines looked thinner or thicker depending on
  the program and zoom; they now match the PNG.
- **Several 3-D graphs draw.** With two 3-D views open, the second one's
  lines failed to draw (shared OpenGL contexts are now used).
- Text data read through pyIrena kept zero or negative uncertainties and
  were labelled measured; such points are estimated (error fraction × I) and
  the curve is partly estimated, as in Bernardyn's own reader.
- Each import rendered its graph twice.
- Copy/Move to a new graph could repeat an existing graph's title.
- The conda recipe installs `bernardyn-plot` and `bernardyn-mcp` and has
  the same PySide6 exclusions as the wheel.

### Removed

- The compatibility modules `bernardyn.plot`, `bernardyn.data`,
  `bernardyn.export`, `bernardyn.utils` and `bernardyn/main.py`; import from
  `bernardyn.core.transforms`, `bernardyn.io.sources`, `bernardyn.io.container`
  and `bernardyn.io.igor`, and start with `bernardyn` or `python -m bernardyn`.
- `Plot2DWidget.export_csv` (use `GraphPage.export_csv`, **File ▸ Export
  displayed data as CSV**). Developers: the widgets' `render()` is now
  `render_graph()`, so it no longer shadows `QWidget.render`.

## 1.3.0 — 2026-12-26

Minor release. Fixes from the code review of 2026-12-24 (`git show f2d26e1:planning/code-review-2026-12-24.md`).
Output changes: log-axis error bars, tick labels and the intensity unit of
text data (see Changed), and 3-D images (see Fixed). Saved packages are
unchanged and open as before.

### Changed

- **Log-axis error bars that reach zero or below are drawn**, down to the
  bottom of the axis, as in Igor. They were left out, so the noisiest points
  (background-subtracted data with dI ≥ I) looked the most certain. They do
  not widen automatic axes.
- **Intensity without a stated unit is in arbitrary units, not cm⁻¹.** Text
  files state no unit, and some HDF5 arrays lack a `units` attribute. Such
  data are now labelled **arb. units** and flagged `intensity_unit_missing`
  in their provenance, so adding them to calibrated data gives the
  mixed-units warning. Edit the Y label if you know the data are calibrated.
- **Log axes always have numbers.** An axis showing less than two decades
  (a fixed 0.02–0.08 range, WAXS at q = 1.5–3 Å⁻¹, a zoom) labels 2, 3, 5 …
  multiples, or evenly spaced values on a very narrow range; it used to show
  no numbers at all, also in exported figures.
- **Linear tick labels use one notation per axis** (`0, 1000, 2000`, or
  `0, 1e4, 2e4`), never `1000` next to `2.000e+03`.
- **Titles, axis labels and legend labels are shown as typed.** `T<100C`
  is no longer swallowed as HTML. Paired `<sup>`, `<sub>`, `<i>`, `<b>` and
  `<br>` still format text.
- **A DPI override alone keeps the page size** in the Python API, CLI and
  MCP export, as the inspector does: `dpi=600` gives a sharper image of the
  same figure instead of a larger page with smaller text.
- **The mouse wheel scrolls the inspector** instead of changing the combo or
  spin box under the pointer; click a control first to use the wheel on it.
- **Printing places the figure at its physical size**, centred, and shrinks
  it only when it does not fit the page.
- **Load errors are reported in one dialog per batch**, and the status bar
  says how many files failed. Errors after **Cancel loading** are not shown.
- **Export dialogs remember their folder** and suggest a file name made from
  the graph title. **Save As** no longer suggests the previous workspace's
  file name.
- **`bernardyn-plot` refuses one `--parameter` set for several inputs**: I₀
  and Rg belong to one sample.

### Fixed

- **Undo/Redo could bring back data that was undone** (Add A, Undo, Redo,
  Add B, Undo, Undo, Redo showed A and B).
- **Dimensionless Kratky took I₀ and Rg from any Simple Fits model.** Only a
  Guinier fit gives both, and Debye Polymer Chain gives Rg; Guinier Sheet
  and Rod no longer contribute. The graph note names the model. A NaN stored
  by a failed fit counts as missing, so you are asked.
- **Clicking through inspector fields** no longer creates empty undo steps
  or marks a saved workspace unsaved, and a new window no longer asks to be
  saved.
- **Loading** no longer fails on every later load after a graph closed
  during loading; cancelling the view-parameter prompt still renders the
  other loads; Close then Cancel no longer stops a running load.
- **Graph display and export:** descending-Q data no longer vanish when
  zoomed; clicking a legend sample no longer hides a curve on screen only;
  SVG export keeps the canvas background; one-point series get sensible
  axes and caps; images exported at another width carry the right DPI;
  JPEG quality is 95.
- **3-D graphs** draw data on linear axes (they were far outside the view),
  use the graph's background (it was always nearly black), draw surfaces
  (they failed), export at the document's pixel size, and say when a
  surface falls back to a waterfall.
- **Inspector:** a font that is not installed is no longer replaced by an
  unrelated size edit; axis limits and Q ranges keep full precision; the
  Multiplier, Offset and Opacity arrows act at once; **Remove** removes all
  selected series; Q-range fields refuse NaN with a message and accept a
  decimal comma; at high DPI the pixel size no longer drifts.
- **Annotations:** editing keeps line width 0.05, font size 4, the exact
  slope and fields from newer versions; the selection stays after Edit;
  range warnings consider boxes and the whole arrow.
- **Map HDF5 arrays** preselects arrays by name, refuses Q = intensity and
  unequal lengths, reports an unreadable file instead of stopping the batch,
  and **Not present** really means no uncertainty or dQ.
- **File browser:** files with equal sort keys are ordered by name on every
  platform; hidden and `._` files are not listed; a `²` in a name no longer
  breaks the listing; `*.h5` style filters work; the preview goes when its
  file leaves the list; selecting thousands of files is instant; a missing
  favourite can be removed; Windows mapped drives keep their letter.
- **Several windows** no longer erase each other's recent workspaces and
  File-browser settings. Opening a package another window has brings that
  window forward.
- **A package in a read-only folder** opens (Save asks for a new name)
  instead of failing as "already open".
- **Recent workspaces on an unmounted drive** are kept, and the menu no
  longer touches the drive when it opens.
- **Saving a graph package** no longer marks the workspace unsaved;
  `name.h5` becomes `name.bernardyn.h5`, not `name.h5.bernardyn.h5`.
- **Igor Text export** escapes backslashes and line breaks in labels and
  writes `NaN`/`INF` as Igor does.
- Importing graphs from a package is all-or-nothing; a corrupt snapshot is
  recomputed instead of stopping the open; a case-only template rename
  works; the B/W preset keeps symbol-only series symbol-only; colour scales
  span the visible series; headless rendering no longer leaves
  `QT_QPA_PLATFORM` set for child processes; `bernardyn-doctor` refuses
  PySide6 below 6.8 and says why the runtime is incomplete; each file is
  opened fewer times while loading.

## 1.2.1 — 2026-12-02

The graph in the window now looks like the exported image. Output change:
exported line widths are now true points (see Fixed), so images exported from
existing graphs have heavier lines than before. Saved packages are unchanged.

### Changed

- **The graph in the window looks like the exported image.** The 2-D graph is
  drawn as its output page, zoomed to fit the window, so text, line widths,
  symbols and the legend have the output's proportions at any window size, on
  every platform and display scaling. Before, on-screen text used the
  platform's own point size: at the same pixel size, screen text was about
  4× (macOS) or 3× (Windows) smaller than in a 300 dpi export. The
  **Display: W × H px** badge is now a **Zoom** badge (100 % = the output's
  physical size on this screen). **Canvas (px) → Set** and **Match output** are
  gone; they are no longer needed. While the window is being resized, line
  widths and symbol sizes catch up 0.1 s after resizing stops, which keeps
  resizing smooth with large data.
- **Output preview zoom matches the graph's Zoom badge.** The preview has
  **Fit**, **100 %** and **Actual pixels**, and its header gives the zoom
  shown. 100 % is the output's physical size, the same size as the graph at
  Zoom 100 %. Before, the preview opened fitted to its window and its
  "100 %" meant actual pixels, so neither matched the graph's size.
- **Output (px)** replaces **Canvas (px)** on the Graph tab. It is the
  exported image size. Typing pixels keeps the DPI and changes the size in
  inches, so pixel sizes required by a journal can be entered directly.

### Fixed

- **Line widths in exported images no longer depend on the DPI.** Curve, error
  bar, axis, grid, legend frame and annotation widths were applied in output
  pixels, so a 1.5 width curve was 0.36 pt at 300 dpi and 0.72 pt at 150 dpi,
  much thinner than on screen. They are now points, as documented: 1.5 pt at
  any DPI, the same as in the window. Arrow-annotation heads are 12 pt long at
  any DPI. Saved graphs are not converted. If a figure looks too heavy, reduce
  its line widths.
- **SVG export draws the axes correctly at any DPI.** Axis lines, ticks and
  tick labels were replayed at DPI/72 times their size (huge, misplaced tick
  labels at 300 dpi). Symbols in SVG files now have their size in points too.
  The SVG is written at its physical size in inches.

### Added

- **Bernardyn has its own icon in the Dock, taskbar and window title bars.** It replaces the generic Python icon (and the St. Bernard photo used for the launcher, which was a watermarked stock image and could not be distributed). The icon (overlaid curves on axes) is part of one family with pyIrena, Matilda, Anisa, Bernardyn and AIDA: the same tile shape and line weight, a colour per tool. Files: `bernardyn/gui/icon.py`, `bernardyn/gui/resources/app_icon.png`; the source SVG, `.icns` and `.ico` are in `icons/`.

## 1.2.0 — 2026-11-23

Minor release: the series multiplier and image-output changes below alter
results.

**Buttons look like buttons.** Push buttons are drawn raised (gradient face,
bevel, sunken when pressed), with the same look and colour meaning as pyIrena,
Matilda, AIDA and DataReporter: Add to graph is green (main action), Remove
selected and Cancel loading are red (stop), Reset graph is orange (revert),
Documentation stays red (help). Toolbar icon buttons stay flat.
`bernardyn/gui/raised_buttons.py` is a vendored copy of pyIrena's; do not edit
it here, refresh it with `pyirena/scripts/sync_raised_buttons.py`.

**View All shows all data.** The plot's right-click **View All** now fits
every visible curve on both axes, even when the graph has fixed axis limits.
Only the view changes: the status bar warns that the fixed limits are still
set, return when the data or axes change, and are used for exported images.
The inspector's **Autoscale** still switches the axes to automatic.

**Error bars no longer widen automatic axes.** On log axes, error bars that
reach almost to zero (common after background subtraction) stretched the fit
over tens of empty decades. This reverses "Automatic axis ranges include the
visible error bars" below.

**One Qt import point (developers).** Bernardyn and its tests import Qt
only from `bernardyn/gui/_qt.py` (house standard; PySide6 only, no PyQt6
fallback). The shim also pins PyQtGraph to PySide6, so a stray PyQt6 in the
environment can no longer put the plots on a different binding.
`tests/test_qt_shim.py` fails on any direct `PySide6` import.
`from bernardyn.gui import MainWindow` still works but is now lazy.

**Colour swatches stay readable.** The "Choose…" label on colour buttons
switches to white on dark colours; on a black swatch it was unreadable.

Fixes from the code review of 2026-11-09 (issue #1, findings B01–B17 and
decisions D1–D5). Open work from all reviews and
plans is now tracked in one list,
[`TODO.md`](https://github.com/jilavsky/bernardyn/blob/main/TODO.md); the old
review and plan documents were removed (they remain in git history).

### Changed

- **Documentation moved to Read the Docs**, at
  <https://jilavsky-docs.readthedocs.io/projects/bernardyn/en/latest/>. The
  red **Documentation** button now always opens the online documentation; it
  no longer opens the local `docs` folder of a source checkout.

- **Series multiplier scales the intensity before the view** (D1), as in
  Irena. In Guinier views it used to multiply ln(I), which changed the slope:
  a multiplier of 2 turned an Rg of 30 Å into an apparent 42 Å. It now shifts
  ln(I) only. Guinier, Guinier rod, Guinier sheet, Zimm and Debye–Bueche are
  now version 1.1. Snapshots saved with 1.0 are still exact when the
  multiplier is 1; otherwise they keep their arrays with a note until you
  choose **Recompute with current version**. Views linear in I are unchanged.
- **Exported images no longer depend on the window** (D2, B05, B06). PNG,
  JPEG, SVG, the clipboard image, printing and package previews are laid out
  by an offscreen widget at the physical output size. Font sizes are true
  points (a 12 pt label is 1/6 inch tall); line widths and symbol sizes are
  points too. Output is identical on macOS, Windows and Linux whatever the
  window size, screen DPI or display scaling. Text in exports is therefore
  usually larger than before. The 2-D renderer version is now 1.1.
  **Match output** (beside Canvas → Set) sizes the on-screen canvas so text
  takes the same share of the plot as in the output.
- **Graphs with older-version snapshots refuse data edits** (D4, B02). Adding,
  replacing, copying or moving data, and edits that recompute (multiplier,
  Q range, log axes, templates), say to use **Recompute with current version**
  first instead of silently recomputing archived arrays. Removing series and
  changing the view still work. The version note is now derived from the
  snapshots, so it also appears after **Import graph**, duplicate and Undo.
- **Packages from newer releases stay readable** (D3, B11): an unknown
  annotation kind is kept (not drawn) and written back on save; an unknown
  curve role loads as a plain X/Y curve and is kept. Both are reported as
  notices. Malformed values are reported as package validation errors.
- Print uses the full-resolution output image instead of the 1200 px preview.

### Fixed

- Saving after opening a package written by a newer Bernardyn could replace
  it with an empty schema-3 file (B01). Such a package now opens read-only,
  without an edit lock, and **Save** asks for a new file.
- Multiplier, offset, annotation positions and I₀/Rg fields rounded values
  below 1e-8 to zero (B03). They now keep full precision and accept exponent
  notation (`3.2e-10`).
- **Export to Igor (h5xp)** destroyed an existing file before failing when
  the workspace had no I(Q) data (B04). It now checks first and writes
  atomically.
- Headless images (API, CLI, MCP) were laid out on a stale scene: a blank
  strip at the right, the Y title over tick labels, missing labels (B05).
- Arrow heads pointed in a direction computed in data units, not on screen
  (B07); they now follow the shaft and update on zoom and resize.
- Plain HDF5 groups with `q`/`intensity`, files pyIrena does not recognise,
  and **Map HDF5 arrays** mappings failed to load (B08).
- Residuals added to an untouched default graph from the workspace kept
  log–log axes and lost every negative point (B09). Result curves now carry
  their recommended axes.
- A read-only graph (failed checksum) accepted added and transferred data
  (B10).
- **Import graph** now shows the package's warnings, reads the file once,
  recovers missing snapshots and remaps 3-D series positions (B12).
- Discovery, result surveys and previews could open a file while a load ran
  in the background, the concurrency that fails on SSHFS-Win (B13). Every
  source-file read now holds one process-wide lock; folders are listed with
  `os.scandir`, and the result cache holds 256 entries.
- Uncaught errors are written to `~/.bernardyn/logs/bernardyn.log` and shown
  in a dialog; every undoable edit reports failures (B14).
- Trimming a series' Q range no longer warns that points were "outside the
  valid plot domain" (B15).
- **Save graph package** onto the open workspace file is refused; it replaced
  the whole workspace with one graph (B16).
- A package that failed while recomputing a missing snapshot left the window
  half-opened (B17).
- Saving or deleting a template reports file errors instead of failing
  silently.

### Removed

- The unused `TransformParameterDialog`.

Fixes from the 1D code review of 2026-11-02
(findings F01–F16; the review document is in git history).

### Changed

- **Dimensionless Kratky** now plots (qRg)²·I(q)/I₀ against **qRg**
  (Kieffer et al., 2022), so curves with different Rg overlay; dX = Rg·dQ.
  The view's version is now 2.0. Packages saved with version 1.0 keep their
  archived arrays and show a note until you choose **Recompute with current
  version** (now undoable).
- A Q unit that is stored in a file but not recognised as an inverse length
  is refused with a message, instead of being relabelled Å⁻¹ unconverted.
  Any spelling of Å⁻¹, nm⁻¹, pm⁻¹, µm⁻¹, mm⁻¹, cm⁻¹ and m⁻¹ is converted.
- The plot's right-click menu keeps only **View All** and **Mouse Mode**. Log axes, grid, downsampling, axis panels
  and **Export…** there bypassed the inspector, Undo and saved document; use
  the inspector and File menu instead.
- Fixed axis limits may be one-sided: the empty side follows the data.

### Fixed

- **Refresh** (F5) in the File browser now re-reads the folder tree as well
  as the file list. Before, a new folder on a network drive (SSHFS-Win)
  never appeared in the tree, because such drives send no change
  notifications; only typing its path reached it.
- Undo after Save now marks the workspace as changed (and Redo back to the
  saved state as unchanged), so closing asks to save when it should.
- **Import graph** and **Workspace properties** are undoable steps of their
  own; undoing an earlier step no longer removes a later import.
- A missing dI or dQ value no longer removes the measurement; only that
  error bar is omitted, with a note.
- Residual and distribution curves on log axes are masked after multiplier
  and offset, like scattering curves.
- Copy/Move of residuals or distributions to a new graph keeps their axis
  labels and a linear Y axis for residuals, so negative values are kept.
- The File browser filter deselects files it hides; Add, Replace and
  dragging use only the visible selection, and the count shows how many are
  selected.
- Image export and package previews use the graph's own axis ranges while a
  File browser preview has widened them.
- Automatic axis ranges include the visible error bars (since reversed, see above).
- **Remove** in the inspector can remove a graph's last series.
- Non-positive fixed limits on a log axis (and NaN/infinite limits) are
  refused in the inspector with an explanation; the renderer reports such
  limits from older packages instead of ignoring them silently.
- Annotations at zero or negative coordinates on a log axis are reported and
  not drawn, instead of appearing at a different position.
- Checking saved results or changing the Q unit / error options refreshes the
  File browser preview.
- An empty graph shows its selected view in the inspector.

## 1.1.0 — 2026-11-01

### Added

- **File browser** panel: navigate folders (tree, typed path, Back/Up,
  Favorites and recent folders), pick files and data, and add them to the
  active graph without a dialog. It docks, tabs, and floats like the other
  panels (View → Open File Browser, Ctrl+Shift+B) and remembers its place.
- **Replace selected series** (Ctrl+R in the File browser): new I(Q) data for
  the series selected in the Data browser, keeping their style, offset,
  multiplier, Q range, and order; one Undo step. Newly added series are
  selected, so a wrong file is corrected with "next file, Replace".
- **Include subfolders** in the File browser and the data selector: lists the
  first level of subfolders (e.g. USAXS, SAXS, WAXS of one sample) in the
  background, as `subfolder/file`, with an optional **Group by folder** order.
  Filter, select all visible, and add every technique at once.
- Files picked without being shown first (e.g. with **Select all visible**)
  now use their only I(Q) curve, as the I(Q) list would show.
- On macOS, floating panels no longer hide when Bernardyn is not the active
  application.
- **Preview in graph** (File browser): the current file is shown as a grey
  dashed curve in the active graph, in its current view, until it is added
  or replaced. The preview is never saved, undone, put in the legend, or
  exported; automatic axes widen to show it. Loads are debounced and run one
  at a time with the other data loads.
- Preview also shows checked saved results: Data + fit in an I(Q) graph (fit
  solid, data dashed), and residuals or distributions in a graph that already
  shows that kind from the same analysis.
- Adding saved residuals or distributions while a graph that already shows
  that kind is active now adds them to it, instead of creating another
  comparison graph (File browser and data selector alike).
- `ApplicationController.preview_series()` resolves data as a graph would
  show them without adding them.
- Files dropped on a graph tab are added to that graph.
- `ApplicationController.replace_series_datasets()` for the same replacement
  from Python.
- The Python API, `bernardyn-plot`, and the MCP server can now color curves
  with any **Series presets** choice (`color`, `bw`, `rainbow`, `turbo`,
  `spectral`, `viridis`), hide the legend, fix the X/Y axis range, and set
  each scattering curve's legend text. In Python these are `Presentation`
  fields (`series_preset`, `show_legend`, `x_range`, `y_range`) and
  `ScatteringInput.label`.
- Result recipes for residuals and distributions accept several files and put
  one curve per file on one comparison graph, as the GUI import does
  (`PlotRequest.results`, repeated `--input`, or MCP `result_paths`).
- `inspect_data` (and MCP `bernardyn_inspect_data`) lists, for each saved
  result, its stored curve kinds and the recipes that can plot it.
- MCP `bernardyn_describe_package` reports each curve's color, line style,
  and symbol, the legend visibility, and fixed axis ranges.

### Changed

- **Graph ▸ Series presets** now offers four continuous color scales (Rainbow,
  Turbo, Spectral, Viridis) in place of the six-color recycling Rainbow preset.
  Each scale spans its full range from the first to the last series, so a
  100-curve time sequence changes color smoothly instead of repeating. The
  scale is computed when you choose it; choose it again after adding data.

### Fixed

- Loading a series of HDF5 files from a network drive (SSHFS-Win) no longer
  fails for every file after the first with "HDF5 group not found". The GUI
  now loads selected files one at a time instead of all at once.
- The legend swatches now change color immediately when a curve is restyled
  (series presets, color edits), instead of waiting for the legend to be
  toggled off and on.

## 1.0.0 — 2026-10-15

First stable release. The graph-package format (schema v3) is now stable.
Settings added by later 1.x releases are preserved: this version opens such
packages and keeps those settings when it saves. Requires pyIrena 1.2.0 or
later.

### Added

- The data selector (**Add data…**, **Open folder…**, or a drag-and-drop)
  lists a file's **I(Q) data** and its **saved pyIrena results** side by side.
  Check either or both and press **Add selected**; no further dialog follows.
  - A checked result kind, e.g. "Unified Fit · Residuals", is added from every
    selected file that stores it, and is remembered like I(Q) choices.
  - Each result kind other than Data + fit becomes one comparison graph
    holding every file's curve, with one colour per file.
  - All results from one selection arrive as one Undo step, and files without
    the checked results are named afterwards.
- **Add from workspace…** names each entry's kind (e.g. "Unified Fit
  residuals") and offers only data that fit the graph's view.
- Data-browser filters for Modeling measured data, residuals, and volume and
  number distributions.
- **Templates → Rename graph template…**. The template list shows each
  template's view, output size, and number of series styles.
- **Graph → Duplicate graph** copies the active graph into a new, independent
  tab without rereading data.
- **Edit → Remove unused data from workspace…** drops loaded datasets that no
  graph uses (undoable; source files are untouched).
- **Add from workspace…** can add several loaded datasets at once.
- `bernardyn-doctor` checks that the installed pyIrena meets Bernardyn's
  minimum version and that PySide6 is not an excluded release, and reports
  whether the optional MCP server is installed.
- The `bernardyn` launcher accepts `--version`, `-version`, `--v`, and `-V`.
  The desktop app shows its version in the status bar and in **About Bernardyn**.
- A graph warns when its curves have different units (for example arbitrary
  and absolute intensity) and so are not on a common scale. Mixing is still
  allowed.
- Modeling imports include the file's primary scattering curve as the measured
  data, when the file has one.
- Modeling residuals (pyIrena files that store them) and each population's
  number distribution can be imported, also as the `modeling_residuals` and
  `modeling_number_distribution` recipes.
- Modeling population volume distributions can be imported (one graph for all
  populations). The new `modeling_volume_distribution` recipe does the same
  from the Python API, CLI, and MCP.

### Changed

- Axis labels show compact units (`q [Å⁻¹]`, `Intensity·q² [cm⁻¹·Å⁻²]`,
  `Radius [Å]`). An empty graph takes its labels from the first curve added,
  unless you have typed your own labels.
- Saved pyIrena result curves take their units from the HDF5 file. A fitted
  model or component shares the units of the measured data it was fitted to.
- Size distribution curves are labelled with the stored units, e.g. volume
  distributions show `vol. fraction·Å⁻¹`.
- **Open data…** is now **Add data…**, beside **Open folder…**, with **Add
  from workspace…** below. The separate **Add pyIrena results…** command and
  its dialog are replaced by the results list in the data selector.
- PySide6 6.10.x is excluded, matching pyIrena's Qt plotting extra.
- Requires pyIrena 1.2.0 (stable) or later, instead of 1.2.0b2.
- Displayed-data CSV exports begin with `#` comment lines describing the graph,
  its axes and units, and each series' view (format
  `bernardyn-displayed-data-csv v1`). The columns are unchanged. Readers that
  do not skip comment lines need `comment="#"` (pandas) or equivalent.
- Igor ITX exports set each wave's data units.
- Number distributions (Size Distribution and Modeling) are shown in Irena
  units, cm⁻³·Å⁻¹; cumulative number is in cm⁻³ and is now labelled
  "Cumulative number density". Older pyIrena files, which stored these per Å³
  of sample, are converted (×10²⁴) on reading, the same way pyIrena does.
  Bernardyn uses pyIrena's reader for this when the installed pyIrena
  provides it.

### Fixed

- Changing the scientific view (Kratky, Porod, Guinier, …) no longer drops the
  units from both axis labels.
- WAXS Peak Fit data + fit graphs are labelled in arbitrary units rather than
  `cm⁻¹`.
- Simple Fits data and model curves are no longer shown in different units on
  one axis. pyIrena stores the model as `arb`, but it was fitted to the
  absolute data.
- Graph packages and templates written by a newer Bernardyn open instead of
  failing, and settings this version does not know are kept when the package
  is saved again. A damaged graph document is reported as an invalid package.
- A graph edit that fails, such as applying a Kratky template to a residual
  graph, now shows its error. It no longer leaves an empty Undo entry, and a
  multi-step change (for example a pyIrena result import) is rolled back
  completely.
- **Reset graph to defaults** keeps the graph's scientific view and labels its
  axes for that view, rather than showing Kratky data under I(Q) labels.
- The Python API and CLI reject an unsupported image file type before writing
  any output, so a failed request no longer leaves a package without its image.
- Importing residuals or distributions from several files no longer opens a
  separate graph for each file.
- The `dimensionless_kratky` recipe now takes I₀ and Rg from each dataset's own
  metadata when no explicit values are given, as documented.
- Error bars that reach zero or below on a logarithmic axis no longer emit
  numerical warnings; they were already hidden.
- Reading saved results is faster: each file is read once per import rather
  than once per curve kind.
- Estimated uncertainties are now recorded. Text files without an
  uncertainty column (errors set to a percentage of I) are marked "estimated"
  in saved packages. The dataset tooltip shows this, the graph warns while
  such error bars are shown, and ITX and H5XP exports note it.
- I₀ and Rg for the dimensionless Kratky view are taken only from top-level
  dataset metadata (as written for pyIrena Simple Fits Guinier results), never
  from nested values such as a second Unified Fit level. The graph notes when
  values came from the data.
- A package lock held by Bernardyn on another computer no longer expires after
  30 seconds. Opening or saving over a locked package names the lock's owner
  and offers **Break lock** for a lock left by a crash.
- A new or duplicated graph, or one created by an import, now becomes the
  current tab. Previously the first tab stayed selected.
- Modeling population distributions are no longer grouped with the population
  I(Q) curves in the Data-browser filter.
- Closing a graph tab activates its neighbour, and new graphs never repeat an
  existing "Scattering plot N" title.
- Saving a template whose file name already exists asks before replacing it.
- CSV and ITX exports are written atomically, so a failed export cannot leave
  a truncated file.

## 0.0.1b7 — 2026-10-02

### Added

- Saved pyIrena 1.2.0b2+ results for Modeling, Simple Fits, WAXS Peak Fit,
  and Carbon fitting can be imported in the GUI and plotted through the Python
  API, CLI, and MCP recipes. Modeling population curves, WAXS peaks and
  background, and Carbon fit components are included.
- Size Distribution imports now include stored number and surface distributions.

### Changed

- Saved-result discovery follows pyIrena's HDF5 schema; the minimum supported
  pyIrena version is 1.2.0b2.

## 0.0.1b6 — 2026-09-20

### Added

- Draggable, labelled one-decade power-law slope guides for log-log SAXS
  graphs, including editable arbitrary exponents and persistent annotations.
- **File → Recent workspaces** keeps the last ten full workspace packages and
  opens them in a new window or activates an existing one. **New window** and
  **Open workspace in new window…** support parallel experiments, including
  when a macOS app launcher permits only one Bernardyn process.
- The left **Data browser** and the Graph Inspector's **Datasets** tab now
  filter listed curves by ordinary SAS data and saved Unified Fit or Size
  Distribution result roles. The inspector list has a draggable height divider.
- The **View** menu now includes **Open Data Browser**, **Open Graph
  Inspector**, and **Reset panel layout** recovery commands.

### Changed

- Fixed Graph Inspector title font-size rendering; title font size and family
  now apply to the on-screen plot. **Canvas (px) → Set** sizes the displayed
  2-D canvas to the requested pixels, and error-bar controls now read
  **Show errors: Y / X**.
- Editable packages now hold a cross-process lock for the lifetime of their
  window. A second editor for the same package is refused to prevent silent
  last-save-wins data loss; **Save As** creates an independent workspace.
- Data-browser actions use two columns to keep a floating browser compact.
- The Data browser and Graph Inspector always reopen as visible, docked panels
  after a workspace layout is restored; they may still be floated during use.

## 0.0.1b5 — 2026-09-16

### Added

- **bernardyn-mcp** exposes five grouped local-MCP tools for data discovery,
  recipe-based package/preview creation, package inspection, and 2-D export.
  It confines agent output to an authorised root or a temporary cache and does
  not expose source mutation, fitting, raw HDF5 writing, or code execution.
- A typed public Python recipe facade and **bernardyn-plot** CLI now create
  validated raw I(Q), Porod, Kratky, data+fit, residual, and volume-
  distribution graph packages. Optional PNG/JPEG/SVG output is rendered
  offscreen through the same 2-D renderer used by the desktop application.
- **Add pyIrena results…** now also imports public-reader residuals and Size
  Distribution volume distributions as typed generic curves on separate graph
  tabs. Generic curves preserve their axis semantics, units, provenance, and
  optional uncertainty without being treated as scattering I(Q) data.
- Native graph packages now use schema v2 for typed generic curves while
  retaining full read compatibility with v1 scattering packages.
- **Add pyIrena results…** imports a selected saved Unified Fit or Size
  Distribution as a paired measured-data/model I(Q) overlay. Result roles,
  fit metadata, and source provenance are embedded in the graph package.
- Right-click selected datasets in the active-graph list to **Copy selected
  to…** or **Move selected to…** an existing graph or a newly created 2-D
  graph. Transfers are undoable and retain the workspace's shared data catalog.
- **New 2D graph** now has the Ctrl/Cmd+Shift+N shortcut.

### Fixed

- Graphs now retain their selected scientific view when data are added later;
  parameterized views obtain values independently for each imported dataset.
- Failed graph transformations and imports validate resolved data before
  changing the in-memory document, snapshots, warnings, or undo history.
- Asynchronous file imports are bound to their original workspace and graph,
  preserve selection order, and arrive as one undoable batch. Stale completions
  are discarded rather than redirected into a new workspace.
- Legend renames immediately update rendered and displayed-data export labels
  without recalculating archived numerical snapshots.
- Dataset removal, reordering, graph creation, and graph closing now participate
  in undo/redo with their associated plot snapshots.
- Graph templates retain boxed axes and background scope while preserving each
  target dataset's own transform parameters.
- Image export verifies the write before reporting success and preserves an
  existing artifact if the replacement fails.
- CSV and ITX displayed-data exports now omit hidden series by default.

## 0.0.1b4 — 2026-09-09

### Added

- An **Autoscale** button beside the automatic range controls. It enables both
  axes and immediately fits the displayed data.
- Independent legend-symbol sizing, alongside the other legend controls in
  the **Datasets** tab.
- Separate **Show X** (Q resolution) and **Show Y** (intensity uncertainty)
  error bars, with optional end caps and adjustable cap length. The default
  cap length is 0.5% of the relevant axis span.

### Fixed

- Switching to a 3D renderer no longer lets a missing or incompatible GLX
  configuration abort Bernardyn. A disposable preflight check now detects the
  problem and uses a 2D waterfall fallback with an explanatory warning.
- Windows package saves now open their temporary HDF5 file with a writable
  descriptor for the final disk-sync operation, as required by Windows.
- Bernardyn installations now include `six`, which PyIrena 1.1.0 currently
  requires for its public HDF5/shared scattering-data API. `bernardyn-doctor`
  shows the underlying import error and the repair command for older
  environments.
- Legends now inherit the selected graph font family and axis color, and their
  text scales with the rest of the graph in output preview, clipboard, and
  image export.
- Presentation-only graph controls no longer reset an interactive zoom or
  refit the axes.

### Changed

- Bernardyn now requires the stable PyIrena 1.1.0 shared API rather than its
  pre-release identifier.
- Legend controls are grouped with the datasets they describe rather than with
  the general graph settings.
- Dataset line, symbol, and error-width spin boxes now update while their arrow
  buttons are used, at the existing rate-limited maximum of five redraws per
  second.

## 0.0.1b3 — 2026-09-08

### Added

- **Copy graph image** support (Edit menu / Cmd/Ctrl+C) and **Print graph…**
  in the File menu.
- A graph reset control that restores default graph settings while preserving
  loaded curves and their styles.
- Background application choices: the whole canvas or only the plot area.
- Rectangle/box annotations with fill and outline, rendered behind plotted
  data.
- An on-demand **Preview output…** window showing the exact export pixel image,
  with independent copy and print controls.

### Changed

- Arrow-button edits to **Axes: Width** and **Legend columns** redraw live at
  a rate-limited maximum of five updates per second; Enter applies immediately.
- Output width, height, and DPI now determine the pixel dimensions of PNG/JPEG
  exports and clipboard images.
- The interactive 2-D canvas now previews the selected output aspect ratio
  using canvas-coloured padding rather than changing its absolute screen size.
- Typography size controls now redraw from their arrow buttons after a
  rate-limited 200 ms delay, and their fields are wider for readability.
- The Graph inspector combines background colour and scope on one row and
  places **Preview output…** beside **Reset graph to defaults…**.
- The interactive graph displays its current on-screen canvas pixel size.

### Fixed

- The cross-platform GitHub Actions test workflow no longer uses the
  unavailable `runner` context in job-level environment configuration.
- Boxed axes retain a right-side standoff so the right border is not obscured
  by an adjacent panel; the standoff now uses the graph canvas colour. Dense
  log tick labels are pruned more aggressively.
- Boxed right axes reserve a small internal graphics-view margin so their line
  is not clipped in the interactive window.

## 0.0.1b2 — 2026-09-06

### Added

- Drag-and-drop import of local files and folders onto **Datasets in active
  graph**, including an empty list. The normal data-selector dialog is used.
- Graph controls for a boxed plot (**Show top and right axes**) and for log
  axes (**Show minor tick labels**).
- Extended selection in **Datasets in graph**. Right-click a selection to
  **Check selected** or **Uncheck selected** curves in one operation.
- An **Update graph** button in the Graph annotation dialog. It applies the
  current annotation values without closing the dialog.
- A red **Documentation** button above the Graph Inspector. It opens the
  local `docs` folder in a source checkout and the GitHub documentation from
  a PyPI installation.
- A user guide covering importing, graph controls, annotations, saving, and
  exporting.
- Automatic reopening of the last successfully opened or saved workspace
  package at application startup. Single-graph package exports do not replace
  the remembered workspace.

### Changed

- HDF5/NXcanSAS curve labels use the sample component immediately before a
  `sasdata` group (for example, `PP15_25C_1min`); otherwise they use the
  filename rather than a long HDF5 path.
- The **Legend columns** control has a wider field.

### Fixed

- Legend controls now recreate the PyQtGraph legend correctly after rerendering.
- Log-axis labels no longer retain stale PyQtGraph SI scaling after a rerender;
  the ticks now always show the plotted data values.
- Dock widgets have stable IDs, so saved window layouts can restore without
  Qt's missing-`objectName` warnings.
