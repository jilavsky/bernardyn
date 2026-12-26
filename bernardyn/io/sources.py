"""Read-only scattering-data discovery and loading.

The adapters prefer PyIrena's mature readers when the compatible public or
legacy API is installed, and retain a small standard-HDF5/text fallback so
portable Bernardyn packages are not coupled to GUI-private PyIrena code.
"""

from __future__ import annotations

import hashlib
import logging
import math
import warnings
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from uuid import NAMESPACE_URL, uuid5

import h5py
import numpy as np

from bernardyn.core.models import (
    UNCERTAINTY_ESTIMATED,
    UNCERTAINTY_MEASURED,
    UNCERTAINTY_PARTLY_ESTIMATED,
    Dataset,
    json_value,
)
from bernardyn.core.registry import Registry
from bernardyn.core.units import inverse_angstrom_scale
from bernardyn.io.access import serialized

__all__ = [
    "HDF5SourceAdapter",
    "MISSING_INTENSITY_UNIT",
    "SIMPLE_FIT_VIEW_PARAMETERS",
    "ScatteringLocation",
    "ScatteringRecord",
    "SourceAdapter",
    "SourceRegistry",
    "TextSourceAdapter",
    "builtin_sources",
    "q_unit_scale",
]

log = logging.getLogger(__name__)


def q_unit_scale(unit: str | None) -> float | None:
    """Factor converting Q in *unit* to Å⁻¹, or None for an unrecognised unit."""
    return inverse_angstrom_scale("" if unit is None else str(unit).strip())


def _location_id(path: Path, internal_path: str | None) -> str:
    return str(uuid5(NAMESPACE_URL, f"{path.resolve()}::{internal_path or ''}"))


def _fingerprint(path: Path) -> str:
    stat = path.stat()
    value = f"{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}".encode()
    return hashlib.sha256(value).hexdigest()


def _decode(value: Any) -> Any:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, np.ndarray):
        return [_decode(item) for item in value.tolist()]
    if isinstance(value, np.generic):
        return _decode(value.item())
    return json_value(value)


def _attrs(obj: h5py.Group | h5py.Dataset) -> dict[str, Any]:
    return {str(key): _decode(value) for key, value in obj.attrs.items()}


#: Intensity unit given to data whose file states none.  Text files never
#: carry a unit, and HDF5 arrays may lack the ``units`` attribute.  Such data
#: used to be labelled cm⁻¹ and to count as compatible with calibrated data,
#: so the mixed-unit warning never fired (review 2026-12, M22); they are
#: now arbitrary units, flagged ``intensity_unit_missing`` in metadata and
#: provenance, as a missing Q unit is.
MISSING_INTENSITY_UNIT = "arb"

_INTENSITY_NAMES = ("i", "intensity", "r", "data")


def _stated_unit(attrs: Mapping[str, Any]) -> str | None:
    """The ``units`` attribute as text, or None when absent or blank."""
    unit = str(_decode(attrs.get("units")) or "").strip()
    return unit or None


def _intensity_unit(attrs: Mapping[str, Any]) -> tuple[str, bool]:
    """(unit, missing) for an intensity array's attributes."""
    unit = _stated_unit(attrs)
    return (unit, False) if unit is not None else (MISSING_INTENSITY_UNIT, True)


def _group_unit_metadata(group: h5py.Group) -> dict[str, Any]:
    """Q and intensity unit hints for one open group, without reading arrays."""
    names = {key.lower(): key for key in group.keys()}
    info: dict[str, Any] = {}
    q_name = next((names[key] for key in ("q", "qvec", "q_vector") if key in names), None)
    if q_name is not None and isinstance(group[q_name], h5py.Dataset):
        unit = _decode(group[q_name].attrs.get("units"))
        info.update({"q_unit_missing": not bool(str(unit or "").strip()), "q_unit": unit})
    signal = _decode(group.attrs.get("signal"))
    i_name = (
        signal
        if isinstance(signal, str) and signal in group
        else next((names[key] for key in _INTENSITY_NAMES if key in names), None)
    )
    if i_name is not None and isinstance(group[i_name], h5py.Dataset):
        info["intensity_unit_missing"] = _stated_unit(group[i_name].attrs) is None
    return info


