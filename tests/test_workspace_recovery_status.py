"""Automatic recovery state reflects persisted data, settings, and in-flight edits."""
from pathlib import Path
import subprocess
import sys
from threading import Event

import pytest
from PySide6.QtCore import QLockFile, QObject, QPointF, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtTest import QTest
from shiboken6 import delete

from voxplane.ui.app_controller import AppController
from voxplane.ui.dicom_image_provider import DicomImageProvider
from voxplane.ui.controller.settings_controller import SettingsController
from voxplane.core.workspace_document import read_document
from voxplane.model import DicomFolderScanSnapshot
from test_dicom_tags import qt_app, wait_until
from test_series_sidebar import sidebar_scene
from test_tag_qml import find, click
from test_workspace_persistence import populated_app, draw_length


def test_save_as_cannot_turn_the_recovery_copy_into_a_temporary_manual_save(qt_app, tmp_path, monkeypatch):
    app, _ = populated_app(tmp_path, settings_path=tmp_path / 'display.json')
    doc = app.workspaceDocumentController
    path = Path(doc.recoveryPath)
    try:
        assert doc.save_to(path, recovery=True)
        wait_until(lambda: not doc.busy)
        previous = path.read_bytes()
        doc.mark_dirty()
        monkeypatch.setattr('voxplane.ui.controller.workspace_document_controller.QFileDialog.getSaveFileName',
                            lambda *args: (str(path.with_suffix('')), ''))
        monkeypatch.setattr('voxplane.ui.controller.workspace_document_controller.QMessageBox.exec',
                            lambda box: pytest.fail("must not offer to overwrite the reserved recovery copy"))
        assert not doc.saveAs()
        assert not doc.busy and doc.dirty and doc.isError and not doc.path
        assert path.read_bytes() == previous
        target = tmp_path / 'other' / path.name
        assert doc.save_to(target)
        wait_until(lambda: not doc.busy)
        assert not doc.isError and not doc.dirty
    finally:
        app.shutdown()
    assert read_document(target)['tabs']


def test_recovery_reserved_even_with_another_spelling_of_the_same_directory(qt_app, tmp_path):
    profile = tmp_path / 'Profile'
    profile.mkdir()
    alias = tmp_path / 'profile'
    if not alias.exists():
        try:
            alias.symlink_to(profile, target_is_directory=True)
        except OSError:
            pytest.skip("Filesystem does not support directory aliases")
    assert alias.samefile(profile)
    app, _ = populated_app(tmp_path, settings_path=profile / 'display.json')
    doc = app.workspaceDocumentController
    try:
        target = alias / Path(doc.recoveryPath).name
        assert not doc.save_to(target)
        assert doc.isError and not doc.busy and not target.exists()
    finally:
        app.shutdown()


def test_live_recovery_is_not_a_crash_and_second_viewer_can_retry(qt_app, tmp_path):
    config = tmp_path / 'display.json'
    first, _ = populated_app(tmp_path, settings_path=config)
    owner = first.workspaceDocumentController
    path = Path(owner.recoveryPath)
    second = None
    try:
        assert owner.save_to(path, recovery=True)
        wait_until(lambda: not owner.busy)
        previous = path.read_bytes()
        other = tmp_path / 'other'
        other.mkdir()
        second, _ = populated_app(other, settings_path=config)
        doc = second.workspaceDocumentController
        assert not doc.recoveryAvailable
        assert not doc.restore_from(path)
        doc.discardRecovery()
        doc.mark_dirty()
        doc._save_recovery()
        wait_until(lambda: not doc.busy)
        assert doc.recoveryState == 'error' and path.read_bytes() == previous
        manual = tmp_path / 'permanent.voxworkspace'
        assert doc.save_to(manual)
        wait_until(lambda: not doc.busy)
        assert not doc.isError and read_document(manual)['tabs']
        first.shutdown()
        assert not path.exists()
        doc._save_recovery()
        wait_until(lambda: not doc.busy)
        assert doc.recoveryState == 'saved' and read_document(path)['tabs']
    finally:
        first.shutdown()
        if second:
            second.shutdown()
    assert not path.exists()


