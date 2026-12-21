"""A failed or staged local import can omit an open file from its frame list."""
from threading import get_ident
from zipfile import ZipFile

import pytest
from pydicom import dcmread, uid

from isotome_core.errors import IsotomeValueError
from test_dicom_tags import qt_app, wait_until
from test_mixed_study_recovery import encoded
from test_multiframe_review import committed
from test_source_integrity import scanned_ct
from test_workspace_persistence import draw_length
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.i18n import message
from voxplane.ui.app_controller import AppController
from voxplane.ui.dicom_image_provider import DicomImageProvider
from voxplane.ui.workers import dicom_scan_worker


@pytest.fixture
def open_stack(qt_app, tmp_path):
    folder = tmp_path / "patient" / "nested"
    folder.mkdir(parents=True)
    series = scanned_ct(folder)
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        panel, ws = app.panelController, app.workspaceController
        assert panel._start_import([folder])
        wait_until(lambda: not panel.scanning)
        panel.openSeriesView(series.series_instance_uid, "2d")
        wait_until(lambda: ws.activeViewport and committed(ws.activeViewport, 0))
        view = ws.activeViewport
        draw_length(view)
        view.textAnnotationController.setAnnotationText("first")
        view.textAnnotationController.addAnnotation(10, 11, 25, 26)
        assert view.textAnnotationController.annotationItems
        renders = []
        view.renderRequested.connect(renders.append)
        yield app, view, series.first_file, renders
    finally:
        app.shutdown()


def _replacement(path):
    ds = dcmread(path)
    ds.PatientName, ds.PatientID = "B", "B"
    ds.StudyInstanceUID, ds.SeriesInstanceUID = "1.2.3.2", "1.2.3.2.71"
    ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = uid.generate_uid()
    return encoded(ds)


def _assert_retired(app, view, renders, *, missing=False):
    assert app.workspaceController.activeViewport is view
    assert len(renders) == 1 and view.loadState == "error"
    assert view.errorMessage == message("viewer.sourceUnavailable" if missing else "results.changedSource")
    assert not view.imageSource and not view.scalarDisplay and view._frame_meta is None
    assert not view._measure_controller.visible_measurements and not view.textAnnotationController.annotationItems
    assert view._measure_controller._measurements and not app.exportController.canExportPng


@pytest.mark.parametrize("case", [
    "zip", "empty", "removed", "bad-zip", "bad-directory", "missing-path",
    "normal", "unrelated", "broken-sibling", "unrelated-broken",
])
def test_directory_and_rejected_inputs_recheck_only_affected_open_images(open_stack, tmp_path, case, monkeypatch):
    app, view, path, renders = open_stack
    panel, frame = app.panelController, view._frame_meta
    root = path.parent.parent
    original = path.resolve()
    gui_thread, probes = get_ident(), []
    file_revision = dicom_scan_worker.file_revision

    def probe(source):
        probes.append((source, get_ident()))
        return file_revision(source)

    monkeypatch.setattr(dicom_scan_worker, "file_revision", probe)
    selected = path if case in ("bad-zip", "missing-path") else root
    if case == "zip":
        data = _replacement(path)
        with ZipFile(path, "w") as archive:
            archive.writestr("new.dcm", data)
    elif case in ("bad-zip", "bad-directory", "broken-sibling"):
        target = root / "broken.zip" if case == "broken-sibling" else path
        target.write_bytes(b"PK\x03\x04broken")
    elif case in ("removed", "missing-path"):
        path.unlink()
    elif case == "empty":
        for item in path.parent.iterdir():
            item.unlink()
    elif case in ("unrelated", "unrelated-broken"):
        selected = tmp_path / "patient-copy"
        selected.mkdir()
        (selected / path.name).write_bytes(_replacement(path) if case == "unrelated" else b"PK\x03\x04broken")
    assert panel._start_import([selected])
    wait_until(lambda: not panel.scanning and not view.render_pending)
    if case in ("bad-zip", "bad-directory", "broken-sibling", "unrelated-broken"):
        assert panel.importError and panel.statusMessage == message("text.0208")
    elif case in ("empty", "missing-path"):
        assert panel.importError
    else:
        assert not panel.importError
    if case in ("bad-zip", "bad-directory", "broken-sibling", "missing-path"):
        assert [source for source, _ in probes] == [original] and probes[0][1] != gui_thread
    else:
        assert not probes
    if case in ("normal", "unrelated", "broken-sibling", "unrelated-broken"):
        assert not renders and committed(view, 0) and view._frame_meta is frame
        assert view._measure_controller.visible_measurements and view.textAnnotationController.annotationItems
    else:
        _assert_retired(app, view, renders, missing=case in ("empty", "removed", "missing-path"))


@pytest.mark.parametrize("conflict", [False, True])
def test_retained_preview_does_not_hide_a_replaced_previous_source(open_stack, tmp_path, monkeypatch, conflict):
    app, view, path, renders = open_stack
    panel = app.panelController
    first = tmp_path / "another.dcm"
    first.write_bytes(_replacement(path))
    path.write_bytes(b"changed")
    scan = DicomFolderScanner.scan_files

    def interrupted(scanner, files, **kwargs):
        yield from scan(scanner, [first], **kwargs)
        if conflict:
            raise IsotomeValueError("import.conflictingSeries")
        raise RuntimeError("simulated scan failure")

    monkeypatch.setattr(DicomFolderScanner, "scan_files", interrupted)
    assert panel._start_import([first, path])
    wait_until(lambda: not panel.scanning and not view.render_pending)
    assert panel.importError and panel.importConflict == conflict
    assert message("import.unverifiedSeries") in panel.statusMessage
    preview = app._series_catalog.get_series("1.2.3.2.71")
    assert ("", "") in preview.unreadable_instances
    _assert_retired(app, view, renders)


def test_secondary_probe_failure_still_finishes_with_original_import_error(qt_app, tmp_path, monkeypatch):
    series = scanned_ct(tmp_path)
    item = series.instances[0]
    item.path.write_bytes(b"PK\x03\x04broken")

    def unavailable(_path):
        raise RuntimeError("revision probe failed")

    monkeypatch.setattr(dicom_scan_worker, "file_revision", unavailable)
    worker = dicom_scan_worker.DicomScanWorker(
        [item.path], base_series={series.series_instance_uid: series}, displayed_revisions=[item.source_revision],
    )
    errors = []
    worker.failed.connect(errors.append)
    worker.run()
    assert errors == [message("text.0208")]
    assert item in worker.recheck_sources
