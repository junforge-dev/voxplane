"""End-to-end mixed input, explicit recovery and source checks on the rendered scene."""
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile

import numpy as np
import pytest
from pydicom import uid
from PySide6.QtCore import QObject, QUrl
from PySide6.QtTest import QTest

from basic_images import image, scan
from test_bulk_import import dismiss_import_result, task_dialog
from test_dicom_tags import qt_app, wait_until
from test_multiframe_review import center, committed
import test_pacs
from test_pacs import pacs_server, SERIES, STUDY
from test_pacs_qml import scene
from test_projection_cine import projection
from test_series_sidebar import sidebar_scene
from test_source_integrity import change_file
from test_tag_qml import click, descendants, find
from test_workspace_persistence import draw_length
from voxplane.model import DicomFolderScanSnapshot
from voxplane.ui.controller.panel_controller import _skipped_summary


def encoded(ds):
    output = BytesIO()
    ds.save_as(output, enforce_file_format=True)
    return output.getvalue()


def corrupt_header(data):
    rows = b"\x28\0\x10\0US\x02\0"
    assert rows in data
    return data.replace(rows, rows.replace(b"US", b"XX"), 1)


def still(parent=None, *, series=None, number=1, level=73, damaged=False):
    data = np.full((64, 128, 3), (level, 101, 218), dtype=np.uint8)
    ds = image(uid.VLPhotographicImageStorage, "XC", data)
    if parent:
        ds.StudyInstanceUID = parent.StudyInstanceUID
        if series is None:
            ds.SeriesInstanceUID = parent.SeriesInstanceUID
    ds.SeriesNumber, ds.InstanceNumber = series or 1, number
    if damaged:
        ds.PixelData = bytes(2)
    return ds


def visible(window, name):
    return any(i.objectName() == name and i.isVisible() for i in descendants(window.contentItem()))


def test_summary_supports_both_scanner_generations(qt_app):
    legacy = SimpleNamespace(skipped_file_count=3, duplicate_file_count=1)
    assert "2 个" in _skipped_summary(legacy) and "无法读取" not in _skipped_summary(legacy)
    current = SimpleNamespace(skipped_file_count=7, duplicate_file_count=1, unreadable_file_count=4)
    assert "4 个" in _skipped_summary(current) and "2 个" in _skipped_summary(current)


@pytest.mark.parametrize("source", ["zip", "folder", "pacs"])
def test_tags_first_keeps_row_order_and_manual_inspection(scene, tmp_path, source):
    window, app, warnings = scene
    panel, ws = app.panelController, app.workspaceController
    blocked = image(uid.DigitalXRayImageStorageForProcessing)
    good = still(blocked, series=2)
    third = still(blocked, series=3)
    folder = tmp_path / "in"
    snapshot = scan(folder, third, blocked, good)
    if source == "pacs":
        panel.preparePacsImport([s.series_instance_uid for s in snapshot.series])
        panel.acceptPacsImport(snapshot)
    else:
        path = folder
        if source == "zip":
            path = tmp_path / "input.zip"
            with ZipFile(path, "w") as archive:
                for item in folder.iterdir():
                    archive.write(item, item.name)
        assert panel.importUrls([QUrl.fromLocalFile(str(path))])
        wait_until(lambda: not panel.scanning)
        assert not ws.tabs
        click(window, find(window, "homeOpenSelected"))
    wait_until(lambda: ws.activeViewport and committed(ws.activeViewport, 0))
    assert panel.selectedSeriesUids == [good.SeriesInstanceUID]
    assert [panel.compactSidebarModel.keyAt(i) for i in range(3)] == [
        ds.SeriesInstanceUID for ds in (blocked, good, third)]
    wait_until(lambda: center(window, ws.activeViewport) == (73, 101, 218))
    panel.selectSeries(blocked.SeriesInstanceUID)
    panel.openSeriesView(blocked.SeriesInstanceUID, "2d")
    wait_until(lambda: ws.activeTabType == "tag" and not ws.activeTab.tagController.loading)
    assert find(window, "sourceViewNotice").isVisible() and not app.exportController.canExportPng
    assert not warnings


@pytest.mark.parametrize("difference", ["id", "issuer", "name", "missing", "study"])
def test_no_search_past_patient_or_study_boundary(scene, tmp_path, difference):
    window, app, warnings = scene
    first = image(uid.DigitalXRayImageStorageForProcessing)
    first.StudyDate = "20260101"
    other = still(first, series=2)
    if difference == "id":
        other.PatientID = "OTHER"
    elif difference == "issuer":
        other.IssuerOfPatientID = "OTHER"
    elif difference == "name":
        other.PatientName = "Unknown"
    elif difference == "missing":
        first.PatientID = other.PatientID = ""
    else:
        other.StudyInstanceUID = uid.generate_uid()
    panel = app.panelController
    snapshot = scan(tmp_path, first, other)
    panel.update_series_session(snapshot)
    panel._update_series_record(snapshot)
    # Issuers break ties by a stable hash, so use the actual leading group.
    leading = panel.compactSidebarModel.keyAt(0)
    assert panel._first_imported_series({first.SeriesInstanceUID, other.SeriesInstanceUID}) == leading
    assert not panel.same_study_alternatives(first.SeriesInstanceUID, set())
    assert not warnings


