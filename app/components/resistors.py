"""Per-symbol controls shared by the resistor inspector, canvas, and export."""

from app.components.model import Component

# CircuiTikZ stores widths as a fraction of the 1.4 cm reference length.
DEFAULT_WIDTH = 0.8
DEFAULT_BODY_WIDTH_GU = 1.4 * DEFAULT_WIDTH

FAMILIES = {
    "R": ("american resistor", "european resistor"),
    "vR": ("variable american resistor", "variable european resistor"),
    "pR": ("american potentiometer", "european potentiometer"),
    "sR": ("american resistive sensor", "european resistive sensor"),
    "ldR": ("american light dependent resistor", "european light dependent resistor"),
}
POTENTIOMETERS = frozenset(("pR", *FAMILIES["pR"]))
FIXED_ZIGZAG = frozenset(american for american, _ in FAMILIES.values())
KINDS = frozenset({
    *FAMILIES, *(name for pair in FAMILIES.values() for name in pair),
    "generic", "xgeneric", "sgeneric", "singeneric", "tgeneric", "ageneric",
    "varistor", "mov", "phR", "thR", "thRp", "thRn", "memristor",
})

# The integer params map stores fractional values in thousandths.
SETTINGS = {
    "resistor_height": ("Height", 0.01, 5, 0.3, 1000, "bipoles/resistor/height"),
    "resistor_stub": ("Zigzag stub", 0, 0.49, 0, 1000, "resistors/zigzag stub"),
    "resistor_internal": ("Internal scale", 0.01, 1, 0.8, 1000, "bipoles/ldresistor/internal scale"),
    "resistor_width": ("Width", 0.01, 5, DEFAULT_WIDTH, 1000, "resistors/width"),
    "resistor_scale": ("Scale", 0.01, 5, 1, 1000, "resistors/scale"),
    "resistor_zigs": ("Zigzags", 1, 32, 3, 1, "resistors/zigs"),
    "resistor_wiper": ("Wiper position", 0, 1, 0.5, 1000, "wiper pos"),
}


def value(comp: Component, name: str) -> float:
    _, low, high, default, units, _ = SETTINGS[name]
    if name in comp.params:
        return max(low, min(high, comp.params[name] / units))
    from app.components.style import option_values
    from app.components.controls import numeric
    return max(low, min(high, numeric(option_values(comp.options), SETTINGS[name][-1], default)))


def fields(kind: str) -> tuple[str, ...]:
    if kind not in KINDS:
        return ()
    result = ["resistor_width", "resistor_scale"]
    if kind in ("R", *FAMILIES["R"]):
        result.append("resistor_height")
    if kind in ("ldR", *FAMILIES["ldR"]):
        result.append("resistor_internal")
    if kind in FAMILIES or kind in FIXED_ZIGZAG:
        result.extend(("resistor_zigs", "resistor_stub"))
    if kind in POTENTIOMETERS:
        result.append("resistor_wiper")
    return tuple(result)


def tikz_options(comp: Component) -> list[str]:
    options = []
    for name in fields(comp.kind):
        _, _, _, default, _, key = SETTINGS[name]
        current = value(comp, name)
        if current != default and name in comp.params:
            # The memristor rectangle has its own width key. The common key
            # also updates its internal trace, which uses bipoles/resistor/width.
            options.append(f"{key}={current:g}")
            if name == "resistor_width" and comp.kind == "memristor":
                options.append(f"bipoles/memristor/width={current:g}")
    return options


def body_transform(comp: Component) -> tuple[float, float, float]:
    """Horizontal and vertical body scales, and wiper displacement in GU."""
    if comp.kind not in KINDS or comp.native:
        return 1.0, 1.0, 0.0
    width = value(comp, "resistor_width")
    from app.components.controls import class_scale
    sy = value(comp, "resistor_scale") * class_scale(comp)
    sx = width / DEFAULT_WIDTH * sy
    if comp.kind in ("R", *FAMILIES["R"]):
        sy *= value(comp, "resistor_height") / 0.3
    wiper = ((value(comp, "resistor_wiper") - 0.5) * DEFAULT_BODY_WIDTH_GU * sx
             if comp.kind in POTENTIOMETERS else 0.0)
    return sx, sy, wiper
