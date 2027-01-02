"""Round trips and measured geometry for the CircuiTikZ controls."""

import shutil

import pytest

from app.canvas.scene import SchematicScene
from app.codegen.circuitikz import generate
from app.components import blocks, controls, custom, library, native, registry
from app.components.model import SymbolComponent
from app.components.style import option_values
from app.preview import latex
from app.schematic import io
from app.schematic.model import Schematic, Wire, component_pin_positions, wire_crossings
from app.ui.properties import DocumentPropertiesPanel

requires_tex = pytest.mark.skipif(
    not all(shutil.which(name) for name in ("latex", "dvisvgm", "pdflatex")),
    reason="Requires the native renderer",
)


def part(kind, position=(0, 0), options="", **kwargs):
    return SymbolComponent(id=kind, kind=kind, position=position, options=options, rotation=0, **kwargs)


def test_document_style_and_local_override(qapp, tmp_path):
    scene = SchematicScene()
    panel = DocumentPropertiesPanel()
    panel.set_scene(scene)
    first = scene.place_component("L", (2, 3))
    second = scene.place_component("L", (2, 5))
    scene.edit_component_options(second.id, "inductors/scale=1.2, inductors/coils=11")
    panel._on_change(defaults={"inductors/scale": "1.5", "bipoles/length": "1.6cm",
                              "nodes width": "0.08", "voltage dir": "EF"})
    panel._marks.toggle()
    assert scene.schematic.symbol_style["inductors/scale"] == "1.5"
    first, second = scene.schematic.components
    assert controls.dimensions(first)[0] == pytest.approx(1.5 * 1.6 / 1.4)
    assert controls.dimensions(second)[0] == pytest.approx(1.2 * 1.6 / 1.4)
    dest = tmp_path / "style.hv"
    io.save(scene.schematic, dest)
    src = generate(io.load(dest))
    assert src.count("inductors/scale=1.5") == src.count("inductors/scale=1.2") == 1
    assert r"\ctikzset{bipoles/length=1.6cm}" in src
    scene.undo()
    scene.undo()
    assert not scene.schematic.symbol_style


def test_flow_stack_and_editable_coil(qapp, tmp_path):
    scene = SchematicScene()
    r = scene.place_component("R", (2, 2))
    scene.edit_component_options(r.id, "l2={A and B}, l2 halign=c, f_>=$Q$, i>^=$I$, v=$V$, "
                                 "bipole flow style={text=blue}, flow/offset=0.4")
    item = scene._comp_items[r.id]
    assert [dec._mode for dec in item._decoration_items] == ["", "flow", "current", "v_american"]
    assert item._slot_items[1]._slot_color == "blue"
    assert item._decoration_items[2]._at_entry
    coil = scene.place_component("L", (2, 5))
    tap = component_pin_positions(coil)[2]
    wire = scene.add_wire([tap, (tap[0], 3)])
    scene.edit_component_options(coil.id, "inductors/width=1.4, inductors/coils=11")
    coil = scene._component_by_id(coil.id)
    assert scene._wire_by_id(wire.id).points[0] == component_pin_positions(coil)[2] != tap
    dest = tmp_path / "winding.hv"
    io.save(scene.schematic, dest)
    src = generate(io.load(dest))
    assert "l2={A and B}" in src and "i>^=$I$" in src and "f_>=$Q$" in src
    scene.undo()
    assert scene._wire_by_id(wire.id).points[0] == tap


def test_poles_multiwire_and_crossing(qapp, tmp_path):
    scene = SchematicScene()
    a = scene.add_wire([(0, 1), (4, 1)])
    scene.add_wire([(2, 0), (2, 3)])
    scene.set_wire_line_color(a.id, "red")
    scene.set_wire_line_style(a.id, "dash pattern=on 3pt off 2pt")
    key = wire_crossings(scene.schematic, default_on=True)[0].key
    scene.set_crossing_mode(key, "plain")
    for kind, count, y in (("multiwire", 4, 4), ("bmultiwire", 6, 5)):
        c = scene.place_component(kind, (0, y))
        scene.edit_component_options(c.id, f"{kind}={count}, bipole nodes={{circ}}{{osquarepole}}")
    dest = tmp_path / "crossing.hv"
    io.save(scene.schematic, dest)
    src = generate(io.load(dest))
    assert "plain crossing" in src and "draw=red" in src and "on 3pt off 2pt" in src
    assert "multiwire=4" in src and "bmultiwire=6" in src
    assert "bipole nodes={circ}{osquarepole}" in src


