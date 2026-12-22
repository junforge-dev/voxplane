"""A rejected thread start must never leave a write armed for the user's next retry."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
import sys
from threading import Thread
from types import SimpleNamespace
from weakref import ref

import pytest
from PySide6.QtCore import QObject

from test_dicom_results_controller import DicomResultsController, source, workspace_for
from test_dicom_tags import qt_app, wait_until
from test_local_segmentation_controller import integrated
from test_mpr_voi_controller import draw, setup_voi
from test_workspace_retained_tabs import edited
from voxplane.core.workspace_document import read_document
from voxplane.i18n import message
from voxplane.i18n.messages import error_message
from voxplane.ui.background import submit_job
from voxplane.ui.controller.ct_analysis_controller import CtAnalysisController
from voxplane.ui.controller.ct_batch_controller import CtBatchController
from voxplane.ui.controller.retired_imports import RetiredImports


@contextmanager
def reject_start(monkeypatch, prefix, error=RuntimeError):
    # Fail *after* submit has queued the work. Rejecting submit itself would
    # miss a stale write dispatched by the next successful thread start.
    original = Thread.start
    rejected = []

    def start(thread, *args, **kwargs):
        if thread.name.startswith(prefix) and not rejected:
            rejected.append(thread.name)
            raise error("private-source-name")
        return original(thread, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Thread, "start", start)
        yield
    assert len(rejected) == 1


@pytest.mark.parametrize("error", [RuntimeError, OSError, MemoryError])
def test_rejected_worker_keeps_neither_the_operation_nor_its_inputs(monkeypatch, error):
    calls, results = [], []

    class Operation:
        def __call__(self):
            calls.append("old")

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="submission-check") as pool:
        work = Operation()
        retained = ref(work)
        with reject_start(monkeypatch, "submission-check", error):
            assert submit_job(pool, work, results.append) is None
        del work
        assert retained() is None
        failed, = results
        expected = "errors.outOfMemory" if error is MemoryError else "errors.workerStart"
        assert error_message(failed.exception()).key == expected
        retry = submit_job(pool, lambda: calls.append("retry"), results.append)
        retry.result(timeout=10)
    assert results == [failed, retry] and calls == ["retry"]


@pytest.mark.parametrize("action", ["save", "recovery", "open"])
def test_workspace_stays_editable_and_does_not_retry_the_old_target(edited, tmp_path, monkeypatch, action):
    app, _ = edited
    doc = app.workspaceDocumentController
    tab = app.workspaceController.activeTab
    old = tmp_path / "old.voxworkspace"
    old.write_bytes(b"other work")
    recovery = Path(doc.recoveryPath)
    with reject_start(monkeypatch, "workspace-files"):
        if action == "save":
            monkeypatch.setattr(doc, "_choose_save_path", lambda: old)
            doc._save_before_transition(new=True)
        elif action == "open":
            assert not doc.restore_from(old)
        else:
            assert not doc.save_to(recovery, recovery=True)
    assert not doc.busy and doc.isError and doc.dirty and doc.canSave
    assert not doc._recovery_owner.isLocked()
    assert message("errors.workerStart") in doc.message
    assert app.workspaceController.activeTab is tab
    other = tmp_path / "retry.voxworkspace"
    assert doc.save_to(other)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert not doc.isError and not doc.dirty and read_document(other)["tabs"]
    assert app.workspaceController.activeTab is tab
    assert old.read_bytes() == b"other work" and not recovery.exists()


def test_rejected_decode_keeps_closed_tab_and_its_measurement(edited, monkeypatch):
    from voxplane.ui.controller import workspace_document_controller as workspace_files

    app, _ = edited
    doc, ws = app.workspaceDocumentController, app.workspaceController
    assert ws.closeTab(ws.activeTabId)
    monkeypatch.setattr(workspace_files, "needs_background_decode", lambda _: True)
    with reject_start(monkeypatch, "workspace-files", OSError):
        assert not doc.reopenLastClosed()
    assert not doc.busy and doc.isError and doc.closedTabCount == 1 and not ws.tabs
    assert doc.reopenLastClosed()
    wait_until(lambda: not doc.busy, timeout=15000)
    assert not doc.isError and not doc.closedTabCount
    assert len(ws.activeViewport._measure_controller._measurements) == 1


def test_report_failure_preserves_previous_file_and_status(edited, tmp_path, monkeypatch):
    app, _ = edited
    report = app.exportController.measurementReport
    previous = tmp_path / "previous.csv"
    previous.write_bytes(b"previous report")
    with reject_start(monkeypatch, "measurement-report"):
        assert not report.export_to(previous)
    assert not report.busy and report.isError and not report.resultPath
    assert report.message == message("errors.workerStart")
    dest = tmp_path / "retry.csv"
    assert report.export_to(dest)
    wait_until(lambda: not report.busy, timeout=15000)
    assert not report.isError and report.resultPath == str(dest)
    assert dest.stat().st_size > 0 and b"PRIVATE-ID" not in dest.read_bytes()
    assert previous.read_bytes() == b"previous report"


def test_results_write_rejection_does_not_publish_on_retry(qt_app, source, tmp_path, monkeypatch):
    workspace, catalog, _ = workspace_for(*source)
    ctl = DicomResultsController(workspace, catalog)
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    try:
        with reject_start(monkeypatch, "dicom-results"):
            assert not ctl.export_to(first)
        assert not ctl.busy and ctl.isError and not ctl.resultPath
        assert message("errors.workerStart") in ctl.message
        assert ctl.export_to(second)
        wait_until(lambda: not ctl.busy, timeout=15000)
        assert not ctl.isError and list(second.iterdir())
        assert not list(first.iterdir())
    finally:
        ctl.shutdown()


def test_rejected_voi_calculation_can_be_recomputed(setup_voi, monkeypatch):
    controller, view, _ = setup_voi
    draw(controller, view)
    controller._timer.stop()
    with reject_start(monkeypatch, "mpr-voi"):
        controller._launch()
    assert not controller.busy and not controller.evaluations
    assert controller.error == message("errors.workerStart")
    controller.setThreshold(25.)
    wait_until(lambda: not controller.busy)
    assert not controller.error and len(controller.evaluations) == 1


def test_batch_does_not_collect_a_rejected_selection(qt_app, tmp_path, monkeypatch):
    controller = CtBatchController(root=tmp_path)
    calls = []

    def collect(cancel):
        calls.append(cancel)
        raise InterruptedError()

    try:
        with reject_start(monkeypatch, "ct-batch"):
            assert not controller.prepareSelection(collect)
        assert not controller.busy and controller.stateSnapshot["status"] == "failed"
        assert controller.stateSnapshot["error"] == "worker" and not calls
        assert controller.prepareSelection(collect)
        wait_until(lambda: not controller.busy)
        assert controller.stateSnapshot["status"] == "cancelled" and len(calls) == 1
    finally:
        controller.shutdown()


def test_install_retries_once_without_running_a_rejected_task(qt_app, tmp_path, monkeypatch):
    from voxplane.infrastructure import managed_ai

    controller = CtAnalysisController(None, None, root=tmp_path)
    calls = []
    monkeypatch.setattr(managed_ai, "install", lambda *a, **k: calls.append(True))
    try:
        with reject_start(monkeypatch, "ct-analysis"):
            controller.install("radiomics")
        assert not controller.busy and controller.statusMessage == message("errors.workerStart")
        assert not calls
        controller.install("radiomics")
        wait_until(lambda: not controller.busy)
        assert calls == [True]
    finally:
        controller.shutdown()


def test_segmentation_probe_rejection_and_retry(integrated, monkeypatch):
    from voxplane.ui.controller import local_segmentation_controller as segmentation

    controller, *_ = integrated
    calls = []

    def cancel_probe(*args, **kwargs):
        calls.append(True)
        raise InterruptedError()

    monkeypatch.setattr(controller, "_configuration", lambda: (sys.executable, ""))
    monkeypatch.setattr(segmentation, "run_process", cancel_probe)
    with reject_start(monkeypatch, "local-segmentation"):
        controller.checkEnvironment()
    assert not controller.busy and controller.environmentState == "error"
    assert controller.environmentMessage == message("errors.workerStart")
    controller.checkEnvironment()
    wait_until(lambda: not controller.busy)
    assert calls == [True]


def test_rejected_cleanup_keeps_archive_until_safe_disposal(qt_app, tmp_path, monkeypatch):
    document = QObject()
    document.app = SimpleNamespace(_series_catalog=SimpleNamespace(references_directory=lambda _: False))
    retired = RetiredImports(document)
    monkeypatch.setattr(retired, "_readers_busy", lambda: False)
    removed = []
    try:
        retired.retire(SimpleNamespace(_root=tmp_path / "one", cleanup=lambda: removed.append(1)))
        with reject_start(monkeypatch, "archive-cleanup"):
            retired._collect()
        retired.retire(SimpleNamespace(_root=tmp_path / "two", cleanup=lambda: removed.append(2)))
        retired._collect()
    finally:
        retired.stop()
        retired.cleanup()
    assert sorted(removed) == [1, 2]
