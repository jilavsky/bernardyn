"""Versioned, portable Bernardyn HDF5 graph and workspace packages."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

import h5py
import numpy as np

from bernardyn import __version__
from bernardyn.core.models import (
    CurveRole,
    Dataset,
    DatasetKind,
    GenericCurve,
    GraphDocument,
    PlotSeries,
    SeriesView,
    Workspace,
    json_value,
    new_id,
)
from bernardyn.io.access import SOURCE_ACCESS_LOCK

__all__ = [
    "DEFAULT_SUFFIX",
    "FORMAT_MAGIC",
    "GENERIC_METADATA_KEYS",
    "LoadedPackage",
    "MIN_READER_VERSION",
    "PNG_SIGNATURE",
    "PackageError",
    "PackageValidationError",
    "SCATTERING_METADATA_KEYS",
    "SCHEMA_VERSION",
    "UTF8",
    "array_checksum",
    "dataset_checksum",
    "ensure_package_suffix",
    "is_package",
    "environment_manifest",
    "import_graphs",
    "load_package",
    "save_package",
]

FORMAT_MAGIC = "BERNARDYN_GRAPH_PACKAGE"
SCHEMA_VERSION = 3
MIN_READER_VERSION = "0.0.1b6"
DEFAULT_SUFFIX = ".bernardyn.h5"
UTF8 = h5py.string_dtype(encoding="utf-8")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class PackageError(RuntimeError):
    """Base class for graph-package failures."""


class PackageValidationError(PackageError):
    """Raised when a package violates the published schema."""


@dataclass
class LoadedPackage:
    workspace: Workspace
    snapshots: dict[str, dict[str, PlotSeries]] = field(default_factory=dict)
    previews: dict[str, bytes] = field(default_factory=dict)
    renderer_data: dict[str, dict[str, np.ndarray]] = field(default_factory=dict)
    read_only_graphs: set[str] = field(default_factory=set)
    # Integrity problems (checksums, broken references).  A package written
    # by this version must have none.
    warnings: list[str] = field(default_factory=list)
    future_schema: bool = False
    path: Path | None = None
    # Content from a newer Bernardyn that is kept but not used (unknown
    # annotation kinds, curve roles).  Not an integrity problem.
    notices: list[str] = field(default_factory=list)

    @property
    def messages(self) -> list[str]:
        """Warnings and notices together, for display."""
        return [*self.warnings, *self.notices]


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _package_version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def environment_manifest() -> dict[str, Any]:
    return {
        "bernardyn": __version__,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "numpy": np.__version__,
        "h5py": h5py.__version__,
        "pyirena": _package_version("pyirena"),
        "pyqtgraph": _package_version("pyqtgraph"),
        "pyside6": _package_version("PySide6"),
        "pyopengl": _package_version("PyOpenGL"),
        "renderer_versions": {
            # 1.1: images laid out at the physical output size, fonts in points.
            "plot2d": "1.1",
            "opengl_waterfall": "1.0",
            "opengl_surface": "1.0",
        },
    }


def array_checksum(array: np.ndarray) -> str:
    """Return a stable checksum including dtype and shape."""
    contiguous = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(contiguous.dtype.str.encode("ascii"))
    digest.update(json.dumps(contiguous.shape).encode("ascii"))
    digest.update(contiguous.tobytes(order="C"))
    return digest.hexdigest()


def dataset_checksum(dataset: Dataset | GenericCurve) -> str:
    digest = hashlib.sha256()
    if isinstance(dataset, Dataset):
        arrays = (
            ("Q", dataset.q),
            ("I", dataset.intensity),
            ("Idev", dataset.uncertainty),
            ("Qdev", dataset.dq),
        )
    else:
        arrays = (
            ("x", dataset.x),
            ("y", dataset.y),
            ("dx", dataset.dx),
            ("dy", dataset.dy),
        )
    for name, array in arrays:
        digest.update(name.encode("ascii"))
        digest.update(b"NONE" if array is None else array_checksum(array).encode("ascii"))
    return digest.hexdigest()


def ensure_package_suffix(path: str | Path) -> Path:
    """``name.bernardyn.h5`` for any of ``name``, ``name.h5``, ``name.hdf5``
    or ``name.bernardyn`` (``foo.h5`` used to become ``foo.h5.bernardyn.h5``).
    """
    result = Path(path).expanduser()
    name = result.name
    if name.lower().endswith(DEFAULT_SUFFIX):
        return result
    for partial in (".hdf5", ".h5", ".bernardyn"):
        if name.lower().endswith(partial) and len(name) > len(partial):
            name = name[: -len(partial)]
            break
    return result.with_name(name + DEFAULT_SUFFIX)


def _write_json(parent: h5py.Group, name: str, value: Any) -> None:
    parent.create_dataset(name, data=json.dumps(json_value(value), ensure_ascii=False), dtype=UTF8)


def _read_json(parent: h5py.Group, name: str) -> Any:
    if name not in parent:
        raise PackageValidationError(f"missing JSON dataset {parent.name}/{name}")
    raw = parent[name][()]
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    try:
        return json.loads(str(raw))
    except json.JSONDecodeError as exc:
        raise PackageValidationError(f"invalid JSON in {parent.name}/{name}") from exc


def _create_numeric(parent: h5py.Group, name: str, array: np.ndarray) -> h5py.Dataset:
    contiguous = np.ascontiguousarray(array)
    options: dict[str, Any] = {}
    if contiguous.nbytes >= 4096:
        options.update(compression="gzip", compression_opts=4, shuffle=True)
    result = parent.create_dataset(name, data=contiguous, **options)
    result.attrs["sha256"] = array_checksum(contiguous)
    return result


def _read_numeric(
    parent: h5py.Group, name: str, *, required: bool = True
) -> tuple[np.ndarray | None, bool]:
    if name not in parent:
        if required:
            raise PackageValidationError(f"missing numeric dataset {parent.name}/{name}")
        return None, True
    dataset = parent[name]
    if not isinstance(dataset, h5py.Dataset) or dataset.dtype.kind not in "iufb":
        raise PackageValidationError(f"{dataset.name} must be a numeric dataset")
    value = np.asarray(dataset[()])
    expected = str(dataset.attrs.get("sha256", ""))
    valid = bool(expected) and expected == array_checksum(value)
    return value, valid


def _write_dataset(parent: h5py.Group, dataset: Dataset | GenericCurve) -> None:
    group = parent.create_group(dataset.id)
    group.attrs["dataset_sha256"] = dataset_checksum(dataset)
    data_group = group.create_group("data")
    if isinstance(dataset, Dataset):
        _create_numeric(data_group, "Q", dataset.q)
        _create_numeric(data_group, "I", dataset.intensity)
        if dataset.uncertainty is not None:
            _create_numeric(data_group, "Idev", dataset.uncertainty)
        if dataset.dq is not None:
            _create_numeric(data_group, "Qdev", dataset.dq)
    else:
        _create_numeric(data_group, "x", dataset.x)
        _create_numeric(data_group, "y", dataset.y)
        if dataset.dx is not None:
            _create_numeric(data_group, "dx", dataset.dx)
        if dataset.dy is not None:
            _create_numeric(data_group, "dy", dataset.dy)
    _write_json(group, "metadata", dataset.metadata_dict())


def _write_snapshot(parent: h5py.Group, snapshot: PlotSeries) -> None:
    group = parent.create_group(snapshot.series_id)
    group.attrs["dataset_id"] = snapshot.dataset_id
    group.attrs["transform_id"] = snapshot.transform_id
    group.attrs["transform_version"] = snapshot.transform_version
    data_group = group.create_group("snapshot")
    _create_numeric(data_group, "x", snapshot.x)
    _create_numeric(data_group, "y", snapshot.y)
    _create_numeric(data_group, "source_indices", snapshot.source_indices)
    if snapshot.dx is not None:
        _create_numeric(data_group, "dx", snapshot.dx)
    if snapshot.dy is not None:
        _create_numeric(data_group, "dy", snapshot.dy)
    _write_json(
        group,
        "metadata",
        {
            "label": snapshot.label,
            "x_label": snapshot.x_label,
            "y_label": snapshot.y_label,
            "x_unit": snapshot.x_unit,
            "y_unit": snapshot.y_unit,
            "warnings": snapshot.warnings,
            "archived": True,
            "y_semantic": snapshot.y_semantic,
        },
    )


def _check_no_external_links(handle: h5py.File) -> None:
    external: list[str] = []

    def walk(group: h5py.Group) -> None:
        for name in group.keys():
            link = group.get(name, getlink=True)
            full_name = f"{group.name.rstrip('/')}/{name}"
            if isinstance(link, h5py.ExternalLink):
                external.append(full_name)
                continue
            if isinstance(link, h5py.SoftLink):
                continue
            value = group.get(name, getclass=False)
            if isinstance(value, h5py.Group):
                walk(value)

    walk(handle)
    if external:
        raise PackageValidationError(
            "external HDF5 links are not permitted: " + ", ".join(external)
        )


def is_package(path: str | Path) -> bool:
    """Whether *path* is a Bernardyn graph package, by its format attribute.

    Cheap enough for drops and file-open events: reads one root attribute.
    Any read failure means "not a package" (the caller treats the file as data).
    """
    candidate = Path(path)
    if not candidate.is_file() or candidate.suffix.lower() not in (".h5", ".hdf5"):
        return False
    try:
        with SOURCE_ACCESS_LOCK, h5py.File(candidate, "r") as handle:
            magic = handle.attrs.get("bernardyn_format", "")
    except (OSError, KeyError, ValueError):
        return False
    if isinstance(magic, bytes):
        magic = magic.decode("utf-8", errors="replace")
    return magic == FORMAT_MAGIC


def _validate_structure(handle: h5py.File) -> None:
    magic = handle.attrs.get("bernardyn_format", "")
    if isinstance(magic, bytes):
        magic = magic.decode("utf-8", errors="replace")
    if magic != FORMAT_MAGIC:
        raise PackageValidationError("not a Bernardyn graph package")
    if handle.attrs.get("container_kind") not in ("graph", "workspace"):
        raise PackageValidationError("container_kind must be 'graph' or 'workspace'")
    for group in ("manifest", "environment", "datasets", "graphs"):
        if group not in handle or not isinstance(handle[group], h5py.Group):
            raise PackageValidationError(f"missing required group /{group}")
    _check_no_external_links(handle)


def save_package(
    path: str | Path,
    workspace: Workspace,
    snapshots: Mapping[str, Mapping[str, PlotSeries]],
    *,
    graph_ids: Iterable[str] | None = None,
    previews: Mapping[str, bytes] | None = None,
    renderer_data: Mapping[str, Mapping[str, np.ndarray]] | None = None,
) -> Path:
    """Atomically save one graph or a graph collection with embedded data."""
    workspace.validate()
    destination = ensure_package_suffix(path).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    chosen_ids = (
        list(graph_ids) if graph_ids is not None else [graph.id for graph in workspace.graphs]
    )
    if not chosen_ids:
        raise ValueError("at least one graph must be saved")
    chosen_graphs = [workspace.graph(graph_id) for graph_id in chosen_ids]
    referenced_ids = {series.dataset_id for graph in chosen_graphs for series in graph.series}
    # A workspace is also a reusable canonical-data catalog. A single-graph
    # export remains self-contained and includes only its referenced curves.
    if graph_ids is None:
        referenced_ids = set(workspace.datasets)
    for graph in chosen_graphs:
        missing = [
            series.id for series in graph.series if series.id not in snapshots.get(graph.id, {})
        ]
        if missing:
            raise ValueError(f"graph {graph.title!r} has unresolved series: {', '.join(missing)}")

    temp_file = tempfile.NamedTemporaryFile(
        prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent, delete=False
    )
    temp_path = Path(temp_file.name)
    temp_file.close()
    try:
        created_utc = _utc_now()
        if destination.exists():
            try:
                with h5py.File(destination, "r") as previous:
                    if previous.attrs.get("bernardyn_format") == FORMAT_MAGIC:
                        created_utc = str(previous.attrs.get("created_utc", created_utc))
            except OSError:
                pass
        with h5py.File(temp_path, "w", libver="latest", track_order=True) as handle:
            now = _utc_now()
            handle.attrs["bernardyn_format"] = FORMAT_MAGIC
            handle.attrs["schema_version"] = np.int32(SCHEMA_VERSION)
            handle.attrs["container_kind"] = "graph" if len(chosen_graphs) == 1 else "workspace"
            handle.attrs["content_uuid"] = workspace.id
            handle.attrs["created_utc"] = created_utc
            handle.attrs["updated_utc"] = now
            handle.attrs["created_with"] = __version__
            handle.attrs["minimum_reader_version"] = MIN_READER_VERSION

            manifest = handle.create_group("manifest")
            _write_json(
                manifest,
                "document",
                {
                    "workspace_id": workspace.id,
                    "title": workspace.title,
                    "description": workspace.description,
                    "graph_ids": chosen_ids,
                    "dataset_ids": sorted(referenced_ids),
                    "active_graph_id": (
                        workspace.active_graph_id
                        if workspace.active_graph_id in chosen_ids
                        else chosen_ids[0]
                    ),
                    "layout_state": workspace.layout_state if len(chosen_graphs) > 1 else None,
                },
            )
            environment = handle.create_group("environment")
            _write_json(environment, "document", environment_manifest())
            data_root = handle.create_group("datasets")
            for dataset_id in sorted(referenced_ids):
                _write_dataset(data_root, workspace.datasets[dataset_id])

            graphs_root = handle.create_group("graphs")
            for graph in chosen_graphs:
                graph_group = graphs_root.create_group(graph.id)
                graph_group.attrs["renderer_id"] = graph.renderer_id
                graph_group.attrs["renderer_version"] = str(
                    graph.renderer_config.get("renderer_version", "1.0")
                )
                _write_json(graph_group, "document", graph.to_dict())
                series_group = graph_group.create_group("series")
                for series in graph.series:
                    _write_snapshot(series_group, snapshots[graph.id][series.id])
                preview = (previews or {}).get(graph.id)
                if preview:
                    if not preview.startswith(PNG_SIGNATURE):
                        raise ValueError(f"preview for graph {graph.id} is not a PNG image")
                    preview_ds = graph_group.create_dataset(
                        "preview", data=np.frombuffer(preview, dtype=np.uint8), compression="gzip"
                    )
                    preview_ds.attrs["mime_type"] = "image/png"
                    preview_ds.attrs["sha256"] = hashlib.sha256(preview).hexdigest()
                graph_renderer_data = (renderer_data or {}).get(graph.id, {})
                if graph_renderer_data:
                    renderer_group = graph_group.create_group("renderer-data")
                    for name, value in graph_renderer_data.items():
                        if "/" in name or not name:
                            raise ValueError(f"invalid renderer-data name {name!r}")
                        _create_numeric(renderer_group, name, np.asarray(value))
            handle.flush()
        # Windows requires a writable file descriptor for ``os.fsync``.  The
        # package was just closed by h5py, so reopening read/write is safe and
        # keeps the durability check portable across all supported platforms.
        with temp_path.open("r+b") as stream:
            os.fsync(stream.fileno())
        validated = load_package(temp_path)
        if validated.warnings:
            raise PackageValidationError(
                "new package failed validation: " + "; ".join(validated.warnings)
            )
        os.replace(temp_path, destination)
        try:
            directory_fd = os.open(destination.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            # Directory fsync is unavailable on some supported platforms.
            pass
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
    return destination


SCATTERING_METADATA_KEYS = frozenset(
    {
        "canonical_type",
        "id",
        "kind",
        "label",
        "q_unit",
        "intensity_unit",
        "uncertainty_kind",
        "metadata",
        "provenance",
        "source_fingerprint",
    }
)
GENERIC_METADATA_KEYS = frozenset(
    {
        "canonical_type",
        "id",
        "label",
        "role",
        "x_semantic",
        "y_semantic",
        "x_label",
        "y_label",
        "x_unit",
        "y_unit",
        "uncertainty_kind",
        "metadata",
        "provenance",
        "source_fingerprint",
    }
)


def _metadata_extras(metadata: Mapping[str, Any], known: frozenset[str]) -> dict[str, Any]:
    """Keep dataset metadata keys from newer writers so a resave retains them."""
    return {key: value for key, value in metadata.items() if key not in known}


def _read_dataset(
    group: h5py.Group, warnings: list[str], notices: list[str] | None = None
) -> tuple[Dataset | GenericCurve, bool]:
    metadata = _read_json(group, "metadata")
    data_group = group.get("data")
    if not isinstance(data_group, h5py.Group):
        raise PackageValidationError(f"missing data group in {group.name}")
    expected = str(group.attrs.get("dataset_sha256", ""))
    canonical_type = str(metadata.get("canonical_type", "scattering_curve_v1"))
    if canonical_type == "generic_curve_v2":
        x, x_ok = _read_numeric(data_group, "x")
        y, y_ok = _read_numeric(data_group, "y")
        dx, dx_ok = _read_numeric(data_group, "dx", required=False)
        dy, dy_ok = _read_numeric(data_group, "dy", required=False)
        valid = x_ok and y_ok and dx_ok and dy_ok
        dataset = GenericCurve(
            id=str(metadata.get("id", group.name.rsplit("/", 1)[-1])),
            x=x,
            y=y,
            dx=dx,
            dy=dy,
            label=str(metadata.get("label", "Curve")),
            role=CurveRole.from_file(metadata.get("role", CurveRole.DISTRIBUTION.value)),
            x_semantic=str(metadata.get("x_semantic", "generic_x")),
            y_semantic=str(metadata.get("y_semantic", "generic_y")),
            x_label=str(metadata.get("x_label", "X")),
            y_label=str(metadata.get("y_label", "Y")),
            x_unit=str(metadata.get("x_unit", "")),
            y_unit=str(metadata.get("y_unit", "")),
            uncertainty_kind=metadata.get("uncertainty_kind"),
            metadata=metadata.get("metadata", {}),
            provenance=metadata.get("provenance", {}),
            source_fingerprint=metadata.get("source_fingerprint"),
            extras=_metadata_extras(metadata, GENERIC_METADATA_KEYS),
        )
    elif canonical_type == "scattering_curve_v1":
        q, q_ok = _read_numeric(data_group, "Q")
        intensity, i_ok = _read_numeric(data_group, "I")
        uncertainty, e_ok = _read_numeric(data_group, "Idev", required=False)
        dq, dq_ok = _read_numeric(data_group, "Qdev", required=False)
        valid = q_ok and i_ok and e_ok and dq_ok
        dataset = Dataset(
            id=str(metadata.get("id", group.name.rsplit("/", 1)[-1])),
            kind=DatasetKind(metadata.get("kind", DatasetKind.CURVE_1D.value)),
            q=q,
            intensity=intensity,
            uncertainty=uncertainty,
            dq=dq,
            label=str(metadata.get("label", "Dataset")),
            q_unit=str(metadata.get("q_unit", "1/angstrom")),
            intensity_unit=str(metadata.get("intensity_unit", "1/cm")),
            uncertainty_kind=metadata.get("uncertainty_kind"),
            metadata=metadata.get("metadata", {}),
            provenance=metadata.get("provenance", {}),
            source_fingerprint=metadata.get("source_fingerprint"),
            extras=_metadata_extras(metadata, SCATTERING_METADATA_KEYS),
        )
    else:
        raise PackageValidationError(f"unsupported canonical dataset type {canonical_type!r}")
    if isinstance(dataset, GenericCurve) and not dataset.role.known:
        (warnings if notices is None else notices).append(
            f"{dataset.label}: curve role {dataset.role.value!r} comes from a newer Bernardyn; "
            "it is shown as a plain X/Y curve and kept unchanged when saved"
        )
    valid &= bool(expected) and expected == dataset_checksum(dataset)
    if not valid:
        warnings.append(f"canonical dataset checksum failed for {dataset.label}")
    return dataset, valid


def _read_snapshot(group: h5py.Group, warnings: list[str]) -> PlotSeries | None:
    data_group = group.get("snapshot")
    if not isinstance(data_group, h5py.Group):
        warnings.append(f"missing snapshot group {group.name}")
        return None
    x, x_ok = _read_numeric(data_group, "x")
    y, y_ok = _read_numeric(data_group, "y")
    indices, indices_ok = _read_numeric(data_group, "source_indices")
    dx, dx_ok = _read_numeric(data_group, "dx", required=False)
    dy, dy_ok = _read_numeric(data_group, "dy", required=False)
    if not all((x_ok, y_ok, indices_ok, dx_ok, dy_ok)):
        warnings.append(f"snapshot checksum failed for {group.name}")
        return None
    # A snapshot is derived data: a missing attribute, bad metadata JSON or
    # mismatched array lengths mean "recompute it", as a checksum failure
    # does, not a raw KeyError for the whole package (review 2026-12, L22).
    try:
        return _snapshot_from(group, x, y, dx, dy, indices)
    except (KeyError, ValueError, TypeError, PackageValidationError) as exc:
        warnings.append(f"snapshot unreadable for {group.name}: {exc}")
        return None


def _snapshot_from(group: h5py.Group, x, y, dx, dy, indices) -> PlotSeries:
    metadata = _read_json(group, "metadata")
    if not isinstance(metadata, dict):
        raise ValueError("snapshot metadata is not a JSON object")
    return PlotSeries(
        series_id=group.name.rsplit("/", 1)[-1],
        dataset_id=str(group.attrs["dataset_id"]),
        x=x,
        y=y,
        dx=dx,
        dy=dy,
        source_indices=np.asarray(indices, dtype=np.int64),
        label=str(metadata.get("label", "")),
        x_label=str(metadata.get("x_label", "")),
        y_label=str(metadata.get("y_label", "")),
        x_unit=str(metadata.get("x_unit", "")),
        y_unit=str(metadata.get("y_unit", "")),
        transform_id=str(group.attrs.get("transform_id", "raw")),
        transform_version=str(group.attrs.get("transform_version", "1.0")),
        warnings=tuple(metadata.get("warnings", [])),
        archived=True,
        y_semantic=str(metadata.get("y_semantic", "")),
    )


def _read_previews(handle: h5py.File) -> dict[str, bytes]:
    result: dict[str, bytes] = {}
    graphs = handle.get("graphs")
    if not isinstance(graphs, h5py.Group):
        return result
    for graph_id, graph_group in graphs.items():
        if isinstance(graph_group, h5py.Group) and "preview" in graph_group:
            value = np.asarray(graph_group["preview"][()], dtype=np.uint8).tobytes()
            expected = str(graph_group["preview"].attrs.get("sha256", ""))
            if value.startswith(PNG_SIGNATURE) and (
                not expected or hashlib.sha256(value).hexdigest() == expected
            ):
                result[graph_id] = value
    return result


def load_package(path: str | Path) -> LoadedPackage:
    source = Path(path).expanduser().resolve()
    warnings: list[str] = []
    notices: list[str] = []
    with h5py.File(source, "r") as handle:
        _validate_structure(handle)
        schema_version = int(handle.attrs.get("schema_version", 0))
        manifest = _read_json(handle["manifest"], "document")
        previews = _read_previews(handle)
        if schema_version > SCHEMA_VERSION:
            workspace = Workspace(
                id=str(manifest.get("workspace_id", new_id())),
                title=str(manifest.get("title", source.stem)),
                description=str(manifest.get("description", "")),
            )
            return LoadedPackage(
                workspace=workspace,
                previews=previews,
                warnings=[
                    f"package schema {schema_version} is newer than supported schema {SCHEMA_VERSION}"
                ],
                future_schema=True,
                path=source,
            )
        if schema_version < 1:
            raise PackageValidationError(f"unsupported package schema {schema_version}")

        datasets: dict[str, Dataset | GenericCurve] = {}
        valid_datasets: dict[str, bool] = {}
        for dataset_id in manifest.get("dataset_ids", []):
            if dataset_id not in handle["datasets"]:
                raise PackageValidationError(f"manifest references missing dataset {dataset_id}")
            try:
                dataset, valid = _read_dataset(handle["datasets"][dataset_id], warnings, notices)
            except (KeyError, TypeError, ValueError) as exc:
                raise PackageValidationError(f"invalid dataset {dataset_id}: {exc}") from exc
            datasets[dataset.id] = dataset
            valid_datasets[dataset.id] = valid

        graphs: list[GraphDocument] = []
        snapshots: dict[str, dict[str, PlotSeries]] = {}
        renderer_data: dict[str, dict[str, np.ndarray]] = {}
        read_only_graphs: set[str] = set()
        for graph_id in manifest.get("graph_ids", []):
            if graph_id not in handle["graphs"]:
                raise PackageValidationError(f"manifest references missing graph {graph_id}")
            group = handle["graphs"][graph_id]
            try:
                graph = GraphDocument.from_dict(_read_json(group, "document"))
            except (KeyError, TypeError, ValueError) as exc:
                raise PackageValidationError(f"invalid graph document {graph_id}: {exc}") from exc
            if graph.preserved_annotations:
                kinds = sorted({str(item.get("kind")) for item in graph.preserved_annotations})
                notices.append(
                    f"{graph.title}: {len(graph.preserved_annotations)} annotation(s) of a kind "
                    f"from a newer Bernardyn ({', '.join(kinds)}) are not shown but are kept "
                    "when saved"
                )
            graphs.append(graph)
            graph_snapshots: dict[str, PlotSeries] = {}
            series_root = group.get("series")
            if not isinstance(series_root, h5py.Group):
                raise PackageValidationError(f"missing series group for graph {graph_id}")
            for series in graph.series:
                snapshot_group = series_root.get(series.id)
                snapshot = (
                    _read_snapshot(snapshot_group, warnings)
                    if isinstance(snapshot_group, h5py.Group)
                    else None
                )
                if snapshot is not None:
                    if snapshot.dataset_id != series.dataset_id:
                        warnings.append(f"snapshot dataset reference failed for {series.id}")
                        snapshot = None
                    elif snapshot.transform_id != series.transform_id:
                        warnings.append(f"snapshot transform reference failed for {series.id}")
                        snapshot = None
                if snapshot is not None:
                    graph_snapshots[series.id] = snapshot
                if not valid_datasets.get(series.dataset_id, False) and snapshot is not None:
                    read_only_graphs.add(graph.id)
                if not valid_datasets.get(series.dataset_id, False) and snapshot is None:
                    raise PackageValidationError(
                        f"graph {graph.title!r} has neither valid canonical data nor a valid snapshot"
                    )
            snapshots[graph.id] = graph_snapshots
            renderer_group = group.get("renderer-data")
            if isinstance(renderer_group, h5py.Group):
                renderer_data[graph.id] = {}
                for name, value in renderer_group.items():
                    if not isinstance(value, h5py.Dataset):
                        raise PackageValidationError(f"renderer data {value.name} must be numeric")
                    array, valid = _read_numeric(renderer_group, name)
                    if not valid:
                        warnings.append(f"renderer-data checksum failed for {value.name}")
                    elif array is not None:
                        renderer_data[graph.id][name] = array

        try:
            workspace = Workspace(
                id=str(manifest.get("workspace_id", handle.attrs.get("content_uuid", new_id()))),
                title=str(manifest.get("title", source.stem)),
                description=str(manifest.get("description", "")),
                datasets=datasets,
                graphs=graphs,
                active_graph_id=manifest.get("active_graph_id"),
                layout_state=manifest.get("layout_state"),
                dirty=False,
            )
        except (TypeError, ValueError) as exc:
            raise PackageValidationError(f"invalid workspace: {exc}") from exc
    return LoadedPackage(
        workspace=workspace,
        snapshots=snapshots,
        previews=previews,
        renderer_data=renderer_data,
        read_only_graphs=read_only_graphs,
        warnings=warnings,
        path=source,
        notices=notices,
    )


def import_graphs(
    target: Workspace,
    loaded: LoadedPackage,
    graph_ids: Iterable[str],
) -> tuple[dict[str, str], dict[str, dict[str, PlotSeries]]]:
    """Import graphs and referenced datasets, remapping conflicting UUIDs."""
    dataset_map: dict[str, str] = {}
    graph_map: dict[str, str] = {}
    imported_snapshots: dict[str, dict[str, PlotSeries]] = {}
    chosen = [loaded.workspace.graph(graph_id) for graph_id in graph_ids]
    referenced = {series.dataset_id for graph in chosen for series in graph.series}
    for dataset_id in referenced:
        incoming = loaded.workspace.datasets[dataset_id]
        if dataset_id not in target.datasets:
            target.add_dataset(incoming)
            dataset_map[dataset_id] = dataset_id
        elif dataset_checksum(target.datasets[dataset_id]) == dataset_checksum(incoming):
            dataset_map[dataset_id] = dataset_id
        else:
            replacement_id = new_id()
            target.add_dataset(replace(incoming, id=replacement_id))
            dataset_map[dataset_id] = replacement_id

    existing_graph_ids = {graph.id for graph in target.graphs}
    for graph in chosen:
        replacement_graph_id = graph.id if graph.id not in existing_graph_ids else new_id()
        graph_map[graph.id] = replacement_graph_id
        new_series: list[SeriesView] = []
        snapshot_map: dict[str, PlotSeries] = {}
        for series in graph.series:
            replacement_series_id = new_id()
            new_series.append(
                replace(
                    series,
                    id=replacement_series_id,
                    dataset_id=dataset_map[series.dataset_id],
                )
            )
            old_snapshot = loaded.snapshots.get(graph.id, {}).get(series.id)
            if old_snapshot is not None:
                snapshot_map[replacement_series_id] = replace(
                    old_snapshot,
                    series_id=replacement_series_id,
                    dataset_id=dataset_map[series.dataset_id],
                )
        config = dict(graph.renderer_config)
        # 3-D graphs key series positions by series id; follow the new ids,
        # as duplicate_graph does.
        if isinstance(config.get("series_positions"), Mapping):
            series_ids = {old.id: new.id for old, new in zip(graph.series, new_series, strict=True)}
            config["series_positions"] = {
                series_ids.get(key, key): value for key, value in config["series_positions"].items()
            }
        target.add_graph(
            replace(
                graph, id=replacement_graph_id, series=tuple(new_series), renderer_config=config
            )
        )
        imported_snapshots[replacement_graph_id] = snapshot_map
        existing_graph_ids.add(replacement_graph_id)
    return graph_map, imported_snapshots
