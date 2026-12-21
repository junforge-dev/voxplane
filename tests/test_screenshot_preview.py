import errno
from pathlib import Path
import threading
import pytest
from PySide6.QtCore import Qt, QPointF, QSize
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from test_dicom_tags import qt_app, wait_until
from test_recent_image_paths import panel
from test_series_sidebar import sidebar_scene
from test_tag_qml import find, click
from voxplane.settings.screenshot_presets import validate_options
from voxplane.i18n import localize, message
from voxplane.ui.controller.screenshot_preview_controller import ScreenshotPreviewController
from voxplane.ui.dicom_image_provider import DicomImageProvider


@pytest.mark.parametrize("outcome", ["cancel", "failure"])
def test_import_protects_unresolved_inputs_and_releases_the_selection(panel, tmp_path, monkeypatch, outcome):
    from voxplane.core.local_import import ImportCancelled, ImportErrorDetail

    controller = panel(tmp_path)
    ready, release = threading.Event(), threading.Event()
    chosen = tmp_path / "input"
    chosen.write_bytes(b"selected")
    outside = tmp_path / "other.png"
    outside.write_bytes(b"old")
    fresh = tmp_path / "new.png"
    alias = tmp_path / "alias.png"
    alias.hardlink_to(chosen)
    catalog = controller._series_catalog
    check = catalog.check_output_path
    unresolved = []

    def check_immediately():
        if controller.scanning:
            with pytest.raises(ValueError):
                check(chosen)
            check(fresh)
            unresolved.append(True)

    def hold(*args, **kwargs):
        ready.set()
        assert release.wait(10)
        if kwargs["cancelled"]():
            raise ImportCancelled()
        raise ImportErrorDetail(message("text.0195"))

    controller.scanningChanged.connect(check_immediately)
    monkeypatch.setattr(controller._import_store, "prepare", hold)
    try:
        assert controller._start_import([str(chosen)])
        wait_until(lambda: ready.is_set() and catalog.import_inputs.paths is not None)
        assert unresolved == [True]
        check(outside)
        check(fresh)
        with pytest.raises(ValueError):
            check(alias)
        if outcome == "cancel":
            controller.cancelImport()
    finally:
        release.set()
        wait_until(lambda: not controller.scanning)
    assert catalog.import_inputs is None
    assert controller.importError == (outcome == "failure")
    check(alias)
    check(chosen)
    assert chosen.read_bytes() == b"selected"


@pytest.mark.parametrize("source", ["file", "folder", "archive"])
def test_screenshot_cannot_replace_an_input_still_being_scanned(panel, tmp_path, monkeypatch, source):
    from voxplane.core import dicom_scanner
    from voxplane.ui.workers.dicom_scan_worker import DicomScanWorker
    from voxplane.i18n.widgets import QFileDialog
    from test_dicom_tags import make_dicom

    controller = panel(tmp_path)
    folder = tmp_path / "scan"
    folder.mkdir()
    first, second = folder / "0.dcm", folder / "1.dcm"
    make_dicom(first, 1)
    make_dicom(second, 2)
    pending = []
    paths = [first, second]
    if source == "folder":
        paths = [folder]
    if source == "archive":
        import zipfile
        archive = tmp_path / "scan.zip"
        with zipfile.ZipFile(archive, "w") as output:
            output.write(second, second.name)
        paths = [first, archive]
    ready, resume = threading.Event(), threading.Event()
    read_frames = dicom_scanner._read_frames

    def pause(path):
        pending.append(path)
        if len(pending) == 2:
            ready.set()
            assert resume.wait(15)
        return read_frames(path)

    monkeypatch.setattr(dicom_scanner, "_read_frames", pause)
    monkeypatch.setattr(DicomScanWorker, "process_report_interval", 0.)
    check = controller._series_catalog.check_output_path
    preview = ScreenshotPreviewController(image_provider=DicomImageProvider(), check_output=check)
    image = QImage(9, 7, QImage.Format_RGB32)
    image.fill(0xff102030)
    preview.set_image(image, validate_options({"format": "png", "revealAfter": False}), tmp_path / "image")
    try:
        assert controller._start_import([str(path) for path in paths])
        wait_until(lambda: ready.is_set() and controller.hasSeries)
        assert controller.scanning
        target = archive if source == "archive" else pending[-1]
        before = target.read_bytes()
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(target), ""))
        saved = preview.save()
        assert target.read_bytes() == before
        assert not saved and preview.ready
        assert preview.error == localize(message("output.importPending"))
        if source == "folder":
            alias = tmp_path / "alias.png"
            alias.hardlink_to(target)
            with pytest.raises(ValueError):
                check(alias)
        # New names and existing files outside the import should remain usable.
        for other in (tmp_path / "new.png", tmp_path / "earlier.png"):
            if other.name == "earlier.png":
                other.write_bytes(b"previous")
            assert preview.save_to(other) and other.read_bytes() == preview._data
    finally:
        resume.set()
        wait_until(lambda: not controller.scanning)
    assert not controller.importError
    assert sum(len(s.instances) for s in controller._series_catalog.snapshot().values()) == 2
    assert not preview.save_to(target) and target.read_bytes() == before
    assert preview.error == localize(message("output.protectSource"))


