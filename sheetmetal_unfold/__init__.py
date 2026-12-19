# SPDX-License-Identifier: GPL-3.0-or-later
"""Sheet Metal Unfold — flatten a mesh into a cut-ready DXF, the way
SolidWorks' *Convert to Sheet Metal* does it, but on a polygon mesh.

Workflow (press-brake mode), in the **Sheet Metal** tab of the side tray:

1. Select a face and press *Fixed face* — it stays on the flat pattern's table.
2. Select the edges where the part opens and press *Rip edges*, or *No rips*.
3. Select edges and press *Bend edges*, or use *Auto-detect bends*.
4. Set thickness, radius, K-factor and which side the sheet grows to, then
   *Unfold and export DXF…*. Bends go to ``BEND_FRONT`` / ``BEND_BACK``, the
   outline to ``CUT``, in millimetres.

The separate rolling mode develops two selected circular curves.
The maths lives in :mod:`unfold` and :mod:`rolling`.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen, QVector3D
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from core.mesh import Edge, Face

from . import unfold as U
from . import relief
from . import holes
from .collect import collect
from .length_field import SheetLengthSpinBox


class ReliefError(ValueError):
    def __init__(self, corner, message):
        super().__init__(message)
        self.corner = corner


class Roles:
    """What the user has marked so far."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.fixed = None
        self.bends: set = set()
        self.rips: set = set()
        self.rips_confirmed = False
        self.bends_confirmed = False
        self.highlighted = None
        self.rip_suggestions = []
        self.reliefs = {}
        self.corner = None
        self.corner_invalid = False
        self.hole_invalid = []
        self.growth_reference = None

    def growth_direction(self):
        if self.fixed is None:
            return None
        normal = self.fixed.normal()
        if self.growth_reference is None:
            self.growth_reference = QVector3D(normal)
        if QVector3D.dotProduct(normal, self.growth_reference) < 0:
            normal = -normal
        self.growth_reference = QVector3D(normal)
        return normal


def _selected(scene, kind) -> list:
    return [e for e in scene.selection if isinstance(e, kind)]


def build_pattern(roles: Roles, params: U.Params):
    """Unfold what ``roles`` describes; returns ``(pattern, model)``."""
    model = collect(roles.fixed, roles.rips, roles.bends)
    pattern = U.unfold(model.verts, model.faces, model.fixed, model.rips,
                       model.bends, params, holes=model.holes)
    pattern.warnings[:0] = model.warnings
    return pattern, model


def detect_bends(mesh, fixed, rips):
    """Find non-coplanar internal edges of the connected part, excluding rips."""
    model = collect(fixed, rips)
    faces = set(model.face_objs)
    normals = {face: U.face_normal(model.verts, model.faces[i])
               for i, face in enumerate(model.face_objs)}
    return {
        edge for edge in mesh.edges
        if edge not in rips and len(edge.faces) == 2
        and all(face in faces for face in edge.faces)
        and U._angle(normals[edge.faces[0]], normals[edge.faces[1]]) >= U.FLAT_TOL
    }


