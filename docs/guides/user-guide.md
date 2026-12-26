(user-guide)=
# Bernardyn user guide

Bernardyn is a desktop workbench for preparing publication-oriented 1-D
scattering and diffraction graphs. A workspace can hold several graph tabs;
each graph keeps its own displayed datasets, transform, styling, axes, legend,
annotations, and (for 3-D views) camera settings.

The parts of the window (File browser, Data browser, graph tabs, Graph
inspector) are named in {doc}`../getting-started/window-tour`, which also covers
docking and recovering panels, the **Documentation** button, and how to find
your version. For a first figure step by step, see
{doc}`../getting-started/quickstart`.

(user-guide-import)=
## Import data

The top of the left **Data browser** holds the ways to add data to the active
graph; the same commands are in the **File** menu:

- **Add data…** opens the data selector for one or more chosen files.
- **Open folder…** opens the data selector for a whole folder, which can be
  sorted and filtered.
- **Add from workspace…** reuses anything already loaded, including results.
- Drag files or folders from the system file browser onto the **Data browser**
  list, even when that list is empty; this opens the data selector too.

In the data selector, select files on the left. The right side shows what the
current file contains, in two lists of equal standing:

- **I(Q) data**: the scattering curves in the file.
- **Saved pyIrena results**: each saved fit and the curves it offers, such as
  "Unified Fit · Data + fit I(Q)" or "Size Distribution · Volume distribution".

Check what you want in either list, or both, and press **Add selected**. The
checked choices apply to every selected file: I(Q) choices to files with the
same layout, and a checked result kind to every file that stores it. Both
kinds of choice are remembered for next time.

```{figure} img/user-guide/user-guide-01-data-selector.png
:alt: Data selector dialog on the testData folder: file list on the left with Al_Mg_Si__40C_0min_0498.h5 selected; on the right its I(Q) data (one checked) and its saved pyIrena results (Unified Fit Data + fit checked); Add selected button at the bottom.
:width: 100%

The data selector from **Open folder…**: files (1), the checked I(Q) data (2) and saved result
(3) of the current file, and **Add selected** (4).
```

The selector recognises HDF5/NXcanSAS (`.h5`, `.hdf5`, `.hdf`, `.nxs`) and
two-to-four-column text data (`.dat`, `.txt`, `.csv`; columns separated by
spaces, tabs or commas, or by semicolons with decimal commas as European
spreadsheets write them). For HDF5 files, choose
the desired 1-D datasets. Bernardyn remembers the chosen dataset layout and
can reuse that choice for later files with the same structure.

Files are read in the background, so a slow network drive does not freeze the
window: the lists show **Reading …** until a file is read, and **Add** first
reads every selected file. **Cancel loading** stops reading. When some files
cannot be loaded, one summary lists them; **Retry** loads them again (for
example after the drive reconnects).

For a standard NXcanSAS path such as
`/entry/PP15_25C_1min/sasdata`, the curve and default legend label is
`PP15_25C_1min`. This keeps labels compact and distinguishes several samples
stored in one HDF5 file. When no sample group can be identified, Bernardyn
uses the filename.

(user-guide-file-browser)=
### File browser: pick, check, and correct without dialogs

The **File browser** panel, at the left of the Data browser, stays open while
you work. Use it when data come from several folders, or when you want to try
one file after another.

- **Find the folder.** Click a folder in the tree, type or paste a path into
  the path field and press Enter, or use **Back** and **Up**. **☆** adds the
  folder to Favorites; **Places** lists Favorites, recent folders, and Home.
  Refresh (F5) re-reads the folder tree and the file list, e.g. to see a new
  user folder or files still being written. Network drives (SSHFS-Win) do
  not report new folders on their own, so use Refresh there.
- **Choose files and data.** Sort and filter the file list as in the data
  selector, and check the I(Q) data or saved results below it. The panel and
  the data selector share what they learn about file layouts.
