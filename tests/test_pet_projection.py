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


@pytest.mark.parametrize("case,expected", [
    ("missing", "pet.registrationReadFailed"),
    ("write", "pet.registrationSaveFailed"),
    ("json", "pet.registrationInvalid"),
    ("matrix", "pet.registrationInvalid"),
    ("pivot", "pet.registrationInvalid"),
    ("source", "output.protectSource"),
    ("mismatch", "text.0266"),
    ("rigid", "text.0263"),
])
def test_registration_failures_keep_private_paths_out_of_warning(
        delayed_fusion, tmp_path, monkeypatch, case, expected):
    import json
    from unittest.mock import Mock

    _, tab, _, export, requests, _ = delayed_fusion
    private = "PRIVATE-PATIENT-ID"
    path = tmp_path / (private + ".json")
    before, request = tab._document(), requests[-1]
    if case == "write":
        file = Mock()
        file.open.return_value = False
        file.errorString.return_value = str(path)
        monkeypatch.setattr("voxplane.ui.controller.tab.pet_workspace_controller.QSaveFile", lambda _: file)
        tab.save_registration_to(path)
        assert not path.exists()
    elif case == "source":
        source = tab.ct_series.instances[0].path
        original = source.read_bytes()
        tab.save_registration_to(source)
        assert source.read_bytes() == original
    else:
        if case == "json":
            path.write_text("{" + private, encoding="utf-8")
        elif case != "missing":
            document = tab._document()
            if case == "pivot":
                document["pivot"][0] = private
            elif case == "matrix":
                document["matrix"][1][0] = private
            elif case == "mismatch":
                document["ctGeometry"] = private
            elif case == "rigid":
                document["matrix"][1][1] = -1
            path.write_text(json.dumps(document), encoding="utf-8")
        tab.load_registration_from(path)
    assert tab.warning and private not in tab.warning and str(tmp_path) not in tab.warning
    assert getattr(tab._error, "key", None) == expected
    if case == "mismatch":
        assert "ctGeometry" in tab.warning
    assert tab._document() == before and requests[-1] is request and export.canExportPng


def test_pet_initial_failure_keeps_private_source_out_of_opening_and_retry(qt_app, paired_series):
    from voxplane.i18n import message

    catalog, ct, pet = paired_series
    ws = WorkspaceController(catalog, DicomImageProvider())
    requests = []
    ws.renderRequested.connect(requests.append)
    try:
        ws.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
        request = requests[-1]
        ws.handleRenderFailure(RenderFailure(request_id=request.request_id, viewport_id=request.viewport_id,
                                             error=ValueError("Inconsistent PixelSpacing: path=PRIVATE.dcm")))
        assert ws.activeLoadState.status == "error"
        assert ws.activeLoadState.errorMessage == ws.activeTab.warning == message("pet.renderFailed")
        ws.retryActiveTab()
        assert requests[-1] is not request
        ws.handleRenderResult(PetReconstructor(catalog, VolumeManager()).render(requests[-1]))
        assert ws.activeLoadState.status == "ready" and ws.activeTab.outputReady
        assert not ws.activeLoadState.errorMessage and not ws.activeTab.warning
    finally:
        ws.shutdown()


def test_pet_refinement_failure_keeps_diagnostic_without_raw_source(delayed_fusion):
    from voxplane.i18n import message

    ws, tab, views, export, requests, deliver = delayed_fusion
    matrix = np.eye(4)
    matrix[0, 3] = 100.
    tab.set_registration(matrix)
    deliver()
    assert message("text.0149") in tab.warning  # No CT/PET overlap on this plane.
    for failure, key in ((ValueError("path=PRIVATE-PATIENT-ID.dcm"), "pet.renderFailed"),
                         (ValueError(message("text.0263")), "text.0263")):
        tab.request_render()
        request = requests[-1]
        ws.handleRenderFailure(RenderFailure(request_id=request.request_id, viewport_id=request.viewport_id,
                                             error=failure))
        assert export.canExportPng and tab.outputReady
        assert message("text.0149") in tab.warning and message(key) in tab.warning
        assert "PRIVATE-PATIENT-ID" not in tab.warning
        assert all(view.errorMessage == message(key) for view in views.values())


