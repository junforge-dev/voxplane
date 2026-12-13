"""Read-only, source-bound DICOM SR and GSPS review in a 2D stack."""
from copy import deepcopy
from dataclasses import replace
from threading import Event

import numpy as np
import pydicom
import pytest
from PySide6.QtCore import QPointF
from PySide6.QtTest import QTest
from isotome_core.gsps import GspsOverlayInput, build_gsps_dicom_bytes
from isotome_core.sr import SrMeasurement, SrQuantity, build_measurement_sr_bytes
from pydicom.uid import generate_uid

from test_dicom_results import freehand, source as source, write_results
from test_dicom_tags import qt_app as qt_app, wait_until
from test_pacs_qml import scene as scene
from test_tag_qml import find, click
from voxplane.core.document_review import read_document
from voxplane.model import DicomFolderScanSnapshot


def make_gsps(path, image):
    ds = pydicom.dcmread(image.path)
    path.write_bytes(build_gsps_dicom_bytes(
        reference_dataset=ds,
        measurements=[GspsOverlayInput("A", "line", graphic_points=((1.5, 2.5), (8.5, 6.5)),
                                       label_lines=("Length 9.2 mm",))],
        annotations=[],
    ))
    return pydicom.dcmread(path)


def test_sr_roundtrip_voxplane_and_numeric(source, tmp_path):
    series, volume = source
    region = freehand(series, volume)
    folder, _ = write_results(tmp_path, [region])
    entries = read_document(folder / "SR-001.dcm", series)
    assert len(entries) == 1
    e = entries[0]
    assert e.kind == "SR" and e.index == 1 and "Area" in e.label
    assert e.sop_uid == series.instances[1].sop_instance_uid
    np.testing.assert_allclose(e.points[:3], [(1, 1), (7, 1), (7, 6)])
    path = tmp_path / "numeric.dcm"
    path.write_bytes(build_measurement_sr_bytes([
        SrMeasurement("A", "line", graphic_points=((2.5, 3.5), (6.5, 7.5)),
                      quantities=(SrQuantity("Length", 6.125, "mm"),)),
    ], pydicom.dcmread(series.instances[3].path)))
    entry, = read_document(path, series)
    assert entry.index == 3 and "6.125" in entry.label and "mm" in entry.label
    assert entry.points == ((2., 3.), (6., 7.))
    ds = pydicom.dcmread(path)
    for elem in ds.iterall():
        if elem.keyword == "NumericValue":
            elem.value = "1.234567891e-10"
    ds.save_as(path, enforce_file_format=True)
    tiny, = read_document(path, series)
    assert "1.234567891e-10" in tiny.label and "1.234568e-10" in tiny.display_label


@pytest.mark.parametrize("kind", ["GSPS", "SR"])
@pytest.mark.parametrize("field,tag", [("patient_id", "PatientID"), ("patient_id_issuer", "IssuerOfPatientID")])
@pytest.mark.parametrize("missing", ["series", "document", None])
def test_review_checks_patient_on_the_referenced_slice(source, tmp_path, kind, field, tag, missing):
    series, volume = source
    path = tmp_path / "review.dcm"
    if kind == "GSPS":
        ds = make_gsps(path, series.instances[1])
    else:
        folder, _ = write_results(tmp_path, [freehand(series, volume)])
        ds = pydicom.dcmread(folder / "SR-001.dcm")
    setattr(ds, tag, "" if missing == "document" else "TEST")
    ds.save_as(path, enforce_file_format=True)
    images = list(series.instances)
    images[1] = replace(images[1], **{field: "TEST"})
    series = replace(series, instances=tuple(images), **{field: "" if missing == "series" else "TEST"})
    assert [item.index for item in read_document(path, series)] == [1]
    images[1] = replace(images[1], **{field: "OTHER"})
    with pytest.raises(ValueError):
        read_document(path, replace(series, instances=tuple(images)))


