# SPDX-License-Identifier: GPL-3.0-or-later
"""Sheet Metal Unfold: the flat-pattern maths of an open box."""
from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

from PySide6.QtCore import QLineF

_FILE = (Path(__file__).resolve().parent.parent
         / "sheetmetal_unfold" / "unfold.py")
_spec = importlib.util.spec_from_file_location("sheetmetal_unfold_math", str(_FILE))
U = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = U     # dataclasses look the module up by name
_spec.loader.exec_module(U)

A, H = 0.10, 0.04   # box side and wall height, metres


def _open_box():
    """Bottom and four walls with outward normals."""
    v = [(0, 0, 0), (A, 0, 0), (A, A, 0), (0, A, 0),
         (0, 0, H), (A, 0, H), (A, A, H), (0, A, H)]
    faces = [[0, 3, 2, 1],   # bottom, normal -z
             [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]]
    return v, faces


CORNERS = [(0, 4), (1, 5), (2, 6), (3, 7)]


def _extent(pattern):
    xs = [p[0] for poly in pattern.polygons.values() for p in poly]
    ys = [p[1] for poly in pattern.polygons.values() for p in poly]
    return max(xs) - min(xs), max(ys) - min(ys)


def test_open_box_cross_length_follows_the_bend_deduction():
    verts, faces = _open_box()
    params = U.Params(thickness=0.002, radius=0.003, k_factor=0.38)
    pat = U.unfold(verts, faces, 0, rips=CORNERS, params=params)
    bd = U.bend_deduction(-math.pi / 2, params)
    w, h = _extent(pat)
    assert math.isclose(w, A + 2 * H - 2 * bd, abs_tol=1e-9)
    assert math.isclose(h, A + 2 * H - 2 * bd, abs_tol=1e-9)
    assert not pat.unreached and not pat.warnings
    assert [b.layer for b in pat.bends] == [U.LAYER_BEND_BACK] * 4


def test_side_of_the_sheet_changes_the_deduction():
    verts, faces = _open_box()
    outer = U.unfold(verts, faces, 0, CORNERS, params=U.Params(growth_sign=-1))
    inner = U.unfold(verts, faces, 0, CORNERS, params=U.Params(growth_sign=1))
    assert outer.bends[0].deduction > inner.bends[0].deduction


def test_a_closed_loop_without_rips_is_reported():
    verts, faces = _open_box()
    pat = U.unfold(verts, faces, 0, rips=[], params=U.Params())
    assert any("rip" in w for w in pat.warnings)
    assert len(pat.rip_suggestions) == 4
    assert {frozenset(edge) for edge in pat.rip_suggestions} == {
        frozenset(edge) for edge in CORNERS}
    for edge in pat.rip_suggestions:
        partial = U.unfold(verts, faces, 0, rips=[edge], params=U.Params())
        assert len(partial.rip_suggestions) == 3
        assert frozenset(edge) not in map(frozenset, partial.rip_suggestions)
    fixed = U.unfold(verts, faces, 0, rips=pat.rip_suggestions, params=U.Params())
    assert not fixed.rip_suggestions and not fixed.warnings and not fixed.unreached


def test_unmarked_corner_is_not_crossed_when_bends_are_given():
    verts, faces = _open_box()
    bottom_edges = [(0, 1), (1, 2), (2, 3)]   # the 4th wall edge is left out
    pat = U.unfold(verts, faces, 0, rips=CORNERS, bends=bottom_edges,
                   params=U.Params())
    assert len(pat.unreached) == 1
    assert any("neither a bend nor a rip" in w for w in pat.warnings)


def test_layers_give_cut_and_bend_lines_in_millimetres():
    verts, faces = _open_box()
    pat = U.unfold(verts, faces, 0, CORNERS, params=U.Params())
    lay = pat.layers(1000.0)
    assert len(lay[U.LAYER_BEND_BACK]) == 4
    assert not lay[U.LAYER_BEND_FRONT]
    assert max(abs(c) for s in lay[U.LAYER_CUT] for c in s) > 10.0


