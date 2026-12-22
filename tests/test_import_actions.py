"""A press can outlive the import whose action its label described."""
from threading import Event

import pytest
from PySide6.QtCore import QObject, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest

from test_bulk_import import task_dialog
from test_dicom_tags import qt_app, wait_until
from test_local_import import make_series
from test_pacs_qml import scene
from test_tag_qml import click, find, settled_point
from voxplane.core.local_import import ImportLimits


@pytest.fixture
def delayed_import(scene, tmp_path, monkeypatch):
    window, app, warnings = scene
    panel = app.panelController
    sidebar = find(window, "sidebarContainer")
    previous = sidebar.property("collapsed")
    sidebar.setProperty("compactRequired", False)
    entered, release = Event(), Event()
    prepare = panel._import_store.prepare

    def pause(*args, **kwargs):
        entered.set()
        assert release.wait(15)
        return prepare(*args, **kwargs)

    def start(folder):
        path = tmp_path / folder
        path.mkdir()
        series = make_series(path, 2)
        entered.clear()
        release.clear()
        assert panel.importUrls([QUrl.fromLocalFile(str(i.path)) for i in series.instances])
        wait_until(entered.is_set)
        assert panel.scanning
        return series

    def finish():
        release.set()
        wait_until(lambda: not panel.scanning)

    monkeypatch.setattr(panel._import_store, "prepare", pause)
    try:
        yield window, panel, sidebar, start, finish
    finally:
        finish()
        sidebar.setProperty("collapsed", previous)
        assert not warnings, warnings


@pytest.mark.parametrize("button", ["sidebarOpenFolder", "compactSidebarImport", "homeOpenImport", "homeContinueImport"])
@pytest.mark.parametrize("transition", ["start", "finish", "next"])
def test_release_cannot_change_the_import_action(delayed_import, monkeypatch, button, transition):
    window, panel, sidebar, start, finish = delayed_import
    sidebar.setProperty("collapsed", button == "compactSidebarImport")
    selected = []
    monkeypatch.setattr("voxplane.ui.controller.panel_controller.select_import_paths",
                        lambda *args: selected.append(True))
    if button == "homeContinueImport":
        start("listed")
        finish()
        assert panel.hasSeries
    if transition != "start":
        start("initial")
    item = find(window, button)
    point = settled_point(item)
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
    assert item.property("pressed")
    if transition != "start":
        finish()
    if transition != "finish":
        start("incoming")
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(30)
    assert not selected
    if transition != "finish":
        assert not panel._scan_thread.isInterruptionRequested()
        finish()
        assert panel.hasSeries and not panel.importError


