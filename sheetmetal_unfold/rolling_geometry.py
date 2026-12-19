# SPDX-License-Identifier: GPL-3.0-or-later
"""Read circular mesh curves for the rolling calculation."""
from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtGui import QVector3D

from core.curve_segments import read_curve

from .rolling import Section, material_sweep


@dataclass(frozen=True)
class Geometry:
    section: Section
    arrow_origin: QVector3D
    outward: QVector3D


def _dot(a, b):
    return QVector3D.dotProduct(a, b)


def read_geometry(mesh, first_edge, second_edge, seam, gap_mm: float) -> Geometry:
    if first_edge not in mesh.edges or second_edge not in mesh.edges:
        raise ValueError("Select both circular curves.")
    first = read_curve(mesh, first_edge)
    second = read_curve(mesh, second_edge)
    if first is None or second is None:
        raise ValueError("Both selections must be recognisable circular curves.")
    if first_edge.curve == second_edge.curve:
        raise ValueError("Select two different curves.")
    if first.closed != second.closed:
        raise ValueError("Select two circles or two open arcs.")
    far = max(abs(value) for shape in (first, second)
              for vertex in shape.verts
              for value in (vertex.position.x(), vertex.position.y(), vertex.position.z()))
    tol = max(1e-8, 8 * 2**-23 * max(far, first.radius, second.radius))
    if QVector3D.crossProduct(first.normal, second.normal).length() * max(
            first.radius, second.radius) > tol:
        raise ValueError("The two curves must lie in parallel planes.")
    displacement = second.center - first.center
    normal = QVector3D(first.normal)
    height = _dot(displacement, normal)
    if height < 0:
        normal = -normal
        height = -height
    if height <= 1e-7:
        raise ValueError("The two curves must lie in different planes.")
    def radial(point, shape):
        diff = point - shape.center
        axial = _dot(diff, normal)
        planar = diff - normal * axial
        if abs(axial) > tol or abs(planar.length() - shape.radius) > tol:
            raise ValueError("The seam must end on both selected curves.")
        return planar.normalized()

    if first.closed:
        if seam not in mesh.edges or seam in first.edges or seam in second.edges:
            raise ValueError("Select the straight seam between the circles.")
        if getattr(seam, "curve", None) is not None:
            raise ValueError("The seam must be a straight edge.")
        a, b = seam.a, seam.b
        try:
            u = radial(a, first)
            other = radial(b, second)
        except ValueError:
            u = radial(b, first)
            other = radial(a, second)
        if (u - other).length() * max(first.radius, second.radius) > tol:
            raise ValueError("The seam must follow a cone generator.")
        start, sweep = material_sweep(max(first.radius, second.radius) * 1000, gap_mm)
        arrow_angle = 0.0
    else:
        u = radial(first.verts[0].position, first)
        end = radial(first.verts[-1].position, first)
        endpoints = [radial(second.verts[0].position, second),
                     radial(second.verts[-1].position, second)]
        radius = max(first.radius, second.radius)
        if (min((u - p).length() for p in endpoints) * radius > tol or
                min((end - p).length() for p in endpoints) * radius > tol or
                abs(first.sweep - second.sweep) * radius > tol):
            raise ValueError("Arc endpoints must lie on corresponding generators.")
        sweep = first.sweep
        start = 0.0 if _dot(first.normal, normal) > 0 else -sweep
        arrow_angle = start + sweep / 2
    v = QVector3D.crossProduct(normal, u)
    if not first.closed:
        expected_midpoint = u * math.cos(arrow_angle) + v * math.sin(arrow_angle)
        actual_midpoint = (second.u * math.cos(second.sweep / 2)
                           + second.v * math.sin(second.sweep / 2))
        if (expected_midpoint - actual_midpoint).length() * max(
                first.radius, second.radius) > tol:
            raise ValueError("The arcs must cover the same generators.")
    dx, dy = _dot(displacement, u), _dot(displacement, v)
    section = Section(first.radius * 1000, second.radius * 1000,
                      dx * 1000, dy * 1000, height * 1000, start, sweep)
    radial_direction = u * math.cos(arrow_angle) + v * math.sin(arrow_angle)
    tangent = -u * math.sin(arrow_angle) + v * math.cos(arrow_angle)
    generator = displacement + (second.radius - first.radius) * radial_direction
    outward = QVector3D.crossProduct(tangent, generator).normalized()
    origin = first.center + first.radius * radial_direction
    return Geometry(section, origin, outward)
