"""Data-free graph templates stored as human-readable JSON."""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from bernardyn.core.models import (
    GraphDocument,
    SeriesStyle,
    SeriesView,
    json_value,
    merge_extras,
    split_known_fields,
)
from bernardyn.state import user_folder

__all__ = [
    "STYLE_PARTS",
    "TEMPLATE_PARTS",
    "MIGRATION_MARKER",
    "TEMPLATE_FORMAT",
    "TEMPLATE_SUFFIX",
    "TEMPLATE_VERSION",
    "apply_template",
    "copy_previous_templates",
    "load_template",
    "rename_template",
    "save_template",
    "template_document",
    "template_file_name",
    "template_folder",
    "template_summary",
]

log = logging.getLogger(__name__)

TEMPLATE_FORMAT = "BERNARDYN_GRAPH_TEMPLATE"
TEMPLATE_VERSION = 1


def template_document(graph: GraphDocument, name: str) -> dict[str, Any]:
    document = graph.to_dict()
    styles = [
        merge_extras(series.style, json_value(asdict(series.style))) for series in graph.series
    ]
    transform_id = graph.view_transform_id
    document["series"] = []
    return {
        "format": TEMPLATE_FORMAT,
        "schema_version": TEMPLATE_VERSION,
        "name": name,
        "graph": document,
        "series_styles": styles,
        "transform_id": transform_id,
    }


TEMPLATE_SUFFIX = ".bernardyn-template.json"


def template_file_name(name: str) -> str:
    """Return the file name a template called ``name`` is stored under."""
    safe = "".join(char if char.isalnum() or char in "-_ " else "_" for char in name).strip()
    return f"{safe or 'template'}{TEMPLATE_SUFFIX}"


#: Written to the templates folder once templates from the previous folder
#: were copied, so a template deleted afterwards does not come back.
MIGRATION_MARKER = ".copied-from-previous-folder"


def template_folder(previous: str | Path | None = None) -> Path:
    """Return (and create) the templates folder, ``templates/`` in the user folder.

    Before 1.4 templates lived in Qt's application-data folder; pass that
    folder as *previous* and its templates are copied over once (see
    :func:`copy_previous_templates`).
    """
    folder = user_folder() / "templates"
    folder.mkdir(parents=True, exist_ok=True)
    if previous:
        copy_previous_templates(Path(previous), folder)
    return folder


def copy_previous_templates(source: Path, target: Path) -> list[Path]:
    """Copy templates from *source* into *target* once; return the copies.

    Existing files in *target* are never replaced and *source* is left as it
    is.  A marker file records the copy; it is written only when every
    template was copied, so a failed copy is retried at the next start.
    """
    marker = target / MIGRATION_MARKER
    try:
        if marker.exists() or not source.is_dir() or source.resolve() == target.resolve():
            return []
        copied = []
        for path in sorted(source.glob(f"*{TEMPLATE_SUFFIX}")):
            destination = target / path.name
            if not destination.exists():
                shutil.copy2(path, destination)
                copied.append(destination)
        marker.write_text(f"Templates copied from {source}\n", encoding="utf-8")
    except OSError as exc:
        log.warning("Could not copy templates from %s: %s", source, exc)
        return []
    if copied:
        log.info("Copied %d template(s) from %s to %s", len(copied), source, target)
    return copied


