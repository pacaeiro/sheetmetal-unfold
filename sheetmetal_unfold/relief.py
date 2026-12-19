# SPDX-License-Identifier: GPL-3.0-or-later
"""Validated 2D cut contours for the sheet-metal preview."""
from __future__ import annotations

import math
from collections import defaultdict

from PySide6.QtCore import QLineF, QPointF, Qt
from PySide6.QtGui import QPainterPath

TOL = 1e-6  # millimetres


def _key(x, y):
    return round(x / TOL), round(y / TOL)


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _sub(a, b):
    return a[0] - b[0], a[1] - b[1]


def _overlap(a, b, c, d):
    ab = _sub(b, a)
    length = math.hypot(*ab)
    if length <= TOL:
        return False
    if abs(_cross(ab, _sub(c, a))) > TOL * length or \
            abs(_cross(ab, _sub(d, a))) > TOL * length:
        return False
    axis = 0 if abs(ab[0]) >= abs(ab[1]) else 1
    lo = max(min(a[axis], b[axis]), min(c[axis], d[axis]))
    hi = min(max(a[axis], b[axis]), max(c[axis], d[axis]))
    return hi - lo > TOL


def contour_path(segments):
    """Make a closed path, refusing ambiguous or self-intersecting cuts."""
    return _contour_path(segments, False)


def _contour_path(segments, allow_crossings):
    if not segments:
        raise ValueError("The cut contour is empty.")
    edges = []
    adjacency = defaultdict(list)
    points = {}
    for x, y, u, v in segments:
        a, b = _key(x, y), _key(u, v)
        if a == b:
            raise ValueError("The cut contour contains a zero-length segment.")
        points.setdefault(a, (x, y))
        points.setdefault(b, (u, v))
        index = len(edges)
        edges.append((a, b))
        adjacency[a].append(index)
        adjacency[b].append(index)
    if any(len(indices) != 2 for indices in adjacency.values()):
        raise ValueError("The cut contour is open or has a junction.")
    for i, (a, b) in enumerate(edges):
        p, q = points[a], points[b]
        for c, d in edges[i + 1:]:
            r, s = points[c], points[d]
            if _overlap(p, q, r, s):
                raise ValueError("The cut contour has overlapping lines.")
            if {a, b} & {c, d}:
                continue
            kind, _ = QLineF(*p, *q).intersects(QLineF(*r, *s))
            if kind == QLineF.BoundedIntersection and not allow_crossings:
                raise ValueError("The cut contour has crossing lines.")
    path = QPainterPath()
    path.setFillRule(Qt.OddEvenFill)
    remaining = set(range(len(edges)))
    while remaining:
        index = min(remaining)
        start, current = edges[index]
        path.moveTo(*points[start])
        path.lineTo(*points[current])
        remaining.remove(index)
        while current != start:
            choices = [i for i in adjacency[current] if i in remaining]
            if len(choices) != 1:
                raise ValueError("The cut contour cannot be traced.")
            index = choices[0]
            remaining.remove(index)
            a, b = edges[index]
            current = b if a == current else a
            path.lineTo(*points[current])
        path.closeSubpath()
    return path


