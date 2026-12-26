"""A missing header must not turn a regular-looking subset into a volume."""
from dataclasses import dataclass, fields, replace
from threading import Event

import pytest
from pydicom import dcmread, uid
from PySide6.QtCore import QObject

from basic_images import image, scan
from test_bulk_import import dismiss_import_result, task_dialog
from test_dicom_tags import qt_app, wait_until
from test_mixed_study_recovery import corrupt_header, encoded
from test_multiframe_review import committed
from test_pacs_qml import scene
from test_series_sidebar import phantom_series
from test_tag_qml import click, find
from test_workspace_persistence import draw_length
from voxplane.application.view_capabilities import view_capabilities
from voxplane.core.compare import supports_compare, supports_mpr_compare
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.model import DicomFolderScanSnapshot, DicomSeriesRecord


def missing_header(record):
    missing = (("1.2.3.44", "1.2.3.44"),)
    if hasattr(record, "unreadable_instances"):
        return replace(record, unreadable_instances=missing)
    # Exercise the same desktop policy with older pinned scanner builds.
    @dataclass(frozen=True)
    class WithMissingHeader(DicomSeriesRecord):
        unreadable_instances: tuple = missing
    return WithMissingHeader(**{field.name: getattr(record, field.name) for field in fields(record)})


def publish(panel, series, folder):
    count = len(series.instances)
    snapshot = DicomFolderScanSnapshot(folder, count, count, 0, [series])
    assert panel.update_series_session(snapshot)
    panel._update_series_record(snapshot)


def test_series_policy_keeps_actual_modality_and_original_restriction(tmp_path):
    record = phantom_series(tmp_path, 1, "A", "1.2.3.1", "20260101")
    for modality in ("CT", "MR", "PT"):
        series = missing_header(replace(record, modality=modality))
        caps = view_capabilities(series)
        assert caps.modality == modality and not caps.presentation_only
        assert caps.permits("tag") and caps.permits("2d")
        for kind in ("montage", "mpr", "cpr", "3d", "4d", "compare2d", "comparempr", "fusion"):
            assert not caps.permits_tab(kind) and caps.error(kind) == "import.incompleteSeries"
        assert not supports_compare(series) and not supports_mpr_compare(series)
    restricted, = scan(tmp_path / "limited", image(uid.DigitalXRayImageStorageForProcessing)).series
    caps = view_capabilities(missing_header(restricted))
    assert caps.modality == "DX" and caps.presentation_only
    assert caps.permits("tag") and not caps.permits_tab("2d")
    assert caps.error("2d") == "basic.processing"


def test_no_new_images_can_still_update_an_existing_series(scene, tmp_path):
    window, app, warnings = scene
    panel = app.panelController
    existing = phantom_series(tmp_path, 1, "A", "1.2.3.1", "20260101")
    publish(panel, existing, tmp_path)
    panel.selectSeries(existing.series_instance_uid)
    snapshot = DicomFolderScanSnapshot(tmp_path, 1, 0, 1, [missing_header(existing)],
                                       incoming_series_uids=frozenset())
    if hasattr(snapshot, "unreadable_file_count"):
        snapshot = replace(snapshot, unreadable_file_count=1)
    panel._handle_scan_finished(snapshot)
    assert panel.importError and not panel.importConflict
    assert panel.selectedSeriesUids == [existing.series_instance_uid]
    assert panel.activeViewTypes == ["2d", "tag"]
    for locale, text in (("en-US", "existing series"), ("pt-BR", "série existente"), ("zh-CN", "已有序列")):
        app.languageController.selectLanguage(locale)
        assert text in panel.statusMessage
    assert not warnings, warnings


