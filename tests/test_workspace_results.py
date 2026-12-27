from dataclasses import replace

import numpy as np
import pytest

from test_compare_2d import comparison
from test_dicom_tags import qt_app, wait_until
from test_mpr_refresh import partial_mpr
from test_workspace_persistence import populated_app, draw_length
from voxplane.ui.controller.measurement_report_controller import capture_results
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


def _mixed_stack_measurement(comparison, *, same_series=False):
    from test_compare_2d import open_pair

    app, records = comparison
    _, (left, right) = open_pair(app, records)
    first = draw_length(left)
    if same_series:
        right = left
        right.setSliceIndex(2)
        wait_until(lambda: right._frame_meta.slice_index == 2 and not right.render_pending)
    measure = right.measurementController
    previous = set(measure._measurements)
    draw_length(right)
    other, = set(measure._measurements) - previous
    # Both sampled frames are genuine. Only their association with the first
    # result is wrong, so re-rendering the second frame alone will succeed.
    left.measurementController._measurement_frames[first] = measure.frame_for(other)
    left.measurementController._sources[first] = measure.source(other)
    return first, other


@pytest.mark.parametrize("same_series", [False, True])
def test_retained_result_rejects_another_measurements_sampling_plane(comparison, tmp_path, same_series):
    app, _ = comparison
    first, other = _mixed_stack_measurement(comparison, same_series=same_series)
    ws, doc = app.workspaceController, app.workspaceDocumentController
    assert ws.closeTab(ws.activeTabId)
    path = tmp_path / "mixed.voxworkspace"
    assert doc.save_to(path)
    wait_until(lambda: not doc.busy)
    assert not doc.isError, doc.message
    assert doc.restore_from(path)
    wait_until(lambda: not doc.busy)
    assert not doc.isError and doc.closedTabCount == 1, doc.message
    inventory = app.workspaceResults
    inventory.refresh("workspace")
    rows = {r["_measurement_id"]: r for r in inventory._rows}
    assert rows[other]["status"] == "ready"
    assert rows[first]["status"] == "stale"
    inventory.select([rows[first]["result_id"]])
    assert not inventory.selectedIds and not inventory.preview(True)
    inventory.select([rows[other]["result_id"]])
    assert inventory.preview(True)
    wait_until(lambda: not inventory.report.busy)
    assert inventory.report.previewController.ready, inventory.report.message


@pytest.mark.parametrize("same_series, format", [(False, "pdf"), (True, "csv")])
def test_live_report_rejects_another_measurements_sampling_plane(comparison, tmp_path, same_series, format):
    app, _ = comparison
    _mixed_stack_measurement(comparison, same_series=same_series)
    report = app.exportController.measurementReport
    path = tmp_path / ("results." + format)
    path.write_bytes(b"previous")
    assert report.export_to(path, format=format, include_images=format == "pdf")
    wait_until(lambda: not report.busy)
    assert report.isError and "M001" in report.message
    assert not any(str(record.series_instance_uid) in report.message for record in comparison[1])
    assert str(tmp_path) not in report.message
    assert path.read_bytes() == b"previous"


@pytest.mark.parametrize("problem", ["wrong_series", "truncated", "bad_pose", "bad_context", "missing_frame",
                                     "bad_parameters", "bad_phase"])
def test_table_only_mpr_rejects_inconsistent_sampling_but_keeps_valid_rows(results, tmp_path, problem):
    app, _ = results
    ws = app.workspaceController
    measure = ws.activeViewport.measurementController
    mid = draw_length(ws.activeViewport)
    draw_length(ws.activeViewport)
    source, frame = measure.source(mid), measure.frame_for(mid)
    assert source["kind"] == "mpr" and not source.get("checkPlane")
    if problem == "wrong_series":
        measure._sources[mid] = dict(source, parameters=dict(source["parameters"], series_uid="1.2.999.777"))
    elif problem == "bad_parameters":
        measure._sources[mid] = dict(source, parameters=None)
    elif problem == "bad_phase":
        measure._sources[mid] = dict(source, parameters=dict(source["parameters"], phase_identifier=[]))
    else:
        measure._measurement_frames[mid] = {
            "truncated": frame[:3], "bad_pose": (*frame[:5], None),
            "bad_context": (*frame[:6], 5), "missing_frame": None,
        }[problem]
    inventory = {r["_measurement_id"]: r for r in collect_results(ws, app._series_catalog, "tab")
                 if r["type"] == "length"}
    assert inventory[mid]["status"] == "stale"
    report = app.exportController.measurementReport
    destination = tmp_path / "mpr.csv"
    destination.write_bytes(b"original")
    report.export_to(destination)
    wait_until(lambda: not report.busy)
    assert report.isError and "M001" in report.message
    assert "1.2.999.777" not in report.message and destination.read_bytes() == b"original"
    assert report.availableResults(False)
    assert report.export_to(destination, selected_ids=["M002"]), report.message
    wait_until(lambda: not report.busy)
    assert not report.isError and b"M002" in destination.read_bytes()


