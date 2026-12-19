# SPDX-License-Identifier: GPL-3.0-or-later
"""Export rolling patterns with millimetre units and true DXF curves."""
from __future__ import annotations

import math

from .rolling import Pattern


def save(path, pattern: Pattern) -> int:
    import ezdxf

    doc = ezdxf.new("R2000")
    doc.units = 4
    doc.layers.new("CUT")
    model = doc.modelspace()
    attrs = {"layer": "CUT"}
    for x0, y0, x1, y1 in pattern.lines:
        model.add_line((x0, y0), (x1, y1), dxfattribs=attrs)
    for x, y, radius, start, sweep in pattern.arcs:
        model.add_arc((x, y), radius, math.degrees(start),
                      math.degrees(start + sweep), dxfattribs=attrs)
    for controls in pattern.splines:
        model.add_open_spline(controls, degree=3, dxfattribs=attrs)
    doc.saveas(path)
    return len(pattern.lines) + len(pattern.arcs) + len(pattern.splines)
