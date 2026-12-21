"""Cross-check real scans, render requests and output against the same source."""
import pydicom
import pytest

from isotome_core.errors import error_code
from test_dicom_tags import catalog_for, qt_app
from test_series_sidebar import phantom_series
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.volume_manager import VolumeManager
from voxplane.model import StackRenderRequest, MontageRenderRequest
from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker
from voxplane.ui.workers.dicom_scan_worker import DicomScanWorker


def scanned_ct(tmp_path):
    source = phantom_series(tmp_path, 1, 'A', '1.2.3.1', '20261201')
    paths = [i.path for i in source.instances]
    result = next(DicomFolderScanner().scan_files(paths, folder=tmp_path, can_publish=lambda: False))
    return result.series[0]


def change_file(path, *, patient=True):
    ds = pydicom.dcmread(path)
    if patient:
        ds.PatientID = 'B'
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = '1.2.3.999.8'
        ds.StudyInstanceUID = '1.2.3.999.9'
        ds.SeriesInstanceUID = '1.2.3.999.10'
    ds.PixelSpacing = [2., 3.]
    ds.PixelData = (ds.pixel_array + 100).astype('<u2').tobytes()
    new = path.with_suffix('.partial')
    ds.save_as(new, enforce_file_format=True)
    new.replace(path)


@pytest.mark.parametrize('kind', [StackRenderRequest, MontageRenderRequest])
@pytest.mark.parametrize('cached', [False, True])
@pytest.mark.parametrize('patient', [True, False])
def test_stale_slice_never_rendered_with_old_geometry(tmp_path, kind, cached, patient):
    series = scanned_ct(tmp_path)
    catalog = catalog_for(series, tmp_path)
    worker = DicomRenderWorker(catalog, VolumeManager())
    good, bad = [], []
    worker.render_finished.connect(good.append)
    worker.render_failed.connect(bad.append)
    request = kind(request_id='frame', viewport_id='v', series_uid=series.series_instance_uid,
                   window=None, inverted=False, slice_index=1)
    if cached:
        worker.handleRenderRequest(request)
        assert good.pop().modality_pixel[48, 48] == 36 and not bad
    change_file(series.instances[1].path, patient=patient)
    worker.handleRenderRequest(request)
    assert not good and len(bad) == 1
    assert error_code(bad[0].error) == 'results.changedSource'


@pytest.mark.parametrize("field", ["patient", "modality"])
def test_conflicting_import_explains_why_it_was_stopped(tmp_path, field):
    series = scanned_ct(tmp_path)
    path = series.instances[1].path
    ds = pydicom.dcmread(path)
    if field == "patient":
        ds.PatientID = 'OTHER'
    else:
        ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = pydicom.uid.MRImageStorage
        ds.Modality = 'MR'
    ds.save_as(path, enforce_file_format=True)
    worker = DicomScanWorker([tmp_path])
    failures, results = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(results.append)
    try:
        worker.run()
        assert not results
        assert len(failures) == 1 and failures[0].key == "import.conflictingSeries"
    finally:
        worker.store.cleanup()


@pytest.mark.parametrize("surface", ["series-png", "series-dicom", "tab-dicom"])
@pytest.mark.parametrize("anonymous", [True, False])
@pytest.mark.parametrize("when", ["before", "during"])
def test_all_export_surfaces_reject_changed_inputs_without_partial_files(tmp_path, surface, anonymous, when):
    from voxplane.core.series_export import ExportRequest, export_series, export_sources
    from voxplane.ui.controller.export_controller import copy_dicom_series
    series = scanned_ct(tmp_path)
    target = tmp_path / "out"
    target.mkdir()
    last = series.instances[-1].path
    if when == "before":
        change_file(last)

    def progress(done, total=1):
        if when == "during" and 0 < done < total and not progress.did_change:
            progress.did_change = True
            change_file(last)

    progress.did_change = False
    with pytest.raises(ValueError) as error:
        if surface == "tab-dicom":
            copy_dicom_series([series], target, anonymous=anonymous, progress=progress)
        else:
            request = ExportRequest.from_sources(export_sources(series.instances), target,
                                                 surface.split('-')[1], anonymous)
            export_series(request, progress=progress)
    assert "重新导入" in str(error.value) and not list(target.iterdir())
    assert progress.did_change == (when == "during")


@pytest.mark.parametrize("catalog", [False, True])
def test_mid_export_pixel_warning_blocks_entire_anonymous_png_batch(tmp_path, catalog):
    from voxplane.core.series_export import ExportRequest, export_series, export_sources, ExportError
    series = scanned_ct(tmp_path)
    paths = tuple(i.path for i in series.instances)
    target = tmp_path / "out"
    request = (ExportRequest.from_sources(export_sources(series.instances), target, "png", True)
               if catalog else ExportRequest(paths, target, "png", True))

    def mark_unread_image(done, total):
        if done == 1:
            ds = pydicom.dcmread(paths[-1])
            ds.BurnedInAnnotation = 'YES'
            ds.save_as(paths[-1], enforce_file_format=True)

    with pytest.raises(ExportError):
        export_series(request, progress=mark_unread_image)
    assert not list(target.iterdir())