def _check_separate_references(app, tmp_path, bad, good):
    report = app.exportController.measurementReport
    assert report.availableResults(False)
    path = tmp_path / "selected.pdf"
    path.write_bytes(b"previous")
    assert report.export_to(path, format="pdf", include_images=True, selected_ids=[bad])
    wait_until(lambda: not report.busy)
    assert report.isError and bad in report.message and path.read_bytes() == b"previous"
    assert report.export_to(path, format="pdf", include_images=True, selected_ids=[good])
    wait_until(lambda: not report.busy)
    assert not report.isError and path.read_bytes().startswith(b"%PDF"), report.message


def test_mpr_same_index_on_another_axis_is_not_the_measurements_own_plane(qt_app, tmp_path):
    app, series = populated_app(tmp_path)
    try:
        ws, doc = app.workspaceController, app.workspaceDocumentController
        ws.createTab(series.series_instance_uid, "CT", "mpr")
        wait_until(lambda: ws.activeLoadState.status == "ready")
        views = {v.viewportType: v for v in ws.activeTab.viewports_by_id.values()}
        first, second = draw_length(views["sagittal"]), draw_length(views["coronal"])
        sagittal, coronal = (views[p].measurementController for p in ("sagittal", "coronal"))
        assert sagittal.frame_for(first)[:3] == coronal.frame_for(second)[:3]
        sagittal._measurement_frames[first] = coronal.frame_for(second)
        sagittal._sources[first] = coronal.source(second)
        saved = tmp_path / "crossed.voxworkspace"
        assert doc.save_to(saved)
        wait_until(lambda: not doc.busy)
        assert not doc.isError and doc.restore_from(saved), doc.message
        wait_until(lambda: not doc.busy)
        assert not doc.isError, doc.message
        rows = collect_results(ws, app._series_catalog, "tab")
        assert [(r["view"], r["status"]) for r in rows] == [("sagittal", "stale"), ("coronal", "ready")]
        _check_separate_references(app, tmp_path, "M001", "M002")
    finally:
        app.shutdown()


@pytest.mark.parametrize("bad_index", [0, 1])
def test_supplemented_mpr_group_uses_only_the_selected_sampling_request(partial_mpr, tmp_path, bad_index):
    from test_mpr_refresh import ready
    from test_stack_refresh import prepend

    app, full = partial_mpr
    ws = app.workspaceController
    view = ws.activeViewport
    measure = view.measurementController
    first = draw_length(view)
    measure.update_presentation(first, hidden=True)
    draw_length(view)
    prepend(app, full)
    ready(ws.activeTab)
    rows, pictures, _ = capture_results(ws, app._series_catalog, include_images=True)
    assert len(rows) == 2 and len(pictures) == 1 and len(pictures[0]["measurements"]) == 2
    mid = list(measure._measurements)[bad_index]
    source = measure.source(mid)
    assert source["checkPlane"]
    params = source["parameters"]
    plane = params["mpr_frame"]
    x, y, z = plane.center_patient
    other = replace(plane, center_patient=(x, y, z - 2))
    measure._sources[mid] = dict(source, parameters=dict(params, mpr_frame=other))
    _check_separate_references(app, tmp_path, rows[bad_index]["id"], rows[1 - bad_index]["id"])


