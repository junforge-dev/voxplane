"""Supplementing a live stack must keep existing results attached to their image."""
from dataclasses import replace
import csv

import pytest
from PySide6.QtCore import QUrl

from test_dicom_tags import qt_app, wait_until
from test_workspace_persistence import draw_length
from test_source_integrity import scanned_ct, change_file
from test_workspace_integrity import replace_value, finish
from voxplane.ui.app_controller import AppController
from voxplane.ui.dicom_image_provider import DicomImageProvider
from voxplane.ui.workspace_results import collect_results
from voxplane.model import DicomFolderScanSnapshot, ToolType, WindowLevel


@pytest.fixture
def partial_stack(qt_app, tmp_path, request):
    full = scanned_ct(tmp_path)
    if flag := getattr(request, "param", None):
        import pydicom
        path = full.instances[1].path
        header = pydicom.dcmread(path)
        setattr(header, flag, "YES")
        header.save_as(path, enforce_file_format=True)
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        panel = app.panelController
        assert panel.importUrls([QUrl.fromLocalFile(str(i.path)) for i in full.instances[1:]])
        wait_until(lambda: not panel.scanning)
        if panel.importTaskOpen:
            panel.closeImportTask()
        ws = app.workspaceController
        if not ws.activeViewport:
            panel.openSeriesView(full.series_instance_uid, "2d")
        wait_until(lambda: ws.activeViewport and ws.activeViewport.loadState == "ready")
        view = ws.activeViewport
        view.setSliceIndex(0)
        wait_until(lambda: view._frame_meta.slice_index == 0 and not view.render_pending)
        assert view.sliceCount == 2
        mid = draw_length(view)
        ws.activeTab.historyController.capture()
        yield app, full, view, mid
    finally:
        app.shutdown()


def prepend(app, full):
    panel = app.panelController
    assert panel.importUrls([QUrl.fromLocalFile(str(full.instances[0].path))])
    wait_until(lambda: not panel.scanning)
    if panel.importTaskOpen:
        panel.closeImportTask()
    assert len(app._series_catalog.get_series(full.series_instance_uid).instances) == 3


@pytest.mark.parametrize("rescan", ["prepend", "same-file", "renamed"])
def test_relocation_collision_then_prepend_preserves_measured_slice(partial_stack, tmp_path, rescan):
    from shutil import copyfile

    app, full, view, mid = partial_stack
    ws = app.workspaceController
    before = full.instances[1]
    expected = view._modality_pixel.copy()
    doc = app.workspaceDocumentController
    path = tmp_path / "original.vxp"
    assert doc.save_to(path)
    finish(doc)
    # Same SOP and file-meta UID, different pixels. The extra file was
    # present in the relocation folder but was never a saved source.
    extra = copyfile(before.path, tmp_path / "unrelated.dcm")
    replace_value(extra, "pixels")
    assert doc.restore_from(path, extra_paths=[extra])
    finish(doc)
    wait_until(lambda: ws.activeViewport and ws.activeViewport.loadState == "ready"
               and not ws.activeViewport.render_pending)
    view = ws.activeViewport
    assert view.sliceIndex == 0 and view.sliceCount == 2
    assert app._series_catalog.get_series(full.series_instance_uid).instances[0].path == before.path
    assert view._frame_meta.instance_meta.sop_instance_uid == before.sop_instance_uid
    assert (view._modality_pixel == expected).all()
    source = before.path
    inputs = [full.instances[0].path]
    if rescan != "prepend":
        if rescan == "renamed":
            source = source.rename(tmp_path / "relocated.dcm")
        inputs.append(source)
    panel = app.panelController
    assert panel.importUrls([QUrl.fromLocalFile(str(p)) for p in inputs])
    wait_until(lambda: not panel.scanning and not view.render_pending)
    assert not panel.importError, panel.statusMessage
    assert (view.sliceCount, view.sliceIndex) == (3, 1)
    current = app._series_catalog.get_series(full.series_instance_uid)
    assert current.instances[1].path == source
    assert view._frame_meta.instance_meta.sop_instance_uid == before.sop_instance_uid
    assert (view._modality_pixel == expected).all()
    measure = view._measure_controller
    item = measure._measurements[mid]
    assert item.sop_instance_uid == before.sop_instance_uid and item.slice_index == 1
    assert measure._visible(item) and measure.frame_for(mid)[2] == 1
    assert measure.source(mid)["parameters"]["slice_index"] == 1
    assert current.instances[1].content_digest


