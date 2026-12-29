"""Actual anonymous PNG pixels, cancellation, and the shared DICOM identity rules."""
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import numpy as np
import pydicom
import pytest
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest

from voxplane.ui.controller.export_controller import ExportController, copy_dicom_series
from test_measurement_qml import viewport, qt_app, _visual_children
from test_dicom_tags import make_series, wait_until
from test_pacs_qml import scene


def capture(item):
    grab = item.grabToImage()
    ready = []
    grab.ready.connect(lambda: ready.append(True))
    wait_until(lambda: ready)
    return grab.image()


def pixels(image):
    # bits() borrows the QImage buffer; keep its owner alive while copying.
    converted = image.convertToFormat(QImage.Format_RGBA8888)
    return converted.bits().tobytes()


@pytest.fixture
def exporter(viewport, tmp_path, monkeypatch):
    view, controller, _, warnings = viewport
    series = make_series(tmp_path, 2)
    workspace = SimpleNamespace(activeViewport=controller)
    exporter = ExportController(workspace, None)
    exporter.current_series = lambda: [series]
    target = tmp_path / 'anonymous.png'
    monkeypatch.setattr('voxplane.ui.controller.export_controller.QFileDialog.getSaveFileName',
                        lambda *args: (str(target), 'PNG'))
    try:
        yield view, controller, exporter, series, target, warnings
    finally:
        exporter.shutdown()


def test_png_removes_all_corner_free_text_and_annotation_text_then_restores_view(exporter, tmp_path):
    view, controller, exporter, series, target, warnings = exporter
    root = view.rootObject()
    overlay = next(i for i in _visual_children(root) if i.objectName() == 'viewportMetadataOverlay')
    corner = next(i for i in _visual_children(root) if i.objectName() == 'overlay-topLeft')
    corner.setProperty('text', 'SECRET^患者姓名\nID: SECRET-12345\n医院及检查描述 SECRET')
    text = controller.textAnnotationController
    text.setAnnotationText('SECRET 病人姓名')
    text.addAnnotation(45, 50, 120, 130)
    QTest.qWait(30)
    originals = [i.path.read_bytes() for i in series.instances]
    identified = capture(root)
    root.setProperty('anonymousExport', True)
    root.setProperty('capturingPng', True)
    expected = capture(root)
    assert not overlay.isVisible()
    labels = [i for i in _visual_children(root) if i.objectName().startswith('annotationLabel-')]
    assert labels and not any(i.isVisible() for i in labels)
    root.setProperty('anonymousExport', False)
    root.setProperty('capturingPng', False)
    assert pixels(identified) != pixels(expected)
    exporter.exportPng(root, 1.0)  # Default is anonymous without a caller flag.
    wait_until(lambda: not exporter.busy)
    assert not exporter.isError, exporter.message
    image = QImage(str(target))
    assert pixels(image) == pixels(expected)
    assert not image.textKeys()
    assert not root.property('anonymousExport') and not root.property('capturingPng') and overlay.isVisible()
    assert all(i.isVisible() for i in labels)
    assert len(text.annotationItems) == 1
    assert [i.path.read_bytes() for i in series.instances] == originals
    identified.save(str(tmp_path / 'identified-reference.png'))
    expected.save(str(tmp_path / 'anonymous-reference.png'))
    assert not warnings, warnings


@pytest.mark.parametrize('action', ['cancel', 'switch', 'close'])
def test_header_check_cancellation_and_tab_changes_do_not_export_other_view(exporter, monkeypatch, action):
    view, controller, exporter, series, target, warnings = exporter
    entered, release = Event(), Event()
    def check(_):
        entered.set()
        assert release.wait(5)
    monkeypatch.setattr('voxplane.core.dicom_anonymizer.check_pixel_identity', check)
    exporter.exportPng(view.rootObject(), 1.0)
    wait_until(entered.is_set)
    if action == 'cancel':
        exporter.cancel()
    else:
        exporter.workspace.activeViewport = None if action == 'close' else SimpleNamespace()
    release.set()
    wait_until(lambda: not exporter.busy)
    assert not target.exists()
    assert not view.rootObject().property('anonymousExport')
    assert not warnings, warnings


