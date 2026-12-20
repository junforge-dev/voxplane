import base64
import errno
from pathlib import Path
import pytest
from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from test_dicom_tags import qt_app, wait_until
from test_series_sidebar import sidebar_scene
from test_tag_qml import find, click
from voxplane.settings.screenshot_presets import validate_options
from voxplane.i18n import localize, message
from voxplane.ui.controller.screenshot_preview_controller import ScreenshotPreviewController


@pytest.mark.parametrize('format,quality',[('png',90),('jpeg',1),('jpeg',100)])
def test_frozen_encoded_preview_matches_saved_file(qt_app,tmp_path,format,quality):
    preview=ScreenshotPreviewController()
    image=QImage(200,100,QImage.Format_RGB32);image.fill(0xff887766)
    preview.set_image(image,validate_options({'format':format,'jpegQuality':quality}),tmp_path/'image')
    expected=base64.b64decode(preview.source.split(',',1)[1])
    image.fill(0xff000000)
    assert preview.save_to(tmp_path/'saved')
    assert (tmp_path/'saved').read_bytes()==expected
    assert '200 × 100' in preview.dimensions
    preview.clear()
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
    assert not preview.save_to(target)
    assert preview.ready and preview.source == frozen and not saved
    assert preview.error == localize(message(key))
    assert target.read_bytes() == b"original" and not list(tmp_path.glob(".isotome-*"))
    preview._check_output = None
    assert preview.save_to(target)
    assert saved == [str(target.resolve())] and not preview.error
    assert target.read_bytes() == base64.b64decode(frozen.split(",", 1)[1])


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
    click(window, tool, ready=lambda: tool.mapToScene(QPointF(tool.width(), 0)).x() <= window.width())
    click(window, find(window, "exportPng"))
    preview = app.exportController.screenshotPreview
    image = find(window, "actualScreenshotPreview")
    wait_until(lambda: preview.ready and image.property("ready"))
    frozen = preview.source
    save = find(window, "saveScreenshotPreview")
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
    assert not preview.error and saved.read_bytes() == base64.b64decode(frozen.split(",", 1)[1])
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
    original=base64.b64decode(preview.source.split(',',1)[1])
    save = find(window, 'saveScreenshotPreview')
    click(window, save, ready=save.isEnabled)
    assert len(chosen) == 1 and Path(chosen[0]).parent == folder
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
    item=center.property('exportItem');QTest.qWait(60)
    def capture(options):
        app.exportController.previewScreenshot(item,item,dict(anonymous=False,**options))
        wait_until(lambda:app.exportController.screenshotPreview.ready)
        data=base64.b64decode(app.exportController.screenshotPreview.source.split(',',1)[1])
        image=QImage.fromData(data).convertToFormat(QImage.Format_RGB32)
        assert not item.property('capturingPng')
        return bytes(image.constBits())
    assert capture({})!=capture({flag:False})
    assert not warnings,warnings
