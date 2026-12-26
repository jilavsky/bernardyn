"""Public, widget-independent plot recipes for scripts and future integrations.

The facade owns recipe selection, source/result resolution, validation, native
package output, and optional offscreen 2-D rendering.  It deliberately does
not fit or modify scientific source files.
"""

from __future__ import annotations

import logging
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from bernardyn.core.colorscales import SERIES_PRESETS, apply_series_preset, series_groups
from bernardyn.core.controller import PALETTE, ApplicationController
from bernardyn.core.models import AxisSpec, Dataset, GenericCurve, GraphDocument, PlotSeries
from bernardyn.core.units import axis_label
from bernardyn.io.container import ensure_package_suffix
from bernardyn.io.curve_export import export_displayed_csv
from bernardyn.io.results import (
    ResultBundle,
    ResultDescriptor,
    available_curve_kinds,
    discover_results,
    load_result_bundle,
    load_result_curves,
)
from bernardyn.io.sources import ScatteringLocation, q_unit_scale
from bernardyn.template.graph_templates import apply_template, load_template

__all__ = [
    "IMAGE_SUFFIXES",
    "PlotArtifact",
    "PlotDiagnostics",
    "PlotRequest",
    "PlotResult",
    "PlotService",
    "Presentation",
    "RECIPES",
    "RecipeDescriptor",
    "ResultInput",
    "ScatteringInput",
    "create_plot",
    "inspect_data",
    "list_recipes",
    "render_2d_image",
]

log = logging.getLogger(__name__)

IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".tif", ".tiff", ".svg", ".pdf"})


@dataclass(frozen=True)
class ScatteringInput:
    """An exact scattering-curve selection, or a file's preferred primary curve."""

    path: Path
    internal_path: str | None = None
    adapter_id: str | None = None
    label: str | None = None
    #: Q unit assumed when the file states none (text data); TODO N10.
    q_unit: str = "1/A"
    #: Uncertainty used where the file has none (text data), as a fraction of I.
    error_fraction: float = 0.05

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", Path(self.path).expanduser().resolve())
        if q_unit_scale(self.q_unit) is None:
            raise ValueError(f"unsupported Q unit {self.q_unit!r} for {self.path.name}")
        if not (math.isfinite(self.error_fraction) and self.error_fraction > 0):
            raise ValueError(f"error_fraction must be positive for {self.path.name}")


@dataclass(frozen=True)
class ResultInput:
    """An exact public pyIrena result selection."""

    path: Path
    analysis: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", Path(self.path).expanduser().resolve())


@dataclass(frozen=True)
class Presentation:
    """Limited, recipe-safe appearance overrides.

    ``series_preset`` is a Graph ▸ Series presets choice (see
    ``SERIES_PRESETS``): ``color``, ``bw``, or a continuous scale such as
    ``rainbow`` that runs from the first to the last series.  ``x_range`` and
    ``y_range`` are (min, max) in the plotted axis units, e.g. Q in Å⁻¹ for
    I(Q); they fix the axis instead of autoscaling.  None keeps the default.

    Output size: text, line widths and symbols are points on the physical
    page.  ``dpi`` alone keeps the page (6.5 × 4.5 in by default) and changes
    the pixel count, so ``dpi=600`` gives a sharper image of the same figure.
    ``width_px``/``height_px`` set the pixels, and the page becomes
    ``pixels / dpi`` inches (text then looks smaller on a larger page).

    ``residual_panel=True`` draws residual curves in a panel under the graph
    sharing its X axis; on a ``*_data_fit`` recipe it also adds the file's
    residuals (PLAN step 2).
    """

    title: str | None = None
    width_px: int | None = None
    height_px: int | None = None
    dpi: int | None = None
    template_path: Path | None = None
    series_preset: str | None = None
    show_legend: bool | None = None
    x_range: tuple[float, float] | None = None
    y_range: tuple[float, float] | None = None
    residual_panel: bool | None = None

    def __post_init__(self) -> None:
        for name, value in (
            ("width_px", self.width_px),
            ("height_px", self.height_px),
            ("dpi", self.dpi),
        ):
            if value is not None and value <= 0:
                raise ValueError(f"{name} must be positive")
        if self.template_path is not None:
            object.__setattr__(
                self, "template_path", Path(self.template_path).expanduser().resolve()
            )
        if self.series_preset is not None and self.series_preset not in SERIES_PRESETS:
            raise ValueError(f"series_preset must be one of {', '.join(SERIES_PRESETS)}")
        for name in ("x_range", "y_range"):
            value = getattr(self, name)
            if value is None:
                continue
            low, high = (float(item) for item in value)
            if not low < high:
                raise ValueError(f"{name} must be (min, max) with min < max")
            object.__setattr__(self, name, (low, high))


