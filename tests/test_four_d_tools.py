"""4D slice cine and phase-scoped quantitative regions use actual phase pixels."""
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QObject, QUrl
from PySide6.QtQuick import QQuickView
from PySide6.QtTest import QTest
from shiboken6 import delete

from voxplane.application.series_catalog import SeriesCatalog
from voxplane.core.volume_manager import VolumeManager
from voxplane.model import DicomFolderScanSnapshot, RenderFailure
from voxplane.ui.controller.settings_controller import SettingsController
from voxplane.ui.controller.workspace_controller import WorkspaceController
from voxplane.ui.dicom_image_provider import DicomImageProvider
from voxplane.ui.svg_icon_provider import SvgIconProvider
from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker
from voxplane.ui.workspace_snapshot import tab_snapshot, apply_tab_snapshot
from test_four_d import _cross_series_four_d
from test_dicom_tags import qt_app
from test_four_d_qml import _find, _click
from test_measurement_qml import _visual_children
from test_mpr_voi_qml import settle


@pytest.fixture
def temporal(qt_app, tmp_path):
    records = _cross_series_four_d(tmp_path)
    catalog = SeriesCatalog()
    catalog.update(DicomFolderScanSnapshot(tmp_path, 6, 6, 0, records))
    owner = QObject()
    owner._settings_controller = SettingsController(owner, path=False)
    workspace = WorkspaceController(catalog, DicomImageProvider(), owner)
    worker = DicomRenderWorker(catalog, VolumeManager())
    failures, requests = [], []
    worker.render_finished.connect(workspace.handleRenderResult)
    worker.render_failed.connect(failures.append)
    workspace.renderRequested.connect(requests.append)
    workspace.renderRequested.connect(worker.handleRenderRequest)
    workspace.createTab(records[0].series_instance_uid, '4D', '4d')
    tab = workspace.activeTab
    assert tab.currentPhaseIndex == 0 and not failures
    yield tab, requests, (worker, workspace)
    assert not failures
    workspace.shutdown()


def draw(tab, kind):
    tab.toolController.activateTool(kind)
    v = tab.activeViewport
    c = tab.voiController
    c.begin(v, .5, .5, .1)
    c.finish(v, 2.5, 1.5)
    if kind == 'segmentation':
        c.setThreshold(5)
    settle(c)
    assert c.selectedId in c.evaluations
    return c.selectedId


@pytest.mark.parametrize("kind", ["segmentation", "voi"])
def test_region_dimensions_from_transformed_points_are_qml_numbers(temporal, kind):
    tab, _, _ = temporal
    tab.toolController.activateTool(kind)
    controller, view = tab.voiController, tab.activeViewport
    controller.begin(view, *np.array([.5, .5]), .1)
    controller.finish(view, *np.array([2.5, 1.5]))
    settle(controller)
    record = controller._record()
    assert record["kind"] == kind
    fields = controller.selected
    assert fields["diameter"] == record["region"].size[0]
    assert fields["depth"] == record["region"].size[2]
    for key in ("diameter", "depth", "depthMax", "threshold", "thresholdMin", "thresholdMax"):
        assert type(fields[key]) in (float, int), key


def test_measurement_location_switches_phase_before_exposing_regions(temporal):
    from test_workspace_persistence import draw_length

    tab, _, _ = temporal
    view = tab.activeViewport
    mid = draw_length(view)
    frame = view.measurementController.frame_key
    listing = tab.measurementResults
    key = listing.items[0]['key']
    first_region = draw(tab, 'voi')
    tab.setPhaseIndex(1)
    second_region = draw(tab, 'voi')
    controller = tab.voiController
    assert controller.evaluations[second_region].metrics['mean'] == 20

    listing.locate(key)
    settle(controller)

    assert tab.currentPhaseIndex == controller.phaseIndex == 0
    assert view.measurementController.selectedMeasurementId == mid
    assert view.measurementController.frame_key == frame
    assert all(v._voi_phase == 0 and (v._voi_volume.modality_pixels == 10).all()
               for v in tab.viewports_by_id.values())
    assert [r['id'] for r in controller.current_records] == [first_region]
    assert controller.evaluations[first_region].metrics['mean'] == 10
    tab.setPhaseIndex(1)
    settle(controller)
    assert [r['id'] for r in controller.current_records] == [second_region]
    assert controller.evaluations[second_region].metrics['mean'] == 20


