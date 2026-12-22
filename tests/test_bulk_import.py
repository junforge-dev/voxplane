"""Large imports must stay cancellable, bounded and observable."""
from dataclasses import replace
from pathlib import Path
from threading import Event

import pytest
from PySide6.QtCore import QObject, QPointF, QTimer, QUrl, QMetaObject
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest

from voxplane.core import dicom_scanner as scanner
from voxplane.core.local_import import (
    ImportCancelled, ImportErrorDetail, ImportLimits, LocalImportSource, LocalImportStore,
)
from voxplane.ui.workers.dicom_scan_worker import DicomScanWorker
from test_local_import import drop_files, make_series
from test_pacs_qml import scene
from test_dicom_tags import make_dicom, wait_until, qt_app
from test_tag_qml import click, descendants, find


def test_twenty_thousand_files_do_not_rebuild_all_series_per_file(tmp_path, monkeypatch):
    instance = make_series(tmp_path, 1).instances[0]
    def read(path):
        index = int(path.stem)
        return replace(instance, path=path, sop_instance_uid=f"1.2.3.{index + 1}",
                       series_instance_uid=f"1.2.4.{index // 100 + 1}")
    monkeypatch.setattr(scanner, "_read_frames", lambda path: [read(path)])
    builds = []
    build = scanner._build_series_from_map
    def aggregate(*args, **kwargs):
        builds.append(len(args[0]))
        return build(*args, **kwargs)
    monkeypatch.setattr(scanner, "_build_series_from_map", aggregate)
    counts = []
    snapshots = list(scanner.DicomFolderScanner().scan_files(
        (tmp_path / f"{i}.dcm" for i in range(20_000)), folder=tmp_path,
        snapshot_interval=3600, progress=lambda total, *args: counts.append(total)))
    assert builds == [200]  # One final aggregation, not 20,000 growing copies.
    assert snapshots[-1].dicom_file_count == 20_000
    assert snapshots[-1].total_file_count == 20_000
    assert len(snapshots[-1].series) == 200 and counts[-1] == 20_000


def test_cancellation_keeps_every_already_read_instance(tmp_path, monkeypatch):
    instance = make_series(tmp_path, 1).instances[0]
    count = 0
    def read(path):
        nonlocal count
        count += 1
        return replace(instance, path=path, sop_instance_uid=f"1.2.3.{count}")
    monkeypatch.setattr(scanner, "_read_frames", lambda path: [read(path)])
    snapshots = list(scanner.DicomFolderScanner().scan_files(
        (tmp_path / f"{i}.dcm" for i in range(10_000)), folder=tmp_path,
        cancelled=lambda: count >= 1024, snapshot_interval=3600))
    assert len(snapshots) == 1 and snapshots[0].dicom_file_count == 1024


def test_empty_directory_tree_can_be_cancelled(tmp_path, monkeypatch):
    visited = 0
    def walk(*args, **kwargs):
        nonlocal visited
        for i in range(10_000):
            visited += 1
            yield str(tmp_path / str(i)), [], []
    monkeypatch.setattr(scanner.os, "walk", walk)
    messages = []
    with pytest.raises(ImportCancelled):
        LocalImportStore().prepare([tmp_path], cancelled=lambda: visited == 20, progress=messages.append)
    assert visited == 20 and "枚举" in messages[0]


def test_file_selection_can_be_cancelled_while_resolving_roots(tmp_path):
    worker = DicomScanWorker([tmp_path / str(i) for i in range(300)])
    calls = 0
    resolved = []
    worker.inputsResolved.connect(resolved.append)

    def stop():
        nonlocal calls
        calls += 1
        return calls >= 3

    with pytest.raises(ImportCancelled):
        worker._inspect_inputs(stop)
    assert calls == 3 and not resolved


def _drop_source(path, directory):
    if directory:
        path.mkdir()
        make_dicom(path / "first.dcm")
        make_dicom(path / "second.dcm", 2)
    else:
        make_dicom(path)


@pytest.mark.parametrize("directory", [False, True])
@pytest.mark.parametrize("change", ["after-drop", "restored", "missing"])
def test_invalid_probe_cannot_publish_the_wrong_history_or_save_scope(qt_app, tmp_path, directory, change):
    """Both the protection snapshot and staging must agree with the chosen kind."""
    target = tmp_path / "selection"
    if change == "after-drop":
        _drop_source(target, directory)
        source = str(target)
    else:
        if change == "restored":
            _drop_source(target, not directory)
        source = LocalImportSource(str(target), directory)
    worker = DicomScanWorker([source])
    errors, results = [], []

    def swap(inputs):
        if change != "missing":
            target.rename(tmp_path / "before")
        _drop_source(target, not directory if change == "after-drop" else directory)

    worker.inputsResolved.connect(swap)
    worker.failed.connect(errors.append)
    worker.finished.connect(results.append)
    try:
        worker.run()
        assert len(errors) == 1 and "重新选择" in errors[0]
        assert not results and not worker.recent_paths
    finally:
        worker.store.cleanup()