@pytest.mark.parametrize("outcome", ["complete", "damaged", "cancelled", "failed"])
def test_preview_cannot_turn_into_a_volume_before_last_header(scene, tmp_path, monkeypatch, outcome):
    damaged = outcome == "damaged"
    if damaged and not hasattr(DicomSeriesRecord, "unreadable_instances"):
        pytest.skip("Requires Isotome to identify the affected series")
    window, app, warnings = scene
    panel, ws = app.panelController, app.workspaceController
    prior = phantom_series(tmp_path, 2, "A", "1.2.3.2", "20260102")
    publish(panel, prior, tmp_path)
    folder = tmp_path / "input"
    folder.mkdir()
    candidate = phantom_series(folder, 1, "A", "1.2.3.1", "20260101")
    ds = dcmread(candidate.first_file)
    ds.InstanceNumber = 55
    ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = uid.generate_uid()
    ds.ImagePositionPatient = [0, 0, 6]
    (folder / "last.dcm").write_bytes(corrupt_header(encoded(ds)) if damaged else encoded(ds))
    release = Event()
    scan_files = DicomFolderScanner.scan_files

    def pause_before_last(scanner, files, **kwargs):
        yield from scan_files(scanner, [i.path for i in candidate.instances], **kwargs)
        assert release.wait(10)
        if outcome == "failed":
            raise RuntimeError("simulated scan failure after first preview")
        if outcome == "cancelled":
            assert kwargs["cancelled"]()
            return
        yield from scan_files(scanner, files, **kwargs)

    monkeypatch.setattr(DicomFolderScanner, "scan_files", pause_before_last)
    key = candidate.series_instance_uid
    try:
        assert panel._start_import([folder])
        wait_until(lambda: app._series_catalog.get_series(key) is not None)
        panel.selectSeries(key)
        assert panel.canOpenSeriesView(prior.series_instance_uid, "mpr")
        assert panel.activeViewTypes == ["2d", "tag"]
        assert "扫描" in panel.seriesViewError(key, "mpr")
        assert not panel.compareController.supportsSeries(key)
        assert not find(window, "openView-mpr").isEnabled()
        ws.createTab(key, "Blocked", "mpr")
        assert not ws.tabs
        panel.openSeriesView(key, "2d")
        wait_until(lambda: ws.activeViewport and committed(ws.activeViewport, 0))
        assert not ws.activeTab.twoDLayout.cells[0]["allowPlanes"]
        assert "扫描" in find(window, "viewportQuantificationNotice").property("text")
        if outcome == "cancelled":
            panel.cancelImport()
    finally:
        release.set()
        wait_until(lambda: not panel.scanning)
    assert not panel.importConflict and panel.importWarning == damaged
    complete = outcome == "complete"
    assert find(window, "openView-mpr").isEnabled() == complete
    assert ws.activeTab.twoDLayout.cells[0]["allowPlanes"] == complete
    assert panel.compareController.supportsSeries(key) == complete
    assert ("补齐" in panel.seriesViewError(key, "mpr")) == damaged
    if outcome in ("cancelled", "failed"):
        record = app._series_catalog.get_series(key)
        assert ("", "") in record.unreadable_instances and not record.phases
        assert panel.activeViewTypes == ["2d", "tag"] and committed(ws.activeViewport, 0)
        assert "新工作区" in find(window, "viewportQuantificationNotice").property("text")
        assert "新工作区" in panel.statusMessage
        assert panel.canOpenSeriesView(prior.series_instance_uid, "mpr")
        dismiss_import_result(window, panel)
        panel.openSeriesView(key, "tag")
        wait_until(lambda: ws.activeTabType == "tag" and not ws.activeTab.tagController.loading)
        assert "新工作区" in ws.activeTab.tagController.sourceNotice
        if hasattr(DicomSeriesRecord, "unreadable_instances"):
            from voxplane.core.workspace_document import read_document
            monkeypatch.setattr(DicomFolderScanner, "scan_files", scan_files)
            doc, path = app.workspaceDocumentController, tmp_path / "preview.voxworkspace"
            assert doc.save_to(path)
            wait_until(lambda: not doc.busy)
            assert not doc.isError, doc.message
            saved = read_document(path)
            assert ["", ""] in next(r for r in saved["series"] if r["uid"] == key)["unreadableInstances"]
            assert doc.restore_from(path)
            wait_until(lambda: not doc.busy, timeout=15000)
            assert not doc.isError, doc.message
            assert not panel.canOpenSeriesView(key, "mpr")
            assert panel._start_import([folder])
            wait_until(lambda: not panel.scanning)
            updated = app._series_catalog.get_series(key)
            assert len(updated.instances) == 4 and ("", "") in updated.unreadable_instances
            assert not panel.canOpenSeriesView(key, "mpr")
    assert not warnings, warnings


