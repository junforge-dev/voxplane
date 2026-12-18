"""Check visible controls and displayed pixels on a narrow desktop in each locale."""
import pytest
from pydicom import uid
from PySide6.QtCore import QObject, QPointF
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest

from basic_images import open_images
from test_dicom_tags import qt_app, wait_until
from test_multiframe_review import center, clip, committed, spatial_capture
from test_mpr_volume_tools_qml import item_window
from test_pacs_qml import scene
from test_photo_review import photo
from test_projection_cine import projection
from test_sidebar_style_polish import reveal
from test_tag_qml import click, descendants, find

LOCALES = {
    "zh-CN": ("二次采集", "烧录", "片段", "帧", "未执行减影"),
    "en-US": ("Secondary capture", "Burned-in", "Clip", "Frame", "No subtraction"),
    "pt-BR": ("Captura secundária", "Texto gravado", "Clipe", "Quadro", "não aplicou a subtração"),
}


def displayed(window, name):
    item = find(window, name)
    point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
    assert 0 <= point.x() < window.width() and 0 <= point.y() < window.height()
    return item


def open_tool(window, name):
    reveal(window, find(window, "compactToolRail"), find(window, "compactTool-" + name))
    popup = window.findChild(QObject, "compactVolumePanel")
    wait_until(lambda: popup.property("opened"))
    panel = item_window(popup.property("contentItem"))
    if panel is not window:
        screen = QGuiApplication.screenAt(window.frameGeometry().center())
        assert screen.availableGeometry().contains(panel.frameGeometry().center())
    return panel


@pytest.mark.parametrize("locale,label,review", [
    ("zh-CN", "分平面 RGB", "核实颜色"),
    ("en-US", "Planar RGB", "Check colors"),
    ("pt-BR", "RGB planar", "Confira as cores"),
])
def test_compact_planar_capture_warning_is_fully_visible(scene, tmp_path, locale, label, review):
    window, app, warnings = scene
    app.languageController.selectLanguage(locale)
    window.setProperty("availableWindowWidth", 940)
    window.setProperty("availableWindowHeight", 672)
    window.resize(940, 672)
    ds, colors = spatial_capture("RGB-planar")
    view = open_images(app, tmp_path / "in", ds)
    wait_until(lambda: center(window, view) == colors[0])
    corner = displayed(window, "overlay-topRight")
    for message in (label, review):
        row = next(t for t in descendants(corner) if t.objectName() == "cornerInformationLine"
                   and t.isVisible() and message in t.property("text"))
        assert not row.property("truncated"), (row.property("text"), row.width())
    assert not warnings, warnings


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("stage", ["215", "216", "217"])
def test_compact_source_selection_and_safety(scene, tmp_path, locale, stage):
    window, app, warnings = scene
    app.languageController.selectLanguage(locale)
    window.setProperty("availableWindowWidth", 940)
    window.setProperty("availableWindowHeight", 672)
    window.resize(940, 672)
    QTest.qWait(60)
    capture, burned, segment, frame, mask = LOCALES[locale]
    ws = app.workspaceController
    if stage == "215":
        ds, _ = photo(uid.SecondaryCaptureImageStorage, "CT", "YES")
        view = open_images(app, tmp_path / "capture", ds)
        wait_until(lambda: center(window, view) == (0, 255, 0))
        assert capture in find(window, "overlay-topRight").property("text")
        panel = open_tool(window, "export")
        notice = displayed(panel, "capturePixelNotice")
        assert burned in notice.property("text")
        click(panel, displayed(panel, "exportPng"))
        wait_until(lambda: not app.exportController.busy)
        assert app.exportController.isError and not app.exportController.screenshotPreview.ready
        assert not ws.activeTab.playing
    else:
        maker = projection if stage == "217" else clip
        first = maker()
        second = maker(levels=(77, 117, 177), parent=first,
                       **({"mask": True} if stage == "217" else {}))
        view = open_images(app, tmp_path / "segments", first, second)
        tab = ws.activeTab
        for index in (4, 5, 1, 0, 2, 0):
            view.setSliceIndex(index)
        wait_until(lambda: committed(view, 0))
        wait_until(lambda: center(window, view) == ((40,) if stage == "217" else (0,)) * 3)
        panel = open_tool(window, "play")
        click(panel, displayed(panel, "cineNextClip"))
        wait_until(lambda: committed(view, 3))
        wait_until(lambda: center(window, view) == (77,) * 3)
        click(panel, displayed(panel, "phasePlaybackButton"))
        wait_until(lambda: not tab.playing and committed(view, 5))
        wait_until(lambda: center(window, view) == (177,) * 3)
        panel = open_tool(window, "play")
        pos = displayed(panel, "cinePosition")
        assert f"{segment} 2/2" in pos.property("text")
        assert f"{frame} 3/3" in pos.property("text")
        assert pos.property("paintedWidth") <= pos.width() + 1
        assert not displayed(panel, "cineNextClip").isEnabled()
        last = next(item for item in descendants(panel.contentItem()) if item.isVisible()
                    and str(item.property("text")).startswith(("末帧", "Last frame", "Último quadro")))
        assert not last.property("truncated") and last.property("paintedHeight") <= last.height() + 1
        if stage == "217":
            assert mask in find(window, "overlay-topRight").property("text")
    assert not warnings, warnings


