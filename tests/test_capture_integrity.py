"""Verify final screenshot pixels and the identity of the reviewed view."""
import numpy as np
import pytest
from PySide6.QtCore import QPointF
from PySide6.QtGui import QImage

from test_dicom_tags import wait_until
from test_measurement_qml import _visual_children, qt_app
from test_mpr_voi_qml import settle
from test_pacs_qml import scene
from test_pet_fusion import paired_series
from test_series_sidebar import sidebar_scene
from test_tag_qml import find
from voxplane.model import ImagePoint, MeasurementKind


@pytest.mark.parametrize("scale", [1, 2])
def test_readme_capture_uses_only_the_two_window_surfaces(scale):
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QColor
    from manual.capture_readme import capture_detached_windows

    class Surface:
        def __init__(self, bounds, color):
            self.bounds = bounds
            self.color = QColor(color)

        def geometry(self):
            return self.bounds

        def devicePixelRatio(self):
            return scale

        def grabWindow(self):
            frame = QImage(self.bounds.size() * scale, QImage.Format_RGB32)
            frame.setDevicePixelRatio(scale)
            frame.fill(self.color)
            return frame

    main = Surface(QRect(-1800, -20, 120, 90), "blue")
    detached = Surface(QRect(-1720, 30, 80, 60), "green")
    image = capture_detached_windows(main, detached)
    assert image.width() == 184 * scale and image.height() == 134 * scale
    assert image.pixelColor(0, 0) == QColor("#081015")
    assert image.pixelColor(12 * scale, 12 * scale) == main.color
    assert image.pixelColor(92 * scale, 62 * scale) == detached.color
    assert image.pixelColor(171 * scale, 121 * scale) == detached.color
    assert image.pixelColor(172 * scale, 122 * scale) == QColor("#081015")


def _open(scene, kind):
    window, app, records, _ = scene
    ws, export = app.workspaceController, app.exportController
    if kind in ("compare2d", "comparempr"):
        create = ws.createCompareTab if kind == "compare2d" else ws.createMprCompareTab
        create(*(r.series_instance_uid for r in records[:2]))
    else:
        ws.createTab(records[0].series_instance_uid, "Test", kind)
    center = find(window, "centerPanel")
    wait_until(lambda: ws.activeLoadState.status == "ready" and export.canExportPng
               and center.property("exportItem") and center.property("tabExportItem"))
    return ws.activeTab, ws.activeViewport, center, export


def _preview(center, export, **options):
    export.previewScreenshot(center.property("exportItem"), center.property("tabExportItem"), options)
    wait_until(lambda: not export.busy, timeout=20000)
    preview = export.screenshotPreview
    assert not export.isError and preview.ready, export.message
    image = QImage.fromData(preview._data)
    assert not image.isNull()
    preview.clear()
    return image


def _assert_opaque(image):
    rgba = image.convertToFormat(QImage.Format_RGBA8888)
    alpha = np.frombuffer(rgba.constBits(), dtype=np.uint8)[3::4]
    assert np.all(alpha == 255), int(np.count_nonzero(alpha != 255))