def test_capture_cancel_restores_overlay_and_old_callback_cannot_save_new_capture(exporter, monkeypatch):
    view, controller, exporter, series, target, warnings = exporter
    original = exporter._capture_png
    old_ids = []
    def cancel_capture():
        original()
        old_ids.append(exporter._grab_id)
        exporter.cancel()
    monkeypatch.setattr(exporter, '_capture_png', cancel_capture)
    exporter.exportPng(view.rootObject(), 1.0)
    wait_until(lambda: not exporter.busy)
    assert not target.exists() and not view.rootObject().property('anonymousExport')
    assert not view.rootObject().property('capturingPng')
    monkeypatch.setattr(exporter, '_capture_png', original)
    exporter.exportPng(view.rootObject(), 1.0, False)
    exporter._png_ready(old_ids[0])
    wait_until(lambda: not exporter.busy)
    assert not exporter.isError and target.exists()
    assert not warnings, warnings


@pytest.mark.parametrize("end", ["timeout", "hide", "resurface", "shutdown"])
def test_abandoned_capture_never_publishes_and_restores_layers(exporter, monkeypatch, end):
    from PySide6.QtCore import QObject, Signal

    class DeferredFrame(QObject):
        ready = Signal()

        def image(self):
            frame = QImage(40, 20, QImage.Format_RGB32)
            frame.fill(0xffcc3300)
            return frame

    view, controller, exporter, _, target, warnings = exporter
    root = view.rootObject()
    deferred = DeferredFrame()
    target.write_bytes(b"prior image")
    with monkeypatch.context() as patch:
        patch.setattr(root, "grabToImage", lambda: deferred)
        patch.setattr(ExportController, "CAPTURE_TIMEOUT_MS", 50, raising=False)
        exporter.exportPng(root, 1., False)
        stale = exporter._grab_id
        assert stale and exporter.busy and root.property("capturingPng")
        if end == "shutdown":
            exporter.shutdown()
        elif end in ("hide", "resurface"):
            root.setVisible(False)
            if end == "resurface":
                root.setVisible(True)
            deferred.ready.emit()
        else:
            QTest.qWait(180)
        assert not exporter.busy and not root.property("capturingPng")
        assert not exporter._capture_properties and exporter._grab is None
        deferred.ready.emit()
        assert target.read_bytes() == b"prior image"
        if end == "shutdown":
            return
        assert exporter.isError and exporter.message

    root.setVisible(True)
    exporter.exportPng(root, 1., False)
    exporter._png_ready(stale)
    wait_until(lambda: not exporter.busy)
    assert not exporter.isError and not QImage(str(target)).isNull()
    assert not warnings, warnings


@pytest.mark.parametrize("stage", ["capture", "guard"])
def test_anonymous_png_hides_untrusted_failure_text_and_can_retry(exporter, monkeypatch, stage):
    view, _, controller, _, target, warnings = exporter
    target.write_bytes(b"prior image")
    root = view.rootObject()

    def fail(*args):
        raise ValueError("PRIVATE SOURCE DETAIL")

    with monkeypatch.context() as patch:
        patch.setattr(controller, "_prepare_capture" if stage == "capture" else "_check_output", fail)
        controller.exportPng(root, 1., True)
        wait_until(lambda: not controller.busy)
        assert controller.isError and controller.message and "PRIVATE" not in controller.message
        assert not controller.resultPath and target.read_bytes() == b"prior image"
        assert not root.property("anonymousExport")
    controller.exportPng(root, 1., True)
    wait_until(lambda: not controller.busy)
    assert not controller.isError and not QImage(str(target)).isNull()
    assert not warnings, warnings


def test_write_failure_restores_anonymous_capture_state(exporter, monkeypatch):
    view, controller, exporter, series, target, warnings = exporter
    monkeypatch.setattr('voxplane.ui.controller.export_controller.QFileDialog.getSaveFileName',
                        lambda *args: (str(target / 'unwritable.png'), 'PNG'))
    exporter.exportPng(view.rootObject(), 1.0)
    wait_until(lambda: not exporter.busy)
    assert exporter.isError
    assert not view.rootObject().property('anonymousExport')
    assert not warnings, warnings


@pytest.mark.parametrize("risk", ["烧录", "叠加层", "可识别"])
def test_anonymous_png_rejects_late_pixel_risk_and_preserves_existing_output(exporter, risk):
    view, controller, exporter, series, target, warnings = exporter
    source = series.instances[-1].path
    ds = pydicom.dcmread(source)
    if risk == '烧录':
        ds.BurnedInAnnotation = 'YES'
    elif risk == '叠加层':
        ds.add_new((0x601E, 0x0102), 'US', 15)
    ds.save_as(source, enforce_file_format=True)
    if risk == '可识别':
        from basic_images import append_element
        append_element(source, 0x00280302, 'CS', 'YES')
    target.write_bytes(b'previous output')
    exporter.exportPng(view.rootObject(), 1.0)
    wait_until(lambda: not exporter.busy)
    assert exporter.isError and risk in exporter.message
    assert target.read_bytes() == b'previous output'
    assert not view.rootObject().property('anonymousExport')


