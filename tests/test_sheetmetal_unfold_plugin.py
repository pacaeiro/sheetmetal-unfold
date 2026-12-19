# SPDX-License-Identifier: GPL-3.0-or-later
"""Sheet Metal Unfold plugin: from real mesh faces to a flat pattern."""
from __future__ import annotations

import importlib.util
import math
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import ezdxf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage, QPainter, QVector3D
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QPushButton

from core.mesh import Mesh

_DIR = Path(__file__).resolve().parent.parent / "sheetmetal_unfold"
_spec = importlib.util.spec_from_file_location(
    "sheetmetal_unfold_under_test", str(_DIR / "__init__.py"),
    submodule_search_locations=[str(_DIR)])
plugin = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = plugin
_spec.loader.exec_module(plugin)

A, H = 0.10, 0.04


def _open_box():
    mesh = Mesh()
    p = [QVector3D(*c) for c in
         [(0, 0, 0), (A, 0, 0), (A, A, 0), (0, A, 0),
          (0, 0, H), (A, 0, H), (A, A, H), (0, A, H)]]
    quads = [[0, 3, 2, 1], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]]
    faces = [mesh.add_face([p[i] for i in q]) for q in quads]
    return mesh, faces


def _edge(mesh, a, b):
    va = next(v for v in mesh.vertices if (v.position - a).length() < 1e-9)
    vb = next(v for v in mesh.vertices if (v.position - b).length() < 1e-9)
    return mesh.find_edge(va, vb)


def test_bending_and_rolling_fields_follow_document_units():
    app = QApplication.instance() or QApplication([])
    mesh, _ = _open_box()

    class Scene:
        selection = set()
        units = {"length": "mm", "precision": 2}

    class Viewport:
        def update(self): pass

    class Extension:
        viewport = Viewport()

    scene = Scene()
    scene.mesh = mesh
    extension = Extension()
    extension.scene = scene
    bending = plugin.SheetMetalPanel(extension, plugin.Roles())
    from sheetmetal_unfold_under_test.rolling_panel import RollingPanel
    rolling = RollingPanel(extension)

    assert bending._t.text().endswith("mm")
    assert rolling._gap.text().endswith("mm")
    bending._t.lineEdit().setText("2.540 mm")
    bending._t.interpretText()
    rolling._gap.lineEdit().setText("25.400 mm")
    rolling._gap.interpretText()
    assert bending.params().thickness == pytest.approx(.00254)
    assert rolling._gap.value() == pytest.approx(.0254)

    scene.units = {"length": "in", "precision": 2}
    bending.refresh()
    rolling.refresh()
    assert bending._t.text().startswith("0.10000")
    assert rolling._gap.text().startswith("1.00000")
    assert bending.params().thickness == pytest.approx(.00254)
    assert rolling._gap.value() == pytest.approx(.0254)
    assert rolling._tolerance.value() == pytest.approx(.00001)

    bending._t.lineEdit().setText("0.20000")
    bending._t.lineEdit().setModified(True)
    scene.units = {"length": "ft-in-frac", "precision": 2}
    bending.refresh()
    rolling.refresh()
    assert bending._t.text().endswith("'")
    assert rolling._gap.text().endswith("'")
    assert bending.params().thickness == pytest.approx(.00508)
    assert rolling._gap.value() == pytest.approx(.0254)
    bending.close()
    rolling.close()
    assert app is not None


def test_open_box_from_mesh_unfolds_with_the_user_marks():
    mesh, faces = _open_box()
    roles = plugin.Roles()
    roles.fixed = faces[0]
    roles.rips = {_edge(mesh, QVector3D(*a), QVector3D(*b)) for a, b in [
        ((0, 0, 0), (0, 0, H)), ((A, 0, 0), (A, 0, H)),
        ((A, A, 0), (A, A, H)), ((0, A, 0), (0, A, H))]}
    roles.bends = plugin.detect_bends(mesh, roles.fixed, roles.rips)
    params = plugin.U.Params(thickness=0.002, radius=0.003)
    pattern, model = plugin.build_pattern(roles, params)
    assert len(model.faces) == 5 and not pattern.unreached
    bd = plugin.U.bend_deduction(-math.pi / 2, params)
    xs = [p[0] for poly in pattern.polygons.values() for p in poly]
    assert math.isclose(max(xs) - min(xs), A + 2 * H - 2 * bd, abs_tol=1e-9)


def test_panel_lists_bends_and_highlights_selected_edge():
    app = QApplication.instance() or QApplication([])
    mesh, faces = _open_box()
    class Scene:
        selection = {faces[0]}
    scene = Scene()
    scene.mesh = mesh
    class Viewport:
        def update(self): pass
        def flash_status(self, *args): pass
    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    roles = plugin.Roles()
    panel = plugin.SheetMetalPanel(extension, roles)
    assert any(button.text() == "Reset marks" for button in panel.findChildren(QPushButton))
    assert panel.params().k_factor == 0.38
    panel._assign("fixed")
    panel._no_rips()
    panel._auto_detect()
    assert panel._table.rowCount() == 4
    assert panel._table.item(0, 1).text() == "-90.0°"
    panel._table.selectRow(0)
    assert roles.highlighted is panel._table_edges[0]
    assert roles.highlighted in mesh.edges
    highlighted = roles.highlighted
    panel.refresh()
    assert roles.highlighted is highlighted
    roles.rips = {_edge(mesh, QVector3D(*a), QVector3D(*b)) for a, b in [
        ((0, 0, 0), (0, 0, H)), ((A, 0, 0), (A, 0, H)),
        ((A, A, 0), (A, A, H)), ((0, A, 0), (0, A, H))]}
    scene.selection = {highlighted}
    panel._assign("rips")
    assert highlighted not in panel._table_edges
    assert roles.highlighted is None
    panel._clear()
    assert panel._table.rowCount() == 0
    assert roles.highlighted is None
    panel.close()
    assert app is not None


