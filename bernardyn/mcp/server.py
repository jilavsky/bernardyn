"""Stdio MCP server for the five-tool Bernardyn recipe surface."""

from __future__ import annotations

import logging
import sys
from typing import Any

try:
    from mcp.server.fastmcp import FastMCP
except ImportError as exc:  # pragma: no cover - exercised in minimal installs
    raise ImportError(
        "Bernardyn MCP support requires the mcp 1.x SDK. Install with: pip install 'bernardyn[mcp]'"
    ) from exc

from bernardyn.mcp import tools

__all__ = [
    "bernardyn_create_plot",
    "bernardyn_describe_package",
    "bernardyn_export_plot",
    "bernardyn_inspect_data",
    "bernardyn_list_plot_recipes",
    "main",
    "mcp",
]

mcp = FastMCP(
    "bernardyn",
    instructions=(
        "Create portable Bernardyn scientific-plot packages through a small local tool surface. "
        "Start with bernardyn_inspect_data, then bernardyn_list_plot_recipes, and use "
        "bernardyn_create_plot for all graph creation. Several files go on one graph in the "
        "order given; for an ordered series (time, temperature) use series_preset 'rainbow', "
        "'turbo', 'spectral' or 'viridis'. The five tools are grouped as discovery "
        "(inspect/list), create, and package (describe/export). Inputs are read-only; outputs are "
        "confined to BERNARDYN_OUTPUT_ROOT or the temporary Bernardyn MCP cache."
    ),
)


@mcp.tool()
def bernardyn_inspect_data(path: str) -> dict[str, Any]:
    """Discovery: list one data file's scattering/result capabilities and warnings."""
    return tools.run_tool(tools.inspect_data, path)


@mcp.tool()
def bernardyn_list_plot_recipes() -> dict[str, Any]:
    """Discovery: list recipe IDs, tool groups, and concise guidance."""
    return tools.run_tool(tools.list_plot_recipes)


@mcp.tool()
def bernardyn_create_plot(
    recipe_id: str,
    input_paths: list[str] | None = None,
    result_path: str | None = None,
    internal_paths: list[str] | None = None,
    series_parameters: list[dict[str, float]] | None = None,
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
    """Create: write one portable package and matching 2-D preview image.

    Scattering recipes take input_paths (one graph, curves in the order given;
    labels sets their legend text). Result recipes take result_path, or
    result_paths to compare residuals/distributions across files.
    series_preset: 'color' (8 cycling colours), 'bw', or a continuous scale
    'rainbow', 'turbo', 'spectral', 'viridis' spanning first to last curve.
    show_legend: false hides the legend (useful for many curves).
    x_range/y_range: [min, max] in plotted units (Q in 1/angstrom); fixes the axis.
    q_units/error_fractions: for text data without a Q unit or uncertainty
    ('1/A', '1/nm'; 0.05 = 5 %), one value for all inputs or one per input.
    csv_output: also write the displayed data as CSV (csv_path in the reply).
    residual_panel: true draws residuals in a panel under the graph sharing its
    X axis; *_data_fit recipes then also add the file's residuals.
    """
    return tools.run_tool(
        tools.create_plot_artifact,
        recipe_id,
        input_paths=input_paths,
        result_path=result_path,
        internal_paths=internal_paths,
        series_parameters=series_parameters,
        output_name=output_name,
        image_format=image_format,
        title=title,
        width_px=width_px,
        height_px=height_px,
        dpi=dpi,
        overwrite=overwrite,
        result_paths=result_paths,
        labels=labels,
        series_preset=series_preset,
        show_legend=show_legend,
        x_range=x_range,
        y_range=y_range,
        q_units=q_units,
        error_fractions=error_fractions,
        csv_output=csv_output,
        residual_panel=residual_panel,
    )


@mcp.tool()
def bernardyn_describe_package(path: str) -> dict[str, Any]:
    """Package: inspect graphs, curve semantics and styles, recipes, and warnings without arrays."""
    return tools.run_tool(tools.describe_package, path)


@mcp.tool()
def bernardyn_export_plot(
    package_path: str,
    graph_id: str,
    output_name: str = "bernardyn-export",
    image_format: str = "png",
    width_px: int | None = None,
    height_px: int | None = None,
    dpi: int | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Package: render one stored 2-D graph to PNG, JPEG, TIFF, SVG or PDF.

    dpi alone keeps the stored page size and changes the pixel count (a
    sharper image of the same figure); width_px/height_px set the pixels.
    """
    return tools.run_tool(
        tools.export_plot,
        package_path,
        graph_id,
        output_name=output_name,
        image_format=image_format,
        width_px=width_px,
        height_px=height_px,
        dpi=dpi,
        overwrite=overwrite,
    )


def main() -> None:
    """Run over stdio; logging is deliberately routed only to stderr."""
    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr
    )
    mcp.run()


if __name__ == "__main__":  # pragma: no cover
    main()
