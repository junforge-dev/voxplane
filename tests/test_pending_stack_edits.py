"""Hold real Stack requests until the test delivers the matching response."""
from dataclasses import replace

import pytest

from voxplane.model import RenderFailure, WindowLevel, WindowLevelChange

from test_mtf_controller import capture_tasks, deliver_frame, draw, finish, mtf_viewport, qt_app


def test_cursor_waits_for_the_requested_pixels_even_without_mouse_motion(mtf_viewport):
    view, first = mtf_viewport
    cursor = view.cursorController
    view.updateCursorPosition(1, 1, 2, 1, 2, 1, True, .1, .1)
    info = cursor.cursorInfo
    assert info["inside"]
    seen = []
    cursor.cursorInfoChanged.connect(lambda: seen.append(cursor.cursorInfo))
    second = _request_second(view, first)
    assert not cursor.cursorInfo["inside"] and not seen[-1]["inside"]
    view.updateCursorPosition(1, 1, 2, 1, 2, 1, True, .1, .1)
    assert not cursor.cursorInfo["inside"]
    view.handleRenderResult(second)
    assert cursor.cursorInfo["inside"] and seen[-1]["inside"]
    assert float(cursor.cursorInfo["value"]) == pytest.approx(float(info["value"]) + 100, abs=.1)
    assert all(readout["value"] != info["value"] for readout in seen)


def test_window_preview_keeps_a_verified_sample_but_cannot_release_a_pending_slice(mtf_viewport):
    view, first = mtf_viewport
    cursor = view.cursorController
    view.updateCursorPosition(1, 1, 2, 1, 2, 1, True, .1, .1)
    initial = cursor.cursorInfo
    assert initial["inside"]
    for center in (15, 30, 45):
        view.apply_window_level(WindowLevelChange(WindowLevel(center, 380), False))
        assert cursor.cursorInfo == initial
    second = _request_second(view, first)
    assert not cursor.cursorInfo["inside"]
    view.setSliceIndex(0)
    view.apply_window_level(WindowLevelChange(WindowLevel(75, 400), False))
    assert view.sliceIndex == view._frame_meta.slice_index == 0
    assert not cursor.cursorInfo["inside"]
    view.handleRenderResult(second)
    assert not cursor.cursorInfo["inside"]
    view.handleRenderResult(replace(first, response_id=view._latest_request_id))
    assert cursor.cursorInfo == initial


def test_window_adjustment_after_read_failure_hides_unverified_pixels_until_retry(mtf_viewport):
    view, first = mtf_viewport
    cursor = view.cursorController
    view.updateCursorPosition(1, 1, 2, 1, 2, 1, True, .1, .1)
    initial = cursor.cursorInfo
    assert initial["inside"]

    def adjust(center):
        view.apply_window_level(WindowLevelChange(WindowLevel(center, 385), False))
        return view._latest_request_id

    request = adjust(17)
    assert cursor.cursorInfo == initial
    for center in (31, 49):
        view.handleRenderFailure(RenderFailure(
            request_id=request, viewport_id=first.viewport_id, error=OSError("unavailable")))
        assert view.loadState == "error" and not cursor.cursorInfo["inside"]
        previous, request = request, adjust(center)
        assert request != previous and view.loadState == "loading" and view.render_pending
        view.handleRenderResult(replace(first, response_id=previous))
        assert not view.imageSource and not cursor.cursorInfo["inside"]
    window = WindowLevel(49, 385)
    deliver_frame(view, replace(first, frame_meta=replace(first.frame_meta, window=window, inverted=False)))
    assert view.loadState == "ready" and not view.render_pending
    assert view._frame_meta.window == view.current_window == window
    view.updateCursorPosition(1, 1, 2, 1, 2, 1, True, .1, .1)
    assert cursor.cursorInfo == initial


@pytest.mark.parametrize("column,row", [
    (-1, 1), (1, -1), (500, 1), (1, 500), (float("nan"), 1), (1, float("inf")),
])
def test_stale_cursor_coordinate_cannot_wrap_or_overrun_pixels(mtf_viewport, column, row):
    view, _ = mtf_viewport
    view.updateCursorPosition(1, 1, 2, 1, 2, 1, True, .1, .1)
    assert view.cursorController.cursorInfo["inside"]
    view.updateCursorPosition(1, 1, column, row, column, row, True, .1, .1)
    assert not view.cursorController.cursorInfo["inside"]


def _request_second(view, first):
    view.setSliceIndex(1)
    assert view.render_pending and view.sliceIndex == 1 and view._frame_meta.slice_index == 0
    return replace(
        first, response_id=view._latest_request_id,
        image=255 - first.image, modality_pixel=first.modality_pixel + 100,
        frame_meta=replace(first.frame_meta, slice_index=1,
                           instance_meta=replace(first.frame_meta.instance_meta, sop_instance_uid="sop-2")),
    )