def test_front_and_back_are_signed_relative_to_fixed_face_normal():
    verts = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
             (1, 0, 1), (0, 0, 1), (1, 1, -1), (0, 1, -1)]
    faces = [[0, 1, 2, 3], [1, 0, 5, 4], [3, 2, 6, 7]]
    for fixed in (0, 1, 2):
        pattern = U.unfold(verts, faces, fixed)
        bends = {frozenset(b.edge): b for b in pattern.bends}
        assert math.isclose(bends[frozenset((0, 1))].angle, math.pi / 2)
        assert math.isclose(bends[frozenset((2, 3))].angle, -math.pi / 2)
        assert bends[frozenset((0, 1))].layer == U.LAYER_BEND_FRONT
        assert bends[frozenset((2, 3))].layer == U.LAYER_BEND_BACK
        assert len(pattern.layers()[U.LAYER_BEND_FRONT]) == 1
        assert len(pattern.layers()[U.LAYER_BEND_BACK]) == 1
    reversed_pattern = U.unfold(verts, [list(reversed(f)) for f in faces], 0)
    assert [b.angle for b in reversed_pattern.bends] == [
        -b.angle for b in reversed(U.unfold(verts, faces, 0).bends)]


def test_opposite_bends_use_local_thickness_side_and_one_k_factor():
    verts = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
             (1, 0, 1), (0, 0, 1), (1, 1, -1), (0, 1, -1)]
    faces = [[0, 1, 2, 3], [1, 0, 5, 4], [3, 2, 6, 7]]
    thickness, radius, k = .003, .0032, .3
    ba = math.pi / 2 * (radius + k * thickness)
    outer = 2 * (radius + thickness) - ba
    inner = 2 * radius - ba
    for sign in (1, -1):
        params = U.Params(thickness=thickness, radius=radius,
                          k_factor=k, growth_sign=sign)
        expected = {frozenset((0, 1)): outer if sign == 1 else inner,
                    frozenset((2, 3)): inner if sign == 1 else outer}
        for fixed in (0, 1, 2):
            pattern = U.unfold(verts, faces, fixed, params=params)
            assert not pattern.warnings
            for bend in pattern.bends:
                assert math.isclose(bend.deduction, expected[frozenset(bend.edge)],
                                    abs_tol=1e-12)
        reversed_faces = [list(reversed(face)) for face in faces]
        reverse = U.Params(thickness=thickness, radius=radius,
                           k_factor=k, growth_sign=-sign)
        for bend in U.unfold(verts, reversed_faces, 0, params=reverse).bends:
            assert math.isclose(bend.deduction, expected[frozenset(bend.edge)],
                                abs_tol=1e-12)


def test_oblique_bends_use_same_k_and_signed_growth_side():
    radius, thickness, k = .0032, .003, .3
    for degrees in (33.2, 106.7):
        angle = math.radians(degrees)
        for direction in (-1, 1):
            verts = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
                     (0, -math.cos(angle), direction * math.sin(angle)),
                     (1, -math.cos(angle), direction * math.sin(angle))]
            faces = [[0, 1, 2, 3], [1, 0, 4, 5]]
            for sign in (-1, 1):
                params = U.Params(thickness=thickness, radius=radius,
                                  k_factor=k, growth_sign=sign)
                pattern = U.unfold(verts, faces, 0, params=params)
                bend = pattern.bends[0]
                expected = (2 * math.tan(angle / 2)
                            * (radius + (thickness if sign == direction else 0))
                            - angle * (radius + k * thickness))
                assert math.isclose(bend.angle, direction * angle, abs_tol=1e-12)
                assert math.isclose(bend.deduction, expected, abs_tol=1e-12)
                assert math.isclose(_extent(pattern)[1], 2 - expected, abs_tol=1e-12)


def test_inconsistent_face_orientation_is_reported():
    verts = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
             (0, 0, 1), (1, 0, 1)]
    pattern = U.unfold(verts, [[0, 1, 2, 3], [0, 1, 5, 4]], 0)
    assert pattern.unreached == [1]
    assert any("inconsistent face orientation" in w for w in pattern.warnings)