@requires_tex
@pytest.mark.parametrize("kind,options,count", [
    ("rotaryswitch", "rotary switch <-=8 in 120 wiper 40", 9),
    ("dipchip", "num pins=32, draw only pins={1,3,5-8}, hide numbers, no topmark", 32),
    ("qfpchip", "num pins=36", 36),
    ("american xor port", "number inputs=4", 5),
])
def test_dynamic_pins(kind, options, count, tmp_path):
    spec = custom.build_custom(kind, kind, "", kind, [], options, instance=True)
    c = part(kind, native=spec)
    assert len(library.resolved_pins(c)) == count
    path = tmp_path / "symbol.hv"
    io.save(Schematic(version="0.18", name="test", components=[c]), path)
    restored = io.load(path)
    assert restored.components[0].native == spec
    assert latex.compile_tex(latex.build_tex(generate(restored, y_flip=True))).startswith(b"%PDF")


def test_circuitikz_185_controls():
    for kind in ("npn", "nmos", "njfet"):
        keys = native.controls(kind)
        assert "transistors/rounded caps" not in keys
        assert "transistors/gate thickness" not in keys
        assert "transistors/jfet gate height" not in keys
    assert "tripoles/njfet/gate height" in native.controls("njfet")
    assert "bipoles/not port/width" in native.controls("american buffer port")
    assert "tripoles/plain amp/height" in native.controls("plain mono amp")
    assert "tripoles/inst amp ra/refv pos" in native.controls("inst amp ra")
    assert "bipoles/cvsourcesin/height" in native.controls("controlled sinusoidal current source")
    assert "bipoles/lamp/height" in native.controls("lamp")
    assert "@component text" not in native.controls("twoportsplit")
    for kind in ("oosourcetrans", "oosourceatrans", "ooosource"):
        keys = native.controls(kind)
        assert keys["@prim"] == ("delta", "wye", "eyw", "zig")
        assert not any("xdelta" in key for key in keys)


def test_native_controls_compose():
    assert native.set_value("opto arrows/dash", "3pt 2pt", [], "") == (["opto arrows/dash={{3pt}{2pt}}"], "")
    groups = native.accessory_choices("hemt")
    options = native.set_accessory("tr circle, bodydiode", groups["Source arrow"], "1")
    options = native.set_accessory(options, groups["Source arrow"], "−1")
    assert option_values(options) == {
        "tr circle": "", "bodydiode": "", "circuitikz/tripoles/hemt/source arrow": "-1",
    }
    assert native.set_value("@fdsoidot", "fdsoidot", [], "nofdsoidot") == ([], "fdsoidot")
    assert "!whiskers" in native.controls("empty Zener diode")
    assert "bipoles/vsource/height" in native.controls("noise voltage source")
    assert "bipoles/cvsource/width" in native.controls("cute european controlled voltage source")
    assert native.set_value("#supply/tip", "", ["monopoles/vcc/arrow={Latex}"], "") == ([], "")
    assert native.set_value("@tr circle", "tr circle", [], "") == ([], "tr circle")
    settings, options = native.set_value("#L1/inductor", "cute", [], "")
    settings, options = native.set_value("#L1/inductors/coils", "11", settings, options)
    settings, options = native.set_value("#L2/inductor", "american", settings, options)
    assert settings == ["transformer L1/.style={inductor=cute, inductors/coils=11}",
                        "transformer L2/.style={inductor=american}"]
    settings, options = native.set_value("@draw only pins", "1,3,5-8", settings, options)
    assert option_values(options)["draw only pins"] == "{1,3,5-8}"


@requires_tex
def test_reusable_block_roundtrip(tmp_path):
    spec = blocks.make_block("RC", [part("R", options="l=$R_1$"), part("capacitor", (3, 0))],
                             [Wire(id="lead", points=[(2, 0), (3, 0)])],
                             {"input": (0, 0), "output": (5, 0)}, [])
    registry.register_runtime_component(custom.spec_to_component_def(spec))
    try:
        a = part(spec.name)
        a.id = "first"
        b = part(spec.name, (6, 0), native=blocks.rebuild(spec, "l1=$R_2$", []))
        b.id = "second"
        b.rotation = 90
        wire = Wire(id="external", points=[(5, 0), (6, 0)])
        path = tmp_path / "block.hv"
        io.save(Schematic(version="0.18", name="test", components=[a, b], wires=[wire],
                          custom_components={spec.name: spec}), path)
        src = generate(io.load(path), y_flip=True)
        assert src.count(r"\ctikzsubcircuitdef") == 2
        assert "node_first-output" in src and "node_second-input" in src
        assert "$R_1$" in src and "$R_2$" in src
        assert latex.compile_tex(latex.build_tex(src)).startswith(b"%PDF")
    finally:
        registry.reset_runtime_components()


