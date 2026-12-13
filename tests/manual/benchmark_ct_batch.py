"""Measure local, full-grid CT statistics and reuse on synthetic data.

Run with Python 3.13 and the locked dev environment. The default volume has
300 x 512 x 512 float32 voxels, two disjoint masks and no patient data.
Time includes loading and verifying the inputs again during execution.
"""
from argparse import ArgumentParser
import csv
import json
import math
import multiprocessing
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import perf_counter
from types import SimpleNamespace

import numpy as np
import psutil

from voxplane.application.ct_batch import write_manifest, write_region
from voxplane.application.ct_batch_queue import execute, preflight


def generate(folder, shape):
    rng = np.random.default_rng(211213)
    pixels = np.empty(shape, np.float32)
    for plane in pixels:
        plane[:] = rng.integers(-1024, 2048, size=plane.shape, dtype=np.int16)
    affine = np.diag([0.8, 0.7, 1.5, 1.0])
    uid = "1.2.826.0.1.3680043.10.543.211213"
    volume = SimpleNamespace(series_uid=uid, modality_pixels=pixels,
                             geometry=SimpleNamespace(voxel_to_patient=affine),
                             pixel_value_meta=SimpleNamespace(unit="HU"))
    manifest = folder / "manifest.csv"
    rows, expected = [], {}
    extent = tuple(n // 4 for n in shape)
    z, y, x = np.ogrid[tuple(slice(-1, 1, complex(0, n)) for n in extent)]
    mask = z*z + y*y + x*x <= 1
    for code, offset in (("R001", extent), ("R002", tuple(2*n for n in extent))):
        record = dict(id=code, series=uid, kind="segmentation", phase=None,
                      mask=mask, mask_offset=offset, mask_affine=affine)
        rows.append(write_region(folder, "S001", code, 1, volume, record))
        sample = pixels[tuple(slice(i, i+n) for i, n in zip(offset, extent))][mask].astype(np.float64)
        expected[code] = dict(voxel_count=len(sample), volume_cm3=len(sample)*0.8*0.7*1.5/1000,
                              mean_hu=sample.mean(), sd_hu=sample.std(ddof=0))
    assert len({r["ct"] for r in rows}) == 1
    write_manifest(manifest, rows)
    return manifest, expected


def benchmark(folder, shape):
    start = perf_counter()
    # Keep input generation and its memory allocator out of the queue RSS.
    with multiprocessing.get_context("spawn").Pool(1) as pool:
        manifest, expected = pool.apply(generate, (folder, shape))
    prepared = perf_counter()
    result = dict(shape=shape, dtype="float32", regions=len(expected),
                  platform=platform.platform(), python=platform.python_version(),
                  input_mib=sum(p.stat().st_size for p in folder.glob("*.nrrd")) / 2**20,
                  prepare_s=prepared-start, runs=[])
    root = folder / "private"
    process = psutil.Process()
    for iteration in range(2):
        stop = Event()
        samples = [process.memory_info().rss]

        def monitor():
            while not stop.wait(.01):
                samples.append(process.memory_info().rss)

        thread = Thread(target=monitor)
        thread.start()
        try:
            start = perf_counter()
            plan = preflight(manifest, root=root)
            ready = perf_counter()
            assert plan.counts["cases"] == 1 and plan.counts["ready"] == 2
            run = execute(plan, root, folder)
            finish = perf_counter()
        finally:
            stop.set()
            thread.join()
        assert not run.failures and run.reused == iteration * 2
        data = (run.output / "statistics.csv").read_bytes()
        if iteration == 0:
            original = data
        else:
            assert data == original
        with (run.output / "statistics.csv").open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        assert len(rows) == 2 and {r["region_id"] for r in rows} == set(expected)
        for row in rows:
            for key, value in expected[row["region_id"]].items():
                assert math.isclose(float(row[key]), value, rel_tol=1e-12, abs_tol=1e-12), key
        result["runs"].append(dict(preflight_s=ready-start, execution_s=finish-ready, total_s=finish-start,
                                   rss_start_mib=samples[0]/2**20, rss_peak_mib=max(samples)/2**20,
                                   verified_rows=len(rows), reused=run.reused))
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="voxplane-ct-benchmark-") as folder:
        report = benchmark(Path(folder), (32, 128, 128) if args.smoke else (300, 512, 512))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