def _unit_metadata(
    path: Path, internal_paths: list[str | None]
) -> dict[str | None, dict[str, Any]]:
    """Unit hints for several groups of one file, opening it once."""
    found: dict[str | None, dict[str, Any]] = {}
    try:
        with h5py.File(path, "r") as handle:
            for internal_path in internal_paths:
                if not internal_path:
                    continue
                try:
                    group = handle[internal_path]
                except KeyError:
                    continue
                if isinstance(group, h5py.Group):
                    found[internal_path] = _group_unit_metadata(group)
    except OSError:
        return {}
    return found


#: pyIrena Simple Fits models whose fitted parameters *are* the Guinier I0
#: and Rg used by the Dimensionless Kratky view.  Other models reuse the names
#: for different quantities: Guinier Sheet's I0 is the prefactor of I·Q² and
#: its Rg the sheet parameter, Guinier Rod's I0 the prefactor of I·Q.  Debye
#: Polymer Chain has a true Rg but no I0 (its "Scale" is not I(0)).
SIMPLE_FIT_VIEW_PARAMETERS: dict[str, tuple[str, ...]] = {
    "Guinier": ("I0", "Rg"),
    "Debye Polymer Chain": ("Rg",),
}


_SIMPLE_FIT_CACHE: dict[tuple[str, int, int], dict[str, Any] | None] = {}
_SIMPLE_FIT_CACHE_SIZE = 64


def _simple_fit_result(path: Path) -> dict[str, Any] | None:
    """The file's pyIrena Simple Fits result, read once per file version.

    Every curve of a file used to reopen it for this (two or more extra
    opens per file on SSHFS; review 2026-12, C1).  Keyed by size and
    modification time, like the result readers' cache.
    """
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    if key in _SIMPLE_FIT_CACHE:
        return _SIMPLE_FIT_CACHE[key]
    try:
        from pyirena.io.nxcansas_simple_fits import load_simple_fit_results

        result = load_simple_fit_results(path)
    except (ImportError, KeyError, OSError, ValueError):
        result = None
    if len(_SIMPLE_FIT_CACHE) >= _SIMPLE_FIT_CACHE_SIZE:
        _SIMPLE_FIT_CACHE.pop(next(iter(_SIMPLE_FIT_CACHE)))
    _SIMPLE_FIT_CACHE[key] = result
    return result


def _pyirena_fit_metadata(path: Path, variant: str) -> dict[str, Any]:
    """View parameters from the file's pyIrena Simple Fits result.

    Only models listed in ``SIMPLE_FIT_VIEW_PARAMETERS`` contribute, and only
    the parameters listed there.  The result belongs to the file, not to one
    curve, so every (non slit-smeared) curve of the file receives it; the
    graph note names the model so this stays visible.
    """
    if variant == "slit-smeared":
        return {}
    result = _simple_fit_result(path)
    if result is None:
        return {}
    if not result or not result.get("found", True):
        return {}
    model = result.get("model")
    accepted = SIMPLE_FIT_VIEW_PARAMETERS.get(str(model or ""), ())
    params = result.get("params", {}) or {}
    values: dict[str, float] = {}
    for key in accepted:
        try:
            value = float(params.get(key))
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            values[key] = value
    if not values:
        return {}
    return {
        **values,
        "pyirena_simple_fit": {
            "model": model,
            "params": values,
            "timestamp": result.get("timestamp"),
        },
    }


@dataclass(frozen=True)
class ScatteringLocation:
    path: Path
    adapter_id: str
    internal_path: str | None = None
    display_name: str = ""
    variant: str = "default"
    metadata: Mapping[str, Any] = field(default_factory=dict)
    id: str = ""

    def __post_init__(self) -> None:
        path = Path(self.path).expanduser().resolve()
        object.__setattr__(self, "path", path)
        object.__setattr__(self, "id", self.id or _location_id(path, self.internal_path))
        object.__setattr__(self, "display_name", self.display_name or path.name)
        object.__setattr__(self, "metadata", dict(self.metadata))


