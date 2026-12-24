"""
Component library folders (spec §5.10): the Qt-free file layer in
``app.schematic.component_library``. One ``.hvc`` file per component, names unique
within a library by filename (case-insensitive), copies only (no links).
"""

from __future__ import annotations

import json
import os
from dataclasses import replace

import pytest

from app.components import custom
from app.components.model import CustomComponentSpec
from app.schematic import component_library as complib
from app.schematic import io


def _spec(display_name: str = "My Amp", extra_options: str = "") -> CustomComponentSpec:
    return CustomComponentSpec(
        name=custom.make_kind(display_name), display_name=display_name,
        category=custom.CUSTOM_CATEGORY, base_kind="R",
        ctikzset=["resistors/width=0.5"], extra_options=extra_options,
        pins=[{"name": "in", "offset": [0.0, 0.0], "anchor": None},
              {"name": "out", "offset": [2.0, 0.0], "anchor": None}],
        bbox=(0.0, -0.25, 2.0, 0.25), default_span=(2.0, 0.0),
        geometry={"viewBox": "0 0 1 1", "paths": [], "glyphs": []},
        ctikz_version="1.6.7",
    )


@pytest.fixture
def lib(tmp_path):
    return complib.Library(tmp_path / "lib", "Lib")


@pytest.fixture
def other(tmp_path):
    return complib.Library(tmp_path / "other", "Other")


def test_file_stem_is_kebab_case():
    assert complib.file_stem("My Amp") == "my-amp"
    assert complib.file_stem("  Op-Amp (fast) ") == "op-amp-fast"
    assert complib.file_stem("x_y") == "x-y"
    assert complib.file_stem("///") == "component"


def test_add_writes_one_versioned_file_and_reads_back(lib):
    spec = _spec()
    path = complib.add(lib, spec)
    assert path == lib.path / "my-amp.hvc"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == io._FORMAT_VERSION
    assert {k: v for k, v in data.items() if k != "version"} == io._custom_spec_to_dict(spec)
    assert complib.same_definition(complib.read_component(path), spec)
    assert [p.name for p in lib.path.iterdir()] == ["my-amp.hvc"]   # no temp files left


def test_missing_library_folder_lists_empty_and_is_created_on_first_add(lib):
    assert not lib.path.exists()
    assert not lib.read_only
    assert complib.list_entries(lib) == ([], [])
    complib.add(lib, _spec())
    assert lib.path.is_dir()


@pytest.mark.parametrize("other_name", ["My Amp", "my amp", "MY-AMP", "my  amp"])
def test_names_are_unique_by_filename_ignoring_case(lib, other_name):
    complib.add(lib, _spec("My Amp"))
    with pytest.raises(complib.NameClash) as clash:
        complib.add(lib, _spec(other_name))
    assert clash.value.path == lib.path / "my-amp.hvc"


def test_replace_overwrites_the_existing_file(lib):
    (lib.path).mkdir()
    complib.write_component(lib.path / "My-Amp.hvc", _spec())        # hand-named file
    complib.add(lib, _spec(extra_options="thick"), replace=True)
    assert [p.name for p in lib.path.iterdir()] == ["My-Amp.hvc"]
    assert complib.read_component(lib.path / "My-Amp.hvc").extra_options == "thick"


def test_list_entries_sorts_and_skips_bad_files(lib):
    complib.add(lib, _spec("Zeta"))
    complib.add(lib, _spec("alpha"))
    (lib.path / "broken.hvc").write_text("{not json", encoding="utf-8")
    newer = {"version": "99.0", **io._custom_spec_to_dict(_spec("Newer"))}
    (lib.path / "newer.hvc").write_text(json.dumps(newer), encoding="utf-8")
    (lib.path / ".tmp-x.hvc").write_text("{}", encoding="utf-8")
    (lib.path / "notes.txt").write_text("ignored", encoding="utf-8")
    entries, errors = complib.list_entries(lib)
    assert [e.spec.display_name for e in entries] == ["alpha", "Zeta"]
    assert len(errors) == 2
    assert any("newer Heaviside" in e for e in errors)


def test_file_without_a_version_is_rejected(lib):
    lib.path.mkdir()
    path = lib.path / "old.hvc"
    path.write_text(json.dumps(io._custom_spec_to_dict(_spec())), encoding="utf-8")
    with pytest.raises(complib.LibraryError):
        complib.read_component(path)


def test_find(lib):
    assert complib.find(lib, "My Amp") is None
    path = complib.add(lib, _spec())
    assert complib.find(lib, "my amp") == path


def test_rename_updates_name_kind_and_file(lib):
    complib.add(lib, _spec())
    entry = complib.list_entries(lib)[0][0]
    path = complib.rename(entry, "Big  Amp")
    assert path == lib.path / "big-amp.hvc"
    assert not (lib.path / "my-amp.hvc").exists()
    spec = complib.read_component(path)
    assert (spec.display_name, spec.name) == ("Big Amp", "custom:big amp")


def test_rename_case_only(lib):
    complib.add(lib, _spec("my amp"))
    entry = complib.list_entries(lib)[0][0]
    complib.rename(entry, "My Amp")
    entries = complib.list_entries(lib)[0]
    assert [e.spec.display_name for e in entries] == ["My Amp"]


def test_rename_refuses_a_taken_name(lib):
    complib.add(lib, _spec("A"))
    complib.add(lib, _spec("B"))
    entry = next(e for e in complib.list_entries(lib)[0] if e.spec.display_name == "A")
    with pytest.raises(complib.NameClash):
        complib.rename(entry, "b")


def test_copy_and_move_between_libraries(lib, other):
    complib.add(lib, _spec())
    entry = complib.list_entries(lib)[0][0]
    complib.copy_to(entry, other)
    assert complib.find(lib, "My Amp") and complib.find(other, "My Amp")
    with pytest.raises(complib.NameClash):
        complib.copy_to(entry, other)
    complib.move_to(entry, other, replace=True)
    assert complib.find(lib, "My Amp") is None
    assert complib.find(other, "My Amp") is not None


def test_move_within_the_same_library_is_a_no_op(lib):
    path = complib.add(lib, _spec())
    entry = complib.list_entries(lib)[0][0]
    assert complib.move_to(entry, lib) == path
    assert path.exists()


def test_same_definition_compares_every_saved_field():
    assert complib.same_definition(_spec(), _spec())
    assert not complib.same_definition(_spec(), _spec(extra_options="thick"))
    assert not complib.same_definition(_spec(), replace(_spec(), geometry={"paths": []}))


def test_renamed_changes_only_the_names():
    spec = complib.renamed(_spec(), " Amp  2 ")
    assert (spec.display_name, spec.name) == ("Amp 2", "custom:amp 2")
    assert spec.geometry == _spec().geometry


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="needs POSIX permissions as a normal user")
def test_read_only_library_refuses_writes(lib):
    complib.add(lib, _spec())
    os.chmod(lib.path, 0o555)
    try:
        assert lib.read_only
        with pytest.raises(complib.LibraryError):
            complib.add(lib, _spec("Other"))
        entry = complib.list_entries(lib)[0][0]
        with pytest.raises(complib.LibraryError):
            complib.rename(entry, "New")
    finally:
        os.chmod(lib.path, 0o755)
