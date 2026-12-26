# Bernardyn code review, 2026-12-24

End-of-year review of Bernardyn 1.2.1 (`main` at `df8e0eb`) before new
development starts. Review only: no code was changed and the test suite was
not run (CI is green).

## Scope and method

All of `bernardyn/` was read (about 13,500 lines), except the vendored
`gui/raised_buttons.py`. The packaging files, CI workflows and the parts of
pyIrena that Bernardyn calls were read where needed.

Items already listed in `TODO.md` are not repeated here. Three findings extend
a `TODO.md` item and say so.

Each finding carries one of these labels:

- **Reproduced**: a throwaway script (offscreen Qt, `bernardyn` conda env,
  macOS) showed the wrong behaviour. The scripts are in `/tmp/bern_review/`
  and are not part of the repository.
- **Read**: the code is unambiguous, but the behaviour was not run.
- **Plausible**: likely from the code, but it depends on something that could
  not be checked here (Windows, SSHFS-Win, a real OpenGL display, Igor).

Severity: **High** = wrong science shown, data loss, or a failure in normal
use. **Medium** = wrong or confusing behaviour in common situations. **Low** =
edge cases and polish.

## Summary

Four findings deserve a fix before anything else:

| ID | Finding | Label |
|---|---|---|
| H1 | Undo/Redo can bring back data that was undone | Reproduced |
| H2 | A log axis narrower than one decade has no tick labels | Reproduced |
| H3 | Dimensionless Kratky takes I₀ and Rg from any pyIrena Simple Fits model | Read |
| H4 | Clicking through inspector fields creates empty undo steps and marks the workspace unsaved | Reproduced |

The rest are 22 medium and 23 low findings, followed by cheap improvements.
Most fixes are one to twenty lines. Two findings (M3, M22) and one behaviour
(M21) need a decision from you, not just a fix; they are marked **Decision**.

Things that were checked and found correct are listed at the end, so the next
review need not repeat them.

## High

### H1. Undo/Redo can bring back data that was undone — Reproduced

- **Where:** `bernardyn/gui/main_window.py:1272-1288`
  (`_restore_controller_state`), used by `DatasetImportCommand` and
  `WorkspaceEditCommand`.
- **What happens:** Add file A, Undo, Redo, Add file B, Undo, Undo, Redo. The
  graph should show A only. It shows A and B, and both are in the catalog.
  The same sequence with **New graph** gives three graphs where two are
  expected.
- **Cause:** `_controller_state()` copies the workspace containers when it
  captures a state, but the restore installs the stored objects themselves as
  the live state. After a Redo the live workspace *is* the command's stored
  "after" state, and the next command changes it in place.
- **Fix:** copy on restore exactly as on capture (new `Workspace` with
  `dict(datasets)` and `list(graphs)`, and per-graph copies of the other
  containers). The graph and dataset objects stay the same, so
  `_content_signature` keeps working. The seven-step sequence above is the
  regression test.

### H2. A log axis narrower than one decade has no tick labels — Reproduced

- **Where:** `bernardyn/renderers/plot2d.py:129-146`
  (`PublicationAxisItem.logTickValues`).
- **What happens:** the labelled tick level holds only whole decades. If no
  power of ten is in view, that level is empty and the axis has unlabelled
  minor ticks only. Examples: log X fixed to 0.02–0.08; WAXS data at
  q = 1.5–3 Å⁻¹ on an automatic log X axis; a mouse zoom into part of a
  decade. A log Y axis from 99 to 101 has the single label 10². Exports keep
  the view, so the figure is written without axis numbers and without a
  warning.
- **Fix:** when fewer than two decades are in view, promote the 2–9 ticks (or
  a 1-2-5 subset) to the labelled level, or fall back to PyQtGraph's own
  `logTickValues`.

### H3. Dimensionless Kratky takes I₀ and Rg from any Simple Fits model — Read

- **Where:** `bernardyn/io/sources.py:104-133` (`_pyirena_fit_metadata`),
  consumed by `core/controller.py:53-67` (`metadata_parameter`) and
  `core/controller.py:260-272`.