def test_gsps_multiple_image_scope_and_frame_filter(source, tmp_path):
    series, _ = source
    path = tmp_path / "multi.dcm"
    ds = make_gsps(path, series.instances[1])
    refs = ds.ReferencedSeriesSequence[0].ReferencedImageSequence
    for i in (2, 3):
        ref = deepcopy(refs[0])
        ref.ReferencedSOPInstanceUID = series.instances[i].sop_instance_uid
        refs.append(ref)
    refs[1].ReferencedFrameNumber = 2
    item = ds.GraphicAnnotationSequence[0]
    del item.ReferencedImageSequence
    ds.save_as(path, enforce_file_format=True)
    first, last = read_document(path, series)
    assert (first.index, last.index) == (1, 3)
    assert "Length 9.2 mm" in first.label
    assert first.points == ((1., 2.), (8., 6.))
    item.ReferencedImageSequence = [refs[2]]
    ds.save_as(path, enforce_file_format=True)
    assert [e.index for e in read_document(path, series)] == [3]


def test_gsps_point_label_without_graphics(source, tmp_path):
    series, _ = source
    path = tmp_path / "text.dcm"
    ds = make_gsps(path, series.instances[2])
    item = ds.GraphicAnnotationSequence[0]
    del item.GraphicObjectSequence
    label = item.TextObjectSequence[0]
    label.AnchorPointAnnotationUnits = "PIXEL"
    label.AnchorPoint = [3.5, 7.5]
    label.UnformattedTextValue = "<b>Plain text</b>"
    ds.save_as(path, enforce_file_format=True)
    entry, = read_document(path, series)
    assert entry.index == 2 and entry.points == ((3., 7.),) and entry.label == label.UnformattedTextValue


def test_gsps_pairs_unique_text_anchors_even_when_reordered(source, tmp_path):
    series, _ = source
    path = tmp_path / "two.dcm"
    ds = make_gsps(path, series.instances[0])
    group = ds.GraphicAnnotationSequence[0]
    second = deepcopy(group.GraphicObjectSequence[0])
    second.GraphicData = [1.5, 2.5, 5.5, 4.5]
    group.GraphicObjectSequence.append(second)
    text = deepcopy(group.TextObjectSequence[0])
    text.AnchorPoint = [5.5, 4.5]
    text.UnformattedTextValue = "Second"
    group.TextObjectSequence.insert(0, text)
    ds.save_as(path, enforce_file_format=True)
    first, second = read_document(path, series)
    assert first.label == "Length 9.2 mm"
    assert second.label == "Second" and second.points[-1] == (5., 4.)


def test_sr_conflicting_evidence(source, tmp_path):
    series, volume = source
    folder, _ = write_results(tmp_path, [freehand(series, volume)])
    path = folder / "SR-001.dcm"
    ds = pydicom.dcmread(path)
    ds.CurrentRequestedProcedureEvidenceSequence[0].ReferencedSeriesSequence[0].SeriesInstanceUID = generate_uid()
    ds.save_as(path, enforce_file_format=True)
    with pytest.raises(ValueError):
        read_document(path, series)


@pytest.mark.parametrize("bad", [
    "study", "patient", "series", "sop", "class", "frame", "duplicate", "multi", "pixels", "units",
])
def test_rejects_conflicting_or_unsupported_references(source, tmp_path, bad):
    series, _ = source
    path = tmp_path / "bad.dcm"
    ds = make_gsps(path, series.instances[0])
    item = ds.GraphicAnnotationSequence[0]
    ref = item.ReferencedImageSequence[0]
    if bad == "study":
        ds.StudyInstanceUID = generate_uid()
    elif bad == "patient":
        ds.PatientID = "OTHER"
    elif bad == "series":
        ds.ReferencedSeriesSequence[0].SeriesInstanceUID = generate_uid()
    elif bad == "sop":
        ref.ReferencedSOPInstanceUID = generate_uid()
    elif bad == "class":
        ref.ReferencedSOPClassUID = pydicom.uid.MRImageStorage
    elif bad == "frame":
        ref.ReferencedFrameNumber = 1
    elif bad == "duplicate":
        series = replace(series, instances=(*series.instances, series.instances[0]))
    elif bad == "multi":
        series = replace(series, instances=(replace(series.instances[0], number_of_frames=3),))
    elif bad == "pixels":
        item.GraphicObjectSequence[0].GraphicData[0] = np.nan
    elif bad == "units":
        item.GraphicObjectSequence[0].GraphicAnnotationUnits = "DISPLAY"
        # A supported pixel text anchor is independently reviewable.
        ds.save_as(path, enforce_file_format=True)
        point, = read_document(path, series)
        assert point.points == ((8., 6.),)
        item.TextObjectSequence[0].AnchorPointAnnotationUnits = "DISPLAY"
    ds.save_as(path, enforce_file_format=True)
    with pytest.raises(ValueError):
        read_document(path, series)


