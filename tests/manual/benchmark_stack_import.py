"""Measure 1,000 synthetic disk CTs, warm file cache, no patient data.

.venv/bin/python tests/manual/benchmark_stack_import.py /tmp/stack.json
Time the production scanner, then source decode + default window separately.
Qt startup, IPC and GPU presentation are excluded. A/B runs use the same files.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from time import perf_counter

import numpy as np

from benchmark_volume_assembly import generate_case
from voxplane.core.dicom_loader import DicomLoader
from voxplane.core.dicom_scanner import DicomFolderScanner


def run(folder, paths):
    scanner = DicomFolderScanner()
    start = perf_counter()
    snapshots = scanner.scan_files(paths, folder=folder, can_publish=lambda: False)
    snapshot = next(snapshots)
    scanned = perf_counter()
    assert len(snapshot.series) == 1 and len(snapshot.series[0].instances) == len(paths)
    loader = DicomLoader()
    digest = sha256()
    times = []
    for instance in snapshot.series[0].instances:
        start_frame = perf_counter()
        header, pixels = loader.read_frame(instance.path)
        displayed = loader.load_dataset(header, None, False, modality_pixels=pixels)
        times.append((perf_counter() - start_frame) * 1000)
        digest.update(displayed.image)
        digest.update(pixels)
    return dict(scan_ms=(scanned - start) * 1000, decode_first_ms=times[0],
                frame_p50_ms=median(times), frame_p95_ms=float(np.percentile(times, 95)),
                cache_mib=loader.cache_bytes / 2**20, sha256=digest.hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    folder = Path("build/benchmark-stack-1000").resolve()
    paths = generate_case(folder, "ct", slices=1000)
    runs = [run(folder, paths) for _ in range(3)]
    assert len({r["sha256"] for r in runs}) == 1
    result = dict(slices=len(paths), runs=runs, medians={
        k: median(r[k] for r in runs) for k in runs[0] if k.endswith("_ms")})
    args.output.write_text(json.dumps(result, indent=2)+"\n")
    print(result['medians'])