- **What happens:** when a file holds a pyIrena Simple Fits result, its `I0`
  and `Rg` are copied into the dataset metadata without looking at the model.
  The Dimensionless Kratky view then uses them and reports "I0 = …, Rg = …
  taken from its pyIrena Simple Fits result". In pyIrena's `MODEL_REGISTRY`:
  - **Guinier Sheet** has both `I0` and `Rg`, but `I0` is the prefactor of
    I·Q² and `Rg` is the sheet parameter. Both are used silently, and the plot
    is wrong.
  - **Guinier Rod** has `I0` (prefactor of I·Q) and `Rc`. The wrong `I0` is
    offered; only Rg is asked for.
  - **Debye Polymer Chain** has a valid `Rg` and no `I0`. This case is fine.
- **Also:** the result belongs to the file, not to one dataset. Every
  non-slit-smeared curve in the file receives the same values, whichever
  curve was fitted.
- **Fix:** accept `I0` and `Rg` only when `result["model"] == "Guinier"`, and
  `Rg` alone for Debye Polymer Chain. Add the model name to the note the
  graph shows.

### H4. Clicking through inspector fields creates empty undo steps — Reproduced

- **Where:** `bernardyn/gui/main_window.py:1322-1337` (`_queue_graph_change`),
  called by every `editingFinished` handler in `gui/inspector.py`.
- **What happens:** click into Title, an axis limit, Width, DPI, Multiplier,
  Offset, Q minimum and so on, then leave without typing. Each of 17 tested
  controls pushed an undo step with an identical graph and marked the
  workspace unsaved. Ctrl+Z then appears to do nothing, and a workspace that
  was just saved asks "save changes?" on close. Multiplier, Offset and Q-range
  fields also recompute every series on each focus-out.
- **Fix:** `if graph == before: return` at the top of `_queue_graph_change`.
  The graph dataclasses hold no arrays, so `==` is safe. M10 and L5 describe
  round trips that really change the graph; this guard does not cover them.

## Medium

### Undo, saving and windows

**M1. A pending render for a graph that no longer exists raises `KeyError` on
every later load — Reproduced.**
`gui/main_window.py:2146-2149`. Two load batches overlap; the first records
its graph in `_pending_graph_renders`; the graph is then closed, undone, or
replaced by opening another package. `_render_graph` raises, the set is never
cleared, and each later load raises again until **New workspace**. The known
`TODO.md` item "cancelling the parameter prompt skips pending renders" leaves
the same ids behind. Fix: swap the set out before the loop, skip ids that are
no longer in the workspace, and clear the set in `open_workspace`.

**M2. An untouched window is "unsaved" — Reproduced.**
`core/controller.py:137,150` with `core/models.py:698-706`.
`ApplicationController.__init__` and `new_workspace()` call `new_graph()`, and
`Workspace.add_graph` sets `dirty = True`. A new window asks to save on close.
After **File → New workspace**, `_mark_saved` stores no signature, so nothing
ever compares clean again. Fix: set `workspace.dirty = False` at the end of
both methods. The tests currently work around this by clearing the flag by
hand.

**M13. Several windows overwrite each other's `state.json` — Reproduced.**
`gui/main_window.py:465`, `state.py:20-47`. Each window reads the state once
and writes the whole dictionary back. A second window's recent workspaces,
last workspace and File-browser settings are lost when the first window next
saves. Fix: one `UserState` per process (created in the window manager), or
re-read and merge only the changed keys in `save()`.

**M14. A package in a folder where no lock file can be created cannot be
opened — Reproduced (lock error code).**
`gui/main_window.py:846-860, 889-901, 926-932`. On a read-only share
`QLockFile.error()` is `PermissionError`, but any lock failure is reported as
"already open in another Bernardyn window". **Break lock** does nothing and
the open fails without a message. Fix: check `lock.error()`; on a permission
error open the package without a lock and without `package_path`, so that
Save asks for a new file.

