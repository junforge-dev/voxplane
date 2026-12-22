"""A suffix added by the application can change the dialog's destination."""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from test_dicom_tags import qt_app, wait_until
from test_workspace_persistence import draw_length, populated_app
from voxplane.i18n.widgets import QFileDialog, QMessageBox


@pytest.mark.parametrize("name", ["review", "review.9"])
@pytest.mark.parametrize("choose", ["yes", "no", "escape", "switch"])
def test_workspace_overwrite_uses_completed_filename(qt_app, tmp_path, monkeypatch, name, choose):
    app, _ = populated_app(tmp_path)
    doc = app.workspaceDocumentController
    target = tmp_path / (name + ".voxworkspace")
    target.write_bytes(b"previous")
    seen = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(tmp_path / name), ""))

    def confirm(box):
        seen.append((box.text(), box.textFormat(), box.standardButton(box.defaultButton())))
        if choose == "switch":
            app._series_catalog.replace(None)
        if choose == "escape":
            return 0
        return int(QMessageBox.No if choose == "no" else QMessageBox.Yes)

    monkeypatch.setattr(QMessageBox, "exec", confirm)
    try:
        result = doc.saveAs()
        wait_until(lambda: not doc.busy, timeout=15000)
        assert (target.read_bytes() != b"previous") == (choose == "yes")
        assert result == (choose == "yes")
        assert len(seen) == 1
        text, fmt, default = seen[0]
        assert target.name in text and fmt == Qt.PlainText and default == QMessageBox.No
        assert not (tmp_path / name).exists()
    finally:
        app.shutdown()


@pytest.mark.parametrize("name,extension,completed", [
    ("report", ".csv", "report.csv"),
    ("report.2026", ".pdf", "report.2026.pdf"),
    ("report.PDF", ".pdf", "report.PDF"),
    ("demo.VOXWORKSPACE", ".voxworkspace", "demo.VOXWORKSPACE"),
    ("screenshot.JPEG", ".jpg", "screenshot.JPEG"),
    ("screenshot", ".png", "screenshot.png"),
])
def test_new_or_explicit_name_gets_no_extra_prompt(qt_app, tmp_path, monkeypatch, name, extension, completed):
    selected = tmp_path / name
    # If the picker returned the exact name, it already checked any existing file.
    if name == completed:
        selected.write_bytes(b"already confirmed by picker")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(selected), ""))
    monkeypatch.setattr(QMessageBox, "exec", lambda _: pytest.fail("unexpected second confirmation"))
    actual = QFileDialog.getSavePath(None, "Save", "", "", extension,
                                     only_if_missing=extension in (".jpg", ".png"))
    assert actual == str(tmp_path / completed)


@pytest.mark.parametrize("action", ["replace", "escape", "changed"])
def test_pdf_checks_the_preview_again_after_overwrite_prompt(qt_app, tmp_path, monkeypatch, action):
    from voxplane.qt_export.measurement_report import pdf_bytes
    from voxplane.ui.controller.report_preview_controller import ReportPreviewController

    preview = ReportPreviewController()
    original = pdf_bytes([], content={"title": "Original"})
    assert preview.set_pdf(original)
    selected = tmp_path / "review & details"
    target = selected.with_suffix(".pdf")
    target.write_bytes(b"keep this report")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(selected), ""))

    def confirm(box):
        if action == "changed":
            assert preview.set_pdf(pdf_bytes([], content={"title": "Next"}))
        return 0 if action == "escape" else int(QMessageBox.Yes)

    monkeypatch.setattr(QMessageBox, "exec", confirm)
    assert preview.save() == (action == "replace")
    assert target.read_bytes() == (original if action == "replace" else b"keep this report")
    assert not selected.exists()


@pytest.mark.parametrize("action,ext", [
    ("report", "csv"), ("report", "pdf"), ("inventory", "csv"), ("preview", "pdf"),
    ("quality", "pdf"), ("image", "png"), ("image", "jpg"), ("direct", "png"), ("direct", "jpg"),
])
def test_decline_new_export_target(qt_app, tmp_path, monkeypatch, action, ext):
    from voxplane.settings.screenshot_presets import validate_options
    from voxplane.qt_export.measurement_report import pdf_bytes
    from voxplane.ui.controller.report_preview_controller import ReportPreviewController
    from voxplane.ui.controller.viewport.controller.water_qa_controller import WaterQaController

    app, _ = populated_app(tmp_path)
    destination = tmp_path / ("image & report." + ext)
    destination.write_bytes(b"keep this file")
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *args: (str(destination.with_suffix("")), ""))
    texts = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: texts.append(box.text()) or int(QMessageBox.No))
    export = app.exportController
    try:
        if action in ("inventory", "report"):
            draw_length(app.workspaceController.activeViewport)
            if action == "inventory":
                inv = app.workspaceResults
                inv.refresh("study")
                inv.select([r["key"] for r in inv.rows])
                inv.saveCsv()
                wait_until(lambda: not inv.report.busy, timeout=15000)
            else:
                export.measurementReport.exportReport(ext, False, True, False)
                wait_until(lambda: not export.measurementReport.busy, timeout=15000)
        elif action == "preview":
            preview = ReportPreviewController()
            assert preview.set_pdf(pdf_bytes([], content={"title": "Study"}))
            assert not preview.save()
        elif action == "quality":
            qa = WaterQaController("CT")
            monkeypatch.setattr(qa, "_write_report", lambda *a, **k: pytest.fail("unexpected write"))
            qa._save_report_snapshot({"report_kind": "water", "slice_number": 1})
        else:
            options = validate_options({"format": "jpeg" if ext == "jpg" else "png", "revealAfter": False})
            if action == "image":
                image = QImage(8, 8, QImage.Format_RGB32)
                image.fill(0xff887766)
                export.screenshotPreview.set_image(image, options, tmp_path / "sample")
                assert not export.screenshotPreview.save()
            else:
                monkeypatch.setattr(export, "_visible_frames", lambda _: ())
                monkeypatch.setattr(export, "_capture_current", lambda: pytest.fail("unexpected capture"))
                export.exportScreenshot(None, None, options)
        assert destination.read_bytes() == b"keep this file"
        assert len(texts) == 1 and destination.name in texts[0]
    finally:
        app.shutdown()
