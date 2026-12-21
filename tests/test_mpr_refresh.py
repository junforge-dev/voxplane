"""A supplemental CT slice must not move reconstructed results in patient space."""
import os
from threading import Event

import pytest
from PySide6.QtCore import QUrl

from test_dicom_tags import qt_app, wait_until
from test_pet_fusion import paired_series
from test_pacs_qml import scene
from test_tag_qml import click, descendants, find
from test_source_integrity import scanned_ct
from test_stack_refresh import prepend, partial_stack
from test_workspace_integrity import finish
from test_workspace_persistence import draw_length
from voxplane.ui.app_controller import AppController
from voxplane.ui.controller.measurement_report_controller import capture_results
from voxplane.ui.dicom_image_provider import DicomImageProvider
from voxplane.ui.report_reference_images import render_references
from voxplane.ui.workspace_results import collect_results


def ready(tab):
    wait_until(lambda: all(v.loadState == "ready" for v in tab.viewports_by_id.values())
               and not tab._active_mpr_requests and not tab._dirty_mpr_viewport_ids, timeout=10000)


@pytest.fixture
def partial_mpr(qt_app, tmp_path):
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        full = scanned_ct(tmp_path)
        ws, panel = app.workspaceController, app.panelController
        assert panel.importUrls([QUrl.fromLocalFile(str(i.path)) for i in full.instances[1:]])
        wait_until(lambda: not panel.scanning)
        if panel.importTaskOpen:
            panel.closeImportTask()
        ws.createTab(full.series_instance_uid, "CT", "mpr")
        ready(ws.activeTab)
        yield app, full
    finally:
        app.shutdown()


@pytest.mark.parametrize("retained", [False, True])
def test_unmarked_mpr_after_prepend_covers_new_slice_at_same_crosshair(partial_mpr, retained):
    from voxplane.core.mpr_sampling import desktop_reslicer
    from voxplane.core.volume_manager import VolumeManager

    app, full = partial_mpr
    ws, doc = app.workspaceController, app.workspaceDocumentController
    before = ws.activeTab._target_mpr_state
    if retained:
        assert ws.closeTab(ws.activeTabId)
    prepend(app, full)
    if retained:
        assert doc.reopenLastClosed()
        finish(doc)
    tab = ws.activeTab
    ready(tab)
    state = tab._target_mpr_state
    assert state.frame.center_patient == before.frame.center_patient
    plan = VolumeManager.plan_reconstruction(full)
    expected = desktop_reslicer().create_view_grids(plan)
    assert expected != before.view_grids
    assert state.view_grids == expected
    for view in tab.viewports_by_id.values():
        assert not view.coverageLimited
        if view.viewportType in ("coronal", "sagittal"):
            plane = view._plane_geometry
            assert plane.rows == expected.coronal.rows
            assert plane.image_origin_patient[2] == pytest.approx(plan.geometry.origin_patient[2]
                + (plan.geometry.slice_count - 1) * plan.geometry.slice_spacing)


@pytest.mark.parametrize("retained", [False, True])
@pytest.mark.parametrize("marked", ["coronal", "axial"])
def test_marks_pin_only_their_own_sampling_grid(partial_mpr, marked, retained):
    app, full = partial_mpr
    ws, doc = app.workspaceController, app.workspaceDocumentController
    tab = ws.activeTab
    view = next(v for v in tab.viewports_by_id.values() if v.viewportType == marked)
    mid = draw_length(view)
    tab.historyController.capture()
    key = view.measurementController.frame_for(mid)
    center = tab._target_mpr_state.frame.center_patient
    if retained:
        assert ws.closeTab(ws.activeTabId)
    prepend(app, full)
    if retained:
        assert doc.reopenLastClosed()
        finish(doc)
    tab = ws.activeTab
    ready(tab)
    assert tab._target_mpr_state.frame.center_patient == center
    for view in tab.viewports_by_id.values():
        assert view.coverageLimited == (view.viewportType == marked == "coronal")
        if view.viewportType == marked:
            measure = view.measurementController
            assert measure.frame_for(mid)[3:] == key[3:]
            assert measure._visible(measure._measurements[mid])
        elif view.viewportType != "axial":
            assert view._plane_geometry.rows == 3
            assert view._plane_geometry.image_origin_patient[2] == pytest.approx(4.)


@pytest.mark.parametrize("restore", ["undo", "redo"])
def test_supplement_preserves_coordinates_of_undoable_marks(partial_mpr, restore):
    app, full = partial_mpr
    tab = app.workspaceController.activeTab
    view = next(v for v in tab.viewports_by_id.values() if v.viewportType == "coronal")
    measure = view.measurementController
    history = tab.historyController
    mid = draw_length(view)
    before = view._plane_geometry.image_origin_patient
    history.capture()
    if restore == "undo":
        measure.clear_all()
        history.capture()
    else:
        history.undo()
    assert mid not in measure._measurements
    prepend(app, full)
    ready(tab)
    getattr(history, restore)()
    ready(tab)
    assert mid in measure._measurements
    assert measure._visible(measure._measurements[mid])
    assert view._plane_geometry.image_origin_patient == pytest.approx(before)
    assert view.coverageLimited


def test_orthogonal_undo_after_supplement_keeps_only_the_referenced_cell(partial_stack):
    app, full, _, _ = partial_stack
    tab = app.workspaceController.activeTab
    layout = tab.twoDLayout
    layout.setMode(0, "coronal")
    marked = tab.activeViewport
    wait_until(lambda: marked.loadState == "ready" and not marked.render_pending)
    mid = draw_length(marked)
    history = tab.historyController
    history.capture()
    measure = marked.measurementController
    measure.clear_all()
    history.capture()
    layout.setMode(0, "sagittal")
    peer = tab.activeViewport
    wait_until(lambda: peer.loadState == "ready" and not peer.render_pending)
    prepend(app, full)
    wait_until(lambda: not marked.render_pending and not peer.render_pending)
    history.undo()
    layout.setMode(0, "coronal")
    wait_until(lambda: not marked.render_pending)
    assert measure._visible(measure._measurements[mid])
    assert marked.coverageLimited and marked.imageRows == 2
    assert not peer.coverageLimited and peer.imageRows == 3


def test_supplement_marks_only_the_retained_partial_plane_on_screen(scene, tmp_path):
    from PySide6.QtQml import QQmlEngine

    window, app, warnings = scene
    app.languageController.attach_engine(QQmlEngine.contextForObject(window).engine())
    full = scanned_ct(tmp_path)
    ws, panel = app.workspaceController, app.panelController
    assert panel.importUrls([QUrl.fromLocalFile(str(i.path)) for i in full.instances[1:]])
    wait_until(lambda: not panel.scanning)
    if panel.importTaskOpen:
        panel.closeImportTask()
    ws.createTab(full.series_instance_uid, "CT", "mpr")
    tab = ws.activeTab
    ready(tab)
    view = next(v for v in tab.viewports_by_id.values() if v.viewportType == "coronal")
    draw_length(view)
    tab.historyController.capture()
    canvas = find(window, "imageViewport-" + view.viewportId)

    def notices():
        return [i for i in descendants(window.contentItem())
                if i.isVisible() and i.objectName() == "viewportQuantificationNotice"
                and app.languageController.messages["viewport.mprPartial"] in i.property("text")]

    assert not notices()
    prepend(app, full)
    ready(tab)
    wait_until(lambda: len(notices()) == 1)
    for language in ("zh-CN", "en-US", "pt-BR"):
        assert app.languageController.selectLanguage(language)
        wait_until(lambda: len(notices()) == 1)
        notice, = notices()
        assert notice in descendants(canvas) and not notice.property("truncated")
        assert notice.width() <= canvas.width()
    assert not warnings, warnings


