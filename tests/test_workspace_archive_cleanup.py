"""Replacing a workspace must neither leak its ZIP contents nor remove live inputs."""
from threading import Event, get_ident
from time import monotonic
import zipfile

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QMessageBox

from test_dicom_tags import qt_app, wait_until
from test_series_sidebar import phantom_series
from voxplane.ui.app_controller import AppController
from voxplane.ui.dicom_image_provider import DicomImageProvider


def let_workers_run():
    # Yield the GIL while the delayed cleanup and any Python workers can run.
    deadline = monotonic() + 0.5
    wait_until(lambda: monotonic() >= deadline)


@pytest.fixture
def opened(qt_app, tmp_path, monkeypatch):
    folder = tmp_path / 'original'
    folder.mkdir()
    series = phantom_series(folder, 1, 'SYNTHETIC', '1.2.3.1', '20260903')
    archive = tmp_path / 'study.zip'
    with zipfile.ZipFile(archive, 'w') as output:
        for instance in series.instances:
            output.write(instance.path, instance.path.name)
    original = archive.read_bytes()
    app = AppController(DicomImageProvider(), settings_path=tmp_path / 'settings.json')
    doc = app.workspaceDocumentController
    doc._autosave.stop()
    panel = app.panelController
    monkeypatch.setattr(doc, '_ask_new_workspace', lambda: QMessageBox.Discard)
    try:
        assert panel.importUrls([QUrl.fromLocalFile(str(archive))])
        wait_until(lambda: not panel.scanning)
        assert not panel.importError, panel.statusMessage
        extracted = app._series_catalog.get_series(series.series_instance_uid)
        root = panel._import_store.root
        assert extracted.first_file.is_relative_to(root) and extracted.first_file.is_file()
        yield app, doc, root, extracted
    finally:
        app.shutdown()
    assert archive.read_bytes() == original
    assert all(instance.path.is_file() for instance in series.instances)
    assert not root.exists()


@pytest.mark.parametrize('action', ['new', 'restore'])
def test_retire_previous_extraction_while_app_stays_open(opened, tmp_path, action):
    app, doc, root, record = opened
    app.workspaceController.createTab(record.series_instance_uid, 'CT', '2d')
    wait_until(lambda: app.workspaceController.activeLoadState.status == 'ready')
    path = tmp_path / 'test.voxworkspace'
    assert doc.save_to(path)
    wait_until(lambda: not doc.busy)
    assert not doc.isError, doc.message
    if action == 'restore':
        assert doc.restore_from(path)
        wait_until(lambda: not doc.busy)
        assert not doc.isError, doc.message
    else:
        assert doc.newWorkspace()
    wait_until(lambda: not root.exists())
    if action == 'restore':
        current = app._series_catalog.get_series(record.series_instance_uid)
        assert current.first_file != record.first_file and current.first_file.is_file()
        assert app.workspaceController.activeLoadState.status == 'ready'
    assert path.is_file()


@pytest.mark.parametrize('reader', ['render', 'prefetch', 'preview', 'tags', 'thumbnail'])
def test_old_inputs_outlive_queued_readers(opened, monkeypatch, reader):
    app, doc, root, record = opened
    started, resume, done = Event(), Event(), Event()
    results = []

    def read():
        started.set()
        if resume.wait(10):
            results.append(record.first_file.is_file())
        done.set()

    if reader == 'render':
        worker = app.render_service._worker
        reset = worker._reset_decoders

        def delayed_reset():
            read()
            reset()

        monkeypatch.setattr(worker, '_reset_decoders', delayed_reset)
    elif reader == 'prefetch':
        app.render_service._read_ahead.start(read)
    elif reader == 'preview':
        app.seriesExportController._preview_pool.start(read)
    elif reader == 'tags':
        from voxplane.model.dicom_tags import TagReadRequest
        service = app.workspaceController._tag_read_service
        monkeypatch.setattr(service, '_reader', lambda path: read() or [])
        service.submit(TagReadRequest('read', 'tab', 'one', record.first_file))
    else:
        from PySide6.QtGui import QImage
        from voxplane.service.thumbnail_service import ThumbnailRequest
        service = app.panelController._thumbnail_service
        wait_until(lambda: not service.busy)
        monkeypatch.setattr(service, '_reader', lambda path: read() or QImage())
        service.submit(ThumbnailRequest('other', record.first_file))
    try:
        if reader != 'render':
            wait_until(started.is_set)
        if reader == 'tags':
            service.cancel('tab')
        if reader == 'thumbnail':
            service.cancel('other')
        assert doc.newWorkspace()
        wait_until(started.is_set)
        let_workers_run()
        assert root.is_dir() and record.first_file.is_file()
    finally:
        resume.set()
    wait_until(done.is_set)
    assert results == [True]
    wait_until(lambda: not root.exists())


def test_open_export_keeps_input_until_its_dialog_closes(opened):
    app, doc, root, record = opened
    export = app.seriesExportController
    export.openSeries(record.series_instance_uid)
    assert export.dialogOpen
    assert doc.newWorkspace()
    let_workers_run()
    assert record.first_file.is_file()
    export.closeDialog()
    wait_until(lambda: not root.exists())