@pytest.mark.parametrize("locale,term", [("zh-CN", "图像"), ("en-US", "image"), ("pt-BR", "imagem")])
def test_recover_skips_restricted_image_and_round_trips_saved_source(scene, tmp_path, locale, term):
    window, app, warnings = scene
    window.resize(940, 672)
    app.languageController.selectLanguage(locale)
    first = still(damaged=True)
    # A restricted XC video belongs to this series. A DX object with the
    # same Series UID would be rejected before the reader can seek ahead.
    blocked = still(first, number=2)
    blocked.SOPClassUID = blocked.file_meta.MediaStorageSOPClassUID = uid.VideoPhotographicImageStorage
    bad, good = still(first, number=3, damaged=True), still(first, number=4)
    panel, ws = app.panelController, app.workspaceController
    panel.acceptPacsImport(scan(tmp_path / "in", first, blocked, bad, good))
    wait_until(lambda: ws.activeLoadState.status == "error")
    view = ws.activeViewport
    for current, target in [(1, 3), (3, 4)]:
        wait_until(lambda: ws.activeLoadState.status == "error")
        assert not app.exportController.canExportPng and not view.imageSource
        assert view.sliceIndex == current - 1 and view.sliceCount == 0
        assert str(current) in find(window, "failedSourcePosition").property("text")
        assert str(tmp_path) not in find(window, "workspaceLoadingMessage").property("text")
        button = find(window, "recoverOtherImage")
        assert term in button.property("text") and str(target) in button.property("text")
        assert button.property("displayedButtonCaption") == button.property("text")
        assert window.grabWindow().save(str(tmp_path / f"error-{current}.png"))
        click(window, button)
    wait_until(lambda: committed(view, 3))
    wait_until(lambda: center(window, view) == (73, 101, 218))
    assert view.overlayInfo["sliceIndex"] == "4" and app.exportController.canExportPng
    assert not panel.canOpenSeriesView(first.SeriesInstanceUID, "montage")
    assert not view.supportsCtWindow and not view.showScaleBar
    if locale == "zh-CN":
        annotation = view.textAnnotationController
        annotation.setAnnotationText("Keep")
        annotation.addAnnotation(16, 8, 100, 38)
        doc, path = app.workspaceDocumentController, tmp_path / "test.voxworkspace"
        assert doc.save_to(path)
        wait_until(lambda: not doc.busy)
        assert not doc.isError, doc.message
        assert ws.closeTab(ws.activeTabId)
        assert doc.reopenLastClosed()
        for reopen in (True, False):
            if not reopen:
                assert doc.restore_from(path)
            wait_until(lambda: not doc.busy, timeout=15000)
            assert not doc.isError, doc.message
            restored = ws.activeViewport
            assert committed(restored, 3)
            assert restored._frame_meta.instance_meta.sop_instance_uid == good.SOPInstanceUID
            assert len(restored.textAnnotationController.annotationItems) == 1
    assert not warnings, warnings


@pytest.mark.parametrize("cine", [False, True])
def test_exhaustion_and_same_study_choices_do_not_cycle(scene, tmp_path, cine):
    window, app, warnings = scene
    first = projection() if cine else still()
    second = projection(parent=first) if cine else still(first, number=2)
    first.PixelData = second.PixelData = bytes(2)
    blocked = image(uid.DigitalXRayImageStorageForProcessing)
    blocked.StudyInstanceUID, blocked.SeriesNumber = first.StudyInstanceUID, 2
    damaged = still(first, series=3, damaged=True)
    good = still(first, series=4)
    foreign = still(first, series=5)
    foreign.PatientID = "Z-OTHER"
    panel, ws = app.panelController, app.workspaceController
    panel.acceptPacsImport(scan(tmp_path / "in", first, second, blocked, damaged, good, foreign))
    wait_until(lambda: ws.activeLoadState.status == "error")
    action = "recoverOtherClip" if cine else "recoverOtherImage"
    click(window, find(window, action))
    wait_until(lambda: ws.activeLoadState.status == "error")
    assert not visible(window, action)
    assert not app.exportController.canExportPng
    assert [row["number"] for row in ws.activeLoadState.recovery["series"]] == [3, 4]
    assert window.grabWindow().save(str(tmp_path / "choices.png"))
    for number in (3, 4):
        button = find(window, "recoverOtherSeries-0")
        assert str(number) in button.property("text") and "XC" in button.property("text")
        click(window, button)
        wait_until(lambda: ws.activeViewport.viewport_config.series_meta.series_number == number)
        if number == 3:
            wait_until(lambda: ws.activeLoadState.status == "error")
            assert [row["number"] for row in ws.activeLoadState.recovery["series"]] == [4]
    wait_until(lambda: committed(ws.activeViewport, 0))
    wait_until(lambda: center(window, ws.activeViewport) == (73, 101, 218))
    assert len(ws.tabs) == 3 and app.exportController.canExportPng
    assert not warnings, warnings


