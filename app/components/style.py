"""
Fill/border style helpers shared by StyledComponent consumers.

A StyledComponent carries its appearance as ``fill_color``, ``line_color`` and
``line_style``
(raw TikZ draw tokens such as ``"dashed"``), and its outline width as the shared
``Component.line_width`` (pt).  The canvas and the code generator turn those into
a TikZ draw-options string; these pure functions are the single source of truth
for that mapping.

No Qt dependency.
"""

from __future__ import annotations

import re

_DEFAULT_LINE_WIDTH = 0.4  # pt — matches the TikZ default and Component.line_width


def paired_input(key: str, before: str, after: str, selected: str) -> tuple[str, int] | None:
    """Return replacement text and the caret adjustment from the end of the edit."""
    if key not in ("$", "{", "}") or before.endswith("\\"):
        return None
    if selected:
        if key == "}":
            return None
        return key + selected + ("}" if key == "{" else key), 0
    if key != "{" and after.startswith(key):
        return "", 1
    if key == "}":
        return None
    return ("{}" if key == "{" else "$$"), -1


def split_top_level(options: str) -> list[str]:
    r"""Split an option string on commas not inside ``$...$`` / ``{...}`` or escaped.

    A backslash escapes the next character, so a LaTeX control sequence such as
    ``\,`` (thin space) is kept intact and its comma is not treated as an option
    separator.  The escaped character also does not toggle math/brace state
    (``\$``, ``\{``, ``\}``).  This is the shared, TikZ-style option splitter used
    by both the canvas label parser and the code generator.
    """
    segs: list[str] = []
    depth = 0
    in_math = False
    escaped = False
    buf: list[str] = []
    for ch in options:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\":
            buf.append(ch)
            escaped = True
            continue
        if ch == "$":
            in_math = not in_math
        elif ch == "{" and not in_math:
            depth += 1
        elif ch == "}" and not in_math:
            depth = max(0, depth - 1)
        if ch == "," and depth == 0 and not in_math:
            segs.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    segs.append("".join(buf))
    return segs


def balance_braces(text: str) -> str:
    r"""Neutralise unmatched braces in user text destined for a ``{…}`` argument.

    Generated CircuiTikZ wraps user-authored label/text values in a brace group
    (``\node … {text};``, ``label=above:{text}``).  A stray unmatched ``}`` would
    close that group early and inject the remainder of the text as raw TeX into
    the document — a LaTeX-injection vector when the ``.hv`` file came from an
    untrusted source.  This is **structural containment, not escaping**: math
    labels are raw LaTeX by design, so balanced groups (``\frac{a}{b}``,
    ``\theta_{s,0}``) and backslash-escaped braces (``\{``/``\}``) pass through
    untouched; only the *unmatched* ``{``/``}`` are rewritten to their escaped
    literal forms, which keeps the brace group intact and renders a visible
    brace character instead of executing the tail.
    """
    # First pass: find the indices of unmatched braces (escape-aware).
    unmatched: set[int] = set()
    open_stack: list[int] = []
    escaped = False
    for i, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
        elif ch == "{":
            open_stack.append(i)
        elif ch == "}":
            if open_stack:
                open_stack.pop()
            else:
                unmatched.add(i)        # closes a group it never opened
    unmatched.update(open_stack)        # opens that never close
    if not unmatched:
        return text
    # Second pass: rewrite just those characters.
    return "".join(
        ("\\{" if ch == "{" else "\\}") if i in unmatched else ch
        for i, ch in enumerate(text)
    )


#: TeX primitives/commands that can read or write files, reach the shell, or
#: rebind catcodes — none of which a schematic label has any business using.
#: ``\write18`` is listed before ``\write`` so the alternation matches it whole;
#: the lookahead stops ``\include`` matching ``\includegraphics`` etc.
_DANGEROUS_LATEX_RE = re.compile(
    r"\\(?:write18|write|immediate|input|include|openin|openout|read|"
    r"csname|catcode|directlua|ShellEscape)(?![a-zA-Z])"
)


def contains_dangerous_latex(text: str) -> bool:
    r"""True when *text* contains a high-risk TeX primitive.

    Detects ``\write18``/``\write``, ``\immediate``, ``\input``, ``\include``,
    ``\openin``/``\openout``, ``\read``, ``\csname``, ``\catcode``,
    ``\directlua`` and ``\ShellEscape`` anywhere in the text.  Benign math
    (``$\frac{V_i}{R}$``) does not trigger.  Pure and Qt-free, so both the code
    generator and the UI's load-time warning can share it.  This is a *warning*
    heuristic — the real defence is that every compile runs with
    ``-no-shell-escape`` (see app/preview/latex.py, app/preview/mathrender.py).
    """
    return bool(_DANGEROUS_LATEX_RE.search(text or ""))


def _is_single_brace_group(value: str) -> bool:
    """True if *value* is wholly enclosed in one matching ``{...}`` group."""
    if not (value.startswith("{") and value.endswith("}")):
        return False
    depth = 0
    for i, ch in enumerate(value):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and i != len(value) - 1:
                return False
    return depth == 0