def test_retained_legacy_measurement_without_a_request_is_table_only(results):
    app, _ = results
    ws, inventory = app.workspaceController, app.workspaceResults
    assert ws.closeTab(ws.activeTabId)
    ws.activeViewport.measurementController._sources.clear()
    assert ws.closeTab(ws.activeTabId)
    inventory.refresh("workspace")
    row, = (r for r in inventory._rows if r["type"] == "length")
    assert row["status"] == "ready" and row["_closed_key"] and not row["_source"]
    inventory.select([row["result_id"]])
    assert inventory.preview(False)
    wait_until(lambda: not inventory.report.busy)
    assert inventory.report.previewController.ready, inventory.report.message
    assert not inventory.preview(True)
    assert inventory.error and not inventory.report.previewController.ready


@pytest.mark.parametrize("mode", ["multiframe", "phase"])
def test_research_sampling_binds_each_enhanced_frame_or_temporal_plane(qt_app, tmp_path, mode):
    from test_enhanced_ct import save_and_scan
    from test_four_d import _cross_series_four_d
    from voxplane.model import DicomFolderScanSnapshot
    from voxplane.ui.app_controller import AppController
    from voxplane.ui.dicom_image_provider import DicomImageProvider

    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        ws, inventory = app.workspaceController, app.workspaceResults
        if mode == "multiframe":
            _, snapshot = save_and_scan(tmp_path)
        else:
            snapshot = DicomFolderScanSnapshot(tmp_path, 6, 6, 0, _cross_series_four_d(tmp_path))
        app.panelController.update_series_session(snapshot)
        ws.createTab(snapshot.series[0].series_instance_uid, "CT", "2d" if mode == "multiframe" else "4d")
        wait_until(lambda: ws.activeLoadState.status == "ready")
        view = ws.activeViewport
        measure = view.measurementController
        first = draw_length(view)
        if mode == "multiframe":
            view.setSliceIndex(2)
            wait_until(lambda: view._frame_meta.slice_index == 2 and not view.render_pending)
        else:
            ws.activeTab.setPhaseIndex(1)
            wait_until(lambda: ws.activeTab.currentPhaseIndex == 1 and not ws.activeTab._active_mpr_requests)
        draw_length(view)
        other, = set(measure._measurements) - {first}
        inventory.refresh("tab")
        inventory.select([row["key"] for row in inventory.rows])
        selected = inventory.selected_results()
        assert len(selected) == 2
        if mode == "multiframe":
            assert len({r["_sop_uid"] for r in selected}) == 1
            assert len({r["_frame_index"] for r in selected}) == 2
        else:
            assert {r["phase"] for r in selected} == {1, 2}
        assert inventory.preview(True)
        wait_until(lambda: not inventory.report.busy)
        assert len(inventory.report.previewController.pages) == 3, inventory.report.message
        if mode == "phase":
            # Older records may identify the phase only in the frame key.
            original = measure._sources.pop(first)
            legacy = collect_results(ws, app._series_catalog, "tab")
            assert [(r["phase"], r["status"]) for r in legacy] == [(1, "ready"), (2, "ready")]
            # A coherent saved phase can be absent from today's catalog.
            # Only reports that select that result should fail.
            frame = measure.frame_for(first)
            missing = max(snapshot.series[0].phase_identifiers) + 1
            measure._measurement_frames[first] = (*frame[:6], (*frame[6][:-1], missing))
            measure._sources[first] = dict(original, parameters=dict(original["parameters"], phase_identifier=missing))
            _check_separate_references(app, tmp_path, "M001", "M002")
            measure._measurement_frames[first] = frame
            measure._sources[first] = original
        # Keep each original frame key. Replacing just its request must not
        # redirect a result, even on legacy records without a frameIndex.
        swapped = measure.source(other)
        swapped.pop("frameIndex", None)
        measure._sources[first] = swapped
        assert ws.closeTab(ws.activeTabId)
        inventory.refresh("workspace")
        statuses = {r["_measurement_id"]: r["status"] for r in inventory._rows}
        assert statuses == {first: "stale", other: "ready"}
    finally:
        app.shutdown()