def test_closed_loops_show_suggestions_without_marking_rips(monkeypatch):
    app = QApplication.instance() or QApplication([])
    mesh, faces = _open_box()
    class Scene:
        selection = {faces[0]}
    scene = Scene()
    scene.mesh = mesh
    class Viewport:
        def update(self): pass
    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    roles = plugin.Roles()
    panel = plugin.SheetMetalPanel(extension, roles)
    panel._assign("fixed")
    panel._no_rips()
    panel._auto_detect()
    suggestions = list(roles.rip_suggestions)
    assert len(suggestions) == 4
    assert all(edge in mesh.edges for edge in suggestions)
    assert not roles.rips
    assert panel._log.toPlainText() == "Rips missing, see 3D view"
    assert panel._preview_layers is None and not panel._preview_scene.items()
    assert not panel._run.isEnabled()
    with monkeypatch.context() as patch:
        patch.setattr(panel, "_pattern_layers",
                      lambda *args: pytest.fail("No preview while rips are missing"))
        patch.setattr(QFileDialog, "getSaveFileName",
                      lambda *args: pytest.fail("No export while rips are missing"))
        panel.refresh()
        panel._export()
        assert panel._log.toPlainText() == "Rips missing, see 3D view"
        assert len(roles.rip_suggestions) == 4 and not panel._run.isEnabled()
    scene.selection = {suggestions[0]}
    panel._assign("rips")
    assert roles.rips == {suggestions[0]}
    assert not roles.rip_suggestions and not roles.bends_confirmed
    panel._auto_detect()
    assert len(roles.rip_suggestions) == 3
    assert panel._preview_layers is None and not panel._run.isEnabled()
    scene.selection = set(roles.rip_suggestions)
    panel._assign("rips")
    panel._auto_detect()
    assert not roles.rip_suggestions
    assert len(roles.rips) == 4
    assert panel._preview_layers is not None and panel._run.isEnabled()
    panel._clear()
    assert not roles.rip_suggestions
    panel.close()
    assert app is not None


@pytest.mark.parametrize("suggested, color", [
    (True, QColor(220, 30, 30)), (False, QColor(40, 170, 60))])
def test_rip_mark_colours(suggested, color):
    app = QApplication.instance() or QApplication([])
    mesh, _ = _open_box()
    edge = next(iter(mesh.edges))
    roles = plugin.Roles()
    roles.bends.add(edge)
    if suggested:
        roles.rip_suggestions = [edge]
    else:
        roles.rips.add(edge)
    class Viewport:
        def world_to_pixels(self, points):
            return [20, 80], [50, 50], [True, True]
    image = QImage(100, 100, QImage.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    plugin._overlay(roles)(Viewport(), painter)
    painter.end()
    assert image.pixelColor(50, 50) == color
    assert app is not None


def test_fixed_face_overlay_is_a_ten_pixel_green_dot():
    app = QApplication.instance() or QApplication([])
    _, faces = _open_box()
    roles = plugin.Roles()
    roles.fixed = faces[0]
    class Viewport:
        class Camera:
            perspective = False
            def forward(self): return QVector3D(0, 0, -1)
        camera = Camera()
        def world_to_pixels(self, points):
            return [20] * len(points), [20] * len(points), [True] * len(points)
    image = QImage(40, 40, QImage.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    plugin._overlay(roles)(Viewport(), painter)
    painter.end()
    assert image.pixelColor(20, 20) == QColor(40, 170, 60)
    assert image.pixelColor(5, 5) == QColor("white")
    assert image.pixelColor(14, 20) == QColor("white")
    assert image.pixelColor(26, 20) == QColor("white")
    assert app is not None


def test_growth_arrow_side_and_reversal_are_independent_of_face_normal():
    app = QApplication.instance() or QApplication([])
    mesh, faces = _open_box()
    class Scene:
        selection = {faces[0]}
    scene = Scene()
    scene.mesh = mesh
    class Viewport:
        def update(self): pass
    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    roles = plugin.Roles()
    panel = plugin.SheetMetalPanel(extension, roles)
    assert not panel._reverse_growth.isEnabled()
    panel._assign("fixed")
    assert panel._reverse_growth.isEnabled()
    original_normal = QVector3D(faces[0].normal())
    original = roles.growth_direction()
    before = panel.params()
    scene.selection = {e for e in mesh.edges if abs(e.a.z() - e.b.z()) > 0.01}
    panel._assign("rips")
    panel._auto_detect()
    before_pattern, _ = plugin.build_pattern(roles, before)
    before_cuts = list(panel._preview_layers[plugin.U.LAYER_CUT])
    bends, rips = set(roles.bends), set(roles.rips)
    panel._reverse_growth.click()
    assert roles.growth_direction() == -original
    assert panel.params().growth_sign == -before.growth_sign
    assert faces[0].normal() == original_normal
    after_pattern, _ = plugin.build_pattern(roles, panel.params())
    assert [b.angle for b in after_pattern.bends] == [b.angle for b in before_pattern.bends]
    assert [b.layer for b in after_pattern.bends] == [b.layer for b in before_pattern.bends]
    assert panel._preview_layers[plugin.U.LAYER_CUT] != before_cuts
    assert roles.bends == bends and roles.rips == rips
    assert (panel.params().thickness, panel.params().radius, panel.params().k_factor) == (
        before.thickness, before.radius, before.k_factor)
    faces[0].loop.reverse()
    assert faces[0].normal() == -original_normal
    assert roles.growth_direction() == -original
    assert panel.params().growth_sign == before.growth_sign
    panel._clear()
    assert roles.fixed is None and roles.growth_reference is None
    assert not panel._reverse_growth.isEnabled()
    panel.close()
    assert app is not None


def test_growth_arrow_overlay_projects_direction():
    app = QApplication.instance() or QApplication([])
    _, faces = _open_box()
    roles = plugin.Roles()
    roles.fixed = faces[0]
    class Viewport:
        def world_to_pixels(self, points):
            return ([40 + p[2] * 200 for p in points],
                    [40 for p in points], [True] * len(points))
    def paint():
        image = QImage(100, 100, QImage.Format_ARGB32)
        image.fill(QColor("white"))
        painter = QPainter(image)
        plugin._overlay(roles)(Viewport(), painter)
        painter.end()
        return image
    first = paint()
    assert first.pixelColor(20, 40) == QColor(160, 40, 190)
    roles.growth_reference = -roles.growth_reference
    second = paint()
    assert second.pixelColor(60, 40) == QColor(160, 40, 190)
    assert app is not None


def test_growth_arrow_shows_dot_or_cross_when_viewed_along_direction():
    app = QApplication.instance() or QApplication([])
    _, faces = _open_box()
    roles = plugin.Roles()
    roles.fixed = faces[0]
    class Camera:
        perspective = False
        def forward(self): return QVector3D(0, 0, -1)
    class Viewport:
        camera = Camera()
        def world_to_pixels(self, points):
            return [40] * len(points), [40] * len(points), [True] * len(points)
    def paint():
        image = QImage(100, 100, QImage.Format_ARGB32)
        image.fill(QColor("white"))
        painter = QPainter(image)
        plugin._overlay(roles)(Viewport(), painter)
        painter.end()
        return image
    away = paint()
    roles.growth_reference = -roles.growth_reference
    toward = paint()
    assert away.pixelColor(52, 22) == QColor(160, 40, 190)
    assert toward.pixelColor(52, 22) == QColor("white")
    assert toward.pixelColor(55, 25) == QColor(160, 40, 190)
    assert app is not None


@pytest.mark.parametrize("unit", ["mm", "m", "in"])
def test_export_declares_front_and_back_coloured_layers(tmp_path, monkeypatch, unit):
    app = QApplication.instance() or QApplication([])
    mesh, faces = _open_box()
    class Scene:
        selection = {faces[0]}
    scene = Scene()
    scene.mesh = mesh
    scene.units = {"length": unit, "precision": 2}
    class Viewport:
        def update(self): pass
        def flash_status(self, *args): pass
    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    roles = plugin.Roles()
    panel = plugin.SheetMetalPanel(extension, roles)
    panel._assign("fixed")
    scene.selection = {e for e in mesh.edges if abs(e.a.z() - e.b.z()) > 0.01}
    panel._assign("rips")
    panel._auto_detect()
    path = tmp_path / "pattern.dxf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *args: (str(path), "DXF"))
    messages = []
    monkeypatch.setattr(QMessageBox, "information",
                        lambda *args: messages.append(args) or QMessageBox.No)
    panel._export()
    assert len(messages) == 1
    assert messages[0][0] is panel and "Done!" in messages[0][2]
    assert "Reset marks?" in messages[0][2]
    assert messages[0][3] == QMessageBox.Yes | QMessageBox.No
    assert messages[0][4] == QMessageBox.No
    assert roles.fixed is faces[0] and roles.bends_confirmed and roles.rips_confirmed
    doc = ezdxf.readfile(path)
    assert doc.units == 4
    lines = list(doc.modelspace().query('LINE[layer=="CUT"]'))
    assert lines
    actual = (lines[0].dxf.start.x, lines[0].dxf.start.y,
              lines[0].dxf.end.x, lines[0].dxf.end.y)
    assert actual == pytest.approx(panel._preview_layers["CUT"][0], abs=1e-6)
    assert doc.layers.get("BEND_FRONT").dxf.color == 5
    assert doc.layers.get("BEND_BACK").dxf.color == 30
    assert "BEND_90" not in doc.layers and "BEND_FORM" not in doc.layers
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: ("", ""))
    panel._export()
    assert len(messages) == 1
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *args: (str(tmp_path / "missing" / "x.dxf"), "DXF"))
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args))
    panel._export()
    assert len(errors) == 1 and len(messages) == 1
    assert roles.fixed is faces[0] and roles.bends_confirmed
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(path), "DXF"))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: QMessageBox.Yes)
    before = panel.params()
    panel._export()
    assert roles.fixed is None and not roles.bends and not roles.rips
    assert not roles.bends_confirmed and not roles.rips_confirmed
    assert panel.params() == before
    panel.close()
    assert app is not None