def test_add_earlier_slice_keeps_the_original_frame_measurement_and_history(partial_stack, tmp_path):
    app, full, view, mid = partial_stack
    ws = app.workspaceController
    measure = view._measure_controller
    old = measure._measurements[mid]
    assert old.sop_instance_uid == full.instances[1].sop_instance_uid
    prepend(app, full)
    wait_until(lambda: not view.render_pending)
    assert (view.sliceCount, view.sliceIndex) == (3, 1)
    assert view.viewport_config.series_meta.slice_count == 3
    assert view._frame_meta.instance_meta.sop_instance_uid == old.sop_instance_uid
    item = measure._measurements[mid]
    assert item == replace(old, slice_index=1) and measure._visible(item)
    assert measure.source(mid)["parameters"]["slice_index"] == 1
    assert measure.frame_for(mid)[2] == 1
    assert collect_results(ws, app._series_catalog, "workspace")[0]["status"] == "ready"
    history = ws.activeTab.historyController
    history.undo()
    assert not measure._measurements
    history.redo()
    assert measure._measurements[mid] == item and measure._visible(item)
    view.setSliceIndex(0)
    wait_until(lambda: view._frame_meta.slice_index == 0 and not view.render_pending)
    assert not measure._visible(item)
    view.setSliceIndex(1)
    wait_until(lambda: view._frame_meta.slice_index == 1 and not view.render_pending)
    assert measure._visible(item)
    report = app.exportController.measurementReport
    path = tmp_path / "new-order.csv"
    assert report.export_to(path, format="csv")
    finish(report)
    assert list(csv.reader(path.read_text(encoding="utf-8-sig").splitlines()))[1][5] == "2"
    doc = app.workspaceDocumentController
    save = tmp_path / "supplemented.voxworkspace"
    assert doc.save_to(save)
    finish(doc)
    assert doc.restore_from(save)
    finish(doc)
    restored = ws.activeViewport
    wait_until(lambda: not restored.render_pending)
    assert restored.sliceIndex == 1 and restored._measure_controller._visible(item)
    assert restored._measure_controller._measurements[mid] == item


@pytest.mark.parametrize("format,images", [("csv", False), ("pdf", False), ("pdf", True)])
@pytest.mark.parametrize("swap", ["catalog", "pixels", "patient"])
def test_unverified_2d_rows_cannot_replace_an_existing_report(partial_stack, tmp_path, swap, format, images):
    app, full, view, mid = partial_stack
    report = app.exportController.measurementReport
    path = tmp_path / ("output." + format)
    path.write_bytes(b"previous report")
    if swap == "catalog":
        # Simulate a retained legacy row or a catalog refresh without view migration.
        app._series_catalog.update(DicomFolderScanSnapshot(tmp_path, 3, 3, 0, [full]))
    elif swap == "pixels":
        replace_value(full.instances[1].path, "pixels")
    else:
        change_file(full.instances[1].path)
    report.export_to(path, format=format, include_images=images)
    wait_until(lambda: not report.busy, timeout=10000)
    assert report.isError and not report.resultPath
    assert path.read_bytes() == b"previous report"
    assert str(tmp_path) not in report.message


def test_unaffected_selection_can_be_exported_after_partial_file_replacement(partial_stack, tmp_path):
    app, full, view, mid = partial_stack
    view.setSliceIndex(1)
    wait_until(lambda: view._frame_meta.slice_index == 1 and not view.render_pending)
    draw_length(view)
    report = app.exportController.measurementReport
    selected = report.availableResults(False)[0]["id"]
    replace_value(full.instances[2].path, "pixels")
    path = tmp_path / "selected.csv"
    assert report.export_to(path, format="csv", selected_ids=[selected])
    finish(report)
    assert len(path.read_text(encoding="utf-8-sig").splitlines()) == 2


def test_prepend_moves_text_with_its_frame_and_keeps_history(partial_stack):
    app, full, view, mid = partial_stack
    annotations = view._text_annotation_controller
    annotations.setAnnotationText("marker")
    assert annotations.beginAnnotation(11, 10)
    annotations.finishAnnotation(23, 18)
    history = app.workspaceController.activeTab.historyController
    history.capture()
    prepend(app, full)
    wait_until(lambda: not view.render_pending)
    note, = annotations._annotations.values()
    assert note.slice_index == 1 and note.frame_key == annotations._frame_key
    history.undo()
    assert not annotations._annotations
    assert view._measure_controller._measurements[mid].slice_index == 1
    history.redo()
    assert list(annotations._annotations.values()) == [note]


def test_retained_tab_reopens_with_supplemented_frame_numbers(partial_stack):
    app, full, view, mid = partial_stack
    ws = app.workspaceController
    doc = app.workspaceDocumentController
    assert ws.closeTab(ws.activeTabId)
    prepend(app, full)
    assert doc.closedTabCount and doc.reopenLastClosed()
    finish(doc)
    current = ws.activeViewport
    wait_until(lambda: not current.render_pending)
    assert current.sliceIndex == 1 and current.sliceCount == 3
    item = current._measure_controller._measurements[mid]
    assert item.slice_index == 1 and current._measure_controller._visible(item)