def test_retained_research_pdf_filters_untrusted_versions_without_images(results, tmp_path):
    from PySide6.QtPdf import QPdfDocument
    from voxplane.core.workspace_document import read_document
    from voxplane.core.workspace_state import dumps

    app, _ = results
    app.languageController.selectLanguage("en-US")
    ws, doc = app.workspaceController, app.workspaceDocumentController
    assert ws.closeTab(ws.activeTabId)
    assert ws.closeTab(ws.activeTabId)
    saved = tmp_path / "retained.voxworkspace"
    assert doc.save_to(saved)
    wait_until(lambda: not doc.busy)
    assert not doc.isError, doc.message
    document = read_document(saved)
    for tab in document["tabs"]:
        for view in tab["edits"]["views"].values():
            for presentation in view.get("presentation", {}).values():
                presentation["version"] = "PRIVATEVERSION"
        for summary in tab.get("regionResults", {}).values():
            summary["version"] = "3.2.1"
    saved.write_bytes(dumps(document))
    assert doc.restore_from(saved)
    wait_until(lambda: not doc.busy)
    assert not doc.isError and doc.closedTabCount == 2, doc.message
    inventory = app.workspaceResults
    inventory.refresh("workspace")
    inventory.select([r["key"] for r in inventory.rows])
    assert {r["version"] for r in inventory.selected_results()} == {"PRIVATEVERSION", "3.2.1"}
    assert inventory.preview(False)
    wait_until(lambda: not inventory.report.busy)
    preview = inventory.report.previewController
    path = tmp_path / "research.pdf"
    assert preview.save_to(path), inventory.report.message
    pdf = QPdfDocument()
    try:
        assert pdf.load(str(path)) == QPdfDocument.Error.None_
        text = "".join(pdf.getAllText(i).text() for i in range(pdf.pageCount()))
        assert all(key in text for key in inventory.selectedIds)
        assert "3.2.1" in text
        assert "PRIVATEVERSION" not in text
    finally:
        pdf.close()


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


def test_skipped_missing_sources_survive_save_and_relocation(results, tmp_path):
    app, series = results
    ws, doc = app.workspaceController, app.workspaceDocumentController
    before = collect_results(ws, app._series_catalog)
    original = tmp_path / "original.voxworkspace"
    assert doc.save_to(original)
    wait_until(lambda: not doc.busy)
    moved = tmp_path / "relocated"
    moved.mkdir()
    for item in series.instances:
        item.path.rename(moved / item.path.name)
    assert doc.restore_from(original)
    wait_until(lambda: not doc.busy)
    assert doc.hasMissingSources
    doc.skipMissing()
    wait_until(lambda: not doc.busy)
    assert doc.closedTabCount == 2
    c = app.workspaceResults
    c.refresh("workspace")
    assert len(c.rows) == 2 and all(row["state"] == "missing" for row in c.rows)
    c.select([row["key"] for row in c.rows])
    assert not c.selectedIds
    assert not c.export_to(tmp_path / "wrong.csv")
    replacement = tmp_path / "partial.voxworkspace"
    assert doc.save_to(replacement)
    wait_until(lambda: not doc.busy)
    assert not doc.isError, doc.message
    # A same-UID ordinary import is not a validated relocation.
    from dataclasses import replace
    imported = replace(series, instances=tuple(replace(i, path=moved / i.path.name) for i in series.instances))
    app._series_catalog._series_by_uid[series.series_instance_uid] = imported
    assert all(r["status"] == "missing" for r in collect_results(ws, app._series_catalog))
    assert not doc.reopenLastClosed()
    previous = replacement.read_bytes()
    assert not doc.save_to(replacement)
    assert replacement.read_bytes() == previous
    assert doc.restore_from(replacement, extra_paths=[moved])
    wait_until(lambda: not doc.busy)
    assert not doc.isError, doc.message
    after = collect_results(ws, app._series_catalog)
    assert [r["result_id"] for r in before] == [r["result_id"] for r in after]
    assert [r["status"] for r in after] == ["ready", "stale"]
    c.refresh("workspace")
    assert c.locate(after[-1]["result_id"])
    wait_until(lambda: not doc.busy)
    assert not doc.isError, doc.message
    assert ws.activeTab.voiController.selectedId == after[-1]["_mask_id"]
    assert collect_results(ws, app._series_catalog, "tab")[0]["status"] == "ready"


