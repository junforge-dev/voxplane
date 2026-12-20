"""Long PET MPR, linked CT and projection peak positions in the desktop worker."""
from dataclasses import replace

import numpy as np
import pytest
from PySide6.QtTest import QTest

from test_dicom_tags import qt_app, wait_until
from test_pacs_qml import scene
from test_pet_fusion import paired_series
from test_tag_qml import descendants, find
from voxplane.model import DicomFolderScanSnapshot, MeasurementKind, RenderFailure
from voxplane.core.pet_reconstruction import PetReconstructor
from voxplane.core.volume_manager import VolumeManager
from voxplane.ui.controller.export_controller import ExportController
from voxplane.ui.controller.workspace_controller import WorkspaceController
from voxplane.ui.dicom_image_provider import DicomImageProvider


@pytest.fixture
def delayed_fusion(qt_app, paired_series):
    catalog, ct, pet = paired_series
    provider = DicomImageProvider()
    ws = WorkspaceController(catalog, provider)
    export = ExportController(ws, catalog, image_provider=provider)
    requests = []
    ws.renderRequested.connect(requests.append)
    renderer = PetReconstructor(catalog, VolumeManager())

    def deliver():
        ws.handleRenderResult(renderer.render(requests[-1]))

    try:
        ws.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
        deliver()
        tab = ws.activeTab
        assert tab.ready and export.canExportPng
        yield ws, tab, {v.viewportRole: v for v in tab.viewports_by_id.values()}, export, requests, deliver
    finally:
        export.shutdown()
        ws.shutdown()


@pytest.mark.parametrize("gesture", ["click", "drag", "pressed"])
def test_old_mip_peak_is_not_a_locator_for_a_new_registration(delayed_fusion, gesture):
    _, tab, views, _, requests, deliver = delayed_fusion
    mip = views["mip"]
    old = mip._mip_result
    row, col = np.unravel_index(np.nanargmax(old.modality_pixel), old.modality_pixel.shape)
    before = tab._target_mpr_state.frame.center_patient
    assert not np.allclose(before, old.peak_positions[row, col])
    center = mip.crosshairImagePosition
    press = (0, 0, 1, True, center.x(), center.y(), .1, .1)
    if gesture == "pressed":
        assert mip.captureLocatorPress(*press)
    matrix = np.eye(4)
    matrix[1, 3] = .75
    tab.set_registration(matrix)
    pending = requests[-1]
    if gesture == "click":
        mip.selectMeasurementAt(True, col, row, 0., 0., .1, .1)
    elif gesture == "drag":
        assert not mip.captureLocatorPress(*press)
    else:
        mip.beginInteraction(*press)
        assert not mip.updateRegistrationDrag(col, row)
        mip.endInteraction(0., 0., True, col, row)
    np.testing.assert_array_equal(tab._target_mpr_state.frame.center_patient, before)
    assert requests[-1] is pending
    deliver()
    assert tab._committed_request is pending
    expected = old.peak_positions[row, col] + (0., .75, 0.)
    np.testing.assert_allclose(mip._mip_result.peak_positions[row, col], expected)
    mip.selectMeasurementAt(True, col, row, 0., 0., .1, .1)
    np.testing.assert_allclose(tab._target_mpr_state.frame.center_patient, expected)


@pytest.mark.parametrize("role", ["ct", "pet", "fusion"])
@pytest.mark.parametrize("change", ["pressed", "pending", "click"])
def test_linked_locator_requires_the_plane_seen_at_pointer_down(delayed_fusion, role, change):
    _, tab, views, _, requests, deliver = delayed_fusion
    view = views[role]
    tab.toolController.selectInteraction("pan")
    origin = view.crosshairImagePosition
    press = (0, 0, 1, True, origin.x(), origin.y(), .1, .1)
    if change == "pressed":
        assert view.captureLocatorPress(*press)
        tab.setPlane("coronal")
        deliver()
    else:
        center = tab._target_mpr_state.frame.center_patient
        tab.move_center((*center[:2], center[2] + .5))
    before = tab._target_mpr_state.frame.center_patient
    pending = requests[-1]
    if change == "click":
        view.selectMeasurementAt(True, 1., 1., .1, .1)
    elif change == "pending":
        assert not view.captureLocatorPress(*press)
    else:
        view.beginInteraction(*press)
        assert not view.updateRegistrationDrag(1., 1.)
        view.endInteraction(0., 0., True, 1., 1.)
    np.testing.assert_array_equal(tab._target_mpr_state.frame.center_patient, before)
    assert requests[-1] is pending
    if change != "pressed":
        deliver()
    geometry = view._plane_geometry
    view.selectMeasurementAt(True, 1., 1., .1, .1)
    expected = geometry.image_point_to_patient(column=1., row=1.)
    np.testing.assert_allclose(tab._target_mpr_state.frame.center_patient, expected)


