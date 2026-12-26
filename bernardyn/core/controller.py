"""Qt-independent application controller for workspaces and graph packages."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

from bernardyn.core.compatibility import (
    in_residual_panel,
    incompatibility,
    replacement_incompatibility,
)
from bernardyn.core.models import (
    ESTIMATED_UNCERTAINTY_KINDS,
    UNCERTAINTY_MEASURED,
    UNCERTAINTY_PARTLY_ESTIMATED,
    CurveRole,
    Dataset,
    GenericCurve,
    GraphDocument,
    PlotSeries,
    SeriesStyle,
    SeriesView,
    Workspace,
    new_id,
)
from bernardyn.core.transforms import (
    TransformRegistry,
    builtin_transforms,
    resolve_series,
    snapshot_is_current,
)
from bernardyn.core.units import axis_label, format_unit, units_equivalent
from bernardyn.io.container import LoadedPackage, import_graphs, load_package, save_package
from bernardyn.io.sources import ScatteringLocation, SourceRegistry, builtin_sources

__all__ = [
    "ApplicationController",
    "ViewParameter",
    "PALETTE",
    "READ_ONLY_MESSAGE",
    "RECOMPUTE_HINT",
    "curve_axis_hint",
    "describe_uncertainty",
    "metadata_parameter",
]

PALETTE = (
    (31, 119, 180, 255),
    (214, 39, 40, 255),
    (44, 160, 44, 255),
    (148, 103, 189, 255),
    (255, 127, 14, 255),
    (23, 190, 207, 255),
    (140, 86, 75, 255),
    (227, 119, 194, 255),
)

# Stands in for "default scattering units" when a graph has no data yet, so
# an empty graph is labelled as q [Å⁻¹] / Intensity [cm⁻¹] in every view.
_NOMINAL_DATASET = Dataset(q=[1.0], intensity=[1.0], label="nominal")


@dataclass(frozen=True)
class ViewParameter:
    """One view parameter of a series, as shown in the inspector (TODO N07)."""

    id: str
    label: str
    value: float | None
    unit: str
    origin: str


def metadata_parameter(dataset: Dataset | GenericCurve, key: str) -> float | None:
    """Return a transform parameter stored at the top level of a dataset's metadata.

    Only top-level keys count (case-insensitive), which is where loaders put
    values meant for this purpose, e.g. pyIrena Simple Fits Guinier I0/Rg.
    Nested metadata (file attributes, multi-level fit results) is ignored, so
    a level-2 Rg is never picked up silently.
    """
    for name, value in dataset.metadata.items():
        if str(name).lower() == key.lower() and not isinstance(value, (Mapping, list, tuple)):
            try:
                number = float(value)
            except (TypeError, ValueError):
                return None
            # A failed fit can store NaN; treat it as missing so the user is
            # asked instead of every point becoming non-finite (review M20).
            return number if math.isfinite(number) else None
    return None


def describe_uncertainty(dataset: Dataset | GenericCurve) -> str:
    """One line saying where a curve's Y uncertainty came from."""
    if isinstance(dataset, GenericCurve):
        if dataset.dy is None:
            return "No uncertainty"
        return f"Uncertainty: {(dataset.uncertainty_kind or 'not recorded').replace('_', ' ')}"
    if dataset.uncertainty is None:
        return "No uncertainty"
    kind = dataset.uncertainty_kind
    fraction = dataset.metadata.get("error_fraction")
    rule = (
        f"{float(fraction) * 100:g}% of I"
        if isinstance(fraction, (int, float))
        else "a fraction of I"
    )
    if kind == UNCERTAINTY_MEASURED:
        return "Uncertainty: measured (from the source file)"
    if kind == UNCERTAINTY_PARTLY_ESTIMATED:
        count = dataset.metadata.get("uncertainties_synthesized", "some")
        return f"Uncertainty: partly estimated ({count} points set to {rule}, not measured)"
    if kind in ESTIMATED_UNCERTAINTY_KINDS:
        return f"Uncertainty: estimated as {rule}, not measured"
    return "Uncertainty: source not recorded"


RECOMPUTE_HINT = "Use Graph → Recompute with current version first."
READ_ONLY_MESSAGE = "this graph is read-only because its canonical data are invalid"


def curve_axis_hint(curve: GenericCurve) -> tuple[bool, bool]:
    """Logarithmic (X, Y) axes that suit a typed curve on an empty graph.

    Result loaders store the hint in ``metadata["bernardyn_result"]["axis_log"]``.
    Curves without it (older packages, plugins) fall back to their role: a
    residual is plotted against log q with a linear Y, so its negative values
    are kept; a distribution uses linear axes.
    """
    result = curve.metadata.get("bernardyn_result")
    hint = result.get("axis_log") if isinstance(result, Mapping) else None
    if isinstance(hint, (list, tuple)) and len(hint) == 2:
        return bool(hint[0]), bool(hint[1])
    if curve.role is CurveRole.RESIDUAL:
        return True, False
    return False, False


def _curve_units(dataset: Dataset | GenericCurve) -> tuple[str, str]:
    if isinstance(dataset, GenericCurve):
        return dataset.x_unit, dataset.y_unit
    return dataset.q_unit, dataset.intensity_unit


