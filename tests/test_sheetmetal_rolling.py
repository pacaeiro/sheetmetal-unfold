# SPDX-License-Identifier: GPL-3.0-or-later
"""Analytical checks for rolling development."""
import math
import os

import pytest
import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage, QPainter, QQuaternion, QVector3D
from PySide6.QtWidgets import QApplication, QCheckBox, QFileDialog, QMessageBox

from core.mesh import Mesh
from sheetmetal_unfold.rolling import (
    Section, develop_concentric, develop_eccentric, material_sweep,
)
from sheetmetal_unfold.rolling_geometry import read_geometry
from sheetmetal_unfold.rolling_panel import RollingPanel


def test_cylinder_develops_at_neutral_radius_on_both_sides():
    section = Section(100, 100, 0, 0, 200, 0, math.pi)
    outer = develop_concentric(section, 2, .5, True)
    inner = develop_concentric(section, 2, .5, False)
    assert outer.lines[0][2] == pytest.approx(math.pi * 101)
    assert inner.lines[0][2] == pytest.approx(math.pi * 99)
    assert outer.lines[1][3] == pytest.approx(200)
    assert not outer.arcs


def test_right_cone_sector_uses_neutral_radius_and_slant_height():
    section = Section(100, 200, 0, 0, 300, 0, math.pi)
    pattern = develop_concentric(section, 2, .5, True)
    slant = math.hypot(300, 100)
    factor = 100 / slant
    r0 = 100 + 300 / slant
    r1 = 200 + 300 / slant
    assert pattern.arcs[0][2] == pytest.approx(r0 / factor)
    assert pattern.arcs[1][2] == pytest.approx(r1 / factor)
    assert pattern.arcs[0][4] == pytest.approx(math.pi * factor)
    assert pattern.arcs[1][2] - pattern.arcs[0][2] == pytest.approx(slant)


def test_closed_gap_is_the_chord_at_the_reference_circle():
    start, sweep = material_sweep(100, 20)
    assert 2 * 100 * math.sin(start) == pytest.approx(20)
    assert 2 * start + sweep == pytest.approx(2 * math.pi)
    assert material_sweep(100, 0) == (0, 2 * math.pi)
    with pytest.raises(ValueError):
        material_sweep(100, 200)


def _curve_length(spans):
    def point(c, t):
        return tuple((1-t)**3*c[0][i] + 3*(1-t)**2*t*c[1][i]
                     + 3*(1-t)*t*t*c[2][i] + t**3*c[3][i]
                     for i in range(2))
    length = 0.0
    for curve in spans:
        p = curve[0]
        for i in range(1, 21):
            q = point(curve, i / 20)
            length += math.dist(p, q)
            p = q
    return length


def test_eccentric_cone_preserves_edges_and_generators():
    section = Section(100, 180, 60, 30, 250, .2, 4)
    pattern = develop_eccentric(section, 2, 0, True)
    count = len(pattern.splines) // 2
    assert _curve_length(pattern.splines[:count]) == pytest.approx(400, abs=.002)
    assert _curve_length(pattern.splines[count:]) == pytest.approx(720, abs=.002)
    for line, angle in zip(pattern.lines, (section.start, section.start + section.sweep)):
        dr = section.radius1 - section.radius0
        generator = math.sqrt((section.dx + dr * math.cos(angle))**2 +
                              (section.dy + dr * math.sin(angle))**2 +
                              section.height**2)
        assert math.dist(line[:2], line[2:]) == pytest.approx(generator, abs=1e-8)


def test_eccentric_offset_converges_to_right_cone_sector():
    section = Section(100, 180, 0, 0, 250, .2, 4)
    exact = develop_concentric(section, 2, .5, True)
    numeric = develop_eccentric(section, 2, .5, True, tolerance=.001)
    count = len(numeric.splines) // 2
    for i, curves in enumerate((numeric.splines[:count], numeric.splines[count:])):
        radius, sweep = exact.arcs[i][2], exact.arcs[i][4]
        assert _curve_length(curves) == pytest.approx(radius * sweep, abs=.002)