@pytest.mark.parametrize("late_count", [0, 1, 2, 3])
def test_locating_result_rejoins_recalled_4d_plane_before_another_jump(temporal, late_count):
    from test_workspace_persistence import draw_length

    tab, requests, (worker, workspace) = temporal
    axial = next(v for v in tab.viewports_by_id.values() if v.viewportType == "axial")
    matrix = axial._voi_volume.geometry.voxel_to_patient
    first, second = [(matrix @ [z, 1, 1, 1])[:3] for z in (0, 1)]
    tab._handle_crosshair_center_change_requested(tuple(first))
    mid = draw_length(axial)
    tab._handle_crosshair_center_change_requested(tuple(second))
    tab.setPhaseIndex(1)
    tab.measurementResults.locate(axial.viewportId + ":" + mid)
    assert tab.currentPhaseIndex == 0 and axial._independent_measurement_source
    assert axial.measurementController.selectedMeasurementId == mid
    workspace.renderRequested.disconnect(worker.handleRenderRequest)
    start = len(requests)
    tab.locate_mpr_point(tuple(second))
    rejoin = requests[start:]
    assert len(rejoin) == 3
    for request in rejoin[:3-late_count]:
        worker.handleRenderRequest(request)
    if late_count:
        assert all(v.render_pending for v in tab.viewports_by_id.values())
    final = (first + second) / 2
    tab.locate_mpr_point(tuple(final))
    for request in reversed(rejoin[3-late_count:]):
        worker.handleRenderRequest(request)
    assert len(requests) == start + 6
    for request in reversed(requests[-3:]):
        worker.handleRenderRequest(request)
    assert not tab._active_mpr_requests and not tab._dirty_mpr_viewport_ids
    assert tab.currentPhaseIndex == tab.voiController.phaseIndex == 0
    for view in tab.viewports_by_id.values():
        assert not view.render_pending and not view._independent_measurement_source
        assert np.all(view._voi_volume.modality_pixels == 10)
        g = view._plane_geometry
        assert abs(np.dot(final - g.image_origin_patient, g.navigation_direction_patient)) < 1e-6
    assert not axial.measurementController.measurementItems


def test_failed_measurement_phase_location_restores_current_region_source(temporal):
    from test_workspace_persistence import draw_length

    tab, requests, (worker, workspace) = temporal
    draw_length(tab.activeViewport)
    listing = tab.measurementResults
    key = listing.items[0]['key']
    tab.setPhaseIndex(1)
    region = draw(tab, 'voi')
    controller = tab.voiController
    workspace.renderRequested.disconnect(worker.handleRenderRequest)
    first = len(requests)
    listing.locate(key)
    assert not controller._phase_ready
    failed = requests[first]
    workspace.handleRenderFailure(RenderFailure(request_id=failed.request_id,
        viewport_id=failed.viewport_id, error=RuntimeError('measurement phase failure')))
    cursor = first + 1
    while cursor < len(requests):
        assert cursor - first < 20, 'Phase recovery did not settle'
        worker.handleRenderRequest(requests[cursor])
        cursor += 1
    settle(controller)
    assert tab.currentPhaseIndex == controller.phaseIndex == 1
    assert all((v._voi_volume.modality_pixels == 20).all()
               for v in tab.viewports_by_id.values())
    assert controller.evaluations[region].metrics['mean'] == 20
    assert not tab._active_mpr_requests and not tab._dirty_mpr_viewport_ids


def test_locating_displayed_measurement_supersedes_inflight_phase(temporal):
    from test_workspace_persistence import draw_length

    tab, requests, (worker, workspace) = temporal
    view = tab.activeViewport
    mid = draw_length(view)
    listing = tab.measurementResults
    key = listing.items[0]['key']
    workspace.renderRequested.disconnect(worker.handleRenderRequest)
    first = len(requests)
    tab.setPhaseIndex(1)
    # The old phase is still displayed, but locating it must supersede the
    # outstanding phase change instead of selecting a soon-to-disappear item.
    listing.locate(key)
    cursor = first
    while cursor < len(requests):
        assert cursor - first < 20, 'Measurement location did not settle'
        worker.handleRenderRequest(requests[cursor])
        cursor += 1
    assert tab.currentPhaseIndex == tab.voiController.phaseIndex == 0
    assert view.measurementController.selectedMeasurementId == mid
    assert all((v._voi_volume.modality_pixels == 10).all()
               for v in tab.viewports_by_id.values())


