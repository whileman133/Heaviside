"""Native geometry controls for the symbol renderer and custom component editor."""

import re

from app.components import library, controls as families, resistors
from app.components.style import option_values, replace_options

# Keys prefixed with @ belong in the node/path options. The rest are scoped
# ctikzset settings. Choices replace the corresponding key, including flags.
_POLES = ("ocirc", "circ", "squarepole", "osquarepole", "diamondpole", "odiamondpole")
_TIPS = ("default", "none", "Stealth", "Latex", "Triangle", "To", "Bar", "Circle", "Diamond")
_VECTOR = ("delta", "wye", "eyw", "zig")

_FLAGS = {
    "whiskers": ("diode straight whiskers", "diode sloped whiskers"),
    "LED arrows": ("led arrows from anode", "led arrows from cathode"),
    "Photodiode arrows": ("pd arrows to anode", "pd arrows to cathode"),
    "Instrument rotation": ("straight instruments", "rotated instruments"),
    "Cathode": ("tubes/fullcathode", "tubes/nocathode"),
    "Filament": ("tubes/filament",),
    "Anode dots": ("tubes/anodedot",),
    "No grid": ("tubes/nogrid",),
    "Nixie anode": ("tubes/nixieanode",),
    "Box": ("boxed", "boxed only"),
}

def accessory_choices(kind: str) -> dict[str, dict[str, str]]:
    """Use the palette's mutually exclusive groups in the native editor too."""
    tokens = {v["name"]: v["token"] for v in library.variant_specs(kind)}
    return {
        group["label"]: {choice["label"]: ", ".join(tokens[name] for name in choice["options"])
                         for choice in group["choices"]}
        for group in library.accessory_groups(kind)
    }


def set_accessory(options: str, choices: dict[str, str], selection: str) -> str:
    edits = {key: None for entry in choices.values() for key in option_values(entry)}
    edits.update(option_values(choices[selection]))
    return replace_options(options, edits)