def test_unreadable_directory_is_reported_instead_of_silently_skipped(tmp_path, monkeypatch):
    def walk(*args, onerror=None, **kwargs):
        onerror(PermissionError("blocked"))
        return iter(())
    monkeypatch.setattr(scanner.os, "walk", walk)
    with pytest.raises(ImportErrorDetail, match="访问权限"):
        LocalImportStore().prepare([tmp_path])


@pytest.mark.parametrize("mode", ["empty", "failure", "mixed", "late-failure"])
def test_scan_releases_only_unpublished_archives(tmp_path, monkeypatch, mode):
    import zipfile
    from test_local_import import make_archive

    previous = tmp_path / "previous.zip"
    with zipfile.ZipFile(previous, "w") as out:
        out.writestr("old.dat", b"prior")
    store = LocalImportStore(tmp_path / "cache")
    previous_file, = store.prepare([previous])
    unknown = tmp_path / "text.zip"
    with zipfile.ZipFile(unknown, "w") as out:
        out.writestr("text.txt", b"not an image")
    sources = [unknown]
    if mode in ("mixed", "late-failure"):
        good = make_archive(tmp_path, make_series(tmp_path, 1), "zip")
        sources.insert(0, good)
    original = scanner.DicomFolderScanner.scan_files

    def simulate(self, *args, **kwargs):
        if mode == "failure":
            raise RuntimeError("scan failed after extraction")
        yield from original(self, *args, **kwargs)
        if mode == "late-failure":
            raise RuntimeError("scan failed after preview")

    monkeypatch.setattr(scanner.DicomFolderScanner, "scan_files", simulate)
    worker = DicomScanWorker(sources, store)
    visible, failed = [], []
    worker.process.connect(visible.append)
    worker.failed.connect(failed.append)
    worker.run()
    assert bool(failed) == ("failure" in mode)
    assert previous_file.read_bytes() == b"prior"
    assert not list(store.root.rglob("text.txt"))
    assert unknown.resolve() not in store.accepted_archives
    if mode in ("mixed", "late-failure"):
        image = visible[-1].series[0].instances[0]
        assert image.path.is_file() and store.source_for(image.path) == good.resolve()
        assert len(list(store.root.iterdir())) == 2
    else:
        assert list(store.root.iterdir()) == [previous_file.parent]


@pytest.mark.parametrize("study, count, skipped, expected", [
    ("new", 104, 0, [8, 56, 104]),  # fast first row, normal interval thereafter
    ("new", 104, 10, [11, 59, 104]),  # wait for the first usable file
    ("new", 104, 56, [57, 104]),  # no empty sidebar update
    ("new", 16, 0, [16]),  # nearly done at the early deadline
    ("new", 511, 0, [*range(8, 511, 48), 511]),  # keep the grace period below the cutoff
    ("new", 512, 0, [*range(2, 512, 48), 512]),  # large input, then the regular cadence
    ("new", 512, 7, [*range(8, 512, 48), 512]),  # no preview until an image is available
    ("other", 512, 0, [*range(48, 512, 48), 512]),  # preserve existing-workspace timing
    ("same", 512, 0, []),  # no early partial volumes during a large supplement
    ("other", 104, 0, [48, 96, 104]),  # leave an occupied workspace at the normal cadence
    ("same", 104, 0, []),  # supplement only after validating the complete study
])
def test_worker_fast_first_preview_only_for_long_new_imports(tmp_path, monkeypatch, study, count, skipped, expected):
    from types import SimpleNamespace
    from voxplane.ui.workers import dicom_scan_worker

    series = make_series(tmp_path, 1)
    template = series.instances[0]
    clock = SimpleNamespace(now=0.)
    clock.monotonic = lambda: clock.now
    monkeypatch.setattr(scanner, "time", clock)
    monkeypatch.setattr(dicom_scan_worker, "time", clock)

    def read(path):
        clock.now += 1 / 64
        index = int(path.stem)
        if index <= skipped:
            return []
        return [replace(template, path=path, sop_instance_uid=f"1.2.3.{index}",
                        study_instance_uid="1.2.99" if study == "other" else series.study_instance_uid,
                        series_instance_uid="1.2.4")]

    monkeypatch.setattr(scanner, "_read_frames", read)
    store = LocalImportStore()
    paths = [tmp_path / f"{i}.dcm" for i in range(1, count + 1)]
    monkeypatch.setattr(store, "prepare", lambda *a, **k: paths)
    base = {} if study == "new" else {series.series_instance_uid: series}
    worker = DicomScanWorker([tmp_path], store, base_series=base)
    previews, final = [], []

    def display(snapshot):
        previews.append(snapshot.total_file_count)
        clock.now += 0.25  # aggregation and display work must not shorten the next interval
        worker.acknowledge_process()

    worker.process.connect(display)
    worker.finished.connect(final.append)
    worker.run()
    assert len(final) == 1 and final[0].total_file_count == count
    assert final[0].dicom_file_count == count - skipped
    assert previews == expected


