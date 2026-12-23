import os

import pytest

from PySide6.QtCore import QObject, QMetaObject, Qt, QPointF
from PySide6.QtTest import QTest

from test_series_sidebar import sidebar_scene
from test_tag_qml import find, click
from test_dicom_tags import qt_app, wait_until


def test_skip_all_missing_sources_restores_settings_from_visible_button(sidebar_scene, tmp_path):
    window, app, records, warnings = sidebar_scene
    manager, workspace = app.workspaceDocumentController, app.workspaceController
    workspace.createTab(records[0].series_instance_uid, 'CT', '2d')
    wait_until(lambda: workspace.activeLoadState.status == 'ready')
    workspace.openSettings()
    path = tmp_path / 'missing-sources.voxworkspace'
    assert manager.save_to(path)
    wait_until(lambda: not manager.busy)
    assert not manager.isError, manager.message
    original = path.read_bytes()
    for record in records:
        for instance in record.instances:
            instance.path.unlink()
    assert manager.restore_from(path)
    wait_until(lambda: not manager.busy and manager.hasMissingSources)
    dialog = window.findChild(QObject, 'workspaceDocumentDialog')
    wait_until(lambda: dialog.property('visible'))
    skip = dialog.findChild(QObject, 'skipWorkspaceSources')
    assert skip.isEnabled() and skip.isVisible()
    click(skip.window(), skip)
    wait_until(lambda: not manager.busy and not manager.hasMissingSources)
    assert workspace.activeTabType == 'settings'
    assert len(workspace._tab_dict) == 1
    assert not app._series_catalog.snapshot()
    assert manager.dirty and not manager.path
    assert manager.isError and manager.message
    assert path.read_bytes() == original
    assert find(window, 'settingsPage').isVisible()
    QTest.qWait(80)
    assert window.grabWindow().save(str(tmp_path / 'skip-missing-restored-settings.png'))
    assert not warnings, warnings


@pytest.mark.parametrize("action", ["locate", "skip"])
def test_missing_source_button_protects_a_later_measurement(sidebar_scene, tmp_path, monkeypatch, action):
    from test_workspace_deferred_open import pending_target
    from test_workspace_dialog_layout import workspace_dialog
    from test_workspace_persistence import draw_length
    from voxplane.i18n.widgets import QMessageBox
    from voxplane.ui.dialogs import local_import_dialog

    window, app, records, warnings = sidebar_scene
    doc, ws = app.workspaceDocumentController, app.workspaceController
    doc._autosave.stop()
    ws.createTab(records[0].series_instance_uid, "CT", "2d")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    source = tmp_path / "current.voxworkspace"
    assert doc.save_to(source)
    wait_until(lambda: not doc.busy, timeout=15000)
    before = source.read_bytes()
    tab = ws.activeTab
    target, folder = pending_target(tmp_path)
    original = target.read_bytes()
    monkeypatch.setattr(local_import_dialog, "select_import_paths", lambda: [str(folder)])
    answers = [QMessageBox.Cancel, QMessageBox.Save]
    monkeypatch.setattr(QMessageBox, "question", lambda *args: answers.pop(0))
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy and doc.hasMissingSources, timeout=15000)
    dialog = window.findChild(QObject, "workspaceDocumentDialog")
    wait_until(lambda: dialog.property("visible"))
    QMetaObject.invokeMethod(dialog, "close")
    wait_until(lambda: not dialog.property("visible"))
    mark = draw_length(ws.activeViewport)
    wait_until(lambda: doc.dirty)
    dialog, native = workspace_dialog(window)
    button = dialog.findChild(QObject, action + "WorkspaceSources")
    wait_until(lambda: native.isVisible() and button.isVisible() and button.isEnabled())
    click(native, button)
    wait_until(lambda: len(answers) == 1 and not doc.busy)
    assert dialog.property("visible") and button.isEnabled() and doc.hasMissingSources
    assert source.read_bytes() == before and ws.activeTab is tab and doc.dirty
    assert mark in ws.activeViewport._measure_controller._measurements
    click(native, button)
    wait_until(lambda: not answers and not doc.busy, timeout=15000)
    assert not doc.hasMissingSources and ws.activeTab is not tab
    assert source.read_bytes() != before and target.read_bytes() == original
    assert doc.restore_from(source)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert not doc.isError and mark in ws.activeViewport._measure_controller._measurements
    assert not warnings, warnings


