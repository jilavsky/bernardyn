# Bernardyn — open work

The single list of what is not done yet. It replaces the earlier review and
plan documents (1D review of 2026-11-02, review of 2026-11-09, the roadmap to
1.0, the File browser dock plan, the 1.0 release checklist and the original
specification); they are in git history before the commit that added this
file. The code review of 2026-12-24 was fixed in 1.3.0 and its file removed;
read it with `git show f2d26e1:planning/code-review-2026-12-24.md`. Finished
work is recorded in [`../CHANGELOG.md`](CHANGELOG.md), not here. Remove an
item when it ships.

## 1. Hand checks still open

Released in 1.2.0/1.2.1 (issue #1) and 1.3.0 (code review of 2026-12-24;
the IDs in parentheses are its findings), and on branch
`chore/todo-defects-housekeeping` (B13, SVG, 3-D, templates); automated
tests cover the rest.
Check by hand:

- [ ] **Exported images on Windows** (including fractional display scaling)
      and macOS: PNG, SVG, clipboard and print look right; text size is
      physical (12 pt = 1/6 inch), identical for any window size. Printing
      now places the figure at its physical size, centred.
- [ ] **Older-version snapshots**: open a package saved before 1.2 with a
      Dimensionless Kratky graph (or Guinier with multiplier ≠ 1). The note
      shows; Add/Replace/multiplier edits are refused with a clear message;
      Remove and Undo work; **Recompute with current version** clears it.
- [ ] **Guinier multiplier**: slope (Rg) unchanged by the multiplier.
- [ ] **Small numbers**: multiplier `2.5e-9`, annotation at `3.2e-10`.
- [ ] **SSHFS-Win drive at the beamline**: File browser, preview and loading
      many files with the single source-file lock; the GUI never hangs for
      long and no spurious "group not found" errors appear. Files are now
      read in the background (B13): selecting a file shows **Reading …**,
      Add of 100+ files keeps the window responsive, **Cancel loading** stops
      the reads, and **Retry** in the load-error summary works after the
      drive reconnects. Also: the path
      box, Recent and Favorites keep the drive letter (`X:\data`), not a
      `\\sshfs\…` path (review L12); **File → Recent workspaces** opens
      instantly with the drive unmounted, and a missing entry is offered
      for removal (M15).
- [ ] **Read-only share**: a package in a folder without write access opens
      for viewing, and Save asks for a new file (M14).
- [ ] **3-D graphs on Windows and a Linux X session**: data on linear axes
      fill the box, the background follows the graph, surfaces draw, and
      **Export image** has the document's pixel size (M19). Two 3-D graphs
      open at once both draw their lines (shared OpenGL contexts).
- [ ] **SVG line widths** in Inkscape, Illustrator and a web browser: lines
      have the same width as in the PNG at any zoom.
- [ ] **Templates moved to `~/.bernardyn/templates`** on Windows: templates
      saved by 1.3 appear after the first start of the new version.
- [ ] **Generic HDF5**: a plain group with `q`/`intensity` loads; an unknown
      layout opens **Map HDF5 arrays** with arrays preselected by name.
- [ ] Uncaught errors appear in a dialog and in `~/.bernardyn/logs/bernardyn.log`
      (Windows has no console).

## 2. Defects and partial fixes still open

- **Remaining GUI-thread reads**: **Map HDF5 arrays** (`HDFMappingDialog`)
  reads its file when it opens (one file, unknown layouts only), and
  `DataSelectorWidget` still reads synchronously when a caller asks for a
  file it has not read yet (`_locations_for`, `_results_for`); the GUI paths
  read in the background first (`read_files`).
- **Empty legend frame**: a graph without curves shows an empty legend box
  (top right) on screen and in exports.

## 3. Housekeeping (separate, behaviour-neutral passes)

- `main_window.py` is still ~2,300 lines after the split (Q04): every tab
  is rebuilt on each workspace command; graph tabs and the export/template
  actions could move out next.

## 4. Small features (ranked by value)

- **N01** PDF (vector) and TIFF export, also in API/CLI/MCP (`QPdfWriter`,
  page = `width_in × height_in`). Journals ask for PDF/EPS/TIFF.
- **N02** **Use current zoom as limits** button and an obvious reset; a mouse
  zoom is lost on save/reopen and absent from headless output.
- **N03** Open a package from the command line, by double-click
  (`QFileOpenEvent` on macOS), and by dropping it on the window.
- **N04** Cursor read-out in the status bar (X/Y in data units); later the
  nearest point's series, source row and uncertainties.
- **N05** Publication tick labels: uniform `10ⁿ` on log axes, a common
  exponent on linear axes.
- **N06** Apply style, multiplier, offset, range to all selected series, with
  mixed-value indicators, one Undo step.
- **N07** Per-series view parameters (I₀, Rg) in the inspector, with value,
  unit and origin.
- **N08** Free legend position: store the dragged offset in `LegendSpec`.
- **N09** Open symbols and more shapes (×, star, triangle variants).
- **N10** `q_unit` and `error_fraction` per input in API/CLI/MCP;
  `bernardyn-plot --version`; a displayed-data CSV output.
- **N11** Auto-refresh of the File browser list while data are collected.
- **N12** Apply only a template's style (not title, labels, annotations,
  notes), or choose what is applied.
- **N13** Merge live spin-box edits into one Undo step (`mergeWith`).
- **N14** Result summary in the inspector: χ², timestamp, program and key
  scalars from `bernardyn_result` metadata.