- **Include subfolders** also lists the files of the folders directly inside
  the current one (one level only), shown as `subfolder/file`. Point at a
  sample folder that holds `…_usaxs`, `…_saxs`, and `…_waxs` folders, type
  the sample (say `CC1`) in the filter, press **Select all visible**, then
  **Add to graph**: every technique arrives in one step. The filter matches
  both `subfolder/file` and the bare file name. **Group by folder** keeps each
  folder's files together; otherwise all files are sorted together. Subfolders
  are listed in the background, so the list can grow for a moment on a
  network drive. A folder with more than 50 subfolders lists none of them.
- **Add to graph** (or double-click, or Enter) adds the checked data of the
  selected files to the active graph. The panel stays where it was.
- **Replace selected series** (Ctrl+R) swaps the data of the series selected
  in the Data browser for the checked I(Q) data of the selected files, one
  file per series. Each series keeps its color, symbols, multiplier, offset,
  Q range, and place in the legend; the legend text becomes the new sample's
  name. Replace is one Undo step.
- **Drag** files from the list onto a graph tab to add them to that graph, or
  onto the Data browser list.

Newly added series are selected in the Data browser, so a wrong file is
fixed with: **↓** to the next file, then **Replace selected series**. Repeat
until it is the right one.

**Preview in graph** shows the current file as a grey dashed curve in the
active graph while you move through the list (it appears after a short
pause, so moving quickly loads only the file you stop on). Nothing changes
until you press **Add to graph** or **Replace selected series**: the preview
is not a series, is not in the legend, is not saved, cannot be undone, and
never appears in exported or printed images. It uses the I(Q) data checked
for that file's layout and the graph's current view; when the view needs a
value the file does not store (for example I₀ and Rg for the dimensionless
Kratky view), the panel says so instead. Axes left on automatic range widen
to show the preview and return afterwards; fixed ranges are kept. Preview
works in 2D graphs.

Above **Add to graph**, a line says what the buttons will do: how many
files, how many I(Q) data sets and saved result kinds will be added, and to
which graph; with series selected in the Data browser, which file replaces
which series (or why Replace cannot pair them). Up to 50 selected files are
read ahead in the background for this count.

**Watch folder** (off by default) is for data being collected: every 5 s,
while the File browser is visible, it looks for new, removed and changed
files in the shown folder (and its listed subfolders), keeping the
selection and scroll position. A changed file, for example one still being
written, is read again when it is next shown or added. The panel says how
many files arrived. The check runs in the background, so a slow network
drive does not freeze the window.

```{figure} img/user-guide/user-guide-02-preview.png
:alt: Main window: the graph holds the Al-Mg-Si curve in blue; Rh1_0085.h5 is selected in the File browser with Preview in graph checked, and its curve is drawn as a grey dashed line that is not in the legend or the Data browser.
:width: 100%

**Preview in graph** (1): moving to `Rh1_0085.h5` in the File browser draws it as a grey dashed
curve (2). It is not in the legend or the Data browser until you press **Add to graph**.
```

Checked **saved pyIrena results** preview too:

- **Data + fit I(Q)** previews in an I(Q) graph: the data dashed, the fit
  solid.
- **Residuals and distributions** preview only in a graph that already shows
  that kind from the same analysis, for example a Size Distribution volume
  distribution graph made by an earlier import. Make that graph active and
  move through the files to compare their distributions. **Add to graph**
  then adds the curve to that graph instead of creating another one; with any
  other graph active, Add makes a new comparison graph as before.
- I(Q) data never preview into a residual or distribution graph.

The File browser is a dockable panel; closing, reopening and moving it is
described in {ref}`window-tour-panels`.

(user-guide-display)=
## Choose what is displayed

The **Data browser — active graph** is the list of the graph's curves. Each
row shows its number, label, kind and point count, and a check box that shows
or hides the curve. Select rows to edit them in the Graph inspector's
**Series** tab. Its **Show** selector can narrow the list to ordinary SAS data
or the measured, fit, component, residual, and distribution roles of saved
pyIrena results. Filtering only changes the list; it does not hide or remove a
curve from the graph.