@pytest.mark.parametrize("known_gap", [False, True])
def test_rejected_final_scan_keeps_published_preview_incomplete_after_reopen(qt_app, tmp_path, monkeypatch, known_gap):
    from voxplane.core.volume_manager import VolumeBuildError, VolumeManager
    from voxplane.core.workspace_document import load_referenced_series, read_document
    from voxplane.i18n import message
    from voxplane.ui.app_controller import AppController
    from voxplane.ui.dicom_image_provider import DicomImageProvider

    prior = phantom_series(tmp_path, 2, "A", "1.2.3.2", "20260102")
    preview = phantom_series(tmp_path, 1, "A", "1.2.3.1", "20260101")
    unseen = phantom_series(tmp_path, 3, "B", "1.2.3.3", "20260103")
    key = preview.series_instance_uid
    prefix = [i.path for i in preview.instances]
    extra = tmp_path / "extra.dcm"
    conflict = tmp_path / "conflict.dcm"
    conflict.write_bytes(corrupt_header(prior.first_file.read_bytes()))
    ds = dcmread(preview.first_file)
    ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = uid.generate_uid()
    ds.ImagePositionPatient = [0, 0, -2]
    extra.write_bytes(encoded(ds))
    paths = [*prefix, conflict, extra, unseen.first_file]
    if known_gap:
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = uid.generate_uid()
        ds.ImagePositionPatient = [0, 0, 1]
        damaged = tmp_path / "damaged.dcm"
        damaged.write_bytes(corrupt_header(encoded(ds)))
        paths.append(damaged)
    release = Event()
    scan_files = DicomFolderScanner.scan_files

    def pause_after_preview(scanner, files, **kwargs):
        # Select the same publication boundary independently of worker speed.
        kwargs["can_publish"] = lambda: False
        yield from scan_files(scanner, files[:len(prefix)], **kwargs)
        assert release.wait(10)
        yield from scan_files(scanner, files, **kwargs)

    app = AppController(DicomImageProvider(), settings_path=False)
    panel, ws = app.panelController, app.workspaceController
    try:
        publish(panel, prior, tmp_path)
        panel.openSeriesView(prior.series_instance_uid, "mpr")
        wait_until(lambda: ws.activeLoadState and ws.activeLoadState.status == "ready")
        with monkeypatch.context() as patch:
            patch.setattr(DicomFolderScanner, "scan_files", pause_after_preview)
            # The existing MPR vetoes the final batch after a new study has been shown.
            assert panel._start_import(paths)
            wait_until(lambda: app._series_catalog.get_series(key) is not None)
            panel.openSeriesView(key, "2d")
            wait_until(lambda: ws.activeTabType == "2d" and committed(ws.activeViewport, 0))
            view = ws.activeViewport
            release.set()
            wait_until(lambda: not panel.scanning)
        assert panel.importConflict and message("import.keepReconstruction") in panel.statusMessage
        assert message("import.unverifiedSeries") in panel.statusMessage
        assert app._series_catalog.get_series(prior.series_instance_uid) is prior
        assert app._series_catalog.get_series(unseen.series_instance_uid) is None
        current = app._series_catalog.get_series(key)
        assert [i.path for i in current.instances] == prefix
        gaps = {("", "")}
        if known_gap:
            gaps.add((ds.SOPInstanceUID, ds.SOPInstanceUID))
        assert set(current.unreadable_instances) == gaps
        assert bool(current.unreadable_evidence) == known_gap and not current.phases
        assert ws.activeViewport is view and committed(view, 0)
        assert view.seriesNoticeKey == "import.unverifiedSeries"
        doc, path = app.workspaceDocumentController, tmp_path / "conflict.vxp"
        assert doc.save_to(path)
        wait_until(lambda: not doc.busy)
        assert not doc.isError, doc.message
        loaded, missing = load_referenced_series(read_document(path), path, panel._import_store)
        assert not missing
        restored = next(s for s in loaded.series if s.series_instance_uid == key)
        assert not view_capabilities(restored).permits("mpr")
        with pytest.raises(VolumeBuildError):
            VolumeManager.plan_reconstruction(restored)
    finally:
        release.set()
        app.shutdown()


