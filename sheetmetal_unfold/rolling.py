# SPDX-License-Identifier: GPL-3.0-or-later
"""Geometry for developing a rolled surface; distances are in millimetres."""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Section:
    """Two parallel circular sections in coordinates local to the first.

    The first centre is the origin; the second is ``(dx, dy, height)``.
    Corresponding points have the same polar angle. ``start`` and ``sweep``
    describe the material, not the gap.
    """
    radius0: float
    radius1: float
    dx: float
    dy: float
    height: float
    start: float
    sweep: float


@dataclass(frozen=True)
class Pattern:
    lines: list[tuple[float, float, float, float]]
    arcs: list[tuple[float, float, float, float, float]]
    splines: tuple[tuple[tuple[float, float], ...], ...] = ()
    sampled_error: float = 0.0


def _validate(section: Section, thickness: float, k: float) -> None:
    if not all(math.isfinite(x) for x in (
            section.radius0, section.radius1, section.dx, section.dy,
            section.height, section.start, section.sweep, thickness, k)):
        raise ValueError("The rolling geometry and parameters must be finite.")
    if min(section.radius0, section.radius1, section.height, thickness) <= 0:
        raise ValueError("The radii, height and thickness must be positive.")
    if not 0 <= k <= 1 or not 0 < section.sweep <= 2 * math.pi:
        raise ValueError("Invalid K-factor or arc sweep.")


def develop_concentric(section: Section, thickness: float, k: float,
                        grow_outward: bool) -> Pattern:
    """Develop a right cylinder or cone with an exact circular contour.

    The surface represented by the sections is the inner surface when the
    thickness grows outward, otherwise it is the outer surface.
    """
    _validate(section, thickness, k)
    if math.hypot(section.dx, section.dy) > 1e-9:
        raise ValueError("The sections are eccentric, not concentric.")
    offset = thickness * (k if grow_outward else -(1 - k))
    dr = section.radius1 - section.radius0
    length = math.hypot(section.height, dr)
    r0 = section.radius0 + offset * section.height / length
    r1 = section.radius1 + offset * section.height / length
    if min(r0, r1) <= 0:
        raise ValueError("The neutral surface crosses the cone axis.")
    if abs(dr) < 1e-12:
        width = r0 * section.sweep
        return Pattern([(0, 0, width, 0), (width, 0, width, length),
                        (width, length, 0, length), (0, length, 0, 0)], [])
    ratio = abs(dr) / length
    arc0, arc1 = r0 / ratio, r1 / ratio
    angle = section.sweep * ratio
    x0, y0 = arc0 * math.cos(angle), arc0 * math.sin(angle)
    x1, y1 = arc1 * math.cos(angle), arc1 * math.sin(angle)
    return Pattern([(arc0, 0, arc1, 0), (x0, y0, x1, y1)],
                   [(0, 0, arc0, 0, angle), (0, 0, arc1, 0, angle)])


def material_sweep(radius: float, gap: float) -> tuple[float, float]:
    """Start angle and sweep for a chord-width gap centred on angle zero."""
    if not math.isfinite(radius) or not math.isfinite(gap):
        raise ValueError("The radius and gap must be finite.")
    if radius <= 0 or gap < 0 or gap >= 2 * radius:
        raise ValueError("The gap must be non-negative and smaller than the diameter.")
    half_angle = math.asin(gap / (2 * radius))
    return half_angle, 2 * math.pi - 2 * half_angle


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def _scale(a, factor):
    return tuple(x * factor for x in a)


def _rates(section: Section, offset: float, theta: float):
    """Rates in the orthonormal frame along and across each generator."""
    c, s = math.cos(theta), math.sin(theta)
    e, tangent = (c, s, 0), (-s, c, 0)
    dr = section.radius1 - section.radius0
    g = (section.dx + dr * c, section.dy + dr * s, section.height)
    length = math.sqrt(_dot(g, g))
    v = _scale(g, 1 / length)
    length_rate = dr * _dot(v, tangent)
    dv = _scale(_add(_scale(tangent, dr), _scale(v, -length_rate)), 1 / length)
    projection = _dot(tangent, v)
    w0 = _add(tangent, _scale(v, -projection))
    norm = math.sqrt(_dot(w0, w0))
    if norm < 1e-10:
        raise ValueError("The surface is too close to a degenerate cone.")
    w = _scale(w0, 1 / norm)
    raw = _cross(tangent, v)
    normal = _scale(raw, 1 / norm)
    raw_rate = _add(_cross(_scale(e, -1), v), _cross(tangent, dv))
    norm_rate = _dot(normal, raw_rate)
    normal_rate = _scale(_add(raw_rate, _scale(normal, -norm_rate)), 1 / norm)
    edge_rate = _add(_scale(tangent, section.radius0), _scale(normal_rate, offset))
    along = _dot(edge_rate, v)
    across = _dot(edge_rate, w)
    turn = _dot(dv, w)
    if min(across, across + length * turn) <= 0:
        raise ValueError("The neutral surface has a singularity within the sheet.")
    return length, length_rate, along, across, turn


