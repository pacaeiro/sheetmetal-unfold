# SPDX-License-Identifier: GPL-3.0-or-later
"""Reconstruct identified hole curves from their unfolded mesh vertices."""
from __future__ import annotations

import math

from PySide6.QtGui import QPainterPath, QPainterPathStroker

from . import relief


class HoleError(ValueError):
    def __init__(self, face, hole, message):
        super().__init__(f"Face {face + 1}, hole {hole + 1}: {message}")
        self.face = face
        self.hole = hole


def _circle_three_points(a, b, c):
    bx, by = b[0] - a[0], b[1] - a[1]
    cx, cy = c[0] - a[0], c[1] - a[1]
    det = 2 * (bx * cy - by * cx)
    if abs(det) <= 1e-12 * max(bx * bx + by * by, cx * cx + cy * cy):
        return None
    bb, cc = bx * bx + by * by, cx * cx + cy * cy
    centre = (a[0] + (bb * cy - cc * by) / det,
              a[1] + (bx * cc - cx * bb) / det)
    return centre, math.dist(centre, a)


def _reconstruct(points, closed, precision):
    count = len(points)
    if count < 3:
        return None
    a = points[0]
    b = points[count // 3] if closed else points[count // 2]
    c = points[2 * count // 3] if closed else points[-1]
    fit = _circle_three_points(a, b, c)
    if fit is None:
        return None
    centre, radius = fit
    if radius <= relief.TOL:
        return None
    tolerance = max(0.001 * radius, precision)
    if tolerance > 0.01 * radius:
        return None
    if any(abs(math.dist(centre, p) - radius) > tolerance for p in points):
        return None
    angles = [math.atan2(p[1] - centre[1], p[0] - centre[0]) for p in points]
    pairs = zip(angles, angles[1:] + angles[:1]) if closed else zip(angles, angles[1:])
    steps = [((y - x + math.pi) % (2 * math.pi)) - math.pi for x, y in pairs]
    if any(abs(step) < 1e-10 or abs(abs(step) - math.pi) < 1e-10 for step in steps):
        return None
    if not (all(step > 0 for step in steps) or all(step < 0 for step in steps)):
        return None
    sweep = sum(steps)
    if closed:
        if abs(abs(sweep) - 2 * math.pi) > 1e-6:
            return None
    elif abs(sweep) >= 2 * math.pi - 1e-8:
        return None
    return centre, radius, angles[0], sweep


def _arc_points(centre, radius, start, sweep):
    count = max(1, math.ceil(abs(sweep) / (2 * math.pi) * 128))
    return [(centre[0] + radius * math.cos(start + sweep * i / count),
             centre[1] + radius * math.sin(start + sweep * i / count))
            for i in range(count + 1)]


def build(pattern, model):
    """Produce CUT primitives in millimetres and warnings for unfit curves."""
    lines, arcs, circles, boundaries, warnings = [], [], [], [], []
    for fi, face_holes in pattern.holes.items():
        for hi, hole in enumerate(face_holes):
            points = [(1000 * x, 1000 * y) for x, y in hole]
            edges = model.hole_edges[fi][hi]
            if len(points) < 3 or len(edges) != len(points):
                raise HoleError(fi, hi, "Invalid hole boundary.")
            far = max(abs(value) for index in model.holes[fi][hi]
                      for value in model.verts[index]) * 1000
            precision = 3 * (2 ** -23) * far
            keys = [(edge.curve, edge.polygon) for edge in edges]
            start = next((i for i in range(len(keys)) if keys[i] != keys[i - 1]), 0)
            points = points[start:] + points[:start]
            keys = keys[start:] + keys[:start]
            outline = []
            max_radius = 0.0
            i = 0
            while i < len(points):
                key = keys[i]
                j = i + 1
                while j < len(points) and keys[j] == key:
                    j += 1
                closed = i == 0 and j == len(points)
                run = [points[k % len(points)] for k in range(i, j + (not closed))]
                curve_id, polygon = key
                fit = _reconstruct(run, closed, precision) if curve_id is not None and not polygon else None
                if fit is not None:
                    centre, radius, angle, sweep = fit
                    max_radius = max(max_radius, radius)
                    sampled = _arc_points(centre, radius, angle, sweep)
                    outline.extend(sampled[:-1])
                    if closed:
                        circles.append((*centre, radius))
                    else:
                        if sweep < 0:
                            angle, sweep = angle + sweep, -sweep
                        arcs.append((*centre, radius, angle, sweep))
                else:
                    if curve_id is not None and not polygon:
                        warnings.append(
                            f"Face {fi + 1}, hole {hi + 1}: a marked curve could not be "
                            "reconstructed; its mesh segments are exported.")
                    for k in range(i, j):
                        a, b = points[k], points[(k + 1) % len(points)]
                        lines.append((*a, *b))
                        outline.append(a)
                i = j
            segments = [(*a, *b) for a, b in zip(outline, outline[1:] + outline[:1])]
            try:
                path = relief.contour_path(segments)
            except ValueError as exc:
                raise HoleError(fi, hi, str(exc)) from exc
            margin = max_radius * (1 - math.cos(math.pi / 128)) + 1e-4
            stroker = QPainterPathStroker()
            stroker.setWidth(2 * margin)
            boundaries.append((fi, hi, path.united(stroker.createStroke(path))))
    if arcs or circles:
        warnings.append("Circular hole curves are reconstructed from mesh vertices; "
                        "their original type, centre and radius are not stored. Verify dimensions.")
    return lines, arcs, circles, boundaries, warnings


def validate(boundaries, layers):
    if not boundaries:
        return
    cut = relief.contour_path(layers["CUT"] + relief._arc_segments(layers["CUT_ARCS"]))
    for i, (face, hole, path) in enumerate(boundaries):
        if not cut.contains(path):
            raise HoleError(face, hole, "The hole touches or lies outside the "
                            "cut contour or a corner relief.")
        if any(path.intersects(other) for _, _, other in boundaries[:i]):
            raise HoleError(face, hole, "Holes overlap in the flat pattern.")
        for layer in ("BEND_FRONT", "BEND_BACK"):
            for x, y, u, v in layers[layer]:
                line = QPainterPath()
                line.moveTo(x, y)
                line.lineTo(u, v)
                stroker = QPainterPathStroker()
                stroker.setWidth(2e-4)
                if path.intersects(stroker.createStroke(line)):
                    raise HoleError(face, hole, "The hole touches or crosses "
                                    "a bend line in the flat pattern.")