@pytest.mark.parametrize("conflict", [False, True])
def test_missing_final_scan_keeps_unknown_gap_and_additional_evidence(qt_app, tmp_path, conflict):
    from voxplane.application.series_catalog import SeriesCatalog
    from voxplane.application.view_capabilities import ScanPreview
    from voxplane.i18n import message
    from voxplane.ui.controller.panel_controller import PanelController

    catalog = SeriesCatalog()
    panel = PanelController(series_catalog=catalog, favorite_path=False, recent_path=False)
    try:
        original = phantom_series(tmp_path, 1, "A", "1.2.3.1", "20260101")
        preview = ScanPreview.from_record(original)
        if conflict:
            preview = replace(preview, unreadable_instances=(("", ""),))
        publish(panel, preview, tmp_path)
        if conflict:
            panel._refresh_error = message("import.keepReconstruction")
            panel._handle_scan_finished(None)
            assert panel.importConflict
        panel._last_import_snapshot = DicomFolderScanSnapshot(tmp_path, 4, 3, 1, [missing_header(original)])
        panel._handle_scan_finished(None)
        assert panel.importError and panel.importConflict == conflict
        assert set(catalog.get_series(original.series_instance_uid).unreadable_instances) == {
            ("", ""), ("1.2.3.44", "1.2.3.44")}
    finally:
        panel.shutdown()


def test_uncalibrated_ct_notice_does_not_identify_the_source_as_pet(scene, tmp_path):
    window, app, warnings = scene
    data = phantom_series(tmp_path, 1, "A", "1.2.3.1", "20260101")
    ds = dcmread(data.first_file)
    del ds.RescaleSlope
    snapshot = scan(tmp_path / "uncalibrated", ds)
    app.panelController.acceptPacsImport(snapshot)
    ws = app.workspaceController
    wait_until(lambda: ws.activeViewport and committed(ws.activeViewport, 0))
    assert ws.activeViewport.quantificationWarning
    for locale in ("zh-CN", "en-US", "pt-BR"):
        app.languageController.selectLanguage(locale)
        notice = find(window, "viewportQuantificationNotice")
        assert notice.isVisible() and notice.property("text")
        assert "PET" not in notice.property("text")
    assert not warnings, warnings


def test_incomplete_ct_and_uncertain_units_remain_independent_after_repair(scene, tmp_path):
    from test_classic_ct_units import ct_stack
    from test_tag_qml import descendants

    window, app, warnings = scene
    full, = ct_stack(tmp_path, None, None).series
    key = full.series_instance_uid
    panel, ws = app.panelController, app.workspaceController
    publish(panel, missing_header(full), tmp_path)
    panel.selectSeries(key)
    panel.openSeriesView(key, "2d")
    wait_until(lambda: ws.activeViewport and committed(ws.activeViewport, 0))
    view = ws.activeViewport
    banner = find(window, "viewportQuantificationNotice")

    def visible(text):
        return [item for item in descendants(window.contentItem()) if item.isVisible()
                and item.inherits("QQuickText") and text in item.property("text")]

    assert view.quantificationWarning and view.seriesNoticeKey
    gap = panel.seriesViewError(key, "mpr")
    assert gap
    wait_until(lambda: banner.isVisible() and banner.property("text") == gap)
    assert len(visible(view.quantificationWarning)) == 1
    view.setViewportSetting("window-annotations", False)
    for locale in ("en-US", "pt-BR", "zh-CN"):
        app.languageController.selectLanguage(locale)
        wait_until(lambda: banner.property("text").splitlines() == [
            panel.seriesViewError(key, "mpr"), view.quantificationWarning])
        assert visible(view.quantificationWarning) == [banner]
        assert "PET" not in banner.property("text")
        assert not banner.property("truncated")
        assert not panel.canOpenSeriesView(key, "mpr")

    publish(panel, full, tmp_path)
    wait_until(lambda: committed(view, 0) and not view.seriesNoticeKey)
    assert view.quantificationWarning
    assert panel.canOpenSeriesView(key, "mpr")
    # Repair rebuilds the layout delegate. Check the newly exposed label.
    banner = find(window, "viewportQuantificationNotice")
    assert banner.property("text") == view.quantificationWarning
    assert visible(view.quantificationWarning) == [banner]
    assert not warnings, warnings


