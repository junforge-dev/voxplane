import pytest
from PySide6.QtCore import QObject, QPointF
from PySide6.QtTest import QTest
from test_dicom_tags import qt_app, wait_until
from test_pacs_qml import scene
from test_tag_qml import find, click


def test_home_first_use_and_direct_actions(scene, monkeypatch):
    window, app, warnings = scene
    home = find(window, 'workspaceEmptyState')
    assert home.isVisible()
    assert find(window, 'homeOpenImport').isVisible()
    assert find(window, 'homeQuickStart').isVisible()
    assert find(window, 'homeOpenWorkspace').isVisible()
    assert not window.findChild(QObject, 'homeRecentSection').property('visible')
    calls = []
    monkeypatch.setattr('voxplane.ui.controller.workspace_document_controller.QFileDialog.getOpenFileName',
                        lambda *args: calls.append(args) or ('', ''))
    click(window, find(window, 'homeOpenWorkspace'))
    assert len(calls) == 1
    click(window, find(window, 'homeQuickStart'))
    wait_until(lambda: app.workspaceController.activeTabType == 'manual')
    assert app.workspaceController.manualController.chapterId == 'quick-start'
    assert not warnings, warnings


@pytest.mark.parametrize('locale', ['zh-CN', 'en-US'])
@pytest.mark.parametrize('theme', ['dark', 'graphite', 'light'])
def test_home_recent_layout_and_open(scene, tmp_path, locale, theme):
    window, app, warnings = scene
    app.languageController.selectLanguage(locale)
    app.settingsController.setValue('appearance', 'theme', theme)
    window.resize(1000, 700)
    doc = app.workspaceDocumentController
    for i in range(5):
        assert doc.save_to(tmp_path / (f'{i}-' + 'A long workspace name ' * 5 + '.voxworkspace'))
        wait_until(lambda: not doc.busy)
    wait_until(lambda: find(window, 'homeRecentSection').isVisible())
    QTest.qWait(80)
    home = find(window, 'workspaceEmptyState')
    row = find(window, 'homeRecentOpen-0')
    assert row.width() > 100
    pos = row.mapToItem(home, QPointF(0, 0))
    assert pos.x() >= 0 and pos.x() + row.width() <= home.width() + 1
    assert find(window, 'homeRecentName-0').property('truncated')
    chosen = doc.recentWorkspaces[0]['path']
    click(window, row)
    wait_until(lambda: not doc.busy)
    assert doc.path == chosen and not doc.isError
    click(window, find(window, 'homeRecentRemove-0'))
    assert len(doc.recentWorkspaces) == 4
    assert not warnings, warnings


@pytest.mark.parametrize('locale', ['en-US', 'zh-CN', 'pt-BR'])
def test_home_failed_removal_shows_retryable_row(scene, tmp_path, monkeypatch, locale):
    from voxplane.infrastructure import recent_workspaces
    from voxplane.i18n import localize, message

    window, app, warnings = scene
    app.languageController.selectLanguage(locale)
    doc = app.workspaceDocumentController
    doc._recent.path = tmp_path / 'recent-workspaces.json'
    selected = tmp_path / 'retain-until-committed.voxworkspace'
    selected.write_bytes(b'original')
    doc._remember_recent(selected)
    (tmp_path / 'other.voxworkspace').touch()
    doc._remember_recent(tmp_path / 'other.voxworkspace')
    original = doc.recentWorkspaces

    def deny(*args):
        raise PermissionError('test-only directory')

    with monkeypatch.context() as m:
        m.setattr(recent_workspaces, 'atomic_write', deny)
        click(window, find(window, 'homeRecentRemove-1'))
        assert doc.recentWorkspaces == original
        note = find(window, 'homeRecentInfo-1')
        assert note.property('text') == localize(message('privacy.clearFailed'))
        assert note.property('contentHeight') <= note.height() + 1
        assert find(window, 'homeRecentInfo-0').property('text') != note.property('text')
        assert not doc.path and not doc.busy
    click(window, find(window, 'homeRecentRemove-1'))
    assert doc.recentWorkspaces == original[:1]
    assert recent_workspaces.RecentWorkspaces(doc._recent.path).items == original[:1]
    assert selected.read_bytes() == b'original'
    assert not warnings, warnings


