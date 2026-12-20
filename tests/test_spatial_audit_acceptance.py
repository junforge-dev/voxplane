"""Acceptance must fail closed when input frames or required exchange are missing."""
from dataclasses import replace
import json
import shutil

import numpy as np
import pydicom
import pytest

from spatial_audit.cases import Case, generate
from spatial_audit import real
from spatial_audit.compare import compare
from spatial_audit.verify import verify_case


@pytest.mark.parametrize("name,expected", [("ct-oblique", "HU"), ("pet-bqml", "Bq/ml"), ("pet-gml", "SUVbw")])
def test_anonymous_roundtrip_requires_complete_exports_and_supported_units(tmp_path, name, expected):
    from spatial_audit.anonymous import CASES, check_case

    case, = (case for case in CASES if case.name == name)
    result = check_case(tmp_path, case)
    assert result["unit"] == expected and result["voxels"] == 3519
    assert result["files"] == 9


def test_anonymous_roundtrip_detects_missing_file_even_if_other_frames_are_valid(tmp_path, monkeypatch):
    from spatial_audit import anonymous
    export = anonymous.export_series

    def partial(request):
        result = export(request)
        next(result.directory.glob("*.dcm")).unlink()
        return result

    monkeypatch.setattr(anonymous, "export_series", partial)
    with pytest.raises(AssertionError, match="incomplete"):
        anonymous.check_case(tmp_path, Case("ct-incomplete"))


def test_slicer_render_check_rejects_missing_presets_and_errors_hidden_by_background():
    from manual.validate_volume_slicer import check, compare_pixels

    reference = np.zeros((256, 320, 3), dtype=np.uint8)
    reference[10:20, 30:40] = (200, 150, 40)
    actual = reference.copy()
    row = dict(preset='cardiac', **compare_pixels(actual, reference))
    other = dict(row, preset='lung2')
    check({'oblique': [row, other]})
    for missing in ([], [row], [row, row]):
        with pytest.raises(AssertionError):
            check({'oblique': missing})
    with pytest.raises(AssertionError):
        compare_pixels(np.zeros_like(actual), reference)
    actual[10:20, 30:40] = (40, 150, 200)
    for bad in (actual, np.roll(reference, 1, axis=0)):
        metrics = compare_pixels(bad, reference)
        assert metrics['all_mae'] < 1
        with pytest.raises(AssertionError):
            check({'oblique': [dict(preset='cardiac', **metrics), other]})


def test_multi_bed_suv_reference_is_independent_of_spatial_order(tmp_path):
    source = tmp_path / 'pet'
    generate(source, Case('pet', modality='PT', slope=2, intercept=0, signed=False))
    paths = sorted(source.glob('*.dcm'))
    for index, path in enumerate(paths):
        ds = pydicom.dcmread(path)
        del ds.AcquisitionDateTime
        # Slices toward the feet were acquired at a later bed position.
        ds.AcquisitionTime = '132512' if index else '130000'
        drug, = ds.RadiopharmaceuticalInformationSequence
        del drug.RadiopharmaceuticalStartDateTime
        drug.RadiopharmaceuticalStartTime = '120000.50'
        ds.save_as(path)
    expected = 70000 / 350000000 * 2 ** (3599.5 / 6586.2)
    for i, order in enumerate((paths, paths[::-1])):
        result = real.verify(dict(name='pet', paths=list(map(str, order))), tmp_path / str(i))
        group, = result['groups']
        assert group['unit'] == 'SUVbw'
        assert group['suvbw_factor'] == pytest.approx(expected, rel=1e-12)
        assert group['suvbw_max_error'] < .0001
        assert group['native_suvbw_max_error'] < .0001


def test_real_pet_detects_wrong_displayed_2d_suv_even_with_correct_volume(tmp_path, monkeypatch):
    source = tmp_path / 'source'
    generate(source, Case('pt', modality='PT', slope=2, intercept=0, signed=False))
    paths = list(map(str, sorted(source.glob('*.dcm'))))
    load = real.DicomLoader.load_dataset

    def wrong_suv(*args, **kwargs):
        frame = load(*args, **kwargs)
        return replace(frame, modality_pixel=frame.modality_pixel + 1)

    monkeypatch.setattr(real.DicomLoader, 'load_dataset', wrong_suv)
    with pytest.raises(AssertionError):
        real.verify(dict(name='pt', paths=paths), tmp_path / 'bad')