@pytest.mark.parametrize("mode", ["prepend", "copy", "duplicate_uid"])
def test_closed_stack_reset_follows_the_original_image_after_prepend(partial_stack, tmp_path, mode):
    app, full, view, mid = partial_stack
    ws, doc, panel = app.workspaceController, app.workspaceDocumentController, app.panelController
    original = full.instances[1].path
    baseline = view.viewport_state.window, view.prefer_voi_lut
    # The saved image and window differ from the ones reset should return to.
    view.setSliceIndex(1)
    wait_until(lambda: view._frame_meta.slice_index == 1 and not view.render_pending)
    view.applyWindowPreset(100, 800)
    wait_until(lambda: not view.render_pending)
    assert ws.closeTab(ws.activeTabId)
    paths = [full.instances[0].path]
    if mode != "prepend":
        other = tmp_path / "other.dcm"
        other.write_bytes(original.read_bytes())
        if mode == "duplicate_uid":
            replace_value(other, "pixels")
        else:
            original = other
        paths.append(other)
    assert panel.importUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    wait_until(lambda: not panel.scanning)
    assert not panel.importError, panel.statusMessage
    if mode != "prepend":
        saved = tmp_path / "closed.voxworkspace"
        assert doc.save_to(saved)
        finish(doc)
        assert doc.restore_from(saved)
        finish(doc)
    assert doc.reopenLastClosed()
    finish(doc)
    current = ws.activeViewport
    wait_until(lambda: not current.render_pending)
    instances = app._series_catalog.get_series(full.series_instance_uid).instances
    assert instances[current._frame_meta.slice_index].path == full.instances[2].path
    assert current.viewport_state.window == WindowLevel(100, 800)
    current.reset_tool_state(ToolType.SCROLL)
    wait_until(lambda: not current.render_pending)
    source = instances[current._frame_meta.slice_index]
    assert source.path == original
    assert current.displayed_revision == source.source_revision
    assert current.viewport_state.window == WindowLevel(100, 800)
    assert current._measure_controller._visible(current._measure_controller._measurements[mid])
    current.reset_tool_state(ToolType.WINDOW)
    wait_until(lambda: not current.render_pending)
    assert (current.viewport_state.window, current.prefer_voi_lut) == baseline


@pytest.mark.parametrize("retained", [False, True])
@pytest.mark.parametrize("saved", [False, True])
def test_copy_and_uid_collision_together_require_a_verified_old_source(partial_stack, tmp_path, retained, saved):
    app, full, _, mid = partial_stack
    ws, doc, panel = app.workspaceController, app.workspaceDocumentController, app.panelController
    doc._autosave.stop()
    original = full.instances[1]
    if retained:
        assert ws.closeTab(ws.activeTabId)
    if saved:
        assert doc.save_to(tmp_path / "before.voxworkspace")
        finish(doc)
    copy, conflict = tmp_path / "copy.dcm", tmp_path / "conflict.dcm"
    for path in (copy, conflict):
        path.write_bytes(original.path.read_bytes())
    replace_value(conflict, "pixels")
    paths = [full.instances[0].path, copy, conflict]
    assert panel.importUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    wait_until(lambda: not panel.scanning)
    # Windows filesystems without a journal already have a content digest.
    verified = saved or isinstance(original.source_revision.change, str)
    assert panel.importConflict == (not verified), panel.statusMessage
    instances = app._series_catalog.get_series(full.series_instance_uid).instances
    assert len(instances) == (4 if verified else 2)
    if retained:
        assert doc.reopenLastClosed()
        finish(doc)
    current = ws.activeViewport
    wait_until(lambda: not current.render_pending)
    source = instances[current._frame_meta.slice_index]
    assert source.path == (copy if verified else original.path)
    assert current.displayed_revision == source.source_revision
    current.setSliceIndex(len(instances) - 1)
    wait_until(lambda: not current.render_pending)
    current.reset_tool_state(ToolType.SCROLL)
    wait_until(lambda: not current.render_pending)
    assert current.displayed_revision == source.source_revision
    assert current._measure_controller._visible(current._measure_controller._measurements[mid])


@pytest.mark.parametrize("mode", ["changed", "missing"])
def test_render_failure_retires_previous_pixels_and_allows_navigation_back(partial_stack, mode):
    from voxplane.model import MeasurementKind
    app, full, view, mid = partial_stack
    target = full.instances[-1].path
    if mode == "changed":
        change_file(target)
    else:
        target.unlink()
    assert view.imageSource and view._frame_meta is not None
    view.setSliceIndex(1)
    wait_until(lambda: not view.render_pending)
    assert view.loadState == "error" and view.errorMessage
    assert not view.imageSource and not view.scalarDisplay
    assert view.viewportId not in app._image_provider._images
    assert view._modality_pixel is None and view._frame_meta is None
    assert view._measurement_context(3, 2, kind=MeasurementKind.LENGTH) is None
    assert not view._measure_controller._visible(view._measure_controller._measurements[mid])
    assert str(target) not in view.errorMessage
    view.setSliceIndex(0)
    wait_until(lambda: not view.render_pending and view.loadState == "ready")
    assert view.imageSource and not view.errorMessage
    assert view._measure_controller._visible(view._measure_controller._measurements[mid])


@pytest.mark.parametrize("field", ["pixels", "scale"])
def test_reimport_conflicting_version_keeps_original_measurement_separate(partial_stack, field):
    app, full, view, mid = partial_stack
    source = full.instances[1]
    panel = app.panelController
    original = app._series_catalog.get_series(full.series_instance_uid)
    replace_value(source.path, field)
    assert panel.importUrls([QUrl.fromLocalFile(str(source.path))])
    wait_until(lambda: not panel.scanning)
    assert panel.importError, panel.statusMessage
    assert app._series_catalog.get_series(full.series_instance_uid) == original
    assert view._measure_controller._measurements[mid].sop_instance_uid == source.sop_instance_uid
    wait_until(lambda: not view.render_pending)
    assert view.loadState == "error" and not view.imageSource and not view.scalarDisplay
    assert not view._measure_controller.visible_measurements
    assert view.viewportId not in app._image_provider._images
    view.setSliceIndex(1)
    wait_until(lambda: not view.render_pending)
    assert view.loadState == "ready" and view.imageSource
    view.setSliceIndex(0)
    wait_until(lambda: not view.render_pending)
    assert view.loadState == "error"
    assert not view.imageSource