@pytest.mark.skipif(not hasattr(DicomFolderScanSnapshot, "unreadable_file_count"),
                    reason="Requires per-file header errors from Isotome")
@pytest.mark.parametrize("packed,partial", [(True, True), (False, True), (True, False), (False, False)])
def test_header_errors_review_and_retry_without_replacing_selection(scene, tmp_path, packed, partial):
    window, app, warnings = scene
    panel = app.panelController
    first, second = still(), still()
    panel.acceptPacsImport(scan(tmp_path / "existing", first, second))
    panel.selectSeries(first.SeriesInstanceUID)
    panel.selectSeriesWithModifiers(second.SeriesInstanceUID, True)
    selection = panel.selectedSeriesUids
    source = tmp_path / "UNTRUSTED-NAME"
    restored = still()
    valid = encoded(still())
    files = {"sensitive-path.dcm": corrupt_header(encoded(restored))}
    if partial:
        files.update({"copy": valid, "good": valid, "notes.txt": b"private-notes"})

    def write():
        if packed:
            with ZipFile(source, "w") as archive:
                for name, content in files.items():
                    archive.writestr(name, content)
        else:
            source.mkdir(exist_ok=True)
            for name, content in files.items():
                # Only repair the unreadable source. Replacing an already
                # accepted original must keep triggering the version guard.
                if not (source / name).exists() or name == "sensitive-path.dcm":
                    (source / name).write_bytes(content)

    write()
    assert panel.importUrls([QUrl.fromLocalFile(str(source))])
    wait_until(lambda: not panel.scanning)
    dialog = task_dialog(window)
    message = dialog.findChild(QObject, "importTaskMessage")
    retry = dialog.findChild(QObject, "importTaskRetry")
    assert panel.selectedSeriesUids == selection
    assert panel.importWarning == partial and panel.importError != partial
    assert retry.isVisible() and retry.isEnabled()
    assert len(panel.seriesItems) == 2 + int(partial)
    assert "DICOM 头无法读取" in panel.statusMessage
    if partial:
        assert "1 个重复文件" in panel.statusMessage and "未识别为 DICOM" in panel.statusMessage
        assert panel._last_import_snapshot.skipped_file_count == 3
        assert "部分" in dialog.findChild(QObject, "importTaskTitle").property("text")
    else:
        assert "未识别为 DICOM" not in panel.statusMessage
    for language, term in (("en-US", "DICOM header"), ("pt-BR", "cabeçalho DICOM"), ("zh-CN", "DICOM 头")):
        app.languageController.selectLanguage(language)
        wait_until(lambda: term in message.property("text"))
        assert all(token not in panel.statusMessage for token in (
            str(tmp_path), source.name, "sensitive-path", "private-notes", "Synthetic", "XX"))
        assert not dialog.findChild(QObject, "importTaskTitle").property("truncated")
        if partial:
            assert not dialog.findChild(QObject, "importTaskHint").property("truncated")
        QTest.qWait(40)
        assert retry.window().grabWindow().save(str(tmp_path / f"review-{language}.png"))
    files["sensitive-path.dcm"] = encoded(restored)
    write()
    click(retry.window(), retry)
    wait_until(lambda: not panel.scanning)
    assert not panel.importError and not panel.importWarning, panel.statusMessage
    assert panel.selectedSeriesUids == selection
    assert app._series_catalog.get_series(restored.SeriesInstanceUID)
    assert len(panel.seriesItems) == 3 + int(partial)
    dismiss_import_result(window, panel)
    assert not warnings, warnings