def test_phase_selection_after_measurement_location_wins(temporal):
    from test_workspace_persistence import draw_length

    tab, requests, (worker, workspace) = temporal
    draw_length(tab.activeViewport)
    listing = tab.measurementResults
    key = listing.items[0]['key']
    tab.setPhaseIndex(1)
    workspace.renderRequested.disconnect(worker.handleRenderRequest)
    first = len(requests)
    listing.locate(key)
    tab.setPhaseIndex(2)
    cursor = first
    while cursor < len(requests):
        assert cursor - first < 20, 'Phase selection did not settle'
        worker.handleRenderRequest(requests[cursor])
        cursor += 1
    assert tab.currentPhaseIndex == tab.voiController.phaseIndex == 2
    assert all((v._voi_volume.modality_pixels == 30).all()
               for v in tab.viewports_by_id.values())
    assert not tab._active_mpr_requests and not tab._dirty_mpr_viewport_ids


def test_current_phase_playback_scrolls_only_slices_and_modes_switch(temporal):
    tab, requests, _ = temporal
    view = tab.activeViewport
    view.setSliceIndex(view.sliceCount - 1)
    before = len(requests)
    tab.togglePlaybackMode('slice')
    tab._phase_timer.stop()
    assert tab.playing and tab.toolController.activeTool == 'slice-play'
    tab._handle_playback_timeout()
    assert view.sliceIndex == 0 and tab.currentPhaseIndex == 0
    assert len(requests) > before and all(r.phase_identifier == 0 for r in requests[before:])
    tab.togglePlaybackMode('phase')
    assert tab.playing and tab.playbackMode == 'slice'
    tab.togglePlaybackMode('slice')
    assert not tab.playing
    tab.togglePlaybackMode('phase')
    tab._phase_timer.stop()
    assert tab.playing and tab.toolController.activeTool == 'play'
    tab._handle_playback_timeout()
    assert tab.currentPhaseIndex == 1
    tab.togglePlaybackMode('slice')
    assert tab.playbackMode == 'phase'
    tab.pausePlayback()
    tab.togglePlaybackMode('slice')
    tab._phase_timer.stop()
    tab.setPhaseIndex(2)
    assert not tab.playing and tab.currentPhaseIndex == 2
    tab.mprLayout.setLayout('quad')
    tab.mprLayout.activate()
    tab.togglePlaybackMode('slice')
    assert not tab.playing
    tab.togglePlaybackMode('phase')
    assert tab.playing
    tab.pausePlayback()


def test_regions_are_isolated_per_phase_and_restore_with_workspace(temporal):
    tab, _, _ = temporal
    c = tab.voiController
    zero = draw(tab, 'segmentation')
    assert c.evaluations[zero].metrics['mean'] == pytest.approx(10)
    view = tab.activeViewport
    original_frame = view.voiMasks[0]['frame']
    assert original_frame
    view.setSliceIndex((view.sliceIndex + 1) % view.sliceCount)
    assert view.voiMasks[0]['id'] == zero and view.voiMasks[0]['frame'] != original_frame
    tab.setPhaseIndex(1)
    assert not c.items and not tab.activeViewport.voiMasks
    one = draw(tab, 'voi')
    assert c.evaluations[one].metrics['mean'] == pytest.approx(20)
    saved = tab_snapshot(tab)
    assert {r['phase'] for r in saved['edits']['voi']} == {0, 1}
    tab.setPhaseIndex(0)
    settle(c)
    assert [r['id'] for r in c.items] == [zero]
    assert c.evaluations[zero].metrics['mean'] == pytest.approx(10)
    c.clear('')
    assert not c.items and [r['id'] for r in c.records] == [one]
    apply_tab_snapshot(tab, saved)
    settle(c)
    assert tab.currentPhaseIndex == 1
    assert [r['id'] for r in c.items] == [one]
    assert c.evaluations[one].metrics['mean'] == pytest.approx(20)
    tab.setPhaseIndex(0)
    settle(c)
    assert [r['id'] for r in c.items] == [zero]


def test_late_quantitative_result_cannot_leak_into_another_phase(temporal):
    tab, _, _ = temporal
    c = tab.voiController
    zero = draw(tab, 'segmentation')
    revision = c._revision
    result = c.evaluations[zero]
    tab.setPhaseIndex(1)
    c._accept((revision, {zero: result}, ''))
    assert not c.items and zero not in c.evaluations
    assert not tab.activeViewport.voiOverlays and not tab.activeViewport.voiMasks