def _dataset_label(location: ScatteringLocation) -> str:
    """Use the NXcanSAS sample group for a compact, distinct curve label."""
    parts = [part for part in (location.internal_path or "").split("/") if part]
    if len(parts) >= 2 and parts[-1].lower() == "sasdata":
        sample = parts[-2]
        if sample.lower() not in {"entry", "data"}:
            return sample
    return location.path.name


@dataclass(frozen=True)
class ScatteringRecord:
    q: np.ndarray
    intensity: np.ndarray
    uncertainty: np.ndarray | None = None
    dq: np.ndarray | None = None
    q_unit: str = "1/angstrom"
    intensity_unit: str = "1/cm"
    label: str = "Dataset"
    metadata: Mapping[str, Any] = field(default_factory=dict)
    provenance: Mapping[str, Any] = field(default_factory=dict)
    source_fingerprint: str | None = None
    # See Dataset.uncertainty_kind.  Each adapter states it explicitly.
    uncertainty_kind: str | None = None

    def to_dataset(self) -> Dataset:
        """Convert Q and dQ to Å⁻¹, the canonical Bernardyn unit.

        Raises:
            ValueError: if ``q_unit`` is not a recognised inverse length.  An
                explicitly stored unit is never relabelled as Å⁻¹ without
                conversion; a genuinely missing unit is resolved earlier by
                the adapter from the user's Q-unit assumption.
        """
        original_unit = str(self.q_unit).strip()
        scale = q_unit_scale(original_unit)
        if scale is None:
            raise ValueError(
                f"{self.label}: Q unit {original_unit!r} is not a recognised inverse "
                "length (for example 1/angstrom, 1/nm or 1/m); the data were not loaded"
            )
        metadata = dict(self.metadata)
        metadata["q_unit_conversion"] = {
            "original_unit": original_unit,
            "canonical_unit": "1/angstrom",
            "scale": scale,
            # Kept for packages written before unknown units were refused.
            "assumed_inverse_angstrom": False,
        }
        return Dataset(
            q=np.asarray(self.q, dtype=float) * scale,
            intensity=self.intensity,
            uncertainty=self.uncertainty,
            dq=None if self.dq is None else np.asarray(self.dq, dtype=float) * scale,
            label=self.label,
            q_unit="1/angstrom",
            intensity_unit=self.intensity_unit,
            metadata=metadata,
            provenance=self.provenance,
            source_fingerprint=self.source_fingerprint,
            uncertainty_kind=None if self.uncertainty is None else self.uncertainty_kind,
        )


def _stored_uncertainty_kind(uncertainty: Any) -> str | None:
    """HDF5 uncertainties are read as stored, never synthesised."""
    return None if uncertainty is None else UNCERTAINTY_MEASURED


class SourceAdapter(Protocol):
    id: str
    suffixes: tuple[str, ...]

    def discover(self, path: Path) -> list[ScatteringLocation]: ...

    def load(
        self,
        location: ScatteringLocation,
        *,
        q_unit: str = "1/A",
        error_fraction: float = 0.05,
    ) -> ScatteringRecord: ...