def candidates(pattern):
    """Corners where exactly two unfolded bends meet on one mesh face."""
    bends = [b for b in pattern.bends if abs(b.angle) > 1e-9]
    incident = defaultdict(list)
    for bend in bends:
        for vertex in bend.edge:
            incident[vertex].append(bend)
    found = []
    for face_index, loop in pattern.loops.items():
        if face_index not in pattern.polygons:
            continue
        for i, vertex in enumerate(loop):
            touching = incident[vertex]
            if len(touching) != 2:
                continue
            before, after = loop[i - 1], loop[(i + 1) % len(loop)]
            by_edge = {frozenset(b.edge): b for b in touching}
            e1, e2 = frozenset((vertex, before)), frozenset((vertex, after))
            if e1 not in by_edge or e2 not in by_edge:
                continue
            first, second = by_edge[e1], by_edge[e2]
            a = tuple(1000 * x for x in first.line[first.edge.index(vertex)])
            b = tuple(1000 * x for x in first.line[1 - first.edge.index(vertex)])
            c = tuple(1000 * x for x in second.line[second.edge.index(vertex)])
            d = tuple(1000 * x for x in second.line[1 - second.edge.index(vertex)])
            u, v = _sub(b, a), _sub(d, c)
            cross = _cross(u, v)
            if abs(cross) <= TOL * max(math.hypot(*u), math.hypot(*v)):
                continue
            t = _cross(_sub(c, a), v) / cross
            centre = (a[0] + t * u[0], a[1] + t * u[1])
            allowance = max(abs(first.deduction), abs(second.deduction)) * 1000 + TOL
            if not (-allowance <= t * math.hypot(*u) <= math.hypot(*u) + allowance):
                continue
            other_t = _cross(_sub(c, a), u) / cross
            if not (-allowance <= other_t * math.hypot(*v) <= math.hypot(*v) + allowance):
                continue
            u = (u[0] / math.hypot(*u), u[1] / math.hypot(*u))
            v = (v[0] / math.hypot(*v), v[1] / math.hypot(*v))
            diagonal = (-(u[0] + v[0]), -(u[1] + v[1]))
            length = math.hypot(*diagonal)
            if length <= TOL:
                continue
            diagonal = (diagonal[0] / length, diagonal[1] / length)
            found.append((face_index, vertex, centre, diagonal,
                          min(math.dist(a, b), math.dist(c, d)) / 2))
    return found


def junction_candidates(pattern):
    """Boundary vertices shared by more than two unfolded bends."""
    incident = defaultdict(list)
    for bend in pattern.bends:
        if abs(bend.angle) > 1e-9:
            for vertex in bend.edge:
                incident[vertex].append(bend)
    crossed = {frozenset(b.edge) for b in pattern.bends}
    boundary = defaultdict(int)
    for face, loop in pattern.loops.items():
        if face not in pattern.polygons:
            continue
        for a, b in zip(loop, loop[1:] + loop[:1]):
            if frozenset((a, b)) not in crossed:
                boundary[a] += 1
                boundary[b] += 1
    found = []
    for vertex, touching in incident.items():
        if len(touching) <= 2 or boundary[vertex] != 2:
            continue
        positions = []
        limits = []
        faces = []
        for face, loop in pattern.loops.items():
            if face not in pattern.polygons or vertex not in loop:
                continue
            i = loop.index(vertex)
            poly = pattern.polygons[face]
            point = tuple(1000 * p for p in poly[i])
            positions.append(point)
            faces.append(face)
            for neighbour in (poly[i - 1], poly[(i + 1) % len(poly)]):
                limits.append(math.dist(point, tuple(1000 * p for p in neighbour)))
        if not positions or not limits or min(limits) <= TOL:
            continue
        centre = tuple(sum(p[i] for p in positions) / len(positions) for i in (0, 1))
        found.append((faces[0], vertex, centre, (1.0, 0.0), min(limits) / 2))
    return found


