"""Read the synthetic DX objects and committed line endpoints from the spacing test."""
import json
import math
import os
from pathlib import Path
import traceback

import ctk
from DICOMLib import DICOMUtils
import pydicom
import slicer
import vtk


def classify(xy, calibrated, detector):
    for name, reference in (("calibrated", calibrated), ("detector", detector),
                            ("reversed", calibrated[::-1]), ("unit-grid", (1., 1.))):
        if reference and all(math.isclose(a, b, abs_tol=1e-8) for a, b in zip(xy, reference, strict=True)):
            return name
    return "other"


def measure(folder):
    source = folder / "image-0.dcm"
    ds = pydicom.dcmread(source, stop_before_pixels=True)
    assert ds.Modality == "DX" and ds.PatientID == "EXAMPLE" and ds.PixelSpacingCalibrationType == "FIDUCIAL"
    dy, dx = map(float, ds.PixelSpacing)
    detector = tuple(map(float, ds.ImagerPixelSpacing))[::-1] if "ImagerPixelSpacing" in ds else None
    lines = json.loads((folder / "dx-lines.json").read_text(encoding="utf-8"))
    assert len(lines) == 2
    with DICOMUtils.TemporaryDICOMDatabase(str(folder / "slicer-db")):
        indexer = ctk.ctkDICOMIndexer()
        indexer.addFile(slicer.dicomDatabase, str(source))
        indexer.waitForImportFinished()
        plugin = slicer.modules.dicomPlugins["DICOMScalarVolumePlugin"]()
        readers = {}
        for backend in ("GDCM", "DCMTK"):
            loadable, = [item for item in plugin.examineForImport([[str(source)]]) if item.selected]
            volume = plugin.load(loadable, readerApproach=backend)
            assert volume and volume.GetImageData().GetDimensions() == (40, 20, 1)
            matrix = vtk.vtkMatrix4x4()
            volume.GetIJKToRASMatrix(matrix)
            xy = volume.GetSpacing()[:2]
            lengths = []
            for line in lines:
                node = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLMarkupsLineNode")
                (x, y), (xx, yy) = line["ij"]
                for i, j in line["ij"]:
                    point = matrix.MultiplyPoint((i, j, 0, 1))
                    node.AddControlPointWorld(vtk.vtkVector3d(*point[:3]))
                measured = node.GetLineLengthWorld()
                expected = math.hypot((xx - x) * dx, (yy - y) * dy)
                lengths.append(dict(ij=line["ij"], expected_mm=expected, slicer_mm=measured, voxplane_mm=line["mm"],
                                    slicer_matches=math.isclose(measured, expected, abs_tol=1e-7, rel_tol=0)))
            readers[backend] = dict(imported_xy_mm=xy, grid=classify(xy, (dx, dy), detector), lengths=lengths)
            slicer.mrmlScene.Clear(0)
        return dict(row_mm=dy, column_mm=dx, detector_xy_mm=detector, readers=readers)


def check(root):
    files = sorted({p.resolve() for p in root.glob("*/dx-lines.json")})
    assert len(files) == 6, "Run all spacing_corner tests in a new pytest directory"
    cases = [measure(p.parent) for p in files]
    report = dict(slicer=slicer.app.applicationVersion, cases=cases)
    (root / "spacing-results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    assert {(c["row_mm"], c["column_mm"], c["detector_xy_mm"]) for c in cases} == {
        (dy, dx, (factor * dx, factor * dy) if factor else None)
        for dy, dx in ((.00375, .0075), (.625, .875)) for factor in (1, 2, None)}
    for case in cases:
        for reader in case["readers"].values():
            assert reader["grid"] != "other", reader
            assert {tuple(map(tuple, line["ij"])) for line in reader["lengths"]} == {
                ((10, 10), (20, 10)), ((25, 5), (25, 15))}
            for line in reader["lengths"]:
                assert math.isclose(line["voxplane_mm"], line["expected_mm"], abs_tol=1e-7, rel_tol=0), line
                # A measurement on an uncalibrated import is evidence of disagreement.
                assert line["slicer_matches"] == (reader["grid"] == "calibrated"), line
        if case["detector_xy_mm"] == (case["column_mm"], case["row_mm"]):
            assert case["readers"]["GDCM"]["grid"] == "calibrated"
    matches = sum(line["slicer_matches"] for c in cases for r in c["readers"].values() for line in r["lengths"])
    print(f"Calibrated DX lengths matched: VoxPlane 12/12, Slicer Markups {matches}/24. See spacing-results.json.")


try:
    check(Path(os.environ["VOXPLANE_SPATIAL_AUDIT"]))
except Exception:
    traceback.print_exc()
    slicer.app.exit(1)
else:
    slicer.app.exit(0)