@pytest.mark.parametrize("kind", [
    "2d", "mpr",
    pytest.param("3d", marks=pytest.mark.skipif(
        os.environ.get("VOXPLANE_NATIVE_QA") != "1", reason="Requires native desktop OpenGL")),
])
def test_restore_keeps_loaded_page_when_finalizing_main_window(sidebar_scene, tmp_path, kind, monkeypatch):
    window, app, records, warnings = sidebar_scene
    document, registry = app.workspaceDocumentController, app.workspaceController
    session = app.windowManager.mainWorkspace
    registry.createTab(records[0].series_instance_uid, "CT", kind)
    wait_until(lambda: registry.activeLoadState.status == "ready")
    if kind == "2d":
        view = registry.activeViewport
        target = (view.sliceIndex + 1) % 3
        view.setSliceIndex(target)
        wait_until(lambda: view._frame_meta.slice_index == target and not view.render_pending)
    path = tmp_path / "single-view.voxworkspace"
    assert document.save_to(path)
    wait_until(lambda: not document.busy)
    assert not document.isError, document.message
    assert document.newWorkspace()
    assert not session.activeTabId
    QTest.qWait(40)

    # A spurious empty selection destroys the QML Loader and its native child
    # even if the same tab is immediately reselected in the same event loop.
    selections = []
    pages = []
    focus_requests = []
    monkeypatch.setattr(window, "raise_", lambda: focus_requests.append("raise"))
    monkeypatch.setattr(window, "requestActivate", lambda: focus_requests.append("activate"))
    loader = window.findChild(QObject, "workspaceLoader")
    assert loader is not None

    # Opening the source and applying the saved slice are two reads. The
    # default image must never appear between them, even for one frame.
    cover = window.findChild(QObject, "workspaceLoadingState")
    exposure = []

    def cover_changed():
        if session.activeTab and not cover.isVisible():
            if kind == "2d":
                exposure.append(getattr(registry.activeViewport._frame_meta, "slice_index", None))
            else:
                exposure.append(session.activeLoadState.status)

    def selection_changed():
        selections.append(session.activeTabType)

    def page_changed():
        pages.append(bool(loader.property("item")))

    session.activeTabChanged.connect(selection_changed)
    loader.itemChanged.connect(page_changed)
    cover.visibleChanged.connect(cover_changed)
    try:
        assert document.restore_from(path)
        wait_until(lambda: not document.busy, timeout=20000)
        assert not document.isError, document.message
        wait_until(lambda: session.activeTabType == kind and loader.property("item") is not None)
        QTest.qWait(60)
        assert session.activeTab is registry.activeTab and session.activeLoadState.status == "ready"
        assert selections == [kind]
        assert pages == [True]
        assert exposure == ([target] if kind == "2d" else ["ready"])
        assert not focus_requests
        assert not warnings, warnings
    finally:
        session.activeTabChanged.disconnect(selection_changed)
        loader.itemChanged.disconnect(page_changed)
        cover.visibleChanged.disconnect(cover_changed)


