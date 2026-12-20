"""Optional profiling inside a fresh synthetic benchmark worker only.

Record nested call durations without source paths, UIDs or hash values. Calls on
other threads are counted in the interval where they finish. Do not add nested
timings or compare the profiled runs with normal benchmark results.
"""
from contextlib import contextmanager, ExitStack
from functools import wraps
from pathlib import Path
from threading import get_ident, local
from time import perf_counter_ns, thread_time_ns
from unittest.mock import patch


@contextmanager
def profile_sources(*, presentation=False, timeline=None):
    from isotome_core import dicom_loader, dicom_scanner, pixel_codecs, source_identity
    import pydicom

    completed = []
    cursor = 0
    origin = perf_counter_ns()
    roles = {get_ident(): 0}
    context = local()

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

    def timer(fn, label, *, attribute_only=False):
        @wraps(fn)
        def timed(*args, **kwargs):
            # Skip configuration, imports and other non-image file operations.
            if label in ("stat", "open") and args[0].suffix != ".dcm":
                return fn(*args, **kwargs)
            if attribute_only and not getattr(context, "attribute", False):
                return fn(*args, **kwargs)
            start = perf_counter_ns()
            if timeline is not None:
                cpu = thread_time_ns()
            if label == "attribute_stat":
                context.attribute = True
                try:
                    value = fn(*args, **kwargs)
                finally:
                    context.attribute = False
            else:
                value = fn(*args, **kwargs)
            elapsed = perf_counter_ns() - start
            if timeline is not None:
                timeline.append(dict(phase=label, thread=roles.setdefault(get_ident(), len(roles)),
                                     start_ms=round((start-origin) / 1e6, 3), wall_ms=round(elapsed / 1e6, 3),
                                     cpu_ms=round((thread_time_ns()-cpu) / 1e6, 3)))
            completed.append((label, elapsed))
            if label == "revision" and isinstance(value.change, str):
                completed.append(("digest", elapsed))
            return value
        return timed

    with ExitStack() as stack:
        from isotome_core import scalar_display
        hooks = [
            (Path, "stat", "stat"),
            (Path, "open", "open"),
            (source_identity, "_windows_change", "windows_change"),
            (scalar_display, "pack_scalar", "pack"),
            (scalar_display, "resample_display", "resample"),
            (dicom_loader.DicomLoader, "load_dataset", "prepare_display"),
            (dicom_loader.DicomLoader, "apply_window", "window"),
            (dicom_scanner, "_read_frames", "scan"),
            (dicom_scanner, "_read_instance", "metadata"),
            (dicom_scanner, "file_revision", "revision"),
            (source_identity, "file_revision", "revision"),
            (pydicom, "dcmread", "header"),
            (dicom_loader.DicomLoader, "read_frame", "load"),
            (pixel_codecs, "decode_pixels", "decode"),
        ]
        # Older reference kernels can perform an independent path read.
        for name, label in (("fstat", "fstat"), ("_same_open_file", "same_file"),
                            ("_windows_file_id", "windows_id"),
                            ("_windows_path_stat", "attribute_stat")):
            if hasattr(source_identity, name):
                hooks.append((source_identity, name, label))
        if hasattr(dicom_loader.DicomLoader, "_read_frame"):
            hooks.append((dicom_loader.DicomLoader, "_read_frame", "read_frame"))
        if source_identity.os.name == "nt" and hasattr(source_identity, "_windows_path_stat"):
            import _winapi
            import msvcrt
            # Hooks are process-wide. Count only work performed by the thread
            # currently checking the path independently of its frame reader.
            for module, name, label in (
                    (_winapi, "CreateFile", "attribute_open"),
                    (msvcrt, "open_osfhandle", "attribute_adopt"),
                    (source_identity.os, "fstat", "attribute_fstat"),
                    (source_identity.os, "close", "attribute_close")):
                wrapped = timer(getattr(module, name), label, attribute_only=True)
                stack.enter_context(patch.object(module, name, wrapped))
        if presentation:
            from voxplane.ui.controller.viewport.image_2d.image_2d_viewport_controller import Image2DViewportController
            from voxplane.ui.dicom_image_provider import DicomImageProvider
            from voxplane.ui.workers import dicom_render_worker
            hooks.extend([
                (dicom_render_worker.DicomRenderWorker, "_handle_stack_request", "render_stack"),
                (dicom_render_worker, "pixel_fingerprint", "fingerprint"),
                (dicom_loader.DicomLoader, "rescale_pixels", "rescale"),
                (dicom_render_worker, "map_display", "map"),
                (Image2DViewportController, "_refresh_scalar_display", "refresh_scalar"),
                (DicomImageProvider, "set_scalar", "set_scalar"),
                (DicomImageProvider, "set_array", "set_array"),
                (DicomImageProvider, "requestImage", "request_image"),
            ])
        for module, name, label in hooks:
            wrapped = timer(getattr(module, name), label)
            if isinstance(vars(module).get(name), staticmethod):
                wrapped = staticmethod(wrapped)
            stack.enter_context(patch.object(module, name, wrapped))
        yield snapshot
