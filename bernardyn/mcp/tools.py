"""Five narrow MCP operations backed exclusively by Bernardyn's public API."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import asdict
from typing import Any

from bernardyn.api import (
    PlotRequest,
    Presentation,
    ResultInput,
    ScatteringInput,
    create_plot,
    render_2d_image,
)
from bernardyn.api import (
    inspect_data as _inspect_data,
)
from bernardyn.api import (
    list_recipes as _list_recipes,
)
from bernardyn.core.colorscales import SERIES_PRESETS
from bernardyn.core.controller import ApplicationController
from bernardyn.core.models import AxisSpec
from bernardyn.io.container import load_package
from bernardyn.mcp.paths import PathSecurityError, output_path, resolve_input

__all__ = [
    "IMAGE_FORMATS",
    "TOOL_GROUPS",
    "UnknownGraphError",
    "create_plot_artifact",
    "describe_package",
    "export_plot",
    "inspect_data",
    "list_plot_recipes",
    "run_tool",
    "tool_error",
]

log = logging.getLogger(__name__)

#: Output formats; svg and pdf are vector (2-D graphs).
IMAGE_FORMATS = frozenset({"png", "jpg", "jpeg", "tif", "tiff", "svg", "pdf"})

TOOL_GROUPS = {
    "discovery": ("bernardyn_inspect_data", "bernardyn_list_plot_recipes"),
    "create": ("bernardyn_create_plot",),
    "package": ("bernardyn_describe_package", "bernardyn_export_plot"),
}


class UnknownGraphError(ValueError):
    """A graph id that the package does not contain."""


def run_tool(operation: Callable[..., dict[str, Any]], *args, **kwargs) -> dict[str, Any]:
    """Run one tool and return its result with ``ok``, or an error reply.

    The functions in this module raise, as library functions should; the MCP
    server calls them through here so an agent always gets
    ``{"ok": false, "error": ..., "error_type": ..., "hint": ...}`` it can act
    on, never a bare exception.
    """
    try:
        result = operation(*args, **kwargs)
    except Exception as exc:  # every failure becomes a reply the agent can read
        return tool_error(exc)
    return {"ok": True, **result}


def tool_error(exc: BaseException) -> dict[str, Any]:
    """Describe *exc* as an MCP error reply with a hint for the next call."""
    message = str(exc.args[0]) if isinstance(exc, KeyError) and exc.args else str(exc)
    if isinstance(exc, PathSecurityError):
        hint = (
            "Inputs must lie under BERNARDYN_DATA_ROOT when it is set; output_name must be a "
            "simple file name (outputs go to BERNARDYN_OUTPUT_ROOT or the MCP cache)."
        )
    elif isinstance(exc, UnknownGraphError):
        hint = "Call bernardyn_describe_package to list the package's graph ids."
    elif isinstance(exc, FileExistsError):
        hint = "Pass overwrite=true, or choose another output_name."
    elif isinstance(exc, FileNotFoundError):
        hint = "Check the path; it must name an existing file readable by the server."
    elif isinstance(exc, PermissionError):
        hint = "The file or graph cannot be used as requested; see the error text."
    elif isinstance(exc, (ValueError, TypeError, KeyError)):
        hint = (
            "Check the arguments: call bernardyn_inspect_data for the file's capabilities and "
            "bernardyn_list_plot_recipes for recipe ids and their inputs."
        )
    else:
        log.exception("Unexpected error in a Bernardyn MCP tool")
        hint = "Unexpected error; the server log (stderr) has the details."
    return {"ok": False, "error": message, "error_type": type(exc).__name__, "hint": hint}


def inspect_data(path: str) -> dict[str, Any]:
    """Discovery group: list a file's scattering/result capabilities and warnings."""
    return _inspect_data(resolve_input(path))


def list_plot_recipes() -> dict[str, Any]:
    """Discovery group: list stable recipe IDs grouped by scattering/result use."""
    recipes = [asdict(item) for item in _list_recipes()]
    return {
        "tool_groups": TOOL_GROUPS,
        "recipes": recipes,
        "series_presets": SERIES_PRESETS,
        "guidance": (
            "Call bernardyn_inspect_data first; each saved result lists the recipes it supports. "
            "Use bernardyn_create_plot for all graph creation. Scattering recipes take "
            "input_paths (several files go on one graph, in the order given; labels sets their "
            "legend text). Result recipes take result_path, or result_paths to compare one "
            "curve kind (residuals, distributions) across files; data_fit recipes take one file. "
            "For an ordered series (time, temperature, concentration) pass the files in that "
            "order with series_preset 'rainbow', 'turbo', 'spectral' or 'viridis' so colour "
            "runs smoothly from first to last; 'color' cycles 8 distinct colours, 'bw' is black "
            "with varied line styles. Hide the legend for many curves. x_range/y_range are "
            "(min, max) in plotted units, e.g. Q in 1/angstrom."
        ),
    }


