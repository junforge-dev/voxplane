"""Reopen de-identified synthetic DICOM with VoxPlane and prepare Slicer input."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pydicom

from voxplane.core.series_export import ExportRequest, export_series
from .cases import CASES as PHANTOMS, generate
from .real import verify


# Single-stack cases with a direct intensity comparison in the Slicer reader.
# The ordinary spatial suite covers the alternative representations separately.
CASES = tuple(c for c in PHANTOMS if not c.defect and c.phases == 1 and not c.mono1
              and not (c.enhanced and c.per_frame_scale))


def check_case(output, case):
    with TemporaryDirectory() as folder:
        root = Path(folder)
        manifest = generate(root, case)
        sources = tuple(root / item["path"] for item in manifest["files"])
        export = export_series(ExportRequest(sources, output / "exported", anonymous=True))
        files = sorted(export.directory.glob("*.dcm"))
        assert len(files) == export.file_count == len(sources), "Anonymous export incomplete"
        for before, after in zip(sources, files, strict=True):
            original, clean = pydicom.dcmread(before), pydicom.dcmread(after)
            assert clean.PatientIdentityRemoved == "YES"
            assert clean.PatientID != original.PatientID and clean.PatientName == "ANONYMOUS"
            assert not any(element.tag.is_private for element in clean.iterall())
            for key in ("StudyInstanceUID", "SeriesInstanceUID", "SOPInstanceUID", "FrameOfReferenceUID"):
                assert clean[key].value and clean[key].value != original[key].value
            assert clean.file_meta.TransferSyntaxUID == original.file_meta.TransferSyntaxUID
            assert clean.PixelData == original.PixelData

        target = output / case.name
        config = dict(name=case.name, paths=[str(p.resolve()) for p in files], expected_groups=1,
                      provenance="De-identified synthetic spatial phantom")
        result = verify(config, target)
        assert result["status"] == "pass", result
        group, = result["groups"]
        assert group["volume"] == "pass"
        # Do not infer dose-dependent SUV after stripping weight or time.
        # A native GML image retains its declared normalization.
        unit = "Bq/ml" if case.modality == "PT" and case.pet_units == "BQML" else manifest["unit"]
        assert group["unit"] == unit
        with np.load(root / "truth.npz") as truth, np.load(target / "group-0" / "voxplane.npz") as actual:
            np.testing.assert_allclose(actual["affine"], truth["affine"], atol=1e-5, rtol=0)
            for key in ("source_pixels", "pixels"):
                np.testing.assert_array_equal(actual[key], truth["pixels0"])
        return dict(case=case.name, files=len(files), unit=unit, voxels=group["stored_voxels_checked"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions for the comparison")
    args.output.mkdir(parents=True)
    rows = [check_case(args.output, case) for case in CASES]
    (args.output / "roundtrip.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"{len(rows)} synthetic cases, {sum(row['files'] for row in rows)} anonymous DICOM files")


if __name__ == "__main__":
    main()
