"""Exercise the visible job controls, queue state and written output together."""
from pathlib import Path
from threading import Event

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtTest import QTest

from test_ct_batch import cohort, verify
from test_dicom_tags import qt_app, wait_until
from test_series_sidebar import sidebar_scene
from test_tag_qml import click, find, settled_point
from voxplane.application import ct_batch_queue as queue
from voxplane.application.ct_batch import write_manifest
from voxplane.i18n.widgets import QFileDialog


@pytest.mark.parametrize("locale,theme,width,entry", [
    ("zh-CN", "graphite", 1280, "sidebarCtBatch"),
    ("en-US", "light", 1180, "compactCtBatch"),
    ("pt-BR", "dark", 800, "compactCtBatch"),
])
def test_sidebar_preview_and_export(sidebar_scene, tmp_path, monkeypatch, locale, theme, width, entry):
    window, app, _, warnings = sidebar_scene
    ctl = app.ctBatchController
    app.languageController.selectLanguage(locale)
    app.settingsController.setValue("appearance", "theme", theme)
    window.setMinimumWidth(width)
    window.setMinimumHeight(660)
    window.resize(width, 690)
    wait_until(lambda: window.width() == width)
    QTest.qWait(80)
    if entry == "compactCtBatch" and not window.property("compactSidebarRequired"):
        click(window, find(window, "sidebarToggle"))
    rows, expected = cohort(tmp_path, 10)
    manifest = tmp_path / "batch.csv"
    write_manifest(manifest, rows + [dict(rows[0], study_id="S999", series_uid="other", mask="missing.nrrd")])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(manifest), ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    click(window, find(window, entry))
    assert not find(window, "batchRun").isEnabled()
    click(window, find(window, "batchManifest"))
    wait_until(lambda: not ctl.busy)
    assert ctl.stateSnapshot["status"] == "ready"
    assert not find(window, "batchRun").isEnabled()
    assert "S0001" in find(window, "batchSample").property("text")
    click(window, find(window, "batchOutput"))
    click(window, find(window, "batchFeatures"))
    assert ctl.stateSnapshot["features"]
    click(window, find(window, "batchPreflight"))
    wait_until(lambda: ctl.stateSnapshot["status"] == "ready")
    assert ctl.stateSnapshot["toolMissing"] and not find(window, "batchRun").isEnabled()
    click(window, find(window, "batchFeatures"))
    assert "ready" not in ctl.stateSnapshot
    click(window, find(window, "batchPreflight"))
    wait_until(lambda: ctl.stateSnapshot["status"] == "ready")
    assert ctl.stateSnapshot["ready"] == 14
    assert "14" in find(window, "batchCounts").property("text")
    sample = find(window, "batchSample").property("text")
    assert "S0001" in sample and " 1" in sample and "CSV" in sample and " 0" in sample
    assert ctl.stateSnapshot["sample"]["phase"] == 0
    assert "40" == find(window, "batchSample_voxel_count").property("text")
    assert find(window, "batchIssues").property("count") == 1
    assert find(window, "batchRun").isEnabled()
    QTest.qWait(70)
    assert window.grabWindow().save(str(tmp_path / f"preview-{locale}.png"))
    click(window, find(window, "batchRun"))
    wait_until(lambda: ctl.stateSnapshot["status"] == "complete")
    output = Path(ctl.stateSnapshot["folder"])
    assert str(output) == find(window, "batchDestination").property("text")
    assert "14" in find(window, "batchStatus").property("text")
    verify(output, expected)
    for name in ("batchReveal", "batchLocal", "batchPreflight", "batchRun"):
        item = find(window, name)
        settled_point(item)
        assert 0 <= item.mapToScene(QPointF()).x() <= window.width() - item.width()
    assert window.grabWindow().save(str(tmp_path / f"complete-{locale}.png"))
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(other))
    click(window, find(window, "batchOutput"))
    assert ctl.stateSnapshot["output"] == str(other)
    assert ctl.stateSnapshot["status"] == "ready" and not ctl.stateSnapshot["canRetry"]
    assert "folder" not in ctl.stateSnapshot and not list(other.iterdir())
    second = tmp_path / "second.csv"
    write_manifest(second, rows[:1])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(second), ""))
    click(window, find(window, "batchManifest"))
    wait_until(lambda: not ctl.busy)
    assert not ctl.stateSnapshot["output"] and not ctl.stateSnapshot["canRun"]
    assert ctl.stateSnapshot["ready"] == 1
    assert not warnings, warnings


def test_workspace_prepare_pause_cancel_restore_retry(sidebar_scene, tmp_path, monkeypatch):
    window, app, _, warnings = sidebar_scene
    ctl = app.ctBatchController
    rows, expected = cohort(tmp_path, 3)
    manifest = tmp_path / "batch.csv"
    write_manifest(manifest, rows)
    output = tmp_path / "export"
    output.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(output))
    (ctl.root / "selections").mkdir(parents=True)
    assert ctl.prepareSelection(lambda cancel: manifest)
    wait_until(lambda: not ctl.busy and ctl.stateSnapshot["manifest"] == str(manifest))
    opened = []
    monkeypatch.setattr("voxplane.ui.controller.ct_batch_controller.QDesktopServices.openUrl",
                        lambda url: opened.append(Path(url.toLocalFile())) or True)
    click(window, find(window, "batchCopies"))
    assert opened == [ctl.root / "selections"]
    click(window, find(window, "batchOutput"))
    click(window, find(window, "batchPreflight"))
    wait_until(lambda: ctl.stateSnapshot["canRun"])
    entered, release = Event(), Event()
    stats = queue.statistics
    def delayed(data):
        entered.set()
        release.wait(5)
        return stats(data)
    monkeypatch.setattr(queue, "statistics", delayed)
    click(window, find(window, "batchRun"))
    wait_until(entered.is_set)
    click(window, find(window, "batchPause"))
    release.set()
    wait_until(lambda: ctl.stateSnapshot["status"] == "paused")
    assert ctl.stateSnapshot["done"] == 1
    assert "1/3" in find(window, "batchStatus").property("text")
    click(window, find(window, "batchCancel"))
    wait_until(lambda: ctl.stateSnapshot["status"] == "cancelled")
    assert not list(output.iterdir())
    monkeypatch.setattr(queue, "statistics", stats)
    click(window, find(window, "batchRecover"))
    wait_until(lambda: ctl.stateSnapshot["canRun"])
    def fail_one(data):
        if data.volume.series_uid.endswith(".2"):
            raise RuntimeError()
        return stats(data)
    monkeypatch.setattr(queue, "statistics", fail_one)
    click(window, find(window, "batchRun"))
    wait_until(lambda: ctl.stateSnapshot["status"] == "complete")
    assert ctl.stateSnapshot["reused"] == 1 and ctl.stateSnapshot["failures"] == 1
    monkeypatch.setattr(queue, "statistics", stats)
    click(window, find(window, "batchRetry"))
    wait_until(lambda: ctl.stateSnapshot["status"] == "complete" and ctl.stateSnapshot["rows"] == 3)
    assert ctl.stateSnapshot["reused"] == 2
    verify(Path(ctl.stateSnapshot["folder"]), expected)
    assert not warnings, warnings
