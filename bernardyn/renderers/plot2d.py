"""Publication-oriented two-dimensional PyQtGraph renderer."""

from __future__ import annotations

import html
import logging
import math
import os
import re
import tempfile
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from xml.dom import minidom

import numpy as np
import pyqtgraph as pg
import pyqtgraph.exporters
from pyqtgraph.graphicsItems.LegendItem import ItemSample

from bernardyn.core.compatibility import RESIDUAL_SEMANTIC
from bernardyn.core.models import (
    LEGEND_MIN_SYMBOL_PT,
    Annotation,
    AnnotationKind,
    GraphDocument,
    PlotSeries,
    SeriesStyle,
)
from bernardyn.core.units import axis_label, format_unit
from bernardyn.gui._qt import (
    QApplication,
    QBuffer,
    QByteArray,
    QColor,
    QFont,
    QGraphicsItem,
    QGraphicsItemGroup,
    QGraphicsRectItem,
    QImageWriter,
    QIODevice,
    QMarginsF,
    QPageSize,
    QPainter,
    QPdfWriter,
    QPen,
    QPicture,
    QPointF,
    QRect,
    QRectF,
    QSize,
    QSizeF,
    QSvgGenerator,
    Qt,
    QTimer,
    QTransform,
    Signal,
    qt_alive,
)

__all__ = [
    "ANNOTATION_BASE_Z",
    "ARROW_HEAD_LENGTH_PT",
    "BOX_ANNOTATION_BASE_Z",
    "DEVICE_SCALE_DELAY_MS",
    "DraggablePowerLawGuide",
    "JPEG_QUALITY",
    "LINE_STYLES",
    "LOG_BAR_FLOOR_DECADES",
    "LOG_LABEL_SPACING_PX",
    "LegendSymbolSample",
    "OUTPUT_LAYOUT_DPI",
    "OUTPUT_RENDERER_VERSION",
    "Plot2DWidget",
    "PublicationAxisItem",
    "RICH_TEXT_TAGS",
    "bake_cosmetic_strokes",
    "rich_text",
]

log = logging.getLogger(__name__)

# Annotations sit above every curve, error bar and legend.  The document's
# own ``z_order`` only orders annotations against each other.
ANNOTATION_BASE_Z = 100_000
BOX_ANNOTATION_BASE_Z = -10_000

# One page, measured in points.  Every graph is laid out on a page of
# ``width_in`` inches whose layout unit is one typographic point: the scene is
# ``width_in * 72`` units wide and fonts get *pixel* sizes equal to their
# point sizes.  Exported images scale that scene to the output pixels
# (``dpi / 72``); the on-screen plot shows the same scene zoomed to fit its
# window.  The screen's DPI, the OS scaling factor and the window size never
# change the layout, so the window looks like the output: a 12 pt title is
# 12/72 inch tall in a figure of ``width_in`` inches, on screen (at the
# current zoom) and on paper, on macOS, Windows and Linux alike.  Integer
# point sizes stay integer pixel sizes, so Qt never lays out a fractional font.
#
# Line widths, symbol sizes and arrow heads are points too, but pyqtgraph
# draws them in *device* pixels (cosmetic pens, pixel-mode symbols): they
# ignore both the screen zoom and the export scale.  They are therefore
# re-applied multiplied by the device pixels per point, see
# ``Plot2DWidget._device_size``.
OUTPUT_LAYOUT_DPI = 72
# 1.2: line widths and arrow heads in exported images are points (they were
# output pixels, so a change of DPI changed the look of the figure).
OUTPUT_RENDERER_VERSION = "1.2"
# Length of an arrow annotation's head, in points.
ARROW_HEAD_LENGTH_PT = 12.0
# After the on-screen zoom changes (window resize), line widths and symbol
# sizes are re-applied once the zoom has been still this long, not at every
# resize step: restyling every curve, symbol set and error bar is costly with
# large data on modest graphics hardware.  Lines are briefly off by the zoom
# change while a resize is in progress.
DEVICE_SCALE_DELAY_MS = 100

LINE_STYLES = {
    "none": Qt.PenStyle.NoPen,
    "solid": Qt.PenStyle.SolidLine,
    "dash": Qt.PenStyle.DashLine,
    "dot": Qt.PenStyle.DotLine,
    "dash-dot": Qt.PenStyle.DashDotLine,
}


class PublicationAxisItem(pg.AxisItem):
    """Axis labels without SI-prefix multipliers and with predictable exponent use."""

    def __init__(self, orientation: str, **kwargs) -> None:
        super().__init__(orientation, **kwargs)
        self.disable_auto_si_prefix()
        self.show_minor_tick_labels = False
        # AxisSpec.tick_labels (TODO N05) and, for "power" on a linear axis,
        # the common exponent shown after the axis label.
        self.tick_style = "auto"
        self._common_exponent = 0
        # AxisSpec.grid_minor: with the grid on, PyQtGraph stretches the ticks
        # of every level across the plot.  Unless this is set, ticks below the
        # major level stay ordinary tick marks (see generateDrawSpecs).
        self.grid_minor = False
        self._last_tick_levels = None

    def tickValues(self, minVal, maxVal, size):  # noqa: N802 - Qt/PyQtGraph API
        levels = super().tickValues(minVal, maxVal, size)
        self._last_tick_levels = levels
        return levels

    def generateDrawSpecs(self, p):  # noqa: N802 - Qt/PyQtGraph API
        self._last_tick_levels = None
        specs = super().generateDrawSpecs(p)
        if specs is None or self.grid is False or self.grid_minor:
            return specs
        levels = self._last_tick_levels
        if not levels or len(levels) < 2 or self._tickLevels is not None:
            return specs
        return self._without_minor_grid(specs, levels)

    def _without_minor_grid(self, specs, levels):
        """Turn grid lines of tick levels below the first back into tick marks.

        Replays PyQtGraph 0.14's ``generateDrawSpecs`` bookkeeping: tick specs
        are appended level by level, skipping ticks outside the axis range, so
        the position of each spec gives its level.
        """
        axis_spec, tick_specs, text_specs = specs
        bounds = self.mapRectFromParent(self.geometry())
        across = 0 if self.orientation in ("left", "right") else 1
        difference = self.range[1] - self.range[0]
        if difference == 0:
            scale, offset = 1.0, 0.0
        elif across == 0:
            scale = -bounds.height() / difference
            offset = self.range[0] * scale - bounds.height()
        else:
            scale = bounds.width() / difference
            offset = self.range[0] * scale
        span = sorted(value * scale - offset for value in self.range)
        stop = {
            "left": bounds.right(),
            "right": bounds.left(),
            "top": bounds.bottom(),
            "bottom": bounds.top(),
        }[self.orientation]
        direction = -1 if self.orientation in ("left", "top") else 1
        levels_of_specs = [
            index
            for index, (_spacing, values) in enumerate(levels)
            for value in values
            if span[0] <= value * scale - offset <= span[1]
        ]
        if len(levels_of_specs) != len(tick_specs):
            return specs  # PyQtGraph changed its bookkeeping; keep its drawing.
        changed = []
        for level, (pen, start, end) in zip(levels_of_specs, tick_specs, strict=True):
            if level == 0:
                changed.append((pen, start, end))
                continue
            length = self.style["tickLength"] / (level * 0.5 + 1.0)
            tick_pen = QPen(pen)
            color = QColor(tick_pen.color())
            color.setAlpha(int(255 / (level + 1)))
            tick_pen.setColor(color)
            first = QPointF(start)
            second = QPointF(end)
            if across == 0:
                first.setX(stop)
                second.setX(stop + length * direction)
            else:
                first.setY(stop)
                second.setY(stop + length * direction)
            changed.append((tick_pen, first, second))
        return axis_spec, changed, text_specs

    def _natural_width(self) -> float:
        """PyQtGraph 0.14's own width for this axis (see ``_updateWidth``)."""
        if not self.isVisible():
            return 0.0
        if self.fixedWidth is not None:
            return float(self.fixedWidth)
        if not self.style["showValues"]:
            width = 0.0
        elif self.style["autoExpandTextSpace"]:
            width = float(self.textWidth)
        else:
            width = float(self.style["tickTextWidth"])
        width += self.style["tickTextOffset"][0] if self.style["showValues"] else 0
        width += max(0, self.style["tickLength"])
        if self.label.isVisible():
            width += self.label.boundingRect().height() * 0.8
        return width

    def _updateWidth(self):  # noqa: N802 - PyQtGraph API
        """Left axes of stacked panels share the larger width, so plots align."""
        peers = [axis for axis in getattr(self, "width_peers", ()) if qt_alive(axis)]
        if not peers:
            super()._updateWidth()
            return
        width = max(axis._natural_width() for axis in (self, *peers))
        for axis in (self, *peers):
            axis.setMaximumWidth(width)
            axis.setMinimumWidth(width)
            axis.picture = None

    def disable_auto_si_prefix(self) -> None:
        """Disable and fully clear PyQtGraph's persisted SI tick scaling.

        ``enableAutoSIPrefix(False)`` recalculates ``autoSIPrefixScale`` from
        the *previous* view range in PyQtGraph 0.14.  With auto-prefixes then
        disabled, the next range change does not reset that scale.  A rerender
        can consequently show correct geometry with labels shifted by factors
        such as 1000 or 1e-9.
        """
        self.autoSIPrefix = False
        self.autoSIPrefixScale = 1.0
        self.labelUnitPrefix = ""

    def set_tick_style(self, style: str) -> None:
        """Apply ``AxisSpec.tick_labels``; unknown styles draw as "auto"."""
        self.tick_style = style if style in ("power", "plain") else "auto"
        self._update_common_exponent()
        self.picture = None
        self.update()

    def setRange(self, mn, mx):  # noqa: N802 - PyQtGraph API
        super().setRange(mn, mx)
        # Also called from PyQtGraph's constructor, before our attributes exist.
        if hasattr(self, "tick_style"):
            self._update_common_exponent()

    def _update_common_exponent(self) -> None:
        """The ×10ⁿ of a "power" linear axis, from the larger end of its range.

        Ranges between 0.01 and 1000 need none.  The axis label is redrawn
        when the exponent changes (zoom).
        """
        exponent = 0
        if self.tick_style == "power" and not self.logMode:
            largest = max(abs(self.range[0]), abs(self.range[1])) * self.scale
            if largest and math.isfinite(largest) and not 1e-2 <= largest < 1e3:
                exponent = math.floor(math.log10(largest))
        if exponent != self._common_exponent:
            self._common_exponent = exponent
            self._updateLabel()

    def labelString(self):  # noqa: N802 - PyQtGraph API
        text = super().labelString()
        if not getattr(self, "_common_exponent", 0):
            return text
        head, closing, tail = text.rpartition("</span>")
        exponent = str(self._common_exponent).translate(_SUPERSCRIPT)
        return f"{head} (×10{exponent}){closing}{tail}" if closing else text

    def tickStrings(self, values, scale, spacing):  # noqa: N802 - Qt/PyQtGraph API
        """Linear tick labels in one notation per axis (review 2026-12, M8).

        The notation is chosen from the largest tick, not per tick, so an
        axis is never labelled ``1000`` next to ``2.000e+03``.  "plain" always
        writes decimals; "power" divides by the common 10ⁿ shown after the
        axis label (TODO N05).
        """
        if self.logMode:
            return super().tickStrings(values, scale, spacing)
        displayed = [value * scale for value in values]
        scaled_spacing = abs(spacing * scale) if spacing else 0.0
        if self.tick_style == "power" and self._common_exponent:
            factor = 10.0**self._common_exponent
            return _decimal_labels([value / factor for value in displayed], scaled_spacing / factor)
        largest = max((abs(value) for value in displayed), default=0.0)
        if self.tick_style in ("plain", "power") or largest == 0 or 1e-4 <= largest < 1e4:
            return _decimal_labels(displayed, scaled_spacing)
        return _compact_exponent_labels(displayed)

    def logTickStrings(self, values, scale, spacing):  # noqa: N802 - PyQtGraph API
        """Label log ticks with as few significant digits as keep them distinct.

        Decades and 1–9 multiples come out exactly as PyQtGraph writes them
        (``10⁻²``, ``2·10⁻³``, ``0.05``); the linear steps used on very narrow
        ranges get the extra digits they need (``99.5``).
        """
        numbers = [float(10**value * scale) for value in values]
        if self.tick_style == "power":
            return _power_labels(numbers)
        if self.tick_style == "plain":
            return _plain_labels(numbers)
        for digits in range(1, 13):
            texts = [f"{number:.{digits}g}" for number in numbers]
            exact = all(
                math.isclose(float(text), number, rel_tol=1e-9)
                for text, number in zip(texts, numbers, strict=True)
            )
            if exact and len(set(texts)) == len(texts):
                break
        return [_superscript_exponent(text) for text in texts]

    def logTickValues(self, minVal, maxVal, size, stdTicks):  # noqa: N802 - PyQtGraph API
        """Log ticks that always carry labels, however narrow the view.

        Whole decades are the labelled level while at least two are in view.
        PyQtGraph would then promote the 2–9 ticks to its first
        (always-labelled) level whenever no regular major spacing exists, so
        a zoomed axis labelled every minor tick despite ``maxTextLevel=0``;
        they are kept as an unlabelled lower level instead.

        With fewer than two decades in view (log X fixed to 0.02–0.08, WAXS at
        q = 1.5–3 Å⁻¹, a mouse zoom), the densest of the 1–9, 1-2-5, 1-3 and 1
        multiples that fits the axis length is labelled, and narrower than a
        factor of three, evenly spaced linear values are used if they give
        more labels (review 2026-12, H2).
        """
        if self.show_minor_tick_labels:
            return super().logTickValues(minVal, maxVal, size, stdTicks)
        first = math.ceil(minVal)
        last = math.floor(maxVal)
        major = [float(value) for value in range(first, last + 1)]
        minor = []
        for exponent in range(math.floor(minVal), math.ceil(maxVal)):
            minor.extend(exponent + np.log10(np.arange(2, 10)))
        minor = [float(value) for value in minor if minVal < value < maxVal]
        if len(major) >= 2 or not math.isfinite(minVal) or not math.isfinite(maxVal):
            return [(1.0, major), (None, minor)]
        most = max(2, int(size / LOG_LABEL_SPACING_PX)) if size else 5
        labelled = major
        for mantissas in ((2, 3, 4, 5, 6, 7, 8, 9), (2, 5), (3,), ()):
            chosen = [
                value for value in minor if round(10 ** (value - math.floor(value))) in mantissas
            ]
            labelled = sorted(major + chosen)
            if len(labelled) <= most:
                break
        if len(labelled) < 3 and maxVal - minVal < math.log10(3.0):
            linear = _linear_log_ticks(minVal, maxVal, most)
            if len(linear) > len(labelled):
                labelled = linear
        taken = {round(value, 9) for value in labelled}
        return [(None, labelled), (None, [v for v in minor if round(v, 9) not in taken])]


