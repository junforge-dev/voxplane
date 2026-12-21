from pathlib import Path
import pytest
from PySide6.QtCore import QUrl, QMetaObject, QPointF
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtTest import QTest
from test_dicom_tags import qt_app
from test_pacs_qml import scene
from test_series_sidebar import sidebar_scene
from voxplane.core.measurement_report import pdf_bytes


@pytest.mark.parametrize('theme', ['dark', 'light', 'graphite'])
@pytest.mark.parametrize('width', [540, 1000])
def test_report_dialog_preview_save_cancel(scene, tmp_path, theme, width):
    window, app, warnings = scene
    app.settingsController.setValue('appearance', 'theme', theme)
    engine = QQmlEngine.contextForObject(window).engine()
    component = QQmlComponent(engine, QUrl.fromLocalFile(str(Path('src/voxplane/qml/sections/right/panels/ReportDialog.qml').resolve())))
    assert not component.isError(), component.errors()
    report = app.exportController.measurementReport
    dialog = component.createWithInitialProperties(dict(reportController=report, settingsController=app.settingsController, parent=window.contentItem()))
    assert dialog, component.errors()
    dialog.setProperty('width', width)
    dialog.setProperty('height', 700)
    QMetaObject.invokeMethod(dialog, 'open')
    QTest.qWait(80)
    data = pdf_bytes([dict(patient='P', series='S', modality='CT', view='2D', id='M001', kind='ROI', mean=12.34, unit='HU')])
    assert report.previewController.set_pdf(data)
    QTest.qWait(80)
    assert dialog.property('visible')
    from test_tag_qml import descendants
    options = next(i for i in descendants(dialog.property('contentItem')) if i.objectName() == 'reportOptionsScroll')
    assert options.isVisible() is (width >= 650)
    notice = next(i for i in descendants(dialog.property('contentItem')) if i.objectName() == 'reportPrivacyNotice')
    assert notice.isVisible() and notice.width() > 0 and notice.height() >= notice.property("contentHeight")
    assert "report." not in notice.property("text") and notice.property("text")
    footer = dialog.property('footer')
    for button in descendants(footer):
        if button.property('minimumButtonWidth') is None:
            continue
        if button.property('text') is not None and button.isVisible():
            assert button.width() > 0
            point = button.mapToItem(footer, QPointF())
            assert point.x() >= 15 and point.y() >= 15
            assert point.x()+button.width() <= footer.width()-15
            assert point.y()+button.height() <= footer.height()-15
    assert not report.previewController.save_to(tmp_path)
    QTest.qWait(50)
    error = next(i for i in descendants(footer) if i.objectName() == "reportSaveError")
    assert error.isVisible() and error.property("text") == report.previewController.error
    save = next(i for i in descendants(footer) if i.objectName() == "reportSavePdf")
    assert save.isEnabled()
    assert error.mapToItem(footer, QPointF(0, error.height())).y() <= save.mapToItem(footer, QPointF()).y()
    assert window.grabWindow().save(str(tmp_path/f'retry-{theme}-{width}.png'))
    assert report.previewController.save_to(tmp_path/'preview.pdf')
    assert not report.previewController.error and not error.isVisible()
    assert (tmp_path/'preview.pdf').read_bytes() == data
    assert window.grabWindow().save(str(tmp_path/f'report-{theme}-{width}.png'))
    report.previewController.clear()
    QTest.qWait(30)
    assert options.isVisible()
    QMetaObject.invokeMethod(dialog, 'close')
    QTest.qWait(80)
    assert not report.previewController.ready
    dialog.deleteLater()
    QTest.qWait(20)
    assert not warnings, warnings