def test_four_d_buttons_and_context_actions_in_real_qml(temporal):
    tab, _, _ = temporal
    view = QQuickView()
    view.engine().addImageProvider('navigation', SvgIconProvider())
    warnings = []
    view.engine().warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.resize(280, 850)
    view.setInitialProperties(dict(toolController=tab.toolController, viewportController=tab.activeViewport,
        toolVisible=True, tabController=tab))
    view.setSource(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] /
        'src/voxplane/qml/sections/RightPanel.qml')))
    assert view.status() == QQuickView.Ready
    view.show()
    QTest.qWait(60)
    try:
        for tool in ('window', 'zoom', 'segmentation', 'voi', 'export'):
            _click(view, _find(view, 'primaryTool-' + tool))
            visible = [i.objectName() for i in _visual_children(view.rootObject()) if i.isVisible()]
            assert ('toolResetBar' in visible) == (tool != 'export')
            assert ('activeToolReset' in visible) == (tool in ('window', 'zoom'))
            if tool in ('segmentation', 'voi'):
                button = _find(view, 'voiClearAll')
                assert not button.isEnabled() and button.height() == 32
                assert button.property('baseBorderWidth') == 1
                assert _find(view, 'voiPhaseScope')
        for compact in (False, True):
            view.rootObject().setProperty('collapsed', compact)
            view.resize(52 if compact else 280, 850)
            QTest.qWait(40)
            prefix = 'compactTool-' if compact else 'primaryTool-'
            slice_button = _find(view, prefix + 'slice-play')
            phase_button = _find(view, prefix + 'play')
            _click(view, slice_button)
            assert tab.playing and tab.playbackMode == 'slice'
            assert slice_button.parentItem().property('iconName') == 'cine-stop'
            assert slice_button.parentItem().property('shortcutAction') == 'play'
            assert not phase_button.parentItem().property('shortcutAction')
            assert phase_button.parentItem().property('iconName') == 'cine-4d-play'
            assert not phase_button.isEnabled() and slice_button.isEnabled()
            _click(view, phase_button)
            assert tab.playing and tab.playbackMode == 'slice'
            _click(view, slice_button)
            assert not tab.playing and phase_button.isEnabled()
            _click(view, phase_button)
            assert tab.playing and tab.playbackMode == 'phase'
            assert phase_button.parentItem().property('iconName') == 'cine-4d-stop'
            assert phase_button.parentItem().property('shortcutAction') == 'play'
            assert not slice_button.parentItem().property('shortcutAction')
            assert not slice_button.isEnabled() and phase_button.isEnabled()
            _click(view, slice_button)
            assert tab.playing and tab.playbackMode == 'phase'
            _click(view, phase_button)
            assert not tab.playing and slice_button.isEnabled()
        assert not warnings, warnings
    finally:
        tab.pausePlayback()
        view.hide()
        delete(view)


@pytest.mark.parametrize("kind", ["voi", "segmentation"])
def test_volume_edits_wait_for_the_reconstructed_plane(temporal, kind):
    tab, requests, (worker, workspace) = temporal
    c = tab.voiController
    tab.toolController.activateTool(kind)
    view = tab.activeViewport
    workspace.renderRequested.disconnect(worker.handleRenderRequest)
    requests.clear()
    center = tab._target_mpr_state.frame.center_patient
    view.crosshairCenterChangeRequested.emit((*center[:2], center[2] + .5))
    assert requests
    c.begin(view, .5, .5, .1)
    c.finish(view, 2.5, 1.5)
    assert not c.records and not c._draft
    while requests:
        worker.handleRenderRequest(requests.pop(0))
    draw(tab, kind)
    assert len(c.records) == 1


@pytest.mark.parametrize("hidden", [False, True])
def test_4d_switch_waits_for_all_planes_before_publishing_the_phase(temporal, hidden):
    tab, requests, (worker, ws) = temporal
    layout = tab.mprLayout
    layout.setLayout("quad")
    previous = layout.volumeViewport.volume
    if hidden:
        layout.setLayout("right")
    ws.renderRequested.disconnect(worker.handleRenderRequest)
    requests.clear()
    views = tab.viewports_by_id

    def images():
        return {key: (view.imageSource, ws._image_provider._images[key].cacheKey())
                for key, view in views.items()}

    displayed = images()
    tab.setPhaseIndex(1)
    assert len(requests) == 3
    for _ in range(2):
        worker.handleRenderRequest(requests.pop())
        assert tab.currentPhaseIndex == 0 and not tab.voiController._phase_ready
        assert layout._pending_volume is previous and layout.volumeViewport.volume is previous
        assert all((v._modality_pixel == 10).all() and v.overlayInfo["phaseNumber"] == 1
                   and v.reconstructionPending for v in views.values())
        assert images() == displayed
    worker.handleRenderRequest(requests.pop())
    if hidden:
        layout.setLayout("quad")
    assert tab.currentPhaseIndex == 1 and tab.voiController._phase_ready
    assert all((v._modality_pixel == 20).all() and v.overlayInfo["phaseNumber"] == 2
               and not v.reconstructionPending for v in views.values())
    assert all(value != displayed[key] for key, value in images().items())
    assert (layout.volumeViewport.volume.modality_pixels == 20).all()