def test_read_only_recovery_can_still_be_opened_and_saved_elsewhere(qt_app, tmp_path, monkeypatch):
    from shutil import copytree
    fixture = Path(__file__).parent / 'fixtures/upgrades/v2.5.0'
    copytree(fixture / 'images', tmp_path / 'images')
    path = tmp_path / 'workspace-recovery.voxworkspace'
    original = (fixture / 'workspace.voxworkspace').read_bytes()
    path.write_bytes(original)
    app = AppController(DicomImageProvider(), settings_path=tmp_path / 'display.json')
    doc = app.workspaceDocumentController
    try:
        monkeypatch.setattr(doc._recovery_owner, 'tryLock', lambda *_: False)
        monkeypatch.setattr(doc._recovery_owner, 'error', lambda: QLockFile.PermissionError)
        assert doc.restore_from(path)
        wait_until(lambda: not doc.busy)
        assert not doc.isError and doc.hasContent and not doc.path
        target = tmp_path / 'elsewhere' / 'recovered.voxworkspace'
        assert doc.save_to(target)
        wait_until(lambda: not doc.busy)
        assert not doc.isError and len(read_document(target)['tabs']) == 2
    finally:
        app.shutdown()
    assert path.read_bytes() == original


def test_ended_process_does_not_hide_real_crash_recovery(qt_app, tmp_path):
    path = tmp_path / 'workspace-recovery.voxworkspace'
    path.write_bytes(b'previous session')
    # Bypass normal shutdown, leaving the same lock a force-quit would leave.
    subprocess.run([sys.executable, '-c', '''
from PySide6.QtCore import QLockFile
import os, sys
lock = QLockFile(sys.argv[1])
lock.setStaleLockTime(0)
assert lock.tryLock(0)
os._exit(0)
''', str(path) + '.owner.lock'], check=True, timeout=20)
    app = AppController(DicomImageProvider(), settings_path=tmp_path / 'display.json')
    try:
        doc = app.workspaceDocumentController
        assert doc.recoveryAvailable
        doc.discardRecovery()
        assert not doc.isError and not path.exists()
    finally:
        app.shutdown()
    assert not Path(str(path) + '.owner.lock').exists()


def test_locked_recovery_is_preserved_and_autosave_retries(qt_app, tmp_path):
    app, _ = populated_app(tmp_path, settings_path=tmp_path / 'display.json')
    doc = app.workspaceDocumentController
    path = Path(doc.recoveryPath)
    lock = QLockFile(str(path) + ".lock")
    try:
        assert doc.save_to(path, recovery=True)
        wait_until(lambda: not doc.busy)
        backup = path.read_bytes()
        assert lock.tryLock(0)
        doc.mark_dirty()
        doc._save_recovery()
        wait_until(lambda: not doc.busy)
        assert doc.isError and doc.recoveryState == "error"
        assert path.read_bytes() == backup
        lock.unlock()
        doc._save_recovery()
        wait_until(lambda: not doc.busy)
        assert not doc.isError and doc.recoveryState == "saved"
        assert read_document(path)["tabs"]
        assert lock.tryLock(0)
    finally:
        app.shutdown()
        lock.unlock()
    assert path.exists()


def test_shutdown_does_not_remove_a_recovery_written_after_cleanup(qt_app, tmp_path):
    app, _ = populated_app(tmp_path, settings_path=tmp_path / 'display.json')
    doc = app.workspaceDocumentController
    path = Path(doc.recoveryPath)
    try:
        assert doc.save_to(path, recovery=True)
        wait_until(lambda: not doc.busy)
        backup = path.read_bytes()
    finally:
        app.shutdown()
    assert not path.exists()
    # app.main connects shutdown to aboutToQuit and also calls it in finally.
    path.write_bytes(backup)
    app.shutdown()
    assert path.read_bytes() == backup


@pytest.mark.parametrize("action", ["quit", "autosave", "new"])
def test_do_not_delete_or_replace_a_newer_recovery_from_another_session(qt_app, tmp_path, action):
    app, _ = populated_app(tmp_path, settings_path=tmp_path / 'display.json')
    doc = app.workspaceDocumentController
    path = Path(doc.recoveryPath)
    try:
        assert doc.save_to(path, recovery=True)
        wait_until(lambda: not doc.busy)
        newer = tmp_path / 'other-session.voxworkspace'
        newer.write_bytes(b'newer recovery')
        newer.replace(path)
        if action == "new":
            assert doc._start_new_workspace()
            assert doc.recoveryAvailable
        elif action == "autosave":
            doc.mark_dirty()
            doc._save_recovery()
            wait_until(lambda: not doc.busy)
            assert doc.recoveryAvailable
    finally:
        app.shutdown()
    assert path.read_bytes() == b'newer recovery'