@pytest.mark.parametrize("locale,term", [
    ("zh-CN", "核对原图和层数"),
    ("en-US", "slice count"),
    ("pt-BR", "número de cortes"),
])
def test_unassigned_damaged_image_calls_for_a_completeness_check(scene, tmp_path, locale, term):
    window, app, warnings = scene
    app.languageController.selectLanguage(locale)
    panel = app.panelController
    folder = tmp_path / "input"
    folder.mkdir()
    series = phantom_series(folder, 1, "A", "1.2.3.1", "20260101")
    path = series.instances[1].path
    ds = dcmread(path)
    del ds.SeriesInstanceUID
    ds.save_as(path, enforce_file_format=True)
    assert panel._start_import([folder])
    wait_until(lambda: not panel.scanning and panel.importTaskOpen)
    dialog = task_dialog(window)
    message = dialog.findChild(QObject, "importTaskMessage")
    assert panel.importWarning and panel._last_import_snapshot.unreadable_file_count == 1
    assert panel._last_import_snapshot.skipped_file_count == 1
    assert not panel._last_import_snapshot.series[0].unreadable_instances
    assert term in panel.statusMessage
    assert message.isVisible() and term in message.property("text")
    assert path.name not in message.property("text")
    dismiss_import_result(window, panel)
    assert not warnings, warnings


def test_incomplete_stack_only_offers_original_and_tags_until_repaired(scene, tmp_path):
    window, app, warnings = scene
    full = phantom_series(tmp_path, 1, "A", "1.2.3.1", "20260101")
    key = full.series_instance_uid
    panel, ws = app.panelController, app.workspaceController
    publish(panel, full, tmp_path)
    panel.selectSeries(key)
    panel.openSeriesView(key, "2d")
    wait_until(lambda: committed(ws.activeViewport, 0))
    view = ws.activeViewport
    mid = draw_length(view)
    assert find(window, "twoDPlane-0").isVisible()
    # Identical retained frames, different completeness. A grid-only
    # comparison must not leave the orthogonal reconstruction enabled.
    publish(panel, missing_header(full), tmp_path)
    wait_until(lambda: committed(view, 0))
    assert panel.activeSeriesModality == "CT" and panel.activeViewTypes == ["2d", "tag"]
    assert view._measure_controller.visible_measurements[0].measurement_id == mid
    assert not panel.seriesViewError(key, "2d")
    layout = ws.activeTab.twoDLayout
    assert not layout.cells[0]["allowPlanes"]
    layout.setMode(0, "coronal")
    assert layout.cells[0]["mode"] == "stack"
    assert not find(window, "openView-mpr").isEnabled()
    for locale, term in (("en-US", "reconstruct"), ("pt-BR", "reconstru"), ("zh-CN", "补齐")):
        app.languageController.selectLanguage(locale)
        assert term in panel.seriesViewError(key, "mpr")
        assert panel.seriesViewError(key, "mpr") == find(window, "viewportQuantificationNotice").property("text")
    for kind in ("mpr", "3d", "cpr", "montage", "4d"):
        ws.createTab(key, "Blocked", kind)
        assert len(ws.tabs) == 1
    publish(panel, full, tmp_path)
    wait_until(lambda: committed(view, 0))
    assert not view.seriesNoticeKey
    assert layout.cells[0]["allowPlanes"] and find(window, "twoDPlane-0").isVisible()
    assert find(window, "openView-mpr").isEnabled()
    assert view._measure_controller.visible_measurements[0].measurement_id == mid
    assert not warnings, warnings


@pytest.mark.skipif(not hasattr(DicomSeriesRecord, "unreadable_instances"),
                    reason="Requires Isotome to identify the affected series")