@pytest.mark.parametrize("modality", ["CT", "PT"])
@pytest.mark.parametrize("action", ["save", "read", "dialog", "render", "missing"])
def test_registration_cannot_overwrite_after_source_change(
        delayed_fusion, tmp_path, monkeypatch, modality, action):
    from voxplane.i18n import message

    ws, tab, views, export, requests, deliver = delayed_fusion
    path = tmp_path / "registration.json"
    tab.save_registration_to(path)
    assert path.is_file() and not tab.warning
    source = (tab.ct_series if modality == "CT" else tab.pet_series).instances[1].path
    assert source.parent == tmp_path
    target = tmp_path / "existing.json"
    target.write_bytes(b"keep")
    ws.createFusionVolumeTab(tab)
    linked = ws.activeViewport
    ws.activateTabId(tab.tab_config.tab_id)
    assert linked.scene is not None

    def change_file(*args):
        with source.open("ab") as stream:
            stream.write(b"\x00\x00")
        return str(target), "JSON"

    if action == "dialog":
        monkeypatch.setattr("voxplane.ui.controller.tab.pet_workspace_controller.QFileDialog.getSaveFileName",
                            change_file)
        tab.saveRegistration()
    elif action in ("render", "missing"):
        tab.request_render()
        request = requests[-1]
        error = FileNotFoundError("PRIVATE") if action == "missing" else ValueError(message("results.changedSource"))
        ws.handleRenderFailure(RenderFailure(request_id=request.request_id, viewport_id=request.viewport_id,
                                             error=error))
    else:
        change_file()
        if action == "read":
            tab.load_registration_from(path)
        else:
            tab.save_registration_to(target)
    assert not tab.ready and not tab.outputReady and not export.canExportPng
    assert linked.scene is None and not linked.exportReady
    assert all(view.loadState == "error" and not view.imageSource for view in views.values())
    assert message("viewer.sourceUnavailable" if action == "missing" else "results.changedSource") in tab.warning
    tab.save_registration_to(target)
    assert target.read_bytes() == b"keep"
    if action in ("render", "missing"):
        tab.retryReconstruction()
        deliver()
        assert tab.ready and tab.outputReady and export.canExportPng and linked.scene is not None


@pytest.mark.parametrize("role", ["ct", "pet", "fusion", "mip"])
def test_linked_cursor_waits_for_the_committed_plane(delayed_fusion, role):
    _, tab, views, _, _, deliver = delayed_fusion
    view = views[role]
    cursor = view.cursorController
    view.updateCursorPosition(1, 1, 2, 1, 2, 1, True, .1, .1)
    assert cursor.cursorInfo["inside"]
    if role == "fusion":
        assert view.secondaryCursorText
    tab.setPlane("coronal")
    assert not tab.outputReady
    if role == "fusion":
        assert not view.secondaryCursorText
    assert not cursor.cursorInfo["inside"]
    view.updateCursorPosition(1, 1, 2, 1, 2, 1, True, .1, .1)
    assert not cursor.cursorInfo["inside"]
    deliver()
    view.updateCursorPosition(1, 1, 2, 1, 2, 1, True, .1, .1)
    assert cursor.cursorInfo["inside"]
    if role == "fusion":
        assert view.secondaryCursorText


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


def _extend_series(old, tmp_path):
    import pydicom
    from pydicom.uid import generate_uid
    from voxplane.core.dicom_scanner import _read_instance, _build_series_record

    modality = old.modality
    ds = pydicom.dcmread(old.instances[-1].path)
    ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = generate_uid()
    ds.ImagePositionPatient = [0, 0, 6]
    ds.InstanceNumber = 4
    if modality == "PT":
        ds.AcquisitionDateTime = "20240101133000"
    path = tmp_path / f"{modality}-3.dcm"
    ds.save_as(path, enforce_file_format=True)
    return _build_series_record([*old.instances, _read_instance(path)])


