"""Capture a reusable CircuiTikZ path or a declared PGF shape."""

from __future__ import annotations

import re
from collections.abc import Iterable

from app.components import custom, library, render
from app.components.generate import compute_bbox
from app.components.model import CustomComponentSpec
from app.components.registry import REGISTRY
from app.components.style import balance_braces, contains_dangerous_latex, option_values
from app.schematic.model import component_pin_positions, point_key

_NAME = re.compile(r"[a-zA-Z][a-zA-Z0-9 ]*")
_COMMANDS = {
    "pgfdeclareshape", "pgfcircdeclarebipolescaled", "pgfcirc@activate@bipole@simple",
    "anchor", "savedanchor", "saveddimen", "anchorborder", "backgroundpath", "foregroundpath",
    "pgfpoint", "pgfpointorigin", "pgfpointanchor", "pgfpathmoveto", "pgfpathlineto",
    "pgfpathrectangle", "pgfpathrectanglecorners", "pgfpathcircle", "pgfpathclose",
    "pgfpatharc", "pgfpathcurveto", "pgfusepath", "pgfsetlinewidth", "pgfsetstrokecolor",
    "pgfsetfillcolor", "pgf@circ@setlinewidth", "pgf@circ@draworfill", "pgf@circ@scaled@Rlen",
    "pgf@x", "pgf@y", "pgflinewidth", "pgfstartlinewidth", "pgfmathsetlength",
    "ctikzvalof", "relax", "centerpoint", "northwest", "southwest", "northeast", "southeast",
}


def _validate_block(keyword: str, definition: str) -> None:
    """Check the path template produced by make_block before expanding its parameters."""
    lines = definition.strip().splitlines()
    if (keyword != "subcircuit" or len(lines) < 3
            or lines[0] != "coordinate (#1-origin)" or lines[-1] != "(#1-origin)"):
        raise ValueError("Expected a subcircuit path with a local origin.")
    # The only macro argument in the path is the instance prefix on local names.
    if re.search(r"#(?!1-[a-zA-Z])|;|\.\s*(?:code|style|append|initial|store|execute)\b",
                 definition):
        raise ValueError("Unsupported command or macro argument in subcircuit path.")
    # These are the formatting commands emitted for colored labels and chip
    # text. User-supplied labels are separate parameters, not path syntax.
    for command in re.findall(r"\\([a-zA-Z@]+|.)", definition):
        if command not in {"textcolor", "rotatebox", "qty", "strut", "vcenter", "hbox"}:
            raise ValueError("Unsupported drawing command in subcircuit path.")
    for line in lines[1:-1]:
        if not line.startswith("(#1-"):
            raise ValueError("Expected local coordinates in the subcircuit path.")


def validate_definition(mode: str, keyword: str, definition: str) -> None:
    """Accept a supported PGF shape declaration or a local subcircuit path."""
    if len(definition) > 32768 or any(c in definition for c in ("^^", "%", "\\" + "\n")):
        raise ValueError("Invalid drawing definition.")
    if balance_braces(definition) != definition or contains_dangerous_latex(definition):
        raise ValueError("Invalid drawing definition.")
    if mode == "block":
        _validate_block(keyword, definition)
        return
    if not _NAME.fullmatch(keyword) or keyword in library.load_library():
        raise ValueError("Use a new shape name starting with a letter.")
    if "#" in definition:
        raise ValueError("Use a single shape declaration without macro arguments.")
    if mode == "node":
        prefix = r"\pgfdeclareshape{" + keyword + "}"
        if not definition.startswith(prefix) or definition.count(r"\pgfdeclareshape") != 1:
            raise ValueError("Expected a pgfdeclareshape declaration for " + keyword)
    elif mode == "path":
        if not definition.startswith(r"\pgfcircdeclarebipolescaled{") or (
                definition.count(r"\pgfcircdeclarebipolescaled") != 1 or
                not re.search(r"\}\s*\{" + re.escape(keyword) + r"\}\s*\{", definition)):
            raise ValueError("Expected a pgfcircdeclarebipolescaled declaration for " + keyword)
    else:
        raise ValueError("Choose a node or path shape.")
    if re.search(r"\\(?:pgf@x|pgf@y|pgflinewidth|pgfstartlinewidth)\s*=", definition):
        raise ValueError("Use coordinate expressions in the declaration.")
    for command in re.findall(r"\\([a-zA-Z@]+|.)", definition):
        if command not in _COMMANDS and not re.fullmatch(r"pgf@circ@res@(left|right|up|down|zero)", command):
            raise ValueError("Unsupported drawing command " + "\\" + command)


