"""A completed measurement must count exactly once across save or close decisions."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from test_dicom_tags import qt_app, wait_until
from test_workspace_persistence import draw_length
from test_workspace_retained_tabs import edited
from voxplane.i18n.widgets import QMessageBox


def named(edited, tmp_path):
    app, _ = edited
    doc = app.workspaceDocumentController
    ws = app.workspaceController
    ws.activeViewport._measure_controller.clear_all()
    assert ws.activeTab._edit_history.capture()
    assert not ws.activeViewport._measure_controller._measurements
    path = tmp_path / "baseline.voxworkspace"
    assert doc.save_to(path)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert not doc.dirty and not doc.isError
    return doc, ws, path


@pytest.mark.parametrize("transition", ["new", "open", "exit"])
def test_immediate_transition_asks_about_last_mark(edited, tmp_path, monkeypatch, transition):
    doc, ws, path = named(edited, tmp_path)
    before = path.read_bytes()
    asked = []

    def cancel(*args):
        asked.append(True)
        return QMessageBox.Cancel

    def cancel_exit():
        asked.append(True)
        return "cancel", False

    monkeypatch.setattr(doc, "_ask_new_workspace", cancel)
    monkeypatch.setattr(QMessageBox, "question", cancel)
    monkeypatch.setattr(doc, "_ask_exit_behavior", cancel_exit)
    view = ws.activeViewport
    mark = draw_length(view)
    if transition == "new":
        accepted = doc.newWorkspace()
    elif transition == "open":
        accepted = doc._confirm_replace(str(path))
    else:
        accepted = doc.requestClose()
    assert not accepted and asked == [True]
    assert doc.dirty and ws.activeViewport is view
    assert mark in view._measure_controller._measurements
    assert not doc._quit_approved and path.read_bytes() == before


@pytest.mark.parametrize("new", [False, True])
def test_immediate_save_includes_last_mark_without_a_spurious_edit(edited, tmp_path, monkeypatch, new):
    doc, ws, path = named(edited, tmp_path)
    before = ws.activeTab
    pending = hold_save(doc, monkeypatch)
    mark = draw_length(ws.activeViewport)
    if new:
        doc._save_before_transition(new=True)
    else:
        assert doc.save_to(path)
    # Give the event loop a chance to record the completed edit before
    # the worker returns. It was already part of the captured file.
    wait_until(lambda: not before._edit_history._timer.isActive())
    finish_save(doc, pending)
    assert not doc.dirty and not doc.isError
    if new:
        assert not ws.tabs
    else:
        assert before is ws.activeTab and before._edit_history.canUndo
    assert doc.restore_from(path)
    wait_until(lambda: not doc.busy and ws.activeViewport is not None, timeout=15000)
    assert not doc.isError and ws.activeTab is not before
    assert mark in ws.activeViewport._measure_controller._measurements


def hold_save(doc, monkeypatch):
    pending = []
    original = doc._submit

    def submit(function, kind):
        if kind != "save":
            return original(function, kind)
        pending.append(function)
        return True

    monkeypatch.setattr(doc, "_submit", submit)
    return pending


def finish_save(doc, pending):
    save, = pending
    assert doc.busy
    with ThreadPoolExecutor(max_workers=1) as pool:
        doc._accept(pool.submit(save).result(timeout=15))


def test_save_returns_before_next_edit_timer_without_leaving_the_tab(edited, tmp_path, monkeypatch):
    doc, ws, _ = named(edited, tmp_path)
    pending = hold_save(doc, monkeypatch)
    before = ws.activeTab
    doc._save_before_transition(new=True)
    mark = draw_length(ws.activeViewport)
    # The save completion can arrive before the zero-delay undo timer.
    finish_save(doc, pending)
    assert doc.dirty and not doc.busy and not doc._new_after_save
    assert ws.activeTab is before and mark in ws.activeViewport._measure_controller._measurements
