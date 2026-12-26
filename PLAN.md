# PLAN — Data browser and inspector; residual panel

Agreed with Jan on 2026-12-26 (TODO §4, the two items left for discussion).
Each step is its own commit on `chore/todo-defects-housekeeping`; remove this
plan (or replace it by a stub) when both have shipped.

## 1. One list of curves; a task-oriented inspector

Today the Data browser and the inspector's Datasets tab each list the active
graph's series. The Data browser has the filter, drag-to-reorder, remove and
Copy/Move; the inspector list has visibility check boxes, Up/Down/Remove and
Check/Uncheck selected, and drives the series controls.

**Data browser = the list of the active graph's curves.** It gains everything
the inspector list did: visibility check boxes, Check/Uncheck selected,
Move up/down, Remove, Copy/Move, the category filter, multi-selection.
Keyboard: arrows select, Space toggles visibility of the selection, Delete
removes it from the graph, Ctrl+↑/↓ moves it. Each row shows its number,
label, kind (SAS data, Unified Fit residuals, ...) and point count.

**The inspector follows the Data browser's selection** and has no list of its
own. Its tabs, each short with the rarely used controls in a collapsible
**More** section:

| Tab | Essentials | More |
|---|---|---|
| Series (first) | colour, line, symbol (filled), size, error bars, multiplier, offset, Q range, view parameters, result summary, legend label | opacity, error-bar caps/colour/width |
| Axes | view, log X/Y, auto/ranges, Autoscale, Use zoom, grid | tick style, minor tick labels, box axes, axis colour/width, residual panel |
| Page | title, legend (show, position, columns), fonts, output size | description, notes, background and scope, legend frame/symbol size |
| Annotations | as now | |
| 3D | as now, only for 3-D graphs | |

With several rows selected the Series tab edits all of them (as now) and says
which values differ.

**Laptop size:** the main window must fit 1366 × 768 with all docks open
(inspector scrolls; no fixed minimum heights that force a larger window); a
test checks the window's minimum size.

Not changed: the File browser, the saved format, Undo behaviour.

## 2. Residuals in a linked panel below the graph

A graph setting, **Residuals in a panel below** (Axes tab, More). When on and
the graph has residual curves (`y_semantic == "normalised_residual"`), those
curves are drawn in a second plot under the main one:

- same X axis: linked range and zoom, same log/linear choice, aligned left
  edges (both left axes get the same width); X tick labels and X label only
  under the lower panel;
- lower Y axis linear, automatic, with a zero line; label from the residual
  curves ("Normalised residual");
- panel height a fraction of the plot area (default 0.3, edited in the
  inspector);
- the legend, annotations and fixed Y limits belong to the main panel; the
  cursor read-out works in both;
- one page: screen, PNG/JPEG/TIFF, SVG/PDF, clipboard and print show both
  panels at the page size, as one figure.

Off by default, so existing graphs look the same. Headless: `Presentation`
gets `residual_panel=True`, the CLI `--residual-panel`, MCP `residual_panel`.

**Saved format:** `GraphDocument.residual_panel` = `{ "visible": false,
"height_fraction": 0.3 }`, an optional field with defaults (schema stays v3;
older versions keep it as an extra and draw residuals in the main plot, as
today). Documented in `bernardyn/schemas/graph-package-v3.md`.

**Renderer:** the PlotWidget's central item becomes a `GraphicsLayout` with
the main `PlotItem` (row 0) and, when needed, a residual `PlotItem` (row 1)
whose ViewBox is X-linked to the main one. Code that measures the page uses
the central item, not the main PlotItem.