@pytest.mark.parametrize("failure_index", [0, 1, 2])
def test_rejected_4d_phase_never_enters_reference_or_old_voi_after_failed_rollback(temporal, failure_index):
    tab, requests, (worker, ws) = temporal
    region = draw(tab, "voi")
    c = tab.voiController
    tab.mprLayout.setLayout("quad")
    reference = tab.mprLayout.volumeViewport
    ws.renderRequested.disconnect(worker.handleRenderRequest)
    requests.clear()
    tab.setPhaseIndex(1)
    incoming = list(requests)
    requests.clear()

    def fail(request):
        ws.handleRenderFailure(RenderFailure(request_id=request.request_id,
            viewport_id=request.viewport_id, error=OSError("unavailable")))

    for i, request in enumerate(incoming):
        if i == failure_index:
            fail(request)
        else:
            worker.handleRenderRequest(request)
    assert len(requests) == 3
    for request in list(requests):
        assert request.phase_identifier == 0
        fail(request)
    settle(c)
    assert tab.currentPhaseIndex == c.phaseIndex == 0
    assert all(v.loadState == "error" and not v.imageSource for v in tab.viewports_by_id.values())
    assert all((v.modality_pixels == 10).all() for v in c.sources.values())
    assert region not in c.evaluations or c.evaluations[region].metrics["mean"] == pytest.approx(10)
    assert (reference.volume.modality_pixels == 10).all()
    requests.clear()
    tab.retry_initial_load()
    assert len(requests) == 3
    while requests:
        worker.handleRenderRequest(requests.pop())
    settle(c)
    assert c.evaluations[region].metrics["mean"] == pytest.approx(10)
    assert tab.phasePlaybackAvailable


def test_partial_phase_cannot_be_measured_or_exported_before_rollback(temporal):
    from voxplane.model import MeasurementKind
    from voxplane.ui.controller.export_controller import ExportController

    tab, requests, (worker, workspace) = temporal
    view = tab.activeViewport
    export = ExportController(workspace, workspace._series_catalog, image_provider=workspace._image_provider)
    try:
        assert export.canExportPng
        workspace.renderRequested.disconnect(worker.handleRenderRequest)
        requests.clear()
        tab.setPhaseIndex(1)
        first = next(r for r in requests if r.viewport_id == view.viewportId)
        requests.remove(first)
        worker.handleRenderRequest(first)
        assert not export.canExportPng
        assert view._measurement_context(2., 1., kind=MeasurementKind.LENGTH) is None
        failed = requests.pop(0)
        workspace.handleRenderFailure(RenderFailure(request_id=failed.request_id,
            viewport_id=failed.viewport_id, error=OSError("phase unavailable")))
        while requests:
            assert not export.canExportPng
            worker.handleRenderRequest(requests.pop(0))
        assert export.canExportPng and tab.currentPhaseIndex == 0
        assert (view._modality_pixel == 10).all()
        assert view._measurement_context(2., 1., kind=MeasurementKind.LENGTH)
    finally:
        export.shutdown()


def test_failed_phase_recovery_does_not_show_the_rejected_phase(temporal):
    tab, requests, (worker, ws) = temporal
    view = tab.activeViewport
    ws.renderRequested.disconnect(worker.handleRenderRequest)
    requests.clear()
    tab.setPhaseIndex(1)
    first = next(r for r in requests if r.viewport_id == view.viewportId)
    requests.remove(first)
    worker.handleRenderRequest(first)
    second = requests.pop(0)
    ws.handleRenderFailure(RenderFailure(request_id=second.request_id,
        viewport_id=second.viewport_id, error=OSError("phase failed")))
    while requests:
        request = requests.pop(0)
        if request.viewport_id == view.viewportId:
            ws.handleRenderFailure(RenderFailure(request_id=request.request_id,
                viewport_id=view.viewportId, error=OSError("rollback failed")))
        else:
            worker.handleRenderRequest(request)
    assert tab.currentPhaseIndex == 0 and not tab.phasePlaybackAvailable
    assert not view.imageSource and view.loadState == "error" and view._modality_pixel is None
    view.retryReconstruction()
    assert len(requests) == 1
    worker.handleRenderRequest(requests.pop(0))
    assert tab.phasePlaybackAvailable and (view._modality_pixel == 10).all()