@pytest.mark.parametrize("resume", ["timeout", "page", "cancel"])
def test_scanner_gives_first_view_one_bounded_turn(tmp_path, monkeypatch, resume):
    files = [i.path for i in make_series(tmp_path, 4).instances]
    worker = DicomScanWorker(files)
    gate = worker.prioritize_first_view()
    assert gate is not None and not gate.is_set()
    assert worker.prioritize_first_view() is None
    waits = []
    monkeypatch.setattr(gate, "wait", lambda timeout: waits.append(timeout))
    if resume == "page":
        gate.set()
    if resume == "cancel":
        worker.resume_scan()
    finished = []
    worker.finished.connect(finished.append)
    try:
        worker.run()
        assert len(finished) == 1 and finished[0].dicom_file_count == 4
        assert len(waits) == int(resume == "timeout")
        assert all(0 < value <= .25 for value in waits)
        assert gate.is_set() and worker.prioritize_first_view() is None
    finally:
        worker.store.cleanup()


def test_worker_only_queues_one_preview_and_logs_unexpected_failures(tmp_path, monkeypatch, caplog):
    instance = make_series(tmp_path, 1).instances[0]
    monkeypatch.setattr(scanner, "_read_frames", lambda p: [replace(instance, path=p, sop_instance_uid=f"1.2.3.{int(p.stem) + 1}")])
    store = LocalImportStore()
    monkeypatch.setattr(store, "prepare", lambda *a, **k: [tmp_path / f"{i}.dcm" for i in range(200)])
    worker = DicomScanWorker([tmp_path], store)
    worker.process_report_interval = 0
    previews, final = [], []
    worker.process.connect(previews.append)
    worker.finished.connect(final.append)
    worker.run()  # No acknowledgement: a slow GUI must not accumulate previews.
    assert len(previews) == len(final) == 1
    assert final[0].dicom_file_count == 200
    monkeypatch.setattr(store, "prepare", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("synthetic failure")))
    errors = []
    worker.failed.connect(errors.append)
    worker.run()
    assert "应用日志" in errors[0] and "synthetic failure" in caplog.text


def task_dialog(window):
    dialog = window.findChild(QObject, "importTaskDialog")
    assert dialog is not None
    wait_until(lambda: dialog.property("visible"))
    return dialog


def dismiss_import_result(window, panel):
    """Click in the separate popup window if a completed import needs review."""
    assert not panel.scanning
    if panel.importTaskOpen:
        dialog = task_dialog(window)
        button = dialog.findChild(QObject, "importTaskClose")
        assert button.isVisible() and button.isEnabled()
        click(button.window(), button)
        wait_until(lambda: not panel.importTaskOpen and not dialog.property("visible"))


def test_first_and_last_slice_are_not_a_reconstruction_grid(scene, tmp_path, monkeypatch):
    from test_mpr_refresh import ready
    from test_series_sidebar import right_click
    from test_source_integrity import scanned_ct
    from voxplane.core.volume_manager import VolumeManager

    window, app, warnings = scene
    panel, ws = app.panelController, app.workspaceController
    full = scanned_ct(tmp_path)
    uid = full.series_instance_uid
    paths = [full.instances[index].path for index in (0, 2, 1)]
    # Publish z=0 and z=4 while z=2 is still unread. Building MPR now
    # would lock in 4 mm and the final 2 mm stack would be rejected.
    monkeypatch.setattr(DicomScanWorker, "process_report_interval", 0.)
    next_read, last_read = Event(), Event()
    read = scanner._read_frames

    def paused(path):
        if path == paths[1]:
            assert next_read.wait(20)
        if path == paths[2]:
            assert last_read.wait(20)
        return read(path)

    monkeypatch.setattr(scanner, "_read_frames", paused)
    try:
        assert panel.importUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        wait_until(lambda: panel.hasSeries)
        panel.selectSeries(uid)
        assert not panel.canOpenSeriesView(uid, "mpr")
        assert panel.canOpenSeriesView(uid, "tag")
        panel.openSeriesView(uid, "2d")
        wait_until(lambda: ws.activeViewport and ws.activeViewport.loadState == "ready")
        view = ws.activeViewport
        assert view.sliceCount == 1
        next_read.set()
        wait_until(lambda: view.sliceCount == 2 and not view.render_pending)
        assert panel.scanning and not panel.importTaskOpen
        for kind in ("mpr", "3d", "cpr", "4d", "montage"):
            assert not panel.canOpenSeriesView(uid, kind)
            panel.openSeriesView(uid, kind)
        assert not panel.compareController.supportsMprSeries(uid)
        assert "扫描" in panel.seriesViewError(uid, "mpr")
        assert not find(window, "openView-mpr").isEnabled()
        assert not ws.activeTab.twoDLayout.cells[0]["allowPlanes"]
        ws.activeTab.twoDLayout.setMode(0, "coronal")
        assert ws.activeViewport is view and ws.activeTab.twoDLayout.cells[0]["mode"] == "stack"
        right_click(window, find(window, "series-" + uid))
        assert not find(window, "seriesContextAction-mpr").isEnabled()
        assert not find(window, "seriesContextAction-cpr").isEnabled()
        assert not find(window, "seriesContextAction-comparempr").isEnabled()
    finally:
        next_read.set()
        last_read.set()
        wait_until(lambda: not panel.scanning)
    assert not panel.importError and view.sliceCount == 3
    assert panel.canOpenSeriesView(uid, "mpr") and panel.compareController.supportsMprSeries(uid)
    assert find(window, "openView-mpr").isEnabled()
    assert ws.activeTab.twoDLayout.cells[0]["allowPlanes"]
    # The context menu was already open when the final scan arrived.
    action = find(window, "seriesContextAction-mpr")
    assert action.isEnabled() and find(window, "seriesContextAction-comparempr").isEnabled()
    click(window, action)
    wait_until(lambda: ws.activeTabType == "mpr")
    ready(ws.activeTab)
    plan = VolumeManager.plan_reconstruction(panel._series_catalog.get_series(uid))
    assert plan.geometry.slice_spacing == 2 and plan.geometry.slice_count == 3
    assert ws.activeTab._target_mpr_state.frame.center_patient[2] == pytest.approx(2.)
    assert not warnings


