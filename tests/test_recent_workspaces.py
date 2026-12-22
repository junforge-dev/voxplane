import json
from pathlib import Path
from threading import Event, current_thread

import pytest
from PySide6.QtTest import QTest

from voxplane.ui.app_controller import AppController
from voxplane.ui.dicom_image_provider import DicomImageProvider
from test_dicom_tags import qt_app, wait_until
from test_workspace_persistence import populated_app


def test_recent_workspaces_success_only_and_restart(qt_app, tmp_path):
    settings = tmp_path / 'settings.json'
    app, _ = populated_app(tmp_path, settings_path=settings)
    doc = app.workspaceDocumentController
    first, second = tmp_path / 'First.voxworkspace', tmp_path / 'Second.voxworkspace'
    try:
        assert doc.recentWorkspaces == []
        for path in (first, second, first):
            assert doc.save_to(path)
            wait_until(lambda: not doc.busy)
            assert not doc.isError
        assert [r['path'] for r in doc.recentWorkspaces] == [str(first), str(second)]
        assert doc.save_to(doc.recoveryPath, recovery=True)
        wait_until(lambda: not doc.busy)
        assert len(doc.recentWorkspaces) == 2
        assert doc.restore_from(tmp_path / 'invalid.voxworkspace')
        wait_until(lambda: not doc.busy)
        assert doc.isError
        assert len(doc.recentWorkspaces) == 2
    finally:
        app.shutdown()
    restarted = AppController(DicomImageProvider(), settings_path=settings)
    try:
        doc = restarted.workspaceDocumentController
        assert [r['name'] for r in doc.recentWorkspaces] == ['First', 'Second']
        assert doc.openRecent(str(second))
        wait_until(lambda: not doc.busy)
        assert not doc.isError, doc.message
        assert doc.recentWorkspaces[0]['path'] == str(second)
        assert not doc.dirty
        second.unlink()
        assert doc.openRecent(str(second))
        wait_until(lambda: not doc.busy)
        assert doc.isError and not doc.busy
        assert doc.path == str(second) and not doc.dirty
        assert doc.recentWorkspaces[0]['missing']
        assert doc.removeRecent(str(second))
        assert doc.recentWorkspaces[0]['path'] == str(first)
        assert not doc.dirty
    finally:
        restarted.shutdown()


def test_recent_open_respects_cancel_and_busy(qt_app, tmp_path, monkeypatch):
    app, _ = populated_app(tmp_path)
    try:
        doc = app.workspaceDocumentController
        path = tmp_path / 'Saved.voxworkspace'
        doc.save_to(path)
        wait_until(lambda: not doc.busy)
        calls = []
        monkeypatch.setattr(doc, '_confirm_replace', lambda p: calls.append(p) or False)
        monkeypatch.setattr(doc, 'restore_from', lambda p: (_ for _ in ()).throw(AssertionError('must not load')))
        assert doc.openRecent(str(path))
        wait_until(lambda: not doc.busy)
        assert calls == [str(path)]
        doc._busy = True
        assert not doc.openRecent(str(path))
        assert calls == [str(path)]
        doc._busy = False
        assert not doc.openRecent(str(tmp_path / 'not-in-history.voxworkspace'))
    finally:
        app.shutdown()


def test_history_is_bounded_and_defensive(tmp_path):
    from voxplane.infrastructure.recent_workspaces import RecentWorkspaces
    path = tmp_path / 'recent.json'
    path.write_text('{bad')
    history = RecentWorkspaces(path)
    assert history.items == []
    for i in range(9):
        history.remember(tmp_path / f'{i}.voxworkspace')
    assert len(history.items) == 5
    assert history.items[0]['name'] == '8'
    history.remember(tmp_path / '7.voxworkspace')
    assert [r['name'] for r in RecentWorkspaces(path).items] == ['7', '8', '6', '5', '4']
    path.write_text(json.dumps({'version': 1, 'items': [None, {}, {'path': 'relative', 'lastUsed': []}]}))
    assert RecentWorkspaces(path).items == []


def test_failed_removal_survives_in_memory_and_on_disk_until_retry(qt_app, tmp_path, monkeypatch):
    from voxplane.infrastructure import recent_workspaces

    app = AppController(DicomImageProvider(), settings_path=tmp_path / 'settings.json')
    doc = app.workspaceDocumentController
    paths = [tmp_path / f'{n}.voxworkspace' for n in range(3)]
    try:
        for path in paths:
            path.write_bytes(b'workspace contents must be unchanged')
            doc._remember_recent(path)
        prior = doc.recentWorkspaces
        target = str(paths[1])
        saved = doc._recent.path.read_bytes()

        def deny(*args):
            raise PermissionError('test-only directory')

        with monkeypatch.context() as m:
            m.setattr(recent_workspaces, 'atomic_write', deny)
            assert not doc.removeRecent(target)
            assert doc.recentWorkspaces == prior
            assert doc._recent.path.read_bytes() == saved
            assert recent_workspaces.RecentWorkspaces(doc._recent.path).items == prior
            assert not doc.clearRecent()
            assert doc.recentWorkspaces == prior
        assert doc.removeRecent(target)
        remaining = [prior[0], prior[2]]
        assert doc.recentWorkspaces == recent_workspaces.RecentWorkspaces(doc._recent.path).items == remaining
        assert all(p.read_bytes() == b'workspace contents must be unchanged' for p in paths)
    finally:
        app.shutdown()


