# SPDX-License-Identifier: GPL-3.0-or-later
"""Read connected mesh faces and their marked edges for :mod:`unfold`."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Model:
    verts: list[tuple[float, float, float]] = field(default_factory=list)
    vertex_objs: list = field(default_factory=list)
    faces: list[list[int]] = field(default_factory=list)
    holes: list[list[list[int]]] = field(default_factory=list)
    hole_edges: list[list[list]] = field(default_factory=list)
    face_objs: list = field(default_factory=list)
    fixed: int = 0
    rips: list[tuple[int, int]] = field(default_factory=list)
    bends: list[tuple[int, int]] | None = None
    warnings: list[str] = field(default_factory=list)


def _neighbours(face):
    loop = face.loop
    for k, a in enumerate(loop):
        b = loop[(k + 1) % len(loop)]
        edge = next((e for e in a.edges if e.has(b)), None)
        if edge is None:
            raise ValueError("Face boundary has no mesh edge")
        for other in edge.faces:
            if other is not face:
                yield other


def collect(fixed, rip_edges=(), bend_edges=None) -> Model:
    """The part around ``fixed`` (a ``core.mesh.Face``), ready to unfold.

    Faces are reached across shared edges, so two faces that only touch at a
    corner are not one part. ``bend_edges=None`` means automatic bends;
    an empty collection means no bends were marked."""
    model = Model()
    index: dict[int, int] = {}      # id(Vertex) -> vertex index

    def vid(v) -> int:
        i = index.get(id(v))
        if i is None:
            i = index[id(v)] = len(model.verts)
            p = v.position
            model.verts.append((p.x(), p.y(), p.z()))
            model.vertex_objs.append(v)
        return i

    seen = {fixed}
    order = [fixed]
    for face in order:
        for other in _neighbours(face):
            if other not in seen:
                seen.add(other)
                order.append(other)

    for face in order:
        model.faces.append([vid(v) for v in face.loop])
        model.holes.append([[vid(v) for v in loop] for loop in face.hole_loops])
        face_edges = []
        for loop in face.hole_loops:
            edges = []
            for i, vertex in enumerate(loop):
                other = loop[(i + 1) % len(loop)]
                edge = next((e for e in vertex.edges if e.has(other)), None)
                if edge is None:
                    raise ValueError("A hole boundary has no mesh edge")
                edges.append(edge)
            face_edges.append(edges)
        model.hole_edges.append(face_edges)
        model.face_objs.append(face)
    model.fixed = 0

    def pairs(edges):
        out = []
        for e in edges:
            i, j = index.get(id(e.v0)), index.get(id(e.v1))
            if i is not None and j is not None:
                out.append((i, j))
        return out

    model.rips = pairs(rip_edges)
    model.bends = None if bend_edges is None else pairs(bend_edges)
    return model