@pytest.mark.parametrize("popup_first", [False, True])
@pytest.mark.parametrize("cancel", [False, True])
def test_reading_while_scanning_keeps_progress_off_the_image(scene, tmp_path, monkeypatch, popup_first, cancel):
    window, app, warnings = scene
    panel, ws = app.panelController, app.workspaceController
    instances = make_series(tmp_path, 4).instances
    files = [i.path for i in reversed(instances)]
    monkeypatch.setattr(DicomScanWorker, "process_report_interval", 0.)
    entered, release = Event(), Event()
    read = scanner._read_frames

    def paused(path):
        if path == files[1]:
            entered.set()
            assert release.wait(15)
        return read(path)

    monkeypatch.setattr(scanner, "_read_frames", paused)
    dialog = window.findChild(QObject, "importTaskDialog")
    try:
        assert panel.importUrls([QUrl.fromLocalFile(str(p)) for p in files])
        wait_until(lambda: entered.is_set() and panel.hasSeries)
        if popup_first:
            click(window, find(window, "sidebarImportSummary"))
            task_dialog(window)
        uid = panel.seriesItems[0]["seriesInstanceUid"]
        row = find(window, "series-" + uid)
        worker = panel._scan_worker
        turns = []
        grant = worker.prioritize_first_view

        def opening():
            gate = grant()
            turns.append(gate)
            return gate

        monkeypatch.setattr(worker, "prioritize_first_view", opening)
        assert row.isEnabled() and QMetaObject.invokeMethod(row, "activate")
        wait_until(lambda: ws.activeViewport and ws.activeViewport.loadState == "ready")
        assert len(turns) == 1
        wait_until(turns[0].is_set)
        assert ws.activeTabType == "2d"
        view = ws.activeViewport
        assert view.sliceCount == 1 and view.sliceIndex == 0
        first = view._modality_pixel.copy()
        assert not panel.importTaskOpen and not dialog.property("visible")
        bar = find(window, "sidebarImportProgress")
        assert bar.isVisible() and bar.property("value") == pytest.approx(.25)
        stop = find(window, "sidebarOpenFolder")
        assert stop.isEnabled() and panel.scanning
        if cancel:
            # A local import can outlive a change to PACS-only settings.
            sidebar = find(window, "sidebarContainer")
            sidebar.setProperty("compactRequired", False)
            sidebar.setProperty("collapsed", popup_first)
            app.pacsController.setSources(False, True)
            assert not app.pacsController.localEnabled
            name = "compactSidebarImport" if popup_first else "sidebarOpenFolder"

            def visible_stop():
                return next((i for i in descendants(window.contentItem())
                             if i.objectName() == name and i.isVisible()), None)

            wait_until(visible_stop)
            stop = visible_stop()
            assert stop and stop.isEnabled() and stop.parentItem().property("iconName") == "close"
            click(window, stop)
            wait_until(lambda: panel._scan_thread.isInterruptionRequested())
        else:
            status = next((i for i in descendants(window.contentItem())
                           if i.objectName() == "sidebarImportSummary" and i.isVisible()), None)
            assert status and "25%" in status.property("text")
            top = row.mapToScene(QPointF()).y()
            panel._handle_import_progress(999, 1000, 1, 0)
            QTest.qWait(30)
            assert "99%" in status.property("text") and "100%" not in status.property("text")
            assert row.mapToScene(QPointF()).y() == pytest.approx(top)
            panel._handle_import_progress(1000, 1000, 1, 0)
            assert "%" not in status.property("text") and "导入中" in status.property("text")
    finally:
        release.set()
        wait_until(lambda: not panel.scanning)
    assert ws.activeViewport is view
    wait_until(lambda: not view.render_pending and view.loadState == "ready")
    if cancel:
        assert 1 <= view.sliceCount < 4
    else:
        assert view.sliceCount == 4
    assert view.sliceIndex == view.sliceCount - 1
    if view.sliceCount > 1:
        assert int(find(window, "sliceControl").property("value")) == view.sliceCount
    assert (view._modality_pixel == first).all()
    assert dialog.property("visible") == panel.importTaskOpen == cancel
    if cancel:
        dismiss_import_result(window, panel)
        wait_until(lambda: not visible_stop())
    else:
        assert "%" not in status.property("text")
    assert not warnings