def test_listing_saved_history_does_not_probe_recorded_drives(tmp_path, monkeypatch):
    from voxplane.infrastructure.recent_workspaces import RecentWorkspaces

    history = tmp_path / 'recent.json'
    paths = [tmp_path / f'{n}.voxworkspace' for n in range(5)]
    saved = RecentWorkspaces(history)
    for path in paths:
        saved.remember(path)
    probes = []
    real = Path.stat

    def stat(path, *args, **kwargs):
        if path in paths:
            probes.append(path)
            raise PermissionError('unmounted volume')
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'stat', stat)
    restored = RecentWorkspaces(history)
    for _ in range(2):
        assert [row['path'] for row in restored.items] == list(map(str, reversed(paths)))
    assert not probes


@pytest.mark.parametrize('action', ['remove', 'clear', 'replace', 'cancel', 'shutdown'])
def test_delayed_recent_probe_cannot_apply_to_a_newer_workspace(
        qt_app, tmp_path, monkeypatch, action):
    app = AppController(DicomImageProvider(), settings_path=tmp_path / 'settings.json')
    doc = app.workspaceDocumentController
    path = tmp_path / 'slow.voxworkspace'
    doc._remember_recent(path)
    main = current_thread()
    started, release, ended = Event(), Event(), Event()
    checks, opened = [], []
    real = Path.is_file

    def slow(candidate):
        if candidate != path:
            return real(candidate)
        checks.append(current_thread())
        started.set()
        if current_thread() is not main:
            release.wait(5)
        ended.set()
        return action == 'cancel'

    monkeypatch.setattr(Path, 'is_file', slow)
    monkeypatch.setattr(doc, 'restore_from', lambda selected: opened.append(selected))
    stopped = False
    try:
        if action == 'cancel':
            assert doc.openRecent(str(path))
        else:
            doc.refreshRecent()
        wait_until(started.is_set)
        assert len(checks) == 1 and main not in checks
        assert not ended.is_set() and doc.recentWorkspaces[0]['path'] == str(path)
        if action == 'remove':
            assert doc.removeRecent(str(path))
        elif action == 'clear':
            assert doc.clearRecent()
        elif action == 'replace':
            doc._remember_recent(path)
        elif action == 'cancel':
            assert doc.busy and doc.restoring
            doc.cancel()
            assert not doc.busy and not doc.restoring
        else:
            app.shutdown()
            stopped = True
        assert not ended.is_set()
        release.set()
        wait_until(ended.is_set)
        QTest.qWait(100)
        assert not opened
        if action in ('remove', 'clear'):
            assert doc.recentWorkspaces == []
        elif action == 'replace':
            assert not doc.recentWorkspaces[0]['missing']
    finally:
        release.set()
        if not stopped:
            app.shutdown()


def test_unavailable_recent_does_not_prompt_or_open_an_unrelated_drive(qt_app, tmp_path, monkeypatch):
    from voxplane.i18n import message

    app, _ = populated_app(tmp_path)
    doc = app.workspaceDocumentController
    missing, other = tmp_path / 'offline.voxworkspace', tmp_path / 'different.voxworkspace'
    for path in (other, missing):
        doc._remember_recent(path)
    doc.mark_dirty()
    main = current_thread()
    probes, prompts = [], []
    real = Path.is_file

    def checked(candidate):
        if candidate in (missing, other):
            probes.append((candidate, current_thread() is main))
        return real(candidate)

    try:
        monkeypatch.setattr(doc, '_confirm_replace', lambda selected: prompts.append(selected) or False)
        monkeypatch.setattr(Path, 'is_file', checked)
        assert doc.openRecent(str(missing))
        wait_until(lambda: not doc.busy)
        assert doc.isError and doc.message == str(message('home.workspaceMissing'))
        assert doc.dirty and doc.hasContent and not prompts
        assert doc.recentWorkspaces[0]['missing']
        assert probes == [(missing, False)]
        missing.write_bytes(b'available again')
        doc.refreshRecent()
        wait_until(lambda: not doc.recentWorkspaces[0]['missing'] and doc.recentWorkspaces[1]['missing'])
        assert not any(on_main for _, on_main in probes)
        assert not prompts and doc.dirty
    finally:
        app.shutdown()


def test_repeated_recent_opens_coalesce_a_stalled_drive_and_use_a_fresh_result(qt_app, tmp_path, monkeypatch):
    app = AppController(DicomImageProvider(), settings_path=tmp_path / 'settings.json')
    doc = app.workspaceDocumentController
    path = tmp_path / 'detached.voxworkspace'
    doc._remember_recent(path)
    started, release = Event(), Event()
    checks, opened = [], []
    main = current_thread()
    real = Path.is_file

    def slow(candidate):
        if candidate != path:
            return real(candidate)
        checks.append(current_thread())
        if len(checks) == 1:
            started.set()
            if current_thread() is not main:
                release.wait(5)
            return False
        return True

    try:
        monkeypatch.setattr(Path, 'is_file', slow)
        monkeypatch.setattr(doc, 'restore_from', lambda selected: opened.append(selected))
        doc.refreshRecent()
        wait_until(started.is_set)
        assert main not in checks
        for _ in range(4):
            assert doc.openRecent(str(path))
            doc.cancel()
        assert doc.openRecent(str(path))
        QTest.qWait(80)
        assert len(checks) == 1 and not opened and doc.busy
        release.set()
        wait_until(lambda: not doc.busy)
        assert opened == [str(path)] and not doc.isError
        assert len(checks) == 2 and main not in checks
        assert not doc.recentWorkspaces[0]['missing']
    finally:
        release.set()
        app.shutdown()
