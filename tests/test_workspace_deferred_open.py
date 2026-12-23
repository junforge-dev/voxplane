"""Edits belong to the visible tabs until the incoming workspace replaces them."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from shutil import copytree
from threading import Event

import pytest

from test_dicom_tags import qt_app, wait_until
from test_workspace_pending_edits import finish_save, hold_save, named
from test_workspace_persistence import draw_length
from test_workspace_retained_tabs import edited
from voxplane.i18n.widgets import QMessageBox
from voxplane.ui.controller import recent_workspace_checks
from voxplane.ui.dialogs import local_import_dialog


def pending_target(tmp_path):
    fixture = Path(__file__).parent / "fixtures/upgrades/v2.5.0"
    document = json.loads((fixture / "workspace.voxworkspace").read_bytes())
    root = tmp_path / "other"
    root.mkdir()
    for record in document["series"]:
        for source in record["sources"]:
            source["path"] = str(root / source["relative"])
    target = root / "other.voxworkspace"
    target.write_text(json.dumps(document), encoding="utf-8")
    relocated = copytree(fixture / "images", tmp_path / "elsewhere")
    return target, relocated


def answer_prompt(monkeypatch, answer):
    calls = []

    def question(*args):
        calls.append(True)
        return answer

    monkeypatch.setattr(QMessageBox, "question", question)
    return calls


@pytest.mark.parametrize("outcome", ["ready", "cancel", "missing", "remove", "clear"])
@pytest.mark.parametrize("when", ["before", "during"])
def test_recent_check_preserves_completed_edit(edited, tmp_path, monkeypatch, when, outcome):
    doc, ws, current = named(edited, tmp_path)
    original = current.read_bytes()
    other = tmp_path / "other.voxworkspace"
    if outcome != "missing":
        other.write_bytes(original)
    doc._remember_recent(other)
    wait_until(lambda: not doc._recent_checks._pending, timeout=15000)
    assert not doc.dirty and doc.hasContent
    tab = ws.activeTab
    asked = answer_prompt(monkeypatch, QMessageBox.Cancel)
    check = recent_workspace_checks._check_file
    proceed = Event()

    def inspect(*args):
        proceed.wait(timeout=15)
        check(*args)

    monkeypatch.setattr(recent_workspace_checks, "_check_file", inspect)
    try:
        if when == "before":
            mark = draw_length(ws.activeViewport)
        assert doc.openRecent(str(other)) and doc.busy
        if when == "during":
            mark = draw_length(ws.activeViewport)
        wait_until(lambda: not tab._edit_history._timer.isActive())
        assert tab._edit_history.canUndo
        if outcome == "cancel":
            doc.cancel()
        elif outcome == "remove":
            assert doc.removeRecent(str(other))
        elif outcome == "clear":
            assert doc.clearRecent()
    finally:
        proceed.set()
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.dirty and doc._recovery_dirty and ws.activeTab is tab
    assert mark in ws.activeViewport._measure_controller._measurements
    assert asked == ([True] if outcome == "ready" else [])
    assert current.read_bytes() == original and doc.path == str(current)


@pytest.mark.parametrize("timer", [True, False])
@pytest.mark.parametrize("outcome", ["ready", "failed", "canceled"])
def test_changes_while_loading_survive(edited, tmp_path, monkeypatch, timer, outcome):
    doc, ws, current = named(edited, tmp_path)
    tab = ws.activeTab
    before = current.read_bytes()
    loads = []
    monkeypatch.setattr(doc, "_submit", lambda job, kind: loads.append(job) or True)
    assert doc.restore_from(current)
    mark = draw_length(ws.activeViewport)
    if timer:
        wait_until(lambda: not tab._edit_history._timer.isActive())
    if outcome == "failed":
        doc._accept(dict(kind="load", error="failed"))
    else:
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(loads.pop()).result(timeout=15)
            if outcome == "canceled":
                doc.cancel()
            doc._accept(result)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.dirty and doc.isError and not doc.restoring
    assert ws.activeTab is tab and mark in ws.activeViewport._measure_controller._measurements
    assert before == current.read_bytes()
    assert doc.message


def test_last_montage_frame_does_not_cancel_an_approved_open(edited, tmp_path, monkeypatch):
    doc, ws, current = named(edited, tmp_path)
    app, record = edited
    app.panelController.openSeriesView(record.series_instance_uid, "montage")
    wait_until(lambda: ws.activeTabType == "montage" and ws.activeLoadState.status == "ready")
    loads = []
    monkeypatch.setattr(doc, "_submit", lambda job, kind: loads.append(job) or True)
    assert doc.restore_from(current)
    ws.activeViewport.displayStateChanged.emit()
    with ThreadPoolExecutor(max_workers=1) as pool:
        doc._accept(pool.submit(loads.pop()).result(timeout=15))
    wait_until(lambda: not doc.busy, timeout=15000)
    assert not doc.isError and ws.activeTabType == "2d"


def test_save_does_not_overwrite_pending_workspace(edited, tmp_path):
    doc, ws, current = named(edited, tmp_path)
    target, _ = pending_target(tmp_path)
    before = target.read_bytes()
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.hasMissingSources
    mark = draw_length(ws.activeViewport)
    ok = doc.save_to(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert before == target.read_bytes()
    assert not ok and doc.isError and doc.dirty
    assert doc.hasMissingSources and mark in ws.activeViewport._measure_controller._measurements


@pytest.mark.parametrize("action", ["skip", "locate"])
@pytest.mark.parametrize("answer", ["cancel", "discard", "save", "clean", "already_asked"])
def test_missing_offer_covers_only_previous_edits(edited, tmp_path, monkeypatch, action, answer):
    doc, ws, current = named(edited, tmp_path)
    old = current.read_bytes()
    target, relocated = pending_target(tmp_path)
    other = target.read_bytes()
    tab = ws.activeTab
    decision = {"cancel": QMessageBox.Cancel, "save": QMessageBox.Save}.get(answer, QMessageBox.Discard)
    asked = answer_prompt(monkeypatch, decision)
    monkeypatch.setattr(local_import_dialog, "select_import_paths", lambda: [str(relocated)])
    if answer == "already_asked":
        draw_length(ws.activeViewport)
        assert doc._confirm_replace(target)
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.hasMissingSources and ws.activeTab is tab
    if answer not in {"clean", "already_asked"}:
        mark = draw_length(ws.activeViewport)
        if action == "locate":
            wait_until(lambda: doc.dirty)
    if action == "skip":
        doc.skipMissing()
    else:
        doc.locateMissing()
    wait_until(lambda: not doc.busy, timeout=15000)
    assert target.read_bytes() == other
    assert asked == ([] if answer == "clean" else [True])
    assert (current.read_bytes() != old) == (answer == "save")
    if answer == "cancel":
        assert doc.dirty and ws.activeTab is tab and doc.hasMissingSources
        assert mark in ws.activeViewport._measure_controller._measurements
    else:
        assert ws.activeTab is not tab and not doc.hasMissingSources
        if action == "locate":
            assert not doc.isError and ws.activeTab is not None
        if answer == "save":
            assert doc.restore_from(current)
            wait_until(lambda: not doc.busy, timeout=15000)
            assert mark in ws.activeViewport._measure_controller._measurements


@pytest.mark.parametrize("outcome", ["error", "another_edit"])
def test_failed_or_outdated_save_cannot_resume_later(edited, tmp_path, monkeypatch, outcome):
    doc, ws, current = named(edited, tmp_path)
    tab = ws.activeTab
    target, relocated = pending_target(tmp_path)
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.hasMissingSources
    asked = answer_prompt(monkeypatch, QMessageBox.Save)
    saves = hold_save(doc, monkeypatch)
    mark = draw_length(ws.activeViewport)
    monkeypatch.setattr(local_import_dialog, "select_import_paths", lambda: [str(relocated)])
    doc.locateMissing()
    assert asked == [True] and len(saves) == 1
    if outcome == "error":
        saves.clear()
        doc._accept(dict(kind="save", error="failed"))
    else:
        ws.activeViewport._measure_controller.clear_all()
        finish_save(doc, saves)
        saves.clear()
    assert doc.dirty and not doc.busy and doc.hasMissingSources and ws.activeTab is tab
    assert (mark in ws.activeViewport._measure_controller._measurements) == (outcome == "error")
    assert doc.save_to(current)
    finish_save(doc, saves)
    assert not doc.busy and not doc.dirty and doc.hasMissingSources and ws.activeTab is tab


def test_picker_return_must_match_the_original_offer(edited, tmp_path, monkeypatch):
    doc, ws, current = named(edited, tmp_path)
    target, relocated = pending_target(tmp_path)
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.hasMissingSources

    def select():
        # Simulate a different workspace load completing in the native picker.
        assert doc.restore_from(current)
        wait_until(lambda: not doc.busy, timeout=15000)
        assert not doc.hasMissingSources and not doc.isError
        return [str(relocated)]

    monkeypatch.setattr(local_import_dialog, "select_import_paths", select)
    doc.locateMissing()
    assert not doc.busy and doc.path == str(current) and ws.activeTab is not None


@pytest.mark.parametrize("previous_copy", [False, True])
def test_recovery_continues_for_current_tabs_while_another_document_waits(edited, tmp_path, previous_copy):
    doc, ws, current = named(edited, tmp_path)
    assert doc.setAutomaticRecovery(True)
    doc._autosave.stop()
    backup = Path(doc.recoveryPath)
    if previous_copy:
        assert doc.save_to(backup, recovery=True)
        wait_until(lambda: not doc.busy, timeout=15000)
    old = backup.read_bytes() if previous_copy else None
    original = current.read_bytes()
    target, _ = pending_target(tmp_path)
    other = target.read_bytes()
    tab = ws.activeTab
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.hasMissingSources and not doc.recoveryAvailable
    pending = doc._pending
    mark = draw_length(ws.activeViewport)
    wait_until(lambda: doc.dirty)
    assert doc.recoveryState == "pending"
    doc._autosave.timeout.emit()
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc._pending is pending and ws.activeTab is tab and doc.dirty
    assert current.read_bytes() == original and target.read_bytes() == other
    assert doc.recoveryState == "saved" and backup.read_bytes() != old
    assert doc.restore_from(backup)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert mark in ws.activeViewport._measure_controller._measurements


@pytest.mark.parametrize("alias", [False, True])
@pytest.mark.parametrize("discard", [False, True])
def test_only_an_explicit_discard_removes_a_pending_recovery(edited, tmp_path, alias, discard, monkeypatch):
    from voxplane.i18n import message

    doc, ws, current = named(edited, tmp_path)
    assert doc.setAutomaticRecovery(True)
    doc._autosave.stop()
    backup = Path(doc.recoveryPath)
    assert doc.save_to(backup, recovery=True)
    wait_until(lambda: not doc.busy, timeout=15000)
    original = backup.read_bytes()
    target, moved = pending_target(tmp_path)
    assert doc.restore_from(target, extra_paths=[moved])
    wait_until(lambda: not doc.busy, timeout=15000)
    assert not doc.isError and doc._owns_recovery
    requested = target.parent / ".." / backup.name if alias else backup
    # Missing sources belong to the recovery copy. The live document must
    # remain independently writable or a failed autosave could mask the bug.
    _, record = edited
    for item in record.instances:
        item.path.unlink()
    assert doc.restore_from(requested)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.hasMissingSources and doc.recoveryAvailable
    assert doc.recoveryStatusText == message("workspace.recovery.waitingForSources")
    doc.mark_dirty()
    doc._autosave.timeout.emit()
    assert not doc.busy and doc.dirty and doc.hasMissingSources
    assert backup.read_bytes() == original
    if discard:
        doc.discardRecovery()
        assert not doc.hasMissingSources and not backup.exists() and not doc.recoveryAvailable
        assert doc.dirty and ws.activeTab is not None
    else:
        monkeypatch.setattr(doc, "_ask_new_workspace", lambda: QMessageBox.Discard)
        assert doc.newWorkspace()
        assert backup.read_bytes() == original and doc.recoveryAvailable