@pytest.mark.parametrize("directory", [False, True])
def test_retry_preserves_dropped_source_kind_until_the_original_returns(scene, tmp_path, directory):
    window, app, warnings = scene
    panel = app.panelController
    target, missing = tmp_path / "selection", tmp_path / "missing.dcm"
    _drop_source(target, directory)
    # The batch initially fails on a different input, before staging the selection.
    assert drop_files(window, [missing, target, target])
    wait_until(lambda: not panel.scanning)
    assert panel.importError and not panel.hasSeries
    dialog = task_dialog(window)
    retry = dialog.findChild(QObject, "importTaskRetry")
    message = dialog.findChild(QObject, "importTaskMessage")

    def retry_drop():
        wait_until(lambda: dialog.property("opened") and retry.isVisible() and retry.isEnabled())
        revision = panel.importActionRevision
        click(retry.window(), retry)
        wait_until(lambda: panel.importActionRevision > revision and not panel.scanning)

    make_dicom(missing, 3)
    original = target.rename(tmp_path / "original")
    _drop_source(target, not directory)
    for _ in range(2):
        retry_drop()
        assert panel.importError and not panel.hasSeries and not panel.recentImagePaths.items
        wait_until(lambda: message.isVisible() and "重新选择" in message.property("text"))
    target.rename(tmp_path / "other")
    original.rename(target)
    retry_drop()
    assert panel.hasSeries and not panel.importError
    assert panel.recentImagePaths.items == [str(missing.resolve()), str(target.resolve())]
    assert panel.recentImagePaths.directory_flag(str(target.resolve())) is directory
    assert not warnings, warnings


def test_import_task_reports_limit_and_retry_without_restoring_banner(scene, tmp_path):
    window, app, warnings = scene
    panel = app.panelController
    series = make_series(tmp_path, 3)
    panel._import_store.limits = ImportLimits(max_files=2)
    panel.importUrls([QUrl.fromLocalFile(str(i.path)) for i in series.instances])
    wait_until(lambda: not panel.scanning)
    dialog = task_dialog(window)
    assert panel.importError and "2 个上限" in panel.statusMessage
    QTest.qWait(4200)
    assert dialog.property("visible")  # Errors never auto-dismiss.
    panel._import_store.limits = ImportLimits()
    retry = dialog.findChild(QObject, "importTaskRetry")
    assert retry.isVisible() and retry.isEnabled()
    click(retry.window(), retry)
    wait_until(lambda: not panel.scanning)
    assert not panel.importError and panel.hasSeries
    wait_until(lambda: not dialog.property("visible"), timeout=6000)
    assert not warnings, warnings


@pytest.mark.parametrize("compact", [False, True])
def test_ordinary_import_has_inline_feedback_and_one_click_cancel(scene, tmp_path, monkeypatch, compact):
    """A long import with visible controls must not raise a window on its own."""
    window, app, warnings = scene
    panel = app.panelController
    sidebar = find(window, "sidebarContainer")
    sidebar.setProperty("compactRequired", False)
    sidebar.setProperty("collapsed", compact)
    sidebar.setProperty("expandedWidth", sidebar.property("maximumExpandedWidth"))
    action = find(window, "compactSidebarImport" if compact else "sidebarOpenFolder")
    toolbar = action.parentItem()
    initial = toolbar.property("shortLabel")
    entered, released = Event(), Event()

    def hold_import(*args, **kwargs):
        entered.set()
        assert released.wait(5)
        assert kwargs["cancelled"]()
        raise ImportCancelled()

    monkeypatch.setattr(panel._import_store, "prepare", hold_import)
    dialog = window.findChild(QObject, "importTaskDialog")
    opened = []
    dialog.visibleChanged.connect(lambda: opened.append(dialog.property("visible")))
    try:
        assert panel.importUrls([QUrl.fromLocalFile(str(tmp_path))])
        wait_until(entered.is_set)
        QTest.qWait(1100)
        assert panel.scanning and not any(opened)
        assert toolbar.property("iconName") == "close"
        assert toolbar.property("shortLabel") == "取消"
        assert toolbar.property("tooltipText") == "取消导入"
        assert find(window, "homeOpenImport").property("iconName") == "close"
        bar = find(window, "sidebarImportProgress")
        assert bar.property("indeterminate")
        panel._handle_import_progress(2, 5, 2, 0)
        assert not bar.property("indeterminate") and bar.property("value") == pytest.approx(.4)
        details = find(window, "compactImportDetails" if compact else "sidebarImportSummary")
        assert details.isVisible() and details.isEnabled()
        if not compact:
            assert "40%" in details.property("text")
        click(window, action)
        assert panel._scan_thread.isInterruptionRequested()
    finally:
        released.set()
        wait_until(lambda: not panel.scanning)
    assert not any(opened) and not bar.isVisible()
    assert toolbar.property("shortLabel") == initial and toolbar.property("iconName") == "nav-load-file"
    assert not warnings, warnings