**M15. Recent workspaces on an unmounted drive are forgotten for good — Read.**
`gui/main_window.py:1012-1024, 1051-1056`. Opening **File → Recent
workspaces** while the beamline drive is not mounted removes those entries
from `state.json`, and starting Bernardyn before mounting clears the last
workspace. The `is_file()` calls also run on the GUI thread when the menu
opens. Fix: show missing entries disabled instead of pruning them, and remove
one only when the user picks it and it fails.

### What the graph shows

**M3. On a log axis, an error bar that reaches zero or below is not drawn at
all — Reproduced. Decision.**
`renderers/plot2d.py:919-925` (Y) and `945-948` (X). A point with y = 0.5 and
dy = 0.6 is drawn with no bar, so the noisiest points (background-subtracted
high-Q data with dI ≥ I) look like the most certain ones. This is deliberate
in the code. Igor draws such a bar down to the bottom of the axis. Since
automatic ranges no longer include error bars (1.2.0), drawing the bar would
not stretch the axis. The change would alter existing figures, so it is your
call.

**M4. Data whose X values are not ascending can vanish when zoomed or
range-limited — Reproduced.**
`renderers/plot2d.py:816` (`setClipToView(True)`, also line 655). PyQtGraph's
clip-to-view assumes ascending X. With x descending from 10 to 0.1 and a
linear X range fixed to 2–4, one point was drawn where 404 are in range.
Nothing in `bernardyn/io`, `core` or `api.py` sorts the data. Fix: enable
clip-to-view and automatic downsampling only when
`np.all(np.diff(x) >= 0)`.

**M5. Clicking a legend sample hides the curve on screen only — Reproduced.**
`renderers/plot2d.py:162, 574`. PyQtGraph's `ItemSample.mouseClickEvent`
toggles the item's visibility without touching the document. The curve
disappears from the window, but exports, clipboard, print and the package
preview still draw it, and its error bars stay. Fix: ignore the click in
`LegendSymbolSample`, or route it to an undoable change of
`SeriesView.visible`.

**M6. SVG export drops the canvas background — Reproduced.**
`renderers/plot2d.py:1519-1527`. `QGraphicsScene.render` does not paint the
view's background brush. A graph with a dark canvas and light text is
unreadable as SVG; a white canvas becomes transparent. Fix: fill the target
rectangle with the background brush before `scene().render`.

**M7. Legend labels, the title and axis labels are parsed as HTML —
Reproduced.**
`renderers/plot2d.py:499-527, 764, 797`. A series label `T<100C & x>3` shows
as `T3`; a title `a<b>c` shows as `ac`. Labels default to file names. Fix:
`html.escape()` series labels. For the title and axis labels decide whether
rich text is a feature; if it is, document it and escape strings without a
recognised tag.

**M8. Linear tick labels mix fixed and exponent notation on one axis —
Reproduced.**
`renderers/plot2d.py:109-127`. The format is chosen per tick: a linear Y axis
0–2500 is labelled `0`, `1000`, `2.000e+03`. `TODO.md` N05 (common exponent)
is the full feature; this is the smaller defect. Fix: choose the format once
per axis from the largest tick, and drop the padded zeros.

**M19. The 3-D renderer does not scale data to the scene, and 3-D export size
is not the document's — Read (no OpenGL display was opened).**
`renderers/opengl.py:197-248, 290-325`, `gui/graph_page.py:379-389`. Vertices
are raw plot coordinates around a camera at distance 40. Log-log data happen
to fit; on linear axes a typical curve is about 10⁴ units tall and 0.3 wide.
`capture_preview` returns the widget-size image (twice the size on a Retina
display), ignores `height_px`, and the output preview stretches it to
`width_px × height_px` without keeping the aspect ratio. Fix: normalise X and
Z to a fixed box, render at the document size, and reuse the 2-D atomic write.

### Inspector and dialogs

**M9. The font family is silently replaced when the stored font is not
installed — Reproduced.**
`gui/inspector.py:622, 881-896`. Open a package made on Windows with
"Segoe UI" on a Mac and change any font size: the combo's fallback family is
written into the graph. Fix: keep the stored family unless the font combo
itself was edited.