def test_ai_review_history_and_mask_change(results, tmp_path):
    from voxplane.core.ct_analysis_state import group_key
    from voxplane.ui.workspace_results import mask_source
    import csv

    app, _ = results
    ws, doc = app.workspaceController, app.workspaceDocumentController
    tab = ws.activeTab
    volume = tab.activeViewport._voi_volume
    voi = tab.voiController
    r = voi.records[0]
    common = dict(series=volume.series_uid, phase=None, fingerprint=volume.fingerprint, completed="2026-12-03")
    source = dict(series_uid=volume.series_uid, phase=None, segmentation_id=r["id"], run_id="sample",
                  source_fingerprint=volume.fingerprint, **mask_source(r["mask"], r["mask_offset"]))
    report = dict(**common, maskId=r["id"], maskName="PRIVATE MASK", version="3.1.0", engine="PyRadiomics",
                  source=source, features=[dict(name="original_firstorder_Mean", value=4.123456789123, unit="HU")],
                  settings={}, simpleitk_version="2.0.1", numpy_version="2.1.1", limitations="", preset="CT-native-25HU-v1",
                  completed_at="2026-12-03")
    lesion = dict(id=r["id"], number=1, side="left", center_lps_mm=list(r["region"].center),
                  volume_ml=.6789, review="pending")
    run = dict(**common, model="total", version="2.18.0", runId="run1", batchId="batch", lesions=[lesion])
    r["analysis_run_id"] = "run1"
    tab._ct_analysis = {group_key(volume, None): dict(runs={"renalCysts": [run]}, radiomics={r["id"]: report})}
    rows = collect_results(ws, app._series_catalog, "tab")
    assert [row["type"] for row in rows] == ["segmentation", "radiomics", "renalCysts"]
    assert all(row["status"] == "pending" for row in rows)
    ai = app.ctAnalysisController
    ai.reviewLesion(tab, "renalCysts", 0, "accepted")
    c = app.workspaceResults
    c.refresh("tab")
    c.select([row["key"] for row in c.rows])
    assert len(c.selectedIds) == 3
    path = tmp_path / "ai.csv"
    assert c.export_to(path)
    wait_until(lambda: not c.report.busy)
    assert not c.report.isError, c.report.message
    values = list(csv.DictReader(path.read_text("utf-8-sig").splitlines()))
    assert values[1]["original_firstorder_Mean"] == "4.123456789123"
    assert values[0]["result_id"] == values[1]["region_id"]
    assert values[0]["mask_revision"] == values[1]["mask_revision"]
    assert values[2]["review"] == "accepted"
    destination = tmp_path / "ai.voxworkspace"
    assert doc.save_to(destination)
    wait_until(lambda: not doc.busy)
    assert not doc.isError, doc.message
    before = c.selectedIds
    assert doc.restore_from(destination)
    wait_until(lambda: not doc.busy)
    assert not doc.isError, doc.message
    c.refresh("tab")
    assert [row["key"] for row in c.rows] == before
    c.select(before)
    tab = ws.activeTab
    voi = tab.voiController
    tab.historyController.capture()
    new = dict(voi.records[0], mask=voi.records[0]["mask"].copy())
    new["mask"][0, 0, 0] = False
    voi.records[0] = new
    voi.evaluations.pop(new["id"])
    voi._commit()
    tab.historyController.capture()
    wait_until(lambda: not voi.busy)
    assert not c.export_to(tmp_path / "stale.csv")
    c.refresh("tab")
    assert [r["state"] for r in c.rows] == ["ready", "stale", "ready"]
    tab.historyController.undo()
    wait_until(lambda: not voi.busy)
    c.refresh("tab")
    assert all(r["state"] == "ready" for r in c.rows)
    assert [r["key"] for r in c.rows] == before