@pytest.mark.parametrize("method", ["beginAnnotation", "addAnnotation", "paste_copy"])
def test_pending_stack_rejects_direct_text_edits(mtf_viewport, method):
    view, first = mtf_viewport
    text = view.textAnnotationController
    text.setAnnotationText("First frame")
    text.addAnnotation(10, 10, 20, 20)
    original = dict(text._annotations)
    payload = text.selected_copy()
    assert payload and len(original) == 1

    def edit():
        if method == "beginAnnotation":
            return text.beginAnnotation(30, 30)
        if method == "paste_copy":
            return text.paste_copy(payload, [(30, 30), (60, 60)])
        return text.addAnnotation(30, 30, 60, 60)

    second = _request_second(view, first)
    assert not edit()
    assert text._annotations == original and not text._draft_id and not text.annotationItems
    view.handleRenderResult(second)
    edit()
    if method == "beginAnnotation":
        text.finishAnnotation(60, 60)
    assert len(text._annotations) == 2 and len(text.annotationItems) == 1
    note = text._annotations[text.annotationItems[0]["annotationId"]]
    assert note.slice_index == note.frame_key[2] == 1 and note.frame_key[1] == "sop-2"


def test_repeated_slice_number_is_not_proof_that_the_frame_is_ready(mtf_viewport):
    view, first = mtf_viewport
    text = view.textAnnotationController
    text.addAnnotation(10, 10, 20, 20)
    original = dict(text._annotations)
    second = _request_second(view, first)
    view.setSliceIndex(0)
    view.handleRenderResult(second)
    assert view.render_pending and view.sliceIndex == view._frame_meta.slice_index == 0
    assert not text.beginAnnotation(15, 15)
    assert text._annotations == original and not text.annotationItems
    deliver_frame(view, first)
    assert text.annotationItems and text.beginAnnotation(15, 15)
    text.finishAnnotation(40, 40)
    assert len(text.annotationItems) == 2


@pytest.mark.parametrize("tool", ["measure:rect", "service:mtf", "service:fwhm"])
def test_return_to_pending_stack_cannot_edit_previous_roi_under_a_cached_result(mtf_viewport, monkeypatch, tool):
    view, first = mtf_viewport
    if tool == "measure:rect":
        view._tool_controller.selectInteraction(tool)
    else:
        view._tool_controller.selectService(tool)
    profile = view.activeProfileController if tool != "measure:rect" else None
    roi = view.activeAnnotationController
    jobs = capture_tasks(view, monkeypatch, profile) if profile is not None else []
    start, end = ((25, 61), (102, 66)) if tool == "service:fwhm" else ((10, 20), (110, 110))
    draw(view, start, end)
    original, = roi.committed_measurements
    if profile is not None:
        finish(view, jobs[0])
        result = profile.currentResult
        assert result

    second = _request_second(view, first)
    assert not roi.visible_measurements
    if profile is not None:
        assert not profile.currentResult
    view.setSliceIndex(0)
    view.handleRenderResult(second)  # B arrived after the return to A was requested.
    assert view.render_pending and view.sliceIndex == view._frame_meta.slice_index == 0
    assert view._modality_pixel is first.modality_pixel

    # The requested and displayed indices agree again, but the profile's
    # frame and pixels have been cleared. An edit here could retain the old
    # analysis under the same ROI id without scheduling a replacement.
    resized = end[0] + 4, end[1] + 2
    view.beginInteraction(0, 0, 1, True, *end, .1, .1)
    started = roi.has_active_transaction
    view.endInteraction(50, 50, True, *resized)
    deliver_frame(view, first)
    assert roi.visible_measurements == (original,) and not started
    if profile is not None:
        assert profile.currentResult == result and len(jobs) == 1

    # The same handle must become editable once A really arrives.
    draw(view, end, resized)
    updated, = roi.visible_measurements
    assert updated.measurement_id == original.measurement_id and updated.points != original.points
    if profile is not None:
        assert len(jobs) == 2 and not profile.currentResult


@pytest.mark.parametrize("tool", ["service:mtf", "service:fwhm"])
def test_failed_stack_return_hides_profile_geometry_until_verified_pixels_arrive(
        mtf_viewport, monkeypatch, tool):
    view, first = mtf_viewport
    view._tool_controller.selectService(tool)
    profile = view.activeProfileController
    roi = view.activeAnnotationController
    jobs = capture_tasks(view, monkeypatch, profile)
    start, end = ((25, 61), (102, 66)) if tool == "service:fwhm" else ((10, 20), (110, 110))
    draw(view, start, end)
    finish(view, jobs[0])
    result, items = profile.currentResult, roi.measurementItems
    original, = roi.committed_measurements
    assert result and len(items) == 1

    second = _request_second(view, first)
    view.setSliceIndex(0)
    view.handleRenderResult(second)
    assert not roi.measurementItems and not profile.currentResult
    view.handleRenderFailure(RenderFailure(request_id=view._latest_request_id,
                                          viewport_id=first.viewport_id, error=OSError("unavailable")))
    assert view.loadState == "error" and not view.imageSource and not profile.currentResult
    assert not roi.measurementItems and not roi.visible_measurements
    assert roi.committed_measurements == (original,)

    view.setSliceIndex(1)
    view.setSliceIndex(0)
    deliver_frame(view, first)
    assert roi.visible_measurements == (original,) and len(roi.measurementItems) == 1
    assert profile.currentResult == result and len(jobs) == 1