def declaration(mode: str, keyword: str, definition: str) -> str:
    validate_definition(mode, keyword, definition)
    if mode == "path" and r"\pgfcirc@activate@bipole@simple" not in definition:
        definition += "\n" + rf"\pgfcirc@activate@bipole@simple{{l}}{{{keyword}}}"
    return "\\makeatletter\n" + definition + "\n\\makeatother"


def _capture(name, mode, keyword, definition, body, anchors, settings, options=""):
    bbox = r"\useasboundingbox (-3,-3) rectangle (3,3);"
    if mode == "block":
        validate_definition(mode, keyword, definition)
        body += "\n" + "\n".join(rf"\makeatletter\pgfpointanchor{{X-{a}}}{{center}}"
                                  rf"\typeout{{HVANCHOR {a} = \the\pgf@x , \the\pgf@y}}\makeatother"
                                  for a in anchors)
    svg, log = render.render_svg(bbox + "\n" + body, ctikzset=settings, anchors=anchors if mode != "block" else [])
    measured = render._parse_anchors(log)
    geo = render.parse_geometry(svg)
    if any(line.startswith("!") for line in log.splitlines()) or not geo["paths"]:
        raise render.RenderError("Could not render the declared geometry.", log)
    if set(measured) != set(anchors):
        raise render.RenderError("Could not measure every declared terminal.", log)
    pins = [{"name": anchor, "anchor": anchor, "offset": list(measured[anchor])} for anchor in anchors]
    span = (0., 0.)
    if mode == "path":
        span = (2., 0.)
        pins[:0] = [{"name": k, "anchor": None, "offset": [x, 0.]}
                    for k, x in (("in", 0.), ("out", 2.))]
    if len({tuple(p["offset"]) for p in pins}) != len(pins):
        raise ValueError("Each terminal must have a distinct position.")
    return CustomComponentSpec(
        name=custom.make_kind(name), display_name=name, category=custom.CUSTOM_CATEGORY,
        base_kind=keyword, ctikzset=settings, extra_options=options, pins=pins,
        bbox=tuple(compute_bbox(geo, library.origin_svg(), pins)), default_span=span,
        geometry=geo, ctikz_version=render.circuitikz_version(log), mode=mode, definition=definition,
    )


def _validate_names(anchors: Iterable[str]):
    names = list(anchors)
    if len(set(names)) != len(names) or any(not _NAME.fullmatch(a) or "  " in a for a in names):
        raise ValueError("Use distinct terminal names with letters, digits and single spaces.")
    return names


def import_shape(name, mode, keyword, definition, anchors, settings):
    anchors = _validate_names(anchors)
    if mode == "node" and not anchors:
        raise ValueError("Declare at least one node terminal.")
    if mode == "path" and {"in", "out"} & set(anchors):
        raise ValueError("The path endpoints in and out are automatic.")
    body = declaration(mode, keyword, definition)
    if mode == "path":
        body += "\n" + rf"\draw (0,0) to[{keyword}, name=X] (2,0);"
    else:
        body += "\n" + rf"\node[{keyword}] (X) at (0,0) {{}};"
    return _capture(name, mode, keyword, definition, body, anchors, settings)


def terminals(parts, wires):
    """Return unconnected component pins and exposed wire ends, once per position."""
    from collections import Counter
    counts = Counter(point_key(pos) for part in parts for pos in component_pin_positions(part))
    for wire in wires:
        counts.update(point_key(pos) for pos in (wire.points[0], wire.points[-1]))
    return [point for point, count in counts.items() if count == 1]


def _expand(path, parameters):
    return re.sub(r"@([a-z]+[0-9]+)@",
                  lambda m: balance_braces(parameters.get(m.group(1), m.group(0))), path)