def test_suv_reference_rejects_inconsistent_beds_and_incomplete_times(tmp_path):
    from spatial_audit.pet_reference import series_suvbw_factor

    source = tmp_path / 'pet'
    generate(source, Case('pet', modality='PT', slope=2, intercept=0, signed=False))
    first, other, *_ = [pydicom.dcmread(path) for path in sorted(source.glob('*.dcm'))]
    other.SeriesTime = '125959'
    with pytest.raises(ValueError, match='reference'):
        series_suvbw_factor([first, other])
    first.RadiopharmaceuticalInformationSequence[0].RadiopharmaceuticalStartDateTime = '202601011200'
    with pytest.raises(ValueError, match='precision'):
        series_suvbw_factor([first])


def test_resampled_pet_keeps_native_values_and_requires_verified_slicer_world_positions(tmp_path):
    source = tmp_path / 'source'
    generate(source, Case('pt', modality='PT', slope=2, intercept=0, signed=False,
                          per_frame_scale=True))
    paths = sorted(source.glob('*.dcm'))
    middle = pydicom.dcmread(paths[4])
    middle.ImagePositionPatient[2] = float(middle.ImagePositionPatient[2]) - .04
    middle.save_as(paths[4])
    root = tmp_path / 'output'
    case = root / 'pt'
    report = real.verify(dict(name='pt', paths=list(map(str, paths))), case)
    group, = report['groups']
    assert group['source_grid_deviation_mm'] == pytest.approx(.04)
    assert group['source_grid_interpolation'] == 'linear'
    assert group['suvbw_max_error'] < .0001
    with np.load(case / 'group-0/voxplane.npz') as product:
        frames = product['frame_pixels']
        planes = product['frame_planes']
        affine = product['affine']
        np.testing.assert_array_equal(frames[4], middle.pixel_array * float(middle.RescaleSlope))
        expected = frames[4] + .04 / 2.44 * (frames[5] - frames[4])
        np.testing.assert_allclose(product['source_pixels'][4], expected, rtol=1e-6)
        assert np.any(abs(product['source_pixels'][4] - frames[4]) > .01)
    (case / 'slicer-result.json').write_text(json.dumps(dict(slicer='fixture',
        dicom=[dict(status='loaded', transform='vtkMRMLGridTransformNode')], exchange=[])))
    incoming = dict(pixels=frames, affine=affine, world_planes=planes, world_residual_mm=0.,
                    world_samples=frames.size)
    path = case / 'slicer-dicom-0.npz'
    np.savez(path, **incoming)
    result, = compare(root)
    assert result['image_status'] == 'definition_difference'
    assert result['comparisons'][0]['verified_voxels'] == frames.size
    for defect in ('pixels', 'world_planes', 'affine', 'world_samples', 'world_residual_mm', 'missing'):
        bad = {key: np.copy(value) for key, value in incoming.items()}
        if defect == 'missing':
            del bad['world_planes']
        else:
            bad[defect].flat[-1] += 1
        np.savez(path, **bad)
        result, = compare(root)
        assert result['image_status'] in ('mismatch', 'blocked'), defect


@pytest.mark.parametrize('enhanced', [False, True])
def test_real_inventory_detects_one_missing_file_or_enhanced_frame(tmp_path, monkeypatch, enhanced):
    source = tmp_path / 'source'
    generate(source, Case('inventory', enhanced=enhanced))
    paths = sorted(source.glob('*.dcm'))
    config = dict(name='inventory', paths=[str(p) for p in paths])
    good = real.verify(config, tmp_path / 'good')
    assert good['status'] == 'pass'
    assert sum(g['frames'] for g in good['groups']) > 1
    original = real.DicomFolderScanner.scan_files
    def omit(self, *args, **kwargs):
        snapshot = list(original(self, *args, **kwargs))[-1]
        first, *others = snapshot.series
        yield replace(snapshot, series=(replace(first, instances=first.instances[:-1]), *others))
    monkeypatch.setattr(real.DicomFolderScanner, 'scan_files', omit)
    result = real.verify(config, tmp_path / 'bad')
    assert result['status'] == 'failure'
    assert len(result['missing_frames']) == 1