def test_auto_detect_finds_internal_bends_except_rips_and_other_parts():
    mesh, faces = _open_box()
    corners = {_edge(mesh, QVector3D(*a), QVector3D(*b)) for a, b in [
        ((0, 0, 0), (0, 0, H)), ((A, 0, 0), (A, 0, H)),
        ((A, A, 0), (A, A, H)), ((0, A, 0), (0, A, H))]}
    other = mesh.add_face([QVector3D(1, 0, 0), QVector3D(2, 0, 0),
                           QVector3D(2, 1, 0), QVector3D(1, 1, 0)])
    bends = plugin.detect_bends(mesh, faces[0], corners)
    assert len(bends) == 4
    assert not bends & corners
    assert all(len(e.faces) == 2 and other not in e.faces for e in bends)
    assert len(plugin.detect_bends(mesh, faces[0], set())) == 8


def test_auto_detect_does_not_mark_coplanar_edges():
    mesh = Mesh()
    a = mesh.add_face([QVector3D(0, 0, 0), QVector3D(1, 0, 0),
                       QVector3D(1, 1, 0), QVector3D(0, 1, 0)])
    mesh.add_face([QVector3D(1, 0, 0), QVector3D(2, 0, 0),
                   QVector3D(2, 1, 0), QVector3D(1, 1, 0)])
    assert plugin.detect_bends(mesh, a, set()) == set()


def test_empty_explicit_bend_selection_does_not_enable_automatic_bends():
    mesh, faces = _open_box()
    roles = plugin.Roles()
    roles.fixed = faces[0]
    pattern, model = plugin.build_pattern(roles, plugin.U.Params())
    assert model.bends == []
    assert not pattern.bends
    assert len(pattern.unreached) == 4
    assert len(plugin.detect_bends(mesh, faces[0], set())) == 8


def test_auto_detect_allows_a_flat_part_without_bends():
    app = QApplication.instance() or QApplication([])
    mesh = Mesh()
    face = mesh.add_face([QVector3D(0, 0, 0), QVector3D(1, 0, 0),
                          QVector3D(1, 1, 0), QVector3D(0, 1, 0)])
    class Scene:
        selection = {face}
    scene = Scene()
    scene.mesh = mesh
    class Viewport:
        def update(self): pass
    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    roles = plugin.Roles()
    panel = plugin.SheetMetalPanel(extension, roles)
    panel._assign("fixed")
    panel._no_rips()
    panel._auto_detect()
    assert roles.bends_confirmed and not roles.bends
    assert panel._run.isEnabled()
    assert "No bend edges detected" in panel._log.toPlainText()
    panel.close()
    assert app is not None


def test_panel_requires_order_and_rip_changes_reset_bends():
    app = QApplication.instance() or QApplication([])
    mesh, faces = _open_box()
    class Scene:
        selection = {faces[0]}
    scene = Scene()
    scene.mesh = mesh
    class Viewport:
        def update(self): pass
    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    roles = plugin.Roles()
    panel = plugin.SheetMetalPanel(extension, roles)
    assert not panel._rip_button.isEnabled()
    assert not panel._auto_button.isEnabled()
    assert not panel._run.isEnabled()
    panel._auto_detect()
    assert not roles.bends_confirmed
    panel._assign("fixed")
    assert panel._rip_button.isEnabled()
    assert not panel._auto_button.isEnabled()
    panel._assign("rips")  # a selected face is not a rip
    assert not roles.rips_confirmed
    panel._no_rips_button.click()
    assert roles.rips_confirmed and panel._auto_button.isEnabled()
    assert not panel._run.isEnabled()
    selected_bend = next(iter(plugin.detect_bends(mesh, faces[0], set())))
    scene.selection = {selected_bend}
    panel._bend_button.click()
    assert roles.bends == {selected_bend}
    assert panel._run.isEnabled()
    panel._auto_button.click()
    assert len(roles.bends) == 8
    assert not panel._run.isEnabled()
    assert panel._log.toPlainText() == "Rips missing, see 3D view"
    scene.selection = {next(iter(roles.bends))}
    panel._rip_button.click()
    assert not roles.bends and not roles.bends_confirmed
    assert not panel._run.isEnabled()
    panel._auto_button.click()
    assert len(roles.bends) == 7
    assert not roles.bends & roles.rips
    scene.selection = {faces[1]}
    panel._assign("fixed")
    assert not roles.rips_confirmed and not roles.bends_confirmed
    assert not panel._auto_button.isEnabled()
    panel.close()
    assert app is not None