@pytest.mark.parametrize("modality", ["CT", "PT"])
def test_reset_in_flight_cannot_discard_registration_on_supplement(delayed_fusion, tmp_path, modality):
    ws, tab, _, export, requests, deliver = delayed_fusion
    matrix = np.eye(4)
    matrix[0, 3] = .5
    tab.set_registration(matrix)
    deliver()
    # A restored registration starts with an empty undo stack.
    tab.historyController.reset()
    assert not tab.historyController.canUndo and not tab.historyController.canRedo
    before = tab._document()
    old = tab.ct_series if modality == "CT" else tab.pet_series
    new = _extend_series(old, tmp_path)
    tab.resetRegistration()
    pending = requests[-1]
    assert tab.registration_pending and not export.canExportPng
    with pytest.raises(ValueError):
        ws.prepare_series_refresh([(old, new)])
    assert requests[-1] is pending
    ws.handleRenderFailure(RenderFailure(request_id=pending.request_id,
        viewport_id=pending.viewport_id, error=ValueError("reset failed")))
    assert tab.outputReady and export.canExportPng
    assert tab._document() == before


@pytest.mark.parametrize("modality", ["CT", "PT"])
def test_failed_grid_refresh_cannot_save_previous_registration(delayed_fusion, tmp_path, modality):
    import json

    ws, tab, views, export, requests, deliver = delayed_fusion
    old = tab.ct_series if modality == "CT" else tab.pet_series
    key = "ctGeometry" if modality == "CT" else "petGeometry"
    geometry = tab._document()[key]
    new = _extend_series(old, tmp_path)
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
    tab.setPlane("coronal")
    deliver()
    # The same patient-space extent must be available after a retry as on a
    # fresh open. CT sets the fusion plane grid, PT sets the MIP support.
    expected = 4 if modality == "CT" else 3
    assert tab._last_result.state.view_grids.coronal.rows == expected
    assert tab.outputReady and export.canExportPng
    for role in ("ct", "pet", "fusion"):
        pane = views[role]
        assert pane.viewportType == "coronal"
        assert pane._modality_pixel.shape[0] == expected, role
    assert views["mip"]._mip_result.modality_pixel.shape[0] == (4 if modality == "PT" else 3)
    if modality == "CT":
        np.testing.assert_allclose(views["ct"]._plane_geometry.image_origin_patient[2], 6.)


@pytest.mark.parametrize("modality", ["CT", "PT"])
@pytest.mark.parametrize("retry_at", ["volume", "source", "close"])
def test_fusion_volume_cannot_reuse_a_superseded_grid(delayed_fusion, tmp_path, modality, retry_at):
    from voxplane.ui.workspace_snapshot import tab_snapshot

    ws, source, _, export, requests, deliver = delayed_fusion
    source.openVolumeView()
    volume_tab, view = ws.activeTab, ws.activeViewport
    view.setPetOpacity(.45)
    assert view.scene is source._last_result and view.loadState == "ready"
    old = source.ct_series if modality == "CT" else source.pet_series
    new = _extend_series(old, tmp_path)
    # Invalidate the grid even if a palette change has already made the
    # linked source busy. Same-grid display requests may keep the old 3D.
    source.setOpacity(.6)
    pending = requests[-1]
    assert not source.outputReady and view.scene is source._last_result
    apply = ws.prepare_series_refresh([(old, new)])
    ws._series_catalog.update(DicomFolderScanSnapshot(tmp_path, 4, 4, 0, [new]))
    apply()
    assert view.loadState == ws.activeLoadState.status == "loading"
    assert view.scene is None and view.volume is None
    with pytest.raises(ValueError):
        tab_snapshot(volume_tab)
    failed = requests[-1]
    ws.handleRenderFailure(RenderFailure(request_id=failed.request_id, viewport_id=failed.viewport_id,
                                         error=OSError("private-source")))
    assert view.loadState == ws.activeLoadState.status == "error"
    assert view.canRetryFusion and not export.canExportPng and "private-source" not in view.errorMessage
    with pytest.raises(ValueError):
        tab_snapshot(volume_tab)
    if retry_at == "close":
        ws._close_tab(source.tab_config.tab_id)
        assert view.scene is None and not view.canRetryFusion
        assert ws.activeLoadState.status == "error" and ws.closeTab(ws.activeTabId)
        return
    before = len(requests)
    if retry_at == "volume":
        ws.retryActiveTab()
    else:
        source.retryReconstruction()
    assert len(requests) == before + 1 and ws.activeLoadState.status == "loading"
    ws.handleRenderFailure(RenderFailure(request_id=pending.request_id, viewport_id=pending.viewport_id,
                                         error=OSError("stale")))
    assert view.loadState == "loading" and view.scene is None
    deliver()
    assert source.outputReady and view.scene is source._last_result
    assert view.loadState == ws.activeLoadState.status == "ready"
    assert not view.canRetryFusion and view.petOpacity == .45
    current = view.scene.ct_volume if modality == "CT" else view.scene.pet_volume
    assert current.geometry.slice_count == 4
    assert "fusionSource" in tab_snapshot(volume_tab)


