"""Two-process CT check with a one-slice marker and independently defined LPS grids.

Generate using the desktop Python with OUTPUT as the only argument. Then run
this file from Slicer with VOXPLANE_SPATIAL_AUDIT set to the same OUTPUT.
"""
import json
import os
from pathlib import Path
import sys
import traceback

import numpy as np


DEPTH, ROWS, COLS = 3600, 24, 32
DX, DY, DZ = .875, .625, .75
X, Y, Z = -32., 17., -1111.25
MARKER = 1800


def truth():
    k, j, i = np.ogrid[:DEPTH, :ROWS, :COLS]
    return (-1000 + (k % 17)*4 + j*12 + i*3 + (k == MARKER)*2000).astype("f4")


def planes():
    """The analytic grids are independent of both readers and both reslicers."""
    a = truth()
    x, y, z = X+(COLS-1)*DX/2, Y+(ROWS-1)*DY/2, Z+(DEPTH-1)*DZ/2
    top = Z+(DEPTH-1)*DZ
    return {
        "axial": ((X, Y, z), (DX, 0, 0), (0, DY, 0), a[1799:1801].mean(axis=0)),
        "coronal": ((X, y, top), (DX, 0, 0), (0, 0, -DZ), a[::-1, 11:13, :].mean(axis=1)),
        "sagittal": ((x, Y, top), (0, DY, 0), (0, 0, -DZ), a[::-1, :, 15:17].mean(axis=2)),
    }


def generate(root):
    from pydicom.dataset import FileDataset, FileMetaDataset
    from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid
    from voxplane.core.dicom_scanner import DicomFolderScanner
    from voxplane.core.mpr_sampling import desktop_reslicer
    from voxplane.core.mpr_reslicer import MprReslicer
    from voxplane.core.volume_manager import VolumeManager
    from voxplane.model import MprPlane

    folder = root / "ct"
    folder.mkdir(parents=True, exist_ok=False)
    meta = FileMetaDataset()
    meta.TransferSyntaxUID, meta.MediaStorageSOPClassUID = ExplicitVRLittleEndian, CTImageStorage
    ds = FileDataset(None, {}, file_meta=meta, preamble=bytes(128))
    ds.PatientID = "SYNTHETIC"
    ds.PatientName = "Synthetic^ThinDetail"
    ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.FrameOfReferenceUID = (generate_uid() for _ in range(3))
    ds.StudyDate, ds.SeriesNumber, ds.Modality = "20261220", 1, "CT"
    ds.SeriesDescription = "Synthetic long-axis CT"
    ds.SOPClassUID, ds.Rows, ds.Columns = CTImageStorage, ROWS, COLS
    ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, "MONOCHROME2"
    ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 16, 15, 0
    ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
    ds.PixelSpacing, ds.SliceThickness = [DY, DX], DZ
    ds.RescaleSlope, ds.RescaleIntercept, ds.RescaleType = 1, -1024, "HU"
    ds.WindowCenter, ds.WindowWidth = 0, 3000
    expected = truth()
    for k, pixels in enumerate(expected):
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = generate_uid()
        # Reverse file order and instance numbering. DICOM positions define the volume.
        ds.InstanceNumber, ds.ImagePositionPatient = DEPTH-k, [X, Y, Z+DZ*k]
        ds.PixelData = (pixels+1024).astype("<u2").tobytes()
        ds.save_as(folder / f"{DEPTH-k:04}.dcm", enforce_file_format=True)

    snapshot = list(DicomFolderScanner().scan_files(
        sorted(folder.glob("*.dcm")), folder=folder, can_publish=lambda: False))[-1]
    series, = snapshot.series
    volume = VolumeManager().get_or_build(series)
    np.testing.assert_array_equal(volume.modality_pixels, expected)
    reslicer = desktop_reslicer()
    grids = reslicer.create_view_grids(volume)
    for name, (origin, right, down, reference) in planes().items():
        plane = MprPlane(name)
        image = reslicer.reslice(volume, plane, grid_spec=grids.for_plane(plane))
        np.testing.assert_array_equal(image.modality_pixels, reference)
        np.testing.assert_allclose(image.geometry.image_index_to_patient[:3, [3, 2, 1]],
                                   np.array([origin, right, down]).T, atol=1e-7, rtol=0)
        np.save(root / (name + ".npy"), image.modality_pixels)
        if name != "axial":
            old = MprReslicer(1024).reslice(volume, plane)
            assert old.modality_pixels.max() < 0
            assert np.flatnonzero(reference.max(axis=1) > 0).tolist() == [DEPTH-1-MARKER]
    print(f"Verified {expected.size} source voxels and all three desktop grids")