- Show batch intent beside Add: file count, eligible data/results, target
  graph; for Replace, the pairing order.
- Shared graph-compatibility rules for Add/Replace/Copy/Move/workspace
  import, based on X/Y semantics, units and result role (preview already has
  some); warn or route incompatible inputs.
- Recolour by sample/result group so presets keep a file's data, fit and
  components in one colour.
- Reduce duplicate controls between Data browser and Inspector; a compact
  "1D essentials" inspector; test laptop-size windows and keyboard use.
- Optional, after feedback: linked data/fit + residual panels.

## 5. Larger planned features

- **pyIrena hand-off**: "Send to Bernardyn" in pyIrena calls the public
  `PlotRequest` facade through an optional lazy import; pyIrena never writes
  Bernardyn HDF5 groups.
- **M3 Aida/MCP production checks**: real Aida smoke test (start, negotiate,
  create a graph, usable preview); idempotency policy for retried requests;
  timeouts/cancellation that clean up partial output and the offscreen Qt
  worker; concurrency policy; clean-install docs for Windows/macOS/Linux.
  Validate against the agents that use pyIrena's MCP surface; do not grow a
  per-recipe tool catalog. Remote HTTP and live GUI control stay deferred.
- **Distribution bars** (blocked upstream): needs authoritative bin edges;
  pyIrena stores only `r_grid` centres. Values never change, unequal widths
  allowed, cumulative data stay curves, no zero baseline on log Y.
  Radius→diameter as an explicit conversion (density values and units change
  with the axis).
- **R4 tables and parameter trends**: table selection → generic curves; named
  columns with units/uncertainty, row IDs, source identity; missing ≠ zero;
  joins by key; no X invented from row order. First case: Rg ± σ against
  temperature across files.
- More results: SAXS Morph and Data Merge (in pyIrena's `TOOL_REGISTRY`, not
  in `_ANALYSES`).
- **Raw 2-D detector images** (from the original specification): image view
  with linear/log colour scales and a selectable colour map; first 2-D
  dataset under `/entry/data/` as fallback. Needs its own schema design;
  `DatasetKind.IMAGE_2D` is reserved only.
- Check the per-graph colour-map choice for the 3-D surface view.
- A pure `vN → vN+1` package migration helper, when the first migration that
  changes semantics is needed.

## 6. Upstream (pyIrena)

- Simple Fits writer and schema label `I_model` as `arb`; Bernardyn already
  inherits the measured unit.
- `read_number_dist` is private (`pyirena.io._nxcansas_common`); make it
  public.
- Al_Mg_Si fixture: stored `cumul_num_dist` ends at 5.28×10¹³ cm⁻³ but
  ∫N(r)dr = 7.68×10¹³ cm⁻³; check pyIrena's cumulative number integration.
- Distribution bin edges (see §5).

## 7. Acceptance checks for calling 1D complete

Run on macOS and Windows, with a network-drive session:

- Every built-in view against independently derived synthetic curves
  (constant Porod, known Guinier slope, dimensionless overlay for different
  Rg): values, labels, units, masks, uncertainties.
- Q/dQ in Å⁻¹, nm⁻¹ and m⁻¹ resolve identically; unknown units explained;
  missing dI/dQ keep the measurement.
- Residuals with positive, zero and negative values through import, copy,
  move, export, save/reopen and recompute.
- Select/filter/sort/subfolders/drag/Add/Replace use the shown inputs in a
  predictable order; a failed or cancelled batch gives one coherent report.
- Save/edit/undo/redo/close across every content-changing command; dirty
  status matches the saved content.
- Preview never changes stored arrays, Undo, legend, exports or packages.
- Publication output (PNG/JPEG/SVG/clipboard/print/package preview):
  error bars, annotations, legend, physical size and typography.
- Reopen a styled multi-graph workspace without the source files; edit and
  export; older transform versions behave as documented.
- A real session with recent USAXS/SAXS/WAXS data, fits and distributions on
  a laptop-size window, keyboard selection, repeated Add/Replace correction.

## 8. Checked and found correct (2026-12-24 review)

Read in full and found correct, so the next review need not repeat them:

- **View formulas and uncertainties** (`core/transforms.py`): Guinier, Guinier
  rod and sheet, Kratky, dimensionless Kratky, Porod variants, Zimm and
  Debye–Bueche, with their dX and dY propagation. The multiplier is applied to
  I before the formula, as in Irena.
- **Q-unit handling:** no double conversion between pyIrena's readers and
  `ScatteringRecord.to_dataset`; unknown units are refused, not assumed.
- **Unit parser** (`core/units.py`): 24 spellings tried; unrecognised strings
  are left unchanged and compared literally.
- **Package save** (`io/container.py`): temporary file, re-validation, atomic
  replace, checksums, external-link refusal, and preservation of fields from
  newer versions.
- **Result readers** (`io/results.py`): cache keyed by file size and time,
  number-distribution unit rule, per-population curves.
- **Stale-snapshot protection** in the controller, including Copy/Move and
  Replace.
- **Loading:** results arriving after New/Open are discarded correctly;
  Replace refuses a batch with a failed file instead of mis-pairing.
- **Renderer:** no state leaks from the export widget to the screen widget;
  no timer fires after close; division by zero is guarded in the zoom math;
  JPEG with a transparent background comes out white.
- **Templates:** atomic write; older templates load with defaults.
