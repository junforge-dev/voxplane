"""User-visible result navigation, immutable report sources and saved metadata."""
from dataclasses import replace
from threading import Event, get_ident

import pytest

from test_dicom_tags import qt_app, wait_until
from test_workspace_persistence import populated_app, draw_length
from test_measurement_controller import _position, _drag
from voxplane.core.workspace_state import dumps, loads
from voxplane.model import MeasurementKind
from voxplane.ui.controller.measurement_report_controller import capture_results
from voxplane.ui.report_reference_images import render_references
from voxplane.ui.workspace_snapshot import tab_snapshot, apply_tab_snapshot


def test_list_cross_slice_navigation_visibility_lock_and_history(qt_app, tmp_path):
    app, series = populated_app(tmp_path)
    try:
        tab = app.workspaceController.activeTab
        view, listing = tab.activeViewport, tab.measurementResults
        first = draw_length(view)
        tab.historyController.capture()
        key = listing.items[0]['key']
        assert listing.items[0]['location'].endswith('1')
        assert view.measurementController.source(first)['kind'] == 'stack'
        listing.rename(key, 'Reference length')
        listing.setLocked(key, True)
        tab.historyController.capture()
        measure = view.measurementController
        original = measure.committed_measurements
        measure.begin(_position(0, 0), view._measurement_context(3, 2, kind=MeasurementKind.LENGTH))
        measure.update(_drag(_position(0, 0), _position(4, 4)))
        measure.end(_position(4, 4))
        assert measure.committed_measurements == original
        assert not measure.has_active_transaction
        listing.setHidden(key, True)
        assert not measure.measurementItems
        tab.historyController.capture()
        tab.historyController.undo()
        assert measure.measurementItems and measure.presentation(first)['locked']
        view.setSliceIndex(2)
        wait_until(lambda: view._frame_meta.slice_index == 2)
        draw_length(view)
        assert len(listing.items) == 2 and len(measure.measurementItems) == 1
        listing.locate(key)
        wait_until(lambda: view._frame_meta.slice_index == 0 and measure.selectedMeasurementId == first)
        assert listing.message == ''
        saved = loads(dumps(tab_snapshot(tab)))
        listing.remove(key)
        assert len(listing.items) == 1
        apply_tab_snapshot(tab, saved)
        wait_until(lambda: not view.render_pending)
        assert len(listing.items) == 2
        assert measure.presentation(first)['name'] == 'Reference length'
        assert measure.presentation(first)['locked']
    finally:
        app.shutdown()


def test_report_renders_each_source_and_groups_same_slice(qt_app, tmp_path):
    app, series = populated_app(tmp_path)
    try:
        view = app.workspaceController.activeViewport
        mid = draw_length(view)
        view.measurementController.update_presentation(mid, hidden=True, name='Hidden result')
        draw_length(view)
        view.setSliceIndex(2)
        wait_until(lambda: view._frame_meta.slice_index == 2)
        draw_length(view)
        anonymous_rows, _, _ = capture_results(app.workspaceController, app._series_catalog)
        assert all(not row["name"] for row in anonymous_rows)
        rows, pictures, _ = capture_results(app.workspaceController, app._series_catalog, include_images=True, anonymous=False)
        assert len(rows) == 3 and len(pictures) == 2
        assert rows[0]['name'] == 'Hidden result'
        assert len(pictures[0]['measurements']) == 2
        images, warnings = render_references(pictures, app._series_catalog, Event(), lambda _: None)
        assert len(images) == 2 and not warnings
        assert images[0][1] != images[1][1]
        assert view._frame_meta.slice_index == 2
        assert {entry[0] for entry in images[0][2]} == {rows[0]['id'], rows[1]['id']}
        pictures[0]['frame'] = ('wrong-source',)
        images, warnings = render_references(pictures, app._series_catalog, Event(), lambda _: None)
        assert len(images) == 1 and len(warnings) == 1
        assert rows[0]['reference_status']
    finally:
        app.shutdown()


