"""Selected files must stay a bounded, explicit set during a live directory refresh."""

import threading
from contextlib import contextmanager
from pathlib import Path
from threading import Event, current_thread

import pytest
from PySide6.QtCore import QItemSelectionModel, QSignalBlocker, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog
from shiboken6 import delete

from voxplane.i18n import localize, message
from voxplane.ui.dialogs.local_import_dialog import LocalImportDialog
from test_dicom_tags import qt_app as qt_app, wait_until


@contextmanager
def picker(directory):
    dialog = LocalImportDialog(str(directory))
    dialog.show()
    try:
        wait_until(dialog.open_button.isEnabled)
        # Model a filesystem change before its notification and control the
        # exact moment when a pending notification is delivered.
        with QSignalBlocker(dialog._watcher):
            yield dialog
    finally:
        dialog.close()
        delete(dialog)


@pytest.mark.parametrize("trigger", ["enter", "open"])
@pytest.mark.parametrize("failure", ["empty", "unknown_home", "thread_start"])
def test_invalid_address_recovers_without_opening_old_selection(qt_app, tmp_path, monkeypatch, trigger, failure):
    root = tmp_path.resolve()
    previous, retry = root / "previous.dcm", root / "retry.dcm"
    previous.touch()
    retry.touch()
    with picker(root) as dialog:
        dialog.view.selectRow(dialog.model.index(str(previous)).row())
        dialog.path_edit.setFocus()
        with monkeypatch.context() as patch:
            address = ""
            if failure == "unknown_home":
                address = "~unknown/ct.dcm"
                expand = Path.expanduser

                def expand_home(path):
                    if path == Path(address):
                        raise RuntimeError("Cannot determine home directory")
                    return expand(path)

                patch.setattr(Path, "expanduser", expand_home)
            elif failure == "thread_start":
                address = str(retry)
                start = threading.Thread.start

                def start_thread(thread):
                    if thread.name == "import-directory":
                        raise RuntimeError("Cannot start thread")
                    return start(thread)

                patch.setattr(threading.Thread, "start", start_thread)
            dialog.path_edit.setText(address)
            if trigger == "enter":
                QTest.keyClick(dialog.path_edit, Qt.Key_Return)
            else:
                dialog.open_button.click()
            wait_until(lambda: not dialog._loading)
            assert dialog.isVisible() and not dialog.paths
            assert dialog.path_edit.isEnabled() and dialog.path_edit.text() == address
            expected = "errors.workerStart" if failure == "thread_start" else "import.directoryUnavailable"
            assert dialog.selection_label.text() == localize(message(expected))
        dialog.path_edit.setText(str(retry))
        dialog.open_button.click()
        wait_until(lambda: not dialog._loading)
        assert dialog.result() == QDialog.Accepted and dialog.paths == [str(retry)]