**M10. Axis limits and the Q range are rounded to six significant digits by
unrelated edits — Reproduced.**
`gui/inspector.py:597-608, 994-995`. The fields are filled with `:g` and read
back by other handlers. Limits 0.00123456789 / 0.987654321 become
0.00123457 / 0.987654 after toggling a grid. A Q minimum pasted from a data
point can round up and drop that point, because the mask is `q >= low`. Fix:
use `format_scientific()` from `gui/widgets.py` in all six places.

**M11. The mouse wheel changes combo boxes and spin boxes while scrolling the
inspector — Reproduced.**
`gui/inspector.py` (all combo and spin boxes inside the scroll area). A wheel
event over the unfocused **Apply to** combo changed it, with one undo step.
Over **Plot view** it would switch the transform; over **Renderer** it would
switch 2-D/3-D. Fix: one event filter that ignores wheel events on unfocused
widgets, plus `StrongFocus` on those widgets.

**M12. Map HDF5 arrays: unguarded file open and Q = Intensity by default —
Reproduced (a, b); Read (c, d).**
`gui/dialogs.py:895-930`, called from `gui/main_window.py:2029-2037`.
- (a) The constructor opens the file without `try`. A truncated file, or one
  still being written, raises `OSError` out of the slot and the rest of the
  batch is not loaded.
- (b) Both combos start at index 0. Pressing OK without changing them plots
  I = Q.
- (c) The file is opened without `SOURCE_ACCESS_LOCK`, although
  `io/access.py` says every reader holds it (the SSHFS-Win problem).
- (d) Choosing **Not present** for Uncertainty or dQ does not stop
  `_load_direct` (`io/sources.py:541-546`) from picking a dataset named `s`,
  `error`, `idev` or `dq` by itself.

Fix: open under the lock inside `try/except OSError`; preselect by name;
refuse Q == Intensity and mismatched lengths on accept; pass an explicit
"none" for (d).

**M21. A template saved from a one-curve graph gives every series the same
colour — Reproduced. Decision (intent unknown).**
`template/graph_templates.py:136-137`. Styles are reused modulo the template's
count, colour included. If this is not intended, keep the existing colour for
series beyond the template's count. This fits with `TODO.md` N12.

### File browser

**M17. Files with equal or missing sort keys appear in directory order, and
hidden files are listed — Reproduced.**
`io/file_browser.py:158-188` and `65-83`.
- With **Order number ↑**, files without a trailing number (or with the same
  number) come out in `os.scandir` order. That order differs between macOS,
  Windows and SSHFS, and it decides the Replace pairing and the series order
  of a batch Add. Fix: add `path.name.lower()` as the last key element.
- `._sample.h5` (macOS sidecar files on exFAT, SMB or SSHFS) and `.hidden.h5`
  are listed as data and produce one failure each on Add. Fix: skip names that
  start with a dot, as `child_folders` already does.
- `_order` uses `str.isdigit()`, which is true for `²`; `float()` then raises
  and the whole listing fails (reproduced with `s_²_x.dat`). Fix:
  `part.isascii() and part.isdigit()`.

**M18. "Select all visible" and filtering freeze for 11–13 s on a 4000-file
folder — Reproduced.**
`gui/dialogs.py:224, 464-490`. Each `setSelected()` emits
`itemSelectionChanged`, which walks all items. Fix: wrap the two loops in a
`QSignalBlocker` and call `_update_count()` once.

### API, CLI and MCP

**M16. A DPI override alone changes the physical page size — Read.**
`api.py:543-553` and `mcp/tools.py:235-245`. With only `dpi` given, the pixel
size is kept and the page becomes `px / dpi` inches. Since 1.2.1 every size is
in points on the physical page, so `Presentation(dpi=150)` on the default
graph gives a 13 × 9 in page with half-size text, and an MCP
`export_plot(dpi=600)` returns the same pixel count on a 3.25 in page. In the
inspector, changing DPI keeps the inches and changes the pixels
(`gui/inspector.py:901-906`), which is rule 2 of `PLAN.md`. Fix: when only
`dpi` is given, keep `width_in`/`height_in` and recompute pixels; when pixels
are given, keep the present behaviour. Document it in
`docs/reference/api.md` and `mcp.md`, which say nothing about DPI.