@pytest.mark.parametrize("surface", ["series-png", "series-dicom", "tab-dicom"])
@pytest.mark.parametrize("operation", ["rewrite", "remove"])
@pytest.mark.parametrize("anonymous", [True, False])
def test_already_staged_source_must_still_match_at_publication(tmp_path, surface, operation, anonymous):
    from voxplane.core.series_export import ExportError, ExportRequest, export_series, export_sources
    from voxplane.ui.controller.export_controller import copy_dicom_series

    series = scanned_ct(tmp_path)
    first = series.instances[0].path
    target = tmp_path / "exports"
    target.mkdir()
    previous = target / "previous"
    previous.write_bytes(b"keep")
    changed = []

    def update(done, total=1):
        if done == total and not changed:
            if operation == "rewrite":
                change_file(first, patient=False)
            else:
                first.unlink()
            changed.append(first)

    with pytest.raises(ExportError) as error:
        if surface == "tab-dicom":
            copy_dicom_series([series], target, progress=update, anonymous=anonymous)
        else:
            request = ExportRequest.from_sources(export_sources(series.instances), target,
                                                 surface.split("-")[1], anonymous)
            export_series(request, progress=update)
    assert changed == [first]
    assert error_code(error.value) == "export.sourceChanged" and str(first) not in str(error.value)
    assert list(target.iterdir()) == [previous] and previous.read_bytes() == b"keep"


def test_cancel_during_last_source_check_keeps_batch_private(tmp_path, monkeypatch):
    from threading import Event
    from voxplane.core import series_export

    series = scanned_ct(tmp_path)
    destination = tmp_path / "batch"
    paths = tuple(i.path for i in series.instances)
    request = series_export.ExportRequest(paths, destination, "dicom", True)
    cancel = Event()
    original = series_export.file_revision
    verified = []

    def final_revision(path):
        result = original(path)
        verified.append(path)
        if path == paths[-1]:
            cancel.set()
        return result

    def complete(done, total):
        if done == total:
            monkeypatch.setattr(series_export, "file_revision", final_revision)

    with pytest.raises(series_export.ExportCancelled):
        series_export.export_series(request, progress=complete, cancel=cancel)
    assert verified == list(paths) and not list(destination.iterdir())


@pytest.mark.parametrize('same', [True, False])
def test_comparison_exports_use_the_right_number_of_anonymous_owners(tmp_path, same):
    from voxplane.ui.controller.export_controller import copy_dicom_series
    first = phantom_series(tmp_path, 1, 'A', '1.2.3.1', '20261201')
    second = phantom_series(tmp_path, 2, 'A' if same else 'B', '1.2.3.2', '20261202')
    output, count = copy_dicom_series([first, second], tmp_path, anonymous=True)
    assert count == 6
    datasets = [pydicom.dcmread(p) for p in output.rglob('*.dcm')]
    assert len({d.StudyInstanceUID for d in datasets}) == 2
    assert len({d.PatientID for d in datasets}) == (1 if same else 2)
    assert all(d.PatientID.startswith('ANON-') for d in datasets)


def test_coordinate_linking_does_not_join_equal_ids_issued_by_different_sites(tmp_path):
    from dataclasses import replace
    from voxplane.core.compare import compatible_patient_space
    series = replace(scanned_ct(tmp_path), patient_id_issuer="Site1", frame_of_reference_uid="2.25.10")
    def display(record):
        return catalog_for(record, tmp_path).get_series_display_meta(record.series_instance_uid)
    first = display(series)
    assert compatible_patient_space(first, display(series))
    assert not compatible_patient_space(first, display(replace(series, patient_id_issuer="Site2")))
    anonymous = display(replace(series, patient_id="", patient_name="A"))
    assert not compatible_patient_space(anonymous, replace(anonymous, patient_name="B"))