def shape_path(kind, centre, diagonal, width, length, offset=0):
    """A closed relief profile in millimetres."""
    if not all(math.isfinite(x) for x in (*centre, *diagonal, width, length, offset)):
        raise ValueError("Relief dimensions must be finite.")
    if width <= 0 or length <= 0:
        raise ValueError("Relief dimensions must be positive.")
    if kind == "obround" and length < width:
        raise ValueError("Obround length must be at least its width.")
    if kind == "constant" and offset:
        raise ValueError("Constant width does not support an offset.")
    cx = centre[0] + diagonal[0] * offset
    cy = centre[1] + diagonal[1] * offset
    dx, dy = diagonal
    nx, ny = -dy, dx
    points = []
    if kind == "square":
        # A true square, symmetric about the corner bisector.
        half = width / math.sqrt(2)
        points = [(half, 0), (0, half), (-half, 0), (0, -half)]
    elif kind == "round":
        points = [(width * math.cos(2 * math.pi * i / 128),
                   width * math.sin(2 * math.pi * i / 128)) for i in range(128)]
    elif kind == "obround":
        radius = width / 2
        straight = (length - width) / 2
        for i in range(65):
            theta = -math.pi / 2 + math.pi * i / 64
            points.append((straight + radius * math.cos(theta), radius * math.sin(theta)))
        for i in range(65):
            theta = math.pi / 2 + math.pi * i / 64
            points.append((-straight + radius * math.cos(theta), radius * math.sin(theta)))
    elif kind == "constant":
        points = [(-length, -width / 2), (length * 2, -width / 2),
                  (length * 2, width / 2), (-length, width / 2)]
    else:
        raise ValueError("Unknown corner relief shape.")
    path = QPainterPath()
    for i, (along, across) in enumerate(points):
        x, y = cx + along * dx + across * nx, cy + along * dy + across * ny
        if i:
            path.lineTo(x, y)
        else:
            path.moveTo(x, y)
    path.closeSubpath()
    return path


def path_segments(path):
    segments = []
    for polygon in path.toSubpathPolygons():
        pts = [(p.x(), p.y()) for p in polygon]
        for a, b in zip(pts, pts[1:] + pts[:1]):
            if math.dist(a, b) > TOL:
                segments.append((*a, *b))
    return segments


def _point_on_arc(arc, fraction):
    cx, cy, radius, start, sweep = arc
    angle = start + fraction * sweep
    return cx + radius * math.cos(angle), cy + radius * math.sin(angle)


def _arc_fraction(arc, point):
    cx, cy, radius, start, sweep = arc
    angle = math.atan2(point[1] - cy, point[0] - cx)
    delta = (angle - start) % (2 * math.pi)
    if delta >= 2 * math.pi - TOL / radius:
        delta = 0.0
    if delta <= sweep + TOL / radius:
        return min(delta / sweep, 1.0)
    return None


def _line_intersections(a, b, c, d):
    ab, cd = _sub(b, a), _sub(d, c)
    denominator = _cross(ab, cd)
    scale = math.hypot(*ab) * math.hypot(*cd)
    if abs(denominator) <= 1e-12 * scale:
        if _overlap(a, b, c, d):
            raise ValueError("A relief edge overlaps the cut contour or a bend line.")
        return []
    t = _cross(_sub(c, a), cd) / denominator
    u = _cross(_sub(c, a), ab) / denominator
    if -1e-10 <= t <= 1 + 1e-10 and -1e-10 <= u <= 1 + 1e-10:
        return [(min(max(t, 0), 1), min(max(u, 0), 1))]
    return []


def _line_arc_intersections(a, b, arc):
    cx, cy, radius, _, _ = arc
    direction = _sub(b, a)
    relative = _sub(a, (cx, cy))
    aa = direction[0] ** 2 + direction[1] ** 2
    if aa <= TOL ** 2:
        return []
    bb = 2 * (relative[0] * direction[0] + relative[1] * direction[1])
    cc = relative[0] ** 2 + relative[1] ** 2 - radius ** 2
    disc = bb * bb - 4 * aa * cc
    if disc < -1e-12 * max(bb * bb, abs(4 * aa * cc), 1):
        return []
    root = math.sqrt(max(disc, 0))
    found = []
    for t in ((-bb - root) / (2 * aa), (-bb + root) / (2 * aa)):
        if -1e-10 <= t <= 1 + 1e-10:
            t = min(max(t, 0), 1)
            point = (a[0] + t * direction[0], a[1] + t * direction[1])
            u = _arc_fraction(arc, point)
            if u is not None and not any(abs(t - old[0]) < 1e-10 for old in found):
                found.append((t, u))
    return found