@pytest.mark.parametrize('format,quality',[('png',90),('jpeg',1),('jpeg',100)])
def test_frozen_encoded_preview_matches_saved_file(qt_app,tmp_path,format,quality):
    provider = DicomImageProvider()
    preview = ScreenshotPreviewController(image_provider=provider)
    image = QImage(200, 100, QImage.Format_RGB32)
    image.fill(0xff887766)
    image.setText("PatientName", "SYNTHETIC")
    image.setPixel(7, 8, 0xff1234ef)
    preview.set_image(image,validate_options({'format':format,'jpegQuality':quality}),tmp_path/'image')
    assert preview.source.startswith("image://dicom/")
    key = preview.source.removeprefix("image://dicom/")
    shown = provider.requestImage(key, QSize(), QSize())
    assert not shown.isNull()
    image.fill(0xff000000)
    assert preview.save_to(tmp_path/'saved')
    encoded = (tmp_path/'saved').read_bytes()
    assert preview._data == encoded
    decoded = QImage.fromData(encoded)
    assert "PatientName" not in decoded.textKeys()
    assert shown == decoded
    if format == "png":
        assert shown.pixel(7, 8) == 0xff1234ef
    assert '200 × 100' in preview.dimensions
    preview.clear()
    assert provider.requestImage(key, QSize(), QSize()).isNull()
    assert not preview.save_to(tmp_path/'cancelled')
    assert not (tmp_path/'cancelled').exists()


@pytest.mark.parametrize("failure,key", [
    (PermissionError(errno.EACCES, "PRIVATE DETAIL", "PRIVATE PATH"), "text.0469"),
    (OSError(errno.ENOSPC, "PRIVATE DETAIL", "PRIVATE PATH"), "text.0470"),
    (ValueError("PRIVATE SOURCE"), "text.0469"),
    (RuntimeError("PRIVATE SOURCE"), "text.0469"),
    (MemoryError("PRIVATE SOURCE"), "errors.outOfMemory"),
    (ValueError(message("output.protectSource", detail="PRIVATE DETAIL")), "output.protectSource"),
])
def test_screenshot_save_failure_hides_paths_and_allows_exact_retry(qt_app, tmp_path, failure, key):
    def guard(path):
        raise failure

    preview = ScreenshotPreviewController(check_output=guard)
    saved = []
    preview.saved.connect(saved.append)
    image = QImage(100, 50, QImage.Format_RGB32)
    image.fill(0xff887766)
    target = tmp_path / "PRIVATE.png"
    target.write_bytes(b"original")
    preview.set_image(image, validate_options({"anonymous": True}), target)
    frozen = preview.source
    original = preview._data
    assert not preview.save_to(target)
    assert preview.ready and preview.source == frozen and not saved
    assert preview.error == localize(message(key))
    assert target.read_bytes() == b"original" and not list(tmp_path.glob(".isotome-*"))
    preview._check_output = None
    assert preview.save_to(target)
    assert saved == [str(target.resolve())] and not preview.error
    assert target.read_bytes() == original