@pytest.mark.parametrize("separate_batches", [False, True])
@pytest.mark.parametrize("damage", ["bad-vr", "missing-uids"])
def test_import_and_repair_alternating_ct_headers(scene, tmp_path, separate_batches, damage):
    if separate_batches and not hasattr(DicomFolderScanSnapshot, "unreadable_sources"):
        pytest.skip("Requires Isotome to propagate gaps across batches")
    window, app, warnings = scene
    panel, ws = app.panelController, app.workspaceController
    folder = tmp_path / "input"
    folder.mkdir()
    original = phantom_series(folder, 1, "A", "1.2.3.1", "20260101")
    # The intact files at z = 0, 2, 4 alone look like a regular grid.
    repairs = {}
    for z in (1, 3):
        ds = dcmread(original.first_file)
        ds.InstanceNumber = 50 + z
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = uid.generate_uid()
        ds.ImagePositionPatient = [0, 0, z]
        path = folder / f"unreadable-{z}.dcm"
        repairs[path] = encoded(ds)
        if damage == "bad-vr":
            path.write_bytes(corrupt_header(repairs[path]))
        else:
            # Without the class name the two bad images used to vanish from
            # the scan, leaving a seemingly regular but incomplete volume.
            del ds.SOPInstanceUID
            del ds.SOPClassUID
            del ds.file_meta.MediaStorageSOPClassUID
            ds.save_as(path, enforce_file_format=False)
    assert panel._start_import([i.path for i in original.instances] if separate_batches else [folder])
    wait_until(lambda: not panel.scanning)
    if separate_batches:
        assert "mpr" in panel.activeViewTypes
    else:
        assert panel.importWarning and "补齐" in panel.statusMessage
    dismiss_import_result(window, panel)
    click(window, find(window, "homeOpenSelected"))
    wait_until(lambda: ws.activeViewport and committed(ws.activeViewport, 0))
    view = ws.activeViewport
    view.setSliceIndex(1)
    wait_until(lambda: committed(view, 1))
    mid = draw_length(view)
    if separate_batches:
        rendered = []
        source, frame = view.imageSource, view._frame_meta
        view.renderRequested.connect(rendered.append)
        assert panel._start_import(list(repairs))
        wait_until(lambda: not panel.scanning)
        assert panel.importError and not panel.importConflict
        assert "已有序列" in panel.statusMessage and "跳过 2 个" in panel.statusMessage
        assert not rendered and view.imageSource == source and view._frame_meta is frame
        assert committed(view, 1) and view._measure_controller.visible_measurements[0].measurement_id == mid
        assert panel.selectedSeriesUids == [original.series_instance_uid]
        assert not panel._last_import_snapshot.incoming_series_uids
        dismiss_import_result(window, panel)
    assert panel.activeViewTypes == ["2d", "tag"]
    assert "补齐" in find(window, "viewportQuantificationNotice").property("text")
    for n, (path, data) in enumerate(repairs.items()):
        path.write_bytes(data)
        assert panel._start_import([path])
        wait_until(lambda: not panel.scanning and not view.render_pending)
        assert not panel.importError and committed(view, 2)
        assert view._frame_meta.instance_meta.sop_instance_uid == original.instances[1].sop_instance_uid
        assert view._measure_controller.visible_measurements[0].measurement_id == mid
        assert bool(view.seriesNoticeKey) == (n == 0)
        assert find(window, "openView-mpr").isEnabled() == (n == 1)
    click(window, find(window, "openView-mpr"))
    wait_until(lambda: ws.activeTabType == "mpr" and ws.activeLoadState.status == "ready")
    assert not warnings, warnings


@pytest.mark.skipif(not hasattr(DicomFolderScanSnapshot, "unreadable_sources"),
                    reason="Requires Isotome to propagate gaps across batches")
