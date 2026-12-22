"""The view, physical tools and raw raster have intentionally different scales."""
from dataclasses import replace
import numpy as np
import pytest
from PySide6.QtCore import QPointF
from PySide6.QtTest import QTest

from basic_images import image, scan, open_images
from test_compare_2d import open_pair
from test_dicom_tags import qt_app, wait_until
from test_measurement_controller import _position, _drag
from test_pacs_qml import scene
from test_tag_qml import find, descendants, click
from voxplane.application.view_capabilities import physical_spacing
from voxplane.model import MeasurementKind
from voxplane.qt_export.export_images import frame_image
from voxplane.qt_export.series_thumbnail import read_series_thumbnail
from voxplane.ui.controller.measurement_report_controller import capture_results, report_images


def film():
    pixels = np.tile(np.repeat([0, 1365, 2730, 4095], 10), (20, 1)).astype("<u2")
    ds = image(data=pixels)
    ds.BitsStored, ds.HighBit = 12, 11
    ds.WindowCenter, ds.WindowWidth = 2048, 4096
    ds.PhotometricInterpretation, ds.PresentationLUTShape = "MONOCHROME1", "INVERSE"
    ds.ViewPosition, ds.ImageLaterality = "PA", "L"
    return ds


def draw(view, x, y, *, origin=None):
    controller = view._measure_controller
    context = view._measurement_context(3, 2, kind=MeasurementKind.LENGTH)
    before = set(controller._measurements)
    # Starting at a prior endpoint edits that line, so separate the two ROIs.
    col, row = origin or (24 if y else 0, 0)
    a, b = _position(col, row), _position(col + x, row + y)
    controller.begin(a, context)
    controller.update(_drag(a, b))
    controller.end(b)
    mid, = set(controller._measurements) - before
    return controller._measurements[mid].length_mm


@pytest.mark.parametrize("spacing", ["PixelAspectRatio", "ImagerPixelSpacing", "PixelSpacing"])
def test_display_aspect_not_patient_scale_and_real_window_pixels(scene, tmp_path, spacing):
    window, app, warnings = scene
    ds = film()
    setattr(ds, spacing, [2, 1] if spacing == "PixelAspectRatio" else [0.4, 0.2])
    view = open_images(app, tmp_path, ds)
    source = app._series_catalog.get_series(ds.SeriesInstanceUID).instances[0]
    assert physical_spacing(source) is None and not view.hasPhysicalSpacing
    assert view._measurement_context(1, 1, kind=MeasurementKind.LENGTH) is None
    assert view._measurement_context(1, 1, kind=MeasurementKind.ARROW) is not None
    assert not view.showScaleBar and view.supportsGrayscaleWindow
    assert view.displayMappingEditor == "window"
    assert view.displayMapping["kind"] == "window" and not view.displayMapping["canCustomize"]
    assert view.displayMapping["domain"] == "presentation"
    assert not hasattr(view, "_mapping_default_range")
    assert view.overlayInfo["viewPosition"] == "DX · PA · L"
    assert view.overlayInfo["scaleBasis"] == "basic.uncalibrated"
    raw = frame_image(ds.pixel_array, ds)
    assert (raw.width(), raw.height()) == (40, 20)
    assert [raw.pixelColor(x, 10).red() for x in (5, 15, 25, 35)] == [255, 170, 85, 0]
    thumb = read_series_thumbnail(source.path)
    assert (thumb.width(), thumb.height()) == (128, 128)
    cell = find(window, "imageViewport-" + view.viewportId)
    layer = next(i for i in descendants(cell) if i.objectName() == "dicomPixelLayer")
    for rotation in (0, 90):
        if rotation:
            view.applyTransformAction("rotate:cw90")
        def correct():
            origin = layer.mapToScene(QPointF(0, 0))
            x, y = layer.mapToScene(QPointF(40, 0)), layer.mapToScene(QPointF(0, 20))
            if abs((x - origin).manhattanLength() - (y - origin).manhattanLength()) > 1:
                return False
            shot = window.grabWindow()
            positions = [layer.mapToScene(QPointF(x, 11.5)) for x in (5, 15, 25, 35)]
            if not all((layer.mapFromScene(p) - QPointF(x, 11.5)).manhattanLength() < 0.001
                       for x, p in zip((5, 15, 25, 35), positions)):
                return False
            values = [shot.pixelColor((p * shot.devicePixelRatio()).toPoint()).red() for p in positions]
            return all(abs(a - b) <= 1 for a, b in zip(values, (255, 170, 85, 0)))
        wait_until(correct)
        assert view.rotationDegrees == rotation
    assert not any("Thickness" in str(t.property("text")) for t in descendants(cell)
                   if t.objectName() == "overlay-bottomLeft")
    click(window, find(window, "invertWindowButton"))
    wait_until(lambda: view.inverted)
    assert not view.scalarDisplay["inverted"]
    click(window, find(window, "invertWindowButton"))
    wait_until(lambda: not view.inverted)
    assert not warnings, warnings