#: Outline width of open symbols, in points.
OPEN_SYMBOL_WIDTH_PT = 1.0

#: Quality of exported JPEG images (Qt's default is about 75).
JPEG_QUALITY = 95

#: Room, in axis pixels (points in exports), allowed per label when a log
#: axis shows less than two decades and multiples of a decade are labelled.
LOG_LABEL_SPACING_PX = 45

_SUPERSCRIPT = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")


def _superscript_exponent(text: str) -> str:
    """Write ``2e-05`` as ``2·10⁻⁵`` and ``1e+02`` as ``10²``, as PyQtGraph does."""
    if "e" not in text:
        return text
    mantissa, exponent = text.split("e")
    power = int(exponent)
    prefix = "" if mantissa == "1" else f"{mantissa}·"
    return f"{prefix}10{str(power).translate(_SUPERSCRIPT)}"


def _decimal_labels(values, spacing: float) -> list[str]:
    """Decimal labels with as many places as the tick spacing needs."""
    places = max(0, min(12, math.ceil(-math.log10(spacing)))) if spacing else 6
    labels = []
    for value in values:
        if value == 0:
            labels.append("0")
            continue
        text = f"{value:.{places}f}"
        # Do not remove significant zeroes from integer ticks: 100 must not become 1.
        labels.append(text.rstrip("0").rstrip(".") if "." in text else text)
    return labels


def _distinct_digits(numbers, render) -> list[str]:
    """Fewest significant digits (1-12) that keep every label exact and distinct."""
    for digits in range(1, 13):
        texts = [render(number, digits) for number in numbers]
        if len(set(texts)) == len(texts):
            break
    return texts


def _power_labels(numbers) -> list[str]:
    """Log labels all as powers of ten: ``10⁻²``, ``5·10⁻²``, ``10³``."""

    def render(number: float, digits: int) -> str:
        mantissa, exponent = f"{number:.{digits - 1}e}".split("e")
        if "." in mantissa:
            mantissa = mantissa.rstrip("0").rstrip(".")
        return _superscript_exponent(f"{mantissa}e{int(exponent)}")

    return _distinct_digits(numbers, render)


def _plain_labels(numbers) -> list[str]:
    """Log labels all as decimals: ``0.001``, ``0.05``, ``1000``, ``20000``."""
    return _distinct_digits(
        numbers,
        lambda number, digits: np.format_float_positional(
            number, precision=digits, unique=False, fractional=False, trim="-"
        ),
    )


def _compact_exponent_labels(values) -> list[str]:
    """Exponent-notation labels without padded zeros: ``2.5e3``, ``1e-5``."""
    for digits in range(0, 7):
        texts = [f"{value:.{digits}e}" for value in values]
        exact = all(
            value == 0 or math.isclose(float(text), value, rel_tol=1e-9)
            for text, value in zip(texts, values, strict=True)
        )
        if exact and len(set(texts)) == len(texts):
            break
    labels = []
    for text, value in zip(texts, values, strict=True):
        if value == 0:
            labels.append("0")
            continue
        mantissa, exponent = text.split("e")
        labels.append(f"{mantissa}e{int(exponent)}")
    return labels


#: Decades below the lowest point (or a fixed axis minimum) to which a log
#: axis error bar that reaches zero or below is drawn: far enough to run off
#: the bottom of any sensible view, where the ViewBox clips it.
LOG_BAR_FLOOR_DECADES = 30.0


def _log_bar_end(end: np.ndarray, coordinate: np.ndarray, axis) -> np.ndarray:
    """Lower ends of log-axis error bars; ends at or below zero run off the axis.

    Igor draws such a bar down to the bottom of the axis, and so does
    Bernardyn (it used to drop the bar, so the noisiest points,
    background-subtracted data with dI >= I, looked the most certain).  The
    bar never changes the view: automatic ranges ignore error bars.
    """
    finite = coordinate[np.isfinite(coordinate)]
    if not len(finite):
        return end
    floor = float(np.min(finite))
    if axis.minimum is not None and axis.minimum > 0 and math.isfinite(axis.minimum):
        floor = min(floor, math.log10(axis.minimum))
    floor_value = 10.0 ** (floor - LOG_BAR_FLOOR_DECADES)
    with np.errstate(invalid="ignore"):
        return np.where(end > 0, end, floor_value)


def _linear_log_ticks(minimum: float, maximum: float, most: int) -> list[float]:
    """Evenly spaced data values (1, 2, 5 × 10ⁿ steps), as log10, for a narrow log axis."""
    low, high = 10.0**minimum, 10.0**maximum
    target = max(2, min(most, 6))
    raw = (high - low) / target
    if not raw > 0:
        return []
    magnitude = 10.0 ** math.floor(math.log10(raw))
    step = next(factor * magnitude for factor in (1.0, 2.0, 5.0, 10.0) if factor * magnitude >= raw)
    values = np.arange(math.ceil(low / step) * step, high + 0.5 * step, step)
    values = values[(values >= low * (1 - 1e-12)) & (values <= high * (1 + 1e-12))]
    return [float(value) for value in np.log10(values[values > 0])]


#: Rich-text tags allowed in titles, axis labels and legend labels.  Qt
#: parses those strings as HTML; everything else is shown literally, so a
#: label such as ``T<100C & x>3`` is not swallowed (review 2026-12, M7).
#: ``sup``, ``sub``, ``i`` and ``b`` count only when opened and closed the
#: same number of times, so ``a<b>c`` is shown as typed.
RICH_TEXT_TAGS = ("sup", "sub", "i", "b", "br")
_ESCAPED_TAG = re.compile(r"&lt;(/?)(sup|sub|i|b|br)\s*(/?)&gt;", re.IGNORECASE)


def rich_text(text: str | None) -> str:
    """Escape a label for Qt's HTML text, keeping balanced ``RICH_TEXT_TAGS``."""
    escaped = html.escape(text or "", quote=False)
    tags = [(match[1], match[2].lower(), match[3]) for match in _ESCAPED_TAG.finditer(escaped)]
    balanced = {
        name
        for name in RICH_TEXT_TAGS
        if name == "br"
        or (
            sum(1 for closing, tag, _ in tags if tag == name and not closing)
            == sum(1 for closing, tag, _ in tags if tag == name and closing)
        )
    }

    def restore(match: re.Match) -> str:
        name = match[2].lower()
        return f"<{match[1]}{name}{match[3]}>" if name in balanced else match[0]

    return _ESCAPED_TAG.sub(restore, escaped)


_SVG_MATRIX = re.compile(r"matrix\(([^)]*)\)")
_SVG_PAIR = re.compile(r"^([A-Za-z]?)([-+.\deE]+),([-+.\deE]+)$")
_NON_SCALING = "non-scaling-stroke"


def bake_cosmetic_strokes(svg: bytes) -> bytes:
    """Make line widths in a Qt-written SVG physical, not viewer pixels.

    Qt writes PyQtGraph's cosmetic pens as ``vector-effect=
    "non-scaling-stroke"`` inside groups carrying the item transform, so
    every viewer draws those widths in its own screen pixels.  The widths
    Qt writes are already in the SVG's root units (points on the page here);
    applying each group's matrix to the coordinates of such lines, paths and
    rectangles and dropping the effect keeps them so.  Text and other
    elements keep their group's transform.  The same approach as
    PyQtGraph's ``SVGExporter`` with *scaling stroke*.
    """
    document = minidom.parseString(svg)
    for group in list(document.getElementsByTagName("g")):
        children = [child for child in group.childNodes if child.nodeType == child.ELEMENT_NODE]
        if not any(child.getAttribute("vector-effect") == _NON_SCALING for child in children):
            continue
        matrix = _svg_matrix(group.getAttribute("transform"))
        if matrix is None:
            continue
        runs: list[tuple[bool, list]] = []
        for child in list(group.childNodes):
            baked = None
            if child.nodeType == child.ELEMENT_NODE:
                baked = _baked_element(document, child, matrix)
            if baked is None:
                if runs and not runs[-1][0]:
                    runs[-1][1].append(child)
                else:
                    runs.append((False, [child]))
            elif runs and runs[-1][0]:
                runs[-1][1].append(baked)
            else:
                runs.append((True, [baked]))
        parent = group.parentNode
        for baked_run, nodes in runs:
            replacement = group.cloneNode(deep=False)
            if baked_run:
                replacement.removeAttribute("transform")
            for node in nodes:
                replacement.appendChild(node)
            parent.insertBefore(replacement, group)
        parent.removeChild(group)
    return document.toxml(encoding="UTF-8")


def _svg_matrix(transform: str) -> tuple[float, ...] | None:
    if not transform.strip():
        return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    match = _SVG_MATRIX.fullmatch(transform.strip())
    if match is None:
        return None
    try:
        values = tuple(float(value) for value in match.group(1).split(","))
    except ValueError:
        return None
    return values if len(values) == 6 else None


def _svg_point(matrix, x: float, y: float) -> str:
    a, b, c, d, e, f = matrix
    return f"{a * x + c * y + e:.6g},{b * x + d * y + f:.6g}"


