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


def ct_stack(root, image_type, rescale_type, multi_energy=None, storage=CTImageStorage, *,
             slope=2, manufacturer=None):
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
        if manufacturer is not None:
            ds.Manufacturer = manufacturer
        ds.RescaleSlope, ds.RescaleIntercept = slope, -3
        paths.append(root / path.name)
        ds.save_as(paths[-1], enforce_file_format=True)
    return list(DicomFolderScanner().scan_files(paths, folder=root))[-1]


@pytest.mark.parametrize('image_type,source,energy,storage,expected', [
    (r'ORIGINAL\PRIMARY\AXIAL', None, None, CTImageStorage, 'HU'),
    (r'DERIVED\PRIMARY\AXIAL', 'HU', 'YES', CTImageStorage, 'HU'),
    (None, None, None, CTImageStorage, 'a.u.'),  # Unverified legacy source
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
    scalar = hu or image_type is None
    assert bool(ct_view_error(series, 'petctfusion')) == (not hu)
    for view in ('mpr', 'cpr', '3d', '4d', 'comparempr'):
        assert bool(ct_view_error(series, view)) == (not scalar)

    ds = pydicom.dcmread(series.first_file)
    loaded = DicomLoader().load_dataset(ds, None, False)
    assert loaded.pixel_value_meta.unit == expected
    if source:
        assert loaded.pixel_value_meta.source_unit == source
    np.testing.assert_equal(loaded.modality_pixel, ds.pixel_array.astype(float) * 2 - 3)
    if scalar:
        assert VolumeManager().get_or_build(series).pixel_value_meta.unit == expected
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


def test_unspecified_ct_without_voi_uses_volume_distribution(tmp_path):
    snapshot = ct_stack(tmp_path, r"DERIVED\SECONDARY", "US")
    paths = [i.path for i in snapshot.series[0].instances]
    for index, path in enumerate(paths):
        ds = pydicom.dcmread(path)
        for key in ("WindowCenter", "WindowWidth"):
            if key in ds:
                delattr(ds, key)
        ds.PixelData = np.full_like(ds.pixel_array, 100 * index).tobytes()
        ds.save_as(path, enforce_file_format=True)
    series = list(DicomFolderScanner().scan_files(paths, folder=tmp_path))[-1].series[0]
    assert not series.supports_four_d and not ct_view_error(series, "mpr")
    volume = VolumeManager().get_or_build(series)
    low, high = np.nanpercentile(volume.modality_pixels, [1, 99])
    assert high > low
    assert volume.default_window.center == pytest.approx((low + high) / 2)
    assert volume.default_window.width == pytest.approx(high - low)
    assert volume.pixel_value_meta.unit == "a.u."


def test_unspecified_ct_qml_window_phase_and_volume(scene, tmp_path):
    """A displayable CT cycle must never acquire HU capabilities through MPR or 3D."""
    from test_four_d import _cross_series_four_d
    window, app, warnings = scene
    folder = tmp_path / 'cycle'
    records = _cross_series_four_d(folder, phase_count=4, description_base="Breathing")
    paths = [i.path for record in records for i in record.instances]
    for path in paths:
        ds = pydicom.dcmread(path)
        ds.ImageType, ds.RescaleType = ["DERIVED", "SECONDARY"], "US"
        ds.WindowCenter, ds.WindowWidth = 31, 55
        ds.save_as(path, enforce_file_format=True)
    snapshot = list(DicomFolderScanner().scan_files(paths, folder=folder))[-1]
    selected = snapshot.series[1]
    uid = selected.series_instance_uid
    app.panelController.acceptPacsImport(snapshot)
    ws = app.workspaceController
    wait_until(lambda: ws.activeLoadState.status == 'ready')
    ws.createTab(uid, "Cycle", "2d")
    wait_until(lambda: ws.activeLoadState.status == 'ready')
    view = ws.activeViewport
    assert view.supportsGrayscaleWindow and not view.supportsCtWindow
    assert view.displayMappingEditor == "window" and not view.windowPresets
    assert (view.windowCenter, view.windowWidth) == (31, 55)
    assert not view.qaController.available
    wait_until(lambda: any('单位未指定' in str(node.property('text'))
                           for node in descendants(window.contentItem())
                           if node.objectName() == 'cornerInformationLine' and node.isVisible()))
    assert app.panelController.canOpenSeriesView(uid, '4d')
    ws.createTab(uid, 'Cycle', '4d')
    wait_until(lambda: ws.activeTabType == '4d' and ws.activeLoadState.status == 'ready')
    tab = ws.activeTab
    assert tab.currentPhaseIndex == 1 and not tab.voiController.canDraw
    assert not tab.offersCtAnalysis
    assert not any(item.objectName() == "ctAiOpen" and item.isVisible()
                   for item in descendants(window.contentItem()))
    plane = tab.activeViewport
    assert plane.overlayInfo["seriesDescription"] == "Breathing_ph1"
    plane.applyWindowPreset(15, 80)
    wait_until(lambda: plane.windowWidth == 80)
    tab.setPhaseIndex(3)
    # A pending request does not change the identity of pixels on screen.
    assert plane.overlayInfo["seriesDescription"] == "Breathing_ph1"
    wait_until(lambda: tab.currentPhaseIndex == 3 and not plane.render_pending)
    assert plane.overlayInfo["phaseNumber"] == 4 and plane.overlayInfo["seriesDescription"] == "Breathing_ph3"
    wait_until(lambda: sum("Breathing_ph3" in str(node.property("text"))
                           for node in descendants(window.contentItem())
                           if node.objectName() == "cornerInformationLine" and node.isVisible()) >= 3)
    assert (plane.windowCenter, plane.windowWidth) == (15, 80)
    assert plane._frame_meta.pixel_value_meta.unit == 'a.u.'
    np.testing.assert_allclose(plane._modality_pixel[np.isfinite(plane._modality_pixel)], 40)
    tab.mprLayout.setLayout('quad')
    volume = tab.mprLayout.volumeViewport
    wait_until(lambda: volume.volume is not None)
    assert volume.currentPresetId == 'general'
    assert not volume.bedRemovalAvailable and not volume.supportsCtWindow
    volume.applyVolumePreset('cardiac')
    assert volume.currentPresetId == 'general'
    assert not warnings, warnings


@pytest.mark.parametrize("unit", ["mg/mL", "HU_MOD", "ml/100ml/s", "a.u.", "HU"])
def test_research_result_keeps_ct_unit(unit):
    import csv
    from io import StringIO
    from voxplane.qt_export.workspace_results import research_csv
    row = dict(type="roi", status="ready", features={}, feature_units={}, _mask_id="",
               study="S", series="A", result_id="R", revision=1, view="stack",
               slice=1, phase=0, version="1", unit=unit, mean=3.5)
    exported = next(csv.DictReader(StringIO(research_csv([row]).decode("utf-8-sig"))))
    assert exported["unit"] == unit and float(exported["mean"]) == 3.5


@pytest.mark.parametrize("manufacturer", ["", "Example CT"])
def test_ct_unit_notice_is_visible_once_even_without_corner_annotations(scene, tmp_path, manufacturer):
    window, app, warnings = scene
    app.panelController.acceptPacsImport(ct_stack(tmp_path, None, None, manufacturer=manufacturer))
    ws = app.workspaceController
    wait_until(lambda: ws.activeLoadState.status == "ready" and ws.activeViewport is not None)
    view = ws.activeViewport

    def visible_lines():
        return [node.property("text") for node in descendants(window.contentItem())
                if node.isVisible() and node.inherits("QQuickText")
                and node.property("text")]

    def notices():
        return [text for text in visible_lines() if view.quantificationWarning in text]

    assert view.quantificationWarning == "CT 强度单位未指定"
    wait_until(lambda: bool(notices()))
    assert notices() == [view.quantificationWarning]
    assert ("Example CT" in visible_lines()) == bool(manufacturer)
    assert not any(text == "--" or "kV: --" in text or "Study date: --" in text
                   for text in visible_lines())
    view.setViewportSetting("window-annotations", False)
    banner = find(window, "viewportQuantificationNotice")
    wait_until(lambda: banner.isVisible())
    assert notices() == [view.quantificationWarning]
    assert banner.property("text") == view.quantificationWarning
    app.languageController.selectLanguage("en-US")
    wait_until(lambda: banner.property("text") == "CT intensity unit unspecified")
    view.setViewportSetting("window-annotations", True)
    wait_until(lambda: not banner.isVisible())
    assert notices() == ["CT intensity unit unspecified"]
    assert not warnings, warnings


@pytest.mark.parametrize("columns, reduced", [(3600, False), (4097, True)])
def test_long_axis_in_2d_reconstruction_shows_detail_or_warns(scene, tmp_path, columns, reduced):
    from PySide6.QtCore import QPointF
    from PySide6.QtTest import QTest

    window, app, warnings = scene
    source = Path(__file__).parent / 'fixtures/upgrades/v2.5.0/images'
    paths = []
    for path in sorted(source.glob('*.dcm')):
        ds = pydicom.dcmread(path)
        ds.ImageType = ['ORIGINAL', 'PRIMARY', 'AXIAL']
        ds.Rows, ds.Columns = 96, columns
        ds.PixelSpacing = [.75, .75]
        ds.RescaleSlope, ds.RescaleIntercept, ds.RescaleType = 1, 0, "HU"
        ds.WindowCenter, ds.WindowWidth = 500, 1000
        pixels = np.zeros((ds.Rows, columns), '<u2')
        pixels[:, columns // 2] = 1000
        ds.PixelData = pixels.tobytes()
        paths.append(tmp_path / path.name)
        ds.save_as(paths[-1], enforce_file_format=True)
    snapshot = list(DicomFolderScanner().scan_files(paths, folder=tmp_path))[-1]
    app.panelController.acceptPacsImport(snapshot)
    ws = app.workspaceController
    wait_until(lambda: ws.activeLoadState.status == "ready")
    ws.activeTab.twoDLayout.setMode(0, "axial")
    view = ws.activeViewport
    wait_until(lambda: view.viewportType == "axial" and view.loadState == "ready")
    assert view.imageColumns == min(columns, 4096)
    assert view.samplingReduced is reduced
    canvas = find(window, "imageViewport-" + view.viewportId)
    banner, = [item for item in descendants(canvas) if item.objectName() == "viewportQuantificationNotice"]
    assert banner.isVisible() is reduced
    if reduced:
        assert "降采样" in banner.property("text")
        view.setViewportSetting("window-annotations", False)
        for lang, message in [("en-US", "Downsampled"), ("pt-BR", "resolução reduzida")]:
            app.languageController.selectLanguage(lang)
            wait_until(lambda: banner.isVisible() and message in banner.property("text"))
    else:
        np.testing.assert_array_equal(view._modality_pixel, pixels)
        view.setZoom(18)
        QTest.qWait(80)
        layer, = [item for item in descendants(canvas) if item.objectName() == "dicomPixelLayer" and item.isVisible()]
        image = window.grabWindow()
        assert not image.isNull()
        def level(column):
            point = layer.mapToScene(QPointF(column + .5, view.imageRows / 2))
            pos = (point * image.devicePixelRatio()).toPoint()
            assert image.rect().contains(pos)
            return image.pixelColor(pos).green()
        # Probe both the bright marker and its black surroundings after zoom.
        center = columns // 2
        assert level(center) > 140
        assert max(level(center-3), level(center+3)) < 10
    assert not warnings, warnings


def test_small_mpr_keeps_unit_notices_off_the_anatomy_and_direction_labels(scene, tmp_path):
    from PySide6.QtCore import QPointF, QRectF
    from PySide6.QtTest import QTest

    window, app, warnings = scene
    app.languageController.selectLanguage("pt-BR")
    window.setProperty("availableWindowWidth", 940)
    window.setProperty("availableWindowHeight", 672)
    window.resize(940, 672)
    snapshot = ct_stack(tmp_path, None, None)
    app.panelController.acceptPacsImport(snapshot)
    ws = app.workspaceController
    wait_until(lambda: ws.activeLoadState.status == "ready")
    ws.createTab(snapshot.series[0].series_instance_uid, "CT", "mpr")
    wait_until(lambda: ws.activeTabType == "mpr" and ws.activeLoadState.status == "ready")
    warning = ws.activeViewport.quantificationWarning
    assert warning

    def texts():
        return [i for i in descendants(window.contentItem())
                if i.isVisible() and i.inherits("QQuickText") and i.property("text")]

    def messages():
        return [i for i in texts() if i.property("text") == warning]

    wait_until(lambda: len(messages()) == 3)
    assert all(i.objectName() == "cornerInformationLine" and not i.property("truncated")
               for i in messages())
    app.settingsController.setValue("corners", "bottomLeft", ["sliceThickness"])
    wait_until(lambda: len(messages()) == 3 and
               all(i.objectName() == "viewportQuantificationNotice" for i in messages()))
    QTest.qWait(50)

    def rect(item):
        return QRectF(item.mapToScene(QPointF()), item.boundingRect().size())

    labels = [rect(i) for i in texts() if i.property("text") in set("HFLRAP")
              or i.objectName() == "cornerInformationLine"]
    assert labels
    for message in messages():
        assert not message.property("truncated")
        assert not any(rect(message.parentItem()).intersects(label) for label in labels)
    assert not warnings, warnings


def test_mixed_ct_keeps_each_visible_slice_unit_and_warning(scene, tmp_path):
    window, app, warnings = scene
    original = ct_stack(tmp_path, r"DERIVED\SECONDARY\AXIAL", "HU").series[0]
    paths = [i.path for i in original.instances]
    for path, token in zip(paths, ("HU", "US", "MGML"), strict=True):
        d = pydicom.dcmread(path)
        d.RescaleType = token
        d.save_as(path, enforce_file_format=True)
    snapshot = list(DicomFolderScanner().scan_files(paths, folder=tmp_path))[-1]
    uid = snapshot.series[0].series_instance_uid
    app.panelController.acceptPacsImport(snapshot)
    ws = app.workspaceController
    wait_until(lambda: ws.activeLoadState.status == "ready" and ws.activeViewport is not None)
    view = ws.activeViewport
    assert not view.qaController.available and not view.windowPresets
    assert app.panelController.seriesViewError(uid, "mpr")
    assert app.panelController.seriesViewError(uid, "fusion")

    def lines():
        return " ".join(str(node.property("text")) for node in descendants(window.contentItem())
                        if node.objectName() == "cornerInformationLine" and node.isVisible())

    for idx in (0, 1, 2, 1, 0):
        expected = ("HU", "a.u.", "mg/mL")[idx]
        view.setSliceIndex(idx)
        wait_until(lambda: view._frame_meta.slice_index == idx and not view.render_pending)
        view.updateCursorPosition(64, 64, 64, 64, 64, 64, True, 1, 1)
        assert view.cursorController.cursorInfo["unit"] == expected
        assert view._frame_meta.pixel_value_meta.unit == expected
        wait_until(lambda: expected in lines())
        assert ("单位未指定" in lines()) == (idx == 1), lines()
        assert view.displayMapping["mode"] != "custom"
        if idx == 1:
            view.setDisplayMappingMode("custom")
            view.setDisplayRange(-12., 400.)
            wait_until(lambda: view.displayMapping["mode"] == "custom" and not view.render_pending)
            assert view.displayMapping["upper"] == 400
            assert "单位未指定" in lines()
    assert not warnings


def test_material_ct_uses_mapped_samples_for_cursor_but_rescaled_pixels_for_voi(scene, tmp_path):
    from voxplane.qt_export.export_images import frame_image

    window, app, warnings = scene
    stack = ct_stack(tmp_path, r"DERIVED\SECONDARY\AXIAL", "US", "YES").series[0]
    paths = [i.path for i in stack.instances]
    for path in paths:
        data = pydicom.dcmread(path)
        code = Dataset()
        code.CodeValue, code.CodingSchemeDesignator, code.CodeMeaning = "mg/mL", "UCUM", "Concentration"
        entry = Dataset()
        entry.MeasurementUnitsCodeSequence = [code]
        entry.RealWorldValueSlope, entry.RealWorldValueIntercept = .005, .001
        entry.RealWorldValueFirstValueMapped = int(data.pixel_array.min())
        entry.RealWorldValueLastValueMapped = int(data.pixel_array.max())
        expected = frame_image(data.pixel_array, data)
        data.RealWorldValueMappingSequence = [entry]
        data.save_as(path, enforce_file_format=True)
        assert frame_image(data.pixel_array, data) == expected
    snapshot = list(DicomFolderScanner().scan_files(paths, folder=tmp_path))[-1]
    app.panelController.acceptPacsImport(snapshot)
    ws = app.workspaceController
    wait_until(lambda: ws.activeViewport is not None and bool(ws.activeViewport.imageSource))
    view = ws.activeViewport
    assert not view.qaController.available and not view.supportsCtWindow
    assert app.panelController.seriesViewError(stack.series_instance_uid, "mpr")
    view.updateCursorPosition(64, 64, 64, 64, 64, 64, True, 1, 1)
    cursor = view.cursorController.cursorInfo
    # Stored 7 -> display 2 * 7 - 3 = 11, measured 7 * .005 + .001 = .036 mg/mL.
    assert cursor["unit"] == "mg/mL" and float(cursor["value"]) == pytest.approx(.036)
    source = pydicom.dcmread(paths[view._frame_meta.slice_index]).pixel_array.astype(float)
    np.testing.assert_equal(view._frame_meta.window_pixels, source * 2 - 3)
    np.testing.assert_allclose(view._modality_pixel, source * .005 + .001, rtol=1e-6)
    wait_until(lambda: any("0.036 mg/mL" in str(item.property("text"))
                           for item in descendants(window.contentItem())
                           if item.objectName() == "cornerInformationLine" and item.isVisible()))
    assert not warnings


def test_mpr_does_not_apply_narrow_edge_voi_to_the_entire_ct(scene, tmp_path):
    from test_live_windowing import assert_image
    from voxplane.model import WindowLevel

    window, app, warnings = scene
    original = ct_stack(tmp_path, r"ORIGINAL\PRIMARY\AXIAL", "HU", slope=1)
    paths = [i.path for i in original.series[0].instances]
    y, x = np.indices((128, 128))
    for path in paths:
        d = pydicom.dcmread(path)
        middle = d.ImagePositionPatient[2] == 2
        d.WindowCenter, d.WindowWidth = (125, 256) if middle else (-990, 1)
        d.PixelData = (x + y).astype("<i2").tobytes()
        d.save_as(path, enforce_file_format=True)
    snapshot = list(DicomFolderScanner().scan_files(paths, folder=tmp_path))[-1]
    app.panelController.acceptPacsImport(snapshot)
    ws = app.workspaceController
    wait_until(lambda: ws.activeLoadState.status == "ready")
    original_window = ws.activeViewport
    assert (original_window.windowCenter, original_window.windowWidth) == (-990, 1)
    ws.createTab(snapshot.series[0].series_instance_uid, "CT", "mpr")
    wait_until(lambda: ws.activeTabType == "mpr" and ws.activeLoadState.status == "ready")
    planes = list(ws.activeTab.viewports_by_id.values())
    assert len(planes) == 3

    def check_window(center, width):
        wait_until(lambda: all(not v.render_pending and v._frame_meta is not None for v in planes))
        assert [(v.windowCenter, v.windowWidth) for v in planes] == [(center, width)] * 3
        for viewport in planes:
            assert viewport._frame_meta.pixel_value_meta.unit == "HU"
            expected = DicomLoader.apply_window(
                viewport._modality_pixel, WindowLevel(center, width), False, voi_lut_function="LINEAR"
            )
            assert np.unique(expected).size > 8
            assert_image(app._image_provider, viewport.viewportId, expected)
        texts = [node.property("text") for node in descendants(window.contentItem())
                 if node.objectName() == "cornerInformationLine" and node.isVisible()]
        assert sum(f"WW: {width}" in text for text in texts) == 3, texts
        assert sum(f"WL: {center}" in text for text in texts) == 3, texts

    check_window(125, 256)
    ws.activeViewport.applyWindowPreset(40, 400)
    check_window(40, 400)
    assert (original_window.windowCenter, original_window.windowWidth) == (-990, 1)
    assert not warnings, warnings
