# SPDX-License-Identifier: GPL-3.0-or-later
"""Controls and preview for rolling a cylindrical or conical sheet."""
from __future__ import annotations

import math
from dataclasses import replace

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen, QVector3D
from PySide6.QtWidgets import (
    QDoubleSpinBox, QFileDialog, QFormLayout, QGraphicsScene, QGraphicsView,
    QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from core.curve_segments import read_curve
from core.i18n import tr
from core.mesh import Edge

from . import relief, rolling, rolling_dxf
from .rolling_geometry import read_geometry
from .length_field import SheetLengthSpinBox


class RollingPanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self._app = app
        self._scene = app.scene
        self._mesh = app.scene.mesh
        self._first = self._second = self._seam = None
        self._growth_outward = True
        self._geometry = self._pattern = None
        self.active = False

        layout = QVBoxLayout(self)
        note = QLabel(tr("Select two circles or two matching arcs. For circles, "
                         "select the straight generator at the centre of the gap. "
                         "Only these boundaries are developed; holes and other "
                         "features are not included."))
        note.setWordWrap(True)
        layout.addWidget(note)
        for label, callback in (
                ("First circle or arc", lambda: self._mark_curve(True)),
                ("Second circle or arc", lambda: self._mark_curve(False)),
                ("Gap centre line", self._mark_seam)):
            button = QPushButton(tr(label))
            button.clicked.connect(callback)
            layout.addWidget(button)
        form = QFormLayout()
        self._thickness = SheetLengthSpinBox(self._scene, 2, .01, 100)
        self._k = self._spin(.5, 0, 1, 3, "")
        self._gap = SheetLengthSpinBox(self._scene, 0, 0, 100000)
        self._tolerance = SheetLengthSpinBox(self._scene, .01, .001, 1)
        form.addRow(tr("Thickness"), self._thickness)
        form.addRow(tr("K-factor"), self._k)
        form.addRow(tr("Gap at the larger circle"), self._gap)
        form.addRow(tr("Spline tolerance"), self._tolerance)
        layout.addLayout(form)
        self._reverse = QPushButton(tr("Reverse growth arrow"))
        self._reverse.clicked.connect(self._invert)
        layout.addWidget(self._reverse)
        self._status = QLabel()
        self._status.setWordWrap(True)
        layout.addWidget(self._status)
        self._preview_scene = QGraphicsScene(self)
        self._preview_scene.setBackgroundBrush(QColor("white"))
        self._preview = QGraphicsView(self._preview_scene)
        self._preview.setMinimumHeight(180)
        layout.addWidget(self._preview)
        self._export_button = QPushButton(tr("Unfold and export DXF…"))
        self._export_button.clicked.connect(self._export)
        layout.addWidget(self._export_button)
        reset = QPushButton(tr("Reset marks"))
        reset.clicked.connect(self._reset)
        layout.addWidget(reset)
        for widget in (self._thickness, self._k, self._gap, self._tolerance):
            widget.valueChanged.connect(self.refresh)
        self.refresh()

    @staticmethod
    def _spin(value, low, high, decimals, suffix):
        spin = QDoubleSpinBox()
        spin.setDecimals(decimals)
        spin.setRange(low, high)
        spin.setValue(value)
        spin.setSuffix(suffix)
        return spin

    def _mark_curve(self, first):
        selected = [edge for edge in self._app.scene.selection if isinstance(edge, Edge)]
        curves = {edge.curve for edge in selected if edge.curve is not None}
        if len(curves) != 1 or any(edge.curve not in curves for edge in selected):
            self._status.setText(tr("Select one circle or arc."))
            return
        edge = selected[0]
        if read_curve(self._app.scene.mesh, edge) is None:
            self._status.setText(tr("The selected curve is not a recognisable circle or arc."))
            return
        if first:
            self._first = edge
        else:
            self._second = edge
        self.refresh()

    def _mark_seam(self):
        selected = [edge for edge in self._app.scene.selection if isinstance(edge, Edge)]
        if len(selected) != 1 or selected[0].curve is not None:
            self._status.setText(tr("Select one straight edge between the circles."))
            return
        self._seam = selected[0]
        self.refresh()

    def _invert(self):
        self._growth_outward = not self._growth_outward
        self.refresh()

    def _reset(self):
        self._first = self._second = self._seam = None
        self._growth_outward = True
        self.refresh()

    def refresh(self):
        scene = self._app.scene
        for field in (self._thickness, self._gap, self._tolerance):
            field.update_unit(scene)
        if scene is not self._scene or scene.mesh is not self._mesh:
            self._scene, self._mesh = scene, scene.mesh
            self._first = self._second = self._seam = None
        self._preview_scene.clear()
        self._geometry = self._pattern = None
        self._export_button.setEnabled(False)
        self._reverse.setEnabled(False)
        self._gap.setEnabled(False)
        if self._first not in scene.mesh.edges or self._second not in scene.mesh.edges:
            self._status.setText(tr("Select the first and second curves."))
            self._app.viewport.update()
            return
        first = read_curve(scene.mesh, self._first)
        if first is None:
            self._status.setText(tr("The first curve is no longer valid."))
            self._app.viewport.update()
            return
        self._gap.setEnabled(first.closed)
        try:
            geometry = read_geometry(scene.mesh, self._first, self._second,
                                     self._seam, self._gap.value() * 1000)
            self._geometry = geometry
            self._reverse.setEnabled(True)
            section = geometry.section
            eccentricity = math.hypot(section.dx, section.dy)
            if eccentricity < .01:
                pattern = rolling.develop_concentric(
                    replace(section, dx=0, dy=0),
                    self._thickness.value() * 1000, self._k.value(), self._growth_outward)
            else:
                pattern = rolling.develop_eccentric(
                    section,                     self._thickness.value() * 1000, self._k.value(),
                    self._growth_outward, self._tolerance.value() * 1000)
                segments = list(pattern.lines)
                for curve in pattern.splines:
                    points = [rolling._bezier_point(curve, i / 8) for i in range(9)]
                    segments.extend((*a, *b) for a, b in zip(points, points[1:]))
                relief.contour_path(segments)
        except ValueError as exc:
            self._status.setText(str(exc))
            self._app.viewport.update()
            return
        self._pattern = pattern
        self._export_button.setEnabled(True)
        message = tr("Curves reconstructed from the mesh. Verify the result before fabrication.")
        message += "\n" + (tr("Growth: convex side.") if self._growth_outward
                            else tr("Growth: concave side."))
        if 0 < eccentricity < .01:
            message += "\n" + tr(
                "Treated as coaxial: centre offset {value:.6f} mm (limit 0.01 mm)."
            ).format(value=eccentricity)
        if pattern.splines:
            message += "\n" + tr(
                "Spline interpolation error at sampled points: {value:.6f} mm. "
                "This is not a certified maximum."
            ).format(value=pattern.sampled_error)
        self._status.setText(message)
        pen = QPen(QColor("black"))
        pen.setCosmetic(True)
        for x0, y0, x1, y1 in pattern.lines:
            self._preview_scene.addLine(x0, -y0, x1, -y1, pen)
        for cx, cy, radius, start, sweep in pattern.arcs:
            path = QPainterPath()
            path.moveTo(cx + radius * math.cos(start), -cy - radius * math.sin(start))
            path.arcTo(QRectF(cx - radius, -cy - radius, 2 * radius, 2 * radius),
                       math.degrees(start), math.degrees(sweep))
            self._preview_scene.addPath(path, pen)
        for controls in pattern.splines:
            path = QPainterPath(QPointF(controls[0][0], -controls[0][1]))
            path.cubicTo(*(QPointF(x, -y) for x, y in controls[1:]))
            self._preview_scene.addPath(path, pen)
        bounds = self._preview_scene.itemsBoundingRect()
        if not bounds.isEmpty():
            self._preview.fitInView(bounds.adjusted(-2, -2, 2, 2), Qt.KeepAspectRatio)
        self._app.viewport.update()

    def _export(self):
        self.refresh()
        if self._pattern is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Export flat pattern"), "", "DXF (*.dxf)")
        if not path:
            return
        try:
            count = rolling_dxf.save(path, self._pattern)
        except (OSError, ImportError) as exc:
            QMessageBox.warning(self, tr("Export flat pattern"), str(exc))
            return
        self._app.viewport.flash_status(
            tr("Flat pattern saved: {n} entities.").format(n=count), 4000)
        answer = QMessageBox.information(
            self, tr("Export flat pattern"), tr("Done!") + "\n\n" + tr("Reset marks?"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes:
            self._reset()

    def overlay(self, viewport, painter):
        if not self.active or self._geometry is None:
            return
        import numpy as np

        origin = self._geometry.arrow_origin
        direction = self._geometry.outward
        if not self._growth_outward:
            direction = -direction
        end = origin + direction * max(self._geometry.section.radius0 / 2000, 1e-5)
        points = np.array([(p.x(), p.y(), p.z()) for p in (origin, end)], dtype=float)
        x, y, visible = viewport.world_to_pixels(points)
        if not visible[0] or not visible[1]:
            return
        dx, dy = float(x[1] - x[0]), float(y[1] - y[0])
        length = math.hypot(dx, dy)
        pen = QPen(QColor(160, 40, 190), 3)
        pen.setCosmetic(True)
        painter.setPen(pen)
        if length >= 2:
            dx, dy = dx / length, dy / length
            start = QPointF(float(x[0]), float(y[0]))
            tip = QPointF(start.x() + 42 * dx, start.y() + 42 * dy)
            painter.drawLine(start, tip)
            painter.drawLine(tip, QPointF(tip.x() - 10 * dx - 5 * dy,
                                          tip.y() - 10 * dy + 5 * dx))
            painter.drawLine(tip, QPointF(tip.x() - 10 * dx + 5 * dy,
                                          tip.y() - 10 * dy - 5 * dx))
        else:
            camera = viewport.camera
            toward = camera.eye() - origin if camera.perspective else -camera.forward()
            point = QPointF(float(x[0]) + 15, float(y[0]) - 15)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(point, 6, 6)
            if QVector3D.dotProduct(direction, toward) > 0:
                painter.setBrush(QColor(160, 40, 190))
                painter.drawEllipse(point, 2, 2)
            else:
                painter.drawLine(QPointF(point.x() - 3, point.y() - 3),
                                 QPointF(point.x() + 3, point.y() + 3))
                painter.drawLine(QPointF(point.x() - 3, point.y() + 3),
                                 QPointF(point.x() + 3, point.y() - 3))
