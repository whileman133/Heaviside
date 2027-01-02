"""CircuiTikZ local settings shared by the inspector and canvas."""

import re
from functools import lru_cache

from app.components.style import option_values

# A numeric entry gives the native default, range and optional unit. Choices
# are written verbatim. Keeping these in options makes raw edits round-trip.
LABEL_CONTROLS = {
    "label/align": ("Alignment", ("straight", "rotate", "smart")),
    "label distance": ("Label gap", (0, -50, 100, "pt")),
    "annotation distance": ("Annotation gap", (0, -50, 100, "pt")),
    "current/distance": ("Current position", (0.5, 0, 1, "")),
    "current arrow scale": ("Arrow scale", (16, 1, 100, "")),
    "flow/distance": ("Flow position", (0.5, 0, 1, "")),
    "flow/offset": ("Flow offset", (0.2, 0, 5, "")),
    "open voltage position": ("Open voltage", ("center", "legacy")),
    "voltage dir": ("Polarity", ("RP", "EF", "old", "noold")),
    "voltage": ("Voltage style", ("american", "european", "raised", "straight", "curved")),
    "voltage shift": ("Voltage shift", (0, -2, 5, "")),
    "voltage shift sources adjust": ("Source shift", (0.5, 0, 5, "")),
    "voltage/distance from node": ("From node", (0.5, 0, 1, "")),
    "voltage/distance from line": ("From line", (0.08, 0, 5, "")),
    "voltage/bump a": ("Curve A", (1.2, 0, 5, "")),
    "voltage/bump b": ("Curve B", (1.5, 0, 5, "")),
    "voltage/american label distance": ("American gap", (1.4, 0, 5, "")),
    "voltage/european label distance": ("European gap", (1.4, 0, 5, "")),
    "voltage/straight label distance": ("Straight gap", (1.4, 0, 5, "")),
    "bipole/override source vif": ("Override source", ("true", "false")),
}
POLES = ("none", "circ", "ocirc", "squarepole", "osquarepole", "diamondpole", "odiamondpole", "rectjoinfill")
MULTIWIRES = ("multiwire", "bmultiwire", "tmultiwire")


def label_controls(options: str) -> dict:
    from app.components.passives import split_options
    slots, _ = split_options(options)
    result = {}
    for key, control in LABEL_CONTROLS.items():
        if key.startswith(("voltage", "bipole/", "open voltage")):
            active = "v" in slots
        elif key.startswith("current"):
            active = "i" in slots or "f" in slots and key == "current arrow scale"
        elif key.startswith("flow"):
            active = "f" in slots
        else:
            active = "l" in slots or "a" in slots
        if active:
            result[key] = control
    return result


def numeric(values: dict[str, str], key: str, default: float) -> float:
    import math
    try:
        value = float(values.get(key, str(default)).removesuffix("pt").removesuffix("cm"))
        return value if math.isfinite(value) else default
    except ValueError:
        return default


def poles(options: str) -> tuple[str, str]:
    raw = option_values(options).get("bipole nodes", "")
    match = re.fullmatch(r"\{([^{}]+)\}\{([^{}]+)\}", raw)
    return match.groups() if match else ("none", "none")


CAPACITORS = {"capacitor", "curved capacitor", "ecapacitor", "variable capacitor",
              "capacitive sensor", "feC", "piezoelectric", "cpe"}
INDUCTORS = {"L", "vL", "sL", "cute choke"}