def check_plane(tab, expected, measurements):
    ready(tab)
    for view in tab.viewports_by_id.values():
        plane = view.viewport_config.viewport_type.value
        measure = view._measure_controller
        marker, old, frame = measurements[plane]
        item = measure._measurements[marker]
        assert item.points == old.points and item.length_mm == old.length_mm
        assert view._voi_volume.geometry.slice_count == 3
        assert measure.frame_key[3:] == frame[3:]
        assert measure._visible(item), (plane, measure.frame_key, measure.frame_for(marker))
        if plane == "axial":
            assert view.sliceCount == 3 and item.slice_index == view.sliceIndex == expected
            annotations = view._text_annotation_controller
            note, = annotations._annotations.values()
            assert note.slice_index == expected and annotations._matches(note)


@pytest.mark.parametrize("retained", [False, True])
def test_plane_marks_stay_in_patient_space_and_references_after_prepend(partial_mpr, tmp_path, retained):
    app, full = partial_mpr
    ws, doc = app.workspaceController, app.workspaceDocumentController
    tab = ws.activeTab
    markers = {}
    for view in tab.viewports_by_id.values():
        plane = view.viewport_config.viewport_type.value
        measure = view._measure_controller
        marker = draw_length(view)
        markers[plane] = (marker, measure._measurements[marker], measure.frame_for(marker))
    tab.historyController.capture()
    view = tab.activeViewport
    assert view.viewport_config.viewport_type.value == "axial"
    annotations = view._text_annotation_controller
    annotations.setAnnotationText("original plane")
    assert annotations.beginAnnotation(11, 10)
    annotations.finishAnnotation(23, 18)
    tab.historyController.capture()
    if retained:
        assert ws.closeTab(ws.activeTabId)
    prepend(app, full)
    if retained:
        results = collect_results(ws, app._series_catalog, "workspace")
        assert next(r["slice"] for r in results if r["view"] == "axial") == 3
        assert doc.reopenLastClosed()
        finish(doc)
    check_plane(ws.activeTab, 2, markers)
    if not retained:
        tab.historyController.undo()
        assert not annotations._annotations
        tab.historyController.redo()
        check_plane(tab, 2, markers)
    rows, pictures, _ = capture_results(ws, app._series_catalog, include_images=True)
    images, warnings = render_references(pictures, app._series_catalog, Event(), lambda _: None)
    assert len(rows) == 4 and len(images) == 3 and not warnings
    assert [r["slice"] for r in rows if r["slice"] < 5] == [3, 3]
    saved = tmp_path / "supplemented-mpr.voxworkspace"
    assert doc.save_to(saved)
    finish(doc)
    assert doc.restore_from(saved)
    finish(doc)
    check_plane(ws.activeTab, 2, markers)


def test_changed_projection_cannot_be_reported_as_the_original(partial_mpr, tmp_path):
    import pydicom
    import numpy as np
    app, full = partial_mpr
    ws = app.workspaceController
    tab = ws.activeTab
    view = tab.activeViewport
    tab.toolController.setMprProjectionEnabled(True)
    tab.toolController.setMprProjectionMode("mip")
    tab.toolController.setMprThickness("axial", 20)
    ready(tab)
    key = draw_length(view)
    measure = view._measure_controller
    original = measure.source(key)["pixelFingerprint"]
    assert measure._visible(measure._measurements[key])
    # This not-yet-imported plane becomes the maximum for the existing slab.
    path = full.instances[0].path
    ds = pydicom.dcmread(path)
    ds.PixelData = np.full_like(ds.pixel_array, 1800).tobytes()
    ds.save_as(path, enforce_file_format=True)
    prepend(app, full)
    ready(tab)
    assert measure.current_source["pixelFingerprint"] != original
    assert not measure._visible(measure._measurements[key])
    assert collect_results(ws, app._series_catalog)[0]["status"] == "stale"
    from voxplane.i18n import message
    listing = tab.measurementResults
    assert listing.items[0]["value"] == message("inventory.stale")
    listing.locate(listing.items[0]["key"])
    assert listing.message and not measure.selectedMeasurementId
    for fmt, images in [("csv", False), ("pdf", False), ("pdf", True)]:
        report = app.exportController.measurementReport
        target = tmp_path / ("slab." + fmt)
        target.write_bytes(b"old")
        report.export_to(target, format=fmt, include_images=images)
        wait_until(lambda: not report.busy)
        assert report.isError and "M001" in report.message
        assert target.read_bytes() == b"old"


@pytest.mark.parametrize("retained", [True, False])
def test_fixed_mask_keeps_patient_coordinates_across_prepend(partial_mpr, tmp_path, retained):
    import numpy as np
    from voxplane.core.segmentation_masks import mask_record

    app, full = partial_mpr
    ws, doc = app.workspaceController, app.workspaceDocumentController
    tab = ws.activeTab
    voxel = (0, 43, 44)
    mask = np.ones((1, 3, 4), dtype=bool)
    record, original = mask_record(tab.activeViewport._voi_volume, mask, voxel, name="fixed")
    key = record["id"]
    tab.voiController.add_masks([record], {key: original})
    tab.historyController.capture()
    if retained:
        assert ws.closeTab(ws.activeTabId)
    prepend(app, full)
    if retained:
        assert doc.reopenLastClosed()
        finish(doc)
    def check():
        ready(ws.activeTab)
        voi = ws.activeTab.voiController
        wait_until(lambda: not voi.busy)
        result, = voi.records
        assert result["mask_offset"] == (1, 43, 44)
        np.testing.assert_allclose(result["mask_affine"] @ [*result["mask_offset"], 1],
                                   original.geometry.voxel_to_patient @ [*voxel, 1])
        assert voi.evaluations[key].metrics == original.metrics
        assert collect_results(ws, app._series_catalog)[0]["status"] == "ready"
    check()
    if not retained:
        tab.historyController.undo()
        assert not tab.voiController.records
        tab.historyController.redo()
        check()
    target = tmp_path / "mask.voxworkspace"
    assert doc.save_to(target)
    finish(doc)
    assert doc.restore_from(target)
    finish(doc)
    check()


def test_oblique_measurements_preserve_sampling_after_prepend(partial_mpr):
    app, full = partial_mpr
    ws = app.workspaceController
    tab = ws.activeTab
    tab._handle_crosshair_rotation_requested(tab.activeViewport.viewport_config.viewport_type, .25)
    ready(tab)
    for view in tab.viewports_by_id.values():
        draw_length(view)
    prepend(app, full)
    ready(tab)
    rows, pictures, _ = capture_results(ws, app._series_catalog, include_images=True)
    images, warnings = render_references(pictures, app._series_catalog, Event(), lambda _: None)
    assert len(rows) == len(images) == 3 and not warnings
    for view in tab.viewports_by_id.values():
        measure = view._measure_controller
        item, = measure.committed_measurements
        assert measure._visible(item)
        assert item.slice_index == view.sliceIndex


@pytest.mark.parametrize("retained", [False, True])
def test_comparison_refreshes_only_supplemented_group(partial_mpr, tmp_path, retained):
    from test_series_sidebar import phantom_series
    from test_compare_mpr import open_pair
    app, full = partial_mpr
    ws, doc, panel = app.workspaceController, app.workspaceDocumentController, app.panelController
    peer = phantom_series(tmp_path, 2, "A", "1.2.3.2", "20251112")
    assert panel.importUrls([QUrl.fromLocalFile(str(i.path)) for i in peer.instances])
    wait_until(lambda: not panel.scanning)
    if panel.importTaskOpen:
        panel.closeImportTask()
    tab = open_pair(app, [full, peer])
    for group in tab.groups:
        draw_length(group.activeViewport)
    tab.historyController.capture()
    peer_before = tab.groups[1].activeViewport.measurementController.frame_key
    if retained:
        assert ws.closeTab(ws.activeTabId)
    prepend(app, full)
    if retained:
        assert doc.reopenLastClosed()
        finish(doc)
    tab = ws.activeTab
    for index, group in enumerate(tab.groups):
        ready(group)
        view = group.activeViewport
        measure = view.measurementController
        item, = measure.committed_measurements
        assert view.sliceCount == 3
        assert view.sliceIndex == item.slice_index == (2 if index == 0 else 1)
        assert measure._visible(item)
    assert tab.groups[1].activeViewport.measurementController.frame_key == peer_before
    rows, _, _ = capture_results(ws, app._series_catalog)
    assert [row["view"].split(" / ")[0] for row in rows] == ["A", "B"]