def test_restore_mounts_only_selected_page_and_keeps_background_views(sidebar_scene, tmp_path):
    from test_workspace_persistence import draw_length

    window, app, records, warnings = sidebar_scene
    document, registry = app.workspaceDocumentController, app.workspaceController
    uid = records[0].series_instance_uid
    registry.createTab(uid, "CT", "2d")
    wait_until(lambda: registry.activeLoadState.status == "ready")
    first = registry.activeTabId
    view = registry.activeViewport
    view.setSliceIndex(2)
    wait_until(lambda: view._frame_meta.slice_index == 2 and not view.render_pending)
    draw_length(view)
    registry.createTab(uid, "MPR", "mpr")
    wait_until(lambda: registry.activeLoadState.status == "ready")
    registry.createTab(uid, "Other", "2d", new_session=True)
    wait_until(lambda: registry.activeLoadState.status == "ready")
    registry.activeViewport.setSliceIndex(1)
    wait_until(lambda: registry.activeViewport._frame_meta.slice_index == 1)
    registry.activateTabId(first)
    path = tmp_path / "multiple.voxworkspace"
    assert document.save_to(path)
    wait_until(lambda: not document.busy)
    assert not document.isError, document.message
    assert document.newWorkspace()
    loader = window.findChild(QObject, "workspaceLoader")
    wait_until(lambda: loader.property("item") is None)
    mounted = []

    def observe():
        if loader.property("item") is not None:
            mounted.append(loader.property("loadedTab").tab_config.tab_id)

    loader.itemChanged.connect(observe)
    try:
        assert document.restore_from(path)
        wait_until(lambda: not document.busy, timeout=10000)
        assert not document.isError, document.message
        wait_until(lambda: loader.property("item") is not None)
        first, mpr, last = registry._tab_dict
        assert mounted == [first] and registry.activeTabId == first
        assert find(window, "sliceJumpButton").property("text") == "3"
        assert len(registry.activeViewport._measure_controller._measurements) == 1
        registry.activateTabId(mpr)
        wait_until(lambda: loader.property("item") is not None and loader.property("loadedTab") is registry.activeTab)
        assert len(registry.activeTab.viewports_by_id) == 3
        assert registry.activeLoadState.status == "ready"
        registry.activateTabId(last)
        wait_until(lambda: loader.property("item") is not None and loader.property("loadedTab") is registry.activeTab)
        assert find(window, "sliceJumpButton").property("text") == "2"
        assert registry.activeViewport._frame_meta.slice_index == 1
        assert mounted == [first, mpr, last]
        assert not warnings, warnings
    finally:
        loader.itemChanged.disconnect(observe)


def test_restore_respects_minimization_but_explicit_show_still_works(sidebar_scene, tmp_path, monkeypatch):
    from PySide6.QtGui import QWindow

    window, app, records, warnings = sidebar_scene
    document, registry = app.workspaceDocumentController, app.workspaceController
    registry.createTab(records[0].series_instance_uid, "CT", "2d")
    wait_until(lambda: registry.activeLoadState.status == "ready")
    first = registry.activeTabId
    registry.openSettings()
    registry.activateTabId(first)
    path = tmp_path / "two-tabs.voxworkspace"
    assert document.save_to(path)
    wait_until(lambda: not document.busy)
    assert not document.isError, document.message
    assert document.newWorkspace()

    calls = []
    monkeypatch.setattr(window, "visibility", lambda: QWindow.Minimized)
    for method in ("raise_", "requestActivate", "showNormal"):
        monkeypatch.setattr(window, method, lambda key=method: calls.append(key))
    assert document.restore_from(path)
    wait_until(lambda: not document.busy)
    assert not document.isError, document.message
    session = app.windowManager.mainWorkspace
    assert session.activeTabId == first and len(session.tabs) == 2
    assert session.activeTab is registry.activeTab
    assert not calls
    app.windowManager.showMainWindow()
    assert calls == ["showNormal", "raise_", "requestActivate"]
    assert not warnings, warnings


def test_workspace_menu_compact_footer_and_restored_width(sidebar_scene, tmp_path):
    window, app, records, warnings = sidebar_scene
    sidebar = find(window, 'sidebarContainer')
    sidebar.setProperty('expandedWidth', 230)
    sidebar.setProperty('collapsed', True)
    entry = find(window, 'sidebarWorkspace')
    assert entry.parentItem().property('iconName') == 'workspace'
    click(window, entry)
    dialog = window.findChild(QObject, 'workspaceDocumentDialog')
    wait_until(lambda: dialog.property('visible'))
    assert dialog.property('height') <= window.height() - 24
    assert dialog.property('width') <= window.width() - 24
    QMetaObject.invokeMethod(dialog, 'close')
    manager = app.workspaceDocumentController
    path = tmp_path / 'layout.voxworkspace'
    manager.save_to(path); wait_until(lambda: not manager.busy)
    sidebar.setProperty('expandedWidth', 300)
    sidebar.setProperty('collapsed', False)
    manager.restore_from(path); wait_until(lambda: not manager.busy)
    assert not manager.isError, manager.message
    assert sidebar.property('expandedWidth') == 230
    assert sidebar.property('collapsed')
    assert not manager.dirty
    assert not warnings, warnings


