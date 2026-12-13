import numpy as np
import pytest

from test_dicom_tags import qt_app, wait_until
from test_workspace_persistence import populated_app, draw_length
from voxplane.ui.workspace_results import collect_results
from voxplane.core.segmentation_masks import mask_record


@pytest.fixture
def results(qt_app, tmp_path):
    app, series = populated_app(tmp_path)
    try:
        ws = app.workspaceController
        draw_length(ws.activeViewport)
        ws.createTab(series.series_instance_uid, 'MPR', 'mpr')
        wait_until(lambda: ws.activeLoadState.status == 'ready')
        voi = ws.activeTab.voiController
        record, evaluation = mask_record(ws.activeViewport._voi_volume, np.ones((2, 3, 4), dtype=bool),
                                         (0, 10, 12), name='PRIVATE MASK')
        voi.add_masks([record], {record['id']: evaluation})
        yield app, series
    finally:
        app.shutdown()


def test_results_retained(results, tmp_path):
    app, series = results
    ws, doc = app.workspaceController, app.workspaceDocumentController
    rows = collect_results(ws, app._series_catalog)
    assert [r['type'] for r in rows] == ['length', 'segmentation']
    assert all(r['status'] == 'ready' for r in rows)
    assert rows[1]['pixel_count'] == 24
    def ids():
        return {r['result_id']:r['revision'] for r in collect_results(ws, app._series_catalog)}
    initial = ids()
    assert ws.closeTab(ws.activeTabId)
    assert ids() == initial
    path = tmp_path / 'session.voxworkspace'
    assert doc.save_to(path)
    wait_until(lambda: not doc.busy)
    assert not doc.isError, doc.message
    assert doc.restore_from(path)
    wait_until(lambda: not doc.busy)
    assert not doc.isError, doc.message
    assert ids() == initial
    assert doc.reopenLastClosed()
    wait_until(lambda: not doc.busy)
    assert not doc.isError, doc.message
    assert ids() == initial


def test_research_and_pdf(results, tmp_path):
    import csv
    from PySide6.QtPdf import QPdfDocument
    app, series = results
    c = app.workspaceResults
    app.languageController.selectLanguage('en-US')
    ws = app.workspaceController
    assert ws.closeTab(ws.activeTabId)
    c.refresh("study")
    assert len(c.rows) == 2
    c.select([r["key"] for r in c.rows])
    selected = c.selected_results()
    path = tmp_path / "research.csv"
    assert c.export_to(path)
    wait_until(lambda: not c.report.busy)
    assert not c.report.isError, c.report.message
    text = path.read_text("utf-8-sig")
    assert not any(value in text for value in (str(tmp_path), "PRIVATE MASK", series.series_instance_uid, "PRIVATE-ID"))
    values = list(csv.DictReader(text.splitlines()))
    assert [r["result_id"] for r in values] == c.selectedIds
    assert float(values[1]["volume_cm3"]) == selected[1]["volume_cm3"]
    assert values[1]["schema"] == "voxplane.results.v1"
    assert c.preview(True)
    wait_until(lambda: not c.report.busy)
    assert not c.report.isError, c.report.message
    preview = c.report.previewController
    assert preview.ready and len(preview.pages) == 3
    path = tmp_path / 'report.pdf'
    assert preview.save_to(path)
    pdf = QPdfDocument()
    assert pdf.load(str(path)) == QPdfDocument.Error.None_
    text = pdf.getAllText(0).text()
    pdf.close()
    assert all(key in text for key in c.selectedIds)
    assert "PRIVATE-ID" not in text and "PRIVATE MASK" not in text
    before = path.read_bytes()
    ws.activeViewport.measurementController.update_presentation(selected[0]["_measurement_id"], name="New")
    assert not preview.save_to(path) and path.read_bytes() == before
    assert not c.export_to(tmp_path / 'stale.csv')


def test_locate_retained(results):
    app, _ = results
    ws = app.workspaceController
    mask = ws.activeTab.voiController.records[0]
    assert ws.closeTab(ws.activeTabId)
    ctrl = app.workspaceResults
    ctrl.refresh("workspace")
    assert ctrl.locate(ctrl.rows[1]["key"])
    wait_until(lambda: not app.workspaceDocumentController.busy)
    assert ws.activeTab.voiController.selectedId == mask["id"]
    wait_until(lambda: not ws.activeTab._active_mpr_requests)
    assert np.allclose(ws.activeTab._target_mpr_state.frame.center_patient, mask["region"].center)


def test_legacy_reordered_equal_rows_cannot_redirect_selection(results, tmp_path):
    app, _ = results
    ws = app.workspaceController
    assert ws.closeTab(ws.activeTabId)
    measure = ws.activeViewport.measurementController
    from voxplane.model import ImagePoint, MeasurementKind
    copied = measure.paste_points([ImagePoint(3, 3), ImagePoint(13, 3)],
        ws.activeViewport._measurement_context(3, 2, kind=MeasurementKind.LENGTH))
    assert copied and len({m.measurement_id for m in measure.committed_measurements}) == 2
    report = app.exportController.measurementReport
    rows = report.availableResults(False)
    assert len(rows) == 2
    measure._measurements = dict(reversed(measure._measurements.items()))
    assert not report.export_to(tmp_path / "wrong.csv", selected_ids=["M001"])
    assert not report.previewReport(False, {}, {}, ["M001"])
    assert report.isError and not report.previewController.ready


def test_batch_requires_only_ct_masks_and_uses_frozen_selection(results):
    app, _ = results
    c = app.workspaceResults
    c.refresh("workspace")
    c.select([r["key"] for r in c.rows])
    received = []
    c.batchRequested.connect(received.append)
    assert not c.requestBatch() and not received
    c.select([c.rows[-1]["key"]])
    assert c.requestBatch() and len(received) == 1
    row, = received[0]
    assert row["type"] == "segmentation" and row["_record"]["id"] == row["_mask_id"]
    assert row["_volume_fingerprint"] and row["pixel_count"] == 24