@pytest.mark.parametrize("locale", LOCALES)
def test_export_source_and_range_controls_clear_the_scrollbar(scene, tmp_path, locale):
    window, app, warnings = scene
    app.languageController.selectLanguage(locale)
    window.setProperty("availableWindowWidth", 940)
    window.setProperty("availableWindowHeight", 672)
    window.resize(940, 672)
    ds = clip()
    view = open_images(app, tmp_path / "in", ds)
    view.setSliceIndex(1)
    wait_until(lambda: committed(view, 1))
    app.settingsController.setValue("export", "directory", str(tmp_path / ("examples/" * 26)))
    app.seriesExportController.openSeries(ds.SeriesInstanceUID)
    count = displayed(window, "exportSelectionCount")
    segment, frame = LOCALES[locale][2:4]
    assert f"{segment} 1/1" in count.property("text") and f"{frame} 2/3" in count.property("text")
    summary = count.property("text") + " " + displayed(window, "exportOutputCount").property("text")
    assert not any(plural in summary for plural in ("1 files", "1 frames", "1 arquivos", "1 quadros"))
    hint = displayed(window, "exportClipHint")
    assert "DICOM" in hint.property("text") and hint.property("paintedHeight") <= hint.height() + 1
    button = displayed(window, "exportScopeFrame")
    edge = button.mapToScene(QPointF(button.width(), button.height()/2))
    for bar in descendants(window.contentItem()):
        if bar.objectName() == "appScrollBar" and bar.isVisible():
            assert not bar.contains(bar.mapFromScene(edge - QPointF(2, 0)))
    assert not warnings, warnings


@pytest.mark.parametrize("compact", [True, False])
def test_still_projection_can_navigate_to_cine_without_playing_itself(scene, tmp_path, compact):
    window, app, warnings = scene
    if compact:
        window.setProperty("availableWindowWidth", 940)
        window.resize(940, 720)
    first = projection(levels=(90,), interval=None)
    second = projection(levels=(117, 174, 201), parent=first)
    view = open_images(app, tmp_path / "clips", first, second)
    tab = app.workspaceController.activeTab
    assert not tab.slicePlaybackAvailable and tab.cine.info["count"] == 2
    wait_until(lambda: center(window, view) == (90,) * 3)
    if compact:
        assert find(window, "compactTool-play").isEnabled()
        panel = open_tool(window, "play")
    else:
        button = find(window, "primaryTool-play")
        assert button.isEnabled()
        click(window, button)
        panel = window
    assert not tab.playing and not displayed(panel, "phasePlaybackButton").isEnabled()
    click(panel, displayed(panel, "cineNextClip"))
    wait_until(lambda: committed(view, 1))
    wait_until(lambda: center(window, view) == (117,) * 3)
    assert not tab.playing and displayed(panel, "phasePlaybackButton").isEnabled()
    assert not warnings, warnings