def body_controls(kind: str, style: str = "american") -> dict:
    if kind in CAPACITORS:
        settings = {
            "capacitors/scale": ("Scale", (1, 0.01, 5, "")),
            "capacitors/width": ("Width", (0.2, 0.01, 5, "")),
            "capacitors/height": ("Height", ({"ecapacitor": 0.5, "piezoelectric": 0.7}.get(kind, 0.6), 0.01, 5, "")),
        }
        if kind in ("capacitive sensor", "feC", "variable capacitor"):
            settings["capacitors/modifier thickness"] = ("Modifier thickness", (1, 0.01, 10, ""))
        if kind == "curved capacitor":
            settings["bipoles/ccapacitor/bend width"] = ("Bend width", (1.1, 0.01, 5, ""))
        if kind == "variable capacitor":
            settings["bipoles/vcapacitor/tunable width"] = ("Tunable width", (3, 0.01, 10, ""))
        return settings
    if kind not in INDUCTORS:
        return {}
    cute = kind == "cute choke" or style == "cute"
    settings = {
        "inductors/scale": ("Scale", (1, 0.01, 5, "")),
        "inductors/width": ("Width", (0.6 if cute else 0.8, 0.01, 5, "")),
    }
    if kind in ("L", "sL"):
        settings["bipoles/inductors/dot x distance"] = ("Dot horizontal gap", (4, -50, 50, "pt"))
        settings["bipoles/inductors/dot y distance"] = ("Dot vertical gap", (1, -50, 50, "pt"))
    if kind == "vL":
        settings["bipoles/inductors/core distance"] = ("Core distance", (2, -50, 50, "pt"))
    if style == "european" and kind != "cute choke":
        return settings
    settings["inductors/coils"] = ("Coils", (5 if cute else 4, 2 if cute else 1, 64, ""))
    shape = "cutechoke" if kind == "cute choke" else ("v" if kind == "vL" else "") + (
        "cuteinductor" if cute else "americaninductor")
    prefix = "bipoles/" + shape + "/"
    if cute:
        settings[prefix + "height"] = ("Height", (0.6 if kind == "vL" else 0.3, 0.01, 5, ""))
        settings[prefix + "lower coil height"] = ("Lower coil", (0.3 if kind == "vL" else 0.15, 0.01, 5, ""))
        settings[prefix + "coil aspect"] = ("Aspect", (0.5, 0.01, 2, ""))
    else:
        settings[prefix + "coil height"] = ("Coil height", (0.15, 0.01, 5, ""))
    if kind == "vL" and not cute:
        settings[prefix + "height"] = ("Height", (0.6, 0.01, 5, ""))
        settings[prefix + "height 2"] = ("Lower height", (0.2, 0.01, 5, ""))
    if kind == "cute choke":
        settings[prefix + "cthick"] = ("Core thickness", (1, 0.01, 10, ""))
        settings[prefix + "cdist"] = ("Core distance", (1.3, 0.01, 10, ""))
        settings[prefix + "cstep"] = ("Core spacing", (0.3, 0.01, 10, ""))
    return settings


def dimensions(comp, style="american") -> tuple[float, float, int]:
    """Scale factors relative to the generated native body, with coil count."""
    fields = body_controls(comp.kind, style)
    if not fields:
        return 1, 1, 0
    values = {**(comp.document_style or {}), **option_values(comp.options)}
    prefix = "capacitors/" if comp.kind in CAPACITORS else "inductors/"

    def ratio(key):
        default = fields[key][1][0]
        return max(0.01, numeric(values, key, default)) / default

    scale = (numeric(option_values(comp.options), prefix + "scale", 1) * class_scale(comp))
    sx = scale * ratio(prefix + "width")
    sy = scale
    for key in fields:
        if comp.kind == "vL" and style == "american" and key.endswith("/height"):
            continue
        if key.endswith(("/height", "/coil height")):
            sy *= ratio(key)
    coils = fields.get("inductors/coils")
    count = max(coils[1][1], min(64, int(numeric(values, "inductors/coils", coils[1][0])))) if coils else 0
    return sx, sy, count


def capacitor_wiper_scale(comp) -> float:
    values = option_values(comp.options)
    return numeric(values, "bipoles/vcapacitor/tunable width", 3) / 3


def variable_coil_heights(values, style: str) -> tuple[float, float]:
    if style == "european":
        return .7, .7
    if style == "cute":
        return (numeric(values, "bipoles/vcuteinductor/height", .6),
                numeric(values, "bipoles/vcuteinductor/lower coil height", .3))
    return (numeric(values, "bipoles/vamericaninductor/height", .6),
            numeric(values, "bipoles/vamericaninductor/height 2", .2))


