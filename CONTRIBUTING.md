# Contributing to Heaviside

Thanks for your interest in improving Heaviside. This guide covers how to set up
a development environment, the conventions the codebase follows, and the one
hard rule for every change.

## Development setup

Heaviside uses [`uv`](https://docs.astral.sh/uv/) for environment and dependency
management and targets **Python ≥ 3.12**.

```sh
uv sync                       # create the environment and install dependencies
uv run heaviside              # run the app
uv run pytest                 # run the full test suite with coverage
QT_QPA_PLATFORM=offscreen uv run pytest   # headless (CI / no display)
```

The preview pipeline shells out to `pdflatex` (TeX Live or MiKTeX, with the
`circuitikz` package). It is not needed to run the test suite — tests that
require it are skipped automatically when it is absent.

## Architecture in one paragraph

The codebase is layered so that all the real logic is testable without a display.
The **data model** (`app/schematic/`, `app/components/`) is plain Python
dataclasses plus pure functions — no Qt. The **code generator** (`app/codegen/`)
is a pure, deterministic `Schematic → CircuiTikZ` translator. The **command
layer** (`app/canvas/commands.py`) implements undo/redo as Qt-free command
objects over the model. Only `app/canvas/scene.py`, `view.py`, `items.py` and
`app/ui/` depend on Qt, and they are a thin shell that turns user input into
commands and paints the model. Keep new logic in the pure layers wherever
possible — that is what keeps the project easy to test and reason about.

![Heaviside architecture: a Qt View layer (UI shell, canvas, undoable commands, preview engine) above a pure-Python Model layer (schematic model, component library, CircuiTikZ generator) that emits LaTeX source and a rendered preview](docs/images/architecture.svg)

```
app/
  canvas/      # QGraphicsScene/View, items, undo commands, SVG symbol rendering
  codegen/     # Schematic → CircuiTikZ source
  components/  # Component model + registry of component kinds
  preview/     # pdflatex compile worker and LaTeX templating
  schematic/   # data model, JSON I/O, validation
  ui/          # main window, palette, properties, source panel
main.py        # entry point
components/    # Generated symbol data (geometry.json, definitions.json) + generator
tests/         # pytest suite
```

[`PROJECT_SPEC.md`](PROJECT_SPEC.md) is the authoritative, living specification
of behavior.

## The one hard rule: keep tests and spec in sync

A change is **not complete** until both of these are true:

1. **Tests** reflect the change. Add regression tests for bug fixes, update
   tests whose expected behavior changed, and remove tests for deleted behavior.
   New logic in the pure layers should be unit-tested; the test suite runs
   headless and is expected to stay green.

2. **`PROJECT_SPEC.md`** reflects the change. The spec is a living document (see
   its §0) and must stay in sync with the implementation at all times — prose,
   invariants, commands, keyboard shortcuts, acceptance criteria, and the §13
   test table.

3. **`CHANGELOG.md`** reflects user-facing changes. Add additions, changes,
   fixes, and removals under the `## [Unreleased]` heading. Internal-only
   refactors that change no behavior may be skipped.

Please run `QT_QPA_PLATFORM=offscreen uv run pytest` before opening a pull
request and confirm the suite passes.

## Packaging a standalone app

Build a self-contained bundle with [PyInstaller](https://pyinstaller.org):

```sh
uv run python scripts/build.py    # or: uv run pyinstaller --noconfirm --clean heaviside.spec
```

`build.py` is cross-platform (macOS, Windows, Linux): it regenerates the app
icons from `assets/icon.png`, ensures the bundled license texts are present, and
runs PyInstaller. Output is `dist/Heaviside.app` on macOS and `dist/Heaviside/`
elsewhere. Build configuration lives in [`heaviside.spec`](heaviside.spec).

### Redistributing the standalone app (LGPL compliance)

Using PySide6 (LGPL v3) as an ordinary dependency imposes no extra obligations,
and the other Python dependencies (`pydantic`, `qtawesome`) are MIT. If you
**redistribute the bundled `.app` / `.exe`**, the LGPLv3 attaches obligations to
that binary for the bundled Qt/PySide6. The files in [`licenses/`](licenses/),
which the build bundles inside the distributable, satisfy them:

- **Notice and license text:** `licenses/THIRD_PARTY_LICENSES.md` plus
  `LGPL-3.0.txt` (and `GPL-3.0.txt`, fetched at build time) ship inside the
  `.app` / `Heaviside/` folder.
- **Corresponding source:** the notice links to the exact PySide6/Qt source
  releases bundled.
- **Relinking:** the build is a *directory* bundle (`.app` / onedir), so the Qt
  libraries are separate, user-replaceable files. Do **not** switch to a
  PyInstaller *onefile* build, which would defeat this.

Heaviside itself stays MIT; the LGPL touches only the bundled Qt portion.

## Regenerating the symbol library (after a CircuiTikZ update)

The palette symbols and their pin positions are not hand-drawn: they are
extracted from compiled CircuiTikZ output (`latex` + `dvisvgm`), with anchors
measured via pgf's `\pgfpointanchor` (see
[`app/components/render.py`](app/components/render.py)). When a new CircuiTikZ
release moves or redraws symbols, re-render the shipped library with the
**single sanctioned script**:

```sh
python components/generate_components.py   # needs latex + dvisvgm (+ Ghostscript for filled symbols)
uv run pytest                              # the suite guards the regenerated data files
```

It treats `components/definitions.json` as the source of truth and rewrites it
plus `components/geometry.json`, re-measuring each multi-terminal symbol's
anchors so grid alignment reflows automatically, and stamps the file with the
CircuiTikZ version it rendered against (`circuitikz_version`).

## Cutting a release

Maintainers: the release procedure (version bumping across the four files that
carry the version, tagging, and publishing the binary build) is documented in
[`docs/releasing.md`](docs/releasing.md).

## Security note for the preview pipeline

A `.hv` file may be authored by someone other than the person opening it, and
label/text fields are emitted verbatim into the generated LaTeX (this is
intentional — users type real LaTeX math). The compile pipeline therefore passes
`pdflatex` its arguments as a list (never `shell=True`) and includes
`-no-shell-escape`, so a crafted label can never invoke shell commands. Any
change to `app/preview/latex.py` must preserve both properties; they are guarded
by `tests/test_latex_security.py`.

## How this codebase was built

Heaviside was developed spec-first with substantial help from AI coding
assistants (Anthropic's Claude). The full methodology — the model used for each
layer, where extended thinking was applied, and the spec-driven workflow — is
documented in [`docs/ai-development.md`](docs/ai-development.md). The spec is the source of truth: it was
written first and the implementation follows it, which is why the test suite and
specification are kept rigorously in sync. Contributions are reviewed on their
merits — correctness, tests, and spec alignment — regardless of how they were
authored.