def test_current_dicom_anonymizes_all_instances_with_one_uid_map_and_rolls_back(tmp_path):
    series = make_series(tmp_path, 2)
    target = tmp_path / 'output'
    target.mkdir()
    originals = []
    for instance in series.instances:
        ds = pydicom.dcmread(instance.path)
        ds.PatientName = 'SECRET^NAME'
        ds.PatientID = 'SECRET-ID'
        ds.add_new((0x0011, 0x1010), 'LO', 'SECRET-PRIVATE')
        ds.save_as(instance.path, enforce_file_format=True)
        originals.append(instance.path.read_bytes())
    from voxplane.core.dicom_scanner import DicomFolderScanner
    series = next(DicomFolderScanner().scan_files(
        [i.path for i in series.instances], folder=tmp_path, can_publish=lambda: False)).series[0]
    output, count = copy_dicom_series([series], target, anonymous=True)
    files = sorted(output.rglob('*.dcm'))
    assert count == 2 and len(files) == 2
    results = [pydicom.dcmread(path) for path in files]
    assert len({ds.SeriesInstanceUID for ds in results}) == 1
    for path, result, source in zip(files, results, series.instances):
        assert b'SECRET' not in path.read_bytes()
        assert result.PatientIdentityRemoved == 'YES'
        np.testing.assert_array_equal(result.pixel_array, pydicom.dcmread(source.path).pixel_array)
    assert [i.path.read_bytes() for i in series.instances] == originals
    ds = pydicom.dcmread(series.instances[-1].path)
    ds.BurnedInAnnotation = 'YES'
    ds.save_as(series.instances[-1].path, enforce_file_format=True)
    with pytest.raises(ValueError, match='烧录'):
        copy_dicom_series([series], target, anonymous=True)
    assert list(target.iterdir()) == [output]


from test_series_sidebar import sidebar_scene
from test_tag_qml import find, click


def test_montage_anonymous_png_hides_details_without_changing_expanded_state(sidebar_scene, monkeypatch, tmp_path):
    window, app, records, warnings = sidebar_scene
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, '匿名平铺', 'montage')
    wait_until(lambda: ws.activeLoadState.status == 'ready')
    controller = ws.activeViewport
    wait_until(lambda: controller._active_request is None)
    click(window, find(window, 'primaryTool-export'))
    item = find(window, 'rightPanel').property('exportItem')
    details = find(window, 'montageDetails')
    assert controller.detailsExpanded and details.property('opacity') == 1
    identified = capture(item)
    item.setProperty('anonymousExport', True)
    item.setProperty('capturingPng', True)
    expected = capture(item)
    assert details.property('opacity') == 0
    item.setProperty('anonymousExport', False)
    item.setProperty('capturingPng', False)
    assert pixels(identified) != pixels(expected)
    target = tmp_path / 'montage-anonymous.png'
    monkeypatch.setattr('voxplane.ui.controller.export_controller.QFileDialog.getSaveFileName',
                        lambda *args: (str(target), 'PNG'))
    click(window, find(window, 'exportPng'))
    wait_until(lambda: not app.exportController.busy)
    assert not app.exportController.isError, app.exportController.message
    wait_until(lambda: app.exportController.screenshotPreview.ready)
    save = find(window, 'saveScreenshotPreview')
    click(window, save, ready=save.isEnabled)
    assert app.exportController.resultPath == str(target.resolve()) and target.is_file()
    saved = QImage(str(target))
    assert not saved.isNull()
    assert pixels(saved) == pixels(expected)
    assert controller.detailsExpanded and details.property('opacity') == 1
    assert not warnings, warnings


@pytest.mark.parametrize('anonymous', [True, False])
def test_png_excludes_pointer_over_image(exporter, anonymous):
    from PySide6.QtCore import QPoint
    from qt_pointer import move_pointer
    view, _, exporter, _, target, _ = exporter
    root = view.rootObject()
    glyph = next(i for i in _visual_children(root) if i.objectName() == 'viewportCustomCursor')
    move_pointer(view, QPoint(240, 250))
    move_pointer(view, QPoint(300, 320))
    wait_until(lambda: glyph.isVisible() and abs(glyph.x() - 298) < 1 and abs(glyph.y() - 318) < 1)
    def pointer_crop(image):
        ratio = image.width() / root.width()
        return pixels(image.copy(*(round(i * ratio) for i in (295, 315, 48, 42))))

    # Build the comparison from the same image with only its pointer hidden.
    glyph.setOpacity(0)
    root.setProperty('anonymousExport', anonymous)
    expected = pointer_crop(capture(root))
    root.setProperty('anonymousExport', False)
    glyph.setOpacity(1)
    QTest.qWait(35)
    assert pointer_crop(capture(root)) != expected
    exporter.exportPng(root, 1., anonymous)
    wait_until(lambda: not exporter.busy)
    assert not exporter.isError and glyph.isVisible() and glyph.opacity() == 1
    assert pointer_crop(QImage(str(target))) == expected