@pytest.mark.parametrize("stage", ["discard", "recover", "read", "apply", "skip", "locate"])
def test_stale_recovery_offer_never_consumes_a_replacement(qt_app, tmp_path, monkeypatch, stage):
    import json
    from shutil import copytree
    from voxplane.ui.controller import workspace_document_controller as controller

    fixture = Path(__file__).parent / 'fixtures/upgrades/v2.5.0'
    document = json.loads((fixture / 'workspace.voxworkspace').read_bytes())
    for source in document["series"][0]["sources"]:
        source["path"] = str(tmp_path / source["relative"])
    original = json.dumps(document).encode()
    path = tmp_path / 'workspace-recovery.voxworkspace'
    path.write_bytes(original)
    replacement = tmp_path / 'another.voxworkspace'
    newer = original.replace(b'2026-11-12T', b'2026-11-13T', 1)
    assert newer != original and len(newer) == len(original)
    replacement.write_bytes(newer)
    if stage not in ('skip', 'locate'):
        copytree(fixture / 'images', tmp_path / 'images')
    app = AppController(DicomImageProvider(), settings_path=tmp_path / 'display.json')
    doc = app.workspaceDocumentController
    try:
        assert doc.recoveryAvailable
        if stage in ('discard', 'recover'):
            replacement.replace(path)
        elif stage in ('read', 'apply'):
            name = 'read_document_version' if stage == 'read' else 'load_referenced_series'
            operation = getattr(controller, name)

            def replace_during_load(*args, **kwargs):
                result = operation(*args, **kwargs)
                replacement.replace(path)
                return result

            monkeypatch.setattr(controller, name, replace_during_load)
        if stage == 'discard':
            doc.discardRecovery()
        else:
            doc.recover()
            wait_until(lambda: not doc.busy)
        if stage in ('skip', 'locate'):
            assert doc.hasMissingSources, doc.message
            replacement.replace(path)
            if stage == 'skip':
                doc.skipMissing()
            else:
                copytree(fixture / 'images', tmp_path / 'images')
                monkeypatch.setattr('voxplane.ui.dialogs.local_import_dialog.select_import_paths',
                                    lambda: [str(tmp_path / 'images')])
                doc.locateMissing()
            wait_until(lambda: not doc.busy)
        assert path.is_file() and path.read_bytes() == newer
        assert doc.isError and doc.recoveryAvailable and not doc.hasMissingSources
        assert not doc.hasContent and not doc._recovery_owner.isLocked()
        assert not replacement.exists()
    finally:
        app.shutdown()
    assert path.read_bytes() == newer


def test_recovery_identity_error_preserves_open_work_and_releases_the_lock(qt_app, tmp_path, monkeypatch):
    from shutil import copytree
    from voxplane.ui.controller import workspace_document_controller as controller

    fixture = Path(__file__).parent / 'fixtures/upgrades/v2.5.0'
    copytree(fixture / 'images', tmp_path / 'images')
    path = tmp_path / 'workspace-recovery.voxworkspace'
    backup = (fixture / 'workspace.voxworkspace').read_bytes()
    path.write_bytes(backup)
    app, _ = populated_app(tmp_path, settings_path=tmp_path / 'display.json')
    doc = app.workspaceDocumentController
    try:
        tab = app.workspaceController.activeTab
        view = app.workspaceController.activeViewport
        mid = draw_length(view)
        begin = doc._begin_restore
        get_identity = controller._file_identity

        def denied(candidate):
            if candidate == path:
                raise PermissionError("temporarily unavailable")
            return get_identity(candidate)

        def fail_before_replacing_tabs():
            with monkeypatch.context() as patch:
                patch.setattr(controller, "_file_identity", denied)
                begin()

        monkeypatch.setattr(doc, "_begin_restore", fail_before_replacing_tabs)
        assert doc.restore_from(path)
        wait_until(lambda: not doc.busy)
        assert doc.isError and "temporarily unavailable" in doc.message
        assert doc.recoveryAvailable and not doc._recovery_owner.isLocked() and doc._pending is None
        assert app.workspaceController.activeTab is tab and mid in view._measure_controller._measurements
    finally:
        app.shutdown()
    assert path.read_bytes() == backup


