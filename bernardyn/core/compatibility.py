"""Which curves can share a graph (TODO §4: shared graph-compatibility rules).

One rule for Add, Copy/Move and adding from the workspace: curves on one
graph have the same X meaning (Q, particle radius, ...), because one X axis
cannot show two quantities.  A different Y meaning (a result's residuals
next to its data and model) is allowed, as before, and flagged on the curves
like differing units (``ApplicationController._with_unit_warnings``).
Replace is stricter: the new data must mean the same as the data replaced.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from bernardyn.core.models import Dataset, GenericCurve, GraphDocument

__all__ = [
    "RESIDUAL_SEMANTIC",
    "SEMANTIC_NAMES",
    "curve_semantics",
    "describe_semantics",
    "fits_graph",
    "graph_semantics",
    "in_residual_panel",
    "incompatibility",
    "replacement_incompatibility",
]

#: Scattering data (``Dataset``) are I(Q), whatever view shows them.
SCATTERING_SEMANTICS = ("scattering_q", "intensity")

#: Names users read in messages.
SEMANTIC_NAMES = {
    "scattering_q": "Q",
    "intensity": "intensity",
    "particle_radius": "particle radius",
    "normalised_residual": "normalised residuals",
    "volume_fraction_density_per_radius": "volume distribution",
}


def curve_semantics(dataset: Dataset | GenericCurve) -> tuple[str, str]:
    """(X meaning, Y meaning) of a curve."""
    if isinstance(dataset, GenericCurve):
        return dataset.x_semantic, dataset.y_semantic
    return SCATTERING_SEMANTICS


def describe_semantics(semantics: tuple[str, str]) -> str:
    """``"intensity against Q"``, ``"number distribution against particle radius"``."""
    x, y = (SEMANTIC_NAMES.get(value, value.replace("_", " ")) for value in semantics)
    return f"{y} against {x}"


def graph_semantics(
    graph: GraphDocument,
    datasets: Mapping[str, Dataset | GenericCurve],
    *,
    excluding: Iterable[str] = (),
) -> tuple[str, str] | None:
    """What *graph* shows, from its first series not in *excluding*; None if empty."""
    skipped = set(excluding)
    for view in graph.series:
        if view.id in skipped:
            continue
        dataset = datasets.get(view.dataset_id)
        if dataset is not None:
            return curve_semantics(dataset)
    return None


def incompatibility(
    graph: GraphDocument,
    datasets: Mapping[str, Dataset | GenericCurve],
    incoming: Iterable[Dataset | GenericCurve],
    *,
    excluding: Iterable[str] = (),
) -> str | None:
    """Why *incoming* curves cannot join *graph*, or None when they can.

    The graph's own curves (other than *excluding*, e.g. series being moved
    away) set what its X axis shows; on an empty graph the first incoming
    curve does.
    """
    expected = graph_semantics(graph, datasets, excluding=excluding)
    for dataset in incoming:
        semantics = curve_semantics(dataset)
        if expected is None:
            expected = semantics
            continue
        if semantics[0] != expected[0]:
            return (
                f"{dataset.label!r} is {describe_semantics(semantics)}, but "
                f"“{graph.title}” shows {describe_semantics(expected)}; one X axis cannot "
                f"show both {SEMANTIC_NAMES.get(semantics[0], semantics[0])} and "
                f"{SEMANTIC_NAMES.get(expected[0], expected[0])}. Use another graph or a new one."
            )
    return None


def fits_graph(
    graph: GraphDocument,
    datasets: Mapping[str, Dataset | GenericCurve],
    dataset: Dataset | GenericCurve,
) -> bool:
    """Whether *dataset* may join *graph* (for lists that offer choices)."""
    return incompatibility(graph, datasets, [dataset]) is None


def replacement_incompatibility(
    replaced: Dataset | GenericCurve, replacement: Dataset | GenericCurve
) -> str | None:
    """Why *replacement* cannot take the place of *replaced*'s data, or None."""
    old, new = curve_semantics(replaced), curve_semantics(replacement)
    if old == new:
        return None
    return (
        f"{replacement.label!r} is {describe_semantics(new)}; it cannot replace "
        f"{replaced.label!r}, which is {describe_semantics(old)}."
    )


#: Generic curves with this Y meaning go to the residual panel (PLAN step 2).
RESIDUAL_SEMANTIC = "normalised_residual"


def in_residual_panel(graph: GraphDocument, dataset: Dataset | GenericCurve) -> bool:
    """Whether *dataset* is drawn in *graph*'s residual panel.

    Such a curve is resolved on a linear Y axis (residuals can be negative)
    and is not compared with the main plot's units.
    """
    return (
        graph.residual_panel.visible
        and isinstance(dataset, GenericCurve)
        and dataset.y_semantic == RESIDUAL_SEMANTIC
    )