class SheetMetalPanel(QWidget):
    def __init__(self, app, roles: Roles) -> None:
        super().__init__()
        self._app = app
        self._roles = roles
        self._scene = app.scene
        self._mesh = app.scene.mesh
        self._table_edges = []
        self._corners = []
        self._junction_keys = set()
        self._preview_layers = None
        self._relief_error = None

        lay = QVBoxLayout(self)
        form = QFormLayout()
        self._reverse_growth = QPushButton(tr("Reverse growth arrow"))
        self._reverse_growth.setToolTip(tr(
            "Set the sheet thickness direction without changing the face normal. "
            "When viewed along the arrow, a dot points towards you and a cross away from you."))
        self._reverse_growth.clicked.connect(self._invert_growth)
        form.addRow(self._reverse_growth)
        growth_note = QLabel(tr(
            "The arrow shows which side receives the sheet thickness. "
            "Reverse it to change the developed length."))
        growth_note.setWordWrap(True)
        form.addRow(growth_note)
        self._t = SheetLengthSpinBox(self._scene, 2.0, 0.01, 100.0)
        self._r = SheetLengthSpinBox(self._scene, 2.0, 0.0, 500.0)
        self._k = self._spin(0.38, 0.0, 1.0, "", 3)
        form.addRow(tr("Thickness"), self._t)
        form.addRow(tr("Bend radius"), self._r)
        form.addRow(tr("K-factor"), self._k)
        lay.addLayout(form)

        fixed = QPushButton(tr("Fixed face"))
        fixed.clicked.connect(lambda: self._assign("fixed"))
        lay.addWidget(fixed)
        rip_row = QHBoxLayout()
        self._rip_button = QPushButton(tr("Rip edges"))
        self._rip_button.clicked.connect(lambda: self._assign("rips"))
        self._no_rips_button = QPushButton(tr("No rips"))
        self._no_rips_button.clicked.connect(self._no_rips)
        rip_row.addWidget(self._rip_button)
        rip_row.addWidget(self._no_rips_button)
        lay.addLayout(rip_row)
        bend_row = QHBoxLayout()
        self._bend_button = QPushButton(tr("Bend edges"))
        self._bend_button.clicked.connect(lambda: self._assign("bends"))
        self._auto_button = QPushButton(tr("Auto-detect bends"))
        self._auto_button.clicked.connect(self._auto_detect)
        bend_row.addWidget(self._bend_button)
        bend_row.addWidget(self._auto_button)
        lay.addLayout(bend_row)
        clear = QPushButton(tr("Reset marks"))
        clear.clicked.connect(self._clear)
        lay.addWidget(clear)

        self._summary = QLabel()
        self._summary.setWordWrap(True)
        lay.addWidget(self._summary)
        self._table = QTableWidget(0, 2)
        self._table.setHorizontalHeaderLabels([tr("Bend"), tr("Angle")])
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.verticalHeader().setVisible(False)
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SingleSelection)
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.itemSelectionChanged.connect(self._highlight_bend)
        lay.addWidget(self._table)
        self._corner_choice = QComboBox()
        self._corner_choice.currentIndexChanged.connect(self._select_corner)
        lay.addWidget(QLabel(tr("Corner relief")))
        lay.addWidget(self._corner_choice)
        self._relief_enabled = QCheckBox(tr("Apply relief to selected corner"))
        lay.addWidget(self._relief_enabled)
        relief_form = QFormLayout()
        self._relief_kind = QComboBox()
        for label, kind in (("Square", "square"), ("Round", "round"),
                            ("Obround", "obround"), ("Constant width", "constant")):
            self._relief_kind.addItem(tr(label), kind)
        self._relief_width = SheetLengthSpinBox(self._scene, 8.0, 0.01, 500.0)
        self._relief_length = SheetLengthSpinBox(self._scene, 8.0, 0.01, 500.0)
        self._relief_offset = SheetLengthSpinBox(self._scene, 0.0, -500.0, 500.0)
        self._width_label = QLabel(tr("Size"))
        self._length_label = QLabel(tr("Length"))
        relief_form.addRow(tr("Shape"), self._relief_kind)
        relief_form.addRow(self._width_label, self._relief_width)
        relief_form.addRow(self._length_label, self._relief_length)
        relief_form.addRow(tr("Offset"), self._relief_offset)
        lay.addLayout(relief_form)
        self._relief_note = QLabel(tr(
            "Example dimensions only; verify before fabrication. Constant width "
            "starts at the sheet thickness, not a measured gap."))
        self._relief_note.setWordWrap(True)
        lay.addWidget(self._relief_note)
        self._preview_scene = QGraphicsScene(self)
        self._preview_scene.setBackgroundBrush(QColor("white"))
        self._preview = QGraphicsView(self._preview_scene)
        self._preview.setMinimumHeight(180)
        lay.addWidget(self._preview)
        self._relief_enabled.toggled.connect(self._relief_changed)
        self._relief_kind.currentIndexChanged.connect(self._kind_changed)
        for widget in (self._relief_width, self._relief_length, self._relief_offset):
            widget.valueChanged.connect(self._relief_changed)
        for widget in (self._t, self._r, self._k):
            widget.valueChanged.connect(self.refresh)
        self._run = QPushButton(tr("Unfold and export DXF…"))
        self._run.clicked.connect(self._export)
        lay.addWidget(self._run)
        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        lay.addWidget(self._log, 1)
        self.refresh()

    @staticmethod
    def _spin(value, lo, hi, suffix, decimals=2) -> QDoubleSpinBox:
        box = QDoubleSpinBox()
        box.setRange(lo, hi)
        box.setDecimals(decimals)
        box.setValue(value)
        box.setSuffix(suffix)
        return box

    def params(self) -> U.Params:
        direction = self._roles.growth_direction()
        sign = (1 if direction is None or
                QVector3D.dotProduct(direction, self._roles.fixed.normal()) >= 0 else -1)
        return U.Params(
            thickness=self._t.value(),
            radius=self._r.value(),
            k_factor=self._k.value(), growth_sign=sign)

    def _assign(self, role: str) -> None:
        scene, roles = self._app.scene, self._roles
        if role == "fixed":
            faces = _selected(scene, Face)
            if len(faces) != 1:
                self._log.setPlainText(tr("Select exactly one face."))
                return
            if faces[0] is not roles.fixed:
                roles.reset()
            roles.fixed = faces[0]
        else:
            if roles.fixed is None:
                self._log.setPlainText(tr("Mark a fixed face first."))
                return
            if role == "bends" and not roles.rips_confirmed:
                self._log.setPlainText(tr("Mark rip edges or choose No rips first."))
                return
            selected = set(_selected(scene, Edge)) & set(scene.mesh.edges)
            if not selected:
                self._log.setPlainText(tr("Select at least one edge."))
                return
            if role == "rips":
                if not selected <= roles.rips:
                    roles.bends.clear()
                    roles.bends_confirmed = False
                    roles.reliefs.clear()
                roles.rips.update(selected)
                roles.rips_confirmed = True
            else:
                if selected & roles.rips:
                    self._log.setPlainText(tr("A rip edge cannot also be a bend."))
                    return
                if not selected <= roles.bends:
                    roles.reliefs.clear()
                roles.bends.update(selected)
                roles.bends_confirmed = True
        self.refresh()
        self._app.viewport.update()

    def _no_rips(self) -> None:
        roles = self._roles
        if roles.fixed is None:
            self._log.setPlainText(tr("Mark a fixed face first."))
            return
        if roles.rips:
            roles.bends.clear()
            roles.bends_confirmed = False
            roles.reliefs.clear()
        roles.rips.clear()
        roles.rips_confirmed = True
        self.refresh()

    def _auto_detect(self) -> None:
        roles = self._roles
        if roles.fixed is None or not roles.rips_confirmed:
            self._log.setPlainText(tr("Mark a fixed face and confirm rips first."))
            return
        try:
            bends = detect_bends(self._app.scene.mesh, roles.fixed, roles.rips)
        except ValueError as exc:
            self._log.setPlainText(str(exc))
            return
        if roles.bends != bends:
            roles.reliefs.clear()
        roles.bends = bends
        roles.bends_confirmed = True
        self.refresh()
        if not bends:
            self._log.appendPlainText(tr("No bend edges detected."))

    def _clear(self) -> None:
        self._roles.reset()
        self.refresh()
        self._app.viewport.update()

    def _invert_growth(self) -> None:
        if self._roles.growth_direction() is None:
            return
        self._roles.growth_reference = -self._roles.growth_reference
        self.refresh()

    def _select_corner(self) -> None:
        index = self._corner_choice.currentIndex()
        key = self._corners[index][0] if 0 <= index < len(self._corners) else None
        self._roles.corner = key[1] if key else None
        settings = self._roles.reliefs.get(key)
        widgets = (self._relief_enabled, self._relief_kind, self._relief_width,
                   self._relief_length, self._relief_offset)
        for widget in widgets:
            widget.blockSignals(True)
        self._relief_enabled.setChecked(settings is not None)
        if settings:
            kind, width, length, offset = settings
            self._relief_kind.setCurrentIndex(self._relief_kind.findData(kind))
            self._relief_width.setValue(width / 1000)
            self._relief_length.setValue(length / 1000)
            self._relief_offset.setValue(offset / 1000)
        elif key in self._junction_keys:
            self._relief_kind.setCurrentIndex(self._relief_kind.findData("round"))
            self._relief_width.setValue(.004)
            self._relief_length.setValue(.004)
            self._relief_offset.setValue(0)
        for widget in widgets:
            widget.blockSignals(False)
        self._update_relief_controls()
        self._update_preview()

    def _update_relief_controls(self) -> None:
        available = self._corner_choice.currentIndex() >= 0
        enabled = available and self._relief_enabled.isChecked()
        index = self._corner_choice.currentIndex()
        junction = available and self._corners[index][0] in self._junction_keys
        self._relief_enabled.setEnabled(available)
        self._relief_kind.setEnabled(enabled and not junction)
        kind = self._relief_kind.currentData()
        self._width_label.setText(tr("Radius") if kind == "round" else
                                  tr("Size") if kind == "square" else tr("Width"))
        self._relief_width.setEnabled(enabled)
        self._relief_length.setEnabled(enabled and kind in ("obround", "constant"))
        self._relief_offset.setEnabled(enabled and kind != "constant" and not junction)
        self._length_label.setText(tr("Depth") if kind == "constant" else tr("Length"))

    def _kind_changed(self) -> None:
        kind = self._relief_kind.currentData()
        defaults = {"square": (8.0, 8.0), "round": (4.0, 4.0),
                    "obround": (5.0, 12.0), "constant": (self._t.value() * 1000, 6.0)}
        width, length = defaults[kind]
        self._relief_width.blockSignals(True)
        self._relief_length.blockSignals(True)
        self._relief_offset.blockSignals(True)
        self._relief_width.setValue(width / 1000)
        self._relief_length.setValue(length / 1000)
        self._relief_offset.setValue(0)
        self._relief_width.blockSignals(False)
        self._relief_length.blockSignals(False)
        self._relief_offset.blockSignals(False)
        self._relief_changed()

    def _relief_changed(self) -> None:
        index = self._corner_choice.currentIndex()
        if not 0 <= index < len(self._corners):
            return
        key = self._corners[index][0]
        if self._relief_enabled.isChecked():
            self._roles.reliefs[key] = (
                self._relief_kind.currentData(), self._relief_width.value() * 1000,
                self._relief_length.value() * 1000, self._relief_offset.value() * 1000)
        else:
            self._roles.reliefs.pop(key, None)
        self._update_relief_controls()
        self._update_preview()

    def _pattern_layers(self, pattern, model):
        layers = pattern.layers(1000)
        layers["CUT_ARCS"] = []
        if not self._roles.reliefs:
            if layers[U.LAYER_BEND_FRONT] or layers[U.LAYER_BEND_BACK]:
                layers = relief.trim_bends_to_contour(layers)
            return self._add_holes(pattern, model, layers)
        if pattern.warnings or pattern.unreached:
            raise ValueError(tr("Resolve the unfolding warnings before adding corner reliefs."))
        lookup = dict(self._corners)
        profiles = []
        junctions = []
        for key, (kind, width, length, offset) in self._roles.reliefs.items():
            if key not in lookup:
                raise ReliefError(key, tr("A selected relief corner is no longer available."))
            centre, direction, limit = lookup[key]
            try:
                if key in self._junction_keys:
                    if kind != "round" or offset != 0:
                        raise ValueError(tr("Junction reliefs must be centred and round."))
                    junctions.append((centre, width))
                profile = relief.shape_path(kind, centre, direction, width, length, offset)
                bounds = profile.boundingRect()
                rounded = kind in ("round", "obround")
                if rounded:
                    radius = width if kind == "round" else width / 2
                    half = 0 if kind == "round" else (length - width) / 2
                    cx = centre[0] + direction[0] * offset
                    cy = centre[1] + direction[1] * offset
                    hx = radius + abs(direction[0]) * half + relief.TOL
                    hy = radius + abs(direction[1]) * half + relief.TOL
                    bounds = QRectF(cx - hx, cy - hy, 2 * hx, 2 * hy)
                if max(math.hypot(x - centre[0], y - centre[1])
                       for x in (bounds.left(), bounds.right())
                       for y in (bounds.top(), bounds.bottom())) >= limit:
                    raise ValueError(tr("Relief is too large for this corner."))
                for other_bounds, other_rounded in profiles:
                    if (rounded or other_rounded) and bounds.intersects(other_bounds):
                        raise ValueError(tr(
                            "Relief profiles are too close or overlap. Adjust their dimensions or offsets."))
                profiles.append((bounds, rounded))
                # Linear profiles are applied first, so later circular profiles
                # never need to intersect a previously created arc.
            except ValueError as exc:
                raise ReliefError(key, str(exc)) from exc
        if junctions:
            if any(key not in self._junction_keys and settings[0] not in ("round", "obround")
                   for key, settings in self._roles.reliefs.items()):
                raise ValueError(tr(
                    "Junction reliefs cannot be combined with square or constant-width reliefs."))
            layers = relief.apply_junction_reliefs(layers, pattern, junctions)
        elif layers[U.LAYER_BEND_FRONT] or layers[U.LAYER_BEND_BACK]:
            layers = relief.trim_bends_to_contour(layers)
        ordered = sorted(self._roles.reliefs.items(),
                         key=lambda item: item[1][0] in ("round", "obround"))
        for key, (kind, width, length, offset) in ordered:
            if key in self._junction_keys:
                continue
            centre, direction, _ = lookup[key]
            try:
                if kind in ("round", "obround"):
                    layers = relief.apply_rounded_relief(
                        layers, kind, centre, direction, width, length, offset)
                else:
                    profile = relief.shape_path(kind, centre, direction, width, length, offset)
                    layers = relief.apply_relief(layers, profile)
            except ValueError as exc:
                raise ReliefError(key, str(exc)) from exc
        return self._add_holes(pattern, model, layers)

    def _add_holes(self, pattern, model, layers):
        lines, arcs, circles, boundaries, warnings = holes.build(pattern, model)
        holes.validate(boundaries, layers)
        layers[U.LAYER_CUT].extend(lines)
        layers["CUT_ARCS"].extend(arcs)
        layers["CUT_CIRCLES"] = circles
        layers["HOLE_WARNINGS"] = warnings
        return layers

    def _update_preview(self) -> None:
        self._preview_scene.clear()
        self._preview_layers = None
        self._relief_error = None
        roles = self._roles
        roles.corner_invalid = False
        roles.hole_invalid = []
        if roles.fixed is None or not roles.rips_confirmed or not roles.bends_confirmed:
            self._app.viewport.update()
            return
        pattern = None
        try:
            pattern, model = build_pattern(roles, self.params())
            if pattern.rip_suggestions:
                self._log.setPlainText(tr("Rips missing, see 3D view"))
                self._run.setEnabled(False)
                self._app.viewport.update()
                return
            layers = self._pattern_layers(pattern, model)
        except ValueError as exc:
            self._relief_error = str(exc)
            if isinstance(exc, ReliefError):
                roles.corner = exc.corner[1]
                roles.corner_invalid = True
            elif isinstance(exc, holes.HoleError):
                roles.hole_invalid = model.face_objs[exc.face].hole_loops[exc.hole]
            notes = list(pattern.warnings) if pattern is not None else []
            notes.append(self._relief_error)
            self._log.setPlainText("\n".join(notes))
            self._run.setEnabled(False)
            self._app.viewport.update()
            return
        self._preview_layers = layers
        notes = list(pattern.warnings) + layers["HOLE_WARNINGS"]
        if pattern.unreached:
            notes.append(tr("{n} face(s) not reached from the fixed face.").format(
                n=len(pattern.unreached)))
        self._log.setPlainText("\n".join(notes) or tr("No warnings."))
        self._run.setEnabled(True)
        for layer, color in ((U.LAYER_CUT, QColor("black")),
                             (U.LAYER_BEND_FRONT, QColor("blue")),
                             (U.LAYER_BEND_BACK, QColor(255, 140, 0))):
            pen = QPen(color)
            pen.setCosmetic(True)
            for x, y, u, v in layers[layer]:
                self._preview_scene.addLine(x, -y, u, -v, pen)
            if layer == U.LAYER_CUT:
                for cx, cy, radius, start, sweep in layers["CUT_ARCS"]:
                    path = QPainterPath()
                    path.moveTo(cx + radius * math.cos(start),
                                -cy - radius * math.sin(start))
                    path.arcTo(QRectF(cx - radius, -cy - radius, 2 * radius, 2 * radius),
                               math.degrees(start), math.degrees(sweep))
                    self._preview_scene.addPath(path, pen)
                for cx, cy, radius in layers["CUT_CIRCLES"]:
                    self._preview_scene.addEllipse(cx - radius, -cy - radius,
                                                   2 * radius, 2 * radius, pen)
        bounds = self._preview_scene.itemsBoundingRect()
        if not bounds.isEmpty():
            self._preview.fitInView(bounds.adjusted(-2, -2, 2, 2), Qt.KeepAspectRatio)
        self._app.viewport.update()

    def refresh(self) -> None:
        r = self._roles
        scene = self._app.scene
        for field in (self._t, self._r, self._relief_width,
                      self._relief_length, self._relief_offset):
            field.update_unit(scene)
        if scene is not self._scene or scene.mesh is not self._mesh:
            r.reset()
            self._scene, self._mesh = scene, scene.mesh
        else:
            if r.fixed not in scene.mesh.faces:
                r.reset()
            old_rips, old_bends = set(r.rips), set(r.bends)
            r.bends.intersection_update(scene.mesh.edges)
            r.rips.intersection_update(scene.mesh.edges)
            if r.rips != old_rips:
                r.rips_confirmed = False
                r.bends.clear()
                r.bends_confirmed = False
                r.reliefs.clear()
            elif r.bends != old_bends:
                r.bends_confirmed = False
                r.reliefs.clear()
        self._reverse_growth.setEnabled(r.fixed is not None)
        self._rip_button.setEnabled(r.fixed is not None)
        self._no_rips_button.setEnabled(r.fixed is not None)
        self._bend_button.setEnabled(r.fixed is not None and r.rips_confirmed)
        self._auto_button.setEnabled(r.fixed is not None and r.rips_confirmed)
        self._run.setEnabled(r.fixed is not None and r.rips_confirmed and r.bends_confirmed)
        self._summary.setText(tr("Fixed face: {f} · bends: {b} · rips: {p}").format(
            f=tr("yes") if r.fixed is not None else tr("no"),
            b=len(r.bends), p=len(r.rips)))
        previous = r.highlighted
        r.rip_suggestions = []
        self._table.blockSignals(True)
        self._table.setRowCount(0)
        self._table_edges = []
        r.highlighted = None
        old_corner = (self._corners[self._corner_choice.currentIndex()][0]
                      if 0 <= self._corner_choice.currentIndex() < len(self._corners)
                      else None)
        self._corners = []
        self._junction_keys = set()
        if r.fixed is None:
            self._log.setPlainText(tr("Select and mark a fixed face."))
        elif not r.rips_confirmed:
            self._log.setPlainText(tr("Select rip edges or choose No rips."))
        elif not r.bends_confirmed:
            self._log.setPlainText(tr("Select bend edges or use Auto-detect bends."))
        if r.fixed is not None and r.rips_confirmed and r.bends_confirmed:
            try:
                pattern, model = build_pattern(r, self.params())
                for a, b in pattern.rip_suggestions:
                    edge = scene.mesh.find_edge(model.vertex_objs[a], model.vertex_objs[b])
                    if edge is None:
                        raise ValueError("A suggested rip edge is missing from the mesh.")
                    r.rip_suggestions.append(edge)
            except ValueError as exc:
                r.rip_suggestions = []
                self._log.setPlainText(str(exc))
            else:
                notes = list(pattern.warnings)
                if pattern.unreached:
                    notes.append(tr("{n} face(s) not reached from the fixed face.").format(
                        n=len(pattern.unreached)))
                self._log.setPlainText("\n".join(notes) or tr("No warnings."))
                for bend in pattern.bends:
                    if abs(bend.angle) < U.FLAT_TOL:
                        continue
                    a, b = (model.vertex_objs[i] for i in bend.edge)
                    edge = scene.mesh.find_edge(a, b)
                    if edge is None:
                        self._log.setPlainText(tr("A bend edge is missing from the mesh."))
                        continue
                    row = self._table.rowCount()
                    self._table.insertRow(row)
                    self._table.setItem(row, 0, QTableWidgetItem(str(row + 1)))
                    self._table.setItem(
                        row, 1, QTableWidgetItem(f"{math.degrees(bend.angle):+.1f}°"))
                    self._table_edges.append(edge)
                    if edge is previous:
                        self._table.selectRow(row)
                        r.highlighted = edge
                for face, vertex, centre, direction, limit in relief.candidates(pattern):
                    key = (model.face_objs[face], model.vertex_objs[vertex])
                    self._corners.append((key, (centre, direction, limit)))
                for face, vertex, centre, direction, limit in relief.junction_candidates(pattern):
                    key = (model.face_objs[face], model.vertex_objs[vertex])
                    self._corners.append((key, (centre, direction, limit)))
                    self._junction_keys.add(key)
        self._table.blockSignals(False)
        self._corner_choice.blockSignals(True)
        self._corner_choice.clear()
        for i, (key, _) in enumerate(self._corners):
            label = tr("Junction {n} (round)") if key in self._junction_keys else tr("Corner {n}")
            self._corner_choice.addItem(label.format(n=i + 1))
        for i, (key, _) in enumerate(self._corners):
            if key == old_corner:
                self._corner_choice.setCurrentIndex(i)
                break
        self._corner_choice.blockSignals(False)
        self._select_corner()
        self._app.viewport.update()

    def _highlight_bend(self) -> None:
        row = self._table.currentRow()
        self._roles.highlighted = (
            self._table_edges[row] if self._table.selectedItems() and
            0 <= row < len(self._table_edges) else None)
        self._app.viewport.update()

    def _export(self) -> None:
        if (self._roles.fixed is None or not self._roles.rips_confirmed
                or not self._roles.bends_confirmed):
            self._log.setPlainText(tr("Mark a fixed face, confirm rips and choose bends first."))
            return
        try:
            pattern, model = build_pattern(self._roles, self.params())
            if pattern.rip_suggestions:
                self.refresh()
                return
            layers = self._pattern_layers(pattern, model)
        except ValueError as exc:
            self._log.setPlainText(str(exc))
            self._roles.corner_invalid = False
            self._roles.hole_invalid = []
            if isinstance(exc, ReliefError):
                self._roles.corner = exc.corner[1]
                self._roles.corner_invalid = True
            elif isinstance(exc, holes.HoleError):
                self._roles.hole_invalid = model.face_objs[exc.face].hole_loops[exc.hole]
            self._app.viewport.update()
            return
        notes = list(pattern.warnings) + layers["HOLE_WARNINGS"]
        if pattern.unreached:
            notes.append(tr("{n} face(s) not reached from the fixed face.").format(
                n=len(pattern.unreached)))
        self._log.setPlainText("\n".join(notes) or tr("No warnings."))
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Export flat pattern"), "", "DXF (*.dxf)")
        if not path:
            return
        from .bending_dxf import save
        groups = [(U.LAYER_CUT, layers[U.LAYER_CUT]),
                  (U.LAYER_BEND_FRONT, layers[U.LAYER_BEND_FRONT],
                   "DASHED", 5),
                  (U.LAYER_BEND_BACK, layers[U.LAYER_BEND_BACK],
                   "DASHED", 30)]
        try:
            arcs = [(U.LAYER_CUT, cx, cy, radius, math.degrees(start) % 360,
                     math.degrees(start + sweep) % 360)
                    for cx, cy, radius, start, sweep in layers["CUT_ARCS"]]
            circles = [(U.LAYER_CUT, cx, cy, radius)
                       for cx, cy, radius in layers["CUT_CIRCLES"]]
            count = save(path, groups, arcs=arcs, circles=circles)
        except (OSError, ImportError) as exc:
            QMessageBox.warning(self, tr("Export flat pattern"), str(exc))
            return
        self._app.viewport.flash_status(
            tr("Flat pattern saved: {n} entities.").format(n=count), 4000)
        message = tr("Done!")
        if notes:
            message += "\n\n" + tr("Warnings:") + "\n" + "\n".join(notes)
        message += "\n\n" + tr("Reset marks?")
        answer = QMessageBox.information(
            self, tr("Export flat pattern"), message,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes:
            self._clear()


def _overlay(roles: Roles):
    import numpy as np

    marks = ((lambda: roles.bends, QColor(255, 140, 0)),
             (lambda: roles.rips, QColor(40, 170, 60)))

    def draw(viewport, painter) -> None:
        def project(points):
            px, py, front = viewport.world_to_pixels(np.array(points, dtype=float))
            return px, py, front

        for pick, color in marks:
            edges = list(pick())
            if not edges:
                continue
            pts = [(p.x(), p.y(), p.z()) for e in edges for p in (e.a, e.b)]
            px, py, front = project(pts)
            painter.setPen(QPen(color, 4))
            for k in range(len(edges)):
                a, b = 2 * k, 2 * k + 1
                if front[a] and front[b]:
                    painter.drawLine(int(px[a]), int(py[a]), int(px[b]), int(py[b]))
        if roles.highlighted is not None:
            edge = roles.highlighted
            pts = [(p.x(), p.y(), p.z()) for p in (edge.a, edge.b)]
            px, py, front = project(pts)
            if front[0] and front[1]:
                painter.setPen(QPen(QColor(255, 230, 0), 6))
                painter.drawLine(int(px[0]), int(py[0]), int(px[1]), int(py[1]))
        for index, edge in enumerate(roles.rip_suggestions, 1):
            pts = [(p.x(), p.y(), p.z()) for p in (edge.a, edge.b)]
            px, py, front = project(pts)
            if front[0] and front[1]:
                painter.setPen(QPen(QColor(220, 30, 30), 5))
                painter.drawLine(int(px[0]), int(py[0]), int(px[1]), int(py[1]))
                painter.drawText(QPointF((float(px[0]) + float(px[1])) / 2 + 5,
                                         (float(py[0]) + float(py[1])) / 2 - 5),
                                 tr("Rip {n}").format(n=index))
        if roles.hole_invalid:
            pts = [(v.position.x(), v.position.y(), v.position.z())
                   for v in roles.hole_invalid]
            px, py, front = project(pts)
            painter.setPen(QPen(QColor(220, 30, 30), 4))
            for i in range(len(pts)):
                j = (i + 1) % len(pts)
                if front[i] and front[j]:
                    painter.drawLine(int(px[i]), int(py[i]), int(px[j]), int(py[j]))
        if roles.corner is not None:
            p = roles.corner.position
            px, py, front = project([(p.x(), p.y(), p.z())])
            if front[0]:
                color = QColor(220, 30, 30) if roles.corner_invalid else QColor(0, 130, 255)
                painter.setPen(QPen(color))
                painter.setBrush(color)
                painter.drawEllipse(QRectF(float(px[0]) - 5, float(py[0]) - 5, 10, 10))
        if roles.fixed is not None:
            p = roles.fixed.centroid()
            direction = roles.growth_direction()
            if direction is not None:
                size = max((v.position - p).length() for v in roles.fixed.loop)
                end = p + direction * max(size * 0.5, 1e-5)
                px, py, front = project([(p.x(), p.y(), p.z()),
                                         (end.x(), end.y(), end.z())])
                if front[0] and front[1]:
                    dx, dy = float(px[1] - px[0]), float(py[1] - py[0])
                    length = math.hypot(dx, dy)
                    pen = QPen(QColor(160, 40, 190), 3)
                    pen.setCosmetic(True)
                    painter.setPen(pen)
                    if length >= 2:
                        dx, dy = dx / length, dy / length
                        x, y = float(px[0]), float(py[0])
                        tip = QPointF(x + 42 * dx, y + 42 * dy)
                        painter.drawLine(QPointF(x, y), tip)
                        painter.drawLine(tip, QPointF(tip.x() - 10 * dx - 5 * dy,
                                                      tip.y() - 10 * dy + 5 * dx))
                        painter.drawLine(tip, QPointF(tip.x() - 10 * dx + 5 * dy,
                                                      tip.y() - 10 * dy - 5 * dx))
                    else:
                        camera = viewport.camera
                        toward = (camera.eye() - p if camera.perspective
                                  else -camera.forward())
                        x, y = float(px[0]) + 15, float(py[0]) - 15
                        painter.setBrush(Qt.NoBrush)
                        painter.drawEllipse(QPointF(x, y), 6, 6)
                        if QVector3D.dotProduct(direction, toward) > 0:
                            painter.setBrush(QColor(160, 40, 190))
                            painter.drawEllipse(QPointF(x, y), 2, 2)
                        else:
                            painter.drawLine(QPointF(x - 3, y - 3), QPointF(x + 3, y + 3))
                            painter.drawLine(QPointF(x - 3, y + 3), QPointF(x + 3, y - 3))
            px, py, front = project([(p.x(), p.y(), p.z())])
            if front[0]:
                painter.setPen(QPen(QColor(40, 170, 60)))
                painter.setBrush(QColor(40, 170, 60))
                painter.drawEllipse(QRectF(float(px[0]) - 5, float(py[0]) - 5, 10, 10))
    return draw


def setup(app) -> None:
    from .rolling_panel import RollingPanel

    roles = Roles()
    panel = SheetMetalPanel(app, roles)
    roller = RollingPanel(app)
    wrapper = QWidget()
    layout = QVBoxLayout(wrapper)
    mode = QCheckBox(tr("Rolling"))
    layout.addWidget(mode)
    layout.addWidget(panel)
    layout.addWidget(roller)
    roller.hide()
    original_overlay = _overlay(roles)

    def switch(enabled):
        panel.setVisible(not enabled)
        roller.setVisible(enabled)
        roller.active = enabled
        roller.refresh()
        app.viewport.update()

    def draw(viewport, painter):
        if roller.active:
            roller.overlay(viewport, painter)
        else:
            original_overlay(viewport, painter)

    def refresh():
        panel.refresh()
        roller.refresh()

    mode.toggled.connect(switch)
    app.add_panel(tr("Sheet Metal"), wrapper)
    app.add_overlay(draw)
    app.on_document_changed(refresh)