@dataclass(frozen=True)
class PlotRequest:
    """A complete reproducible request to create one recipe graph.

    Source recipes use ``inputs``.  Saved-result recipes use ``result``, or
    ``results`` to compare one curve kind (residuals, distributions) across
    several files on one graph, one colour per file, as the GUI import does.
    A parameter row corresponds to the same-position scattering input, making
    parameters such as I0/Rg explicitly per series rather than inherited.
    """

    recipe_id: str
    inputs: tuple[ScatteringInput, ...] = ()
    result: ResultInput | None = None
    results: tuple[ResultInput, ...] = ()
    series_parameters: tuple[Mapping[str, float], ...] = ()
    presentation: Presentation = Presentation()
    package_path: Path | None = None
    image_path: Path | None = None
    overwrite: bool = False
    #: Displayed data as CSV (the GUI's Export displayed data as CSV); TODO N10.
    csv_path: Path | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "inputs", tuple(self.inputs))
        object.__setattr__(self, "results", tuple(self.results))
        object.__setattr__(
            self, "series_parameters", tuple(dict(row) for row in self.series_parameters)
        )
        if self.package_path is not None:
            object.__setattr__(self, "package_path", Path(self.package_path).expanduser().resolve())
        if self.image_path is not None:
            object.__setattr__(self, "image_path", Path(self.image_path).expanduser().resolve())
        if self.csv_path is not None:
            object.__setattr__(self, "csv_path", Path(self.csv_path).expanduser().resolve())


@dataclass(frozen=True)
class RecipeDescriptor:
    id: str
    name: str
    description: str
    transform_id: str | None = None
    result_analysis: str | None = None
    result_kind: str | None = None
    version: str = "1"


