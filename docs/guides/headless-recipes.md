(headless-recipes)=
# Headless plot recipes

Bernardyn's public recipe facade creates a validated graph package from existing
data or a saved pyIrena result without opening the desktop main window. Optional
PNG, JPEG, TIFF, SVG and PDF output uses the same 2-D Qt/PyQtGraph renderer as the desktop
application in an offscreen Qt runtime.

The facade reads inputs only. It does not fit data, edit sources, or execute
arbitrary HDF5 instructions.

## Python

```python
from bernardyn import PlotRequest, Presentation, ScatteringInput, create_plot

result = create_plot(
    PlotRequest(
        recipe_id="porod",
        inputs=(ScatteringInput("sample.h5"),),
        presentation=Presentation(title="Sample Porod", width_px=1600, height_px=1000, dpi=250),
        package_path="sample-porod",
        image_path="sample-porod.png",
    )
)
print(result.package_path)
print(result.diagnostics)
```

```{figure} img/headless-recipes/headless-recipes-01-porod.png
:alt: Porod plot written by the example: intensity times q to the fourth against q to the fourth for the sample, with the title "Sample Porod".
:width: 600px

`sample-porod.png` from the example above, with `sample.h5` a copy of
`testData/Al_Mg_Si__40C_0min_0498.h5` (shown at half size).
```

Specify `ScatteringInput(..., internal_path="/entry/sasdata")` when a file has
multiple curves and the exact group is known. Omitting it selects the source
adapter's normal primary curve.

For a saved result, use `ResultInput` and one of the registered result recipes:

```python
from bernardyn import PlotRequest, ResultInput, create_plot

result = create_plot(
    PlotRequest(
        recipe_id="size_distribution_volume_distribution",
        result=ResultInput("saved-result.h5", "size_distribution"),
        package_path="distribution",
    )
)
```

To compare residuals or a distribution across several files on one graph,
pass `results=(ResultInput(a, "unified_fit"), ResultInput(b, "unified_fit"))`
instead of `result`. Each file gets its own color. Data + fit recipes take one
file.

`Presentation` also takes the **Graph ▸ Series presets** choices and a few
layout options:

```python
Presentation(
    series_preset="rainbow",  # color, bw, rainbow, turbo, spectral, viridis
    show_legend=False,
    x_range=(0.003, 0.3),     # plotted units; fixes the axis
)
```

A continuous scale (`rainbow`, `turbo`, `spectral`, `viridis`) runs from the
first input to the last, so pass an ordered series in that order. Curves of one
saved result file (data, fit, components) share a colour.
`ScatteringInput(..., label="40 °C")` sets one curve's legend text.
For text data, which state no Q unit and may lack uncertainties,
`ScatteringInput(..., q_unit="1/nm", error_fraction=0.03)` sets them per
input (defaults `1/A` and 0.05). `Presentation(residual_panel=True)` on a
`*_data_fit` recipe adds the file's residuals in a linked panel under the data
and fit (`--residual-panel` on the command line). `PlotRequest(..., csv_path="shown.csv")`
also writes the displayed data as CSV, as **Export displayed data as CSV** does.

Use `list_recipes()` to enumerate stable recipe IDs and `inspect_data(path)` to
discover scattering selections and available saved-result analyses before making
a request.

## Command line

`bernardyn-plot list-recipes` prints the supported recipes. To create a Porod
package and image:

```sh
bernardyn-plot create --recipe porod --input sample.h5 \
  --package sample-porod --image sample-porod.png \
  --width-px 1600 --height-px 1000 --dpi 250
```

For a public pyIrena result curve:

```sh
bernardyn-plot create --recipe unified_fit_residuals --input saved-result.h5 \
  --package residuals
```

Repeat `--input` (and `--label`) for several curves, or for several result
files on a residual/distribution recipe. `--q-unit` and `--error-percent` (text data
without a Q unit or uncertainty) are given once for all inputs or once per
`--input`; `--csv PATH` writes the displayed data; `bernardyn-plot --version`
prints the version. `--series-preset rainbow`,
`--no-legend`, `--x-range MIN MAX`, and `--y-range MIN MAX` match the Python
`Presentation` options.

Existing output paths are rejected unless `--overwrite` (or `overwrite=True` in
Python) is supplied. The CLI emits a compact JSON result containing artifact
paths and point-count diagnostics.

## Current recipe set

- `raw_iq`, all Guinier variants, `porod`, `kratky`,
  `dimensionless_kratky`, modified Porod, `zimm`, and `debye_bueche` accept
  one or more scattering inputs. `dimensionless_kratky` requires explicit
  `I0` and `Rg` in each `series_parameters` row (or matching source metadata).
- `<tool>_data_fit` recipes for `unified_fit`, `size_distribution`, `modeling`,
  `simple_fits`, `waxs_peakfit`, and `carbon_fit` use the saved I(Q) curves.
  Modeling includes its total and population models, plus the file's primary
  scattering curve as measured data when present; WAXS includes background and
  individual peaks; Carbon fitting includes its component curves.
- `<tool>_residuals` recipes for every listed tool use typed residual curves
  with a linear Y axis. WAXS uses a linear Q axis too. `modeling_residuals`
  needs a file saved by a pyIrena version that stores Modeling residuals.
- `size_distribution_volume_distribution`, `size_distribution_number_distribution`,
  and `size_distribution_surface_distribution` use stored radius centres and
  densities; they do not infer histogram widths.
- `size_distribution_cumulative_volume_distribution`,
  `size_distribution_cumulative_number_distribution`, and
  `size_distribution_cumulative_surface_distribution` use their stored
  cumulative arrays without recalculating them.
- `modeling_volume_distribution` and `modeling_number_distribution` put the
  stored volume-fraction density, or the number distribution, of every Modeling
  population on one graph.
- Number distributions are in 1/(cm³·Å) and cumulative number in 1/cm³ (Irena
  units). Legacy files, which stored them per Å³ of sample, are converted by
  10²⁴ on reading, exactly as pyIrena does.

Recipes preserve the same canonical datasets, transformations, graph package
format, and result semantics as the GUI. Pixel-identical images are not
guaranteed across platforms because fonts and Qt rendering vary, but output
dimensions, DPI, quantities, units, and provenance are recorded.