def create_plot_artifact(
    recipe_id: str,
    input_paths: list[str] | None = None,
    result_path: str | None = None,
    internal_paths: list[str] | None = None,
    series_parameters: list[Mapping[str, float]] | None = None,
    output_name: str = "bernardyn-plot",
    image_format: str = "png",
    title: str | None = None,
    width_px: int = 1600,
    height_px: int = 1000,
    dpi: int = 250,
    overwrite: bool = False,
    result_paths: list[str] | None = None,
    labels: list[str] | None = None,
    series_preset: str | None = None,
    show_legend: bool | None = None,
    x_range: list[float] | None = None,
    y_range: list[float] | None = None,
    q_units: list[str] | None = None,
    error_fractions: list[float] | None = None,
    csv_output: bool = False,
    residual_panel: bool | None = None,
) -> dict[str, Any]:
    """Create group: make one validated package plus PNG/JPEG/TIFF/SVG/PDF preview.

    ``q_units`` / ``error_fractions`` apply to text data that state no Q unit
    or uncertainty: one value for every input, or one per input.
    ``csv_output`` also writes the displayed data as CSV.

    ``output_name`` is a filename stem inside ``BERNARDYN_OUTPUT_ROOT`` (or
    the temporary Bernardyn MCP cache). It cannot address arbitrary paths.
    """
    recipe = next((item for item in _list_recipes() if item.id == recipe_id), None)
    if recipe is None:
        raise ValueError(f"unknown recipe {recipe_id!r}")
    extension = image_format.lower().lstrip(".")
    if extension not in IMAGE_FORMATS:
        raise ValueError("image_format must be png, jpg, jpeg, tif, tiff, svg, or pdf")
    package_path = output_path(output_name, ".bernardyn.h5")
    image_path = output_path(output_name, f".{extension}")
    if recipe.result_analysis is not None:
        if labels:
            raise ValueError("labels apply to scattering input_paths only")
        if (result_path is None) == (not result_paths):
            raise ValueError(f"{recipe_id} requires result_path or result_paths (not both)")
        results = tuple(
            ResultInput(resolve_input(path), recipe.result_analysis)
            for path in (result_paths or [result_path])
        )
        inputs = ()
    else:
        if not input_paths:
            raise ValueError(f"{recipe_id} requires one or more input_paths")
        internal = internal_paths or []
        if len(internal) > len(input_paths):
            raise ValueError("internal_paths cannot contain more items than input_paths")
        names = labels or []
        if len(names) > len(input_paths):
            raise ValueError("labels cannot contain more items than input_paths")
        units = _per_input(q_units, len(input_paths), "q_units", "1/A")
        fractions = _per_input(error_fractions, len(input_paths), "error_fractions", 0.05)
        inputs = tuple(
            ScatteringInput(
                resolve_input(path),
                internal_path=internal[index] if index < len(internal) else None,
                label=names[index] if index < len(names) else None,
                q_unit=units[index],
                error_fraction=float(fractions[index]),
            )
            for index, path in enumerate(input_paths)
        )
        results = ()
    request = PlotRequest(
        recipe_id=recipe_id,
        inputs=inputs,
        results=results,
        series_parameters=tuple(series_parameters or ()),
        presentation=Presentation(
            title=title,
            width_px=width_px,
            height_px=height_px,
            dpi=dpi,
            series_preset=series_preset,
            show_legend=show_legend,
            residual_panel=residual_panel,
            x_range=_axis_range("x_range", x_range),
            y_range=_axis_range("y_range", y_range),
        ),
        package_path=package_path,
        image_path=image_path,
        csv_path=output_path(output_name, ".csv") if csv_output else None,
        overwrite=overwrite,
    )
    created = create_plot(request)
    csv_paths = [str(item.path) for item in created.artifacts if item.kind == "csv"]
    return {
        "recipe": {"id": recipe.id, "version": recipe.version},
        "graph_id": created.graph.id,
        "package_path": str(created.package_path),
        "preview_path": str(image_path),
        **({"csv_path": csv_paths[0]} if csv_paths else {}),
        "diagnostics": asdict(created.diagnostics),
        "warnings": list(created.diagnostics.warnings),
    }