def test_dicomweb_bad_header_keeps_selection_for_complete_retry(scene, tmp_path, pacs_server, monkeypatch):
    window, app, warnings = scene
    ws, panel, pacs = app.workspaceController, app.panelController, app.pacsController
    existing = still()
    panel.acceptPacsImport(scan(tmp_path / "prior", existing))
    wait_until(lambda: committed(ws.activeViewport, 0))
    assert pacs.saveProfile({"name": "Loopback", "url": pacs_server.url})
    ws.openPacs()
    pacs.queryStudies({}, 20)
    wait_until(lambda: not pacs.busy)
    pacs.selectStudy(STUDY)
    wait_until(lambda: not pacs.busy)
    pacs.selectAllSeries(True)
    original = test_pacs.dicom_bytes
    monkeypatch.setattr(test_pacs, "dicom_bytes", lambda n: corrupt_header(original(n)) if n == 2 else original(n))
    click(window, find(window, "pacsImportSelected"))
    wait_until(lambda: not pacs.busy, timeout=10000)
    assert pacs.isError and pacs.selectedCount == 1
    assert find(window, "pacsBrowserMessage").property("text") == pacs.message
    assert all(token not in pacs.message for token in ("XX", str(tmp_path), "DEMO", SERIES))
    assert not app._series_catalog.get_series(SERIES) and not list(pacs._import_root.glob("import-*"))
    assert panel.selectedSeriesUids == [existing.SeriesInstanceUID]
    monkeypatch.setattr(test_pacs, "dicom_bytes", original)
    click(window, find(window, "pacsImportSelected"))
    wait_until(lambda: not pacs.busy, timeout=10000)
    assert not pacs.isError and pacs.selectedCount == 0
    wait_until(lambda: ws.activeViewport and committed(ws.activeViewport, 0))
    assert ws.activeViewport.viewport_config.series_uid == SERIES and ws.activeViewport.sliceCount == 3
    assert panel.selectedSeriesUids == [existing.SeriesInstanceUID]
    assert not warnings, warnings


@pytest.mark.parametrize("replace_last", [False, True])
def test_rapid_seek_never_resurrects_changed_sources(sidebar_scene, replace_last):
    window, app, records, warnings = sidebar_scene
    ws, source = app.workspaceController, records[0]
    ws.createTab(source.series_instance_uid, "CT", "2d")
    wait_until(lambda: ws.activeViewport and committed(ws.activeViewport, 0))
    view = ws.activeViewport
    view.setSliceIndex(2)
    wait_until(lambda: committed(view, 2))
    measurement = draw_length(view)
    original = center(window, view)
    change_file(source.instances[1].path)
    for index in (0, 2, 1, 0, 1):
        view.setSliceIndex(index)
    wait_until(lambda: view.loadState == "error")
    assert not view.imageSource and view._frame_meta is None and view._modality_pixel is None
    assert view.overlayInfo["sliceIndex"] == "--" and not app.exportController.canExportPng
    assert not view._measure_controller.visible_measurements
    if replace_last:
        change_file(source.instances[2].path)
    click(window, find(window, "returnToVerifiedSlice"))
    wait_until(lambda: not view.render_pending)
    if replace_last:
        assert view.loadState == "error" and not view.imageSource
        assert not view._measure_controller.visible_measurements and not app.exportController.canExportPng
        assert not visible(window, "returnToVerifiedSlice")
    else:
        assert committed(view, 2) and view.overlayInfo["sliceIndex"] == "3"
        assert view._frame_meta.instance_meta.sop_instance_uid == source.instances[2].sop_instance_uid
        wait_until(lambda: center(window, view) == original)
        assert view._measure_controller.visible_measurements[0].measurement_id == measurement
        assert app.exportController.canExportPng
    assert len(view._measure_controller.committed_measurements) == 1
    assert not warnings, warnings


def test_montage_detail_recovers_a_failed_ct_tab_and_ignores_stale_results(scene, tmp_path):
    from pydicom import dcmread
    from test_series_sidebar import phantom_series
    window, app, warnings = scene
    folder = tmp_path / "ct"
    folder.mkdir()
    series = phantom_series(folder, 1, "A", "1.2.3.1", "20260101")
    ds = dcmread(series.first_file)
    ds.PixelData = bytes(2)
    series.first_file.write_bytes(encoded(ds))
    panel, ws = app.panelController, app.workspaceController
    assert panel._start_import([folder])
    wait_until(lambda: not panel.scanning)
    key = series.series_instance_uid
    ws.createTab(key, "CT", "2d")
    wait_until(lambda: ws.activeLoadState.status == "error")
    state, view = ws.activeLoadState, ws.activeViewport
    stale = view._latest_request_id
    assert view.sliceIndex == 0 and not view.imageSource
    ws.openSeriesSlice(key, 1, 150, 300, False)
    assert state.status == "loading"
    state.accept_failure(SimpleNamespace(viewport_id=view.viewportId, request_id=stale, error=ValueError()))
    state.accept_result(SimpleNamespace(viewport_id=view.viewportId, response_id=stale))
    assert state.status == "loading"
    wait_until(lambda: committed(view, 1))
    assert state.status == "ready" and state.recovery == {}
    assert not visible(window, "failedSourcePosition")
    assert view.overlayInfo["sliceIndex"] == "2" and view.imageSource
    assert view._frame_meta.instance_meta.sop_instance_uid == series.instances[1].sop_instance_uid
    assert app.exportController.canExportPng and not warnings, warnings