def test_report_exports_recorded_fwhm_methods_across_slices(qt_app, tmp_path):
    import csv
    import io
    from PySide6.QtPdf import QPdfDocument
    from voxplane.core.measurement_report import csv_bytes, pdf_bytes
    from voxplane.i18n.messages import builtin

    app, _ = populated_app(tmp_path)
    try:
        ws = app.workspaceController
        view = ws.activeViewport
        fwhm = view.fwhmController
        labels = builtin('en-US')['messages']
        method_keys = ['ramp.usedHalfHeight', 'mtf.usedGaussian', 'ramp.usedHalfHeight']
        for index, method in enumerate(('direct_fft', 'gaussian', 'gaussian')):
            view.setSliceIndex(index)
            wait_until(lambda: view._frame_meta.slice_index == index and not view.render_pending)
            fwhm.setAnalysisMethod(method)
            row_mm, col_mm = view._frame_meta.instance_meta.pixel_spacing
            # Crop the last profile at the peak. It cannot reach Gaussian fitting.
            center, width = (38, 20) if index == 2 else (48, 36)
            assert fwhm.applyRoi(center, 61 + index, width * col_mm, 2 * row_mm)
            wait_until(lambda: fwhm.status != 'calculating')
            assert fwhm.status == 'ready', fwhm.error
            assert fwhm.actualAnalysisMethod == ('gaussian' if index == 1 else 'half_height')

        snapshot = loads(dumps(fwhm.persistent_state()))
        for record in snapshot['records'].values():
            record.pop('presented')
        fwhm.reset()
        fwhm.restore_state(snapshot)
        rows, pictures, _ = capture_results(ws, app._series_catalog, include_images=True)
        assert [r['slice'] for r in rows] == [1, 2, 3]
        assert all(r['kind'] == 'FWHM' and r['angle_deg'] == 23 for r in rows)
        assert rows[-1]['fwhm_mm'] is None and rows[-1]['slice_thickness_mm'] is None
        images, warnings = render_references(pictures, app._series_catalog, Event(), lambda _: None)
        assert len(images) == 3 and not warnings, warnings
        entries = list(csv.DictReader(io.StringIO(csv_bytes(rows, translations=labels).decode('utf-8-sig'))))
        assert [entry[labels['mtf.details']] for entry in entries] == [labels[key] for key in method_keys]
        assert entries[0]['FWHM (mm)'] and entries[1]['FWHM (mm)'] and not entries[2]['FWHM (mm)']

        target = tmp_path / 'fwhm.pdf'
        target.write_bytes(pdf_bytes(rows, translations=labels))
        doc = QPdfDocument()
        assert doc.load(str(target)) == QPdfDocument.Error.None_
        pdf = ' '.join(' '.join(doc.getAllText(i).text().split()) for i in range(doc.pageCount()))
        doc.close()
        for index, key in enumerate(method_keys):
            block = pdf.split(rows[index]['id'], 1)[1]
            if index + 1 < len(rows):
                block = block.split(rows[index+1]['id'], 1)[0]
            assert labels[key] in block
    finally:
        app.shutdown()


def test_mpr_location_and_reference_leave_other_views_unchanged(qt_app, tmp_path):
    app, series = populated_app(tmp_path)
    try:
        app.workspaceController.createTab(series.series_instance_uid, 'CT', 'mpr')
        tab = app.workspaceController.activeTab
        wait_until(lambda: all(v.loadState == 'ready' for v in tab.viewports_by_id.values()) and not tab._active_mpr_requests)
        view = tab.activeViewport
        first = draw_length(view)
        listing = tab.measurementResults
        key = listing.items[0]['key']
        original_frame = view.measurementController.frame_key
        tab._handle_crosshair_rotation_requested(view.viewport_config.viewport_type, .2)
        wait_until(lambda: not tab._active_mpr_requests)
        peers = {v.viewportId: v.measurementController.frame_key for v in tab.viewports_by_id.values() if v is not view}
        listing.locate(key)
        wait_until(lambda: view.measurementController.selectedMeasurementId == first)
        assert view.measurementController.frame_key == original_frame
        assert peers == {v.viewportId: v.measurementController.frame_key for v in tab.viewports_by_id.values() if v is not view}
        rows, pictures, _ = capture_results(app.workspaceController, app._series_catalog, include_images=True)
        images, errors = render_references(pictures, app._series_catalog, Event(), lambda _: None)
        assert len(images) == 1 and not errors
    finally:
        app.shutdown()