@pytest.mark.parametrize("transport", ["local", "pacs"])
def test_unusable_new_grid_does_not_replace_a_valid_reconstruction(partial_mpr, tmp_path, transport):
    import pydicom
    from voxplane.core.dicom_scanner import DicomFolderScanner
    from voxplane.core.series_import import merge_import_snapshot
    app, full = partial_mpr
    ws, panel = app.workspaceController, app.panelController
    tab = ws.activeTab
    view = tab.activeViewport
    marker = draw_length(view)
    uid = full.series_instance_uid
    previous = app._series_catalog.get_series(uid)
    first = full.instances[0].path
    data = pydicom.dcmread(first)
    data.ImagePositionPatient = [0, 0, -8]
    data.save_as(first, enforce_file_format=True)
    if transport == "local":
        assert panel.importUrls([QUrl.fromLocalFile(str(first))])
        wait_until(lambda: not panel.scanning)
    else:
        incoming = next(DicomFolderScanner().scan_files([first], folder=tmp_path, can_publish=lambda: False))
        panel.acceptPacsImport(merge_import_snapshot(incoming, {uid: previous}))
    assert panel.importError and panel.importTaskOpen
    assert str(first) not in panel.statusMessage
    assert app._series_catalog.get_series(uid) is previous
    assert panel._scan_series_record[uid] == previous
    assert view.measurementController._visible(view.measurementController._measurements[marker])
    report = app.exportController.measurementReport
    assert report.export_to(tmp_path / "preserved.pdf", format="pdf", include_images=True)
    finish(report)


def _import_extra(panel, path):
    assert panel.importUrls([QUrl.fromLocalFile(str(path))])
    wait_until(lambda: not panel.scanning)


def test_volume_refresh_keeps_camera_and_window(partial_mpr, tmp_path):
    app, full = partial_mpr
    ws = app.workspaceController
    ws.createTab(full.series_instance_uid, "Volume", "3d")
    volume = ws.activeViewport
    wait_until(lambda: volume.loadState == "ready")
    volume.setZoom(1.6)
    volume.applyWindowPreset(60., 520.)
    state, display = volume.state, volume.display_state
    assert volume.volume.geometry.slice_count == 2
    prepend(app, full)
    wait_until(lambda: volume.loadState == "ready")
    assert volume.volume.geometry.slice_count == volume.viewport_config.series_meta.slice_count == 3
    assert volume.state == state and volume.display_state == display


@pytest.mark.parametrize("kind", ["3d", "cpr"])
@pytest.mark.parametrize("retained", [False, True])
def test_grid_change_preserves_edited_volume_and_path(partial_mpr, tmp_path, kind, retained):
    import numpy as np
    from test_cpr_controller import draw
    app, full = partial_mpr
    ws, panel = app.workspaceController, app.panelController
    uid = full.series_instance_uid
    previous = app._series_catalog.get_series(uid)
    ws.createTab(uid, kind, kind)
    tab = ws.activeTab
    if kind == "3d":
        view = tab.activeViewport
        wait_until(lambda: view.loadState == "ready")
        mask = np.ones_like(view.volume.modality_pixels, dtype=bool)
        mask[:, :20] = False
        view.crop_mask = mask
        view._update_mask()
    else:
        wait_until(lambda: tab.referencesReady)
        draw(tab, ((20, 35), (45, 40), (65, 55)))
        original = tab.current_path
    tab.historyController.capture()
    if retained:
        assert ws.closeTab(ws.activeTabId)
    _import_extra(panel, full.instances[0].path)
    assert panel.importError and panel.importTaskOpen
    assert app._series_catalog.get_series(uid) is previous
    panel.closeImportTask()
    doc = app.workspaceDocumentController
    if retained:
        assert doc.reopenLastClosed()
        finish(doc)
    path = tmp_path / f"{kind}.voxworkspace"
    assert doc.save_to(path)
    finish(doc)
    assert doc.restore_from(path)
    finish(doc)
    tab = ws.activeTab
    if kind == "3d":
        np.testing.assert_equal(tab.activeViewport.crop_mask, mask)
    else:
        wait_until(lambda: tab.ready)
        assert tab.current_path == original


@pytest.mark.parametrize("retained", [False, True])
def test_new_incomplete_phase_cannot_remove_an_existing_temporal_grid(qt_app, tmp_path, retained):
    import pydicom
    from test_four_d import _cross_series_four_d
    folder = tmp_path / "phases"
    records = _cross_series_four_d(folder)
    uid = records[0].series_instance_uid
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        ws, panel = app.workspaceController, app.panelController
        _import_extra(panel, folder)
        if panel.importTaskOpen:
            panel.closeImportTask()
        previous = app._series_catalog.get_series(uid)
        assert previous.phase_identifiers == (0, 1, 2)
        ws.createTab(uid, "Temporal", "4d")
        tab = ws.activeTab
        ready(tab)
        if retained:
            assert ws.closeTab(ws.activeTabId)
        extra = tmp_path / "phase-1-extra.dcm"
        ds = pydicom.dcmread(records[1].instances[-1].path)
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = "2.25.12839078254"
        ds.ImagePositionPatient = [0, 0, 2]
        ds.InstanceNumber = 203
        ds.save_as(extra, enforce_file_format=True)
        _import_extra(panel, extra)
        assert panel.importError and panel.importTaskOpen
        assert app._series_catalog.get_series(uid) is previous
        if retained:
            assert app.workspaceDocumentController.reopenLastClosed()
            finish(app.workspaceDocumentController)
            tab = ws.activeTab
        tab.setPhaseIndex(1)
        ready(tab)
        assert tab._current_phase_index == 1
        assert tab.activeViewport._modality_pixel.mean() == pytest.approx(20)
    finally:
        app.shutdown()


@pytest.mark.parametrize("source,field", [
    ("CT", "IssuerOfPatientID"), ("PT", "universal"), ("CT", "TypeOfPatientID"), ("PT", "PatientName"),
])
@pytest.mark.parametrize("pacs", [False, True])
def test_changed_fusion_identity_keeps_both_original_volumes(qt_app, paired_series, source, field, pacs):
    import pydicom
    from voxplane.core.dicom_scanner import DicomFolderScanner
    from voxplane.core.series_import import merge_import_snapshot

    _, ct, pet = paired_series
    changed, other = (ct, pet) if source == "CT" else (pet, ct)
    path = changed.instances[0].path
    ds = pydicom.dcmread(path)
    if field == "universal":
        site = pydicom.Dataset()
        site.UniversalEntityID, site.UniversalEntityIDType = "2.25.8123", "ISO"
        ds.IssuerOfPatientIDQualifiersSequence = [site]
    else:
        setattr(ds, field, "RFID" if field == "TypeOfPatientID" else "Other")
    ds.save_as(path, enforce_file_format=True)
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        panel, ws = app.panelController, app.workspaceController
        initial = [*changed.instances[1:], *other.instances]
        assert panel.importUrls([QUrl.fromLocalFile(str(i.path)) for i in initial])
        wait_until(lambda: not panel.scanning)
        if panel.importTaskOpen:
            panel.closeImportTask()
        pair = ct.series_instance_uid, pet.series_instance_uid
        before = {uid: app._series_catalog.get_series(uid) for uid in pair}
        ws.createFusionTab(*pair)
        tab = ws.activeTab
        wait_until(lambda: tab.ready and tab.outputReady)
        old = tab._last_result
        ws.createFusionVolumeTab(tab)
        linked = ws.activeViewport
        if pacs:
            update = list(DicomFolderScanner().scan_files([path], folder=path.parent, can_publish=lambda: False))[-1]
            panel.acceptPacsImport(merge_import_snapshot(update, before))
        else:
            assert panel.importUrls([QUrl.fromLocalFile(str(path))])
            wait_until(lambda: not panel.scanning)
        assert panel.importError and panel.importTaskOpen
        assert str(path) not in panel.statusMessage and "2.25.8123" not in panel.statusMessage
        assert all(app._series_catalog.get_series(uid) is before[uid] for uid in pair)
        assert tab.outputReady and tab._last_result is linked.scene is old
    finally:
        app.shutdown()