@pytest.mark.parametrize('locale', ['zh-CN', 'en-US', 'pt-BR'])
def test_export_help_long_result_link_and_measurement_instructions(sidebar_scene, tmp_path, monkeypatch, locale):
    from test_workspace_persistence import draw_length
    window, app, records, warnings = sidebar_scene
    app.languageController.selectLanguage(locale)
    window.resize(1000, 760)
    app.settingsController.setValue('layout', 'rightPanelWidth', 220)
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, '2D', '2d')
    wait_until(lambda: ws.activeLoadState.status == 'ready')
    tab = ws.activeTab
    draw_length(tab.activeViewport)
    tab.toolController.activateTool('export')
    report = app.exportController.measurementReport
    path = tmp_path / ('中文测量结果 &' * 12 + '.csv')
    assert report.export_to(path)
    # Wait for the background file commit separately from the UI response.
    wait_until(lambda: not report.busy, timeout=15000)
    assert not report.isError, report.message
    assert report.resultPath == str(path) and path.stat().st_size > 0
    link = find(window, 'measurementReportResultPath')
    flick = find(window, 'toolDetailFlickable')

    # A link becomes visible before ColumnLayout places it and the panel scrolls.
    # Require the entire row to stay inside the clip throughout the real click.
    def revealed():
        return (link.isVisible() and link.height() > 0 and link.width() > 0
                and 0 <= link.mapToItem(flick, QPointF()).y() <= flick.height() - link.height()
                and link.property('contentItem').property('truncated'))

    wait_until(revealed)
    panel_width = find(window, 'rightPanel').width()
    assert panel_width == 240
    assert link.property('text') == str(path)
    assert link.property('contentItem').property('truncated')
    calls = []
    monkeypatch.setattr('voxplane.ui.controller.measurement_report_controller.reveal_path', lambda path: calls.append(path) or True)
    click(window, link, ready=revealed)
    assert calls == [str(path)]
    assert window.grabWindow().save(str(tmp_path / 'export-help-links.png'))
    # Revealing a result may scroll the panel down; the manual entry is now in its header.
    flick.setProperty('contentY', 0)
    click(window, find(window, 'exportManualLink'))
    wait_until(lambda: ws.activeTabType == 'manual')
    assert ws.manualController.chapterId == 'export'
    ws.activateTabId(tab.tab_config.tab_id)
    wait_until(lambda: ws.activeTab is tab)
    assert report.resultPath == str(path)
    assert len(tab.activeViewport._measure_controller._measurements) == 1
    tab.toolController.activateTool('measure')
    wait_until(lambda: find(window, 'measurementResultsToggle').isVisible())
    QTest.qWait(80)
    listing = find(window, 'measurementResultsToggle')
    assert listing.width() <= panel_width
    assert len(tab.measurementResults.items) == 1
    assert window.grabWindow().save(str(tmp_path / 'measurement-list.png'))
    assert not warnings, warnings


def test_workspace_menu_stays_inside_small_window_with_recovery(sidebar_scene, tmp_path):
    window, app, _, warnings = sidebar_scene
    manager = app.workspaceDocumentController
    manager._recovery_path = tmp_path / 'recovery.voxworkspace'
    manager._recovery_path.write_text('test recovery')
    manager._autosave_enabled = manager._previous_recovery = True
    manager.changed.emit()
    window.setWidth(1000); window.setHeight(600)
    click(window, find(window, 'sidebarWorkspace'))
    dialog = window.findChild(QObject, 'workspaceDocumentDialog')
    wait_until(lambda: dialog.property('visible'))
    assert dialog.property('height') <= 576
    assert dialog.property('y') >= 0
    assert not warnings, warnings