def test_cancel_new_does_not_retire_live_input(opened, monkeypatch):
    app, doc, root, record = opened
    monkeypatch.setattr(doc, '_ask_new_workspace', lambda: QMessageBox.Cancel)
    doc.mark_dirty()
    assert not doc.newWorkspace()
    let_workers_run()
    assert record.first_file.is_file() and app.panelController._import_store.root == root


def test_removal_is_off_the_gui_thread_and_shutdown_joins_it(opened, monkeypatch):
    app, doc, root, record = opened
    store = app.panelController._import_store
    cleanup = store.cleanup
    calls = []
    main = get_ident()

    def remove():
        calls.append(get_ident())
        cleanup()

    monkeypatch.setattr(store, 'cleanup', remove)
    assert doc.newWorkspace()
    wait_until(lambda: not root.exists())
    app.shutdown()
    assert len(calls) == 1 and calls[0] != main


def test_sharing_failure_retries_at_exit_and_preserves_the_current_store(opened, monkeypatch):
    app, doc, root, record = opened
    store = app.panelController._import_store
    cleanup = store.cleanup
    calls = []

    def locked_once():
        calls.append(True)
        if len(calls) == 1:
            raise PermissionError("busy file")
        cleanup()

    monkeypatch.setattr(store, 'cleanup', locked_once)
    assert doc.newWorkspace()
    wait_until(lambda: len(calls) == 1)
    assert record.first_file.is_file()
    current = app.panelController._import_store
    active = current.root / 'current'
    active.write_text('still active')
    let_workers_run()
    assert active.read_text() == 'still active'
    app.shutdown()
    assert len(calls) == 2 and not root.exists()


def test_a_live_reference_in_the_new_catalog_keeps_the_previous_directory(opened):
    app, doc, root, record = opened
    from voxplane.model import DicomFolderScanSnapshot

    assert doc.newWorkspace()
    # An operator can locate a missing source manually, including in a previous extraction.
    app._series_catalog.update(DicomFolderScanSnapshot(root, 3, 3, 0, [record]))
    let_workers_run()
    assert record.first_file.is_file()


def test_two_replacements_and_an_immediate_shutdown_never_leak_a_directory(opened):
    app, doc, first, _ = opened
    assert doc.newWorkspace()
    second = app.panelController._import_store.root
    control = second / 'second'
    control.write_text('only for this session')
    assert doc.newWorkspace()
    app.shutdown()
    assert not first.exists() and not second.exists()


def test_live_phase_outside_the_primary_stack_also_protects_its_input(opened):
    from dataclasses import replace
    from voxplane.model import DicomFolderScanSnapshot, DicomPhaseRecord

    app, doc, root, record = opened
    assert doc.newWorkspace()
    phase = DicomPhaseRecord(1, tuple(record.instances))
    linked = replace(record, instances=(), phases=(phase,))
    app._series_catalog.update(DicomFolderScanSnapshot(root, 3, 3, 0, [linked]))
    assert app._series_catalog.references_directory(root)
    let_workers_run()
    assert record.first_file.is_file()


def test_empty_panel_needs_no_thumbnail_worker_to_retire_inputs(opened, monkeypatch):
    app, doc, root, record = opened
    wait_until(lambda: not app.panelController._thumbnail_service.busy)
    monkeypatch.setattr(app.panelController, '_thumbnail_service', None)
    assert doc.newWorkspace()
    wait_until(lambda: not root.exists())


@pytest.mark.parametrize("source", ("main", "report", "dicom", "batch"))
def test_pending_jobs_keep_their_source_after_a_window_closes(opened, source):
    from voxplane.ui.controller.window_workspace_controller import WindowWorkspaceController

    app, doc, root, record = opened
    manager = app.windowManager
    if source == 'main':
        job = app.exportController
    elif source == 'batch':
        job = app.ctAnalysisController
    else:
        other = WindowWorkspaceController(manager, 'detached')
        manager.sessions['detached'] = other
        export = other.exportController
        job = export.measurementReport if source == 'report' else export.dicomResults
    if source == 'batch':
        job._batch = object()
    else:
        job._busy = True
    try:
        if source in ('report', 'dicom'):
            manager._retire('detached')
            assert other in manager._retired
        assert doc.newWorkspace()
        if source == 'batch':
            assert job.busy
        else:
            assert manager.exporting
        let_workers_run()
        assert record.first_file.is_file()
    finally:
        if source == 'batch':
            job._batch = None
        else:
            job._busy = False
    wait_until(lambda: not root.exists())


def test_caller_owned_directory_is_never_retired(qt_app, tmp_path):
    from voxplane.core.local_import import LocalImportStore

    source = tmp_path / 'provided'
    series_store = LocalImportStore(source)
    data = series_store.root / 'source'
    data.write_bytes(b'example')
    app = AppController(DicomImageProvider(), settings_path=tmp_path / 'app.json')
    try:
        app.panelController._import_store = series_store
        doc = app.workspaceDocumentController
        assert doc.newWorkspace()
        assert doc._retired_imports is None
    finally:
        app.shutdown()
    assert data.read_bytes() == b'example'
