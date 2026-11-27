"""Classic CT calibration follows source metadata through scanning, viewing and reconstruction."""
from pathlib import Path

import numpy as np
import pydicom
import pytest
from pydicom.dataset import Dataset
from pydicom.uid import CTImageStorage, SecondaryCaptureImageStorage

from voxplane.application.series_catalog import SeriesCatalog
from voxplane.core.ct import ct_view_error
from voxplane.core.dicom_loader import DicomLoader
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.volume_manager import VolumeBuildError, VolumeManager
from voxplane.core.workspace_document import read_document

from test_dicom_tags import qt_app, wait_until
from test_pacs_qml import scene
from test_tag_qml import descendants, find


def ct_stack(root, image_type, rescale_type, multi_energy=None, storage=CTImageStorage, *, slope=2):
    source = Path(__file__).parent / 'fixtures/upgrades/v2.5.0/images'
    paths = []
    for path in sorted(source.glob('*.dcm')):
        ds = pydicom.dcmread(path)
        ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = storage
        if image_type:
            ds.ImageType = image_type.split('\\')
        if rescale_type:
            ds.RescaleType = rescale_type
        if multi_energy:
            ds.MultienergyCTAcquisition = multi_energy
        ds.RescaleSlope, ds.RescaleIntercept = slope, -3
        paths.append(root / path.name)
        ds.save_as(paths[-1], enforce_file_format=True)
    return list(DicomFolderScanner().scan_files(paths, folder=root))[-1]


@pytest.mark.parametrize('image_type,source,energy,storage,expected', [
    (r'ORIGINAL\PRIMARY\AXIAL', None, None, CTImageStorage, 'HU'),
    (r'DERIVED\PRIMARY\AXIAL', 'HU', 'YES', CTImageStorage, 'HU'),
    (None, None, None, CTImageStorage, 'HU'),  # Legacy workspace source
    (r'DERIVED\SECONDARY\AXIAL', 'HU', None, CTImageStorage, 'HU'),
    (r'DERIVED\SECONDARY\AXIAL', 'MGML', None, CTImageStorage, 'mg/mL'),
    (r'DERIVED\SECONDARY\AXIAL', None, None, CTImageStorage, 'a.u.'),
    (r'ORIGINAL\PRIMARY\AXIAL', 'US', None, CTImageStorage, 'a.u.'),
    (r'ORIGINAL\PRIMARY\LOCALIZER', None, None, CTImageStorage, 'a.u.'),
    (r'ORIGINAL\PRIMARY\AXIAL', None, 'YES', CTImageStorage, 'a.u.'),
    (r'ORIGINAL\PRIMARY\AXIAL', None, None, SecondaryCaptureImageStorage, 'a.u.'),
])
def test_classic_ct_stack_units(tmp_path, image_type, source, energy, storage, expected):
    snapshot = ct_stack(tmp_path, image_type, source, energy, storage)
    series = snapshot.series[0]
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    hu = expected == 'HU'
    assert catalog.get_series_display_meta(series.series_instance_uid).supports_ct_analysis == hu
    assert not ct_view_error(series, '2d')
    for view in ('mpr', 'cpr', '3d', '4d', 'comparempr', 'petctfusion'):
        assert bool(ct_view_error(series, view)) == (not hu)

    ds = pydicom.dcmread(series.first_file)
    loaded = DicomLoader().load_dataset(ds, None, False)
    assert loaded.pixel_value_meta.unit == expected
    if source:
        assert loaded.pixel_value_meta.source_unit == source
    np.testing.assert_equal(loaded.modality_pixel, ds.pixel_array.astype(float) * 2 - 3)
    if hu:
        assert VolumeManager().get_or_build(series).pixel_value_meta.unit == 'HU'
    else:
        with pytest.raises(VolumeBuildError):
            VolumeManager().get_or_build(series)