def _baked_element(document, element, matrix):
    """A copy of *element* in root coordinates, or None to leave it as it is."""
    if element.getAttribute("vector-effect") != _NON_SCALING:
        return None
    try:
        if element.tagName == "polyline":
            points = []
            for pair in element.getAttribute("points").split():
                x, y = pair.split(",")
                points.append(_svg_point(matrix, float(x), float(y)))
            baked = element.cloneNode(deep=False)
            baked.setAttribute("points", " ".join(points))
        elif element.tagName == "path":
            tokens = []
            for token in element.getAttribute("d").split():
                match = _SVG_PAIR.match(token)
                if match is None:
                    if not token.isalpha():
                        return None
                    tokens.append(token)
                    continue
                command, x, y = match.groups()
                tokens.append(command + _svg_point(matrix, float(x), float(y)))
            baked = element.cloneNode(deep=False)
            baked.setAttribute("d", " ".join(tokens))
        elif element.tagName == "rect":
            x, y = float(element.getAttribute("x") or 0), float(element.getAttribute("y") or 0)
            width, height = (
                float(element.getAttribute("width")),
                float(element.getAttribute("height")),
            )
            corners = ((x, y), (x + width, y), (x + width, y + height), (x, y + height))
            baked = document.createElement("path")
            for name, value in element.attributes.items():
                if name not in {"x", "y", "width", "height", "rx", "ry"}:
                    baked.setAttribute(name, value)
            first, *rest = (_svg_point(matrix, *corner) for corner in corners)
            baked.setAttribute("d", " ".join([f"M{first}", *(f"L{point}" for point in rest), "Z"]))
        else:
            return None
    except ValueError:
        return None
    baked.removeAttribute("vector-effect")
    return baked


def _ascending(x) -> bool:
    """Whether the finite X values never decrease.

    PyQtGraph's clip-to-view and automatic downsampling assume ascending X;
    with descending X a zoomed or range-limited curve lost almost all of its
    points (review 2026-12, M4).  Nothing in the readers sorts data.
    """
    values = np.asarray(x, dtype=float)
    values = values[np.isfinite(values)]
    return bool(np.all(np.diff(values) >= 0))


def _clip_to_view_if_ascending(item: pg.PlotDataItem, x) -> None:
    item.setClipToView(_ascending(x))


def _color(value: tuple[int, int, int, int], opacity: float = 1.0) -> QColor:
    red, green, blue, alpha = value
    return QColor(red, green, blue, round(alpha * opacity))


def _legend_symbol_size(graph: GraphDocument, style: SeriesStyle) -> float:
    """Legend marker size in points: the series' size (at least a readable
    minimum), or the legend's fixed size."""
    if graph.legend.symbol_size_mode == "fixed":
        return graph.legend.symbol_size
    return max(style.symbol_size, LEGEND_MIN_SYMBOL_PT)


def _has_line(style: SeriesStyle) -> bool:
    return style.line_style != "none" and style.line_width > 0


def _coordinate(values: np.ndarray, logarithmic: bool) -> np.ndarray:
    return np.log10(values) if logarithmic else values


class LegendSymbolSample(ItemSample):
    """Legend sample whose marker size is independent of the plotted marker."""

    def mouseClickEvent(self, event) -> None:  # noqa: N802 - PyQtGraph API
        """Do not hide the curve on a click.

        PyQtGraph's sample toggles the item's visibility without touching the
        document: the curve vanished from the window but stayed in exports,
        copies, prints and the package preview, with its error bars (review
        2026-12, M5).  Visibility belongs to the Data browser's check box.
        """
        event.ignore()

    def paint(self, painter, *args) -> None:  # noqa: N802 - PyQtGraph API
        if not isinstance(self.item, pg.PlotDataItem):
            super().paint(painter, *args)
            return
        options = self.item.scatter.opts
        previous = options.get("size")
        size = self.item.opts.get("legend_symbol_size")
        if size is None:
            super().paint(painter, *args)
            return
        options["size"] = size
        try:
            super().paint(painter, *args)
        finally:
            options["size"] = previous