class SourceRegistry(Registry[SourceAdapter]):
    def __init__(self) -> None:
        super().__init__("bernardyn.sources")

    def adapter_for(self, path: Path) -> SourceAdapter:
        suffix = Path(path).suffix.lower()
        for adapter in self:
            if suffix in adapter.suffixes:
                return adapter
        raise ValueError(f"no source adapter supports {path}")

    @serialized
    def discover_path(self, path: str | Path) -> list[ScatteringLocation]:
        resolved = Path(path).expanduser().resolve()
        return self.adapter_for(resolved).discover(resolved)

    def preferred_locations(self, path: str | Path) -> list[ScatteringLocation]:
        """Return the normal plotting choice for one source file.

        PyIrena orders NXcanSAS discovery with the NeXus ``@default`` SASdata
        first and suppresses slit-smeared siblings for its normal data path.
        Bernardyn follows that convention for file-list loading: one main
        curve per file, no picker dialog.  Explicit dataset browsing remains
        available for the occasional non-default curve.
        """
        return self.select_preferred_locations(self.discover_path(path))

    @staticmethod
    def select_preferred_locations(
        locations: list[ScatteringLocation],
    ) -> list[ScatteringLocation]:
        """Select the normal primary curve from already-discovered locations."""
        if not locations:
            return []
        non_smeared = [location for location in locations if location.variant != "slit-smeared"]
        return [non_smeared[0] if non_smeared else locations[0]]

    @serialized
    def load_location(self, location: ScatteringLocation, **options: Any) -> ScatteringRecord:
        return self.get(location.adapter_id).load(location, **options)