def _mesh_curves(closed=True, offset=.06, mismatch=False, opposite=False,
                 radii=(.1, .18), transform=None, arc_sweep=math.pi,
                 reverse_second=False):
    mesh = Mesh()
    curves = []
    for z, x, r in ((0, 0, radii[0]), (.25, offset, radii[1])):
        count = 24
        angles = [(2 * math.pi if closed else arc_sweep) * i / count
                  for i in range(count if closed else count + 1)]
        if mismatch and z:
            angles = [a + .1 for a in angles]
        if opposite and z:
            angles = [-a for a in angles]
        if reverse_second and z:
            angles.reverse()
        pts = [QVector3D(x + r * math.cos(a), r * math.sin(a), z) for a in angles]
        if transform is not None:
            pts = [transform(p) for p in pts]
        pairs = zip(pts, pts[1:] + pts[:1]) if closed else zip(pts, pts[1:])
        edges = [mesh.add_edge(a, b) for a, b in pairs]
        mesh.tag_curve(pts, closed=closed)
        curves.append((edges, pts))
    seam = mesh.add_edge(curves[0][1][0], curves[1][1][0]) if closed else None
    return mesh, curves, seam


def test_read_closed_circles_and_seam():
    mesh, curves, seam = _mesh_curves()
    geometry = read_geometry(mesh, curves[0][0][0], curves[1][0][0], seam, 10)
    assert geometry.section.radius0 == pytest.approx(100, abs=.001)
    assert geometry.section.radius1 == pytest.approx(180, abs=.001)
    assert geometry.section.dx == pytest.approx(60, abs=.001)
    assert geometry.section.height == pytest.approx(250, abs=.001)
    assert 2 * geometry.section.radius1 * math.sin(geometry.section.start) == pytest.approx(10)


def test_read_curves_in_an_arbitrary_3d_orientation():
    rotation = QQuaternion.fromAxisAndAngle(QVector3D(1, 2, 3), 49)
    mesh, curves, seam = _mesh_curves(
        transform=lambda point: rotation.rotatedVector(point) + QVector3D(2, 3, 4))
    section = read_geometry(mesh, curves[0][0][0], curves[1][0][0], seam, 10).section
    assert section.radius0 == pytest.approx(100, abs=.002)
    assert section.radius1 == pytest.approx(180, abs=.002)
    assert section.height == pytest.approx(250, abs=.002)
    assert math.hypot(section.dx, section.dy) == pytest.approx(60, abs=.002)


def test_open_arcs_need_matching_generators():
    mesh, curves, seam = _mesh_curves(closed=False)
    geometry = read_geometry(mesh, curves[0][0][0], curves[1][0][0], seam, 0)
    assert geometry.section.sweep == pytest.approx(math.pi, abs=1e-5)
    mesh, curves, seam = _mesh_curves(closed=False, mismatch=True)
    with pytest.raises(ValueError, match="generators"):
        read_geometry(mesh, curves[0][0][0], curves[1][0][0], seam, 0)
    mesh, curves, seam = _mesh_curves(closed=False, opposite=True)
    with pytest.raises(ValueError, match="generators"):
        read_geometry(mesh, curves[0][0][0], curves[1][0][0], seam, 0)


def test_open_major_arcs_match_when_walked_in_opposite_directions():
    mesh, curves, seam = _mesh_curves(closed=False, arc_sweep=1.5*math.pi,
                                      reverse_second=True)
    geometry = read_geometry(mesh, curves[0][0][0], curves[1][0][0], seam, 0)
    assert geometry.section.sweep == pytest.approx(1.5*math.pi, abs=1e-5)


