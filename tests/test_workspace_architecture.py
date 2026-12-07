"""Architecture guards ensuring radforge_core, radforge_pacs, radforge_ai, and voxplane.core stay decoupled."""
from __future__ import annotations

import ast
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def _top_module(name: str | None) -> str:
    return (name or "").split(".", 1)[0]


def _imported_roots(py_file: Path) -> tuple[set[str], set[str]]:
    """Return (all_imported_roots, top_level_imported_roots) for a Python file."""
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    all_roots: set[str] = set()
    top_level_roots: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                all_roots.add(_top_module(alias.name))
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            all_roots.add(_top_module(node.module))

    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_level_roots.add(_top_module(alias.name))
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            top_level_roots.add(_top_module(node.module))

    return all_roots, top_level_roots


def test_radforge_core_has_no_ui_pacs_ai_or_top_level_vtk_imports() -> None:
    core_dir = ROOT / "packages" / "radforge-core" / "src" / "radforge_core"
    forbidden = {"PySide6", "shiboken6", "voxplane", "radforge_pacs", "radforge_ai", "pynetdicom"}
    for py_file in sorted(core_dir.rglob("*.py")):
        all_roots, top_roots = _imported_roots(py_file)
        assert not (all_roots & forbidden), f"{py_file} imports forbidden {all_roots & forbidden}"
        assert not (top_roots & {"vtk", "vtkmodules"}), f"{py_file} has top-level VTK import"
        if py_file.name != "connected_components.py":
            assert not (all_roots & {"vtk", "vtkmodules"}), f"{py_file} directly imports VTK"


def test_radforge_pacs_has_no_ui_ai_or_vtk_imports() -> None:
    pacs_dir = ROOT / "packages" / "radforge-pacs" / "src" / "radforge_pacs"
    forbidden = {"PySide6", "shiboken6", "voxplane", "radforge_ai", "vtk", "vtkmodules"}
    for py_file in sorted(pacs_dir.rglob("*.py")):
        all_roots, _ = _imported_roots(py_file)
        assert not (all_roots & forbidden), f"{py_file} imports forbidden {all_roots & forbidden}"


def test_radforge_ai_has_no_ui_pacs_or_vtk_imports() -> None:
    ai_dir = ROOT / "packages" / "radforge-ai" / "src" / "radforge_ai"
    forbidden = {"PySide6", "shiboken6", "voxplane", "radforge_pacs", "vtk", "vtkmodules"}
    for py_file in sorted(ai_dir.rglob("*.py")):
        all_roots, _ = _imported_roots(py_file)
        assert not (all_roots & forbidden), f"{py_file} imports forbidden {all_roots & forbidden}"


def test_voxplane_core_has_no_direct_pyside6_imports() -> None:
    vox_core = ROOT / "src" / "voxplane" / "core"
    for py_file in sorted(vox_core.rglob("*.py")):
        all_roots, _ = _imported_roots(py_file)
        assert "PySide6" not in all_roots and "shiboken6" not in all_roots, (
            f"{py_file} must not directly import PySide6/shiboken6"
        )


def test_headless_packages_import_and_run_without_pyside6_voxplane_vtk_or_scipy() -> None:
    script = """
import importlib.abc
import sys
import numpy as np

BLOCKED = {"PySide6", "shiboken6", "voxplane", "vtk", "vtkmodules", "scipy"}

class Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname.split(".", 1)[0] in BLOCKED:
            raise ImportError(f"Blocked by architecture test: {fullname}")
        return None

sys.meta_path.insert(0, Blocker())

import radforge_core
import radforge_core.messages as messages
import radforge_core.connected_components as cc
import radforge_core.water_qa
import radforge_core.volume_edit
import radforge_core.mpr_reslicer
import radforge_core.pixel_codecs
import radforge_core.pet
import radforge_pacs
import radforge_pacs.client
import radforge_pacs.dimse_client
import radforge_ai
import radforge_ai.nodule_detection
import radforge_ai.ct_radiomics

msg = messages.Message("errors.outOfMemory")
assert str(msg), "Expected non-empty standalone message"
assert "en-US" in messages.bundled_locales()

# Pure-Python 4-connected labeling check: two orthogonal regions + diagonal pixel kept separate.
mask = np.array([
    [1, 1, 0, 0],
    [1, 0, 0, 1],
    [0, 0, 1, 1],
    [0, 1, 0, 0],
], dtype=np.uint8)
labels = cc.label_components_2d(mask)
assert labels.shape == mask.shape
assert labels[0, 0] == labels[0, 1] == labels[1, 0] > 0
assert labels[1, 3] == labels[2, 2] == labels[2, 3] > 0
assert labels[0, 0] != labels[1, 3]
assert labels[3, 1] != labels[2, 2] and labels[3, 1] > 0
assert labels[0, 2] == 0

assert radforge_ai.bridge_path("totalsegmentator_bridge.py").is_file()
assert radforge_ai.bridge_path("radiomics_bridge.py").is_file()
assert radforge_ai.bridge_path("nodule_detection_bridge.py").is_file()
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([
        str(ROOT / "packages" / "radforge-core" / "src"),
        str(ROOT / "packages" / "radforge-pacs" / "src"),
        str(ROOT / "packages" / "radforge-ai" / "src"),
    ])
    proc = subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