class HDF5SourceAdapter:
    id = "hdf5"
    suffixes = (".h5", ".hdf5", ".hdf", ".nxs")

    def discover(self, path: Path) -> list[ScatteringLocation]:
        if not path.is_file():
            raise FileNotFoundError(path)
        # pyIrena can report a whole file it does not understand as one
        # location without a group ("simple-hdf5"); such a location cannot be
        # loaded, so fall through to the built-in visitor (and from there to
        # the Map HDF5 arrays dialog) instead.
        pyirena_locations = [
            location for location in self._discover_with_pyirena(path) if location.internal_path
        ]
        if pyirena_locations:
            return pyirena_locations
        locations: list[ScatteringLocation] = []
        with h5py.File(path, "r") as handle:

            def visitor(name: str, obj: h5py.Group | h5py.Dataset) -> None:
                if not isinstance(obj, h5py.Group):
                    return
                names = {key.lower(): key for key in obj.keys()}
                q_name = next(
                    (names[key] for key in ("q", "qvec", "q_vector") if key in names), None
                )
                i_name = next(
                    (names[key] for key in ("i", "intensity", "r", "data") if key in names), None
                )
                if q_name is None or i_name is None:
                    return
                if not isinstance(obj[q_name], h5py.Dataset) or not isinstance(
                    obj[i_name], h5py.Dataset
                ):
                    return
                group_path = f"/{name}" if name else "/"
                locations.append(
                    ScatteringLocation(
                        path=path,
                        adapter_id=self.id,
                        internal_path=group_path,
                        display_name=f"{path.name}: {group_path}",
                        variant="slit-smeared" if "smr" in name.lower() else "default",
                        metadata={
                            "mapping": {"q": q_name, "intensity": i_name},
                            **_group_unit_metadata(obj),
                        },
                    )
                )

            handle.visititems(visitor)
        if not locations:
            raise ValueError(f"no recognizable 1D scattering datasets found in {path.name}")
        return self._prefer_sasdata_locations(locations)

    @staticmethod
    def _prefer_sasdata_locations(
        locations: list[ScatteringLocation],
    ) -> list[ScatteringLocation]:
        """Use NXcanSAS SASdata curves when a file also exposes auxiliaries.

        Instrument files commonly contain Blank/QRS/background curves beside
        the actual NXcanSAS ``sasdata`` entry.  Those auxiliaries are not the
        normal plotting target.  If a file has SASdata groups, keep all of
        them (including an explicitly available slit-smeared sibling); for a
        simple HDF5 file without SASdata, retain every discoverable 1-D group.
        """
        sasdata = [
            location
            for location in locations
            if location.internal_path
            and location.internal_path.rstrip("/").lower().endswith("/sasdata")
        ]
        return sasdata or locations

    def _discover_with_pyirena(self, path: Path) -> list[ScatteringLocation]:
        try:
            from pyirena.io import discover_scattering

            discovered_locations = discover_scattering(path)
            units = _unit_metadata(path, [item.internal_path for item in discovered_locations])
            locations = [
                ScatteringLocation(
                    path=item.path,
                    adapter_id=self.id,
                    internal_path=item.internal_path,
                    display_name=item.display_name,
                    variant=item.variant,
                    metadata={
                        **dict(item.metadata),
                        "discovery_index": index,
                        **units.get(item.internal_path, {}),
                    },
                )
                for index, item in enumerate(discovered_locations)
            ]
            return self._prefer_sasdata_locations(locations)
        except (ImportError, ValueError):
            pass
        try:
            from pyirena.io.hdf5 import list_nxcansas_datasets

            discovered = list_nxcansas_datasets(str(path.parent), path.name, include_smr=True)
        except (ImportError, TypeError):
            try:
                from pyirena.io.hdf5 import list_nxcansas_datasets

                discovered = list_nxcansas_datasets(str(path.parent), path.name)
            except Exception:
                log.warning("Could not list NXcanSAS data in %s", path, exc_info=True)
                return []
        except Exception:
            log.warning("Could not list NXcanSAS data in %s", path, exc_info=True)
            return []
        units = _unit_metadata(path, [str(item["path"]) for item in discovered])
        locations = [
            ScatteringLocation(
                path=path,
                adapter_id=self.id,
                internal_path=str(item["path"]),
                display_name=f"{path.name}: {item.get('name', item['path'])}",
                variant="slit-smeared" if "smr" in str(item["path"]).lower() else "default",
                metadata={
                    "entry": item.get("entry"),
                    "name": item.get("name"),
                    **units.get(str(item["path"]), {}),
                },
            )
            for item in discovered
        ]
        return self._prefer_sasdata_locations(locations)

    def load(
        self,
        location: ScatteringLocation,
        *,
        q_unit: str = "1/A",
        error_fraction: float = 0.05,
    ) -> ScatteringRecord:
        # An explicit array mapping (Map HDF5 arrays, or a plain group found
        # by the built-in visitor) names the datasets to read; pyIrena's
        # readers would look for NXcanSAS structure and find none.
        if location.variant == "custom" or location.metadata.get("mapping"):
            return self._load_direct(location, q_unit=q_unit)
        first_error: ValueError | None = None
        try:
            from pyirena.io import ScatteringLocation as PyIrenaLocation
            from pyirena.io import load_scattering

            record = load_scattering(
                PyIrenaLocation(
                    location.path,
                    internal_path=location.internal_path,
                    display_name=location.display_name,
                    variant=location.variant,
                    metadata=location.metadata,
                ),
                q_unit=q_unit,
                error_fraction=error_fraction,
            )
            metadata = dict(record.metadata)
            metadata.update(_pyirena_fit_metadata(location.path, location.variant))
            if location.metadata.get("q_unit_missing"):
                metadata["q_unit_assumed"] = q_unit
                provenance = {**dict(record.provenance), "q_unit_assumed": q_unit}
                record_q_unit = q_unit
            else:
                provenance = record.provenance
                record_q_unit = record.q_unit
            # pyIrena's reader turns a missing unit into 1/cm; discovery
            # recorded whether the file stated one.
            record_intensity_unit = record.intensity_unit
            if location.metadata.get("intensity_unit_missing"):
                record_intensity_unit = MISSING_INTENSITY_UNIT
                metadata["intensity_unit_missing"] = True
                provenance = {**dict(provenance), "intensity_unit_missing": True}
            return ScatteringRecord(
                q=record.q,
                intensity=record.intensity,
                uncertainty=record.uncertainty,
                dq=record.dq,
                q_unit=record_q_unit,
                intensity_unit=record_intensity_unit,
                label=_dataset_label(location),
                metadata=metadata,
                provenance=provenance,
                source_fingerprint=record.source_fingerprint,
                uncertainty_kind=_stored_uncertainty_kind(record.uncertainty),
            )
        except ImportError:
            pass
        except ValueError as exc:
            first_error = exc
        try:
            from pyirena.io.hdf5 import readGenericNXcanSAS

            result = readGenericNXcanSAS(
                str(location.path.parent),
                location.path.name,
                data_path=location.internal_path,
            )
        except ImportError:
            result = None
        except ValueError as exc:
            # e.g. NoScatteringDataError for a plain group with q/intensity
            first_error = first_error or exc
            result = None
        if result is not None:
            return self._record_from_mapping(location, result, q_unit=q_unit)
        try:
            return self._load_direct(location, q_unit=q_unit)
        except ValueError:
            # pyIrena's explanation (e.g. "no usable scattering data") is
            # more useful than "no Q/intensity mapping" for an NXcanSAS file.
            if first_error is not None:
                raise first_error from None
            raise

    def _record_from_mapping(
        self, location: ScatteringLocation, result: Mapping[str, Any], *, q_unit: str
    ) -> ScatteringRecord:
        q = result.get("Q")
        intensity = result.get("Intensity", result.get("I"))
        if q is None or intensity is None:
            raise ValueError(f"{location.display_name} does not contain Q and intensity")
        q_attrs = result.get("QAttrs", result.get("Q_attrs", result.get("Q_attributes", {}))) or {}
        i_attrs = (
            result.get(
                "IntensityAttrs",
                result.get("I_attrs", result.get("Int_attributes", {})),
            )
            or {}
        )
        metadata = {
            key: _decode(value)
            for key, value in result.items()
            if key.lower().endswith(("attrs", "attributes"))
        }
        metadata.update(_pyirena_fit_metadata(location.path, location.variant))
        source_q_unit = str(_decode(q_attrs.get("units")) or "").strip()
        missing_q_unit = not bool(source_q_unit)
        if missing_q_unit:
            metadata["q_unit_assumed"] = q_unit
        intensity_unit, missing_intensity_unit = _intensity_unit(i_attrs)
        if missing_intensity_unit:
            metadata["intensity_unit_missing"] = True
        return ScatteringRecord(
            q=np.asarray(q, dtype=float),
            intensity=np.asarray(intensity, dtype=float),
            uncertainty=None
            if result.get("Error") is None
            else np.asarray(result["Error"], dtype=float),
            dq=None if result.get("dQ") is None else np.asarray(result["dQ"], dtype=float),
            q_unit=source_q_unit or q_unit,
            intensity_unit=intensity_unit,
            label=_dataset_label(location),
            metadata=metadata,
            provenance={
                "source_name": location.path.name,
                "source_path": str(location.path),
                "internal_path": location.internal_path,
                "adapter": "pyirena.io.hdf5",
                "variant": location.variant,
                **({"intensity_unit_missing": True} if missing_intensity_unit else {}),
                **({"q_unit_assumed": q_unit} if missing_q_unit else {}),
            },
            source_fingerprint=_fingerprint(location.path),
            uncertainty_kind=_stored_uncertainty_kind(result.get("Error")),
        )

    def _load_direct(self, location: ScatteringLocation, *, q_unit: str) -> ScatteringRecord:
        with h5py.File(location.path, "r") as handle:
            if not location.internal_path or location.internal_path not in handle:
                raise ValueError(f"HDF5 group not found: {location.internal_path}")
            group = handle[location.internal_path]
            if not isinstance(group, h5py.Group):
                raise ValueError("selected HDF5 location is not a group")
            names = {key.lower(): key for key in group.keys()}
            mapping = dict(location.metadata.get("mapping", {}))
            q_name = mapping.get("q") or next(
                (names[key] for key in ("q", "qvec", "q_vector") if key in names), None
            )
            i_name = mapping.get("intensity") or next(
                (names[key] for key in ("i", "intensity", "r", "data") if key in names), None
            )
            # A mapping that names the key decides, None included ("not
            # present" in Map HDF5 arrays); only an unmapped key is guessed.
            e_name = (
                mapping["uncertainty"]
                if "uncertainty" in mapping
                else next(
                    (names[key] for key in ("idev", "error", "i_error", "s") if key in names),
                    None,
                )
            )
            dq_name = (
                mapping["dq"]
                if "dq" in mapping
                else next((names[key] for key in ("qdev", "dq", "q_error") if key in names), None)
            )
            if q_name is None or i_name is None:
                raise ValueError("selected group has no Q/intensity mapping")
            q_dataset = group[q_name]
            i_dataset = group[i_name]
            q = np.asarray(q_dataset[()], dtype=float)
            intensity = np.asarray(i_dataset[()], dtype=float)
            uncertainty = None if e_name is None else np.asarray(group[e_name][()], dtype=float)
            dq = None if dq_name is None else np.asarray(group[dq_name][()], dtype=float)
            source_q_unit = str(_decode(q_dataset.attrs.get("units")) or "").strip()
            missing_q_unit = not bool(source_q_unit)
            intensity_unit, missing_intensity_unit = _intensity_unit(i_dataset.attrs)
            return ScatteringRecord(
                q=q,
                intensity=intensity,
                uncertainty=uncertainty,
                dq=dq,
                q_unit=source_q_unit or q_unit,
                intensity_unit=intensity_unit,
                label=_dataset_label(location),
                metadata={
                    "group_attributes": _attrs(group),
                    **({"q_unit_assumed": q_unit} if missing_q_unit else {}),
                    **({"intensity_unit_missing": True} if missing_intensity_unit else {}),
                    **_pyirena_fit_metadata(location.path, location.variant),
                },
                provenance={
                    "source_name": location.path.name,
                    "source_path": str(location.path),
                    "internal_path": location.internal_path,
                    "adapter": self.id,
                    "variant": location.variant,
                    **({"q_unit_assumed": q_unit} if missing_q_unit else {}),
                    **({"intensity_unit_missing": True} if missing_intensity_unit else {}),
                },
                source_fingerprint=_fingerprint(location.path),
                uncertainty_kind=_stored_uncertainty_kind(uncertainty),
            )