def test_failed_phase_restores_region_and_source_pixels(temporal):
    tab, requests, (worker, workspace) = temporal
    c = tab.voiController
    zero = draw(tab, 'segmentation')
    workspace.renderRequested.disconnect(worker.handleRenderRequest)
    requests.clear()
    tab.setPhaseIndex(1)
    failed = requests.pop(0)
    assert not c._phase_ready and not tab.activeViewport.voiMasks
    tab.handleRenderFailure(RenderFailure(request_id=failed.request_id,
        viewport_id=failed.viewport_id, error=RuntimeError('injected phase failure')))
    # Drain outstanding phase-1 work and the recovery requests it releases.
    while requests:
        worker.handleRenderRequest(requests.pop(0))
    settle(c)
    assert tab.currentPhaseIndex == c.phaseIndex == 0
    assert c._phase_ready and not tab._active_mpr_requests
    assert [r['id'] for r in c.items] == [zero]
    assert c.evaluations[zero].metrics['mean'] == pytest.approx(10)
    assert tab.activeViewport.voiMasks


def test_four_d_optimized_volume_presets_and_regions_survive_restore(temporal):
    tab, _, _ = temporal
    region = draw(tab, 'segmentation')
    tab.mprLayout.setLayout('quad')
    volume = tab.mprLayout.volumeViewport
    assert volume.currentPresetId == 'aaa'
    assert len(volume.volumePresets) == 20
    windows = [(v.windowCenter, v.windowWidth) for v in tab.viewports_by_id.values()]
    volume.applyVolumePreset('cardiac')
    volume.applyWindowPreset(175, 450)
    volume.setZoom(1.4)
    display, camera = volume.display_state, volume.state
    tab.setPhaseIndex(1)
    assert volume.display_state == display and volume.state == camera
    assert not tab.voiController.items
    saved = tab_snapshot(tab)
    volume.reset_all_view_state()
    assert volume.currentPresetId == 'aaa'
    assert [(v.windowCenter, v.windowWidth) for v in tab.viewports_by_id.values()] == windows
    apply_tab_snapshot(tab, saved)
    assert volume.display_state == display and volume.state == camera
    tab.setPhaseIndex(0)
    settle(tab.voiController)
    assert tab.voiController.evaluations[region].metrics['mean'] == pytest.approx(10)
    assert volume.display_state == display


@pytest.mark.parametrize("gesture", ["new", "held", "late", "normal"])
def test_reference_marker_drag_cannot_cross_phases(temporal, gesture):
    tab, requests, (worker, workspace) = temporal
    layout = tab.mprLayout
    layout.setLayout("quad")
    layout.activate()
    view = layout.volumeViewport
    size, center, moved = (600., 400.), (300., 200.), (318., 208.)
    frame = tab._target_mpr_state.frame
    workspace.renderRequested.disconnect(worker.handleRenderRequest)
    start = len(requests)
    if gesture in ("held", "late"):
        view.begin_drag(center, size)
        assert view._marker_drag is not None
    if gesture != "normal":
        tab.setPhaseIndex(1)
        assert len(requests) == start + 3
        if gesture == "late":
            for request in requests[start:]:
                worker.handleRenderRequest(request)
            assert tab.currentPhaseIndex == 1
    if gesture in ("normal", "new"):
        view.begin_drag(center, size)
    camera = view.state
    view.update_drag(moved)
    view.end_drag()
    assert view.state == camera
    if gesture == "normal":
        assert frame != tab._target_mpr_state.frame
        return
    assert frame == tab._target_mpr_state.frame and view._marker_drag is None
    if gesture != "late":
        for request in requests[start:]:
            worker.handleRenderRequest(request)
        assert tab.currentPhaseIndex == 1
    view.begin_drag(center, size)
    assert view._marker_drag is not None
    view.update_drag(moved)
    view.end_drag()
    assert frame != tab._target_mpr_state.frame