def inductor_auxiliary_offset(comp, style: str, pin: str) -> tuple[float, float]:
    """Position the tunable and sensor terminals using each winding's own dimensions."""
    values = {**comp.document_style, **option_values(comp.options)}
    scale = numeric(option_values(comp.options), "inductors/scale", 1) * class_scale(comp)
    cute = style == "cute"
    half_width = 0.7 * numeric(values, "inductors/width", 0.6 if cute else 0.8) * scale
    if comp.kind == "sL":
        if style == "european":
            return -half_width, 0.42 * scale
        key = "bipoles/cuteinductor/lower coil height" if cute else "bipoles/americaninductor/height 2"
        return -1.6 * half_width, 2.6 * 0.7 * scale * numeric(values, key, 0.15 if cute else 0.1)
    top, bottom = variable_coil_heights(values, style)
    x, core = (.5, .4) if style == "european" else (.4, .5)
    if pin == "wiper":
        return -x * half_width, 0.7 * bottom * scale
    distance = numeric(values, "bipoles/inductors/core distance", 2) / 28.452756
    return (-half_width if pin == "core west" else half_width), -0.7 * top * core * scale - distance


def coil_midtap(comp, style: str) -> float:
    """Native midtap lies on a crest for odd turns and a trough for even turns."""
    _, sy, count = dimensions(comp, style)
    if style == "european" and comp.kind != "cute choke":
        return -0.21 * sy
    if style == "cute" or comp.kind == "cute choke":
        key = "bipoles/cutechoke/lower coil height" if comp.kind == "cute choke" else "bipoles/cuteinductor/lower coil height"
        values = option_values(comp.options)
        lower = numeric(values, key, 0.15) * numeric(values, "inductors/scale", 1) * class_scale(comp)
        return -0.21 * sy if count % 2 else 0.7 * lower
    return -0.21 * sy if count % 2 else 0


CLASSES = ("resistors", "capacitors", "inductors", "diodes", "batteries", "sources",
           "csources", "instruments", "mechanicals", "misc", "blocks", "grounds",
           "power supplies", "transistors", "tubes", "RF", "electromechanicals",
           "amplifiers", "switches", "logic ports", "flipflops", "muxdemuxes",
           "chips", "displays", "connectors")
DOCUMENT_KEYS = ("bipoles/length", "bipoles/thickness", "tripoles/thickness",
                 "quadpoles/thickness", "bipoles/border margin", "nodes width",
                 "open poles fill", "poles/open fill opacity", "poles/full fill opacity",
                 "voltage dir")