@pytest.mark.parametrize("scope", ["viewport", "tab"])
def test_anonymous_pet_capture_sanitizes_registration_errors(scene, paired_series, scope, tmp_path, monkeypatch):
    from voxplane.i18n import message
    from voxplane.model import DicomFolderScanSnapshot

    window, app, warnings = scene
    _, ct, pet = paired_series
    app._series_catalog.update(DicomFolderScanSnapshot(tmp_path, 6, 6, 0, [ct, pet]))
    ws, export = app.workspaceController, app.exportController
    ws.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
    center = find(window, "centerPanel")
    tab = ws.activeTab
    wait_until(lambda: export.canExportPng and center.property("exportItem") and center.property("tabExportItem"))
    # The genuine no-overlap warning is still needed after a failed file load.
    matrix = np.eye(4)
    matrix[0, 3] = 100.
    tab.set_registration(matrix)
    wait_until(lambda: export.canExportPng and tab.warning == message("text.0149"))
    monkeypatch.chdir(tmp_path)
    root = center.property("tabExportItem")
    before = _preview(center, export, anonymous=True, scope=scope)
    captured = []
    for filename in ("PRIVATE-AAAA.json", "PRIVATE-WWWW.json"):
        tab.load_registration_from(filename)
        captured.append(_preview(center, export, anonymous=True, scope=scope))
    assert before != captured[0] and captured[0] == captured[1]
    notices = [node.property("text") for node in _visual_children(root)
               if node.isVisible() and node.objectName() == "viewportQuantificationNotice"]
    assert len(notices) == 4
    for text in [tab.warning, *notices]:
        assert message("pet.registrationReadFailed") in text and message("text.0149") in text
        assert "PRIVATE-" not in text
    tab.save_registration_to(tmp_path / "retry.json")
    assert tab.warning == message("text.0149")
    restored = _preview(center, export, anonymous=True, scope=scope)
    assert restored.size() == before.size() and restored.format() == before.format()
    # Metal can round one channel of an antialiased glyph by one level
    # after the warning changes height. The private-name pair above is exact.
    def rgba(image):
        pixels = image.convertToFormat(QImage.Format_RGBA8888)
        return np.frombuffer(pixels.constBits(), np.uint8).astype(np.int16).reshape(-1, 4)

    diff = np.abs(rgba(restored) - rgba(before))
    assert not diff[:, 3].any() and diff.max() <= 1
    assert np.count_nonzero(diff) < len(diff) // 500
    assert not warnings, warnings