def test_save_dialog_never_commits_a_different_preview(qt_app, tmp_path, monkeypatch):
    preview = ScreenshotPreviewController()
    saved = []
    preview.saved.connect(saved.append)
    image = QImage(48, 36, QImage.Format_RGB32)
    image.fill(0xff122333)
    path = tmp_path / "initial.png"
    path.write_bytes(b"previous result")
    preview.set_image(image, validate_options({}), path)
    original = preview.source

    def select_path(*args):
        # Native dialogs may run a nested event loop.
        image.fill(0xff778899)
        preview.set_image(image, validate_options({}), tmp_path / "other.png")
        return str(path), "PNG"

    monkeypatch.setattr("voxplane.ui.controller.screenshot_preview_controller.QFileDialog.getSaveFileName",
                        select_path)
    assert not preview.save()
    assert preview.ready and preview.source != original
    assert path.read_bytes() == b"previous result" and not saved
    assert preview.save_to(tmp_path / "other.png")
    assert QImage(str(tmp_path / "other.png")).pixel(0, 0) == 0xff778899


@pytest.mark.parametrize("change", ["slice", "measurement", "text"])
def test_direct_capture_rejects_an_image_changed_in_the_file_dialog(sidebar_scene, tmp_path, monkeypatch, change):
    window, app, records, warnings = sidebar_scene
    ws, export = app.workspaceController, app.exportController
    ws.createTab(records[0].series_instance_uid, "A", "2d")
    wait_until(lambda: export.canExportPng)
    center = find(window, "centerPanel")
    wait_until(lambda: center.property("exportItem") is not None)
    item = center.property("exportItem")
    path = tmp_path / "first.png"
    path.write_bytes(b"unchanged")

    def choose(*args):
        view = ws.activeViewport
        if change == "slice":
            view.setSliceIndex(1)
            wait_until(lambda: view.exportReady and view._frame_meta.slice_index == 1)
        elif change == "measurement":
            from voxplane.model import MeasurementKind, ImagePoint
            context = view._measurement_context(3, 2, kind=MeasurementKind.LENGTH)
            view.measurementController.paste_points([ImagePoint(20, 30), ImagePoint(60, 65)], context)
            assert view.measurementController.measurementItems
        else:
            notes = view.textAnnotationController
            notes.setAnnotationText("New observation")
            notes.addAnnotation(20, 30, 60, 65)
            assert notes.annotationItems
        return str(path), "PNG"

    monkeypatch.setattr("voxplane.ui.controller.export_controller.QFileDialog.getSaveFileName", choose)
    export.exportScreenshot(item, item, dict(anonymous=False, measurements=True))
    wait_until(lambda: not export.busy)
    assert path.read_bytes() == b"unchanged" and export.isError
    assert export.canExportPng and not warnings


@pytest.mark.parametrize("action", ["new", "restore"])
def test_switch_workspace_while_choosing_a_screenshot_never_overwrites_old_inputs(
        sidebar_scene, tmp_path, monkeypatch, action):
    from test_mr import write_mr_series
    from voxplane.model import DicomFolderScanSnapshot
    from PySide6.QtCore import QObject
    from voxplane.i18n.widgets import QMessageBox

    window, app, records, warnings = sidebar_scene
    ws, document = app.workspaceController, app.workspaceDocumentController
    previous = tmp_path / "previous.voxworkspace"
    if action == "restore":
        ws.createTab(records[0].series_instance_uid, "Original", "2d")
        wait_until(lambda: ws.activeLoadState.status == "ready")
        assert document.save_to(previous)
        wait_until(lambda: not document.busy)
        assert not document.isError, document.message

    # This extra series is absent from both replacement workspaces.
    folder = tmp_path / "additional-mr"
    capture = write_mr_series(folder, count=3)
    snapshot = DicomFolderScanSnapshot(folder, 3, 3, 0, [capture])
    assert app.panelController.update_series_session(snapshot)
    app.panelController._update_series_record(snapshot)
    ws.createTab(capture.series_instance_uid, "Capture", "2d")
    wait_until(lambda: ws.activeLoadState.status == "ready" and app.exportController.canExportPng)
    source = capture.instances[0].path
    original = source.read_bytes()
    with pytest.raises(ValueError):
        app._series_catalog.check_output_path(source)

    tool = find(window, "primaryTool-export")
    click(window, tool, ready=tool.isEnabled)
    start = find(window, "exportPng")
    click(window, start, ready=start.isEnabled)
    preview = app.exportController.screenshotPreview
    dialog = window.findChild(QObject, "screenshotPreviewDialog")
    image = find(window, "actualScreenshotPreview")
    wait_until(lambda: preview.ready and image.property("ready") and dialog.property("visible"))
    saved = []
    preview.saved.connect(saved.append)

    if action == "new":
        frozen = preview.source
        monkeypatch.setattr(document, "_ask_new_workspace", lambda: QMessageBox.Cancel)
        assert not document.newWorkspace()
        assert dialog.property("visible") and preview.ready and preview.source == frozen

    def choose(*args):
        if action == "new":
            assert document.newWorkspace()
        else:
            assert document.restore_from(previous)
            wait_until(lambda: not document.busy, timeout=15000)
            assert not document.isError, document.message
        assert app._series_catalog.get_series(capture.series_instance_uid) is None
        return str(source), "PNG"

    monkeypatch.setattr(document, "_ask_new_workspace", lambda: QMessageBox.Discard)
    monkeypatch.setattr("voxplane.ui.controller.screenshot_preview_controller.QFileDialog.getSaveFileName", choose)
    result = preview.save()
    assert source.read_bytes() == original
    assert not result and not saved and not preview.ready and not preview.source
    assert not preview.save_to(tmp_path / "stale.png")
    wait_until(lambda: not dialog.property("visible"))
    assert not warnings, warnings