@requires_tex
def test_shape_import_rejects_commands_and_missing_anchors():
    src = (r"\pgfdeclareshape{hvtest}{\anchor{center}{\pgfpointorigin}"
           r"\anchor{left}{\pgfpoint{-5pt}{0pt}}\anchor{right}{\pgfpoint{5pt}{0pt}}"
           r"\backgroundpath{\pgfpathcircle{\pgfpointorigin}{5pt}\pgfusepath{draw}}}")
    spec = blocks.import_shape("test", "node", "hvtest", src, ["left", "right"], [])
    assert spec.pins[0]["offset"][0] < 0 < spec.pins[1]["offset"][0]
    with pytest.raises(ValueError):
        blocks.import_shape("bad", "node", "hvtest", src + r"\input{test}", ["left"], [])
    with pytest.raises(custom.render.RenderError):
        blocks.import_shape("bad", "node", "hvtest", src, ["missing"], [])


def test_no_tex_multiline_canvas(qapp, qtbot):
    from app.preview import mathrender
    mathrender.set_force_ziamath(True)
    try:
        scene = SchematicScene()
        c = scene.place_component("R", (2, 2), options="l2={A and B}, l2 halign=c, f_>=$i$")
        item = scene._comp_items[c.id]
        qtbot.waitUntil(lambda: item._slot_items[0]._path is not None, timeout=5000)
        assert item._slot_items[0]._path.boundingRect().height() > 12
        rect = scene.place_component("rect", (5, 5))
        scene.edit_label_setting(rect.id, "rect_text", "Plain\n$x^2$\nMixed $x^2$\n\n[abc]")
        box = scene._comp_items[rect.id]
        box._inside_path(150)
        qtbot.waitUntil(lambda: box._inside_vector is not None, timeout=5000)
        assert box._inside_vector.boundingRect().height() > 45
    finally:
        mathrender.set_force_ziamath(False)


@requires_tex
def test_native_display_preserves_palette(qapp):
    scene = SchematicScene()
    part = scene.place_component("bare7seg", (0, 0))
    scene.set_component_accessories(part.id, {"seven_val": True})
    spec = custom.build_custom("display", "display", "", "bare7seg",
                               ["seven seg/color on=blue", "seven seg/color off=green"],
                               "seven segment val=0 dot none box off", instance=True)
    scene.configure_symbol(part.id, spec)
    scene.set_component_param(part.id, "seven_val", 16)
    assert "val=A" in generate(scene.schematic)
    assert scene.schematic.components[0].native.ctikzset == spec.ctikzset
    scene.undo()
    assert scene.schematic.components[0].native == spec


