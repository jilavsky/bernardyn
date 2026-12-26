"""Graph inspector that edits GraphDocument values, never renderer objects."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import fields, replace

from bernardyn.core.models import Dataset, GraphDocument, PlotSeries, SeriesView
from bernardyn.core.transforms import TransformRegistry
from bernardyn.core.units import format_unit
from bernardyn.gui import raised_buttons
from bernardyn.gui._qt import (
    QAbstractItemView,
    QCheckBox,
    QColor,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFont,
    QFontComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSignalBlocker,
    QSpinBox,
    QSplitter,
    Qt,
    QTabWidget,
    QTimer,
    QVBoxLayout,
    QWidget,
    Signal,
)
from bernardyn.gui.dataset_filters import DATASET_FILTERS, matches_dataset_filter
from bernardyn.gui.dialogs import AnnotationDialog
from bernardyn.gui.widgets import (
    ScientificSpinBox,
    color_swatch_qss,
    format_scientific,
    guard_wheel,
    parse_number,
)
from bernardyn.io.results import result_summary

__all__ = [
    "InspectorWidget",
]


class InspectorWidget(QScrollArea):
    graphChanged = Signal(object, bool, str)
    #: Like graphChanged, for deliberate changes to which series the graph
    #: holds (Remove).  The window then accepts an emptied series list.
    seriesListChanged = Signal(object, bool, str)
    transformRequested = Signal(str)
    resetRequested = Signal()
    outputPreviewRequested = Signal()
    autoscaleRequested = Signal()
    zoomLimitsRequested = Signal()

    def __init__(self, transforms: TransformRegistry, parent=None) -> None:
        super().__init__(parent)
        self.transforms = transforms
        self._graph: GraphDocument | None = None
        self._datasets: Mapping[str, Dataset] = {}
        # These are the exact, resolved arrays passed to the renderer.  They
        # are deliberately kept separate from the canonical Dataset catalog.
        self._snapshots: Mapping[str, PlotSeries] = {}
        self._syncing = False
        self._pending_live_edit = None
        self._live_update_timer = QTimer(self)
        self._live_update_timer.setSingleShot(True)
        self._live_update_timer.setInterval(200)  # at most 5 graph updates/s
        self._live_update_timer.timeout.connect(self._flush_live_edit)
        self.setWidgetResizable(True)
        content = QWidget(self)
        self.setWidget(content)
        layout = QVBoxLayout(content)
        self.tabs = QTabWidget(content)
        self.tabs.addTab(self._build_graph_group(), "Graph")
        self._three_d_tab_index = self.tabs.addTab(self._build_3d_group(), "3D")
        self.tabs.addTab(self._build_series_group(), "Datasets")
        self.tabs.addTab(self._build_annotation_group(), "Annotations")
        layout.addWidget(self.tabs, 1)
        self.warning = QLabel(self)
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet("color: #9a6700")
        layout.addWidget(self.warning)
        layout.addStretch(1)
        self._wheel_guard = guard_wheel(self, content)

    def _build_graph_group(self) -> QGroupBox:
        group = QGroupBox("Graph", self)
        form = QFormLayout(group)
        self.title = QLineEdit(group)
        self.title.editingFinished.connect(self._edit_graph_text)
        self.description = QLineEdit(group)
        self.notes = QLineEdit(group)
        self.description.editingFinished.connect(self._edit_graph_text)
        self.notes.editingFinished.connect(self._edit_graph_text)
        self.renderer = QComboBox(group)
        self.renderer.addItem("2D plot", "plot2d")
        self.renderer.addItem("3D waterfall", "opengl_waterfall")
        self.renderer.addItem("3D surface", "opengl_surface")
        self.renderer.currentIndexChanged.connect(self._edit_renderer)
        self.transform = QComboBox(group)
        for item in self.transforms:
            self.transform.addItem(item.name, item.id)
        self.transform.currentIndexChanged.connect(self._request_transform)
        self.x_label = QLineEdit(group)
        self.y_label = QLineEdit(group)
        self.x_label.editingFinished.connect(self._edit_graph_text)
        self.y_label.editingFinished.connect(self._edit_graph_text)
        self.x_log = QCheckBox("Log X", group)
        self.y_log = QCheckBox("Log Y", group)
        self.x_log.toggled.connect(self._edit_axes)
        self.y_log.toggled.connect(self._edit_axes)
        log_row = QWidget(group)
        log_layout = QHBoxLayout(log_row)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_layout.addWidget(self.x_log)
        log_layout.addWidget(self.y_log)
        self.x_auto = QCheckBox("Auto X", group)
        self.y_auto = QCheckBox("Auto Y", group)
        self.x_auto.toggled.connect(self._edit_axes)
        self.y_auto.toggled.connect(self._edit_axes)
        auto_row = QWidget(group)
        auto_layout = QHBoxLayout(auto_row)
        auto_layout.setContentsMargins(0, 0, 0, 0)
        auto_layout.addWidget(self.x_auto)
        auto_layout.addWidget(self.y_auto)
        auto_layout.addStretch(1)
        self.autoscale = QPushButton("Autoscale", group)
        self.autoscale.setToolTip("Enable Auto X and Auto Y, then fit the displayed data")
        self.autoscale.clicked.connect(self._autoscale_axes)
        auto_layout.addWidget(self.autoscale)
        self.use_zoom = QPushButton("Use zoom", group)
        self.use_zoom.setToolTip(
            "Keep the range you zoomed to: store it as fixed X and Y limits "
            "(saved with the graph and used in every export)."
        )
        self.use_zoom.clicked.connect(self.zoomLimitsRequested.emit)
        auto_layout.addWidget(self.use_zoom)
        self.axis_x_min = QLineEdit(group)
        self.axis_x_max = QLineEdit(group)
        self.axis_y_min = QLineEdit(group)
        self.axis_y_max = QLineEdit(group)
        for field in (
            self.axis_x_min,
            self.axis_x_max,
            self.axis_y_min,
            self.axis_y_max,
        ):
            field.setPlaceholderText("automatic")
            field.editingFinished.connect(self._edit_axes)
        self.x_grid = QCheckBox("X grid", group)
        self.y_grid = QCheckBox("Y grid", group)
        self.x_grid.toggled.connect(self._edit_axes)
        self.y_grid.toggled.connect(self._edit_axes)
        self.minor_grid = QCheckBox("Minor lines", group)
        self.minor_grid.setToolTip("Also draw grid lines at the minor ticks.")
        self.minor_grid.toggled.connect(self._edit_axes)
        grid_row = QWidget(group)
        grid_layout = QHBoxLayout(grid_row)
        grid_layout.setContentsMargins(0, 0, 0, 0)
        grid_layout.addWidget(self.x_grid)
        grid_layout.addWidget(self.y_grid)
        grid_layout.addWidget(self.minor_grid)
        self.box_axes = QCheckBox("Show top and right axes", group)
        self.box_axes.toggled.connect(self._edit_axes)
        self.minor_tick_labels = QCheckBox("Show minor tick labels", group)
        self.minor_tick_labels.toggled.connect(self._edit_axes)
        # AxisSpec.tick_labels per axis (TODO N05).
        self.x_tick_style = QComboBox(group)
        self.y_tick_style = QComboBox(group)
        for combo in (self.x_tick_style, self.y_tick_style):
            combo.addItem("Auto", "auto")
            combo.addItem("10ⁿ / ×10ⁿ", "power")
            combo.addItem("Plain", "plain")
            combo.setToolTip(
                "Auto: notation chosen from the range. 10ⁿ: powers of ten on a log axis, "
                "a common ×10ⁿ after the label on a linear axis. Plain: decimal numbers."
            )
            combo.currentIndexChanged.connect(lambda _index: self._edit_axes())
        self.axis_thickness = self._double(0.1, 10, 1)
        self.axis_thickness.valueChanged.connect(
            lambda _: self._schedule_live_edit(self._edit_axes)
        )
        self.axis_thickness.editingFinished.connect(lambda: self._finish_live_edit(self._edit_axes))
        self.axis_color = QPushButton("Choose…", group)
        self.axis_color.clicked.connect(self._choose_axis_color)
        self.font_family = QFontComboBox(group)
        self.font_family.currentFontChanged.connect(self._edit_typography)
        self.title_font_size = QSpinBox(group)
        self.font_size = QSpinBox(group)
        self.tick_font_size = QSpinBox(group)
        for control in (
            self.title_font_size,
            self.font_size,
            self.tick_font_size,
        ):
            control.setRange(6, 144)
            control.setMinimumWidth(88)
            control.valueChanged.connect(lambda _: self._schedule_live_edit(self._edit_typography))
            control.editingFinished.connect(lambda: self._finish_live_edit(self._edit_typography))
        # Output size in pixels.  Editing it keeps the DPI and changes the
        # physical size, so typed journal pixel sizes are exact; text and line
        # sizes stay in points and scale with the new page.
        self.width_px = QSpinBox(group)
        self.height_px = QSpinBox(group)
        for control, value in ((self.width_px, 1950), (self.height_px, 1350)):
            control.setRange(100, 16384)
            control.setValue(value)
            control.setToolTip(
                "Exported image size in pixels. Changing it keeps the DPI and changes the "
                "size in inches; font, line and symbol sizes stay in points, so they scale "
                "with the page"
            )
            control.editingFinished.connect(self._edit_dimensions)
        self.width_in = self._double(0.1, 200, 6.5)
        self.height_in = self._double(0.1, 200, 4.5)
        self.dpi = QSpinBox(group)
        self.dpi.setRange(36, 2400)
        self.dpi.setValue(300)
        for control in (self.width_in, self.height_in, self.dpi):
            control.editingFinished.connect(self._edit_dimensions)
        self.output_preview = QPushButton("Preview output…", group)
        self.output_preview.setToolTip("Open an exact-pixel preview in a separate window")
        self.output_preview.clicked.connect(self.outputPreviewRequested)
        self.background = QPushButton("Choose…", group)
        self.background.clicked.connect(self._choose_background)
        self.background_scope = QComboBox(group)
        self.background_scope.addItem("Entire canvas", "canvas")
        self.background_scope.addItem("Plot area only", "plot")
        self.background_scope.currentIndexChanged.connect(self._edit_background_scope)
        self.reset_graph = QPushButton("Reset graph to defaults…", group)
        self.reset_graph.clicked.connect(self.resetRequested)
        raised_buttons.set_role(self.reset_graph, "revert")
        background_row = self._paired_row(
            "Color", self.background, "Apply to", self.background_scope, group
        )
        output_actions = QWidget(group)
        output_actions_layout = QHBoxLayout(output_actions)
        output_actions_layout.setContentsMargins(0, 0, 0, 0)
        output_actions_layout.addWidget(self.output_preview, 1)
        output_actions_layout.addWidget(self.reset_graph, 1)
        form.addRow("Title:", self.title)
        form.addRow("Description:", self.description)
        form.addRow("Notes:", self.notes)
        form.addRow("Renderer:", self.renderer)
        form.addRow("Plot view:", self.transform)
        form.addRow("X label:", self.x_label)
        form.addRow("Y label:", self.y_label)
        form.addRow("Axes:", log_row)
        form.addRow("Ranges:", auto_row)
        form.addRow(
            "X range:", self._paired_row("Min", self.axis_x_min, "Max", self.axis_x_max, group)
        )
        form.addRow(
            "Y range:", self._paired_row("Min", self.axis_y_min, "Max", self.axis_y_max, group)
        )
        # Why the last axis edit was refused; the typed values stay for correction.
        self.axis_message = QLabel(group)
        self.axis_message.setWordWrap(True)
        self.axis_message.setStyleSheet("color: #b42318")
        self.axis_message.setVisible(False)
        form.addRow("", self.axis_message)
        form.addRow("Grid:", grid_row)
        form.addRow("Box axes:", self.box_axes)
        form.addRow("Tick labels:", self.minor_tick_labels)
        form.addRow(
            "Tick style:",
            self._paired_row("X", self.x_tick_style, "Y", self.y_tick_style, group),
        )
        form.addRow(
            "Axes:", self._paired_row("Width", self.axis_thickness, "Color", self.axis_color, group)
        )
        form.addRow("Font family:", self.font_family)
        form.addRow(
            "Font sizes:",
            self._paired_row("Title", self.title_font_size, "Axis", self.font_size, group),
        )
        form.addRow("", self._paired_row("Ticks", self.tick_font_size, "", None, group))
        form.addRow(
            "Output (in):",
            self._paired_row("Width", self.width_in, "Height", self.height_in, group),
        )
        form.addRow(
            "Output (px):",
            self._paired_row("Width", self.width_px, "Height", self.height_px, group),
        )
        form.addRow("Output DPI:", self.dpi)
        form.addRow("Background:", background_row)
        form.addRow("", output_actions)
        return group

    def _build_3d_group(self) -> QGroupBox:
        group = QGroupBox("3D view", self)
        self.opengl_group = group
        form = QFormLayout(group)
        self.spacing_3d = self._double(0.001, 1e6, 1.0)
        self.spacing_3d.setDecimals(4)
        self.normalization_3d = QComboBox(group)
        for label, value in (("None", "none"), ("Maximum", "maximum"), ("Area", "area")):
            self.normalization_3d.addItem(label, value)
        self.surface_samples = QSpinBox(group)
        self.surface_samples.setRange(16, 4096)
        self.surface_samples.setValue(512)
        self.series_axis_key = QLineEdit(group)
        self.series_axis_key.setPlaceholderText("blank uses graph order")
        self.projection_3d = QComboBox(group)
        self.projection_3d.addItem("Perspective", "perspective")
        self.projection_3d.addItem("Orthographic", "orthographic")
        self.show_grid_3d = QCheckBox("Show axes and grid", group)
        self.camera_distance = self._double(0.1, 1e7, 40.0)
        self.camera_elevation = self._double(-90, 90, 25.0)
        self.camera_azimuth = self._double(-360, 360, -45.0)
        for control in (
            self.spacing_3d,
            self.surface_samples,
            self.series_axis_key,
            self.camera_distance,
            self.camera_elevation,
            self.camera_azimuth,
        ):
            control.editingFinished.connect(self._edit_3d)
        self.normalization_3d.currentIndexChanged.connect(self._edit_3d)
        self.projection_3d.currentIndexChanged.connect(self._edit_3d)
        self.show_grid_3d.toggled.connect(self._edit_3d)
        form.addRow("Dataset spacing:", self.spacing_3d)
        form.addRow("Normalization:", self.normalization_3d)
        form.addRow("Surface Q samples:", self.surface_samples)
        form.addRow("Series metadata key:", self.series_axis_key)
        form.addRow("Projection:", self.projection_3d)
        form.addRow("Grid:", self.show_grid_3d)
        form.addRow("Camera distance:", self.camera_distance)
        form.addRow("Camera elevation:", self.camera_elevation)
        form.addRow("Camera azimuth:", self.camera_azimuth)
        return group

    def _build_series_group(self) -> QGroupBox:
        group = QGroupBox("Datasets in graph", self)
        layout = QVBoxLayout(group)
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Show:", group))
        self.series_filter = QComboBox(group)
        for label, filter_id in DATASET_FILTERS:
            self.series_filter.addItem(label, filter_id)
        self.series_filter.setToolTip("Filter the datasets listed here without changing the graph.")
        self.series_filter.currentIndexChanged.connect(self._refilter_series_list)
        filter_row.addWidget(self.series_filter, 1)
        layout.addLayout(filter_row)

        # The list is deliberately in a splitter: a long graph can make its
        # list taller by dragging the handle down, without losing the series
        # controls below it.
        self.series_splitter = QSplitter(Qt.Orientation.Vertical, group)
        self.series_list = QListWidget(self.series_splitter)
        self.series_list.setMinimumHeight(100)
        self.series_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.series_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.series_list.customContextMenuRequested.connect(self._show_series_context_menu)
        self.series_list.currentItemChanged.connect(self._series_selected)
        self.series_list.itemSelectionChanged.connect(self._update_mixed_note)
        self.series_list.itemChanged.connect(self._series_visibility)
        self.series_details = QWidget(self.series_splitter)
        details_layout = QVBoxLayout(self.series_details)
        details_layout.setContentsMargins(0, 0, 0, 0)
        self.series_splitter.addWidget(self.series_list)
        self.series_splitter.addWidget(self.series_details)
        self.series_splitter.setStretchFactor(0, 1)
        self.series_splitter.setStretchFactor(1, 1)
        layout.addWidget(self.series_splitter, 1)
        row = QHBoxLayout()
        for text, callback in (
            ("Up", lambda: self._move_series(-1)),
            ("Down", lambda: self._move_series(1)),
            ("Remove", self._remove_series),
        ):
            button = QPushButton(text, group)
            button.clicked.connect(callback)
            row.addWidget(button)
        details_layout.addLayout(row)
        legend_group = QGroupBox("Legend", group)
        legend_form = QFormLayout(legend_group)
        self.legend = QCheckBox("Show legend", legend_group)
        self.legend.toggled.connect(self._edit_legend)
        self.legend_position = QComboBox(legend_group)
        for label, value in (
            ("Top right", "top-right"),
            ("Top left", "top-left"),
            ("Bottom right", "bottom-right"),
            ("Bottom left", "bottom-left"),
        ):
            self.legend_position.addItem(label, value)
        self.legend_position.currentIndexChanged.connect(self._edit_legend)
        self.legend_frame = QCheckBox("Frame", legend_group)
        self.legend_frame.toggled.connect(self._edit_legend)
        self.legend_columns = QSpinBox(legend_group)
        self.legend_columns.setRange(1, 8)
        self.legend_columns.setMinimumWidth(90)
        self.legend_columns.valueChanged.connect(
            lambda _: self._schedule_live_edit(self._edit_legend)
        )
        self.legend_columns.editingFinished.connect(
            lambda: self._finish_live_edit(self._edit_legend)
        )
        self.legend_symbol_size = self._double(1, 50, 8)
        self.legend_symbol_size.setDecimals(1)
        self.legend_symbol_size.valueChanged.connect(
            lambda _: self._schedule_live_edit(self._edit_legend)
        )
        self.legend_symbol_size.editingFinished.connect(
            lambda: self._finish_live_edit(self._edit_legend)
        )
        self.legend_font_size = QSpinBox(legend_group)
        self.legend_font_size.setRange(6, 144)
        self.legend_font_size.setMinimumWidth(88)
        self.legend_font_size.setToolTip("Uses the Font family selected on the Graph tab")
        self.legend_font_size.valueChanged.connect(
            lambda _: self._schedule_live_edit(self._edit_typography)
        )
        self.legend_font_size.editingFinished.connect(
            lambda: self._finish_live_edit(self._edit_typography)
        )
        legend_form.addRow("Display:", self.legend)
        legend_form.addRow("Position:", self.legend_position)
        legend_form.addRow("Frame:", self.legend_frame)
        legend_form.addRow("Columns:", self.legend_columns)
        legend_form.addRow("Symbol size:", self.legend_symbol_size)
        legend_form.addRow("Font size:", self.legend_font_size)
        legend_form.addRow("Color:", QLabel("Same as axes", legend_group))
        # Keep Legend a direct child of the Datasets group. Besides reflecting
        # the inspector's conceptual hierarchy, it keeps the controls visible
        # even when the splitter gives most height to a long series list.
        layout.addWidget(legend_group)
        form = QFormLayout()
        self.series_label = QLineEdit(group)
        self.series_label.editingFinished.connect(self._edit_series_label)
        self.color = QPushButton("Choose…", group)
        self.color.clicked.connect(self._choose_color)
        self.line_style = QComboBox(group)
        for value in ("solid", "dash", "dot", "dash-dot", "none"):
            self.line_style.addItem(value.title(), value)
        self.line_style.currentIndexChanged.connect(self._edit_style)
        self.line_width = self._double(0, 20, 1.5)
        self.line_width.valueChanged.connect(lambda _: self._schedule_live_edit(self._edit_style))
        self.line_width.editingFinished.connect(lambda: self._finish_live_edit(self._edit_style))
        self.symbol = QComboBox(group)
        for label, value in (
            ("Circle", "o"),
            ("Square", "s"),
            ("Triangle ▼", "t"),
            ("Triangle ▲", "t1"),
            ("Triangle ▶", "t2"),
            ("Triangle ◀", "t3"),
            ("Diamond", "d"),
            ("Pentagon", "p"),
            ("Hexagon", "h"),
            ("Star", "star"),
            ("Plus +", "+"),
            ("Cross ×", "x"),
            ("None", "none"),
        ):
            self.symbol.addItem(label, value)
        self.symbol.currentIndexChanged.connect(self._edit_style)
        self.symbol_filled = QCheckBox("Filled", group)
        self.symbol_filled.setToolTip("Uncheck for open symbols (outline only).")
        self.symbol_filled.toggled.connect(self._edit_style)
        self.symbol_size = self._double(0, 50, 6)
        self.symbol_size.valueChanged.connect(lambda _: self._schedule_live_edit(self._edit_style))
        self.symbol_size.editingFinished.connect(lambda: self._finish_live_edit(self._edit_style))
        self.opacity = self._double(0, 1, 1)
        self.opacity.setSingleStep(0.1)
        # The arrows act at once, like the other spin boxes (review L8).
        self.opacity.valueChanged.connect(lambda _: self._schedule_live_edit(self._edit_style))
        self.opacity.editingFinished.connect(lambda: self._finish_live_edit(self._edit_style))
        self.show_y_error_bars = QCheckBox(group)
        self.show_y_error_bars.setToolTip("Show intensity uncertainty bars")
        self.show_x_error_bars = QCheckBox(group)
        self.show_x_error_bars.setToolTip("Show Q-resolution bars")
        self.error_caps = QCheckBox("Caps", group)
        self.error_caps.setToolTip("Draw end caps on enabled error bars")
        for control in (self.show_y_error_bars, self.show_x_error_bars, self.error_caps):
            control.toggled.connect(self._edit_style)
        self.error_cap_size = self._double(0, 10, 0.5)
        self.error_cap_size.setDecimals(2)
        self.error_cap_size.setSuffix(" %")
        self.error_cap_size.setToolTip("Cap length as a percentage of the relevant axis span")
        self.error_cap_size.valueChanged.connect(
            lambda _: self._schedule_live_edit(self._edit_style)
        )
        self.error_cap_size.editingFinished.connect(
            lambda: self._finish_live_edit(self._edit_style)
        )
        self.error_color = QPushButton("Choose…", group)
        self.error_color.clicked.connect(self._choose_error_color)
        self.error_width = self._double(0, 20, 1)
        self.error_width.valueChanged.connect(lambda _: self._schedule_live_edit(self._edit_style))
        self.error_width.editingFinished.connect(lambda: self._finish_live_edit(self._edit_style))
        # Full precision: Porod, Kratky and Zimm values are often below 1e-8.
        self.multiplier = ScientificSpinBox(group)
        self.multiplier.setValue(1.0)
        self.multiplier.setToolTip(
            "Scales the measured intensity (and its uncertainty) before the view is "
            "computed, as in Irena. Accepts values such as 2.5e-9."
        )
        # Keyboard tracking is off, so valueChanged means an arrow step or a
        # committed value: the arrows act at once (review 2026-12, L8).
        self.multiplier.valueChanged.connect(
            lambda _: self._schedule_live_edit(self._edit_series_transform)
        )
        self.multiplier.editingFinished.connect(
            lambda: self._finish_live_edit(self._edit_series_transform)
        )
        self.offset = ScientificSpinBox(group)
        self.offset.setValue(0.0)
        self.offset.setToolTip("Added to the displayed Y value, after the view is computed.")
        self.offset.valueChanged.connect(
            lambda _: self._schedule_live_edit(self._edit_series_transform)
        )
        self.offset.editingFinished.connect(
            lambda: self._finish_live_edit(self._edit_series_transform)
        )
        self.q_min = QLineEdit(group)
        self.q_max = QLineEdit(group)
        self.q_min.setPlaceholderText("automatic")
        self.q_max.setPlaceholderText("automatic")
        self.q_min.editingFinished.connect(self._edit_series_transform)
        self.q_max.editingFinished.connect(self._edit_series_transform)
        form.addRow("Legend label:", self.series_label)
        form.addRow("Color:", self.color)
        form.addRow(
            "Line:", self._paired_row("Style", self.line_style, "Width", self.line_width, group)
        )
        form.addRow(
            "Symbol:", self._paired_row("Type", self.symbol, "Size", self.symbol_size, group)
        )
        form.addRow("", self.symbol_filled)
        form.addRow("Opacity:", self.opacity)
        form.addRow(
            "Show errors:",
            self._paired_row("Y", self.show_y_error_bars, "X", self.show_x_error_bars, group),
        )
        form.addRow(
            "", self._paired_row("Caps", self.error_caps, "Size", self.error_cap_size, group)
        )
        form.addRow(
            "", self._paired_row("Width", self.error_width, "Color", self.error_color, group)
        )
        form.addRow("Multiplier:", self.multiplier)
        form.addRow("Offset:", self.offset)
        form.addRow("Q minimum:", self.q_min)
        form.addRow("Q maximum:", self.q_max)
        self.range_message = QLabel(group)
        self.range_message.setWordWrap(True)
        self.range_message.setStyleSheet("color: #b42318")
        self.range_message.setVisible(False)
        form.addRow("", self.range_message)
        # With several series selected, which of their values differ (TODO N06).
        self.mixed_note = QLabel(group)
        self.mixed_note.setWordWrap(True)
        self.mixed_note.setStyleSheet("color: #6b5900")
        self.mixed_note.setVisible(False)
        form.addRow("", self.mixed_note)
        # The saved result a curve came from: χ², time, program, key values (TODO N14).
        self.result_note = QLabel(group)
        self.result_note.setWordWrap(True)
        self.result_note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.result_note.setVisible(False)
        form.addRow("Result:", self.result_note)
        self._series_form = form
        # The view's parameters (I₀, Rg) for the current series, with unit and
        # origin (TODO N07).  Filled by _sync_view_parameters.
        self.parameters_box = QWidget(group)
        self.parameters_form = QFormLayout(self.parameters_box)
        self.parameters_form.setContentsMargins(0, 0, 0, 0)
        self.parameters_box.setVisible(False)
        form.addRow(self.parameters_box)
        #: (graph id, series id) -> controller ViewParameter list; set by the window.
        self.parameter_details = None
        self._parameter_inputs: dict[str, ScientificSpinBox] = {}
        details_layout.addLayout(form)
        self.series_controls = [
            self.series_label,
            self.color,
            self.line_style,
            self.line_width,
            self.symbol,
            self.symbol_size,
            self.symbol_filled,
            self.opacity,
            self.show_y_error_bars,
            self.show_x_error_bars,
            self.error_caps,
            self.error_cap_size,
            self.multiplier,
            self.offset,
            self.error_color,
            self.error_width,
            self.q_min,
            self.q_max,
        ]
        return group

    @staticmethod
    def _paired_row(
        first_label: str,
        first: QWidget,
        second_label: str,
        second: QWidget | None,
        parent: QWidget,
    ) -> QWidget:
        """A compact row for two small, related inspector controls."""
        row = QWidget(parent)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        if first_label:
            layout.addWidget(QLabel(f"{first_label}:", row))
        layout.addWidget(first, 1)
        if second is not None:
            if second_label:
                layout.addWidget(QLabel(f"{second_label}:", row))
            layout.addWidget(second, 1)
        return row

    def _build_annotation_group(self) -> QGroupBox:
        group = QGroupBox("Annotations", self)
        layout = QVBoxLayout(group)
        self.annotations = QListWidget(group)
        self.annotations.itemDoubleClicked.connect(lambda _: self._edit_annotation())
        layout.addWidget(self.annotations)
        row = QHBoxLayout()
        for text, callback in (
            ("Add", self._add_annotation),
            ("Power-law slope…", self._add_power_law),
            ("Edit", self._edit_annotation),
            ("Delete", self._delete_annotation),
        ):
            button = QPushButton(text, group)
            button.clicked.connect(callback)
            row.addWidget(button)
        layout.addLayout(row)
        return group

    @staticmethod
    def _double(minimum: float, maximum: float, value: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(minimum, maximum)
        spin.setDecimals(3)
        spin.setValue(value)
        return spin

    def _schedule_live_edit(self, callback) -> None:
        """Coalesce spin-box arrow changes to a maximum of five redraws/s."""
        if self._syncing:
            return
        self._pending_live_edit = callback
        self._live_update_timer.start()

    def _flush_live_edit(self) -> None:
        callback, self._pending_live_edit = self._pending_live_edit, None
        if callback is not None:
            callback()

    def _finish_live_edit(self, callback) -> None:
        if self._syncing:
            return
        self._live_update_timer.stop()
        self._pending_live_edit = None
        callback()

    def set_graph(
        self,
        graph: GraphDocument | None,
        datasets: Mapping[str, Dataset],
        warnings: list[str] | None = None,
        *,
        snapshots: Mapping[str, PlotSeries] | None = None,
        read_only: bool = False,
    ) -> None:
        self._syncing = True
        self._graph = graph
        self._datasets = datasets
        self._snapshots = snapshots or {}
        self.setEnabled(graph is not None and not read_only)
        self.warning.setText(
            "\n".join(warnings or ([] if not read_only else ["Read-only archival graph"]))
        )
        if graph is None:
            self.series_list.clear()
            self.annotations.clear()
            self._syncing = False
            return
        self.title.setText(graph.title)
        self.description.setText(graph.description)
        self.notes.setText(graph.notes)
        self.renderer.setCurrentIndex(max(0, self.renderer.findData(graph.renderer_id)))
        # The graph's own view intent, so an empty graph shows the view that
        # added data will use.
        self.transform.setCurrentIndex(max(0, self.transform.findData(graph.view_transform_id)))
        self._show_axis_problem(None)
        self.x_label.setText(graph.x_axis.label)
        self.y_label.setText(graph.y_axis.label)
        self.x_log.setChecked(graph.x_axis.log)
        self.y_log.setChecked(graph.y_axis.log)
        self.x_auto.setChecked(graph.x_axis.auto_range)
        self.y_auto.setChecked(graph.y_axis.auto_range)
        self.axis_x_min.setText(
            "" if graph.x_axis.minimum is None else format_scientific(graph.x_axis.minimum)
        )
        self.axis_x_max.setText(
            "" if graph.x_axis.maximum is None else format_scientific(graph.x_axis.maximum)
        )
        self.axis_y_min.setText(
            "" if graph.y_axis.minimum is None else format_scientific(graph.y_axis.minimum)
        )
        self.axis_y_max.setText(
            "" if graph.y_axis.maximum is None else format_scientific(graph.y_axis.maximum)
        )
        self.x_grid.setChecked(graph.x_axis.grid_major)
        self.y_grid.setChecked(graph.y_axis.grid_major)
        self.minor_grid.setChecked(graph.x_axis.grid_minor or graph.y_axis.grid_minor)
        self.box_axes.setChecked(graph.box_axes)
        self.minor_tick_labels.setChecked(graph.x_axis.minor_tick_labels)
        for combo, axis in ((self.x_tick_style, graph.x_axis), (self.y_tick_style, graph.y_axis)):
            combo.setCurrentIndex(max(0, combo.findData(axis.tick_labels)))
        self.axis_thickness.setValue(graph.x_axis.thickness)
        self.axis_color.setStyleSheet(color_swatch_qss(graph.x_axis.color))
        self.legend.setChecked(graph.legend.visible)
        self.legend_position.setCurrentIndex(
            max(0, self.legend_position.findData(graph.legend.position))
        )
        self.legend_frame.setChecked(graph.legend.framed)
        self.legend_columns.setValue(graph.legend.columns)
        self.legend_symbol_size.setValue(graph.legend.symbol_size)
        self.font_family.setCurrentFont(QFont(graph.typography.family))
        self.title_font_size.setValue(graph.typography.title_size)
        self.font_size.setValue(graph.typography.axis_label_size)
        self.tick_font_size.setValue(graph.typography.tick_size)
        self.legend_font_size.setValue(graph.typography.legend_size)
        self.width_px.setValue(graph.width_px)
        self.height_px.setValue(graph.height_px)
        self.width_in.setValue(graph.width_in)
        self.height_in.setValue(graph.height_in)
        self.dpi.setValue(graph.dpi)
        self.background.setStyleSheet(color_swatch_qss(graph.background))
        self.background_scope.setCurrentIndex(
            max(0, self.background_scope.findData(graph.background_scope))
        )
        self.background_scope.setEnabled(not graph.renderer_id.startswith("opengl"))
        self.background_scope.setToolTip(
            "Plot-area backgrounds are available for 2-D graphs; 3-D graphs use one canvas."
        )
        config = graph.renderer_config
        self.opengl_group.setVisible(graph.renderer_id.startswith("opengl"))
        self.tabs.setTabVisible(self._three_d_tab_index, graph.renderer_id.startswith("opengl"))
        self.spacing_3d.setValue(float(config.get("spacing", 1.0)))
        self.normalization_3d.setCurrentIndex(
            max(0, self.normalization_3d.findData(config.get("normalization", "none")))
        )
        self.surface_samples.setValue(int(config.get("surface_samples", 512)))
        self.series_axis_key.setText(str(config.get("series_axis_key", "")))
        self.projection_3d.setCurrentIndex(
            max(0, self.projection_3d.findData(config.get("projection", "perspective")))
        )
        self.show_grid_3d.setChecked(bool(config.get("show_grid", True)))
        camera = config.get("camera", {})
        self.camera_distance.setValue(float(camera.get("distance", 40.0)))
        self.camera_elevation.setValue(float(camera.get("elevation", 25.0)))
        self.camera_azimuth.setValue(float(camera.get("azimuth", -45.0)))
        self._populate_series_list(self.current_series_id())
        current = self.annotations.currentItem()
        selected_annotation = current.data(Qt.ItemDataRole.UserRole) if current else None
        self.annotations.clear()
        for annotation in graph.annotations:
            label = annotation.text or self._annotation_label(annotation)
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, annotation.id)
            self.annotations.addItem(item)
            # Keep the selection across the rebuild after Edit (C13).
            if annotation.id == selected_annotation:
                self.annotations.setCurrentItem(item)
        self._sync_series_controls()
        self._syncing = False

    def _populate_series_list(self, selected_id: str | None) -> None:
        """Rebuild the visible subset while retaining the selected series.

        The scroll position is kept so that checking or unchecking datasets
        near the bottom of a long list does not jump the view elsewhere.
        """
        scrollbar = self.series_list.verticalScrollBar()
        scroll_position = scrollbar.value()
        try:
            self._fill_series_list(selected_id)
        finally:
            # The scrollbar range is stale right after the rebuild (and
            # setCurrentItem may have scrolled), so lay out first, then restore.
            self.series_list.doItemsLayout()
            scrollbar.setValue(scroll_position)

    def _fill_series_list(self, selected_id: str | None) -> None:
        # Keep a multi-selection across rebuilds: every edit rebuilds the
        # list, and the next edit must still reach all of them (TODO N06).
        kept = {item.data(Qt.ItemDataRole.UserRole) for item in self.series_list.selectedItems()}
        if selected_id not in kept:
            kept = set()
        self.series_list.clear()
        if self._graph is None:
            return
        filter_id = self.series_filter.currentData()
        for series in self._graph.series:
            dataset = self._datasets[series.dataset_id]
            if not matches_dataset_filter(dataset, filter_id):
                continue
            label = series.legend_label or dataset.label
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, series.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if series.visible else Qt.CheckState.Unchecked)
            self.series_list.addItem(item)
            if series.id == selected_id:
                self.series_list.setCurrentItem(item)
        for index in range(self.series_list.count()):
            item = self.series_list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) in kept:
                item.setSelected(True)
        if self.series_list.currentItem() is None and self.series_list.count():
            self.series_list.setCurrentRow(0)

    def _refilter_series_list(self) -> None:
        if self._graph is None:
            return
        selected_id = self.current_series_id()
        self._syncing = True
        try:
            self._populate_series_list(selected_id)
        finally:
            self._syncing = False
        self._sync_series_controls()

    def current_series_id(self) -> str | None:
        item = self.series_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _series(self) -> SeriesView | None:
        series_id = self.current_series_id()
        if self._graph is None or series_id is None:
            return None
        return next((item for item in self._graph.series if item.id == series_id), None)

    def _replace_series(self, replacement: SeriesView, *, recompute: bool, text: str) -> None:
        self._replace_many([replacement], recompute=recompute, text=text)

    def _replace_many(self, replacements, *, recompute: bool, text: str) -> None:
        """Replace several series in one graph change, so one Undo step."""
        if self._graph is None:
            return
        by_id = {item.id: item for item in replacements}
        if not by_id:
            return
        graph = self._graph.replace_series(by_id.get(item.id, item) for item in self._graph.series)
        try:
            unchanged = bool(graph == self._graph)
        except (TypeError, ValueError):  # free-form mappings may hold arrays
            unchanged = False
        if unchanged:
            return
        self._graph = graph
        self.graphChanged.emit(graph, recompute, text)

    def _selected_series(self) -> list[SeriesView]:
        """The selected series in graph order; the shown one when none is selected."""
        if self._graph is None:
            return []
        chosen = {item.data(Qt.ItemDataRole.UserRole) for item in self.series_list.selectedItems()}
        current = self.current_series_id()
        if current is not None and current not in chosen:
            chosen = {current}
        return [item for item in self._graph.series if item.id in chosen]

    def _apply_to_selected(self, edit, *, recompute: bool, text: str) -> None:
        """Apply ``edit(series) -> series`` to every selected series (TODO N06)."""
        selected = self._selected_series()
        if len(selected) > 1:
            text = f"{text} ({len(selected)} series)"
        self._replace_many([edit(series) for series in selected], recompute=recompute, text=text)

    #: Value checks for the mixed-values note, with the names users see.
    _MIXED_FIELDS = (
        ("color", "colour", lambda s: s.style.color),
        ("line_style", "line style", lambda s: s.style.line_style),
        ("line_width", "line width", lambda s: s.style.line_width),
        ("symbol", "symbol", lambda s: s.style.symbol),
        ("symbol_filled", "filled symbols", lambda s: s.style.symbol_filled),
        ("symbol_size", "symbol size", lambda s: s.style.symbol_size),
        ("opacity", "opacity", lambda s: s.style.opacity),
        (
            "error_bars",
            "error bars",
            lambda s: (s.style.show_x_error_bars, s.style.show_y_error_bars),
        ),
        ("multiplier", "multiplier", lambda s: s.multiplier),
        ("offset", "offset", lambda s: s.offset),
        ("q_range", "Q range", lambda s: tuple(s.q_range)),
    )

    def _update_mixed_note(self) -> None:
        selected = self._selected_series()
        if len(selected) < 2:
            self.mixed_note.setVisible(False)
            return
        differing = [
            name
            for _key, name, value in self._MIXED_FIELDS
            if len({repr(value(series)) for series in selected}) > 1
        ]
        text = f"{len(selected)} series selected: an edit sets that value on all of them."
        if differing:
            text += " Differing now (shown: the current series): " + ", ".join(differing) + "."
        self.mixed_note.setText(text)
        self.mixed_note.setVisible(True)

    def _edit_graph_text(self) -> None:
        if self._syncing or self._graph is None:
            return
        graph = replace(
            self._graph,
            title=self.title.text(),
            description=self.description.text(),
            notes=self.notes.text(),
            x_axis=replace(self._graph.x_axis, label=self.x_label.text()),
            y_axis=replace(self._graph.y_axis, label=self.y_label.text()),
        )
        self._graph = graph
        self.graphChanged.emit(graph, False, "Edit graph labels")

    def _edit_renderer(self) -> None:
        if self._syncing or self._graph is None:
            return
        renderer_id = self.renderer.currentData()
        config = dict(self._graph.renderer_config)
        # 2-D 1.1: output laid out at the physical size (fonts in points).
        config["renderer_version"] = "1.0" if renderer_id.startswith("opengl") else "1.1"
        if renderer_id.startswith("opengl"):
            config.setdefault("spacing", 1.0)
            config.setdefault("normalization", "none")
            config.setdefault("surface_samples", 512)
            config.setdefault("camera", {"distance": 40, "elevation": 25, "azimuth": -45})
            config.setdefault("projection", "perspective")
            config.setdefault("show_grid", True)
            config["mode"] = "surface" if renderer_id == "opengl_surface" else "waterfall"
        graph = replace(self._graph, renderer_id=renderer_id, renderer_config=config)
        self._graph = graph
        self.opengl_group.setVisible(renderer_id.startswith("opengl"))
        self.graphChanged.emit(graph, False, "Change renderer")

    def _edit_3d(self) -> None:
        if self._syncing or self._graph is None:
            return
        key = self.series_axis_key.text().strip()
        positions: dict[str, float] = {}
        if key:
            for index, view in enumerate(self._graph.series):
                value = self._datasets[view.dataset_id].metadata.get(key, index)
                try:
                    positions[view.id] = float(value)
                except (TypeError, ValueError):
                    positions[view.id] = float(index)
        config = {
            **self._graph.renderer_config,
            "spacing": self.spacing_3d.value(),
            "normalization": self.normalization_3d.currentData(),
            "surface_samples": self.surface_samples.value(),
            "series_axis_key": key,
            "series_positions": positions,
            "projection": self.projection_3d.currentData(),
            "show_grid": self.show_grid_3d.isChecked(),
            "camera": {
                "distance": self.camera_distance.value(),
                "elevation": self.camera_elevation.value(),
                "azimuth": self.camera_azimuth.value(),
            },
        }
        graph = replace(self._graph, renderer_config=config)
        self._graph = graph
        self.graphChanged.emit(graph, False, "Change 3D view")

    def _request_transform(self) -> None:
        if not self._syncing:
            self.transformRequested.emit(self.transform.currentData())

    def _edit_axes(self) -> None:
        if self._syncing or self._graph is None:
            return
        try:
            x_axis = replace(
                self._graph.x_axis,
                log=self.x_log.isChecked(),
                minimum=self._optional_float(self.axis_x_min),
                maximum=self._optional_float(self.axis_x_max),
                auto_range=self.x_auto.isChecked(),
                grid_major=self.x_grid.isChecked(),
                grid_minor=self.minor_grid.isChecked(),
                minor_tick_labels=self.minor_tick_labels.isChecked(),
                tick_labels=str(self.x_tick_style.currentData()),
                thickness=self.axis_thickness.value(),
            )
            y_axis = replace(
                self._graph.y_axis,
                log=self.y_log.isChecked(),
                minimum=self._optional_float(self.axis_y_min),
                maximum=self._optional_float(self.axis_y_max),
                auto_range=self.y_auto.isChecked(),
                grid_major=self.y_grid.isChecked(),
                grid_minor=self.minor_grid.isChecked(),
                minor_tick_labels=self.minor_tick_labels.isChecked(),
                tick_labels=str(self.y_tick_style.currentData()),
                thickness=self.axis_thickness.value(),
            )
            graph = replace(
                self._graph,
                x_axis=x_axis,
                y_axis=y_axis,
                box_axes=self.box_axes.isChecked(),
            )
        except ValueError as exc:
            self._show_axis_problem(f"Axis change not applied: {exc}")
            return
        problem = x_axis.range_problem("X axis") or y_axis.range_problem("Y axis")
        if problem is not None:
            self._show_axis_problem(f"Axis change not applied: {problem}")
            return
        self._show_axis_problem(None)
        recompute = (
            graph.x_axis.log != self._graph.x_axis.log or graph.y_axis.log != self._graph.y_axis.log
        )
        self._graph = graph
        self.graphChanged.emit(graph, recompute, "Change axes")

    def _show_axis_problem(self, message: str | None) -> None:
        self.axis_message.setText(message or "")
        self.axis_message.setVisible(bool(message))

    def _autoscale_axes(self) -> None:
        """Fit both axes, including after an interactive zoom on auto axes."""
        if self._syncing or self._graph is None:
            return
        changed = not (self.x_auto.isChecked() and self.y_auto.isChecked())
        with QSignalBlocker(self.x_auto), QSignalBlocker(self.y_auto):
            self.x_auto.setChecked(True)
            self.y_auto.setChecked(True)
        if not changed:
            self.autoscaleRequested.emit()
            return
        self._edit_axes()

    def _edit_legend(self) -> None:
        if self._syncing or self._graph is None:
            return
        position = self.legend_position.currentData()
        graph = replace(
            self._graph,
            legend=replace(
                self._graph.legend,
                visible=self.legend.isChecked(),
                position=position,
                # Choosing a corner puts back a dragged legend (TODO N08).
                offset=None
                if position != self._graph.legend.position
                else self._graph.legend.offset,
                framed=self.legend_frame.isChecked(),
                columns=self.legend_columns.value(),
                symbol_size=self.legend_symbol_size.value(),
            ),
        )
        self._graph = graph
        self.graphChanged.emit(graph, False, "Change legend")

    def _edit_typography(self) -> None:
        if self._syncing or self._graph is None:
            return
        graph = replace(
            self._graph,
            typography=replace(
                self._graph.typography,
                # Only the font combo itself changes the family: a stored
                # font that is not installed here (Segoe UI on a Mac) shows
                # as the combo's fallback, which must not be written back
                # by an unrelated size edit (review 2026-12, M9).
                family=(
                    self.font_family.currentFont().family()
                    if self.sender() is self.font_family
                    else self._graph.typography.family
                ),
                title_size=self.title_font_size.value(),
                axis_label_size=self.font_size.value(),
                tick_size=self.tick_font_size.value(),
                legend_size=self.legend_font_size.value(),
            ),
        )
        self._graph = graph
        self.graphChanged.emit(graph, False, "Change typography")

    def _edit_dimensions(self) -> None:
        if self._syncing or self._graph is None:
            return
        if self.sender() in (self.width_in, self.height_in, self.dpi):
            dpi = self.dpi.value()
            current = self._graph
            width_in, width_px = self._inches_to_pixels(
                self.width_in, current.width_in, current.width_px, dpi, current.dpi
            )
            height_in, height_px = self._inches_to_pixels(
                self.height_in, current.height_in, current.height_px, dpi, current.dpi
            )
        else:
            width_px = self.width_px.value()
            height_px = self.height_px.value()
            dpi = self.dpi.value()
            width_in = width_px / dpi
            height_in = height_px / dpi
        graph = replace(
            self._graph,
            width_px=width_px,
            height_px=height_px,
            width_in=width_in,
            height_in=height_in,
            dpi=dpi,
        )
        self._graph = graph
        self.graphChanged.emit(graph, False, "Change output size")

    @staticmethod
    def _inches_to_pixels(
        box, stored_in: float, stored_px: int, dpi: int, stored_dpi: int
    ) -> tuple[float, int]:
        """Inches and pixels for one side after an inch or DPI edit.

        The inch box shows a rounded value (1.667 for 2001 px at 1200 dpi);
        leaving it unchanged must not turn 2001 px into 2000 (review
        2026-12, L5).  Pixels are recomputed only when the inches or the
        DPI really changed.
        """
        shown = round(stored_in, box.decimals())
        if box.value() == shown and dpi == stored_dpi:
            return stored_in, stored_px
        inches = stored_in if box.value() == shown else box.value()
        return inches, round(inches * dpi)

    def _choose_background(self) -> None:
        if self._graph is None:
            return
        selected = QColorDialog.getColor(
            QColor(*self._graph.background),
            self,
            "Graph background",
            QColorDialog.ColorDialogOption.ShowAlphaChannel,
        )
        if not selected.isValid():
            return
        color = (selected.red(), selected.green(), selected.blue(), selected.alpha())
        graph = replace(self._graph, background=color)
        self._graph = graph
        self.graphChanged.emit(graph, False, "Change graph background")

    def _edit_background_scope(self) -> None:
        if self._syncing or self._graph is None:
            return
        graph = replace(self._graph, background_scope=self.background_scope.currentData())
        self._graph = graph
        self.graphChanged.emit(graph, False, "Change graph background scope")

    def _choose_axis_color(self) -> None:
        if self._graph is None:
            return
        selected = QColorDialog.getColor(
            QColor(*self._graph.x_axis.color),
            self,
            "Axis color",
            QColorDialog.ColorDialogOption.ShowAlphaChannel,
        )
        if not selected.isValid():
            return
        color = (selected.red(), selected.green(), selected.blue(), selected.alpha())
        graph = replace(
            self._graph,
            x_axis=replace(self._graph.x_axis, color=color),
            y_axis=replace(self._graph.y_axis, color=color),
        )
        self._graph = graph
        self.graphChanged.emit(graph, False, "Change axis color")

    def _series_selected(self) -> None:
        if not self._syncing:
            self._sync_series_controls()
        self._update_mixed_note()

    def _sync_series_controls(self) -> None:
        series = self._series()
        for control in getattr(self, "series_controls", []):
            control.setEnabled(series is not None)
        if series is None:
            return
        self._syncing = True
        style = series.style
        self.series_label.setText(series.legend_label or "")
        self.color.setStyleSheet(color_swatch_qss(style.color))
        self.line_style.setCurrentIndex(max(0, self.line_style.findData(style.line_style)))
        self.line_width.setValue(style.line_width)
        self.symbol.setCurrentIndex(max(0, self.symbol.findData(style.symbol or "none")))
        self.symbol_size.setValue(style.symbol_size)
        self.symbol_filled.setChecked(style.symbol_filled)
        self.opacity.setValue(style.opacity)
        self.show_y_error_bars.setChecked(style.show_error_bars and style.show_y_error_bars)
        self.show_x_error_bars.setChecked(style.show_error_bars and style.show_x_error_bars)
        self.error_caps.setChecked(style.error_caps)
        self.error_cap_size.setValue(style.error_cap_size)
        self.error_color.setStyleSheet(color_swatch_qss(style.error_color))
        self.error_width.setValue(style.error_width)
        self.multiplier.setValue(series.multiplier)
        self.offset.setValue(series.offset)
        self.q_min.setText(
            "" if series.q_range[0] is None else format_scientific(series.q_range[0])
        )
        self.q_max.setText(
            "" if series.q_range[1] is None else format_scientific(series.q_range[1])
        )
        self._sync_view_parameters(series)
        dataset = self._datasets.get(series.dataset_id)
        summary = result_summary(dataset.metadata) if dataset is not None else None
        self.result_note.setText(summary or "")
        self.result_note.setVisible(bool(summary))
        if caption := self._series_form.labelForField(self.result_note):
            caption.setVisible(bool(summary))
        self._syncing = False

    def _sync_view_parameters(self, series: SeriesView) -> None:
        while self.parameters_form.rowCount():
            self.parameters_form.removeRow(0)
        self._parameter_inputs = {}
        details = (
            self.parameter_details(self._graph.id, series.id)
            if self.parameter_details is not None and self._graph is not None
            else []
        )
        self.parameters_box.setVisible(bool(details))
        if details:
            self.parameters_form.addRow(QLabel("<b>View parameters</b> (this series)"))
        for detail in details:
            box = ScientificSpinBox(self.parameters_box, minimum=1e-300)
            if detail.value is not None:
                box.setValue(detail.value)
            box.setToolTip(f"{detail.label}: used by this view for this series only.")
            box.editingFinished.connect(
                lambda parameter=detail.id: self._edit_view_parameter(parameter)
            )
            unit = format_unit(detail.unit)
            note = QLabel(f"{unit}  · {detail.origin}" if unit else f"· {detail.origin}")
            note.setToolTip(f"Origin of the value: {detail.origin}")
            row = QWidget(self.parameters_box)
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.addWidget(box, 1)
            layout.addWidget(note)
            self.parameters_form.addRow(f"{detail.label}:", row)
            self._parameter_inputs[detail.id] = box

    def _edit_view_parameter(self, parameter: str) -> None:
        if self._syncing or (series := self._series()) is None:
            return
        box = self._parameter_inputs.get(parameter)
        if box is None:
            return
        value = float(box.value())
        if series.transform_parameters.get(parameter) == value:
            return
        parameters = {**series.transform_parameters, parameter: value}
        self._replace_series(
            replace(series, transform_parameters=parameters),
            recompute=True,
            text=f"Change {parameter}",
        )

    def _series_visibility(self, item: QListWidgetItem) -> None:
        if self._syncing or self._graph is None:
            return
        series_id = item.data(Qt.ItemDataRole.UserRole)
        series = next(value for value in self._graph.series if value.id == series_id)
        self._replace_series(
            replace(series, visible=item.checkState() == Qt.CheckState.Checked),
            recompute=False,
            text="Toggle dataset visibility",
        )

    def _show_series_context_menu(self, position) -> None:
        """Offer one visibility action for the current multi-selection."""
        item = self.series_list.itemAt(position)
        if item is not None and not item.isSelected():
            self.series_list.clearSelection()
            item.setSelected(True)
            self.series_list.setCurrentItem(item)
        selected = self.series_list.selectedItems()
        if not selected:
            return
        menu = QMenu(self.series_list)
        show_action = menu.addAction("Check selected")
        hide_action = menu.addAction("Uncheck selected")
        action = menu.exec(self.series_list.viewport().mapToGlobal(position))
        if action is show_action:
            self._set_selected_series_visibility(True)
        elif action is hide_action:
            self._set_selected_series_visibility(False)

    def _set_selected_series_visibility(self, visible: bool) -> None:
        if self._syncing or self._graph is None:
            return
        selected_ids = {
            item.data(Qt.ItemDataRole.UserRole) for item in self.series_list.selectedItems()
        }
        if not selected_ids:
            return
        state = Qt.CheckState.Checked if visible else Qt.CheckState.Unchecked
        self._syncing = True
        try:
            for item in self.series_list.selectedItems():
                item.setCheckState(state)
        finally:
            self._syncing = False
        graph = self._graph.replace_series(
            replace(series, visible=visible) if series.id in selected_ids else series
            for series in self._graph.series
        )
        self._graph = graph
        self.graphChanged.emit(
            graph,
            False,
            "Show selected datasets" if visible else "Hide selected datasets",
        )

    def _edit_series_label(self) -> None:
        if self._syncing or (series := self._series()) is None:
            return
        self._replace_series(
            replace(series, legend_label=self.series_label.text()),
            recompute=False,
            text="Rename dataset",
        )

    def _choose_color(self) -> None:
        series = self._series()
        if series is None:
            return
        initial = QColor(*series.style.color)
        selected = QColorDialog.getColor(
            initial, self, "Dataset color", QColorDialog.ColorDialogOption.ShowAlphaChannel
        )
        if not selected.isValid():
            return
        color = (selected.red(), selected.green(), selected.blue(), selected.alpha())
        self._apply_to_selected(
            lambda item: replace(item, style=replace(item.style, color=color)),
            recompute=False,
            text="Change dataset color",
        )

    def _edit_style(self) -> None:
        if self._syncing or (series := self._series()) is None:
            return
        style = replace(
            series.style,
            line_style=self.line_style.currentData(),
            line_width=self.line_width.value(),
            symbol=None if self.symbol.currentData() == "none" else self.symbol.currentData(),
            symbol_size=self.symbol_size.value(),
            symbol_filled=self.symbol_filled.isChecked(),
            opacity=self.opacity.value(),
            show_error_bars=(
                self.show_y_error_bars.isChecked() or self.show_x_error_bars.isChecked()
            ),
            show_x_error_bars=self.show_x_error_bars.isChecked(),
            show_y_error_bars=self.show_y_error_bars.isChecked(),
            error_caps=self.error_caps.isChecked(),
            error_cap_size=self.error_cap_size.value(),
            error_width=self.error_width.value(),
        )
        # Only what was edited goes to the other selected series (TODO N06).
        changed = {
            item.name: getattr(style, item.name)
            for item in fields(style)
            if item.name not in ("extras", "show_error_bars")
            and getattr(style, item.name) != getattr(series.style, item.name)
        }
        if not changed:
            return

        def edit(item: SeriesView) -> SeriesView:
            new = replace(item.style, **changed)
            new = replace(new, show_error_bars=new.show_x_error_bars or new.show_y_error_bars)
            return replace(item, style=new)

        self._apply_to_selected(edit, recompute=False, text="Change dataset style")

    def _choose_error_color(self) -> None:
        series = self._series()
        if series is None:
            return
        selected = QColorDialog.getColor(
            QColor(*series.style.error_color),
            self,
            "Error-bar color",
            QColorDialog.ColorDialogOption.ShowAlphaChannel,
        )
        if not selected.isValid():
            return
        color = (selected.red(), selected.green(), selected.blue(), selected.alpha())
        self._apply_to_selected(
            lambda item: replace(item, style=replace(item.style, error_color=color)),
            recompute=False,
            text="Change error-bar color",
        )

    @staticmethod
    def _optional_float(field: QLineEdit) -> float | None:
        """Empty text is None; otherwise a finite number (decimal comma too)."""
        text = field.text().strip()
        if not text:
            return None
        value = parse_number(text)
        if value is None:
            raise ValueError(f"{text!r} is not a finite number")
        return value

    def _edit_series_transform(self) -> None:
        if self._syncing or (series := self._series()) is None:
            return
        try:
            q_range = (self._optional_float(self.q_min), self._optional_float(self.q_max))
            if None not in q_range and q_range[0] > q_range[1]:
                raise ValueError("Q minimum must not exceed Q maximum")
            # Only the edited values go to the other selected series, side by
            # side for the Q range (TODO N06).
            changed: dict[str, object] = {}
            if self.multiplier.value() != series.multiplier:
                changed["multiplier"] = self.multiplier.value()
            if self.offset.value() != series.offset:
                changed["offset"] = self.offset.value()
            sides = [
                (index, value)
                for index, value in enumerate(q_range)
                if value != series.q_range[index]
            ]

            def edit(item: SeriesView) -> SeriesView:
                limits = list(item.q_range)
                for index, value in sides:
                    limits[index] = value
                if None not in limits and limits[0] > limits[1]:
                    raise ValueError(
                        f"Q minimum would exceed Q maximum for {item.legend_label or item.id}"
                    )
                return replace(item, q_range=tuple(limits), **changed)

            replacements = [edit(item) for item in self._selected_series()]
        except ValueError as error:
            # Say why instead of silently putting the old value back, and
            # never store NaN, which emptied the curve (review 2026-12, L10).
            self._sync_series_controls()
            self._show_range_problem(f"Q range not changed: {error}")
            return
        self._show_range_problem(None)
        text = "Change displayed data"
        if len(replacements) > 1:
            text += f" ({len(replacements)} series)"
        self._replace_many(replacements, recompute=True, text=text)

    def _show_range_problem(self, message: str | None) -> None:
        self.range_message.setText(message or "")
        self.range_message.setVisible(bool(message))

    def _move_series(self, offset: int) -> None:
        if self._graph is None or (series_id := self.current_series_id()) is None:
            return
        items = list(self._graph.series)
        old = next(index for index, item in enumerate(items) if item.id == series_id)
        new = max(0, min(len(items) - 1, old + offset))
        if old == new:
            return
        items.insert(new, items.pop(old))
        graph = self._graph.replace_series(items)
        self._graph = graph
        self.graphChanged.emit(graph, False, "Reorder datasets")

    def _remove_series(self) -> None:
        """Remove every selected series in one undo step (review 2026-12, L9)."""
        if self._graph is None:
            return
        selected = {
            item.data(Qt.ItemDataRole.UserRole) for item in self.series_list.selectedItems()
        } or ({self.current_series_id()} - {None})
        if not selected:
            return
        remaining = [item for item in self._graph.series if item.id not in selected]
        graph = self._graph.replace_series(remaining)
        self._graph = graph
        text = (
            "Remove dataset from graph"
            if len(selected) == 1
            else (f"Remove {len(selected)} datasets from graph")
        )
        self.seriesListChanged.emit(graph, False, text)

    def _add_annotation(self) -> None:
        if self._graph is None:
            return
        position, end = self._annotation_defaults()
        dialog = AnnotationDialog(default_position=position, default_end=end, parent=self)
        dialog.previewRequested.connect(
            lambda replacement: self._preview_annotation(dialog, replacement)
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        self._upsert_annotation(dialog.value(), "Add annotation")

    def _add_power_law(self) -> None:
        """Add a conventional one-decade I = B q^-P reference guide."""
        if self._graph is None:
            return
        if not (self._graph.x_axis.log and self._graph.y_axis.log):
            QMessageBox.information(
                self,
                "Power-law slope",
                "Power-law slope guides require logarithmic X and Y axes.",
            )
            return
        position, _ = self._annotation_defaults()
        dialog = AnnotationDialog(default_position=position, parent=self)
        dialog.kind.setCurrentIndex(dialog.kind.findData("power_law"))
        dialog.previewRequested.connect(
            lambda replacement: self._preview_annotation(dialog, replacement)
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        self._upsert_annotation(dialog.value(), "Add power-law slope")

    def _preview_annotation(self, dialog: AnnotationDialog, replacement) -> None:
        # The explicit button is a commit, rather than an ephemeral overlay:
        # it lets the user continue adjusting a visible annotation and keeps
        # a newly added annotation's ID stable for subsequent updates.
        dialog.annotation = replacement
        self._upsert_annotation(replacement, "Update annotation")

    def _upsert_annotation(self, replacement, text: str) -> None:
        if self._graph is None:
            return
        if any(value.id == replacement.id for value in self._graph.annotations):
            annotations = tuple(
                replacement if value.id == replacement.id else value
                for value in self._graph.annotations
            )
        else:
            annotations = (*self._graph.annotations, replacement)
        graph = replace(self._graph, annotations=annotations)
        self._graph = graph
        self.graphChanged.emit(graph, False, text)

    def _annotation_defaults(self) -> tuple[tuple[float, float], tuple[float, float]]:
        """Place a new annotation in the visible data region by default."""
        assert self._graph is not None
        graph = self._graph

        def center(low: float, high: float, logarithmic: bool) -> float:
            if logarithmic and low > 0 and high > 0:
                return (low * high) ** 0.5
            return (low + high) / 2

        def start_end(low: float, high: float, logarithmic: bool) -> tuple[float, float]:
            start = center(low, high, logarithmic)
            if logarithmic and low > 0 and high > 0:
                end = start * (high / start) ** 0.25
            else:
                end = start + (high - low) * 0.2
            return start, end

        x_limits = (graph.x_axis.minimum, graph.x_axis.maximum)
        y_limits = (graph.y_axis.minimum, graph.y_axis.maximum)
        if None not in x_limits and None not in y_limits:
            x, end_x = start_end(float(x_limits[0]), float(x_limits[1]), graph.x_axis.log)
            y, end_y = start_end(float(y_limits[0]), float(y_limits[1]), graph.y_axis.log)
            return (x, y), (end_x, end_y)

        # Use the same resolved arrays that are on the canvas.  Re-resolving
        # from Dataset here can disagree with an archived snapshot or a graph
        # that has changed while workers were loading, placing the default
        # annotation outside the visible plot.
        x_values = []
        y_values = []
        for series in graph.series:
            if not series.visible or (snapshot := self._snapshots.get(series.id)) is None:
                continue
            x_values.extend(snapshot.x.tolist())
            y_values.extend(snapshot.y.tolist())
        if not x_values or not y_values:
            return (1.0, 1.0), (2.0, 2.0)
        x, end_x = start_end(min(x_values), max(x_values), graph.x_axis.log)
        y, end_y = start_end(min(y_values), max(y_values), graph.y_axis.log)
        return (x, y), (end_x, end_y)

    def _selected_annotation(self):
        item = self.annotations.currentItem()
        if item is None or self._graph is None:
            return None
        annotation_id = item.data(Qt.ItemDataRole.UserRole)
        return next(value for value in self._graph.annotations if value.id == annotation_id)

    @staticmethod
    def _annotation_label(annotation) -> str:
        if annotation.kind.value == "power_law":
            return (
                f"Slope −{annotation.slope:g}"
                if annotation.slope is not None
                else "Power-law slope"
            )
        return annotation.kind.value.replace("_", " ")

    def _edit_annotation(self) -> None:
        annotation = self._selected_annotation()
        if annotation is None or self._graph is None:
            return
        # A data-based end point, used if a text annotation becomes an arrow
        # or a box (instead of the fixed (2, 2), often off the plot).
        _, end = self._annotation_defaults()
        dialog = AnnotationDialog(annotation, default_end=end, parent=self)
        dialog.previewRequested.connect(
            lambda replacement: self._preview_annotation(dialog, replacement)
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        self._upsert_annotation(dialog.value(), "Edit annotation")

    def _delete_annotation(self) -> None:
        annotation = self._selected_annotation()
        if annotation is None or self._graph is None:
            return
        graph = replace(
            self._graph,
            annotations=tuple(
                value for value in self._graph.annotations if value.id != annotation.id
            ),
        )
        self._graph = graph
        self.graphChanged.emit(graph, False, "Delete annotation")