def test_report_cancel_preserves_existing_file_and_frozen_view(qt_app, tmp_path, monkeypatch):
    import voxplane.ui.report_reference_images as references
    entered, release = Event(), Event()
    original = references.render_references
    captured = []
    def blocked(pictures, catalog, cancelled, progress):
        captured.extend(pictures)
        entered.set()
        assert release.wait(5)
        return original(pictures, catalog, cancelled, progress)
    monkeypatch.setattr(references, 'render_references', blocked)
    app, _ = populated_app(tmp_path)
    try:
        view = app.workspaceController.activeViewport
        draw_length(view)
        target = tmp_path/'existing.pdf'
        target.write_bytes(b'previous report')
        report = app.exportController.measurementReport
        assert report.export_to(target, format='pdf', include_images=True)
        wait_until(entered.is_set)
        view.setSliceIndex(2)
        wait_until(lambda: view._frame_meta.slice_index == 2)
        assert captured[0]['source']['parameters']['slice_index'] == 0
        report.cancel()
        release.set()
        wait_until(lambda: not report.busy)
        assert target.read_bytes() == b'previous report'
        assert not report.resultPath
        assert view._frame_meta.slice_index == 2
    finally:
        release.set()
        app.shutdown()


def test_mpr_oblique_slab_references_roundtrip(qt_app, tmp_path):
    from voxplane.model import MprProjectionMode
    app, series = populated_app(tmp_path)
    try:
        app.workspaceController.createTab(series.series_instance_uid, 'CT', 'mpr')
        tab = app.workspaceController.activeTab
        wait_until(lambda: all(v.loadState == 'ready' for v in tab.viewports_by_id.values()) and not tab._active_mpr_requests)
        view = tab.activeViewport
        tab._handle_crosshair_rotation_requested(view.viewport_config.viewport_type, .3)
        wait_until(lambda: not tab._active_mpr_requests)
        view = next(v for v in tab.viewports_by_id.values() if v is not view)
        tab.activateViewport(view.viewportId)
        tab.toolController.setMprProjectionEnabled(True)
        tab.toolController.setMprProjectionMode('mip')
        wait_until(lambda: not tab._active_mpr_requests)
        draw_length(view)
        rows, pictures, _ = capture_results(app.workspaceController, app._series_catalog, include_images=True)
        images, warnings = render_references(pictures, app._series_catalog, Event(), lambda _: None)
        assert len(images) == 1 and not warnings
        saved = loads(dumps(tab_snapshot(tab)))
        assert saved['edits']['views']
        assert view.measurementController.source(view.measurementController.committed_measurements[0].measurement_id)['parameters']['mpr_frame'] is not None
    finally:
        app.shutdown()