@pytest.mark.parametrize("outward", (True, False))
def test_eccentric_neutral_edge_lengths_match_3d(outward):
    section = Section(100, 180, 90, 50, 250, .2, 4)
    thickness, k = 3, .35
    pattern = develop_eccentric(section, thickness, k, outward, .005)
    offset = thickness * (k if outward else -(1-k))

    def point(theta, side):
        c, s = math.cos(theta), math.sin(theta)
        dr = section.radius1 - section.radius0
        gx, gy, gz = section.dx + dr*c, section.dy + dr*s, section.height
        nx, ny, nz = c*gz, s*gz, -s*gy-c*gx
        length = math.sqrt(nx*nx + ny*ny + nz*nz)
        radius = section.radius1 if side else section.radius0
        return (side*section.dx + radius*c + offset*nx/length,
                side*section.dy + radius*s + offset*ny/length,
                side*section.height + offset*nz/length)

    count = len(pattern.splines) // 2
    for side in (0, 1):
        points = [point(section.start + section.sweep*i/8192, side)
                  for i in range(8193)]
        actual = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
        flat = _curve_length(pattern.splines[side*count:(side+1)*count])
        assert flat == pytest.approx(actual, abs=.005)
        for end in (False, True):
            curve = pattern.splines[side*count + (count-1 if end else 0)]
            tangent2 = (np.array(curve[3]) - curve[2] if end else
                        np.array(curve[1]) - curve[0])
            line = pattern.lines[int(end)]
            generator2 = np.array(line[2:]) - line[:2]
            angle = section.start + (section.sweep if end else 0)
            step = 1e-5
            tangent3 = np.array(point(angle + step, side)) - point(angle - step, side)
            generator3 = np.array(point(angle, 1)) - point(angle, 0)
            cosine2 = np.dot(tangent2, generator2) / (
                np.linalg.norm(tangent2) * np.linalg.norm(generator2))
            cosine3 = np.dot(tangent3, generator3) / (
                np.linalg.norm(tangent3) * np.linalg.norm(generator3))
            assert cosine2 == pytest.approx(cosine3, abs=1e-7)


def test_rolling_panel_selects_curves_and_reverses_growth():
    app = QApplication.instance() or QApplication([])
    mesh, curves, seam = _mesh_curves()
    class Scene:
        selection = set()
    scene = Scene()
    scene.mesh = mesh
    class Viewport:
        def update(self): pass
    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    panel = RollingPanel(extension)
    assert panel._k.value() == .5
    scene.selection = set(curves[0][0])
    panel._mark_curve(True)
    scene.selection = set(curves[1][0])
    panel._mark_curve(False)
    assert not panel._export_button.isEnabled()
    scene.selection = {seam}
    panel._mark_seam()
    assert panel._export_button.isEnabled(), panel._status.text()
    before = panel._pattern
    panel._reverse.click()
    assert panel._export_button.isEnabled(), panel._status.text()
    assert panel._pattern != before
    assert panel._first in mesh.edges and panel._second in mesh.edges
    panel.close()
    assert app is not None


def test_rolling_growth_arrow_reverses_in_viewport():
    app = QApplication.instance() or QApplication([])
    mesh, curves, seam = _mesh_curves()
    class Scene:
        selection = set()
    scene = Scene()
    scene.mesh = mesh
    class Viewport:
        def update(self): pass
        def world_to_pixels(self, points):
            return ([40 + p[0] * 400 for p in points],
                    [40 for p in points], [True] * len(points))
    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    panel = RollingPanel(extension)
    panel._first, panel._second, panel._seam = curves[0][0][0], curves[1][0][0], seam
    panel.refresh()
    panel.active = True
    def paint():
        image = QImage(150, 100, QImage.Format_ARGB32)
        image.fill(QColor("white"))
        painter = QPainter(image)
        panel.overlay(extension.viewport, painter)
        painter.end()
        return image
    outward = paint()
    panel._reverse.click()
    inward = paint()
    assert outward.pixelColor(100, 40) == QColor(160, 40, 190)
    assert inward.pixelColor(60, 40) == QColor(160, 40, 190)
    panel.close()
    assert app is not None