def _intervals(values, length):
    values = sorted(values)
    unique = []
    for value in values:
        if not unique or (value - unique[-1]) * length > TOL:
            unique.append(value)
    if (1 - unique[-1]) * length <= TOL:
        unique[-1] = 1.0
    return zip(unique, unique[1:])


def _lerp(a, b, t):
    return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t


def trim_bends_to_contour(layers):
    """Keep the portions of bend lines inside or on the cut boundary."""
    return _trim_bends_to_contour(layers, False)


def _trim_bends_to_contour(layers, reject_split):
    arcs = layers.get("CUT_ARCS", [])
    contour = contour_path(layers["CUT"] + _arc_segments(arcs))
    boundary = [(line[:2], line[2:]) for line in layers["CUT"]]
    changed = dict(layers)
    for layer in ("BEND_FRONT", "BEND_BACK"):
        changed[layer] = []
        for x, y, u, v in layers[layer]:
            a, b = (x, y), (u, v)
            line = QLineF(x, y, u, v)
            length = line.length()
            if length <= TOL:
                raise ValueError("A bend line has zero length.")
            cuts = [0.0, 1.0]
            direction = _sub(b, a)
            for c, d in boundary:
                kind, point = line.intersects(QLineF(*c, *d))
                if kind == QLineF.BoundedIntersection:
                    cuts.append(math.dist(a, (point.x(), point.y())) / length)
                elif abs(_cross(direction, _sub(c, a))) <= TOL * length and \
                        abs(_cross(direction, _sub(d, a))) <= TOL * length:
                    for p in (c, d):
                        t = ((p[0] - x) * direction[0] +
                             (p[1] - y) * direction[1]) / length ** 2
                        if 0 < t < 1:
                            cuts.append(t)
            for arc in arcs:
                cuts.extend(t for t, _ in _line_arc_intersections(a, b, arc))
            kept = []
            for lo, hi in _intervals(cuts, length):
                mid = _lerp(a, b, (lo + hi) / 2)
                on_boundary = any(
                    abs(_cross(_sub(d, c), _sub(mid, c))) <= TOL * math.dist(c, d)
                    and math.dist(c, mid) + math.dist(mid, d) <= math.dist(c, d) + TOL
                    for c, d in boundary)
                on_boundary = on_boundary or any(
                    abs(math.dist(mid, arc[:2]) - arc[2]) <= TOL and
                    _arc_fraction(arc, mid) is not None for arc in arcs)
                if contour.contains(QPointF(*mid)) or on_boundary:
                    if kept and (lo - kept[-1][1]) * length <= TOL:
                        kept[-1] = (kept[-1][0], hi)
                    else:
                        kept.append((lo, hi))
            if reject_split and len(kept) > 1:
                raise ValueError(
                    "The relief splits a bend line. Adjust the relief dimensions or offset.")
            for lo, hi in kept:
                changed[layer].append((*_lerp(a, b, lo), *_lerp(a, b, hi)))
    return changed


def _rounded_profile(kind, centre, diagonal, width, length, offset):
    """Return exact straight and circular boundaries, with an inside test."""
    dx, dy = diagonal
    cx = centre[0] + dx * offset
    cy = centre[1] + dy * offset
    radius = width if kind == "round" else width / 2
    half = 0 if kind == "round" else (length - width) / 2
    angle = math.atan2(dy, dx)
    left = (cx - dx * half, cy - dy * half)
    right = (cx + dx * half, cy + dy * half)
    arcs = [(*right, radius, angle - math.pi / 2, math.pi),
            (*left, radius, angle + math.pi / 2, math.pi)]
    lines = []
    if half > TOL:
        normal = (-dy * radius, dx * radius)
        lines = [((left[0] - normal[0], left[1] - normal[1]),
                  (right[0] - normal[0], right[1] - normal[1])),
                 ((right[0] + normal[0], right[1] + normal[1]),
                  (left[0] + normal[0], left[1] + normal[1]))]

    def contains(point):
        along = (point[0] - cx) * dx + (point[1] - cy) * dy
        closest = min(max(along, -half), half)
        return math.hypot(point[0] - cx - closest * dx,
                          point[1] - cy - closest * dy) < radius

    return lines, arcs, contains