@pytest.mark.parametrize("partial", [False, True])
def test_progress_task_keeps_gui_alive_and_cancel_is_visible(scene, tmp_path, monkeypatch, partial):
    window, app, warnings = scene
    panel = app.panelController
    entered, release = Event(), Event()
    prepare = panel._import_store.prepare
    def slow(*args, **kwargs):
        kwargs["progress"]("正在枚举文件 · 已发现 12,000 个文件")
        entered.set()
        assert release.wait(15)
        return prepare(*args, **kwargs)
    if partial:
        make_series(tmp_path, 3)
        read = scanner._read_frames
        def pause_after_read(path):
            frames = read(path)
            entered.set()
            assert release.wait(15)
            return frames
        monkeypatch.setattr(scanner, "_read_frames", pause_after_read)
    else:
        monkeypatch.setattr(panel._import_store, "prepare", slow)
    pulses = []
    timer = QTimer()
    timer.setInterval(10)
    timer.timeout.connect(lambda: pulses.append(1))
    timer.start()
    try:
        panel.importUrls([QUrl.fromLocalFile(str(tmp_path))])
        wait_until(entered.is_set)
        assert not panel.importTaskOpen
        click(window, find(window, "sidebarImportSummary"))
        dialog = task_dialog(window)
        wait_until(lambda: len(pulses) > 5)
        assert dialog.findChild(QObject, "importTaskProgress").property("indeterminate")
        button = dialog.findChild(QObject, "importTaskClose")
        click(button.window(), button)
        release.set()
        wait_until(lambda: not panel.scanning)
        assert "取消" in panel.statusMessage
        assert panel.hasSeries == partial
        assert panel.importTaskOpen == dialog.property("visible") == partial
        if partial:
            click(button.window(), button)
            wait_until(lambda: not panel.importTaskOpen)
    finally:
        release.set()
        timer.stop()
    assert not warnings, warnings


@pytest.mark.parametrize("compact", [False, True])
def test_detail_window_can_return_to_sidebar_without_cancelling(scene, tmp_path, monkeypatch, compact):
    window, app, warnings = scene
    panel = app.panelController
    sidebar = find(window, "sidebarContainer")
    sidebar.setProperty("compactRequired", False)
    sidebar.setProperty("collapsed", compact)
    sidebar.setProperty("expandedWidth", 200)
    entered, release = Event(), Event()
    prepare = panel._import_store.prepare
    series = make_series(tmp_path, 3)

    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(15)
        return prepare(*args, **kwargs)

    monkeypatch.setattr(panel._import_store, "prepare", slow)
    try:
        # The scene also writes settings into tmp_path. Import only DICOM files.
        assert panel.importUrls([QUrl.fromLocalFile(str(i.path)) for i in series.instances])
        wait_until(entered.is_set)
        show = find(window, "compactImportDetails" if compact else "sidebarImportSummary")
        assert show.isEnabled() and show.isVisible()
        click(window, show)
        dialog = task_dialog(window)
        hide = dialog.findChild(QObject, "importTaskBackground")
        assert hide and hide.isVisible() and hide.isEnabled()
        click(hide.window(), hide)
        wait_until(lambda: not panel.importTaskOpen and not dialog.property("visible"))
        assert panel.scanning and not panel._scan_thread.isInterruptionRequested()
        assert show.isVisible() and show.isEnabled()
        click(window, show)
        assert task_dialog(window).property("visible")
    finally:
        release.set()
        wait_until(lambda: not panel.scanning)
    assert panel.hasSeries and not panel.importTaskOpen and not panel.importError, panel.statusMessage
    assert len(app._series_catalog.get_series(series.series_instance_uid).instances) == 3
    assert not warnings, warnings


@pytest.mark.parametrize("compact", [False, True])
def test_open_image_during_history_commit_has_no_late_cancel(scene, tmp_path, monkeypatch, compact):
    from threading import get_ident
    from PySide6.QtCore import Qt
    from voxplane.settings import recent_image_paths

    window, app, warnings = scene
    panel, workspace = app.panelController, app.workspaceController
    sidebar = find(window, "sidebarContainer")
    sidebar.setProperty("compactRequired", False)
    sidebar.setProperty("collapsed", compact)
    source = make_series(tmp_path, 3)
    reader = get_ident()
    entered, release = Event(), Event()
    save = recent_image_paths.RecentImagePathsStore.save

    def held(store, items, directory):
        entered.set()
        if get_ident() != reader:
            assert release.wait(15)
        return save(store, items, directory)

    monkeypatch.setattr(recent_image_paths.RecentImagePathsStore, "save", held)
    try:
        assert panel.importUrls([QUrl.fromLocalFile(str(i.path)) for i in source.instances])
        wait_until(entered.is_set)
        wait_until(lambda: panel._scan_thread is None)
        assert panel.scanning and panel.importFinalizing
        stop = find(window, "compactSidebarImport" if compact else "sidebarOpenFolder")
        assert stop.isVisible() and not stop.isEnabled()
        assert not find(window, "homeContinueImport").isEnabled()
        click(window, find(window, "compactImportDetails" if compact else "sidebarImportSummary"))
        dialog = task_dialog(window)
        assert not dialog.findChild(QObject, "importTaskClose").isEnabled()
        assert "最近" in dialog.findChild(QObject, "importTaskMessage").property("text")
        hide = dialog.findChild(QObject, "importTaskBackground")
        assert hide.isEnabled()
        click(hide.window(), hide)
        wait_until(lambda: not panel.importTaskOpen and not dialog.property("visible"))
        open_selected = find(window, "homeOpenSelected")
        assert open_selected.isVisible() and open_selected.isEnabled()
        click(window, open_selected)
        wait_until(lambda: workspace.activeViewport and workspace.activeViewport.loadState == "ready")
        assert workspace.activeViewport.sliceCount == 3
        assert panel.scanning and not panel.recentImagePaths.items
        if compact:
            click(window, find(window, "toggleViewportMaximize"))
            wait_until(lambda: not sidebar.isVisible())
            panel.showImportDetails()
            dialog = task_dialog(window)
            wait_until(lambda: dialog.property("opened"))
            hide = dialog.findChild(QObject, "importTaskBackground")
            assert hide.isVisible() and hide.isEnabled()
            # DialogKeys expects the native pop-up to have keyboard focus.
            hide.window().requestActivate()
            wait_until(lambda: dialog.property("activeFocus"))
            QTest.keyClick(hide.window(), Qt.Key_Escape)
            wait_until(lambda: not panel.importTaskOpen)
            QTest.qWait(1000)
            assert not dialog.property("visible") and panel.scanning
            click(window, find(window, "toggleViewportMaximize"))
            wait_until(sidebar.isVisible)
    finally:
        release.set()
        wait_until(lambda: not panel.scanning)
    assert stop.isEnabled() and not panel.importTaskOpen
    assert len(panel.recentImagePaths.items) == 3
    assert not warnings, warnings