RECIPES = (
    RecipeDescriptor(
        "raw_iq", "Raw I(Q)", "Primary scattering curves in the General I(Q) view.", "raw"
    ),
    RecipeDescriptor(
        "guinier", "Guinier", "Primary scattering curves in the Guinier view.", "guinier"
    ),
    RecipeDescriptor(
        "guinier_rod",
        "Guinier rod",
        "Primary scattering curves in the Guinier rod view.",
        "guinier_rod",
    ),
    RecipeDescriptor(
        "guinier_sheet",
        "Guinier sheet",
        "Primary scattering curves in the Guinier sheet view.",
        "guinier_sheet",
    ),
    RecipeDescriptor("porod", "Porod", "Primary scattering curves in the Porod view.", "porod"),
    RecipeDescriptor("kratky", "Kratky", "Primary scattering curves in the Kratky view.", "kratky"),
    RecipeDescriptor(
        "dimensionless_kratky",
        "Dimensionless Kratky",
        "Primary scattering curves using explicit per-series I0 and Rg.",
        "dimensionless_kratky",
    ),
    RecipeDescriptor(
        "porod2",
        "Modified Porod 2",
        "Primary scattering curves in the modified Porod 2 view.",
        "porod2",
    ),
    RecipeDescriptor(
        "porod3",
        "Modified Porod 3",
        "Primary scattering curves in the modified Porod 3 view.",
        "porod3",
    ),
    RecipeDescriptor("zimm", "Zimm", "Primary scattering curves in the Zimm view.", "zimm"),
    RecipeDescriptor(
        "debye_bueche",
        "Debye–Bueche",
        "Primary scattering curves in the Debye–Bueche view.",
        "debye_bueche",
    ),
    RecipeDescriptor(
        "unified_fit_data_fit",
        "Unified Fit data + fit",
        "Saved Unified Fit measured I(Q) and fit.",
        result_analysis="unified_fit",
        result_kind="data_fit",
    ),
    RecipeDescriptor(
        "unified_fit_residuals",
        "Unified Fit residuals",
        "Saved Unified Fit normalised residuals.",
        result_analysis="unified_fit",
        result_kind="residuals",
    ),
    RecipeDescriptor(
        "size_distribution_data_fit",
        "Size Distribution data + fit",
        "Saved Size Distribution I(Q) and fit.",
        result_analysis="size_distribution",
        result_kind="data_fit",
    ),
    RecipeDescriptor(
        "size_distribution_residuals",
        "Size Distribution residuals",
        "Saved Size Distribution residuals.",
        result_analysis="size_distribution",
        result_kind="residuals",
    ),
    RecipeDescriptor(
        "size_distribution_volume_distribution",
        "Size Distribution volume distribution",
        "Saved volume-fraction density P(r).",
        result_analysis="size_distribution",
        result_kind="volume_distribution",
    ),
    RecipeDescriptor(
        "size_distribution_number_distribution",
        "Size Distribution number distribution",
        "Saved number distribution.",
        result_analysis="size_distribution",
        result_kind="number_distribution",
    ),
    RecipeDescriptor(
        "size_distribution_surface_distribution",
        "Size Distribution surface distribution",
        "Saved surface distribution.",
        result_analysis="size_distribution",
        result_kind="surface_distribution",
    ),
    RecipeDescriptor(
        "size_distribution_cumulative_volume_distribution",
        "Size Distribution cumulative volume distribution",
        "Saved cumulative volume distribution.",
        result_analysis="size_distribution",
        result_kind="cumulative_volume_distribution",
    ),
    RecipeDescriptor(
        "size_distribution_cumulative_number_distribution",
        "Size Distribution cumulative number distribution",
        "Saved cumulative number distribution.",
        result_analysis="size_distribution",
        result_kind="cumulative_number_distribution",
    ),
    RecipeDescriptor(
        "size_distribution_cumulative_surface_distribution",
        "Size Distribution cumulative surface distribution",
        "Saved cumulative surface distribution.",
        result_analysis="size_distribution",
        result_kind="cumulative_surface_distribution",
    ),
    RecipeDescriptor(
        "modeling_data_fit",
        "Modeling curves",
        "The file's primary measured I(Q), when present, with saved total and population model I(Q).",
        result_analysis="modeling",
        result_kind="data_fit",
    ),
    RecipeDescriptor(
        "modeling_residuals",
        "Modeling residuals",
        "Saved Modeling normalised residuals (pyIrena files that store them).",
        result_analysis="modeling",
        result_kind="residuals",
    ),
    RecipeDescriptor(
        "modeling_volume_distribution",
        "Modeling volume distributions",
        "Saved volume-fraction density of each Modeling population.",
        result_analysis="modeling",
        result_kind="volume_distribution",
    ),
    RecipeDescriptor(
        "modeling_number_distribution",
        "Modeling number distributions",
        "Saved number distribution of each Modeling population, in 1/(cm³·Å).",
        result_analysis="modeling",
        result_kind="number_distribution",
    ),
    RecipeDescriptor(
        "simple_fits_data_fit",
        "Simple Fits data + fit",
        "Saved Simple Fits I(Q) curves.",
        result_analysis="simple_fits",
        result_kind="data_fit",
    ),
    RecipeDescriptor(
        "simple_fits_residuals",
        "Simple Fits residuals",
        "Saved Simple Fits residuals.",
        result_analysis="simple_fits",
        result_kind="residuals",
    ),
    RecipeDescriptor(
        "waxs_peakfit_data_fit",
        "WAXS Peak Fit curves",
        "Saved data, fit, background and peaks.",
        result_analysis="waxs_peakfit",
        result_kind="data_fit",
    ),
    RecipeDescriptor(
        "waxs_peakfit_residuals",
        "WAXS Peak Fit residuals",
        "Saved WAXS residuals.",
        result_analysis="waxs_peakfit",
        result_kind="residuals",
    ),
    RecipeDescriptor(
        "carbon_fit_data_fit",
        "Carbon fitting curves",
        "Saved data, fit and component I(Q).",
        result_analysis="carbon_fit",
        result_kind="data_fit",
    ),
    RecipeDescriptor(
        "carbon_fit_residuals",
        "Carbon fitting residuals",
        "Saved Carbon fitting residuals.",
        result_analysis="carbon_fit",
        result_kind="residuals",
    ),
)


