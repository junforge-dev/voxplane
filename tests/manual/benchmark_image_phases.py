"""Optional profiling inside a fresh synthetic benchmark worker only.

Record nested call durations without source paths, UIDs or hash values. Calls on
other threads are counted in the interval where they finish. Do not add nested
timings or compare the profiled runs with normal benchmark results.
"""
from contextlib import contextmanager, ExitStack
from functools import wraps
from time import perf_counter_ns
from unittest.mock import patch


@contextmanager
def profile_sources(*, display=False):
    from isotome_core import dicom_loader, dicom_scanner, pixel_codecs, source_identity
    import pydicom

    completed = []
    cursor = 0

    def snapshot():
        nonlocal cursor
        end = len(completed)
        summary = {}
        for label, duration in completed[cursor:end]:
            group = summary.setdefault(label, {"calls": 0, "ms": 0, "max_ms": 0})
            group["calls"] += 1
            group["ms"] += duration
            group["max_ms"] = max(group["max_ms"], duration)
        cursor = end
        for group in summary.values():
            for key in ("ms", "max_ms"):
                group[key] = round(group[key] / 1e6, 3)
        return summary

    def timer(fn, label):
        @wraps(fn)
        def timed(*args, **kwargs):
            start = perf_counter_ns()
            value = fn(*args, **kwargs)
            elapsed = perf_counter_ns() - start
            completed.append((label, elapsed))
            if label == "revision" and isinstance(value.change, str):
                completed.append(("digest", elapsed))
            return value
        return timed

    with ExitStack() as stack:
        if display:
            from isotome_core import scalar_display
            from voxplane.ui.workers import dicom_render_worker as worker
            loader = dicom_loader.DicomLoader
            for name, label in (("rescale_pixels", "rescale"), ("apply_window", "window")):
                stack.enter_context(patch.object(loader, name, staticmethod(timer(getattr(loader, name), label))))
            for name, label in (("pack_scalar", "pack"), ("resample_display", "resample")):
                stack.enter_context(patch.object(scalar_display, name, timer(getattr(scalar_display, name), label)))
            stack.enter_context(patch.object(loader, "load_dataset", timer(loader.load_dataset, "presentation")))
            stack.enter_context(patch.object(worker, "pixel_fingerprint", timer(worker.pixel_fingerprint, "fingerprint")))
            stack.enter_context(patch.object(worker, "map_display", timer(worker.map_display, "map")))
        for module, name, label in (
            (dicom_scanner, "_read_frames", "scan"),
            (dicom_scanner, "_read_instance", "metadata"),
            (dicom_scanner, "file_revision", "revision"),
            (source_identity, "file_revision", "revision"),
            (pydicom, "dcmread", "header"),
            (dicom_loader.DicomLoader, "read_frame", "load"),
            (pixel_codecs, "decode_pixels", "decode"),
        ):
            stack.enter_context(patch.object(module, name, timer(getattr(module, name), label)))
        yield snapshot