def test_4d_inactive_phases_are_not_replaced_by_current_pixels(qt_app, tmp_path):
    import csv
    from test_four_d import _cross_series_four_d
    from voxplane.model import DicomFolderScanSnapshot
    from voxplane.ui.app_controller import AppController
    from voxplane.ui.dicom_image_provider import DicomImageProvider
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        records = _cross_series_four_d(tmp_path)
        app.panelController.update_series_session(DicomFolderScanSnapshot(tmp_path, 6, 6, 0, records))
        ws = app.workspaceController
        ws.createTab(records[0].series_instance_uid, '4D', '4d')
        tab = ws.activeTab
        voi = tab.voiController
        ids = []
        for phase in (0, 1):
            if phase:
                tab.setPhaseIndex(phase)
            wait_until(lambda: ws.activeLoadState.status == "ready" and voi._phase_ready
                       and voi._phase == phase and not tab._active_mpr_requests)
            record, result = mask_record(tab.activeViewport._voi_volume, np.ones((1, 1, 1), bool),
                                         (0, 0, 0), phase=phase, name="private")
            voi.add_masks([record], {record["id"]: result})
            ids.append(record["id"])
        c = app.workspaceResults
        c.refresh("tab")
        c.select([r["key"] for r in c.rows])
        assert len(c.selectedIds) == 2
        path = tmp_path / "phases.csv"
        assert c.export_to(path)
        wait_until(lambda: not c.report.busy)
        assert not c.report.isError, c.report.message
        rows = list(csv.DictReader(path.read_text("utf-8-sig").splitlines()))
        assert [(int(r["phase"]), float(r["mean"])) for r in rows] == [(1, 10), (2, 20)]
        from threading import Event
        from voxplane.ui.ct_batch_selection import write_selection
        from voxplane.application.ct_batch_queue import execute, preflight
        private = tmp_path / "batch"
        manifest = write_selection(private, app._series_catalog.snapshot(), c.selected_results(), Event())
        batch = execute(preflight(manifest), private, tmp_path)
        assert not batch.failures
        assert [(r["phase"], r["mean_hu"]) for r in batch.rows] == [(0, 10), (1, 20)]
        assert tab.currentPhaseIndex == 1
        assert c.locate(c.selectedIds[0])
        wait_until(lambda: voi.selectedId == ids[0] and not tab._active_mpr_requests)
        assert tab.currentPhaseIndex == 0
    finally:
        app.shutdown()


def test_unfinished_object_only_excludes_its_own_row(results):
    from voxplane.model import MeasurementKind
    from test_measurement_controller import _position
    app, _ = results
    ws, c = app.workspaceController, app.workspaceResults
    assert ws.closeTab(ws.activeTabId)
    view = ws.activeViewport
    context = view._measurement_context(3, 2, kind=MeasurementKind.LENGTH)
    view.measurementController.begin(_position(40, 40), context)
    c.refresh("tab")
    assert sorted(r["state"] for r in c.rows) == ["draft", "ready"]
    c.select([r["key"] for r in c.rows])
    assert len(c.selectedIds) == 1
    assert c.exclusions
    view.measurementController.cancel_transaction()


def test_mpr_comparison_groups_are_distinct_and_close_without_duplicate_rows(comparison):
    from test_compare_mpr import open_pair
    app, records = comparison
    ws, c = app.workspaceController, app.workspaceResults
    tab = open_pair(app, records)
    for group in tab.groups:
        draw_length(group.activeViewport)
        record, result = mask_record(group.activeViewport._voi_volume, np.ones((1, 2, 2), bool),
                                     (0, 10, 10), name="paired")
        group.voiController.add_masks([record], {record["id"]: result})
    inventory = collect_results(ws, app._series_catalog)
    assert len(inventory) == 4
    assert len({r["result_id"] for r in inventory}) == 4
    assert len(collect_results(ws, app._series_catalog, "study")) == 2
    assert ws.closeTab(ws.activeTabId)
    c.refresh("workspace")
    assert [r["key"] for r in c.rows] == [r["result_id"] for r in inventory]
    assert c.locate(c.rows[-1]["key"])
    wait_until(lambda: not app.workspaceDocumentController.busy)
    assert not app.workspaceDocumentController.isError, app.workspaceDocumentController.message
    second = ws.activeTab.groups[1]
    assert ws.activeViewport is second.activeViewport
    assert second.voiController.selectedId == record["id"]