@pytest.mark.parametrize("kind", ["compare2d", "comparempr"])
def test_compare_headings_exclude_patient_and_free_text(sidebar_scene, kind, tmp_path, monkeypatch):
    window, _, records, warnings = sidebar_scene
    _, view, center, export = _open(sidebar_scene, kind)
    root = center.property("tabExportItem")
    prefix = "compareHeading-" if kind == "compare2d" else "compareMprHeading-"
    headings = [i for i in _visual_children(root) if i.isVisible() and i.objectName().startswith(prefix)]
    headings.sort(key=lambda i: (i.mapToItem(root, QPointF()).y(), i.mapToItem(root, QPointF()).x()))
    assert len(headings) == 2
    if kind == "compare2d":
        # Slice count arrives with the first frame. Wait for the polished grid
        # to leave room for the shared slider before freezing its pane bounds.
        slider = find(window, "compareSliceSlider")
        last = headings[-1]
        wait_until(lambda: slider.isVisible() and last.width() > 0
                   and last.mapToItem(slider, QPointF(last.width(), 0)).x() <= 0)
    initial = [h.property("text") for h in headings]
    assert all(r.series_description in label for r, label in zip(records, initial))
    view.setViewportSetting("hide-sensitive-info", True)
    assert headings[0].property("text") == "A"
    view.setViewportSetting("hide-sensitive-info", False)
    target = tmp_path / "compared.png"
    monkeypatch.setattr("voxplane.ui.controller.export_controller.QFileDialog.getSaveFileName",
                        lambda *args: (str(target), "PNG"))

    def save(anonymous, parameters=True):
        export.exportScreenshot(center.property("exportItem"), root,
                                dict(scope="tab", anonymous=anonymous, parameters=parameters))
        wait_until(lambda: not export.busy, timeout=20000)
        assert not export.isError, export.message
        image = QImage(str(target))
        assert not image.isNull()
        assert not image.hasAlphaChannel()
        return image

    original = save(False)
    anonymous = save(True)
    no_params = save(False, False)
    for picture in (anonymous, original, no_params):
        _assert_opaque(picture)
    # The comparison heading must remain legible on a light document page.
    assert anonymous.pixelColor(anonymous.width() // 4, 1) == center.property("color")
    assert [h.property("text") for h in headings] == initial
    # Use the same scene with explicitly neutral headings as a pixel reference.
    prepare = export._prepare_capture

    def neutral_headings(item):
        prepare(item)
        for heading, letter in zip(headings, "AB"):
            heading.setProperty("text", letter)

    monkeypatch.setattr(export, "_prepare_capture", neutral_headings)
    assert save(False) != original
    assert save(True) == anonymous
    assert save(False, False) == no_params
    assert not warnings, warnings


@pytest.mark.parametrize("scope", ["viewport", "tab"])
def test_custom_roi_name_never_changes_anonymous_pixels(sidebar_scene, scope):
    window, _, _, warnings = sidebar_scene
    _, view, center, export = _open(sidebar_scene, "2d")
    mid = _add_roi(view)
    measure = view.measurementController
    measure.clear_selection()

    def pair(name):
        measure.update_presentation(mid, name=name)
        assert name in find(window, "roiCompactLabel").property("text")
        ordinary = _preview(center, export, anonymous=False, scope=scope)
        anonymous = _preview(center, export, anonymous=True, scope=scope)
        assert name in find(window, "roiCompactLabel").property("text")
        return ordinary, anonymous

    before, first = pair("SYNTHETIC AAAAA")
    after, second = pair("SYNTHETIC WWWWW")
    assert before != after and first == second
    assert not warnings, warnings


def _add_roi(view):
    context = view._measurement_context(3, 2, kind=MeasurementKind.RECT)
    return view.measurementController.paste_points([ImagePoint(33, 36), ImagePoint(52, 55)], context)


def _segment(tab, view):
    tab.toolController.activateTool("segmentation")
    c = tab.voiController
    c.begin(view, 30., 34., .1)
    c.finish(view, 64., 66.)
    c.setThreshold(-100)
    c.setFillOpacity(80)
    c.setDisplayMode("fill")
    settle(c)
    assert c.selectedId in c.evaluations and view.voiMasks
    return c


def test_disabling_marks_removes_the_segmentation_fill(sidebar_scene):
    tab, view, center, export = _open(sidebar_scene, "mpr")
    c = _segment(tab, view)
    visible = _preview(center, export, measurements=True)
    disabled = _preview(center, export, measurements=False)
    c.toggleVisible(c.selectedId)
    assert not view.voiMasks
    hidden = _preview(center, export, measurements=False)
    assert visible != hidden and disabled == hidden
    assert not sidebar_scene[-1]


@pytest.mark.parametrize("change", ["pan", "mask", "omittedMask", "layout", "columns", "details", "current"])
def test_save_dialog_keeps_the_reviewed_frames(sidebar_scene, tmp_path, monkeypatch, change):
    kind = "montage" if change in ("columns", "details", "current") else "mpr"
    tab, view, center, export = _open(sidebar_scene, kind)
    if change in ("mask", "omittedMask"):
        c = _segment(tab, view)
    if change == "layout":
        tab.focusSingleViewport(view.viewportId)
        wait_until(lambda: len(list(export._visible_frames(center.property("tabExportItem")))) == 1)
    target = tmp_path / "existing.png"
    target.write_bytes(b"previous")

    def choose(*args):
        if change == "pan":
            view.apply_pan(view.panX + 80, view.panY - 30)
        elif change in ("mask", "omittedMask"):
            c.toggleVisible(c.selectedId)
            assert not view.voiMasks
        elif change == "layout":
            tab.focusSingleViewport("")
            assert not tab.focusedViewportId
            wait_until(lambda: len(list(export._visible_frames(center.property("tabExportItem")))) == 3)
        elif change == "columns":
            view.setColumnCount(2 if view.columnCount != 2 else 4)
        elif change == "details":
            view.toggleDetails()
        return str(target), "PNG"

    monkeypatch.setattr("voxplane.ui.controller.export_controller.QFileDialog.getSaveFileName", choose)
    export.exportScreenshot(center.property("exportItem"), center.property("tabExportItem"),
                            dict(scope="tab" if change == "layout" else "viewport", anonymous=False,
                                 measurements=change != "omittedMask"))
    wait_until(lambda: not export.busy)
    if change in ("omittedMask", "current"):
        assert not export.isError and not QImage(str(target)).isNull()
    else:
        assert export.isError and target.read_bytes() == b"previous"
    assert not sidebar_scene[-1]


@pytest.mark.parametrize("kind", ["mpr", "montage"])
def test_screenshot_includes_workspace_backdrop(sidebar_scene, kind):
    _, _, center, export = _open(sidebar_scene, kind)
    _assert_opaque(_preview(center, export, scope="tab"))
    _assert_opaque(_preview(center, export, scope="tab", parameters=False))
    assert not sidebar_scene[-1]


@pytest.mark.parametrize("kind", ["2d", "comparempr"])
def test_whole_tab_capture_excludes_navigation_without_moving_the_images(sidebar_scene, kind, monkeypatch):
    window, _, _, warnings = sidebar_scene
    _, _, center, export = _open(sidebar_scene, kind)
    if kind == "2d":
        controls = [find(window, "twoDPlane-0"), find(window, "sliceControl").parentItem()]
    else:
        controls = [find(window, "compareMprStatus-position").parentItem()]
    positions = [item.mapToScene(QPointF()) for item in controls]
    assert all(item.isVisible() and item.opacity() == 1 for item in controls)
    before = _preview(center, export, scope="tab")
    _assert_opaque(before)
    prepare = export._prepare_capture

    def no_controls(item):
        prepare(item)
        for control in controls:
            control.setOpacity(0)

    monkeypatch.setattr(export, "_prepare_capture", no_controls)
    assert before == _preview(center, export, scope="tab")
    assert [item.mapToScene(QPointF()) for item in controls] == positions
    assert all(item.opacity() == 1 for item in controls)
    assert not warnings, warnings


@pytest.mark.parametrize("scope", ["viewport", "tab"])
def test_rejected_pet_unit_never_captures_decoder_input(scene, paired_series, scope, tmp_path, monkeypatch):
    from voxplane.i18n import message
    from voxplane.model import DicomFolderScanSnapshot, RenderFailure

    window, app, warnings = scene
    _, ct, pet = paired_series
    app._series_catalog.update(DicomFolderScanSnapshot(tmp_path, 6, 6, 0, [ct, pet]))
    ws, export = app.workspaceController, app.exportController
    ws.createTab(pet.series_instance_uid, "PET", "2d")
    center = find(window, "centerPanel")
    wait_until(lambda: export.canExportPng and center.property("exportItem") and center.property("tabExportItem"))
    view = ws.activeViewport
    original = view._modality_pixel
    assert view.petActiveUnitId == "suvbw"
    worker = app.render_service._worker

    def reject(request):
        worker.render_failed.emit(RenderFailure(request_id=request.request_id, viewport_id=request.viewport_id,
                                                error=ValueError(f"metadata in {filename}")))

    images = []
    with monkeypatch.context() as patch:
        patch.setattr(worker, "_handle_stack_request", reject)
        for filename in ("PRIVATE-AAAA.dcm", "PRIVATE-WWWW.dcm"):
            view.setPetUnit("kbqml")
            wait_until(lambda: not view.petUnitPending and not view.render_pending and bool(view.errorMessage))
            assert view.loadState == "ready" and view.petActiveUnitId == "suvbw"
            assert view._modality_pixel is original and export.canExportPng
            images.append(_preview(center, export, anonymous=True, scope=scope))
    assert images[0] == images[1]
    assert view.errorMessage == message("pet.displayRetained")
    view.setPetUnit("kbqml")
    wait_until(lambda: not view.petUnitPending and view.petActiveUnitId == "kbqml" and export.canExportPng)
    assert not view.errorMessage and _preview(center, export, anonymous=True, scope=scope) != images[0]
    assert not warnings, warnings