@pytest.mark.parametrize('planes_only', [True, False])
def test_real_comparison_checks_reader_pixels_and_each_frame_origin(tmp_path, monkeypatch, planes_only):
    source, case = tmp_path / 'input', tmp_path / 'out' / 'ct'
    generate(source, Case('ct', enhanced=True, slope=.1, intercept=-10.1))
    config = dict(name='ct', paths=[str(p) for p in source.glob('*.dcm')])
    if planes_only:
        def unsupported(*_):
            raise ValueError('2D only')
        monkeypatch.setattr(real.VolumeManager, 'get_or_build', unsupported)
    audit = real.verify(config, case)
    assert audit['groups'][0]['volume'] == ('unsupported' if planes_only else 'pass')
    with np.load(source / 'truth.npz') as truth:
        pixels, affine = truth['pixels0'], truth['affine']
    with np.load(case / 'group-0' / 'voxplane.npz') as viewer:
        assert viewer['source_pixels'].dtype == np.float32
        np.testing.assert_array_equal(viewer['source_pixels'], pixels.astype(np.float32))
    record = dict(slicer='fixture', dicom=[dict(status='loaded', transform=None)])
    (case / 'slicer-result.json').write_text(json.dumps(record))
    np.savez(case / 'slicer-dicom-0.npz', pixels=pixels, affine=affine)
    result, = compare(case.parent)
    assert result['status'] == 'pass', result
    assert result['comparisons'][0]['geometry_scope'] == ('individual_frames' if planes_only else 'volume')
    # A sub-micron step error can move the far edge past the 0.001 mm bound.
    for axis in (0, 1, 2):
        perturbed = affine.copy()
        perturbed[1, axis] += .002 / (pixels.shape[axis] - 1)
        np.savez(case / 'slicer-dicom-0.npz', pixels=pixels, affine=perturbed)
        result, = compare(case.parent)
        assert result['status'] == 'mismatch', (axis, result)
    perturbed = affine.copy()
    perturbed[0, 2] += .0008 / (pixels.shape[2] - 1)
    np.savez(case / 'slicer-dicom-0.npz', pixels=pixels, affine=perturbed)
    result, = compare(case.parent)
    assert result['status'] == 'pass'
    assert result['comparisons'][0]['geometry_max_error_mm'] == pytest.approx(.0008)
    # Only the first frame is still in the right place after a slice step error.
    affine[0, 0] += .2
    np.savez(case / 'slicer-dicom-0.npz', pixels=pixels, affine=affine)
    result, = compare(case.parent)
    assert result['status'] == 'mismatch'


@pytest.mark.parametrize('empty', [False, True])
def test_real_audit_cannot_pass_without_recognized_frames(tmp_path, empty):
    path = tmp_path / 'not-dicom.txt'
    path.write_text('not an image')
    result = real.verify(dict(name='empty', paths=[] if empty else [str(path)]), tmp_path / 'out')
    assert result['status'] == 'failure'
    assert result['source_frames_expected'] == 0
    if not empty:
        assert len(result['rejected_files']) == 1


def exchange_case(tmp_path):
    case = tmp_path / 'case'
    generate(case, Case('exchange'))
    verify_case(case)
    group = case / 'group-0'
    with np.load(group / 'voxplane.npz') as source, np.load(group / 'plane-samples.npz') as samples:
        probes = {"group-0_" + key: samples[key] for key in samples if key.endswith("_values")}
        np.savez(case / 'slicer-dicom-0.npz', pixels=source['source_pixels'], affine=source['affine'], **probes)
    result = dict(slicer='fixture', probe_mpr='vtkProbeFilter', dicom=[dict(status='loaded', transform=None)],
                  exchange=[dict(group='group-0', status='pass')])
    shutil.copyfile(group / 'segmentation.seg.nrrd', group / 'slicer-return.seg.nrrd')
    return case, group, result