@pytest.mark.parametrize("locale", ["zh-CN", "en-US", "pt-BR"])
def test_preview_save_error_and_retry_in_small_window(sidebar_scene, tmp_path, monkeypatch, locale):
    window, app, records, warnings = sidebar_scene
    window.resize(1280, 720)
    app.languageController.selectLanguage(locale)
    wait_until(lambda: window.width() == 1280 and window.height() == 720
               and window.contentItem().width() == window.width())
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, "Preview", "2d")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    blocked = tmp_path / "PRIVATE.png"
    blocked.mkdir()
    saved = tmp_path / "saved.png"
    choices = iter((blocked, saved))
    monkeypatch.setattr("voxplane.ui.controller.screenshot_preview_controller.QFileDialog.getSaveFileName",
                        lambda *args: (str(next(choices)), "PNG"))
    tool = find(window, "primaryTool-export")
    click(window, tool, ready=lambda: tool.isEnabled() and app.exportController.canExportPng
          and tool.mapToScene(QPointF(tool.width(), 0)).x() <= window.width())
    capture = find(window, "exportPng")
    click(window, capture, ready=capture.isEnabled)
    preview = app.exportController.screenshotPreview
    image = find(window, "actualScreenshotPreview")
    wait_until(lambda: preview.ready and image.property("ready"))
    frozen = preview.source
    save = find(window, "saveScreenshotPreview")
    original = preview._data
    click(window, save)
    label = find(window, "screenshotPreviewError")
    assert preview.ready and preview.source == frozen and blocked.is_dir() and not saved.exists()
    assert label.property("text") == localize(message("text.0469"))
    assert label.height() >= label.property("contentHeight") - 1
    assert label.width() >= label.property("contentWidth") - 1
    assert label.mapToScene(QPointF()).y() >= 0
    assert label.mapToScene(QPointF(0, label.height())).y() <= save.mapToScene(QPointF()).y()
    assert save.isEnabled() and save.mapToScene(QPointF(0, save.height())).y() <= window.height()
    assert window.grabWindow().save(str(tmp_path / "preview-failure.png"))
    click(window, save)
    wait_until(lambda: not preview.ready)
    assert not preview.error and saved.read_bytes() == original
    assert not warnings, warnings


