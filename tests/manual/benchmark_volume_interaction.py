"""Synthetic volume interaction checks. Run each sample in a fresh process.

QT_QPA_PLATFORM=offscreen .venv/bin/python tests/manual/benchmark_volume_interaction.py mr
QT_QPA_PLATFORM=offscreen .venv/bin/python tests/manual/benchmark_volume_interaction.py preview

These isolate controller latency and CPU texture preparation. They do not time
file import, GPU presentation or the user's display. No patient data is read.
"""
import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import perf_counter, sleep

import numpy as np
from PySide6.QtCore import QThreadPool, QTimer, Qt
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_volume_texture import new_backend
from test_volume_view import make_tab, volume
from voxplane.model.dicom_types import MrParameters
from voxplane.model.render_models import VolumeLoadResult


def sample(shape, mr):
    base = volume.__wrapped__()
    geometry = replace(base.geometry, slice_count=shape[0], rows=shape[1], columns=shape[2])
    meta = replace(base.representative_instance_meta,
                   mr_parameters=MrParameters() if mr else None, photometric_interpretation="MONOCHROME2")
    pixels = np.empty(shape, dtype=np.float32)
    return replace(base, modality_pixels=pixels, geometry=geometry, representative_instance_meta=meta)


def peak_mib():
    if sys.platform == "win32":
        import psutil
        return psutil.Process().memory_info().peak_wset / 2**20
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (2**20 if sys.platform == "darwin" else 1024)


def measure_mr(app, scaled):
    data = sample((128, 512, 512), True)
    pixels = data.modality_pixels
    rng = np.random.default_rng(81294)
    # Repeat a fixed distribution so an independent full percentile on one
    # plane has the same interior order statistics as the complete volume.
    plane = rng.integers(0, 4096, pixels.shape[1:], dtype=np.uint16).astype(np.float32)
    plane[0, :] = np.nan
    plane[1, 0], plane[-1, -1] = -137, 16000
    if scaled:
        plane *= np.float32(.0137)
    pixels[:] = plane
    pixels.flags.writeable = False
    finite = plane[np.isfinite(plane)].astype(np.float64)
    low, high = np.percentile(finite, (1, 99))
    automatic = ((low + high) / 2, high - low)
    full = ((finite.max() + finite.min()) / 2, finite.max() - finite.min())
    tab = make_tab()
    view = tab.activeViewport
    view.viewport_config = replace(view.viewport_config,
        series_meta=replace(view.viewport_config.series_meta, modality="MR"))
    view.request_render()
    result = VolumeLoadResult(response_id=view._request_id, viewport_id=view.viewportId,
                              series_uid=data.series_uid, volume=data)
    timer = QTimer()
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    beats = []
    timer.timeout.connect(lambda: beats.append(perf_counter()))
    try:
        timer.start(5)
        app.processEvents()
        start = perf_counter()
        beats.append(start)
        view.handleRenderResult(result)
        returned = perf_counter()
        while view.loadState == "loading" and perf_counter() - start < 30:
            app.processEvents()
            sleep(.0005)
        ready = perf_counter()
        beats.append(ready)
        timer.stop()
        assert view.loadState == "ready" and view.currentPresetId == "mr-general"
        np.testing.assert_allclose((view.windowCenter, view.windowWidth), automatic, atol=1e-7, rtol=0)
        durations = []
        for preset in ("mr-mip", "mr-bright", "mr-general", "mr-mip"):
            before = perf_counter()
            view.applyVolumePreset(preset)
            elapsed = perf_counter() - before
            expected = full if preset == "mr-mip" else automatic
            assert view.currentPresetId == preset
            np.testing.assert_allclose((view.windowCenter, view.windowWidth), expected, rtol=0, atol=1e-7)
            view.applyWindowPreset(.1, .25)
            before = perf_counter()
            view.autoWindow()
            auto = perf_counter() - before
            np.testing.assert_allclose((view.windowCenter, view.windowWidth), expected, rtol=0, atol=1e-7)
            durations.append(dict(preset=preset, apply_ms=elapsed*1e3, auto_ms=auto*1e3))
        return dict(shape=pixels.shape, automatic=automatic, mip=full,
                    receive_ms=(returned-start)*1e3, ready_ms=(ready-start)*1e3,
                    max_main_gap_ms=max(np.diff(beats))*1e3, changes=durations, peak_mib=peak_mib())
    finally:
        timer.stop()
        tab.dispose()
        QThreadPool.globalInstance().waitForDone()


def measure_preview():
    data = sample((768, 512, 512), False)
    pixels = data.modality_pixels
    plane = np.arange(512*512, dtype=np.float32).reshape(512, 512) % 3072 - 1024
    for z, target in enumerate(pixels):
        np.add(plane, z % 32, out=target)
        target[:, :16 + z % 2] = np.nan
    pixels[1, 3, 88] = 7500
    pixels.flags.writeable = False
    backend = new_backend()
    try:
        start = perf_counter()
        backend.set_volume(data)
        full = perf_counter()
        full_mib = peak_mib()
        # Emulate the limit becoming known at the first native draw. Do not
        # create an OpenGL context in an offscreen benchmark.
        backend._read_texture_limit = lambda: 512
        assert backend._update_texture_limit()
        backend.set_volume(data)
        end = perf_counter()
        total_mib = peak_mib()
        values, mask = backend._pixels, backend._mask_pixels
        assert values.shape == mask.shape == (512, 512, 512)
        assert backend.volume is data and backend.volume.modality_pixels is pixels
        for j in (0, 1, 7, 32, 315, 510, 511):
            i, remainder = divmod(j*(pixels.shape[0]-1), values.shape[0]-1)
            other = i + bool(remainder)
            valid = np.isfinite(pixels[i]) & np.isfinite(pixels[other])
            np.testing.assert_array_equal(mask[j], valid.astype(np.uint8)*255)
            fraction = remainder/(values.shape[0]-1)
            expected = pixels[i]*(1-fraction) + pixels[other]*fraction
            np.testing.assert_array_equal(values[j][valid], expected[valid])
        return dict(shape=pixels.shape, preview=values.shape, full_ms=(full-start)*1e3,
                    resize_ms=(end-full)*1e3, peak_before_mib=full_mib, peak_mib=total_mib,
                    values_sha256=sha256(memoryview(values)).hexdigest(),
                    mask_sha256=sha256(memoryview(mask)).hexdigest())
    finally:
        backend.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=("mr", "mr-scaled", "preview"))
    args = parser.parse_args()
    app = QApplication([])
    assert __debug__ and app.platformName() == "offscreen"
    result = measure_preview() if args.case == "preview" else measure_mr(app, args.case == "mr-scaled")
    print(json.dumps({"case": args.case, **result}, allow_nan=False))