@pytest.mark.parametrize('defect', [
    'none', 'missing_return', 'error', 'missing_record', 'partial', 'corrupt_return',
    'missing_source', 'duplicate_record', 'failed_after_success',
])
def test_required_exchange_controls_overall_acceptance(tmp_path, defect):
    case, group, slicer = exchange_case(tmp_path)
    if defect == 'missing_return':
        (group / 'slicer-return.seg.nrrd').unlink()
    elif defect == 'missing_source':
        (group / 'segmentation.seg.nrrd').unlink()
    elif defect in ('duplicate_record', 'failed_after_success'):
        state = 'pass' if defect == 'duplicate_record' else 'blocked'
        slicer['exchange'].append(dict(group=group.name, status=state))
    elif defect == 'error':
        slicer['exchange_error'] = 'segmentation export failed'
    elif defect == 'missing_record':
        slicer['exchange'] = []
    elif defect == 'corrupt_return':
        (group / 'slicer-return.seg.nrrd').write_text('invalid NRRD')
    elif defect == 'partial':
        other = case / 'group-1'
        other.mkdir()
        shutil.copyfile(group / 'segmentation.seg.nrrd', other / 'segmentation.seg.nrrd')
    (case / 'slicer-result.json').write_text(json.dumps(slicer))
    result, = compare(tmp_path)
    assert result['image_status'] == 'pass'
    assert result['exchange_status'] == ('pass' if defect == 'none' else 'blocked')
    assert result['status'] == ('pass' if defect == 'none' else 'blocked')


def test_summary_counts_only_verified_roundtrips_and_preserves_phase_status(tmp_path):
    from spatial_audit.report import report
    case = tmp_path / 'real' / 'case'
    case.mkdir(parents=True)
    (case / 'voxplane-result.json').write_text(json.dumps(dict(status='failure', groups=[])))
    (case.parent / 'comparison.json').write_text(json.dumps([dict(case='case', status='blocked',
        image_status='pass', exchange_status='blocked', exchange=[
            dict(group='group-0', status='pass'), dict(group='group-1', status='blocked')])]))
    acceptance = tmp_path / 'acceptance'
    acceptance.mkdir()
    (acceptance / 'results.json').write_text(json.dumps(dict(totals={})))
    summary = report(tmp_path)
    item, = summary['cases']
    assert item['product_status'] == 'failure'
    assert item['slicer_status'] == 'blocked'
    assert item['slicer_image_status'] == 'pass'
    assert item['slicer_exchange_status'] == 'blocked'
    assert item['slicer_roundtrip_groups'] == 1


def test_summary_separates_suv_and_regular_grid_errors_from_native_activity(tmp_path):
    from spatial_audit.report import report
    case = tmp_path / 'real' / 'pet'
    case.mkdir(parents=True)
    group = dict(frames=4, stored_voxels_checked=40, volume_source_max_error=.001, native_suvbw_max_error=3e-7,
                 source_grid_deviation_mm=.03, suvbw_max_error=1e-7, suvbw_factor=.12345)
    (case / 'voxplane-result.json').write_text(json.dumps(dict(status='pass', groups=[group])))
    comparison = dict(case='pet', status='definition_difference',
                      comparisons=[dict(intensity_max_error=.0002, resampled_max_error=.001)])
    (case.parent / 'comparison.json').write_text(json.dumps([comparison]))
    (tmp_path / 'acceptance').mkdir()
    (tmp_path / 'acceptance/results.json').write_text(json.dumps(dict(totals={})))
    item, = report(tmp_path)['cases']
    assert item['source_grid_deviation_mm'] == .03
    assert item['suvbw_max_error'] == 1e-7 and item['volume_source_max_error'] == .001
    assert item['native_suvbw_max_error'] == 3e-7
    assert item['slicer_details'][0]['resampled_max_error'] == .001
    assert 'suvbw_factor' not in json.dumps(item)


