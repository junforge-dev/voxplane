"""Integrated local research workflow, starting with real saved CT results."""
import csv
from dataclasses import replace
import json
from pathlib import Path
from threading import Event

import numpy as np
import pytest

from test_dicom_tags import qt_app, wait_until
from test_workspace_persistence import draw_length, populated_app
from voxplane.core.segmentation_masks import mask_record


@pytest.fixture
def selection(qt_app, tmp_path):
    app, series = populated_app(tmp_path, settings_path=tmp_path / "settings.json")
    try:
        ws = app.workspaceController
        draw_length(ws.activeViewport)
        ws.createTab(series.series_instance_uid, "CT", "mpr")
        wait_until(lambda: ws.activeLoadState.status == "ready")
        for i in range(2):
            record, evaluation = mask_record(
                ws.activeViewport._voi_volume, np.ones((i + 2, 8, 9), dtype=bool),
                (0, 32, 38 + i * 10), name=f"PRIVATE LABEL {i}")
            ws.activeTab.voiController.add_masks([record], {record["id"]: evaluation})
        assert ws.closeTab(ws.activeTabId)
        doc = app.workspaceDocumentController
        path = tmp_path / "sample.voxworkspace"
        assert doc.save_to(path)
        wait_until(lambda: not doc.busy)
        assert not doc.isError
        assert doc.restore_from(path)
        wait_until(lambda: not doc.busy)
        assert not doc.isError
        results = app.workspaceResults
        results.refresh("workspace")
        results.select([row["result_id"] for row in results._rows if row["type"] == "segmentation"])
        selected = results.selected_results()
        assert len(selected) == 2 and all(row["_closed_key"] for row in selected)
        yield app, series, selected
    finally:
        app.shutdown()


def test_closed_regions_to_table_and_local_only_identity_map(selection, tmp_path):
    app, series, selected = selection
    batch = app.ctBatchController
    opened = []
    batch.openRequested.connect(lambda: opened.append(True))
    assert app.workspaceResults.requestBatch()
    assert opened == [True]
    wait_until(lambda: not batch.busy)
    state = batch.stateSnapshot
    assert state["canCheck"], state
    manifest = Path(state["manifest"])
    assert manifest.parent.parent == batch.root / "selections"
    assert len(list(manifest.parent.glob("ct-*.nrrd"))) == 1
    local = json.loads((manifest.parent / "source-results.json").read_text())
    origins = {r["region_id"]: r["result_id"] for r in local["regions"]}
    by_id = {row["result_id"]: row for row in selected}
    assert set(origins.values()) == set(by_id)
    batch._output = str(tmp_path / "exports")
    Path(batch._output).mkdir()
    batch.preflight()
    wait_until(lambda: not batch.busy)
    assert batch.stateSnapshot["canRun"], batch.stateSnapshot
    batch.start()
    wait_until(lambda: not batch.busy)
    assert batch.stateSnapshot["status"] == "complete", batch.stateSnapshot
    output = Path(batch.stateSnapshot["folder"])
    with (output / "statistics.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 2
    for result in rows:
        original = by_id[origins[result["region_id"]]]
        assert int(result["voxel_count"]) == original["pixel_count"]
        for field, key in (("mean_hu", "mean"), ("sd_hu", "std"), ("volume_cm3", "volume_cm3")):
            assert float(result[field]) == pytest.approx(original[key], abs=1e-8)
    assert {p.name for p in output.iterdir()} == {"statistics.csv", "run.json", "failures.csv", "dictionary.csv"}
    for path in output.iterdir():
        text = path.read_text()
        for private in ("PRIVATE", str(tmp_path), series.series_instance_uid, series.study_instance_uid, *by_id):
            assert private not in text


def test_stale_or_mixed_selection_cannot_create_snapshot(selection):
    app, series, selected = selection
    results, batch = app.workspaceResults, app.ctBatchController
    results.select([row["result_id"] for row in results._rows])
    assert not results.requestBatch()
    results.select([row["result_id"] for row in selected])
    series.instances[0].path.unlink()
    assert not results.requestBatch()
    assert not batch.busy and not batch.stateSnapshot["manifest"]


@pytest.mark.parametrize("cause", ["cancel", "revision", "phase", "source", "owner", "changed-pixels"])
def test_selection_failure_does_not_keep_partial_studies(selection, tmp_path, cause):
    from voxplane.ui.ct_batch_selection import write_selection
    app, series, selected = selection
    cancel = Event()
    catalog = app._series_catalog.snapshot()
    changed = selected[-1]
    if cause == "cancel":
        cancel.set()
    elif cause == "phase":
        changed["_phase_identifier"] = 99
    elif cause == "revision":
        changed["_record"]["mask"][0, 0, 0] = False
    elif cause == "source":
        catalog[series.series_instance_uid] = replace(series, study_instance_uid="2.3.4.5")
    elif cause == "owner":
        catalog[series.series_instance_uid] = replace(series, patient_id="REASSIGNED")
    elif cause == "changed-pixels":
        changed["_volume_fingerprint"] = "b" * 64
    root = tmp_path / "private"
    with pytest.raises(InterruptedError if cause == "cancel" else ValueError):
        write_selection(root, catalog, selected, cancel)
    assert not list(root.rglob("*.nrrd"))
    assert not list(root.rglob("*.csv"))


def test_reordering_and_narrowing_selection_keep_result_identity(selection):
    from voxplane.application.ct_batch import read_manifest
    from voxplane.ui.ct_batch_selection import write_selection

    app, _, selected = selection
    root = app.ctBatchController.root
    catalog = app._series_catalog.snapshot()

    def aliases(rows):
        path = write_selection(root, catalog, rows, Event())
        _, regions, issues = read_manifest(path)
        assert not issues
        return {r.mask_revision: r.public()["result_id"] for r in regions}

    expected = aliases(selected)
    assert aliases(selected[::-1]) == expected
    key = selected[1]["mask_revision"]
    assert aliases(selected[1:]) == {key: expected[key]}