def test_four_d_measurement_navigation_and_phase_reference(qt_app, tmp_path):
    from test_four_d import _cross_series_four_d
    from voxplane.model import DicomFolderScanSnapshot
    from voxplane.ui.app_controller import AppController
    from voxplane.ui.dicom_image_provider import DicomImageProvider
    records = _cross_series_four_d(tmp_path)
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        snapshot = DicomFolderScanSnapshot(tmp_path, 6, 6, 0, records)
        app.panelController.update_series_session(snapshot)
        app.panelController._update_series_record(snapshot)
        ws = app.workspaceController
        ws.createTab(records[0].series_instance_uid, '4D', '4d')
        tab = ws.activeTab
        wait_until(lambda: ws._load_states[tab.tab_config.tab_id].status == 'ready' and not tab._active_mpr_requests)
        view = tab.activeViewport
        first = draw_length(view)
        source = view.measurementController.source(first)
        listing = tab.measurementResults
        key = listing.items[0]['key']
        previous_frame = view.measurementController.frame_key
        tab.setPhaseIndex(2)
        wait_until(lambda: tab._current_phase_index == 2 and not tab._active_mpr_requests)
        assert view.measurementController.frame_key != previous_frame, (source, previous_frame, view.measurementController.current_source)
        draw_length(view)
        rows, pictures, _ = capture_results(ws, app._series_catalog, include_images=True)
        assert len(rows) == 2 and len(pictures) == 2
        assert pictures[0]['source']['parameters']['phase_identifier'] != pictures[1]['source']['parameters']['phase_identifier']
        images, errors = render_references(pictures, app._series_catalog, Event(), lambda _: None)
        assert len(images) == 2 and not errors
        listing.locate(key)
        wait_until(lambda: view.measurementController.selectedMeasurementId == first
                   and not tab._active_mpr_requests)
        assert tab.currentPhaseIndex == 0
        assert all((v._voi_volume.modality_pixels == 10).all()
                   for v in tab.viewports_by_id.values())
    finally:
        app.shutdown()


def test_enhanced_multiframe_reports_use_distinct_frame_pixels(qt_app, tmp_path):
    from test_enhanced_ct import save_and_scan
    from voxplane.ui.app_controller import AppController
    from voxplane.ui.dicom_image_provider import DicomImageProvider
    _, snapshot = save_and_scan(tmp_path)
    app = AppController(DicomImageProvider(), settings_path=False)
    try:
        app.panelController.update_series_session(snapshot)
        app.panelController._update_series_record(snapshot)
        ws = app.workspaceController
        ws.createTab(snapshot.series[0].series_instance_uid, 'Enhanced CT', '2d')
        wait_until(lambda: ws.activeViewport.loadState == 'ready')
        view = ws.activeViewport
        from voxplane.model import WindowLevel, WindowLevelChange
        view.apply_window_level(WindowLevelChange(WindowLevel(-700, 1000), False))
        wait_until(lambda: not view.render_pending)
        first = draw_length(view)
        frame_index = view._frame_meta.instance_meta.frame_index
        view.setSliceIndex(2)
        wait_until(lambda: view._frame_meta.slice_index == 2)
        assert view._frame_meta.instance_meta.frame_index != frame_index
        draw_length(view)
        rows, pictures, _ = capture_results(ws, app._series_catalog, include_images=True)
        assert len(rows) == 2
        images, errors = render_references(pictures, app._series_catalog, Event(), lambda _: None)
        assert len(images) == 2 and not errors
        assert images[0][1] != images[1][1]
    finally:
        app.shutdown()


def test_independent_2d_plane_location_restores_hidden_mode(qt_app, tmp_path):
    app, _ = populated_app(tmp_path)
    try:
        tab = app.workspaceController.activeTab
        layout = tab.twoDLayout
        layout.setMode(0, 'coronal')
        wait_until(lambda: tab.activeViewport.loadState == 'ready')
        plane = tab.activeViewport
        first = draw_length(plane)
        listing = tab.measurementResults
        key = listing.items[0]['key']
        frame = plane.measurementController.frame_key
        plane.setSliceIndex(plane.sliceIndex + 1)
        wait_until(lambda: not plane.render_pending)
        layout.setMode(0, 'stack')
        stack = tab.activeViewport
        listing.locate(key)
        wait_until(lambda: plane.measurementController.selectedMeasurementId == first)
        assert tab.activeViewport is plane
        assert layout.cells[0]['viewport'] is plane
        assert plane.measurementController.frame_key == frame
        assert not tab._active_mpr_requests
        # A second location while the first one is still queued must win.
        layout.setMode(0, 'stack')
        first_stack = draw_length(stack)
        key0 = next(item['key'] for item in listing.items if item['key'].endswith(first_stack))
        stack.setSliceIndex(2)
        wait_until(lambda: stack._frame_meta.slice_index == 2)
        draw_length(stack)
        last = stack.measurementController.committed_measurements[-1].measurement_id
        key2 = next(item['key'] for item in listing.items if item['key'].endswith(last))
        listing.locate(key0)
        listing.locate(key2)
        wait_until(lambda: not stack.render_pending and stack.measurementController.selectedMeasurementId == last)
        assert stack._frame_meta.slice_index == 2
    finally:
        app.shutdown()


