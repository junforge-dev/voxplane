"""Recent sources reflect completed local imports, never extracted/cache files."""
import json
from pathlib import Path
from threading import Event, get_ident
import zipfile
import subprocess
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QListWidget
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest

from voxplane.application.series_catalog import SeriesCatalog
from voxplane.i18n import localize, message
from voxplane.ui.controller.panel_controller import PanelController
from voxplane.ui.dialogs.local_import_dialog import LocalImportDialog
from test_dicom_tags import make_dicom, qt_app, wait_until


@pytest.fixture
def panel(qt_app):
    # Production panels belong to the app controller. Keep the same ownership
    # here so cyclic garbage collection on a scan worker cannot destroy timers.
    owner = QObject()

    def create(tmp_path):
        return PanelController(owner, SeriesCatalog(), recent_path=tmp_path / 'recent.json')

    yield create
    for controller in owner.findChildren(PanelController):
        controller.shutdown()
    owner.deleteLater()
    QCoreApplication.sendPostedEvents(owner, QEvent.DeferredDelete)


def complete_import(controller, paths):
    assert controller._start_import([str(path) for path in paths])
    wait_until(lambda: not controller.scanning, 15000)


def test_successful_sources_persist_deduplicate_and_limit(panel, tmp_path):
    controller = panel(tmp_path)
    folder = tmp_path / 'images'
    folder.mkdir()
    files = [folder / f'{index:02d}.dcm' for index in range(12)]
    for index, path in enumerate(files):
        make_dicom(path, index + 1)
        complete_import(controller, [path])
    expected = [str(path) for path in reversed(files[2:])]
    assert controller.recentImagePaths.items == expected
    reloaded = panel(tmp_path)
    assert reloaded.recentImagePaths.items == expected
    assert reloaded.recentImagePaths.last_directory == str(folder)
    alias = tmp_path / 'alias.dcm'
    alias.symlink_to(files[2])
    complete_import(controller, [alias])
    assert not controller._thumbnail_timer.isActive()
    assert controller.recentImagePaths.items == [str(files[2]), *expected[:-1]]
    assert len(controller.recentImagePaths.items) == 10


@pytest.mark.parametrize("fail", [False, True])
def test_history_commit_keeps_reader_responsive_and_publishes_once(panel, tmp_path, monkeypatch, fail):
    from voxplane.settings import recent_image_paths as history

    controller = panel(tmp_path)
    old, new = tmp_path / "old.dcm", tmp_path / "new.dcm"
    make_dicom(old, 1)
    make_dicom(new, 2)
    complete_import(controller, [old])
    target = tmp_path / "recent.json"
    previous = target.read_bytes()
    recent = controller.recentImagePaths
    reader = get_ident()
    entered, release = Event(), Event()
    calls, changes, notices, ticks = [], [], [], []

    class HeldSave(history.QSaveFile):
        def commit(self):
            calls.append(get_ident())
            entered.set()
            if calls[-1] == reader or not release.wait(10) or fail:
                self.cancelWriting()
                return False
            return super().commit()

    monkeypatch.setattr(history, "QSaveFile", HeldSave)
    recent.changed.connect(lambda: changes.append(get_ident()))
    recent.messageChanged.connect(lambda: notices.append(get_ident()))
    try:
        assert controller._start_import([str(new)])
        wait_until(entered.is_set)
        assert len(calls) == 1 and calls[0] != reader
        QTimer.singleShot(0, lambda: ticks.append(controller.hasSeries))
        wait_until(lambda: ticks and controller._scan_thread is None)
        assert ticks == [True] and controller.activeSeriesUid
        assert controller.scanning and controller.importFinalizing
        assert not controller._start_import([str(old)])
        assert not recent.clear() and not recent.remove(str(old))
        controller.triggerImportAction(controller.importActionRevision)
        assert recent.items == [str(old)] and target.read_bytes() == previous
        assert recent.directory_flag(str(old)) is False and recent.directory_flag(str(new)) is None
        assert not notices and not changes
    finally:
        release.set()
        wait_until(lambda: not controller.scanning)
    assert not controller.importFinalizing and controller.hasSeries
    assert notices == [reader] and len(calls) == 1
    if fail:
        assert controller.importTaskOpen and recent.message and recent.message in controller.statusMessage
        assert recent.items == [str(old)] and not changes
        assert recent.directory_flag(str(new)) is None
        assert target.read_bytes() == previous
    else:
        assert not controller.importTaskOpen and not recent.message and changes == [reader]
        assert recent.items == [str(new), str(old)]
        assert recent.directory_flag(str(new)) is False
        assert json.loads(target.read_text())["items"] == recent.items