@pytest.mark.parametrize("change", ["alreadyCapturing", "anonymousExport", "capturingPng"])
def test_anonymous_capture_never_shares_or_loses_privacy_flags(exporter, change, monkeypatch):
    window, _, controller, _, target, warnings = exporter
    root = window.rootObject()
    target.write_bytes(b"previous")
    if change == "alreadyCapturing":
        root.setProperty("capturingPng", True)
    else:
        prepare = controller._prepare_capture

        def alter(item):
            prepare(item)
            item.setProperty(change, False)

        monkeypatch.setattr(controller, "_prepare_capture", alter)
    controller.exportPng(root)
    wait_until(lambda: not controller.busy)
    assert controller.isError and target.read_bytes() == b"previous"
    assert not root.property("anonymousExport")
    assert root.property("capturingPng") == (change == "alreadyCapturing")
    assert not warnings, warnings


def _open_retained_roi(app, tmp_path, kind, modality, marker):
    from basic_images import image, scan
    from test_measurement_controller import _position, _drag
    from voxplane.model import MeasurementKind

    sop = pydicom.uid.CTImageStorage if kind == "2d" else pydicom.uid.MRImageStorage
    ids = [pydicom.uid.generate_uid() for _ in range(3)]
    sources = []
    for z in range(5):
        ds = image(sop, modality, np.full((64, 64), 175, dtype="<i2"))
        ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.FrameOfReferenceUID = ids
        ds.ImageType = ["DERIVED", "SECONDARY", "AXIAL"]
        ds.InstanceNumber, ds.SliceThickness, ds.PixelSpacing = z + 1, 1, [1, 1]
        ds.ImagePositionPatient, ds.ImageOrientationPatient = [0, 0, z], [1, 0, 0, 0, 1, 0]
        ds.ProtocolName, ds.StudyDescription = "SECRET_PROTOCOL", "SECRET_STUDY"
        ds.InstitutionName, ds.StationName = "SECRET_FACILITY", "SECRET_DEVICE"
        ds.SeriesDescription, ds.PatientName = "SECRET_SERIES", "SECRET_PATIENT"
        ds.RescaleSlope, ds.RescaleIntercept, ds.RescaleType = 2, 5, marker
        ds.WindowCenter, ds.WindowWidth = 355, 256
        sources.append(ds)
    snapshot = scan(tmp_path / "source", *sources)
    panel, workspace = app.panelController, app.workspaceController
    panel.update_series_session(snapshot)
    panel._update_series_record(snapshot)
    workspace.createTab(snapshot.series[0].series_instance_uid, "Synthetic", kind)
    wait_until(lambda: workspace.activeLoadState.status == "ready")
    view = workspace.activeViewport
    first, last = _position(23, 23), _position(36, 35)
    control = view.measurementController
    control.begin(first, view._measurement_context(1, 1, kind=MeasurementKind.RECT))
    control.update(_drag(first, last))
    control.end(last)
    assert control.committed_measurements[0].metrics.mean == 175 * 2 + 5

    document = app.workspaceDocumentController
    saved = tmp_path / "retained.voxworkspace"
    assert document.save_to(saved)
    wait_until(lambda: not document.busy)
    assert not document.isError, document.message
    assert document.restore_from(saved)
    wait_until(lambda: not document.busy)
    assert not document.isError, document.message
    wait_until(lambda: workspace.activeLoadState.status == "ready" and workspace.activeViewport.exportReady)
    return workspace.activeViewport