def describe_package(path: str) -> dict[str, Any]:
    """Package group: inspect graph/dataset semantics without returning arrays."""
    loaded = load_package(resolve_input(path))
    graphs = []
    for graph in loaded.workspace.graphs:
        series = []
        for view in graph.series:
            dataset = loaded.workspace.datasets[view.dataset_id]
            semantic = (
                {
                    "canonical_type": "generic_curve_v2",
                    "role": dataset.role.value,
                    "x_semantic": dataset.x_semantic,
                    "y_semantic": dataset.y_semantic,
                    "x_unit": dataset.x_unit,
                    "y_unit": dataset.y_unit,
                }
                if hasattr(dataset, "role")
                else {
                    "canonical_type": "scattering_curve_v1",
                    "q_unit": dataset.q_unit,
                    "intensity_unit": dataset.intensity_unit,
                }
            )
            series.append(
                {
                    "series_id": view.id,
                    "dataset_id": dataset.id,
                    "label": view.legend_label or dataset.label,
                    "transform_id": view.transform_id,
                    "visible": view.visible,
                    "color": "#{:02x}{:02x}{:02x}".format(*view.style.color[:3]),
                    "line_style": view.style.line_style,
                    "symbol": view.style.symbol,
                    "points": dataset.point_count,
                    **semantic,
                }
            )
        graphs.append(
            {
                "id": graph.id,
                "title": graph.title,
                "renderer_id": graph.renderer_id,
                "recipe": graph.renderer_config.get("recipe"),
                "x_axis": _describe_axis(graph.x_axis),
                "y_axis": _describe_axis(graph.y_axis),
                "legend_visible": graph.legend.visible,
                "series": series,
            }
        )
    return {
        "path": str(loaded.path),
        "workspace": {"id": loaded.workspace.id, "title": loaded.workspace.title},
        "graphs": graphs,
        "warnings": loaded.messages,
        "read_only_graph_ids": sorted(loaded.read_only_graphs),
    }


def export_plot(
    package_path: str,
    graph_id: str,
    output_name: str = "bernardyn-export",
    image_format: str = "png",
    width_px: int | None = None,
    height_px: int | None = None,
    dpi: int | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Package group: render one archived 2-D graph to an authorised output path."""
    extension = image_format.lower().lstrip(".")
    if extension not in IMAGE_FORMATS:
        raise ValueError("image_format must be png, jpg, jpeg, tif, tiff, svg, or pdf")
    destination = output_path(output_name, f".{extension}")
    if destination.exists() and not overwrite:
        raise FileExistsError(f"output already exists: {destination}")
    controller = ApplicationController()
    loaded = controller.open_package(resolve_input(package_path))
    try:
        graph = controller.workspace.graph(graph_id)
    except KeyError:
        known = ", ".join(graph.id for graph in controller.workspace.graphs) or "none"
        raise UnknownGraphError(f"package has no graph {graph_id!r} (graph ids: {known})") from None
    if graph.id in loaded.read_only_graphs:
        raise PermissionError("cannot export a graph whose canonical data failed validation")
    graph = graph.with_output_size(width_px=width_px, height_px=height_px, dpi=dpi)
    render_2d_image(graph, controller.snapshots.get(graph.id, {}), destination)
    return {
        "graph_id": graph.id,
        "path": str(destination),
        "width_px": graph.width_px,
        "height_px": graph.height_px,
        "dpi": graph.dpi,
        "warnings": loaded.messages,
    }


def _per_input(values: list | None, count: int, name: str, default) -> list:
    """None or empty: the default; one value: for every input; else one per input."""
    if not values:
        return [default] * count
    if len(values) == 1:
        return list(values) * count
    if len(values) != count:
        raise ValueError(f"{name} takes one value, or one per input ({count})")
    return list(values)


def _axis_range(name: str, value: list[float] | None) -> tuple[float, float] | None:
    if value is None:
        return None
    if len(value) != 2:
        raise ValueError(f"{name} must be [min, max]")
    return float(value[0]), float(value[1])


def _describe_axis(axis: AxisSpec) -> dict[str, Any]:
    described: dict[str, Any] = {"label": axis.label, "log": axis.log}
    if not axis.auto_range:
        described["range"] = [axis.minimum, axis.maximum]
    return described