@pytest.mark.parametrize("background", ["#000000", "#ffffff"])
def test_reference_marks_match_viewer_pixel_centres_and_contrast(qt_app, background):
    from PySide6.QtGui import QColor, QImage
    from voxplane.model import ImagePoint, LengthMeasurement, PixelSpacing
    from voxplane.ui.controller.measurement_report_controller import report_images

    image = QImage(16, 16, QImage.Format_RGB32)
    image.fill(QColor(background))
    mark = LengthMeasurement("1", "s", "f", 0, (ImagePoint(1, 3), ImagePoint(14, 3)), 13.)
    result = report_images([("Reference", image, [("M1", mark)], PixelSpacing(2, 1))])[0][1]
    assert result.size().toTuple() == (256, 512)
    # Centres (1.5, 3.5) to (14.5, 3.5), with display scaling 16 x 32.
    pixels = [result.pixelColor(128, y) for y in range(result.height())]
    changed = [y for y, color in enumerate(pixels) if color != QColor(background)]
    assert changed and (min(changed) + max(changed) + 1) / 2 == pytest.approx(112, abs=.5)
    assert max(pixels[y].red() - pixels[y].blue() for y in changed) > 55
    if background == "#ffffff":
        assert min(pixels[y].green() for y in changed) < 180
        assert any(result.pixelColor(x, y).red() < 160 for x in range(20, 60) for y in range(88, 109))
    assert result.pixelColor(18,112) == result.pixelColor(239,112) == QColor(background)
    assert image.pixelColor(8,3) == QColor(background)


def test_reference_ids_avoid_crossing_arrows_and_other_measurements(qt_app):
    from PySide6.QtGui import QColor, QImage
    from voxplane.model import ImagePoint, LengthMeasurement, PixelSpacing
    from voxplane.ui.controller.measurement_report_controller import report_images

    source = QImage(16, 16, QImage.Format_RGB32)
    source.fill(QColor("white"))
    line = LengthMeasurement("L", "s", "f", 0, (ImagePoint(1, 7), ImagePoint(6, 5)), 6.4, MeasurementKind.ARROW)
    other = replace(line, measurement_id="B", points=(ImagePoint(1, 7), ImagePoint(14, 7)))
    spacing = PixelSpacing(2, 1)
    plain, marked = [result for _, result in report_images([
        ("Plain", source, [line, other], spacing),
        ("Marked", source, [("M001", line), ("M002", other)], spacing),
    ])]
    assert plain != marked
    for y in range(168, 248):
        for x in range(16, 245):
            if plain.pixelColor(x, y) != QColor("white"):
                assert plain.pixelColor(x, y) == marked.pixelColor(x, y), (x, y)


def test_reference_image_preserves_anisotropic_physical_aspect(qt_app):
    from PySide6.QtGui import QImage
    from voxplane.model import PixelSpacing
    from voxplane.ui.controller.measurement_report_controller import report_images
    image = QImage(100, 100, QImage.Format_RGB32)
    image.fill(0)
    result = report_images([('Reference', image, [], PixelSpacing(2, 1))])[0][1]
    assert result.width() / result.height() == .5


