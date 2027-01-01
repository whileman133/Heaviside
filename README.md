<p align="center">
  <img src="assets/icon.png" alt="Heaviside logo" width="120">
</p>

# Heaviside

[![CI](https://github.com/whileman133/Heaviside/actions/workflows/ci.yml/badge.svg)](https://github.com/whileman133/Heaviside/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/whileman133/Heaviside?include_prereleases&display_name=tag&sort=semver)](https://github.com/whileman133/Heaviside/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A desktop editor for publication-quality circuit diagrams in
[CircuiTikZ](https://github.com/circuitikz/circuitikz), with typeset math labels.
Built for researchers, educators, and engineers who write in LaTeX, Overleaf, or LyX.

## Download

| Platform | Download |
| --- | --- |
| macOS (Apple Silicon) | [Heaviside-macos-arm64.dmg](https://github.com/whileman133/Heaviside/releases/latest/download/Heaviside-macos-arm64.dmg) |
| Windows (x64) | [Installer](https://github.com/whileman133/Heaviside/releases/latest/download/Heaviside-windows-x64-setup.exe) · [Portable .zip](https://github.com/whileman133/Heaviside/releases/latest/download/Heaviside-windows-x64.zip) |
| Linux (x64) | [AppImage](https://github.com/whileman133/Heaviside/releases/latest/download/Heaviside-linux-x86_64.AppImage) · [Portable .tar.gz](https://github.com/whileman133/Heaviside/releases/latest/download/Heaviside-linux-x64.tar.gz) |
| Linux (arm64, e.g. Raspberry Pi) | [AppImage](https://github.com/whileman133/Heaviside/releases/latest/download/Heaviside-linux-aarch64.AppImage) · [Portable .tar.gz](https://github.com/whileman133/Heaviside/releases/latest/download/Heaviside-linux-arm64.tar.gz) |
| Intel Mac, older Linux | [Build from source](#build-from-source) |

Checksums and release notes are on the [Releases page](https://github.com/whileman133/Heaviside/releases).

**Requirements.** The editor works on its own, including PDF, SVG, and PNG export and
**Edit ▸ Copy as Image**. With `pdflatex` and the `circuitikz` package (TeX Live or
MiKTeX) you also get the live preview, and images compiled by LaTeX. With LaTeX
installed, EPS and SVG export also need [Poppler](https://poppler.freedesktop.org/)
or [Inkscape](https://inkscape.org/).

**Platform notes.**

* Windows: the app is not code-signed yet, so SmartScreen warns on first run.
  Click **More info → Run anyway**.
* Linux: x64 builds need glibc 2.35+ (Ubuntu 22.04, Debian 12, Fedora 36 or
  newer); arm64 builds need glibc 2.39+ (Ubuntu 24.04, Debian 13, Raspberry Pi OS
  Trixie). Make the AppImage executable first: `chmod +x Heaviside-*.AppImage`.

<table>
  <tr>
    <td align="center" colspan="2">
    <img src="docs/images/demo.gif" alt="Building an RC low-pass filter in Heaviside: drawing, wiring, and labeling while the CircuiTikZ source and compiled LaTeX preview update live"><br>
      <sub><b>Live editing</b> · draw, wire, and label while the source and compiled preview update</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="docs/images/examples/porous-electrode-dark.png" alt="Porous electrode interface model open in the Heaviside editor, dark mode"><br>
      <sub><b>Porous Electrode Interface</b> · dark mode</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/images/examples/boost-converter-dark.png" alt="Boost converter power-electronics example open in the Heaviside editor, dark mode"><br>
      <sub><b>Boost Converter</b> · dark mode</sub>
    </td>
  </tr>
</table>

## Features

* **Real CircuiTikZ.** The preview is your schematic compiled by `pdflatex`, and
  the palette symbols are extracted from compiled CircuiTikZ, so the canvas
  matches the output.
* **Typeset math.** Labels are LaTeX (`$R_1$`, `$v(t)$`), shown on the canvas as
  they will print.
* **Smart wiring.** Right-angle routing, automatic junction dots, open-terminal
  markers, and hops at crossings.
* **Figures that stay current.** Schematics are `.hv` files that live beside your
  manuscript, and every save refreshes the `.tex`, `.pdf`, and `.png` exports
  next to them.
* **Images without LaTeX.** No TeX installation? Export a clean PNG, SVG, or PDF, or
  paste the circuit straight into a lab report.
* **Custom components and libraries.** Build your own symbols and reuse them
  across projects.
* **Offline desktop app.** Uses your local TeX installation; no server required.

Need a quick diagram in the browser with nothing to install? Try
[CircuiTikZ Designer](https://circuit2tikz.tf.fau.de/designer/). Heaviside is for
figures you keep and revise over the life of a project.

## Getting started

1. Start a schematic with **File → New**, or open one from **File → Open Example**.
2. Drag symbols from the palette onto the grid, then drag between terminals to wire them.
3. Select a component or wire to edit its label, value, and style in the
   properties panel.
4. **File → Save** writes the `.hv` file and refreshes its exports. Use
   **File → Export** for other formats (`.svg`, `.eps`).

Questions and ideas are welcome in
[Discussions](https://github.com/whileman133/Heaviside/discussions); report bugs
as [issues](https://github.com/whileman133/Heaviside/issues/new).

## Build from source

Requires [`uv`](https://docs.astral.sh/uv/) and Python 3.12 or newer.

```sh
uv run heaviside
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for tests, packaging, regenerating the
symbol library, and the codebase layout.

## Contributors

Thank you to everyone who has contributed to Heaviside:

* [@songoffireandice03](https://github.com/songoffireandice03): symbol line
  styles, coloring for more components, and many quality-of-life features
  ([#51](https://github.com/whileman133/Heaviside/pull/51),
  [#57](https://github.com/whileman133/Heaviside/pull/57),
  [#59](https://github.com/whileman133/Heaviside/pull/59))
* [@vaishnavidesai09](https://github.com/vaishnavidesai09): a fix for the paste
  action ([#34](https://github.com/whileman133/Heaviside/pull/34))

Thanks also to everyone who has reported bugs and suggested features. Contributions
are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Heaviside is released under the [MIT License](LICENSE). The standalone builds
bundle Qt/PySide6 under the LGPL v3; see
[`licenses/THIRD_PARTY_LICENSES.md`](licenses/THIRD_PARTY_LICENSES.md).
