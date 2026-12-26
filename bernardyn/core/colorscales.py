"""Continuous color scales sampled to N evenly spaced series colors.

Unlike a fixed palette that recycles, a scale always spans its full range from
first to last series, so the step between neighbours shrinks as N grows.
Pure Python: no numpy, Qt or matplotlib.
"""

from __future__ import annotations

import colorsys
from collections.abc import Mapping, Sequence
from dataclasses import replace

from bernardyn.core.models import Dataset, GenericCurve, SeriesView

__all__ = [
    "series_groups",
    "COLOR_SCALES",
    "Color",
    "SERIES_PRESETS",
    "apply_series_preset",
    "sample_scale",
    "scale_color",
]

Color = tuple[int, int, int, int]

# Anchor colors (hex) interpolated linearly in RGB. Values follow the widely used
# Turbo (Google), Spectral (ColorBrewer, reversed to run red -> blue) and Viridis maps.
_ANCHORS: dict[str, tuple[str, ...]] = {
    "turbo": (
        "30123b",
        "4662d7",
        "36aaf9",
        "1ae4b6",
        "72fe5e",
        "c7ef34",
        "faba39",
        "f66b19",
        "7a0403",
    ),
    "spectral": (
        "d53e4f",
        "f46d43",
        "fdae61",
        "fee08b",
        "e6f598",
        "abdda4",
        "66c2a5",
        "3288bd",
        "5e4fa2",
    ),
    "viridis": ("440154", "3b528b", "21908d", "5dc863", "fde725"),
}

# Menu label for each scale key, in menu order.
COLOR_SCALES: dict[str, str] = {
    "rainbow": "Rainbow (red to violet)",
    "turbo": "Turbo (blue to red)",
    "spectral": "Spectral (red to violet, soft)",
    "viridis": "Viridis (purple to yellow)",
}


def _hex_rgb(value: str) -> tuple[int, int, int]:
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def scale_color(name: str, t: float) -> Color:
    """Return the RGBA color of scale ``name`` at position ``t`` in [0, 1]."""
    t = min(1.0, max(0.0, t))
    if name == "rainbow":
        # Hue 0 deg (red) to 270 deg (violet); stopping short of 360 keeps the
        # last color distinct from the first.
        r, g, b = colorsys.hsv_to_rgb(0.75 * t, 1.0, 0.9)
        return round(r * 255), round(g * 255), round(b * 255), 255
    anchors = _ANCHORS[name]
    pos = t * (len(anchors) - 1)
    lo = min(int(pos), len(anchors) - 2)
    frac = pos - lo
    a, b = _hex_rgb(anchors[lo]), _hex_rgb(anchors[lo + 1])
    r, g, bl = (round(a[i] + (b[i] - a[i]) * frac) for i in range(3))
    return r, g, bl, 255


def sample_scale(name: str, count: int) -> list[Color]:
    """Return ``count`` colors evenly spaced over the whole scale ``name``."""
    if name not in COLOR_SCALES:
        raise ValueError(f"Unknown color scale: {name}")
    if count <= 0:
        return []
    if count == 1:
        return [scale_color(name, 0.0)]
    return [scale_color(name, i / (count - 1)) for i in range(count)]


# Every Graph ▸ Series presets choice: the fixed palette, black and white, and
# each continuous scale.  Shared by the GUI menu and the headless recipes.
SERIES_PRESETS: tuple[str, ...] = ("color", "bw", *COLOR_SCALES)

_BW_LINES = ("solid", "dash", "dot", "dash-dot")
_BW_SYMBOLS = ("o", "s", "t", "d", "+")


def series_groups(
    series: Sequence[SeriesView], datasets: Mapping[str, Dataset | GenericCurve]
) -> list[str]:
    """A group per series, so presets colour one sample's curves alike (TODO §4).

    Curves from one saved pyIrena result file (its data, fit, components and
    residuals, which carry ``bernardyn_result`` metadata) form one group;
    every other curve is its own group, even when several come from one file.
    """
    groups = []
    for view in series:
        dataset = datasets.get(view.dataset_id)
        provenance = dict(getattr(dataset, "provenance", {}) or {})
        metadata = getattr(dataset, "metadata", {}) or {}
        source = provenance.get("source_path")
        if source and "bernardyn_result" in metadata:
            groups.append(f"result:{source}")
        else:
            groups.append(f"series:{view.id}")
    return groups


def apply_series_preset(
    series: Sequence[SeriesView],
    preset: str,
    palette: Sequence[Color],
    groups: Sequence[str] | None = None,
) -> list[SeriesView]:
    """Restyle ``series`` with one Series presets choice, in series order.

    ``color`` cycles ``palette``; ``bw`` makes every curve black with cycling
    line styles, and cycling symbols for curves that have symbols (a
    symbol-only series stays symbol-only); a continuous scale is sampled
    over the visible series, so the visible curves span it, and must be
    re-applied after series are added or shown.  Hidden series keep their
    colour.  With *groups* (one key per series, see :func:`series_groups`)
    colours and B/W styles follow the group, not the series.
    """
    if preset not in SERIES_PRESETS:
        raise ValueError(
            f"Unknown series preset {preset!r}; use one of {', '.join(SERIES_PRESETS)}"
        )
    keys = list(groups) if groups is not None else [view.id for view in series]
    if len(keys) != len(series):
        raise ValueError("series preset groups must match the series")
    group_of = {view.id: key for view, key in zip(series, keys, strict=True)}
    order = list(dict.fromkeys(group_of[view.id] for view in series))
    # Scales span the visible series' groups; hidden series keep their colour
    # (all count when none is visible).
    counted = [view for view in series if view.visible] or list(series)
    shown_groups = list(dict.fromkeys(group_of[view.id] for view in counted))
    scale = sample_scale(preset, len(shown_groups)) if preset in COLOR_SCALES else None
    positions = {view.id: shown_groups.index(group_of[view.id]) for view in counted}
    changed = []
    for view in series:
        index = order.index(group_of[view.id])
        if preset == "bw":
            symbol = view.style.symbol
            has_symbol = symbol not in (None, "none")
            style = replace(
                view.style,
                color=(0, 0, 0, 255),
                # Measured points drawn as symbols only must not get a line
                # (review 2026-12, L16).
                line_style=(
                    "none" if view.style.line_style == "none" else _BW_LINES[index % len(_BW_LINES)]
                ),
                symbol=_BW_SYMBOLS[index % len(_BW_SYMBOLS)] if has_symbol else symbol,
            )
        elif scale:
            if view.id not in positions:
                changed.append(view)
                continue
            style = replace(view.style, color=scale[positions[view.id]])
        else:
            style = replace(view.style, color=palette[index % len(palette)])
        changed.append(replace(view, style=style))
    return changed