@requires_tex
@pytest.mark.parametrize("kind,settings,options,anchors", [
    ("ieeestd xor port", ["ieeestd ports/xor bar distance=.2"],
     "number inputs=6, inner inputs=2", {"out", "in 6", "bin 6", "bout"}),
    ("european xor port", [], "number inputs=6", {"in 6", "out"}),
    ("american or port", ["american or shape=pointy"], "number inputs=4", {"in 4", "out"}),
    ("xor port", ["logic ports=ieee"], "number inputs=6,inner inputs=2", {"in 6", "bin 6", "bout"}),
    ("oosourceatrans", ["ootrans size=large", "sources/symbol/upper rot=30", "sources/symbol/delta scale=.9"],
     "prim=zig,sec=eyw,upper=delta,oo upper winding", {"centerupper"}),
    ("ooosource", ["ootrans size=large", "sources/symbol/tert rot=30"], "prim=wye,sec=zig,tert=delta",
     {"in", "out"}),
    ("twoport", ["bipoles/twoport/height=.9"], "t=A", {"in", "out"}),
    ("nmosd", ["tripoles/nmosd/depletion color=red"], "bulk,arrowmos,fdsoidot,component text=down",
     {"G", "D", "S", "bulk"}),
    ("nigbt", ["tripoles/nigbt/outer base height=.5", "tripoles/nigbt/outer base thickness=2"],
     "bodydiode, tr circle", {"B", "C", "E", "circle center", "body C in"}),
    ("hemt", ["tripoles/hemt/gate asym=.1"], "circuitikz/tripoles/hemt/source arrow=-1",
     {"G", "D", "S"}),
    ("njfet", ["tripoles/njfet/gate height=.4"], "", {"G", "D", "S"}),
    ("empty photodiode", ["pd arrows to cathode", "opto arrows/dash={{3pt}{3pt}}"],
     "opto end arrow=Latex", {"in", "out"}),
    ("phR", ["opto arrows/color=red"], "opto start arrow=Stealth", {"in", "out"}),
    ("pR", [r"resistors/zigzag hook/.code={\pgfsetroundcap\pgfsetroundjoin}"],
     "resistors/zigs=5, resistors/zigzag stub=.1, wiper pos=.25, wiper end arrow=Latex", {"wiper"}),
    ("vR", ["bipoles/fix tunable direction=false"], "tunable start arrow=Stealth,tunable end arrow=Latex", {"wiper"}),
    ("variable capacitor", ["bipoles/vcapacitor/tunable width=1.7"], "tunable end arrow=Latex", {"wiper"}),
    ("twoportsplit", ["blocks/inner color=red", "block left anchors pos=.4", "inner blocks dashed=true"],
     "t1=F,t2=G", {"left up", "right down"}),
    ("bgenerator", ["bipoles/bgenerator/width=1"], "t=G", {"in", "out"}),
    ("bandpass", ["ideal filter=true", "ideal filter numbers=true", "blocks/filter grid/color=blue",
                  "blocks/filter plot/rounding=.1", "ideal filter number low=2", "ideal filter number high=5"],
     "", {"in", "out"}),
    ("gridnode", ["blocks/gridnode/gridlines=3"], "", {"in"}),
    ("sdcdc", ["blocks dc in segments=3", "blocks dc out segments=4"], "", {"in", "out"}),
    ("cute opening switch", ["bipoles/cuteswitch/shape=squarepole", "bipoles/cuteswitch/thickness=2",
                             "switch arrows/color=blue"], "switch end arrow=Latex", {"in", "out"}),
    ("open jumper", ["bipoles/jumper/shape=ocirc", "bipoles/jumper/curvature=3",
                     "bipoles/jumper/open shift=4"], "", {"in", "out"}),
    ("closed solder jumper", ["bipoles/solder jumper/close height=.4", "bipoles/solder jumper/height=.2"],
     "", {"in", "out"}),
    ("wfuse", ["bipoles/wfuse/shape=squarepole", "bipoles/wfuse/dots=true"], "", {"in", "out"}),
    ("sparkgap", ["sparkgap/gap=.1"], "sparkgap end arrow=Latex", {"in", "out"}),
    ("mic", ["bipoles/mic/bar thickness=2"], "", {"in", "out"}),
    ("american gas filled surge arrester", ["bipoles/american gas filled surge arrester/dot x=.25"],
     "", {"in", "out"}),
    ("american xor port", ["logic ports origin=center", "logic ports draw input leads=false",
                           "tripoles/american xor port/distance=.1"], "number inputs=5", {"out", "in 5"}),
    ("european xnor port", ["european xnor style=direct", r"european ports font=\tiny",
                            "tripoles/european xnor port/not width=.12"], "number inputs=4", {"out", "in 4"}),
    ("ieeestd schmitt port", ["ieeestd ports/schmitt symbol size=.4", "ieeestd ports/pin length=.5"],
     "", {"out"}),
    ("ieee tgate", ["tgate scale=.8"], "", {"in 1", "out"}),
    ("rxantenna", ["monopoles/rxantenna/width=.3", "monopoles/rxantenna/label/xanchor=.6"], "", {"in"}),
    ("mstline", ["bipoles/mstline/height=.4", "bipoles/mstline/width=1.4"], "", {"in", "out"}),
    ("msrstub", ["monopoles/msrstub/radius=.35"], "", {"in"}),
    ("TL", ["bipoles/tline/bare=true"], "", {"in", "out"}),
    ("iecplugR", ["bipoles/iecconn/width=.4", "connectors/scale=1.2"], "", {"in"}),
    ("bnc", ["connectors/scale=1.2"], "anchor=zero", {"zero", "hot", "shield"}),
    ("battery", ["bipoles/battery/width=.4"], "", {"in", "out"}),
    ("noise voltage source", ["bipoles/noise sources/fillcolor=dashed"], "", {"in", "out"}),
    ("american controlled voltage source", ["bipoles/cvsourceam/inner plus={P}",
                                            "bipoles/cvsourceam/inner minus={N}",
                                            "sources/symbol/sign rotation=auto"], "", {"in", "out"}),
    ("sinusoidal current source", ["bipoles/isourcesin/angle=50", "sources/symbol/rotate=45",
                                   "sources/symbol/thickness=1.5"], "", {"in", "out"}),
    ("matube", ["tubes/anodes=6", "tubes/nocathode", "tubes/filament", "tubes/anodedot"], "",
     {"anode 6", "filament 1", "filament 2"}),
    ("matube", ["tubes/anodes=4", "tubes/nixieanode", "tubes/nogrid"], "", {"nixie k4", "nixie a"}),
    ("npn", ["transistor circle/color=red", "transistor bodydiode/color=blue", "transistors/arrow pos=end",
             "tripoles/npn/arrow pos=.4", "tripoles/schottky base size=.08",
             "transistor circle/scale circle radius=1.2", "transistor circle/dash={{3pt}{3pt}}",
             "transistor bodydiode/scale=.4", "transistor bodydiode/dot scale=.8",
             "transistor bodydiode/relative thickness=1.2"], "tr circle, bodydiode, schottky base, component text=up",
     {"B", "C", "E", "circle center", "body C in", "body E out"}),
    ("empty Zener diode", ["diode straight whiskers"], "", {"in", "out"}),
    ("empty led", ["led arrows from cathode", "opto arrows/color=blue"],
     "opto start arrow=Stealth, opto end arrow=Latex", {"in", "out"}),
    ("gto", ["thyristor style=compact"], "gto gate end arrow=Latex", {"G"}),
    ("triode", ["tubes/filament", "tubes/nocathode"], "", {"anode", "filament 1", "filament 2"}),
    ("bjtnpn", [], "collectors=6, emitters=5, bjt pins width=0", {"B", "C6", "E5"}),
    ("flipflop", [], "flipflop def={t1=RESET,n1=1,c2=1}", {"pin 1", "pin 2"}),
    ("transformer core", ["transformer L1/.style={inductor=cute,inductors/coils=9}",
                          "transformer L2/.style={inductor=american,inductors/coils=5}"], "",
     {"A1", "A2", "B1", "B2", "-L1.midtap", "-L2.midtap"}),
    ("double bipole", ["double bipole L=capacitorshape", "double bipole R=resistorshape",
                       "double bipole R invert=true"], "", {"A1", "A2", "B1", "B2"}),
    ("op amp", ["tripoles/op amp/port width=0.6", "amplifiers/plus={}"], "component text=left", {"+", "-", "out"}),
    ("vcc", ["monopoles/vcc/arrow={Stealth[length=5pt,color=red]}"], "", {"in"}),
    ("oosourcetrans", [], "prim=delta,sec=wye,oo upper winding,upper=zig", {"centerupper"}),
    ("three-pins jumper", ["tjumper connections=21"], "", {"in", "out", "tap"}),
    ("three-pins jumper", ["tjumper connections=20"], "", {"in", "out", "tap"}),
])
def test_scoped_native_settings(kind, settings, options, anchors):
    spec = custom.build_custom(kind, kind, "", kind, settings, options, instance=True)
    c = part(kind, native=spec)
    pins = library.resolved_pins(c)
    assert anchors <= {pin["anchor"] or pin["name"] for pin in spec.pins}
    assert len({pin.name for pin in pins}) == len(pins)
    if "tubes/nocathode" in settings:
        assert "cathode" not in {pin.name for pin in pins}
    if "tubes/nogrid" in settings:
        assert "control" not in {pin.name for pin in pins}
    if kind == "op amp":
        assert spec.text_anchor[0] < 0
    if kind == "bnc":
        assert next(p.offset for p in pins if p.name == "zero") == (0, 0)
    if kind == "nmosd":
        assert spec.text_anchor[1] > 0
    if kind == "npn":
        assert spec.text_anchor[1] < 0
    c.rotation = 90
    c.mirror = True
    if spec.text_anchor:
        c.node_text = "$X$"
    src = generate(Schematic(version="0.18", name="test", components=[c]), y_flip=True)
    assert latex.compile_tex(latex.build_tex(src)).startswith(b"%PDF")


