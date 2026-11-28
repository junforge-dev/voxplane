"""Exercise the public export paths and read their output independently."""
from dataclasses import replace
from pathlib import Path

import highdicom as hd
import numpy as np
import pytest

from test_dicom_tags import qt_app, wait_until
from test_dicom_results import source
from test_segmentation_exchange import exchange
from voxplane.core.ct_analysis_state import group_key
from voxplane.core.nrrd_exchange import read_nrrd
from voxplane.core.segmentation_masks import mask_record
from voxplane.model import ImagePoint, MeasurementKind


def export(controller, kind, folder):
    if kind == "nrrd":
        return controller.export_nrrd_to(folder)
    return controller.export_to(folder, kind=kind)


@pytest.mark.parametrize("kind", ["seg", "sr", "nrrd"])
def test_export_names_segment_with_missing_data_or_geometry(exchange, tmp_path, kind, monkeypatch):
    _, tab, controller = exchange
    voi = tab.voiController
    volume, = voi.sources.values()
    record, result = mask_record(volume, np.ones((1, 2, 2), bool), (0, 0, 0), name="Left kidney")
    voi.add_masks([record], {record["id"]: result})
    output = tmp_path / "export"
    output.mkdir()
    shifted = replace(volume.geometry, origin_patient=(55., 55., 55.))
    invalid_results = [None, replace(result, geometry=None), replace(result, mask=None),
                       replace(result, offset=None), replace(result, geometry=shifted),
                       replace(result, metrics=None)]
    if kind == "sr":
        invalid_results.append(replace(result, metrics={}))
    for invalid in invalid_results:
        if invalid is None:
            del voi.evaluations[record["id"]]
        else:
            voi.evaluations[record["id"]] = invalid
        try:
            assert not export(controller, kind, output)
            assert controller.isError and "Left kidney" in controller.message, controller.message
            assert not list(output.iterdir())
            if kind == "nrrd":
                monkeypatch.setattr("voxplane.ui.controller.dicom_results_controller.QFileDialog.getExistingDirectory",
                                    lambda *args: pytest.fail("invalid masks must be named before the picker opens"))
                controller.exportNrrd()
                assert controller.isError and "Left kidney" in controller.message
        finally:
            voi.evaluations[record["id"]] = result


@pytest.mark.parametrize("kind", ["seg", "sr", "nrrd"])
def test_export_uses_user_selected_renal_run(exchange, tmp_path, kind):
    app, tab, controller = exchange
    voi = tab.voiController
    volume, = voi.sources.values()
    runs = []
    records = []
    for index, run_id in enumerate(("first", "second")):
        record, result = mask_record(volume, np.ones((1, 2, index + 2), bool), (0, 0, 0),
                                     name=run_id, analysis_run_id=run_id)
        records.append(record)
        runs.append({"runId": run_id, "lesions": [{"id": record["id"]}]})
        voi.add_masks([record], {record["id"]: result})
    tab._ct_analysis = {group_key(volume, None): {"runs": {"renalCysts": runs}}}

    for record in records:
        selected = record["analysis_run_id"]
        app.ctAnalysisController.selectRun(tab, "renalCysts", selected)
        hidden = next(r for r in records if r is not record)
        hidden_evaluation = voi.evaluations.pop(hidden["id"])
        try:
            assert export(controller, kind, tmp_path), controller.message
        finally:
            voi.evaluations[hidden["id"]] = hidden_evaluation
        wait_until(lambda: not controller.busy)
        assert not controller.isError, controller.message
        output = Path(controller.resultPath)
        if kind == "nrrd":
            assert "NRRD" in controller.message and "2" in controller.message
            masks, _, header = read_nrrd(output / "segmentation.seg.nrrd")
            assert header["Segment0_Name"] == selected
            assert "Segment1_Name" not in header
            np.testing.assert_array_equal(masks[..., 0], record["mask"])
        else:
            seg = hd.seg.segread(output / "SEG-001.dcm")
            desc, = seg.SegmentSequence
            assert desc.SegmentLabel == selected
            assert seg.pixel_array.sum() == record["mask"].sum()
            if kind == "sr":
                sr = hd.sr.srread(output / "SR-001.dcm")
                group, = sr.content.get_volumetric_roi_measurement_groups()
                assert group.tracking_uid == desc.TrackingUID


def test_source_only_nrrd_and_planar_only_sr(exchange, tmp_path):
    _, tab, controller = exchange
    voi, view = tab.voiController, tab.activeViewport
    volume, = voi.sources.values()
    assert not voi.current_records
    assert controller.export_nrrd_to(tmp_path), controller.message
    wait_until(lambda: not controller.busy)
    assert not controller.isError, controller.message
    assert "NRRD" in controller.message and "1" in controller.message
    source_file, = Path(controller.resultPath).iterdir()
    assert source_file.name == "source.nrrd"
    pixels, affine, _ = read_nrrd(source_file)
    np.testing.assert_array_equal(pixels, volume.modality_pixels)
    np.testing.assert_allclose(affine, volume.geometry.voxel_to_patient)

    tab.toolController.activateTool("measure")
    measure = view.measurementController
    context = view._measurement_context(1, .1, kind=MeasurementKind.FREEHAND)
    measurement = measure.paste_points([ImagePoint(1, 1), ImagePoint(4, 1), ImagePoint(3, 4)], context)
    assert measurement
    assert controller.export_to(tmp_path, kind="sr"), controller.message
    wait_until(lambda: not controller.busy)
    assert not controller.isError, controller.message
    sr_file, = Path(controller.resultPath).iterdir()
    sr = hd.sr.srread(sr_file)
    assert len(sr.content.get_planar_roi_measurement_groups()) == 1
    assert not sr.content.get_volumetric_roi_measurement_groups()