def test_relief_preview_export_and_invalid_dimensions(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    mesh, faces = _open_box()
    class Scene:
        selection = {faces[0]}
    scene = Scene()
    scene.mesh = mesh
    class Viewport:
        def update(self): pass
        def flash_status(self, *args): pass
    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    roles = plugin.Roles()
    panel = plugin.SheetMetalPanel(extension, roles)
    panel._assign("fixed")
    scene.selection = {e for e in mesh.edges if abs(e.a.z() - e.b.z()) > 0.01}
    panel._assign("rips")
    panel._auto_detect()
    assert panel._corner_choice.count() == 4
    assert roles.corner is not None
    original = panel._preview_layers[plugin.U.LAYER_CUT]
    panel._relief_enabled.setChecked(True)
    for kind in ("square", "round", "obround", "constant"):
        panel._relief_kind.setCurrentIndex(panel._relief_kind.findData(kind))
        assert panel._run.isEnabled(), (kind, panel._log.toPlainText())
        assert panel._preview_layers[plugin.U.LAYER_CUT] != original
        assert not roles.corner_invalid
    assert panel._relief_width.value() == panel._t.value()
    panel._reverse_growth.click()
    assert not panel._run.isEnabled()
    assert "splits a bend" in panel._log.toPlainText().lower()
    panel._relief_width.setValue(.004)
    assert panel._run.isEnabled(), panel._log.toPlainText()
    panel._reverse_growth.click()
    panel._relief_kind.setCurrentIndex(panel._relief_kind.findData("obround"))
    panel._relief_length.setValue(.002)
    assert not panel._run.isEnabled()
    assert roles.corner_invalid
    assert "length" in panel._log.toPlainText().lower()
    panel._relief_length.setValue(.012)
    assert panel._run.isEnabled() and not roles.corner_invalid
    panel._relief_length.setValue(.2)
    assert not panel._run.isEnabled()
    assert "too large" in panel._log.toPlainText().lower()
    attempts = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *args: attempts.append(args) or ("", ""))
    panel._export()
    assert not attempts and roles.corner_invalid
    panel._relief_length.setValue(.012)
    expected = panel._preview_layers
    path = tmp_path / "relief.dxf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *args: (str(path), "DXF"))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    panel._export()
    doc = ezdxf.readfile(path)
    assert doc.units == 4
    actual = [(e.dxf.start.x, e.dxf.start.y, e.dxf.end.x, e.dxf.end.y)
              for e in doc.modelspace().query('LINE[layer=="CUT"]')]
    assert len(actual) == len(expected[plugin.U.LAYER_CUT])
    for actual_line, preview_line in zip(actual, expected[plugin.U.LAYER_CUT]):
        assert all(math.isclose(a, b, abs_tol=1e-6)
                   for a, b in zip(actual_line, preview_line))
    actual_arcs = [(e.dxf.center.x, e.dxf.center.y, e.dxf.radius,
                    e.dxf.start_angle, e.dxf.end_angle)
                   for e in doc.modelspace().query('ARC[layer=="CUT"]')]
    assert actual_arcs
    expected_arcs = expected["CUT_ARCS"]
    assert len(actual_arcs) == len(expected_arcs)
    for actual_arc, (cx, cy, radius, start, sweep) in zip(actual_arcs, expected_arcs):
        assert actual_arc == pytest.approx((cx, cy, radius, math.degrees(start) % 360,
                                           math.degrees(start + sweep) % 360), abs=1e-7)
    paths = [item.path() for item in panel._preview_scene.items() if hasattr(item, "path")]
    assert len(paths) == len(expected_arcs)
    for arc in expected_arcs:
        start, end = (plugin.relief._point_on_arc(arc, fraction) for fraction in (0, 1))
        assert any(math.dist((p.pointAtPercent(0).x(), -p.pointAtPercent(0).y()), start) < 1e-6
                   and math.dist((p.pointAtPercent(1).x(), -p.pointAtPercent(1).y()), end) < 1e-6
                   for p in paths)
    endpoints = [p for line in actual for p in (line[:2], line[2:])]
    for cx, cy, radius, start, end in actual_arcs:
        for angle in (start, end):
            endpoints.append((cx + radius * math.cos(math.radians(angle)),
                              cy + radius * math.sin(math.radians(angle))))
    for i, point in enumerate(endpoints):
        assert sum(math.dist(point, other) < 1e-6
                   for j, other in enumerate(endpoints) if i != j) == 1
    panel._relief_kind.setCurrentIndex(panel._relief_kind.findData("round"))
    assert panel._run.isEnabled(), panel._log.toPlainText()
    panel._export()
    assert len(ezdxf.readfile(path).modelspace().query('ARC[layer=="CUT"]')) > 0
    assert all(arc[2] == 4 for arc in panel._preview_layers["CUT_ARCS"])
    panel._relief_kind.setCurrentIndex(panel._relief_kind.findData("obround"))
    assert panel._run.isEnabled(), panel._log.toPlainText()
    panel._corner_choice.setCurrentIndex(1)
    assert not panel._relief_enabled.isChecked()
    panel._relief_enabled.setChecked(True)
    assert panel._run.isEnabled(), panel._log.toPlainText()
    assert len(roles.reliefs) == 2
    assert len(panel._preview_layers["CUT_ARCS"]) > len(expected_arcs)
    panel._relief_kind.setCurrentIndex(panel._relief_kind.findData("square"))
    assert panel._run.isEnabled(), panel._log.toPlainText()
    assert panel._preview_layers["CUT_ARCS"]
    panel._relief_kind.setCurrentIndex(panel._relief_kind.findData("obround"))
    assert panel._run.isEnabled(), panel._log.toPlainText()
    original_corner = panel._corners[1]
    panel._corners[1] = (original_corner[0], panel._corners[0][1])
    panel._update_preview()
    assert not panel._run.isEnabled() and roles.corner_invalid
    assert "overlap" in panel._log.toPlainText().lower()
    panel._corners[1] = original_corner
    panel._update_preview()
    assert panel._run.isEnabled()
    panel._corner_choice.setCurrentIndex(0)
    assert panel._relief_enabled.isChecked()
    panel._relief_enabled.setChecked(False)
    assert len(roles.reliefs) == 1
    panel._corner_choice.setCurrentIndex(1)
    panel._relief_enabled.setChecked(False)
    assert not roles.reliefs
    assert panel._preview_layers[plugin.U.LAYER_CUT] == original
    panel.close()
    assert app is not None


def test_relief_rejects_open_and_crossing_contours():
    import pytest
    relief = plugin.relief
    with pytest.raises(ValueError, match="open"):
        relief.contour_path([(0, 0, 1, 0), (1, 0, 1, 1)])
    with pytest.raises(ValueError, match="crossing"):
        relief.contour_path([(0, 0, 2, 2), (2, 2, 0, 2),
                             (0, 2, 2, 0), (2, 0, 0, 0)])


