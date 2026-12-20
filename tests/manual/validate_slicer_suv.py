"""Run Slicer's PET SUVbw CLI on the synthetic spatial audit fixtures.

After python -m spatial_audit --output DIR, set VOXPLANE_SPATIAL_AUDIT=DIR.
Use Slicer --no-main-window --no-splash --python-script tests/manual/validate_slicer_suv.py.
Only synthetic BQML cases with complete dose, weight and timing are in scope.
"""

from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
import traceback

import numpy as np
import pydicom
import slicer
from DICOMScalarVolumePlugin import DICOMScalarVolumePluginClass


ROOT = Path(os.environ["VOXPLANE_SPATIAL_AUDIT"]).resolve()


def measure(case, expected_delay):
    slicer.mrmlScene.Clear(0)
    manifest = json.loads((case / "case.json").read_text())
    assert not manifest.get("real") and manifest["case"]["pet_units"] == "BQML"
    paths = [case / row["path"] for row in sorted(manifest["sources"], key=lambda row: row["z"])]
    ds = pydicom.dcmread(paths[0], stop_before_pixels=True)
    assert ds.PatientID == "AUDIT" and ds.DecayCorrection == "START" and ds.Units == "BQML"
    drug, = ds.RadiopharmaceuticalInformationSequence
    injection = datetime.strptime(drug.RadiopharmaceuticalStartDateTime, "%Y%m%d%H%M%S")
    acquisition = datetime.strptime(ds.AcquisitionDateTime, "%Y%m%d%H%M%S")
    elapsed = (acquisition - injection).total_seconds()
    assert elapsed == expected_delay
    half_life = float(drug.RadionuclideHalfLife)
    scale = 1000. * float(ds.PatientWeight) / float(drug.RadionuclideTotalDose)
    group = case / "group-0"
    with np.load(group / "voxplane.npz") as v, np.load(group / "masks.npz") as masks:
        mask = masks["mask0"]
        values = v["pixels"].astype(float)
        activity = v["source_pixels"]
    expected = activity * scale * 2 ** (elapsed / half_life)
    np.testing.assert_allclose(values, expected, atol=1e-8, rtol=2e-7)

    # Pass a DICOM-only directory to the CLI, separate from the audit files.
    with tempfile.TemporaryDirectory() as temporary:
        source = Path(temporary)
        files = []
        for i, path in enumerate(paths):
            local = source / f"{i:04d}.dcm"
            local.write_bytes(path.read_bytes())
            files.append(str(local))
        volume = DICOMScalarVolumePluginClass().loadFilesWithSeriesReader("GDCM", files, "PET")
        np.testing.assert_array_equal(slicer.util.arrayFromVolume(volume), activity)
        labels = slicer.modules.volumes.logic().CreateAndAddLabelVolume(slicer.mrmlScene, volume, "ROI")
        slicer.util.updateVolumeFromArray(labels, mask.astype(np.int16))
        params = dict(PETDICOMPath=str(source), PETVolume=volume.GetID(), VOIVolume=labels.GetID())
        cli = slicer.cli.runSync(slicer.modules.petstandarduptakevaluecomputation, None, params)
        assert cli.GetStatusString() == "Completed", cli.GetErrorText()
        measured = np.array([float(cli.GetParameterAsString(key)) for key in ("SUVMin", "SUVMax", "SUVMean")])
    region = values[mask]
    stats = np.array([region.min(), region.max(), region.mean()])
    # The CLI prints six significant digits. Only report a clock-only difference
    # when *all three* statistics match the independent one-day offset hypothesis.
    status = "pass"
    if not np.allclose(measured, stats, rtol=6e-6, atol=0):
        assert (acquisition.date() - injection.date()).days == 1
        np.testing.assert_allclose(measured, stats * 2 ** (-86400 / half_life), rtol=6e-6, atol=0)
        status = "clock_only_difference"
    return dict(case=case.name, status=status, elapsed_seconds=elapsed, mask_voxels=int(mask.sum()),
                voxplane=stats.tolist(), slicer_cli=measured.tolist(),
                max_formula_error=float(np.max(np.abs(values - expected))))


try:
    results = [measure(ROOT / name, delay) for name, delay in (
        ("pet-bqml", 3600), ("pet-twenty-min", 1200), ("pet-midnight", 1200))]
    assert results[0]["status"] == results[1]["status"] == "pass"
    np.testing.assert_array_equal(results[1]["voxplane"], results[2]["voxplane"])
    report = dict(slicer=slicer.app.applicationVersion, unit="SUVbw",
                  statistics=["minimum", "maximum", "mean"], results=results)
    (ROOT / "slicer-suv.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    for result in results:
        print(result["case"], result["status"], result["slicer_cli"], flush=True)
except Exception:
    traceback.print_exc()
    slicer.app.exit(1)
else:
    slicer.app.exit(0)