def test_angle_section_cut_contour_has_no_overlapping_remates():
    angle = math.radians(80)
    verts = [(0, 0, 0), (0.2, 0, 0), (0.2, 0.045, 0), (0, 0.045, 0),
             (0, -0.045 * math.cos(angle), 0.045 * math.sin(angle)),
             (0.2, -0.045 * math.cos(angle), 0.045 * math.sin(angle))]
    faces = [[0, 1, 2, 3], [1, 0, 4, 5]]
    for sign in (-1, 1):
        pattern = U.unfold(verts, faces, 0, params=U.Params(growth_sign=sign))
        lines = pattern.layers(1000)[U.LAYER_CUT]
        vertical = [(min(y0, y1), max(y0, y1), x0)
                    for x0, y0, x1, y1 in lines if abs(x0 - x1) < 1e-8]
        for i, (start, end, x) in enumerate(vertical):
            for other_start, other_end, other_x in vertical[i + 1:]:
                if abs(x - other_x) < 1e-8:
                    assert min(end, other_end) - max(start, other_start) < 1e-8
        degrees = {}
        for x0, y0, x1, y1 in lines:
            for point in ((x0, y0), (x1, y1)):
                key = tuple(round(v, 7) for v in point)
                degrees[key] = degrees.get(key, 0) + 1
        assert all(degree == 2 for degree in degrees.values())
        width = 90 - 1000 * pattern.bends[0].deduction
        ys = [y for _, y0, _, y1 in lines for y in (y0, y1)]
        assert math.isclose(max(ys) - min(ys), width, abs_tol=1e-8)
        if pattern.bends[0].deduction < 0:
            assert len(lines) == 8  # two remates bridge the bend allowance
        else:
            assert len(lines) == 6  # overlapping ends were trimmed


def test_non_collinear_bend_end_trims_overlapping_remate():
    verts = [(0, 0, 0), (0.2, 0, 0), (0.2, 0.045, 0), (0, 0.045, 0),
             (0.01, 0, 0.045), (0.19, 0, 0.045)]
    pattern = U.unfold(verts, [[0, 1, 2, 3], [1, 0, 4, 5]], 0,
                       params=U.Params(growth_sign=1))
    bend = pattern.bends[0]
    cuts = pattern.layers()[U.LAYER_CUT]
    for p, q in zip(bend.parent_edge, bend.child_edge):
        assert (*p, *q) not in cuts
        assert sum(math.dist(q, endpoint) < 1e-10
                   for line in cuts for endpoint in (line[:2], line[2:])) == 2


def test_open_box_ripped_corners_have_no_crossing_cut_lines():
    verts, faces = _open_box()
    for sign in (-1, 1):
        pattern = U.unfold(verts, faces, 0, rips=CORNERS, params=U.Params(growth_sign=sign))
        lines = pattern.layers(1000)[U.LAYER_CUT]
        degrees = {}
        for i, (x, y, a, b) in enumerate(lines):
            for point in ((x, y), (a, b)):
                key = tuple(round(v, 7) for v in point)
                degrees[key] = degrees.get(key, 0) + 1
            for u, v, c, d in lines[i + 1:]:
                kind, pt = QLineF(x, y, a, b).intersects(QLineF(u, v, c, d))
                if kind != QLineF.BoundedIntersection:
                    continue
                first = any(math.hypot(pt.x() - px, pt.y() - py) < 1e-7
                            for px, py in ((x, y), (a, b)))
                second = any(math.hypot(pt.x() - px, pt.y() - py) < 1e-7
                             for px, py in ((u, v), (c, d)))
                assert first and second
        assert all(degree == 2 for degree in degrees.values())
        width, height = _extent(pattern)
        xs = [x for x0, _, x1, _ in lines for x in (x0, x1)]
        ys = [y for _, y0, _, y1 in lines for y in (y0, y1)]
        assert math.isclose(max(xs) - min(xs), width * 1000, abs_tol=1e-7)
        assert math.isclose(max(ys) - min(ys), height * 1000, abs_tol=1e-7)