def test_home_can_cancel_checking_an_unavailable_workspace(scene, tmp_path, monkeypatch):
    from pathlib import Path
    from threading import Event, current_thread

    window, app, warnings = scene
    doc = app.workspaceDocumentController
    path = tmp_path / 'offline.voxworkspace'
    doc._remember_recent(path)
    main, real = current_thread(), Path.is_file
    started, release, finished = Event(), Event(), Event()
    opened = []

    def hold(candidate):
        if candidate != path:
            return real(candidate)
        started.set()
        if current_thread() is not main:
            release.wait(8)
        finished.set()
        return True

    monkeypatch.setattr(Path, 'is_file', hold)
    monkeypatch.setattr(doc, 'restore_from', lambda selected: opened.append(selected))
    try:
        click(window, find(window, 'homeRecentOpen-0'))
        wait_until(started.is_set)
        cancel = find(window, 'cancelActiveWorkspaceRestore')
        assert doc.busy and doc.restoring and cancel.isEnabled() and not finished.is_set()
        click(window, cancel)
        wait_until(lambda: not doc.busy)
        assert not doc.restoring and not finished.is_set()
    finally:
        release.set()
    wait_until(finished.is_set)
    QTest.qWait(100)
    assert not opened and not doc.path and not warnings


def test_imported_home_opens_selected_series_and_keeps_import_separate(scene, tmp_path, monkeypatch):
    from test_series_sidebar import phantom_series
    from voxplane.model import DicomFolderScanSnapshot
    window, app, warnings = scene
    record = phantom_series(tmp_path, 1, 'HOME', '1.2.3.1', '20261014')
    snapshot = DicomFolderScanSnapshot(tmp_path, 3, 3, 0, [record])
    app.panelController.update_series_session(snapshot)
    app.panelController._update_series_record(snapshot)
    primary = find(window, 'homeOpenSelected')
    assert not primary.isEnabled()
    assert find(window, 'homeContinueImport').isEnabled()
    click(window, find(window, 'series-' + record.series_instance_uid))
    assert primary.isEnabled()
    monkeypatch.setattr(app.panelController, 'openImportDialog',
                        lambda: pytest.fail('Opening selected images must not invoke import'))
    click(window, primary)
    wait_until(lambda: app.workspaceController.activeViewport is not None
               and app.workspaceController.activeViewport.loadState == 'ready')
    assert app.workspaceController.activeViewport.viewport_config.series_uid == record.series_instance_uid
    assert not warnings, warnings


def test_imported_home_scanning_action_is_explicit_cancel(scene, tmp_path, monkeypatch):
    from test_series_sidebar import phantom_series
    from voxplane.model import DicomFolderScanSnapshot
    window, app, warnings = scene
    app.languageController.selectLanguage('zh-CN')
    panel = app.panelController
    record = phantom_series(tmp_path, 1, 'HOME', '1.2.3.1', '20261014')
    snapshot = DicomFolderScanSnapshot(tmp_path, 3, 3, 0, [record])
    panel.update_series_session(snapshot)
    panel._update_series_record(snapshot)
    button = find(window, 'homeContinueImport')
    assert button.property('text') == '继续导入'
    calls = []
    monkeypatch.setattr(panel, 'cancelImport', lambda: calls.append('cancel'))
    panel._scanning = True
    panel.scanningChanged.emit()
    assert button.property('text') == '取消导入'
    click(window, button)
    assert calls == ['cancel']
    panel._scanning = False
    panel.scanningChanged.emit()
    assert button.property('text') == '继续导入'
    assert not warnings, warnings
