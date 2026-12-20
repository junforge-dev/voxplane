"""Supplement the default Slicer import with a per-file Enhanced MR check.

Run inside Slicer after spatial_audit.real and collect_spatial_slicer.py, using
VOXPLANE_SPATIAL_AUDIT for the directory containing the five public fixtures.
The default import's grouping discrepancies stay in comparison.json. This
check tests the encoded-frame order and the first-transform hypothesis for
these files only. It never assumes one affine spans a concatenated stack.
"""

import hashlib
from itertools import product
import json
import os
from pathlib import Path
import traceback

import numpy as np
import pydicom
import slicer
import vtk
from DICOMScalarVolumePlugin import DICOMScalarVolumePluginClass


ROOT = Path(os.environ['VOXPLANE_SPATIAL_AUDIT']).resolve()
# Name -> number of source instances, frames per instance, independent grids.
FIXTURES = {
    'enh-mr-siemens': (4, 6, 4),
    'enh-mr-t1': (1, 64, 2),
    'enh-mr-b0': (1, 64, 2),
    'enh-mr-fmri': (1, 256, 8),
    'enh-mr-diffusion': (1, 520, 13),
}


def linear_transform(ds, frame):
    for group in (frame, *ds.SharedFunctionalGroupsSequence):
        if 'PixelValueTransformationSequence' in group:
            item, = group.PixelValueTransformationSequence
            return float(item.RescaleSlope), float(item.RescaleIntercept)
    return float(ds.get('RescaleSlope', 1)), float(ds.get('RescaleIntercept', 0))


def read_gdcm(path):
    slicer.mrmlScene.Clear(0)
    node = DICOMScalarVolumePluginClass().loadFilesWithSeriesReader('GDCM', [str(path)], 'source')
    assert node and node.GetParentTransformNode() is None
    matrix = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(matrix)
    ras = np.array([[matrix.GetElement(i, j) for j in range(4)] for i in range(4)])
    lps = np.diag([-1, -1, 1, 1]) @ ras @ np.eye(4)[[2, 1, 0, 3]]
    return slicer.util.arrayFromVolume(node).copy(), lps


def verify_grid(matrix, reference, shape):
    np.testing.assert_allclose(matrix, reference, atol=.001, rtol=0)
    corners = np.array([(*point, 1) for point in product(*((0, n - 1) for n in shape))]).T
    error = float(abs((matrix - reference) @ corners).max())
    assert error <= .001, error
    return error


def verify_file(folder, source, n_frames, groups, check_default):
    path = Path(source['path'])
    assert hashlib.sha256(path.read_bytes()).hexdigest() == source['sha256']
    ds = pydicom.dcmread(path)
    assert ds.Modality == 'MR' and int(ds.NumberOfFrames) == n_frames
    encoded = ds.pixel_array
    values = encoded.astype(np.float64)
    transforms = [linear_transform(ds, frame) for frame in ds.PerFrameFunctionalGroupsSequence]
    assert len(transforms) == n_frames
    actual, affine = read_gdcm(path)
    first = values * transforms[0][0] + transforms[0][1]
    np.testing.assert_allclose(actual, first, rtol=1e-6, atol=1e-4)
    if check_default:
        with np.load(folder / 'slicer-dicom-0.npz') as default:
            np.testing.assert_array_equal(default['pixels'], actual)
            verify_grid(default['affine'], affine, actual.shape)
    for i, (slope, intercept) in enumerate(transforms):
        values[i] = values[i] * slope + intercept
    if 'PixelPaddingValue' in ds:
        a = int(ds.PixelPaddingValue)
        b = int(ds.get('PixelPaddingRangeLimit', a))
        values[(encoded >= min(a, b)) & (encoded <= max(a, b))] = np.nan

    seen = []
    error, geometry_error = 0., 0.
    for group, sources in groups:
        if {item['path'] for item in sources} != {str(path)}:
            continue
        indices = [item['frame'] for item in sources]
        seen.extend(indices)
        expected = values[indices]
        with np.load(group / 'voxplane.npz') as viewer:
            geometry_error = max(geometry_error, verify_grid(viewer['affine'], affine, expected.shape))
            np.testing.assert_array_equal(viewer['source_pixels'], expected.astype(np.float32))
            np.testing.assert_allclose(viewer['pixels'], expected, rtol=1e-6, atol=1e-4, equal_nan=True)
            error = max(error, float(np.nanmax(abs(viewer['pixels'] - expected))))
    assert sorted(seen) == list(range(n_frames))
    return dict(frames=n_frames, voxels=int(values.size), padding=int(np.isnan(values).sum()),
                transforms=len(set(transforms)), slicer_first_max_error=float(abs(actual - first).max()),
                viewer_frame_max_error=error, grid_max_error_mm=geometry_error,
                default_stack_reproduced=check_default)


def main():
    results = {}
    for name, (instances, frames, grids) in FIXTURES.items():
        folder = ROOT / name
        manifest = json.loads((folder / 'case.json').read_text())
        groups = [(p.parent, json.loads(p.read_text())) for p in folder.glob('group-*/sources.json')]
        assert manifest['real'] and len(manifest['files']) == instances and len(groups) == grids
        files = [verify_file(folder, source, frames, groups, instances == 1) for source in manifest['files']]
        results[name] = dict(files=files, grids=grids)
        print('ENHANCED_MR', name, len(files), frames, grids, flush=True)
    report = dict(slicer=slicer.app.applicationVersion, cases=results)
    (ROOT / 'slicer-enhanced-mr.json').write_text(json.dumps(report, indent=2, allow_nan=False))


try:
    main()
except Exception:
    traceback.print_exc()
    slicer.app.exit(1)
else:
    slicer.app.exit(0)