def protect_label_values(options: str) -> str:
    r"""Brace-protect option *values* that TikZ would otherwise mis-parse.

    pgfkeys parses a ``key=value`` option list by splitting on commas and then on
    the **first** ``=`` of each entry — and, unlike :func:`split_top_level`, it
    does **not** treat ``$...$`` as protecting either delimiter. So a value that
    itself contains a comma (``v=$\phi(0,0)$`` → bogus keys ``v=$\phi(0`` / ``0)$``)
    **or** an equals sign (``l=$v=2$`` → value ``$v`` plus a stray ``2$``, a
    "forgotten $" compile error) is misread. Wrapping such a value in braces
    (``v={$\phi(0,0)$}`` / ``l={$v=2$}``) makes pgfkeys treat it atomically;
    rendering is unchanged. Values already a single ``{...}`` group, and segments
    whose value has neither a comma nor an ``=``, are left untouched.
    """
    out: list[str] = []
    for seg in split_top_level(options):
        key, eq, val = seg.partition("=")
        v = val.strip()
        if eq and ("," in v or "=" in v) and not _is_single_brace_group(v):
            out.append(f"{key.strip()}={{{v}}}")
        else:
            out.append(seg.strip())
    return ", ".join(s for s in out if s)


# A user-picked colour is stored as an xcolor extended expression, braced so its
# inner commas survive TikZ option parsing: ``{rgb,255:red,R;green,G;blue,B}``.
# xcolor (always loaded by TikZ) reads it directly, so no \definecolor preamble.
_RGB255_RE = re.compile(
    r"^\{?\s*rgb\s*,\s*255\s*:\s*red\s*,\s*(\d{1,3})\s*;\s*green\s*,\s*(\d{1,3})"
    r"\s*;\s*blue\s*,\s*(\d{1,3})\s*\}?$",
    re.IGNORECASE,
)


def tikz_rgb_color(r: int, g: int, b: int) -> str:
    """The stored/emitted TikZ value for a custom RGB colour (0–255 channels)."""
    r, g, b = (max(0, min(255, int(v))) for v in (r, g, b))
    return f"{{rgb,255:red,{r};green,{g};blue,{b}}}"


def parse_tikz_rgb_color(value: str) -> tuple[int, int, int] | None:
    """Inverse of :func:`tikz_rgb_color` (braces optional); ``None`` if *value*
    is not that form or a channel is out of range."""
    m = _RGB255_RE.match((value or "").strip())
    if not m:
        return None
    rgb = tuple(int(c) for c in m.groups())
    return rgb if all(c <= 255 for c in rgb) else None  # type: ignore[return-value]


def symbol_fill_color(color: str, opacity: float) -> str:
    """Mix a CircuiTikZ body fill with white. Path symbols ignore fill opacity."""
    if not color or opacity == 1:
        return color
    rgb = parse_tikz_rgb_color(color)
    if rgb is not None:
        return tikz_rgb_color(*(round(255 - (255 - v) * opacity) for v in rgb))
    base, _, tint = color.partition("!")
    if tint:
        try:
            return f"{base}!{float(tint) * opacity:g}"
        except ValueError:
            # An existing xcolor mix can be extended with a final white mix.
            return f"{color}!{opacity * 100:g}!white"
    return f"{base}!{opacity * 100:g}"


def dash_lengths(style: str) -> list[float]:
    """Return the on/off lengths in pt for a simple TikZ dash pattern."""
    if not style.startswith("dash pattern="):
        return []
    pattern = style.removeprefix("dash pattern=").strip()
    pairs = re.findall(r"on\s+(\d+(?:\.\d+)?)pt\s+off\s+(\d+(?:\.\d+)?)pt", pattern)
    if not pairs or re.sub(r"on\s+\d+(?:\.\d+)?pt\s+off\s+\d+(?:\.\d+)?pt", "", pattern).strip():
        return []
    values = [float(n) for pair in pairs for n in pair]
    return values if all(0 < n <= 1000 for n in values) else []


def compose_style_options(
    *,
    fill_color: str = "",
    fill_opacity: float = 1.0,
    line_width: float = _DEFAULT_LINE_WIDTH,
    line_style: str = "",
    line_color: str = "",
) -> str:
    """Build a TikZ draw-options string from style fields.

    Order is ``line_style, line width, draw=<line colour>, fill``.  A line width
    equal to the TikZ default (0.4 pt) and empty fill/line_style/line_color are
    omitted, so a fully default style composes to ``""`` (no brackets emitted by
    callers). ``draw=<colour>`` (not a bare colour key) sets only the stroke, so
    a fill and its outline can differ.
    """
    parts: list[str] = []
    if line_style:
        parts.append(line_style)
    if abs(line_width - _DEFAULT_LINE_WIDTH) > 1e-6:
        bw = line_width
        bw_str = (
            str(int(bw)) if bw == int(bw)
            else (f"{bw:.1f}" if bw == round(bw, 1) else f"{bw:.2f}")
        )
        parts.append(f"line width={bw_str}pt")
    if line_color:
        parts.append(f"draw={line_color}")
    if fill_color:
        parts.append(f"fill={fill_color}")
        if fill_opacity != 1:
            parts.append(f"fill opacity={fill_opacity:g}")
    return ", ".join(parts)