@pytest.mark.parametrize("detector_factor", [1, 2, None])
@pytest.mark.parametrize("dy,dx", [(.625, .875), (.00375, .0075)])
def test_spacing_corner_and_orthogonal_lengths_agree_in_row_column_order(scene, tmp_path, dy, dx, detector_factor):
    import json

    window, app, warnings = scene
    ds = film()
    pixels = np.full((20, 40), 3500, dtype="<u2")
    pixels[10, [10, 20]] = pixels[[5, 15], 25] = 0
    ds.PixelData = pixels.tobytes()
    ds.PixelSpacing = [dy, dx]
    # The absent detector pair is an intentionally incomplete DX header.
    if detector_factor:
        ds.ImagerPixelSpacing = [dy * detector_factor, dx * detector_factor]
    ds.PixelSpacingCalibrationType = "FIDUCIAL"
    ds.PixelSpacingCalibrationDescription = "Synthetic fiducial plane"
    app.settingsController.setValue("corners", "bottomLeft", ["matrix", "spacing"])
    view = open_images(app, tmp_path, ds)
    cell = find(window, "imageViewport-" + view.viewportId)
    corner = next(t for t in descendants(cell) if t.objectName() == "overlay-bottomLeft")
    wait_until(lambda: corner.isVisible() and "mm" in corner.property("text"))
    assert corner.property("text").splitlines() == ["20 × 40", f"Row × col: {dy} × {dx} mm"]
    lines = [line for line in descendants(corner) if line.objectName() == "cornerInformationLine"]
    assert len(lines) == 2 and all(line.isVisible() and not line.property("truncated") for line in lines)
    assert draw(view, 10, 0, origin=(10, 10)) == pytest.approx(10 * dx)
    assert draw(view, 0, 10, origin=(25, 5)) == pytest.approx(10 * dy)
    view.applyTransformAction("rotate:cw90")
    assert corner.property("text").endswith(f"Row × col: {dy} × {dx} mm")
    # The independent Slicer check reopens this exact synthetic DICOM.
    lines = [dict(ij=[[p.column, p.row] for p in m.points], mm=m.length_mm)
             for m in view.measurementController.committed_measurements]
    (tmp_path / "dx-lines.json").write_text(json.dumps(lines), encoding="utf-8")
    if dx < .01:
        session = tmp_path / "small.voxworkspace"
        manager = app.workspaceDocumentController
        assert manager.save_to(session)
        wait_until(lambda: not manager.busy)
        assert not manager.isError, manager.message
        assert manager.restore_from(session)
        wait_until(lambda: not manager.busy, timeout=20000)
        assert not manager.isError, manager.message
        restored = app.workspaceController.activeViewport
        assert restored is not view
        rows, _, _ = capture_results(app.workspaceController, app._series_catalog)
        assert sorted(r["length_mm"] for r in rows) == pytest.approx([10 * dy, 10 * dx])
        app.settingsController.setValue("measurement", "decimalPlaces", 0)
        expected = {"0.0375 mm", "0.075 mm"}
        assert {line["label"] for line in restored.measurementController.measurementItems} == expected
        listing = app.workspaceController.activeTab.measurementResults
        assert {row["value"] for row in listing.items} == expected
        app.workspaceResults.refresh("workspace")
        assert {row["value"] for row in app.workspaceResults.rows} == expected
    assert not warnings, warnings


