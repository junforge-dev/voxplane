"""Check the status and source of the image while real stack delivery is paused."""
from threading import Event

from PySide6.QtGui import QAccessible
import pytest

from test_dicom_tags import qt_app, wait_until
from test_series_sidebar import sidebar_scene
from test_tag_qml import find
from voxplane.core.dicom_loader import DicomLoader


@pytest.mark.parametrize(("locale", "retarget"), [
    ("zh-CN", False), ("en-US", False), ("pt-BR", False), ("zh-CN", True),
])
def test_pending_target_keeps_the_displayed_position_until_pixels_arrive(
        sidebar_scene, tmp_path, monkeypatch, locale, retarget):
    window, app, records, warnings = sidebar_scene
    app.languageController.selectLanguage(locale)
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, "Read", "2d")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    view = ws.activeViewport
    view.setSliceIndex(0)
    wait_until(lambda: view.exportReady and view._frame_meta.slice_index == 0)
    current = view.imageSource
    original = DicomLoader.read_frame
    request, release = Event(), Event()

    def hold(self, instance_path, *args, **kwargs):
        if instance_path == records[0].instances[2].path:
            request.set()
            assert release.wait(12)
        return original(self, instance_path, *args, **kwargs)

    slider = find(window, "sliceControl")
    button = find(window, "sliceJumpButton")
    corner = find(window, "overlay-topRight")
    if retarget:
        view.setViewportSetting("window-annotations", False)
        wait_until(lambda: not corner.isVisible())
    assert window.grabWindow().save(str(tmp_path / "before.png"))
    monkeypatch.setattr(DicomLoader, "read_frame", hold)
    try:
        view.setSliceIndex(2)
        assert view.pendingSliceText and view.pendingSliceText not in corner.property("text")
        wait_until(request.is_set)
        # Request coordinates are immediate. No frame, pointer or annotation
        # may be relabelled with that target before its image actually arrives.
        assert view.imageSource == current and view._frame_meta.slice_index == 0
        assert view.sliceIndex == 2 and slider.property("value") == 3
        assert view.overlayInfo["sliceIndex"] == "1" and not view.exportReady
        hint = view.pendingSliceText
        assert hint and "1" in hint and "3" in hint
        wait_until(lambda: hint in corner.property("text"))
        assert hint in corner.property("text") and corner.isVisible()
        for control in (slider, button):
            assert QAccessible.queryAccessibleInterface(control).text(QAccessible.Description) == hint
        if retarget:
            # A later scroll must update the visible message without showing
            # patient annotations or restarting the long-read delay.
            view.setSliceIndex(1)
            hint = view.pendingSliceText
            assert "1" in hint and "2" in hint and "3" not in hint
            assert corner.isVisible() and corner.property("text") == hint
            assert view.imageSource == current
        assert window.grabWindow().save(str(tmp_path / "reading.png"))
    finally:
        release.set()
    final_index = 1 if retarget else 2
    wait_until(lambda: view.exportReady and view._frame_meta.slice_index == final_index)
    assert view.overlayInfo["sliceIndex"] == str(final_index + 1) and view.imageSource != current
    assert not view.pendingSliceText and hint not in corner.property("text")
    if retarget:
        assert not corner.isVisible()
    assert QAccessible.queryAccessibleInterface(slider).text(QAccessible.Description) != hint
    assert window.grabWindow().save(str(tmp_path / "after.png"))
    assert not warnings, warnings