def test_actual_preview_directory_save_and_escape(sidebar_scene,monkeypatch,tmp_path):
    window,app,records,warnings=sidebar_scene
    folder=tmp_path/'chosen';folder.mkdir()
    app.settingsController.setValue('export','directory',str(folder))
    ws=app.workspaceController
    ws.createTab(records[0].series_instance_uid,'Preview','2d')
    wait_until(lambda:ws.activeLoadState.status=='ready')
    click(window,find(window,'primaryTool-export'))
    chosen=[]
    target=folder/'output.png'
    def picker(*args):
        chosen.append(args[2]);return str(target),'PNG'
    monkeypatch.setattr('voxplane.ui.controller.screenshot_preview_controller.QFileDialog.getSaveFileName',picker)
    click(window,find(window,'exportPng'))
    preview=app.exportController.screenshotPreview
    wait_until(lambda:preview.ready)
    assert not chosen and not target.exists()
    image=find(window,'actualScreenshotPreview')
    wait_until(lambda: image.property('ready') and image.width()>0 and image.height()>0)
    QTest.qWait(120)
    assert window.grabWindow().save(str(tmp_path/'actual-preview.png'))
    original = preview._data
    save = find(window, 'saveScreenshotPreview')
    click(window, save, ready=save.isEnabled)
    assert len(chosen) == 1 and Path(chosen[0]).parent == folder
    assert app.exportController.resultPath == str(target.resolve())
    assert target.read_bytes()==original
    assert not preview.ready
    click(window,find(window,'exportPng'));wait_until(lambda:preview.ready)
    QTest.keyClick(window,Qt.Key_Escape)
    wait_until(lambda:not preview.ready)
    assert len(chosen)==1
    assert not warnings,warnings

@pytest.mark.parametrize('flag',['measurements','directions','scale','parameters'])
def test_each_screenshot_layer_switch_changes_actual_pixels(sidebar_scene,flag):
    from voxplane.model import MeasurementKind,ImagePoint
    window,app,records,warnings=sidebar_scene
    ws=app.workspaceController;ws.createTab(records[0].series_instance_uid,'Layers','2d')
    wait_until(lambda:ws.activeLoadState.status=='ready')
    vp=ws.activeViewport
    vp.measurementController.paste_points([ImagePoint(20,30),ImagePoint(60,65)],vp._measurement_context(3,2,kind=MeasurementKind.LENGTH))
    center=find(window,'centerPanel');wait_until(lambda:center.property('exportItem') is not None)
    item = center.property('exportItem')
    exporter = app.exportController
    wait_until(lambda: exporter.canExportPng and item.isVisible() and item.width() > 0 and item.height() > 0)
    def capture(options):
        exporter.previewScreenshot(item, item, dict(anonymous=False, **options))
        wait_until(lambda: not exporter.busy)
        assert exporter.screenshotPreview.ready and not exporter.isError, exporter.message
        data = exporter.screenshotPreview._data
        image=QImage.fromData(data).convertToFormat(QImage.Format_RGB32)
        assert not item.property('capturingPng')
        return bytes(image.constBits())
    assert capture({})!=capture({flag:False})
    assert not warnings,warnings


@pytest.mark.parametrize("action", ["cancel", "switch", "failure", "decode", "close"])
def test_large_preview_encodes_off_thread_and_discards_unusable_results(
        sidebar_scene, monkeypatch, action):
    window, app, records, warnings = sidebar_scene
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, "Preview", "2d")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    center = find(window, "centerPanel")
    wait_until(lambda: center.property("exportItem") is not None)
    item = center.property("exportItem")
    exporter = app.exportController
    preview = exporter.screenshotPreview
    entered, release = threading.Event(), threading.Event()
    owner = threading.get_ident()
    calls = []
    save = QImage.save

    def blocked(image, *args):
        if image.width() == 2048 or image.height() == 2048:
            calls.append(threading.get_ident())
            entered.set()
            if calls[-1] != owner:
                assert release.wait(5)
            if action == "failure":
                raise OSError("PRIVATE IDENTIFIER /private/source.dcm")
        return save(image, *args)

    with monkeypatch.context() as patch:
        patch.setattr(QImage, "save", blocked)
        if action == "decode":
            patch.setattr(QImage, "load", lambda *args: False)
        try:
            exporter.previewScreenshot(item, item, dict(size="longEdge", longEdge=2048))
            wait_until(entered.is_set)
            assert len(calls) == 1 and calls[0] != owner
            assert exporter.busy and not preview.ready and not item.property("capturingPng")
            if action == "cancel":
                exporter.cancel()
            elif action == "switch":
                ws.createTab(records[1].series_instance_uid, "Changed", "2d")
            elif action == "close":
                release.set()
                exporter.shutdown()
        finally:
            release.set()
        wait_until(lambda: not exporter.busy)
    assert not preview.ready and not preview.source and not exporter.resultPath
    if action in ("failure", "decode", "switch"):
        assert exporter.isError
        assert "PRIVATE" not in exporter.message and "/private" not in exporter.message
    if action != "close":
        wait_until(lambda: ws.activeLoadState.status == "ready")
        current = center.property("exportItem")
        exporter.previewScreenshot(current, current, {})
        wait_until(lambda: preview.ready and not exporter.busy)
        assert not exporter.isError
    assert not warnings, warnings