def test_plane_change_cancels_only_the_incomplete_fusion_measurement(delayed_fusion):
    _, tab, views, _, _, deliver = delayed_fusion
    view = views["fusion"]
    tab.toolController.selectInteraction("measure:length")
    measure = view.measurementController
    for x, y in ((0, 0), (3, 2), (1, 2)):
        assert view.placeFixedPoint(True, x, y, .01, .01, x, y)
    assert measure.has_active_transaction and len(measure.measurementItems) == 1
    original = measure.measurementItems[0]["measurementId"]
    tab.setPlane("coronal")
    assert not measure.has_active_transaction and not tab.outputReady
    deliver()
    assert not measure.measurementItems
    tab.setPlane("axial")
    deliver()
    assert [r["measurementId"] for r in measure.measurementItems] == [original]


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


def test_failed_registration_import_restores_rotation_center_as_well_as_image(delayed_fusion, tmp_path):
    import json

    from voxplane.core.pet_fusion import registration_from_parameters
    ws, tab, _, _, requests, deliver = delayed_fusion
    tab.setRegistrationActive(True)
    matrix = registration_from_parameters([1., 2., 3.], [0., 0., 25.], tab.pivot)
    tab.set_registration(matrix)
    deliver()
    before = tab._document()
    parameters = tab.registrationParameters
    path = tmp_path / "different-center.json"
    changed = dict(before, pivot=[80., 90., 0.], matrix=np.eye(4).tolist())
    path.write_text(json.dumps(changed), encoding="utf-8")
    tab.load_registration_from(path)
    assert tab.pivot.tolist() == changed["pivot"] and not tab.outputReady
    ws.handleRenderFailure(RenderFailure(request_id=requests[-1].request_id,
        viewport_id=requests[-1].viewport_id, error=ValueError("registration failed")))
    assert tab.outputReady
    np.testing.assert_allclose(tab.registrationParameters, parameters)
    assert tab._document() == before
    tab.load_registration_from(path)
    deliver()
    assert tab._document() == changed


@pytest.mark.parametrize("finish", ["failure", "success"])
def test_registration_snapshot_waits_for_render_without_losing_a_committed_edit(delayed_fusion, finish):
    from voxplane.ui.workspace_snapshot import tab_snapshot

    ws, tab, _, _, requests, deliver = delayed_fusion
    history = tab.historyController
    matrix = np.eye(4)
    matrix[0, 3] = .5
    tab.set_registration(matrix.copy())
    deliver()
    assert history.capture()
    previous = history._current
    matrix[0, 3] = 1.25
    tab.set_registration(matrix)
    assert not history.capture() and history._current == previous
    with pytest.raises(ValueError):
        tab_snapshot(tab)
    if finish == "failure":
        ws.handleRenderFailure(RenderFailure(request_id=requests[-1].request_id,
            viewport_id=requests[-1].viewport_id, error=ValueError("failed")))
    else:
        deliver()
    assert tab.outputReady and history.capture()
    assert (history._current == previous) == (finish == "failure")
    saved = tab_snapshot(tab)["edits"]["registration"]["matrix"]
    assert saved[0, 3] == (.5 if finish == "failure" else 1.25)
    assert ws.closeTab(tab.tab_config.tab_id)


def test_registration_preview_cannot_enter_closed_tab_storage(delayed_fusion):
    ws, tab, _, _, _, deliver = delayed_fusion
    matrix = np.eye(4)
    matrix[1, 3] = .5
    tab.set_registration(matrix, preview=True)
    deliver()
    key = tab.tab_config.tab_id
    assert not ws.closeTab(key)
    assert ws.activeTab is tab and not ws._closed_tab_snapshots
    tab.finishRegistrationPreview()
    deliver()
    assert ws.closeTab(key) and key in ws._closed_tab_snapshots