def test_locked_copy_has_independent_metadata_and_redo(qt_app, tmp_path):
    from voxplane.model import ImagePoint
    app, _ = populated_app(tmp_path)
    try:
        tab = app.workspaceController.activeTab
        view, listing = tab.activeViewport, tab.measurementResults
        first = draw_length(view)
        tab.historyController.capture()
        key = listing.items[0]['key']
        listing.rename(key, 'Original')
        listing.setLocked(key, True)
        tab.historyController.capture()
        measure = view.measurementController
        copied = measure.paste_points([ImagePoint(3, 3), ImagePoint(13, 3)],
            view._measurement_context(3, 2, kind=MeasurementKind.LENGTH))
        assert copied != first
        assert not measure.presentation(copied)['locked'] and not measure.presentation(copied)['hidden']
        assert measure.presentation(copied)['name'] == ''
        assert measure.source(copied) == measure.current_source
        tab.historyController.capture()
        tab.historyController.undo()
        assert len(listing.items) == 1
        tab.historyController.redo()
        assert len(listing.items) == 2
        assert measure.presentation(first)['locked'] and not measure.presentation(copied)['locked']
    finally:
        app.shutdown()


@pytest.fixture
def point_source_app(qt_app, tmp_path, monkeypatch):
    import numpy as np
    import pydicom
    import test_workspace_persistence as fixture

    original = fixture.phantom_series

    def point_source(*args):
        series = original(*args)
        path = series.instances[0].path
        ds = pydicom.dcmread(path)
        y, x = np.mgrid[:96, :96]
        ds.PixelData = (1000 + 2000 * np.exp(-((x-48)**2/8 + (y-48)**2/12))).astype('<u2').tobytes()
        ds.save_as(path)
        return series

    monkeypatch.setattr(fixture, 'phantom_series', point_source)
    app, series = populated_app(tmp_path)
    try:
        ws = app.workspaceController
        view = ws.activeViewport
        view.setSliceIndex(0)
        wait_until(lambda: view._frame_meta.slice_index == 0 and not view.render_pending)
        mtf = view.mtfController
        view.settingsController.setValue('services', 'mtfGaussianEquivalent', False)
        view.settingsController.setValue('services', 'mtfFrequencyUnit', 'lp/cm')
        y, x = view._frame_meta.instance_meta.pixel_spacing
        assert mtf.applyRoi(48, 48, 64*x, 64*y)
        wait_until(lambda: mtf.status != 'calculating')
        assert mtf.status == 'ready', mtf.error
        yield app, series
    finally:
        app.shutdown()


def test_report_mtf_after_restore_with_fwhm_and_withheld_value(point_source_app, tmp_path):
    import csv
    import io
    from PySide6.QtPdf import QPdfDocument
    from voxplane.core.measurement_report import csv_bytes, pdf_bytes
    from voxplane.i18n.messages import builtin

    app, _ = point_source_app
    ws = app.workspaceController
    view = ws.activeViewport
    mtf = view.mtfController
    y, x = view._frame_meta.instance_meta.pixel_spacing
    state = loads(dumps(mtf.persistent_state()))
    record = next(iter(state['records'].values()))
    result = record['presented']
    assert result.x.mtf50 and result.y.mtf10
    record['presented'] = replace(result, y=replace(result.y, unreliable_metrics=('mtf10',)))
    mtf.reset()
    mtf.restore_state(state)
    view.setSliceIndex(1)
    wait_until(lambda: view._frame_meta.slice_index == 1 and not view.render_pending)
    assert view.fwhmController.applyRoi(48, 62, 36*x, 2*y)
    wait_until(lambda: view.fwhmController.status == 'ready')
    rows, pictures, _ = capture_results(ws, app._series_catalog, include_images=True)
    assert [(r["kind"], r["slice"]) for r in rows] == [('MTF', 1), ('FWHM', 2)]
    assert rows[0]['mtf50_x'] == result.x.mtf50
    assert rows[0]['mtf10_y'] is None
    images, warnings = render_references(pictures, app._series_catalog, Event(), lambda _: None)
    assert len(images) == 2 and not warnings
    labels = builtin('en-US')['messages']
    data = csv_bytes(rows, translations=labels, decimal_places=4).decode('utf-8-sig')
    assert "PRIVATE-ID" not in data
    mtf_entry, fwhm_entry = csv.DictReader(io.StringIO(data))
    assert abs(float(mtf_entry['MTF50 X (lp/mm)']) - result.x.mtf50) < 0.0001
    assert not mtf_entry['MTF10 Y (lp/mm)'] and not mtf_entry['FWHM (mm)']
    assert not fwhm_entry['MTF50 X (lp/mm)'] and fwhm_entry['FWHM (mm)']
    path = tmp_path / 'mixed.pdf'
    path.write_bytes(pdf_bytes(rows, translations=labels))
    doc = QPdfDocument()
    assert doc.load(str(path)) == QPdfDocument.Error.None_
    pdf = " ".join(doc.getAllText(i).text() for i in range(doc.pageCount()))
    doc.close()
    assert "MTF50 X" in pdf and "FWHM" in pdf
    mtf.reset()
    assert all(r["kind"] != 'MTF' for r in capture_results(ws, app._series_catalog)[0])