@pytest.mark.parametrize("mode", ["open", "retained", "reset"])
def test_edited_water_rois_remain_on_original_frame(partial_stack, mode, tmp_path):
    app, full, view, mid = partial_stack
    ws, doc = app.workspaceController, app.workspaceDocumentController
    qa = view.qaController
    qa.setRoiDiameterMm(5)
    view._tool_controller.selectService("service:qa")
    wait_until(lambda: qa.status in ("ready", "error"))
    assert qa.status == "ready" and len(qa.roiItems) >= 2, qa.error
    history = ws.activeTab.historyController
    before = qa.roiItems
    history.capture()
    assert qa.deleteRoi(before[-1]["key"])
    after = qa.roiItems
    assert len(after) == len(before) - 1
    history.capture()
    if mode == "retained":
        assert ws.closeTab(ws.activeTabId)
    if mode == "reset":
        qa.reset()
        history.capture()
    prepend(app, full)
    if mode == "retained":
        assert doc.reopenLastClosed()
        finish(doc)
        view = ws.activeViewport
        qa = view.qaController
    wait_until(lambda: not view.render_pending and qa.status != "calculating")
    assert view.sliceIndex == 1
    if mode == "reset":
        assert not qa.roiItems
        history.undo()
    assert qa.status == "ready" and qa.roiItems == after
    if mode == "open":
        history.undo()
        assert qa.roiItems == before
        history.redo()
        assert qa.roiItems == after
    record, = qa.persistent_state()["records"]
    assert record["key"][1:3] == (full.instances[1].sop_instance_uid, 1)
    path = tmp_path / "water.voxworkspace"
    assert doc.save_to(path)
    finish(doc)
    assert doc.restore_from(path)
    finish(doc)
    restored = ws.activeViewport
    wait_until(lambda: not restored.render_pending)
    assert restored.qaController.roiItems == after


@pytest.mark.parametrize("mode", ["copy", "duplicate_uid"])
def test_supplement_with_copy_or_uid_collision_does_not_lose_slice_anchor(partial_stack, tmp_path, mode):
    app, full, view, mid = partial_stack
    old = full.instances[1]
    incoming = tmp_path / "other.dcm"
    incoming.write_bytes(old.path.read_bytes())
    if mode == "duplicate_uid":
        replace_value(incoming, "pixels")
    paths = [full.instances[0].path, incoming]
    panel = app.panelController
    assert panel.importUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    wait_until(lambda: not panel.scanning and not view.render_pending)
    assert not panel.importError, panel.statusMessage
    assert view.sliceCount == (3 if mode == "copy" else 4)
    assert view.sliceIndex > 0
    source = app._series_catalog.get_series(full.series_instance_uid).instances[view.sliceIndex]
    assert source.sop_instance_uid == view._frame_meta.instance_meta.sop_instance_uid
    assert source.path == (incoming if mode == "copy" else old.path)
    measure = view._measure_controller
    item = measure._measurements[mid]
    assert item.slice_index == view.sliceIndex and measure._visible(item)
    assert collect_results(app.workspaceController, app._series_catalog, "workspace")[0]["status"] == "ready"


def analysis_sources(tmp_path):
    """A point spread and a band at different indices on anisotropic pixels."""
    import numpy as np
    import pydicom
    from test_series_sidebar import phantom_series
    from voxplane.core.dicom_scanner import DicomFolderScanner

    series = phantom_series(tmp_path, 1, "SYN01", "1.2.3.1", "20261201")
    paths = [i.path for i in series.instances]
    y, x = np.mgrid[:96, :96]
    for n, path in enumerate(paths):
        ds = pydicom.dcmread(path)
        ds.PixelSpacing = [.25, .2]
        ds.PatientName = "SYNTHETIC"
        ds.SeriesDescription = "Resolution phantom"
        if n == 1:
            signal = np.exp(-((x-48)**2/8 + (y-48)**2/12))
        else:
            signal = np.exp(-((x-48)**2/32))
        ds.PixelData = (1000 + 1800 * signal).astype("<u2").tobytes()
        ds.save_as(path, enforce_file_format=True)
    return next(DicomFolderScanner().scan_files(paths, folder=tmp_path, can_publish=lambda: False)).series[0]


