"""Stack fingerprints must identify the displayed quantitative plane exactly."""
from dataclasses import replace
from threading import Event, Thread, current_thread
import weakref

import numpy as np
from pydicom import uid
from PySide6.QtCore import Qt
import pytest

from basic_images import image, scan
from voxplane.application.series_catalog import SeriesCatalog
from voxplane.core.dicom_loader import DicomLoader
from voxplane.core.volume_manager import VolumeManager
from voxplane.model import StackRenderRequest, WindowLevel
from voxplane.ui.measurement_source import pixel_fingerprint
from voxplane.ui.workers import dicom_render_worker as render


def stack(tmp_path, shape=(768, 832)):
    samples = np.random.default_rng(442).integers(0, 4096, (2, *shape), dtype="u2")
    samples[:, 0, 0] = 0
    ds = image(uid.XRayAngiographicImageStorage, "XA", samples, frames=True)
    ds.FrameTime, ds.FrameIncrementPointer = 40, 0x00181063
    ds.RescaleSlope, ds.RescaleIntercept, ds.PixelPaddingValue = .5, -100, 0
    catalog = SeriesCatalog()
    catalog.update(scan(tmp_path, ds))
    worker = render.DicomRenderWorker(catalog, VolumeManager())
    results, failures = [], []
    worker.render_finished.connect(results.append, Qt.DirectConnection)
    worker.render_failed.connect(failures.append, Qt.DirectConnection)
    request = StackRenderRequest(request_id="r", viewport_id="v", series_uid=ds.SeriesInstanceUID,
                                 slice_index=0, window=WindowLevel(121, 312), inverted=True)
    return worker, request, results, failures, samples


def test_one_helper_reads_the_same_plane_during_windowing(tmp_path, monkeypatch):
    worker, request, results, failures, stored = stack(tmp_path)
    threads, seen = [], []
    ready, windowing = Event(), Event()
    apply = worker._stack_loader.apply_window

    def fingerprint(pixels):
        threads.append(current_thread())
        seen.append(weakref.ref(pixels))
        ready.set()
        assert windowing.wait(5)
        return pixel_fingerprint(pixels)

    def window(**kwargs):
        assert ready.wait(5)
        windowing.set()
        return apply(**kwargs)

    monkeypatch.setattr(render, "pixel_fingerprint", fingerprint)
    monkeypatch.setattr(worker._stack_loader, "apply_window", window)
    for index in (0, 1, 0):
        ready.clear()
        windowing.clear()
        worker.handleRenderRequest(replace(request, slice_index=index))
        assert not failures
        result = results.pop()
        expected = stored[index].astype("f4") * .5 - 100
        expected[stored[index] == 0] = np.nan
        assert seen[-1]() is result.modality_pixel
        np.testing.assert_array_equal(result.modality_pixel, expected)
        assert result.pixel_fingerprint == pixel_fingerprint(expected)
        np.testing.assert_array_equal(result.image, DicomLoader.apply_window(
            expected, request.window, True, voi_lut_function=result.frame_meta.instance_meta.voi_lut_function))
        del result
    assert len(threads) == 3 and len(set(threads)) == 1 and current_thread() not in threads
    # A Future can wake its waiter just before the executor drops its work item.
    assert worker._fingerprints.submit(current_thread).result(5) is threads[0]
    monkeypatch.undo()  # Release pytest's reference to the loader and its decoded cache.
    worker.clear_caches(Event())
    assert all(ref() is None for ref in seen)


@pytest.mark.parametrize("failure", ["cancel", "window", "hash"])
def test_failed_stack_does_not_publish_or_leak_hash_work(tmp_path, monkeypatch, failure):
    worker, request, results, failures, _ = stack(tmp_path)
    cancel, completed = Event(), Event()
    apply = worker._stack_loader.apply_window

    def fingerprint(pixels):
        try:
            if failure == "hash":
                raise ValueError("hash")
            return pixel_fingerprint(pixels)
        finally:
            completed.set()

    def window(**kwargs):
        if failure == "window":
            raise ValueError("window")
        if failure == "cancel":
            cancel.set()
        return apply(**kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(render, "pixel_fingerprint", fingerprint)
        patch.setattr(worker._stack_loader, "apply_window", window)
        worker.handleRenderRequest(replace(request, cancel_event=cancel))
    assert not results and completed.is_set()
    error = failures.pop().error
    if failure == "cancel":
        assert isinstance(error, InterruptedError)
    else:
        assert str(error) == failure
    worker.handleRenderRequest(replace(request, slice_index=1))
    assert not failures
    result = results.pop()
    assert result.pixel_fingerprint == pixel_fingerprint(result.modality_pixel)


@pytest.mark.parametrize("error", [RuntimeError, MemoryError])
def test_unavailable_thread_falls_back_without_retaining_the_queued_plane(tmp_path, monkeypatch, error):
    worker, request, results, failures, _ = stack(tmp_path)
    original = Thread.start
    starts = []

    def unavailable(thread):
        if thread.name.startswith("frame-fingerprint"):
            starts.append(thread.name)
            raise error("no worker")
        return original(thread)

    monkeypatch.setattr(Thread, "start", unavailable)
    refs = []
    for index in (0, 1):
        worker.handleRenderRequest(replace(request, slice_index=index))
        assert not failures
        result = results.pop()
        refs.append(weakref.ref(result.modality_pixel))
        assert result.pixel_fingerprint == pixel_fingerprint(result.modality_pixel)
        del result
    assert len(starts) == 1
    worker.clear_caches(Event())
    assert all(ref() is None for ref in refs)


def test_different_plane_returned_by_loader_is_rehashed(tmp_path, monkeypatch):
    worker, request, results, failures, _ = stack(tmp_path)
    original = worker._stack_loader.load_a_dicom

    def replace_plane(**kwargs):
        loaded = original(**kwargs)
        return replace(loaded, modality_pixel=loaded.modality_pixel + 1)

    monkeypatch.setattr(worker._stack_loader, "load_a_dicom", replace_plane)
    worker.handleRenderRequest(request)
    assert not failures
    result = results.pop()
    assert result.pixel_fingerprint == pixel_fingerprint(result.modality_pixel)


def test_replaced_source_is_rejected_before_starting_another_hash(tmp_path, monkeypatch):
    worker, request, results, failures, _ = stack(tmp_path)
    worker.handleRenderRequest(request)
    assert not failures
    results.clear()
    hashes = []
    monkeypatch.setattr(render, "pixel_fingerprint", hashes.append)
    path = worker.series_catalog.get_series(request.series_uid).instances[0].path
    replacement = tmp_path / "replacement"
    replacement.write_bytes(path.read_bytes())
    replacement.replace(path)
    for index in (0, 1):
        worker.handleRenderRequest(replace(request, slice_index=index))
        assert isinstance(failures.pop().error, ValueError)
    assert not results and not hashes


@pytest.mark.parametrize("mode", ["small", "legacy"])
def test_small_plane_and_legacy_loader_stay_synchronous(tmp_path, monkeypatch, mode):
    worker, request, results, failures, _ = stack(tmp_path, (63, 91) if mode == "small" else (768, 832))
    threads = []

    def fingerprint(pixels):
        threads.append(current_thread())
        return pixel_fingerprint(pixels)

    monkeypatch.setattr(render, "pixel_fingerprint", fingerprint)
    if mode == "legacy":
        monkeypatch.delattr(DicomLoader, "observe_display_pixels", raising=False)
    worker.handleRenderRequest(request)
    assert not failures and threads == [current_thread()]
    result = results.pop()
    assert result.pixel_fingerprint == pixel_fingerprint(result.modality_pixel)