**M20. A non-finite view parameter is accepted and empties the curve —
Reproduced.**
`core/transforms.py:77-81`. `params[id] < minimum` is false for NaN, so
`I0 = NaN` (for example from a failed fit stored in the file) passes. All
points become non-finite and the series is empty, with the warning "50
transformed points were non-finite". Fix: refuse non-finite parameters in
`apply`, and treat a non-finite metadata value as missing in
`metadata_parameter` so that the user is asked.

**M22. Data without an intensity unit are labelled cm⁻¹ — Read. Decision.**
`io/sources.py:563` (plain HDF5 groups), `676` (built-in text reader), and
pyIrena's `load_scattering` default. A text file or a generic HDF5 array with
no unit is shown as "Intensity [cm⁻¹]" and counts as compatible with
calibrated data, so the mixed-unit warning never fires. The house convention
is absolute cm⁻¹ "where calibration exists". Options: keep it (Irena
behaviour), or label such data `arb` and record `intensity_unit_assumed` in
the provenance, as is already done for Q.

## Low

**L1. Save As pre-fills the previously opened workspace's file name — Read.**
`gui/main_window.py:2343-2344`. After **New workspace**, Ctrl+S offers the old
file name; Enter plus the system "Replace?" prompt overwrites an unrelated
workspace. Use `controller.package_path` if set, otherwise the old folder
with a name made from the workspace title.

**L2. Close, then Cancel, silently drops a running load — Read.**
`gui/main_window.py:2679-2687`. The workers are cancelled before the
"unsaved changes" question. Cancel them only when the close is accepted.

**L3. "Load error" dialogs still appear after Cancel loading — Read (extends
the `TODO.md` item on one dialog per failed file).**
`gui/main_window.py:176-177, 2085-2087`. `failed` is emitted without checking
`cancelled`, and failures are not recorded in the batch, so "Loaded N
dataset(s)" never says that M files failed. Routing `failed` into the batch is
also the hook for the planned summary dialog.

**L4. "Save graph package" marks the workspace unsaved (3-D graphs) — Read.**
`gui/main_window.py:2318-2323, 2387-2398`. `_collect_artifacts` writes the
camera into every 3-D graph through `update_graph`, outside the undo stack.
Pass the camera to `save_package` without changing the workspace.

**L5. Pixel size drifts when leaving an inch box at high DPI — Reproduced.**
`gui/inspector.py:197-203, 898-922`. At 1200 dpi, 2001 px shows as 1.667 in;
leaving the box sets 2000 px. Recompute pixels only when the inch or DPI
value really changed, or give the inch boxes five decimals.

**L6. Editing an annotation drops its preserved `extras` and rounds values —
Reproduced.**
`gui/dialogs.py:1092-1115, 1025-1033`. `value()` builds a new `Annotation`,
so fields written by a newer Bernardyn are lost, against the rule stated in
`core/models.py`. Opening and accepting the dialog also changes slope
3.66667891 to 3.6667, line width 0.05 to 0.1 and font size 4 to 6. Use
`replace(self.annotation, **options)` and drop `setDecimals(4)`.

**L7. The File-browser preview stays after its file leaves the list —
Reproduced.**
`gui/file_browser_panel.py:280-307`, `gui/dialogs.py:425-476`. Navigating to
another folder, or typing a filter that hides the current file, leaves the
grey preview curve of the old file in the graph.

**L8. The arrows on Multiplier, Offset and Opacity do nothing until focus
leaves — Reproduced.**
`gui/inspector.py:424-426, 455-465`. Only `editingFinished` is connected.
`ScientificSpinBox.stepBy` (`gui/widgets.py:96-102`) also shows float noise
(1 → 1.1 → 1.2000000000000002). Connect `valueChanged` through the live-edit
path and round the step result to 12 significant digits.

**L9. Remove acts on one series although the list is multi-select —
Reproduced.**
`gui/inspector.py:1152-1157`. With three series selected, one is removed and
the selection jumps to row 0. `TODO.md` N06 covers style and range edits, not
Remove.