class ApplicationController:
    def __init__(
        self,
        *,
        transforms: TransformRegistry | None = None,
        sources: SourceRegistry | None = None,
    ) -> None:
        self.transforms = transforms or builtin_transforms()
        self.sources = sources or builtin_sources()
        self.workspace = Workspace()
        self.snapshots: dict[str, dict[str, PlotSeries]] = {}
        self.previews: dict[str, bytes] = {}
        self.renderer_data: dict[str, dict[str, Any]] = {}
        self.read_only_graphs: set[str] = set()
        self.preview_only_graphs: set[str] = set()
        self._graph_warnings: dict[str, list[str]] = {}
        self.package_path: Path | None = None
        self.warnings: list[str] = []
        self.workspace_generation = 0
        self.new_graph()
        # The starting graph is not a user edit: an untouched window is saved.
        self.workspace.dirty = False

    def new_workspace(self, title: str = "Untitled workspace") -> None:
        self.workspace_generation += 1
        self.workspace = Workspace(title=title)
        self.snapshots.clear()
        self.previews.clear()
        self.renderer_data.clear()
        self.read_only_graphs.clear()
        self.preview_only_graphs.clear()
        self._graph_warnings.clear()
        self.package_path = None
        self.warnings.clear()
        self.new_graph()
        self.workspace.dirty = False

    def next_default_title(self) -> str:
        """Return "Scattering plot N", one more than the highest N in use.

        Counting graphs instead would repeat a title after a graph is closed.
        """
        used = [
            int(match.group(1))
            for graph in self.workspace.graphs
            if (match := re.fullmatch(r"Scattering plot (\d+)", graph.title))
        ]
        return f"Scattering plot {max(used, default=0) + 1}"

    def new_graph(self, renderer_id: str = "plot2d", title: str | None = None) -> GraphDocument:
        graph = GraphDocument(
            title=title or self.next_default_title(),
            renderer_id=renderer_id,
            renderer_config={
                "mode": "surface" if renderer_id == "opengl_surface" else "waterfall",
                "renderer_version": "1.0",
                "spacing": 1.0,
                "normalization": "none",
                "surface_samples": 512,
                "series_axis_key": "",
                "series_positions": {},
                "projection": "perspective",
                "show_grid": True,
                "camera": {"distance": 40.0, "elevation": 25.0, "azimuth": -45.0},
            }
            if renderer_id.startswith("opengl")
            # 2-D 1.1: output is laid out at the physical size, fonts in points.
            else {"renderer_version": "1.1"},
        )
        self.workspace.add_graph(graph)
        self.snapshots[graph.id] = {}
        return graph

    def close_graph(self, graph_id: str) -> None:
        position = next(
            (index for index, graph in enumerate(self.workspace.graphs) if graph.id == graph_id), 0
        )
        was_active = self.workspace.active_graph_id == graph_id
        self.workspace.graphs = [graph for graph in self.workspace.graphs if graph.id != graph_id]
        self.snapshots.pop(graph_id, None)
        self.previews.pop(graph_id, None)
        self.renderer_data.pop(graph_id, None)
        self.read_only_graphs.discard(graph_id)
        self.preview_only_graphs.discard(graph_id)
        self._graph_warnings.pop(graph_id, None)
        if not self.workspace.graphs:
            self.new_graph()
        elif was_active or self.workspace.active_graph_id is None:
            # Activate the neighbour that took the closed tab's place.
            self.workspace.active_graph_id = self.workspace.graphs[
                min(position, len(self.workspace.graphs) - 1)
            ].id
        self.workspace.dirty = True

    def duplicate_graph(self, graph_id: str) -> GraphDocument:
        """Copy a graph and its resolved snapshots, sharing the same catalog data.

        Series and annotations get new IDs so the copy can be edited
        independently; no data are reread or recomputed.
        """
        source = self.workspace.graph(graph_id)
        series_ids = {view.id: new_id() for view in source.series}
        config = dict(source.renderer_config)
        if isinstance(config.get("series_positions"), Mapping):
            config["series_positions"] = {
                series_ids.get(key, key): value for key, value in config["series_positions"].items()
            }
        copy = replace(
            source,
            id=new_id(),
            title=f"{source.title} (copy)",
            series=tuple(replace(view, id=series_ids[view.id]) for view in source.series),
            annotations=tuple(replace(item, id=new_id()) for item in source.annotations),
            renderer_config=config,
        )
        self.workspace.add_graph(copy)
        self.snapshots[copy.id] = {
            series_ids[old]: replace(snapshot, series_id=series_ids[old])
            for old, snapshot in self.snapshots.get(graph_id, {}).items()
            if old in series_ids
        }
        if graph_id in self.renderer_data:
            self.renderer_data[copy.id] = dict(self.renderer_data[graph_id])
        if graph_id in self.read_only_graphs:
            self.read_only_graphs.add(copy.id)
        if graph_id in self.preview_only_graphs:
            self.preview_only_graphs.add(copy.id)
            if graph_id in self.previews:
                self.previews[copy.id] = self.previews[graph_id]
        self._graph_warnings[copy.id] = list(self._graph_warnings.get(graph_id, []))
        return copy

    def unused_dataset_ids(self) -> list[str]:
        """Catalog datasets that no graph plots, in catalog order."""
        used = {view.dataset_id for graph in self.workspace.graphs for view in graph.series}
        return [dataset_id for dataset_id in self.workspace.datasets if dataset_id not in used]

    def remove_unused_datasets(self) -> int:
        """Drop unreferenced datasets from the workspace catalog.

        Source files are never touched; the data can be loaded again.
        """
        unused = self.unused_dataset_ids()
        for dataset_id in unused:
            del self.workspace.datasets[dataset_id]
        if unused:
            self.workspace.dirty = True
        return len(unused)

    def _default_parameters(
        self, dataset: Dataset | GenericCurve, transform_id: str
    ) -> dict[str, float]:
        """Resolve only parameters carried by this dataset's own metadata."""
        if isinstance(dataset, GenericCurve):
            if transform_id != "raw":
                raise ValueError("generic curves support only the raw view")
            return {}
        transform = self.transforms.get(transform_id)
        values: dict[str, float] = {}
        for parameter in transform.parameters:
            value = metadata_parameter(dataset, parameter.id)
            if value is not None:
                values[parameter.id] = value
        return values

    def axis_labels(
        self, transform_id: str, dataset: Dataset | GenericCurve | None = None
    ) -> tuple[str, str]:
        """Return X/Y axis labels, with units, for one view of one curve.

        Without a curve the default scattering units are assumed.  Generic
        curves always describe themselves.
        """
        if isinstance(dataset, GenericCurve):
            return axis_label(dataset.x_label, dataset.x_unit), axis_label(
                dataset.y_label, dataset.y_unit
            )
        transform = self.transforms.get(transform_id)
        source = dataset if dataset is not None else _NOMINAL_DATASET
        # Plugin transforms need not provide unit formulas; show them unitless.
        x_unit = getattr(transform, "x_unit_formula", None)
        y_unit = getattr(transform, "y_unit_formula", None)
        return (
            axis_label(transform.default_x_label, x_unit(source) if callable(x_unit) else ""),
            axis_label(transform.default_y_label, y_unit(source) if callable(y_unit) else ""),
        )

    def _has_automatic_labels(self, graph: GraphDocument) -> bool:
        """Whether an empty graph still carries labels Bernardyn generated.

        Only such labels are replaced by the first curve's own quantities;
        a label the user typed is never overwritten by adding data.
        """
        try:
            transform = self.transforms.get(graph.view_transform_id)
        except KeyError:
            return False
        automatic = {
            self.axis_labels(graph.view_transform_id),
            # Labels written by releases before units were added to views.
            (transform.default_x_label, transform.default_y_label),
        }
        return (graph.x_axis.label, graph.y_axis.label) in automatic

    def add_dataset(
        self,
        dataset: Dataset | GenericCurve,
        *,
        graph_id: str | None = None,
        transform_parameters: Mapping[str, float] | None = None,
    ) -> SeriesView:
        """Atomically add a dataset and its resolved view to a graph."""
        return self.add_datasets(
            (dataset,), graph_id=graph_id, transform_parameters=(transform_parameters,)
        )[0]

    def add_datasets(
        self,
        datasets_to_add: Iterable[Dataset | GenericCurve],
        *,
        graph_id: str | None = None,
        transform_parameters: Iterable[Mapping[str, float] | None] | None = None,
        series_styles: Iterable[SeriesStyle | None] | None = None,
    ) -> tuple[SeriesView, ...]:
        """Add an ordered import batch as one all-or-nothing graph change."""
        graph, additions, views, candidate, datasets, snapshots = self._prepare_add_datasets(
            datasets_to_add,
            graph_id=graph_id,
            transform_parameters=transform_parameters,
            series_styles=series_styles,
        )
        self.workspace.datasets.update({dataset.id: dataset for dataset in additions})
        self.workspace.replace_graph(candidate)
        self.snapshots[graph.id] = snapshots
        self._clear_recompute_warnings(graph.id)
        return tuple(views)

    def validate_add_datasets(
        self,
        datasets_to_add: Iterable[Dataset | GenericCurve],
        *,
        graph_id: str | None = None,
        transform_parameters: Iterable[Mapping[str, float] | None] | None = None,
        series_styles: Iterable[SeriesStyle | None] | None = None,
    ) -> None:
        """Resolve an import batch without mutating document or catalog state."""
        self._prepare_add_datasets(
            datasets_to_add,
            graph_id=graph_id,
            transform_parameters=transform_parameters,
            series_styles=series_styles,
        )

    def _prepare_add_datasets(
        self,
        datasets_to_add: Iterable[Dataset | GenericCurve],
        *,
        graph_id: str | None,
        transform_parameters: Iterable[Mapping[str, float] | None] | None,
        series_styles: Iterable[SeriesStyle | None] | None,
    ):
        graph = self.workspace.graph(graph_id or self.workspace.active_graph_id or "")
        if graph.id in self.read_only_graphs:
            raise PermissionError(READ_ONLY_MESSAGE)
        self._refuse_stale(graph.id, "add data to")
        additions = tuple(datasets_to_add)
        # One rule for every way data join a graph (TODO §4).
        if problem := incompatibility(graph, self.workspace.datasets, additions):
            raise ValueError(problem)
        given_parameters = tuple(transform_parameters or ())
        given_styles = tuple(series_styles or ())
        if given_parameters and len(given_parameters) != len(additions):
            raise ValueError("transform parameter rows must match imported datasets")
        if given_styles and len(given_styles) != len(additions):
            raise ValueError("series styles must match imported datasets")
        views: list[SeriesView] = []
        for index, dataset in enumerate(additions):
            supplied = given_parameters[index] if given_parameters else None
            parameters = (
                dict(supplied)
                if supplied is not None
                else self._default_parameters(dataset, graph.view_transform_id)
            )
            views.append(
                SeriesView(
                    dataset_id=dataset.id,
                    legend_label=dataset.label,
                    transform_id=graph.view_transform_id,
                    transform_parameters=parameters,
                    style=(
                        given_styles[index]
                        if given_styles and given_styles[index] is not None
                        else SeriesStyle(color=PALETTE[(len(graph.series) + index) % len(PALETTE)])
                    ),
                )
            )
        candidate = self._initialize_untouched_target(None, graph, additions)
        candidate = candidate.replace_series((*graph.series, *views))
        if not graph.series and additions and self._has_automatic_labels(graph):
            x_label, y_label = self.axis_labels(graph.view_transform_id, additions[0])
            candidate = replace(
                candidate,
                x_axis=replace(candidate.x_axis, label=x_label),
                y_axis=replace(candidate.y_axis, label=y_label),
            )
        # Resolve before mutating the catalog or graph.  In particular, a
        # parameterized transform must not leave a half-imported dataset.
        datasets = {**self.workspace.datasets, **{dataset.id: dataset for dataset in additions}}
        snapshots = self._resolve_graph(candidate, datasets)
        return graph, additions, views, candidate, datasets, snapshots

    def load_location(
        self,
        location: ScatteringLocation,
        *,
        graph_id: str | None = None,
        q_unit: str = "1/A",
        error_fraction: float = 0.05,
    ) -> Dataset:
        record = self.sources.load_location(location, q_unit=q_unit, error_fraction=error_fraction)
        dataset = record.to_dataset()
        self.add_dataset(dataset, graph_id=graph_id)
        return dataset

    def _prepare_series_transfer(
        self,
        source_graph_id: str,
        target: GraphDocument,
        series_ids: Iterable[str],
        *,
        move: bool,
    ) -> tuple[GraphDocument, GraphDocument, dict[str, PlotSeries], dict[str, PlotSeries]]:
        source = self.workspace.graph(source_graph_id)
        if source.id == target.id:
            raise ValueError("choose a different destination graph")
        if target.id in self.read_only_graphs or (move and source.id in self.read_only_graphs):
            raise PermissionError(READ_ONLY_MESSAGE)
        chosen_ids = set(series_ids)
        chosen = [view for view in source.series if view.id in chosen_ids]
        if not chosen:
            raise ValueError("select one or more datasets to transfer")
        if len(chosen) != len(chosen_ids):
            raise ValueError("one or more selected datasets are no longer in the source graph")
        # The copies are resolved again in the destination, so an archived
        # older-version snapshot would silently become current-version data.
        self._refuse_stale(source.id, "copy or move", series_ids=chosen_ids)
        if any(graph.id == target.id for graph in self.workspace.graphs):
            self._refuse_stale(target.id, "add data to")
        if problem := incompatibility(
            target,
            self.workspace.datasets,
            [self.workspace.datasets[view.dataset_id] for view in chosen],
        ):
            raise ValueError(problem)
        transferred: list[SeriesView] = []
        for view in chosen:
            dataset = self.workspace.datasets[view.dataset_id]
            parameters = (
                dict(view.transform_parameters)
                if view.transform_id == target.view_transform_id
                else self._default_parameters(dataset, target.view_transform_id)
            )
            transferred.append(
                replace(
                    view,
                    id=new_id(),
                    transform_id=target.view_transform_id,
                    transform_parameters=parameters,
                )
            )
        curves = [self.workspace.datasets[view.dataset_id] for view in chosen]
        target = self._initialize_untouched_target(source, target, curves)
        target_candidate = target.replace_series((*target.series, *transferred))
        source_candidate = (
            source.replace_series(view for view in source.series if view.id not in chosen_ids)
            if move
            else source
        )
        # Resolve both candidate graphs before changing either document.
        target_snapshots = self._resolve_graph(target_candidate, self.workspace.datasets)
        source_snapshots = (
            self._resolve_candidate(source_candidate, self.workspace.datasets)
            if move
            else self.snapshots.get(source.id, {})
        )
        return source_candidate, target_candidate, source_snapshots, target_snapshots

    def _initialize_untouched_target(
        self,
        source: GraphDocument | None,
        target: GraphDocument,
        curves: Iterable[Dataset | GenericCurve],
    ) -> GraphDocument:
        """Give an empty, never-customized destination axes that suit typed curves.

        A default graph has scattering axes (log-log, q and Intensity labels).
        Residuals and distributions copied or moved into it keep the source
        graph's axes; added from the catalog (no source graph) they get the
        axes their loader recommends (:func:`curve_axis_hint`).  A residual
        always gets a linear Y axis so its negative values are not masked.
        Scattering data and graphs with data or edited axes are left as they
        are.
        """
        curves = list(curves)
        if not curves or not all(isinstance(curve, GenericCurve) for curve in curves):
            return target
        default = GraphDocument()
        if target.series or (target.x_axis, target.y_axis) != (default.x_axis, default.y_axis):
            return target
        if source is not None:
            x_axis, y_axis = source.x_axis, source.y_axis
        else:
            x_log, y_log = curve_axis_hint(curves[0])
            x_axis = replace(target.x_axis, log=x_log)
            y_axis = replace(target.y_axis, log=y_log)
        if any(curve.role is CurveRole.RESIDUAL for curve in curves):
            y_axis = replace(y_axis, log=False)
        return replace(target, x_axis=x_axis, y_axis=y_axis)

    def validate_series_transfer(
        self,
        source_graph_id: str,
        target: GraphDocument,
        series_ids: Iterable[str],
        *,
        move: bool,
    ) -> None:
        self._prepare_series_transfer(source_graph_id, target, series_ids, move=move)

    def transfer_series(
        self,
        source_graph_id: str,
        target_graph_id: str,
        series_ids: Iterable[str],
        *,
        move: bool,
    ) -> None:
        target = self.workspace.graph(target_graph_id)
        source, target, source_snapshots, target_snapshots = self._prepare_series_transfer(
            source_graph_id, target, series_ids, move=move
        )
        if move:
            self.workspace.replace_graph(source)
            self.snapshots[source.id] = source_snapshots
        self.workspace.replace_graph(target)
        self.snapshots[target.id] = target_snapshots
        self.workspace.active_graph_id = target.id

    def transfer_series_to_new_graph(
        self,
        source_graph_id: str,
        target: GraphDocument,
        series_ids: Iterable[str],
        *,
        move: bool,
    ) -> None:
        if any(graph.id == target.id for graph in self.workspace.graphs):
            raise ValueError("new destination graph already exists")
        source, target, source_snapshots, target_snapshots = self._prepare_series_transfer(
            source_graph_id, target, series_ids, move=move
        )
        self.workspace.add_graph(target)
        self.snapshots[target.id] = target_snapshots
        if move:
            self.workspace.replace_graph(source)
            self.snapshots[source.id] = source_snapshots

    def replace_series_datasets(
        self,
        graph_id: str,
        series_ids: Iterable[str],
        datasets_to_use: Iterable[Dataset | GenericCurve],
        *,
        transform_parameters: Iterable[Mapping[str, float] | None] | None = None,
    ) -> tuple[SeriesView, ...]:
        """Point existing series at new datasets, keeping their presentation.

        Pairs ``series_ids`` with ``datasets_to_use`` in the given order.  Each
        series keeps its id, plot order, style, multiplier, offset, Q range,
        visibility, and view transform.  Its legend label becomes the new
        dataset's label (the old one named another sample) and its transform
        parameters are re-resolved, because values such as I0 and Rg are
        sample-specific.  The replaced datasets stay in the catalog.  All or
        nothing, like :meth:`add_datasets`.
        """
        series_ids = tuple(series_ids)
        graph, candidate, additions, snapshots = self._prepare_series_replacement(
            graph_id, series_ids, datasets_to_use, transform_parameters
        )
        self.workspace.datasets.update({dataset.id: dataset for dataset in additions})
        self.workspace.replace_graph(candidate)
        self.snapshots[graph.id] = snapshots
        self._clear_recompute_warnings(graph.id)
        chosen = set(series_ids)
        return tuple(view for view in candidate.series if view.id in chosen)

    def validate_series_replacement(
        self,
        graph_id: str,
        series_ids: Iterable[str],
        datasets_to_use: Iterable[Dataset | GenericCurve],
        *,
        transform_parameters: Iterable[Mapping[str, float] | None] | None = None,
    ) -> None:
        """Resolve a replacement without mutating document or catalog state."""
        self._prepare_series_replacement(
            graph_id, series_ids, datasets_to_use, transform_parameters
        )

    def _prepare_series_replacement(
        self,
        graph_id: str,
        series_ids: Iterable[str],
        datasets_to_use: Iterable[Dataset | GenericCurve],
        transform_parameters: Iterable[Mapping[str, float] | None] | None,
    ):
        graph = self.workspace.graph(graph_id)
        if graph.id in self.read_only_graphs:
            raise PermissionError(READ_ONLY_MESSAGE)
        self._refuse_stale(graph.id, "replace data in")
        chosen_ids = tuple(series_ids)
        additions = tuple(datasets_to_use)
        given_parameters = tuple(transform_parameters or ())
        if not chosen_ids:
            raise ValueError("select one or more series to replace")
        if len(set(chosen_ids)) != len(chosen_ids):
            raise ValueError("a series can be replaced only once")
        if len(additions) != len(chosen_ids):
            raise ValueError(
                f"{len(chosen_ids)} series are selected but {len(additions)} data sets were "
                "chosen; replace needs one data set per selected series"
            )
        if given_parameters and len(given_parameters) != len(additions):
            raise ValueError("transform parameter rows must match replacement datasets")
        known = {view.id for view in graph.series}
        if missing := [series_id for series_id in chosen_ids if series_id not in known]:
            raise ValueError(f"series {missing[0]} is no longer in this graph")
        updates: dict[str, SeriesView] = {}
        views = {view.id: view for view in graph.series}
        for series_id, dataset in zip(chosen_ids, additions, strict=True):
            replaced = self.workspace.datasets.get(views[series_id].dataset_id)
            if replaced is not None and (problem := replacement_incompatibility(replaced, dataset)):
                raise ValueError(problem)
        for index, (series_id, dataset) in enumerate(zip(chosen_ids, additions, strict=True)):
            view = views[series_id]
            supplied = given_parameters[index] if given_parameters else None
            parameters = (
                dict(supplied)
                if supplied is not None
                else self._default_parameters(dataset, view.transform_id)
            )
            updates[series_id] = replace(
                view,
                dataset_id=dataset.id,
                legend_label=dataset.label,
                transform_parameters=parameters,
            )
        candidate = graph.replace_series(updates.get(view.id, view) for view in graph.series)
        datasets = {**self.workspace.datasets, **{dataset.id: dataset for dataset in additions}}
        snapshots = self._resolve_graph(candidate, datasets)
        return graph, candidate, additions, snapshots

    def preview_series(
        self, graph_id: str, datasets: Iterable[Dataset | GenericCurve]
    ) -> tuple[PlotSeries, ...]:
        """Resolve datasets as the graph would show them, without adding them.

        Uses the graph's view and the parameters each dataset carries; raises
        ``ValueError`` (with the transform's own message) when the view needs a
        value the data lack.  Nothing in the workspace changes.
        """
        graph = self.workspace.graph(graph_id)
        resolved: list[PlotSeries] = []
        for dataset in datasets:
            view = SeriesView(
                dataset_id=dataset.id,
                legend_label=dataset.label,
                transform_id=graph.view_transform_id,
                transform_parameters=self._default_parameters(dataset, graph.view_transform_id),
            )
            if isinstance(dataset, GenericCurve):
                resolved.append(
                    self._resolve_generic_curve(
                        dataset, view, x_log=graph.x_axis.log, y_log=graph.y_axis.log
                    )
                )
            else:
                resolved.append(
                    resolve_series(
                        dataset,
                        view,
                        self.transforms,
                        x_log=graph.x_axis.log,
                        y_log=graph.y_axis.log,
                    )
                )
        return tuple(resolved)

    def update_graph(self, graph: GraphDocument, *, recompute: bool = False) -> None:
        snapshots = self.validate_graph_update(graph, recompute=recompute)
        # All potentially failing work happens above this line.  The document,
        # resolved data, warnings, and dirty state therefore change together.
        self.workspace.replace_graph(graph)
        self.snapshots[graph.id] = snapshots
        self._clear_recompute_warnings(graph.id)

    def validate_graph_update(
        self, graph: GraphDocument, *, recompute: bool = False
    ) -> dict[str, PlotSeries]:
        """Resolve a proposed graph edit without changing controller state."""
        if graph.id in self.read_only_graphs:
            raise PermissionError(READ_ONLY_MESSAGE)
        if recompute:
            return self._resolve_candidate(graph, self.workspace.datasets)
        return self._presentation_snapshots(graph)

    def recompute_graph(self, graph_id: str) -> dict[str, PlotSeries]:
        if graph_id in self.read_only_graphs:
            raise PermissionError("cannot recompute a graph with invalid canonical data")
        graph = self.workspace.graph(graph_id)
        resolved = self._resolve_graph(graph, self.workspace.datasets)
        self.snapshots[graph_id] = resolved
        self._clear_recompute_warnings(graph_id)
        self.workspace.dirty = True
        return resolved

    def stale_series(self, graph_id: str) -> list[tuple[SeriesView, PlotSeries]]:
        """Series whose archived snapshot came from an older view version.

        Such arrays are kept as they were saved until the user chooses
        **Recompute with current version**.  An older version the transform
        declares equivalent for the series (see
        :func:`~bernardyn.core.transforms.snapshot_is_current`) is not stale.
        """
        try:
            graph = self.workspace.graph(graph_id)
        except KeyError:
            return []
        snapshots = self.snapshots.get(graph_id, {})
        stale: list[tuple[SeriesView, PlotSeries]] = []
        for view in graph.series:
            snapshot = snapshots.get(view.id)
            if snapshot is None or snapshot.transform_id != view.transform_id:
                continue
            try:
                transform = self.transforms.get(snapshot.transform_id)
            except KeyError:
                continue  # reported as an unknown transform instead
            if not snapshot_is_current(transform, snapshot.transform_version, view):
                stale.append((view, snapshot))
        return stale

    def version_notes(self, graph_id: str) -> list[str]:
        """One note per view version that archived snapshots in a graph still use."""
        groups: dict[tuple[str, str], int] = {}
        for _view, snapshot in self.stale_series(graph_id):
            key = (snapshot.transform_id, snapshot.transform_version)
            groups[key] = groups.get(key, 0) + 1
        notes = []
        for (transform_id, version), count in groups.items():
            transform = self.transforms.get(transform_id)
            notes.append(
                f"{count} {transform.name} snapshot(s) use version {version}; current version "
                f"is {transform.version}. They are shown as saved. Use Recompute with current "
                "version to update them; until then, edits that recompute data are refused."
            )
        return notes

    def _refuse_stale(
        self, graph_id: str, action: str, *, series_ids: Iterable[str] | None = None
    ) -> None:
        """Raise instead of silently recomputing older-version snapshots."""
        stale = self.stale_series(graph_id)
        if series_ids is not None:
            chosen = set(series_ids)
            stale = [item for item in stale if item[0].id in chosen]
        if not stale:
            return
        view, snapshot = stale[0]
        transform = self.transforms.get(snapshot.transform_id)
        raise ValueError(
            f"cannot {action} this graph: {len(stale)} series still show archived "
            f"{transform.name} {snapshot.transform_version} data, and this change would "
            f"recompute them with version {transform.version}. {RECOMPUTE_HINT}"
        )

    def _resolve_candidate(
        self, candidate: GraphDocument, datasets: Mapping[str, Dataset | GenericCurve]
    ) -> dict[str, PlotSeries]:
        """Resolve a proposed edit of an existing graph, protecting archived data.

        Removing or reordering series keeps the remaining snapshots exactly
        as they are.  Any other recomputation of a graph that still shows
        older-version snapshots is refused (see :meth:`_refuse_stale`).
        """
        proposed = {view.id: view for view in candidate.series}
        # A series switched to another view (Set view) no longer uses its
        # archived snapshot, so only series that keep their view count.
        stale_ids = {
            view.id
            for view, snapshot in self.stale_series(candidate.id)
            if view.id in proposed and proposed[view.id].transform_id == snapshot.transform_id
        }
        if not stale_ids:
            return self._resolve_graph(candidate, datasets)
        current = self.workspace.graph(candidate.id)
        before = {view.id: view for view in current.series}
        existing = self.snapshots.get(candidate.id, {})
        unchanged = all(
            before.get(view.id) == view and view.id in existing for view in candidate.series
        ) and (candidate.x_axis.log, candidate.y_axis.log) == (
            current.x_axis.log,
            current.y_axis.log,
        )
        if unchanged:
            return {view.id: existing[view.id] for view in candidate.series}
        self._refuse_stale(candidate.id, "change", series_ids=stale_ids)
        return self._resolve_graph(candidate, datasets)  # pragma: no cover - refused above

    def _resolve_graph(
        self, graph: GraphDocument, datasets: Mapping[str, Dataset | GenericCurve]
    ) -> dict[str, PlotSeries]:
        resolved: dict[str, PlotSeries] = {}
        for view in graph.series:
            dataset = datasets[view.dataset_id]
            if isinstance(dataset, GenericCurve):
                resolved[view.id] = self._resolve_generic_curve(
                    dataset,
                    view,
                    x_log=graph.x_axis.log,
                    y_log=graph.y_axis.log and not in_residual_panel(graph, dataset),
                )
            else:
                resolved[view.id] = resolve_series(
                    dataset,
                    view,
                    self.transforms,
                    x_log=graph.x_axis.log,
                    y_log=graph.y_axis.log,
                )
        return self._with_unit_warnings(graph, datasets, resolved)

    @staticmethod
    def _with_unit_warnings(
        graph: GraphDocument,
        datasets: Mapping[str, Dataset | GenericCurve],
        resolved: dict[str, PlotSeries],
    ) -> dict[str, PlotSeries]:
        """Flag curves whose canonical units differ from the graph's first curve.

        Mixed units are allowed (users may knowingly compare shapes), but a
        shared axis must never imply a common scale silently.
        """
        if len(graph.series) < 2:
            return resolved
        # Residuals in the panel have their own axis: not compared.
        compared = [
            view for view in graph.series if not in_residual_panel(graph, datasets[view.dataset_id])
        ]
        if len(compared) < 2:
            return resolved
        reference = datasets[compared[0].dataset_id]
        reference_units = _curve_units(reference)
        for view in compared[1:]:
            units = _curve_units(datasets[view.dataset_id])
            differences = [
                f"{axis}: {format_unit(own) or 'dimensionless'} vs "
                f"{format_unit(first) or 'dimensionless'}"
                for axis, own, first in zip(("X", "Y"), units, reference_units, strict=True)
                if not units_equivalent(own, first)
            ]
            if differences and view.id in resolved:
                snapshot = resolved[view.id]
                warning = (
                    f"{snapshot.label}: units differ from {reference.label!r} "
                    f"({'; '.join(differences)}); these curves are not on a common scale"
                )
                resolved[view.id] = replace(snapshot, warnings=(*snapshot.warnings, warning))
        return resolved

    @staticmethod
    def _resolve_generic_curve(
        curve: GenericCurve, view: SeriesView, *, x_log: bool, y_log: bool
    ) -> PlotSeries:
        if view.transform_id != "raw":
            raise ValueError("generic curves support only the raw view")
        # Axis validity applies to the displayed values, after multiplier and
        # offset, exactly as resolve_series does for scattering curves.
        displayed_y = curve.y * view.multiplier + view.offset
        finite = np.isfinite(curve.x) & np.isfinite(displayed_y)
        in_range = np.ones(curve.x.shape, dtype=bool)
        low, high = view.q_range
        if low is not None:
            in_range &= curve.x >= low
        if high is not None:
            in_range &= curve.x <= high
        domain = finite & in_range
        mask = domain.copy()
        if x_log:
            mask &= curve.x > 0
        if y_log:
            mask &= displayed_y > 0
        warnings: list[str] = []
        # Points trimmed by the range are the user's choice, not bad data.
        excluded = int(np.count_nonzero(in_range & ~finite))
        if excluded:
            warnings.append(
                f"{excluded} of {int(np.count_nonzero(in_range))} points were outside "
                "the valid plot domain"
            )
        removed = int(np.count_nonzero(domain) - np.count_nonzero(mask))
        if removed:
            warnings.append(f"{removed} points were invalid for logarithmic axes")
        return PlotSeries(
            series_id=view.id,
            dataset_id=curve.id,
            x=curve.x[mask],
            y=displayed_y[mask],
            dx=None if curve.dx is None else np.abs(curve.dx[mask]),
            dy=None if curve.dy is None else np.abs(curve.dy[mask] * view.multiplier),
            source_indices=np.flatnonzero(mask),
            label=view.legend_label or curve.label,
            x_label=curve.x_label,
            y_label=curve.y_label,
            x_unit=curve.x_unit,
            y_unit=curve.y_unit,
            transform_id="raw",
            transform_version="1.0",
            warnings=tuple(warnings),
            y_semantic=curve.y_semantic,
        )

    def _clear_recompute_warnings(self, graph_id: str) -> None:
        self._graph_warnings[graph_id] = [
            warning
            for warning in self._graph_warnings.get(graph_id, [])
            if "was recomputed" not in warning
        ]

    def _presentation_snapshots(self, graph: GraphDocument) -> dict[str, PlotSeries]:
        """Update labels without recalculating potentially archived arrays."""
        existing = self.snapshots.get(graph.id, {})
        if set(existing) == {view.id for view in graph.series} and all(
            existing[view.id].label
            == (view.legend_label or self.workspace.datasets[view.dataset_id].label)
            for view in graph.series
        ):
            return existing
        return {
            view.id: replace(
                snapshot,
                label=view.legend_label or self.workspace.datasets[view.dataset_id].label,
            )
            for view in graph.series
            if (snapshot := existing.get(view.id)) is not None
        }

    def set_transform(
        self,
        graph_id: str,
        transform_id: str,
        parameters: Mapping[str, float] | None = None,
    ) -> None:
        graph = self.workspace.graph(graph_id)
        if transform_id != "raw" and any(
            isinstance(self.workspace.datasets[item.dataset_id], GenericCurve)
            for item in graph.series
        ):
            raise ValueError("graphs containing generic curves support only the raw view")
        transform = self.transforms.get(transform_id)
        x_label, y_label = self.axis_labels(
            transform_id,
            self.workspace.datasets[graph.series[0].dataset_id] if graph.series else None,
        )
        series = tuple(
            replace(
                item,
                transform_id=transform_id,
                transform_parameters=dict(parameters or {}),
            )
            for item in graph.series
        )
        graph = replace(
            graph,
            view_transform_id=transform_id,
            series=series,
            x_axis=replace(
                graph.x_axis,
                label=x_label,
                log=transform.default_x_log,
                auto_range=True,
            ),
            y_axis=replace(
                graph.y_axis,
                label=y_label,
                log=transform.default_y_log,
                auto_range=True,
            ),
        )
        self.update_graph(graph, recompute=True)

    def remove_series(self, graph_id: str, series_id: str) -> None:
        graph = self.workspace.graph(graph_id)
        self.update_graph(
            graph.replace_series(item for item in graph.series if item.id != series_id),
            recompute=True,
        )

    def move_series(self, graph_id: str, series_id: str, offset: int) -> None:
        graph = self.workspace.graph(graph_id)
        items = list(graph.series)
        old = next(index for index, item in enumerate(items) if item.id == series_id)
        new = max(0, min(len(items) - 1, old + offset))
        items.insert(new, items.pop(old))
        self.update_graph(graph.replace_series(items), recompute=False)

    def _recover_snapshots(
        self,
        graphs: Iterable[GraphDocument],
        datasets: Mapping[str, Dataset | GenericCurve],
        snapshots: dict[str, dict[str, PlotSeries]],
        previews: Mapping[str, bytes],
    ) -> tuple[dict[str, list[str]], set[str], bool]:
        """Fill in missing snapshots of loaded graphs from their embedded data.

        Works on the given mappings only (``snapshots`` is updated in place),
        so a failure leaves the controller untouched.  Returns per-graph
        notes, the graphs that can only show their archived preview, and
        whether anything was recomputed.  Snapshots of older view versions
        are kept as they are; :meth:`version_notes` reports them.
        """
        notes: dict[str, list[str]] = {}
        preview_only: set[str] = set()
        recovered = False
        for graph in graphs:
            graph_notes = notes.setdefault(graph.id, [])
            graph_snapshots = snapshots.setdefault(graph.id, {})
            for view in graph.series:
                try:
                    self.transforms.get(view.transform_id)
                except KeyError:
                    graph_notes.append(
                        f"Unknown transform {view.transform_id!r}; showing the archived preview "
                        "when available"
                    )
                    if graph.id in previews:
                        preview_only.add(graph.id)
                    continue
                if view.id in graph_snapshots:
                    continue
                dataset = datasets[view.dataset_id]
                graph_snapshots[view.id] = (
                    self._resolve_generic_curve(
                        dataset,
                        view,
                        x_log=graph.x_axis.log,
                        y_log=graph.y_axis.log and not in_residual_panel(graph, dataset),
                    )
                    if isinstance(dataset, GenericCurve)
                    else resolve_series(
                        dataset,
                        view,
                        self.transforms,
                        x_log=graph.x_axis.log,
                        y_log=graph.y_axis.log,
                    )
                )
                graph_notes.append(
                    f"Missing or corrupt snapshot for {dataset.label!r} was recomputed from "
                    "embedded data"
                )
                recovered = True
        return notes, preview_only, recovered

    def open_package(self, path: str | Path) -> LoadedPackage:
        """Replace the workspace with a saved package.

        Everything is prepared first and assigned at the end, so a package
        that fails to load or recompute leaves the current workspace intact.
        A package written by a newer schema opens with its archived previews
        only and no ``package_path``: saving it then needs Save As, so the
        newer file can never be overwritten by this version.
        """
        loaded = load_package(path)
        workspace = loaded.workspace
        snapshots = loaded.snapshots
        notes, preview_only, recovered = self._recover_snapshots(
            workspace.graphs, workspace.datasets, snapshots, loaded.previews
        )
        if recovered:
            workspace.dirty = True
        self.workspace_generation += 1
        self.workspace = workspace
        self.snapshots = snapshots
        self.previews = loaded.previews
        self.renderer_data = loaded.renderer_data
        self.read_only_graphs = loaded.read_only_graphs
        self.preview_only_graphs = preview_only
        self._graph_warnings = notes
        self.package_path = None if loaded.future_schema else loaded.path
        self.warnings = loaded.messages
        return loaded

    def import_from_package(
        self, package: str | Path | LoadedPackage, graph_ids: Iterable[str] | None = None
    ) -> dict[str, str]:
        """Copy graphs (and the data they use) from a package into this workspace.

        ``package`` may be a path or an already loaded package, so a caller
        that showed the package's graphs for selection need not read the
        file twice.  The package's warnings are attached to every imported
        graph.  Returns ``{package graph id: workspace graph id}``.
        """
        loaded = package if isinstance(package, LoadedPackage) else load_package(package)
        if loaded.future_schema:
            raise ValueError(loaded.warnings[0] if loaded.warnings else "unsupported package")
        selected = (
            list(graph_ids) if graph_ids is not None else [g.id for g in loaded.workspace.graphs]
        )
        # Import into a copy and recover snapshots there; only then commit, so
        # a failure leaves no graph without snapshots behind (review L18).
        staging = replace(
            self.workspace,
            datasets=dict(self.workspace.datasets),
            graphs=list(self.workspace.graphs),
        )
        graph_map, snapshots = import_graphs(staging, loaded, selected)
        imported = [staging.graph(graph_id) for graph_id in graph_map.values()]
        notes, preview_only, recovered = self._recover_snapshots(
            imported,
            staging.datasets,
            snapshots,
            {new: loaded.previews[old] for old, new in graph_map.items() if old in loaded.previews},
        )
        self.workspace.datasets = staging.datasets
        self.workspace.graphs = staging.graphs
        self.workspace.active_graph_id = staging.active_graph_id
        self.workspace.dirty = staging.dirty
        self.snapshots.update(snapshots)
        self.preview_only_graphs |= preview_only
        for old_id, imported_graph_id in graph_map.items():
            if old_id in loaded.previews:
                self.previews[imported_graph_id] = loaded.previews[old_id]
            if old_id in loaded.renderer_data:
                self.renderer_data[imported_graph_id] = loaded.renderer_data[old_id]
            if old_id in loaded.read_only_graphs:
                self.read_only_graphs.add(imported_graph_id)
            self._graph_warnings[imported_graph_id] = [
                *loaded.messages,
                *notes.get(imported_graph_id, []),
            ]
        self.warnings.extend(loaded.messages)
        return graph_map

    def save(
        self,
        path: str | Path | None = None,
        *,
        graph_ids: Iterable[str] | None = None,
        previews: Mapping[str, bytes] | None = None,
        renderer_data: Mapping[str, Mapping[str, Any]] | None = None,
        graph_updates: Mapping[str, GraphDocument] | None = None,
    ) -> Path:
        """Write the workspace, or only ``graph_ids``, to a package.

        ``graph_updates`` replaces graphs in the written file only (the 3-D
        camera of a graph package), leaving the workspace unchanged.
        """
        destination = Path(path) if path is not None else self.package_path
        if destination is None:
            raise ValueError("a destination path is required for the first save")
        chosen = list(graph_ids) if graph_ids is not None else None
        selected_graph_ids = chosen or [graph.id for graph in self.workspace.graphs]
        read_only = self.read_only_graphs.intersection(selected_graph_ids)
        if read_only:
            raise PermissionError(
                "cannot save graphs whose canonical arrays failed validation; "
                "retain the original package as the archival copy"
            )
        for graph_id in selected_graph_ids:
            graph = self.workspace.graph(graph_id)
            missing = [
                series.id
                for series in graph.series
                if series.id not in self.snapshots.get(graph_id, {})
            ]
            if missing and graph_id not in self.read_only_graphs:
                self.recompute_graph(graph_id)
        workspace = self.workspace
        if graph_updates:
            workspace = replace(
                workspace,
                datasets=dict(workspace.datasets),
                graphs=[graph_updates.get(graph.id, graph) for graph in workspace.graphs],
            )
        saved = save_package(
            destination,
            workspace,
            self.snapshots,
            graph_ids=chosen,
            previews=previews or self.previews,
            renderer_data=renderer_data or self.renderer_data,
        )
        if chosen is None:
            self.package_path = saved
            self.workspace.dirty = False
        return saved

    def graph_warnings(self, graph_id: str) -> list[str]:
        return (
            self._graph_warnings.get(graph_id, [])
            + self.version_notes(graph_id)
            + [
                warning
                for snapshot in self.snapshots.get(graph_id, {}).values()
                for warning in snapshot.warnings
            ]
            + list(self.estimated_uncertainty_notes(graph_id).values())
            + self.parameter_source_notes(graph_id)
        )

    def view_parameter_details(self, graph_id: str, series_id: str) -> list[ViewParameter]:
        """The current view's parameters for one series (TODO N07).

        Each with its value, unit and origin: the file's pyIrena Simple Fits
        result or other metadata when the value equals what the data store,
        otherwise "entered".  I₀ is in the data's intensity unit and Rg in Å
        (Q is in Å⁻¹).
        """
        try:
            graph = self.workspace.graph(graph_id)
            transform = self.transforms.get(graph.view_transform_id)
        except KeyError:
            return []
        view = next((item for item in graph.series if item.id == series_id), None)
        if view is None or not transform.parameters:
            return []
        dataset = self.workspace.datasets.get(view.dataset_id)
        details = []
        for spec in transform.parameters:
            value = view.transform_parameters.get(spec.id, spec.default)
            value = None if value is None else float(value)
            stored = None if dataset is None else metadata_parameter(dataset, spec.id)
            if value is None:
                origin = "missing"
            elif stored is not None and stored == value:
                fit = dataset.metadata.get("pyirena_simple_fit")
                model = fit.get("model") if isinstance(fit, Mapping) else None
                origin = (
                    f"pyIrena Simple Fits {model} result"
                    if model
                    else "pyIrena Simple Fits result"
                    if isinstance(fit, Mapping)
                    else "the data's metadata"
                )
            elif spec.default is not None and value == spec.default:
                origin = "default"
            else:
                origin = "entered"
            if spec.id.lower() == "i0":
                unit = getattr(dataset, "intensity_unit", "") or ""
            elif spec.id.lower() == "rg":
                unit = "angstrom"
            else:
                unit = ""
            details.append(ViewParameter(spec.id, spec.label, value, unit, origin))
        return details

    def parameter_source_notes(self, graph_id: str) -> list[str]:
        """Say which series use view parameters stored with their own data.

        Values such as I0/Rg can be filled in from a dataset's metadata when it
        is added; this keeps that visible rather than silent.
        """
        try:
            graph = self.workspace.graph(graph_id)
            transform = self.transforms.get(graph.view_transform_id)
        except KeyError:
            return []
        if not transform.parameters:
            return []
        notes: list[str] = []
        for view in graph.series:
            dataset = self.workspace.datasets.get(view.dataset_id)
            if dataset is None or not view.transform_parameters:
                continue
            stored = {
                parameter.id: metadata_parameter(dataset, parameter.id)
                for parameter in transform.parameters
            }
            used = {key: float(value) for key, value in view.transform_parameters.items()}
            if all(stored.get(key) == value for key, value in used.items()):
                fit = dataset.metadata.get("pyirena_simple_fit")
                if isinstance(fit, Mapping):
                    model = fit.get("model")
                    origin = (
                        f"its file's pyIrena Simple Fits {model} result"
                        if model
                        else "its file's pyIrena Simple Fits result"
                    )
                else:
                    origin = "its metadata"
                values = ", ".join(f"{key} = {value:g}" for key, value in used.items())
                notes.append(f"{view.legend_label or dataset.label}: {values} taken from {origin}")
        return notes

    def estimated_uncertainty_notes(self, graph_id: str) -> dict[str, str]:
        """Notes, by series ID, for visible Y error bars that were not measured.

        Computed from the current style so that turning error bars on or off
        updates the warning without recomputing data.
        """
        try:
            graph = self.workspace.graph(graph_id)
        except KeyError:
            return {}
        notes: dict[str, str] = {}
        for view in graph.series:
            dataset = self.workspace.datasets.get(view.dataset_id)
            if (
                isinstance(dataset, Dataset)
                and dataset.uncertainty_kind in ESTIMATED_UNCERTAINTY_KINDS
                and view.visible
                and view.style.show_error_bars
                and view.style.show_y_error_bars
            ):
                label = view.legend_label or dataset.label
                detail = describe_uncertainty(dataset).removeprefix("Uncertainty: ")
                notes[view.id] = f"{label} error bars: {detail}"
        return notes