def test_many_small_archives_do_not_flood_gui_status_events(tmp_path, monkeypatch):
    import zipfile
    from voxplane.core import local_import
    monkeypatch.setattr(local_import.time, "monotonic", lambda: 100.0)
    archives = []
    for index in range(100):
        path = tmp_path / f"{index}.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("file.dcm", b"not a DICOM")
        archives.append(path)
    messages = []
    store = LocalImportStore()
    try:
        assert len(store.prepare(archives, progress=messages.append)) == 100
        assert len(messages) == 1  # Enumeration/short archives share the same reporting interval.
    finally:
        store.cleanup()


def test_task_window_size_and_buttons_stay_fixed_for_long_progress_and_errors(scene, tmp_path):
    window, app, warnings = scene
    panel = app.panelController
    panel._set_scanning(True)
    panel._import_task_open = True
    panel.importTaskChanged.emit()
    dialog = task_dialog(window)
    area = dialog.findChild(QObject, "importTaskMessageArea")
    message = dialog.findChild(QObject, "importTaskMessage")
    close = dialog.findChild(QObject, "importTaskClose")
    popup = message.window()
    QTest.qWait(80)
    geometry = (dialog.property("width"), dialog.property("height"), popup.width(), popup.height())
    button_y = close.mapToScene(QPointF()).y()
    cases = [
        (True, False, "正在枚举文件 · 已发现 1 个文件"),
        (True, False, "正在解压文件 · 已发现 99,999 个文件 · 已解压 32,768.0 MiB"),
        (True, False, "正在读取影像 · 100,000 / 100,000 个文件\n识别 99,999 个 DICOM · 跳过 1 个文件"),
        (False, True, "无法读取：" + "很长的目录名称" * 80),
        (False, True, "Cannot read: " + "VeryLongPathWithoutAnySpaces/" * 60),
        (False, False, "已取消导入；已载入的序列仍可使用。"),
        (False, False, "已导入 1 个序列"),
    ]
    try:
        for index, (scanning, error, text) in enumerate(cases):
            panel._set_status(text, error)
            panel._set_scanning(scanning)
            QTest.qWait(60)
            assert (dialog.property("width"), dialog.property("height"), popup.width(), popup.height()) == geometry
            assert message.width() <= area.property("availableWidth")
            assert close.mapToScene(QPointF()).y() == button_y
            assert close.mapToScene(QPointF(close.width(), close.height())).y() < popup.height()
            if error:
                assert area.property("contentHeight") > area.height()  # Full error remains scrollable.
            frame = popup.grabWindow()
            for x, y in ((0, 0), (frame.width() - 1, 0), (0, frame.height() - 1),
                         (frame.width() - 1, frame.height() - 1)):
                assert frame.pixelColor(x, y) == QColor("#1b2128")  # No nested rounded frame.
            assert frame.save(str(tmp_path / f"import-state-{index}.png"))
        QMetaObject.invokeMethod(message, "selectAll")
        assert message.property("selectedText") == panel.statusMessage
        assert close.property("text") == "确定" and close.isVisible()
        click(popup, close)
        wait_until(lambda: not panel.importTaskOpen)
        assert not popup.isVisible()
    finally:
        panel._set_scanning(False)
        panel.closeImportTask()
    assert not warnings, warnings


@pytest.mark.parametrize("outcome", ["clean", "duplicate", "existing", "existing-copies", "existing-unreadable",
                                     "restored", "mixed-existing", "non-dicom", "empty", "bad-archive"])