def controls(kind: str) -> dict[str, tuple[str, ...]]:
    """Map scoped keys to their allowed choices, or an empty tuple for free entry."""
    entry = library.load_library().get(kind, {})
    result = {}

    def fields(prefix, *names):
        result.update({prefix + "/" + name: () for name in names})

    if not entry:
        return {}
    kind = library.convention_kind(kind, {})
    cls = families.class_name(kind)
    fields(cls, "scale", "thickness")
    if kind in families.POLES:
        result["nodes width"] = ()
        if kind.startswith("o"):
            result["open poles fill"] = ()
        result["poles/" + ("open" if kind.startswith("o") else "full") + " fill opacity"] = ()
    if kind in families.CAPACITORS | families.INDUCTORS:
        for style in ("american", "cute"):
            for key in families.body_controls(kind, style):
                if "dot " not in key:
                    result[key] = ()
    if kind in resistors.KINDS:
        for key in resistors.fields(kind):
            if key != "resistor_scale":
                result["@" + resistors.SETTINGS[key][-1]] = ()
    if cls in families.MODIFIER_CLASSES:
        fields(cls, "modifier thickness")
    if kind in ("dc symbol", "ac symbol"):
        fields(kind, "width", "height", "text offset")
        if kind == "dc symbol":
            fields(kind, "segments", "relative thickness")
    if cls in ("amplifiers", "transistors"):
        result["@component text"] = ("center", "left") if cls == "amplifiers" else ("center", "up", "down")
        if cls == "amplifiers":
            result["left text distance"] = ()
    if kind in ("dipchip", "qfpchip"):
        fields("multipoles/" + kind, "pin spacing")
        result["#numbers/color"] = ()
        if kind == "dipchip":
            fields("multipoles/dipchip", "width")
        fields("multipoles", "external pins width", "external pins thickness", "external pad fraction", "font")
        result.update({"@num pins": (), "@draw only pins": (),
                       "@hide numbers": ("hide numbers", "show numbers"),
                       "@no topmark": ("no topmark", "topmark")})
    elif kind == "muxdemux":
        fields("multipoles/muxdemux", "NL", "NR", "NT", "NB", "Lh", "Rh", "w",
               "inset w", "inset Lh", "inset Rh", "base len")
        result["multipoles/muxdemux/square pins"] = ("0", "1")
        fields("multipoles", "external pins width", "external pins thickness", "font")
        result["@muxdemux label"] = ()
        result["multipoles/muxdemux/bgpicture/.code"] = ()
        fields("muxdemux", "clock wedge size")
        for side in ("inner", "outer", "border"):
            fields("muxdemux", side + " label font", side + " label xsep", side + " label ysep")
        for side in ("left", "right", "top", "bottom"):
            result[f"@draw only {side} pins"] = ()
    elif kind.startswith("flipflop") or kind == "latch":
        fields("multipoles/flipflop", "width", "pin spacing", "clock wedge size", "font", "fontud")
        result["@flipflop def"] = ()
        result["@add async SR"] = ("add async SR",)
        result["@dot on notQ"] = ("dot on notQ",)
        for pin in "123456ud":
            fields("multipoles/flipflop", "t" + pin)
            for flag in "cn":
                result["multipoles/flipflop/" + flag + pin] = ("0", "1")
    elif kind == "rotaryswitch":
        fields("multipoles/rotary", "channels", "angle", "wiper", "thickness")
        result["multipoles/rotary/shape"] = _POLES
        result["multipoles/rotary/arrow"] = ("none", "cw", "ccw", "both")
    elif kind == "bare7seg":
        fields("seven seg", "color on", "color off", "width", "thickness", "segment sep", "box sep")
    elif kind in ("transformer", "transformer core"):
        result["quadpoles style"] = ("inward", "inline")
        fields("quadpoles/" + kind, "width", "height", "inner")
        fields("bipoles/inductors", "dot x distance", "dot y distance")
        if kind.endswith("core"):
            fields("quadpoles/transformer core", "core width", "core height")
            fields("transformer core", "relative thickness", "color", "dash")
        for winding in ("L1", "L2"):
            result["transformer " + winding + "/.style"] = ()
            result["#" + winding + "/inductor"] = ("american", "cute", "european")
            result["#" + winding + "/inductors/width"] = ()
            result["#" + winding + "/inductors/coils"] = ()
    elif kind == "double bipole":
        result["quadpoles style"] = ("inward", "inline")
        fields("quadpoles/double bipole", "width", "height", "inner")
        for half in ("L", "R"):
            result["double bipole " + half] = ("genericshape", "resistorshape", "capacitorshape",
                                              "americaninductorshape", "vsourceAMshape", "diodeshape")
            result["double bipole " + half + " invert"] = ("true", "false")
            result["every double bipole " + half + "/.style"] = ()
    elif cls == "amplifiers" and (kind.endswith(" amp") or kind == "inst amp ra"):
        # The mono shape uses the plain amp dimensions in CircuiTikZ 1.8.5.
        shape = "plain amp" if kind == "plain mono amp" else kind
        fields("tripoles/" + shape, "width", "height", "port width", "input height", "up pos")
        if shape != "plain amp":
            fields("tripoles/" + shape, "font")
            fields("amplifiers", "plus", "minus", "symbol font")
        if kind == "gm amp" or "inst amp" in kind:
            fields("tripoles/" + kind, "height 2")
        if "inst amp" in kind:
            fields("tripoles/" + kind, "refv pos")
        if kind.startswith("fd "):
            fields("tripoles/" + kind, "output height")
        if kind == "en amp":
            fields("tripoles/en amp", "text", "font2")
    elif cls == "transistors":
        grouped = {name for group in library.accessory_groups(kind)
                   for choice in group["choices"] for name in choice["options"]}
        for variant in library.variant_specs(kind):
            if variant["mode"] == "option" and variant["name"] not in grouped:
                token = variant["token"]
                result["@" + token] = (token,)
        shape = "hemt" if kind == "GaN hemt" else kind
        if shape in ("npn", "pnp", "bjtnpn", "bjtpnp"):
            prefix = "tripoles/bjt" if shape.startswith("bjt") else "tripoles/" + shape
            fields(prefix, "width", "height", "base height", "base width", "arrow pos")
            fields("tripoles", "schottky base size")
        if "igbt" in kind:
            fields("tripoles/" + kind, "width", "height", "base width", "base height", "gate width",
                   "gate height", "gate height 2", "outer base height", "outer base thickness")
        if shape == "hemt":
            fields("tripoles/hemt", "width", "height", "gate asym", "gate height", "base height", "gate width", "base width")
        if "fet" in shape and "jfet" not in shape:
            fields("tripoles/" + shape, "width", "height", "gate height", "base height", "base width", "gate width")
        if kind == "isfet":
            fields("tripoles/isfet", "wave width", "wave amp", "waves y sep", "waves x sep")
        result["transistors/arrow pos"] = ("legacy", "end")
        fields("transistor circle", "scale circle radius", "color", "relative thickness", "dash")
        if kind not in ("bjtnpn", "bjtpnp", "ngfet", "pgfet"):
            family = kind if kind in ("njfet", "pjfet", "isfet") else "default"
            fields("transistor circle", family + " base in")
        fields("transistor bodydiode", "scale", "dot scale", "color", "relative thickness", "dash")
        result["transistor solderdot scale"] = ()
        if "mos" in kind or "fet" in kind:
            # The scoped fdsoidot choice is misspelled in CircuiTikZ. The TikZ
            # flags work on both the installed version and the local checkout.
            result["@fdsoi"] = ("true", "false")
            result["@fdsoidot"] = ("fdsoidot", "nofdsoidot")
        if kind in ("nmos", "pmos", "nmosd", "pmosd"):
            fields("tripoles/" + kind, "width", "height", "gate height", "base height", "base width", "gate width", "arrow pos")
            if kind.endswith("d"):
                fields("tripoles/" + kind, "depletion width", "depletion color")
        if kind in ("njfet", "pjfet", "nujt", "pujt"):
            fields("tripoles/" + kind, "width", "height", "gate width", "base width", "gate height",
                   "gate height 2", "conn height", "union height", "conn kink")
        if kind in ("bjtnpn", "bjtpnp"):
            result["@bjt pins width"] = ()
            result["@bjt multi height"] = ()
            result["@collectors"] = ()
            result["@emitters"] = ()
    elif cls == "tubes" and kind not in ("magnetron", "dynode"):
        fields("tubes", "width", "height", "tube radius", "anode distance", "anode width",
               "cathode distance", "cathode width", "cathode corners", "filament distance",
               "filament angle", "partial borders", "partial border dash")
        for flag in ("Filament", "Cathode"):
            result["!" + flag] = _FLAGS[flag]
        if kind != "diodetube":
            fields("tubes", "grid protrusion", "grid separation", "grid dashes", "grid shift")
        if kind == "matube":
            fields("tubes", "anodes")
            for flag in ("Anode dots", "No grid", "Nixie anode"):
                result["!" + flag] = _FLAGS[flag]
    elif cls == "logic ports":
        result["logic ports origin"] = ("legacy", "center")
        for direction in ("input", "output"):
            result[f"logic ports draw {direction} leads"] = ("true", "false")
        if kind.endswith(" tgate"):
            result["tgate scale"] = ()
        elif kind.startswith("ieeestd "):
            fields("ieeestd ports", "baselen", "height", "pin length", "not radius",
                   "xor bar distance", "xor leads in", "schmitt symbol size")
        elif kind in ("american buffer port", "american not port"):
            fields("bipoles/not port", "width", "height")
            if kind == "american not port":
                fields("bipoles/not port", "circle width")
        elif kind.startswith("american "):
            fields("tripoles/" + kind, "width", "height", "port width", "input height")
            if "or port" in kind:
                fields("tripoles/" + kind, "input skip")
                result["american or shape"] = ("pointy", "roundy")
            if "xor" in kind or "xnor" in kind:
                fields("tripoles/" + kind, "distance")
            if kind.split()[1].startswith("n") or "xnor" in kind:
                fields("tripoles/" + kind, "circle width")
        elif kind.startswith("european "):
            fields("tripoles/" + kind, "width", "height", "input height")
            result["european ports font"] = ()
            if "xnor" in kind:
                result["european xnor style"] = ("default", "direct")
            if kind.split()[1].startswith("n") or "xnor" in kind or "buffer" in kind:
                fields("tripoles/" + kind, "not width", "not height")
        if kind.endswith(" port") and kind.split()[1] in ("and", "or", "xor", "nand", "nor", "xnor"):
            result["@number inputs"] = ()
        if kind.startswith("ieeestd ") and "@number inputs" in result:
            result["@inner inputs"] = ()
    elif kind == "ground":
        fields("monopoles/ground", "width", "connectionthickness", "thickness")
    elif kind in ("vcc", "vee"):
        fields("monopoles/" + kind, "arrow")
        result["#supply/tip"] = ("Stealth", "Latex", "Triangle", "To", "Bar", "Circle", "Diamond")
        result["#supply/length"] = ()
        result["#supply/color"] = ()
        fields("monopoles/vcc", "width")
    elif kind in ("bareTXantenna", "bareRXantenna"):
        fields("monopoles/bareantenna", "width", "label/xanchor", "label/yanchor")
    elif kind in ("antenna", "rxantenna", "txantenna", "bareantenna"):
        fields("monopoles/" + kind, "width", "label/xanchor", "label/yanchor")
    elif kind == "dinantenna":
        fields("monopoles/dinantenna", "width", "height")
    elif kind in ("damper", "inerter", "spring", "mass", "oscope", "voltmeter", "ammeter",
                  "battery", "oosourcetrans", "dcvsource", "dcisource", "esource", "pvsource"):
        fields("bipoles/" + kind, "width", "height")
        if kind == "mass":
            fields("bipoles/mass", "box height")
        if kind == "damper":
            fields("bipoles/damper", "length")
        if kind == "oscope":
            result["bipoles/oscope/waveform"] = ("ramps", "sin", "square", "triangle", "lissajous", "zero", "none", "custom")
            result["bipoles/oscope/waveform/custom/.code"] = ()
    elif kind in ("lamp", "neonlampcc", "neonlampac"):
        fields("bipoles/" + kind, "height")
        if kind == "lamp":
            fields("bipoles/lamp", "width")
    elif kind.endswith("jumper") and kind != "three-pins jumper":
        if "double solder" in kind:
            fields("bipoles/double solder jumper", "width")
        if "solder" in kind:
            fields("bipoles/solder jumper", "width", "height", "close height")
        else:
            fields("bipoles/jumper", "width", "height", "depth", "curvature", "open shift")
            result["bipoles/jumper/shape"] = _POLES
    elif kind in ("twoport", "twoportsplit"):
        result["@t1" if kind == "twoportsplit" else "@t"] = ()
        if kind == "twoportsplit":
            result["@t2"] = ()
    elif library.is_diode(kind):
        fields("bipoles/bidirectionaldiode" if "bidirectionaldiode" in kind else "bipoles/diode",
               "width", "height")
    if cls in ("sources", "csources", "batteries"):
        names = {
            "american voltage source": "vsourceam", "european voltage source": "vsource",
            "american current source": "isourceam", "european current source": "isource",
            "american controlled voltage source": "cvsourceam", "european controlled voltage source": "cvsource",
            "american controlled current source": "cisourceam", "european controlled current source": "cisource",
            "sinusoidal voltage source": "vsourcesin", "sinusoidal current source": "isourcesin",
            "controlled sinusoidal voltage source": "cvsourcesin", "controlled sinusoidal current source": "cvsourcesin",
            "square voltage source": "vsourcesquare",
        }
        names.update({
            "cute european voltage source": "vsource", "cute european current source": "isource",
            "cute european controlled voltage source": "cvsource",
            "cute european controlled current source": "cisource",
            "noise voltage source": "vsource", "noise current source": "isource",
            "empty controlled source": "ecsource", "ioosource": "oosource", "voosource": "oosource",
        })
        shape = names.get(kind, kind)
        if kind in names or kind.startswith("battery") or kind in (
                "vsourcetri", "oosourceatrans", "ooosource"):
            fields("bipoles/" + shape, "width", "height")
        if shape in ("dcisource", "isourcesin"):
            fields("bipoles/" + shape, "angle")
        if "noise" in kind:
            fields("bipoles/noise sources", "fillcolor")
        if cls != "batteries":
            fields(cls + "/symbol", "thickness", "rotate")
        if shape in ("vsourceam", "cvsourceam"):
            fields("bipoles/" + shape, "inner plus", "inner minus", "margin")
            fields("sources/symbol", "sign rotation")
        if kind in ("oosourcetrans", "oosourceatrans", "ooosource"):
            result.update({"@prim": _VECTOR, "@sec": _VECTOR})
            result["ootrans size"] = ("small", "large")
            fields("bipoles/" + kind, "vectorgroupscale")
            if kind == "ooosource":
                result["@tert"] = _VECTOR
                fields("sources/symbol", "tert rot")
            if kind in ("oosourcetrans", "oosourceatrans"):
                result["@upper"] = _VECTOR
                result["@oo upper winding"] = ("oo upper winding",)
                fields("sources/symbol", "upper rot")
                fields("bipoles/oosourcetrans", "upper circle size", "upper circle offset")
            for symbol in _VECTOR:
                fields("sources/symbol", symbol + " scale", symbol + " rot")
            fields("sources/symbol", "prim rot", "sec rot")
    if cls == "instruments":
        result["!Instrument rotation"] = _FLAGS["Instrument rotation"]
        if kind in ("ohmmeter", "smeter"):
            fields("bipoles/" + kind, "height", "width")
        if kind in ("smeter", "qiprobe", "qvprobe", "qpprobe"):
            fields("bipoles/" + ("smeter" if kind == "smeter" else "qmeter"), "index position")
        if kind == "currtap":
            fields("bipoles/currtap", "height", "dot size", "fill", "dash", "color", "thickness")
    if cls == "connectors":
        if kind.startswith("iec"):
            fields("bipoles/iecconn", "width", "height")
        if kind == "bnc":
            result["@anchor"] = ("center", "zero")
    if cls == "electromechanicals":
        fields("tripoles/elmech", "width", "height")
    if cls == "blocks":
        if kind in ("wilkinson", "splitter", "genericsplitter", "mzm"):
            fields("tripoles/" + kind, "width", "height")
        elif kind in ("mixer", "adder", "circulator", "oscillator"):
            fields("tripoles/" + kind, "width")
        elif kind in ("camera", "tvset", "trx", "swr", "power"):
            fields("bipoles/" + kind, "width", "height")
        elif kind in ("amp", "iamp", "vamp", "vco", "adc", "dac", "dsp", "fft", "piattenuator",
                      "vpiattenuator", "tattenuator", "vtattenuator", "phaseshifter", "vphaseshifter",
                      "detector", "saturation", "sigmoid", "allornothing", "fiber", "sacdc", "sdcac",
                      "sdcdc", "tacdc", "tdcac", "vallpass"):
            fields("bipoles/" + kind, "width")
        if kind not in ("twoport", "twoportsplit", "bgenerator", "cgenerator", "ngenerator"):
            result["!Box"] = _FLAGS["Box"]
        if kind in ("twoport", "twoportsplit", "bgenerator", "cgenerator", "ngenerator"):
            fields("bipoles/" + kind, "width")
            if kind.startswith("twoport"):
                fields("bipoles/" + kind, "height")
            else:
                result["@t"] = ()
        fields("blocks", "inner thickness", "inner color")
        result["block left anchors pos"] = result["block right anchors pos"] = ()
        result["inner blocks dashed"] = ("true", "false")
        result["dashed blocks pattern"] = ()
        if kind.startswith(("bandpass", "bandstop", "highpass", "lowpass", "allpass", "notch", "resonant")):
            fields("bipoles/" + kind, "width")
            result["ideal filter"] = ("true", "false")
            fields("blocks/filter grid", "dash", "color", "thickness", "opacity")
            fields("blocks/filter plot", "relative thickness", "rounding")
            result["ideal filter numbers"] = ("true", "false")
            result["ideal filter number low"] = result["ideal filter number high"] = ()
        if kind == "gridnode":
            fields("quadpoles/gridnode", "width")
            fields("blocks/gridnode", "gridlines")
        if kind in ("adc", "dac", "sdcdc", "sacdc", "sdcac", "sacac", "tacdc", "tdcac", "tacac"):
            result["blocks dc in segments"] = result["blocks dc out segments"] = ()
    if "switch" in kind and kind != "rotaryswitch":
        fields("switch arrows", "color", "dash", "relative thickness")
        result["@switch start arrow"] = result["@switch end arrow"] = _TIPS
    if "cute" in kind and "switch" in kind:
        fields("bipoles/cuteswitch", "width", "height", "height 2", "thickness")
        result["bipoles/cuteswitch/shape"] = _POLES
    if kind == "three-pins jumper":
        fields("bipoles/tjumper", "width")
        result["tjumper connections"] = ("00", "01", "02", "10", "12", "20", "21", "S1", "S2")
    if kind == "wfuse":
        fields("bipoles/wfuse", "width", "height")
        result["bipoles/wfuse/shape"] = _POLES
        result["bipoles/wfuse/dots"] = ("true", "false")
    if kind == "sparkgap":
        result["@sparkgap start arrow"] = result["@sparkgap end arrow"] = _TIPS
        fields("sparkgap", "gap")
        result["sparkgap/circle"] = result["sparkgap/dot"] = ("true", "false")
    if kind in ("mic", "tlmic"):
        fields("bipoles/mic", "bar thickness", "height", "depth", "width")
        if kind == "tlmic":
            fields("bipoles/tlmic", "width")
    if "gas filled surge arrester" in kind:
        fields("bipoles/" + kind, "height", "width", "inside")
        if kind.startswith("american"):
            fields("bipoles/" + kind, "dot x", "dot y", "size")
    if kind in ("crossing", "jump crossing"):
        fields("bipoles/crossing", "size")
        fields("crossing vertical", "relative thickness", "color", "dash")
    if kind in ("mstline", "mslstub", "msport", "msrstub", "TL", "tlinestub"):
        if kind == "msport":
            fields("monopoles/msport", "width")
        if kind in ("mstline", "msport", "mslstub", "msrstub"):
            fields("bipoles/mstline", "width", "height")
        if kind == "msrstub":
            fields("monopoles/msrstub", "radius", "width", "height")
        if kind in ("TL", "tlinestub"):
            fields("bipoles/tline", "width", "height")
            result["bipoles/tline/bare"] = ("true", "false")
    if kind in families.INDUCTORS:
        fields("bipoles/inductors", "dot x distance", "dot y distance", "core distance")
    if "triac" in kind:
        result["thyristor style"] = ("compact", "legacy")
        fields("tripoles/triac", "width", "height", "diode width left", "diode width right", "gate kink")
    if "bidirectionaldiode" in kind:
        fields("bipoles/bidirectionaldiode", "diode width left", "diode width right")
    if "thyristor" in kind or "igct" in kind or "gto" in kind:
        result["thyristor style"] = ("compact", "legacy")
        fields("tripoles/thyristor", "height", "height 2", "width", "gate height", "gate kink",
               "diode height", "diode width left", "diode width right")
        if "gto" in kind:
            fields("tripoles/thyristor", "gto space up", "gto space down", "gto bar width")
            result["@gto gate start arrow"] = result["@gto gate end arrow"] = _TIPS
    if any(k in kind.lower() for k in ("zener", "schottky")):
        result["!whiskers"] = _FLAGS["whiskers"]
    if "led" in kind.lower():
        result["!LED arrows"] = _FLAGS["LED arrows"]
    if "photodiode" in kind.lower():
        result["!Photodiode arrows"] = _FLAGS["Photodiode arrows"]
    if "led" in kind.lower() or "photo" in kind.lower() or kind in ("phR", "ldR", *resistors.FAMILIES["ldR"]) or cls == "transistors":
        fields("opto arrows", "color", "dash", "relative thickness")
        result["@opto start arrow"] = result["@opto end arrow"] = _TIPS
    if kind in resistors.POTENTIOMETERS:
        for shape in ("potentiometer", "generic potentiometer"):
            fields("bipoles/" + shape, "height", "height 2")
    if kind in ("vR", *resistors.FAMILIES["vR"]):
        fields("bipoles/vresistor", "height")
        fields("bipoles/tgeneric", "height")
    if kind in ("sR", *resistors.FAMILIES["sR"]):
        fields("bipoles/resistivesens", "height")
        fields("bipoles/thermistor", "height")
    if kind in ("ldR", *resistors.FAMILIES["ldR"]):
        fields("bipoles/ldresistor", "height")
        fields("bipoles/ldgeneric", "height")
    if kind == "phR":
        fields("bipoles/photoresistor", "height", "height 2")
    if kind in resistors.FAMILIES or kind in resistors.FIXED_ZIGZAG:
        result["#zigzag/cap"] = ("butt", "round", "rect")
        result["#zigzag/join"] = ("miter", "round", "bevel")
    if kind in resistors.POTENTIOMETERS or kind in ("vR", "vL", "variable capacitor", *resistors.FAMILIES["vR"]):
        tip = "wiper" if kind in resistors.POTENTIOMETERS else "tunable"
        result["@" + tip + " start arrow"] = result["@" + tip + " end arrow"] = _TIPS
        result["bipoles/fix tunable direction"] = ("true", "false")
    return result