@pytest.mark.parametrize("kind,source", [("mpr", "PT"), ("fusion", "CT"), ("fusion", "PT"), ("3d", "PT")])
def test_unedited_pet_views_load_new_volume_and_keep_display(qt_app, paired_series, kind, source):
    _, ct, pet = paired_series
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        ws, panel = app.workspaceController, app.panelController
        full, other = (ct, pet) if source == "CT" else (pet, ct)
        files = [*full.instances[1:], *other.instances]
        assert panel.importUrls([QUrl.fromLocalFile(str(i.path)) for i in files])
        wait_until(lambda: not panel.scanning)
        if panel.importTaskOpen:
            panel.closeImportTask()
        if kind == "fusion":
            ws.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
        else:
            ws.createTab(pet.series_instance_uid, "PET", kind)
        tab = ws.activeTab
        view = tab.activeViewport
        if kind == "3d":
            wait_until(lambda: view.loadState == "ready")
            view.setPetUpper(.15)
        else:
            wait_until(lambda: tab.ready)
            if kind == "fusion":
                ws.createFusionVolumeTab(tab)
                linked = ws.activeViewport
        before = tab._target_mpr_state if kind != "3d" else None
        prepend(app, full)
        if kind == "3d":
            wait_until(lambda: view.loadState == "ready")
            assert view.volume.geometry.slice_count == 3 and view.petUpper == pytest.approx(.15)
        else:
            wait_until(lambda: tab.ready and tab._committed_request == tab._requested)
            series = tab.pet_series if source == "PT" else tab.ct_series
            assert len(series.instances) == 3
            assert tab._last_result.pet_volume.geometry.slice_count == 3
            state = tab._last_result.state
            assert state.frame.center_patient == before.frame.center_patient
            assert state.view_grids.coronal.rows == state.view_grids.sagittal.rows == 3
            if kind == "fusion":
                assert tab._last_result.ct_volume.geometry.slice_count == 3
                assert linked.scene is tab._last_result
                assert linked.viewport_config.series_meta.slice_count == linked.volume.geometry.slice_count
            if source == "PT":
                assert all(v.viewport_config.series_meta.slice_count == 3 for v in tab.viewports_by_id.values())
    finally:
        app.shutdown()


@pytest.mark.parametrize("retained", [False, True])
def test_browsing_only_cpr_rebuilds_the_reference_volume(partial_mpr, retained):
    app, full = partial_mpr
    ws = app.workspaceController
    ws.createTab(full.series_instance_uid, "CPR", "cpr")
    tab = ws.activeTab
    wait_until(lambda: tab.referencesReady)
    original = tab._fingerprint
    if retained:
        assert ws.closeTab(ws.activeTabId)
    prepend(app, full)
    if retained:
        doc = app.workspaceDocumentController
        assert doc.reopenLastClosed()
        finish(doc)
        tab = ws.activeTab
    wait_until(lambda: tab.referencesReady)
    assert tab._volume.geometry.slice_count == 3 and not tab.sourceMismatch
    assert tab._fingerprint and original != tab._fingerprint


@pytest.mark.parametrize("before_cleanup", ["detached", "reacquired", "replaced", "prepared"])
def test_fast_rescan_retires_only_the_detached_obsolete_host(qt_app, paired_series, tmp_path, before_cleanup):
    from unittest.mock import Mock
    from PySide6.QtCore import QObject
    from test_pet_projection import _extend_series
    from voxplane.core.volume_manager import VolumeManager
    from voxplane.model import DicomFolderScanSnapshot
    from voxplane.model.render_models import VolumeLoadResult
    from voxplane.ui.controller.workspace_controller import WorkspaceController

    catalog, old, _ = paired_series
    workspace = WorkspaceController(catalog, DicomImageProvider())
    pending = []
    workspace.renderRequested.connect(pending.append)

    def accept(series):
        request = pending.pop()
        workspace.handleRenderResult(VolumeLoadResult(
            response_id=request.request_id, viewport_id=request.viewport_id,
            series_uid=request.series_uid, volume=VolumeManager().get_or_build(series)))

    try:
        workspace.createTab(old.series_instance_uid, "CT", "3d")
        view = workspace.activeViewport
        accept(old)
        host = view._host = Mock(_active=False, data_ready=True)
        host.backend.volume = view.volume
        assert host.backend.volume.geometry.slice_count == 3 and view._native_owner is None
        new = _extend_series(old, tmp_path)
        refresh = workspace.prepare_series_refresh([(old, new)])
        catalog.update(DicomFolderScanSnapshot(tmp_path, 4, 4, 0, [new]))
        refresh()
        assert view.loadState == "loading" and view.volume is None
        host.data_ready = False
        # The new volume completes in the same turn, before deferred QML detachment.
        accept(new)
        assert view.loadState == "ready" and view.volume.geometry.slice_count == 4
        host.dispose.assert_not_called()
        if before_cleanup == "reacquired":
            view.acquireNativeView(QObject(view))
        elif before_cleanup == "replaced":
            view._dispose_native_host()
            view._host = Mock(_active=False, data_ready=False)
        elif before_cleanup == "prepared":
            host.backend.volume = view.volume
            host.data_ready = True
        qt_app.processEvents()
        if before_cleanup == "detached":
            assert view._host is None
            host.dispose.assert_called_once_with()
        else:
            assert view._host is not None
            view._host.dispose.assert_not_called()
    finally:
        workspace.shutdown()


@pytest.mark.skipif(os.environ.get("VOXPLANE_NATIVE_QA") != "1", reason="Requires native desktop OpenGL")
@pytest.mark.parametrize("modality", ["CT", "PT"])
def test_native_standalone_volume_releases_failed_grid_and_retries(scene, paired_series, tmp_path, modality):
    from test_pet_projection import _extend_series
    from voxplane.model import DicomFolderScanSnapshot, RenderFailure

    window, app, warnings = scene
    _, ct, pet = paired_series
    old = ct if modality == "CT" else pet
    scan = DicomFolderScanSnapshot(tmp_path, 6, 6, 0, [ct, pet])
    app._series_catalog.update(scan)
    app.panelController._update_series_record(scan)
    ws, export = app.workspaceController, app.exportController
    ws.createTab(old.series_instance_uid, modality, "3d")
    view = ws.activeViewport
    wait_until(lambda: view.exportReady and export.canExportPng, timeout=30000)
    if modality == "PT":
        view.setPetUpper(.15)
        view.setPetThreshold(.06)
    host = view._host
    assert host.backend.mapper.GetInputDataObject(0, 0).GetDimensions()[2] == 3
    camera = view.state
    pending = []
    ws.renderRequested.disconnect(app.render_service.submit)
    ws.renderRequested.connect(pending.append)
    new = _extend_series(old, tmp_path)
    refresh = ws.prepare_series_refresh([(old, new)])
    app._series_catalog.update(DicomFolderScanSnapshot(tmp_path, 4, 4, 0, [new]))
    refresh()
    assert len(pending) == 1 and view.loadState == "loading"
    request = pending.pop()
    ws.handleRenderFailure(RenderFailure(request_id=request.request_id, viewport_id=request.viewport_id,
                                         error=OSError("grid unavailable")))
    wait_until(lambda: ws.activeLoadState.status == "error" and view._native_owner is None)
    assert not export.canExportPng and not view.exportReady
    retry = find(window, "retryLinkedVolume")
    assert retry.isVisible() and retry.isEnabled()
    wait_until(lambda: view._host is None)
    assert view.volume is None and host._disposed
    assert host.backend.volume is None and host.backend.mapper is None
    click(window, retry)
    assert len(pending) == 1 and ws.activeLoadState.loading
    app.render_service.submit(pending.pop())
    wait_until(lambda: view.exportReady and export.canExportPng, timeout=30000)
    assert ws.activeLoadState.status == "ready" and view.state == camera
    assert view.volume.geometry.slice_count == 4
    assert view._host.backend.mapper.GetInputDataObject(0, 0).GetDimensions()[2] == 4
    assert not view.snapshot_image().isNull() and not warnings
    if modality == "PT":
        assert view.petUpper == pytest.approx(.15) and view.petThreshold == pytest.approx(.06)


