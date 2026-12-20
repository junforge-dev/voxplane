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


def check(root):
    import ctk
    from DICOMLib import DICOMUtils
    import slicer
    import vtk
    from vtk.util.numpy_support import vtk_to_numpy

    files = sorted(str(path) for path in (root / "ct").glob("*.dcm"))
    assert len(files) == DEPTH
    results = {}
    with DICOMUtils.TemporaryDICOMDatabase(str(root / "slicer-db")):
        indexer = ctk.ctkDICOMIndexer()
        indexer.addDirectory(slicer.dicomDatabase, str(root / "ct"))
        indexer.waitForImportFinished()
        plugin = slicer.modules.dicomPlugins["DICOMScalarVolumePlugin"]()
        for backend in ("GDCM", "DCMTK"):
            loadable, = [x for x in plugin.examineForImport([files]) if x.selected]
            volume = plugin.load(loadable, readerApproach=backend)
            assert volume is not None
            data = volume.GetImageData()
            np.testing.assert_array_equal(slicer.util.arrayFromVolume(volume), truth())
            np.testing.assert_array_equal(data.GetOrigin(), [0, 0, 0])
            np.testing.assert_array_equal(data.GetSpacing(), [1, 1, 1])
            ras_to_ijk = vtk.vtkMatrix4x4()
            volume.GetRASToIJKMatrix(ras_to_ijk)
            spacing = volume.GetSpacing()
            grid = ("declared" if np.allclose(spacing, [DX, DY, DZ], rtol=0, atol=1e-7)
                    else "xy-swapped" if np.allclose(spacing, [DY, DX, DZ], rtol=0, atol=1e-7)
                    else "other")
            print(backend, "Slicer XYZ spacing", spacing, grid, flush=True)
            reader = dict(spacing_xyz=list(spacing), grid=grid, voxels=DEPTH*ROWS*COLS, planes={})
            results[backend] = reader
            for name, (origin, right, down, reference) in planes().items():
                # Map the specified physical plane into Slicer's actual IJK lattice.
                lps = np.eye(4)
                normal = np.cross(right, down)
                lps[:3, :] = np.array([right, down, normal/np.linalg.norm(normal), origin]).T
                ras = np.diag([-1., -1., 1., 1.]) @ lps
                axes = vtk.vtkMatrix4x4()
                for col in range(4):
                    for row, value in enumerate(ras_to_ijk.MultiplyPoint(ras[:, col])):
                        axes.SetElement(row, col, value)
                rows, columns = reference.shape
                reslice = vtk.vtkImageReslice()
                reslice.SetInputData(data)
                reslice.SetResliceAxes(axes)
                reslice.SetOutputDimensionality(2)
                reslice.SetOutputSpacing(1., 1., 1.)
                reslice.SetOutputOrigin(0., 0., 0.)
                reslice.SetOutputExtent(0, columns-1, 0, rows-1, 0, 0)
                reslice.SetOutputScalarType(vtk.VTK_FLOAT)
                reslice.SetInterpolationModeToLinear()
                reslice.Update()
                actual = vtk_to_numpy(reslice.GetOutput().GetPointData().GetScalars()).reshape(reference.shape)
                desktop = np.load(root / (name + ".npy"), allow_pickle=False)
                np.testing.assert_array_equal(desktop, reference)
                # Keep a physical disagreement in the report. A second,
                # index-only check isolates interpolation from DICOM spacing.
                mismatch = int(np.count_nonzero(actual != reference))
                maximum = float(np.max(np.abs(desktop-actual)))
                marker_rows = np.flatnonzero(actual.max(axis=1) > 1000).tolist()
                ijk = np.eye(4)
                ijk[:3, :3] = np.diag([1/DX, 1/DY, 1/DZ])
                ijk[:3, 3] = -ijk[:3, :3] @ [X, Y, Z]
                direct = vtk.vtkMatrix4x4()
                direct.DeepCopy((ijk @ lps).ravel())
                reslice.SetResliceAxes(direct)
                reslice.Update()
                by_index = vtk_to_numpy(reslice.GetOutput().GetPointData().GetScalars()).reshape(reference.shape)
                np.testing.assert_array_equal(by_index, reference)
                reader["planes"][name] = dict(
                    shape=list(reference.shape), samples=reference.size, mismatches_lps=mismatch,
                    max_abs_error_hu=maximum, max_abs_error_ijk_hu=float(np.max(np.abs(desktop-by_index))),
                    marker_rows=marker_rows,
                    row_extent_mm=float(np.linalg.norm(down)*(rows-1)))
            slicer.mrmlScene.Clear(0)
    report = dict(slicer=slicer.app.applicationVersion, marker_index=MARKER, readers=results)
    (root / "long-mpr.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    assert any(item["grid"] == "declared" for item in results.values())
    for reader in results.values():
        assert reader["grid"] != "other", reader
        for name, plane in reader["planes"].items():
            assert (plane["mismatches_lps"] == 0) == (reader["grid"] == "declared"), plane
            if name != "axial":
                assert plane["marker_rows"] == [DEPTH-1-MARKER], plane
    print("Verified long MPR. See long-mpr.json for physical versus index-space results.")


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