def test_discard_failed_keeps_recovery_available(qt_app, tmp_path, monkeypatch):
    path = tmp_path / 'workspace-recovery.voxworkspace'
    path.write_bytes(b'previous workspace')
    app = AppController(DicomImageProvider(), settings_path=tmp_path / 'display.json')
    doc = app.workspaceDocumentController
    try:
        assert doc.recoveryAvailable
        unlink = Path.unlink
        def denied(candidate, **kwargs):
            if candidate == path:
                raise PermissionError('read-only recovery file')
            return unlink(candidate, **kwargs)
        monkeypatch.setattr(Path, 'unlink', denied)
        doc.discardRecovery()
        assert doc.recoveryAvailable and doc.isError and 'read-only' in doc.message
    finally:
        app.shutdown()
    assert path.read_bytes() == b'previous workspace'


@pytest.mark.parametrize('current_work', ['empty', 'utility-tabs', 'image'])
def test_restart_recovery_only_prompts_when_replacing_image_work(qt_app, tmp_path, monkeypatch, current_work):
    from voxplane.ui.controller.workspace_document_controller import QMessageBox
    config = tmp_path / 'display.json'
    original, record = populated_app(tmp_path, settings_path=config)
    manager = original.workspaceDocumentController
    path = Path(manager.recoveryPath)
    try:
        mid = draw_length(original.workspaceController.activeViewport)
        original.workspaceController.activeTab.historyController.capture()
        manager._save_recovery()
        wait_until(lambda: not manager.busy)
        backup = path.read_bytes()
    finally:
        original.shutdown()
    # A crash leaves this file on disk; recreate it after orderly test cleanup.
    path.write_bytes(backup)
    provider = DicomImageProvider()
    app = AppController(provider, settings_path=config)
    manager, ws = app.workspaceDocumentController, app.workspaceController
    manager._autosave.stop()
    engine, window, warnings = None, None, []
    try:
        manager.setSidebarLayout(250, False)  # Startup/layout signals also mark dirty.
        if current_work == 'utility-tabs':
            ws.openManual()
            ws.openSettings()
            ws.openPacs()
        elif current_work == 'image':
            snapshot = DicomFolderScanSnapshot(tmp_path, 3, 3, 0, [record])
            app.panelController.update_series_session(snapshot)
            app.panelController._update_series_record(snapshot)
            ws.createTab(record.series_instance_uid, 'Current CT', '2d')
            wait_until(lambda: ws.activeLoadState.status == 'ready')
        active = ws.activeTab
        prompts = []
        monkeypatch.setattr(QMessageBox, 'question', lambda *args: prompts.append(args) or QMessageBox.Cancel)
        assert manager.recoveryAvailable and manager.dirty
        if current_work == 'empty':
            # Exercise the actual startup dialog and its Recover button.
            from voxplane.ui.svg_icon_provider import SvgIconProvider
            app.settingsController.setValue('appearance', 'theme', 'light')
            engine = QQmlApplicationEngine()
            engine.addImageProvider('dicom', provider)
            engine.addImageProvider('navigation', SvgIconProvider())
            engine.rootContext().setContextProperty('appController', app)
            engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
            engine.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / 'src/voxplane/qml/Main.qml')))
            assert engine.rootObjects(), warnings
            window = engine.rootObjects()[0]
            wait_until(lambda: window.findChild(QObject, 'workspaceDocumentDialog') is not None)
            dialog = window.findChild(QObject, 'workspaceDocumentDialog')
            wait_until(lambda: dialog.property('visible'))
            native = dialog.findChild(QObject, 'workspaceDocumentMessage').window()
            click(native, dialog.findChild(QObject, 'recoverWorkspace'))
        else:
            manager.recover()
        if current_work == 'image':
            assert len(prompts) == 1 and not manager.busy
            assert ws.activeTab is active and manager.recoveryAvailable
            assert path.read_bytes() == backup
        else:
            assert not prompts
            wait_until(lambda: not manager.busy, timeout=20000)
            assert not manager.isError, manager.message
            assert manager.hasContent and not manager.recoveryAvailable
            assert ws.activeTabType == '2d'
            assert ws.activeViewport._measure_controller._measurements[mid].length_mm == 8
        assert not warnings, warnings
    finally:
        if window is not None:
            window.hide()
        app.shutdown()
        if engine is not None:
            delete(engine)