@pytest.mark.parametrize("calibrated_first", [True, False])
def test_mixed_projection_tools_follow_the_committed_image(scene, tmp_path, calibrated_first):
    from test_multiframe_review import select

    window, app, warnings = scene
    marked, detector = film(), film()
    detector.StudyInstanceUID, detector.SeriesInstanceUID = marked.StudyInstanceUID, marked.SeriesInstanceUID
    marked.PixelSpacing = [0.4, 0.2]
    marked.PixelSpacingCalibrationType = "FIDUCIAL"
    marked.PixelSpacingCalibrationDescription = "Reference plane"
    detector.ImagerPixelSpacing = [0.4, 0.2]
    ordered = (marked, detector) if calibrated_first else (detector, marked)
    for n, ds in enumerate(ordered, 1):
        ds.InstanceNumber = n
    view = open_images(app, tmp_path, *ordered)
    tools = app.workspaceController.activeTab.toolController
    for index in (0, 1, 0):
        select(view, index)
        allowed = ordered[index] is marked
        assert view.hasPhysicalSpacing == view.showScaleBar == allowed
        assert (view.overlayInfo["pixelSpacingY"], view.overlayInfo["pixelSpacingX"]) == (
            ("0.4", "0.2") if allowed else ("--", "--"))
        assert any(t["toolType"] == "measure" and t["available"] for t in tools.tools) == allowed
        if allowed:
            click(window, find(window, "primaryTool-measure"))
            assert tools.activeTool == "measure"
            assert view._measurement_context(1, 1, kind=MeasurementKind.LENGTH) is not None
        else:
            assert tools.activeTool != "measure"
            tools.activateTool("measure")
            assert tools.activeTool != "measure"
            assert view._measurement_context(1, 1, kind=MeasurementKind.LENGTH) is None
    assert not warnings, warnings


@pytest.mark.parametrize("anonymous", [True, False])
def test_calibration_is_not_promoted_after_dicom_export(scene, tmp_path, anonymous):
    import pydicom
    from voxplane.core.series_export import ExportRequest, export_sources, export_series

    _, app, warnings = scene
    ds = film()
    ds.PixelSpacing = [0.4, 0.2]
    ds.PixelSpacingCalibrationType, ds.PixelSpacingCalibrationDescription = "FIDUCIAL", "Only this plane"
    record, = scan(tmp_path / "input", ds).series
    request = ExportRequest.from_sources(export_sources(record.instances), tmp_path / "out", "dicom", anonymous)
    output, = export_series(request).directory.iterdir()
    copy = pydicom.dcmread(output)
    np.testing.assert_array_equal(ds.pixel_array, copy.pixel_array)
    view = open_images(app, tmp_path / "copy", copy)
    assert view.hasPhysicalSpacing == view.showScaleBar == (not anonymous)
    assert ("PixelSpacingCalibrationDescription" in copy) == (not anonymous)
    assert not warnings, warnings


