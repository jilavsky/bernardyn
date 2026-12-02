# PLAN — one scaling system for screen and output (2-D renderer)

Status: shipped in 1.2.1 (2026-12-02); tested on macOS and on Windows at
100 % and 125 % display scaling. Decisions taken:

- D1: the screen always matches the output; there is no mode switch.
- D2: line widths are fixed as a bug, announced in CHANGELOG, and saved
  graphs are not converted. Defaults are unchanged.
- D3: **Output (px)** is editable. It keeps the DPI and changes the inches.

The implementation differs from the sketch below in one way. The on-screen
plot is laid out in page points, exactly like the output widget, and
PyQtGraph's view transform zooms it (`Plot2DWidget.updateMatrix`). Only sizes
that PyQtGraph draws in device pixels are re-applied per zoom or export scale
(`_device_size`): pens, pixel-mode symbols and arrow heads. Ticks, paddings,
the legend layout and fonts follow the page transform for free. Pens could
not become non-cosmetic: curve items live under the ViewBox data transform.

Found on the way: SVG export replayed PyQtGraph's cached axis pictures at
DPI/72 scale. That is fixed. SVG line widths remain non-scaling strokes and
are listed in TODO.md.

The original proposal follows.

## Why

Users report that the graph in the Bernardyn window looks different from
**Preview output…** even after sizing the canvas to "the same size". They are
right: the window and the output use different units, and one control mixes
them.

## How sizes work today

| Quantity | Unit in output (export, preview, clipboard) | Unit on screen |
|---|---|---|
| Page | `width_in × height_in` | none, the canvas follows the window |
| Raster | `width_px = width_in × dpi` | window logical pixels |
| Layout unit | 1 pt (`OUTPUT_LAYOUT_DPI = 72`, widget `width_in × 72` wide) | 1 logical pixel |
| Font sizes | pt, so they scale with the page | pt at the OS **logical DPI**: 72 on macOS, 96 on Windows, the X/Wayland setting on Linux |
| Line widths (axes, curves, error bars, grid, annotations) | **output image pixels** (cosmetic pens; see B2) | logical pixels |
| Symbol sizes | pt (pyqtgraph applies `resolutionScale`) | logical pixels |
| Tick length, paddings, legend offset, title row | pt | logical pixels |

Inspector, **Graph** tab:

- **Canvas (px)** displays and edits `width_px × height_px`, the **output**
  raster. Its **Set** button resizes the **window** to those numbers.
- **Match output** resizes the window canvas to `width_in × logical DPI`
  (468 × 324 px on macOS, 624 × 432 on Windows for the 6.5 × 4.5 in default).

## Measured (default 6.5 × 4.5 in at 300 dpi; 24 pt title, axis 3, curve 4, symbol 20)

Sizes as a fraction of the image width, measured from rendered pixels
(`cocoa` = macOS, `offscreen` = 96 dpi, like Windows):

| View | Title cap height | Axis line | Curve line | Symbol |
|---|---|---|---|---|
| Output, 300 dpi (= Preview) | 0.0369 | 0.0015 | 0.0021 | 0.048 |
| Output, 150 dpi | 0.0369 | **0.0031** | **0.0051** | 0.049 |
| Screen, Match output, macOS (468 px) | 0.0363 | 0.0064 | 0.0085 | 0.053 |
| Screen, Match output, 96 dpi (624 px) | 0.0369 | 0.0048 | 0.0064 | **0.034** |
| Screen, **Set** 1950 × 1350, macOS | **0.0087** | 0.0015 | | |
| Screen, **Set** 1950 × 1350, 96 dpi | **0.0118** | 0.0015 | | |

## Defects found

- **B1. "Same px" cannot match.** The px shown next to **Set** are output
  pixels. On screen a 12 pt font is 12 px (macOS) or 16 px (Windows); in a
  300 dpi output it is 50 px. With the window canvas at 1950 × 1350, screen
  text is 4.2× (macOS) or 3.1× (Windows) too small relative to the output.
  This is the users' complaint. The UI invites a comparison that cannot work.
- **B2. Line widths depend on DPI.** pyqtgraph pens are cosmetic: their width
  is in device pixels and ignores the export scaling. Only scatter symbols use
  `resolutionScale`. A 1.5-wide curve is 1.5 image pixels at every DPI: 0.36 pt
  at 300 dpi, 0.72 pt at 150 dpi. Changing DPI changes how the figure looks.
  The code comment at `OUTPUT_LAYOUT_DPI` and the user guide both say line
  widths are points. Even under Match output, screen lines look about 4× heavier
  than the 300 dpi export.