@pytest.mark.skipif(os.environ.get("VOXPLANE_NATIVE_QA") != "1", reason="Requires native desktop OpenGL")
@pytest.mark.parametrize("modality", ["CT", "PT"])
def test_native_linked_volume_retires_old_capture_until_retry(scene, paired_series, tmp_path, modality):
    from PySide6.QtCore import QObject, QMetaObject
    from test_pet_projection import _extend_series
    from voxplane.model import DicomFolderScanSnapshot, RenderFailure

    window, app, warnings = scene
    _, ct, pet = paired_series
    ws, export = app.workspaceController, app.exportController
    doc = app.workspaceDocumentController
    scan = DicomFolderScanSnapshot(tmp_path, 6, 6, 0, [ct, pet])
    app._series_catalog.update(scan)
    app.panelController._update_series_record(scan)
    ws.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
    source = ws.activeTab
    wait_until(lambda: source.outputReady, timeout=20000)
    source.openVolumeView()
    view = ws.activeViewport
    wait_until(lambda: view.exportReady and export.canExportPng, timeout=30000)
    assert not view.snapshot_image().isNull()
    port = 0 if modality == "CT" else 1

    def rendered_depth():
        return view._host.backend.mapper.GetInputDataObject(port, 0).GetDimensions()[2]

    assert rendered_depth() == 3
    retired = view._host
    # Delay just the source worker. Keep a real, already rendered VTK host.
    ws.renderRequested.disconnect(app.render_service.submit)
    pending = []
    ws.renderRequested.connect(pending.append)
    previous = ct if modality == "CT" else pet
    new = _extend_series(previous, tmp_path)
    refresh = ws.prepare_series_refresh([(previous, new)])
    app._series_catalog.update(DicomFolderScanSnapshot(tmp_path, 4, 4, 0, [new]))
    refresh()
    assert len(pending) == 1 and view.loadState == "loading"
    assert not export.canExportPng and not view.exportReady
    with pytest.raises(ValueError):
        view.snapshot_image()
    failed = pending.pop()
    ws.handleRenderFailure(RenderFailure(request_id=failed.request_id, viewport_id=failed.viewport_id,
                                         error=OSError("private-source")))
    assert view.loadState == "error" and not export.canExportPng
    wait_until(lambda: view._host is None)
    assert retired._disposed and retired.backend.volume is None and retired.backend.mapper is None
    assert all(buffer is None for buffer in retired.backend._buffers)
    saved = tmp_path / "reading.voxworkspace"
    saved.write_bytes(b"previous")
    assert not doc.save_to(saved) and saved.read_bytes() == b"previous"
    # The failed save opens the workspace dialog over the retry control.
    dialog = window.findChild(QObject, "workspaceDocumentDialog")
    if dialog is not None:
        QMetaObject.invokeMethod(dialog, "close")
        wait_until(lambda: not window.property("shortcutPopupOpen"))
    click(window, find(window, "retryLinkedVolume"), ready=lambda: not window.property("shortcutPopupOpen"))
    assert len(pending) == 1 and not export.canExportPng
    app.render_service.submit(pending.pop())
    wait_until(lambda: source.outputReady and view.exportReady and export.canExportPng, timeout=30000)
    assert view.scene is source._last_result and rendered_depth() == 4
    assert not view.snapshot_image().isNull()
    assert doc.save_to(saved)
    wait_until(lambda: not doc.busy, timeout=20000)
    assert not doc.isError and saved.read_bytes() != b"previous"
    assert not warnings


@pytest.mark.skipif(os.environ.get("VOXPLANE_NATIVE_QA") != "1", reason="Requires native desktop OpenGL")
@pytest.mark.parametrize("modality", ["CT", "PT"])
@pytest.mark.parametrize("hidden", [False, True])
def test_native_mpr_reference_waits_for_new_grid_after_retry(scene, paired_series, tmp_path, modality, hidden):
    from test_pet_projection import _extend_series
    from voxplane.model import DicomFolderScanSnapshot, RenderFailure

    window, app, warnings = scene
    _, ct, pet = paired_series
    ws, export = app.workspaceController, app.exportController
    scan = DicomFolderScanSnapshot(tmp_path, 6, 6, 0, [ct, pet])
    app._series_catalog.update(scan)
    app.panelController._update_series_record(scan)
    old = ct if modality == "CT" else pet
    ws.createTab(old.series_instance_uid, "Reference", "mpr")
    tab = ws.activeTab
    wait_until(lambda: ws.activeLoadState.status == "ready")
    layout = tab.mprLayout
    layout.setLayout("quad")
    layout.activate()
    view = layout.volumeViewport
    wait_until(lambda: view.exportReady and export.canExportPng, timeout=30000)
    assert ws.activeViewport is view and not view.snapshot_image().isNull()
    retired = view._host
    if hidden:
        layout.setLayout("right")

    ws.renderRequested.disconnect(app.render_service.submit)
    requests = []
    ws.renderRequested.connect(requests.append)
    new = _extend_series(old, tmp_path)
    refresh = ws.prepare_series_refresh([(old, new)])
    app._series_catalog.update(DicomFolderScanSnapshot(tmp_path, 4, 4, 0, [new]))
    refresh()
    if hidden:
        layout.setLayout("quad")
        layout.activate()
    assert requests and view.loadState == "loading" and view.volume is None
    assert not view.exportReady and not export.canExportPng
    for failed in list(requests):
        ws.handleRenderFailure(RenderFailure(request_id=failed.request_id, viewport_id=failed.viewport_id,
                                             error=OSError("private-source")))
    requests.clear()
    retry = find(window, "retryMprReference")
    assert view.loadState == "error" and "private-source" not in view.errorMessage
    wait_until(lambda: view._host is None)
    assert retired._disposed and retired.backend.volume is None and retired.backend.mapper is None
    assert not view.exportReady and not export.canExportPng
    with pytest.raises(ValueError):
        view.snapshot_image()

    # After a whole-grid failure either the reference or a failed slice
    # can initiate the same retry. The other control must stop offering it.
    click(window, find(window, "retryFailedReconstruction") if hidden else retry)
    assert len(requests) == (3 if modality == "CT" else 1)
    assert view.loadState == "loading" and not layout.canRetryReference
    assert not retry.isVisible() and not view.exportReady
    layout.activate()
    for request in requests:
        app.render_service.submit(request)
    wait_until(lambda: view.exportReady and export.canExportPng and all(
        v.loadState == "ready" for v in tab.viewports_by_id.values()), timeout=30000)
    assert ws.activeViewport is view and view.volume.geometry.slice_count == 4
    assert view.viewport_config.series_meta.slice_count == 4
    assert not view.snapshot_image().isNull() and not warnings