@pytest.mark.parametrize("keyword", ["BurnedInAnnotation", "RecognizableVisualFeatures"])
def test_anonymous_pdf_cannot_include_padded_pixel_identity_flags(scene, tmp_path, keyword):
    _, app, warnings = scene
    ds = film()
    ds.PixelSpacing = [0.4, 0.2]
    ds.PixelSpacingCalibrationType, ds.PixelSpacingCalibrationDescription = "FIDUCIAL", "Target"
    setattr(ds, keyword, " YES")
    view = open_images(app, tmp_path / "input", ds)
    assert draw(view, 10, 0) == pytest.approx(2)
    report = app.exportController.measurementReport
    file = tmp_path / "image.pdf"
    assert report.export_to(file, format="pdf", include_images=True, anonymous=True)
    wait_until(lambda: not report.busy)
    assert report.isError and not file.exists(), report.message
    assert not warnings, warnings


@pytest.mark.parametrize("separate", [False, True])
def test_anonymous_pdf_checks_overlay_storage_before_preview_and_save(scene, tmp_path, separate):
    from voxplane.i18n import message

    _, app, warnings = scene
    ds = film()
    ds.PixelSpacing = [0.4, 0.2]
    ds.PixelSpacingCalibrationType, ds.PixelSpacingCalibrationDescription = "FIDUCIAL", "Target"
    plane = np.zeros((ds.Rows, ds.Columns), dtype=np.uint8)
    plane[0, :32] = np.unpackbits(np.frombuffer(b"TEST", dtype=np.uint8))
    for element, value in ((0x0010, ds.Rows), (0x0011, ds.Columns), (0x0102, 0 if separate else 15)):
        ds.add_new((0x6002, element), "US", value)
    ds.add_new((0x6002, 0x0040), "CS", "G")
    ds.add_new((0x6002, 0x0050), "SS", [1, 1])
    if separate:
        ds.add_new((0x6002, 0x0100), "US", 1)
        ds.add_new((0x6002, 0x3000), "OW", np.packbits(plane, bitorder="little").tobytes())
    else:
        # Some legacy files retain the high-bit position but lack Overlay Bits Allocated.
        ds.PixelData = (ds.pixel_array | (plane.astype("<u2") << 15)).astype("<u2").tobytes()
    view = open_images(app, tmp_path / "input", ds)
    assert draw(view, 10, 0) == pytest.approx(2)
    report = app.exportController.measurementReport
    target = tmp_path / "report.pdf"
    target.write_bytes(b"previous")
    assert report.previewReport(False, {"anonymous": True, "includeImages": True}, {}, [])
    wait_until(lambda: not report.busy, timeout=20000)
    assert report.isError == (not separate) and report.previewController.ready == separate, report.message
    if not separate:
        assert message("text.0157") in report.message
    assert report.export_to(target, format="pdf", include_images=True, anonymous=True)
    wait_until(lambda: not report.busy, timeout=20000)
    assert report.isError == (not separate), report.message
    if separate:
        assert target.read_bytes().startswith(b"%PDF")
    else:
        assert message("text.0157") in report.message
        assert target.read_bytes() == b"previous"
    assert not warnings, warnings


@pytest.mark.parametrize("tag, vr, value, code", [
    (0x00280301, "CS", "YES", "text.0155"),
    (0x60020102, "US", 15, "text.0157"),
])
def test_anonymous_pdf_stops_for_risk_after_pixel_data(scene, tmp_path, tag, vr, value, code):
    from basic_images import append_element
    from voxplane.core.dicom_scanner import DicomFolderScanner
    from voxplane.i18n import message

    _, app, warnings = scene
    ds = film()
    ds.PixelSpacing = [0.4, 0.2]
    ds.PixelSpacingCalibrationType, ds.PixelSpacingCalibrationDescription = "FIDUCIAL", "Target"
    path = tmp_path / "image.dcm"
    ds.save_as(path, enforce_file_format=True)
    append_element(path, tag, vr, value)
    app.panelController.acceptPacsImport(list(DicomFolderScanner().scan_files([path], folder=tmp_path))[-1])
    ws = app.workspaceController
    wait_until(lambda: ws.activeViewport is not None and ws.activeViewport.loadState == "ready")
    assert draw(ws.activeViewport, 10, 0) == pytest.approx(2)
    report = app.exportController.measurementReport
    target = tmp_path / "report.pdf"
    target.write_bytes(b"previous")
    assert report.previewReport(False, {"anonymous": True, "includeImages": True}, {}, [])
    wait_until(lambda: not report.busy, timeout=20000)
    assert report.isError and not report.previewController.ready and message(code) in report.message
    assert report.export_to(target, format="pdf", include_images=True, anonymous=True)
    wait_until(lambda: not report.busy, timeout=20000)
    assert report.isError and message(code) in report.message
    assert target.read_bytes() == b"previous"
    assert not warnings, warnings