def test_closing_during_history_write_drains_writer_without_publishing(panel, tmp_path, monkeypatch):
    from voxplane.settings import recent_image_paths as history

    controller = panel(tmp_path)
    source = tmp_path / "image.dcm"
    make_dicom(source)
    recent = controller.recentImagePaths
    entered, release, committed = Event(), Event(), Event()
    reader = get_ident()
    notices = []
    recent.messageChanged.connect(lambda: notices.append(True))
    done = recent._pool.waitForDone

    class HeldSave(history.QSaveFile):
        def commit(self):
            entered.set()
            if get_ident() == reader or not release.wait(10):
                self.cancelWriting()
                return False
            saved = super().commit()
            if saved:
                committed.set()
            return saved

    def drain():
        release.set()
        return done()

    monkeypatch.setattr(history, "QSaveFile", HeldSave)
    monkeypatch.setattr(recent._pool, "waitForDone", drain)
    try:
        assert controller._start_import([str(source)])
        wait_until(entered.is_set)
        assert controller.importFinalizing
        controller.shutdown()
        assert committed.is_set()
        QCoreApplication.processEvents()
        assert not notices and not recent.recording
        assert json.loads((tmp_path / "recent.json").read_text())["items"] == [str(source.resolve())]
    finally:
        release.set()


def test_mixed_selection_records_valid_files_directories_and_outer_archives(panel, tmp_path):
    controller = panel(tmp_path)
    folder = tmp_path / 'series'
    folder.mkdir()
    image = folder / 'image.dcm'
    make_dicom(image)
    archive = tmp_path / 'images.zip'
    with zipfile.ZipFile(archive, 'w') as stream:
        stream.write(image, image.name)
    text = tmp_path / 'notes.txt'
    text.write_text('not an image')
    empty = tmp_path / 'empty'
    empty.mkdir()
    complete_import(controller, [folder, image, archive, empty, text])
    assert controller.recentImagePaths.items == [str(folder), str(image), str(archive)]
    restored = panel(tmp_path).recentImagePaths
    assert [restored.directory_flag(p) for p in restored.items] == [True, False, False]
    assert controller.recentImagePaths.last_directory == str(folder)
    controller.cleanup_imports()
    assert archive.is_file() and image.is_file()