@pytest.mark.parametrize("interrupt", ["cancel", "apply-error", "activation-error"])
def test_partial_crash_restore_keeps_original_across_autosave_and_exit(
        qt_app, tmp_path, monkeypatch, interrupt):
    import voxplane.ui.controller.workspace_document_controller as documents

    apply_snapshot = documents.apply_tab_snapshot
    config = tmp_path / "display.json"
    original, _ = populated_app(tmp_path, settings_path=config)
    doc = original.workspaceDocumentController
    path = Path(doc.recoveryPath)
    try:
        draw_length(original.workspaceController.activeViewport)
        original.workspaceController.openSettings()
        assert doc.save_to(path, recovery=True)
        wait_until(lambda: not doc.busy)
        backup = path.read_bytes()
    finally:
        original.shutdown()
    path.write_bytes(backup)
    app = AppController(DicomImageProvider(), settings_path=config)
    doc, workspace = app.workspaceDocumentController, app.workspaceController
    try:
        doc._restore_timer.setInterval(60000)
        assert doc.recoveryAvailable and doc.restore_from(path)
        wait_until(doc._restore_timer.isActive)
        doc._restore_timer.stop()
        doc._advance_restore()
        assert doc._loading_tab is not None
        if interrupt == "cancel":
            doc.cancel()
        elif interrupt == "apply-error":
            def refuse(*args):
                raise ValueError("cannot restore saved view")
            monkeypatch.setattr(documents, "apply_tab_snapshot", refuse)
        else:
            def refuse(*args):
                raise ValueError("cannot select restored tab")
            monkeypatch.setattr(app.windowManager, "restore_to_main", refuse)
        doc._restore_timer.setInterval(25)
        doc._restore_timer.start()
        wait_until(lambda: not doc.busy)
        assert doc.isError and not doc.restoring
        if interrupt != "activation-error":
            assert not workspace.activeTab
        doc._save_recovery()
        wait_until(lambda: not doc.busy)
        available = doc.recoveryAvailable
    finally:
        app.shutdown()
    assert path.read_bytes() == backup
    assert available
    retry = AppController(DicomImageProvider(), settings_path=config)
    try:
        recovered = retry.workspaceDocumentController
        assert recovered.recoveryAvailable
        monkeypatch.setattr(documents, "apply_tab_snapshot", apply_snapshot)
        assert recovered.restore_from(path)
        wait_until(lambda: not recovered.busy)
        assert not recovered.isError and not recovered.recoveryAvailable
        assert len(retry.workspaceController._tab_dict) == 2
        view = next(tab.activeViewport for tab in retry.workspaceController._tab_dict.values()
                    if tab.tab_config.tab_type == "2d")
        assert len(view._measure_controller._measurements) == 1
    finally:
        retry.shutdown()