@pytest.mark.parametrize("retained", [False, True])
def test_analysis_after_prepend_uses_original_frames_in_view_and_report(qt_app, tmp_path, retained):
    from voxplane.ui.controller.measurement_report_controller import capture_results
    full = analysis_sources(tmp_path)
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        panel = app.panelController
        assert panel.importUrls([QUrl.fromLocalFile(str(i.path)) for i in full.instances[1:]])
        wait_until(lambda: not panel.scanning)
        if panel.importTaskOpen:
            panel.closeImportTask()
        ws = app.workspaceController
        doc = app.workspaceDocumentController
        if not ws.activeViewport:
            panel.openSeriesView(full.series_instance_uid, "2d")
        wait_until(lambda: ws.activeViewport and ws.activeViewport.loadState == "ready")
        view = ws.activeViewport
        result = []
        for index, (controller, width, height) in enumerate(((view.mtfController, 12.8, 16),
                                                              (view.fwhmController, 9, 1))):
            view.setSliceIndex(index)
            wait_until(lambda: view._frame_meta.slice_index == index and not view.render_pending)
            assert controller.applyRoi(48, 48, width, height)
            wait_until(lambda: controller.status in ("ready", "error"))
            assert controller.status == "ready", controller.error
            result.append(controller.stateSnapshot["result"])
        if retained:
            assert ws.closeTab(ws.activeTabId)
        prepend(app, full)
        if retained:
            assert doc.reopenLastClosed()
            finish(doc)
            view = ws.activeViewport
        wait_until(lambda: not view.render_pending)
        assert view.sliceIndex == 2
        for index, controller in ((2, view.fwhmController), (1, view.mtfController)):
            view.setSliceIndex(index)
            wait_until(lambda: not view.render_pending and view._frame_meta.slice_index == index)
            state = controller.stateSnapshot
            assert state["sliceNumber"] == index + 1 and state["status"] == "ready", controller.error
            assert state["result"] == result[index - 1]
        rows, _, _ = capture_results(ws, app._series_catalog, include_images=True)
        assert [(r["kind"], r["slice"]) for r in rows] == [("MTF", 2), ("FWHM", 3)]
        report = app.exportController.measurementReport
        path = tmp_path / "quality.pdf"
        assert report.export_to(path, format="pdf", include_images=True)
        finish(report)
        assert path.exists() and path.read_bytes().startswith(b"%PDF"), report.message
    finally:
        app.shutdown()


@pytest.mark.parametrize("mode", ["rename", "rename_and_edit"])
def test_local_rename_keeps_only_matching_results(partial_stack, tmp_path, mode):
    app, full, view, mid = partial_stack
    old = full.instances[1]
    text = view.textAnnotationController
    text.setAnnotationText("marker")
    text.addAnnotation(18, 19, 40, 42)
    assert len(text.annotationItems) == 1
    moved = old.path.rename(tmp_path / "moved.dcm")
    if mode == "rename_and_edit":
        replace_value(moved, "pixels")
    panel = app.panelController
    assert panel.importUrls([QUrl.fromLocalFile(str(moved))])
    wait_until(lambda: not panel.scanning and not view.render_pending)
    current = app._series_catalog.get_series(full.series_instance_uid).instances[0]
    if mode == "rename":
        assert not panel.importError, panel.statusMessage
        assert current.path == moved
        assert len(text.annotationItems) == 1
        assert view._measure_controller.visible_measurements[0].measurement_id == mid
    else:
        # Either refuse the merge or hide results that no longer match the new pixels.
        if panel.importError:
            assert current.path == old.path
        else:
            assert not view._measure_controller.visible_measurements
            assert not text.annotationItems
            assert collect_results(app.workspaceController, app._series_catalog)[0]["status"] == "stale"


def test_text_source_proof_does_not_change_the_released_annotation_schema(partial_stack, tmp_path):
    from voxplane.core.workspace_document import read_document
    from voxplane.ui.workspace_snapshot import view_key

    app, full, view, mid = partial_stack
    text = view.textAnnotationController
    text.setAnnotationText("saved")
    text.addAnnotation(10, 11, 25, 26)
    doc = app.workspaceDocumentController
    path = tmp_path / "text.voxworkspace"
    assert doc.save_to(path)
    finish(doc)
    # Old readers require an exact match for the TextAnnotation fields.
    assert b'"pixel_fingerprint"' not in path.read_bytes()
    tab, = read_document(path)["tabs"]
    edits = tab["edits"]["views"][view_key(view)]
    assert edits["annotationPixels"][text.selectedAnnotationId] == view._measure_controller.source(mid)["pixelFingerprint"]
    assert doc.restore_from(path)
    finish(doc)
    restored = app.workspaceController.activeViewport
    wait_until(lambda: not restored.render_pending)
    assert restored.textAnnotationController.annotationItems[0]["text"] == "saved"


@pytest.mark.parametrize("format,images", [("csv", False), ("pdf", False), ("pdf", True)])
def test_text_only_selection_checks_its_original_slice(partial_stack, tmp_path, format, images):
    app, full, view, mid = partial_stack
    text = view.textAnnotationController
    text.setAnnotationText("Check the text row")
    text.addAnnotation(12, 13, 27, 28)
    report = app.exportController.measurementReport
    path = tmp_path / ("text." + format)
    _, note = report.availableResults(False)
    options = dict(format=format, include_images=images, selected_ids=[note["id"]], anonymous=False)
    assert report.export_to(path, **options)
    finish(report)
    assert path.stat().st_size and not report.isError
    if format == "csv":
        assert "Check the text row" in path.read_text(encoding="utf-8-sig")
    path.write_bytes(b"previous report")
    replace_value(full.instances[1].path, "pixels")
    report.availableResults(False)
    report.export_to(path, **options)
    wait_until(lambda: not report.busy, timeout=10000)
    assert report.isError and not report.resultPath
    assert path.read_bytes() == b"previous report"