def _write_document(path: str | Path, document: dict[str, Any]) -> Path:
    destination = Path(path).expanduser().resolve()
    if not destination.name.endswith(TEMPLATE_SUFFIX):
        destination = destination.with_name(destination.name + TEMPLATE_SUFFIX)
    destination.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=destination.parent,
        delete=False,
    )
    temp_path = Path(handle.name)
    try:
        json.dump(document, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
        handle.close()
        os.replace(temp_path, destination)
    except Exception:
        handle.close()
        temp_path.unlink(missing_ok=True)
        raise
    return destination


def save_template(path: str | Path, graph: GraphDocument, name: str) -> Path:
    return _write_document(path, template_document(graph, name))


def rename_template(path: str | Path, new_name: str) -> Path:
    """Rename a stored template, moving it to the file name for ``new_name``.

    Raises FileExistsError if a different template already uses that file.
    """
    source = Path(path).expanduser().resolve()
    name = new_name.strip()
    if not name:
        raise ValueError("a template name cannot be empty")
    document = load_template(source)
    destination = source.with_name(template_file_name(name))
    # Compare spellings as strings: WindowsPath equality ignores case, so
    # ``destination != source`` would miss a case-only rename there.
    renaming = destination.name != source.name
    # On macOS and Windows a case-only rename finds the source itself.
    if renaming and destination.exists() and not destination.samefile(source):
        raise FileExistsError(f"a template is already saved as {destination.name}")
    document["name"] = name
    if renaming and destination.exists():
        # Case-only rename on a case-insensitive file system: replace() onto
        # the same file keeps the old spelling, so move the source first.
        interim = source.with_name(f".{source.name}.renaming")
        source.rename(interim)
        source = interim
    written = _write_document(destination, document)
    if written != source and source.exists():
        source.unlink()
    return written


def template_summary(document: dict[str, Any]) -> str:
    """One line describing what applying a template changes."""
    graph = document.get("graph", {})
    view = str(document.get("transform_id", "raw"))
    parts = [
        "General I(Q) view" if view == "raw" else f"{view.replace('_', ' ').capitalize()} view",
        f"{graph.get('width_px', '?')}×{graph.get('height_px', '?')} px at {graph.get('dpi', '?')} dpi",
    ]
    styles = len(document.get("series_styles", []))
    if styles:
        parts.append(f"{styles} series style{'s' if styles != 1 else ''}")
    if graph.get("box_axes"):
        parts.append("boxed axes")
    return " · ".join(parts)


def load_template(path: str | Path) -> dict[str, Any]:
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    if document.get("format") != TEMPLATE_FORMAT:
        raise ValueError("not a Bernardyn graph template")
    if int(document.get("schema_version", 0)) != TEMPLATE_VERSION:
        raise ValueError("unsupported Bernardyn template version")
    return document


#: Parts of a template that can be applied on their own (TODO N12), with
#: the names shown to the user.
TEMPLATE_PARTS = {
    "series_styles": "Series styles (colours, lines, symbols, error bars)",
    "axes": "Axis appearance (grid, colour, width, tick labels, box axes)",
    "page": "Page (fonts, legend, background, output size)",
    "view": "View (transform, log/linear axes, ranges, 3-D settings)",
    "text": "Title, axis label text, description and notes",
    "annotations": "Annotations",
}
#: "Apply template style": what a figure looks like, not what it shows.
STYLE_PARTS = frozenset({"series_styles", "axes", "page"})

#: AxisSpec fields that are appearance; the rest (log, range, label) come
#: with the view or the text.
_AXIS_APPEARANCE = (
    "grid_major",
    "grid_minor",
    "minor_tick_labels",
    "color",
    "thickness",
    "tick_labels",
)


def apply_template(
    graph: GraphDocument, document: dict[str, Any], parts=frozenset(TEMPLATE_PARTS)
) -> GraphDocument:
    """Apply a template's *parts* (default: all of it) to *graph*."""
    parts = frozenset(parts)
    unknown = parts - set(TEMPLATE_PARTS)
    if unknown:
        raise ValueError(f"unknown template parts: {', '.join(sorted(unknown))}")
    if parts != frozenset(TEMPLATE_PARTS):
        return _apply_template_parts(graph, document, parts)
    template = GraphDocument.from_dict(document["graph"])
    styles = []
    for value in document.get("series_styles", []):
        known, extras = split_known_fields(SeriesStyle, value)
        known["color"] = tuple(known.get("color", (31, 119, 180, 255)))
        known["error_color"] = tuple(known.get("error_color", (90, 90, 90, 180)))
        styles.append(SeriesStyle(**known, extras=extras))
    transform_id = str(document.get("transform_id", "raw"))
    series: list[SeriesView] = []
    for index, existing in enumerate(graph.series):
        style = styles[index % len(styles)] if styles else existing.style
        series.append(
            replace(
                existing,
                style=style,
                transform_id=transform_id,
                # A graph template is presentation intent, not a transfer of
                # one sample's I0/Rg (or future fit parameters) to another.
                transform_parameters=dict(existing.transform_parameters),
            )
        )
    return replace(
        graph,
        title=template.title,
        renderer_id=template.renderer_id,
        view_transform_id=transform_id,
        series=tuple(series),
        x_axis=template.x_axis,
        y_axis=template.y_axis,
        typography=template.typography,
        legend=template.legend,
        box_axes=template.box_axes,
        annotations=template.annotations,
        background=template.background,
        background_scope=template.background_scope,
        width_px=template.width_px,
        height_px=template.height_px,
        width_in=template.width_in,
        height_in=template.height_in,
        dpi=template.dpi,
        renderer_config=template.renderer_config,
        description=template.description,
        notes=template.notes,
    )


def _template_styles(document: dict[str, Any]) -> list[SeriesStyle]:
    styles = []
    for value in document.get("series_styles", []):
        known, extras = split_known_fields(SeriesStyle, value)
        known["color"] = tuple(known.get("color", (31, 119, 180, 255)))
        known["error_color"] = tuple(known.get("error_color", (90, 90, 90, 180)))
        styles.append(SeriesStyle(**known, extras=extras))
    return styles


def _apply_template_parts(
    graph: GraphDocument, document: dict[str, Any], parts: frozenset
) -> GraphDocument:
    """Apply only some parts of a template (TODO N12)."""
    template = GraphDocument.from_dict(document["graph"])
    changes: dict[str, Any] = {}
    series = list(graph.series)
    if "series_styles" in parts and (styles := _template_styles(document)):
        series = [
            replace(view, style=styles[index % len(styles)]) for index, view in enumerate(series)
        ]
    if "view" in parts:
        transform_id = str(document.get("transform_id", "raw"))
        series = [
            replace(
                view,
                transform_id=transform_id,
                transform_parameters=dict(view.transform_parameters),
            )
            for view in series
        ]
        changes.update(
            renderer_id=template.renderer_id,
            view_transform_id=transform_id,
            renderer_config=template.renderer_config,
        )
    changes["series"] = tuple(series)
    axes = {"x_axis": graph.x_axis, "y_axis": graph.y_axis}
    for name in axes:
        source = getattr(template, name)
        axis = axes[name]
        if "axes" in parts:
            axis = replace(axis, **{field: getattr(source, field) for field in _AXIS_APPEARANCE})
        if "view" in parts:
            axis = replace(
                axis,
                log=source.log,
                minimum=source.minimum,
                maximum=source.maximum,
                auto_range=source.auto_range,
            )
        if "text" in parts:
            axis = replace(axis, label=source.label)
        axes[name] = axis
    changes.update(axes)
    if "axes" in parts:
        changes["box_axes"] = template.box_axes
    if "page" in parts:
        changes.update(
            typography=template.typography,
            legend=template.legend,
            background=template.background,
            background_scope=template.background_scope,
            width_px=template.width_px,
            height_px=template.height_px,
            width_in=template.width_in,
            height_in=template.height_in,
            dpi=template.dpi,
        )
    if "text" in parts:
        changes.update(title=template.title, description=template.description, notes=template.notes)
    if "annotations" in parts:
        changes["annotations"] = template.annotations
    return replace(graph, **changes)