@pytest.mark.parametrize("keyword,value", [
    ("RescaleSlope", None), ("RescaleIntercept", None), ("RescaleSlope", 0),
    ("RescaleSlope", "NaN"), ("RescaleSlope", "Inf"), ("RescaleIntercept", "-Inf"),
])
@pytest.mark.parametrize("source_type", [None, "HU"])
def test_uncalibrated_ct_remains_viewable_and_never_forms_hu_volume(tmp_path, keyword, value, source_type):
    snapshot = ct_stack(tmp_path, r"ORIGINAL\PRIMARY\AXIAL", source_type)
    series = snapshot.series[0]
    paths = [i.path for i in series.instances]
    ds = pydicom.dcmread(paths[1])
    if value is None:
        delattr(ds, keyword)
    else:
        setattr(ds, keyword, value)
    ds.WindowCenter, ds.WindowWidth = 30000, 10
    ds.save_as(paths[1], enforce_file_format=True)

    # Recheck the decoded frame even if the scan predates a file replacement.
    with pytest.raises(VolumeBuildError):
        VolumeManager().get_or_build(series)
    snapshot = list(DicomFolderScanner().scan_files(paths, folder=tmp_path))[-1]
    series = snapshot.series[0]
    assert not ct_view_error(series, "2d")
    assert ct_view_error(series, "mpr")
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    assert not catalog.get_series_display_meta(series.series_instance_uid).supports_ct_analysis

    result = DicomLoader().load_dataset(ds, None, False)
    assert result.pixel_value_meta.unit == "a.u."
    assert result.pixel_value_meta.quantification == "unavailable"
    np.testing.assert_array_equal(result.modality_pixel, ds.pixel_array)
    assert result.image.min() == 0 and result.image.max() == 255


def test_modality_lut_takes_precedence_over_declared_hu_transform(tmp_path):
    snapshot = ct_stack(tmp_path, r"ORIGINAL\PRIMARY\AXIAL", "HU")
    series = snapshot.series[0]
    path = series.first_file
    ds = pydicom.dcmread(path)
    lut = Dataset()
    lut.LUTDescriptor = [2, 0, 16]
    lut.LUTData = np.array([11, 23], dtype="<u2").tobytes()
    ds.ModalityLUTSequence = [lut]
    ds.save_as(path, enforce_file_format=True)
    with pytest.raises(VolumeBuildError):
        VolumeManager().get_or_build(series)
    result = DicomLoader().load_dataset(ds, None, False)
    np.testing.assert_array_equal(result.modality_pixel, np.where(ds.pixel_array < 1, 11, 23))
    assert result.pixel_value_meta.unit == "a.u."


@pytest.mark.parametrize("projection", ["LOCALIZER", "SCOUT"])
def test_explicit_units_and_zero_intercept_on_ct_projection(tmp_path, projection):
    snapshot = ct_stack(tmp_path, rf"ORIGINAL\PRIMARY\{projection}", "HU")
    series = snapshot.series[0]
    ds = pydicom.dcmread(series.first_file)
    ds.RescaleIntercept = 0
    result = DicomLoader().load_dataset(ds, None, False)
    assert result.pixel_value_meta.unit == "HU"
    np.testing.assert_array_equal(result.modality_pixel, ds.pixel_array.astype(float) * 2)
    assert not ct_view_error(series, "2d") and ct_view_error(series, "3d")
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    assert not catalog.get_series_display_meta(series.series_instance_uid).supports_ct_analysis
    with pytest.raises(VolumeBuildError):
        VolumeManager().get_or_build(series)


@pytest.mark.parametrize("change", ["missing-calibration", "derived"])
def test_untagged_legacy_ct_requires_calibration_and_no_derivation(tmp_path, change):
    snapshot = ct_stack(tmp_path, None, None)
    ds = pydicom.dcmread(snapshot.series[0].first_file)
    if change == "missing-calibration":
        del ds.RescaleSlope
    else:
        ds.DerivationDescription = "Material density"
    _, meta, _ = DicomLoader.to_display_values(ds, ds.pixel_array)
    assert meta.unit == "a.u."