@pytest.fixture
def measured_mpr(qt_app, tmp_path):
    full = scanned_ct(tmp_path)
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        app.panelController.update_series_session(DicomFolderScanSnapshot(tmp_path, 3, 3, 0, [full]))
        app.workspaceController.createTab(full.series_instance_uid, "CT", "mpr")
        tab = app.workspaceController.activeTab
        wait_until(lambda: all(v.loadState == "ready" for v in tab.viewports_by_id.values())
                   and not tab._active_mpr_requests)
        draw_length(tab.activeViewport)
        yield app.exportController.measurementReport, full
    finally:
        app.shutdown()


@pytest.mark.parametrize("format,images", [("csv", False), ("pdf", False), ("pdf", True)])
def test_mpr_report_depends_on_unchanged_volume(measured_mpr, tmp_path, format, images):
    report, full = measured_mpr
    path = tmp_path / ("mpr." + format)
    options = dict(format=format, include_images=images, anonymous=False)
    assert report.export_to(path, **options)
    finish(report)
    assert path.stat().st_size > 0
    path.write_bytes(b"previous report")
    replace_value(full.instances[1].path, "pixels")
    report.export_to(path, **options)
    wait_until(lambda: not report.busy, timeout=10000)
    assert report.isError and not report.resultPath
    assert path.read_bytes() == b"previous report"
    assert str(tmp_path) not in report.message


def test_2d_report_rechecks_source_after_render(partial_stack, tmp_path, monkeypatch):
    from voxplane.ui.controller import measurement_report_controller as module
    app, full, view, mid = partial_stack
    report = app.exportController.measurementReport
    path = tmp_path / "result.csv"
    path.write_bytes(b"previous report")
    encode = module.csv_bytes

    def change_during_write(*args, **kwargs):
        data = encode(*args, **kwargs)
        replace_value(full.instances[1].path, "pixels")
        return data

    monkeypatch.setattr(module, "csv_bytes", change_during_write)
    assert report.export_to(path, format="csv")
    wait_until(lambda: not report.busy)
    assert report.isError and not report.resultPath
    assert path.read_bytes() == b"previous report"


def test_preview_rechecks_volume_before_saving(measured_mpr, tmp_path):
    report, full = measured_mpr
    assert report.previewReport(False, {"includeImages": False}, {}, [])
    finish(report)
    preview = report.previewController
    assert preview.ready
    path = tmp_path / "preview.pdf"
    assert preview.save_to(path)
    prior = path.read_bytes()
    assert prior.startswith(b"%PDF")
    replace_value(full.instances[-1].path, "patient")
    assert not preview.save_to(path)
    assert preview.ready and preview.error and str(tmp_path) not in preview.error
    assert path.read_bytes() == prior and not list(tmp_path.glob(".isotome-*"))


def test_reports_never_replace_input_images(measured_mpr):
    report, full = measured_mpr
    target = full.instances[1].path
    before = target.read_bytes()
    report.export_to(target, format="csv")
    wait_until(lambda: not report.busy)
    assert report.isError and not report.resultPath
    assert target.read_bytes() == before


def test_4d_export_checks_only_selected_phase(qt_app, tmp_path):
    from test_four_d import _cross_series_four_d
    records = _cross_series_four_d(tmp_path)
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        snapshot = DicomFolderScanSnapshot(tmp_path, 6, 6, 0, records)
        app.panelController.update_series_session(snapshot)
        app.panelController._update_series_record(snapshot)
        ws = app.workspaceController
        ws.createTab(records[0].series_instance_uid, "4D", "4d")
        tab = ws.activeTab
        wait_until(lambda: ws._load_states[tab.tab_config.tab_id].status == "ready"
                   and not tab._active_mpr_requests)
        view = tab.activeViewport
        draw_length(view)
        tab.setPhaseIndex(2)
        wait_until(lambda: tab.currentPhaseIndex == 2 and not tab._active_mpr_requests)
        draw_length(view)
        report = app.exportController.measurementReport
        healthy, changed = [r["id"] for r in report.availableResults(False)]
        replace_value(records[0].phases[2].instances[1].path, "pixels")
        path = tmp_path / "selected.csv"
        assert report.export_to(path, format="csv", selected_ids=[healthy])
        finish(report)
        prior = path.read_bytes()
        assert len(prior.splitlines()) == 2
        assert report.export_to(path, format="csv", selected_ids=[changed])
        wait_until(lambda: not report.busy)
        assert report.isError and not report.resultPath
        assert path.read_bytes() == prior and changed in report.message
    finally:
        app.shutdown()


@pytest.mark.parametrize("partial_stack,code", [
    ("BurnedInAnnotation", "text.0155"), ("RecognizableVisualFeatures", "text.0156"),
], indirect=["partial_stack"])
def test_qa_anonymous_images_check_the_frozen_ct_header(partial_stack, tmp_path, code):
    from test_water_qa_report import picture
    from voxplane.i18n import message

    app, full, view, mid = partial_stack
    qa = view.qaController
    qa.setRoiDiameterMm(5)
    view._tool_controller.selectService("service:qa")
    wait_until(lambda: qa.status in ("ready", "error"))
    assert qa.status == "ready"
    target = tmp_path / "quality.pdf"
    qa.previewReport(None, {"includeImages": False}, {})
    assert qa.previewController.ready and qa.previewController.save_to(target)
    prior = target.read_bytes()
    assert prior.startswith(b"%PDF")
    frozen = qa._report_snapshot(picture())
    assert frozen["_source_revision"] is not None
    assert not qa.export_to(target, frozen=frozen)
    assert qa.reportError and qa.reportMessage == message(code)
    assert target.read_bytes() == prior
    assert qa.export_to(target, frozen=frozen, options={"anonymous": False})
    assert target.read_bytes() != prior