def test_workspace_file_keeps_accepted_transform_until_next_registration_succeeds(
        qt_app, paired_series, tmp_path):
    from PySide6.QtCore import QSignalBlocker

    from voxplane.core.workspace_document import read_document
    from voxplane.ui.app_controller import AppController

    _, ct, pet = paired_series
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        snapshot = DicomFolderScanSnapshot(tmp_path, 6, 6, 0, [ct, pet])
        app.panelController.update_series_session(snapshot)
        app.panelController._update_series_record(snapshot)
        ws = app.workspaceController
        ws.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
        tab = ws.activeTab
        wait_until(lambda: tab.outputReady)
        doc = app.workspaceDocumentController
        target = tmp_path / "reviewed.voxworkspace"
        assert doc.save_to(target)
        wait_until(lambda: not doc.busy)
        original = target.read_bytes()
        matrix = np.eye(4)
        matrix[0, 3] = 1.25
        with QSignalBlocker(tab):
            tab.set_registration(matrix)
        request = tab._requested
        attempted = doc.save_to(target)
        wait_until(lambda: not doc.busy)
        assert target.read_bytes() == original and not attempted and doc.isError
        ws.handleRenderFailure(RenderFailure(request_id=request.request_id,
            viewport_id=request.viewport_id, error=ValueError("failed")))
        assert tab.outputReady
        tab.set_registration(matrix)
        wait_until(lambda: tab.outputReady)
        assert doc.save_to(target)
        wait_until(lambda: not doc.busy)
        assert not doc.isError and target.read_bytes() != original
        saved, = read_document(target)["tabs"]
        np.testing.assert_array_equal(saved["edits"]["registration"]["matrix"], matrix)
    finally:
        app.shutdown()


def test_registration_import_ignores_a_tab_closed_in_the_dialog(delayed_fusion, tmp_path, monkeypatch):
    import json

    from voxplane.i18n.widgets import QFileDialog
    ws, tab, _, _, _, _ = delayed_fusion
    before = tab.pivot.copy()
    path = tmp_path / "different-center.json"
    path.write_text(json.dumps(dict(tab._document(), pivot=[50., 60., 0.])), encoding="utf-8")

    def choose(*args):
        ws.closeTab(tab.tab_config.tab_id)
        assert tab._closed
        return str(path), ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", choose)
    tab.loadRegistration()
    np.testing.assert_array_equal(tab.pivot, before)


@pytest.mark.parametrize("change", ["ct", "pet", "pending", "complete", "none"])
def test_registration_import_requires_the_reviewed_sources_and_render(
        delayed_fusion, tmp_path, monkeypatch, change):
    import json

    from test_save_scope import replace_source_files

    from voxplane.i18n.widgets import QFileDialog
    ws, tab, _, _, requests, deliver = delayed_fusion
    path = tmp_path / "registration.json"
    matrix = np.eye(4)
    matrix[2, 3] = 2.
    path.write_text(json.dumps(dict(tab._document(), matrix=matrix.tolist())), encoding="utf-8")
    expected = requests[-1]

    def choose(*args):
        nonlocal expected
        if change in ("ct", "pet"):
            source = tab.ct_series if change == "ct" else tab.pet_series
            replace_source_files(ws._series_catalog, source.series_instance_uid, tmp_path)
        elif change in ("pending", "complete"):
            tab.setPlane("coronal")
            expected = requests[-1]
            if change == "complete":
                deliver()
        return str(path), ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", choose)
    tab.loadRegistration()
    if change == "none":
        assert requests[-1] is not expected
        deliver()
        np.testing.assert_array_equal(tab.matrix, matrix)
    else:
        assert requests[-1] is expected and tab._error
        np.testing.assert_array_equal(tab.matrix, np.eye(4))


@pytest.mark.parametrize("bad", ["pivot", "matrix"])
def test_invalid_workspace_registration_never_reaches_live_views(delayed_fusion, bad):
    from voxplane.ui.workspace_snapshot import apply_edits, editable_state
    _, tab, _, _, requests, _ = delayed_fusion
    request = requests[-1]
    before = tab._document()
    state = editable_state(tab)
    if bad == "pivot":
        state["registration"]["pivot"][0] = np.nan
    else:
        state["registration"]["matrix"][0, 0] = 2.
    with pytest.raises(ValueError):
        apply_edits(tab, state)
    assert tab._document() == before and requests[-1] is request