def _derivative(section, offset, theta, state):
    _, _, along, across, turn = _rates(section, offset, theta)
    c, s = math.cos(state[0]), math.sin(state[0])
    return (turn, along * c - across * s, along * s + across * c)


def _rk4(section, offset, theta, state, step):
    f = lambda t, y: _derivative(section, offset, t, y)
    a = f(theta, state)
    b = f(theta + step / 2, _add(state, _scale(a, step / 2)))
    c = f(theta + step / 2, _add(state, _scale(b, step / 2)))
    d = f(theta + step, _add(state, _scale(c, step)))
    return _add(state, _scale(_add(_add(a, _scale(b, 2)),
                                  _add(_scale(c, 2), d)), step / 6))


def _edge_state(section, offset, theta, state, side):
    length, length_rate, along, across, turn = _rates(section, offset, theta)
    c, s = math.cos(state[0]), math.sin(state[0])
    if side:
        point = (state[1] + length * c, state[2] + length * s)
        along += length_rate
        across += length * turn
    else:
        point = state[1:3]
    return point, (along * c - across * s, along * s + across * c)


def _bezier_point(points, u):
    return tuple((1-u)**3 * points[0][i] + 3*(1-u)**2*u * points[1][i]
                 + 3*(1-u)*u*u * points[2][i] + u**3 * points[3][i]
                 for i in range(2))


def develop_eccentric(section: Section, thickness: float, k: float,
                      grow_outward: bool, tolerance: float = .01) -> Pattern:
    """Numerically develop a parallel-section eccentric cone or cylinder.

    Cubic Bézier curves approximate the developed edges; the routine checks
    integration convergence and sampled interpolation error on each span.
    """
    _validate(section, thickness, k)
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("The spline tolerance must be positive and finite.")
    offset = thickness * (k if grow_outward else -(1-k))
    curves = [[], []]
    measured = []

    def subdivide(theta, state, step, depth):
        half = _rk4(section, offset, theta, state, step / 2)
        end = _rk4(section, offset, theta + step / 2, half, step / 2)
        whole = _rk4(section, offset, theta, state, step)
        quarter = _rk4(section, offset, theta, state, step / 4)
        three_quarters = _rk4(section, offset, theta + step / 2, half, step / 4)
        spans = []
        errors = []
        integration_error = max(abs(a - b) for a, b in zip(end[1:], whole[1:]))
        integration_error += abs(end[0] - whole[0]) * max(
            section.radius0, section.radius1, section.height,
            abs(section.dx), abs(section.dy))
        acceptable = integration_error <= tolerance * step / section.sweep / 20
        for side in (0, 1):
            p0, d0 = _edge_state(section, offset, theta, state, side)
            p1, d1 = _edge_state(section, offset, theta + step, end, side)
            controls = (p0, _add(p0, _scale(d0, step / 3)),
                        _add(p1, _scale(d1, -step / 3)), p1)
            for u, actual_state in ((.25, quarter), (.5, half), (.75, three_quarters)):
                expected, _ = _edge_state(section, offset, theta + step * u, actual_state, side)
                estimate = _bezier_point(controls, u)
                error = math.dist(expected, estimate)
                errors.append(error)
                if error > tolerance / 4:
                    acceptable = False
            spans.append(controls)
        if acceptable:
            measured.extend(errors)
            for side in (0, 1):
                curves[side].append(spans[side])
            return end
        if depth >= 18:
            raise ValueError("The requested spline tolerance could not be reached.")
        mid = subdivide(theta, state, step / 2, depth + 1)
        return subdivide(theta + step / 2, mid, step / 2, depth + 1)

    state = (0.0, 0.0, 0.0)
    start = section.start
    for i in range(8):
        step = section.sweep / 8
        state = subdivide(start + i * step, state, step, 0)
    begin0, end0 = curves[0][0][0], curves[0][-1][-1]
    begin1, end1 = curves[1][0][0], curves[1][-1][-1]
    return Pattern([(*begin0, *begin1), (*end0, *end1)], [],
                   tuple(curves[0] + curves[1]), max(measured, default=0))
