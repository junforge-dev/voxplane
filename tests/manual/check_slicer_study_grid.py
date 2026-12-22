"""Compare the full synthetic 3,600-slice benchmark in physical LPS order.

Run with VoxPlane Python and pass PythonSlicer. No database or existing study
is used. Readers run sequentially and exchange only per-slice checksums.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np

DEPTH = 3600
READERS = ("GDCM", "DCMTK")


def summarize(pixels, ijk_to_lps):
    """Use the reader's geometry to establish order before testing the voxel values."""
    assert pixels.shape == (DEPTH, 512, 512)
    forward = np.diag([0.75, 0.75, 0.75, 1.0])
    reverse = forward.copy()
    reverse[2, 2] = -0.75
    reverse[2, 3] = (DEPTH - 1) * 0.75
    if np.allclose(ijk_to_lps, forward, atol=1e-6, rtol=0):
        order = 1
    else:
        np.testing.assert_allclose(ijk_to_lps, reverse, atol=1e-6, rtol=0)
        order = -1
    aligned = pixels[::order]
    np.testing.assert_array_equal(aligned[:, 0, 0], np.arange(DEPTH))
    assert np.all(aligned[:, 256, 256] == 112)
    digest, planes = sha256(), []
    for plane in aligned:
        # VTK may select different integer widths. Never round to force agreement.
        values = np.ascontiguousarray(plane, dtype="<i2")
        assert np.array_equal(values, plane)
        planes.append(sha256(values).hexdigest())
        digest.update(values)
    return dict(shape=list(pixels.shape), dtype=str(pixels.dtype), order=order,
                ijk_to_lps=ijk_to_lps.tolist(), sha256=digest.hexdigest(), planes=planes)


def slicer_read(files, reader):
    import vtkITK
    from vtk.util.numpy_support import vtk_to_numpy

    source = vtkITK.vtkITKArchetypeImageSeriesScalarReader()
    source.SetArchetype(str(files[0]))
    for path in files:
        source.AddFileName(str(path))
    source.SetSingleFile(0)
    source.SetOutputScalarTypeToNative()
    source.SetDesiredCoordinateOrientationToNative()
    source.SetUseNativeOriginOn()
    getattr(source, "SetDICOMImageIOApproachTo" + reader)()
    source.Update()
    image = source.GetOutput()
    assert image.GetDimensions() == (512, 512, DEPTH)
    transform = source.GetRasToIjkMatrix()
    ras_to_ijk = np.array([[transform.GetElement(i, j) for j in range(4)] for i in range(4)])
    ijk_to_lps = np.diag([-1., -1., 1., 1.]) @ np.linalg.inv(ras_to_ijk)
    data = vtk_to_numpy(image.GetPointData().GetScalars())
    return summarize(data.reshape(DEPTH, 512, 512), ijk_to_lps)


def voxplane_read(files):
    from voxplane.core.dicom_scanner import DicomFolderScanner
    from voxplane.core.volume_manager import VolumeManager

    scan = DicomFolderScanner().scan_files(files, folder=files[0].parent, can_publish=lambda: False)
    series, = next(scan).series
    assert len(series.instances) == DEPTH
    volume = VolumeManager().get_or_build(series)
    # The volume uses slice, row, column. VTK uses column, row, slice.
    return summarize(volume.modality_pixels, volume.geometry.voxel_to_patient[:, [2, 1, 0, 3]])


def check_inputs(root, expected):
    files = sorted((root / "ct").glob("*.dcm"))
    assert len(files) == DEPTH and all(not f.is_symlink() for f in files)
    digest = sha256()
    for path in files:
        digest.update(path.read_bytes())
    assert digest.hexdigest() == expected
    return files


def compare(root, executable, expected):
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV")}
    result = {}
    for reader in READERS:
        output = root / (reader + ".json")
        subprocess.run([executable, str(Path(__file__).resolve()), reader, str(root), expected],
                       env=env, check=True, timeout=900)
        result[reader] = json.loads(output.read_text(encoding="utf-8"))
    result["VoxPlane"] = voxplane_read(check_inputs(root, expected))
    reference = result["GDCM"]["planes"]
    for reader, row in result.items():
        diff = [i for i, pair in enumerate(zip(reference, row["planes"], strict=True)) if pair[0] != pair[1]]
        assert not diff, (reader, len(diff), diff[:10])
    for row in result.values():
        del row["planes"]
    print(json.dumps(dict(input_sha256=expected, voxels=DEPTH * 512 * 512, readers=result)))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    if len(sys.argv) == 4 and sys.argv[1] in READERS:
        backend, folder, checksum = sys.argv[1:]
        base = Path(folder)
        values = slicer_read(check_inputs(base, checksum), backend)
        with (base / (backend + ".json")).open("x", encoding="utf-8") as stream:
            json.dump(values, stream)
    elif len(sys.argv) == 2:
        from benchmark_study import make_case

        with TemporaryDirectory(prefix="voxplane-synthetic-grid-") as tmp:
            base = Path(tmp)
            _, _, info = make_case(base, DEPTH, calibrated=True)
            compare(base, sys.argv[1], info["concatenated_sha256"])
    else:
        raise SystemExit("Usage: check_slicer_study_grid.py <path-to-PythonSlicer>")
