"""Open paths have a common SOP-based capability policy."""
from dataclasses import replace

from pydicom import uid
import pytest
from PySide6.QtCore import Qt, QPointF
from PySide6.QtTest import QTest

from basic_images import image, scan, open_images
from test_dicom_tags import qt_app, wait_until
from test_pacs_qml import scene
from test_tag_qml import descendants, find
from voxplane.application.series_catalog import SeriesCatalog
from voxplane.core.compare import supports_compare, supports_mpr_compare
from voxplane.qt_export.series_thumbnail import read_series_thumbnail


def test_same_selection_refreshes_after_scanning_and_mixed_append(scene, tmp_path):
    window, app, warnings = scene
    first, bad = image(), image(uid.DigitalXRayImageStorageForProcessing)
    bad.StudyInstanceUID, bad.SeriesInstanceUID = first.StudyInstanceUID, first.SeriesInstanceUID
    bad.InstanceNumber = 2
    panel = app.panelController
    panel._set_scanning(True)
    try:
        initial = scan(tmp_path, first)
        panel.update_series_session(initial)
        panel._update_series_record(initial)
        panel.selectSeries(first.SeriesInstanceUID)
        button = find(window, "openView-montage")
        assert not button.isEnabled()
    finally:
        panel._set_scanning(False)
    wait_until(lambda: button.isEnabled())
    both = scan(tmp_path, first, bad)
    panel.update_series_session(both)
    panel._update_series_record(both)
    assert panel.activeSeriesUid == first.SeriesInstanceUID
    wait_until(lambda: not button.isEnabled())
    assert not warnings, warnings


@pytest.mark.parametrize("locale,term", [("en-US", "processing"), ("pt-BR", "processamento")])
def test_view_restriction_message_follows_language(scene, tmp_path, locale, term):
    window, app, warnings = scene
    ds = image(uid.DigitalXRayImageStorageForProcessing)
    snapshot = scan(tmp_path, ds)
    panel = app.panelController
    panel.update_series_session(snapshot)
    panel._update_series_record(snapshot)
    panel.selectSeries(ds.SeriesInstanceUID)
    app.languageController.selectLanguage(locale)
    assert term in panel.seriesViewError(ds.SeriesInstanceUID, "2d")
    assert term in find(window, "openView-2d").parentItem().property("tooltipText")
    assert not warnings, warnings


@pytest.mark.parametrize("sop,modality,kind", [
    (uid.ComputedRadiographyImageStorage, "CR", "CR"),
    (uid.DigitalXRayImageStorageForPresentation, "DX", "DX"),
    (uid.SecondaryCaptureImageStorage, "CT", "SC"),
    (uid.CTImageStorage, "XA", "CT/XA"),
    (uid.CTImageStorage, "RF", "CT/RF"),
    (uid.XRayAngiographicImageStorage, "RF", "XA/RF"),
    (uid.VLEndoscopicImageStorage, "ES", "ES"),
    (uid.VLPhotographicImageStorage, "XC", "XC"),
])
def test_views_for_presentations_even_if_slice_geometry_looks_spatial(tmp_path, sop, modality, kind):
    ds = image(sop, modality)
    ds.PixelSpacing, ds.ImagePositionPatient = [0.1, 0.1], [0, 0, 0]
    ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
    snapshot = scan(tmp_path, ds)
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    meta = catalog.get_series_display_meta(ds.SeriesInstanceUID)
    assert not meta.supports_ct_analysis and meta.modality == kind
    assert not meta.scalar_ct and meta.presentation_only
    assert not meta.frame_of_reference_uid and not meta.slice_geometries
    series, = snapshot.series
    assert supports_compare(series)
    assert not supports_mpr_compare(replace(series, instances=series.instances * 2))
    from voxplane.application.view_capabilities import view_capabilities
    allowed = view_capabilities(series)
    assert all(allowed.permits(key) for key in ("tag", "2d", "montage"))
    assert not any(allowed.permits(key) for key in ("mpr", "3d", "cpr", "4d", "fusion", "comparempr"))