- **B3. Windows/Linux: Match output matches fonts only.** Fonts follow the 96
  dpi logical DPI, but symbols, tick lengths and paddings stay in logical
  pixels. They come out at 0.75× the output proportion (symbol 0.034 vs 0.048).
- **B4. Match output may not reach its size (not verified).** On macOS it
  asks for a 468 × 324 canvas. The window's minimum size (docks, inspector)
  can prevent that, and the aspect-fitted canvas then stays larger without
  telling the user. `_correct_display_canvas_size` retries once and does not
  report failure.

## Proposed model: one page, measured in points

1. A graph is a page of `width_in × height_in`. Every size the user types
   (fonts, line widths, symbol sizes, error caps, annotation fonts) is in
   points (1/72 in). This is what the docs already promise.
2. DPI only chooses raster resolution: `px = in × dpi`. Changing DPI never
   changes the look.
3. The screen is always a zoomed view of the page. With
   `scale = canvas_width_px / (width_in × 72)`, every point size is drawn at
   `pt × scale` logical pixels. The window shows the output's proportions at any
   size and on any OS, with no button to press. The badge changes from
   "Display: 1234 × 567 px" to e.g. "Zoom 140 %". Zoom is relative to the
   logical DPI, so 100 % is the nominal physical size, as in Word or Igor.
4. **Set** and **Match output** go away. The Graph tab shows the output only:
   **Output (in)** width/height, **DPI**, and **Output (px)**, computed (or
   editable with DPI kept, as the canvas spin boxes behave today).

### Implementation sketch

- `Plot2DWidget`: replace the boolean `_output_layout` with one `_scale`
  (logical px per point). The output widget keeps `scale = 1` at
  `width_in × 72` units, so exported text stays byte-for-byte unchanged. Every
  size goes through one helper: fonts (`setPixelSize`, or `setPointSizeF` to
  avoid integer rounding at small zoom), CSS sizes, title row height, legend
  offsets, `tickLength`/`tickTextOffset` (set explicitly instead of pyqtgraph's
  5 px defaults), the right margin, arrow heads, symbol sizes, and pens.
- Pens: one `_pen(color, width)` helper. In the output widget it is
  non-cosmetic, so its width is in points and scales with the export painter
  (B2). On screen it stays cosmetic with width `w × scale`, which keeps
  pyqtgraph's fast line drawing for large data.
- On screen, re-render after a resize (debounced, about 150 ms) because
  `scale` changes. Check the cost with large datasets. Add a cheap restyle
  path if a full `render()` is too slow.
- Considered and rejected: fixing the pyqtgraph view range and letting
  `GraphicsView.fitInView` scale the scene. Cosmetic pens, pixel-mode symbols,
  `TextItem` annotations, arrow heads and the legend all ignore view transforms,
  so they would need the same per-item fixes anyway, plus scaled hit-testing.
- OpenGL renderer: unchanged.

### Phases

1. **Pens in points (B2).** Output-only change. Regression test: the stroke
   width in a PNG doubles from 150 to 300 dpi. Bump `OUTPUT_RENDERER_VERSION`.
2. **Scaled screen (B1, B3, B4).** `_scale` on screen, re-render on resize,
   zoom badge, remove Set/Match output, inspector shows the output only.
   Regression test: title cap height, line width and symbol size as a fraction
   of width agree within a few % between the output and the screen at two
   window sizes, on `offscreen` (96 dpi).
3. **Docs and release.** `docs/guides/user-guide.md` (Canvas/Set/Match
   output, "Font sizes are true points" section), quickstart, CHANGELOG,
   TODO §1 (the Match output check is replaced), version 1.3.0.

## Decisions needed

- **D1. Always WYSIWYG on screen?** Recommended: yes, with no mode switch. The
  cost is that a large page in a small window shows small text, as in any page
  layout program. Alternative: a "Screen text: match output / fixed size"
  toggle.
- **D2. Fixing B2 changes every exported image.** Lines become thicker at
  300 dpi: the default 1.5 curve goes from 1.5 px to 6.25 px, axis 1 from 1 px
  to 4.2 px. Options:
  (a) Treat it as a bug fix, document it, and revisit the defaults (for
  example axis 0.75 pt, curve 1 pt).
  (b) Also show a one-time note when a package saved with renderer 1.1 is
  opened.
  (c) Migrate old packages by dividing widths by `dpi/72`. This keeps old
  images identical but shows odd values such as 0.36 in the inspector.
  Recommended: (a) plus (b).
- **D3. Output (px)**: read-only, or editable with DPI kept as today?