def color_label(text: str, color: str) -> str:
    """Apply a picker colour to visible LaTeX text."""
    if not text or not color:
        return text
    rgb = parse_tikz_rgb_color(color)
    if rgb is not None:
        color_group = tikz_rgb_color(*rgb)
    elif re.fullmatch(r"[a-zA-Z][a-zA-Z0-9]*(?:![0-9]+(?:![a-zA-Z][a-zA-Z0-9]*)?)*", color):
        color_group = "{" + color + "}"
    else:
        return text
    return rf"\textcolor{color_group}{{{text}}}"


def option_values(options: str) -> dict[str, str]:
    """Read top-level keys without interpreting commas inside math or groups."""
    values = {}
    for entry in split_top_level(options):
        key, _, value = entry.partition("=")
        if key.strip():
            values[key.strip()] = value.strip()
    return values


def replace_options(options: str, edits: dict[str, str | None]) -> str:
    """Replace only the requested keys. None removes a key, empty adds a flag."""
    entries = [entry.strip() for entry in split_top_level(options)
               if entry.strip() and entry.partition("=")[0].strip() not in edits]
    for key, value in edits.items():
        if value is not None:
            entries.append(f"{key}={value}" if value else key)
    return ", ".join(entries)


def shortstack_lines(value: str) -> list[str]:
    """Recognize a complete, optionally grouped LaTeX shortstack."""
    value = value.strip()
    if _is_single_brace_group(value):
        value = value[1:-1].strip()
    match = re.fullmatch(r"\\shortstack(?:\[[lcr]\])?\s*(\{.*\})", value, re.DOTALL)
    if not match or not _is_single_brace_group(match[1]):
        return []
    return match[1][1:-1].split(r"\\")


def stacked_lines(value: str) -> tuple[str, str] | None:
    if _is_single_brace_group(value):
        value = value[1:-1]
    first, separator, second = value.partition(" and ")
    return (first, second) if separator else None


def rectangle_lines(text: str, color: str = "") -> str:
    """Preserve empty lines and prevent a leading '[' becoming a line spacing option."""
    return r"\\{}".join(color_label(balance_braces(line), color) or r"\strut"
                        for line in text.splitlines())


def quantity_label(value: str) -> str:
    """Convert a CircuiTikZ quantity to a standalone siunitx label."""
    match = re.fullmatch(r"([+-]?[\d.eE+-]+)\s*<(\\[a-zA-Z\\]+)>", value)
    if not match:
        return value
    number, unit = match.groups()
    return rf"\qty{{{number}}}{{{unit}}}"


def center_stacked_labels(options: str) -> str:
    r"""Vertically centre stacked ``l``/``a`` labels of a **vertical** path component.

    CircuiTikZ places these labels by their ``mid west``/``mid east`` anchor, which
    follows the text baseline. A ``\shortstack``'s baseline is its bottom line, so
    the whole stack rides up (issue #65). ``$\vcenter{\hbox{…}}$`` moves the baseline
    so the stack is centred like a one-line label. Values without a ``\\`` line
    break are left untouched."""
    result = []
    for option in split_top_level(options):
        key, eq, value = option.partition("=")
        key, value = key.strip(), value.strip()
        if eq and key.rstrip("^_") in {"l", "a", "label", "annotation"} and r"\\" in value:
            if _is_single_brace_group(value):
                value = value[1:-1]
            option = rf"{key}={{$\vcenter{{\hbox{{{value}}}}}$}}"
        if option.strip():
            result.append(option.strip())
    return ", ".join(result)


def color_path_labels(options: str, color: str) -> str:
    if not color:
        return options
    from app.components.controls import SLOT_STYLES, slot_style

    result = []
    values = option_values(options)
    for option in split_top_level(options):
        key, eq, value = option.partition("=")
        key, value = key.strip(), value.strip()
        if key and key[0] in SLOT_STYLES and {"text", "color"} & slot_style(values, key[0]).keys():
            result.append(option.strip())
        elif eq and key.rstrip("^_") in {"l2", "a2"} and (lines := stacked_lines(value)):
            first, second = (color_label(line, color) for line in lines)
            result.append(f"{key}={{{first} and {second}}}")
        elif eq and value and key.rstrip("^_<>") in {"l", "v", "i", "a", "t", "f"}:
            if _is_single_brace_group(value):
                value = value[1:-1]
            # CircuiTikZ only parses the angle-bracket syntax at the top level.
            value = quantity_label(value)
            result.append(f"{key}={{{color_label(value, color)}}}")
        elif option.strip():
            result.append(option.strip())
    return ", ".join(result)
