"""Compare six CT transfer syntaxes with identical decoded samples.

Run from the repository root with tests/manual on sys.path. Only fixture creation
needs imagecodecs 2026.10.10. The child that measures the reader uses the
ordinary locked application dependencies. Pass an unused output path.
"""
import argparse
from hashlib import sha256
import importlib
import json
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory

import numpy as np
import pydicom
from pydicom.encaps import encapsulate
from pydicom.uid import (
    ExplicitVRLittleEndian, RLELossless, JPEGLSLossless,
    JPEG2000Lossless, HTJ2KLossless, HTJ2KLosslessRPCL,
)

import benchmark_study as study
from voxplane.core.pixel_codecs import decode_pixels


SYNTAX = {
    "original": ExplicitVRLittleEndian,
    "rle": RLELossless,
    "jls": JPEGLSLossless,
    "j2k": JPEG2000Lossless,
    "htj2k": HTJ2KLossless,
    "rpcl": HTJ2KLosslessRPCL,
}
VIEWS = ("2d", "mpr", "3d")


def trials(repeats):
    # Across six repetitions, each syntax takes every position for each view.
    names = tuple(SYNTAX)
    for rep in range(repeats):
        for offset in range(len(VIEWS)):
            view = VIEWS[(rep + offset) % len(VIEWS)]
            start = (rep + VIEWS.index(view) * 2) % len(names)
            for name in names[start:] + names[:start]:
                yield rep + 1, view, name


def encoded(path, values, syntax, dest, ic):
    ds = pydicom.dcmread(path)
    if syntax in (HTJ2KLossless, HTJ2KLosslessRPCL):
        rpcl = syntax == HTJ2KLosslessRPCL
        options = dict(bitspersample=16, resolutions=4, tlm=True, rgb=False,
                       reversible=True, prog_order="RPCL" if rpcl else "LRCP")
        if rpcl:
            options["tilepart"] = ic.HTJ2K.TILEPART.RESOLUTIONS
        stream = ic.htj2k_encode(values, **options)
        np.testing.assert_array_equal(ic.htj2k_decode(stream), values)
        ds.file_meta.TransferSyntaxUID = syntax
        ds.PixelData = encapsulate([stream])
        ds["PixelData"].VR = "OB"
        ds["PixelData"].is_undefined_length = True
    else:
        ds.compress(syntax, generate_instance_uid=False)
    ds.save_as(dest, enforce_file_format=True)


def generate(root, count, ic):
    original, _, _ = study.make_case(root, count)
    files = sorted(original.glob("*.dcm"), reverse=True)
    assert len(files) == count
    cases = []
    for name, syntax in SYNTAX.items():
        folder = original if syntax == ExplicitVRLittleEndian else root / name
        if folder != original:
            folder.mkdir()
        digest = sha256()
        size = 0
        for index, path in enumerate(files):
            values = pydicom.dcmread(path).pixel_array
            assert values.shape == (512, 512) and values.dtype == np.uint16
            assert values[0, 0] == 1024 + index and values[256, 256] == 1136
            target = folder / path.name
            if folder != original:
                encoded(path, values, syntax, target, ic)
            assert pydicom.dcmread(target, stop_before_pixels=True).file_meta.TransferSyntaxUID == syntax
            actual = decode_pixels(target)
            np.testing.assert_array_equal(actual, values)
            digest.update(np.asarray(actual, dtype="<u2").tobytes())
            size += target.stat().st_size
        cases.append(dict(name=name, syntax=str(syntax), folder=folder.name, bytes=size,
                          slices=count, pixel_sha256=digest.hexdigest()))
    assert len({case["pixel_sha256"] for case in cases}) == 1
    return cases


def run(out, count, repeats, ic):
    dest = out.with_name(out.stem+"-frames")
    dest.mkdir(parents=True)
    draft = dest / "pending.json"
    with TemporaryDirectory(prefix="ct-codecs-") as temp:
        root = Path(temp)
        cases = generate(root, count, ic)
        print("Verified", [(c["name"], c["bytes"]) for c in cases], flush=True)
        inputs = {c["name"]: root / c["folder"] for c in cases}
        runs = []
        result = dict(cases=cases, runs=runs, encoder=ic.htj2k_version(), imagecodecs=ic.__version__)
        for rep, view, name in trials(repeats):
            shots = dest / name / view if rep == 1 else None
            with TemporaryDirectory(prefix="profile-") as profile:
                sample = study.worker(inputs[name], count, view, shots, Path(profile))
            assert sample["source"] == "folder" and sample["slices"] == count
            assert sample["observed_views"] == [view]
            sample.update(repeat=rep, codec=name)
            runs.append(sample)
            draft.write_text(json.dumps(result, indent=2)+"\n")
            draft.replace(out)
            print(rep, name, view, sample["steps"][0]["from_drop_ms"], flush=True)
    for name in SYNTAX:
        times = [median(r["steps"][0]["from_drop_ms"] for r in runs
                        if r["route"] == view and r["codec"] == name) for view in VIEWS]
        print(name, *times)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--slices", type=int, default=100)
    p.add_argument("--repeats", type=int, default=6)
    p.add_argument("--encoder-dir", type=Path, help="Directory containing the optional imagecodecs module")
    args = p.parse_args()
    if not __debug__ or args.repeats < 1 or not 32 <= args.slices <= 4096:
        p.error("Enable assertions, use positive repeats and request 32 to 4096 slices.")
    if args.output.exists():
        p.error("Choose a new output path.")
    if args.encoder_dir:
        sys.path.append(str(args.encoder_dir.resolve(strict=True)))
    encoder = importlib.import_module("imagecodecs")
    run(args.output, args.slices, args.repeats, encoder)
