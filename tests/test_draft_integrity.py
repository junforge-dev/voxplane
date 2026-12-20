"""A feedback draft may only include the exact files the user reviewed."""
from email import policy
from email.parser import BytesParser
import os

import pytest

from test_dicom_tags import qt_app
from test_feedback_attachments import make_files
from test_workspace_persistence import populated_app
from voxplane.i18n.widgets import QFileDialog
from voxplane.ui.controller.feedback_controller import FeedbackController
from voxplane.ui.controller.settings_controller import SettingsController


def replace_bytes(path):
    info = path.stat()
    original = path.read_bytes()
    path.write_bytes(original[:-1] + b"!")
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    assert path.read_bytes() != original and path.stat().st_size == info.st_size


@pytest.mark.parametrize("stage", ["before", "dialog", "revoke", "reconfirm", "read"])
def test_local_draft_rechecks_the_bytes_and_original_consent(qt_app, tmp_path, monkeypatch, stage):
    from voxplane.ui.controller import feedback_controller

    controller = FeedbackController(SettingsController(path=False))
    files = make_files(tmp_path)
    controller.add_attachments(files)
    controller.setAttachmentsReviewed(True)
    target = tmp_path / "draft.eml"
    target.write_bytes(b"existing")

    def choose(*args):
        if stage in ("dialog", "reconfirm"):
            replace_bytes(files[1])
        if stage == "revoke":
            controller.setAttachmentsReviewed(False)
        if stage == "reconfirm":
            controller.setAttachmentsReviewed(True)
        return str(target), ""

    if stage == "before":
        replace_bytes(files[1])
    with monkeypatch.context() as patch:
        if stage == "read":
            original = feedback_controller.email_bytes

            def changed(*args, **kwargs):
                replace_bytes(files[1])
                return original(*args, **kwargs)

            patch.setattr(feedback_controller, "email_bytes", changed)
        patch.setattr(QFileDialog, "getSaveFileName", choose)
        controller.saveEmail("Title", "bug", "Body", False)
    assert target.read_bytes() == b"existing"
    assert not controller.attachmentsReviewed and controller.status
    controller.setAttachmentsReviewed(True)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(target), ""))
    controller.saveEmail("Title", "bug", "Body", False)
    message = BytesParser(policy=policy.default).parsebytes(target.read_bytes())
    assert [part.get_payload(decode=True) for part in message.iter_attachments()] == [
        path.read_bytes() for path in files]


def test_changed_attachment_never_reaches_the_system_composer(qt_app, tmp_path):
    controller = FeedbackController(SettingsController(path=False))
    files = make_files(tmp_path)
    controller.add_attachments(files)
    controller.setAttachmentsReviewed(True)
    replace_bytes(files[0])
    assert controller._checked_attachments() is None
    assert not controller.attachmentsReviewed


def test_local_draft_does_not_overwrite_an_image_after_workspace_change(qt_app, tmp_path, monkeypatch):
    app, series = populated_app(tmp_path)
    try:
        controller = app.feedbackController
        controller.add_attachments(make_files(tmp_path))
        controller.setAttachmentsReviewed(True)
        source = series.instances[0].path
        original = source.read_bytes()

        def choose(*args):
            from voxplane.i18n.widgets import QMessageBox
            doc = app.workspaceDocumentController
            monkeypatch.setattr(doc, "_ask_new_workspace", lambda: QMessageBox.Discard)
            assert doc.newWorkspace()
            return str(source), ""

        monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
        controller.saveEmail("Title", "bug", "Body", False)
        assert source.read_bytes() == original
        assert not controller.attachmentsReviewed
    finally:
        app.shutdown()