def test_recovery_snapshot_status_and_edits_during_save(qt_app, tmp_path, monkeypatch):
    import voxplane.ui.controller.workspace_document_controller as module
    app, _ = populated_app(tmp_path, settings_path=tmp_path / 'display.json')
    manager = app.workspaceDocumentController
    manager._autosave.stop()
    original_write = module.atomic_write
    entered, release = Event(), Event()
    def delayed(path, data, **kwargs):
        entered.set()
        assert release.wait(5)
        original_write(path, data, **kwargs)
    monkeypatch.setattr(module, 'atomic_write', delayed)
    try:
        assert manager.workspaceName == '临时工作区'
        assert manager.automaticRecovery and manager.recoveryState == 'pending'
        manager._save_recovery()
        assert entered.wait(2)
        assert manager.recoveryState == 'saving'
        assert not manager.setAutomaticRecovery(False)
        manager.mark_dirty()
        release.set()
        wait_until(lambda: not manager.busy)
        assert manager.recoveryState == 'pending'  # New edits were not in the first snapshot.
        assert manager.dirty and not manager.path
        manager._save_recovery()
        wait_until(lambda: not manager.busy)
        assert manager.recoveryState == 'saved'
        assert '副本已更新' in manager.recoveryStatusText
        assert '已自动保存' not in manager.message  # Routine feedback belongs to the icon.
        assert manager.recoveryPath == str(tmp_path / 'workspace-recovery.voxworkspace')
        assert read_document(manager.recoveryPath)['tabs']
        good = Path(manager.recoveryPath).read_bytes()
        def fail(*args, **kwargs): raise OSError('磁盘空间不足')
        monkeypatch.setattr(module, 'atomic_write', fail)
        manager.mark_dirty(); manager._save_recovery()
        wait_until(lambda: not manager.busy)
        assert manager.recoveryState == 'error'
        assert '磁盘空间不足' in manager.recoveryStatusText and manager.isError
        assert Path(manager.recoveryPath).read_bytes() == good
        monkeypatch.setattr(module, 'atomic_write', original_write)
        manager._save_recovery(); wait_until(lambda: not manager.busy)
        assert manager.recoveryState == 'saved' and not manager.isError
        assert '失败' not in manager.message
        # Named saves do not mark an older automatic copy as up to date.
        manager.mark_dirty()
        manager.save_to(tmp_path / '复查.voxworkspace')
        wait_until(lambda: not manager.busy)
        assert manager.workspaceName == '复查' and not manager.dirty
        assert manager.recoveryState == 'pending'
        monkeypatch.setattr(module, 'atomic_write', fail)
        manager._save_recovery(); wait_until(lambda: not manager.busy)
        assert manager.recoveryState == 'error'
        assert not manager.dirty  # A backup error does not invalidate the named file we just saved.
    finally:
        release.set()
        app.shutdown()


def test_auto_recovery_switch_persists_without_disabling_manual_workspaces(qt_app, tmp_path, monkeypatch):
    config = tmp_path / 'display.json'
    app, _ = populated_app(tmp_path, settings_path=config)
    manager = app.workspaceDocumentController
    target = tmp_path / 'manual.voxworkspace'
    try:
        manager._save_recovery(); wait_until(lambda: not manager.busy)
        assert Path(manager.recoveryPath).is_file()
        backup = Path(manager.recoveryPath).read_bytes()
        assert manager.setAutomaticRecovery(False)
        assert manager.recoveryState == 'disabled' and not manager._autosave.isActive()
        assert not SettingsController(path=config).section('workspace')['automaticRecovery']
        manager.mark_dirty(); manager._save_recovery()
        assert not manager.busy and Path(manager.recoveryPath).read_bytes() == backup
        assert manager.save_to(target)
        wait_until(lambda: not manager.busy)
        assert not manager.isError and target.is_file()
        assert not manager.dirty
        assert manager.setAutomaticRecovery(True)
        assert not manager.dirty  # The preference is not an edit to the named workspace.
        assert manager._autosave.isActive() and manager.recoveryState == 'pending'
        assert manager.setAutomaticRecovery(False)
        calls = []
        monkeypatch.setattr('voxplane.ui.controller.workspace_document_controller.reveal_path', lambda path: calls.append(path) or True)
        assert manager.openRecoveryDirectory() and calls == [str(tmp_path)]
    finally: app.shutdown()
    assert not (tmp_path / 'workspace-recovery.voxworkspace').exists()  # Normal exit cleans the owned copy.
    fresh = AppController(DicomImageProvider(), settings_path=config)
    try:
        assert not fresh.workspaceDocumentController.automaticRecovery
        assert not fresh.workspaceDocumentController._autosave.isActive()
    finally: fresh.shutdown()
    # Turning off future saves preserves an unhandled recovery file from a previous crash.
    recovery = tmp_path / 'workspace-recovery.voxworkspace'
    recovery.write_bytes(target.read_bytes())
    fresh = AppController(DicomImageProvider(), settings_path=config)
    try:
        controller = fresh.workspaceDocumentController
        assert controller.recoveryAvailable and not controller.automaticRecovery
        assert controller.recoveryState == 'recoverable'
    finally: fresh.shutdown()
    assert recovery.is_file()