@pytest.mark.parametrize('qa',[True,False])
def test_image_columns_only_visible_for_measurement_report(scene,qa):
    from test_tag_qml import descendants
    window,app,warnings=scene
    engine=QQmlEngine.contextForObject(window).engine()
    component=QQmlComponent(engine,QUrl.fromLocalFile(str(Path('src/voxplane/qml/sections/right/panels/ReportDialog.qml').resolve())))
    dialog=component.createWithInitialProperties(dict(reportController=app.exportController.measurementReport,
        settingsController=app.settingsController,parent=window.contentItem(),qa=qa))
    QMetaObject.invokeMethod(dialog,'open');QTest.qWait(60)
    content=dialog.property('contentItem')
    control=next(i for i in descendants(content) if i.objectName()=='reportOption_imageColumns')
    assert control.isVisible() is (not qa)
    notice = next(i for i in descendants(content) if i.objectName() == 'reportPrivacyNotice')
    anonymous = notice.property("text")
    assert notice.isVisible() and anonymous and "report." not in anonymous
    dialog.setProperty("options", {"anonymous": False})
    identified = notice.property("text")
    assert identified and identified != anonymous and "report." not in identified
    QMetaObject.invokeMethod(dialog,'close');dialog.deleteLater();QTest.qWait(20)
    assert not warnings,warnings


def test_panel_scope_reaches_pdf_preview_and_saved_pages(sidebar_scene, tmp_path, monkeypatch):
    from PySide6.QtCore import QObject
    from PySide6.QtPdf import QPdfDocument
    from test_dicom_tags import wait_until
    from test_series_sidebar import phantom_series
    from test_tag_qml import find
    from test_workspace_persistence import draw_length
    from voxplane.i18n.widgets import QFileDialog
    from voxplane.model import DicomFolderScanSnapshot

    window, app, original, warnings = sidebar_scene
    # The third tab shares the first tab's study. The second is a separate study.
    third = phantom_series(tmp_path, 3, "DEMO-A", original[0].study_instance_uid, "20260903")
    records = [*original[:2], third]
    snapshot = DicomFolderScanSnapshot(tmp_path, 9, 9, 0, records)
    app.panelController.update_series_session(snapshot)
    app.panelController._update_series_record(snapshot)
    workspace = app.workspaceController
    for record in records:
        workspace.createTab(record.series_instance_uid, record.series_description, "2d")
        wait_until(lambda: workspace.activeLoadState.status == "ready")
        draw_length(workspace.activeViewport)
    workspace.activeTab.toolController.activateTool("export")
    find(window, "viewportExportAnonymous").setProperty("checked", False)
    report = app.exportController.measurementReport
    for scope, expected in enumerate(({"M001"}, {"M001", "M003"}, {"M001", "M002", "M003"})):
        selector = find(window, "measurementReportScope")
        selector.setProperty("currentIndex", scope)
        QMetaObject.invokeMethod(find(window, "exportMeasurementPdf"), "clicked")
        dialog = window.findChild(QObject, "measurementReportDialog")
        wait_until(lambda: dialog.property("visible"))
        assert dialog.property("options").toVariant()["anonymous"]
        if scope:
            # The panel may retain the last export location, but a new dialog starts at the preview hint.
            hint = find(window, "reportPreviewStatus").property("text")
            assert hint and report.message and hint != report.message
        assert {r["id"] for r in dialog.property("choices")} == expected
        QMetaObject.invokeMethod(find(window, "reportGeneratePreview"), "clicked")
        wait_until(lambda: report.previewController.ready or report.isError)
        assert report.previewController.ready, report.message
        wait_until(lambda: not report.busy)
        assert not report.resultPath and not report.message
        path = tmp_path / f"scope-{scope}.pdf"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(path), ""))
        QMetaObject.invokeMethod(find(window, "reportSavePdf"), "clicked")
        wait_until(lambda: path.exists() and not dialog.property("visible"))
        assert report.resultPath == str(path) and report.message and not report.isError
        pdf = QPdfDocument()
        assert pdf.load(str(path)) == QPdfDocument.Error.None_
        text = "".join(pdf.getAllText(i).text() for i in range(pdf.pageCount()))
        pdf.close()
        assert {s for s in ("M001", "M002", "M003") if s in text} == expected
        assert "DEMO-A" not in text
    # Change the catalog to a second patient and reopen with all three tabs.
    snapshot = DicomFolderScanSnapshot(tmp_path, 9, 9, 0, original)
    app.panelController.update_series_session(snapshot)
    app.panelController._update_series_record(snapshot)
    QMetaObject.invokeMethod(find(window, "exportMeasurementPdf"), "clicked")
    wait_until(lambda: dialog.property("visible"))
    QMetaObject.invokeMethod(find(window, "reportGeneratePreview"), "clicked")
    wait_until(lambda: report.isError)
    assert not report.previewController.ready
    assert not find(window, "reportSavePdf").isEnabled()
    QMetaObject.invokeMethod(dialog, "close")
    assert not warnings, warnings