def test_relief_shapes_use_requested_dimensions():
    import pytest
    relief = plugin.relief
    for kind, width, length, expected in (
            ("square", 8, 8, (8 * math.sqrt(2), 8 * math.sqrt(2))),
            ("round", 4, 4, (8, 8)),
            ("obround", 5, 12, (12, 5)),
            ("constant", 2, 6, (18, 2))):
        bounds = relief.shape_path(kind, (0, 0), (1, 0), width, length).boundingRect()
        assert math.isclose(bounds.width(), expected[0], abs_tol=1e-8)
        assert math.isclose(bounds.height(), expected[1], abs_tol=1e-8)
    with pytest.raises(ValueError, match="length"):
        relief.shape_path("obround", (0, 0), (1, 0), 5, 2)


def _rect_layers():
    return {"CUT": [(0, 0, 10, 0), (10, 0, 10, 10),
                    (10, 10, 0, 10), (0, 10, 0, 0)],
            "CUT_ARCS": [], "BEND_FRONT": [(0, 0, 10, 0)],
            "BEND_BACK": []}


def test_bend_lines_are_clipped_to_cut_contour():
    layers = _rect_layers()
    layers["BEND_FRONT"] = [(-1, 5, 11, 5), (-5, 0, 15, 0)]
    layers["BEND_BACK"] = [(5, 12, 5, -2)]
    result = plugin.relief.trim_bends_to_contour(layers)
    assert result["CUT"] == layers["CUT"]
    assert result["BEND_FRONT"][0] == pytest.approx((0, 5, 10, 5))
    assert result["BEND_FRONT"][1] == pytest.approx((0, 0, 10, 0))
    assert result["BEND_BACK"][0] == pytest.approx((5, 10, 5, 0))


def test_bend_clipping_rejects_an_invalid_cut_contour():
    layers = _rect_layers()
    layers["CUT"].pop()
    with pytest.raises(ValueError, match="open"):
        plugin.relief.trim_bends_to_contour(layers)


def test_bend_crossing_concave_contour_is_split():
    layers = {"CUT": [(0, 0, 10, 0), (10, 0, 10, 10), (10, 10, 7, 10),
                      (7, 10, 7, 3), (7, 3, 3, 3), (3, 3, 3, 10),
                      (3, 10, 0, 10), (0, 10, 0, 0)],
              "BEND_FRONT": [(-1, 5, 11, 5)], "BEND_BACK": []}
    result = plugin.relief.trim_bends_to_contour(layers)
    assert len(result["BEND_FRONT"]) == 2
    assert result["BEND_FRONT"][0] == pytest.approx((0, 5, 3, 5))
    assert result["BEND_FRONT"][1] == pytest.approx((7, 5, 10, 5))


def _junction_pattern():
    points = [(-5, -5), (0, 0), (2, 2), (0, 2), (2, 0), (8, 0),
              (10, 2), (8, 2), (10, 0), (15, -5), (15, 10), (-5, 10)]
    layers = {"CUT": [(*a, *b) for a, b in zip(points, points[1:] + points[:1])],
              "BEND_FRONT": [(1, 0, 1, 8), (9, 0, 9, 8)], "BEND_BACK": []}
    xy = [(1, 1), (-1, 7), (0, 8), (1, 8), (2, 8), (3, 7),
          (0, 0), (0, 0), (0, 0), (0, 0),
          (9, 1), (7, 7), (8, 8), (9, 8), (10, 8), (11, 7)]
    pattern = plugin.U.Pattern()
    pattern.loops = {j * 4 + i: [base, base + i + 1, base + i + 2]
                     for j, base in enumerate((0, 10)) for i in range(4)}
    pattern.polygons = {
        fi: [(xy[v][0] / 1000, xy[v][1] / 1000) for v in loop]
        for fi, loop in pattern.loops.items()}
    pattern.bends = [SimpleNamespace(edge=(base, base + i), angle=1)
                     for base in (0, 10) for i in (2, 3, 4)]
    pattern.layers = lambda scale: {key: list(value) for key, value in layers.items()}
    return pattern, layers


def test_junction_candidates_from_real_mesh_are_unique():
    mesh = Mesh()
    vertices = [(-.1, 0, 0), (.1, 0, 0), (0, 0, .1),
                (-.02, .04, .08), (-.04, .07, .07), (-.08, .09, .06),
                (.02, .04, .08), (.04, .07, .07), (.08, .09, .06)]
    loops = [[0, 1, 2], [0, 2, 3], [0, 3, 4], [0, 4, 5],
             [1, 6, 2], [1, 7, 6], [1, 8, 7]]
    faces = [mesh.add_face([QVector3D(*vertices[i]) for i in loop]) for loop in loops]
    for face in (faces[0], faces[-1]):
        roles = plugin.Roles()
        roles.fixed = face
        roles.bends = plugin.detect_bends(mesh, face, set())
        pattern, model = plugin.build_pattern(roles, plugin.U.Params())
        corners = plugin.relief.junction_candidates(pattern)
        assert len(corners) == 2
        positions = [model.vertex_objs[vertex].position for _, vertex, *_ in corners]
        assert all(any((position - QVector3D(*vertices[i])).length() < 1e-8
                       for position in positions) for i in (0, 1))


def test_junction_reliefs_validate_and_clip_together():
    pattern, layers = _junction_pattern()
    relief = plugin.relief
    corners = relief.junction_candidates(pattern)
    assert {corner[1] for corner in corners} == {0, 10}
    assert len(corners) == 2
    with pytest.raises(ValueError, match="crossing"):
        relief.apply_junction_reliefs(layers, pattern, [((1, 1), 2)])
    result = relief.apply_junction_reliefs(
        layers, pattern, [((1, 1), 2), ((9, 1), 2)])
    relief.contour_path(result["CUT"] + relief._arc_segments(result["CUT_ARCS"]))
    assert result["BEND_FRONT"][0] == pytest.approx((1, 3, 1, 8))
    assert result["BEND_FRONT"][1] == pytest.approx((9, 3, 9, 8))
    with pytest.raises(ValueError, match="overlap"):
        relief.apply_junction_reliefs(layers, pattern, [((1, 1), 5), ((9, 1), 5)])
    with pytest.raises(ValueError, match="radius"):
        relief.apply_junction_reliefs(layers, pattern, [((1, 1), 0)])

    pattern.polygons = {0: [(.0006, .0005), (.0014, .0005), (.001, .008)]}
    with pytest.raises(ValueError, match="excludes part"):
        relief.apply_junction_reliefs(layers, pattern, [((1, 1), .2), ((9, 1), 2)])
    pattern.polygons = {}
    layers["BEND_FRONT"] = [(-4, 1, 14, 1)]
    with pytest.raises(ValueError, match="splits a bend"):
        relief.apply_junction_reliefs(layers, pattern, [((1, 1), 2), ((9, 1), 2)])