def test_report_controls_and_single_view_layout_binding(sidebar_scene, tmp_path):
    from test_tag_qml import descendants
    window, app, records, warnings = sidebar_scene
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, 'MPR', 'mpr')
    wait_until(lambda: ws.activeLoadState.status == 'ready')
    tab = ws.activeTab
    tab.focusSingleViewport(tab.activeViewport.viewportId)
    def layout():
        return next((i for i in descendants(window.contentItem()) if i.property('layoutMode') is not None and i.isVisible()), None)
    wait_until(lambda: layout() is not None and layout().property('singleViewMode'))
    ws.openSettings()
    ws.activateTabId(tab.tab_config.tab_id)
    wait_until(lambda: layout() is not None and layout().property('singleViewMode'))
    window.setWidth(1280)
    app.settingsController.setValue('layout', 'rightPanelWidth', 220)
    QTest.qWait(80)
    tab.toolController.activateTool('export')
    csv, pdf = find(window, 'exportMeasurementCsv'), find(window, 'exportMeasurementPdf')
    wait_until(lambda: csv.isVisible() and pdf.isVisible())
    QTest.qWait(150)
    assert csv.width() > 50 and pdf.width() > 50
    assert csv.mapToScene(QPointF(0, csv.height())).y() <= pdf.mapToScene(QPointF()).y()
    assert csv.width() == pdf.width()
    assert csv.mapToScene(QPointF(csv.width(), 0)).x() <= window.width()
    assert find(window, 'viewportExportAnonymous').property('checked')
    assert window.grabWindow().save(str(tmp_path / 'workspace-export-panel.png'))
    assert not warnings, warnings


@pytest.mark.parametrize("action", ["button", "escape"])
def test_cancel_slow_restore_without_losing_current_view(sidebar_scene, tmp_path, monkeypatch, action):
    from threading import Event
    from PySide6.QtGui import QGuiApplication
    import voxplane.ui.controller.workspace_document_controller as module

    window, app, records, warnings = sidebar_scene
    manager, workspace = app.workspaceDocumentController, app.workspaceController
    workspace.createTab(records[0].series_instance_uid, "CT", "2d")
    wait_until(lambda: workspace.activeLoadState.status == "ready")
    original = workspace.activeTab
    workspace.createTab(records[1].series_instance_uid, "CT", "2d")
    wait_until(lambda: workspace.activeLoadState.status == "ready")
    workspace.activateTabId(original.tab_config.tab_id)
    path = tmp_path / "saved.voxworkspace"
    assert manager.save_to(path)
    wait_until(lambda: not manager.busy, timeout=15000)
    assert not manager.isError, manager.message
    assert path.stat().st_size > 0
    original.activeViewport.setZoom(2)
    if action == "escape":
        if QGuiApplication.platformName() != "offscreen" and os.environ.get("VOXPLANE_NATIVE_QA") != "1":
            pytest.skip("Escape needs a focused test window")
        window.requestActivate()
        wait_until(lambda: window.isActive() and QGuiApplication.focusWindow() is window)
    release = Event()
    entered = Event()
    read = module.load_referenced_series

    def delay(*args, **kwargs):
        entered.set()
        assert release.wait(12)
        return read(*args, **kwargs)

    monkeypatch.setattr(module, "load_referenced_series", delay)
    try:
        assert manager.restore_from(path)
        assert entered.wait(3)
        wait_until(lambda: window.findChild(QObject, "cancelActiveWorkspaceRestore") is not None)
        button = window.findChild(QObject, "cancelActiveWorkspaceRestore")
        assert button is not None and button.isVisible() and button.isEnabled()
        status = window.findChild(QObject, "activeWorkspaceRestoreMessage")
        assert status.isVisible() and status.property("text") == manager.message
        assert window.grabWindow().save(str(tmp_path / "workspace-progress.png"))
        if action == "button":
            click(window, button)
        else:
            from PySide6.QtGui import QKeySequence
            assert QGuiApplication.focusWindow() is window
            for action_id in ("nextTab", "previousTab"):
                QTest.keySequence(window, QKeySequence(app.shortcutController.fixedSequence(action_id)))
                assert workspace.activeTab is original
            assert QGuiApplication.focusWindow() is window
            QTest.keyClick(window, Qt.Key_Escape)
        wait_until(manager._cancel.is_set)
        assert not button.isEnabled() and "取消" in status.property("text")
    finally:
        release.set()
    wait_until(lambda: not manager.busy)
    assert not manager.restoring and manager.isError and manager.dirty
    assert "取消" in manager.message
    assert workspace.activeTab is original and original.activeViewport.zoom == 2
    assert not warnings, warnings


