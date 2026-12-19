# SPDX-License-Identifier: GPL-3.0-or-later
"""Export bending patterns in millimetres."""


def save(path, groups, arcs=(), circles=()):
    import ezdxf

    doc = ezdxf.new("R2000", units=4)
    doc.linetypes.add("DASHED", [0.75, 0.5, -0.25])
    model = doc.modelspace()
    count = 0
    for group in groups:
        layer, lines = group[:2]
        linetype = group[2] if len(group) > 2 else "CONTINUOUS"
        color = group[3] if len(group) > 3 else 7
        doc.layers.new(layer, dxfattribs={"color": color, "linetype": linetype})
        for x0, y0, x1, y1 in lines:
            model.add_line((x0, y0), (x1, y1), dxfattribs={"layer": layer})
            count += 1
    for layer, cx, cy, radius, start, end in arcs:
        model.add_arc((cx, cy), radius, start, end, dxfattribs={"layer": layer})
        count += 1
    for layer, cx, cy, radius in circles:
        model.add_circle((cx, cy), radius, dxfattribs={"layer": layer})
        count += 1
    doc.saveas(path)
    return count
