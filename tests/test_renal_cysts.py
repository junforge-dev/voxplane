from dataclasses import replace
import json

import numpy as np
import pytest

from test_local_segmentation import ct
from voxplane.core.nrrd_exchange import write_nrrd
from voxplane.core.renal_cysts import ORGANS, read_renal_cysts
from voxplane.core.workspace_state import dumps, loads


def results(root, volume, *, empty=False):
    masks = [np.zeros(volume.modality_pixels.shape, dtype=np.uint8) for _ in ORGANS]
    if not empty:
        masks[0][0, 0, 0] = masks[0][1, 1, 1] = masks[0][4, 3, 2] = 1
        masks[1][4, 3, 3] = 1
    for name, mask in zip(ORGANS, masks):
        write_nrrd(root / (name + '.nrrd'), mask, volume.geometry.voxel_to_patient)
    manifest = dict(protocol=1, version='2.18.0', model='total-fast-297', device='cpu',
                    completed_at='2026-11-24T00:00:00Z', outputs={o: o + '.nrrd' for o in ORGANS},
                    source=dict(series=volume.series_uid, phase=2, fingerprint=volume.fingerprint))
    (root / 'result.json').write_text(json.dumps(manifest))
    return masks


def test_diagonal_connectivity_side_numbering_and_native_centroid(tmp_path):
    v = replace(ct(), fingerprint='original CT')
    left, right = results(tmp_path, v)
    report, records, evaluations = read_renal_cysts(tmp_path, v, 2)
    lesions = report['lesions']
    assert [(r['side'], r['number']) for r in lesions] == [('left', 1), ('left', 2), ('right', 1)]
    assert [r['id'] for r in lesions] == list(evaluations)
    assert all(r['review'] == 'pending' for r in lesions)
    assert [evaluations[r['id']].metrics['count'] for r in lesions] == [2, 1, 1]
    expected = v.geometry.voxel_to_patient @ [.5, .5, .5, 1.]
    np.testing.assert_allclose(lesions[0]['center_lps_mm'], expected[:3])
    by_side = {key: np.zeros(v.modality_pixels.shape, bool) for key in ('left', 'right')}
    for lesion, record in zip(lesions, loads(dumps(records))):
        sl = tuple(slice(i, i + n) for i, n in zip(record['mask_offset'], record['mask'].shape))
        by_side[lesion['side']][sl] |= record['mask']
        assert record['phase'] == 2 and record['automatic_segmentation']['source_fingerprint'] == v.fingerprint
    np.testing.assert_array_equal(by_side['left'], left)
    np.testing.assert_array_equal(by_side['right'], right)


def test_empty_valid_and_invalid_outputs(tmp_path):
    v = replace(ct(), fingerprint='source')
    left, right = results(tmp_path, v, empty=True)
    report, records, evaluations = read_renal_cysts(tmp_path, v, 2)
    assert report['lesions'] == [] and records == [] and evaluations == {}
    with pytest.raises(ValueError):
        read_renal_cysts(tmp_path, replace(v, fingerprint='different'), 2)
    with pytest.raises(ValueError):
        read_renal_cysts(tmp_path, v, 1)
    with pytest.raises(InterruptedError):
        read_renal_cysts(tmp_path, v, 2, lambda: True)
    left[1, 1, 1] = right[1, 1, 1] = 1
    for name, mask in zip(ORGANS, (left, right)):
        write_nrrd(tmp_path / (name + '.nrrd'), mask, v.geometry.voxel_to_patient)
    with pytest.raises(ValueError):
        read_renal_cysts(tmp_path, v, 2)
    right[1, 1, 1] = 2
    write_nrrd(tmp_path / (ORGANS[1] + '.nrrd'), right, v.geometry.voxel_to_patient)
    with pytest.raises(ValueError):
        read_renal_cysts(tmp_path, v, 2)
    affine = v.geometry.voxel_to_patient.copy()
    affine[0, 3] += .1
    write_nrrd(tmp_path / (ORGANS[1] + '.nrrd'), np.zeros_like(right), affine)
    with pytest.raises(ValueError):
        read_renal_cysts(tmp_path, v, 2)


def test_partial_or_mislabeled_empty_outputs_do_not_report_no_findings(tmp_path):
    v = replace(ct(), fingerprint='source')
    results(tmp_path, v, empty=True)
    (tmp_path / (ORGANS[1] + '.nrrd')).unlink()
    with pytest.raises(FileNotFoundError):
        read_renal_cysts(tmp_path, v, 2)
    path = tmp_path / 'result.json'
    manifest = json.loads(path.read_text())
    manifest['outputs'][ORGANS[1]] = ORGANS[0] + '.nrrd'
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError):
        read_renal_cysts(tmp_path, v, 2)


def test_renal_worker_fills_padding_only_for_inference(monkeypatch, tmp_path):
    from pathlib import Path
    from threading import Event
    from types import SimpleNamespace
    from voxplane.core import renal_cysts
    from voxplane.core.nrrd_exchange import read_nrrd

    v = replace(ct(), fingerprint='CT with DICOM padding')
    v.modality_pixels[0, 0, 0] = np.nan
    original = v.modality_pixels.copy()

    def worker(command, *args, **kwargs):
        root = Path(command[-1])
        data, affine, _ = read_nrrd(root / 'source.nrrd')
        np.testing.assert_array_equal(affine, v.geometry.voxel_to_patient)
        np.testing.assert_array_equal(data, np.where(np.isnan(original), -1024, original))
        results(root, v)

    monkeypatch.setattr(renal_cysts, 'run_process', worker)
    paths = SimpleNamespace(python='python', models=tmp_path, env={})
    report, records, evaluations = renal_cysts.run_renal_cysts(paths, v, 2, Event())
    np.testing.assert_array_equal(v.modality_pixels, original)
    # First component spans padding at (0,0,0) and a finite HU at (1,1,1).
    assert evaluations[records[0]['id']].metrics['mean'] == original[1, 1, 1]
    assert report['lesions'][0]['volume_ml'] == pytest.approx(2 * .7 * .8 * 2.5 / 1000)