@pytest.mark.parametrize("qualifier", ["absent", "malformed", "complete"])
def test_late_unverifiable_authority_keeps_original_frames_and_tags(scene, tmp_path, qualifier):
    from pydicom import Dataset
    from voxplane.i18n import message

    window, app, warnings = scene
    study, series, reference = (uid.generate_uid() for _ in range(3))
    sources = []
    for z in range(3):
        ds = image(uid.CTImageStorage, "CT")
        ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.FrameOfReferenceUID = study, series, reference
        ds.InstanceNumber, ds.PixelSpacing, ds.ImagePositionPatient = z + 1, [1, 1], [0, 0, z]
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.RescaleSlope, ds.RescaleIntercept, ds.RescaleType = 1, -1024, "HU"
        if z != 2 or qualifier != "absent":
            item = Dataset()
            item.UniversalEntityID = "2.25.81"
            if z != 2 or qualifier != "malformed":
                item.UniversalEntityIDType = "ISO"
            ds.IssuerOfPatientIDQualifiersSequence = [item]
        sources.append(ds)
    view = open_images(app, tmp_path, *sources)
    panel, workspace = app.panelController, app.workspaceController
    panel.selectSeries(series)
    assert view.imageSource and workspace.activeTabType == "2d"
    assert all(panel.canOpenSeriesView(series, kind) for kind in ("2d", "tag"))
    for kind in ("mpr", "3d"):
        button = find(window, "openView-" + kind)
        assert button.isEnabled() == panel.canOpenSeriesView(series, kind) == (qualifier != "malformed")
        if qualifier == "malformed":
            assert panel.seriesViewError(series, kind) == message("import.invalidPatientAuthority")
            workspace.createTab(series, "", kind)
    assert len(workspace.tabs) == 1 and not window.grabWindow().isNull() and not warnings


def _window_stack(modality):
    import numpy as np

    study, series, frame = (uid.generate_uid() for _ in range(3))
    data = np.tile(np.repeat([0, 85, 170, 255], 16), (64, 1)).astype("<u2")
    sources = []
    for z, (offset, unit) in enumerate(((0, "HU"), (1024, "MGML"), (1024, "MGML"), (0, "HU"))):
        ds = image(uid.CTImageStorage, modality, data)
        ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.FrameOfReferenceUID = study, series, frame
        ds.InstanceNumber, ds.PixelSpacing, ds.ImagePositionPatient = z + 1, [1, 1], [0, 0, z]
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.RescaleSlope, ds.RescaleIntercept, ds.RescaleType = 1, offset, unit
        ds.WindowCenter, ds.WindowWidth = offset + 128, 256
        sources.append(ds)
    return sources


@pytest.mark.parametrize("modality", ["CBCT", "CT"])
def test_stack_window_tracks_calibration_and_preserves_same_unit_edits(scene, tmp_path, modality):
    from voxplane.model import ToolType, WindowLevel, WindowLevelChange

    window, app, warnings = scene
    view = open_images(app, tmp_path, *_window_stack(modality))
    tab = app.workspaceController.activeTab

    def check_slice(index, center, width=256):
        view.setSliceIndex(index)
        wait_until(lambda: view.exportReady and not view.render_pending and view._frame_meta.slice_index == index)
        assert view.current_window == WindowLevel(center, width)
        assert not tab.toolController.windowPresets

    check_slice(0, 128)
    check_slice(1, 1152)
    layer = next(item for item in descendants(find(window, "imageViewport-" + view.viewportId))
                 if item.objectName() == "dicomPixelLayer")
    screenshot = window.grabWindow()
    samples = [screenshot.pixelColor((layer.mapToScene(QPointF(x, 22)) * screenshot.devicePixelRatio()).toPoint()).red()
               for x in (8, 24, 40, 56)]
    assert samples == pytest.approx([0, 85, 170, 255], abs=1)
    view.apply_window_level(WindowLevelChange(WindowLevel(1180, 400), False))
    check_slice(2, 1180, 400)
    view.reset_tool_state(ToolType.WINDOW)
    check_slice(2, 1152)
    check_slice(3, 128)
    view.setSliceIndex(1)
    check_slice(0, 128)
    assert not warnings, warnings