def sample(data, axes, shape, transform=None):
    import vtk
    from vtk.util.numpy_support import vtk_to_numpy

    matrix = vtk.vtkMatrix4x4()
    matrix.DeepCopy(axes.ravel())
    rows, columns = shape
    reslice = vtk.vtkImageReslice()
    reslice.SetInputData(data)
    reslice.SetResliceAxes(matrix)
    if transform is not None:
        reslice.SetResliceTransform(transform)
    reslice.SetOutputDimensionality(2)
    reslice.SetOutputSpacing(1., 1., 1.)
    reslice.SetOutputOrigin(0., 0., 0.)
    reslice.SetOutputExtent(0, columns-1, 0, rows-1, 0, 0)
    reslice.SetOutputScalarType(vtk.VTK_FLOAT)
    reslice.SetInterpolationModeToLinear()
    reslice.Update()
    return vtk_to_numpy(reslice.GetOutput().GetPointData().GetScalars()).reshape(shape).copy()


def grid_error_mm(world_to_ijk, ras, expected_ijk, shape):
    """Expose geometric residuals even in regions with constant pixel values."""
    import vtk
    from vtk.util.numpy_support import numpy_to_vtk, vtk_to_numpy

    row, col = np.indices(shape, dtype=np.float64).reshape(2, -1)
    grid = np.column_stack((col, row))
    world = grid @ ras[:3, :2].T + ras[:3, 3]
    expected = grid @ expected_ijk[:3, :2].T + expected_ijk[:3, 3]
    points, output = vtk.vtkPoints(), vtk.vtkPoints()
    points.SetData(numpy_to_vtk(world, deep=True))
    output.SetDataTypeToDouble()
    world_to_ijk.TransformPoints(points, output)
    offset = (vtk_to_numpy(output.GetData()) - expected) * [DX, DY, DZ]
    return float(np.max(np.linalg.norm(offset, axis=1)))