@requires_tex
def test_winding_anchors_and_deferred_vif():
    from app.components import render

    options = ("l2={A and B}, f_>=$Q$, i>^=$I$, v=$V$, voltage=straight, "
               "hv note i=current, hv note v=voltage, hv anchor v=Vfrom, hv note f=flow")
    c = part("R", options=options)
    winding = part("L", (0, 2), "hv winding dot=ur dot, hv mutual=$M$")
    src = generate(Schematic(name="test", version="0.18", components=[c, winding]), y_flip=True)
    assert "vif queue add" in src and "hv note" not in src
    assert latex.compile_tex(latex.build_tex(src)).startswith(b"%PDF")
    log = render.compile_log(r"\draw (0,0) to[L,name=X] (2,0);", anchors=["ur dot", "ll dot"])
    for dot, (x, y) in render._parse_anchors(log).items():
        assert controls.dot_offset(winding, dot) == pytest.approx((x - 1, y), abs=0.001)


@requires_tex
@pytest.mark.parametrize("kind,extra", [
    ("capacitor", ""),
    ("capacitive sensor", ""),
    ("feC", ""),
    ("variable capacitor", ", bipoles/vcapacitor/tunable width=2.5"),
    ("curved capacitor", ", bipoles/ccapacitor/bend width=1.4"),
    ("ecapacitor", ""),
    ("piezoelectric", ""),
    ("cpe", ""),
])
def test_capacitor_canvas_matches_native_body(qapp, kind, extra):
    from app.canvas.svgsym import passive_paths, symbol_paths

    c = part(kind, options="capacitors/width=0.15, capacitors/height=0.5" + extra)
    measured = custom.build_custom("C", "C", "", kind, [], c.options, instance=True)
    paths = passive_paths(c, kind, symbol_paths(kind))
    assert_measured_paths(paths, measured, c)


def assert_measured_paths(paths, measured, comp):
    from app.canvas.svgsym import geometry_paths

    native_paths = geometry_paths(measured.geometry)
    for actual, expected in zip(paths, native_paths, strict=True):
        assert actual.path.boundingRect().getRect() == pytest.approx(
            expected.path.boundingRect().getRect(), abs=0.35)
    for pin, expected in zip(library.resolved_pins(comp), measured.pins, strict=True):
        assert pin.name == expected["name"]
        assert pin.offset == pytest.approx(expected["offset"], abs=0.001)