def _synthesized_uncertainty_kind(synthesized: np.ndarray) -> str:
    """Uncertainty kind of a curve whose *synthesized* points were estimated."""
    if not np.any(synthesized):
        return UNCERTAINTY_MEASURED
    return UNCERTAINTY_ESTIMATED if np.all(synthesized) else UNCERTAINTY_PARTLY_ESTIMATED


class TextSourceAdapter:
    id = "text"
    suffixes = (".dat", ".txt", ".csv")

    def discover(self, path: Path) -> list[ScatteringLocation]:
        if not path.is_file():
            raise FileNotFoundError(path)
        return [ScatteringLocation(path=path, adapter_id=self.id, display_name=path.name)]

    def load(
        self,
        location: ScatteringLocation,
        *,
        q_unit: str = "1/A",
        error_fraction: float = 0.05,
    ) -> ScatteringRecord:
        if q_unit_scale(q_unit) is None:
            raise ValueError(f"unsupported Q unit {q_unit!r}")
        if error_fraction <= 0:
            raise ValueError("error_fraction must be positive")
        try:
            from pyirena.io import ScatteringLocation as PyIrenaLocation
            from pyirena.io import load_scattering

            measured = self._numeric_columns(location.path) >= 3
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                record = load_scattering(
                    PyIrenaLocation(
                        location.path,
                        display_name=location.display_name,
                        variant="text",
                    ),
                    q_unit=q_unit,
                    error_fraction=error_fraction,
                )
            intensity = np.asarray(record.intensity, dtype=float)
            if record.uncertainty is None:
                uncertainty = np.abs(intensity) * error_fraction
                measured = False
            else:
                uncertainty = np.array(record.uncertainty, dtype=float, copy=True)
            if measured:
                # pyIrena keeps zero, negative and non-finite values of a
                # measured column; replace them as the reader below does.
                bad_error = ~np.isfinite(uncertainty) | (uncertainty <= 0)
                uncertainty[bad_error] = np.abs(intensity[bad_error]) * error_fraction
            else:
                # pyIrena fills a missing third column with error_fraction x I
                # and does not say so.
                bad_error = np.ones(len(uncertainty), dtype=bool)
            return ScatteringRecord(
                q=record.q,
                intensity=record.intensity,
                uncertainty=uncertainty,
                dq=record.dq,
                q_unit=record.q_unit,
                # A text file states no intensity unit (pyIrena says 1/cm).
                intensity_unit=MISSING_INTENSITY_UNIT,
                label=record.label,
                metadata={
                    **dict(record.metadata),
                    "intensity_unit_missing": True,
                    "uncertainties_synthesized": int(np.count_nonzero(bad_error)),
                    "error_fraction": error_fraction,
                },
                provenance={**dict(record.provenance), "intensity_unit_missing": True},
                source_fingerprint=record.source_fingerprint,
                uncertainty_kind=_synthesized_uncertainty_kind(bad_error),
            )
        except (ImportError, ValueError):
            pass
        text = self._read_text(location.path)
        delimiter = self._delimiter(text)
        rows: list[list[float]] = []
        skipped = 0
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith(("#", ";", "//")):
                continue
            try:
                values = self._numbers(line, delimiter)
            except ValueError:
                skipped += 1
                continue
            if len(values) < 2:
                skipped += 1
                continue
            rows.append(values[:4])
        if not rows:
            raise ValueError(f"no numeric Q/intensity rows found in {location.path.name}")
        q = np.asarray([row[0] for row in rows], dtype=float) * q_unit_scale(q_unit)
        intensity = np.asarray([row[1] for row in rows], dtype=float)
        uncertainty = np.asarray([row[2] if len(row) >= 3 else np.nan for row in rows], dtype=float)
        bad_error = ~np.isfinite(uncertainty) | (uncertainty <= 0)
        uncertainty[bad_error] = np.abs(intensity[bad_error]) * error_fraction
        dq = None
        if any(len(row) >= 4 for row in rows):
            dq = np.asarray([row[3] if len(row) >= 4 else np.nan for row in rows], dtype=float)
            dq *= q_unit_scale(q_unit)
        return ScatteringRecord(
            q=q,
            intensity=intensity,
            uncertainty=uncertainty,
            dq=dq,
            q_unit="1/angstrom",
            intensity_unit=MISSING_INTENSITY_UNIT,
            label=location.path.stem,
            metadata={
                "intensity_unit_missing": True,
                "rows_loaded": len(rows),
                "rows_skipped": skipped,
                "uncertainties_synthesized": int(np.count_nonzero(bad_error)),
                "error_fraction": error_fraction,
            },
            provenance={
                "source_name": location.path.name,
                "source_path": str(location.path),
                "adapter": self.id,
                "q_unit_assumed": q_unit,
                "intensity_unit_missing": True,
            },
            source_fingerprint=_fingerprint(location.path),
            uncertainty_kind=_synthesized_uncertainty_kind(bad_error),
        )

    @classmethod
    def _numeric_columns(cls, path: Path) -> int:
        """Return the column count of the first numeric data row (0 if none)."""
        text = cls._read_text(path)
        delimiter = cls._delimiter(text)
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith(("#", ";", "//")):
                continue
            try:
                return len(cls._numbers(line, delimiter))
            except ValueError:
                continue
        return 0

    @staticmethod
    def _numbers(line: str, delimiter: str | None) -> list[float]:
        """Parse one data line; Fortran ``D`` exponents are accepted.

        Semicolon-separated files use decimal commas (``0,0123;45,6``), as
        spreadsheets write them in many European locales; pyIrena reads them
        the same way.
        """
        fields = line.split(delimiter) if delimiter is not None else line.split()
        values = []
        for item in fields:
            text = item.strip().replace("D", "E").replace("d", "e")
            if delimiter == ";":
                text = text.replace(",", ".")
            values.append(float(text))
        return values

    @staticmethod
    def _read_text(path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            return path.read_text(encoding="latin-1")

    @staticmethod
    def _delimiter(text: str) -> str | None:
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith(("#", ";", "//")):
                continue
            if ";" in line:
                return ";"
            if "," in line:
                return ","
            if "\t" in line:
                return "\t"
        return None


def builtin_sources(*, discover_plugins: bool = True) -> SourceRegistry:
    registry = SourceRegistry()
    registry.register(HDF5SourceAdapter())
    registry.register(TextSourceAdapter())
    if discover_plugins:
        registry.discover()
    return registry