def captured_keys(kind: str, style: dict) -> set[str]:
    """Options assigned to the measured symbol rather than its live labels."""
    fixed = library.convention_kind(kind, style)
    keys = {key.removeprefix("@") for key in controls(fixed) if not key.startswith(("#", "!"))}
    keys.update(families.body_controls(kind, style.get("inductors", "american")))
    keys.update(key for group in accessory_choices(kind).values() for choice in group.values()
                for key in option_values(choice))
    return keys | {"twolineschoke", "nofdsoidot"}


def set_value(key: str, value: str, settings: list[str], options: str) -> tuple[list[str], str]:
    """Update a scoped key or option without disturbing unrelated user entries."""
    if key.endswith("/dash") or key in ("dashed blocks pattern", "tubes/partial border dash"):
        if value in ("dashed", "dotted"):
            value = "{{3pt}{3pt}}" if value == "dashed" else "{{0.5pt}{2pt}}"
        elif re.fullmatch(r"[0-9.]+(?:pt|mm|cm)?(?:[ ,]+[0-9.]+(?:pt|mm|cm)?)+", value):
            lengths = re.split(r"[ ,]+", value)
            value = "{" + "".join("{" + length + ("" if length[-1].isalpha() else "pt") + "}"
                                  for length in lengths) + "}"
    if key.startswith("!"):
        choices = _FLAGS[key[1:]]
        settings = [line for line in settings if line not in choices]
        if value:
            settings.append(value)
        return settings, options
    if key == "#numbers/color":
        current = option_values(", ".join(settings)).get("multipoles/font", "")
        font = re.sub(r"\\color\{[^}]*\}", "", current).strip("{}")
        if value:
            font = (font or r"\tiny") + r"\color{" + value + "}"
        return set_value("multipoles/font", "{" + font + "}" if font else "", settings, options)
    if key.startswith("#supply/"):
        setting = next(k for k in ("monopoles/vcc/arrow", "monopoles/vee/arrow")
                       if k in option_values(", ".join(settings)))
        current = option_values(", ".join(settings))[setting].strip("{}")
        tip, _, raw = current.partition("[")
        details = raw.removesuffix("]")
        name = key.split("/")[1]
        if name == "tip":
            tip = value or "legacy"
        else:
            details = replace_options(details, {name: value or None})
        if details:
            tip = (tip if tip != "legacy" else "Stealth") + "[" + details + "]"
        return set_value(setting, "{" + tip + "}" if tip != "legacy" else "", settings, options)
    if key.startswith("#zigzag/"):
        setting = "resistors/zigzag hook/.code"
        current = option_values(", ".join(settings)).get(setting, "").strip("{}")
        name = key.split("/")[1]
        current = re.sub(r"\\pgfset[a-z]+" + name, "", current)
        if value:
            current += "\\pgfset" + value + name
        return set_value(setting, "{" + current + "}" if current else "", settings, options)
    if key.startswith("#"):
        winding, inner = key[1:].split("/", 1)
        outer = "transformer " + winding + "/.style"
        current = option_values(", ".join(settings)).get(outer, "").strip("{}")
        value = replace_options(current, {inner: value or None})
        return set_value(outer, value, settings, options)
    if key.startswith("@"):
        name = key[1:]
        if name == "fdsoidot":
            edits = {flag: "" if flag == value else None for flag in ("fdsoidot", "nofdsoidot")}
        elif name == "fdsoi":
            edits = {name: value or None, "fdsoidot": None, "nofdsoidot": None}
        elif name in ("add async SR", "dot on notQ", "oo upper winding") or value == name:
            edits = {name: "" if value else None}
        elif name in ("hide numbers", "no topmark"):
            choices = ("hide numbers", "show numbers") if name == "hide numbers" else ("no topmark", "topmark")
            edits = {option: "" if option == value else None for option in choices}
        else:
            if value and name.startswith(("draw only", "muxdemux label", "muxdemux def", "flipflop def")) and not value.startswith("{"):
                value = "{" + value + "}"
            edits = {name: value or None}
            if name == "upper" and value:
                edits["oo upper winding"] = ""
        return settings, replace_options(options, edits)
    if key == "thyristor style":
        settings = [line for line in settings if not line.startswith("thyristor style=")]
        if value:
            settings.insert(0, key + "=" + value)
        return settings, options
    if key.endswith("/.code") and not key.startswith("resistors/"):
        if value and not value.startswith("{"):
            value = "{" + value + "}"
        if key.startswith("bipoles/oscope/") and value:
            settings, options = set_value("bipoles/oscope/waveform", "custom", settings, options)
    if key.startswith(("multipoles/muxdemux/", "multipoles/flipflop/")):
        group = key.split("/")[1] + " def"
        inner = key.split("/", 2)[2]
        if group == "muxdemux def" or re.fullmatch(r"[tcn][123456ud]", inner):
            current = option_values(options).get(group, "").removeprefix("{").removesuffix("}")
            value = replace_options(current, {inner: value or None})
            return set_value("@" + group, value, settings, options)
    options = replace_options(options, {key: None})
    settings = [line for line in settings if line.partition("=")[0].strip() != key]
    if value:
        if key.endswith(("plus", "minus")) and value == "empty":
            value = "{}"
        if key.endswith("/.style") and not value.startswith("{"):
            value = "{" + value + "}"
        settings.append(key + "=" + value)
    return settings, options