@pytest.mark.parametrize("timing", ["before", "preview", "save"])
def test_qa_report_never_writes_a_result_for_a_changed_source(partial_stack, tmp_path, timing):
    app, full, view, mid = partial_stack
    qa = view.qaController
    qa.setRoiDiameterMm(5)
    view._tool_controller.selectService("service:qa")
    wait_until(lambda: qa.status in ("ready", "error"))
    assert qa.status == "ready"
    path = tmp_path / "qa.pdf"
    preview = qa.previewController
    options = {"includeImages": False}
    qa.previewReport(None, options, {})
    assert preview.ready and preview.save_to(path)
    prior = path.read_bytes()
    assert prior.startswith(b"%PDF")
    sibling = full.instances[2].path
    original = sibling.read_bytes()
    assert not preview.save_to(sibling)
    assert preview.error and sibling.read_bytes() == original
    replace_value(full.instances[1].path, "pixels")
    if timing == "before":
        qa.previewReport(None, options, {})
        assert qa.reportError and not preview.ready
    elif timing == "preview":
        assert not preview.save_to(path)
        assert preview.ready and preview.error
    else:
        assert not qa.export_to(path, options=options)
        assert qa.reportError and not qa.hasSavedReport
    assert str(tmp_path) not in preview.error and str(tmp_path) not in qa.reportMessage
    assert path.read_bytes() == prior


def test_mpr_report_shows_actual_plane_names(qt_app, tmp_path):
    from voxplane.ui.controller.measurement_report_controller import capture_results
    from voxplane.i18n import message
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        full = scanned_ct(tmp_path)
        app.panelController.update_series_session(DicomFolderScanSnapshot(tmp_path, 3, 3, 0, [full]))
        ws = app.workspaceController
        ws.createTab(full.series_instance_uid, "CT", "mpr")
        tab = ws.activeTab
        views = list(tab.viewports_by_id.values())
        wait_until(lambda: all(v.loadState == "ready" for v in views) and not tab._active_mpr_requests)
        for view in views:
            draw_length(view)
        for language in ("en-US", "zh-CN", "pt-BR"):
            app.languageController.selectLanguage(language)
            rows, pictures, _ = capture_results(ws, app._series_catalog, include_images=True)
            expected = [message("plane." + v.viewport_config.viewport_type.value) for v in views]
            assert [r["view"] for r in rows] == expected
            assert len(set(map(str, expected))) == 3
            assert all(str(v) in str(p["caption"]) for v, p in zip(expected, pictures))
    finally:
        app.shutdown()


@pytest.mark.parametrize("when", ["before", "during"])
def test_tag_browser_never_adopts_data_from_a_replaced_file(partial_stack, when, monkeypatch):
    from voxplane.core.dicom_tag_reader import read_dicom_tags
    app, full, view, mid = partial_stack
    ws = app.workspaceController
    path = full.instances[1].path
    if when == "before":
        change_file(path)
    else:
        def change_after_read(current):
            data = read_dicom_tags(current)
            if current == path:
                change_file(path)
            return data
        monkeypatch.setattr(ws._tag_read_service, "_reader", change_after_read)
    ws.createTab(full.series_instance_uid, "tags", "tag")
    tags = ws.activeTab.tagController
    wait_until(lambda: not tags.loading)
    assert tags.errorMessage and str(path) not in tags.errorMessage
    assert tags.tagModel.totalCount == 0
    tags.setPage(2)
    wait_until(lambda: not tags.loading)
    assert not tags.errorMessage and tags.tagModel.totalCount > 0
    assert tags.sopInstanceUid == full.instances[2].sop_instance_uid


@pytest.mark.parametrize("retained", [False, True])
def test_tag_page_stays_on_the_same_object_when_slices_arrive(partial_stack, retained):
    app, full, view, mid = partial_stack
    ws, doc = app.workspaceController, app.workspaceDocumentController
    ws.createTab(full.series_instance_uid, "tags", "tag")
    tags = ws.activeTab.tagController
    wait_until(lambda: not tags.loading)
    tags.setSearchText("PatientID")
    original = tags.sopInstanceUid
    if retained:
        assert ws.closeTab(ws.activeTabId)
    prepend(app, full)
    if retained:
        assert doc.reopenLastClosed()
        finish(doc)
        tags = ws.activeTab.tagController
    wait_until(lambda: not tags.loading)
    assert tags.currentPage == 2 and tags.pageCount == 3
    assert tags.sopInstanceUid == original
    assert tags.searchText == "PatientID" and tags.tagModel.matchCount


