"""Read one ordinary CT, one RLE CT, and one Enhanced CT with 100 frames.

Uses the same timestamps and pixel checks as the folder/ZIP benchmark. The
underlying source passed to the application is a single .dcm in each case.
Run from the repository root on a desktop with an unused output path.
"""

from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
import argparse
import json

import pydicom
from pydicom.uid import EnhancedCTImageStorage, RLELossless
from pydicom.dataset import Dataset
import benchmark_study as study


def item(**attrs):
    record = Dataset()
    for key, value in attrs.items():
        setattr(record, key, value)
    return record


def cases(root, count):
    folder, _, _ = study.make_case(root, count)
    files = sorted(folder.glob("*.dcm"), reverse=True)
    ds = pydicom.dcmread(files[0])
    raw = root / "one.dcm"
    raw.write_bytes(files[0].read_bytes())
    yield raw, 1
    rle = root / "rle.dcm"
    encoded = pydicom.dcmread(raw)
    encoded.compress(RLELossless, generate_instance_uid=False)
    encoded.save_as(rle, enforce_file_format=True)
    assert pydicom.dcmread(rle).pixel_array.tobytes() == ds.PixelData
    yield rle, 1
    multi = root / "enhanced.dcm"
    ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = EnhancedCTImageStorage
    ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = str(ds.SOPInstanceUID) + ".7"
    ds.NumberOfFrames = count
    ds.SharedFunctionalGroupsSequence = [
        item(
            PixelMeasuresSequence=[item(PixelSpacing=ds.PixelSpacing, SliceThickness=ds.SliceThickness)],
            PlaneOrientationSequence=[item(ImageOrientationPatient=ds.ImageOrientationPatient)],
            CTImageFrameTypeSequence=[
                item(
                    FrameType=["ORIGINAL", "PRIMARY", "AXIAL", "NONE"],
                    PixelPresentation="MONOCHROME",
                    VolumetricProperties="VOLUME",
                )
            ],
            PixelValueTransformationSequence=[item(RescaleSlope=1, RescaleIntercept=-1024, RescaleType="HU")],
            FrameVOILUTSequence=[item(WindowCenter=128, WindowWidth=256)],
        )
    ]
    for key in (
        "ImagePositionPatient",
        "ImageOrientationPatient",
        "PixelSpacing",
        "SliceThickness",
        "RescaleSlope",
        "RescaleIntercept",
        "WindowCenter",
        "WindowWidth",
    ):
        delattr(ds, key)
    frames = []
    pixels = bytearray()
    for i, path in enumerate(files):
        frame = pydicom.dcmread(path)
        assert tuple(frame.ImagePositionPatient) == (0, 0, i * 0.75)
        frames.append(
            item(
                FrameContentSequence=[item(StackID="1", InStackPositionNumber=i + 1)],
                PlanePositionSequence=[item(ImagePositionPatient=frame.ImagePositionPatient)],
            )
        )
        pixels.extend(frame.PixelData)
    ds.PerFrameFunctionalGroupsSequence = frames
    ds.PixelData = bytes(pixels)
    ds.save_as(multi, enforce_file_format=True)
    test = pydicom.dcmread(multi)
    assert test.PixelData == pixels and test.pixel_array.shape == (count, 512, 512)
    yield multi, count


def run(out, repeats):
    if not __debug__ or repeats < 1 or out.exists():
        raise ValueError("Use assertions, a positive repeat count and a new output path.")
    out.parent.mkdir(parents=True, exist_ok=True)
    dest = out.with_name(out.stem + "-frames")
    dest.mkdir()
    with TemporaryDirectory() as root:
        samples = list(cases(Path(root), 100))
        rows = []
        result = dict(
            runs=rows,
            cases=[
                dict(name=p.stem, frames=n, bytes=p.stat().st_size, sha256=sha256(p.read_bytes()).hexdigest())
                for p, n in samples
            ],
        )
        for i in range(repeats):
            order = samples[i % len(samples) :] + samples[: i % len(samples)]
            for p, n in order:
                with TemporaryDirectory() as home:
                    data = study.worker(p, n, "2d", dest / p.stem if not i else None, Path(home))
                assert data["source"] == "dicom"
                data.update(source=p.stem, repeat=i + 1)
                rows.append(data)
                result["summary"] = study.summarize(rows)
                tmp = dest / "writing"
                tmp.write_text(json.dumps(result, indent=2) + "\n")
                tmp.replace(out)
                print(i + 1, p.name, data["import_ms"], data["steps"][0]["from_drop_ms"], flush=True)
    print(study.format_summary(result["cases"], result["summary"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--repeats", type=int, default=6)
    args = parser.parse_args()
    run(args.output, args.repeats)