@pytest.mark.skipif(os.environ.get("VOXPLANE_NATIVE_QA") != "1", reason="Requires native desktop OpenGL")
def test_native_reference_png_uses_current_outlines_before_next_draw(scene, tmp_path, monkeypatch):
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QFileDialog
    from test_four_d import _cross_series_four_d
    from voxplane.model import DicomFolderScanSnapshot

    _, app, warnings = scene
    records = _cross_series_four_d(tmp_path)
    scan = DicomFolderScanSnapshot(tmp_path, 6, 6, 0, records)
    app._series_catalog.update(scan)
    app.panelController._update_series_record(scan)
    ws, export = app.workspaceController, app.exportController
    ws.createTab(records[0].series_instance_uid, "4D CT", "4d")
    tab = ws.activeTab
    ready(tab)
    layout = tab.mprLayout
    layout.setLayout("quad")
    layout.setReferenceMode("planes")
    layout.activate()
    view = layout.volumeViewport
    wait_until(lambda: view.exportReady and export.canExportPng and not view._host._dirty, timeout=30000)
    assert ws.activeViewport is view

    for mode, directions in (("hidden", True), ("point", False), ("planes", True)):
        before = view.snapshot_image(directions=directions)
        path = tmp_path / (mode + ".png")
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(path), "PNG"))
        # Stay in the same event turn. The coalesced VTK draw has not run.
        layout.setReferenceMode(mode)
        export.exportScreenshot(None, None, {"anonymous": False, "directions": directions})
        assert path.is_file() and not export.isError
        saved = QImage(str(path)).convertToFormat(before.format())
        wait_until(lambda: not view._host._dirty and view.exportReady)
        settled = view.snapshot_image(directions=directions)
        assert before != settled and saved == settled
    assert not warnings


@pytest.mark.skipif(os.environ.get("VOXPLANE_NATIVE_QA") != "1", reason="Requires native desktop OpenGL")
def test_native_reference_capture_waits_for_committed_phase(scene, tmp_path, monkeypatch):
    from test_four_d import _cross_series_four_d
    from voxplane.model import DicomFolderScanSnapshot

    _, app, warnings = scene
    records = _cross_series_four_d(tmp_path)
    scan = DicomFolderScanSnapshot(tmp_path, 6, 6, 0, records)
    app._series_catalog.update(scan)
    app.panelController._update_series_record(scan)
    ws, export = app.workspaceController, app.exportController
    ws.createTab(records[0].series_instance_uid, "4D CT", "4d")
    tab = ws.activeTab
    ready(tab)
    tab.mprLayout.setLayout("quad")
    tab.mprLayout.activate()
    view = tab.mprLayout.volumeViewport
    wait_until(lambda: view.exportReady and export.canExportPng, timeout=30000)
    assert ws.activeViewport is view and (view.volume.modality_pixels == 10).all()
    assert not view.snapshot_image().isNull()
    gate, entered = Event(), Event()
    host = view._host
    actual = host.backend.preparation_request

    def delay(volume):
        fn, args = actual(volume)

        def prepare(*args):
            entered.set()
            if not gate.wait(15):
                raise RuntimeError("Timed out waiting for the second 3D texture")
            return fn(*args)

        return prepare, args

    monkeypatch.setattr(host.backend, "preparation_request", delay)
    ws.renderRequested.disconnect(app.render_service.submit)
    requests = []
    ws.renderRequested.connect(requests.append)
    tab.setPhaseIndex(1)
    assert len(requests) == 3
    first = requests.pop()
    app.render_service.submit(first)
    wait_until(lambda: first.request_id not in tab._active_mpr_requests)
    assert tab.currentPhaseIndex == 0 and (view.volume.modality_pixels == 10).all()
    assert not view.exportReady and not export.canExportPng
    with pytest.raises(ValueError):
        view.snapshot_image()
    for request in requests:
        app.render_service.submit(request)
    try:
        wait_until(lambda: tab.currentPhaseIndex == 1 and entered.is_set(), timeout=10000)
        assert not view.exportReady and not export.canExportPng
        assert (host.backend.volume.modality_pixels == 10).all()
        assert (view.volume.modality_pixels == 20).all()
        old_title = host.backend.mpr_reference.title.GetInput()
        view.begin_drag((300., 200.), (600., 400.))
        blocked = view._marker_drag is None
        view.cancel_drag()
    finally:
        gate.set()
    wait_until(lambda: tab.currentPhaseIndex == 1 and view.exportReady and export.canExportPng,
               timeout=30000)
    assert (view.volume.modality_pixels == 20).all()
    assert all((v._modality_pixel == 20).all() for v in tab.viewports_by_id.values())
    assert not view.snapshot_image().isNull() and not warnings
    assert blocked
    assert "1 / 3" in old_title and "2 / 3" in host.backend.mpr_reference.title.GetInput()
    view.begin_drag((300., 200.), (600., 400.))
    assert view._marker_drag is not None
    view.cancel_drag()


def test_registered_pet_cannot_silently_use_a_new_grid(qt_app, paired_series):
    _, ct, pet = paired_series
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        ws, panel = app.workspaceController, app.panelController
        files = [*pet.instances[1:], *ct.instances]
        assert panel.importUrls([QUrl.fromLocalFile(str(i.path)) for i in files])
        wait_until(lambda: not panel.scanning)
        if panel.importTaskOpen:
            panel.closeImportTask()
        ws.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
        tab = ws.activeTab
        wait_until(lambda: tab.ready)
        tab.setRegistrationActive(True)
        tab.setRegistrationParameters([1.5, 0., 0., 0., 0., 0.])
        wait_until(lambda: tab._committed_request == tab._requested)
        assert tab.registrationParameters[0] == pytest.approx(1.5)
        original = tab._last_result
        _import_extra(panel, pet.instances[0].path)
        assert panel.importError
        assert len(app._series_catalog.get_series(pet.series_instance_uid).instances) == 2
        assert tab._last_result is original and tab.registrationParameters[0] == pytest.approx(1.5)
    finally:
        app.shutdown()


@pytest.mark.parametrize("plane", ["axial", "sagittal", "coronal"])
@pytest.mark.parametrize("retained", [False, True])
def test_orthogonal_cell_supplement_restores_its_actual_measurement_plane(partial_stack, tmp_path, plane, retained):
    app, full, stack, mid = partial_stack
    ws, doc = app.workspaceController, app.workspaceDocumentController
    tab = ws.activeTab
    tab.twoDLayout.setMode(0, plane)
    view = tab.activeViewport
    assert view is not stack
    wait_until(lambda: view.loadState == "ready" and not view.render_pending)
    marker = draw_length(view)
    measure = view._measure_controller
    original = measure.frame_key
    assert measure._visible(measure._measurements[marker])
    tab.historyController.capture()
    tab.twoDLayout.setMode(0, "stack")
    if retained:
        assert ws.closeTab(ws.activeTabId)
    prepend(app, full)
    if retained:
        assert doc.reopenLastClosed()
        finish(doc)
        tab = ws.activeTab
    tab.twoDLayout.setMode(0, plane)
    view = tab.activeViewport
    wait_until(lambda: view.loadState == "ready" and not view.render_pending)
    assert view._voi_volume.geometry.slice_count == 3
    assert view.viewport_config.series_meta.slice_count == 3
    assert view.coverageLimited == (plane != "axial")
    measure = view._measure_controller
    assert measure.frame_key[3:] == original[3:]
    assert measure._visible(measure._measurements[marker])
    if not retained:
        tab.historyController.undo()
        assert marker not in measure._measurements
        tab.historyController.redo()
        assert measure._visible(measure._measurements[marker])
    saved = tmp_path / "cell.voxworkspace"
    assert doc.save_to(saved)
    finish(doc)
    assert doc.restore_from(saved)
    finish(doc)
    view = ws.activeViewport
    wait_until(lambda: view.loadState == "ready" and not view.render_pending)
    measure = view._measure_controller
    assert measure._visible(measure._measurements[marker])
    assert measure.frame_key[3:] == original[3:]
    report = app.exportController.measurementReport
    assert report.export_to(tmp_path / "cell.pdf", format="pdf", include_images=True)
    finish(report)


