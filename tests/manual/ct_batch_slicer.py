"""Compare the bundled three-region CT sample with Slicer Segment Statistics.

Run with Slicer --no-main-window --no-splash --ignore-slicerrc --python-script
and set VP_BATCH_TABLE to the sample statistics.csv produced by VoxPlane.
"""
import csv
import json
import math
import os
from pathlib import Path
import traceback

import numpy as np
import SegmentStatistics
import slicer


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def verify():
    root = Path(__file__).resolve().parents[2] / "docs/examples/ct-batch"
    manifest = rows(root / "manifest.csv")
    table = Path(os.environ["VP_BATCH_TABLE"])
    results = rows(table)
    assert len(results) == len(manifest) == 3
    checked = []
    for source in manifest:
        matches = [r for r in results if all(r[k] == source[k] for k in ("study_id", "phase", "region_id"))]
        row, = matches
        image = slicer.util.loadVolume(str(root / source["ct"]))
        label = slicer.util.loadLabelVolume(str(root / source["mask"]))
        segment = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode")
        slicer.modules.segmentations.logic().ImportLabelmapToSegmentationNode(label, segment)
        assert segment.GetSegmentation().GetNumberOfSegments() == 1
        logic = SegmentStatistics.SegmentStatisticsLogic()
        parameters = logic.getParameterNode()
        parameters.SetParameter("Segmentation", segment.GetID())
        parameters.SetParameter("ScalarVolume", image.GetID())
        parameters.SetParameter("ClosedSurfaceSegmentStatisticsPlugin.enabled", "False")
        logic.computeStatistics()
        metrics = logic.getStatistics()
        sid = segment.GetSegmentation().GetNthSegmentID(0)
        observed = {key: metrics[sid, "ScalarVolumeSegmentStatisticsPlugin." + key]
                    for key in ("voxel_count", "volume_cm3", "mean", "stdev")}
        assert int(row["voxel_count"]) == observed["voxel_count"]
        for key, field in (("volume_cm3", "volume_cm3"), ("mean", "mean_hu")):
            assert math.isclose(float(row[field]), observed[key], rel_tol=1e-8, abs_tol=1e-8)
        # Slicer's VTK plugin may report sample SD. Compare population SD
        # independently from the scalar and label arrays read by Slicer.
        values = slicer.util.arrayFromVolume(image)[slicer.util.arrayFromVolume(label) > 0].astype(np.float64)
        observed["population_sd"] = float(values.std(ddof=0))
        sample_sd = float(values.std(ddof=1))
        if math.isclose(observed["stdev"], sample_sd, abs_tol=1e-8):
            observed["slicer_ddof"] = 1
        else:
            assert math.isclose(observed["stdev"], observed["population_sd"], abs_tol=1e-8)
            observed["slicer_ddof"] = 0
        assert math.isclose(float(row["sd_hu"]), observed["population_sd"], abs_tol=1e-8)
        checked.append(dict(study=row["study_id"], region=row["region_id"], **observed))
        for node in (image, label, segment):
            slicer.mrmlScene.RemoveNode(node)
    report = dict(slicer=slicer.app.applicationVersion, sample="docs/examples/ct-batch", rows=checked)
    table.parent.parent.joinpath("slicer-ct.json").write_text(json.dumps(report, indent=2) + "\n")
    print("VP_SLICER_OK", json.dumps(report), flush=True)


try:
    verify()
except Exception:
    traceback.print_exc()
    slicer.app.exit(1)
else:
    slicer.app.exit(0)