@requires_tex
@pytest.mark.parametrize("kind,extra", [
    ("R", ", bipoles/resistor/height=.4"),
    ("pR", ", wiper pos=.25"),
    ("vR", ""),
    ("sR", ""),
    ("ldR", ", bipoles/ldresistor/internal scale=.7"),
])
def test_resistor_canvas_matches_native_body(qapp, kind, extra):
    from app.canvas.style import GRID_PX
    from app.canvas.svgsym import resistor_paths
    from app.components import resistors

    c = part(kind, options="resistors/width=.95, resistors/scale=1.3, resistors/zigs=5, "
                           "resistors/zigzag stub=.12" + extra)
    measured = custom.build_custom("R", "R", "", kind, [], c.options, instance=True)
    sx, sy, wiper = resistors.body_transform(c)
    paths = resistor_paths(kind, registry.REGISTRY[kind].default_span[0] * GRID_PX,
                           sx, sy, wiper * GRID_PX, int(resistors.value(c, "resistor_zigs")),
                           filled=False, stub=resistors.value(c, "resistor_stub"),
                           internal=resistors.value(c, "resistor_internal") / .8)
    assert_measured_paths(paths, measured, c)


@requires_tex
@pytest.mark.parametrize("kind,style,options", [
    ("L", "american", "inductors/width=1.4,inductors/coils=11"),
    ("L", "cute", "inductors/width=.8,inductors/coils=8"),
    ("L", "european", "inductors/width=1.4"),
    ("cute choke", "cute", "inductors/width=.8,inductors/coils=7,twolineschoke"),
    ("vL", "american", "inductors/width=1.1,inductors/coils=5"),
    ("vL", "cute", "inductors/width=.8,inductors/coils=7"),
    ("vL", "european", "inductors/width=1.1,inductors/scale=1.2"),
    ("sL", "european", "inductors/width=1.1,inductors/scale=1.2"),
    ("sL", "american", "inductors/width=1.1,inductors/coils=5"),
    ("sL", "cute", "inductors/width=.8,inductors/coils=7"),
    ("vL", "cute", "inductors/width=.8,bipoles/vcuteinductor/lower coil height=.2"),
    ("vL", "american", "inductors/width=.8,bipoles/vamericaninductor/height=.8"),
])
def test_coil_canvas_matches_native_body(qapp, kind, style, options):
    from app.canvas.svgsym import passive_paths, symbol_paths

    comp = part(kind, options=options)
    comp.document_style = {"inductors": style}
    measured = custom.build_custom(kind, kind, "", kind, ["inductor=" + style], options, instance=True)
    key = kind + ":" + style if style != "american" and kind != "cute choke" else kind
    assert_measured_paths(passive_paths(comp, key, symbol_paths(key)), measured, comp)


def test_voltage_polarity_and_labels(qapp):
    scene = SchematicScene()
    r = scene.place_component("R", (2, 2), options="v=$V$, voltage dir=RP, no v symbols")
    item = scene._comp_items[r.id]
    assert not item._decoration_items[0].isVisible()
    scene.edit_component_options(r.id, "v=$V$, voltage dir=RP, v label={}")
    assert item._decoration_items[0]._reversed
    assert not item._slot_items[0].isVisible()
    scene.edit_component_options(r.id, "v>=$V$, voltage dir=RP")
    assert not item._decoration_items[0]._reversed
    assert not controls.voltage_reversed("v", "battery", {"voltage dir": "RP"}, True)


@requires_tex
def test_dynamic_chip_follows_wire_after_save(qapp, tmp_path):
    scene = SchematicScene()
    c = scene.place_component("dipchip", (4, 4))
    pin = component_pin_positions(c)[0]
    wire = scene.add_wire([pin, (1, pin[1])])
    spec = custom.build_custom("chip", "chip", "", "dipchip", ["multipoles/dipchip/width=1.5"],
                               "num pins=32, draw only pins={1,3,5-8}", instance=True)
    scene.configure_symbol(c.id, spec)
    live = scene._component_by_id(c.id)
    assert scene._wire_by_id(wire.id).points[0] == component_pin_positions(live)[0] != pin
    path = tmp_path / "chip.hv"
    io.save(scene.schematic, path)
    assert io.load(path).components[0].native == spec
    scene.undo()
    assert scene._wire_by_id(wire.id).points[0] == pin