def _arc_segments(arcs):
    segments = []
    for arc in arcs:
        count = max(1, math.ceil(arc[4] / (2 * math.pi) * 128))
        points = [_point_on_arc(arc, i / count) for i in range(count + 1)]
        segments.extend((*a, *b) for a, b in zip(points, points[1:])
                        if math.dist(a, b) > TOL)
    return segments


def _validate_face_edges(pattern, contour, lines, circles):
    """Reject missing face material outside the explicitly removed circles."""
    arcs = [(x, y, radius, start, math.pi)
            for (x, y), radius in circles for start in (0.0, math.pi)]
    for poly in pattern.polygons.values():
        points = [tuple(1000 * value for value in p) for p in poly]
        for a, b in zip(points, points[1:] + points[:1]):
            line = QLineF(*a, *b)
            length = line.length()
            if length <= TOL:
                raise ValueError("An unfolded face has a zero-length edge.")
            cuts = [0.0, 1.0]
            for x, y, u, v in lines:
                c, d = (x, y), (u, v)
                kind, point = line.intersects(QLineF(*c, *d))
                if kind == QLineF.BoundedIntersection:
                    cuts.append(math.dist(a, (point.x(), point.y())) / length)
                elif _overlap(a, b, c, d):
                    direction = _sub(b, a)
                    for p in (c, d):
                        t = ((p[0] - a[0]) * direction[0] +
                             (p[1] - a[1]) * direction[1]) / length ** 2
                        if 0 < t < 1:
                            cuts.append(t)
            for arc in arcs:
                cuts.extend(t for t, _ in _line_arc_intersections(a, b, arc))
            for lo, hi in _intervals(cuts, length):
                mid = _lerp(a, b, (lo + hi) / 2)
                if any(math.dist(mid, centre) <= radius + TOL
                       for centre, radius in circles):
                    continue
                on_boundary = any(
                    abs(_cross((u - x, v - y), (mid[0] - x, mid[1] - y))) <=
                    TOL * math.dist((x, y), (u, v)) and
                    math.dist((x, y), mid) + math.dist(mid, (u, v)) <=
                    math.dist((x, y), (u, v)) + TOL for x, y, u, v in lines)
                if not on_boundary and not contour.contains(QPointF(*mid)):
                    raise ValueError(
                        "The relief contour excludes part of an unfolded face. "
                        "Adjust the relief dimensions or growth direction.")


def _validate_line_arc_intersections(lines, arcs):
    for x, y, u, v in lines:
        a, b = (x, y), (u, v)
        for arc in arcs:
            for t, fraction in _line_arc_intersections(a, b, arc):
                if (min(t, 1 - t) * math.dist(a, b) > TOL or
                        min(fraction, 1 - fraction) * arc[2] * arc[4] > TOL):
                    raise ValueError("The cut contour has crossing lines and arcs.")