def test_montage_opens_each_mixed_slice_with_its_own_window(scene, tmp_path):
    window, app, warnings = scene
    from voxplane.model import WindowLevel

    images = _window_stack("CBCT")
    open_images(app, tmp_path, *images)
    ws = app.workspaceController
    ws.createTab(images[0].SeriesInstanceUID, "", "montage")
    grid = ws.activeViewport
    grid.setVisibleRange(0, 3)
    wait_until(lambda: len(grid._display_frames) == 4 and not grid._active_request)
    assert [grid._display_frames[i].window.center for i in range(4)] == [128, 1152, 1152, 128]
    assert grid.usesSourceWindows
    grid._set_window(WindowLevel(100, 201))
    wait_until(lambda: not grid._dirty_indices and not grid._active_request)
    assert [grid._display_frames[i].window.center for i in range(4)] == [100, 1152, 1152, 100]
    grid.openSlice(1)
    wait_until(lambda: ws.activeTabType == "2d" and ws.activeViewport.exportReady and ws.activeViewport.sliceIndex == 1)
    assert ws.activeViewport.current_window.center == 1152
    assert not window.grabWindow().isNull() and not warnings


@pytest.mark.parametrize("modality", ["CT", "PT", "MR"])
def test_sc_render_tools_and_programmatic_open(scene, tmp_path, modality):
    window, app, warnings = scene
    ds = image(uid.SecondaryCaptureImageStorage, modality)
    ds.RescaleType, ds.RescaleSlope, ds.RescaleIntercept = "HU", 1, -100
    view = open_images(app, tmp_path, ds)
    ws, panel = app.workspaceController, app.panelController
    assert view._frame_meta.pixel_value_meta.unit == "a.u."
    assert not view.supportsCtWindow and not view.showScaleBar
    tools = ws.activeTab.toolController
    available = {item["toolType"] for item in tools.tools}
    assert {"window", "pan", "zoom", "annotate"} <= available
    assert not {"service", "segmentation", "voi", "cpr", "measure"} & available
    for action in ("service:mtf", "service:fwhm", "service:qa", "mpr:voi", "measure:length"):
        tools.selectInteraction(action)
        assert tools.activeInteraction != action
    tools.restore_selection({"version": 1, "tool": "service", "interaction": "service:mtf"})
    assert tools.activeTool != "service" and not tools.windowPresets
    for kind in ("mpr", "3d", "4d", "cpr"):
        assert not panel.canOpenSeriesView(ds.SeriesInstanceUID, kind)
        assert panel.seriesViewError(ds.SeriesInstanceUID, kind)
        ws.createTab(ds.SeriesInstanceUID, "", kind)
    assert len(ws.tabs) == 1 and ws.activeTabType == "2d"
    assert not window.grabWindow().isNull() and not warnings


@pytest.mark.parametrize("sop,modality,caption", [
    (uid.CTImageStorage, "XA", "CT/XA"),
    (uid.CTImageStorage, "RF", "CT/RF"),
    (uid.XRayAngiographicImageStorage, "RF", "XA/RF"),
])
def test_cross_device_presentation_discloses_both_codes(scene, tmp_path, sop, modality, caption):
    window, app, warnings = scene
    ds = image(sop, modality)
    ds.RescaleSlope, ds.RescaleIntercept, ds.RescaleType = 1, -1024, "HU"
    ds.WindowCenter, ds.WindowWidth = 60, 330
    ds.PixelSpacing = [.4, .4]
    view = open_images(app, tmp_path, ds)
    assert view.overlayInfo["viewPosition"] == caption
    assert view._frame_meta.pixel_value_meta.unit == "a.u."
    assert not view.supportsCtWindow and not view.showScaleBar
    for kind in ("mpr", "3d", "4d", "cpr"):
        assert not app.panelController.canOpenSeriesView(ds.SeriesInstanceUID, kind)
    wait_until(lambda: any(child.isVisible() and caption in str(child.property("text"))
                           for child in descendants(window.contentItem())))
    assert not window.grabWindow().isNull() and not warnings


def test_processing_dx_keeps_tags_with_reason_and_no_thumbnail(scene, tmp_path):
    window, app, warnings = scene
    ds = image(uid.DigitalXRayImageStorageForProcessing)
    snap = scan(tmp_path, ds)
    series, = snap.series
    assert not supports_compare(series)
    with pytest.raises(ValueError):
        read_series_thumbnail(series.first_file)
    panel, ws = app.panelController, app.workspaceController
    panel.update_series_session(snap)
    panel._update_series_record(snap)
    panel.selectSeries(ds.SeriesInstanceUID)
    QTest.qWait(80)
    row = find(window, "series-" + ds.SeriesInstanceUID)
    QTest.mouseDClick(window, Qt.LeftButton,
                      pos=row.mapToScene(QPointF(.6 * row.width(), row.height() * .5)).toPoint())
    wait_until(lambda: ws.activeTabType == "tag" and not ws.activeTab.tagController.loading)
    assert "处理" in panel.seriesViewError(ds.SeriesInstanceUID, "2d")
    assert find(window, "sourceViewNotice").isVisible() and not app.exportController.canExportPng
    QTest.keyClick(window, Qt.Key_D)
    ws.createTab(ds.SeriesInstanceUID, "processing", "mpr")
    assert len(ws.tabs) == 1 and ws.activeTabType == "tag"
    assert not warnings