def test_import_feedback_matches_outcome(scene, tmp_path, outcome):
    window, app, warnings = scene
    panel = app.panelController
    folder = tmp_path / "images"
    folder.mkdir()
    series = make_series(folder, 3)
    paths = [i.path for i in series.instances]
    dialog = window.findChild(QObject, "importTaskDialog")
    notice = window.findChild(QObject, "importAlreadyListedNotice")
    opened = []
    dialog.visibleChanged.connect(lambda: opened.append(dialog.property("visible")))
    if outcome in ("existing", "existing-copies", "existing-unreadable", "restored", "mixed-existing"):
        previous = paths[:2] if outcome == "mixed-existing" else paths
        assert panel.importUrls([QUrl.fromLocalFile(str(p)) for p in previous])
        wait_until(lambda: not panel.scanning)
        assert not panel.importTaskOpen and not dialog.property("visible")
        if outcome == "restored":
            panel.clearSeries()
            assert not panel.hasSeries
    if outcome in ("duplicate", "existing-copies"):
        duplicate = folder / "copy.dcm"
        duplicate.write_bytes(paths[0].read_bytes())
        paths.append(duplicate)
    elif outcome in ("non-dicom", "existing-unreadable", "empty"):
        unreadable = folder / "not-an-image.txt"
        unreadable.write_text("not a DICOM")
        paths = [unreadable] if outcome == "empty" else paths + [unreadable]
    elif outcome == "bad-archive":
        archive = folder / "corrupt.zip"
        archive.write_bytes(b"not a ZIP archive")
        paths = [archive]
    assert panel.importUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    wait_until(lambda: not panel.scanning)
    if outcome in ("clean", "existing", "existing-copies", "restored"):
        assert not any(opened)
        assert not panel.importTaskOpen and not dialog.property("visible")
        assert not panel.importError and panel.hasSeries
        assert len(app._series_catalog.get_series(series.series_instance_uid).instances) == 3
        assert notice.property("visible") == (outcome in ("existing", "existing-copies"))
        if notice.property("visible"):
            assert notice.property("text") == "影像已在列表中"
            assert not window.property("shortcutPopupOpen")
            wait_until(lambda: not notice.property("visible"), timeout=5000)
    else:
        assert panel.importTaskOpen and dialog.property("visible")
        assert not notice.property("visible")
        assert panel.importError == (outcome in ("empty", "bad-archive"))
        if outcome == "mixed-existing":
            assert "已在列表中" in panel.statusMessage
            assert panel._last_import_snapshot.existing_file_count == 2
            assert len(app._series_catalog.get_series(series.series_instance_uid).instances) == 3
        elif outcome in ("duplicate", "non-dicom"):
            assert panel._last_import_snapshot.skipped_file_count == 1
        QTest.qWait(4200)
        assert panel.importTaskOpen and dialog.property("visible")
        button = dialog.findChild(QObject, "importTaskClose")
        assert button.property("text") == "确定"
        dismiss_import_result(window, panel)
    assert not warnings, warnings


@pytest.mark.parametrize("reason", ["grid", "version", "ownership"])
def test_conflict_enter_acknowledges_without_repeat_import(scene, tmp_path, reason):
    """Rescanning the same paths cannot resolve a conflict with the open study."""
    import pydicom
    from PySide6.QtCore import Qt
    from test_mpr_refresh import ready
    from test_source_integrity import scanned_ct
    window, app, warnings = scene
    panel = app.panelController
    full = scanned_ct(tmp_path)
    assert panel.importUrls([QUrl.fromLocalFile(str(i.path)) for i in full.instances[1:]])
    wait_until(lambda: not panel.scanning)
    panel.openSeriesView(full.series_instance_uid, "mpr")
    ready(app.workspaceController.activeTab)
    incoming = full.instances[1 if reason == "version" else 0].path
    ds = pydicom.dcmread(incoming)
    if reason == "grid":
        ds.ImagePositionPatient = [0, 0, -12]
    elif reason == "version":
        ds.PixelData = bytes(len(ds.PixelData))
    else:
        ds.PatientID = "UNRELATED"
    ds.save_as(incoming, enforce_file_format=True)
    assert panel.importUrls([QUrl.fromLocalFile(str(incoming))])
    wait_until(lambda: not panel.scanning and panel.importError)
    dialog = task_dialog(window)
    retry = dialog.findChild(QObject, "importTaskRetry")
    close = dialog.findChild(QObject, "importTaskClose")
    message = dialog.findChild(QObject, "importTaskMessage")
    conflict = panel.statusMessage
    assert panel.importConflict and message.property("text") == conflict
    # The non-modal task can stay open while the user manages bookmarks.
    favorites = panel.favoriteDirectories
    assert favorites.add(str(tmp_path))
    assert favorites.requestAdd(str(tmp_path))
    wait_until(lambda: not favorites.busy)
    assert favorites.isError and favorites.message != conflict
    assert panel.importConflict and message.property("text") == conflict
    assert not retry.isVisible() and close.isVisible() and close.isEnabled()
    assert close.property("actionRole") == "primary"
    starts = []
    panel.scanningChanged.connect(lambda: starts.append(panel.scanning))
    QTest.keyClick(close.window(), Qt.Key_Enter)
    wait_until(lambda: not panel.importTaskOpen)
    assert not starts and not warnings