@pytest.mark.parametrize('outcome', ['invalid', 'cancelled'])
def test_aborted_workspace_open_shows_reason_and_keeps_image(sidebar_scene, tmp_path, outcome):
    from voxplane.core.workspace_document import read_document
    from voxplane.core.workspace_state import dumps
    window, app, records, warnings = sidebar_scene
    manager, workspace = app.workspaceDocumentController, app.workspaceController
    workspace.createTab(records[0].series_instance_uid, 'CT', '2d')
    wait_until(lambda: workspace.activeLoadState.status == 'ready')
    original = workspace.activeTab
    path = tmp_path / 'saved.voxworkspace'
    assert manager.save_to(path)
    wait_until(lambda: not manager.busy)
    assert not manager.isError, manager.message
    original.activeViewport.setZoom(2)
    if outcome == 'invalid':
        document = read_document(path)
        document['activeTab'] = []
        path.write_bytes(dumps(document))
    assert manager.restore_from(path)
    if outcome == 'cancelled':
        manager._executor.submit(lambda: None).result(timeout=10)
        manager.cancel()
    wait_until(lambda: not manager.busy)
    assert workspace.activeTab is original and original.activeViewport.zoom == 2
    assert not manager.restoring and manager.dirty
    dialog = window.findChild(QObject, 'workspaceDocumentDialog')
    wait_until(lambda: dialog.property('visible'))
    message = dialog.findChild(QObject, 'workspaceDocumentMessage')
    assert message.isVisible()
    assert ('页签编号' if outcome == 'invalid' else '取消') in message.property('text')
    assert dialog.findChild(QObject, 'saveWorkspaceAs').isEnabled()
    QTest.qWait(80)
    assert window.grabWindow().save(str(tmp_path / f'workspace-{outcome}.png'))
    assert message.window().grabWindow().save(str(tmp_path / f'workspace-{outcome}-message.png'))
    assert not warnings, warnings


@pytest.mark.parametrize("problem", ["wrong_folder", "different_document"])
def test_failed_source_retry_returns_to_visible_controls(sidebar_scene, tmp_path, monkeypatch, problem):
    from test_workspace_deferred_open import pending_target
    from voxplane.ui.dialogs import local_import_dialog

    window, app, records, warnings = sidebar_scene
    doc, ws = app.workspaceDocumentController, app.workspaceController
    ws.createTab(records[0].series_instance_uid, "CT", "2d")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    current = ws.activeTab
    target, relocated = pending_target(tmp_path)
    empty = tmp_path / "empty"
    empty.mkdir()
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy and doc.hasMissingSources, timeout=15000)
    dialog = window.findChild(QObject, "workspaceDocumentDialog")
    wait_until(lambda: dialog.property("visible"))
    locate = dialog.findChild(QObject, "locateWorkspaceSources")
    wait_until(lambda: locate.isVisible() and locate.isEnabled())
    selected = []

    def choose():
        selected.append(True)
        return [str(empty)]

    if problem == "different_document":
        target.write_bytes(b"[]")
    monkeypatch.setattr(local_import_dialog, "select_import_paths", choose)
    click(locate.window(), locate)
    wait_until(lambda: selected and not doc.busy, timeout=15000)
    assert doc.isError and not doc.restoring and ws.activeTab is current
    message = dialog.findChild(QObject, "workspaceDocumentMessage")
    wait_until(lambda: dialog.property("visible") and message.isVisible() and message.window().isVisible())
    assert message.property("text") == doc.message
    assert not message.window().grabWindow().isNull()
    if problem == "different_document":
        assert doc._message.key == "workspace.open.changed"
        assert dialog.findChild(QObject, "openWorkspace").isEnabled()
    else:
        assert locate.isEnabled() and locate.isVisible()
        monkeypatch.setattr(local_import_dialog, "select_import_paths", lambda: [str(relocated)])
        click(locate.window(), locate)
        wait_until(lambda: not doc.busy and not doc.hasMissingSources, timeout=15000)
        assert not doc.isError and ws.activeTab is not current and not dialog.property("visible")
    assert not warnings, warnings