@pytest.mark.parametrize("offset,coaxial", [(.000005, True), (.00002, False)])
def test_panel_classifies_centres_at_user_threshold(offset, coaxial):
    app = QApplication.instance() or QApplication([])
    mesh, curves, seam = _mesh_curves(offset=offset)
    class Scene:
        selection = set()
    scene = Scene()
    scene.mesh = mesh
    class Viewport:
        def update(self): pass
    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    panel = RollingPanel(extension)
    panel._first, panel._second, panel._seam = curves[0][0][0], curves[1][0][0], seam
    panel.refresh()
    assert panel._export_button.isEnabled(), panel._status.text()
    assert bool(panel._pattern.arcs) is coaxial
    assert bool(panel._pattern.splines) is not coaxial
    if coaxial:
        assert "coaxial" in panel._status.text().lower()
    panel.close()
    assert app is not None


def test_arrow_remains_available_when_one_growth_side_is_invalid():
    app = QApplication.instance() or QApplication([])
    mesh, curves, seam = _mesh_curves(offset=0, radii=(.05, .1))
    class Scene:
        selection = set()
    scene = Scene()
    scene.mesh = mesh
    class Viewport:
        def update(self): pass
    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    panel = RollingPanel(extension)
    panel._first, panel._second, panel._seam = curves[0][0][0], curves[1][0][0], seam
    panel._thickness.setValue(.1)
    panel._k.setValue(0)
    panel._growth_outward = False
    panel.refresh()
    assert not panel._export_button.isEnabled()
    assert panel._reverse.isEnabled()
    panel._reverse.click()
    assert panel._export_button.isEnabled(), panel._status.text()
    panel.close()
    assert app is not None


def test_rolling_dxf_contains_true_splines_and_millimetres(tmp_path):
    ezdxf = pytest.importorskip("ezdxf")
    from sheetmetal_unfold import rolling_dxf
    section = Section(100, 180, 60, 30, 250, .2, 4)
    pattern = develop_eccentric(section, 2, .5, True)
    path = tmp_path / "rolled.dxf"
    count = rolling_dxf.save(path, pattern)
    doc = ezdxf.readfile(path)
    model = doc.modelspace()
    assert doc.units == 4
    assert len(model.query("LINE")) == 2
    splines = model.query("SPLINE")
    assert len(splines) == len(pattern.splines)
    assert count == len(splines) + 2
    assert tuple(splines[0].control_points[0][:2]) == pytest.approx(pattern.splines[0][0])
    assert not doc.audit().has_errors


def test_rolling_dxf_contains_true_arcs_with_connected_ends(tmp_path):
    ezdxf = pytest.importorskip("ezdxf")
    from sheetmetal_unfold import rolling_dxf
    pattern = develop_concentric(Section(100, 180, 0, 0, 250, 0, 4), 2, .5, True)
    path = tmp_path / "cone.dxf"
    rolling_dxf.save(path, pattern)
    doc = ezdxf.readfile(path)
    model = doc.modelspace()
    assert doc.units == 4
    assert len(model.query("LINE")) == 2
    arcs = model.query("ARC")
    assert len(arcs) == 2
    assert not model.query("SPLINE")
    for arc, expected in zip(arcs, pattern.arcs):
        assert arc.dxf.radius == pytest.approx(expected[2])
        assert (arc.start_point.x, arc.start_point.y) == pytest.approx((expected[2], 0))
    assert not doc.audit().has_errors