@pytest.mark.parametrize("damage", [
    "same-uid", "new-uid", "lost-uid", "lost-header", "other-path", "hardlink", "append", "rejected",
])
def test_unreadable_append_rechecks_the_displayed_file_if_it_is_a_failed_source(scene, tmp_path, damage):
    window, app, warnings = scene
    panel, ws = app.panelController, app.workspaceController
    folder = tmp_path / "input"
    folder.mkdir()
    series = phantom_series(folder, 1, "A", "1.2.3.1", "20260101")
    if damage == "hardlink":
        try:
            (tmp_path / series.first_file.name).hardlink_to(series.first_file)
        except OSError:
            pytest.skip("Test volume does not support hard links")
    assert panel._start_import([folder])
    wait_until(lambda: not panel.scanning)
    if damage == "rejected":
        panel.openSeriesView(series.series_instance_uid, "mpr")
        wait_until(lambda: ws.activeLoadState and ws.activeLoadState.status == "ready")
    panel.openSeriesView(series.series_instance_uid, "2d")
    wait_until(lambda: ws.activeViewport and committed(ws.activeViewport, 0))
    view = ws.activeViewport
    mid = draw_length(view)
    text = view.textAnnotationController
    text.setAnnotationText("current")
    text.addAnnotation(10, 11, 25, 26)
    assert text.annotationItems
    source, frame, revision = view.imageSource, view._frame_meta, view.displayed_revision
    renders = []
    view.renderRequested.connect(renders.append)
    path = series.first_file
    data = path.read_bytes()
    if damage in ("new-uid", "append"):
        ds = dcmread(path)
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = uid.generate_uid()
        ds.InstanceNumber, ds.ImagePositionPatient = 50, [0, 0, 6]
        data = encoded(ds)
    if damage == "lost-uid":
        sop = series.instances[0].sop_instance_uid.encode()
        assert data.count(sop) == 2
        data = data.replace(sop, b" " * len(sop))
    if damage in ("other-path", "hardlink", "append"):
        path = tmp_path / path.name
    if damage == "lost-header":
        data = data[:80]
    elif damage != "append":
        data = corrupt_header(data)
    path.write_bytes(data)
    assert panel._start_import([path])
    wait_until(lambda: not panel.scanning and not view.render_pending)
    assert panel.importError == (damage != "append")
    if damage == "rejected":
        assert panel.importConflict
    elif damage not in ("append", "lost-header"):
        assert "已有序列" in panel.statusMessage
    if damage in ("other-path", "append"):
        assert committed(view, 0) and text.annotationItems
        assert view._measure_controller.visible_measurements[0].measurement_id == mid
        if damage == "other-path":
            # A damaged copy with both the same file name and SOP isn't our source.
            assert not renders and view.imageSource == source and view._frame_meta is frame
        else:
            assert len(renders) == 1 and view.sliceCount == 4
            assert view.displayed_revision == revision
    else:
        assert view.loadState == "error" and not view.imageSource
        assert len(renders) == 1 and view._frame_meta is None
        assert not view._measure_controller.visible_measurements and not text.annotationItems
        assert not app.exportController.canExportPng and find(window, "closeFailedViewport").isVisible()
    assert not warnings, warnings