- **Space** shows or hides the selected curves; **Delete** removes them from
  the graph (the dataset stays in the workspace); **Ctrl+↑/↓** (or **Up** and
  **Down**, or dragging rows in the unfiltered list) changes the drawing and
  legend order.
- Right-click a selection for **Check selected**, **Uncheck selected**, **Move
  up/down**, **Remove from graph**, **Copy selected to…** and **Move selected
  to…**.
- On a screen narrower than 1600 px the Data browser opens above the Graph
  inspector, the list over its editor, so the graph keeps most of a laptop
  window; **View → Reset panel layout** puts the panels back to this default.
Curves on one graph must share what the X axis shows: Q curves (data, fits,
residuals) go together, size distributions against radius go together. Add,
Copy, Move and Add from workspace refuse a curve that does not fit and say
why (use another graph or a new one); Add from workspace lists only curves
that fit. Replace needs data of the same kind as the series it replaces.

Use **Add from workspace…** to tick one or more loaded catalog datasets,
including imported result curves, and place them in the active graph without
reading their source files again. Each entry names its kind (for example
"Unified Fit residuals"); in a view other than General I(Q) only scattering
curves are offered. These
changes, along with removal and reordering, can be undone and redone.
**Edit → Remove unused data from workspace…** drops loaded datasets that no
graph uses, after listing them; source files are never changed and the step
can be undone.

Right-click selected rows in the active-graph list to **Copy selected to…** or
**Move selected to…** an existing graph, or choose **Create new 2D graph** in
the destination dialog. The underlying canonical datasets remain shared in the
workspace. Each target graph applies its own selected view, so moving a curve
to an I(Q) graph restores I(Q) rather than retaining a transform intended for
the source graph. All transfers can be undone or redone.

Saved **Unified Fit**, **Size Distribution**, **Modeling**, **Simple Fits**,
**WAXS Peak Fit**, and **Carbon fitting** results appear in the selector's
**Saved pyIrena results** list. Bernardyn uses pyIrena's HDF5 schema to find
them and its result readers to load them. Files without the checked results
are named after the import.

**Data + fit I(Q)** adds the measured data, total fit, and components to the
current graph, which must use the General I(Q) view. With several files, each
file keeps one colour: data as symbols, the fit as a solid line, and components
dashed. Modeling saves no copy of the data it fitted, so Bernardyn adds the
file's primary scattering curve as the measured data when the file has one.
WAXS includes its background and individual peaks; Carbon fitting includes its
grain Porod, micropore, and diffraction components. WAXS curves use linear axes
when added to an empty graph.

Every other choice creates **one new graph holding that curve from every
file**, so a batch gives a comparison rather than a tab per file. A file keeps
the same colour on each graph. **Residuals** use a linear Y axis; WAXS
residuals also use a linear Q axis. Modeling residuals are available for
files saved by a pyIrena version that stores them. Size Distribution offers
volume, number, surface, and cumulative distributions, and Modeling offers the
volume and number distribution of each population. Bernardyn uses the stored
radius centres and values; it does not infer bin widths or recalculate
distributions.

```{figure} img/user-guide/user-guide-03-distribution.png
:alt: A new graph tab named "Size Distribution volume distribution" next to "Scattering plot 1", showing the volume fraction density against radius in Å on linear axes.
:width: 80%

Checking **Size Distribution · Volume distribution** for `Al_Mg_Si__40C_0min_0498.h5` creates a
new graph tab holding that curve; with several files, each adds its own curve to it.
```

Number distributions are shown in Irena units, cm⁻³·Å⁻¹ (cumulative number in
cm⁻³). Files from older pyIrena versions stored them per Å³ of sample; those
values are converted (×10²⁴) on reading, as pyIrena does. The whole import is
one Undo step.

Use **Graph → New 2D graph** or Ctrl/Cmd+Shift+N to create a 2-D graph quickly.

The inspector's **Series** tab edits the curves selected in the Data browser
({ref}`window-tour-panels`; a recovered or misplaced panel is also covered
there). Opacity and the error-bar caps, width and colour are under **More**.