def test_reading_badge_and_export_target_follow_view_with_other_patient_selected(sidebar_scene):
    from test_dicom_tags import wait_until
    from test_tag_qml import find

    window, app, records, warnings = sidebar_scene
    current, other = records[0], records[-1]
    workspace = app.workspaceController
    workspace.createTab(current.series_instance_uid, "Reading", "2d")
    wait_until(lambda: workspace.activeLoadState.status == "ready")
    app.panelController.selectSeries(other.series_instance_uid)
    assert app.panelController.activeSeriesUid == other.series_instance_uid
    window.resize(1500, 900)
    from test_tag_qml import descendants
    assert workspace.readingSeriesUid == current.series_instance_uid
    mark = find(window, "readingSeries-" + current.series_instance_uid)
    assert mark.isVisible() and mark.property("text")
    assert not any(i.objectName() == "readingSeries-" + other.series_instance_uid and i.isVisible() for i in descendants(window.contentItem()))
    workspace.activeTab.toolController.activateTool("export")
    identity = find(window, "exportTargetIdentity")
    assert current.patient_id in identity.property("text")
    assert current.series_description in identity.property("text")
    assert other.patient_id not in identity.property("text")
    app.settingsController.setValue("privacy", "hideIdentity", True)
    wait_until(lambda: current.patient_id not in identity.property("text"))
    assert not warnings, warnings


def test_cpr_panel_opens_report_for_cross_section_measurement(sidebar_scene):
    from PySide6.QtCore import QObject
    from test_cpr_controller import draw
    from test_dicom_tags import wait_until
    from test_tag_qml import find
    from test_workspace_persistence import draw_length

    window, app, series, warnings = sidebar_scene
    workspace = app.workspaceController
    workspace.createTab(series[0].series_instance_uid, "CPR", "cpr")
    tab = workspace.activeTab
    wait_until(lambda: tab.referencesReady)
    draw(tab, ((20, 35), (45, 40), (65, 55)))
    cross = tab.viewForRole("cross")
    tab.activateViewport(cross.viewportId)
    draw_length(cross)
    tab.toolController.activateTool("export")
    QMetaObject.invokeMethod(find(window, "cprExportMeasurementPdf"), "clicked")
    dialog = window.findChild(QObject, "cprMeasurementReportDialog")
    wait_until(lambda: dialog.property("visible"))
    assert [row["id"] for row in dialog.property("choices")] == ["M001"]
    QMetaObject.invokeMethod(find(window, "reportGeneratePreview"), "clicked")
    report = dialog.property("reportController")
    wait_until(lambda: report.previewController.ready or report.isError)
    assert report.previewController.ready, report.message
    QMetaObject.invokeMethod(dialog, "close")
    assert not warnings, warnings


@pytest.mark.parametrize("button_name,dialog_name", [
    ("exportMeasurementPdf", "measurementReportDialog"),
    ("exportPng", "screenshotPreviewDialog"),
])
def test_compact_export_preview_uses_reading_window(sidebar_scene, button_name, dialog_name, monkeypatch, tmp_path):
    from PySide6.QtCore import QObject
    from test_dicom_tags import wait_until
    from test_mpr_volume_tools_qml import item_window
    from test_tag_qml import click, descendants, find
    from test_workspace_persistence import draw_length

    from test_input_settings_qml import reading_scene
    from PySide6.QtCore import Qt

    window, app, tab = reading_scene(sidebar_scene)
    warnings = sidebar_scene[3]
    draw_length(tab.activeViewport)
    click(window, find(window, "toggleRightPanel"))
    QTest.keyClick(window, Qt.Key_E)
    tools = window.findChild(QObject, "compactVolumePanel")
    wait_until(lambda: tools.property("opened"))
    def active_button():
        return next((item for item in descendants(tools.property("contentItem"))
                     if item.objectName() == button_name and item.isVisible()), None)
    wait_until(lambda: active_button() is not None)
    button = active_button()
    scroll = button.parentItem()
    while scroll and scroll.property("contentY") is None:
        scroll = scroll.parentItem()
    if scroll:
        excess = button.mapToItem(scroll, QPointF(0, button.height())).y() - scroll.height()
        if excess > 0:
            scroll.setProperty("contentY", scroll.property("contentY") + excess + 3)
    click(item_window(button), button)
    def opened():
        return next((d for d in window.findChildren(QObject, dialog_name) if d.property("opened")), None)
    wait_until(lambda: opened() is not None)
    dialog = opened()
    assert item_window(dialog.property("contentItem")) == window
    assert dialog.property("width") >= min(980, window.width() - 32)
    assert not tools.property("visible")
    if button_name == "exportPng":
        path = tmp_path / "compact.png"
        choices = iter(["", str(path)])
        monkeypatch.setattr("voxplane.ui.controller.export_controller.QFileDialog.getSaveFileName",
                            lambda *args: (next(choices), "PNG"))
        save = find(window, "saveScreenshotPreview")
        click(window, save, ready=save.isEnabled)
        assert dialog.property("opened") and not path.exists()
        click(window, save, ready=save.isEnabled)
        assert app.exportController.resultPath == str(path) and path.is_file()
        wait_until(lambda: not dialog.property("visible"))
    else:
        QMetaObject.invokeMethod(dialog, "close")
    assert not warnings, warnings