@pytest.mark.parametrize("fail", [True, False])
def test_capture_waits_for_the_registered_image_or_rollback(delayed_fusion, fail):
    ws, tab, views, export, requests, deliver = delayed_fusion
    permission = []
    export.changed.connect(lambda: permission.append(export.canExportPng))
    tab.setRegistrationActive(True)
    tab.setRegistrationParameter(0, .5)
    assert not export.canExportPng and False in permission
    deliver()
    assert views["mip"]._mip_result.preview
    assert not export.canExportPng
    assert not any(getattr(v, "exportReady", True) for v in views.values())
    tab.setRegistrationActive(False)
    assert not requests[-1].preview and not export.canExportPng
    if fail:
        ws.handleRenderFailure(RenderFailure(request_id=requests[-1].request_id,
            viewport_id=requests[-1].viewport_id, error=ValueError("refinement failed")))
    else:
        deliver()
    assert not views["mip"]._mip_result.preview
    assert tab.matrix[0, 3] == (0. if fail else .5)
    assert not tab._slice_playback_busy(ws.activeViewport)
    assert export.canExportPng and permission[-1]


@pytest.mark.parametrize("modality", ["CT", "PT"])
def test_failed_grid_refresh_cannot_save_previous_registration(delayed_fusion, tmp_path, modality):
    import json
    import pydicom
    from pydicom.uid import generate_uid
    from voxplane.core.dicom_scanner import _read_instance, _build_series_record

    ws, tab, views, export, requests, deliver = delayed_fusion
    old = tab.ct_series if modality == "CT" else tab.pet_series
    key = "ctGeometry" if modality == "CT" else "petGeometry"
    geometry = tab._document()[key]
    ds = pydicom.dcmread(old.instances[-1].path)
    ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = generate_uid()
    ds.ImagePositionPatient = [0, 0, 6]
    ds.InstanceNumber = 4
    if modality == "PT":
        ds.AcquisitionDateTime = "20240101133000"
    path = tmp_path / f"{modality}-3.dcm"
    ds.save_as(path, enforce_file_format=True)
    new = _build_series_record([*old.instances, _read_instance(path)])
    apply = ws.prepare_series_refresh([(old, new)])
    before = len(requests)
    ws._series_catalog.update(DicomFolderScanSnapshot(tmp_path, 4, 4, 0, [new]))
    apply()
    assert len(requests) == before + 1 and not tab.outputReady
    ws.handleRenderFailure(RenderFailure(request_id=requests[-1].request_id,
        viewport_id=requests[-1].viewport_id, error=ValueError("refresh failed")))
    target = tmp_path / "previous.json"
    target.write_bytes(b"existing")
    tab.save_registration_to(target)
    assert target.read_bytes() == b"existing"
    assert not tab.outputReady and not export.canExportPng
    assert not views["fusion"]._measurement_context(2., 1., kind=MeasurementKind.LENGTH)
    tab.retry_initial_load()
    deliver()
    assert tab.outputReady and export.canExportPng
    tab.save_registration_to(target)
    assert json.loads(target.read_bytes())[key] != geometry


def test_pending_fusion_plane_has_no_measurement_target(delayed_fusion):
    _, tab, views, _, _, deliver = delayed_fusion
    pane = views["fusion"]
    assert pane._measurement_context(2., 1., kind=MeasurementKind.LENGTH)
    tab.setPlane("coronal")
    assert pane._measurement_context(2., 1., kind=MeasurementKind.LENGTH) is None
    deliver()
    context = pane._measurement_context(2., 1., kind=MeasurementKind.LENGTH)
    assert context and context.geometry == pane._frame_meta.geometry
    assert pane.viewportType == "coronal"


def test_pending_fusion_rejects_text_bound_to_the_previous_plane(delayed_fusion):
    _, tab, views, _, _, deliver = delayed_fusion
    text = views["fusion"].textAnnotationController
    text.setAnnotationText("Note")
    tab.setPlane("coronal")
    text.addAnnotation(0, 0, 2, 1)
    assert not text._annotations and not text.beginAnnotation(0, 0)
    deliver()
    text.addAnnotation(0, 0, 2, 1)
    assert len(text.annotationItems) == 1


@pytest.mark.parametrize("modality", ["ct", "pet"])
def test_registration_save_cannot_outlive_either_source(delayed_fusion, tmp_path, monkeypatch, modality):
    from test_save_scope import replace_source_files
    from voxplane.i18n.widgets import QFileDialog
    ws, tab, _, _, _, _ = delayed_fusion
    source = tab.ct_series if modality == "ct" else tab.pet_series
    target = tmp_path / "original.json"
    target.write_bytes(b"existing")

    def choose(*args):
        replace_source_files(ws._series_catalog, source.series_instance_uid, tmp_path)
        return str(target), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    tab.saveRegistration()
    assert target.read_bytes() == b"existing"