def setup_review(scene, source, tmp_path):
    window, app, warnings = scene
    window.resize(1440, 900)
    series, volume = source
    snapshot = DicomFolderScanSnapshot(tmp_path, 4, 4, 0, [series])
    app.panelController.update_series_session(snapshot)
    app.panelController._update_series_record(snapshot)
    workspace = app.workspaceController
    workspace.createTab(series.series_instance_uid, "Review", "2d")
    wait_until(lambda: workspace.activeLoadState.status == "ready")
    view = workspace.activeViewport
    click(window, find(window, "primaryTool-import"))
    controller = app.exportController.dicomResults
    return window, controller, view


def assert_pixels(window, path, *coordinates, present=True):
    layer = find(window, "dicomPixelLayer")
    QTest.qWait(120)
    image = window.grabWindow()
    assert image.save(str(path))
    for x, y in coordinates:
        point = (layer.mapToScene(QPointF(x + .5, y + .5)) * image.devicePixelRatio()).toPoint()
        pixels = (image.pixelColor(point.x() + i, point.y() + j)
                  for i in range(-4, 5) for j in range(-4, 5))
        assert any(p.red() < 100 and p.green() > 185 and p.blue() > 210 for p in pixels) == present


def test_qml_read_only_review(scene, source, tmp_path, monkeypatch):
    window, controller, view = setup_review(scene, source, tmp_path)
    series, volume = source
    folder, _ = write_results(tmp_path, [freehand(series, volume)])
    path = folder / "SR-001.dcm"
    monkeypatch.setattr("voxplane.ui.controller.dicom_results_controller.QFileDialog.getOpenFileName",
                        lambda *args: (str(path), ""))
    from PySide6.QtGui import QAccessible
    button = find(window, "importDocument")
    assert QAccessible.queryAccessibleInterface(button).text(QAccessible.Name) == button.property("text")
    click(window, button)
    wait_until(lambda: not controller.busy and not view.render_pending)
    assert not controller.isError, controller.message
    doc = view.reviewDocument
    assert doc.count == 1 and doc.onSource and view.sliceIndex == 1
    assert not view._measure_controller.committed_measurements
    for item in ("documentLabel", "documentPosition"):
        text = find(window, item)
        interface = QAccessible.queryAccessibleInterface(text)
        assert interface and interface.text(QAccessible.Name) == text.property("text")
    assert "Area" in find(window, "documentLabel").property("text")
    overlay = find(window, "documentOverlay")
    assert_pixels(window, tmp_path / "sr.png", (1, 1), (7, 1), (7, 6))
    view.apply_rotation(90)
    assert_pixels(window, tmp_path / "rotated.png", (1, 1), (7, 1), (7, 6))
    view.apply_rotation(0)
    view.setViewportSetting("hide-sensitive-info", True)
    assert not doc.label
    view.setViewportSetting("hide-sensitive-info", False)
    view.setSliceIndex(0)
    wait_until(lambda: not view.render_pending)
    assert not overlay.isVisible() and not doc.onSource
    assert_pixels(window, tmp_path / "other.png", (1, 1), (7, 1), present=False)
    click(window, find(window, "documentLocate"))
    wait_until(lambda: not view.render_pending and doc.onSource)
    assert view.sliceIndex == 1
    path = series.instances[0].path
    click(window, find(window, "importDocument"))
    wait_until(lambda: not controller.busy)
    assert controller.isError and doc.onSource and doc.count == 1
    path = tmp_path / "valid.dcm"
    ds = make_gsps(path, series.instances[3])
    ref = deepcopy(ds.ReferencedSeriesSequence[0].ReferencedImageSequence[0])
    ref.ReferencedSOPInstanceUID = series.instances[2].sop_instance_uid
    ds.ReferencedSeriesSequence[0].ReferencedImageSequence.append(ref)
    del ds.GraphicAnnotationSequence[0].ReferencedImageSequence
    ds.save_as(path, enforce_file_format=True)
    click(window, find(window, "importDocument"))
    wait_until(lambda: not controller.busy and not view.render_pending)
    assert doc.onSource and doc.count == 2 and view.sliceIndex == 2
    click(window, find(window, "documentNext"))
    wait_until(lambda: doc.onSource)
    assert view.sliceIndex == 3 and doc.position == 2
    assert "Length 9.2 mm" in find(window, "documentLabel").property("text")
    assert_pixels(window, tmp_path / "gsps.png", (1, 2), (8, 6))
    assert overlay.parentItem().setProperty("capturingPng", True)
    assert_pixels(window, tmp_path / "capture.png", (1, 2), (8, 6), present=False)
    assert overlay.parentItem().setProperty("capturingPng", False)
    click(window, find(window, "documentPrevious"))
    wait_until(lambda: doc.onSource)
    assert view.sliceIndex == 2 and doc.position == 1
    click(window, find(window, "documentClear"))
    assert doc.count == 0 and not overlay.isVisible()
    assert not scene[2], scene[2]