@pytest.mark.parametrize("action", ["importTaskClose", "importTaskBackground"])
def test_releasing_progress_button_cannot_dismiss_a_new_error(delayed_import, action):
    window, panel, sidebar, start, finish = delayed_import
    panel._import_store.limits = ImportLimits(max_files=1)
    start("too-many-files")
    panel.showImportDetails()
    dialog = task_dialog(window)
    button = dialog.findChild(QObject, action)
    popup = button.window()
    point = settled_point(button)
    QTest.mousePress(popup, Qt.LeftButton, Qt.NoModifier, point)
    assert button.property("pressed")
    finish()
    assert panel.importError
    accept = dialog.findChild(QObject, "importTaskClose")
    settled_point(accept)
    QTest.mouseRelease(popup, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(30)
    assert dialog.property("visible") and panel.importTaskOpen
    click(popup, accept)
    wait_until(lambda: not panel.importTaskOpen)


@pytest.mark.parametrize("action", ["importTaskRetry", "importTaskClose", "importTaskChoose"])
@pytest.mark.parametrize("keyboard", [False, True])
def test_blocked_drop_cannot_inherit_a_held_action(scene, tmp_path, monkeypatch, action, keyboard):
    window, app, warnings = scene
    panel = app.panelController
    previous = tmp_path / "unreadable.dcm"
    previous.write_bytes(b"not an image")
    assert panel.importUrls([QUrl.fromLocalFile(str(previous))])
    wait_until(lambda: panel.importError and not panel.scanning)
    dialog = task_dialog(window)
    incoming = make_series(tmp_path, 1).instances[0].path
    button = dialog.findChild(QObject, action)
    popup = button.window()
    point = settled_point(button)
    choices = []
    monkeypatch.setattr("voxplane.ui.controller.panel_controller.select_import_paths",
                        lambda *args: choices.append(True) or [])
    if keyboard:
        button.forceActiveFocus(Qt.TabFocusReason)
        QTest.keyPress(popup, Qt.Key_Space)
    else:
        QTest.mousePress(popup, Qt.LeftButton, Qt.NoModifier, point)
    assert button.property("pressed")
    with monkeypatch.context() as blocked:
        blocked.setattr(panel, "_import_blocker", lambda: "PACS transfer")
        assert not panel.importUrls([QUrl.fromLocalFile(str(incoming))])
    starts = []
    panel.scanningChanged.connect(lambda: starts.append(panel.scanning))
    if keyboard:
        QTest.keyRelease(popup, Qt.Key_Space)
    else:
        QTest.mouseRelease(popup, Qt.LeftButton, Qt.NoModifier, point)
    wait_until(lambda: not panel.scanning)
    assert panel.importTaskOpen and dialog.property("visible") and panel.statusMessage == "PACS transfer"
    assert not starts and not choices and not panel.hasSeries
    click(popup, dialog.findChild(QObject, "importTaskRetry"))
    wait_until(lambda: not panel.scanning and panel.hasSeries)
    assert panel.recentImagePaths.items == [str(incoming.resolve())]
    assert not warnings, warnings


@pytest.mark.parametrize("action", ["importTaskRetry", "importTaskChoose"])
def test_dismissing_import_cancels_an_unreleased_button(scene, tmp_path, monkeypatch, action):
    window, app, warnings = scene
    panel = app.panelController
    path = tmp_path / "unreadable.dcm"
    path.write_bytes(b"not an image")
    assert panel.importUrls([QUrl.fromLocalFile(str(path))])
    wait_until(lambda: panel.importError and not panel.scanning)
    dialog = task_dialog(window)
    button = dialog.findChild(QObject, action)
    popup = button.window()
    point = settled_point(button)
    calls = []
    monkeypatch.setattr("voxplane.ui.controller.panel_controller.select_import_paths",
                        lambda *args: calls.append("choose") or [])
    panel.scanningChanged.connect(lambda: calls.append("scan"))
    QTest.mousePress(popup, Qt.LeftButton, Qt.NoModifier, point)
    assert button.property("pressed")
    panel.closeImportTask()
    wait_until(lambda: not dialog.property("visible"))
    # A native popup can still deliver the release to the original grabber.
    QTest.mouseRelease(popup, Qt.LeftButton, Qt.NoModifier, point)
    wait_until(lambda: not panel.scanning)
    assert not calls and not panel.importTaskOpen
    assert not warnings, warnings


def _tab_to(window, target):
    for _ in range(20):
        if window.activeFocusItem() == target:
            return
        QTest.keyClick(window, Qt.Key_Tab)
    pytest.fail(f"Tab did not reach {target.objectName()}")


@pytest.mark.parametrize("compact", [False, True])
def test_keyboard_can_move_import_to_background(delayed_import, compact):
    window, panel, sidebar, start, finish = delayed_import
    hints = QGuiApplication.styleHints()
    previous = hints.tabFocusBehavior()
    hints.setTabFocusBehavior(Qt.TabFocusAllControls)
    try:
        sidebar.setProperty("collapsed", compact)
        start("keyboard")
        cancel = find(window, "compactSidebarImport" if compact else "sidebarOpenFolder")
        cancel.forceActiveFocus(Qt.TabFocusReason)
        show = find(window, "compactImportDetails" if compact else "sidebarImportSummary")
        _tab_to(window, show)
        QTest.keyClick(window, Qt.Key_Space)
        dialog = task_dialog(window)
        hide = dialog.findChild(QObject, "importTaskBackground")
        popup = hide.window()
        _tab_to(popup, hide)
        QTest.keyClick(popup, Qt.Key_Space)
        wait_until(lambda: not panel.importTaskOpen and not dialog.property("visible"))
        assert panel.scanning and not panel._scan_thread.isInterruptionRequested()
        finish()
        assert panel.hasSeries and not panel.importError
    finally:
        hints.setTabFocusBehavior(previous)