def test_restore_large_mixed_selection_once_using_directory_snapshot(qt_app, tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    files = [tmp_path / f"slice-{i:03}.dcm" for i in range(64)]
    for path in files:
        path.touch()
    folder = tmp_path / "another series"
    folder.mkdir()
    selected = [folder, *files[:30], *files[33:]]
    with picker(tmp_path) as dialog:
        selection = dialog.view.selectionModel()
        for path in selected:
            selection.select(dialog.model.index(str(path)), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        expected = {str(path) for path in selected}
        assert set(dialog.selected_paths()) == expected
        dialog.view.sortByColumn(0, Qt.DescendingOrder)
        (tmp_path / "slice-029b.dcm").touch()
        changes = []
        selection.selectionChanged.connect(lambda *_: changes.append(tuple(dialog.selected_paths())))
        main = current_thread()
        stat, probes = Path.stat, []

        def count(path, *args, **kwargs):
            if current_thread() is main and str(path) in expected:
                probes.append(path)
            return stat(path, *args, **kwargs)

        monkeypatch.setattr(Path, "stat", count)
        dialog._refresh_directory()
        wait_until(lambda: not dialog._loading)
        assert not probes
        assert len(changes) == 1 and set(changes[0]) == expected
        assert set(dialog.selected_paths()) == expected
        assert len(selection.selectedIndexes()) == len(selected) * dialog.model.columnCount()
        assert dialog.selection_label.text() == localize(message("text.0541", value1=1, value2=61))
        assert dialog.open_button.isEnabled()
        dialog.open_button.click()
        wait_until(lambda: dialog.result() == QDialog.Accepted)
        assert not probes
        assert set(dialog.paths) == expected


def test_large_selection_matches_qt_row_order_after_sort_and_refresh(qt_app, tmp_path):
    root = tmp_path.resolve()
    entries = [root / f"entry-{i:03}" for i in range(96)]
    for i, path in enumerate(entries):
        if i % 11:
            path.write_bytes(bytes(96 - i))
        else:
            path.mkdir()
    with picker(root) as dialog:
        selection = dialog.view.selectionModel()

        def check_rows():
            expected = [dialog.model.filePath(index) for index in selection.selectedRows(0)]
            assert dialog.selected_paths() == expected
            assert [(s.path, s.directory) for s in dialog._selected_sources()] == [
                (path, Path(path).is_dir()) for path in expected
            ]
            return set(expected)

        dialog.view.selectAll()
        assert check_rows() == {str(p) for p in entries}
        for row in (0, 1, 7, 13, 81, 95):
            selection.select(dialog.model.index(row, 0), QItemSelectionModel.Deselect | QItemSelectionModel.Rows)
        kept = check_rows()
        assert len(kept) == 90
        for column in (1, 2, 0):
            dialog.view.sortByColumn(column, Qt.DescendingOrder)
            assert check_rows() == kept
        (root / "entry-009a").touch()
        dialog._refresh_directory()
        wait_until(lambda: not dialog._loading)
        assert check_rows() == kept
        dialog.open_button.click()
        wait_until(lambda: not dialog._loading)
        assert dialog.result() == QDialog.Accepted
        assert dialog.paths == [dialog.model.filePath(index) for index in selection.selectedRows(0)]


@pytest.mark.parametrize("initial_dir", [False, True])
@pytest.mark.parametrize("refresh", [False, True])
def test_replaced_selection_never_changes_import_scope(qt_app, tmp_path, initial_dir, refresh):
    tmp_path = tmp_path.resolve()
    source = tmp_path / "selected.dcm"
    other = tmp_path / "unchanged.dcm"
    other.touch()
    if initial_dir:
        source.mkdir()
    else:
        source.touch()
    with picker(tmp_path) as dialog:
        dialog.view.selectAll()
        assert set(dialog.selected_paths()) == {str(source), str(other)}
        dialog.open_button.setFocus(Qt.TabFocusReason)
        if initial_dir:
            source.rmdir()
            source.touch()
        else:
            source.unlink()
            source.mkdir()
            (source / "unrelated.dcm").touch()
        if refresh:
            dialog._refresh_directory()
            wait_until(lambda: not dialog._loading)
            assert str(source) not in dialog.selected_paths()
            assert dialog.focusWidget() is dialog.cancel_button
        else:
            dialog.open_button.click()
            wait_until(lambda: not dialog._loading)
        assert dialog.isVisible() and not dialog.paths
        assert dialog.selection_label.text() == localize(message("text.0545"))


@pytest.mark.parametrize("keep_one", [False, True])
@pytest.mark.parametrize("action", ["address", "button", "accept"])
def test_incomplete_refresh_requires_new_intent(qt_app, tmp_path, keep_one, action):
    root = tmp_path.resolve()
    lost = root / "removed.dcm"
    kept = root / "remaining.dcm"
    lost.touch()
    kept.touch()
    with picker(root) as dialog:
        dialog.view.selectRow(dialog.model.index(str(lost)).row())
        if keep_one:
            dialog.view.selectAll()
        dialog.path_edit.setFocus(Qt.TabFocusReason)
        assert dialog.focusWidget() is dialog.path_edit
        lost.unlink()
        dialog._refresh_directory()
        wait_until(lambda: not dialog._loading)
        assert dialog.selected_paths() == ([str(kept)] if keep_one else [])
        new = root / "other.dcm"
        new.touch()
        # A second watcher notification cannot silently clear the warning.
        dialog._refresh_directory()
        wait_until(lambda: not dialog._loading)
        if action == "address":
            QTest.keyClick(dialog.path_edit, Qt.Key_Return)
        elif action == "button":
            dialog.open_button.click()
        else:
            dialog.accept()
        wait_until(lambda: not dialog._loading)
        assert dialog.isVisible() and not dialog.paths
        assert not dialog.open_button.isEnabled()
        assert dialog.selection_label.text() == localize(message("text.0545"))
        if action == "address":
            dialog.path_edit.setText(str(new))
        else:
            dialog.view.selectRow(dialog.model.index(str(new)).row())
        assert dialog.open_button.isEnabled()
        dialog.open_button.click()
        wait_until(lambda: not dialog._loading)
        assert dialog.result() == QDialog.Accepted and dialog.paths == [str(new)]


def test_reconfirm_the_highlighted_survivor_after_a_refresh(qt_app, tmp_path):
    root = tmp_path.resolve()
    first = root / "one.dcm"
    second = root / "two.dcm"
    first.touch()
    second.touch()
    with picker(root) as dialog:
        dialog.view.selectAll()
        first.unlink()
        dialog._refresh_directory()
        wait_until(lambda: not dialog._loading)
        assert dialog.selected_paths() == [str(second)] and not dialog.open_button.isEnabled()
        dialog.path_edit.setText(str(first))
        assert dialog.open_button.isEnabled()
        dialog.path_edit.setText(str(root))
        assert not dialog.open_button.isEnabled()
        index = dialog.model.index(str(second))
        QTest.mouseClick(dialog.view.viewport(), Qt.LeftButton,
                         Qt.NoModifier, dialog.view.visualRect(index).center())
        assert dialog.open_button.isEnabled()
        dialog.open_button.click()
        wait_until(lambda: not dialog._loading)
        assert dialog.result() == QDialog.Accepted and dialog.paths == [str(second)]


def test_refresh_with_no_initial_selection_still_opens_current_directory(qt_app, tmp_path):
    root = tmp_path.resolve()
    with picker(root) as dialog:
        (root / "arrived.dcm").touch()
        dialog._refresh_directory()
        wait_until(lambda: not dialog._loading)
        assert not dialog.selected_paths() and dialog.open_button.isEnabled()
        dialog.open_button.click()
        wait_until(lambda: not dialog._loading)
        assert dialog.result() == QDialog.Accepted and dialog.paths == [str(root)]


@pytest.mark.parametrize("action", ["continue", "cancel", "navigate"])
def test_slow_confirmation_allows_cancel_and_ignores_superseded_response(
        qt_app, tmp_path, monkeypatch, action):
    tmp_path = tmp_path.resolve()
    source = tmp_path / "selected.dcm"
    source.touch()
    other = tmp_path / "another series"
    other.mkdir()
    main = current_thread()
    entered, release, done = Event(), Event(), Event()
    stat = Path.stat
    calls = []

    def blocked(path, *args, **kwargs):
        if path != source:
            return stat(path, *args, **kwargs)
        calls.append(current_thread())
        entered.set()
        if current_thread() is not main:
            release.wait(5)
        try:
            return stat(path, *args, **kwargs)
        finally:
            done.set()

    with picker(tmp_path) as dialog:
        dialog.view.selectRow(dialog.model.index(str(source)).row())
        monkeypatch.setattr(Path, "stat", blocked)
        tick = Event()
        try:
            dialog.open_button.click()
            wait_until(entered.is_set)
            assert main not in calls
            assert dialog.isVisible() and not dialog.open_button.isEnabled()
            assert dialog.cancel_button.isEnabled()
            QTimer.singleShot(0, tick.set)
            wait_until(tick.is_set)
            dialog.accept()  # No duplicate request.
            if action == "cancel":
                QTest.keyClick(dialog, Qt.Key_Escape)
                assert not dialog.isVisible()
            elif action == "navigate":
                dialog.navigate(str(other))
                wait_until(lambda: not dialog._loading)
                assert dialog.path_edit.text() == str(other)
        finally:
            release.set()
        wait_until(done.is_set)
        wait_until(lambda: not dialog._loading)
        dialog._finish_navigation()
        assert len(calls) == 1
        if action == "continue":
            assert dialog.result() == QDialog.Accepted
            assert dialog.paths == [str(source)]
        else:
            assert not dialog.paths and dialog.result() == QDialog.Rejected
            assert dialog.isVisible() == (action == "navigate")


@pytest.mark.parametrize("disappeared", [True, False])
def test_refresh_while_app_is_inactive_keeps_enter_on_the_same_action(
        qt_app, tmp_path, monkeypatch, disappeared):
    tmp_path = tmp_path.resolve()
    source = tmp_path / "selected.dcm"
    source.touch()
    (tmp_path / "unselected.dcm").touch()
    with picker(tmp_path) as dialog:
        dialog.view.selectRow(dialog.model.index(str(source)).row())
        dialog.open_button.setFocus(Qt.TabFocusReason)
        if disappeared:
            source.unlink()
        dialog._refresh_directory()
        assert dialog.focusWidget() is dialog
        # An inactive top-level retains its local focus target even though
        # none of its children currently holds application keyboard focus.
        with monkeypatch.context() as patch:
            patch.setattr(dialog, "hasFocus", lambda: False)
            wait_until(lambda: not dialog._loading)
        target = dialog.focusWidget()
        QTest.keyClick(target, Qt.Key_Return)
        wait_until(lambda: not dialog._loading)
        if disappeared:
            assert not dialog.paths and dialog.result() == QDialog.Rejected
            assert target is dialog.cancel_button
        else:
            assert dialog.paths == [str(source)] and dialog.result() == QDialog.Accepted
            assert target is dialog.open_button
        assert not dialog.isVisible()


@pytest.mark.parametrize("route", ["scan", "relocate"])
@pytest.mark.parametrize("kind", ["file", "directory", "stable"])
def test_import_scope_survives_handoff_to_scanner_and_relocation(
        qt_app, tmp_path, monkeypatch, route, kind):
    from voxplane.core import local_import
    from voxplane.core.workspace_document import load_referenced_series
    from voxplane.ui.dialogs import local_import_dialog
    from voxplane.ui.workers.dicom_scan_worker import DicomScanWorker
    from test_dicom_tags import make_dicom

    tmp_path = tmp_path.resolve()
    source = tmp_path / "target"
    if kind == "directory":
        source.mkdir()
    else:
        make_dicom(source)

    def confirm(dialog):
        dialog.show()
        wait_until(dialog.open_button.isEnabled)
        dialog.view.selectRow(dialog.model.index(str(source)).row())
        dialog.open_button.click()
        wait_until(lambda: not dialog._loading)
        assert dialog.result() == QDialog.Accepted
        return dialog.result()

    monkeypatch.setattr(LocalImportDialog, "exec", confirm)
    monkeypatch.setattr("voxplane.settings.dialog_locations.current_locations", lambda: None)
    selected = local_import_dialog.select_import_paths(str(tmp_path))
    assert list(map(Path, selected)) == [source]
    # A change after acceptance must never silently broaden the input set.
    if kind == "file":
        source.unlink()
        source.mkdir()
        make_dicom(source / "different.dcm", 2)
    elif kind == "directory":
        source.rmdir()
        make_dicom(source, 2)
    visits = []
    iterate = local_import._iter_visible_files

    def record(directory, **kwargs):
        visits.append(directory)
        return iterate(directory, **kwargs)

    monkeypatch.setattr(local_import, "_iter_visible_files", record)
    store = local_import.LocalImportStore()
    try:
        if route == "scan":
            success, errors = [], []
            worker = DicomScanWorker(selected, store)
            worker.failed.connect(errors.append)
            worker.finished.connect(success.append)
            worker.run()
            if kind == "stable":
                assert not errors and len(success) == 1 and len(success[0].series) == 1
                assert worker.recent_paths == [str(source)]
            else:
                assert not success and len(errors) == 1
                assert not worker.recent_paths
        else:
            def restore():
                return load_referenced_series({"series": []}, tmp_path / "saved.voxworkspace",
                                              store, extra_paths=selected)
            if kind == "stable":
                restore()
            else:
                with pytest.raises(local_import.ImportErrorDetail):
                    restore()
        assert not visits
    finally:
        store.cleanup()