@requires_tex
@pytest.mark.parametrize("style", ["american", "european", "ieee"])
def test_generic_conventions_keep_fixed_symbols(qapp, style):
    scene = SchematicScene()
    scene.set_schematic(Schematic(version="0.18", name="test", symbol_style={
        "diode": "full", "logic ports": style, "gas filled surge arrester choice": "european",
    }))
    kinds = ("diode", "empty diode", "gas filled surge arrester", "and port", "american and port")
    items = [scene._comp_items[scene.place_component(kind, (4, i * 3)).id]
             for i, kind in enumerate(kinds)]
    assert [item._geometry_kind() for item in items[:3]] == [
        "full diode", "empty diode", "european gas filled surge arrester",
    ]
    assert items[3]._geometry_kind().startswith("ieeestd" if style == "ieee" else style)
    assert items[4]._geometry_kind().startswith("american")
    src = generate(scene.schematic, y_flip=True)
    assert latex.compile_tex(latex.build_tex(src)).startswith(b"%PDF")


@requires_tex
@pytest.mark.parametrize("dot", ["none", "empty", "off", "on"])
def test_native_display_dot_anchors(dot):
    spec = custom.build_custom("display", "display", "", "bare7seg",
                               ["seven seg/color on=blue", "seven seg/color off=green",
                                "seven seg/width=0.5", "seven seg/thickness=3pt",
                                "seven seg/segment sep=0.3pt", "seven seg/box sep=2pt"],
                               f"seven segment bits=0011101 dot {dot} box on", instance=True)
    assert ("dot" in {p["name"] for p in spec.pins}) == (dot != "none")
    assert "0011101" in spec.extra_options
    assert any(p.get("stroke") == "#00f" for p in spec.geometry["paths"])


def test_document_mos_defaults(qapp):
    scene = SchematicScene()
    panel = DocumentPropertiesPanel()
    panel.set_scene(scene)
    transistor = scene.place_component("pmos", (2, 3))
    item = scene._comp_items[transistor.id]
    initial = item._geometry_kind()
    panel._on_change(defaults={"tripoles/mos style": "arrows", "tripoles/pmos style": "emptycircle"})
    assert item._geometry_kind() != initial
    assert library.effective_variants(item.component)["emptycircle"]
    scene.undo()
    assert item._geometry_kind() == initial


@requires_tex
@pytest.mark.parametrize("kind,key", [
    ("oscope", "bipoles/oscope/waveform/custom/.code"),
    ("muxdemux", "multipoles/muxdemux/bgpicture/.code"),
])
def test_custom_drawing(kind, key):
    drawing = r"\pgfpathmoveto{\pgfpointorigin}\pgfpathlineto{\pgfpoint{.3cm}{.3cm}}\pgfusepath{draw}"
    settings, options = native.set_value(key, drawing, [], "")
    spec = custom.build_custom(kind, kind, "", kind, settings, options, instance=True)
    src = generate(Schematic(version="0.18", name="test", components=[part(kind, native=spec)]), y_flip=True)
    assert drawing in src
    assert latex.compile_tex(latex.build_tex(src)).startswith(b"%PDF")


def test_pole_size_and_label_follow_document(qapp):
    from app.canvas.style import GRID_PX

    scene = SchematicScene()
    panel = DocumentPropertiesPanel()
    panel.set_scene(scene)
    pole = scene.place_component("ocirc", (3, 3))
    scene.edit_label_setting(pole.id, "label_position", "east")
    scene.add_wire([(5, 5), (7, 5)])
    scene.set_mark_open_ends(True)
    before = scene._comp_items[pole.id]._node_text_anchor_rel().x()
    panel._on_change(defaults={"nodes width": ".08", "open poles fill": "yellow",
                                "poles/open fill opacity": ".3", "poles/full fill opacity": ".6"})
    marker = scene._open_circle_items[(7, 5)]
    assert marker.R == pytest.approx(.08 * 1.4 * GRID_PX)
    assert marker.fill_opacity == .3 and marker.fill_color == "yellow"
    gap = pole.label_gap * GRID_PX
    assert scene._comp_items[pole.id]._node_text_anchor_rel().x() == pytest.approx(2 * before - gap)
    src = generate(scene.schematic)
    assert "nodes width=.08" in src and "poles/full fill opacity=.6" in src
    scene.undo()
    assert scene._comp_items[pole.id]._node_text_anchor_rel().x() == pytest.approx(before)