def class_name(kind: str) -> str:
    """Use CircuiTikZ's shape families, including exceptions to palette groups."""
    from app.components import library, resistors

    if kind in resistors.KINDS or kind == "resistor":
        return "resistors"
    if kind in CAPACITORS:
        return "capacitors"
    if kind in INDUCTORS or kind.startswith("transformer"):
        return "inductors"
    if kind in ("vcc", "vee", "vdd", "vss"):
        return "power supplies"
    if kind in ("dipchip", "qfpchip"):
        return "chips"
    if kind.startswith("iec") or kind in ("bnc", "coax", "coaxial", "plug", "socket") or "connector" in kind:
        return "connectors"
    if kind in ("motor", "generator", "elmech", "elmechAM", "elmechEN", "rotor", "stator"):
        return "electromechanicals"
    if kind.startswith("flipflop") or kind in ("latch", "clockwedge"):
        return "flipflops"
    if kind == "muxdemux":
        return "muxdemuxes"
    if kind == "bare7seg":
        return "displays"
    if kind.endswith((" port", " tgate")) or kind in ("schmitt", "invschmitt"):
        return "logic ports"
    if kind.startswith("battery") or kind == "baertty":
        return "batteries"
    if "controlled" in kind:
        return "csources"
    if kind.endswith(("source", "sourceAM", "sourceEN")) or kind in ("pvmodule", "vsourcetri", "oosourcetrans", "oosourceatrans"):
        return "sources"
    if kind.endswith("ground") or kind == "eground2":
        return "grounds"
    if kind in ("mass", "damper", "spring", "viscoe", "inerter"):
        return "mechanicals"
    if kind.endswith(" amp") or kind in ("inst amp ra", "buffer", "ra"):
        return "amplifiers"
    if kind.endswith("meter") or kind in ("oscope", "rmeterwa", "qiprobe", "qvprobe", "qpprobe", "iloop", "iloop2", "currtap"):
        return "instruments"
    if "antenna" in kind or kind in ("mstline", "mslstub", "msport", "msrstub", "waves", "TL", "tlinestub"):
        return "RF"
    if "jumper" in kind or "switch" in kind or "spdt" in kind or "button" in kind or kind in ("reed", "proximeter", "inline proximeter"):
        return "switches"
    if kind in ("npn", "pnp", "bjtnpn", "bjtpnp", "hemt", "GaN hemt", "nujt", "pujt") or "fet" in kind or "mos" in kind or "igbt" in kind:
        return "transistors"
    if kind in ("triode", "tetrode", "pentode", "diodetube", "matube", "magnetron", "dynode", "pentode suppressor to cathode"):
        return "tubes"
    if library.is_diode(kind) or any(word in kind for word in ("triac", "thyristor", "igct", "gto", "put")):
        return "diodes"
    if kind.startswith(("twoport", "bandpass", "bandstop", "highpass", "lowpass", "allpass")) or kind in (
            "adc", "dac", "dsp", "fft", "gridnode", "ALU", "mixer", "adder", "oscillator", "circulator",
            "wilkinson", "splitter", "genericsplitter", "mzm", "vco", "piattenuator", "vpiattenuator",
            "tattenuator", "vtattenuator", "phaseshifter", "vphaseshifter", "detector", "saturation",
            "sigmoid", "allornothing", "fiber", "sdcdc", "sacdc", "sdcac", "sacac", "tacdc", "tdcac",
            "tacac", "fourport", "coupler", "coupler2", "biast", "camera", "notchp", "power", "register",
            "resonantp", "amp", "iamp", "vamp", "sinetable", "swr", "trx", "tvset", "vallpass", "bgenerator", "cgenerator", "ngenerator"):
        return "blocks"
    return "misc"


@lru_cache(maxsize=1)
def fill_classes():
    from app.components import library, shapes
    return {class_name(kind) for kind, entry in library.load_library().items()
            if kind in shapes.FILLABLE_KINDS or entry.get("fill_variants")}


def document_keys():
    yield from DOCUMENT_KEYS
    yield "bipoles/crossing/size"
    yield from ("crossing vertical/relative thickness", "crossing vertical/color", "crossing vertical/dash")
    yield from ("diode", "logic ports", "gas filled surge arrester choice",
                "tripoles/mos style", "tripoles/pmos style")
    for cls in CLASSES:
        for key in ("scale", "thickness", "fill"):
            yield cls + "/" + key
        if cls in ("resistors", "capacitors", "inductors", "transistors"):
            yield cls + "/modifier thickness"


def class_scale(comp) -> float:
    """Additional scale for measured bodies, with explicit local settings taking precedence."""
    if comp.native:
        return 1
    style = comp.document_style or {}
    if comp.kind in POLES:
        return (numeric(style, "nodes width", 0.04) / 0.04
                * numeric(style, "bipoles/length", 1.4) / 1.4)
    local = option_values(comp.options)
    if not style and not local:
        return 1
    cls = class_name(comp.kind)
    key = cls + "/scale"
    scale = max(0.01, numeric(style, key, 1))
    if cls == "diodes" or (cls == "resistors" and ("resistor_scale" in comp.params or key in local)):
        scale = 1
    elif key in local:
        scale = 1 if cls in ("inductors", "capacitors") else numeric(local, key, 1)
    return scale * max(0.01, numeric(style, "bipoles/length", 1.4)) / 1.4


def inherited_settings(comp):
    """Values affecting the measurement of this instance in its document."""
    from app.components import library

    style = comp.document_style or {}
    cls = class_name(comp.kind)
    for key, value in style.items():
        if (key == library.convention_axis(comp.kind) or key.startswith(cls + "/")
                or key in ("bipoles/length", "nodes width", "bipoles/border margin")):
            yield key + "=" + value
    axis = library.style_axis(comp.kind)
    if axis:
        value = library.style_value(axis, style)
        yield from library.STYLE_AXES[axis][value]


