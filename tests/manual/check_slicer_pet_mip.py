"""Check PET peak values and locator positions against source voxels and Slicer VTK."""
import json
import os
from pathlib import Path
import sys
import traceback

import numpy as np


# The 128-row scan exercises binary rounding in the projected depth.
# The long scan has only one hot slice and uses the desktop sampling limits.
CASES = {"depth": (5, 128, 128, 4.06, 2.), "long": (3600, 9, 13, .625, .75)}


def phantom(name):
    z, rows, cols, _, _ = CASES[name]
    data = np.zeros((z, rows, cols), dtype="<u2")
    if name == "depth":
        col = np.arange(cols)
        data[z // 2, col, col] = 1000 + 10 * col
    else:
        data[1800, 4, 6] = 3000
    return data


def write_series(folder, truth, spacing, dz):
    from pydicom.uid import generate_uid
    from test_pet_2d import _pet_dataset

    folder.mkdir(parents=True)
    ds = _pet_dataset(truth[0])
    ds.PatientName = "Synthetic^PET"
    ds.PatientID = "SYNTHETIC"
    ds.FrameOfReferenceUID = generate_uid()
    ds.SeriesDate, ds.SeriesTime = "20240101", "130000"
    ds.PixelSpacing, ds.SliceThickness = [spacing, spacing], dz
    for i, layer in enumerate(truth):
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = generate_uid()
        ds.InstanceNumber = len(truth) - i
        ds.ImagePositionPatient = [0., 0., dz*i]
        ds.PixelData = layer.tobytes()
        ds.save_as(folder / f"{ds.InstanceNumber:04}.dcm", enforce_file_format=True)


def generate(root):
    from voxplane.application.series_catalog import SeriesCatalog
    from voxplane.core.dicom_scanner import DicomFolderScanner
    from voxplane.core.volume_manager import VolumeManager
    from voxplane.model.render_models import PetBatchRenderRequest
    from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker

    for name, (depth, _, _, spacing, dz) in CASES.items():
        truth = phantom(name)
        folder = root / name
        write_series(folder, truth, spacing, dz)
        scan = list(DicomFolderScanner().scan_files(
            sorted(folder.glob("*.dcm")), folder=folder, can_publish=lambda: False))[-1]
        record, = scan.series
        catalog = SeriesCatalog()
        catalog.update(scan)
        worker = DicomRenderWorker(catalog, VolumeManager())
        results, errors = [], []
        worker.render_finished.connect(results.append)
        worker.render_failed.connect(errors.append)
        worker.handleRenderRequest(PetBatchRenderRequest(
            request_id=name, viewport_id="tab", series_uid=record.series_instance_uid,
            viewports=(("mip", "mip"),), value_unit="source"))
        assert not errors, errors
        result, = results
        np.testing.assert_array_equal(result.pet_volume.modality_pixels, truth)
        view, = result.frames
        assert view.frame_meta.pixel_value_meta.unit == "Bq/ml"
        expected = truth[::-1].max(axis=1)
        print(name, view.modality_pixel.shape, np.nanmax(view.modality_pixel), flush=True)
        np.testing.assert_array_equal(view.modality_pixel, expected)
        z, row, col = np.nonzero(truth)
        lps = np.column_stack((col*spacing, row*spacing, z*dz))
        np.testing.assert_allclose(view.peak_positions[depth-1-z, col], lps, atol=1e-4, rtol=0)
        np.savez(root / f"{name}.npz", values=view.modality_pixel,
                 locations=view.peak_positions[depth-1-z, col])


def check(root):
    import ctk
    from DICOMLib import DICOMUtils
    import slicer
    import vtk
    from vtk.util.numpy_support import vtk_to_numpy

    results = []
    with DICOMUtils.TemporaryDICOMDatabase(str(root / "slicer-db")):
        plugin = slicer.modules.dicomPlugins["DICOMScalarVolumePlugin"]()
        for name, (depth, rows, cols, spacing, dz) in CASES.items():
            files = sorted(str(p) for p in (root / name).glob("*.dcm"))
            assert len(files) == depth
            indexer = ctk.ctkDICOMIndexer()
            indexer.addDirectory(slicer.dicomDatabase, str(root / name))
            indexer.waitForImportFinished()
            desktop = np.load(root / f"{name}.npz", allow_pickle=False)
            for backend in ("GDCM", "DCMTK"):
                loadable, = [x for x in plugin.examineForImport([files]) if x.selected]
                node = plugin.load(loadable, readerApproach=backend)
                assert node is not None and node.GetParentTransformNode() is None
                source = slicer.util.arrayFromVolume(node)
                np.testing.assert_array_equal(source, phantom(name))
                volume = node.GetImageData()
                np.testing.assert_array_equal(volume.GetOrigin(), [0, 0, 0])
                np.testing.assert_array_equal(volume.GetSpacing(), [1, 1, 1])
                # Output column increases towards L, output row towards I.
                # Integrate the full depth along P with a slab centered in the volume.
                ras_to_ijk, ijk_to_ras = vtk.vtkMatrix4x4(), vtk.vtkMatrix4x4()
                node.GetRASToIJKMatrix(ras_to_ijk)
                node.GetIJKToRASMatrix(ijk_to_ras)
                axes = vtk.vtkMatrix4x4()
                for col, axis in enumerate(((-spacing, 0, 0, 0), (0, 0, -dz, 0), (0, -spacing, 0, 0),
                                            (0, -(rows-1)*spacing/2, (depth-1)*dz, 1))):
                    for row, value in enumerate(ras_to_ijk.MultiplyPoint(axis)):
                        axes.SetElement(row, col, value)
                slab = vtk.vtkImageReslice()
                slab.SetInputData(volume)
                slab.SetResliceAxes(axes)
                slab.SetOutputDimensionality(2)
                slab.SetOutputOrigin(0., 0., 0.)
                slab.SetOutputSpacing(1., 1., 1.)
                slab.SetOutputExtent(0, cols-1, 0, depth-1, 0, 0)
                slab.SetInterpolationModeToLinear()
                slab.SetSlabModeToMax()
                slab.SetSlabNumberOfSlices(rows)

                def project():
                    slab.Update()
                    values = vtk_to_numpy(slab.GetOutput().GetPointData().GetScalars())
                    return values.reshape(depth, cols).copy()

                # Keep the default path as an independent diagnostic. The optimized
                # slab in VTK 9.6.2 may start half a voxel earlier for an even depth.
                expected = source[::-1].max(axis=1)
                np.testing.assert_array_equal(expected, desktop["values"])
                default = project()
                difference = np.abs(default.astype(float) - expected)
                slab.SetOptimization(False)
                projected = project()
                np.testing.assert_array_equal(projected, expected)
                shift_differing = None
                if np.any(difference) and rows % 2 == 0:
                    half = source[::-1].astype(float)
                    half[:, 1:] = .5 * (half[:, 1:] + half[:, :-1])
                    np.testing.assert_array_equal(default, half.max(axis=1))
                    slab.SetOptimization(True)
                    for d in range(3):
                        axes.SetElement(d, 3, axes.GetElement(d, 3) + .5 * axes.GetElement(d, 2))
                    shift_differing = int(np.count_nonzero(project() != expected))
                    assert not shift_differing
                k, j, i = np.nonzero(source)
                lps = np.asarray([ijk_to_ras.MultiplyPoint((*point, 1))[:3] for point in zip(i, j, k)])
                lps[:, :2] *= -1
                error = float(np.max(np.abs(lps - desktop["locations"])))
                assert error < .0001
                results.append(dict(case=name, reader=backend, source_points=source.size,
                                    projection_points=projected.size, differing=0, peaks=len(lps),
                                    max_position_error_mm=error, maximum_bqml=float(projected.max()),
                                    default_slab_differing=int(np.count_nonzero(difference)),
                                    default_slab_max_error_bqml=float(difference.max()),
                                    half_step_diagnostic_differing=shift_differing))
                print(results[-1], flush=True)
                slicer.mrmlScene.Clear(0)
    info = dict(slicer=slicer.app.applicationVersion, vtk=vtk.vtkVersion.GetVTKVersion(), comparisons=results)
    (root / "pet-mip.json").write_text(json.dumps(info, indent=2), encoding="utf8")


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
