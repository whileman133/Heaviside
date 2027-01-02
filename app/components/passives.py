"""Reference designators, quantity shorthands and CircuiTikZ option slots."""

import re
from collections.abc import Iterable

from app.components import controls, library, resistors
from app.components.model import Component
from app.components.registry import REGISTRY
from app.components.style import split_top_level

_FAMILIES = {
    "R": {"resistor", *(kind for kind in resistors.KINDS if not kind.endswith("generic"))},
    "C": {"capacitor", "curved capacitor", "ecapacitor", "variable capacitor",
          "capacitive sensor", "feC"},
    "L": {"L", "vL", "sL", "cute choke"},
}
SLOTS = {"l": "Label", "a": "Annotation", "v": "Voltage", "i": "Current", "f": "Flow"}
_PREFIXES = {
    "f": "femto", "p": "pico", "n": "nano", "u": "micro", "m": "milli",
    "k": "kilo", "M": "mega", "G": "giga", "T": "tera",
}
_SHORTHAND = re.compile(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([fpnuµμmkKMGT]?)")


def family(kind: str) -> str | None:
    definition = REGISTRY.get(kind)
    base = (definition.base_kind if definition else None) or kind
    if controls.class_name(base) == "transistors":
        return "Q"
    if library.is_diode(base):
        return "D"
    return next((letter for letter, kinds in _FAMILIES.items() if base in kinds), None)


def annotation_family(kind: str) -> str | None:
    definition = REGISTRY.get(kind)
    base = (definition.base_kind if definition else None) or kind
    if controls.class_name(base) in ("sources", "csources", "batteries"):
        if "current source" in base or base in ("dcisource", "ioosource"):
            return "A"
        if "voltage source" in base or base.startswith("battery") or base in (
            "baertty", "dcvsource", "voosource", "vsourcetri"
        ):
            return "V"
    letter = family(kind)
    return letter if letter in _FAMILIES else None


def annotation(letter: str, value: str) -> str:
    """Expand only a bare number and optional SI prefix. Keep custom LaTeX intact."""
    match = _SHORTHAND.fullmatch(value.strip())
    if not match:
        return value
    number, prefix = match.groups()
    prefix = {"µ": "u", "μ": "u", "K": "k"}.get(prefix, prefix)
    if letter in ("C", "L") and prefix in {"f", "p", "n", "u", "m"}:
        unit = "\\" + prefix + ("F" if letter == "C" else "H")
    else:
        unit = {"R": r"\ohm", "C": r"\farad", "L": r"\henry", "V": r"\V", "A": r"\A"}[letter]
        if prefix:
            unit = "\\" + _PREFIXES[prefix] + unit
    return f"{number} <{unit}>"


def split_options(options: str) -> tuple[dict[str, tuple[str, str]], str]:
    """Read the first slot of each family, retaining its direction and side modifiers."""
    slots = {}
    other = []
    for entry in split_top_level(options):
        key, eq, value = entry.partition("=")
        key = key.strip()
        slot = key.rstrip("^_<>")
        if slot in ("l2", "a2"):
            slot = slot[0]
        if eq and slot in SLOTS and slot not in slots:
            slots[slot] = (key, value.strip())
        elif entry.strip():
            other.append(entry.strip())
    return slots, ", ".join(other)


def update_options(options: str, changes: dict[str, str]) -> str:
    """Apply individual fields without replacing unrelated options on other selections."""
    slots, other = split_options(options)
    if "other" in changes:
        extra_slots, other = split_options(changes["other"])
        slots.update(extra_slots)
    for slot in SLOTS:
        if slot in changes:
            key = slots.get(slot, (slot, ""))[0]
            slots[slot] = (key, changes[slot])
    return join_options(slots, other)


def join_options(slots: dict[str, tuple[str, str]], other: str) -> str:
    entries = [f"{key}={value}" for key, value in slots.values() if value]
    if other:
        entries.append(other)
    return ", ".join(entries)


def expand_annotation(kind: str, options: str) -> str:
    """Expand shorthand entered through the raw or in-place options editor."""
    letter = annotation_family(kind)
    if not letter:
        return options
    slots, _ = split_options(options)
    if "a" not in slots:
        return options
    value = slots["a"][1]
    expanded = annotation(letter, value)
    if expanded == value:
        return options
    return update_options(options, {"a": expanded})


def number_component(component: Component, components: Iterable[Component], *,
                     pasted: bool = False) -> None:
    """Assign the next reference, respecting existing labels and imported numbering."""
    letter = family(component.kind)
    if not letter:
        return
    node = letter == "Q"
    slots, _ = split_options(component.options)
    label = component.node_text if node else slots.get("l", ("", ""))[1]
    reference = re.compile(rf"\${letter}_(?:\{{(\d+)\}}|(\d+))\$")
    if label and not (pasted and reference.fullmatch(label)):
        return
    count = highest = 0
    for comp in components:
        if family(comp.kind) != letter:
            continue
        count += 1
        if node:
            existing_label = comp.node_text
        else:
            existing, _ = split_options(comp.options)
            existing_label = existing.get("l", ("", ""))[1]
        match = reference.fullmatch(existing_label)
        if match:
            digits = match.group(1) or match.group(2)
            if len(digits) <= 9:
                highest = max(highest, int(digits))
    number = max(count, highest) + 1
    index = str(number) if number < 10 else f"{{{number}}}"
    label = f"${letter}_{index}$"
    if node:
        component.node_text = label
    else:
        component.options = update_options(component.options, {"l": label})