def _check_exported_labels(target, route, modality, marker):
    import csv
    from PySide6.QtPdf import QPdfDocument

    anonymous = route != "plain"
    hide_modality = anonymous and modality == "PRIVATEORG"
    if target.suffix == ".pdf":
        pdf = QPdfDocument()
        try:
            assert pdf.load(str(target)) == QPdfDocument.Error.None_
            assert pdf.pageCount() >= 2  # Includes the reference image.
            text = " ".join(pdf.getAllText(i).text() for i in range(pdf.pageCount()))
            assert "355" in text and ("[unitwithheld]" in "".join(text.split())) == anonymous
            expected = "[modality withheld]" if hide_modality else modality
            assert expected.replace(" ", "") in "".join(text.split())
            if anonymous:
                text += " ".join(str(pdf.metaData(field)) for field in QPdfDocument.MetaDataField)
        finally:
            pdf.close()
    else:
        text = target.read_text("utf-8-sig")
        header, values = list(csv.reader(text.splitlines()))
        mean, unit = (header.index("mean"), header.index("unit")) if route == "study" else (16, 20)
        assert float(values[mean]) == 355
        assert values[unit] == ("UNIT_WITHHELD" if anonymous else marker)
        if route != "study":
            assert values[3] == ("MODALITY_WITHHELD" if hide_modality else modality)
    if anonymous:
        assert "PRIVATEORG" not in text and "SECRET_" not in text
    assert (marker in text) == (not anonymous)


@pytest.mark.parametrize("kind,modality", [("2d", "CT"), ("mpr", "MR"), ("2d", "PRIVATEORG")])
def test_anonymous_reports_and_capture_with_untrusted_intensity_unit(scene, tmp_path, monkeypatch, kind, modality):
    """A saved ROI can carry free text through both RescaleType and Modality."""
    window, app, warnings = scene
    window.resize(1280, 810)
    marker = "PRIVATEUNIT"
    view = _open_retained_roi(app, tmp_path, kind, modality, marker)
    root = find(window, "imageViewport-" + view.viewportId)
    control = view.measurementController
    roi, = control.committed_measurements
    control.select_completed(roi.measurement_id)
    view.updateCursorPosition(24, 24, 24, 24, 24, 24, True, 1, 1)

    def visible_text(item):
        return " ".join(str(i.property("text")) for i in _visual_children(item)
                        if i.isVisible() and i.inherits("QQuickText"))

    card = find(window, "roiMetricCard")
    wait_until(lambda: marker in visible_text(card))
    assert view.cursorController.cursorInfo["unit"] == marker
    root.setProperty("anonymousExport", True)
    root.setProperty("capturingPng", True)
    expected = capture(root)
    assert not card.isVisible()
    assert not any(token in visible_text(root) for token in (marker, "PRIVATEORG", "SECRET_"))
    root.setProperty("anonymousExport", False)
    root.setProperty("capturingPng", False)
    target = tmp_path / "clean.png"
    monkeypatch.setattr("voxplane.ui.controller.export_controller.QFileDialog.getSaveFileName",
                        lambda *args: (str(target), "PNG"))
    # A second Metal grab may rasterize an antialiased ROI digit one channel
    # level differently. Check the actual scene at capture time and compare
    # the saved bytes with that same grab, without any pixel tolerance.
    controller = app.exportController
    ready = controller._png_ready
    captured = []

    def inspect_grab(grab_id):
        captured.append((
            controller._grab.image().copy(),
            root.property("anonymousExport"), root.property("capturingPng"),
            card.isVisible(), visible_text(root),
        ))
        ready(grab_id)

    monkeypatch.setattr(controller, "_png_ready", inspect_grab)
    controller.exportPng(root, 1.0, True)
    wait_until(lambda: not controller.busy)
    assert not controller.isError, controller.message
    (raw, anonymous, grabbing, metrics_visible, text), = captured
    assert anonymous and grabbing and not metrics_visible
    assert not any(token in text for token in (marker, "PRIVATEORG", "SECRET_"))
    assert not raw.isNull() and raw.size() == expected.size()
    png = QImage(str(target))
    assert not png.textKeys() and pixels(png) == pixels(raw)
    assert not any(token.encode() in target.read_bytes() for token in (marker, "PRIVATEORG", "SECRET_"))
    assert card.isVisible() and marker in visible_text(card)

    report, inventory = app.exportController.measurementReport, app.workspaceResults
    inventory.refresh("study")
    inventory.select([row["key"] for row in inventory.rows])
    for route in ("plain", "anonymous", "study"):
        for fmt in ("csv", "pdf"):
            target = tmp_path / f"{route}.{fmt}"
            if route == "study":
                assert inventory.export_to(target, format=fmt, include_images=fmt == "pdf")
                job = inventory.report
            else:
                assert report.export_to(target, format=fmt, anonymous=route == "anonymous", include_images=fmt == "pdf")
                job = report
            wait_until(lambda: not job.busy, timeout=10000)
            assert not job.isError, job.message
            _check_exported_labels(target, route, modality, marker)
    assert control.committed_measurements[0].metrics.unit == marker
    assert not warnings, warnings
