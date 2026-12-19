# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure flat-pattern maths for the Sheet Metal Unfold plugin (no Qt, no mesh).

The input is plain data — vertex positions, faces as loops of vertex indices,
a fixed face, the rip edges and (optionally) the bend edges — so the maths is
tested on its own.

Model (press-brake mode): the mesh is the sharp *mould-line* shape of the part.
Unfolding walks a spanning tree from the fixed face, rotating each neighbour
about the shared edge into the plane, then pulls it toward its parent by the
bend deduction ``BD = 2·tan(α/2)·(R + t_s) − α·(R + K·T)``, where ``t_s`` is
``T`` when the mesh is outside that bend and zero when it is inside.

Not done yet: calender mode, one merged outline across the bends, and bends
that close a loop without a rip.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

FLAT_TOL = math.radians(0.5)    # below this two faces are one flat piece
MAX_BEND = math.radians(170.0)  # tan(α/2) blows up near 180°

LAYER_CUT = "CUT"
LAYER_BEND_FRONT = "BEND_FRONT"
LAYER_BEND_BACK = "BEND_BACK"


@dataclass
class Params:
    thickness: float = 0.002     # T, metres
    radius: float = 0.002        # inside bend radius R, metres
    k_factor: float = 0.38
    growth_sign: int = 1        # direction relative to the fixed face normal


@dataclass
class Bend:
    edge: tuple[int, int]
    angle: float                 # signed radians, 0 = coplanar (no line)
    layer: str
    deduction: float
    line: tuple[tuple[float, float], tuple[float, float]]
    parent_edge: tuple[tuple[float, float], tuple[float, float]]
    child_edge: tuple[tuple[float, float], tuple[float, float]]


@dataclass
class Pattern:
    polygons: dict[int, list[tuple[float, float]]] = field(default_factory=dict)
    bends: list[Bend] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    rip_suggestions: list[tuple[int, int]] = field(default_factory=list)
    unreached: list[int] = field(default_factory=list)
    loops: dict[int, list[int]] = field(default_factory=dict, repr=False)
    holes: dict[int, list[list[tuple[float, float]]]] = field(default_factory=dict)

    def layers(self, scale: float = 1.0) -> dict[str, list[tuple[float, float, float, float]]]:
        """Line segments ``(x0, y0, x1, y1)`` per layer, multiplied by
        ``scale`` (1000 to go from metres to millimetres)."""
        out: dict[str, list] = {
            LAYER_CUT: [], LAYER_BEND_FRONT: [], LAYER_BEND_BACK: []}

        def add(layer, p, q):
            out[layer].append((p[0] * scale, p[1] * scale, q[0] * scale, q[1] * scale))

        crossed = {frozenset(b.edge) for b in self.bends}
        cuts = []
        for fi, poly in self.polygons.items():
            loop = self.loops[fi]
            for k in range(len(poly)):
                j = (k + 1) % len(poly)
                if frozenset((loop[k], loop[j])) not in crossed:
                    cuts.append([poly[k], poly[j], loop[k], loop[j]])

        def incident(vertex, point):
            return [(segment, end) for segment in cuts for end in (0, 1)
                    if segment[end + 2] == vertex and
                    _dist(segment[end], point) < 1e-10]

        connectors = []
        for b in self.bends:
            if abs(b.angle) < FLAT_TOL:
                continue
            add(b.layer, *b.line)
            for vertex, p, q in zip(b.edge, b.parent_edge, b.child_edge):
                if _dist(p, q) <= 1e-12:
                    continue
                parent, child = incident(vertex, p), incident(vertex, q)
                if len(parent) == 1 and len(child) == 1:
                    ps, pi = parent[0]
                    cs, ci = child[0]
                    if ps is not cs and _on_segment(q, p, ps[1 - pi]) and \
                            _on_segment(p, q, cs[1 - ci]):
                        ps[pi] = q
                        continue
                    if ps is not cs:
                        parent_direction = _sub(ps[1 - pi], p)
                        child_direction = _sub(cs[1 - ci], q)
                        cross = abs(parent_direction[0] * child_direction[1] -
                                    parent_direction[1] * child_direction[0])
                        if cross > 1e-10 * _len(parent_direction) * _len(child_direction):
                            if _on_segment(q, p, ps[1 - pi]):
                                ps[pi] = q
                                continue
                            if _on_segment(p, q, cs[1 - ci]):
                                cs[ci] = p
                                continue
                connectors.append((vertex, p, q))
        consumed = set()
        for i, (vertex, p, q) in enumerate(connectors):
            matches = [(j, other_q) for j, (other_vertex, other_p, other_q)
                       in enumerate(connectors) if j != i
                       and other_vertex == vertex and _dist(p, other_p) < 1e-10]
            if len(matches) != 1:
                continue
            j, other_q = matches[0]
            if j in consumed:
                continue
            d1, d2 = _sub(q, p), _sub(other_q, p)
            if abs(d1[0] * d2[1] - d1[1] * d2[0]) <= 1e-10 * _len(d1) * _len(d2):
                continue
            first, second = incident(vertex, q), incident(vertex, other_q)
            if len(first) != 1 or len(second) != 1:
                continue
            a, ai = first[0]
            b, bi = second[0]
            if a is b or not _on_segment(p, q, a[1 - ai]) or \
                    not _on_segment(p, other_q, b[1 - bi]):
                continue
            a[ai] = p
            b[bi] = p
            consumed.update((i, j))
        for i, (_, p, q) in enumerate(connectors):
            if i not in consumed:
                add(LAYER_CUT, p, q)
        for p, q, _, _ in cuts:
            if _dist(p, q) > 1e-12:
                add(LAYER_CUT, p, q)
        return out


