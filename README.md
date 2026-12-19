# Sheet Metal Unfold

An experimental [IngeTrazo](https://github.com/ingelibre/ingetrazo) plugin
that develops sheet-metal patterns from a mesh and exports them to DXF. It
has separate workflows for press-brake bending and rolling.

> **Testing version:** results, bend directions, dimensions and cut contours
> must be checked independently before fabrication. The plugin has not yet
> been validated across a wide range of real parts and machines.

## What it can do

### Press-brake bending

- Unfold connected mesh faces from a fixed face, using a specified thickness,
  bend radius, K-factor and direction of thickness growth.
- Mark bend edges manually or detect non-coplanar internal edges automatically.
- Mark rip edges where the mesh must open. Suspected missing rips are shown in
  red in the 3D view; marked rips are green. The plugin does not choose or
  apply rips automatically.
- Preview the pattern, list bend angles and add individually configured square,
  round, obround or constant-width corner reliefs where supported. Boundary
  junctions of more than two bends support centred round reliefs.
- Include supported holes in the pattern and export DXF cut and bend layers:
  `CUT`, `BEND_FRONT` and `BEND_BACK`. Bend lines are clipped to the cut
  contour.

### Rolling

- Develop cylinders and right or eccentric cones defined by two circular
  boundaries in parallel planes, with thickness and K-factor.
- Use two closed circles and a straight generator to define the centre of a
  gap, or two matching open arcs whose ends lie on corresponding generators.
- Preview and export the cut contour to DXF. Straight cylinders and right
  cones use lines and arcs; eccentric cones use splines.

## Installation

1. Download this repository using **Code > Download ZIP** and extract it.
2. In IngeTrazo, choose **Extensions > Open plugins folder**.
3. Copy the `sheetmetal_unfold` folder from the extracted download into the
   plugins folder. Its `__init__.py` must be directly inside
   `plugins/sheetmetal_unfold`.
4. Restart IngeTrazo and open the **Sheet Metal** tab in the side tray.

On Windows, the user plugins folder is normally
`%APPDATA%\ingetrazo\plugins\`. Keep the whole plugin folder together, not
just `__init__.py`.

The plugin depends on IngeTrazo's Python environment, including PySide6,
NumPy and ezdxf. It is not a standalone application. IngeTrazo's plugin API
is still evolving, so compatibility with other versions is not guaranteed.
Automated tests have been run against the IngeTrazo 0.6.6 source; installation
in the released application still needs verification.

Length fields follow the document's configured units. Mixed and fractional
imperial settings are displayed as decimal feet or inches in these fields.
Both workflows export DXF coordinates and declared units in millimetres,
regardless of the document's display units.

## Basic workflow

### Bending

1. Model the sheet as connected faces with sharp edges, without adding sheet
   thickness or bend radii to the mesh. Use consistent face normals.
2. In **Sheet Metal**, select a face and click **Fixed face**.
3. Select and mark **Rip edges**, or confirm **No rips**. If the plugin
   suggests missing rips, review them in the 3D view and choose where to open
   the part. Suggestions are not necessarily the best manufacturing choice.
4. Mark **Bend edges** or use **Auto-detect bends**. Changing the rips
   requires choosing the bends again.
5. Set thickness, inside bend radius and K-factor. Use **Reverse growth
   arrow** if the thickness should grow on the other side of the modelled
   surface.
6. Configure any corner reliefs, check the preview and messages, and choose
   **Unfold and export DXF**. After export, choose whether to reset the marks.
   Junctions are listed separately; enable each desired round relief and set
   its radius. If several junctions cause crossings, all may need reliefs
   before the preview and export become available.

### Rolling

1. Enable **Rolling** in the **Sheet Metal** tab.
2. Mark the first and second circle or arc. For closed circles, also mark a
   straight generator as the **Gap centre line** and set the gap. The gap
   value is the chord measured on the larger circle. For open arcs, the
   opening is defined by the drawn arc ends.
3. Set thickness and K-factor, and check the growth arrow. Reverse it if the
   sheet grows towards the other side of the modelled surface.
4. Check the preview and messages, then choose **Unfold and export DXF**.

## Known limitations

### Bending

- This is a faceted mesh workflow; curved transitions are approximated by
  planar faces and bend edges. Results have not been validated as equivalent
  to commercial sheet-metal tools.
- A bend angle near 180 degrees is limited to 170 degrees in the calculation.
  A single K-factor applies to all bends.
- Non-manifold faces are not traversed. Resegmenting curves can invalidate
  previously marked edges. Suggested rips do not guarantee a valid contour.
- Conventional reliefs require suitable adjacent bends and a valid closed
  contour. For multi-bend boundary junctions, the round relief is a 2D
  circular cut centred on the average of the unfolded copies of the vertex;
  it does not model a 3D corner radius or reproduce SolidWorks corner options.
  Junction reliefs can be configured together before validating the final
  contour. The result is rejected if the contour remains invalid, loses face
  material outside the cuts, disconnects, or splits a bend line. Changing
  the radius or growth direction may not resolve every geometry. Junction
  reliefs cannot be combined with square or constant-width reliefs.
  Initial dimensions are examples, not manufacturing recommendations.
- Some curved holes are reconstructed from mesh vertices; if reconstruction
  fails they are exported as segments with a warning. Holes that collide with
  bends, other holes, reliefs or the outer contour are rejected.
- Contour cleanup does not detect or remove every possible overlap. A contour
  that is open, crossed or overlapping prevents bend-line clipping and export
  when bend lines are present.

### Rolling

- Only two circles or two matching arcs in distinct parallel planes are
  supported. Inclined section planes are not supported. Circle centres less
  than 0.01 mm apart are treated as coaxial.
- Only the selected boundaries are developed: holes and other cut-outs are
  not included. The modelled curves represent an inner or outer surface,
  not an explicitly selected mid-plane.
- Curves are reconstructed from mesh vertices. For eccentric cones the
  spline tolerance is checked at sampled points; it is not a certified
  maximum error and does not include uncertainty in the input curves.
  Check that your CAD or cutting software accepts DXF splines.

## Feedback

Please [open an issue](https://github.com/pacaeiro/sheetmetal-unfold/issues)
with the IngeTrazo version, operating system, steps to reproduce the problem,
expected and actual results, and any warnings. When possible, attach a small
example model and exported DXF that you are allowed to share.

## Running the tests

The tests need an IngeTrazo source checkout on `PYTHONPATH` and a Python
environment with its dependencies and pytest. From this repository on
Windows PowerShell, for example:

```powershell
$env:PYTHONPATH = "C:\path\to\ingetrazo"
$env:QT_QPA_PLATFORM = "offscreen"
python -m pytest tests -q
```

Use the Python interpreter from that IngeTrazo environment. The tests do not
replace checking the exported patterns in CAD and on real parts.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