@pytest.mark.parametrize('format,include_images', [('csv', False), ('pdf', False), ('pdf', True)])
def test_report_verifies_offscreen_analyses_before_writing(
        point_source_app, tmp_path, monkeypatch, format, include_images):
    import numpy as np
    import pydicom
    from PySide6.QtPdf import QPdfDocument
    from shiboken6 import delete
    from voxplane.core.dicom_loader import DicomLoader

    app, series = point_source_app
    view = app.workspaceController.activeViewport
    y, x = view._frame_meta.instance_meta.pixel_spacing
    view.setSliceIndex(1)
    wait_until(lambda: view._frame_meta.slice_index == 1 and not view.render_pending)
    assert view.fwhmController.applyRoi(48, 62, 36*x, 2*y)
    wait_until(lambda: view.fwhmController.status == 'ready')
    view.setSliceIndex(2)
    wait_until(lambda: view._frame_meta.slice_index == 2 and not view.render_pending)
    saved = tmp_path / 'analyses.voxworkspace'
    manager = app.workspaceDocumentController
    assert manager.save_to(saved)
    wait_until(lambda: not manager.busy)
    assert not manager.isError, manager.message
    assert manager.restore_from(saved)
    wait_until(lambda: not manager.busy, timeout=20000)
    assert not manager.isError, manager.message
    restored = app.workspaceController.activeViewport
    wait_until(lambda: restored._frame_meta.slice_index == 2 and not restored.render_pending)

    reads = []
    owner = get_ident()
    original = DicomLoader.read_frame

    def read(loader, path, *args, **kwargs):
        reads.append((path, get_ident()))
        return original(loader, path, *args, **kwargs)

    monkeypatch.setattr(DicomLoader, 'read_frame', read)
    report = app.exportController.measurementReport
    target = tmp_path / ('results.' + format)
    options = dict(format=format, include_images=include_images)
    assert report.export_to(target, **options)
    wait_until(lambda: not report.busy, timeout=20000)
    assert not report.isError, report.message
    if format == 'csv':
        text = target.read_text('utf-8-sig')
    else:
        doc = QPdfDocument()
        try:
            assert doc.load(str(target)) == QPdfDocument.Error.None_
            assert doc.pageCount() == (3 if include_images else 1)
            text = " ".join(doc.getAllText(i).text() for i in range(doc.pageCount()))
        finally:
            # Qt can keep the file locked on Windows until the reader is destroyed.
            doc.close()
            delete(doc)
    assert 'MTF50' in text and 'FWHM' in text and 'PRIVATE-ID' not in text
    before = target.read_bytes()

    # Keep SOP, spacing and geometry identical. Only the pixels change.
    source = series.instances[0].path
    ds = pydicom.dcmread(source)
    ds.PixelData = np.zeros_like(ds.pixel_array).tobytes()
    ds.save_as(source)
    assert report.export_to(target, **options)
    wait_until(lambda: not report.busy, timeout=20000)
    assert report.isError and not report.resultPath
    assert 'M001' in report.message and str(source) not in report.message
    assert target.read_bytes() == before
    assert restored.sliceIndex == 2
    assert {p for p, _ in reads} == {i.path for i in series.instances[:2]}
    assert all(thread != owner for _, thread in reads)

    # A bad unselected source must not prevent a verified selection.
    selected = next(r['id'] for r in report.availableResults(False) if 'FWHM' in r['label'])
    assert report.export_to(target, selected_ids=[selected], **options)
    wait_until(lambda: not report.busy, timeout=20000)
    assert not report.isError, report.message
    before = target.read_bytes()
    series.instances[1].path.unlink()
    assert report.export_to(target, selected_ids=[selected], **options)
    wait_until(lambda: not report.busy, timeout=20000)
    assert report.isError and not report.resultPath and target.read_bytes() == before
    assert selected in report.message and str(series.instances[1].path) not in report.message