@pytest.mark.parametrize("bad", ["scale", "shape"])
def test_reject_invalid_detached_registration_before_updating_scene(delayed_fusion, bad):
    from voxplane.ui.workspace_snapshot import apply_fusion_source
    _, tab, _, _, requests, _ = delayed_fusion
    request = requests[-1]
    before = tab._document()
    invalid = np.diag([2., 1., 1., 1.]) if bad == "scale" else np.eye(4).ravel()
    state = {"matrix": invalid, "mpr": tab._target_mpr_state, "plane": tab._plane,
                 "ctWindow": tab._ct_window, "ctInverted": True, "opacity": .3, "petColor": tab._pet_color,
                 "fusionColor": tab._fusion_color, "petMeta": tab.pet_display.target.meta,
                 "petUpper": tab.pet_display.target.upper}
    original_opacity = tab._opacity
    with pytest.raises(ValueError):
        apply_fusion_source(tab, state)
    assert tab._document() == before and requests[-1] is request and tab._opacity == original_opacity


@pytest.mark.parametrize("bad", ["pivot", "matrix"])
def test_unrepresentable_json_registration_is_reported_without_partial_state(delayed_fusion, tmp_path, bad):
    import json
    _, tab, _, _, requests, _ = delayed_fusion
    request = requests[-1]
    before = tab._document()
    doc = tab._document()
    if bad == "pivot":
        doc["pivot"][0] = 10 ** 400
    else:
        doc["matrix"][0][3] = 10 ** 400
    path = tmp_path / "extreme.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    tab.load_registration_from(path)
    assert tab._error and tab._document() == before and requests[-1] is request


@pytest.mark.parametrize("name, saved", [("align", "align.json"), ("align.2", "align.2.json"),
                                          ("align.json", "align.json"), ("align.JSON", "align.JSON")])
def test_registration_picker_round_trip_and_legacy_name(delayed_fusion, tmp_path, monkeypatch, name, saved):
    import json
    from voxplane.i18n.messages import localize
    from voxplane.i18n.widgets import QFileDialog

    _, tab, _, _, _, deliver = delayed_fusion
    matrix = np.eye(4)
    matrix[0, 3] = 1.25
    tab.set_registration(matrix)
    deliver()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / name), ""))
    tab.saveRegistration()
    path = tmp_path / saved
    assert not tab._error and path.is_file()
    assert json.loads(path.read_text(encoding="utf-8")) == tab._document()
    legacy = path.rename(tmp_path / ("old.2" if "." in name else "old"))
    if name == "align.2":
        legacy.write_text(legacy.read_text(encoding="utf-8"), encoding="utf-8-sig")
    tab.set_registration(np.eye(4))
    deliver()

    def choose(parent, title, initial, filters):
        json_filter, other_filter = localize(filters).split(";;")
        assert "(*.json)" in json_filter and "(*)" in other_filter
        return str(legacy), other_filter

    monkeypatch.setattr(QFileDialog, "getOpenFileName", choose)
    tab.loadRegistration()
    deliver()
    assert not tab._error and tab.outputReady
    np.testing.assert_allclose(tab.matrix, matrix)


@pytest.mark.parametrize("action", ["replace", "decline", "render"])
def test_registration_rechecks_preview_after_filename_confirmation(delayed_fusion, tmp_path, monkeypatch, action):
    import json
    from voxplane.i18n.widgets import QFileDialog, QMessageBox

    _, tab, _, _, _, deliver = delayed_fusion
    selected = tmp_path / "test.2"
    final = tmp_path / "test.2.json"
    final.write_bytes(b"old")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(selected), ""))
    prompts = []

    def answer(box):
        prompts.append(box.text())
        if action == "render":
            matrix = np.eye(4)
            matrix[0, 3] = 1.25
            tab.set_registration(matrix)
            deliver()
        return int(QMessageBox.No if action == "decline" else QMessageBox.Yes)

    monkeypatch.setattr(QMessageBox, "exec", answer)
    tab.saveRegistration()
    assert len(prompts) == 1 and str(final) in prompts[0] and not selected.exists()
    if action == "replace":
        assert json.loads(final.read_bytes()) == tab._document() and not tab._error
    else:
        assert final.read_bytes() == b"old"
        assert bool(tab._error) == (action == "render")