@pytest.mark.parametrize("retained", [False, True])
def test_montage_model_and_rendered_cells_use_supplemented_series(partial_stack, retained):
    app, full, view, mid = partial_stack
    ws, doc = app.workspaceController, app.workspaceDocumentController
    ws.createTab(full.series_instance_uid, "grid", "montage")
    grid = ws.activeViewport
    grid.setVisibleRange(0, 1)
    wait_until(lambda: len(grid._display_frames) == 2)
    grid.applyWindowPreset(45., 307.)
    if retained:
        assert ws.closeTab(ws.activeTabId)
    prepend(app, full)
    if retained:
        assert doc.reopenLastClosed()
        finish(doc)
        grid = ws.activeViewport
    assert grid.sliceCount == 3 and grid.sliceModel.rowCount() == 3
    grid.setVisibleRange(0, 2)
    wait_until(lambda: len(grid._display_frames) == 3 and not grid._active_request)
    assert [grid._display_frames[i].instance_meta.sop_instance_uid for i in range(3)] == [
        i.sop_instance_uid for i in full.instances]
    assert all(grid.sliceModel.item(i)["imageSource"] for i in range(3))
    assert grid.windowCenter == 45. and grid.windowWidth == 307.


def _additional_capture(tmp_path, full):
    from basic_images import image
    from pydicom.uid import SecondaryCaptureImageStorage
    item = full.instances[0]
    ds = image(SecondaryCaptureImageStorage, "CT")
    ds.SpecificCharacterSet = "ISO_IR 192"
    ds.PatientID, ds.PatientName = item.patient_id, item.patient_name
    ds.StudyInstanceUID, ds.SeriesInstanceUID = item.study_instance_uid, item.series_instance_uid
    path = tmp_path / "capture.dcm"
    ds.save_as(path, enforce_file_format=True)
    return path


@pytest.mark.parametrize("mode", ["montage", "compare2d", "2d"])
@pytest.mark.parametrize("retained", [False, True])
def test_supplement_keeps_the_current_view_reopenable(partial_stack, tmp_path, mode, retained):
    from test_series_sidebar import phantom_series
    from test_compare_2d import open_pair
    from voxplane.i18n import message
    app, full, view, mid = partial_stack
    ws, panel, doc = app.workspaceController, app.panelController, app.workspaceDocumentController
    uid = full.series_instance_uid
    path = _additional_capture(tmp_path, full)
    if mode == "montage":
        ws.createTab(uid, "grid", mode)
        grid = ws.activeViewport
        grid.setVisibleRange(0, 1)
        wait_until(lambda: len(grid._display_frames) == 2)
    elif mode == "compare2d":
        peer = phantom_series(tmp_path, 2, "A", "1.2.3.2", "20261201")
        snapshot = DicomFolderScanSnapshot(tmp_path, 3, 3, 0, [peer])
        panel.update_series_session(snapshot)
        panel._update_series_record(snapshot)
        open_pair(app, [full, peer])
    assert ws.activeTabType == mode
    if retained:
        assert ws.closeTab(ws.activeTabId)
    before = app._series_catalog.get_series(uid)
    assert panel.importUrls([QUrl.fromLocalFile(str(path))])
    wait_until(lambda: not panel.scanning)
    current = app._series_catalog.get_series(uid)
    if mode == "2d":
        assert not panel.importError and len(current.instances) == 3
    else:
        assert current is before
        assert panel.importConflict and panel.importError
        assert panel.statusMessage == message("import.keepStackViews")
    if panel.importTaskOpen:
        panel.closeImportTask()
    if retained:
        assert doc.reopenLastClosed()
        finish(doc)
    assert ws.activeTabType == mode
    target = tmp_path / "supplement.vxp"
    assert doc.save_to(target)
    finish(doc)
    assert doc.restore_from(target)
    finish(doc)
    assert ws.activeTabType == mode
    source, = [tab for tab in ws._tab_dict.values() if tab.tab_config.tab_type == "2d"]
    assert mid in source.activeViewport._measure_controller._measurements


@pytest.mark.parametrize("retained", [False, True])
def test_older_mixed_montage_fails_before_replacing_any_live_tabs(partial_stack, tmp_path, retained):
    from voxplane.core.dicom_scanner import DicomFolderScanner
    from voxplane.core.workspace_document import source_manifest, read_document
    from voxplane.core.workspace_state import dumps
    from voxplane.i18n import message
    app, full, view, mid = partial_stack
    ws, panel, doc = app.workspaceController, app.panelController, app.workspaceDocumentController
    uid = full.series_instance_uid
    ws.createTab(uid, "grid", "montage")
    before = dict(ws._tab_dict)
    target = tmp_path / "old-montage.vxp"
    assert doc.save_to(target)
    finish(doc)
    old = read_document(target)
    if retained:
        old["activeTab"] = 0
        next(t for t in old["tabs"] if t["type"] == "montage")["closedId"] = "grid"
    paths = [i.path for i in full.instances[1:]] + [_additional_capture(tmp_path, full)]
    snapshot = next(DicomFolderScanner().scan_files(paths, folder=tmp_path, can_publish=lambda: False))
    old["series"] = [source_manifest(snapshot.series[0], panel._import_store, target)]
    payload = dumps(old)
    target.write_bytes(payload)
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy)
    if retained:
        assert not doc.isError and doc.closedTabCount == 1
        before, view = dict(ws._tab_dict), ws.activeViewport
        assert not doc.reopenLastClosed()
        assert doc.closedTabCount == 1
    assert doc.isError and ws._tab_dict == before
    assert message("workspace.unsupportedStack") in doc.message
    assert mid in view._measure_controller._measurements
    assert target.read_bytes() == payload