MODIFIER_CLASSES = ("resistors", "capacitors", "inductors", "transistors")
PRESETS = {
    "legacy": {"diodes/scale": "1"},
    "example": {"amplifiers/fill": "blue!20!white"},
    "romano": {
        "resistors/scale": "0.8", "capacitors/scale": "0.7", "inductors/scale": "0.8",
        "diodes/scale": "0.6", "sources/scale": "0.9", "csources/scale": "0.9",
        "transistors/scale": "1.3", "transistors/thickness": "3",
        "amplifiers/thickness": "3", "chips/thickness": "3",
        "capacitors/width": "0.15", "bipoles/crossing/size": "0.4",
        "inductors": "cute", "logic ports": "ieee",
        "tripoles/mos style": "arrows", "tripoles/pmos style": "emptycircle",
        **{cls + "/thickness": "1" for cls in ("resistors", "capacitors", "inductors",
                                             "diodes", "sources", "csources", "grounds")},
    },
}


def effective_style(style: dict) -> dict:
    return {**PRESETS.get(style.get("preset"), {}), **style}



SLOT_STYLES = {letter: f"bipole {name} style" for letter, name in
               zip("lavif", ("label", "annotation", "voltage", "current", "flow"))}


def slot_style(values: dict, letter: str) -> dict:
    raw = values.get(SLOT_STYLES[letter], "")
    if raw.startswith("{") and raw.endswith("}"):
        raw = raw[1:-1]
    return option_values(raw)


def voltage_reversed(key: str, kind: str, options: dict, is_source: bool) -> bool:
    if "<" in key:
        return True
    if ">" in key:
        return False
    convention = options.get("voltage dir", "noold")
    if options.get("bipole/override source vif") == "true":
        is_source = False
    if kind.startswith("battery") and convention in ("RP", "EF"):
        return False
    if is_source:
        return False
    if "current source" in kind or kind in ("dcisource", "isource"):
        return convention == "old" or (convention in ("EF", "noold") and "european" not in kind)
    return convention in ("old", "RP")


ANNOTATION_TARGETS = {
    "l": ("label",), "a": ("annotation",), "v": ("voltage", "Vfrom", "Vto", "Vlab"),
    "i": ("current", "Ipos", "Ifrom", "Ito"), "f": ("flow", "Fpos", "Ffrom", "Fto"),
}


def anchor_annotations(options):
    values = option_values(options)
    for key, targets in ANNOTATION_TARGETS.items():
        text = values.get("hv note " + key)
        if not text:
            continue
        target = values.get("hv anchor " + key, targets[0])
        if target in targets:
            yield key, target, text


DOTS = ("none", "ul dot", "ur dot", "ll dot", "lr dot")


def winding_dot(comp):
    if comp.kind not in ("L", "sL"):
        return ""
    dot = option_values(comp.options).get("hv winding dot", "")
    return dot if dot in DOTS[1:] else ""


def dot_offset(comp, dot):
    """Dot anchors extend the winding border, with gaps in TeX points."""
    values = {**comp.document_style, **option_values(comp.options)}
    style = values.get("inductors", "american")
    sx, sy, _ = dimensions(comp, style)
    border = numeric(values, "bipoles/border margin", 1.1)
    cute = style == "cute"
    dx = (0.42 if cute else 0.56) * sx * border + numeric(
        values, "bipoles/inductors/dot x distance", 4) / 28.452756
    if dot[0] == "u":
        height = 0.21 * sy
    elif cute:
        height = 0.7 * numeric(values, "bipoles/cuteinductor/lower coil height", .15)
        height *= class_scale(comp) * numeric(option_values(comp.options), "inductors/scale", 1)
    else:
        height = (0.21 if style == "european" else 0.07) * sy
    dy = height * border + numeric(values, "bipoles/inductors/dot y distance", 1) / 28.452756
    return (-dx if dot[1] == "l" else dx, -dy if dot[0] == "u" else dy)
