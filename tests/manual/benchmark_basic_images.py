"""Compare synthetic presentation images and controls on a native desktop.

Use a new output path. --reference expects src/voxplane and packages/isotome-*/src
from a matched source pair. Each row runs in a new process, sharing only the
unchanged synthetic inputs. Sample the reference first and reverse order by pair.
"""
import argparse
from bisect import bisect_left
import json
import math
import os
from pathlib import Path
import random
import sys
from tempfile import TemporaryDirectory

import numpy as np
import pydicom
from pydicom import uid
from pydicom.dataset import FileDataset, FileMetaDataset

import benchmark_study

CASES = ("startup", "dx", "es", "us", "xa", "ct", "ct-zip", "mr", "petct")
SHAPES = {
    "dx": (uid.DigitalXRayImageStorageForPresentation, 1, 4096, 4096, 16),
    "es": (uid.VLEndoscopicImageStorage, 100, 1080, 1920, 8),
    "us": (uid.UltrasoundMultiFrameImageStorage, 300, 480, 640, 8),
    "xa": (uid.XRayAngiographicImageStorage, 300, 1024, 1024, 12),
    "mr": (uid.MRImageStorage, 128, 256, 256, 16),
}


def seeks(count, first):
    return random.Random(21617).sample([i for i in range(count) if i != first], min(24, count - 1))


def display_fps(commits, swaps):
    """Each new image must have a distinct surface presentation before the next update."""
    assert len(commits) >= 2
    indices = [i for i, _ in commits]
    assert indices == list(range(indices[0], indices[0] + len(indices)))
    displayed = []
    for _, commit in commits:
        pos = bisect_left(swaps, commit)
        assert pos < len(swaps) and (not displayed or displayed[-1] < swaps[pos])
        displayed.append(swaps[pos])
    return (len(displayed) - 1) / (displayed[-1] - displayed[0])


def make_object(kind, count, rows, cols, bits, sop):
    meta = FileMetaDataset()
    meta.TransferSyntaxUID = uid.ExplicitVRLittleEndian
    ds = FileDataset(None, {}, file_meta=meta, preamble=bytes(128))
    ds.SOPClassUID = meta.MediaStorageSOPClassUID = sop
    ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.FrameOfReferenceUID = (uid.generate_uid() for _ in range(3))
    ds.Modality = kind.upper()
    ds.PatientID, ds.PatientName = "SYNTHETIC", "Synthetic^Benchmark"
    ds.SeriesNumber, ds.SeriesDescription = 1, f"Synthetic {ds.Modality}"
    ds.Rows, ds.Columns = rows, cols
    ds.BitsAllocated = 8 if bits == 8 else 16
    ds.BitsStored, ds.HighBit, ds.PixelRepresentation = bits, bits - 1, 0
    if kind == "es":
        ds.PhotometricInterpretation, ds.SamplesPerPixel, ds.PlanarConfiguration = "RGB", 3, 0
    else:
        ds.PhotometricInterpretation, ds.SamplesPerPixel = "MONOCHROME2", 1
        ds.WindowCenter, ds.WindowWidth = 2 ** (bits - 1), 2 ** bits
    if kind == "mr":
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.PixelSpacing, ds.SliceThickness = [.8, .8], 2
    if kind == "dx":
        ds.PresentationIntentType = "FOR PRESENTATION"
        ds.PresentationLUTShape = "IDENTITY"
    if kind in ("us", "xa"):
        ds.NumberOfFrames, ds.FrameTime, ds.FrameIncrementPointer = count, 40, 0x00181063
    return ds