def test_mixed_series_safe_intersection(tmp_path):
    a, b = image(), image(uid.DigitalXRayImageStorageForProcessing)
    b.StudyInstanceUID, b.SeriesInstanceUID = a.StudyInstanceUID, a.SeriesInstanceUID
    series, = scan(tmp_path, a, b).series
    from voxplane.application.view_capabilities import view_capabilities
    caps = view_capabilities(series)
    assert caps.permits("2d") and not caps.permits("mpr")
    assert not caps.permits("montage") and not supports_compare(series)
    assert [i.image_facts.reason for i in series.instances] == ["", "basic.processing"]


def test_dropping_and_restoring_an_image_cannot_turn_it_into_an_mpr(scene, tmp_path):
    window, app, warnings = scene
    photo = image(uid.VLPhotographicImageStorage, "XC")
    dx = image(uid.DigitalXRayImageStorageForProcessing)
    dx.SeriesNumber = 2
    dx.StudyInstanceUID = photo.StudyInstanceUID
    snap = scan(tmp_path, photo, dx)
    app.panelController.update_series_session(snap)
    app.panelController._update_series_record(snap)
    ws = app.workspaceController
    ws.createTab(photo.SeriesInstanceUID, "photo", "2d")
    wait_until(lambda: ws.activeViewport and ws.activeViewport.loadState == "ready")
    layout = ws.activeTab.twoDLayout
    original = ws.activeViewport
    layout.setMode(0, "coronal")
    assert layout.cells[0]["mode"] == "stack" and ws.activeViewport is original
    saved = layout.snapshot()
    saved["cells"][0].update(mode="sagittal", modes=["stack", "sagittal"])
    layout.restore(saved)
    assert layout.cells[0]["mode"] == "stack" and ws.activeViewport is original
    wait_until(lambda: any(i.objectName() == "twoDPlane-0" for i in descendants(window.contentItem())))
    assert not any(i.objectName() == "twoDPlane-0" and i.isVisible() for i in descendants(window.contentItem()))
    assert not layout.loadSeries(0, dx.SeriesInstanceUID)
    assert layout.cells[0]["viewport"] is original
    assert not warnings


@pytest.mark.parametrize("modality", ["CBCT", ""])
@pytest.mark.parametrize("failure", ["", "pixel.mixedUnits", "pixel.invalidRescale"])
def test_generic_volume_checks_every_plane_before_open(scene, tmp_path, modality, failure):
    from voxplane.i18n import message

    window, app, warnings = scene
    study, series, frame = (uid.generate_uid() for _ in range(3))
    sources = []
    for z in range(3):
        ds = image(uid.CTImageStorage, modality)
        if not modality:
            del ds.Modality
        ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.FrameOfReferenceUID = study, series, frame
        ds.InstanceNumber, ds.PixelSpacing, ds.ImagePositionPatient = z + 1, [1, 1], [0, 0, z]
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.RescaleSlope, ds.RescaleIntercept, ds.RescaleType = z + 1, -1024, "HU"
        if z == 1:
            if failure == "pixel.mixedUnits":
                ds.RescaleType = "Bq/ml"
            if failure == "pixel.invalidRescale":
                del ds.RescaleSlope
        sources.append(ds)
    record, = scan(tmp_path, *sources).series
    assert supports_compare(record)
    assert supports_mpr_compare(record) == (not failure)
    view = open_images(app, tmp_path, *sources)
    panel, workspace = app.panelController, app.workspaceController
    panel.selectSeries(series)
    assert view.imageSource and workspace.activeTabType == "2d"
    assert all(panel.canOpenSeriesView(series, kind) for kind in ("2d", "tag", "montage"))
    for kind in ("mpr", "3d"):
        button = find(window, "openView-" + kind)
        assert button.isEnabled() == panel.canOpenSeriesView(series, kind) == (not failure)
        if failure:
            assert panel.seriesViewError(series, kind) == message(failure) != failure
            workspace.createTab(series, "", kind)
    assert len(workspace.tabs) == 1 and not window.grabWindow().isNull() and not warnings