@pytest.mark.parametrize("action", ["cancel", "source", "duplicate"])
def test_qml_abandon_pending_document(scene, source, tmp_path, monkeypatch, action):
    window, controller, view = setup_review(scene, source, tmp_path)
    path = tmp_path / "valid.dcm"
    series = source[0]
    make_gsps(path, series.instances[2])
    monkeypatch.setattr("voxplane.ui.controller.dicom_results_controller.QFileDialog.getOpenFileName",
                        lambda *args: (str(path), ""))
    entered, release = Event(), Event()

    def blocked(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return read_document(*args, **kwargs)

    monkeypatch.setattr("voxplane.core.document_review.read_document", blocked)
    try:
        click(window, find(window, "importDocument"))
        assert entered.wait(2)
        if action == "cancel":
            click(window, find(window, "cancelAssociatedImport"))
        elif action == "source":
            controller.catalog.update(DicomFolderScanSnapshot(tmp_path, 4, 4, 0, [replace(series)]))
        else:
            alias = replace(series, series_instance_uid=generate_uid())
            controller.catalog.update(DicomFolderScanSnapshot(tmp_path, 4, 4, 0, [alias]))
    finally:
        release.set()
    wait_until(lambda: not controller.busy)
    assert controller.isError == (action != "cancel")
    assert not view.reviewDocument.count and view.sliceIndex == 0
    assert not scene[2], scene[2]


@pytest.mark.parametrize("same_series", [True, False])
def test_late_duplicate_invalidates_review(scene, source, tmp_path, monkeypatch, same_series):
    from voxplane.core.dicom_scanner import DicomFolderScanner
    from voxplane.core.series_import import merge_import_snapshot

    window, controller, view = setup_review(scene, source, tmp_path)
    original = source[0].instances[2]
    path = tmp_path / "review.dcm"
    make_gsps(path, original)
    monkeypatch.setattr("voxplane.ui.controller.dicom_results_controller.QFileDialog.getOpenFileName",
                        lambda *args: (str(path), ""))
    click(window, find(window, "importDocument"))
    wait_until(lambda: not controller.busy and view.reviewDocument.onSource)
    assert_pixels(window, tmp_path / "original.png", (1, 2), (8, 6))
    before = view._modality_pixel.copy()
    alt = tmp_path / "aaa.dcm"
    ds = pydicom.dcmread(original.path)
    ds.PixelData = (ds.pixel_array + 500).tobytes()
    if not same_series:
        ds.SeriesInstanceUID = generate_uid()
    ds.save_as(alt, enforce_file_format=True)
    scan = list(DicomFolderScanner().scan_files([alt], folder=tmp_path, can_publish=lambda: False))[-1]
    merged = merge_import_snapshot(scan, controller.catalog.snapshot())
    scene[1].panelController._handle_scan_process(merged)
    assert view.reviewDocument.count == 0
    view.setSliceIndex(0)
    wait_until(lambda: not view.render_pending and view._frame_meta.slice_index == 0)
    view.setSliceIndex(2)
    wait_until(lambda: not view.render_pending and view._frame_meta.slice_index == 2)
    np.testing.assert_array_equal(view._modality_pixel, before + (500 if same_series else 0))
    assert not view.reviewDocument.onSource
    assert_pixels(window, tmp_path / "after-import.png", (1, 2), (8, 6), present=False)
