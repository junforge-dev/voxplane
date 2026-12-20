"""A failed anonymous report must not display free-form exception contents."""
import errno

import pytest

from test_dicom_tags import qt_app, wait_until
from test_workspace_persistence import draw_length, populated_app
from voxplane.i18n import localize, message
from voxplane.qt_export.measurement_report import pdf_bytes
from voxplane.ui.controller import measurement_report_controller as reports
from voxplane.ui.controller import report_preview_controller as previews


def fail_write(*args, **kwargs):
    raise OSError(errno.EIO, "PRIVATE OS DETAIL", "PRIVATE PATH")


@pytest.mark.parametrize("identifier", ["M001", "M1024", "QA", "PRIVATE SOURCE", "M001 PRIVATE", "M١٢٣"])
def test_anonymous_report_preserves_only_generated_result_labels(identifier):
    from voxplane.ui.report_errors import report_error
    exc = ValueError(message("report.analysisUnavailable", id=identifier, detail="PRIVATE"))
    text = localize(report_error(exc))
    assert "PRIVATE" not in text
    assert (identifier in text) == (identifier in {"M001", "M1024", "QA"})


def test_report_preflight_does_not_repeat_an_arbitrary_exception(qt_app, tmp_path, monkeypatch):
    app, _ = populated_app(tmp_path)
    try:
        def fail(*args, **kwargs):
            raise ValueError("PRIVATE SOURCE DETAIL")
        report = app.exportController.measurementReport
        monkeypatch.setattr(reports, "capture_results", fail)
        assert not report.export_to(tmp_path / "missing.csv", anonymous=True)
        assert report.isError and report.message and "PRIVATE" not in report.message
    finally:
        app.shutdown()


@pytest.mark.parametrize("file_format,stage", [("csv", "write"), ("pdf", "write"), ("pdf", "build")])
def test_anonymous_report_failure_keeps_target_and_hides_details(qt_app, tmp_path, monkeypatch, file_format, stage):
    app, _ = populated_app(tmp_path)
    try:
        draw_length(app.workspaceController.activeViewport)
        report = app.exportController.measurementReport
        target = tmp_path / ("untouched." + file_format)
        target.write_bytes(b"original")
        def fail_render(*args, **kwargs):
            raise ValueError("PRIVATE SOURCE DETAIL")
        if stage == "write":
            monkeypatch.setattr(reports, "atomic_write", fail_write)
        else:
            monkeypatch.setattr(reports, "pdf_bytes", fail_render)
        assert report.export_to(target, format=file_format, anonymous=True)
        wait_until(lambda: not report.busy)
        assert report.isError and report.message and "PRIVATE" not in report.message
        assert not report.resultPath and target.read_bytes() == b"original"
    finally:
        app.shutdown()


@pytest.mark.parametrize("stage", ["temporary", "save", "guard"])
def test_preview_failures_do_not_show_paths_or_guard_details(qt_app, tmp_path, monkeypatch, stage):
    preview = previews.ReportPreviewController()
    target = tmp_path / "report.pdf"
    target.write_bytes(b"original")
    def guard():
        if stage == "guard":
            raise ValueError("PRIVATE SOURCE DETAIL")
    try:
        if stage == "temporary":
            monkeypatch.setattr(previews, "TemporaryDirectory", fail_write)
            assert not preview.set_pdf(pdf_bytes([])) and not preview.ready
        else:
            assert preview.set_pdf(pdf_bytes([]), guard=guard)
            if stage == "save":
                monkeypatch.setattr(previews, "atomic_write", fail_write)
            assert not preview.save_to(target) and preview.ready
        assert preview.error and "PRIVATE" not in preview.error
        assert target.read_bytes() == b"original"
    finally:
        preview.clear()