def test_legacy_analysis_requires_recalculation_before_preview(point_source_app):
    app, _ = point_source_app
    app.languageController.selectLanguage('en-US')
    view = app.workspaceController.activeViewport
    mtf = view.mtfController
    state = loads(dumps(mtf.persistent_state()))
    next(iter(state['records'].values())).pop('fingerprint')
    mtf.restore_state(state)
    assert mtf.status == 'ready'
    report = app.exportController.measurementReport
    assert report.previewReport(False, {'includeImages': False}, {}, [])
    wait_until(lambda: not report.busy)
    assert report.isError and not report.previewController.ready
    assert 'M001' in report.message and 'fingerprint' in report.message and 'Recalculate' in report.message
    mtf.recalculate()
    wait_until(lambda: mtf.status == 'ready')
    assert report.previewReport(False, {'includeImages': False}, {}, [])
    wait_until(lambda: not report.busy, timeout=20000)
    assert not report.isError and report.previewController.ready


@pytest.mark.parametrize('keyword,value', [
    ('ImagePositionPatient', [0, 0, 9]),
    ('ImageOrientationPatient', [0, 1, 0, 1, 0, 0]),
    ('StudyInstanceUID', '1.2.3.10'),
    ('PatientID', 'OTHER'),
])
def test_analysis_report_checks_disk_metadata_even_if_pixels_match(
        point_source_app, tmp_path, keyword, value):
    import pydicom

    app, series = point_source_app
    source = series.instances[0].path
    ds = pydicom.dcmread(source)
    setattr(ds, keyword, value)
    ds.save_as(source)
    report = app.exportController.measurementReport
    path = tmp_path / 'mismatched.csv'
    assert report.export_to(path, anonymous=False)
    wait_until(lambda: not report.busy)
    assert report.isError and 'M001' in report.message and not path.exists()


def test_anonymous_report_omits_paths_in_missing_image_warning(qt_app, tmp_path):
    from PySide6.QtPdf import QPdfDocument

    app, series = populated_app(tmp_path)
    try:
        app.languageController.selectLanguage('en-US')
        draw_length(app.workspaceController.activeViewport)
        series.instances[0].path.unlink()
        report = app.exportController.measurementReport
        path = tmp_path / 'anonymous.pdf'
        assert report.export_to(path, format='pdf', anonymous=True, include_images=True)
        wait_until(lambda: not report.busy, timeout=20000)
        assert not report.isError, report.message
        doc = QPdfDocument()
        assert doc.load(str(path)) == QPdfDocument.Error.None_
        text = ' '.join(doc.getAllText(i).text() for i in range(doc.pageCount()))
        doc.close()
        assert 'Reference image unavailable' in ' '.join(text.split())
        assert 'Errno' not in text and 'PRIVATE-ID' not in text
        assert str(tmp_path)[:10] not in text
    finally:
        app.shutdown()
