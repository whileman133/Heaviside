"""
Custom component libraries on disk (Qt-free, spec §5.10).

A *library* is a folder of ``.hvc`` files, one custom component per file. Each
file holds the same JSON as a ``custom_components`` entry in a ``.hv`` file, plus
the file-format ``version`` that gates the ``.hv`` loader (so a component saved by
a newer build is skipped rather than silently stripped by an older one).

Libraries only ever hand out copies: placing a library component copies its
definition into the project, and adding a project component to a library writes
a new file. Nothing links the two, so no extra fields are saved in the ``.hv``.

Names are unique within a library, compared on the filename without case
(``My Amp`` is stored as ``my-amp.hvc``). A project and a library may each hold a
component with the same name; the caller compares the definitions only when one
would replace the other (:func:`same_definition`).

Deleting a file is left to the caller, which moves it to the Trash (a Qt call).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from app.components.custom import make_kind
from app.components.model import CustomComponentSpec
from app.schematic import io

#: File suffix of a library component.
SUFFIX = ".hvc"

#: Refuse implausibly large component files (geometry is a few tens of KB).
_MAX_BYTES = 5 * 1024 * 1024


class LibraryError(Exception):
    """A library file could not be read or written."""


class NameClash(LibraryError):
    """The target library already has a component with this name."""

    def __init__(self, path: Path) -> None:
        super().__init__(f"A component named {path.stem!r} already exists in this library.")
        self.path = path


@dataclass(frozen=True)
class Library:
    """A library folder. ``name`` is what the palette shows."""

    path: Path
    name: str

    @property
    def read_only(self) -> bool:
        """True when the folder exists but cannot be written. A folder that does
        not exist yet (the default library before first use) is writable."""
        return self.path.is_dir() and not os.access(self.path, os.W_OK)


@dataclass(frozen=True)
class LibraryEntry:
    """One component file in a library."""

    library: Library
    path: Path
    spec: CustomComponentSpec


def file_stem(display_name: str) -> str:
    """The kebab-case filename stem for *display_name* (``"My Amp"`` → ``"my-amp"``)."""
    stem = re.sub(r"[\W_]+", "-", display_name.casefold()).strip("-")
    return stem or "component"


def renamed(spec: CustomComponentSpec, display_name: str) -> CustomComponentSpec:
    """A copy of *spec* under a new display name (and the matching kind key)."""
    display_name = " ".join(display_name.split())
    return replace(spec, name=make_kind(display_name), display_name=display_name)


def same_definition(a: CustomComponentSpec, b: CustomComponentSpec) -> bool:
    """True when *a* and *b* define the same component (every saved field)."""
    return io._custom_spec_to_dict(a) == io._custom_spec_to_dict(b)


def read_component(path: Path) -> CustomComponentSpec:
    """Load one ``.hvc`` file. Raises :class:`LibraryError` when it is unreadable,
    malformed, or saved in a format version this build does not know."""
    try:
        if path.stat().st_size > _MAX_BYTES:
            raise LibraryError(f"{path.name}: file is too large")
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LibraryError(f"{path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise LibraryError(f"{path.name}: not a component file")
    version = data.get("version")
    if version not in io._KNOWN_VERSIONS:
        raise LibraryError(f"{path.name}: saved by a newer Heaviside (format {version!r})")
    spec = io._dict_to_custom_spec(data)
    if spec is None:
        raise LibraryError(f"{path.name}: not a component file")
    return spec


def write_component(path: Path, spec: CustomComponentSpec) -> None:
    """Write *spec* to *path* atomically (a temp file in the same folder, then a
    rename), so a crash never leaves a half-written component behind."""
    data = {"version": io._FORMAT_VERSION, **io._custom_spec_to_dict(spec)}
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=SUFFIX)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def list_entries(library: Library) -> tuple[list[LibraryEntry], list[str]]:
    """The library's components sorted by display name, and a message for each
    file that could not be read (skipped, never fatal)."""
    if not library.path.is_dir():
        return [], []
    entries: list[LibraryEntry] = []
    errors: list[str] = []
    for path in sorted(library.path.glob(f"*{SUFFIX}")):
        if path.name.startswith("."):
            continue
        try:
            entries.append(LibraryEntry(library, path, read_component(path)))
        except LibraryError as exc:
            errors.append(str(exc))
    entries.sort(key=lambda e: e.spec.display_name.casefold())
    return entries, errors


def find(library: Library, display_name: str) -> Path | None:
    """The file in *library* holding a component called *display_name*, compared on
    the filename without case, or ``None``."""
    stem = file_stem(display_name)
    if library.path.is_dir():
        for path in library.path.glob(f"*{SUFFIX}"):
            if path.stem.casefold() == stem:
                return path
    return None


def _check_writable(library: Library) -> None:
    if library.read_only:
        raise LibraryError(f"The library {library.name!r} is read-only.")


def add(library: Library, spec: CustomComponentSpec, *, replace: bool = False) -> Path:
    """Save *spec* into *library*. Raises :class:`NameClash` when a component of
    that name exists and *replace* is false; with *replace* the existing file is
    overwritten (keeping its filename)."""
    _check_writable(library)
    existing = find(library, spec.display_name)
    if existing is not None and not replace:
        raise NameClash(existing)
    path = existing or library.path / f"{file_stem(spec.display_name)}{SUFFIX}"
    write_component(path, spec)
    return path


def rename(entry: LibraryEntry, display_name: str) -> Path:
    """Rename a library component (its display name, kind key and filename).
    Projects that placed it keep their own copies under the old name."""
    _check_writable(entry.library)
    spec = renamed(entry.spec, display_name)
    clash = find(entry.library, spec.display_name)
    if clash is not None and clash != entry.path:
        raise NameClash(clash)
    target = entry.library.path / f"{file_stem(spec.display_name)}{SUFFIX}"
    write_component(entry.path, spec)
    if target.name != entry.path.name:
        os.replace(entry.path, target)   # also handles a case-only rename
    return target


def copy_to(entry: LibraryEntry, library: Library, *, replace: bool = False) -> Path:
    """Copy a component into another library (see :func:`add` for *replace*)."""
    return add(library, entry.spec, replace=replace)


def move_to(entry: LibraryEntry, library: Library, *, replace: bool = False) -> Path:
    """Move a component into another library: copy it, then remove the original."""
    _check_writable(entry.library)
    if library.path.resolve() == entry.library.path.resolve():
        return entry.path
    path = copy_to(entry, library, replace=replace)
    entry.path.unlink()
    return path