def test_mixed_or_replaced_source_cannot_form_hu_volume(tmp_path):
    snapshot = ct_stack(tmp_path, r'ORIGINAL\PRIMARY\AXIAL', 'HU')
    series = snapshot.series[0]
    path = series.instances[-1].path
    ds = pydicom.dcmread(path)
    ds.ImageType, ds.RescaleType = ['DERIVED', 'SECONDARY', 'AXIAL'], 'MGML'
    ds.save_as(path, enforce_file_format=True)
    with pytest.raises(VolumeBuildError):
        VolumeManager().get_or_build(series)
    rescanned = list(DicomFolderScanner().scan_files([i.path for i in series.instances], folder=tmp_path))[-1]
    catalog = SeriesCatalog()
    catalog.update(rescanned)
    assert not catalog.get_series_display_meta(series.series_instance_uid).supports_ct_analysis


@pytest.mark.parametrize("rescale_type,slope,unit,center_value", [
    ("MGML", 2, "mg/mL", 11), ("HU", 0, "a.u.", 7),
])
def test_nonquantitative_ct_qml_browsing_and_analysis(scene, tmp_path, rescale_type, slope, unit, center_value):
    window, app, warnings = scene
    snapshot = ct_stack(tmp_path, r'DERIVED\SECONDARY\AXIAL', rescale_type, slope=slope)
    app.panelController.acceptPacsImport(snapshot)
    workspace = app.workspaceController
    wait_until(lambda: workspace.activeViewport is not None and bool(workspace.activeViewport.imageSource))
    view = workspace.activeViewport
    assert find(window, 'openView-montage').isEnabled()
    assert not view.supportsCtWindow
    assert view.displayMapping['unit'] == unit
    view.updateCursorPosition(64, 64, 64, 64, 64, 64, True, 1, 1)
    cursor = view.cursorController.cursorInfo
    assert cursor['unit'] == unit and float(cursor['value']) == center_value
    wait_until(lambda: any(f'{center_value} {unit}' in str(item.property('text'))
                           for item in descendants(window.contentItem())
                           if item.objectName() == 'cornerInformationLine' and item.isVisible()))
    assert 'service' not in [item['toolType'] for item in workspace.activeTab.toolController.tools]
    assert not view.qaController.available
    view.qaController.activate()
    assert not view.qaController.enabled
    assert not view.mtfController.frameToken and not view.fwhmController.frameToken

    legacy = read_document(Path(__file__).parent / 'fixtures/upgrades/v2.5.0/workspace.voxworkspace')
    old_view = next(iter(legacy['tabs'][0]['views'].values()))
    old_qa = old_view['analyses']['qa']
    assert old_qa['enabled'] and old_qa['records']
    view.qaController.restore_state(old_qa)
    assert not view.qaController.enabled and not view.qaController.currentResult
    assert view.qaController.persistent_state()['records'] == old_qa['records']
    assert not warnings


def test_non_hu_phase_blocks_four_d_without_disabling_the_hu_stack(tmp_path):
    from test_four_d import _cross_series_four_d

    records = _cross_series_four_d(tmp_path, phase_count=2)
    paths = [instance.path for record in records for instance in record.instances]
    for instance in records[1].instances:
        ds = pydicom.dcmread(instance.path)
        ds.ImageType, ds.RescaleType = ['DERIVED', 'SECONDARY', 'AXIAL'], 'MGML'
        ds.save_as(instance.path, enforce_file_format=True)
    snapshot = list(DicomFolderScanner().scan_files(paths, folder=tmp_path))[-1]
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    hu = catalog.get_series_display_meta(records[0].series_instance_uid)
    assert hu.supports_ct_analysis and not hu.supports_four_d
