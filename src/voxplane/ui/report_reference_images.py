"""Render frozen measurement sources without driving any on-screen viewport."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from dataclasses import replace
import numpy as np
from voxplane.i18n import message as _msg
from voxplane.i18n.messages import error_message
from voxplane.ui.measurement_source import restore_request, frame_identity, pixel_fingerprint
from voxplane.ui.workspace_results import matches_report_sampling


def _verify_analysis_header(catalog, request, loader):
    """Compare the decoded frame to the scan, which supplies the renderer's pose and report identity."""
    from voxplane.core.dicom_scanner import _read_instance

    series = catalog.get_series(request.series_uid)
    expected = series.instances[request.slice_index]
    # The worker's bounded cache already holds the requested frame, including
    # flattened per-frame geometry for Enhanced CT.
    dataset, _ = loader.read_frame(expected.path, expected.frame_index)
    actual = _read_instance(expected.path, dataset)
    fields = ("study_instance_uid", "series_instance_uid", "sop_class_uid", "sop_instance_uid",
              "frame_index", "rows", "columns", "image_position_patient", "image_orientation_patient",
              "pixel_spacing", "image_facts", "patient_id", "patient_id_issuer", "patient_id_scope", "patient_name")
    if actual is None or any(getattr(actual, key) != getattr(expected, key) for key in fields):
        raise ValueError(_msg("analysis.sourceMismatch"))
    if series.patient_id_scope is None or actual.patient_id_scope != series.patient_id_scope:
        raise ValueError(_msg("analysis.sourceMismatch"))
    if any(getattr(actual, key) and getattr(series, key) and getattr(actual, key) != getattr(series, key)
           for key in ("study_instance_uid", "patient_id", "patient_id_issuer")):
        raise ValueError(_msg("analysis.sourceMismatch"))


def render_references(pictures, catalog, cancelled, progress):
    from voxplane.core.volume_manager import VolumeManager
    from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker
    renderer = DicomRenderWorker(catalog, VolumeManager(maximum_cache_bytes=256*1024**2))
    received, errors, output, warnings = [], [], [], []
    renderer.render_finished.connect(received.append, Qt.DirectConnection)
    renderer.render_failed.connect(errors.append, Qt.DirectConnection)
    for index, picture in enumerate(pictures):
        if cancelled.is_set():
            raise InterruptedError()
        analysis = picture.get("analysis", False)
        verify_stack = picture.get("verify_stack", False)
        expected = None
        check_plane = picture["source"].get("checkPlane", False)
        if (analysis or check_plane) and not picture["source"].get("pixelFingerprint"):
            raise ValueError(_msg("report.analysisNoFingerprint", id=picture["rows"][0]["id"]))
        received.clear()
        errors.clear()
        try:
            # Recheck every member against the request selected by grouping.
            for row in picture.get("rows", ()):
                if not matches_report_sampling(row, picture["frame"], picture["source"]):
                    raise ValueError(_msg("analysis.sourceMismatch"))
            request = restore_request(picture["source"], "report", display=picture["display"], cancel_event=cancelled)
            if verify_stack:
                series = catalog.get_series(request.series_uid)
                expected = series.instances[request.slice_index]
                frame = picture["frame"]
                if (not frame or frame[:3] != (request.series_uid, expected.sop_instance_uid, request.slice_index)
                        or picture["source"].get("frameIndex", expected.frame_index) != expected.frame_index):
                    raise ValueError(_msg("analysis.sourceMismatch"))
            renderer.handleRenderRequest(request)
            if cancelled.is_set():
                raise InterruptedError()
            if errors:
                raise ValueError(errors[0].error)
            if not received:
                raise ValueError(_msg("report.imageUnavailable"))
            result = received[0]
            from voxplane.ui.measurement_source import validate_cpr_source
            cpr = validate_cpr_source(picture["source"])
            if cpr is not None:
                from voxplane.core.cpr_session import volume_content_fingerprint
                from voxplane.core.render_cancellation import render_cancellation
                with render_cancellation(cancelled):
                    if result.volume is None or volume_content_fingerprint(result.volume) != cpr["fingerprint"]:
                        raise ValueError(_msg("analysis.sourceMismatch"))
                # CPR's navigation index is along its path; the stored affine,
                # dimensions and spacing still have to match the real plane.
                result = replace(result, frame_meta=replace(result.frame_meta,
                    slice_index=cpr["frameIndex"], slice_count=cpr["frameCount"]))
            actual = frame_identity(result.series_uid, result.frame_meta,
                getattr(result, "projection_mode", None), getattr(result, "slab_thickness_mm", 0.),
                phase=getattr(result, "phase_identifier", None),
                include_source_spacing=picture["source"].get("verifySourceSpacing", False))
            if actual != picture["frame"]:
                raise ValueError(_msg("analysis.sourceMismatch"))
            if analysis:
                if picture["source"]["frameIndex"] != result.frame_meta.instance_meta.frame_index:
                    raise ValueError(_msg("analysis.sourceMismatch"))
            if analysis or verify_stack:
                _verify_analysis_header(catalog, request, renderer._stack_loader)
            if expected_pixels := picture["source"].get("annotationPixels"):
                actual_pixels = result.source_pixel_fingerprint or result.pixel_fingerprint
                if actual_pixels != expected_pixels:
                    raise ValueError(_msg("analysis.sourceMismatch"))
            if cpr is None and picture["source"].get("pixelFingerprint"):
                pixels = result.image if result.frame_meta.pixel_value_meta.quantification == "color" else result.modality_pixel
                native = picture["source"].get("sourcePixelFingerprint")
                if ((native and native != getattr(result, "source_pixel_fingerprint", ""))
                        or pixel_fingerprint(pixels) != picture["source"]["pixelFingerprint"]):
                    raise ValueError(_msg("analysis.sourceMismatch"))
            if not picture.get("verify_only"):
                array = np.ascontiguousarray(result.image, dtype=np.uint8)
                channels = 1 if array.ndim == 2 else array.shape[2]
                fmt = {1: QImage.Format_Grayscale8, 3: QImage.Format_RGB888, 4: QImage.Format_RGBA8888}[channels]
                image = QImage(array.data, array.shape[1], array.shape[0], array.strides[0], fmt).copy()
                output.append((picture["caption"], image, picture["measurements"], result.frame_meta.geometry.pixel_spacing))
        except InterruptedError:
            raise
        except Exception as exc:
            # A missing illustration is recoverable. An unverified quantitative
            # result must never be written, even to a report without images.
            # A previously archived illustration without a revision can still
            # be shown as missing. Never substitute a different image for it.
            missing_legacy_image = (verify_stack and not picture.get("verify_only")
                                    and expected is not None and expected.source_revision is None
                                    and not expected.path.exists())
            if analysis or check_plane or (verify_stack and not missing_legacy_image):
                raise ValueError(_msg("report.analysisUnavailable", id=picture["rows"][0]["id"])) from exc
            reason = _msg("report.imageUnavailable")
            # Decoder and OS messages can contain patient names or full paths.
            if not picture.get("anonymous", True):
                reason += ": " + error_message(exc)
            warnings.append(reason)
            for row in picture["rows"]:
                row["reference_status"] = reason
        progress((index+1)/max(1, len(pictures)))
    return output, warnings