def test_mixed_scale_reset_and_same_label_broken_calibration(scene, tmp_path):
    from voxplane.model import WindowLevel, WindowLevelChange

    window, app, warnings = scene
    images = _window_stack("CBCT")
    for item in images:
        item.RescaleType = "US"
    del images[1].RescaleSlope
    images[1].WindowCenter = 7700
    view = open_images(app, tmp_path, *images)
    view.setDisplayMappingMode("custom")
    view.setDisplayRange(30, 60)
    wait_until(lambda: view.exportReady and not view.render_pending)
    assert view.displayMapping["mode"] == "custom"
    view.setSliceIndex(1)
    wait_until(lambda: view.exportReady and not view.render_pending and view._frame_meta.slice_index == 1)
    assert view.displayMapping["mode"] == "source"
    assert view.current_window.center < 256
    view.apply_window_level(WindowLevelChange(WindowLevel(320, 200), False))
    view.setSliceIndex(2)
    wait_until(lambda: view.exportReady and not view.render_pending and view._frame_meta.slice_index == 2)
    assert view.current_window == WindowLevel(1152, 256)
    layout = app.workspaceController.activeTab.twoDLayout
    assert not layout.cells[0]["allowPlanes"]
    layout.setMode(0, "coronal")
    assert layout.cells[0]["mode"] == "stack"
    assert not warnings, warnings


def test_montage_open_preserves_a_narrow_continuous_window(scene, tmp_path):
    window, app, warnings = scene
    sources = _window_stack("MR")
    for ds in sources:
        ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = uid.MRImageStorage
        ds.RescaleType, ds.RescaleSlope, ds.RescaleIntercept = "US", .001, 0
        ds.VOILUTFunction, ds.WindowWidth, ds.WindowCenter = "LINEAR_EXACT", .25, .125
    initial = open_images(app, tmp_path, *sources)
    ws = app.workspaceController
    ws.createTab(initial.viewport_config.series_uid, "", "montage")
    grid = ws.activeViewport
    grid.setVisibleRange(0, 3)
    wait_until(lambda: len(grid._display_frames) == 4 and not grid._active_request)
    assert grid._display_frames[0].window.width == .25
    grid.openSlice(0)
    wait_until(lambda: ws.activeTabType == "2d" and ws.activeViewport.exportReady and ws.activeViewport.sliceIndex == 0)
    assert ws.activeViewport.current_window == grid._display_frames[0].window
    assert not window.grabWindow().isNull() and not warnings


def test_supplementing_an_open_stack_with_another_scale_rechecks_tools(scene, tmp_path):
    window, app, warnings = scene
    images = _window_stack("CT")
    view = open_images(app, tmp_path / "original", images[0], images[3])
    tab, panel = app.workspaceController.activeTab, app.panelController
    assert tab.toolController.windowPresets
    view.setSliceIndex(1)
    wait_until(lambda: not view.render_pending and view._frame_meta.slice_index == 1)
    view.applyWindowPreset(80, 400)
    wait_until(lambda: not view.render_pending)
    from PySide6.QtCore import QUrl

    more = scan(tmp_path / "additional", images[1], images[2])
    assert panel.importUrls([QUrl.fromLocalFile(str(item.path)) for item in more.series[0].instances])
    wait_until(lambda: not panel.scanning)
    assert not panel.importError, panel._refresh_error
    assert view.viewport_config.series_meta.slice_count == 4
    wait_until(lambda: not view.render_pending and view._frame_meta.slice_count == 4)
    assert view.sliceIndex == 3 and view.current_window.width == 400
    assert not tab.toolController.windowPresets
    assert not view.qaController.available and not view.supportsCtWindow
    assert not tab.twoDLayout.cells[0]["allowPlanes"]
    view.setSliceIndex(2)
    wait_until(lambda: not view.render_pending and view._frame_meta.slice_index == 2)
    assert view.current_window.center == 1152
    assert not window.grabWindow().isNull() and not warnings