def test_junction_panel_allows_two_reliefs_before_export(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    pattern, _ = _junction_pattern()
    mesh = Mesh()
    face = mesh.add_face([QVector3D(0, 0, 0), QVector3D(.1, 0, 0),
                          QVector3D(0, .1, 0)])
    monkeypatch.setattr(mesh, "find_edge", lambda a, b: mesh.edges[0])
    model = SimpleNamespace(vertex_objs=[object() for _ in range(16)],
                            face_objs=[face] * len(pattern.loops))
    monkeypatch.setattr(plugin, "build_pattern", lambda *args: (pattern, model))

    class Scene:
        selection = {face}
    scene = Scene()
    scene.mesh = mesh

    class Viewport:
        def update(self): pass
        def flash_status(self, *args): pass

    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    roles = plugin.Roles()
    roles.fixed = face
    roles.rips_confirmed = roles.bends_confirmed = True
    panel = plugin.SheetMetalPanel(extension, roles)
    assert len(panel._junction_keys) == 2
    assert not panel._run.isEnabled()
    for i, (key, _) in enumerate(panel._corners):
        panel._corner_choice.setCurrentIndex(i)
        assert roles.corner is key[1]
        assert panel._relief_kind.currentData() == "round"
        assert not panel._relief_kind.isEnabled()
        assert not panel._relief_offset.isEnabled()
        panel._relief_width.setValue(.002)
        panel._relief_enabled.setChecked(True)
        assert panel._run.isEnabled() == (i == 1)
    expected = panel._preview_layers
    assert expected and len(expected["CUT_ARCS"]) > 0
    path = tmp_path / "junctions.dxf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(path), "DXF"))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: QMessageBox.No)
    panel._export()
    doc = ezdxf.readfile(path)
    assert len(doc.modelspace().query('LINE[layer=="CUT"]')) == len(expected["CUT"])
    arcs = list(doc.modelspace().query('ARC[layer=="CUT"]'))
    assert len(arcs) == len(expected["CUT_ARCS"])
    for actual, (x, y, radius, start, sweep) in zip(arcs, expected["CUT_ARCS"]):
        assert (actual.dxf.center.x, actual.dxf.center.y, actual.dxf.radius,
                actual.dxf.start_angle, actual.dxf.end_angle) == pytest.approx(
                    (x, y, radius, math.degrees(start) % 360,
                     math.degrees(start + sweep) % 360))
    panel._relief_width.setValue(.02)
    assert not panel._run.isEnabled()
    assert "too large" in panel._log.toPlainText().lower()
    panel.close()
    assert app is not None


def test_notched_flange_bend_is_trimmed_in_preview_and_export(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    mesh = Mesh()
    face = mesh.add_face([QVector3D(*p) for p in [
        (0, 0, 0), (.01, 0, 0), (.01, -.003, 0), (0, -.003, 0),
        (0, -.01, 0), (.05, -.01, 0), (.05, .11, 0), (0, .11, 0),
        (0, .103, 0), (.01, .103, 0), (.01, .1, 0), (0, .1, 0)]])
    mesh.add_face([QVector3D(*p) for p in [
        (0, 0, 0), (0, .1, 0), (-.04, .08, .03), (-.04, .02, .03)]])
    class Scene:
        selection = {face}
    scene = Scene()
    scene.mesh = mesh
    class Viewport:
        def update(self): pass
        def flash_status(self, *args): pass
    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    roles = plugin.Roles()
    panel = plugin.SheetMetalPanel(extension, roles)
    panel._assign("fixed")
    panel._no_rips()
    panel._t.setValue(.003)
    panel._r.setValue(.0032)
    panel._k.setValue(.3)
    panel._auto_detect()
    pattern, _ = plugin.build_pattern(roles, panel.params())
    raw = pattern.layers(1000)
    layer = next(name for name in (plugin.U.LAYER_BEND_FRONT, plugin.U.LAYER_BEND_BACK)
                 if raw[name])
    original = raw[layer][0]
    if panel._preview_layers[layer][0] == pytest.approx(original):
        panel._reverse_growth.click()
        pattern, _ = plugin.build_pattern(roles, panel.params())
        raw = pattern.layers(1000)
        original = raw[layer][0]
    preview = panel._preview_layers[layer][0]
    assert preview[1] < original[1] - .1
    assert preview[3] > original[3] + .1
    assert panel._preview_layers["CUT"] == raw["CUT"]
    path = tmp_path / "notched.dxf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(path), ""))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    panel._export()
    import ezdxf
    lines = ezdxf.readfile(path).modelspace().query(f'LINE[layer=="{layer}"]')
    assert len(lines) == 1
    line = lines[0].dxf
    assert (line.start.x, line.start.y, line.end.x, line.end.y) == pytest.approx(preview)
    panel.close()
    assert app is not None


@pytest.mark.parametrize("kind,width,length,expected_radius", [
    ("round", 2, 2, 2), ("obround", 2, 6, 1),
    ("obround", 4, 4, 2),
])
def test_rounded_relief_has_exact_connected_arcs(kind, width, length, expected_radius):
    relief = plugin.relief
    layers = relief.apply_rounded_relief(
        _rect_layers(), kind, (0, 0), (1, 0), width, length, 0)
    assert layers["CUT_ARCS"]
    assert len(layers["CUT_ARCS"]) == 1
    assert len(layers["CUT"]) == (5 if kind == "obround" and length > width else 4)
    assert all(arc[2] == expected_radius for arc in layers["CUT_ARCS"])
    endpoints = [p for line in layers["CUT"] for p in (line[:2], line[2:])]
    endpoints += [relief._point_on_arc(arc, fraction)
                  for arc in layers["CUT_ARCS"] for fraction in (0, 1)]
    for i, point in enumerate(endpoints):
        assert sum(math.dist(point, other) < 1e-7
                   for j, other in enumerate(endpoints) if i != j) == 1
    assert layers["BEND_FRONT"][0][0] == pytest.approx(
        2 if kind == "round" or length == width else 3)
    relief.contour_path(layers["CUT"] + relief._arc_segments(layers["CUT_ARCS"]))


def test_rounded_relief_handles_wraparound_and_tangent_bends():
    relief = plugin.relief
    layers = _rect_layers()
    layers["BEND_FRONT"] = [(0, 2, 10, 2)]
    result = relief.apply_rounded_relief(
        layers, "round", (0, 0), (1, 0), 2, 2, 0)
    assert len(result["BEND_FRONT"]) == 1
    assert result["BEND_FRONT"][0] == pytest.approx((0, 2, 10, 2))
    arc = (0, 0, 2, math.radians(350), math.radians(20))
    assert relief._arc_fraction(arc, (2, 0)) == pytest.approx(0.5)
    assert relief._arc_fraction(arc, (-2, 0)) is None
    result = relief.apply_rounded_relief(
        _rect_layers(), "round", (0, 5), (1, 0), 2, 2, 0)
    assert any(math.degrees(start) % 360 > math.degrees(start + sweep) % 360
               for _, _, _, start, sweep in result["CUT_ARCS"])


def test_rounded_relief_rejects_split_bends_and_enclosed_holes():
    relief = plugin.relief
    layers = _rect_layers()
    layers["BEND_FRONT"] = [(0, 1, 10, 1)]
    with pytest.raises(ValueError, match="splits a bend"):
        relief.apply_rounded_relief(layers, "round", (5, 1), (1, 0), 2, 2, 0)
    with pytest.raises(ValueError, match="enclosed hole"):
        relief.apply_rounded_relief(_rect_layers(), "round", (5, 5), (1, 0), 2, 2, 0)


def test_rounded_relief_trims_bends_to_original_contour():
    layers = _rect_layers()
    layers["BEND_FRONT"] = [(-1, 5, 11, 5)]
    result = plugin.relief.apply_rounded_relief(
        layers, "round", (0, 0), (1, 0), 2, 2, 0)
    assert len(result["BEND_FRONT"]) == 1
    assert result["BEND_FRONT"][0] == pytest.approx((0, 5, 10, 5))


def _face_with_holes():
    mesh = Mesh()
    face = mesh.add_face([QVector3D(0, 0, 0), QVector3D(.1, 0, 0),
                          QVector3D(.1, .1, 0), QVector3D(0, .1, 0)])
    circle = [QVector3D(.03 + .005 * math.cos(2 * math.pi * i / 16),
                        .03 + .005 * math.sin(2 * math.pi * i / 16), 0)
              for i in range(16)]
    mesh.add_hole(face, circle)
    mesh.tag_curve(circle)
    right = [QVector3D(.077 + .004 * math.cos(-math.pi / 2 + math.pi * i / 8),
                       .03 + .004 * math.sin(-math.pi / 2 + math.pi * i / 8), 0)
             for i in range(9)]
    left = [QVector3D(.063 + .004 * math.cos(math.pi / 2 + math.pi * i / 8),
                      .03 + .004 * math.sin(math.pi / 2 + math.pi * i / 8), 0)
            for i in range(9)]
    mesh.add_hole(face, right + left)
    mesh.tag_curve(right, closed=False)
    mesh.tag_curve(left, closed=False)
    polygon = [QVector3D(.04, .06, 0), QVector3D(.05, .06, 0),
               QVector3D(.05, .07, 0), QVector3D(.04, .07, 0)]
    mesh.add_hole(face, polygon)
    mesh.tag_curve(polygon, polygon=True)
    return mesh, face


def test_holes_export_as_circle_arcs_and_polygon(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    mesh, face = _face_with_holes()
    class Scene:
        selection = {face}
    scene = Scene()
    scene.mesh = mesh
    class Viewport:
        def update(self): pass
        def flash_status(self, *args): pass
    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    panel = plugin.SheetMetalPanel(extension, plugin.Roles())
    panel._assign("fixed")
    panel._no_rips()
    panel._auto_detect()
    assert panel._run.isEnabled(), panel._log.toPlainText()
    layers = panel._preview_layers
    assert len(layers["CUT_CIRCLES"]) == 1
    assert layers["CUT_CIRCLES"][0] == pytest.approx((30, 30, 5), abs=1e-4)
    assert len(layers["CUT_ARCS"]) == 2
    assert all(arc[2] == pytest.approx(4, abs=1e-4) for arc in layers["CUT_ARCS"])
    assert len(layers["CUT"]) == 10
    assert "reconstructed" in layers["HOLE_WARNINGS"][0]
    line_ends = [p for line in layers["CUT"] for p in (line[:2], line[2:])]
    for arc in layers["CUT_ARCS"]:
        for fraction in (0, 1):
            point = plugin.relief._point_on_arc(arc, fraction)
            assert min(math.dist(point, other) for other in line_ends) < 1e-7
    path = tmp_path / "holes.dxf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(path), "DXF"))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    panel._export()
    model = ezdxf.readfile(path).modelspace()
    assert len(model.query('CIRCLE[layer=="CUT"]')) == 1
    assert len(model.query('ARC[layer=="CUT"]')) == 2
    assert len(model.query('LINE[layer=="CUT"]')) == 10
    panel.close()
    assert app is not None


def test_distorted_identified_circle_falls_back_to_segments_with_warning():
    mesh, face = _face_with_holes()
    loop = face.hole_loops[0]
    mesh.place_vertex(loop[2], loop[2].position + QVector3D(.001, 0, 0))
    roles = plugin.Roles()
    roles.fixed = face
    pattern, model = plugin.build_pattern(roles, plugin.U.Params())
    lines, arcs, circles, _, warnings = plugin.holes.build(pattern, model)
    assert len(circles) == 0 and len(arcs) == 2
    assert len(lines) == 22
    assert any("segments" in warning for warning in warnings)


def test_reversed_slot_loop_keeps_closed_arc_and_line_connections():
    mesh, face = _face_with_holes()
    face.hole_loops[1].reverse()
    roles = plugin.Roles()
    roles.fixed = face
    pattern, model = plugin.build_pattern(roles, plugin.U.Params())
    lines, arcs, circles, _, warnings = plugin.holes.build(pattern, model)
    assert len(arcs) == 2 and len(circles) == 1
    assert not any("segments" in warning for warning in warnings)
    endpoints = [p for line in lines for p in (line[:2], line[2:])]
    for arc in arcs:
        for t in (0, 1):
            point = plugin.relief._point_on_arc(arc, t)
            assert min(math.dist(point, other) for other in endpoints) < 1e-7


def test_hole_on_unfolded_wall_keeps_shape_and_follows_bend_deduction():
    mesh, faces = _open_box()
    ring = [QVector3D(.05 + .005 * math.cos(2 * math.pi * i / 16), 0,
                      .02 + .005 * math.sin(2 * math.pi * i / 16))
            for i in range(16)]
    mesh.add_hole(faces[1], ring)
    mesh.tag_curve(ring)
    roles = plugin.Roles()
    roles.fixed = faces[0]
    roles.rips = {_edge(mesh, QVector3D(*a), QVector3D(*b)) for a, b in [
        ((0, 0, 0), (0, 0, H)), ((A, 0, 0), (A, 0, H)),
        ((A, A, 0), (A, A, H)), ((0, A, 0), (0, A, H))]}
    roles.bends = plugin.detect_bends(mesh, roles.fixed, roles.rips)
    positions = []
    for sign in (1, -1):
        pattern, model = plugin.build_pattern(roles, plugin.U.Params(growth_sign=sign))
        lines, arcs, circles, _, warnings = plugin.holes.build(pattern, model)
        assert not lines and not arcs and len(circles) == 1
        assert "reconstructed" in warnings[0]
        assert circles[0][2] == pytest.approx(5, abs=1e-4)
        positions.append(circles[0][:2])
    assert math.dist(*positions) == pytest.approx(
        1000 * 2 * plugin.U.Params().thickness,
        abs=1e-4)


def test_outer_bend_with_notched_flange_and_hole_has_valid_cut_contour():
    mesh = Mesh()
    face = mesh.add_face([QVector3D(*p) for p in [
        (0, 0, 0), (.01, 0, 0), (.01, -.003, 0), (0, -.003, 0),
        (0, -.01, 0), (.05, -.01, 0), (.05, .11, 0), (0, .11, 0),
        (0, .103, 0), (.01, .103, 0), (.01, .1, 0), (0, .1, 0)]])
    mesh.add_face([QVector3D(*p) for p in [
        (0, 0, 0), (0, .1, 0), (-.04, .08, .03), (-.04, .02, .03)]])
    mesh.add_hole(face, [QVector3D(.02, .04, 0), QVector3D(.03, .04, 0),
                         QVector3D(.03, .05, 0), QVector3D(.02, .05, 0)])
    roles = plugin.Roles()
    roles.fixed = face
    roles.bends = plugin.detect_bends(mesh, face, set())
    params = plugin.U.Params(thickness=.003, radius=.0032,
                             k_factor=.3, growth_sign=-1)
    pattern, model = plugin.build_pattern(roles, params)
    assert len(pattern.bends) == 1 and not pattern.warnings
    layers = pattern.layers(1000)
    layers["CUT_ARCS"] = []
    _, _, _, boundaries, _ = plugin.holes.build(pattern, model)
    plugin.holes.validate(boundaries, layers)
    assert len(roles.bends) == 1


def test_invalid_curve_warning_is_visible_and_exported_as_lines(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    mesh, face = _face_with_holes()
    vertex = face.hole_loops[0][2]
    mesh.place_vertex(vertex, vertex.position + QVector3D(.001, 0, 0))
    class Scene:
        selection = {face}
    scene = Scene()
    scene.mesh = mesh
    class Viewport:
        def update(self): pass
        def flash_status(self, *args): pass
    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    panel = plugin.SheetMetalPanel(extension, plugin.Roles())
    panel._assign("fixed")
    panel._no_rips()
    panel._auto_detect()
    assert panel._run.isEnabled()
    assert "segments" in panel._log.toPlainText()
    path = tmp_path / "fallback.dxf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(path), "DXF"))
    messages = []
    monkeypatch.setattr(QMessageBox, "information", lambda *args: messages.append(args[2]))
    panel._export()
    assert "Warnings:" in messages[0] and "segments" in messages[0]
    model = ezdxf.readfile(path).modelspace()
    assert len(model.query('CIRCLE[layer=="CUT"]')) == 0
    assert len(model.query('LINE[layer=="CUT"]')) == 26
    panel.close()
    assert app is not None


def test_hole_intersecting_bend_or_cut_is_rejected():
    mesh, face = _face_with_holes()
    roles = plugin.Roles()
    roles.fixed = face
    pattern, model = plugin.build_pattern(roles, plugin.U.Params())
    _, _, _, boundaries, _ = plugin.holes.build(pattern, model)
    layers = pattern.layers(1000)
    layers["CUT_ARCS"] = []
    layers["BEND_FRONT"] = [(20, 30, 40, 30)]
    with pytest.raises(ValueError, match="bend line"):
        plugin.holes.validate(boundaries, layers)
    layers["BEND_FRONT"] = []
    layers["CUT"] = [(0, 0, 28, 0), (28, 0, 28, 100),
                     (28, 100, 0, 100), (0, 100, 0, 0)]
    with pytest.raises(ValueError, match="cut contour"):
        plugin.holes.validate(boundaries, layers)


def test_hole_intersecting_corner_relief_is_rejected():
    mesh = Mesh()
    face = mesh.add_face([QVector3D(0, 0, 0), QVector3D(.01, 0, 0),
                          QVector3D(.01, .01, 0), QVector3D(0, .01, 0)])
    ring = [QVector3D(.001 + .0005 * math.cos(2 * math.pi * i / 16),
                      .001 + .0005 * math.sin(2 * math.pi * i / 16), 0)
            for i in range(16)]
    mesh.add_hole(face, ring)
    mesh.tag_curve(ring)
    roles = plugin.Roles()
    roles.fixed = face
    pattern, model = plugin.build_pattern(roles, plugin.U.Params())
    _, _, _, boundaries, _ = plugin.holes.build(pattern, model)
    layers = pattern.layers(1000)
    layers["CUT_ARCS"] = []
    plugin.holes.validate(boundaries, layers)
    layers = plugin.relief.apply_rounded_relief(
        layers, "round", (0, 0), (1, 0), 2, 2, 0)
    with pytest.raises(ValueError, match="corner relief"):
        plugin.holes.validate(boundaries, layers)


def test_nonplanar_hole_is_rejected():
    mesh, face = _face_with_holes()
    vertex = face.hole_loops[0][2]
    mesh.place_vertex(vertex, vertex.position + QVector3D(0, 0, .001))
    roles = plugin.Roles()
    roles.fixed = face
    with pytest.raises(ValueError, match="not in the plane"):
        plugin.build_pattern(roles, plugin.U.Params())


def test_invalid_hole_is_marked_in_3d_and_blocks_export():
    app = QApplication.instance() or QApplication([])
    mesh, face = _face_with_holes()
    for vertex in face.hole_loops[0]:
        mesh.place_vertex(vertex, vertex.position + QVector3D(.07, 0, 0))
    class Scene:
        selection = {face}
    scene = Scene()
    scene.mesh = mesh
    class Viewport:
        class Camera:
            perspective = False
            def forward(self): return QVector3D(0, 0, -1)
        camera = Camera()
        def update(self): pass
        def world_to_pixels(self, points):
            return ([1000 * p[0] for p in points],
                    [1000 * p[1] for p in points], [True] * len(points))
    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    roles = plugin.Roles()
    panel = plugin.SheetMetalPanel(extension, roles)
    panel._assign("fixed")
    panel._no_rips()
    panel._auto_detect()
    assert not panel._run.isEnabled()
    assert roles.hole_invalid == face.hole_loops[0]
    assert "cut contour" in panel._log.toPlainText()
    image = QImage(140, 120, QImage.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    plugin._overlay(roles)(extension.viewport, painter)
    painter.end()
    assert image.pixelColor(105, 30) == QColor(220, 30, 30)
    panel.close()
    assert app is not None