def test_anonymous_pdf_does_not_expose_decoder_text_on_a_failed_header_check(scene, tmp_path, monkeypatch):
    import pydicom
    from voxplane.i18n import message

    _, app, warnings = scene
    ds = film()
    ds.PixelSpacing = [0.4, 0.2]
    ds.PixelSpacingCalibrationType, ds.PixelSpacingCalibrationDescription = "FIDUCIAL", "Target"
    view = open_images(app, tmp_path / "input", ds)
    assert draw(view, 10, 0) == pytest.approx(2)
    report = app.exportController.measurementReport
    target = tmp_path / "report.pdf"
    target.write_bytes(b"previous")

    def fail(*args, **kwargs):
        raise ValueError(str(message("text.0141")) + " PRIVATE HEADER VALUE")

    monkeypatch.setattr(pydicom.filereader, "read_partial", fail)
    assert report.export_to(target, format="pdf", include_images=True, anonymous=True)
    wait_until(lambda: not report.busy, timeout=20000)
    assert report.isError and "PRIVATE HEADER VALUE" not in report.message
    assert message("text.0455") in report.message
    assert target.read_bytes() == b"previous"
    assert not warnings, warnings


@pytest.mark.parametrize("closed", [False, True])
def test_legacy_uncalibrated_workspace_values_stay_visible_but_not_exportable(scene, tmp_path, closed):
    from voxplane.ui.workspace_results import collect_results

    _, app, warnings = scene
    ds = film()
    ds.PixelSpacing = [0.4, 0.2]
    ds.PixelSpacingCalibrationType, ds.PixelSpacingCalibrationDescription = "FIDUCIAL", "Known plane"
    view = open_images(app, tmp_path / "in", ds)
    assert draw(view, 10, 0) == pytest.approx(2)
    ws, catalog = app.workspaceController, app._series_catalog
    if closed:
        assert ws.closeTab(ws.activeTabId)
    ctrl = app.workspaceResults
    ctrl.refresh("workspace")
    row, = collect_results(ws, catalog)
    assert row["status"] == "ready"
    ctrl.select([row["result_id"]])
    assert ctrl.selectedIds == [row["result_id"]]
    series = catalog.get_series(ds.SeriesInstanceUID)
    item, = series.instances
    unverified = replace(item, image_facts=replace(item.image_facts, spacing_basis="uncalibrated"))
    catalog._series_by_uid[ds.SeriesInstanceUID] = replace(series, instances=(unverified,))
    target = tmp_path / "history.csv"
    assert not ctrl.export_to(target)
    assert not target.exists()
    row, = collect_results(ws, catalog)
    assert row["status"] == "stale" and row["length_mm"] == pytest.approx(2)
    ctrl.refresh("workspace")
    ctrl.select([row["result_id"]])
    assert not ctrl.selectedIds
    assert not ctrl.export_to(tmp_path / "history.pdf", format="pdf", include_images=True)
    assert not warnings, warnings