@pytest.mark.parametrize("pending", [False, True], ids=["loaded", "importing"])
@pytest.mark.parametrize("kind", ["workspace", "csv", "report_preview", "screenshot", "screenshot_preview"])
def test_destination_cannot_replace_another_source(qt_app, tmp_path, monkeypatch, kind, pending):
    """The selected file may happen to have the format's suggested extension."""
    from threading import Event
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QImage
    from voxplane.settings.screenshot_presets import validate_options
    from test_workspace_persistence import draw_length
    from voxplane.ui.app_controller import AppController
    from voxplane.ui.dicom_image_provider import DicomImageProvider
    from test_dicom_tags import wait_until

    app = AppController(DicomImageProvider(), settings_path=False)
    paused, release = Event(), Event()
    try:
        series = scanned_ct(tmp_path)
        suffix = {"workspace": ".voxworkspace", "csv": ".csv", "report_preview": ".pdf"}.get(kind, ".png")
        target = tmp_path / ("input" + suffix)
        if not pending:
            series.instances[2].path.rename(target)
        panel = app.panelController
        assert panel.importUrls([QUrl.fromLocalFile(str(tmp_path))])
        wait_until(lambda: not panel.scanning)
        assert len(app._series_catalog.get_series(series.series_instance_uid).instances) == 3
        ws = app.workspaceController
        ws.createTab(series.series_instance_uid, "CT", "2d")
        wait_until(lambda: ws.activeViewport.loadState == "ready")
        view = ws.activeViewport
        view.setSliceIndex(0)
        wait_until(lambda: view.sliceIndex == 0 and not view.render_pending)
        draw_length(view)
        if pending:
            from test_dicom_tags import make_dicom
            make_dicom(target, 77)
            prepare = panel._import_store.prepare

            def hold(*args, **kwargs):
                paused.set()
                assert release.wait(20)
                return prepare(*args, **kwargs)

            monkeypatch.setattr(panel._import_store, "prepare", hold)
            assert panel.importUrls([QUrl.fromLocalFile(str(target))])
            wait_until(lambda: paused.is_set() and app._series_catalog.import_inputs.paths is not None)
            assert panel.scanning
        previous = target.read_bytes()
        report = app.exportController.measurementReport
        if kind == "workspace":
            doc = app.workspaceDocumentController
            started = doc.save_to(target)
            wait_until(lambda: not doc.busy)
            failed = not doc.path and (not started if pending else doc.isError)
        elif kind == "csv":
            report.export_to(target, format="csv")
            wait_until(lambda: not report.busy)
            failed = report.isError and not report.resultPath
        elif kind == "report_preview":
            assert report.previewReport(False, {"includeImages": False}, {}, [])
            wait_until(lambda: not report.busy)
            preview = report.previewController
            assert preview.ready
            failed = not preview.save_to(target) and bool(preview.error)
        else:
            controller = app.exportController
            image = QImage(40, 20, QImage.Format_RGB32)
            image.fill(0xff330000)
            if kind == "screenshot":
                controller._save_png(image, target)
                failed = controller.isError
            else:
                preview = controller.screenshotPreview
                preview.set_image(image, validate_options({}), target)
                failed = not preview.save_to(target) and bool(preview.error)
        assert target.read_bytes() == previous
        assert failed
    finally:
        release.set()
        try:
            wait_until(lambda: not app.panelController.scanning)
        finally:
            app.shutdown()


@pytest.mark.parametrize("kind", ["archive", "reopened_archive", "hardlink", "replacement", "ordinary"])
def test_reject_input_aliases_and_allow_replacing_a_normal_output(qt_app, tmp_path, kind):
    import zipfile
    from PySide6.QtCore import QUrl
    from test_workspace_persistence import draw_length
    from voxplane.ui.app_controller import AppController
    from voxplane.ui.dicom_image_provider import DicomImageProvider
    from test_dicom_tags import wait_until
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        source = tmp_path / "series"
        source.mkdir()
        record = scanned_ct(source)
        original = record.instances[-1].path
        target = tmp_path / "output.csv"
        if "archive" in kind:
            source = tmp_path / "data.zip"
            with zipfile.ZipFile(source, "w") as archive:
                for i in record.instances:
                    archive.write(i.path, i.path.name)
            target = source
        elif kind == "hardlink":
            target.hardlink_to(original)
        elif kind == "ordinary":
            target.write_bytes(b"old")
        panel = app.panelController
        assert panel.importUrls([QUrl.fromLocalFile(str(source))])
        wait_until(lambda: not panel.scanning)
        ws = app.workspaceController
        ws.createTab(record.series_instance_uid, "CT", "2d")
        wait_until(lambda: ws.activeViewport.loadState == "ready")
        view = ws.activeViewport
        view.setSliceIndex(0)
        wait_until(lambda: not view.render_pending)
        draw_length(view)
        if kind == "reopened_archive":
            doc = app.workspaceDocumentController
            path = tmp_path / "case.voxworkspace"
            assert doc.save_to(path)
            wait_until(lambda: not doc.busy)
            assert not doc.isError
            assert doc.restore_from(path)
            wait_until(lambda: not doc.busy)
            assert not doc.isError
        if kind == "replacement":
            change_file(original)
            target = original
        before = target.read_bytes()
        report = app.exportController.measurementReport
        report.export_to(target, format="csv")
        wait_until(lambda: not report.busy)
        if kind == "ordinary":
            assert not report.isError
            assert b"M001" in target.read_bytes()
        else:
            assert report.isError and str(source) not in report.message
            assert target.read_bytes() == before
    finally:
        app.shutdown()
