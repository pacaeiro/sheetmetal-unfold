# SPDX-License-Identifier: GPL-3.0-or-later
"""Length input in document units, retaining metres internally."""
from core import units
from views.length_field import LengthSpinBox


class SheetLengthSpinBox(LengthSpinBox):
    def __init__(self, scene, value_mm, minimum_mm, maximum_mm):
        unit = self._scene_unit(scene)
        super().__init__(minimum=minimum_mm / 1000, maximum=maximum_mm / 1000,
                         unit=unit, decimals=self._precision(unit))
        self.setValue(value_mm / 1000)

    @staticmethod
    def _scene_unit(scene):
        unit = units.model_units_of(scene)["length"]
        if unit == "in-frac":
            return "in"
        if unit in ("ft-in", "ft-in-frac"):
            return "ft"
        return unit

    @staticmethod
    def _precision(unit):
        return {"mm": 3, "cm": 4, "m": 6, "in": 5, "ft": 6}[unit]

    def update_unit(self, scene):
        unit = self._scene_unit(scene)
        if unit == self._unit:
            return
        if self.lineEdit().isModified():
            blocked = self.blockSignals(True)
            try:
                self.interpretText()
            finally:
                self.blockSignals(blocked)
        self._unit = unit
        self._shown = self._precision(unit)
        self.setSingleStep(units.display_step(unit, self._shown))
        self.lineEdit().setText(self.textFromValue(self.value()))