@dataclass(frozen=True)
class PlotArtifact:
    kind: str
    path: Path


@dataclass(frozen=True)
class PlotDiagnostics:
    graph_id: str
    loaded_points: int
    plotted_points: int
    masked_points: int
    quantities: tuple[str, ...]
    warnings: tuple[str, ...]
    width_px: int
    height_px: int
    dpi: int


@dataclass
class PlotResult:
    """Created graph state plus stable artifact references and diagnostics."""

    controller: ApplicationController
    graph: GraphDocument
    artifacts: tuple[PlotArtifact, ...]
    diagnostics: PlotDiagnostics

    @property
    def package_path(self) -> Path | None:
        return next((item.path for item in self.artifacts if item.kind == "package"), None)


def list_recipes() -> tuple[RecipeDescriptor, ...]:
    """Return the descriptors of every registered plot recipe."""
    return RECIPES


def inspect_data(path: str | Path) -> dict[str, object]:
    """Inspect supported scattering and saved-result choices without loading curves."""
    controller = ApplicationController()
    source = Path(path).expanduser().resolve()
    warnings: list[str] = []
    try:
        locations = controller.sources.discover_path(source)
    except Exception as exc:
        log.debug("Scattering discovery failed for %s", path, exc_info=True)
        locations = []
        warnings.append(f"scattering discovery: {exc}")
    try:
        results = discover_results(source)
    except Exception as exc:
        log.debug("Result discovery failed for %s", path, exc_info=True)
        results = []
        warnings.append(f"result discovery: {exc}")
    return {
        "path": str(source),
        "scattering": tuple(
            {
                "id": item.id,
                "adapter_id": item.adapter_id,
                "internal_path": item.internal_path,
                "display_name": item.display_name,
                "variant": item.variant,
            }
            for item in locations
        ),
        "results": tuple(_describe_result(item, warnings) for item in results),
        "warnings": tuple(warnings),
    }


def _describe_result(descriptor: ResultDescriptor, warnings: list[str]) -> dict[str, object]:
    """Name a saved result's stored curve kinds and the recipes that can plot it."""
    try:
        kinds = ("data_fit", *available_curve_kinds(descriptor))
    except Exception as exc:
        log.debug("%s curve discovery failed", descriptor.analysis, exc_info=True)
        warnings.append(f"{descriptor.analysis} curve discovery: {exc}")
        kinds = ("data_fit",)
    return {
        "analysis": descriptor.analysis,
        "title": descriptor.title,
        "curve_kinds": kinds,
        "recipes": tuple(
            recipe.id
            for recipe in RECIPES
            if recipe.result_analysis == descriptor.analysis and recipe.result_kind in kinds
        ),
    }


