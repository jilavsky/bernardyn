# Bernardyn graph package schema, version 3

Status: implemented by Bernardyn 1.0.0 (first written by 0.0.1b6). Native suffix: `.bernardyn.h5`.

Version 3 retains every version-2 rule for datasets, graph documents,
snapshots, previews, checksums, and atomic writes. It adds persisted
power-law slope annotations for log-log scattering graphs.

## Annotation extension

`GraphDocument.annotations` may contain a `power_law` annotation. Its
`position` is the geometric centre of the guide, and `slope` is the finite
power `P` in `I = B q^-P`. The renderer derives `B` from the centre position,
draws one decade in Q, and may persist a user-selected label size and position.

## Compatibility

A v3 reader opens v1 and v2 packages unchanged. Because version-2 readers do
not recognize the new annotation kind or its `slope` field, all v3 writers set
`minimum_reader_version` to `0.0.1b6`. Older readers treat a v3 package as a
future schema and do not rewrite it. From Bernardyn 1.2 on, a package with a
newer schema opens with no package path and no edit lock, so **Save** always
asks for a new file and can never overwrite it.

## Non-finite numbers in JSON

The UTF-8 JSON documents (metadata, provenance, graph documents) are written
by Python's `json` module, which writes a non-finite float as the bare tokens
`NaN`, `Infinity` or `-Infinity`. They appear when metadata hold such values,
for example a failed fit stored in the source file. These tokens are not
strict JSON: Python and Bernardyn read them, but a strict reader (Igor's
`JSONXOP`, JavaScript's `JSON.parse`) refuses the document. A reader outside
Python should accept them or replace them with `null` before parsing.
Bernardyn treats a non-finite metadata value used as a view parameter as
missing.

## Values added within version 3 (from Bernardyn 1.2)

New annotation kinds and curve roles do not need a schema bump. A 1.2 reader:

- keeps an annotation whose `kind` it does not know as its raw JSON object,
  does not draw it, and writes it back unchanged (after the known
  annotations) when the graph is saved;
- loads a generic curve whose `role` it does not know as a plain X/Y curve
  and writes the role string back unchanged.

Both are reported as notices when the package opens. Readers before 1.2
refuse such a package as invalid (they do not check
`minimum_reader_version`, which is informational), so a writer that adds a
kind or role should record `1.2.0` there. A change that alters the meaning of
existing fields still needs a new schema version.

## Optional fields added within version 3 (from Bernardyn 1.4)

These fields have defaults, so packages written before them open unchanged.
Readers from 1.0 on keep fields they do not know in `extras` and write them
back on save, so an older Bernardyn draws its default and does not lose the
setting:

| Object | Field | Default | Meaning |
|---|---|---|---|
| axis (`x_axis`, `y_axis`) | `tick_labels` | `"auto"` | `"auto"`, `"power"` (10ⁿ on log axes, a common ×10ⁿ on linear axes) or `"plain"`; unknown values draw as `"auto"` |
| `legend` | `symbol_size_mode` | `"series"` (absent in older documents: `"fixed"`) | `"series"`: each marker has its curve's symbol size, at least 4 pt; `"fixed"`: every marker has `symbol_size` |
| `legend` | `offset` | `null` | `[x, y]` points from the nearest plot-area corner (negative x: from the right, negative y: from the bottom); `null` uses `position` |
| series `style` | `symbol_filled` | `true` | `false` draws an open (outline) symbol |
| graph | `residual_panel` | `{"visible": false, "height_fraction": 0.3}` | residual curves in a linked panel under the plot; `height_fraction` 0.1–0.7 of the plot height |
| snapshot `metadata` | `y_semantic` | `""` | what Y means for a generic curve (`"normalised_residual"` puts it in the residual panel) |

Curves from saved pyIrena results also carry `key_values` (a few named
numbers and strings, such as `"L1 Rg"`) in their `bernardyn_result`
metadata, which is free-form.