def test_failure_empty_and_cancelled_scans_leave_history_unchanged(panel, tmp_path, monkeypatch):
    controller = panel(tmp_path)
    image = tmp_path / 'image.dcm'
    make_dicom(image)
    complete_import(controller, [image])
    before = (tmp_path / 'recent.json').read_bytes()
    complete_import(controller, [tmp_path / 'missing'])
    empty = tmp_path / 'empty'
    empty.mkdir()
    complete_import(controller, [empty])
    entered, release = Event(), Event()
    original_prepare = controller._import_store.prepare
    def delayed(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original_prepare(*args, **kwargs)
    monkeypatch.setattr(controller._import_store, 'prepare', delayed)
    assert controller._start_import([str(tmp_path)])
    try:
        wait_until(entered.is_set)
        controller.cancelImport()
    finally:
        release.set()
    wait_until(lambda: not controller.scanning)
    assert (tmp_path / 'recent.json').read_bytes() == before


def test_loading_missing_history_does_not_probe_saved_paths_and_clear_preserves_sources(panel, tmp_path, monkeypatch):
    controller = panel(tmp_path)
    image = tmp_path / 'image.dcm'
    make_dicom(image)
    complete_import(controller, [image])
    original = Path.stat
    def guarded(path, *args, **kwargs):
        if path in (image, tmp_path):
            raise AssertionError('Loading history must not probe saved sources')
        return original(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'stat', guarded)
        restored = panel(tmp_path)
        assert restored.recentImagePaths.items == [str(image)]
    assert restored.recentImagePaths.clear()
    assert not panel(tmp_path).recentImagePaths.items
    assert image.is_file()
    assert restored.recentImagePaths.last_directory == ''


@pytest.mark.parametrize("was_directory", [False, True])
@pytest.mark.parametrize("action", ["click", "enter"])
def test_reopened_history_refuses_changed_source_kind(panel, tmp_path, was_directory, action):
    root = tmp_path.resolve()
    target = root / "previous"
    if was_directory:
        target.mkdir()
    original = target / "slice.dcm" if was_directory else target
    make_dicom(original)
    controller = panel(root)
    complete_import(controller, [target])
    controller.cleanup_imports()
    original.unlink()
    if was_directory:
        target.rmdir()
        make_dicom(target)
    else:
        target.mkdir()
        make_dicom(target / "other.dcm")

    recent = panel(root).recentImagePaths
    picker = LocalImportDialog(str(root), recent=recent)
    picker.show()
    try:
        wait_until(lambda: not picker._loading)
        listing = picker.recent_list
        assert listing.item(0).data(Qt.UserRole) == str(target)
        if action == "click":
            QTest.mouseClick(listing.viewport(), Qt.LeftButton, pos=listing.visualItemRect(listing.item(0)).center())
        else:
            QTest.keyClick(listing, Qt.Key_Return)
        wait_until(lambda: not picker._loading)
        assert picker.isVisible() and not picker.paths
        assert str(target) in picker.selection_label.text()
        assert not picker.open_button.isEnabled()
        picker.accept()
        wait_until(lambda: not picker._loading)
        assert picker.isVisible() and not picker.paths
        assert recent.items == [str(target)]
    finally:
        picker.close()
        picker.deleteLater()


@pytest.mark.parametrize("folder", [True, False])
@pytest.mark.parametrize("flags", [None, [], ["false"]])
def test_untyped_history_previews_source_before_confirmation(panel, tmp_path, folder, flags):
    root = tmp_path.resolve()
    target = root / "source"
    if folder:
        target.mkdir()
    make_dicom(target / "image.dcm" if folder else target)
    record = {"version": 1, "items": [str(target)], "directory": str(root)}
    if flags is not None:
        record["directoryFlags"] = flags
    (root / "recent.json").write_text(json.dumps(record), encoding="utf-8")
    picker = LocalImportDialog(str(root), recent=panel(root).recentImagePaths)
    picker.show()
    try:
        wait_until(lambda: not picker._loading)
        QTest.keyClick(picker.recent_list, Qt.Key_Return)
        wait_until(lambda: not picker._loading)
        assert picker.isVisible() and not picker.paths
        if folder:
            assert picker.path_edit.text() == str(target) and not picker.selected_paths()
        else:
            assert picker.selected_paths() == [str(target)]
        prompt = "recent.confirmFolder" if folder else "recent.confirmFile"
        assert picker.selection_label.text() == localize(message(prompt))
        picker.open_button.click()
        wait_until(lambda: not picker._loading)
        assert picker.paths == [str(target)] and picker.sources[0].directory is folder
    finally:
        picker.close()
        picker.deleteLater()


@pytest.mark.parametrize("action", ["remove", "clear", "cancel", "other"])
def test_delayed_recent_check_cannot_open_a_removed_or_superseded_entry(panel, tmp_path, monkeypatch, action):
    root = tmp_path.resolve()
    first, second = root / "first.dcm", root / "second.dcm"
    make_dicom(first, 1)
    make_dicom(second, 2)
    controller = panel(root)
    complete_import(controller, [first, second])
    recent = controller.recentImagePaths
    picker = LocalImportDialog(str(root), recent=recent)
    picker.show()
    entered, release, finished = Event(), Event(), Event()
    main, stat = get_ident(), Path.stat

    def slow_stat(path, *args, **kwargs):
        if path == first and get_ident() != main:
            entered.set()
            release.wait(10)
            finished.set()
        return stat(path, *args, **kwargs)

    try:
        wait_until(lambda: not picker._loading)
        monkeypatch.setattr(Path, "stat", slow_stat)
        listing = picker.recent_list
        QTest.keyClick(listing, Qt.Key_Return)
        wait_until(entered.is_set)
        if action == "remove":
            QTest.keyClick(listing, Qt.Key_Delete)
        elif action == "clear":
            picker.recent_clear_all.click()
        elif action == "cancel":
            picker.cancel_button.click()
        else:
            listing.setCurrentRow(1)
            QTest.keyClick(listing, Qt.Key_Return)
        wait_until(lambda: not picker._loading)
        release.set()
        wait_until(finished.is_set)
        QTest.qWait(60)
        assert picker.paths == ([str(second)] if action == "other" else [])
        if action in ("remove", "clear"):
            assert picker.isVisible() and not picker.open_button.isEnabled()
            assert str(first) not in picker.selection_label.text()
            assert str(first) not in recent.items and recent.directory_flag(str(first)) is None
            assert str(first) not in panel(root).recentImagePaths.items
        else:
            assert not picker.isVisible()
    finally:
        release.set()
        picker.close()
        picker.deleteLater()


@pytest.mark.parametrize("folder", [False, True])
def test_known_recent_entry_reopens_without_listing_siblings(panel, tmp_path, monkeypatch, folder):
    from voxplane.ui.dialogs import local_import_dialog

    root = tmp_path.resolve()
    target = root / "scan"
    if folder:
        target.mkdir()
    make_dicom(target / "image.dcm" if folder else target)
    other = root / "other.dcm"
    make_dicom(other, 2)
    controller = panel(root)
    complete_import(controller, [other, target])
    assert controller.recentImagePaths.remove(str(other))
    recent = panel(root).recentImagePaths
    assert recent.items == [str(target)] and recent.directory_flag(str(target)) is folder
    picker = LocalImportDialog(str(root), recent=recent)
    picker.show()
    try:
        wait_until(lambda: not picker._loading)
        calls = []
        scan = local_import_dialog.os.scandir

        def count_entries(path):
            if path in (str(root), str(target)):
                calls.append(path)
            return scan(path)

        with monkeypatch.context() as patch:
            patch.setattr(local_import_dialog.os, "scandir", count_entries)
            QTest.keyClick(picker.recent_list, Qt.Key_Return)
            wait_until(lambda: not picker._loading)
        assert picker.paths == [str(target)] and picker.sources[0].directory is folder
        assert not calls
    finally:
        picker.close()
        picker.deleteLater()


def test_picker_reopens_history_and_missing_entry_can_be_removed(panel, tmp_path):
    controller = panel(tmp_path)
    image = tmp_path / 'image.dcm'
    make_dicom(image)
    complete_import(controller, [image])
    picker = LocalImportDialog(str(tmp_path), recent=controller.recentImagePaths)
    picker.show()
    try:
        wait_until(lambda: not picker._loading)
        listing = picker.findChild(QListWidget, 'importRecentPaths')
        assert listing is not None and listing.isVisible()
        item = listing.item(0)
        assert item.data(Qt.UserRole) == str(image)
        QTest.mouseClick(listing.viewport(), Qt.LeftButton, pos=listing.visualItemRect(item).center())
        wait_until(lambda: not picker._loading and not picker.isVisible())
        assert picker.paths == [str(image)]
    finally:
        picker.close()
        picker.deleteLater()
    image.unlink()
    picker = LocalImportDialog(str(tmp_path), recent=controller.recentImagePaths)
    picker.show()
    try:
        wait_until(lambda: not picker._loading)
        listing = picker.findChild(QListWidget, 'importRecentPaths')
        item = listing.item(0)
        QTest.mouseClick(listing.viewport(), Qt.LeftButton, pos=listing.visualItemRect(item).center())
        wait_until(lambda: not picker._loading)
        assert picker.isVisible() and not picker.paths
        assert str(image) in picker.selection_label.text()
        assert controller.recentImagePaths.items == [str(image)]
        listing.setFocus()
        QTest.keyClick(listing, Qt.Key_Delete)
        assert not controller.recentImagePaths.items
        assert not listing.isVisible()
    finally:
        picker.close()
        picker.deleteLater()


def test_recent_malformed_history_and_failed_persistence_are_non_destructive(panel, tmp_path):
    history = tmp_path / 'recent.json'
    history.write_text('{broken')
    controller = panel(tmp_path)
    assert not controller.recentImagePaths.items
    history.write_text(json.dumps({'version': 1, 'items': [1, '', 'relative', '/a\u0000'], 'directory': 42}))
    assert not panel(tmp_path).recentImagePaths.items
    history.unlink()
    history.mkdir()
    image = tmp_path / 'image.dcm'
    make_dicom(image)
    complete_import(controller, [image])
    assert controller.hasSeries
    assert not controller.recentImagePaths.items
    assert controller.recentImagePaths.message
    assert controller.recentImagePaths.message in controller.statusMessage


def test_restart_reads_recent_sources_and_starting_directory_in_new_process(panel, tmp_path):
    controller = panel(tmp_path)
    folder = tmp_path / 'images'
    folder.mkdir()
    make_dicom(folder / 'image.dcm')
    complete_import(controller, [folder])
    script = '''import json, sys
from voxplane.settings.recent_image_paths import RecentImagePathsStore
history = RecentImagePathsStore(sys.argv[1])
print(json.dumps([history.items, history.directory]))
'''
    result = subprocess.run([sys.executable, '-c', script, str(tmp_path / 'recent.json')],
                            check=True, capture_output=True, text=True, timeout=30)
    assert json.loads(result.stdout) == [[str(folder)], str(folder)]


def test_cancel_after_partial_image_publication_does_not_record_source(panel, tmp_path, monkeypatch):
    from voxplane.core import dicom_scanner
    from voxplane.ui.workers.dicom_scan_worker import DicomScanWorker
    controller = panel(tmp_path)
    first, second = tmp_path / 'first.dcm', tmp_path / 'second.dcm'
    make_dicom(first, 1)
    make_dicom(second, 2)
    entered, release = Event(), Event()
    read_frames = dicom_scanner._read_frames
    def delayed(path):
        if path == second:
            entered.set()
            assert release.wait(5)
        return read_frames(path)
    monkeypatch.setattr(dicom_scanner, '_read_frames', delayed)
    monkeypatch.setattr(DicomScanWorker, 'process_report_interval', 0)
    assert controller._start_import([str(first), str(second)])
    try:
        wait_until(lambda: entered.is_set() and controller.hasSeries)
        controller.cancelImport()
    finally:
        release.set()
    wait_until(lambda: not controller.scanning)
    assert not controller.recentImagePaths.items
    assert not (tmp_path / 'recent.json').exists()


def test_busy_blocked_and_pacs_cache_imports_do_not_enter_history(panel, tmp_path):
    controller = panel(tmp_path)
    cache = tmp_path / 'pacs-cache'
    cache.mkdir()
    image = cache / 'image.dcm'
    make_dicom(image)
    controller.parent()._pacs_controller = SimpleNamespace(_import_root=cache)
    controller._scanning = True
    assert not controller._start_import([str(image)])
    controller._scanning = False
    controller._import_blocker = lambda: 'PACS transfer running'
    assert not controller._start_import([str(image)])
    controller._import_blocker = lambda: ''
    complete_import(controller, [image])
    assert controller.hasSeries and not controller.recentImagePaths.items


@pytest.mark.parametrize(('key', 'modifier'), [(Qt.Key_Return, Qt.NoModifier), (Qt.Key_Enter, Qt.KeypadModifier)])
def test_recent_list_keyboard_opens_selected_source(panel, tmp_path, key, modifier):
    controller = panel(tmp_path)
    first, second = tmp_path / 'first.dcm', tmp_path / 'second.dcm'
    make_dicom(first, 1)
    make_dicom(second, 2)
    complete_import(controller, [first, second])
    picker = LocalImportDialog(str(tmp_path), recent=controller.recentImagePaths)
    picker.show()
    picker.activateWindow()
    try:
        wait_until(lambda: not picker._loading)
        listing = picker.findChild(QListWidget, 'importRecentPaths')
        assert listing is not None
        listing.setCurrentRow(0)
        listing.setFocus(Qt.TabFocusReason)
        QTest.keyClick(listing, Qt.Key_Down)
        QTest.keyClick(listing, key, modifier)
        wait_until(lambda: not picker._loading and not picker.isVisible())
        assert picker.paths == [str(second)]
    finally:
        picker.close()
        picker.deleteLater()


@pytest.mark.parametrize('action', ['context', 'delete', 'backspace'])
def test_remove_recent_row_preserves_sources_favorites_and_other_records(panel, qt_app, tmp_path, action):
    controller = panel(tmp_path)
    folder = tmp_path / 'images'
    folder.mkdir()
    files = [folder / 'first.dcm', folder / 'second.dcm']
    for i, path in enumerate(files): make_dicom(path, i+1)
    complete_import(controller, files)
    assert controller.favoriteDirectories.add(str(folder))
    picker = LocalImportDialog(str(tmp_path), favorites=controller.favoriteDirectories,
                               recent=controller.recentImagePaths)
    picker.show()
    picker.activateWindow()
    try:
        wait_until(lambda: not picker._loading)
        listing = picker.findChild(QListWidget, 'importRecentPaths')
        assert listing is not None
        listing.setCurrentRow(0)
        listing.setFocus(Qt.TabFocusReason)
        if action == 'context':
            # Context targeting must remove the right-clicked second row, not the old selection.
            point = listing.visualItemRect(listing.item(1)).center()
            event = QContextMenuEvent(QContextMenuEvent.Mouse, point, listing.viewport().mapToGlobal(point))
            qt_app.sendEvent(listing.viewport(), event)
            from PySide6.QtWidgets import QMenu
            menu = picker.findChild(QMenu, 'importRecentMenu')
            assert menu is not None and menu.isVisible()
            QTest.keyClick(menu, Qt.Key_Down)
            QTest.keyClick(menu, Qt.Key_Return)
            remaining = str(files[0])
        else:
            QTest.keyClick(listing, Qt.Key_Delete if action == 'delete' else Qt.Key_Backspace)
            remaining = str(files[1])
        assert picker.isVisible() and not picker.paths
        assert controller.recentImagePaths.items == [remaining]
        assert all(path.is_file() for path in files)
        assert controller.favoriteDirectories.items[0]['path'] == str(folder)
        assert picker.favorite_list.isVisible()
        assert panel(tmp_path).recentImagePaths.items == [remaining]
    finally:
        picker.close()
        picker.deleteLater()


@pytest.mark.parametrize('size', [(1040, 640), (620, 400)])
@pytest.mark.parametrize('keyboard', [False, True])
def test_active_recent_clear_removes_only_selected_row_without_opening(panel, tmp_path, keyboard, size):
    from PySide6.QtWidgets import QPushButton
    controller = panel(tmp_path)
    sources = [tmp_path / f'image-{i}.dcm' for i in range(8)]
    for i, source in enumerate(sources): make_dicom(source, i+1)
    complete_import(controller, sources)
    picker = LocalImportDialog(str(tmp_path), recent=controller.recentImagePaths)
    picker.show(); picker.activateWindow(); picker.resize(*size)
    try:
        wait_until(lambda: not picker._loading)
        listing = picker.recent_list
        listing.setCurrentRow(7)
        listing.scrollToItem(listing.currentItem())
        QTest.qWait(50)
        clear = picker.findChild(QPushButton, 'importRecentRowClear')
        assert clear is not None and clear.isVisible()
        assert listing.visualItemRect(listing.currentItem()).contains(clear.geometry())
        if keyboard:
            clear.setFocus(Qt.TabFocusReason)
            QTest.keyClick(clear, Qt.Key_Return)
        else:
            QTest.mouseClick(clear, Qt.LeftButton)
        assert picker.isVisible() and not picker.paths
        assert controller.recentImagePaths.items == [str(p) for p in sources[:7]]
        assert all(p.is_file() for p in sources)
        QTest.qWait(50)
        assert listing.visualItemRect(listing.currentItem()).contains(clear.geometry())
    finally:
        picker.close(); picker.deleteLater()


@pytest.mark.parametrize('keyboard', [False, True])
def test_recent_clear_all_keeps_favorites_source_files_and_current_directory(panel, tmp_path, keyboard):
    from PySide6.QtWidgets import QPushButton
    controller = panel(tmp_path)
    source = tmp_path / 'image.dcm'
    make_dicom(source)
    complete_import(controller, [source])
    assert controller.favoriteDirectories.add(str(tmp_path))
    picker = LocalImportDialog(str(tmp_path), favorites=controller.favoriteDirectories,
                               recent=controller.recentImagePaths)
    picker.show(); picker.activateWindow()
    try:
        wait_until(lambda: not picker._loading)
        clear = picker.findChild(QPushButton, 'importRecentClearAll')
        assert clear is not None and clear.isVisible() and clear.isEnabled()
        if keyboard:
            clear.setFocus(Qt.TabFocusReason)
            QTest.keyClick(clear, Qt.Key_Enter, Qt.KeypadModifier)
        else:
            QTest.mouseClick(clear, Qt.LeftButton)
        assert picker.isVisible() and not picker.paths
        assert not controller.recentImagePaths.items and not panel(tmp_path).recentImagePaths.items
        assert source.is_file() and len(controller.favoriteDirectories.items) == 1
        assert picker._directory == str(tmp_path)
        assert not clear.isEnabled()
        assert picker.open_button.isEnabled()
    finally:
        picker.close(); picker.deleteLater()


def test_import_stops_probing_resolved_history_once_all_roots_are_found(qt_app, tmp_path, monkeypatch):
    from voxplane.ui.workers.dicom_scan_worker import DicomScanWorker

    worker = DicomScanWorker([tmp_path])
    calls = []
    resolve = worker.store.source_for
    monkeypatch.setattr(worker.store, "source_for", lambda path: calls.append(path) or resolve(path))
    for index in range(1, 6):
        make_dicom(tmp_path / f"{index}.dcm", index)
    completed = []
    worker.finished.connect(completed.append)
    worker.run()
    assert completed[0].dicom_file_count == 5
    assert worker.recent_paths == [str(tmp_path.resolve())]
    assert len(calls) == 1
