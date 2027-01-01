"""Document-wide CircuiTikZ settings. Only explicit overrides are saved."""

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLineEdit, QVBoxLayout,
)

from app.components import controls
from app.components.style import contains_dangerous_latex


class DocumentStyleDialog(QDialog):
    def __init__(self, style, diode_scale, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Circuit style")
        self._style = dict(style)
        self._diode_scale = diode_scale
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self._preset = QComboBox()
        self._preset.addItems(["Default", *controls.PRESETS])
        self._preset.setCurrentText(style.get("preset", "Default"))
        form.addRow("Preset", self._preset)
        self._fields = {}
        for key, label, default in (
            ("bipoles/length", "Reference length (cm)", "1.4"),
            ("bipoles/thickness", "Bipole thickness", "2"),
            ("tripoles/thickness", "Tripole thickness", "2"),
            ("quadpoles/thickness", "Quadpole thickness", "2"),
            ("bipoles/border margin", "Border margin", "1.1"),
            ("bipoles/crossing/size", "Crossing size", "0.2"),
            ("crossing vertical/relative thickness", "Crossing thickness", "1"),
            ("crossing vertical/color", "Crossing color", "default"),
            ("crossing vertical/dash", "Crossing dash", "default"),
            ("nodes width", "Pole radius", "0.04"),
            ("open poles fill", "Open pole fill", "white"),
            ("poles/open fill opacity", "Open pole opacity", "1"),
            ("poles/full fill opacity", "Full pole opacity", "1"),
        ):
            field = QLineEdit(style.get(key, "").removesuffix("cm"))
            field.setPlaceholderText(default)
            field.setToolTip(key)
            form.addRow(label, field)
            self._fields[key] = field
        self._choices = {}
        for key, choices in (
            ("voltage dir", ("RP", "EF", "old", "noold")),
            ("diode", ("empty", "full", "stroke")),
            ("logic ports", ("american", "european", "ieee")),
            ("gas filled surge arrester choice", ("american", "european")),
            ("tripoles/mos style", ("arrows", "no arrows")),
            ("tripoles/pmos style", ("fullcircle", "emptycircle", "nocircle")),
        ):
            combo = QComboBox()
            combo.addItems(["Default", *choices])
            combo.setCurrentText(style.get(key, "Default"))
            form.addRow(key.capitalize(), combo)
            self._choices[key] = combo
        self._class = QComboBox()
        self._class.addItems(controls.CLASSES)
        form.addRow("Symbol class", self._class)
        self._class_fields = {}
        for name in ("scale", "thickness", "fill", "modifier thickness"):
            field = QLineEdit()
            field.editingFinished.connect(self._save_class)
            form.addRow(name.capitalize(), field)
            self._class_fields[name] = field
        self._form = form
        self._active = self._class.currentText()
        self._class.currentTextChanged.connect(self._show_class)
        self._preset.currentTextChanged.connect(self._show_class)
        self._show_class(initial=True)
        self._buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        layout.addWidget(self._buttons)
        self.setMinimumWidth(390)

    def _save_class(self):
        for name, field in self._class_fields.items():
            self._set(self._active + "/" + name, field.text().strip())

    def _set(self, key, value):
        if value:
            self._style[key] = value
        else:
            self._style.pop(key, None)

    def _show_class(self, value=None, *, initial=False):
        if not initial:
            self._save_class()
        self._active = self._class.currentText()
        preset = self._preset.currentText()
        defaults = controls.PRESETS.get(preset, {})
        for name, field in self._class_fields.items():
            key = self._active + "/" + name
            default = {"scale": "1", "thickness": "Inherit", "fill": "none",
                       "modifier thickness": "1"}[name]
            if key == "diodes/scale":
                default = f"{self._diode_scale:g}"
            field.setText(self._style.get(key, ""))
            field.setPlaceholderText(defaults.get(key, default))
            field.setToolTip(key)
            visible = name != "modifier thickness" or self._active in controls.MODIFIER_CLASSES
            if name == "fill":
                visible = self._active in controls.fill_classes()
            self._form.setRowVisible(field, visible)
        self._fields["bipoles/crossing/size"].setPlaceholderText(
            defaults.get("bipoles/crossing/size", "0.2"))

    def accept(self):
        from math import isfinite
        from PySide6.QtWidgets import QMessageBox

        self._save_class()
        self._set("preset", self._preset.currentText() if self._preset.currentIndex() else "")
        for key, combo in self._choices.items():
            self._set(key, combo.currentText() if combo.currentIndex() else "")
        for key, field in self._fields.items():
            value = field.text().strip()
            self._set(key, value + "cm" if value and key == "bipoles/length" else value)
        for key, value in self._style.items():
            if key in self._choices or key in ("preset", "resistors", "inductors") or key not in controls.document_keys():
                continue
            if key.endswith(("fill", "color", "dash")):
                valid = not contains_dangerous_latex(value) and ("," not in value or
                        value.startswith("{rgb,255:") and value.endswith("}"))
            else:
                try:
                    number = float(value.removesuffix("cm"))
                    valid = isfinite(number) and 0 < number <= 100
                    if key.endswith("opacity"):
                        valid = 0 <= number <= 1
                except ValueError:
                    valid = False
            if not valid:
                QMessageBox.warning(self, "Invalid circuit setting", f"Check {key} ({value}).")
                return
        super().accept()

    def result_style(self):
        return dict(self._style)