@pytest.mark.parametrize("answer", [QMessageBox.Yes, QMessageBox.No])
def test_rolling_panel_exports_its_current_preview(tmp_path, monkeypatch, answer):
    ezdxf = pytest.importorskip("ezdxf")
    app = QApplication.instance() or QApplication([])
    mesh, curves, seam = _mesh_curves()
    class Scene:
        selection = set()
    scene = Scene()
    scene.mesh = mesh
    class Viewport:
        def update(self): pass
        def flash_status(self, *args): pass
    class Extension:
        viewport = Viewport()
    extension = Extension()
    extension.scene = scene
    panel = RollingPanel(extension)
    panel._first, panel._second, panel._seam = curves[0][0][0], curves[1][0][0], seam
    panel._gap.setValue(.01)
    panel.refresh()
    preview = panel._pattern
    path = tmp_path / "panel.dxf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(path), ""))
    messages = []
    monkeypatch.setattr(QMessageBox, "information",
                        lambda *args: messages.append(args) or answer)
    panel._export()
    assert len(messages) == 1
    assert "Done!" in messages[0][2] and "Reset marks?" in messages[0][2]
    assert messages[0][3] == QMessageBox.Yes | QMessageBox.No
    assert messages[0][4] == QMessageBox.No
    if answer == QMessageBox.Yes:
        assert panel._first is None and panel._second is None and panel._seam is None
        assert panel._pattern is None
    else:
        assert panel._first is curves[0][0][0] and panel._second is curves[1][0][0]
        assert panel._seam is seam and panel._pattern is not None
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: ("", ""))
        panel._export()
        assert len(messages) == 1 and panel._seam is seam
        from sheetmetal_unfold import rolling_dxf
        def fail_save(*args):
            raise OSError("write failed")
        errors = []
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(path), ""))
        monkeypatch.setattr(rolling_dxf, "save", fail_save)
        monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args))
        panel._export()
        assert len(errors) == 1 and len(messages) == 1 and panel._seam is seam
    assert panel._gap.value() == .01 and panel._k.value() == .5
    model = ezdxf.readfile(path).modelspace()
    assert len(model.query("SPLINE")) == len(preview.splines)
    assert tuple(model.query("SPLINE")[0].control_points[0][:2]) == pytest.approx(
        preview.splines[0][0])
    panel.close()
    assert app is not None


def test_mode_switch_keeps_press_brake_and_rolling_separate():
    app = QApplication.instance() or QApplication([])
    from sheetmetal_unfold import SheetMetalPanel, setup
    mesh, _, _ = _mesh_curves()
    class Scene:
        selection = set()
    scene = Scene()
    scene.mesh = mesh
    class Viewport:
        def update(self): pass
    class Extension:
        viewport = Viewport()
        def add_panel(self, name, widget): self.panel = widget
        def add_overlay(self, overlay): self.overlay = overlay
        def on_document_changed(self, callback): self.callback = callback
    extension = Extension()
    extension.scene = scene
    setup(extension)
    press = extension.panel.findChild(SheetMetalPanel)
    roller = extension.panel.findChild(RollingPanel)
    mode = next(box for box in extension.panel.findChildren(QCheckBox)
                if box.text() == "Rolling")
    assert press.params().k_factor == .38
    assert roller._k.value() == .5
    mode.setChecked(True)
    assert roller.active and press.isHidden()
    roller._k.setValue(.42)
    mode.setChecked(False)
    assert not roller.active and press.params().k_factor == .38
    mode.setChecked(True)
    assert roller._k.value() == .42
    extension.panel.close()
    assert app is not None


@pytest.mark.parametrize("section", [
    Section(100, 180, 90, 50, 250, .2, 4),
    Section(200, 80, 150, -30, 180, .1, 5),
    Section(100, 100, 200, 50, 150, .4, 5.5),
])
def test_splines_match_a_finer_numeric_development(section):
    coarse = develop_eccentric(section, 3, .38, False, .01)
    fine = develop_eccentric(section, 3, .38, False, .00001)

    def samples(spans, count):
        points = []
        for controls in spans:
            p = np.array(controls)
            for u in np.linspace(0, 1, count, endpoint=False):
                points.append((1-u)**3*p[0] + 3*(1-u)**2*u*p[1] +
                              3*(1-u)*u*u*p[2] + u**3*p[3])
        points.append(np.array(spans[-1][-1]))
        return np.array(points)

    for side in (0, 1):
        n, m = len(coarse.splines)//2, len(fine.splines)//2
        points = samples(coarse.splines[side*n:(side+1)*n], 16)
        reference = samples(fine.splines[side*m:(side+1)*m], 32)
        a, delta = reference[:-1], np.diff(reference, axis=0)
        denom = np.einsum("ij,ij->i", delta, delta)
        for point in points:
            fraction = np.clip(np.einsum("ij,ij->i", point-a, delta) / denom, 0, 1)
            distance = np.linalg.norm(point - (a + fraction[:, None]*delta), axis=1)
            assert distance.min() < .01