**L10. Q-range fields accept NaN and give no feedback — Reproduced.**
`gui/inspector.py:1118-1137`. `nan` is stored and the curve disappears; a
minimum above the maximum is silently reverted; a decimal comma is accepted
by Multiplier but not by the range fields. Reuse the parser in
`gui/widgets.py` and the red axis message.

**L11. Renaming a template with only a case change fails on macOS and
Windows — Reproduced.**
`template/graph_templates.py:91-93`. `destination.exists()` is true for the
source itself. Add `and not destination.samefile(source)`.

**L12. `Path.resolve()` in the File browser may turn a mapped drive into a UNC
path on Windows — Plausible.**
`gui/file_browser_panel.py:294`. `X:\data` on the SSHFS-Win drive could become
`\\sshfs\…` in the path box, Recent and Favorites. Use `os.path.abspath`, and
add this to the SSHFS-Win hand check in `TODO.md`.

**L13. `bernardyn-doctor` accepts PySide6 below the declared floor — Read.**
`diagnostics.py:50-52` rejects only 6.9.1 and 6.10; `pyproject.toml` requires
`>=6.8`. The text output also prints "Core runtime: incomplete" without the
reason (it is only in `--json`).

**L14. A single-point or constant series gets ±1.0 padding and 1.0-wide error
caps — Reproduced.**
`renderers/plot2d.py:917, 1378-1380`. One point at q = 0.05 gives an X range
of −0.99 to 1.09. Use a relative padding, and derive caps from the view span.

**L15. `save_image(path, width=…)` writes the wrong DPI metadata —
Reproduced.**
`renderers/plot2d.py:1540-1543`. No caller in the repository passes `width`.
Use `image.width() / graph.width_in`.

**L16. The B/W preset turns symbol-only series into lines — Read.**
`core/colorscales.py:93`. A measured-points series with `line_style="none"`
gets a line. Keep `"none"` and cycle symbols too.

**L17. `ensure_package_suffix("foo.h5")` gives `foo.h5.bernardyn.h5` —
Reproduced.**
`io/container.py:135-139`. Also `foo.bernardyn` → `foo.bernardyn.bernardyn.h5`.
Strip a trailing `.h5`, `.hdf5` or `.bernardyn` first. Related:
`gui/main_window.py` `_save_to` does not re-check that the corrected target
exists, so it can be overwritten without the system prompt.

**L18. Importing graphs from a package is not all-or-nothing — Read.**
`core/controller.py:1101-1107`. `import_graphs` adds the graphs to the
workspace before `_recover_snapshots` runs. If recovery raises (a missing
snapshot plus a view whose parameters are now refused), the graphs stay in
the workspace without snapshots. Recover first, or work on a copy.

**L19. `render_2d_image` sets `QT_QPA_PLATFORM=offscreen` for the whole
process — Read.**
`api.py:592`. The variable stays set and child processes inherit it. This
matters for the planned pyIrena hand-off: after one headless render, a
Bernardyn or pyIrena GUI started from the same process tree would have no
window. Set it only when no `QApplication` exists, and restore the old value
after creating the application.

**L20. Igor Text export escapes only double quotes — Read; NaN text —
Plausible.**
`io/curve_export.py:161-171`. A label with a backslash or a line break breaks
the `X Note` command. Missing uncertainties are written as `nan`; please
check that Igor's ITX loader accepts lower-case `nan` and `inf`.

**L21. Fallback unit for the surface distribution is dimensionally wrong —
Read.**
`io/results.py:716`. The fallback is `1/angstrom`; pyIrena writes
`1/angstrom^2`. It is used only for files without the `units` attribute.

**L22. A corrupt snapshot raises a raw `KeyError`/`ValueError` — Read.**
`io/container.py:486-517` (called at `602`). A missing `dataset_id` attribute
or mismatched array lengths are not wrapped in `PackageValidationError` and
are not turned into "snapshot recomputed", unlike a checksum failure.