def test_absent_slicer_run_marks_required_exchange_unverified(tmp_path):
    exchange_case(tmp_path)
    result, = compare(tmp_path)
    assert result['status'] == 'blocked'
    assert result['image_status'] == 'blocked'
    assert result['exchange_status'] == 'blocked'


def test_source_archive_without_git_can_collect_and_summarize(tmp_path, monkeypatch):
    import subprocess
    import sys
    from spatial_audit import __main__ as audit
    from spatial_audit.report import report

    def missing_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(subprocess, "check_output", missing_git)
    folder = tmp_path / "synthetic"
    monkeypatch.setattr(sys, "argv", ["audit", "--output", str(folder)])
    monkeypatch.setattr(audit, "CASES", [Case("ct")])
    assert audit.main() == 0
    data = json.loads((folder / "voxplane-summary.json").read_text())
    assert data["commit"] is None and data["cases"][0]["status"] == "pass"
    (tmp_path / "acceptance").mkdir()
    (tmp_path / "acceptance/results.json").write_text('{"totals": {}}')
    summary = report(tmp_path)
    assert summary["baseline"] is None and summary["working_tree_sha256"] is None


def test_summary_uses_current_versions_and_omits_private_error_paths(tmp_path):
    from spatial_audit.report import report
    folder = tmp_path / "real"
    case = folder / "sample"
    case.mkdir(parents=True)
    private = "missing /private/local/exam.dcm"
    (case / "voxplane-result.json").write_text(json.dumps(
        dict(status="failure", groups=[], reason=private)))
    (folder / "comparison.json").write_text(json.dumps([dict(
        case="sample", status="blocked", slicer_version="6.1.2",
        comparisons=[dict(status="blocked", reason=private)])]))
    (tmp_path / "acceptance").mkdir()
    (tmp_path / "acceptance/results.json").write_text('{"totals": {}}')
    summary = report(tmp_path)
    assert private not in json.dumps(summary)
    assert summary["slicer"] == "6.1.2"
    assert not summary.get("fixed_findings")
    assert "interleaved phases are not split" not in json.dumps(summary)
    (folder / "comparison.json").unlink()
    assert report(tmp_path)["slicer"] is None


@pytest.mark.parametrize("defect", ["missing_flag", "missing_plane", "missing_points", "lost_pixel"])
def test_incomplete_synthetic_sampling_cannot_pass(tmp_path, defect):
    case, group, slicer = exchange_case(tmp_path)
    if defect == "missing_flag":
        slicer.pop("probe_mpr")
    elif defect == "lost_pixel":
        path = group / "voxplane.npz"
        with np.load(path) as data:
            contents = dict(data)
        contents["source_pixels"][0, 0, 0] = np.nan
        np.savez(path, **contents)
    else:
        path = group / "plane-samples.npz"
        with np.load(path) as data:
            contents = dict(data)
        contents.pop("axial_0.0_points")
        if defect == "missing_plane":
            contents.pop("axial_0.0_values")
        np.savez(path, **contents)
    (case / "slicer-result.json").write_text(json.dumps(slicer))
    result, = compare(tmp_path)
    assert result["image_status"] in ("blocked", "mismatch")