@pytest.mark.parametrize("case", ["conflicting", "large"])
def test_invalid_registration_file_keeps_render_and_current_matrix(delayed_fusion, tmp_path, case):
    import json

    _, tab, _, _, requests, _ = delayed_fusion
    before, committed = tab._document(), requests[-1]
    path = tmp_path / "PRIVATE-REGISTRATION"
    matrix = np.eye(4)
    matrix[0, 3] = 2
    payload = json.dumps(dict(before, matrix=matrix.tolist()))
    if case == "conflicting":
        payload = '{"matrix": ' + json.dumps(before["matrix"]) + ', ' + payload[1:]
    else:
        payload += " " * (1024 * 1024)
    path.write_text(payload, encoding="utf-8")
    tab.load_registration_from(path)
    assert tab._error and path.name not in tab.warning
    assert tab._error.key == ("pet.registrationInvalid" if case == "conflicting" else "pet.registrationTooLarge")
    assert tab.outputReady and requests[-1] is committed and tab._document() == before


@pytest.mark.parametrize("change", ["relocated", "patient", "ct-instance", "pet-pixels"])
def test_reopen_registration_on_independently_scanned_pair(delayed_fusion, tmp_path, change):
    import json
    import pydicom
    from test_pet_2d import _write_dataset
    from voxplane.application.series_catalog import SeriesCatalog
    from voxplane.core.dicom_scanner import _read_instance, _build_series_record

    _, tab, _, _, _, deliver = delayed_fusion
    movement = np.eye(4)
    movement[:3, 3] = [1.25, -0.75, 2.]
    tab.set_registration(movement)
    deliver()
    path = tmp_path / "alignment.json"
    tab.save_registration_to(path)
    document = json.loads(path.read_bytes())
    assert document["version"] == 2 and document["matrix"] == movement.tolist()
    # Use different paths and a fresh catalog, renderer and workspace. Reusing
    # both series and frame-of-reference UIDs must not bypass source checks.
    records = []
    for series in (tab.ct_series, tab.pet_series):
        frames = []
        for i, instance in enumerate(series.instances):
            ds = pydicom.dcmread(instance.path)
            if change == "patient":
                ds.PatientID = "OTHER-PRIVATE"
            if change == "ct-instance" and ds.Modality == "CT" and i == 1:
                ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = pydicom.uid.generate_uid()
            if change == "pet-pixels" and ds.Modality == "PT" and i == 1:
                ds.PixelData = np.flip(ds.pixel_array, axis=0).tobytes()
            frames.append(_read_instance(_write_dataset(ds, tmp_path / f"new-{ds.Modality}-{2-i}.dcm")))
        records.append(_build_series_record(frames))
    catalog = SeriesCatalog()
    catalog.update(DicomFolderScanSnapshot(tmp_path, 6, 6, 0, records))
    ws = WorkspaceController(catalog, DicomImageProvider())
    requests = []
    ws.renderRequested.connect(requests.append)
    renderer = PetReconstructor(catalog, VolumeManager())
    try:
        ws.createFusionTab(*(s.series_instance_uid for s in records))
        first = requests[-1]
        ws.handleRenderResult(renderer.render(first))
        new = ws.activeTab
        new.load_registration_from(path)
        if change == "relocated":
            assert requests[-1] is not first
            ws.handleRenderResult(renderer.render(requests[-1]))
            assert not new.warning
            np.testing.assert_array_equal(new.matrix, movement)
        else:
            assert new._error.key == "pet.registrationSourceMismatch"
            assert requests[-1] is first and "OTHER-PRIVATE" not in new.warning
            np.testing.assert_array_equal(new.matrix, np.eye(4))
        assert new.outputReady
    finally:
        ws.shutdown()