def _macro(path, anchors, parameters, instance):
    # Each activation gets its own command, even when two blocks use different settings.
    macro = "HVblock" + "".join(chr(65 + n // 26) + chr(65 + n % 26)
                               for n in instance.encode("utf-8"))
    path = _expand(path, parameters)
    return (rf"\ctikzsubcircuitdef{{{macro}}}{{{','.join(anchors)}}}{{%" + "\n"
            + path + "\n}\n" + rf"\ctikzsubcircuitactivate{{{macro}}}" + "\n"
            + rf"\draw (0,0) \{macro}{{{instance}}}{{}};")


def block_body(spec, instance, overrides=""):
    defaults = option_values(spec.extra_options)
    values = option_values(overrides)
    for key in defaults:
        if key in values:
            defaults[key] = values[key]
    return _macro(spec.definition, [pin.name for pin in spec.pins], defaults, instance)


def make_block(name, parts, wires, ports, settings):
    from copy import deepcopy
    from app.codegen import circuitikz as code
    from app.components.style import split_top_level
    from app.components.model import DrawingComponent

    if not parts and not wires:
        raise ValueError("Select parts or wires first.")
    if not ports:
        raise ValueError("Choose at least one external terminal.")
    anchors = _validate_names(ports)
    if "origin" in anchors or any(re.fullmatch("p[0-9]+", k) for k in anchors):
        raise ValueError("Choose terminal names other than origin or internal point names.")
    if any(isinstance(c, DrawingComponent) or REGISTRY[c.kind].base_kind for c in parts):
        raise ValueError("Use built-in circuit components and wires for a subcircuit.")
    origin = parts[0].position if parts else wires[0].points[0]

    def coord(point):
        return f"({point[0] - origin[0]:g},{origin[1] - point[1]:g})"

    lines = ["coordinate (#1-origin)"]
    coordinates = {}

    def reference(match):
        point = match.group(0)
        if point not in coordinates:
            coordinates[point] = f"#1-p{len(coordinates)}"
        return "(" + coordinates[point] + ")"
    for key, point in ports.items():
        lines.append(f"(#1-origin) ++{coord(point)} coordinate (#1-{key})")
    defaults = {}
    for index, part in enumerate(parts, 1):
        c = deepcopy(part)
        c.position = (c.position[0] - origin[0], c.position[1] - origin[1])
        c.id = f"part{index}"
        opts = []
        for segment in split_top_level(c.options):
            key, sep, value = segment.partition("=")
            if sep and key.strip().rstrip("^_<>") in ("l", "a", "v", "i", "f"):
                parameter = key.strip()[0] + str(index)
                defaults[parameter] = value.strip()
                segment = key + "=@" + parameter + "@"
            opts.append(segment)
        c.options = ", ".join(opts)
        if c.node_text:
            defaults["text" + str(index)] = c.node_text
            c.node_text = "@text" + str(index) + "@"
        if code.is_single_terminal_node(c.kind):
            fragment = code._node_command(c, lambda y: -y).removesuffix(";")
            node, _, location = fragment.partition(" at ")
            point, _, rest = location.partition(" ")
            fragment = point + " " + node.removeprefix("\\") + " " + rest
        else:
            fragment = " ".join(code._component_lines(c, None, lambda y: -y))
        fragment = fragment.replace("node_" + c.id, "#1-" + c.id)
        fragment = re.sub(r"\((-?[\d.]+),(-?[\d.]+)\)", reference, fragment)
        lines.append(fragment)
    for wire in wires:
        lines.append(" -- ".join("(#1-origin) ++" + coord(point) for point in wire.points))
    lines.append("(#1-origin)")
    lines[1:1] = [f"(#1-origin) ++{point} coordinate ({key})" for point, key in coordinates.items()]
    path = "\n".join(lines)
    body = r"\draw (0,0) " + _expand(path, defaults).replace("#1", "X") + ";"

    options = ", ".join(f"{key}={value}" for key, value in defaults.items())
    return _capture(name, "block", "subcircuit", path, body, anchors, settings, options)


def rebuild(spec, options, settings):
    defaults = option_values(spec.extra_options)
    values = option_values(options)
    defaults.update({k: v for k, v in values.items() if k in defaults})
    body = r"\draw (0,0) " + _expand(spec.definition, defaults).replace("#1", "X") + ";"
    parameters = ", ".join(f"{k}={v}" for k, v in defaults.items())
    return _capture(spec.display_name, "block", "subcircuit", spec.definition, body,
                    [p["name"] for p in spec.pins], settings, parameters)
