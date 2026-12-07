"""Architecture guards ensuring radforge_core, radforge_pacs, radforge_ai, and voxplane.core stay decoupled."""
from __future__ import annotations

import ast
import importlib.util
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def _package_dir(name: str) -> Path:
    spec = importlib.util.find_spec(name)
    assert spec is not None and spec.origin is not None, f"Could not locate {name}"
    return Path(spec.origin).resolve().parent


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


def test_radforge_core_has_no_ui_pacs_ai_data_or_top_level_vtk() -> None:
    core_dir = _package_dir("radforge_core")
    assert not (core_dir / "data").exists(), "radforge_core must not bundle natural-language UI catalogs"
    forbidden = {"PySide6", "shiboken6", "voxplane", "radforge_pacs", "radforge_ai", "pynetdicom"}
    for py_file in sorted(core_dir.rglob("*.py")):
        all_roots, top_roots = _imported_roots(py_file)
        assert not (all_roots & forbidden), f"{py_file} imports forbidden {all_roots & forbidden}"
        assert not (top_roots & {"vtk", "vtkmodules"}), f"{py_file} has top-level VTK import"
        if py_file.name != "connected_components.py":
            assert not (all_roots & {"vtk", "vtkmodules"}), f"{py_file} directly imports VTK"


def test_radforge_pacs_has_no_ui_ai_or_vtk_imports() -> None:
    pacs_dir = _package_dir("radforge_pacs")
    forbidden = {"PySide6", "shiboken6", "voxplane", "radforge_ai", "vtk", "vtkmodules"}
    for py_file in sorted(pacs_dir.rglob("*.py")):
        all_roots, _ = _imported_roots(py_file)
        assert not (all_roots & forbidden), f"{py_file} imports forbidden {all_roots & forbidden}"


def test_radforge_ai_has_no_ui_pacs_or_vtk_imports() -> None:
    ai_dir = _package_dir("radforge_ai")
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
import tempfile
from pathlib import Path
import numpy as np

BLOCKED = {"PySide6", "shiboken6", "voxplane", "vtk", "vtkmodules", "scipy"}

class Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname.split(".", 1)[0] in BLOCKED:
            raise ImportError(f"Blocked by architecture test: {fullname}")
        return None

sys.meta_path.insert(0, Blocker())

import radforge_core
import radforge_core.connected_components as cc
import radforge_core.errors as errors
import radforge_core.messages as messages
import radforge_core.nrrd_exchange as nrrd
import radforge_core.sampling as sampling
import radforge_core.water_qa
import radforge_core.volume_edit
import radforge_core.mpr_reslicer
import radforge_core.pixel_codecs
import radforge_core.pet
from radforge_core.model.dicom_types import PixelSpacing
import radforge_pacs
import radforge_pacs.client
import radforge_pacs.dimse_client
import radforge_ai
import radforge_ai.nodule_detection
import radforge_ai.ct_radiomics

# Translation-free error & standalone message contract
assert messages.bundled_locales() == ()
msg = messages.Message("errors.outOfMemory")
assert str(msg) == "errors.outOfMemory"
err = errors.RadForgeValueError("sampling.invalid_shape", width=0, height=5)
assert errors.error_code(err) == "sampling.invalid_shape"
assert errors.error_code(RuntimeError(msg)) == "errors.outOfMemory"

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

# Stateless planar & curved sampling + NRRD ExchangeLimits without scipy/vtk
vol = np.arange(4 * 8 * 8, dtype=np.float32).reshape(4, 8, 8)
affine = np.eye(4, dtype=np.float64)
pose = sampling.PlanePose((3.5, 3.5, 1.5), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), 6, 6, PixelSpacing(1.0, 1.0))
plane = sampling.reslice_plane(vol, affine, pose)
assert isinstance(plane.geometry, sampling.PlanarGeometry) and plane.pixels.shape == (6, 6)
cpr = sampling.reslice_cpr(vol, affine, [(1.0, 3.5, 1.5), (6.0, 3.5, 1.5)], path_id="p1", step_mm=1.0, width_mm=4.0)
assert isinstance(cpr.geometry, sampling.CurvedGeometry) and cpr.geometry.pixel_to_patient is None
with tempfile.TemporaryDirectory() as td:
    try:
        nrrd.write_nrrd(Path(td) / "too_big.nrrd", vol, affine, limits=nrrd.ExchangeLimits(max_voxels=10))
        raise AssertionError("Expected ExchangeLimits voxel overflow error")
    except errors.RadForgeValueError as exc:
        assert exc.code == "nrrd.voxel_limit_exceeded"
        assert not list(Path(td).iterdir())

assert radforge_ai.bridge_path("totalsegmentator_bridge.py").is_file()
assert radforge_ai.bridge_path("radiomics_bridge.py").is_file()
assert radforge_ai.bridge_path("nodule_detection_bridge.py").is_file()
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([
        str(_package_dir("radforge_core").parent),
        str(_package_dir("radforge_pacs").parent),
        str(_package_dir("radforge_ai").parent),
    ])
    proc = subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