@pytest.mark.parametrize("answer", ["yes", "no", "changed", "replaced", "mixed"])
def test_geometry_only_registration_needs_review(delayed_fusion, tmp_path, monkeypatch, answer):
    import json
    from voxplane.i18n.widgets import QFileDialog, QMessageBox

    _, tab, _, _, requests, deliver = delayed_fusion
    checked = tab._document()
    assert checked["version"] == 2
    old = {k: v for k, v in checked.items() if k not in ("ctSource", "petSource")}
    old["version"] = 1
    old["matrix"][0][3] = 1.25
    if answer == "mixed":
        old["petSource"] = checked["petSource"]
    path = tmp_path / "PRIVATE-OLD"
    path.write_text(json.dumps(old), encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(path), ""))
    prompts = []
    previous = requests[-1]

    def confirm(box):
        assert box.defaultButton() == box.button(QMessageBox.No)
        prompts.append(box.text())
        if answer == "changed":
            tab.request_render()
            deliver()
        if answer == "replaced":
            path.write_bytes(b"not the reviewed file")
        return int(QMessageBox.No if answer == "no" else QMessageBox.Yes)

    monkeypatch.setattr(QMessageBox, "exec", confirm)
    tab.loadRegistration()
    assert len(prompts) == (0 if answer == "mixed" else 1)
    assert path.name not in str(prompts) and path.name not in tab.warning
    if answer == "yes":
        assert requests[-1] is not previous
        deliver()
        assert tab.outputReady and tab.matrix[0, 3] == 1.25
        tab.save_registration_to(path)
        assert json.loads(path.read_bytes())["version"] == 2
    else:
        assert tab.outputReady and tab.matrix[0, 3] == 0.
        assert bool(tab._error) == (answer != "no")


@pytest.mark.parametrize("save", [False, True])
@pytest.mark.parametrize("change", ["none", "file", "render", "failure", "source", "closed", "tool"])
def test_registration_source_check_keeps_ui_responsive_and_revalidates(
        delayed_fusion, tmp_path, monkeypatch, save, change):
    import json
    import threading
    from voxplane.i18n.widgets import QFileDialog
    from voxplane.ui.controller.tab import pet_workspace_controller as module
    from test_save_scope import replace_source_files

    ws, tab, _, _, requests, deliver = delayed_fusion
    path = tmp_path / "pair.json"
    record = tab._document()
    record["matrix"][0][3] = 1.25
    path.write_text(json.dumps(record), encoding="utf-8")
    original = path.read_bytes()
    choices = []
    def choose(*args):
        choices.append(path)
        return str(path), ""

    started, release = threading.Event(), threading.Event()
    create = module.registration_document
    ui_thread = threading.get_ident()

    def slow(*args, **kwargs):
        assert threading.get_ident() != ui_thread
        started.set()
        assert release.wait(5)
        if change == "failure":
            raise ValueError("PRIVATE-SOURCE")
        return create(*args, **kwargs)

    monkeypatch.setattr(module, "_REGISTRATION_BACKGROUND_BYTES", 1)
    monkeypatch.setattr(module, "registration_document", slow)
    monkeypatch.setattr(QFileDialog, "getSaveFileName" if save else "getOpenFileName", choose)
    action = tab.saveRegistration if save else tab.loadRegistration
    try:
        action()
        wait_until(started.is_set)
        assert tab.registrationFileBusy and path.read_bytes() == original
        action()
        assert choices == [path]
        if change == "render":
            tab.request_render()
            deliver()
        if change == "tool":
            tab.setRegistrationActive(True)
            assert tab.registrationActive
        if change == "file":
            original = b"replacement"
            path.write_bytes(original)
        if change == "source":
            replace_source_files(ws._series_catalog, tab.ct_series.series_instance_uid, tmp_path)
        if change == "closed":
            ws.closeTab(tab.tab_config.tab_id)
            assert tab._closed
        current = requests[-1]
    finally:
        release.set()
    if change == "closed":
        assert module.QThreadPool.globalInstance().waitForDone(5000)
        QTest.qWait(10)
        assert path.read_bytes() == original and requests[-1] is current
        return
    wait_until(lambda: not tab.registrationFileBusy)
    assert "PRIVATE" not in tab.warning
    if change == "failure":
        assert tab._error.key == "pet.registrationVerifyFailed"
    if change != "none":
        assert tab._error and path.read_bytes() == original
        assert requests[-1] is current and tab.matrix[0, 3] == 0.
    elif save:
        assert not tab._error and json.loads(path.read_bytes())["matrix"][0][3] == 0.
    else:
        assert requests[-1] is not current and path.read_bytes() == original
        deliver()
        assert not tab._error and tab.matrix[0, 3] == 1.25


def test_identical_registration_does_not_trigger_an_edit_or_render(delayed_fusion, tmp_path):
    _, tab, _, _, requests, _ = delayed_fusion
    path = tmp_path / "same.json"
    tab.setRegistrationActive(True)
    before = requests[-1]
    tab.save_registration_to(path)
    tab.load_registration_from(path)
    assert tab.outputReady and not tab.warning and not tab.registrationStatus
    assert requests[-1] is before and not tab.registration_pending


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