- Select a row to edit its style, legend label, visible Q range, multiplier,
  and offset. As in Irena, the **multiplier scales the intensity** (and its
  uncertainty) before the view is computed, so in a Guinier view it shifts
  ln(I) without changing the slope (Rg). The **offset** is added to the plotted
  Y value. Both fields accept exponent notation such as `2.5e-9`.
- Use **Shift-click** to select a contiguous block of rows.
- Use **Command-click** on macOS or **Ctrl-click** on Windows/Linux to add or
  remove individual rows from the selection.
- A view that needs parameters (the dimensionless Kratky view's I₀ and Rg)
  shows them under **View parameters** for the current row: the value, its
  unit (I₀ in the data's intensity unit, Rg in Å) and where it came from
  (the file's pyIrena Simple Fits result, the data's metadata, or entered).
  Edit a value to change it for that series only.
- A curve from a saved pyIrena result shows **Result**: the analysis,
  program and time, χ² and the values read first in Irena (Unified Fit
  levels' Rg, G, B, P; Size Distribution volume fraction and Rg; Simple Fits
  parameters …).
- Symbols: circle, square, four triangles, diamond, pentagon, hexagon, star,
  plus and cross; uncheck **Filled** for open symbols (a 1 pt outline).
- **Graph → Series presets** recolours the whole graph: **Color** (eight
  cycling colours), **Black and white** (line styles and symbols), or a
  continuous scale (rainbow, turbo, spectral, viridis) from the first curve
  to the last. The curves of one saved pyIrena result file (its data, fit
  and components) get one colour, so each sample stays recognisable.
- With several rows selected, a style, colour, multiplier, offset or Q-range
  edit is applied to all of them as one Undo step. Only the value you change
  is set: changing the line width keeps each series' symbol and colour. The
  controls show the current row; a note below lists the values that differ
  among the selected series. The legend label is edited for the current row
  only.
- The **Legend** group on the **Page** tab shows, positions, frames and
  arranges the legend.
  Drag the legend with the mouse to put it anywhere in the plot area; the
  place is saved with the graph and used in exports (Undo puts it back).
  Choosing a corner in **Position** returns it to that corner.
  Its text uses the Page tab's font family, its color matches the axes, and
  each legend marker has its curve's symbol size (**Symbol size: Same as
  series**), never smaller than 4 pt so tiny data markers stay readable;
  choose **Fixed** for one size for every entry. Graphs saved before 1.4 keep
  their fixed legend markers.
- In the per-dataset **Show errors** controls, choose intensity uncertainty
  (**Y**) and Q resolution (**X**) independently. Enable **Caps** to draw
  conventional end caps on the selected error bars; **Size** controls their
  length as a percentage of the relevant axis span (0.5% by default).
- Text files without an uncertainty column get an estimated uncertainty
  (5% of I by default, set in the data selector). Bernardyn records this:
  hovering over a dataset shows whether its uncertainty is measured or
  estimated, the graph lists a warning while estimated error bars are shown,
  and Igor ITX and H5XP exports note it beside the data.
- Intensity is labelled with the unit its file states. Text files state no
  unit, and some HDF5 arrays lack a `units` attribute; such data are shown in
  **arb. units**, never as cm⁻¹, and their provenance records
  `intensity_unit_missing`. Adding them to a graph of calibrated (cm⁻¹) data
  gives the mixed-units warning. Edit the Y axis label if you know the data
  are calibrated.

(user-guide-edit)=
## Edit a graph

Use the **Axes** tab (view, labels, log axes, ranges, grid; tick style, box
axes, axis colour and the residual panel under **More**) and the **Page** tab (title, fonts,
legend, output size; description, notes and background under **More**) in
the right-side inspector for graph-wide settings.

- Choose 2-D, 3-D waterfall, or 3-D surface rendering. Before Bernardyn
  opens a 3-D view, it checks whether Qt can create the necessary OpenGL/GLX
  context. On remote or headless X sessions where that is unavailable,
  Bernardyn remains open and shows a 2-D offset-waterfall fallback instead;
  the status bar explains why and the 3-D graph settings are retained.
- Set axis labels, logarithmic axes, automatic or fixed ranges, grid lines
  (major lines; check **Minor lines** for lines at the minor ticks too),
  axis colour, and width. Titles, axis labels and legend labels are shown as
  typed, except for the tags `<sup>`, `<sub>`, `<i>`, `<b>` (used in pairs)
  and `<br>`: `I·q<sup>4</sup>` gives a superscript 4. A fixed range may give only a minimum or only a
  maximum; the other side follows the data. Limits on a log axis must be
  positive; an edit that breaks this is refused with an explanation below
  the range fields. Numeric arrow controls redraw while they are used,
  at no more than five updates per second; pressing Enter applies immediately.
  Repeated changes of one kind (holding an arrow, several quick edits) are
  one Undo step; after a pause of 1.5 s the next change is a new step.
- **Autoscale** enables both automatic axes and immediately fits the displayed
  data (also **Graph → Autoscale axes**, Ctrl+Shift+A). Presentation-only
  choices such as grid, legend, or tick-label settings preserve an
  interactive zoom instead of refitting the graph.
- A mouse zoom is only a view: it is not saved and exports show the graph's
  own range. **Use zoom** (or **Graph → Use current zoom as axis limits**,
  Ctrl+Shift+L) keeps it, storing the visible range as fixed limits rounded
  to four significant digits; Undo returns to the previous range.
- **Tick style** per axis: **Auto** chooses the notation from the range
  (`0.01`, `0.1` but `10³`, `10⁴` on log axes); **10ⁿ / ×10ⁿ** labels every
  log tick as a power of ten and gives a linear axis a common `×10ⁿ` after
  its label (`0, 1, 2 … (×10⁴)`); **Plain** writes decimal numbers.
- While the mouse is over a 2-D plot, the right of the status bar shows the
  cursor's X and Y and, near a data point, that point's series, source row,
  values and uncertainty (`sampleA, row 10: q = 0.0123 Å⁻¹, Intensity = 456 ± 12 cm⁻¹`).
- Right-click the plot and choose **View All** to see all data without
  changing the graph: it fits every visible curve on both axes, ignoring
  fixed axis limits. If limits are set, the status bar says so; they return
  when the data or axes change and are always used for exported images.
  Automatic ranges follow the data points only, not their error bars.
  On a log axis, an error bar that reaches zero or below (dI ≥ I) runs to the
  bottom of the axis, as in Igor.
- Enable **Show top and right axes** under **Box axes** to draw a boxed 2-D
  plot. The added axes carry tick marks but no duplicate numeric labels.
- Leave **Show minor tick labels** off for dense log plots. Major labels and
  all tick marks remain visible. A log axis showing less than two decades
  labels multiples of the decade (2, 3, 5 …) so it is never without numbers. Enable it only when there is enough room for
  minor labels.
- Tick labels always use the plotted data values; Bernardyn does not apply a
  hidden SI-prefix multiplier to a log axis.
- Choose whether the background colour applies to the whole canvas or only to
  the interior plot area. The latter leaves a white frame around the axes and
  is available for 2-D graphs.
- **Output (in)**, **Output (px)** and **Output DPI** set the size of the
  exported image (see {ref}`user-guide-export`). Type inches, or type the
  pixel width and height a journal asks for: changing pixels keeps the DPI and
  changes the size in inches.
- **Reset graph to defaults…** restores graph-wide settings, axes, legend,
  annotations, background, and output settings while keeping the loaded curves
  and their styles. The action can be undone.

% SCREENSHOT user-guide-06-waterfall: a 3-D waterfall graph of several curves (e.g. the three
% USAXS files in testData) with the 3D tab of the inspector open. Needs a real OpenGL display.

Graphs keep their own configuration, so editing one graph does not alter
another graph tab unless you deliberately apply a graph template.
**Graph → Duplicate graph** copies the active graph, with its curves, styles,
and annotations, into a new tab that can then be edited independently.

The **Templates** menu saves, applies, renames, and deletes graph templates.
The template list shows each template's view, output size, and number of
series styles. Applying a template gives the graph's series the template's
styles in order, colour included; when the graph has more series than the
template has styles, the styles repeat. A template saved from a one-curve
graph therefore gives every curve the same colour: save the template from a
graph with as many curves as you plot, or apply a series preset afterwards.
**Templates → Apply template, choose parts…** applies only what you check:
series styles, axis appearance and page (checked by default: the template's
look), view, title and label text, annotations. Without **View** each axis
keeps its log/linear choice, range and label.
Templates are files in `~/.bernardyn/templates` (on Windows
`C:\Users\<you>\.bernardyn\templates`), next to Bernardyn's settings and log.
Templates saved by versions before 1.4 are copied there once; the old folder
is left as it was.

### Residuals in a panel below the graph

A graph that shows a fit and its residuals can draw the residuals in a panel
under the main plot: **Axes → More → Residuals in a panel below**. Both share
one X axis, zoom together and line up exactly; the X numbers and label sit
under the panel, the residual axis is linear with a zero line, and **Height**
sets the panel's share of the plot (10–70 %, default 30 %). The legend and
annotations belong to the main plot. Screen, PNG/JPEG/TIFF, PDF/SVG,
clipboard and print show the two panels as one figure at the page size.

To get the residuals onto the data's graph, check **Data + fit** and
**Residuals** for the file when adding it, then **Copy selected to…** the
residual curve into the data graph (or use **Add from workspace…**). Headless
recipes do this for you: `Presentation(residual_panel=True)` on a
`*_data_fit` recipe, `--residual-panel`, or MCP `residual_panel: true`.

(user-guide-annotations)=
## Add and refine annotations

Open the **Annotations** tab and use **Add**, **Edit**, or **Delete**. Text,
arrows, horizontal rules, vertical rules, and boxes use plotted data
coordinates. A box is drawn behind the curves, making it useful for lightly
highlighting a region without obscuring data. Use its two coordinate pairs as
opposite corners and choose a colour with transparency for its fill.

When editing an annotation, change its coordinates or appearance and press
**Update graph**. The dialog remains open while the graph updates, allowing
positioning by repeated adjustment. **OK** saves the final values and closes
the dialog. Each press of **Update graph** is an intentional graph update.

For log-log SAXS graphs, **Power-law slope…** adds a one-decade guide with
`I = B q^-P`. Enter the positive power exponent `P` (the default is 4 for a
Porod guide); Bernardyn chooses `B` to place the guide at the selected centre.
The guide is labelled, can be dragged to a new position, and remains editable
or deletable in the annotation list.

::::{grid} 2
:::{grid-item}
```{figure} img/user-guide/user-guide-04-power-law-dialog.png
:alt: Graph annotation dialog with Type set to Power Law, the X and Y centre filled in, and Power exponent P set to 4.

**Power-law slope…** opens the annotation dialog with Type Power Law and P = 4.
```
:::
:::{grid-item}
```{figure} img/user-guide/user-guide-05-power-law-graph.png
:alt: Log-log graph of the Al-Mg-Si curve with a one-decade straight line labelled "slope −4" placed along the Porod region.

After **OK**: a one-decade guide labelled "slope −4".
```
:::
::::

(user-guide-export)=
## Save and export

Use **File → Save workspace package as…** for an editable archive of all graph
tabs and the shared dataset catalog. Use **Save graph package…** to archive
only the active graph. Both use the native `.bernardyn.h5` format and embed the
data needed to reopen the graph without its original source files.

Bernardyn remembers the last successfully opened or saved **workspace** package
and reopens it at the next application launch. Saving a single graph does not
replace that remembered workspace. If the remembered file was moved, deleted,
or cannot be read, Bernardyn starts with a new empty workspace instead.

The **File → Recent workspaces** menu keeps the ten most recently opened or
saved workspace packages. Choose an entry to open it in a separate Bernardyn
window, or to bring its existing window to the front. **File → New window**
opens a blank workspace, and **Open workspace in new window…** opens a chosen
package alongside the current one.

A package can also be opened by dropping it anywhere on the window, or from
the command line (`bernardyn sample.bernardyn.h5`); on macOS also by
double-click or **Open With** when Bernardyn is the chosen application. It
opens in the current window when that window is new and empty, otherwise in
its own window (or the window that already has it), so nothing unsaved is
replaced. Dropped data files and folders are imported into the current graph
as before. A package named at start-up opens instead of the last workspace.

Several different workspace packages can be edited at once. Bernardyn locks a
package for the lifetime of its editing window, including across separate app
processes, so the same package cannot be silently edited and saved from two
places. If a package is already open, switch to that window or use **Save As**
to create a distinct editable copy.

The lock does not expire while its owner may still be running, even on a disk
shared between computers. If Bernardyn quit unexpectedly on another computer,
the next attempt to open the package says which program, process and computer
hold the lock and offers **Break lock**. Break it only when that program is no
longer running; otherwise whichever copy is saved last overwrites the other.

**Copy graph image** (Edit menu or Cmd/Ctrl+C) places a raster graph image on
the system clipboard for pasting into other applications. **File → Print
graph…** opens the system print dialog and prints the same graph image while
preserving its aspect ratio.

**Output (in)**, **Output (px)** and **Output DPI** control the size and
resolution of exported PNG/JPEG/TIFF files, the page size of SVG/PDF files, the clipboard image, printing and
the stored package preview. Pixels are always inches × DPI. Editing inches or
DPI recalculates the pixels; editing pixels keeps the DPI and recalculates
the inches.

Each graph is a page of the output size, and **every size on it is in
typographic points** (1/72 inch): font sizes, line widths, symbol sizes and
arrow heads. A 12 pt label is 1/6 inch tall in a 6.5 inch wide figure, which
is 50 px at 300 dpi or 25 px at 150 dpi. Changing the DPI changes only the
sharpness of the image, never how it looks. Changing the size in inches (or in
pixels at a fixed DPI) changes the page: text and lines keep their size in
points, so they take a smaller share of a larger figure.

**The 2-D graph in the window always looks like the exported image.** It shows
the same page, zoomed to fit the space available. Text, lines and symbols keep
the proportions of the output at any window size, on macOS, Windows and Linux,
and at any display scaling. The **Zoom** badge on the graph gives the zoom,
where 100 % is the output's physical size on your screen
({ref}`window-tour-graph`). With a small window, or a large output page, the
text on screen is small, just as it will be in print. A mouse zoom shown on
screen is kept in the output; the File browser preview never is.

Use **Preview output…** beside the output controls (or in the File/Graph menu)
to open a separate preview of the exact output image. It is generated only on
demand; the preview window can be closed independently and has its own
**Copy image** and **Print…** buttons. Its zoom means the same as the graph's
**Zoom** badge, and the header says which zoom is shown:

- **Fit** scales the image to the preview window (the default).
- **100 %** shows the output's physical size on your screen. A graph at
  Zoom 100 % and the preview at 100 % are the same size.
- **Actual pixels** shows one image pixel per screen pixel, for checking
  pixel detail. At 300 dpi this is three to four times the physical size.

Use the export actions for images (PNG, JPEG and TIFF raster; PDF and SVG vector, 2-D graphs only; the
page of a PDF is exactly the figure's output size), displayed data (CSV/Igor
ITX), or canonical datasets (Igor H5XP). These exports serve different
purposes and do not replace a Bernardyn workspace package. CSV and ITX export
the visible curves by default; hide a curve to omit it from a displayed-data
export. Both contain the values as plotted, after the view transform and any
point removed for a logarithmic axis. CSV files begin with `#` lines giving
the graph title, axis labels with units, and each series' view and units;
read them with `pandas.read_csv(path, comment="#")` or skip lines starting
with `#`. ITX waves carry their data units.

For format details, see [Data flow and file formats](../reference/data-flow-and-formats.md).