def apply_junction_reliefs(layers, pattern, circles):
    """Subtract selected junction circles together before validating the contour."""
    if not circles:
        raise ValueError("No junction reliefs selected.")
    for i, (centre, radius) in enumerate(circles):
        if not all(math.isfinite(x) for x in (*centre, radius)) or radius <= TOL:
            raise ValueError("Relief radius must be positive and finite.")
        if any(math.dist(centre, other) <= radius + other_radius + TOL
               for other, other_radius in circles[:i]):
            raise ValueError("Relief profiles overlap.")
    original = _contour_path(layers["CUT"], True)
    arcs = [(x, y, radius, start, math.pi)
            for (x, y), radius in circles for start in (0.0, math.pi)]
    arc_cuts = [[0.0, 1.0] for _ in arcs]
    kept_lines = []
    for x, y, u, v in layers["CUT"]:
        a, b = (x, y), (u, v)
        cuts = [0.0, 1.0]
        for i, arc in enumerate(arcs):
            for t, fraction in _line_arc_intersections(a, b, arc):
                cuts.append(t)
                arc_cuts[i].append(fraction)
        for lo, hi in _intervals(cuts, math.dist(a, b)):
            mid = _lerp(a, b, (lo + hi) / 2)
            if not any(math.dist(mid, centre) < radius for centre, radius in circles):
                kept_lines.append((*_lerp(a, b, lo), *_lerp(a, b, hi)))
    kept_arcs = []
    added = [0] * len(circles)
    for i, (arc, cuts) in enumerate(zip(arcs, arc_cuts)):
        for lo, hi in _intervals(cuts, arc[2] * arc[4]):
            mid = _point_on_arc(arc, (lo + hi) / 2)
            if original.contains(QPointF(*mid)):
                kept_arcs.append((arc[0], arc[1], arc[2],
                                  arc[3] + lo * arc[4], (hi - lo) * arc[4]))
                added[i // 2] += 1
    if not all(added):
        raise ValueError("A relief does not intersect the sheet boundary.")
    _validate_line_arc_intersections(kept_lines, kept_arcs)
    contour = contour_path(kept_lines + _arc_segments(kept_arcs))
    if len(contour.toSubpathPolygons()) != 1:
        raise ValueError("The relief disconnects the sheet or makes an enclosed hole.")
    _validate_face_edges(pattern, contour, kept_lines, circles)
    changed = dict(layers)
    changed["CUT"], changed["CUT_ARCS"] = kept_lines, kept_arcs
    return _trim_bends_to_contour(changed, True)


def apply_rounded_relief(layers, kind, centre, diagonal, width, length, offset):
    """Subtract a circle or capsule using exact line/arc intersections."""
    old_arcs = layers.get("CUT_ARCS", [])
    original = contour_path(layers["CUT"] + _arc_segments(old_arcs))
    lines, arcs, contains = _rounded_profile(
        kind, centre, diagonal, width, length, offset)
    boundary_lines = [((x, y), (u, v)) for x, y, u, v in layers["CUT"]]
    profile_line_cuts = [[0.0, 1.0] for _ in lines]
    profile_arc_cuts = [[0.0, 1.0] for _ in arcs]
    kept_lines = []

    def clip_line(a, b, collect=False):
        cuts = [0.0, 1.0]
        for i, (c, d) in enumerate(lines):
            for t, u in _line_intersections(a, b, c, d):
                cuts.append(t)
                if collect:
                    profile_line_cuts[i].append(u)
        for i, arc in enumerate(arcs):
            for t, u in _line_arc_intersections(a, b, arc):
                cuts.append(t)
                if collect:
                    profile_arc_cuts[i].append(u)
        kept = []
        length = math.dist(a, b)
        for lo, hi in _intervals(cuts, length):
            if not contains(_lerp(a, b, (lo + hi) / 2)):
                if kept and (lo - kept[-1][1]) * length <= TOL:
                    kept[-1] = (kept[-1][0], hi)
                else:
                    kept.append((lo, hi))
        return kept

    for a, b in boundary_lines:
        for lo, hi in clip_line(a, b, True):
            kept_lines.append((*_lerp(a, b, lo), *_lerp(a, b, hi)))
    added = 0
    for (a, b), cuts in zip(lines, profile_line_cuts):
        for lo, hi in _intervals(cuts, math.dist(a, b)):
            mid = _lerp(a, b, (lo + hi) / 2)
            if original.contains(QPointF(*mid)):
                kept_lines.append((*_lerp(a, b, lo), *_lerp(a, b, hi)))
                added += 1
    kept_arcs = list(old_arcs)
    for arc, cuts in zip(arcs, profile_arc_cuts):
        for lo, hi in _intervals(cuts, arc[2] * arc[4]):
            mid = _point_on_arc(arc, (lo + hi) / 2)
            if original.contains(QPointF(*mid)):
                kept_arcs.append((arc[0], arc[1], arc[2],
                                  arc[3] + lo * arc[4], (hi - lo) * arc[4]))
                added += 1
    if not added:
        raise ValueError("The relief does not intersect the sheet boundary.")
    contour = contour_path(kept_lines + _arc_segments(kept_arcs))
    if len(contour.toSubpathPolygons()) != 1:
        raise ValueError("The relief disconnects the sheet or makes an enclosed hole.")
    changed = dict(layers)
    changed["CUT"], changed["CUT_ARCS"] = kept_lines, kept_arcs
    for layer in ("BEND_FRONT", "BEND_BACK"):
        changed[layer] = []
        for x, y, u, v in layers[layer]:
            a, b = (x, y), (u, v)
            parts = [(a, b)]
            if not old_arcs:
                # The initial bend lines can extend outside the cut contour.
                line = QLineF(x, y, u, v)
                if line.length() <= TOL:
                    continue
                cuts = [0.0, 1.0]
                for c, d in boundary_lines:
                    intersection, point = line.intersects(QLineF(*c, *d))
                    if intersection == QLineF.BoundedIntersection:
                        cuts.append(math.dist(a, (point.x(), point.y())) / line.length())
                parts = [(_lerp(a, b, lo), _lerp(a, b, hi))
                         for lo, hi in _intervals(cuts, line.length())
                         if original.contains(QPointF(*_lerp(a, b, (lo + hi) / 2)))]
            kept = []
            for start, end in parts:
                for lo, hi in clip_line(start, end):
                    piece = (_lerp(start, end, lo), _lerp(start, end, hi))
                    if kept and math.dist(kept[-1][1], piece[0]) <= TOL:
                        kept[-1] = (kept[-1][0], piece[1])
                    else:
                        kept.append(piece)
            if len(kept) > 1:
                raise ValueError(
                    "The relief splits a bend line. Adjust the relief dimensions or offset.")
            for start, end in kept:
                changed[layer].append((*start, *end))
    return changed


def apply_relief(layers, profile):
    """Subtract a profile; return the new CUT and bend segments."""
    original = contour_path(layers["CUT"])
    if original.intersected(profile).isEmpty():
        raise ValueError("The relief does not intersect the sheet.")
    result = original.subtracted(profile)
    cut = path_segments(result)
    contour_path(cut)
    if len(result.toSubpathPolygons()) != 1:
        raise ValueError("The relief disconnects the sheet or makes an enclosed hole.")
    changed = dict(layers)
    changed["CUT"] = cut
    for layer in ("BEND_FRONT", "BEND_BACK"):
        changed[layer] = []
        for x, y, u, v in layers[layer]:
            line = QLineF(x, y, u, v)
            cuts = [0.0, 1.0]
            for a, b, c, d in cut:
                kind, point = line.intersects(QLineF(a, b, c, d))
                if kind == QLineF.BoundedIntersection and line.length() > TOL:
                    cuts.append(math.hypot(point.x() - x, point.y() - y) / line.length())
            cuts.sort()
            kept = []
            for lo, hi in zip(cuts, cuts[1:]):
                if (hi - lo) * line.length() <= TOL:
                    continue
                mid = (lo + hi) / 2
                if result.contains(QPointF(x + (u - x) * mid, y + (v - y) * mid)):
                    if kept and (lo - kept[-1][1]) * line.length() <= TOL:
                        kept[-1] = (kept[-1][0], hi)
                    else:
                        kept.append((lo, hi))
            if len(kept) > 1:
                raise ValueError(
                    "The relief splits a bend line. Adjust the relief dimensions or offset.")
            for lo, hi in kept:
                changed[layer].append((x + (u - x) * lo, y + (v - y) * lo,
                                       x + (u - x) * hi, y + (v - y) * hi))
    return changed