def test_calibration_applies_to_physical_tools_and_report_image(scene, tmp_path):
    window, app, warnings = scene
    ds = film()
    ds.PixelSpacing = [0.4, 0.2]
    ds.PixelSpacingCalibrationType = "FIDUCIAL"
    ds.PixelSpacingCalibrationDescription = "Known synthetic reference plane"
    view = open_images(app, tmp_path, ds)
    assert view.hasPhysicalSpacing and view.showScaleBar
    QTest.qWait(120)
    bars = [x for x in descendants(window.contentItem()) if x.objectName() == "imageScaleBar"]
    assert len(bars) == 1 and bars[0].isVisible(), [
        (x.property("calibrated"), x.property("lengthMm"), x.property("overlapsLabels")) for x in bars]
    assert view.overlayInfo["scaleBasis"] == "basic.fiducial"
    assert draw(view, 10, 0) == pytest.approx(2)
    assert draw(view, 0, 10) == pytest.approx(4)
    rows, pictures, _ = capture_results(app.workspaceController, app._series_catalog, include_images=True)
    assert sorted(row["length_mm"] for row in rows) == [2., 4.]
    from threading import Event
    from voxplane.ui.report_reference_images import render_references
    rendered, errors = render_references(pictures, app._series_catalog, Event(), lambda _: None)
    assert not errors and len(rendered) == 1
    assert rendered[0][3].row == 0.4 and rendered[0][3].column == 0.2
    raster = report_images(rendered)[0][1]
    assert raster.width() == raster.height()
    # Legacy numbers survive, but changed/unknown calibration cannot create a new report.
    series = app._series_catalog.get_series(ds.SeriesInstanceUID)
    item, = series.instances
    unverified = replace(item, image_facts=replace(item.image_facts, spacing_basis="uncalibrated"))
    app._series_catalog._series_by_uid[ds.SeriesInstanceUID] = replace(series, instances=(unverified,))
    with pytest.raises(ValueError, match="没有已完成"):
        capture_results(app.workspaceController, app._series_catalog)
    from voxplane.ui.controller.dicom_results_controller import capture_dicom_results
    with pytest.raises(ValueError):
        capture_dicom_results(app.workspaceController, app._series_catalog)
    assert len(view._measure_controller.committed_measurements) == 2
    assert not warnings, warnings


def test_frontal_and_lateral_are_independent_by_default(scene, tmp_path):
    window, app, warnings = scene
    a, b = film(), film()
    b.StudyInstanceUID, b.ViewPosition, b.SeriesNumber = a.StudyInstanceUID, "LL", 2
    del b.ImageLaterality
    snapshot = scan(tmp_path, a, b)
    app.panelController.update_series_session(snapshot)
    app.panelController._update_series_record(snapshot)
    tab, (front, lateral) = open_pair(app, snapshot.series)
    assert not any(tab.syncOperations.values())
    assert lateral.overlayInfo["viewPosition"] == "DX · LL"
    previous = lateral.current_window
    front.applyWindowPreset(300, 200)
    front.applyTransformAction("rotate:cw90")
    front.setZoom(2)
    QTest.qWait(60)
    assert lateral.current_window == previous and front.current_window != previous
    assert lateral.rotationDegrees == 0 and lateral.zoom == 1
    assert not warnings, warnings


def test_montage_uses_each_images_aspect_and_raw_export_keeps_matrix(scene, tmp_path):
    window, app, warnings = scene
    a, b = film(), film()
    b.SeriesInstanceUID, b.StudyInstanceUID = a.SeriesInstanceUID, a.StudyInstanceUID
    a.PixelAspectRatio, b.PixelAspectRatio = [2, 1], [1, 1]
    b.InstanceNumber = 2
    panel = app.panelController
    snapshot = scan(tmp_path, a, b)
    panel.update_series_session(snapshot)
    panel._update_series_record(snapshot)
    panel.openSeriesView(a.SeriesInstanceUID, "montage")
    first, second = [find(window, f"montageSliceImage-{i}") for i in (0, 1)]
    wait_until(lambda: first.property("paintedWidth") > 0 and second.property("paintedWidth") > 0)
    for item, ratio in ((first, 1), (second, 2)):
        assert item.property("paintedWidth") / item.property("paintedHeight") == pytest.approx(ratio, abs=.01)
    assert not warnings, warnings