# ---- small vector helpers ---------------------------------------------------

def _sub(a, b): return tuple(x - y for x, y in zip(a, b))
def _dot(a, b): return sum(x * y for x, y in zip(a, b))
def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])
def _len(a): return math.sqrt(_dot(a, a))
def _unit(a):
    n = _len(a)
    return tuple(x / n for x in a) if n > 1e-15 else a
def _dist(a, b): return math.hypot(a[0] - b[0], a[1] - b[1])


def _on_segment(point, start, end):
    length = _dist(start, end)
    if length <= 1e-12:
        return False
    cross = ((point[0] - start[0]) * (end[1] - start[1]) -
             (point[1] - start[1]) * (end[0] - start[0]))
    return (abs(cross) <= 1e-10 * length and
            _dist(start, point) + _dist(point, end) <= length + 1e-10)


def face_normal(verts, loop):
    """Newell's normal of a face loop (unit length)."""
    nx = ny = nz = 0.0
    for k in range(len(loop)):
        a = verts[loop[k]]
        b = verts[loop[(k + 1) % len(loop)]]
        nx += (a[1] - b[1]) * (a[2] + b[2])
        ny += (a[2] - b[2]) * (a[0] + b[0])
        nz += (a[0] - b[0]) * (a[1] + b[1])
    return _unit((nx, ny, nz))


def bend_deduction(signed_angle: float, params: Params) -> float:
    """Deduction from the sharp mesh, using its local side of the bend."""
    angle = abs(signed_angle)
    if angle < FLAT_TOL:
        return 0.0
    angle = min(angle, MAX_BEND)
    offset = params.thickness if signed_angle * params.growth_sign > 0 else 0.0
    setback = math.tan(angle / 2.0) * (params.radius + offset)
    allowance = angle * (params.radius + params.k_factor * params.thickness)
    return 2.0 * setback - allowance


def _angle(n1, n2) -> float:
    return math.acos(max(-1.0, min(1.0, _dot(n1, n2))))


# ---- the unfolding ----------------------------------------------------------

def unfold(verts, faces, fixed: int, rips=(), bends=None,
           params: Params | None = None, holes=None) -> Pattern:
    """Unfold ``faces`` (loops of indices into ``verts``) about ``fixed``.

    ``rips``: ``(i, j)`` vertex pairs that are cut. ``bends``: ``(i, j)``
    pairs the user marked as bends; ``None`` means every non-rip edge is one.
    With ``bends`` given, a non-coplanar edge that is neither a bend nor a rip
    is not crossed and is reported, so the user decides."""
    params = params or Params()
    if params.growth_sign not in (-1, 1):
        raise ValueError("The sheet growth direction must be +1 or -1.")
    holes = holes if holes is not None else [[] for _ in faces]
    rip_keys = {frozenset(r) for r in rips}
    bend_keys = None if bends is None else {frozenset(b) for b in bends}
    normals = [face_normal(verts, f) for f in faces]
    for fi, loops in enumerate(holes):
        if not loops:
            continue
        if _len(normals[fi]) < 0.5:
            raise ValueError(f"Face {fi + 1}: cannot determine a plane for the holes.")
        origin = verts[faces[fi][0]]
        for loop in loops:
            far = max(abs(value) for index in loop for value in verts[index])
            tolerance = max(1e-9, 3 * (2 ** -23) * far)
            if any(abs(_dot(_sub(verts[index], origin), normals[fi])) > tolerance
                   for index in loop):
                raise ValueError(f"Face {fi + 1}: a hole is not in the plane of the face.")

    edge_faces: dict[frozenset, list[int]] = {}
    for fi, loop in enumerate(faces):
        for k in range(len(loop)):
            key = frozenset((loop[k], loop[(k + 1) % len(loop)]))
            edge_faces.setdefault(key, []).append(fi)

    pattern = Pattern()
    pattern.loops = {fi: list(f) for fi, f in enumerate(faces)}
    coords: dict[int, dict[int, tuple[float, float]]] = {}

    f0 = faces[fixed]
    u = _unit(_sub(verts[f0[1]], verts[f0[0]]))
    w = _cross(normals[fixed], u)
    origin = verts[f0[0]]
    coords[fixed] = {
        i: (_dot(_sub(verts[i], origin), u), _dot(_sub(verts[i], origin), w))
        for i in f0 + [i for loop in holes[fixed] for i in loop]}

    queue = deque([fixed])
    tree_edges: set[frozenset] = set()
    refused: set[frozenset] = set()
    while queue:
        pi = queue.popleft()
        loop = faces[pi]
        for k in range(len(loop)):
            a, b = loop[k], loop[(k + 1) % len(loop)]
            key = frozenset((a, b))
            if key in rip_keys:
                continue
            sharing = edge_faces[key]
            if len(sharing) != 2:
                if len(sharing) > 2 and key not in refused:
                    refused.add(key)
                    pattern.warnings.append(f"edge {a}-{b} is non-manifold, not crossed")
                continue
            ci = sharing[0] if sharing[1] == pi else sharing[1]
            child_loop = faces[ci]
            if any(child_loop[i] == a and child_loop[(i + 1) % len(child_loop)] == b
                   for i in range(len(child_loop))):
                if key not in refused:
                    refused.add(key)
                    pattern.warnings.append(
                        f"edge {a}-{b} has inconsistent face orientation")
                continue
            if ci in coords:
                continue
            angle = _angle(normals[pi], normals[ci])
            if (bend_keys is not None and angle >= FLAT_TOL
                    and key not in bend_keys):
                if key not in refused:
                    refused.add(key)
                    pattern.warnings.append(
                        f"edge {a}-{b} is a corner that is neither a bend nor a rip")
                continue
            _place_child(verts, faces, holes, normals, coords, pattern, params,
                         pi, ci, a, b, angle)
            tree_edges.add(key)
            queue.append(ci)

    pattern.polygons = {fi: [coords[fi][i] for i in faces[fi]] for fi in coords}
    pattern.holes = {fi: [[coords[fi][i] for i in loop] for loop in holes[fi]]
                     for fi in coords}
    pattern.unreached = [fi for fi in range(len(faces)) if fi not in coords]
    _check_closures(verts, edge_faces, rip_keys | refused, tree_edges, coords,
                    pattern, params, normals)
    return pattern