@requires_tex
def test_configured_transistor_keeps_wires_and_labels(qapp, tmp_path):
    from app.canvas.style import GRID_PX

    scene = SchematicScene()
    trans = scene.place_component("pmos", (4, 4))
    scene.edit_component_node_text(trans.id, "$Q_1$")

    def pin(name):
        comp = scene._component_by_id(trans.id)
        return dict(zip((p.name for p in library.resolved_pins(comp)), component_pin_positions(comp)))[name]

    old = pin("G")
    wire = scene.add_wire([old, (1, old[1])])
    spec = custom.build_custom("pmos", "pmos", "", "pmos", ["transistors/scale=1.5"],
                               "tr circle, bodydiode, bulk, component text=up", instance=True)
    scene.configure_symbol(trans.id, spec)
    assert pin("G") != old
    assert scene._wire_by_id(wire.id).points[0] == pin("G")
    scene.undo()
    assert scene._wire_by_id(wire.id).points[0] == old
    scene.redo()
    assert scene._wire_by_id(wire.id).points[0] == pin("G")
    scene._comp_items[trans.id].setSelected(True)
    scene.copy_selection()
    scene.paste(at=(10, 10))
    copy = scene.schematic.components[-1]
    assert copy.native == spec
    assert copy.id != trans.id
    copy.rotation = 90
    copy.mirror = True
    path = tmp_path / "transistors.hv"
    io.save(scene.schematic, path)
    scene.set_schematic(io.load(path))
    copied = scene._component_by_id(copy.id)
    item = scene._comp_items[copy.id]
    anchor = item._node_text_anchor_rel()
    assert (anchor.x(), anchor.y()) == pytest.approx((spec.text_anchor[1] * GRID_PX,
                                                       spec.text_anchor[0] * GRID_PX))
    src = generate(scene.schematic, y_flip=True)
    assert f"node_{copied.id[:8]}.text" in src
    assert "xscale=-1" in src and "rotate=-90" in src
    assert latex.compile_tex(latex.build_tex(src)).startswith(b"%PDF")


@requires_tex
@pytest.mark.parametrize("kind,pin,settings,options", [
    ("pR", "wiper", [], "wiper pos=.25, resistors/scale=1.2"),
    ("triode", "anode", ["tubes/height=1.6"], ""),
    ("american xor port", "in 1", [], "number inputs=5"),
])
def test_reconfigured_pin_releases_old_alignment(qapp, tmp_path, kind, pin, settings, options):
    scene = SchematicScene()
    component = scene.place_component(kind, (4, 4))

    def position():
        comp = scene.schematic.components[0]
        pins = dict(zip((p.name for p in library.resolved_pins(comp)), component_pin_positions(comp)))
        return pins[pin]

    old = position()
    wire = scene.add_wire([old, (1, old[1])])
    before = list(wire.points)
    spec = custom.build_custom(kind, kind, "", kind, settings, options, instance=True)
    scene.configure_symbol(component.id, spec)
    assert position() != old
    assert scene.schematic.wires[0].points[0] == position()
    path = tmp_path / "aligned.hv"
    io.save(scene.schematic, path)
    restored = io.load(path)
    assert restored.wires[0].points == scene.schematic.wires[0].points
    assert latex.compile_tex(latex.build_tex(generate(restored, y_flip=True))).startswith(b"%PDF")
    scene.undo()
    assert scene.schematic.wires[0].points == before
    scene.redo()
    assert scene.schematic.wires[0].points == restored.wires[0].points


def test_crossing_modes_follow_moved_wires_and_migrate(tmp_path):
    import json

    a = Wire(id="a", points=[(0, 1), (5, 1)])
    b = Wire(id="b", points=[(1, 0), (1, 2), (3, 2), (3, 0)])
    doc = Schematic(name="crossings", version="0.18", wires=[b, a])
    path = tmp_path / "crossings.hv"
    io.save(doc, path)
    data = json.loads(path.read_text())
    data["version"] = "0.18"
    data["config"]["crossing_modes"] = {"a/b/1,1": "plain", "a/b/3,1": "jump"}
    path.write_text(json.dumps(data))
    doc = io.load(path)
    assert [hop.mode for hop in wire_crossings(doc)] == ["plain", "jump"]
    doc.wires.reverse()
    doc.wires[0].points = [(0, 1.5), (5, 1.5)]
    doc.wires[1].points = [(2, 0), (2, 2), (4, 2), (4, 0)]
    io.save(doc, path)
    doc = io.load(path)
    hops = wire_crossings(doc, default_on=False)
    assert [(hop.point, hop.mode) for hop in hops] == [((2, 1.5), "plain"), ((4, 1.5), "jump")]
    assert "plain crossing" in generate(doc) and "jump crossing" in generate(doc)
    doc.wires[0].points = [(0, 3), (5, 3)]
    assert wire_crossings(doc) == []


def test_crossing_override_is_undoable_when_wires_stop_crossing(qapp):
    scene = SchematicScene()
    scene.add_wire([(0, 1), (4, 1)])
    vertical = scene.add_wire([(2, 0), (2, 3)])
    hop = wire_crossings(scene.schematic)[0]
    scene.set_crossing_mode(hop.key, "plain")
    scene.move_wire_vertex(vertical.id, 0, (2, 2))
    assert not scene.schematic.crossing_modes
    scene.undo()
    assert wire_crossings(scene.schematic)[0].mode == "plain"
    scene.redo()
    assert not scene.schematic.crossing_modes
    scene.move_wire_vertex(vertical.id, 0, (2, 0))
    assert wire_crossings(scene.schematic)[0].mode == "jump"