def create_input(root, kind, *, small=False):
    """Keep generated data out of the process being measured."""
    from benchmark_volume_assembly import generate_case
    if kind == "startup":
        return root, 0, 0
    if kind in ("ct", "ct-zip"):
        count = 16 if small else 1000
        folder, archive, sizes = benchmark_study.make_case(root, count)
        return ((folder, count, sizes["dicom_bytes"]) if kind == "ct"
                else (archive, count, sizes["zip_bytes"]))
    folder = root / kind
    folder.mkdir()
    if kind == "petct":
        count, size = (8, 64) if small else (128, 256)
        ct = generate_case(folder / "ct", "ct", count, size)
        pt = generate_case(folder / "pt", "pet", count, size)
        first = pydicom.dcmread(ct[0], stop_before_pixels=True)
        # The baseline volume-assembly phantom has no CT unit declaration.
        # PET/CT requires an unambiguous HU source.
        for path in ct + pt:
            item = pydicom.dcmread(path)
            if item.Modality == "CT":
                item.ImageType, item.RescaleType = ["ORIGINAL", "PRIMARY", "AXIAL"], "HU"
            else:
                item.StudyInstanceUID = first.StudyInstanceUID
                item.FrameOfReferenceUID = first.FrameOfReferenceUID
                item.SeriesNumber = 2
            pixels = item.pixel_array.copy()
            y, r = size // 3, size // 12
            for x, level in [(size // 3, 0), (2 * size // 3, 65535)]:
                pixels[y-r:y+r, x-r:x+r] = level
            item.PixelData = pixels.astype("<u2").tobytes()
            item.save_as(path, enforce_file_format=True)
        return folder, count, sum(p.stat().st_size for p in ct + pt)

    sop, count, rows, cols, bits = SHAPES[kind]
    if small:
        count, rows, cols = min(8, count), 96, 128
    ds = make_object(kind, count, rows, cols, bits, sop)
    multiframe = kind in ("xa", "us")
    length = count if multiframe else 1
    shape = (length, rows, cols, 3) if kind == "es" else (length, rows, cols)
    values = np.empty(shape, dtype="u1" if bits == 8 else "<u2")
    # A textured background plus two broad markers distinguish all 300 source frames.
    rng = np.random.default_rng(215216217)
    for i in range(count):
        frame = values[i if multiframe else 0]
        frame[:] = rng.integers(0, 2**bits, frame.shape, dtype=values.dtype)
        for x, level in [(cols // 3, 20 + i % 200), (2 * cols // 3, 40 + 120 * (i // 200))]:
            start, end = x - cols // 12, x + cols // 12
            sample = ((level, 255 - level, 87) if kind == "es" else round(level * (2**bits - 1) / 255))
            frame[rows // 3:2 * rows // 3, start:end] = sample
        if multiframe and i + 1 < count:
            continue
        ds.InstanceNumber = 1 if multiframe else i + 1
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = uid.generate_uid()
        if kind == "mr":
            ds.ImagePositionPatient = [0, 0, 2 * i]
        ds.PixelData = values.tobytes()
        path = folder / f"{ds.InstanceNumber:04}.dcm"
        ds.save_as(path, enforce_file_format=True)
    source = path if multiframe or count == 1 else folder
    return source, count, sum(p.stat().st_size for p in folder.glob("*.dcm"))


def sample(source, count, kind, reference):
    script = Path(__file__).with_name("benchmark_basic_worker.py")
    cmd = [sys.executable, str(script), str(source), str(count), kind]
    env = os.environ.copy()
    if reference:
        paths = [reference / "src"] + [reference / "packages" / ("isotome-" + p) / "src"
                                        for p in ("core", "ai", "pacs")]
        assert all(p.is_dir() for p in paths)
        env["PYTHONPATH"] = os.pathsep.join(str(p) for p in paths)
        cmd.append(str(reference))
    with TemporaryDirectory(prefix="basic-profile-") as profile:
        if kind == "startup":
            cmd = [sys.executable, str(script.with_name("benchmark_startup.py")), "--worker"]
            data = benchmark_study.sample_process(cmd, Path(profile), kind, env)
            assert not data["vtk_loaded"] and not data["highdicom_loaded"]
            return dict(data, route=kind, outcome="shown", first_ms=round(1000 * data["first_frame_s"], 3))
        data = benchmark_study.sample_process(cmd, Path(profile), kind, env)
    assert data["route"] == kind and data["slices"] == count
    if not reference:
        assert data["outcome"] == "shown", data
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--cases", nargs="+", choices=CASES, default=CASES)
    parser.add_argument("--repeats", type=int, default=6)
    parser.add_argument("--small", action="store_true", help="Only exercise the harness. Not comparable to full runs.")
    args = parser.parse_args()
    if not __debug__ or args.repeats <= 0:
        parser.error("Enable assertions and use a positive repetition count")
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf8") as output:
        for kind in args.cases:
            with TemporaryDirectory(prefix="basic-images-") as work:
                source, count, size = create_input(Path(work), kind, small=args.small)
                for run in range(args.repeats):
                    pair = [args.reference.resolve(), None] if args.reference else [None]
                    for ref in reversed(pair) if run % 2 else pair:
                        label = "reference" if ref else "candidate"
                        row = sample(source, count, kind, ref)
                        row.update(build=label, pair=run + 1, size_bytes=size, small=args.small)
                        if row.get("seeks_ms"):
                            samples = sorted(row["seeks_ms"])
                            row["seek_p95_ms"] = samples[math.ceil(.95 * len(samples)) - 1]
                        print(json.dumps(row), file=output, flush=True)
                        print(kind, run + 1, label, row["outcome"], row.get("first_ms"),
                              row.get("seek_p95_ms"), row.get("display_fps"), flush=True)


if __name__ == "__main__":
    main()