@pytest.mark.parametrize("width", [540, 980])
def test_report_zoom_keeps_review_position_and_frozen_output(scene, tmp_path, width):
    from test_dicom_tags import wait_until
    from test_tag_qml import descendants

    window, app, warnings = scene
    engine = QQmlEngine.contextForObject(window).engine()
    qml = Path("src/voxplane/qml/sections/right/panels/ReportDialog.qml").resolve()
    component = QQmlComponent(engine, QUrl.fromLocalFile(str(qml)))
    report = app.exportController.measurementReport
    dialog = component.createWithInitialProperties(dict(reportController=report,
        settingsController=app.settingsController, parent=window.contentItem()))
    assert dialog, component.errors()
    dialog.setProperty("width", width)
    dialog.setProperty("height", 700)
    QMetaObject.invokeMethod(dialog, "open")
    wait_until(lambda: dialog.property("opened"))
    preview = report.previewController
    data = pdf_bytes([dict(patient="P", series="S", view="2D", modality="CT",
                           id=f"M{i:03}", kind="ROI", mean=i, unit="HU")
                      for i in range(68)])
    assert preview.set_pdf(data) and len(preview.pages) > 1

    def items(name):
        return [i for i in descendants(dialog.property("contentItem")) if i.objectName() == name]

    QTest.qWait(80)
    zoom, = items("reportPreviewZoom")
    scroll, = items("reportPreviewScroll")
    notice, = items("reportPrivacyNotice")
    first, *_, last = items("reportPreviewPage")
    assert zoom.isVisible() and not zoom.property("checked")
    assert first.width() == pytest.approx(scroll.width())
    assert notice.isVisible() and notice.height() >= notice.property("contentHeight")
    y = last.y() + 8
    assert 0 < y < scroll.property("contentHeight") - scroll.height()
    scroll.setProperty("contentY", y)
    QMetaObject.invokeMethod(zoom, "click")
    wait_until(lambda: first.width() == 2 * scroll.width())
    assert scroll.property("contentY") == pytest.approx(last.y()+16, abs=1)
    assert notice.isVisible()
    scroll.setProperty("contentX", scroll.property("contentWidth") - scroll.width())
    scroll.setProperty("contentY", scroll.property("contentHeight") - scroll.height())
    corner = last.mapToItem(scroll, QPointF(last.width(), last.height()))
    assert corner.x() == pytest.approx(scroll.width(), abs=1)
    assert corner.y() == pytest.approx(scroll.height(), abs=1)
    assert preview.save_to(tmp_path/"enlarged.pdf")
    assert (tmp_path/"enlarged.pdf").read_bytes() == data
    assert preview.set_pdf(data)
    wait_until(lambda: len(items("reportPreviewPage")) == len(preview.pages))
    assert scroll.property("contentX") == scroll.property("contentY") == 0
    assert not zoom.property("checked")
    assert items("reportPreviewPage")[0].width() == pytest.approx(scroll.width())
    QMetaObject.invokeMethod(dialog, "close")
    wait_until(lambda: not dialog.property("visible"))
    dialog.deleteLater()
    assert not warnings, warnings
