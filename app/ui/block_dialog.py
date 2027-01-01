"""Document-owned subcircuits and declared shapes."""

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLineEdit,
    QMessageBox, QPlainTextEdit, QVBoxLayout,
)

from app.components import blocks, custom, render
from app.components.style import option_values, replace_options
from app.ui.math_edit import MathLineEdit


class BlockDialog(QDialog):
    def __init__(self, scene, parent, *, shape=False, editing=None):
        super().__init__(parent)
        self._scene = scene
        self._editing = editing
        self._shape = shape
        self._spec = None
        self.setWindowTitle("Import shape" if shape else "Reusable subcircuit")
        self.resize(470, 400)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self._name = QLineEdit(editing.display_name if editing else "")
        self._name.setReadOnly(bool(editing))
        form.addRow("Name", self._name)
        self._ports = {}
        if shape:
            self._mode = QComboBox()
            self._mode.addItems(["node", "path"])
            self._keyword = QLineEdit()
            self._anchors = QLineEdit()
            self._anchors.setPlaceholderText("in, out")
            self._definition = QPlainTextEdit()
            self._definition.setPlaceholderText(r"\pgfdeclareshape{...}{...}")
            form.addRow("Shape type", self._mode)
            form.addRow("Keyword", self._keyword)
            form.addRow("Terminals", self._anchors)
            form.addRow("Declaration", self._definition)
            if editing:
                self._mode.setCurrentText(editing.mode)
                self._keyword.setText(editing.base_kind)
                self._anchors.setText(", ".join(p["name"] for p in editing.pins if p["anchor"]))
                self._definition.setPlainText(editing.definition)
        elif editing:
            self._parameters = MathLineEdit(editing.extra_options)
            form.addRow("Default parameters", self._parameters)
        else:
            self._parts = [c for c in scene.schematic.components if c.id in scene.selected_component_ids()]
            self._wires = [w for w in scene.schematic.wires if w.id in scene.selected_wire_ids()]
            for i, point in enumerate(blocks.terminals(self._parts, self._wires), 1):
                field = QLineEdit(f"pin {i}")
                field.setPlaceholderText("Leave blank to omit")
                form.addRow(f"Terminal at ({point[0]:g}, {point[1]:g})", field)
                self._ports[point] = field
        self._settings = QPlainTextEdit("\n".join(editing.ctikzset) if editing else "")
        self._settings.setPlaceholderText("One CircuiTikZ setting per line")
        self._settings.setMaximumHeight(90)
        form.addRow("Local settings", self._settings)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept(self):
        name = self._name.text().strip()
        settings = [line.strip() for line in self._settings.toPlainText().splitlines() if line.strip()]
        try:
            if not name or (not self._editing and custom.make_kind(name) in self._scene.schematic.custom_components):
                raise ValueError("Choose a unique name.")
            if self._shape:
                anchors = [a.strip() for a in self._anchors.text().split(",") if a.strip()]
                self._spec = blocks.import_shape(name, self._mode.currentText(), self._keyword.text().strip(),
                                                 self._definition.toPlainText().strip(), anchors, settings)
            elif self._editing:
                self._spec = blocks.rebuild(self._editing, self._parameters.text(), settings)
            else:
                ports = [(field.text().strip(), point) for point, field in self._ports.items() if field.text().strip()]
                if len(dict(ports)) != len(ports):
                    raise ValueError("Choose distinct terminal names.")
                self._spec = blocks.make_block(name, self._parts, self._wires, dict(ports), settings)
        except (ValueError, OSError, render.RenderError) as exc:
            QMessageBox.warning(self, "Cannot create component", str(exc) + "\n" + getattr(exc, "log", "")[-1000:])
            return
        super().accept()

    def result_spec(self):
        return self._spec


def edit_parameters(parent, scene, component):
    definition = scene.schematic.custom_components[component.kind]
    dialog = QDialog(parent)
    dialog.setWindowTitle("Subcircuit parameters")
    form = QFormLayout(dialog)
    fields = {}
    values = option_values(component.native.extra_options if component.native else component.options)
    for key, default in option_values(definition.extra_options).items():
        field = MathLineEdit(values.get(key, ""))
        field.setPlaceholderText(default)
        form.addRow(key, field)
        fields[key] = field
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    if dialog.exec():
        options = replace_options("", {k: field.text().strip() or None for k, field in fields.items()})
        try:
            spec = blocks.rebuild(definition, options, definition.ctikzset) if options else None
        except (ValueError, OSError, render.RenderError) as exc:
            QMessageBox.warning(parent, "Cannot apply parameters", str(exc))
            return
        scene.configure_symbol(component.id, spec)