def test_recovery_preference_write_failure_keeps_current_setting(qt_app, tmp_path):
    app = AppController(DicomImageProvider(), settings_path=tmp_path / 'display.json')
    try:
        app.settingsController._path = tmp_path  # A directory cannot be replaced by the JSON file.
        controller = app.workspaceDocumentController
        assert not controller.setAutomaticRecovery(False)
        assert controller.automaticRecovery and controller._autosave.isActive()
        assert controller.isError and '保存设置失败' in controller.message
    finally: app.shutdown()


def test_dialog_and_compact_sidebar_share_recovery_icons(sidebar_scene, tmp_path, monkeypatch):
    window, app, _, warnings = sidebar_scene
    manager = app.workspaceDocumentController
    manager._autosave.stop()
    window.resize(1000, 600)
    QTest.qWait(80)
    click(window, find(window, 'sidebarWorkspace'))
    dialog = window.findChild(QObject, 'workspaceDocumentDialog')
    wait_until(lambda: dialog.property('visible'))
    native = dialog.findChild(QObject, 'workspaceDocumentMessage').window()
    icon = dialog.findChild(QObject, 'workspaceRecoveryStatus')
    sidebar_icon = find(window, 'sidebarWorkspaceStatus')
    assert dialog.findChild(QObject, 'workspaceName').property('text') == '临时工作区'
    assert dialog.findChild(QObject, 'workspaceSaveState').property('opacity') == 0
    button = dialog.findChild(QObject, 'saveWorkspace')
    QTest.qWait(80)
    stable = (native.geometry(), button.mapToScene(QPointF()), button.size())
    try:
        for state in ['pending', 'saving', 'saved', 'error', 'disabled']:
            manager._busy = manager._saving_recovery = state == 'saving'
            manager._autosave_enabled = state != 'disabled'
            manager._recovery_dirty = state == 'pending'
            manager._recovery_error = '无法写入恢复副本' if state == 'error' else ''
            manager._last_recovery_at = '12:34:56'
            manager._owns_recovery = True
            manager.changed.emit()
            QTest.qWait(60)
            assert icon.property('status') == sidebar_icon.property('status') == state
            assert icon.property('statusColor') == sidebar_icon.property('statusColor')
            assert (native.geometry(), button.mapToScene(QPointF()), button.size()) == stable
        manager._busy = manager._saving_recovery = False
        manager._recovery_error = ''
        manager._autosave_enabled = True
        manager.changed.emit()
        calls = []
        monkeypatch.setattr('voxplane.ui.controller.workspace_document_controller.reveal_path', lambda path: calls.append(path) or True)
        link = dialog.findChild(QObject, 'workspaceRecoveryLocation')
        click(native, link)
        card = dialog.findChild(QObject, 'workspaceRecoveryLocationPopup')
        wait_until(lambda: card.property('visible'))
        assert not calls
        open_button = card.findChild(QObject, 'workspaceRecoveryOpen')
        click(open_button.window(), open_button)
        wait_until(lambda: not card.property('visible'))
        assert calls == [str(tmp_path)]
        toggle = dialog.findChild(QObject, 'workspaceAutomaticRecovery')
        click(native, toggle)
        assert not manager.automaticRecovery and icon.property('status') == 'disabled'
        click(native, toggle)
        assert manager.automaticRecovery
        assert native.grabWindow().save(str(tmp_path / 'workspace-recovery-status.png'))
        assert native.close()
        sidebar = find(window, 'sidebarContainer')
        for compact in [False, True]:
            sidebar.setProperty('collapsed', compact)
            QTest.qWait(80)
            entry = find(window, 'sidebarWorkspace')
            assert sidebar_icon.isVisible() and sidebar_icon.width() == 12
            assert sidebar_icon.mapToScene(QPointF()).x() >= entry.mapToScene(QPointF()).x()
            assert sidebar_icon.mapToScene(QPointF(12, 12)).x() <= entry.mapToScene(QPointF(entry.width(), entry.height())).x()
            assert window.grabWindow().save(str(tmp_path / f'sidebar-recovery-{compact}.png'))
            click(window, entry)
            wait_until(lambda: dialog.property('visible'))
            assert native.close()
    finally:
        manager._busy = manager._saving_recovery = False
        manager._owns_recovery = False
        manager.changed.emit()
        native.close()
    assert not warnings, warnings