def test_changed_mip_cannot_reuse_an_old_text_observation(partial_mpr, tmp_path):
    import pydicom
    import numpy as np
    app, full = partial_mpr
    ws = app.workspaceController
    tab = ws.activeTab
    view = tab.activeViewport
    tab.toolController.setMprProjectionEnabled(True)
    tab.toolController.setMprProjectionMode("mip")
    tab.toolController.setMprThickness("axial", 20)
    ready(tab)
    notes = view._text_annotation_controller
    notes.setAnnotationText("original projection")
    assert notes.beginAnnotation(11, 10)
    notes.finishAnnotation(23, 18)
    assert notes.annotationItems
    path = full.instances[0].path
    ds = pydicom.dcmread(path)
    ds.PixelData = np.full_like(ds.pixel_array, 1800).tobytes()
    ds.save_as(path, enforce_file_format=True)
    prepend(app, full)
    ready(tab)
    assert not notes.annotationItems
    assert len(notes._annotations) == 1
    doc = app.workspaceDocumentController
    saved = tmp_path / "changed-slab.voxworkspace"
    assert doc.save_to(saved)
    finish(doc)
    assert doc.restore_from(saved)
    finish(doc)
    ready(ws.activeTab)
    assert not ws.activeViewport._text_annotation_controller.annotationItems
    for fmt, images in [("csv", False), ("pdf", False), ("pdf", True)]:
        report = app.exportController.measurementReport
        target = tmp_path / ("slab." + fmt)
        target.write_bytes(b"old")
        report.export_to(target, format=fmt, include_images=images, anonymous=False)
        wait_until(lambda: not report.busy)
        assert report.isError and "M001" in report.message
        assert target.read_bytes() == b"old"


def test_supplement_is_only_applied_after_final_grid_validation(partial_mpr, tmp_path, monkeypatch):
    import pydicom
    from voxplane.ui.workers.dicom_scan_worker import DicomScanWorker
    app, full = partial_mpr
    panel = app.panelController
    uid = full.series_instance_uid
    previous = app._series_catalog.get_series(uid)
    incoming = full.instances[0].path
    incompatible = tmp_path / "z.dcm"
    ds = pydicom.dcmread(incoming)
    ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = "2.25.1840253107"
    ds.ImagePositionPatient = [0, 0, 40]
    ds.InstanceNumber = 100
    ds.save_as(incompatible, enforce_file_format=True)
    monkeypatch.setattr(DicomScanWorker, "process_report_interval", 0.)
    seen = []
    panel.seriesChanged.connect(seen.append)
    assert panel.importUrls([QUrl.fromLocalFile(str(p)) for p in (incoming, incompatible)])
    wait_until(lambda: not panel.scanning)
    assert panel.importError and not seen
    assert app._series_catalog.get_series(uid) is previous
    assert app.workspaceController.activeViewport.sliceCount == 2


@pytest.mark.skipif(os.environ.get("VOXPLANE_NATIVE_QA") != "1", reason="Requires native desktop OpenGL")
@pytest.mark.parametrize("modality", ["CT", "PT", "fusion"])
def test_native_texture_capacity_precedes_large_grid_preparation(scene, paired_series, tmp_path,
                                                               monkeypatch, modality):
    from voxplane.model import DicomFolderScanSnapshot
    from voxplane.ui.volume_render_backend import VolumeRenderBackend
    from voxplane.ui.pet_volume_render_backend import PetVolumeRenderBackend

    _, app, warnings = scene
    _, ct, pet = paired_series
    ws = app.workspaceController
    scan = DicomFolderScanSnapshot(tmp_path, 6, 6, 0, [ct, pet])
    app._series_catalog.update(scan)
    app.panelController._update_series_record(scan)
    # Exercise the long-series branch with an inexpensive 3 x 4 x 4 grid.
    monkeypatch.setattr(VolumeRenderBackend, "_PROBE_MIN_BYTES", 1)
    monkeypatch.setattr(VolumeRenderBackend, "_read_texture_limit", lambda self: 4)
    calls, probes = [], []

    def accepts(backend, shape):
        probes.append((shape, backend.volume is None, ws.activeViewport.exportReady))
        return max(shape) <= 3

    monkeypatch.setattr(VolumeRenderBackend, "_can_allocate_texture", accepts)
    cls = PetVolumeRenderBackend if modality == "fusion" else VolumeRenderBackend
    prepare = cls.preparation_request

    def observe(backend, volume):
        calls.append((backend.texture_limit_for(volume), ws.activeViewport.exportReady))
        return prepare(backend, volume)

    monkeypatch.setattr(cls, "preparation_request", observe)
    if modality == "fusion":
        ws.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
        wait_until(lambda: ws.activeTab.outputReady, timeout=20000)
        ws.activeTab.openVolumeView()
    else:
        study = ct if modality == "CT" else pet
        ws.createTab(study.series_instance_uid, modality, "3d")
    view = ws.activeViewport
    wait_until(lambda: view.exportReady or view.loadState == "error", timeout=30000)
    assert view.exportReady, view.errorMessage
    assert calls == [(3, False)]
    assert probes[0] == ((3, 4, 4), True, False)
    assert all(blank and not export for _, blank, export in probes)
    backend = view._host.backend
    for port in range(2 if modality == "fusion" else 1):
        assert backend.mapper.GetInputDataObject(port, 0).GetDimensions() == (3, 3, 3)
    assert backend._preview_grids and not view.snapshot_image().isNull()
    assert not warnings


@pytest.mark.skipif(os.environ.get("VOXPLANE_NATIVE_QA") != "1", reason="Requires native desktop OpenGL")
def test_native_capacity_failure_does_not_publish_or_prepare_a_frame(scene, paired_series, tmp_path, monkeypatch):
    from voxplane.model import DicomFolderScanSnapshot
    from voxplane.ui.volume_render_backend import VolumeRenderBackend

    _, app, warnings = scene
    _, ct, pet = paired_series
    ws = app.workspaceController
    scan = DicomFolderScanSnapshot(tmp_path, 6, 6, 0, [ct, pet])
    app._series_catalog.update(scan)
    app.panelController._update_series_record(scan)
    monkeypatch.setattr(VolumeRenderBackend, "_PROBE_MIN_BYTES", 1)
    monkeypatch.setattr(VolumeRenderBackend, "_read_texture_limit", lambda self: 4)
    probes, preparations = [], []
    prepare = VolumeRenderBackend.preparation_request

    def reject(backend, shape):
        probes.append((shape, backend.volume is None))
        return False

    def observe(backend, volume):
        preparations.append(volume)
        return prepare(backend, volume)

    monkeypatch.setattr(VolumeRenderBackend, "_can_allocate_texture", reject)
    monkeypatch.setattr(VolumeRenderBackend, "preparation_request", observe)
    ws.createTab(ct.series_instance_uid, "CT", "3d")
    view = ws.activeViewport
    wait_until(lambda: view.loadState == "error" or view.exportReady, timeout=30000)
    assert view.loadState == "error" and view.errorMessage
    assert probes and all(blank for _, blank in probes)
    assert not preparations and not view.exportReady and not app.exportController.canExportPng
    assert ws.closeTab(ws.activeTabId)
    monkeypatch.setattr(VolumeRenderBackend, "_can_allocate_texture", lambda self, shape: True)
    ws.createTab(ct.series_instance_uid, "CT", "3d")
    fresh = ws.activeViewport
    wait_until(lambda: fresh.loadState == "error" or fresh.exportReady, timeout=30000)
    assert fresh is not view and fresh.exportReady, fresh.errorMessage
    assert len(preparations) == 1 and preparations[0] is fresh.volume
    assert not fresh.snapshot_image().isNull() and not warnings