class PlotService:
    """Create validated graph recipes without constructing a main window."""

    def create_plot(self, request: PlotRequest) -> PlotResult:
        recipe = _recipe(request.recipe_id)
        self._validate_request(request, recipe)
        controller = ApplicationController()
        graph = controller.workspace.graphs[0]
        if recipe.transform_id is not None:
            graph = self._create_scattering_graph(controller, graph, recipe, request)
        else:
            graph = self._create_result_graph(controller, graph, recipe, request)
        graph = self._apply_presentation(controller, graph, recipe, request.presentation)
        artifacts = self._write_artifacts(controller, graph, request)
        snapshots = controller.snapshots[graph.id]
        loaded = sum(
            _point_count(controller.workspace.datasets[view.dataset_id]) for view in graph.series
        )
        plotted = sum(len(snapshot.x) for snapshot in snapshots.values())
        diagnostics = PlotDiagnostics(
            graph_id=graph.id,
            loaded_points=loaded,
            plotted_points=plotted,
            masked_points=loaded - plotted,
            quantities=tuple(
                f"{axis_label(snapshot.y_label, snapshot.y_unit)} vs "
                f"{axis_label(snapshot.x_label, snapshot.x_unit)}"
                for snapshot in snapshots.values()
            ),
            warnings=tuple(controller.graph_warnings(graph.id)),
            width_px=graph.width_px,
            height_px=graph.height_px,
            dpi=graph.dpi,
        )
        return PlotResult(
            controller=controller, graph=graph, artifacts=artifacts, diagnostics=diagnostics
        )

    def _validate_request(self, request: PlotRequest, recipe: RecipeDescriptor) -> None:
        if recipe.transform_id is not None:
            if not request.inputs or request.result is not None or request.results:
                raise ValueError(f"{recipe.id} requires one or more scattering inputs")
            if request.series_parameters and len(request.series_parameters) != len(request.inputs):
                raise ValueError("series_parameters must contain one row per scattering input")
        else:
            selections = _result_selections(request)
            if not selections or request.inputs or (request.result is not None and request.results):
                raise ValueError(
                    f"{recipe.id} requires saved result input (result or results, not both)"
                )
            if recipe.result_kind == "data_fit" and len(selections) > 1:
                raise ValueError(f"{recipe.id} takes one result file; create one graph per file")
            if any(item.analysis != recipe.result_analysis for item in selections):
                raise ValueError(f"{recipe.id} requires {recipe.result_analysis!r} results")
        destinations = [
            item
            for item in (
                ensure_package_suffix(request.package_path)
                if request.package_path is not None
                else None,
                request.image_path,
                request.csv_path,
            )
            if item is not None
        ]
        if not destinations:
            raise ValueError("request a package_path, image_path or csv_path")
        if request.csv_path is not None and request.csv_path.suffix.lower() != ".csv":
            raise ValueError("csv_path must end in .csv")
        # Checked before anything is written, so a bad image path cannot leave
        # a package behind without its requested image.
        if (
            request.image_path is not None
            and request.image_path.suffix.lower() not in IMAGE_SUFFIXES
        ):
            raise ValueError("image_path must end in .png, .jpg, .jpeg, .tif, .tiff, .svg, or .pdf")
        for destination in destinations:
            if destination.exists() and not request.overwrite:
                raise FileExistsError(f"output already exists: {destination}")

    def _create_scattering_graph(
        self,
        controller: ApplicationController,
        graph: GraphDocument,
        recipe: RecipeDescriptor,
        request: PlotRequest,
    ) -> GraphDocument:
        controller.set_transform(graph.id, recipe.transform_id or "raw")
        graph = replace(controller.workspace.graph(graph.id), title=recipe.name)
        controller.update_graph(graph)
        datasets = tuple(
            self._load_scattering(controller, selection) for selection in request.inputs
        )
        # Without explicit rows each dataset falls back to its own metadata
        # (e.g. I0/Rg), never to another sample's values.
        controller.add_datasets(
            datasets, graph_id=graph.id, transform_parameters=request.series_parameters or None
        )
        return controller.workspace.graph(graph.id)

    def _load_scattering(
        self, controller: ApplicationController, selection: ScatteringInput
    ) -> Dataset:
        locations = controller.sources.discover_path(selection.path)
        chosen: list[ScatteringLocation]
        if selection.internal_path is None:
            chosen = controller.sources.select_preferred_locations(locations)
        else:
            chosen = [item for item in locations if item.internal_path == selection.internal_path]
        if selection.adapter_id is not None:
            chosen = [item for item in chosen if item.adapter_id == selection.adapter_id]
        if len(chosen) != 1:
            raise ValueError(
                f"selection {selection.path.name!r} did not resolve to exactly one scattering curve"
            )
        dataset = controller.sources.load_location(
            chosen[0], q_unit=selection.q_unit, error_fraction=selection.error_fraction
        ).to_dataset()
        return replace(dataset, label=selection.label) if selection.label else dataset

    def _create_result_graph(
        self,
        controller: ApplicationController,
        graph: GraphDocument,
        recipe: RecipeDescriptor,
        request: PlotRequest,
    ) -> GraphDocument:
        selections = _result_selections(request)
        descriptor = _result_descriptor(selections[0])
        if recipe.result_kind == "data_fit":
            bundle: ResultBundle = load_result_bundle(descriptor)
            has_measured = bundle.records[0].metadata["bernardyn_result"]["role"] == "measured"
            styles = tuple(
                replace(style, color=PALETTE[max(0, index - int(has_measured)) % len(PALETTE)])
                for index, style in enumerate(bundle.styles)
            )
            controller.update_graph(
                replace(
                    graph,
                    title=f"{bundle.descriptor.title} curves",
                    x_axis=replace(graph.x_axis, log=descriptor.analysis != "waxs_peakfit"),
                    y_axis=replace(graph.y_axis, log=descriptor.analysis != "waxs_peakfit"),
                )
            )
            controller.add_datasets(
                tuple(record.to_dataset() for record in bundle.records),
                graph_id=graph.id,
                series_styles=styles,
            )
            if request.presentation.residual_panel:
                residuals = load_result_curves(descriptor, "residuals")
                if not residuals:
                    raise ValueError(
                        f"residual_panel: {descriptor.path.name} stores no "
                        f"{bundle.descriptor.title} residuals"
                    )
                controller.add_datasets(tuple(item.curve for item in residuals), graph_id=graph.id)
            return controller.workspace.graph(graph.id)
        # Tagged with each file's position so one file keeps one colour.
        tagged = []
        for file_index, selection in enumerate(selections):
            found = load_result_curves(_result_descriptor(selection), recipe.result_kind or "")
            if not found:
                raise ValueError(f"{recipe.name} found no stored curves in {selection.path.name}")
            tagged.extend((file_index, item) for item in found)
        bundles = tuple(item for _, item in tagged)
        bundle = bundles[0]
        graph = replace(
            graph,
            title=bundle.graph_title,
            x_axis=AxisSpec(
                label=axis_label(bundle.curve.x_label, bundle.curve.x_unit), log=bundle.x_log
            ),
            y_axis=AxisSpec(
                label=axis_label(bundle.curve.y_label, bundle.curve.y_unit), log=bundle.y_log
            ),
        )
        controller.update_graph(graph)
        # One curve per file: colour by file.  Several per file (Modeling
        # populations): colour each curve so they stay distinguishable.
        by_file = len({file_index for file_index, _ in tagged}) == len(tagged)
        controller.add_datasets(
            tuple(item.curve for item in bundles),
            graph_id=graph.id,
            series_styles=tuple(
                replace(
                    item.style, color=PALETTE[(file_index if by_file else index) % len(PALETTE)]
                )
                for index, (file_index, item) in enumerate(tagged)
            ),
        )
        return controller.workspace.graph(graph.id)

    def _apply_presentation(
        self,
        controller: ApplicationController,
        graph: GraphDocument,
        recipe: RecipeDescriptor,
        presentation: Presentation,
    ) -> GraphDocument:
        template_identity: dict[str, str | int] | None = None
        if presentation.template_path is not None:
            template = load_template(presentation.template_path)
            template_transform = str(template.get("transform_id", "raw"))
            if template_transform != graph.view_transform_id:
                raise ValueError(
                    "template scientific view must match the recipe; templates cannot change data meaning"
                )
            graph = apply_template(graph, template)
            template_identity = {
                "name": str(template.get("name", presentation.template_path.stem)),
                "schema_version": int(template.get("schema_version", 0)),
            }
        if presentation.series_preset is not None:
            graph = graph.replace_series(
                apply_series_preset(
                    graph.series,
                    presentation.series_preset,
                    PALETTE,
                    series_groups(graph.series, controller.workspace.datasets),
                )
            )
        if presentation.show_legend is not None:
            graph = replace(graph, legend=replace(graph.legend, visible=presentation.show_legend))
        if presentation.residual_panel is not None:
            graph = replace(
                graph,
                residual_panel=replace(graph.residual_panel, visible=presentation.residual_panel),
            )
        for name, value in (("x_axis", presentation.x_range), ("y_axis", presentation.y_range)):
            if value is None:
                continue
            axis = getattr(graph, name)
            if axis.log and value[0] <= 0:
                raise ValueError(f"{name} is logarithmic; its range must be positive")
            graph = replace(
                graph, **{name: replace(axis, minimum=value[0], maximum=value[1], auto_range=False)}
            )
        graph = graph.with_output_size(
            width_px=presentation.width_px,
            height_px=presentation.height_px,
            dpi=presentation.dpi,
        )
        graph = replace(
            graph,
            title=presentation.title or graph.title,
            renderer_config={
                **graph.renderer_config,
                "recipe": {"id": recipe.id, "version": recipe.version},
                **({"template": template_identity} if template_identity is not None else {}),
            },
        )
        controller.update_graph(graph, recompute=True)
        return controller.workspace.graph(graph.id)

    def _write_artifacts(
        self, controller: ApplicationController, graph: GraphDocument, request: PlotRequest
    ) -> tuple[PlotArtifact, ...]:
        artifacts: list[PlotArtifact] = []
        if request.package_path is not None:
            destination = ensure_package_suffix(request.package_path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            artifacts.append(
                PlotArtifact("package", controller.save(destination, graph_ids=(graph.id,)))
            )
        if request.image_path is not None:
            destination = request.image_path
            destination.parent.mkdir(parents=True, exist_ok=True)
            render_2d_image(graph, controller.snapshots[graph.id], destination)
            artifacts.append(PlotArtifact("image", destination))
        if request.csv_path is not None:
            destination = request.csv_path
            destination.parent.mkdir(parents=True, exist_ok=True)
            export_displayed_csv(
                destination,
                graph,
                controller.snapshots[graph.id],
                uncertainty_notes=controller.estimated_uncertainty_notes(graph.id),
            )
            artifacts.append(PlotArtifact("csv", destination))
        return tuple(artifacts)


def create_plot(request: PlotRequest) -> PlotResult:
    """Create one reproducible plot request through the default service."""
    return PlotService().create_plot(request)


def render_2d_image(
    graph: GraphDocument, snapshots: Mapping[str, PlotSeries], destination: str | Path
) -> Path:
    """Render one 2-D graph offscreen without creating a Bernardyn main window."""
    if graph.renderer_id != "plot2d":
        raise ValueError("headless image output currently supports only 2-D graphs")
    from bernardyn.gui._qt import QApplication
    from bernardyn.renderers.plot2d import Plot2DWidget

    if QApplication.instance() is None:
        # The offscreen platform is chosen only for the application created
        # here, and the variable is restored at once: left set, it would be
        # inherited by child processes, and a Bernardyn or pyIrena GUI
        # started from the same process tree would have no window (L19).
        previous = os.environ.get("QT_QPA_PLATFORM")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            QApplication(["bernardyn-headless"])
        finally:
            if previous is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = previous
    # Laid out in points at the graph's physical size and settled (painted
    # until axis widths and tick labels stop changing) before export.
    widget = Plot2DWidget(output_layout=True)
    try:
        widget.render_graph(graph, snapshots)
        return widget.save_image(destination)
    finally:
        widget.close()
        widget.deleteLater()


def _recipe(recipe_id: str) -> RecipeDescriptor:
    for recipe in RECIPES:
        if recipe.id == recipe_id:
            return recipe
    raise ValueError(f"unknown recipe {recipe_id!r}")


def _result_selections(request: PlotRequest) -> tuple[ResultInput, ...]:
    return request.results or ((request.result,) if request.result is not None else ())


def _result_descriptor(selection: ResultInput) -> ResultDescriptor:
    for descriptor in discover_results(selection.path):
        if descriptor.analysis == selection.analysis:
            return descriptor
    raise ValueError(f"{selection.analysis!r} result is not available in {selection.path.name}")


def _point_count(dataset: Dataset | GenericCurve) -> int:
    return dataset.point_count