@pytest.mark.parametrize("defect", [
    "mismatch", "wrong_grid", "new_transform", "missing_file", "empty_values",
    "duplicate_volume", "missing_group", "failed_product", "missing_samples",
])
def test_unexplained_dicom_differences_cannot_pass(tmp_path, defect):
    case, group, slicer = exchange_case(tmp_path)
    path = case / "slicer-dicom-0.npz"
    with np.load(path) as data:
        pixels, affine = data["pixels"], data["affine"]
    if defect == "mismatch":
        # Even a previously observed case name does not explain a numerical error.
        pixels[0, 0, 0] += 10
        np.savez(path, pixels=pixels, affine=affine)
        case = case.rename(tmp_path / "mr-mono1")
    elif defect == "wrong_grid":
        affine[0, 3] += 1
        np.savez(path, pixels=pixels, affine=affine)
    elif defect == "new_transform":
        slicer["dicom"][0]["transform"] = "vtkMRMLGridTransformNode"
    elif defect == "missing_file":
        path.unlink()
    elif defect == "empty_values":
        np.savez(group / "voxplane.npz", source_pixels=np.full(pixels.shape, np.nan),
                 pixels=pixels, affine=affine)
    elif defect == "duplicate_volume":
        slicer["dicom"].append(slicer["dicom"][0])
        shutil.copyfile(path, case / "slicer-dicom-1.npz")
    elif defect == "missing_group":
        (case / "group-1").mkdir()
        affine[0, 3] += 100
        np.savez(case / "group-1/voxplane.npz", pixels=pixels,
                 source_pixels=pixels, affine=affine)
    elif defect == "failed_product":
        (case / "voxplane-result.json").write_text(json.dumps(dict(status="failure")))
    elif defect == "missing_samples":
        np.savez(path, pixels=pixels, affine=affine)
    (case / "slicer-result.json").write_text(json.dumps(slicer))
    result, = compare(tmp_path)
    assert result["status"] in ("mismatch", "blocked")
    assert result["image_status"] in ("mismatch", "blocked")


@pytest.mark.parametrize("name", ["mr-mono1", "enhanced-ct-rle", "ct-classic-phases", "enhanced-ct-phases"])
def test_definition_differences_require_complete_numerical_evidence(tmp_path, name):
    from spatial_audit.cases import CASES
    case = tmp_path / name
    spec = next(c for c in CASES if c.name == name)
    generate(case, spec)
    verify_case(case)
    slicer = dict(slicer="fixture", dicom=[dict(status="loaded", transform=None)], exchange=[])
    for group in case.glob("group-*"):
        slicer["exchange"].append(dict(group=group.name, status="pass"))
        shutil.copyfile(group / "segmentation.seg.nrrd", group / "slicer-return.seg.nrrd")
    with np.load(case / "truth.npz") as truth:
        affine = truth["affine"]
        stored = truth["stored"].astype(float)
        world = {}
        if name == "mr-mono1":
            pixels = (-stored - 1) * 0.25 - 3
        elif name == "enhanced-ct-rle":
            pixels = stored * 1.5 - 1024
        elif name == "ct-classic-phases":
            slicer["dicom"][0]["transform"] = "vtkMRMLGridTransformNode"
            pixels = np.stack([truth["pixels0"], truth["pixels1"]], axis=1).reshape(
                -1, *stored.shape[1:])
            planes = np.repeat(affine[None, :3, 1:], len(pixels), axis=0)
            planes[:, :, 2] += (np.arange(len(pixels)) // 2)[:, None] * affine[:3, 0]
            world = dict(world_planes=planes, world_residual_mm=0., world_samples=pixels.size)
            affine[:3, 0] *= 8 / 17
        else:
            pixels = np.stack([stored[::-1], stored[::-1] + 100], axis=1).reshape(
                -1, *stored.shape[1:]) * 1.5 - 1024
            affine[:3, 3] += affine[:3, 0] * 8
            affine[:3, :3] = np.eye(3)[:, ::-1]
    (case / "slicer-result.json").write_text(json.dumps(slicer))
    path = case / "slicer-dicom-0.npz"
    if world:
        np.savez(path, pixels=pixels, affine=affine)
        assert compare(tmp_path)[0]["image_status"] in ("blocked", "mismatch")
    np.savez(path, pixels=pixels, affine=affine, **world)
    result, = compare(tmp_path)
    assert result["status"] == "definition_difference"
    assert result["comparisons"][0]["verified_voxels"] == pixels.size
    # A one-pixel error must remain unexplained, even with the same name and grid.
    pixels[-1, -1, -1] += 1
    np.savez(path, pixels=pixels, affine=affine, **world)
    result, = compare(tmp_path)
    assert result["image_status"] == "mismatch"