@pytest.mark.skipif(os.environ.get("VOXPLANE_NATIVE_QA") != "1", reason="Requires native desktop OpenGL")
def test_native_fusion_capacity_retry_reuses_host_before_preparing(scene, paired_series, tmp_path, monkeypatch):
    from voxplane.model import DicomFolderScanSnapshot
    from voxplane.ui.pet_volume_render_backend import PetVolumeRenderBackend

    _, app, warnings = scene
    _, ct, pet = paired_series
    ws = app.workspaceController
    scan = DicomFolderScanSnapshot(tmp_path, 6, 6, 0, [ct, pet])
    app._series_catalog.update(scan)
    app.panelController._update_series_record(scan)
    queries, preparations = [], []
    prepare = PetVolumeRenderBackend.preparation_request

    def read_limit(backend):
        queries.append(backend)
        if len(queries) == 1:
            raise RuntimeError("capacity query failed")
        return 3

    def observe(backend, volume):
        preparations.append((len(queries), backend.texture_limit_for(volume), ws.activeViewport.exportReady))
        return prepare(backend, volume)

    monkeypatch.setattr(PetVolumeRenderBackend, "_PROBE_MIN_BYTES", 1)
    monkeypatch.setattr(PetVolumeRenderBackend, "_read_texture_limit", read_limit)
    monkeypatch.setattr(PetVolumeRenderBackend, "preparation_request", observe)
    ws.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
    wait_until(lambda: ws.activeTab.outputReady, timeout=20000)
    ws.activeTab.openVolumeView()
    view = ws.activeViewport
    wait_until(lambda: view.loadState == "error" and view._native_owner is None, timeout=30000)
    host = view._host
    assert "capacity query failed" in view.errorMessage and queries == [host.backend]
    assert not preparations and not view.exportReady and not app.exportController.canExportPng

    view.retry()
    wait_until(lambda: view.exportReady or view.loadState == "error", timeout=30000)
    assert view.exportReady, view.errorMessage
    assert view._host is host and queries == [host.backend, host.backend]
    assert preparations == [(2, 3, False)]
    for port in (0, 1):
        assert host.backend.mapper.GetInputDataObject(port, 0).GetDimensions() == (3, 3, 3)
    assert not view.snapshot_image().isNull() and not warnings


@pytest.mark.skipif(os.environ.get("VOXPLANE_NATIVE_QA") != "1", reason="Requires native desktop OpenGL")
@pytest.mark.parametrize("modality", ["CT", "PT"])
def test_native_crop_waits_for_new_mask_before_export(scene, paired_series, tmp_path, monkeypatch, modality):
    import numpy as np
    from PySide6.QtCore import QTimer
    from vtkmodules.util.numpy_support import vtk_to_numpy
    from voxplane.model import DicomFolderScanSnapshot
    from voxplane.ui import volume_render_backend

    window, app, warnings = scene
    _, ct, pet = paired_series
    series = ct if modality == "CT" else pet
    scan = DicomFolderScanSnapshot(tmp_path, 6, 6, 0, [ct, pet])
    app._series_catalog.update(scan)
    app.panelController._update_series_record(scan)
    ws, export = app.workspaceController, app.exportController
    ws.createTab(series.series_instance_uid, modality, "3d")
    view = ws.activeViewport
    wait_until(lambda: view.exportReady and export.canExportPng, timeout=30000)
    host = view._host
    before = view.snapshot_image()
    monkeypatch.setattr(host.backend, "_ASYNC_MASK_VOXELS", 1)
    prepare = volume_render_backend.prepare_edit_mask
    entered, release, tick = Event(), Event(), Event()

    def delayed(*args):
        entered.set()
        assert release.wait(8)
        return prepare(*args)

    monkeypatch.setattr(volume_render_backend, "prepare_edit_mask", delayed)
    try:
        ws.activeTab.toolController.activateTool("volume-crop")
        view.begin_drag((0, 0), (640, 480))
        for point in ((320, 0), (320, 480), (0, 480)):
            view.update_drag(point)
        view.end_drag()
        assert view.editBusy and not view.exportReady and not export.canExportPng
        wait_until(entered.is_set)
        QTimer.singleShot(0, tick.set)
        wait_until(tick.is_set)
        assert view.hasCrop and view.editBusy and not export.canExportPng
        assert not host.frame_ready and not view.exportReady
        with pytest.raises(ValueError):
            view.snapshot_image()
    finally:
        release.set()
    wait_until(lambda: view.exportReady and export.canExportPng, timeout=15000)
    assert not view.editBusy and host.frame_ready
    vtk_mask = host.backend.mapper.GetMaskInput().GetPointData().GetScalars()
    expected = np.uint8(255) * view.crop_mask
    assert expected.min() == 0 and expected.max() == 255
    np.testing.assert_array_equal(vtk_to_numpy(vtk_mask), expected.ravel())
    after = view.snapshot_image()
    assert before != after and after.save(str(tmp_path / f"{modality}-cropped.png"))
    view.resetCrop()
    wait_until(lambda: host.backend.mapper.GetMaskInput() is None and view.exportReady)
    assert view.snapshot_image() == before and not warnings


@pytest.mark.skipif(os.environ.get("VOXPLANE_NATIVE_QA") != "1", reason="Requires native desktop OpenGL")
@pytest.mark.parametrize("modality", ["CT", "PT"])
def test_native_dense_crop_redo_decompresses_off_thread_and_rejects_cancelled_draw(
        scene, paired_series, tmp_path, monkeypatch, modality):
    import numpy as np
    from threading import get_ident
    from PySide6.QtCore import QTimer
    from vtkmodules.util.numpy_support import vtk_to_numpy
    from voxplane.core import volume_edit_storage as storage
    from voxplane.model import DicomFolderScanSnapshot

    _, app, warnings = scene
    _, ct, pet = paired_series
    series = ct if modality == "CT" else pet
    scan = DicomFolderScanSnapshot(tmp_path, 6, 6, 0, [ct, pet])
    app._series_catalog.update(scan)
    app.panelController._update_series_record(scan)
    ws, export = app.workspaceController, app.exportController
    ws.createTab(series.series_instance_uid, modality, "3d")
    view = ws.activeViewport
    wait_until(lambda: view.exportReady and export.canExportPng, timeout=30000)
    backend = view._host.backend
    monkeypatch.setattr(backend, "_ASYNC_MASK_VOXELS", 1)
    monkeypatch.setattr(storage, "_PACK_THRESHOLD", 1)
    before = view.snapshot_image()
    history = ws.activeTab.historyController
    expected = np.indices(view.volume.modality_pixels.shape).sum(axis=0) < 3
    view._start_edit("crop", lambda: expected)
    wait_until(lambda: view.exportReady and history.canUndo)
    cropped = view.snapshot_image()
    assert cropped != before
    history.undo()
    wait_until(lambda: view.exportReady and backend.mapper.GetMaskInput() is None)
    assert view.snapshot_image() == before

    gui = get_ident()
    entered, release, tick, done = Event(), Event(), Event(), Event()
    original = storage.decode_bits
    calls = []

    def delayed(*args):
        calls.append(get_ident())
        entered.set()
        assert get_ident() != gui and release.wait(8)
        try:
            return original(*args)
        finally:
            done.set()

    monkeypatch.setattr(storage, "decode_bits", delayed)
    try:
        history.redo()
        wait_until(entered.is_set)
        QTimer.singleShot(0, tick.set)
        wait_until(tick.is_set)
        assert view.editBusy and not view.exportReady and not export.canExportPng
        with pytest.raises(ValueError):
            view.snapshot_image()
        history.undo()
    finally:
        release.set()
    wait_until(lambda: done.is_set() and view.exportReady and export.canExportPng)
    assert not view.hasCrop and backend.mapper.GetMaskInput() is None
    assert view.snapshot_image() == before
    history.redo()
    wait_until(lambda: view.exportReady and export.canExportPng)
    assert len(calls) == 2 and gui not in calls
    pixels = backend.mapper.GetMaskInput().GetPointData().GetScalars()
    np.testing.assert_array_equal(vtk_to_numpy(pixels), expected.ravel() * np.uint8(255))
    assert view.snapshot_image() == cropped and not warnings