def check(root):
    import ctk
    from DICOMLib import DICOMUtils
    import slicer
    import vtk

    files = sorted(str(path) for path in (root / "ct").glob("*.dcm"))
    assert len(files) == DEPTH
    results = {}
    with DICOMUtils.TemporaryDICOMDatabase(str(root / "slicer-db")):
        indexer = ctk.ctkDICOMIndexer()
        indexer.addDirectory(slicer.dicomDatabase, str(root / "ct"))
        indexer.waitForImportFinished()
        for backend in (None, "GDCM", "DCMTK"):
            plugin = slicer.modules.dicomPlugins["DICOMScalarVolumePlugin"]()
            loadable, = [x for x in plugin.examineForImport([files]) if x.selected]
            volume = plugin.load(loadable, readerApproach=backend)
            assert volume is not None
            data = volume.GetImageData()
            np.testing.assert_array_equal(slicer.util.arrayFromVolume(volume), truth())
            np.testing.assert_array_equal(data.GetOrigin(), [0, 0, 0])
            np.testing.assert_array_equal(data.GetSpacing(), [1, 1, 1])
            ras_to_ijk = vtk.vtkMatrix4x4()
            volume.GetRASToIJKMatrix(ras_to_ijk)
            local = np.array([[ras_to_ijk.GetElement(i, j) for j in range(4)] for i in range(4)])
            # The plugin can model an acquisition with a nonlinear parent.
            # Map the output grid from world RAS into the volume's local RAS
            # before applying its local RAS-to-IJK matrix.
            parent = volume.GetParentTransformNode()
            world_to_ijk = vtk.vtkGeneralTransform()
            world_to_ijk.PostMultiply()
            if parent is not None:
                world_to_local = vtk.vtkGeneralTransform()
                slicer.vtkMRMLTransformNode.GetTransformBetweenNodes(None, parent, world_to_local)
                world_to_ijk.Concatenate(world_to_local)
            world_to_ijk.Concatenate(ras_to_ijk)
            spacing = volume.GetSpacing()
            grid = ("declared" if np.allclose(spacing, [DX, DY, DZ], rtol=0, atol=1e-7)
                    else "xy-swapped" if np.allclose(spacing, [DY, DX, DZ], rtol=0, atol=1e-7)
                    else "other")
            print(backend or "default", "Slicer XYZ spacing", spacing, grid, "parent", bool(parent), flush=True)
            reader = dict(spacing_xyz=list(spacing), grid=grid, voxels=DEPTH*ROWS*COLS,
                          parent=parent.GetClassName() if parent is not None else None, planes={})
            results[backend or "default"] = reader
            for name, (origin, right, down, reference) in planes().items():
                # Map the specified physical plane into Slicer's actual IJK lattice.
                lps = np.eye(4)
                normal = np.cross(right, down)
                lps[:3, :] = np.array([right, down, normal/np.linalg.norm(normal), origin]).T
                ras = np.diag([-1., -1., 1., 1.]) @ lps
                actual = sample(data, ras, reference.shape, world_to_ijk)
                uncorrected = sample(data, local @ ras, reference.shape)
                desktop = np.load(root / (name + ".npy"), allow_pickle=False)
                np.testing.assert_array_equal(desktop, reference)
                # Keep the local-only discrepancy for comparison. An index-only
                # check isolates interpolation from both geometry and transforms.
                mismatch = int(np.count_nonzero(actual != reference))
                maximum = float(np.max(np.abs(desktop-actual)))
                marker_rows = np.flatnonzero(actual.max(axis=1) > 1000).tolist()
                ijk = np.eye(4)
                ijk[:3, :3] = np.diag([1/DX, 1/DY, 1/DZ])
                ijk[:3, 3] = -ijk[:3, :3] @ [X, Y, Z]
                by_index = sample(data, ijk @ lps, reference.shape)
                np.testing.assert_array_equal(by_index, reference)
                reader["planes"][name] = dict(
                    shape=list(reference.shape), samples=reference.size, mismatches_lps=mismatch,
                    max_grid_error_mm=grid_error_mm(world_to_ijk, ras, ijk @ lps, reference.shape),
                    mismatches_without_parent=int(np.count_nonzero(uncorrected != reference)),
                    max_abs_error_without_parent_hu=float(np.max(np.abs(desktop-uncorrected))),
                    max_abs_error_hu=maximum, max_abs_error_ijk_hu=float(np.max(np.abs(desktop-by_index))),
                    marker_rows=marker_rows,
                    row_extent_mm=float(np.linalg.norm(down)*(reference.shape[0]-1)))
            slicer.mrmlScene.Clear(0)
    report = dict(slicer=slicer.app.applicationVersion, marker_index=MARKER, readers=results)
    (root / "long-mpr.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    assert any(item["grid"] == "declared" for item in results.values())
    for reader in results.values():
        assert reader["grid"] != "other", reader
        for name, plane in reader["planes"].items():
            assert (plane["mismatches_without_parent"] == 0) == (reader["grid"] == "declared"), plane
            # Keep the exact voxel and IJK checks above. Measure residuals
            # from the inverse deformation at every output point. The bounds
            # below are for this synthetic grid and its 0.5 HU value steps.
            if reader["parent"]:
                assert plane["max_grid_error_mm"] < 0.0005, plane
                assert plane["max_abs_error_hu"] < 0.005, plane
            else:
                assert plane["mismatches_lps"] == 0, plane
                assert plane["max_grid_error_mm"] < 1e-7, plane
            if name != "axial":
                assert plane["marker_rows"] == [DEPTH-1-MARKER], plane
    print("Verified long MPR. See long-mpr.json for world, local and index-space results.")


if "slicer" in sys.modules and hasattr(sys.modules["slicer"], "app"):
    import slicer
    try:
        check(Path(os.environ["VOXPLANE_SPATIAL_AUDIT"]))
    except Exception:
        traceback.print_exc()
        slicer.app.exit(1)
    else:
        slicer.app.exit(0)
elif __name__ == "__main__":
    generate(Path(sys.argv[1]))