@pytest.mark.parametrize("studies,patients,grouped,pdf_allowed", [
    (("", ""), ("ID1", "ID2"), False, False),
    # Even with the same local ID, unverified studies stay scoped to a series.
    (("", ""), ("ID1", "ID1"), False, False),
    (("0.0", "0.0"), ("ID1", "ID1"), False, False),
    (("1.2.3", ""), ("ID1", "ID1"), False, False),
    (("1.2.3", "1.2.4"), ("ID1", "ID1"), False, True),
    (("1.2.3", "1.2.3"), ("ID1", "ID2"), False, False),
    (("1.2.3", "1.2.4"), ("", ""), False, False),
    (("1.2.3", "1.2.3"), ("ID1", "ID1"), True, True),
])
def test_current_study_never_joins_unknown_or_conflicting_owners(
        comparison, tmp_path, studies, patients, grouped, pdf_allowed):
    from dataclasses import replace
    from voxplane.model import DicomFolderScanSnapshot

    app, original = comparison
    ws = app.workspaceController
    records = [replace(record, study_instance_uid=study, patient_id=patient, patient_name="Same^Name")
               for record, study, patient in zip(original[:2], studies, patients)]
    snapshot = DicomFolderScanSnapshot(tmp_path, 5, 5, 0, records)
    app.panelController.update_series_session(snapshot)
    app.panelController._update_series_record(snapshot)
    for record in records:
        ws.createTab(record.series_instance_uid, "CT", "2d")
        wait_until(lambda: ws.activeViewport.loadState == "ready")
        draw_length(ws.activeViewport)
    ctrl = app.workspaceResults
    ctrl.refresh("study")
    assert {r["_series_uid"] for r in ctrl._rows} == {
        r.series_instance_uid for r in (records if grouped else records[-1:])}
    ctrl.refresh("workspace")
    assert len(ctrl.rows) == 2
    assert len({r["study"] for r in ctrl._rows}) == (1 if grouped else 2)
    ctrl.select([row["key"] for row in ctrl.rows])
    assert len(ctrl.selected_results()) == 2
    legacy = app.exportController.measurementReport
    assert len(legacy.availableResults(True, True)) == (2 if grouped else 1)
    choices = legacy.availableResults(True)
    assert len(choices) == 2
    if not pdf_allowed:
        assert len({r["_patient_key"] for r in ctrl.selected_results()}) == 2
        assert not ctrl.preview(False)
        assert ctrl.error and not ctrl.report.busy
        assert not legacy.previewReport(True, {}, {}, [r["id"] for r in choices])
        assert legacy.isError and not legacy.busy
    else:
        assert len({r["_patient_key"] for r in ctrl.selected_results()}) == 1
        assert ctrl.preview(False)
        wait_until(lambda: not ctrl.report.busy)
        assert ctrl.report.previewController.ready, ctrl.report.message


def test_inventory_skips_3d_display_layers_but_verifies_and_locates_closed_segmentation(
        results, monkeypatch):
    from voxplane.core import workspace_state as codec

    app, series = results
    ws, doc = app.workspaceController, app.workspaceDocumentController
    reviewed = ws.activeTab.voiController.records[0]
    expected = [(r["result_id"], r["revision"]) for r in collect_results(ws, app._series_catalog)]
    assert ws.closeTab(ws.activeTabId)
    ws.createTab(series.series_instance_uid, "3D", "3d")
    reader = ws.activeViewport
    wait_until(lambda: reader.loadState == "ready")
    for kind in ("crop", "bed"):
        reader._start_edit(kind, lambda: np.ones_like(reader.volume.modality_pixels, dtype=bool))
        wait_until(lambda: not reader.editBusy)
        assert not reader.editMessage
    assert ws.closeTab(ws.activeTabId)
    assert doc.closedTabCount == 2
    decoded, decode = [], codec.decode_bits

    def trace(value, length):
        decoded.append(length)
        return decode(value, length)

    with monkeypatch.context() as m:
        m.setattr(codec, "decode_bits", trace)
        rows = collect_results(ws, app._series_catalog)
    assert [(r["result_id"], r["revision"]) for r in rows] == expected
    assert all(r["status"] == "ready" for r in rows)
    assert decoded == [(reviewed["mask"].size + 7) // 8]
    ctrl = app.workspaceResults
    ctrl.refresh("workspace")
    assert ctrl.locate(ctrl.rows[1]["key"])
    wait_until(lambda: not doc.busy and not ws.activeTab._active_mpr_requests)
    assert ws.activeTab.voiController.selectedId == reviewed["id"]
    assert doc.closedTabCount == 1
    assert doc.reopenLastClosed()
    wait_until(lambda: not doc.busy)
    assert ws.activeViewport.hasCrop and ws.activeViewport.bedRemovalEnabled