@pytest.mark.parametrize("anonymous", [True, False])
def test_review_original_pixels_without_changing_the_file(sidebar_scene, tmp_path, anonymous):
    window, app, _, warnings = sidebar_scene
    window.resize(1280, 720)
    preview = app.exportController.screenshotPreview
    dpr = window.devicePixelRatio()
    image = QImage(round(1280 * dpr), round(832 * dpr), QImage.Format_RGB32)
    image.fill(0xff223344)
    options = validate_options({"anonymous": anonymous})
    target = tmp_path / "frozen.png"
    preview.set_image(image, options, target, pixel_notice=localize(message("export.pixelNotice")))
    options["anonymous"] = not anonymous  # Later preferences must not alter the review.
    original = preview._data
    actual = find(window, "actualScreenshotPreview")
    scroll = find(window, "previewScroll")
    toggle = find(window, "previewActualSize")
    privacy = find(window, "previewPrivacy")
    wait_until(lambda: actual.property("ready") and scroll.width() > 0 and scroll.height() > 0
               and privacy.height() + 1 >= privacy.property("contentHeight"))
    key = "screenshot.reviewHidden" if anonymous else "screenshot.reviewVisible"
    assert privacy.isVisible() and privacy.property("text") == localize(message(key))
    assert privacy.width() + 1 >= privacy.property("contentWidth")
    assert not toggle.property("checked") and actual.property("paintedWidth") <= scroll.width()+1
    click(window, toggle, ready=toggle.isEnabled)
    wait_until(lambda: abs(actual.property("paintedWidth")*dpr - image.width()) < 1)
    assert abs(actual.property("paintedHeight")*dpr - image.height()) < 1
    assert scroll.property("interactive")
    vertical = find(window, "previewScrollVertical")
    horizontal = find(window, "previewScrollHorizontal")
    origin = scroll.mapToScene(QPointF(0, 0))
    assert vertical.mapToScene(QPointF(0, 0)).x() >= origin.x() + scroll.width()
    assert horizontal.mapToScene(QPointF(0, 0)).y() >= origin.y() + scroll.height()
    QTest.keyClick(window, Qt.Key_Right)
    QTest.keyClick(window, Qt.Key_Down)
    wait_until(lambda: scroll.property("contentX") > 0 and scroll.property("contentY") > 0)
    click(window, toggle)
    wait_until(lambda: not toggle.property("checked") and actual.property("paintedWidth") <= scroll.width()+1)
    assert not horizontal.isVisible() and not vertical.isVisible()
    assert scroll.property("contentX") == scroll.property("contentY") == 0
    assert preview.save_to(target) and target.read_bytes() == original
    preview.clear()
    assert not warnings, warnings


@pytest.mark.parametrize("anonymous", [True, False])
@pytest.mark.parametrize("fmt", ["png", "jpeg"])
@pytest.mark.parametrize("dpr", [1, 2])
def test_whole_tab_composites_light_headers_and_preserves_image_pixels(qt_app, tmp_path, anonymous, fmt, dpr):
    from PySide6.QtGui import QColor, QPainter

    source = QImage(96, 64, QImage.Format_ARGB32_Premultiplied)
    source.fill(Qt.transparent)
    source.setText("PatientName", "SYNTHETIC")
    with QPainter(source) as painter:
        painter.fillRect(16, 0, 16, 32, QColor("#c3ccd5"))
        painter.fillRect(32, 0, 16, 32, QColor(240, 240, 240, 128))
        painter.fillRect(0, 32, 96, 32, QColor("#765432"))
    source.setDevicePixelRatio(dpr)
    provider = DicomImageProvider()
    preview = ScreenshotPreviewController(image_provider=provider)
    options = validate_options(dict(scope="tab", format=fmt, jpegQuality=100, anonymous=anonymous))
    preview.set_image(source, options, tmp_path / "review")
    path = tmp_path / "saved"
    assert preview.save_to(path)
    assert preview._data == path.read_bytes()
    saved = QImage.fromData(preview._data)
    shown = provider.requestImage(preview.source.removeprefix("image://dicom/"), QSize(), QSize())
    assert saved == shown and saved.size() == source.size()
    if anonymous:
        assert not saved.textKeys()
    assert saved.pixelColor(8, 16).getRgb() == (0, 0, 0, 255)
    tolerance = 0 if fmt == "png" else 3
    assert saved.pixelColor(24, 16).getRgb() == pytest.approx((195, 204, 213, 255), abs=tolerance)
    assert saved.pixelColor(40, 16).getRgb() == pytest.approx((120, 120, 120, 255), abs=tolerance)
    assert saved.pixelColor(84, 56).getRgb() == pytest.approx((118, 84, 50, 255), abs=tolerance)
    assert source.pixelColor(8, 16).alpha() == 0
    preview.clear()