class DraggablePowerLawGuide(QGraphicsItemGroup):
    """A finite slope guide that reports its final data-coordinate translation."""

    def __init__(self, moved, parent=None) -> None:
        super().__init__(parent)
        self._moved = moved
        self._initial_position = None
        self.setHandlesChildEvents(True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setCursor(Qt.CursorShape.SizeAllCursor)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._initial_position = self.pos()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().mouseReleaseEvent(event)
        if self._initial_position is None or self.pos() == self._initial_position:
            return
        position = self.pos()
        self._moved(position.x(), position.y())
        self._initial_position = None


class Plot2DWidget(pg.PlotWidget):
    renderer_id = "plot2d"
    powerLawMoved = Signal(str, object)
    #: The legend was dragged: new LegendSpec.offset, points from a corner (TODO N08).
    legendMoved = Signal(object)
    # One-line notice for the status bar, e.g. after "View All" ignored fixed limits.
    statusMessage = Signal(str)
    #: Cursor read-out text for the status bar, or None off the plot (TODO N04).
    cursorMoved = Signal(object)

    def __init__(self, parent=None, *, output_layout: bool = False) -> None:
        super().__init__(
            parent=parent,
            background="w",
            axisItems={
                "bottom": PublicationAxisItem("bottom"),
                "left": PublicationAxisItem("left"),
                "top": PublicationAxisItem("top"),
                "right": PublicationAxisItem("right"),
            },
        )
        self.setAntialiasing(True)
        # The page: the main plot, and under it a residual panel when the
        # graph asks for one (PLAN step 2).  A layout without margins or
        # spacing, so with one plot the page is exactly the main plot.
        self._panels = pg.GraphicsLayout()
        self._panels.layout.setContentsMargins(0, 0, 0, 0)
        self._panels.layout.setSpacing(0)
        self.setCentralItem(self._panels)
        self._panels.addItem(self.plotItem, row=0, col=0)
        self._residual_plot: pg.PlotItem | None = None
        self._panel_ids: set = set()
        self._restrict_context_menu()
        # True for the offscreen widget that lays out exported images: it is
        # sized to the page in points (zoom 1) and never downsampled.  False
        # for the interactive plot, which shows the same page zoomed to fit
        # its window (see OUTPUT_LAYOUT_DPI and ``updateMatrix``).
        self._output_layout = output_layout
        if output_layout:
            self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        # Sizes pyqtgraph draws in device pixels, by key: (apply, points,
        # scaled on export).  See ``_device_size``.
        self._device_sizes: dict[tuple, tuple[Callable[[float], None], float, bool]] = {}
        # Device pixels per point: the on-screen zoom (1 for output layout).
        self._device_scale = 1.0
        # Page size in points shown by the on-screen plot; None until rendered.
        self._page_size: tuple[int, int] | None = None
        self._device_scale_timer = QTimer(self)
        self._device_scale_timer.setSingleShot(True)
        self._device_scale_timer.setInterval(DEVICE_SCALE_DELAY_MS)
        self._device_scale_timer.timeout.connect(self._apply_pending_device_scale)
        # Arrow heads are drawn in screen pixels, so their angle depends on
        # the view's aspect; recomputed whenever the view transform changes.
        self._arrow_heads: list[tuple[pg.ArrowItem, tuple[float, float], tuple[float, float]]] = []
        self.getPlotItem().getViewBox().sigTransformChanged.connect(self._update_arrow_heads)
        # Cursor read-out, at most 30 updates per second.  A timer owned by
        # the widget, not a parentless pg.SignalProxy: freed later by the
        # garbage collector, such a proxy crashed the process.
        self._cursor_position = None
        self._cursor_timer = QTimer(self)
        self._cursor_timer.setSingleShot(True)
        self._cursor_timer.setInterval(33)
        self._cursor_timer.timeout.connect(self._emit_cursor)
        self.scene().sigMouseMoved.connect(self._mouse_moved)
        self._graph: GraphDocument | None = None
        self._snapshots: dict[str, PlotSeries] = {}
        self._legend = None
        self._curve_items: dict[str, pg.PlotDataItem] = {}
        self._error_items: dict[str, list[pg.ErrorBarItem]] = {}
        # PyQtGraph chooses automatic downsampling from the ViewBox width. A
        # new graph can be rendered while its tab still has a temporary small
        # geometry; its ``peak`` reducer then represents each bin by a
        # min/max pair at the same x coordinate. Refresh it after Qt has laid
        # out the tab, so the first visible frame uses the real canvas width.
        self._view_dependent_refresh = QTimer(self)
        self._view_dependent_refresh.setSingleShot(True)
        self._view_dependent_refresh.timeout.connect(self._refresh_view_dependent_data)
        # Problems met during the last render.  Curves, annotations and axis
        # ranges are drawn independently, so a failure in one must be
        # reported rather than silently truncating the rest of the plot.
        self.render_warnings: list[str] = []
        self._annotation_items: list[tuple[Annotation, object]] = []
        # File browser preview: temporary curves drawn over the graph.  They
        # are never part of the document, its snapshots, the legend, or any
        # exported image.
        self._preview_snapshots: tuple[PlotSeries, ...] = ()
        # Per preview curve: drawn solid (a fit) rather than dashed.
        self._preview_solid: tuple[bool, ...] = ()
        self._preview_items: list[pg.PlotDataItem] = []
        # True while automatic axes were widened to show the preview.
        self._preview_widened = False
        # View range right after the preview widened it.  While the view is
        # unchanged since then, output recomputes the graph's own ranges.
        self._range_with_preview = None

    def _restrict_context_menu(self) -> None:
        """Keep only right-click actions that cannot bypass the document.

        PyQtGraph's "Plot Options" (log axes, downsampling, alpha, grid,
        points), the ViewBox axis panels (persistent auto-range, invert, link)
        and the scene "Export..." would change the display or write output
        without the inspector, Undo, snapshots or preview isolation knowing.
        Bernardyn has its own controls for all of these.  "View All" fits
        all data through :meth:`view_all`; "Mouse Mode" stays.
        """
        plot = self.getPlotItem()
        plot.setMenuEnabled(enableMenu=False, enableViewBoxMenu=True)
        menu = plot.getViewBox().menu
        if menu is not None:
            menu.viewAll.triggered.disconnect()
            menu.viewAll.triggered.connect(self.view_all)
            for menu_action in menu.actions():
                submenu = menu_action.menu()
                if submenu is not None and submenu.title().endswith("axis"):
                    menu_action.setVisible(False)
        scene = self.scene()
        if hasattr(scene, "contextMenu"):
            scene.contextMenu = []

    @staticmethod
    def _css_size(points: float) -> str:
        """CSS font size for ``points``: one layout unit per point."""
        return f"{points:g}px"

    @staticmethod
    def _font(family: str, points: float) -> QFont:
        font = QFont(family)
        font.setPixelSize(max(1, round(points)))
        return font

    @staticmethod
    def output_layout_size(graph: GraphDocument) -> tuple[int, int]:
        """Size of the page in layout units (points), on screen and in output.

        The width is the physical output width; the height keeps the output
        pixel aspect so the exported scene is never stretched.
        """
        width = max(50, round(graph.width_in * OUTPUT_LAYOUT_DPI))
        height = max(50, round(width * graph.height_px / graph.width_px))
        return width, height

    @property
    def zoom(self) -> float:
        """On-screen device pixels per point (1 for the output-layout widget)."""
        return self._device_scale

    def zoom_percent(self) -> float:
        """Zoom relative to the page's nominal physical size on this screen.

        100 % shows ``width_in`` inches as the OS draws an inch: 72 logical
        pixels on macOS, 96 on Windows at any display scaling.
        """
        return 100.0 * self._device_scale * OUTPUT_LAYOUT_DPI / (self.logicalDpiX() or 96)

    # -- page zoom -------------------------------------------------------

    def updateMatrix(self, propagate=True):  # noqa: N802 - PyQtGraph API
        """Zoom the on-screen page uniformly to fit the window.

        PyQtGraph's own ``fitInView`` keeps a 2 px margin, so the zoom would
        not be exact; the transform is set directly instead.  The output
        layout widget keeps PyQtGraph's one-unit-per-pixel behaviour.
        """
        if getattr(self, "_output_layout", True) or getattr(self, "_page_size", None) is None:
            super().updateMatrix(propagate)
            return
        self.setSceneRect(self.range)
        viewport = self.viewport()
        zoom = min(viewport.width() / self.range.width(), viewport.height() / self.range.height())
        if zoom > 0:
            self.setTransform(QTransform.fromScale(zoom, zoom))
            self._set_device_scale(zoom)
        self.sigDeviceRangeChanged.emit(self, self.range)
        self.sigDeviceTransformChanged.emit(self)

    def _set_device_scale(self, scale: float) -> None:
        """Record a new zoom; restyle once it settles (DEVICE_SCALE_DELAY_MS).

        Items registered meanwhile (a render) use the new zoom at once.
        """
        if abs(scale - self._device_scale) <= 1e-9 * scale:
            return
        self._device_scale = scale
        self._device_scale_timer.start()

    def _apply_pending_device_scale(self) -> None:
        self._device_scale_timer.stop()
        # PyQtGraph dismantles a closed plot (axis labels become None), so a
        # restyle that was pending when the graph tab closed must not run.
        if getattr(self, "closed", False):
            return
        try:
            self._apply_device_scale(self._device_scale)
        except RuntimeError:  # pragma: no cover - items deleted with the scene
            pass

    def close(self):
        """Close the plot; a restyle still pending for a resize is dropped."""
        self._device_scale_timer.stop()
        return super().close()

    def flush_pending_zoom(self) -> None:
        """Apply a zoom change now instead of after DEVICE_SCALE_DELAY_MS."""
        if self._device_scale_timer.isActive():
            self._apply_pending_device_scale()

    # -- sizes drawn in device pixels --------------------------------------

    def _device_size(
        self, key: tuple, apply: Callable[[float], None], points: float, *, on_export=True
    ) -> None:
        """Give an item a size in points that pyqtgraph draws in device pixels.

        Cosmetic pens (every line: curves, error bars, axes, annotations),
        pixel-mode symbols and arrow heads ignore all transformations, so a
        width of 2 is 2 device pixels at any zoom and 2 image pixels at any
        DPI.  ``apply`` is called with ``points`` times the device pixels per
        point: the zoom on screen and, during export, the export scale.
        Symbols pass ``on_export=False``: PyQtGraph's exporter already scales
        them (``resolutionScale``).  The key replaces an earlier registration,
        so a restyled item keeps only its current size.
        """
        self._device_sizes[key] = (apply, points, on_export)
        apply(points * self._device_scale)

    def _scaled_pen(
        self, key: tuple, setter, color: QColor, width: float, style=Qt.PenStyle.SolidLine
    ) -> None:
        """Set a cosmetic pen whose ``width`` is in points (see ``_device_size``)."""
        self._device_size(
            key, lambda pixels: setter(pg.mkPen(color, width=pixels, style=style)), width
        )

    def _apply_device_scale(self, scale: float, *, exporting: bool = False) -> None:
        for apply, points, on_export in tuple(self._device_sizes.values()):
            if exporting and not on_export:
                continue
            try:
                apply(points * scale)
            except RuntimeError:  # pragma: no cover - item deleted with the scene
                continue

    @contextmanager
    def _export_scale(self, scale: float, painter: QPainter | None = None):
        """Scale device-pixel sizes for an export ``scale`` times the layout.

        ``painter`` is given when the scene is rendered directly (SVG) rather
        than through PyQtGraph's ImageExporter, which otherwise tells items
        such as scatter symbols about the export resolution itself.
        """
        items = []
        if painter is not None:
            items = [item for item in self.scene().items() if hasattr(item, "setExportMode")]
            options = {
                "antialias": True,
                "background": self.backgroundBrush().color(),
                "painter": painter,
                "resolutionScale": scale,
            }
            for item in items:
                item.setExportMode(True, options)
        self._apply_device_scale(scale, exporting=True)
        try:
            yield
        finally:
            for item in items:
                item.setExportMode(False)
            self._apply_device_scale(self._device_scale)

    def render_graph(self, graph: GraphDocument, snapshots: Mapping[str, PlotSeries]) -> None:
        page = self.output_layout_size(graph)
        self._device_sizes = {}
        if self._output_layout:
            if (self.width(), self.height()) != page:
                self.resize(*page)
        elif page != self._page_size:
            self._page_size = page
            pg.GraphicsView.setRange(self, QRectF(0, 0, *page), padding=0)
        previous_graph = self._graph
        previous_snapshots = self._snapshots
        plot = self.getPlotItem()
        previous_range = plot.getViewBox().viewRange() if previous_graph is not None else None
        reset_ranges = self._ranges_need_reset(previous_graph, graph, previous_snapshots, snapshots)
        self._graph = graph
        self._snapshots = dict(snapshots)
        self.render_warnings = []
        # Residual curves go to the panel under the main plot (PLAN step 2).
        self._panel_ids = self._residual_panel_ids(graph, snapshots)
        # PlotDataItem clipping/downsampling is view-dependent. Leaving
        # PyQtGraph's persistent auto-range enabled makes the view rescale
        # against its newly clipped bounds, which can visibly oscillate.
        # Bernardyn computes an automatic range once after the complete graph
        # is installed instead; a later graph/data edit invokes render again.
        plot.enableAutoRange(x=False, y=False)
        plot.clear()
        self._curve_items.clear()
        self._error_items.clear()
        # PlotItem.clear() removes data items but not its legend.  Removing a
        # legend from the scene without clearing plot.legend makes the next
        # addLegend() return a detached object, leaving legend controls with
        # no visible effect after the first render.
        self._remove_legend(plot)
        background = _color(graph.background)
        if graph.background_scope == "plot":
            self.setBackground(QColor(255, 255, 255, 255))
            plot.vb.setBackgroundColor(background)
        else:
            self.setBackground(background)
            plot.vb.setBackgroundColor(QColor(0, 0, 0, 0))
        # The right boxed axis is drawn against the outer edge of the graphics
        # view.  Reserve a few pixels *inside* that view so its pen is not
        # clipped on screen (the exporter does not have this clipping).
        plot.layout.setContentsMargins(0, 0, 4 if graph.box_axes else 0, 0)
        plot.setTitle(
            rich_text(graph.title),
            color=_color(graph.x_axis.color).name(),
            size=self._css_size(graph.typography.title_size),
            family=graph.typography.family,
        )
        # PlotItem's hard-coded 30 px title row clips larger selected title
        # fonts. Reserve enough height for the requested point size.
        title_height = max(30, round(graph.typography.title_size * 1.8))
        plot.titleLabel.setMaximumHeight(title_height)
        plot.layout.setRowFixedHeight(0, title_height)
        plot.setLabel(
            "bottom",
            rich_text(graph.x_axis.label),
            color=_color(graph.x_axis.color).name(),
            **{
                "font-size": self._css_size(graph.typography.axis_label_size),
                "font-family": graph.typography.family,
            },
        )
        plot.setLabel(
            "left",
            rich_text(graph.y_axis.label),
            color=_color(graph.y_axis.color).name(),
            **{
                "font-size": self._css_size(graph.typography.axis_label_size),
                "font-family": graph.typography.family,
            },
        )
        tick_font = self._font(graph.typography.family, graph.typography.tick_size)
        for axis_name, spec in (("bottom", graph.x_axis), ("left", graph.y_axis)):
            axis = plot.getAxis(axis_name)
            axis.disable_auto_si_prefix()
            axis.setTickFont(tick_font)
            axis.setStyle(showValues=True)
            axis.showLabel(True)
            axis.show_minor_tick_labels = spec.minor_tick_labels
            axis.set_tick_style(spec.tick_labels)
            axis.grid_minor = spec.grid_minor
            self._scaled_pen(("axis", axis_name), axis.setPen, _color(spec.color), spec.thickness)
            axis.setTextPen(pg.mkPen(_color(spec.color)))
            # AxisItem uses rendered font metrics and available axis length
            # to omit crowded lower-level labels.  Level 0 keeps major labels
            # only while retaining minor tick marks.
            axis.setStyle(
                maxTextLevel=2 if spec.minor_tick_labels else 0,
                hideOverlappingLabels=True,
                # Log axes can otherwise label every 2–9 minor interval at
                # smaller window widths.  Leave generous space between major
                # labels, with PyQtGraph pruning them as the view shrinks.
                textFillLimits=[(0, 0.55), (2, 0.45), (4, 0.35), (6, 0.25)],
            )
        for axis_name, spec in (("top", graph.x_axis), ("right", graph.y_axis)):
            axis = plot.getAxis(axis_name)
            axis.disable_auto_si_prefix()
            axis.setTickFont(tick_font)
            self._scaled_pen(("axis", axis_name), axis.setPen, _color(spec.color), spec.thickness)
            axis.setTextPen(pg.mkPen(_color(spec.color)))
            axis.setStyle(showValues=False)
            axis.grid_minor = spec.grid_minor
            plot.showAxis(axis_name, graph.box_axes)
        plot.showGrid(
            x=graph.x_axis.grid_major,
            y=graph.y_axis.grid_major,
            alpha=0.25,
        )
        plot.setLogMode(x=graph.x_axis.log, y=graph.y_axis.log)
        if graph.legend.visible:
            offsets = {
                "top-right": (-12, 12),
                "top-left": (12, 12),
                "bottom-right": (-12, -12),
                "bottom-left": (12, -12),
            }
            offset = graph.legend.offset or offsets.get(graph.legend.position, (-12, 12))
            self._legend = plot.addLegend(
                offset=offset,
                colCount=graph.legend.columns,
                frame=graph.legend.framed,
                labelTextColor=_color(graph.x_axis.color),
                labelTextSize=self._css_size(graph.typography.legend_size),
                sampleType=LegendSymbolSample,
            )
            # PyQtGraph legends ignore transformations, so they would neither
            # follow the page zoom on screen nor the export scale.  Anchored
            # to the ViewBox, they need no transformation of their own.
            self._legend.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, False)
            # Report where a drag leaves it, so the place is saved (TODO N08).
            legend = self._legend
            drag = legend.mouseDragEvent

            def legend_drag(event, legend=legend, drag=drag) -> None:
                drag(event)
                if event.isFinish():
                    self.legendMoved.emit(self._legend_offset(legend))

            legend.mouseDragEvent = legend_drag
            if graph.legend.framed:
                self._legend.setBrush(pg.mkBrush(255, 255, 255, 220))
                self._scaled_pen(("legend",), self._legend.setPen, QColor(90, 90, 90), 1.0)

        residual_plot = self._configure_residual_panel(graph, snapshots, tick_font)
        panel_graph = self._panel_graph(graph)
        for view in graph.series:
            if not view.visible or view.id not in snapshots:
                continue
            snapshot = snapshots[view.id]
            try:
                if view.id in self._panel_ids:
                    self._add_series(residual_plot, panel_graph, view.id, snapshot, view.style)
                else:
                    self._add_series(plot, graph, view.id, snapshot, view.style)
            except Exception as exc:  # pragma: no cover - depends on Qt/PyQtGraph
                # A curve that cannot be drawn must not take the annotations
                # and the axis ranges down with it: those are drawn after this
                # loop, and Qt swallows exceptions raised inside slots.
                log.exception("Could not draw series %r", snapshot.label)
                self.render_warnings.append(f"Could not draw {snapshot.label!r}: {exc}")
        self._apply_legend_typography(graph)
        try:
            self._add_annotations(graph)
        except Exception as exc:  # pragma: no cover - depends on Qt/PyQtGraph
            log.exception("Could not draw annotations")
            self.render_warnings.append(f"Could not draw annotations: {exc}")
        try:
            if reset_ranges:
                self._apply_ranges(graph)
            elif previous_range is not None:
                plot.getViewBox().setRange(
                    xRange=previous_range[0], yRange=previous_range[1], padding=0
                )
            self._apply_panel_range(graph)
        except Exception as exc:  # pragma: no cover - depends on Qt/PyQtGraph
            log.exception("Could not apply axis ranges")
            self.render_warnings.append(f"Could not apply axis ranges: {exc}")
        # Only meaningful once the axis ranges are final.
        try:
            self._review_annotations(graph)
        except Exception:  # pragma: no cover - diagnostics must never break a plot
            log.exception("Could not review annotation placement")
        # plot.clear() above removed the preview curves; draw them again.
        self._preview_items = []
        self._draw_preview(fit_ranges=reset_ranges)
        self._schedule_view_dependent_refresh()

    # -- residual panel (PLAN step 2) ----------------------------------------

    @staticmethod
    def _residual_panel_ids(graph: GraphDocument, snapshots: Mapping[str, PlotSeries]) -> set:
        """Series drawn in the residual panel: the shown residual curves.

        The same rule as ``core.compatibility.in_residual_panel``, which the
        controller uses to resolve them on a linear Y; from the snapshots
        here, as the renderer has no datasets.
        """
        if not graph.residual_panel.visible:
            return set()
        return {
            view.id
            for view in graph.series
            if view.visible
            and view.id in snapshots
            and snapshots[view.id].y_semantic == RESIDUAL_SEMANTIC
        }

    @staticmethod
    def _panel_graph(graph: GraphDocument) -> GraphDocument:
        """The graph as the residual panel uses it: linear, automatic Y."""
        return replace(
            graph,
            y_axis=replace(graph.y_axis, log=False, minimum=None, maximum=None, auto_range=True),
        )

    def _configure_residual_panel(
        self, graph: GraphDocument, snapshots: Mapping[str, PlotSeries], tick_font: QFont
    ) -> pg.PlotItem | None:
        """Add, style or remove the panel under the main plot; return it or None."""
        main = self.getPlotItem()
        if not self._panel_ids:
            if self._residual_plot is not None:
                main.getAxis("left").width_peers = []
                self._panels.removeItem(self._residual_plot)
                self._residual_plot = None
                main.getAxis("left")._updateWidth()
            return None
        if self._residual_plot is None:
            panel = pg.PlotItem(
                axisItems={
                    name: PublicationAxisItem(name) for name in ("bottom", "left", "top", "right")
                }
            )
            panel.setMenuEnabled(enableMenu=False, enableViewBoxMenu=False)
            panel.hideButtons()
            panel.setXLink(main)
            self._panels.addItem(panel, row=1, col=0)
            self._residual_plot = panel
        panel = self._residual_plot
        fraction = graph.residual_panel.height_fraction
        self._panels.layout.setRowStretchFactor(0, round((1 - fraction) * 100))
        self._panels.layout.setRowStretchFactor(1, round(fraction * 100))
        panel.clear()
        panel.setTitle(None)
        panel.layout.setContentsMargins(0, 0, 4 if graph.box_axes else 0, 0)
        panel.vb.setBackgroundColor(
            _color(graph.background) if graph.background_scope == "plot" else QColor(0, 0, 0, 0)
        )
        # Main plot: no X numbers or label; they sit under the panel.
        main_bottom = main.getAxis("bottom")
        main_bottom.setStyle(showValues=False)
        main_bottom.showLabel(False)
        residuals = [snapshots[view.id] for view in graph.series if view.id in self._panel_ids]
        first = residuals[0]
        label_style = {
            "font-size": self._css_size(graph.typography.axis_label_size),
            "font-family": graph.typography.family,
        }
        panel.setLabel(
            "bottom",
            rich_text(graph.x_axis.label),
            color=_color(graph.x_axis.color).name(),
            **label_style,
        )
        panel.setLabel(
            "left",
            rich_text(axis_label(first.y_label or "Residual", first.y_unit)),
            color=_color(graph.y_axis.color).name(),
            **label_style,
        )
        for axis_name, spec in (
            ("bottom", graph.x_axis),
            ("left", graph.y_axis),
            ("top", graph.x_axis),
            ("right", graph.y_axis),
        ):
            axis = panel.getAxis(axis_name)
            axis.disable_auto_si_prefix()
            axis.setTickFont(tick_font)
            self._scaled_pen(
                ("panel_axis", axis_name), axis.setPen, _color(spec.color), spec.thickness
            )
            axis.setTextPen(pg.mkPen(_color(spec.color)))
            if axis_name in ("top", "right"):
                axis.setStyle(showValues=False)
                panel.showAxis(axis_name, graph.box_axes)
            else:
                axis.set_tick_style(spec.tick_labels if axis_name == "bottom" else "auto")
                axis.grid_minor = spec.grid_minor
                axis.setStyle(
                    hideOverlappingLabels=True,
                    textFillLimits=[(0, 0.55), (2, 0.45), (4, 0.35), (6, 0.25)],
                )
        panel.showGrid(x=graph.x_axis.grid_major, y=graph.y_axis.grid_major, alpha=0.25)
        panel.setLogMode(x=graph.x_axis.log, y=False)
        zero = pg.InfiniteLine(pos=0, angle=0, movable=False)
        self._scaled_pen(
            ("panel_zero",),
            zero.setPen,
            _color(graph.y_axis.color, 0.6),
            1.0,
            Qt.PenStyle.DashLine,
        )
        panel.addItem(zero, ignoreBounds=True)
        # Both left axes take the wider one's width, so the plots line up.
        main_left, panel_left = main.getAxis("left"), panel.getAxis("left")
        main_left.width_peers = [panel_left]
        panel_left.width_peers = [main_left]
        main_left._updateWidth()
        return panel

    def _apply_panel_range(self, graph: GraphDocument) -> None:
        """Fit the residual panel's Y to its curves (X follows the main plot)."""
        panel = self._residual_plot
        if panel is None or not self._panel_ids:
            return
        values = [
            snapshot.y[np.isfinite(snapshot.y)]
            for series_id in self._panel_ids
            if (snapshot := self._snapshots.get(series_id)) is not None
        ]
        values = [value for value in values if value.size]
        if not values:
            return
        low = min(float(np.min(value)) for value in values)
        high = max(float(np.max(value)) for value in values)
        # Symmetric about zero reads naturally for normalised residuals.
        bound = max(abs(low), abs(high)) or 1.0
        panel.getViewBox().setYRange(-bound, bound, padding=0.05)

    def set_preview(self, snapshots, solid=()) -> None:
        """Show temporary grey preview curves; an empty sequence removes them.

        Curves are dashed, except those flagged in *solid* (fits), so data and
        model stay distinguishable without colour.
        """
        self._preview_snapshots = tuple(snapshots)
        flags = tuple(bool(flag) for flag in solid)
        self._preview_solid = flags + (False,) * (len(self._preview_snapshots) - len(flags))
        self._draw_preview(fit_ranges=True)

    @property
    def preview_labels(self) -> list[str]:
        return [snapshot.label for snapshot in self._preview_snapshots]

    def _draw_preview(self, *, fit_ranges: bool) -> None:
        plot = self.getPlotItem()
        for item in self._preview_items:
            plot.removeItem(item)
        self._preview_items = []
        for snapshot, solid in zip(self._preview_snapshots, self._preview_solid, strict=True):
            # No ``name``: the preview never enters the legend.
            pen = (
                pg.mkPen(QColor(40, 40, 40, 230), width=2.5)
                if solid
                else pg.mkPen(QColor(90, 90, 90, 220), width=2, style=Qt.PenStyle.DashLine)
            )
            item = pg.PlotDataItem(snapshot.x, snapshot.y, pen=pen, connect="finite")
            item.setZValue(1000)
            plot.addItem(item)
            if _ascending(snapshot.x):
                item.setDownsampling(auto=True, method="peak")
            _clip_to_view_if_ascending(item, snapshot.x)
            self._preview_items.append(item)
        graph = self._graph
        if not fit_ranges or graph is None:
            return
        view_box = self.getPlotItem().getViewBox()
        if self._preview_snapshots:
            # Automatic axes widen to show the preview (WAXS data previewed on a
            # USAXS graph would otherwise lie outside the view); fixed axes stay.
            self._apply_ranges(graph, include_preview=True)
            self._range_with_preview = view_box.viewRange()
            self._preview_widened = True
        elif self._preview_widened:
            self._apply_ranges(graph)
            self._preview_widened = False
            self._range_with_preview = None

    @contextmanager
    def _preview_hidden(self):
        """Exports show the graph, never the File browser preview.

        The preview's curves are hidden, and so is the extra room it made on
        automatic axes: output uses the graph's own viewport.  A zoom chosen
        after the preview appeared is deliberate and is kept.
        """
        shown = [item for item in self._preview_items if item.isVisible()]
        for item in shown:
            item.setVisible(False)
        view_box = self.getPlotItem().getViewBox()
        restore_range = None
        if (
            self._preview_widened
            and self._graph_has_auto_axis()
            and self._range_with_preview is not None
            and np.allclose(view_box.viewRange(), self._range_with_preview)
        ):
            restore_range = view_box.viewRange()
            self._apply_ranges(self._graph)
        try:
            yield
        finally:
            if restore_range is not None:
                view_box.setRange(xRange=restore_range[0], yRange=restore_range[1], padding=0)
            for item in shown:
                item.setVisible(True)

    def _graph_has_auto_axis(self) -> bool:
        graph = self._graph
        return graph is not None and (graph.x_axis.auto_range or graph.y_axis.auto_range)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._schedule_view_dependent_refresh()

    def _schedule_view_dependent_refresh(self) -> None:
        """Recalculate clipping/downsampling after the widget settles in its tab."""
        if getattr(self, "_output_layout", False):
            return  # output is settled explicitly and never downsampled
        if getattr(self, "_curve_items", None):
            self._view_dependent_refresh.start()

    def _refresh_view_dependent_data(self) -> None:
        """Invalidate PyQtGraph's display-only, width-dependent curve cache."""
        for item in tuple(self._curve_items.values()):
            # ``viewRangeChanged`` is the public PlotDataItem hook used by
            # ViewBox changes.  It clears the cached clipped/downsampled
            # display array while leaving Bernardyn's canonical snapshot
            # untouched.
            try:
                item.viewRangeChanged(changed=[True, False])
            except RuntimeError:  # the widget was closed before the timer fired
                return

    @staticmethod
    def _range_signature(graph: GraphDocument) -> tuple:
        return (
            graph.x_axis.log,
            graph.x_axis.minimum,
            graph.x_axis.maximum,
            graph.x_axis.auto_range,
            graph.y_axis.log,
            graph.y_axis.minimum,
            graph.y_axis.maximum,
            graph.y_axis.auto_range,
            tuple((view.id, view.visible) for view in graph.series),
        )

    def _ranges_need_reset(
        self,
        previous: GraphDocument | None,
        graph: GraphDocument,
        previous_snapshots: Mapping[str, PlotSeries],
        snapshots: Mapping[str, PlotSeries],
    ) -> bool:
        """Return whether a change genuinely changes the fitted data extent."""
        if previous is None or self._range_signature(previous) != self._range_signature(graph):
            return True
        return set(previous_snapshots) != set(snapshots) or any(
            previous_snapshots[key] is not snapshots[key] for key in snapshots
        )

    def _apply_legend_typography(self, graph: GraphDocument) -> None:
        if self._legend is None:
            return
        color = _color(graph.x_axis.color)
        for _, label in self._legend.items:
            label.setText(
                label.text,
                family=graph.typography.family,
                color=color,
                size=self._css_size(graph.typography.legend_size),
            )
        self._legend.updateSize()

    @staticmethod
    def _legend_offset(legend) -> tuple[float, float]:
        """The legend's place as an offset from the nearest plot-area corner.

        In the ViewBox's coordinates, which are points on the page, so the
        same offset holds on screen and in every export.
        """
        parent = legend.parentItem().boundingRect()
        box = legend.mapRectToParent(legend.boundingRect())
        left, top = box.left() - parent.left(), box.top() - parent.top()
        right, bottom = parent.right() - box.right(), parent.bottom() - box.bottom()
        # PyQtGraph anchors an offset <= 0 to the right/bottom edge, so a
        # legend flush with the left/top edge needs a (tiny) positive value.
        x = max(round(left, 1), 0.1) if left <= right else -max(round(right, 1), 0.0)
        y = max(round(top, 1), 0.1) if top <= bottom else -max(round(bottom, 1), 0.0)
        return (x, y)

    def _remove_legend(self, plot) -> None:
        """Fully dispose of PyQtGraph's out-of-band legend item."""
        legend = plot.legend
        if legend is not None:
            try:
                scene = legend.scene()
                if scene is not None:
                    scene.removeItem(legend)
            except RuntimeError:
                pass
        plot.legend = None
        self._legend = None

    def _add_series(
        self,
        plot: pg.PlotItem,
        graph: GraphDocument,
        series_id: str,
        snapshot: PlotSeries,
        style: SeriesStyle,
    ) -> None:
        symbol = None if style.symbol in (None, "none") else style.symbol
        item = pg.PlotDataItem(
            snapshot.x,
            snapshot.y,
            name=rich_text(snapshot.label),
            pen=None,
            symbol=symbol,
            symbolSize=style.symbol_size,
            connect="finite",
        )
        item.opts["legend_symbol_size"] = _legend_symbol_size(graph, style)
        self._style_symbol(series_id, item, style)
        self._style_series_sizes(series_id, item, style)
        plot.addItem(item)
        self._curve_items[series_id] = item
        if self._output_layout or not _ascending(snapshot.x):
            # Automatic downsampling follows the widget width in layout units
            # (points), far coarser than the exported pixels; output keeps
            # every point.  Unsorted X is never downsampled or clipped.
            item.setDownsampling(ds=1, auto=False)
        else:
            item.setDownsampling(auto=True, method="peak")
        _clip_to_view_if_ascending(item, snapshot.x)
        if style.show_error_bars and (snapshot.dx is not None or snapshot.dy is not None):
            errors = self._add_error_bars(graph, series_id, snapshot, style, plot)
            if errors:
                self._error_items[series_id] = errors

    def _style_series_sizes(
        self, series_id: str, item: pg.PlotDataItem, style: SeriesStyle
    ) -> None:
        """Line pen and symbol size of a series, both in points."""
        if _has_line(style):
            self._scaled_pen(
                ("curve", series_id),
                item.setPen,
                _color(style.color, style.opacity),
                style.line_width,
                LINE_STYLES.get(style.line_style, Qt.PenStyle.SolidLine),
            )
        else:
            self._device_sizes.pop(("curve", series_id), None)
            item.setPen(None)
        self._device_size(
            ("symbol", series_id), item.setSymbolSize, style.symbol_size, on_export=False
        )

    def _style_symbol(self, series_id: str, item: pg.PlotDataItem, style: SeriesStyle) -> None:
        """Filled symbols as before; open ones as a 1 pt outline (TODO N09)."""
        color = _color(style.color, style.opacity)
        key = ("symbol_pen", series_id)
        if style.symbol_filled:
            self._device_sizes.pop(key, None)
            item.setSymbolPen(pg.mkPen(color))
            item.setSymbolBrush(pg.mkBrush(color))
        else:
            item.setSymbolBrush(pg.mkBrush(None))
            self._scaled_pen(key, item.setSymbolPen, color, OPEN_SYMBOL_WIDTH_PT)

    def apply_graph(self, graph: GraphDocument, snapshots: Mapping[str, PlotSeries]) -> None:
        """Refresh the plot for ``graph``, restyling in place where possible.

        Deliberately not named ``update``: that is Qt's own repaint slot on
        QWidget, and overriding it with a different signature breaks every
        caller that schedules a repaint the normal way.
        """
        if not self._can_update_style_only(graph, snapshots):
            self.render_graph(graph, snapshots)
            return
        self._graph = graph
        self._snapshots = dict(snapshots)
        for view in graph.series:
            item = self._curve_items[view.id]
            style = view.style
            symbol = None if style.symbol in (None, "none") else style.symbol
            item.setSymbol(symbol)
            item.opts["legend_symbol_size"] = _legend_symbol_size(graph, style)
            self._style_symbol(view.id, item, style)
            self._style_series_sizes(view.id, item, style)
            for index, error in enumerate(self._error_items.get(view.id, [])):
                self._scaled_error_pen(view.id, index, error, style)
        # Legend swatches read the curve's pen/symbol when painted, but nothing
        # tells them the curve was restyled in place.
        if self._legend is not None:
            for sample, _ in self._legend.items:
                sample.update()

    def _can_update_style_only(
        self, graph: GraphDocument, snapshots: Mapping[str, PlotSeries]
    ) -> bool:
        previous = self._graph
        if previous is None or set(snapshots) != set(self._snapshots):
            return False
        if any(snapshots[key] is not self._snapshots[key] for key in snapshots):
            return False
        if replace(previous, series=()) != replace(graph, series=()):
            return False
        if len(previous.series) != len(graph.series):
            return False
        for old, new in zip(previous.series, graph.series, strict=True):
            if replace(old, style=new.style) != new:
                return False
            if (
                old.style.show_error_bars != new.style.show_error_bars
                or old.style.show_x_error_bars != new.style.show_x_error_bars
                or old.style.show_y_error_bars != new.style.show_y_error_bars
                or old.style.error_caps != new.style.error_caps
                or old.style.error_cap_size != new.style.error_cap_size
            ):
                return False
            if new.id not in self._curve_items:
                return False
        return True

    def _scaled_error_pen(
        self, series_id: str, index: int, error: pg.ErrorBarItem, style: SeriesStyle
    ) -> None:
        self._scaled_pen(
            ("error", series_id, index),
            lambda pen: error.setOpts(pen=pen),
            _color(style.error_color),
            style.error_width,
        )

    def _add_error_bars(
        self,
        graph: GraphDocument,
        series_id: str,
        snapshot: PlotSeries,
        style: SeriesStyle,
        plot: pg.PlotItem | None = None,
    ) -> list[pg.ErrorBarItem]:
        x = _coordinate(snapshot.x, graph.x_axis.log)
        y = _coordinate(snapshot.y, graph.y_axis.log)
        valid_coordinates = np.isfinite(x) & np.isfinite(y)
        errors: list[pg.ErrorBarItem] = []

        def cap_size(values: np.ndarray, axis_index: int) -> float:
            if not len(values):
                return 0.0
            span = float(np.max(values) - np.min(values))
            if not span > 0:
                # One point or a constant series: size the caps from the
                # graph's extent on that axis, not a fixed 1.0 data unit.
                reference = self._resolved_bounds(graph)[axis_index]
                span = reference[1] - reference[0] if reference is not None else 0.0
            return style.error_cap_size / 100 * span if span > 0 else 0.0

        if style.show_y_error_bars and snapshot.dy is not None:
            valid = valid_coordinates.copy()
            if graph.y_axis.log:
                upper = snapshot.y + snapshot.dy
                lower = _log_bar_end(snapshot.y - snapshot.dy, y, graph.y_axis)
                valid &= upper > 0
                with np.errstate(divide="ignore", invalid="ignore"):
                    top = np.log10(upper) - y
                    bottom = y - np.log10(lower)
            else:
                top = snapshot.dy
                bottom = snapshot.dy
            valid &= np.isfinite(top) & np.isfinite(bottom)
            if np.any(valid):
                errors.append(
                    pg.ErrorBarItem(
                        x=x[valid],
                        y=y[valid],
                        top=top[valid],
                        bottom=bottom[valid],
                        beam=cap_size(x[valid], 0) if style.error_caps else 0.0,
                    )
                )
        if style.show_x_error_bars and snapshot.dx is not None:
            valid = valid_coordinates.copy()
            if graph.x_axis.log:
                right = snapshot.x + snapshot.dx
                left = _log_bar_end(snapshot.x - snapshot.dx, x, graph.x_axis)
                valid &= right > 0
                with np.errstate(divide="ignore", invalid="ignore"):
                    right = np.log10(right) - x
                    left = x - np.log10(left)
            else:
                right = snapshot.dx
                left = snapshot.dx
            valid &= np.isfinite(right) & np.isfinite(left)
            if np.any(valid):
                errors.append(
                    pg.ErrorBarItem(
                        x=x[valid],
                        y=y[valid],
                        right=right[valid],
                        left=left[valid],
                        beam=cap_size(y[valid], 1) if style.error_caps else 0.0,
                    )
                )
        for index, error in enumerate(errors):
            self._scaled_error_pen(series_id, index, error, style)
            # Error bars never widen the view (see ``_resolved_bounds``); a bar
            # running to the bottom of a log axis must not stretch it.
            (plot or self.getPlotItem()).addItem(error, ignoreBounds=True)
        return errors

    def _add_annotations(self, graph: GraphDocument) -> None:
        plot = self.getPlotItem()
        self._annotation_items = []
        self._arrow_heads = []
        log.debug("drawing %d annotation(s)", len(graph.annotations))
        for annotation in graph.annotations:
            try:
                self._add_annotation(plot, graph, annotation)
            except Exception as exc:  # pragma: no cover - depends on Qt/PyQtGraph
                log.exception("Could not draw annotation %r", annotation.id)
                label = annotation.text or annotation.kind.value
                self.render_warnings.append(f"Could not draw annotation {label!r}: {exc}")

    def _add_annotation(
        self, plot: pg.PlotItem, graph: GraphDocument, annotation: Annotation
    ) -> None:
        # Most annotations are plot-view overlays above curves. Boxes are an
        # intentional exception: they are a highlighted region behind data.
        overlay_z = ANNOTATION_BASE_Z + annotation.z_order

        def add_overlay(item) -> None:
            item.setZValue(overlay_z)
            plot.addItem(item, ignoreBounds=True)
            self._annotation_items.append((annotation, item))

        color = _color(annotation.color)

        def line_pen(item) -> None:
            self._scaled_pen(
                ("annotation", annotation.id), item.setPen, color, annotation.line_width
            )

        problem = self._annotation_domain_problem(graph, annotation)
        if problem is not None:
            label = annotation.text or annotation.kind.value
            message = f"Annotation {label!r} is not drawn: {problem}"
            log.warning(message)
            self.render_warnings.append(message)
            return
        x, y = self._plot_position(graph, annotation.position)
        if annotation.kind is AnnotationKind.TEXT:
            item = pg.TextItem(annotation.text, color=color, anchor=(0, 1))
            item.setFont(self._font(graph.typography.family, annotation.font_size))
            item.setPos(x, y)
            add_overlay(item)
        elif annotation.kind is AnnotationKind.HLINE:
            rule = pg.InfiniteLine(pos=y, angle=0, movable=False)
            line_pen(rule)
            add_overlay(rule)
        elif annotation.kind is AnnotationKind.VLINE:
            rule = pg.InfiniteLine(pos=x, angle=90, movable=False)
            line_pen(rule)
            add_overlay(rule)
        elif annotation.kind is AnnotationKind.ARROW:
            if annotation.end is None:  # pragma: no cover - blocked by the model
                raise ValueError("arrow annotation has no end point")
            end_x, end_y = self._plot_position(graph, annotation.end)
            shaft = pg.PlotCurveItem([x, end_x], [y, end_y])
            line_pen(shaft)
            add_overlay(shaft)
            # The head is drawn in device pixels: its size follows the zoom
            # and export scale (_device_size), and its angle is set from the
            # shaft's on-screen direction by _update_arrow_heads.
            arrow = pg.ArrowItem(pos=(end_x, end_y), angle=0, brush=color, pen=color)
            self._device_size(
                ("annotation", annotation.id, "head"),
                lambda pixels, arrow=arrow: arrow.setStyle(
                    headLen=pixels, pen=pg.mkPen(color, width=pixels / ARROW_HEAD_LENGTH_PT)
                ),
                ARROW_HEAD_LENGTH_PT,
            )
            add_overlay(arrow)
            self._arrow_heads.append((arrow, (x, y), (end_x, end_y)))
            self._update_arrow_heads()
        elif annotation.kind is AnnotationKind.BOX:
            if annotation.end is None:  # pragma: no cover - blocked by the model
                raise ValueError("box annotation has no end point")
            end_x, end_y = self._plot_position(graph, annotation.end)
            rectangle = QGraphicsRectItem(
                QRectF(min(x, end_x), min(y, end_y), abs(end_x - x), abs(end_y - y))
            )
            line_pen(rectangle)
            rectangle.setBrush(pg.mkBrush(color))
            rectangle.setZValue(BOX_ANNOTATION_BASE_Z + annotation.z_order)
            plot.addItem(rectangle, ignoreBounds=True)
            self._annotation_items.append((annotation, rectangle))
        elif annotation.kind is AnnotationKind.POWER_LAW:
            if annotation.slope is None:
                raise ValueError("power-law slope guide has no exponent")
            q_center, intensity_center = annotation.position
            if q_center <= 0 or intensity_center <= 0:
                raise ValueError("power-law slope guide position must be positive")
            # A one-decade q segment centred geometrically at the annotation
            # position.  This gives I = B q^-P while B is chosen so the guide
            # sits at the visible position selected by the user.
            half_decade = math.sqrt(10)
            q_low, q_high = q_center / half_decade, q_center * half_decade
            if graph.x_axis.log and graph.y_axis.log:
                q_values = np.array([q_low, q_high])
            else:
                # The familiar straight guide is for log-log graphs. Still
                # render the mathematical curve on linear axes so a saved
                # guide does not disappear if its view is changed.
                q_values = np.geomspace(q_low, q_high, 64)
            intensity_values = intensity_center * (q_values / q_center) ** (-annotation.slope)
            x_values, y_values = self._plot_position_arrays(graph, q_values, intensity_values)
            x_low, y_low = x_values[0], y_values[0]
            x_high, y_high = x_values[-1], y_values[-1]
            curve = pg.PlotCurveItem(x_values, y_values)
            line_pen(curve)
            label = pg.TextItem(
                annotation.text or f"slope −{annotation.slope:g}",
                color=color,
                anchor=(0.5, 1),
            )
            label.setFont(self._font(graph.typography.family, annotation.font_size))
            label.setPos((x_low + x_high) / 2, max(y_low, y_high))

            def moved(offset_x: float, offset_y: float) -> None:
                center_x, center_y = self._plot_position(graph, annotation.position)
                moved_x, moved_y = center_x + offset_x, center_y + offset_y
                position = (
                    10**moved_x if graph.x_axis.log else moved_x,
                    10**moved_y if graph.y_axis.log else moved_y,
                )
                self.powerLawMoved.emit(annotation.id, position)

            guide = DraggablePowerLawGuide(moved)
            guide.addToGroup(curve)
            guide.addToGroup(label)
            add_overlay(guide)
        else:
            # No branch matched, so nothing was drawn.  Never let that pass
            # quietly: an annotation that is in the document but not on the
            # canvas looks identical to a rendering bug from every side.
            message = (
                f"Annotation kind {annotation.kind!r} was not drawn (no renderer branch matched)"
            )
            log.warning(message)
            self.render_warnings.append(message)

    def _update_arrow_heads(self, *_args) -> None:
        """Point each arrow head along its shaft as drawn on screen.

        The shaft runs between two data points, but the head ignores view
        transformations.  Its angle must therefore come from pixel positions:
        an angle computed in data units is wrong whenever the axes are not
        equally scaled (almost always).
        """
        if not self._arrow_heads:
            return
        view_box = self.getPlotItem().getViewBox()
        for arrow, start, end in self._arrow_heads:
            try:
                first = view_box.mapViewToScene(pg.Point(*start))
                second = view_box.mapViewToScene(pg.Point(*end))
            except RuntimeError:  # pragma: no cover - item deleted with the scene
                continue
            dx, dy = second.x() - first.x(), second.y() - first.y()
            if dx == 0 and dy == 0:
                continue
            # Scene y runs downwards; ArrowItem's angle 0 points left and
            # turns clockwise, so a rightwards shaft needs 180 degrees.
            arrow.setStyle(angle=180 - math.degrees(math.atan2(-dy, dx)))

    @staticmethod
    def _annotation_domain_problem(graph: GraphDocument, annotation: Annotation) -> str | None:
        """Explain why an annotation cannot be placed on these axes, or None.

        A zero or negative coordinate has no position on a logarithmic axis.
        It is reported, never reinterpreted as a log10 value.  Horizontal and
        vertical rules only need the coordinate that positions them.
        """
        needs_x = annotation.kind is not AnnotationKind.HLINE
        needs_y = annotation.kind is not AnnotationKind.VLINE
        points = [annotation.position]
        if annotation.end is not None and annotation.kind in (
            AnnotationKind.ARROW,
            AnnotationKind.BOX,
        ):
            points.append(annotation.end)
        for x, y in points:
            if needs_x and graph.x_axis.log and not x > 0:
                return f"x={x:g} is not positive on the logarithmic X axis"
            if needs_y and graph.y_axis.log and not y > 0:
                return f"y={y:g} is not positive on the logarithmic Y axis"
        return None

    @staticmethod
    def _plot_position(graph: GraphDocument, position: tuple[float, float]) -> tuple[float, float]:
        """Data coordinates in the plot's own units (log10 on log axes).

        Non-positive values on a log axis become NaN rather than being passed
        through as if they were already log10 values.
        """
        x, y = position
        if graph.x_axis.log:
            x = math.log10(x) if x > 0 else math.nan
        if graph.y_axis.log:
            y = math.log10(y) if y > 0 else math.nan
        return x, y

    @staticmethod
    def _plot_position_arrays(
        graph: GraphDocument, x: np.ndarray, y: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """Array counterpart to _plot_position for a reference curve."""
        return (
            np.log10(x) if graph.x_axis.log else x,
            np.log10(y) if graph.y_axis.log else y,
        )

    def _review_annotations(self, graph: GraphDocument) -> None:
        """Report annotations the view will not actually show.

        Annotations are added with ``ignoreBounds=True`` so they never stretch
        the axes, and a ViewBox clips its children.  An annotation placed
        outside the plotted range is therefore built correctly, added to the
        scene correctly, and still invisible -- which is the single most
        confusing way for this to fail, because every check short of looking
        at the pixels says the annotation is present.
        """
        if not self._annotation_items:
            return
        (x_low, x_high), (y_low, y_high) = self.getPlotItem().vb.viewRange()
        log.debug(
            "annotation review: view x=[%.6g, %.6g] y=[%.6g, %.6g] (plot units%s)",
            x_low,
            x_high,
            y_low,
            y_high,
            ", log10" if graph.x_axis.log or graph.y_axis.log else "",
        )
        for annotation, item in self._annotation_items:
            if not isinstance(
                item, (pg.TextItem, pg.InfiniteLine, pg.PlotCurveItem, QGraphicsRectItem)
            ):
                continue  # the arrow head shares its annotation with the shaft
            x, y = self._plot_position(graph, annotation.position)
            label = annotation.text or annotation.kind.value
            # A horizontal rule spans every x, a vertical rule every y.
            needs_x = annotation.kind is not AnnotationKind.HLINE
            needs_y = annotation.kind is not AnnotationKind.VLINE
            outside = []
            if annotation.end is not None and annotation.kind in (
                AnnotationKind.ARROW,
                AnnotationKind.BOX,
            ):
                # An arrow or a box is visible if any part of it is in view,
                # not only its start point (review 2026-12, C7).
                end_x, end_y = self._plot_position(graph, annotation.end)
                if max(x, end_x) < x_low or min(x, end_x) > x_high:
                    outside.append(f"x={annotation.position[0]:g}…{annotation.end[0]:g}")
                if max(y, end_y) < y_low or min(y, end_y) > y_high:
                    outside.append(f"y={annotation.position[1]:g}…{annotation.end[1]:g}")
            else:
                if needs_x and not x_low <= x <= x_high:
                    outside.append(f"x={annotation.position[0]:g}")
                if needs_y and not y_low <= y <= y_high:
                    outside.append(f"y={annotation.position[1]:g}")
            log.debug(
                "annotation %s kind=%s data=%s plot=(%.6g, %.6g) outside=%s",
                annotation.id,
                annotation.kind.value,
                annotation.position,
                x,
                y,
                outside or "no",
            )
            if outside:
                message = (
                    f"Annotation {label!r} is outside the plotted range "
                    f"({', '.join(outside)}); it is drawn but nothing is visible"
                )
                log.warning(message)
                self.render_warnings.append(message)
                continue
            if isinstance(item, pg.TextItem):
                self._fit_text_inside(item, label, x_high, y_high)
            log.debug("annotation %r drawn at (%.6g, %.6g)", label, x, y)

    def _fit_text_inside(self, item: pg.TextItem, label: str, x_high: float, y_high: float) -> None:
        """Flip a label's anchor so the ViewBox does not clip it away.

        The default anchor draws text up and to the right of its point, so a
        label placed at the right or top edge of the data is clipped to
        nothing even though its anchor point is inside the plot.
        """
        bounds = item.mapRectToView(item.boundingRect())
        # View coordinates run upwards, so compare against both edges rather
        # than assuming which of top/bottom is numerically larger.
        text_right = max(bounds.left(), bounds.right())
        text_top = max(bounds.top(), bounds.bottom())
        anchor_x = 1.0 if text_right > x_high else 0.0
        anchor_y = 0.0 if text_top > y_high else 1.0
        if (anchor_x, anchor_y) == (0.0, 1.0):
            return
        item.setAnchor(pg.Point(anchor_x, anchor_y))
        log.debug(
            "annotation %r re-anchored to (%g, %g): its text ran past the plot edge",
            label,
            anchor_x,
            anchor_y,
        )

    def _apply_ranges(self, graph: GraphDocument, *, include_preview: bool = False) -> None:
        plot = self.getPlotItem()
        view_box = plot.getViewBox()
        view_box.disableAutoRange()
        x_range, y_range = self._resolved_bounds(graph, include_preview=include_preview)
        auto_x = x_range if graph.x_axis.auto_range else None
        auto_y = y_range if graph.y_axis.auto_range else None
        if auto_x is not None or auto_y is not None:
            view_box.setRange(xRange=auto_x, yRange=auto_y, padding=0.02)
        for name, axis, data_range, set_range in (
            ("X axis", graph.x_axis, x_range, plot.setXRange),
            ("Y axis", graph.y_axis, y_range, plot.setYRange),
        ):
            if axis.auto_range or (axis.minimum is None and axis.maximum is None):
                continue
            problem = axis.range_problem(name)
            fixed = None if problem is not None else self._fixed_range(axis, data_range)
            if fixed is None:
                message = f"Fixed {name} range not applied: " + (
                    problem or "minimum must be below maximum (a missing limit follows the data)"
                )
                # Export re-applies ranges; report each problem once per render.
                if message not in self.render_warnings:
                    self.render_warnings.append(message)
                continue
            set_range(*fixed, padding=0)

    @staticmethod
    def _fixed_range(axis, data_range: tuple[float, float] | None) -> tuple[float, float] | None:
        """Fixed limits in plot units; a missing side follows the data extent."""
        limits = [
            None if value is None else (math.log10(value) if axis.log else value)
            for value in (axis.minimum, axis.maximum)
        ]
        if None in limits:
            if data_range is None:
                return None
            limits = [
                data if limit is None else limit
                for limit, data in zip(limits, data_range, strict=True)
            ]
        low, high = limits
        if low >= high:
            return None
        return low, high

    def _mouse_moved(self, position) -> None:
        self._cursor_position = position
        if not self._cursor_timer.isActive():
            self._cursor_timer.start()

    def _emit_cursor(self) -> None:
        if self._cursor_position is not None:
            self.cursorMoved.emit(self.cursor_readout(self._cursor_position))

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.cursorMoved.emit(None)
        super().leaveEvent(event)

    def cursor_readout(self, scene_position) -> str | None:
        """Status-bar text for the cursor at *scene_position* (TODO N04).

        The cursor's X and Y in data units and, within 12 screen pixels, the
        nearest plotted point: its series, source row, values and
        uncertainty.  None when the cursor is outside the plot area.
        """
        graph = self._graph
        if graph is None:
            return None
        # The main plot, or the residual panel (linear Y, its own curves).
        view_box = self.getPlotItem().getViewBox()
        in_panel = False
        if not view_box.sceneBoundingRect().contains(scene_position):
            panel = self._residual_plot
            if panel is None or not panel.getViewBox().sceneBoundingRect().contains(scene_position):
                return None
            view_box, in_panel = panel.getViewBox(), True
        point = view_box.mapSceneToView(scene_position)
        vx, vy = point.x(), point.y()
        x_log, y_log = graph.x_axis.log, graph.y_axis.log and not in_panel
        x_value = 10.0**vx if x_log else vx
        y_value = 10.0**vy if y_log else vy
        text = f"X = {x_value:.4g}   Y = {y_value:.4g}"
        pixel_width, pixel_height = view_box.viewPixelSize()
        if not pixel_width or not pixel_height:
            return text
        visible = {
            view.id
            for view in graph.series
            if view.visible and (view.id in self._panel_ids) == in_panel
        }
        best = None
        with np.errstate(invalid="ignore", divide="ignore"):
            for series_id, snapshot in self._snapshots.items():
                if series_id not in visible or not len(snapshot.x):
                    continue
                xs = np.log10(snapshot.x) if x_log else snapshot.x
                ys = np.log10(snapshot.y) if y_log else snapshot.y
                distance = np.hypot((xs - vx) / pixel_width, (ys - vy) / pixel_height)
                if not np.isfinite(distance).any():
                    continue
                index = int(np.nanargmin(distance))
                if best is None or distance[index] < best[0]:
                    best = (float(distance[index]), snapshot, index)
        if best is None or best[0] > 12:
            return text
        _distance, snapshot, index = best
        x_unit = format_unit(snapshot.x_unit)
        y_unit = format_unit(snapshot.y_unit)
        value = f"{snapshot.y_label or 'y'} = {snapshot.y[index]:.4g}"
        if snapshot.dy is not None and np.isfinite(snapshot.dy[index]):
            value += f" ± {snapshot.dy[index]:.2g}"
        if y_unit:
            value += f" {y_unit}"
        position = f"{snapshot.x_label or 'x'} = {snapshot.x[index]:.4g}"
        if x_unit:
            position += f" {x_unit}"
        row = int(snapshot.source_indices[index])
        return f"{text}   |   {snapshot.label or 'series'}, row {row}: {position}, {value}"

    def current_view_limits(self) -> tuple[tuple[float, float], tuple[float, float]]:
        """The visible X and Y ranges in data units (log axes: not log10)."""
        (x_low, x_high), (y_low, y_high) = self.getPlotItem().getViewBox().viewRange()
        graph = self._graph
        x_log = bool(graph and graph.x_axis.log)
        y_log = bool(graph and graph.y_axis.log)
        x = (10.0**x_low, 10.0**x_high) if x_log else (x_low, x_high)
        y = (10.0**y_low, 10.0**y_high) if y_log else (y_low, y_high)
        return (float(x[0]), float(x[1])), (float(y[0]), float(y[1]))

    def autoscale(self) -> None:
        """Fit the current data without requiring a document rerender."""
        if self._graph is not None:
            self._apply_ranges(self._graph, include_preview=bool(self._preview_snapshots))
            self._apply_panel_range(self._graph)

    def view_all(self) -> None:
        """Right-click "View All": fit all data on both axes, fixed or not.

        Only the view changes.  Fixed limits stay in the document and come
        back on the next refit (an edit that changes the data or the axes)
        and in every exported or copied image, so the user is told.
        """
        graph = self._graph
        if graph is None:
            return
        x_range, y_range = self._resolved_bounds(
            graph, include_preview=bool(self._preview_snapshots)
        )
        if x_range is None and y_range is None:
            return
        view_box = self.getPlotItem().getViewBox()
        view_box.disableAutoRange()
        view_box.setRange(xRange=x_range, yRange=y_range, padding=0.02)
        fixed = [
            name
            for name, axis in (("X", graph.x_axis), ("Y", graph.y_axis))
            if not axis.auto_range and (axis.minimum is not None or axis.maximum is not None)
        ]
        if fixed:
            self.statusMessage.emit(
                f"View All shows all data, but the {' and '.join(fixed)} "
                f"{'axis has' if len(fixed) == 1 else 'axes have'} fixed limits; "
                "they return when the data or axes change, and exported images use them. "
                "Use Autoscale in the inspector to switch to automatic axes."
            )

    def _resolved_bounds(
        self, graph: GraphDocument, *, include_preview: bool = False
    ) -> tuple[tuple[float, float] | None, tuple[float, float] | None]:
        """Bounds from complete snapshots, independent of view clipping.

        Error bars do not widen the bounds.  On a log axis a bar reaching
        almost to zero (common for background-subtracted SAXS data) would
        stretch the range over tens of empty decades.
        """
        x_values: list[np.ndarray] = []
        y_values: list[np.ndarray] = []
        shown: list[PlotSeries] = [
            snapshot
            for view in graph.series
            if view.visible
            and view.id not in self._panel_ids  # the residual panel fits its own Y
            and (snapshot := self._snapshots.get(view.id)) is not None
        ]
        if include_preview:
            shown.extend(self._preview_snapshots)
        for snapshot in shown:
            with np.errstate(divide="ignore", invalid="ignore"):
                x = _coordinate(snapshot.x, graph.x_axis.log)
                y = _coordinate(snapshot.y, graph.y_axis.log)
            valid = np.isfinite(x) & np.isfinite(y)
            if np.any(valid):
                x_values.append(x[valid])
                y_values.append(y[valid])

        def span(values: list[np.ndarray], logarithmic: bool) -> tuple[float, float] | None:
            if not values:
                return None
            low = min(float(np.min(value)) for value in values)
            high = max(float(np.max(value)) for value in values)
            if low == high:
                # One point or a constant: half a decade on a log axis, 10 %
                # of the value on a linear one (q = 0.05 must not give an
                # X range of -0.99 to 1.09; review 2026-12, L14).
                padding = 0.5 if logarithmic else (abs(low) * 0.1 or 1.0)
                return (low - padding, high + padding)
            return (low, high)

        return span(x_values, graph.x_axis.log), span(y_values, graph.y_axis.log)

    def settle_layout(self, passes: int = 3) -> None:
        """Paint and lay the widget out until axis widths and tick labels settle.

        PyQtGraph sizes axes from their tick-label text and decides which
        labels overlap only while painting, so a scene that was never painted
        has stale axis widths (the Y title over the tick labels) and drops
        labels such as ``2.000e+03``.  Each pass paints offscreen and then
        delivers the layout requests that painting posted.
        """
        if not self.isVisible():
            self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            self.show()
        for _ in range(passes):
            QApplication.sendPostedEvents()
            QApplication.processEvents()
            self.grab()
        QApplication.sendPostedEvents()
        QApplication.processEvents()
        self.flush_pending_zoom()
        self._update_arrow_heads()

    @contextmanager
    def _output_widget(self):
        """Yield a settled widget laid out for output (see OUTPUT_LAYOUT_DPI).

        An output-layout widget (the headless API) is used directly.  The
        interactive plot instead hands its graph, snapshots and current view
        range (a mouse zoom is kept; the File browser preview is not) to a
        temporary offscreen widget, so output never depends on the window.
        """
        if self._output_layout:
            self.settle_layout()
            yield self
            return
        if self._graph is None:
            yield self  # nothing rendered yet; never hide the on-screen widget
            return
        with self._preview_hidden():
            view_range = self.getPlotItem().getViewBox().viewRange()
        output = Plot2DWidget(output_layout=True)
        try:
            output.render_graph(self._graph, self._snapshots)
            output.settle_layout(passes=1)
            output.getPlotItem().getViewBox().setRange(
                xRange=view_range[0], yRange=view_range[1], padding=0
            )
            output.settle_layout()
            yield output
        finally:
            output.close()
            output.deleteLater()

    def _output_size(self, width: int | None) -> tuple[int, int]:
        graph = self._graph
        image_width = width or (graph.width_px if graph else 1600)
        image_height = (
            round(image_width * graph.height_px / graph.width_px)
            if width is not None and graph is not None
            else (graph.height_px if graph else 1000)
        )
        return image_width, image_height

    def _export_raster(self, image_width: int, image_height: int):
        """Scale this (output-layout) scene to an exact raster size."""
        layout_width = self._panels.sceneBoundingRect().width() or image_width
        with self._export_scale(image_width / layout_width):
            exporter = pyqtgraph.exporters.ImageExporter(self._panels)
            exporter.parameters()["width"] = image_width
            # ImageExporter normally derives height from the widget's aspect;
            # a graph's output size is an explicit export size instead.
            exporter.parameters().param("height").setValue(
                image_height, blockSignal=exporter.widthChanged
            )
            return exporter.export(toBytes=True)

    def capture_preview(self, width: int = 1200) -> bytes:
        """PNG thumbnail of the output, stored in packages as the archived preview."""
        image_width, image_height = self._output_size(width)
        with self._output_widget() as output:
            image = output._export_raster(image_width, image_height)
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        return bytes(data)

    capture_snapshot = capture_preview

    def capture_output_image(self, width: int | None = None):
        """Render the exact raster image used for export, preview and clipboard copy."""
        image_width, image_height = self._output_size(width)
        with self._output_widget() as output:
            return output._export_raster(image_width, image_height)

    def save_image(self, path: str | Path, width: int | None = None) -> Path:
        destination = Path(path)
        if not destination.parent.is_dir():
            raise FileNotFoundError(f"output directory does not exist: {destination.parent}")
        handle = tempfile.NamedTemporaryFile(
            prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent, delete=False
        )
        temporary = Path(handle.name)
        handle.close()

        def discard_temporary() -> None:
            """Do not let cleanup hide the original export failure on Windows."""
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

        suffix = destination.suffix.lower()
        if suffix in {".svg", ".pdf"}:
            # PyQtGraph caches each axis in a QPicture recorded at Qt's default
            # logical DPI; a device at any other resolution (the output DPI)
            # replays it scaled, with giant, misplaced tick labels.  Vector
            # output is therefore written at that DPI.  Its physical size
            # (``width_in``) is all that matters.
            resolution = QPicture().logicalDpiX() or OUTPUT_LAYOUT_DPI
            if self._graph is not None:
                width_in = self._graph.width_in
                height_in = width_in * self._graph.height_px / self._graph.width_px
            else:
                width_in, height_in = 1600 / resolution, 1000 / resolution
            size = QSize(round(width_in * resolution), round(height_in * resolution))
            title = self._graph.title if self._graph else "Bernardyn graph"
            if suffix == ".svg":
                self._write_svg(temporary, size, resolution, title, discard_temporary)
            else:
                self._write_pdf(temporary, size, resolution, (width_in, height_in), title)
        else:
            image = self.capture_output_image(width)
            if self._graph is None:
                dpi = 300.0
            elif width is None:
                dpi = float(self._graph.dpi)
            else:
                # A width override keeps the physical page: the metadata
                # must describe that page, not the document's DPI (L15).
                dpi = image.width() / self._graph.width_in
            image.setDotsPerMeterX(round(dpi / 0.0254))
            image.setDotsPerMeterY(round(dpi / 0.0254))
            image_format = destination.suffix.lstrip(".").upper()
            if image_format in {"TIF", "TIFF"}:
                # LZW: lossless and accepted by journals; uncompressed TIFF of
                # a 300 dpi figure is ~10 MB.
                writer = QImageWriter(str(temporary), b"tiff")
                writer.setCompression(1)
                written = writer.write(image)
                del writer
            else:
                # Qt's default JPEG quality (about 75) shows artefacts around text.
                quality = JPEG_QUALITY if image_format in {"JPG", "JPEG"} else -1
                written = image.save(str(temporary), image_format, quality)
            if not written:
                discard_temporary()
                raise OSError(f"could not write image: {destination}")
        try:
            if not temporary.is_file() or temporary.stat().st_size == 0:
                raise OSError(f"could not write image: {destination}")
            os.replace(temporary, destination)
        except Exception:
            discard_temporary()
            raise
        return destination

    def _paint_vector(self, painter: QPainter, size: QSize) -> None:
        """Paint the output page onto a vector device of *size* device units."""
        with self._output_widget() as output:
            source = output._panels.sceneBoundingRect()
            scale = size.width() / (source.width() or size.width())
            # QGraphicsScene.render does not paint the view's background
            # brush: without this a dark canvas is lost and a white one is
            # transparent (review 2026-12, M6).
            painter.fillRect(QRectF(0, 0, size.width(), size.height()), output.backgroundBrush())
            with output._export_scale(scale, painter):
                output.scene().render(painter, QRectF(0, 0, size.width(), size.height()), source)

    def _write_svg(self, temporary: Path, size: QSize, resolution: int, title: str, discard):
        data = QByteArray()
        buffer = QBuffer(data)
        if not buffer.open(QIODevice.OpenModeFlag.WriteOnly):
            discard()
            raise OSError(f"could not create SVG output: {temporary}")
        generator = QSvgGenerator()
        generator.setOutputDevice(buffer)
        generator.setSize(size)
        generator.setViewBox(QRect(0, 0, size.width(), size.height()))
        generator.setResolution(resolution)
        generator.setTitle(title)
        painter = QPainter(generator)
        try:
            self._paint_vector(painter, size)
        finally:
            painter.end()
            # Rendering to memory avoids an SVG-generator file handle
            # locking the temporary file before its atomic replacement.
            del painter
            del generator
            buffer.close()
        if not data:
            discard()
            raise OSError(f"could not write image: {temporary}")
        temporary.write_bytes(bake_cosmetic_strokes(bytes(data)))

    def _write_pdf(
        self, temporary: Path, size: QSize, resolution: int, page_in: tuple, title: str
    ) -> None:
        """Vector PDF on a page of exactly the figure's size (TODO N01)."""
        writer = QPdfWriter(str(temporary))
        writer.setResolution(resolution)
        writer.setPageSize(
            QPageSize(
                QSizeF(*page_in),
                QPageSize.Unit.Inch,
                "Bernardyn figure",
                QPageSize.SizeMatchPolicy.ExactMatch,
            )
        )
        writer.setPageMargins(QMarginsF(0, 0, 0, 0))
        writer.setTitle(title)
        writer.setCreator("Bernardyn")
        painter = QPainter(writer)
        try:
            if not painter.isActive():
                raise OSError(f"could not create PDF output: {temporary}")
            self._paint_vector(painter, size)
        finally:
            painter.end()
            # Release the file before the atomic replacement (Windows).
            del painter
            del writer

    def copy_to_clipboard(self) -> None:
        QApplication.clipboard().setImage(self.capture_output_image())
