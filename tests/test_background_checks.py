"""No real mail client, external service or user file is involved."""
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QDialog

from test_dicom_tags import qt_app, wait_until
from test_favorite_directories import panel
from test_import_selection import picker
from test_task_submission import reject_start
from test_workspace_retained_tabs import edited
from voxplane.i18n import localize, message
from voxplane.ui.controller import feedback_controller as feedback


@pytest.mark.parametrize("error", [RuntimeError, OSError, MemoryError])
def test_feedback_thread_can_retry_without_handoff_on_error(qt_app, tmp_path, monkeypatch, error):
    path = tmp_path / "example.png"
    path.write_bytes(b"synthetic")
    ctl = feedback.FeedbackController(None)
    opened = []
    monkeypatch.setattr(feedback, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(feedback, "windows_compose", lambda *args: opened.append(args[-1]) or "cancelled")
    ctl.add_attachments([path])
    ctl.setAttachmentsReviewed(True)
    try:
        original = feedback.Thread
        monkeypatch.setattr(feedback, "Thread", lambda **kw: original(name="draft-review", **kw))
        with reject_start(monkeypatch, "draft-review", error):
            ctl._compose_attachments("test", "test")
        assert not ctl.busy and not opened and ctl.status == message("errors.workerStart")
        ctl._compose_attachments("test", "test")
        wait_until(lambda: not ctl.busy)
        assert opened == [[path]] and ctl.status == message("feedback.mailCancelled")
    finally:
        ctl.shutdown()


@pytest.mark.parametrize("error", [RuntimeError, OSError, MemoryError])
def test_recent_check_rejection_does_not_claim_existing_file_is_missing(edited, tmp_path, monkeypatch, error):
    app, _ = edited
    doc = app.workspaceDocumentController
    path = tmp_path / "existing.voxworkspace"
    path.write_bytes(b"stand-in")
    doc._remember_recent(path)
    checks = doc._recent_checks
    wait_until(lambda: not checks._pending and not checks._running)
    asked = []
    monkeypatch.setattr(doc, "_confirm_replace", lambda path: asked.append(path) or False)
    with reject_start(monkeypatch, "recent-workspace", error):
        assert doc.openRecent(str(path))
    wait_until(lambda: not doc.busy)
    assert not asked and not checks._pending and not checks._running
    assert not doc.recentWorkspaces[0]["missing"] and doc.isError
    assert doc.message == message("errors.workerStart")
    assert doc.openRecent(str(path))
    wait_until(lambda: not doc.busy)
    assert asked == [str(path)] and not doc.isError


@pytest.mark.parametrize("error", [RuntimeError, OSError, MemoryError])
def test_favorite_rejection_can_retry(qt_app, tmp_path, monkeypatch, error):
    ctl = panel(tmp_path / "favorites.json")
    fav = ctl.favoriteDirectories
    with reject_start(monkeypatch, "favorite-directory", error):
        assert not fav.requestAdd(str(tmp_path))
    assert not fav.busy and fav.isError and not fav.items
    assert fav.requestAdd(str(tmp_path))
    wait_until(lambda: not fav.busy)
    assert not fav.isError and len(fav.items) == 1


@pytest.mark.parametrize("error", [RuntimeError, OSError, MemoryError])
@pytest.mark.parametrize("stage", ["directory", "selection"])
def test_picker_remains_open_when_check_cannot_start(qt_app, tmp_path, monkeypatch, stage, error):
    root = tmp_path.resolve()
    picked = root / "retry.dcm"
    picked.touch()
    with picker(root) as dialog:
        if stage == "directory":
            dialog.path_edit.setText(str(picked))
        else:
            dialog.view.selectRow(dialog.model.index(str(picked)).row())
        with reject_start(monkeypatch, "import-" + stage, error):
            dialog.open_button.click()
        wait_until(lambda: not dialog._loading)
        assert dialog.isVisible() and not dialog.paths and dialog.open_button.isEnabled()
        assert dialog.selection_label.text() == localize(message("errors.workerStart"))
        dialog.open_button.click()
        wait_until(lambda: not dialog._loading)
        assert dialog.result() == QDialog.Accepted and dialog.paths == [str(picked)]