@pytest.mark.parametrize("scope", ["viewport", "tab"])
def test_anonymous_rgb_capture_does_not_promote_unused_bytes_to_alpha(qt_app, tmp_path, scope):
    # Native Qt Quick grabs on Metal can carry zero in the unused fourth byte
    # of RGB32 pixels. Painting them into ARGB32 can make a whole label vanish.
    image = QImage(2, 2, QImage.Format_RGB32)
    image.fill(0xff102030)
    memoryview(image.bits()).cast("I")[0] = 0x00123456
    assert image.pixel(0, 0) == 0xff123456 and not image.hasAlphaChannel()
    preview = ScreenshotPreviewController(image_provider=DicomImageProvider())
    preview.set_image(image, validate_options(dict(scope=scope)), tmp_path / "review")
    assert preview.save_to(tmp_path / "saved.png")
    saved = QImage(str(tmp_path / "saved.png"))
    assert saved.pixel(0, 0) == 0xff123456
    assert saved.pixel(1, 1) == 0xff102030
    preview.clear()


@pytest.mark.parametrize("fmt", ["png", "jpeg"])
@pytest.mark.parametrize("native_rgb", [False, True])
@pytest.mark.parametrize("width", [128, 768])
@pytest.mark.parametrize("anonymous", [True, False])
def test_scaled_opaque_capture_preserves_interpolated_levels(qt_app, tmp_path, fmt, native_rgb, width, anonymous):
    import numpy as np

    height = width * 3 // 4
    y, x = np.ogrid[:height, :width]
    pixels = ((x * 9 + y * 17) % 256).astype(np.uint8)
    image = QImage(pixels.data, width, height, width, QImage.Format_Grayscale8).copy()
    # Same pixel reference for a gray source and a native opaque grab. The
    # fourth byte of RGB32 is not an alpha sample, even when resizing.
    reference = image.convertToFormat(QImage.Format_ARGB32).scaled(
        512, 512, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    if native_rgb:
        image = image.convertToFormat(QImage.Format_RGB32)
        np.frombuffer(image.bits(), dtype=np.uint32)[::2] &= 0x00ffffff
    image.setText("PatientName", "SYNTHETIC")
    image.setDevicePixelRatio(2)
    original = image.copy()
    options = validate_options(dict(size="longEdge", longEdge=512, format=fmt, anonymous=anonymous))
    expected = tmp_path / "expected"
    assert reference.save(str(expected), fmt.upper(), options["jpegQuality"] if fmt == "jpeg" else -1)
    preview = ScreenshotPreviewController(image_provider=DicomImageProvider())
    preview.set_image(image, options, tmp_path / "preview")
    target = tmp_path / "saved"
    assert preview.save_to(target)
    saved = QImage.fromData(target.read_bytes())
    assert not saved.isNull()
    if anonymous:
        assert not saved.textKeys()
    assert saved.convertToFormat(QImage.Format_ARGB32) == (
        QImage(str(expected)).convertToFormat(QImage.Format_ARGB32))
    assert image.format() == original.format() and bytes(image.constBits()) == bytes(original.constBits())
    assert image.text("PatientName") == "SYNTHETIC" and image.devicePixelRatio() == 2
    preview.clear()