def test_pending_registration_cannot_replace_a_saved_transform(delayed_fusion, tmp_path, monkeypatch):
    from voxplane.i18n.widgets import QFileDialog
    import json
    _, tab, _, _, _, deliver = delayed_fusion
    target = tmp_path / "existing.json"
    target.write_bytes(b"unchanged")
    matrix = np.eye(4)
    matrix[0, 3] = .25
    tab.set_registration(matrix.copy())
    tab.save_registration_to(target)
    assert target.read_bytes() == b"unchanged"
    deliver()

    def choose(*args):
        matrix[0, 3] = 1.75
        tab.set_registration(matrix.copy())
        deliver()
        return str(target), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    tab.saveRegistration()
    assert target.read_bytes() == b"unchanged"
    fresh = tmp_path / "new.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(fresh), ""))
    tab.saveRegistration()
    assert json.loads(fresh.read_text(encoding="utf-8")) == json.loads(json.dumps(tab._document()))


def open_pair(app, paired_series, monkeypatch, ct_depth, pet_depth, fusion=True):
    _, ct, pet = paired_series
    scan = DicomFolderScanSnapshot(ct.first_file.parent, 6, 6, 0, [ct, pet])
    app._series_catalog.update(scan)
    app.panelController._update_series_record(scan)
    volumes = {}
    for record, depth, value in ((ct, ct_depth, 1536.), (pet, pet_depth, 11.)):
        base = app._volume_manager.get_or_build(record)
        data = np.zeros((depth, 9, 13), dtype=np.float32)
        data[depth//2, 4, 6] = value
        g = replace(base.geometry, slice_count=depth, rows=9, columns=13, origin_patient=(21., -50., -2300.),
                    row_spacing=.625, column_spacing=.875, slice_spacing=.75*(ct_depth-1)/(depth-1))
        volumes[record.series_instance_uid] = replace(base, modality_pixels=data, geometry=g,
            source_pixels=None, suv_pixels=None, fingerprint=base.fingerprint+'-long')
    monkeypatch.setattr(app._volume_manager, "get_or_build", lambda record: volumes[record.series_instance_uid])
    ws = app.workspaceController
    if fusion:
        ws.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
    else:
        ws.createTab(pet.series_instance_uid, "PET MPR", "mpr")
    tab = ws.activeTab
    wait_until(lambda: tab.ready)
    if fusion:
        tab.setPlane("coronal")
        wait_until(lambda: tab.ready and tab._last_result.request.plane.value == "coronal")
    return tab, {v.viewportRole: v for v in tab.viewports_by_id.values()}


def banner(window, view):
    canvas = find(window, "imageViewport-" + view.viewportId)
    text, = [i for i in descendants(canvas) if i.objectName() == "viewportQuantificationNotice"]
    return text


@pytest.mark.parametrize("fusion", [True, False])
def test_pet_mip_keeps_a_single_hot_slice_and_locates_it(scene, paired_series, monkeypatch, fusion):
    window, app, warnings = scene
    tab, views = open_pair(app, paired_series, monkeypatch, 3600, 3600, fusion)
    for role in (("ct", "pet", "fusion", "mip") if fusion else ("coronal", "sagittal")):
        view = views[role]
        width = 9 if role == "sagittal" else 13
        assert view._modality_pixel.shape == (3600, width)
        assert view._modality_pixel[1799, width//2] == (1536. if role == "ct" else 11.)
        assert np.count_nonzero(view._modality_pixel) == 1
        assert not view.samplingReduced and not banner(window, view).isVisible()
    if fusion:
        mip = views["mip"]
        expected = (26.25, -47.5, -950.)
        np.testing.assert_allclose(mip._mip_result.peak_positions[1799, 6], expected)
        mip.selectMeasurementAt(True, 6., 1799., 0., 0., 1., 1.)
        wait_until(lambda: np.allclose(tab._last_result.state.frame.center_patient, expected, atol=1e-5, rtol=0))
    assert not warnings


@pytest.mark.parametrize("pet_depth", [4097, 257])
def test_reduced_pet_mip_and_ct_layer_are_identified_even_with_corners_hidden(
        scene, paired_series, monkeypatch, pet_depth):
    window, app, warnings = scene
    tab, views = open_pair(app, paired_series, monkeypatch, 4097, pet_depth)
    mip, fused = views["mip"], views["fusion"]
    assert mip._modality_pixel.shape == (min(4096, pet_depth), 13)
    assert views["ct"].samplingReduced and fused.samplingReduced
    assert mip.samplingReduced is (pet_depth > 4096)
    for role in ("ct", "pet", "mip", "fusion"):
        views[role].setViewportSetting("window-annotations", False)
    info = banner(window, mip)
    for lang, phrase in [("zh-CN", "降采样"), ("en-US", "Downsampled"), ("pt-BR", "resolução reduzida")]:
        app.languageController.selectLanguage(lang)
        wait_until(lambda: phrase in banner(window, fused).property("text"))
        assert "MPR" in banner(window, fused).property("text")
        if pet_depth > 4096:
            wait_until(lambda: info.isVisible() and phrase in info.property("text"))
            assert "MIP" in info.property("text")
        else:
            assert not info.isVisible()
        QTest.qWait(10)
    tab.setPlane("axial")
    wait_until(lambda: tab.ready and not fused.samplingReduced and not views["ct"].samplingReduced)
    assert not banner(window, fused).isVisible()
    assert not warnings