**L23. The CLI gives every input the same `--parameter` values — Read.**
`cli.py:102`. For Dimensionless Kratky this is one sample's I₀ and Rg applied
to all files, which the API docstring says must not happen. Accept one
`--parameter` group per `--input`, or refuse `--parameter` with more than one
input.

## Cheap improvements

Each is small and not in `TODO.md`.

**Network drives**

1. **Fewer file opens per curve.** Discovery reopens the file once per
   location for the Q unit (`io/sources.py:85-101`, called at `320`, `364`,
   `395`; at `320` the file is already open), and every load reopens it for
   Simple Fits metadata (`_pyirena_fit_metadata`). Passing the open handle, or
   reading the unit in the same visit, saves two or more opens per file on
   SSHFS.
2. **Glob filters.** `*.h5` or `*_25C` is not a valid regular expression and
   falls back to a literal match, which finds nothing
   (`io/file_browser.py:121-125`). Try `fnmatch.translate` on `re.error`.

**Output**

3. **JPEG quality.** `image.save` uses Qt's default (about 75); pass 95
   (`renderers/plot2d.py:1544`).
4. **Print at physical size.** Both print routines scale the figure to fill
   the page, so 12 pt is no longer 1/6 inch. Print at `width_in` and shrink
   only if it does not fit; merge the two routines.
5. **Colour-scale presets** sample over hidden series too
   (`core/colorscales.py:89`), so the visible curves do not span the scale.
6. **Warn when "surface" silently becomes a waterfall**
   (`renderers/opengl.py:187, 254`).
7. **Annotation range warnings** skip boxes and check only an arrow's start
   (`renderers/plot2d.py:1207-1236`).

**Files and windows**

8. **Remember an export folder** and use a title-based default name. All
   export dialogs start in the working directory with `graph.png`.
9. **Sanitise the default name in `_save_graph`.** A title with `/` or `:`
   becomes a path; `template_file_name` already handles this for templates.
10. **Activate the window that already has the package**, instead of offering
    to break the lock held by Bernardyn's own process.
11. **Say when a finished batch is discarded** because its graph was closed
    during loading.
12. **A favourite whose folder is gone cannot be removed**
    (`gui/file_browser_panel.py:411-420`). Offer to remove it when it fails.
13. **Keep the annotation selection after Edit**
    (`gui/inspector.py:658-663`), and pass a data-based default end point when
    a text annotation is changed to an arrow or box.

**Tests**

14. **Regression tests for H1, M1 and M2.** The probe scripts are nearly the
    test bodies. After M2, remove the `workspace.dirty = False` work-arounds
    in the tests.

## Housekeeping

- **`TODO.md` §1 is out of date.** It describes branch
  `fix/issue-1-code-review` as "testing now" and ends with "bump to 1.2.0".
  1.2.0 and 1.2.1 are released. Keep the hand checks that are still open and
  drop the rest.
- **`PLAN.md` describes shipped work** (1.2.1 scaling). The house rule keeps
  `PLAN.md` for design in progress; move its content to the docs or delete it.
- **`requirements.txt` has drifted from `pyproject.toml`:** it lacks
  `!=6.10.*` for PySide6. (`recipe/meta.yaml` is already in `TODO.md` Q07.)
- **Raised buttons:** `sync_raised_buttons.py` reports no drift; Bernardyn's
  copy is v0.5.0, the same as pyIrena's.
- **Package JSON contains `NaN`/`Infinity` tokens** when metadata holds such
  values (`io/container.py:142-143`). Python reads them; a strict JSON reader
  (Igor, JavaScript) does not. Either state this in the schema document or
  write `null`.

## Checked and found correct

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

## Suggested order

1. H1, H4, M1, M2: undo and dirty-state correctness. Small, and they share
   tests.
2. H3, M20: wrong or empty science from stored parameters.
3. H2, M4–M8: what the figure shows and exports.
4. M9–M12, M17, M18: inspector and File-browser fixes, mostly one-liners.
5. Decisions M3, M21, M22, then M16 with its documentation.
6. M13–M15 and L12 together with the SSHFS-Win hand check already planned in
   `TODO.md`.
7. Low findings and cheap improvements as they come up; `TODO.md` update.