@pytest.mark.parametrize("selection", ["replaced", "hardlink", "independent", "mixed", "duplicate", "archive"])
def test_new_patient_import_never_reuses_a_displayed_source_or_its_measurements(scene, tmp_path, selection):
    from voxplane.i18n import message

    window, app, warnings = scene
    panel, ws = app.panelController, app.workspaceController
    folder = tmp_path / "first"
    folder.mkdir()
    original = phantom_series(folder, 1, "A", "1.2.3.1", "20260101")
    path = original.first_file
    other = tmp_path / path.name
    if selection == "hardlink":
        try:
            other.hardlink_to(path)
        except OSError:
            pytest.skip("Test volume does not support hard links")
    assert panel._start_import([folder])
    wait_until(lambda: not panel.scanning)
    panel.openSeriesView(original.series_instance_uid, "2d")
    wait_until(lambda: ws.activeViewport and committed(ws.activeViewport, 0))
    view = ws.activeViewport
    mid = draw_length(view)
    view.textAnnotationController.setAnnotationText("first")
    view.textAnnotationController.addAnnotation(10, 11, 25, 26)
    assert view.textAnnotationController.annotationItems
    old = view._frame_meta
    renders = []
    view.renderRequested.connect(renders.append)

    ds = dcmread(path)
    ds.PatientName, ds.PatientID = "B", "B"
    ds.StudyInstanceUID, ds.SeriesInstanceUID = "1.2.3.2", "1.2.3.2.71"
    ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = uid.generate_uid()
    ds.PixelData = (1200).to_bytes(2, "little") * (ds.Rows * ds.Columns)
    target = path if selection == "replaced" else other
    target.write_bytes(encoded(ds))
    files = [target]
    if selection == "mixed":
        files.append(path)  # Read the unchanged original as well.
    if selection == "duplicate":
        path.write_bytes(target.read_bytes())
        files.append(path)  # The scanner keeps only the first copy.
    if selection == "archive":
        from zipfile import ZipFile
        # Local imports recognize a ZIP archive even without a .zip extension.
        with ZipFile(path, "w") as archive:
            archive.writestr("new.dcm", target.read_bytes())
        files = [path]
    assert panel._start_import(files)
    wait_until(lambda: not panel.scanning and not view.render_pending)
    assert not panel.importError and ws.activeViewport is view
    assert view.viewport_config.series_meta.patient_id == "A"
    assert mid in view._measure_controller._measurements
    if selection in ("independent", "mixed"):
        assert not renders and committed(view, 0) and view._frame_meta is old
        assert view._measure_controller.visible_measurements and view.textAnnotationController.annotationItems
    else:
        assert len(renders) == 1 and view.loadState == "error"
        assert view.errorMessage == message("results.changedSource")
        assert not view.imageSource and not view.scalarDisplay and view._frame_meta is None
        assert not view._measure_controller.visible_measurements and not view.textAnnotationController.annotationItems
        assert not app.exportController.canExportPng and find(window, "closeFailedViewport").isVisible()
        view.setSliceIndex(1)
        wait_until(lambda: committed(view, 1))
        assert view.viewport_config.series_meta.patient_id == "A"

    panel.openSeriesView(ds.SeriesInstanceUID, "2d")
    wait_until(lambda: ws.activeViewport is not view and committed(ws.activeViewport, 0))
    current = ws.activeViewport
    assert current.viewport_config.series_meta.patient_id == "B"
    assert current._modality_pixel[0, 0] == 176
    assert not current._measure_controller.visible_measurements and not current.textAnnotationController.annotationItems
    assert not warnings, warnings


def test_recheck_index_only_probes_sources_without_scanned_revisions(tmp_path, monkeypatch):
    from voxplane.ui.workers.dicom_scan_worker import _RecheckSources

    series = phantom_series(tmp_path, 1, "A", "1.2.3.1", "20260101")
    paths = [i.path for i in series.instances]
    paths[-1].write_bytes(corrupt_header(paths[-1].read_bytes()))
    result = next(DicomFolderScanner().scan_files(paths, folder=tmp_path, can_publish=lambda: False))
    seen = []
    original_stat = type(paths[0]).stat

    def observed_stat(path, *args, **kwargs):
        seen.append(path)
        return original_stat(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(type(paths[0]), "stat", observed_stat)
        recheck = _RecheckSources.scanned(paths, result, lambda: False)
        assert all(i not in recheck for i in result.series[0].instances)
    assert seen == [paths[-1]]


@pytest.mark.parametrize("kind", ["mpr", "montage", "compare2d", "plane"])
def test_append_does_not_substitute_incomplete_grid_into_an_open_view(scene, tmp_path, kind):
    window, app, warnings = scene
    full = phantom_series(tmp_path, 1, "A", "1.2.3.1", "20260101")
    other = phantom_series(tmp_path, 2, "A", "1.2.3.2", "20260102")
    key = full.series_instance_uid
    panel, ws = app.panelController, app.workspaceController
    publish(panel, full, tmp_path)
    publish(panel, other, tmp_path)
    if kind == "compare2d":
        ws.createCompareTab(key, other.series_instance_uid)
    else:
        ws.createTab(key, "Open", "2d" if kind == "plane" else kind)
    wait_until(lambda: ws.activeLoadState.status == "ready")
    if kind == "plane":
        ws.activeTab.twoDLayout.setMode(0, "coronal")
        wait_until(lambda: ws.activeViewport.loadState == "ready")
    tab = ws.activeTab
    assert not panel.update_series_session(DicomFolderScanSnapshot(tmp_path, 4, 3, 1, [missing_header(full)]))
    assert app._series_catalog.get_series(key) is full
    assert ws.activeTab is tab and ws.activeLoadState.status == "ready"
    assert not warnings, warnings