def _place_child(verts, faces, holes, normals, coords, pattern, params, pi, ci, a, b, angle):
    pa, pb = coords[pi][a], coords[pi][b]
    d2 = _unit((pb[0] - pa[0], pb[1] - pa[1], 0.0))[:2]
    perp = (-d2[1], d2[0])
    pts = [coords[pi][i] for i in faces[pi]]
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    side = 1.0 if (cx - pa[0]) * perp[0] + (cy - pa[1]) * perp[1] >= 0 else -1.0

    e3 = _unit(_sub(verts[b], verts[a]))
    w3 = _cross(normals[ci], e3)
    st = {i: (_dot(_sub(verts[i], verts[a]), e3), _dot(_sub(verts[i], verts[a]), w3))
          for i in faces[ci] + [i for loop in holes[ci] for i in loop]}
    flip = 1.0 if sum(st[i][1] for i in faces[ci]) >= 0 else -1.0

    signed_angle = math.atan2(-_dot(e3, _cross(normals[pi], normals[ci])),
                              _dot(normals[pi], normals[ci]))
    bd = bend_deduction(signed_angle, params)

    # The child lies on the far side of the bend line; the deduction pulls it back.
    placed = {}
    for i, (s, t) in st.items():
        off = -side * flip * t + side * bd
        placed[i] = (pa[0] + s * d2[0] + off * perp[0],
                     pa[1] + s * d2[1] + off * perp[1])
    coords[ci] = placed

    ca, cb = placed[a], placed[b]

    def mid(p, q):
        return ((p[0] + q[0]) / 2.0, (p[1] + q[1]) / 2.0)

    pattern.bends.append(Bend(
        edge=(a, b), angle=signed_angle if angle >= FLAT_TOL else 0.0,
        layer=(LAYER_BEND_FRONT if signed_angle > 0 else LAYER_BEND_BACK)
        if angle >= FLAT_TOL else LAYER_CUT,
        deduction=bd, line=(mid(pa, ca), mid(pb, cb)),
        parent_edge=(pa, pb), child_edge=(ca, cb)))


def _check_closures(verts, edge_faces, skip, tree_edges, coords, pattern, params, normals):
    """A non-tree, non-rip edge whose two sides land apart needs a rip."""
    for key, sharing in edge_faces.items():
        if key in skip or key in tree_edges or len(sharing) != 2:
            continue
        f1, f2 = sharing
        if f1 not in coords or f2 not in coords:
            continue
        i, j = tuple(key)
        loop = pattern.loops[f1]
        if not any(loop[n] == i and loop[(n + 1) % len(loop)] == j
                   for n in range(len(loop))):
            i, j = j, i
        e3 = _unit(_sub(verts[j], verts[i]))
        signed_angle = math.atan2(-_dot(e3, _cross(normals[f1], normals[f2])),
                                  _dot(normals[f1], normals[f2]))
        slack = abs(bend_deduction(signed_angle, params)) + 1e-6
        gap = max(_dist(coords[f1][i], coords[f2][i]), _dist(coords[f1][j], coords[f2][j]))
        if gap > slack:
            pattern.rip_suggestions.append((i, j))
            pattern.warnings.append(f"edge {i}-{j} closes a loop: add a rip")
