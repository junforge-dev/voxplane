"""Loading work must not monopolize GUI events or survive a closed viewport."""
from dataclasses import replace
import os
from threading import Event, get_ident
from unittest.mock import Mock

import numpy as np
import pytest
from PySide6.QtCore import QEvent, QTimer
from PySide6.QtTest import QTest

from voxplane.core.volume_render_data import prepare_volume_data, prepare_fusion_data
from voxplane.core.volume_manager import VolumeManager
from voxplane.core.dicom_loader import DicomLoader
from voxplane.model.dicom_types import MrParameters
from voxplane.model.render_models import StackRenderRequest
from voxplane.service.render_serivce import RenderService
from voxplane.ui.controller.workspace_controller import WorkspaceController
from voxplane.ui.dicom_image_provider import DicomImageProvider
from voxplane.ui.volume_viewport_host import VolumeViewportHost
from test_measurement_qml import qt_app
from test_dicom_tags import wait_until
from test_live_windowing import headless_volume_interactor
from test_volume_view import volume
from test_volume_display import loaded_tab
from test_series_sidebar import sidebar_scene
from test_pet_fusion import paired_series
from test_pet_volume import fusion_scene
from test_pet_2d import _pet_render_result


def test_preparation_shares_finite_pixels_and_preserves_mr_padding(volume):
    ready = prepare_volume_data(volume)
    assert ready.pixels is volume.modality_pixels
    assert ready.validity is None and ready.mask_pixels is None
    pixels = volume.modality_pixels.copy()
    pixels[0, 0, 0] = np.nan
    mr = replace(volume, modality_pixels=pixels, representative_instance_meta=replace(
        volume.representative_instance_meta, mr_parameters=MrParameters()))
    for photo in ["MONOCHROME1", "MONOCHROME2"]:
        source = replace(mr, representative_instance_meta=replace(mr.representative_instance_meta,
                                                                 photometric_interpretation=photo))
        ready = prepare_volume_data(source)
        assert np.isnan(source.modality_pixels[0, 0, 0])
        assert np.isfinite(ready.pixels).all()
        assert ready.mask_pixels[0, 0, 0] == 0
        assert ready.mask_pixels[0, 0, 1] == 255
        expected = np.nanmax(pixels) if photo == "MONOCHROME1" else np.nanmin(pixels)
        assert ready.pixels[0, 0, 0] == expected
    with pytest.raises(ValueError):
        prepare_volume_data(replace(volume, modality_pixels=pixels))


def test_fusion_preparation_keeps_separate_padding_domains(volume):
    pixels = volume.modality_pixels.copy()
    pixels[0, 0, 0] = np.nan
    ct, pet = prepare_fusion_data(replace(volume, modality_pixels=pixels), replace(volume, modality_pixels=pixels))
    assert ct.pixels[0, 0, 0] <= -4096
    assert pet.pixels[0, 0, 0] == 0
    assert np.isnan(pixels[0, 0, 0])


@pytest.fixture
def host(qt_app, loaded_tab, headless_volume_interactor, monkeypatch):
    c = loaded_tab.activeViewport
    h = VolumeViewportHost(c)
    # Keep real VTK data objects; replace only the GPU draw for headless CI.
    monkeypatch.setattr(h.backend, "render", Mock())
    monkeypatch.setattr(h, "windowHandle", lambda: Mock(isExposed=lambda: True))
    monkeypatch.setattr(h.vtk_widget, "windowHandle", lambda: Mock(isExposed=lambda: True))
    monkeypatch.setattr(h.vtk_widget, "isVisible", lambda: True)
    h._active = True
    yield h, c
    h.dispose()
    loaded_tab.dispose()


def test_disposed_host_ignores_late_native_expose(host, loaded_tab):
    from PySide6.QtWidgets import QWidget
    from shiboken6 import delete

    native_host, view = host
    window = QWidget.windowHandle(native_host)
    native_host._export_ready = True
    native_host.dispose()
    loaded_tab.dispose()
    delete(view)
    # Windows may deliver this notification before the host's deferred deletion.
    native_host.eventFilter(window, QEvent(QEvent.Expose))


def test_native_canvas_can_receive_resize_before_vtk_interactor_exists(qt_app):
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QResizeEvent
    from PySide6.QtWidgets import QWidget
    from shiboken6 import delete
    from vtkmodules.vtkRenderingCore import vtkRenderWindow
    from voxplane.ui.volume_viewport_host import VolumeInteractor

    host = QWidget()
    host._disposed = False
    host.controller = Mock()
    host.request_render = Mock()
    host._update_cursor = Mock()
    # VTK calls winId() after it creates the render window and before it sets
    # _Iren. Reproduce Cocoa delivering a DPI or resize event in that interval.
    canvas = VolumeInteractor.__new__(VolumeInteractor)
    canvas.host = host
    QWidget.__init__(canvas, host)
    canvas._RenderWindow = vtkRenderWindow()
    try:
        canvas.event(QEvent(QEvent.DevicePixelRatioChange))
        canvas.resizeEvent(QResizeEvent(QSize(300, 200), QSize(200, 120)))
        host.controller.viewport_resized.assert_not_called()
        host.request_render.assert_not_called()
        host._update_cursor.assert_not_called()
    finally:
        delete(host)


def test_disposed_native_canvas_ignores_late_focus_and_resize(qt_app, loaded_tab):
    from PySide6.QtCore import QEvent, QSize, Qt
    from PySide6.QtGui import QFocusEvent, QResizeEvent
    from PySide6.QtWidgets import QWidget
    from shiboken6 import delete
    from voxplane.ui.volume_viewport_host import VolumeInteractor
    h = QWidget()
    h.controller = loaded_tab.activeViewport
    h._disposed = False
    h._update_cursor = Mock()
    class EventOnlyInteractor(VolumeInteractor):
        def __init__(self, parent):
            self.host = parent
            self._drag_button = Qt.NoButton
            QWidget.__init__(self, parent)
    canvas = EventOnlyInteractor(h)
    try:
        loaded_tab.dispose()
        h._disposed = True
        delete(h.controller)
        # Windows delivers focus loss before QWidget's deferred deletion, after
        # its QML/controller is gone. No controller signals may be emitted.
        canvas.focusOutEvent(QFocusEvent(QEvent.FocusOut))
        canvas.resizeEvent(QResizeEvent(QSize(320, 240), QSize(640, 480)))
        h._update_cursor.assert_not_called()
    finally:
        delete(h)


def test_background_preparation_leaves_gui_timer_running(host, monkeypatch):
    h, c = host
    entered, release = Event(), Event()
    threads, installed = [], []
    gui_thread = get_ident()
    def prepare(v):
        threads.append(get_ident())
        entered.set()
        assert release.wait(3)
        return prepare_volume_data(v)
    monkeypatch.setattr(h.backend, "preparation_request", lambda v: (prepare, (v,)))
    actual = h.backend.set_volume
    def install(v, p):
        installed.append(get_ident())
        actual(v, p)
    monkeypatch.setattr(h.backend, "set_volume", install)
    ticks=[]
    timer=QTimer(); timer.setInterval(10); timer.timeout.connect(lambda:ticks.append(True)); timer.start()
    try:
        h.sync_status()
        wait_until(entered.is_set)
        QTest.qWait(100)
        assert len(ticks) >= 4 and not installed
        assert h.stack.currentWidget() is h.status_page
        assert h.message.isHidden()
        wait_until(lambda: not h.message.isHidden())
        release.set()
        wait_until(lambda: h.backend.volume is c.volume)
        assert threads == [threads[0]] and threads[0] != gui_thread
        assert installed == [gui_thread]
        assert h.stack.currentWidget() is h.vtk_widget
        assert h.message.isHidden()
    finally:
        release.set(); timer.stop()


def test_late_preparation_cannot_replace_new_volume(host, monkeypatch):
    h, c = host
    old = c.volume
    entered, release, finished = Event(), Event(), Event()
    def prepare(v):
        if v is old:
            entered.set()
            assert release.wait(3)
        result=prepare_volume_data(v)
        if v is old: finished.set()
        return result
    monkeypatch.setattr(h.backend, "preparation_request", lambda v: (prepare, (v,)))
    try:
        h.sync_status()
        wait_until(entered.is_set)
        new=replace(old, modality_pixels=old.modality_pixels+10)
        c.volume=new
        h.sync_status()
        wait_until(lambda:h.backend.volume is new)
        release.set()
        wait_until(finished.is_set)
        QTest.qWait(30)
        assert h.backend.volume is new
        np.testing.assert_array_equal(h.backend._pixels, new.modality_pixels)
    finally:
        release.set()


def test_disposal_during_preparation_never_installs_late_result(host, monkeypatch):
    h,c=host
    entered,release,finished=Event(),Event(),Event()
    def prepare(v):
        entered.set()
        assert release.wait(3)
        result=prepare_volume_data(v)
        finished.set()
        return result
    monkeypatch.setattr(h.backend,"preparation_request",lambda v:(prepare,(v,)))
    installed=Mock()
    monkeypatch.setattr(h.backend,"set_volume",installed)
    try:
        h.sync_status();wait_until(entered.is_set)
        h.dispose()
        release.set();wait_until(finished.is_set);QTest.qWait(30)
        installed.assert_not_called()
    finally:release.set()


def test_expose_after_buffer_swap_does_not_loop_rendering(host, monkeypatch):
    h,_=host
    request=Mock();monkeypatch.setattr(h,"request_render",request)
    from PySide6.QtGui import QWindow
    surface=QWindow()
    exposed=[True]
    monkeypatch.setattr(surface,"isExposed",lambda:exposed[0])
    for _ in range(20):h.eventFilter(surface,QEvent(QEvent.Expose))
    assert request.call_count == 1
    exposed[0]=False;h.eventFilter(surface,QEvent(QEvent.Expose))
    exposed[0]=True;h.eventFilter(surface,QEvent(QEvent.Expose))
    assert request.call_count == 2


def test_close_cancels_volume_decode_and_reopen_does_not_wait_for_obsolete_slices(qt_app, paired_series, monkeypatch):
    catalog,ct,_=paired_series
    ws=WorkspaceController(catalog,DicomImageProvider())
    manager=VolumeManager(); service=RenderService(catalog,manager)
    ws.renderRequested.connect(service.submit);ws.renderCancelled.connect(service.cancel)
    service.rendered.connect(ws.handleRenderResult);service.failed.connect(ws.handleRenderFailure)
    entered,release=Event(),Event()
    reads=[]; failures=[];service.failed.connect(failures.append)
    actual=DicomLoader.read_frame
    def read(loader,*args,**kwargs):
        reads.append(args[0])
        if len(reads)==1:
            entered.set();assert release.wait(3)
        return actual(loader,*args,**kwargs)
    monkeypatch.setattr(DicomLoader,"read_frame",read)
    try:
        ws.createTab(ct.series_instance_uid,"first","3d");old=ws.activeViewport
        wait_until(entered.is_set)
        ws.closeTab(ws.activeTabId)
        ws.createTab(ct.series_instance_uid,"second","3d");new=ws.activeViewport
        release.set()
        wait_until(lambda:new.loadState=="ready")
        assert old._disposed and old.volume is None
        assert len(reads)==1+len(ct.instances)
        assert manager.get_volume(ct.series_instance_uid) is new.volume
        assert not failures
    finally:
        release.set();ws.shutdown();service.shutdown()


def test_cancelled_queued_requests_are_skipped_before_read(qt_app, paired_series, monkeypatch):
    catalog,_,pet=paired_series
    service=RenderService(catalog,VolumeManager())
    entered,release=Event(),Event();reads=[];results=[];errors=[]
    service.rendered.connect(results.append);service.failed.connect(errors.append)
    def render(r):
        reads.append(r.request_id)
        if r.request_id=="running":entered.set();assert release.wait(3)
        service._worker.render_finished.emit(replace(_pet_render_result(),response_id=r.request_id,viewport_id=r.viewport_id))
    monkeypatch.setattr(service._worker,"_handle_stack_request",render)
    request=StackRenderRequest(request_id="running",viewport_id="a",series_uid=pet.series_instance_uid,
                               slice_index=0,window=None,inverted=False)
    try:
        service.submit(request);wait_until(entered.is_set)
        service.submit(replace(request,request_id="queued",viewport_id="b"))
        service.submit(replace(request,request_id="pending"))
        service.cancel(["a","b"])
        service.submit(replace(request,request_id="fresh",viewport_id="c"))
        release.set();wait_until(lambda:len(results)==1)
        assert reads==["running","fresh"]
        assert results[0].response_id=="fresh" and not errors and not service._pending
    finally:release.set();service.shutdown()


def test_volume_cache_eviction_preserves_live_view_and_one_oversized_volume(volume):
    n=volume.modality_pixels.nbytes
    manager=VolumeManager(maximum_cache_bytes=2*n)
    a=replace(volume,series_uid="a",suv_pixels=volume.modality_pixels)
    b=replace(volume,series_uid="b",modality_pixels=volume.modality_pixels.copy())
    c=replace(volume,series_uid="c",modality_pixels=volume.modality_pixels.copy())
    manager._volumes_by_series_uid[("a",None)]=a
    manager._volumes_by_series_uid[("b",None)]=b
    assert manager.cache_bytes==2*n
    manager.get_volume("a")
    manager._volumes_by_series_uid[("c",None)]=c;manager._trim_cache()
    assert manager.get_volume("b") is None
    assert manager.get_volume("a") is a
    assert b.modality_pixels.size==volume.modality_pixels.size
    manager._maximum_cache_bytes=1;manager._trim_cache()
    assert len(manager._volumes_by_series_uid)==1


@pytest.mark.skipif(os.environ.get('VOXPLANE_NATIVE_QA') != '1',
                    reason='requires native desktop window')
def test_native_main_window_switches_during_preparation(sidebar_scene, monkeypatch):
    from voxplane.ui.volume_render_backend import VolumeRenderBackend
    window, app, records, warnings = sidebar_scene
    workspace = app.workspaceController
    entered, release = Event(), Event()
    actual = VolumeRenderBackend.preparation_request

    def request(backend, volume):
        function, args = actual(backend, volume)
        def prepare():
            entered.set()
            assert release.wait(4)
            return function(*args)
        return prepare, ()

    monkeypatch.setattr(VolumeRenderBackend, 'preparation_request', request)
    try:
        workspace.createTab(records[0].series_instance_uid, '3D loading', '3d')
        controller, tab_id = workspace.activeViewport, workspace.activeTabId
        wait_until(entered.is_set)
        host = controller._host
        assert not host.data_ready
        assert not app.exportController.canExportPng
        workspace.openManual('volume')
        wait_until(lambda: not host._active)
        release.set()
        workspace.activateTabId(tab_id)
        wait_until(lambda: host.data_ready and host.backend._initialized)
        state = controller.state
        # Exercise Loader destruction both before and after a QML timer fires.
        for delay in (1, 17, 1, 35):
            workspace.openManual('volume')
            QTest.qWait(delay)
            workspace.activateTabId(tab_id)
            QTest.qWait(delay)
        from test_tag_qml import find
        workspace.activeTab.toolController.activateTool("export")
        button = find(window, "exportPng")
        wait_until(lambda: controller.exportReady and button.isEnabled())
        assert controller._host is host and host.backend.volume is controller.volume
        assert controller.state == state
        assert not controller.snapshot_image().isNull()
        workspace.closeTab(tab_id)
        QTest.qWait(80)
        assert host._disposed and not host._active
        assert not warnings, warnings
    finally:
        release.set()


def test_frame_ready_requires_gpu_draw_and_resets_for_new_volume(host):
    h, c = host
    h.sync_status()
    wait_until(lambda: h.data_ready)
    h._timer.stop()
    assert not h.frame_ready
    h._render()
    assert h.frame_ready

    c.volume = replace(c.volume, modality_pixels=c.volume.modality_pixels.copy())
    assert not h.data_ready and not h.frame_ready
    h.sync_status()
    wait_until(lambda: h.data_ready)
    h._timer.stop()
    assert not h.frame_ready
    h._render()
    assert h.frame_ready


def test_volume_export_readiness_tracks_presentation_and_visibility(host, monkeypatch):
    h, c = host
    monkeypatch.setattr(c, "_host", h)
    notifications = []
    c.exportReadinessChanged.connect(lambda: notifications.append(c.exportReady))
    h.sync_status()
    wait_until(lambda: h.data_ready)
    h._timer.stop()
    assert not c.exportReady
    h._render()
    assert c.exportReady and notifications == [True]
    h.set_active(False)
    assert not c.exportReady and notifications == [True, False]


def test_windows_embedded_host_can_be_covered_by_its_own_render_surface(host, monkeypatch):
    from types import SimpleNamespace
    from voxplane.ui import volume_viewport_host

    h, c = host
    monkeypatch.setattr(volume_viewport_host, "sys", SimpleNamespace(platform="win32"))
    from PySide6.QtCore import QObject
    owner = QObject()
    owner.setProperty("presentationWindowVisible", True)
    monkeypatch.setattr(c, "_native_owner", owner)
    monkeypatch.setattr(h, "windowHandle", lambda: Mock(isExposed=lambda: False))
    h.sync_status()
    wait_until(lambda: h.data_ready)
    h._timer.stop()
    h._render()
    assert h.frame_ready and h.surface_ready()

    owner.setProperty("presentationWindowVisible", False)
    assert not h.surface_ready()
    h.request_render()
    h._timer.stop()
    h._render()
    assert h._dirty and h._surface_wait_started is None


def test_unexposed_native_child_defers_draw_and_recovers(host, monkeypatch):
    h, c = host
    child = Mock(isExposed=Mock(return_value=False))
    monkeypatch.setattr(h.vtk_widget, 'windowHandle', lambda: child)
    h.sync_status()
    wait_until(lambda: h.data_ready)
    h._render()
    assert h._dirty and h._timer.isActive() and not h.frame_ready
    h.backend.render.assert_not_called()
    child.isExposed.return_value = True
    h._render()
    assert h.frame_ready and not h._dirty


def test_native_child_timeout_is_actionable_error_not_empty_tab(host, monkeypatch):
    h, c = host
    h.sync_status()
    wait_until(lambda: h.data_ready)
    monkeypatch.setattr(h, 'surface_ready', lambda: False)
    h._surface_wait_started = 1.0
    monkeypatch.setattr('voxplane.ui.volume_viewport_host.monotonic', lambda: 17.0)
    h._render()
    assert c.loadState == 'error' and '3D' in c.errorMessage
    assert h.stack.currentWidget() is h.status_page
    assert not h.close_button.isHidden()
    assert not h.frame_ready


def test_minimized_surface_wait_does_not_report_failure(host, monkeypatch):
    h, c = host
    h.sync_status()
    wait_until(lambda: h.data_ready)
    monkeypatch.setattr(h, 'windowHandle', lambda: Mock(isExposed=lambda: False))
    h._surface_wait_started = 0
    h._render()
    assert c.loadState == 'ready' and h._dirty
    assert h._surface_wait_started is None


def test_3d_import_in_background_is_shared_and_survives_page_close(sidebar_scene, monkeypatch):
    from voxplane.ui import volume_runtime
    from voxplane.ui.controller.viewport.volume_viewport_controller import VolumeViewportController
    from test_tag_qml import descendants, click, find
    from PySide6.QtCore import QThread

    window, app, records, warnings = sidebar_scene
    started, release = Event(), Event()
    loads, attached = [], []

    def slow_load():
        loads.append(get_ident())
        started.set()
        assert release.wait(10)

    def attach(self):
        attached.append((self, QThread.currentThread()))

    monkeypatch.setattr(volume_runtime, "_load_modules", slow_load)
    runtime = volume_runtime.VolumeRuntime()
    monkeypatch.setattr(volume_runtime, "native_runtime", lambda: runtime)
    monkeypatch.setattr(VolumeViewportController, "ensureNativeView", attach)
    workspace = app.workspaceController
    uid = records[0].series_instance_uid
    try:
        # No library import on an empty workspace or for 2D.
        workspace.createTab(uid, "CT", "2d")
        wait_until(lambda: workspace.activeLoadState.status == "ready")
        assert not started.is_set()
        workspace.createTab(uid, "CT", "3d")
        old = workspace.activeViewport
        wait_until(started.is_set)
        wait_until(lambda: old.loadState == "ready")
        wait_until(lambda: any(c.objectName() == "volumeRuntimeLoading" and c.isVisible()
                               for c in descendants(window.contentItem())))
        panel = find(window, "volumeRuntimeLoading")
        wait_until(lambda: any(c.objectName() == "cancelWorkspaceLoad" and c.isVisible()
                               for c in descendants(panel)))
        assert not old.exportReady and not attached
        close = next(c for c in descendants(panel) if c.objectName() == "cancelWorkspaceLoad")
        click(window, close)
        wait_until(lambda: old._disposed and workspace.activeTabType == "2d")
        workspace.createTab(uid, "CT", "3d")
        current = workspace.activeViewport
        wait_until(lambda: current.loadState == "ready")
        assert not attached and len(loads) == 1 and loads[0] != get_ident()
        release.set()
        wait_until(lambda: len(attached) == 1)
        assert attached == [(current, app.thread())]
        assert not warnings, warnings
    finally:
        release.set()
        runtime.shutdown()


def test_3d_module_failure_preserves_error_and_allows_retry(sidebar_scene, monkeypatch):
    from voxplane.ui import volume_runtime
    from voxplane.ui.controller.viewport.volume_viewport_controller import VolumeViewportController

    window, app, records, warnings = sidebar_scene
    load = Mock(side_effect=[ImportError("missing backend"), None])
    monkeypatch.setattr(volume_runtime, "_load_modules", load)
    runtime = volume_runtime.VolumeRuntime()
    monkeypatch.setattr(volume_runtime, "native_runtime", lambda: runtime)
    attached = []
    monkeypatch.setattr(VolumeViewportController, "ensureNativeView", lambda self: attached.append(self))
    workspace = app.workspaceController
    try:
        workspace.createTab(records[0].series_instance_uid, "CT", "3d")
        view = workspace.activeViewport
        wait_until(lambda: view.loadState == "error")
        assert not attached and not view.exportReady and view.errorMessage
        assert load.call_count == 1
        workspace.closeTab(workspace.activeTabId)
        workspace.createTab(records[0].series_instance_uid, "CT", "3d")
        wait_until(lambda: len(attached) == 1)
        assert attached[0] is workspace.activeViewport and load.call_count == 2
        assert not warnings, warnings
    finally:
        runtime.shutdown()


def test_native_creation_exception_becomes_load_error(loaded_tab, monkeypatch):
    c = loaded_tab.activeViewport
    monkeypatch.setattr(c, 'ensureNativeView', Mock(side_effect=RuntimeError('context unavailable')))
    c.acquireNativeView(None)
    assert c.loadState == 'error' and 'context unavailable' in c.errorMessage


@pytest.mark.parametrize('platform', ['offscreen', 'minimal'])
def test_headless_3d_never_passes_a_synthetic_window_to_vtk(qt_app, loaded_tab, monkeypatch, platform):
    from PySide6.QtGui import QGuiApplication
    from voxplane.ui.volume_viewport_host import QVTKRenderWindowInteractor

    # Entering the real constructor with an offscreen WId can segfault in VTK.
    constructor = Mock(side_effect=AssertionError("Invalid native handle"))
    monkeypatch.setattr(QGuiApplication, 'platformName', lambda: platform)
    monkeypatch.setattr(QVTKRenderWindowInteractor, '__init__', constructor)
    c = loaded_tab.activeViewport
    c.acquireNativeView(loaded_tab)
    constructor.assert_not_called()
    assert c.loadState == 'error' and c.errorMessage
    assert c.nativeWindow is None and c._native_owner is None


def test_windows_paint_is_coalesced_and_swap_paint_does_not_loop(host, monkeypatch):
    h, c = host
    monkeypatch.setattr('voxplane.ui.volume_viewport_host.monotonic', lambda: 50.0)
    h._last_draw = 49.0
    h.native_paint()
    assert h._timer.isActive() and h._dirty
    h._timer.stop()
    h._dirty = False
    h._last_draw = 49.95
    h.native_paint()
    assert not h._timer.isActive() and not h._dirty


def test_four_d_preparation_preserves_last_frame_without_loading_flash(host, monkeypatch):
    from types import SimpleNamespace
    h, c = host
    h.sync_status()
    wait_until(lambda: h.data_ready)
    h._timer.stop()
    h._render()
    assert h.frame_ready
    entered, release = Event(), Event()
    def prepare(volume):
        entered.set()
        assert release.wait(3)
        return prepare_volume_data(volume)
    monkeypatch.setattr(h.backend, 'preparation_request', lambda v: (prepare, (v,)))
    c._layout_owner = SimpleNamespace(tab=SimpleNamespace(temporalPlayback=True))
    old = h.backend.volume
    c.volume = replace(c.volume, modality_pixels=c.volume.modality_pixels + 10)
    try:
        h.sync_status()
        wait_until(entered.is_set)
        assert not h.frame_ready
        assert h.backend.volume is old
        assert h.stack.currentWidget() is h.vtk_widget
        del c._layout_owner
        release.set()
        wait_until(lambda: h.data_ready)
        h._timer.stop()
        h._render()
        assert h.frame_ready and h.backend.volume is c.volume
    finally:
        release.set()
        if hasattr(c, '_layout_owner'):
            del c._layout_owner


@pytest.mark.parametrize("close", [True, False])
def test_initial_texture_probe_waits_for_active_surface_and_uses_current_input(host, monkeypatch, close):
    h, c = host
    monkeypatch.setattr(c, "_host", h)
    monkeypatch.setattr(h.backend, "_PROBE_MIN_BYTES", 1)
    probes = []
    probe_capacity = h.backend.probe_texture_capacity

    def probe(source):
        probes.append(source)
        assert h.backend.volume is None and not c.exportReady
        probe_capacity(source)

    monkeypatch.setattr(h.backend, "probe_texture_capacity", probe)
    monkeypatch.setattr(h.backend, "_initialize_graphics", lambda: setattr(h.backend, "_initialized", True))
    monkeypatch.setattr(h.backend, "_read_texture_limit", lambda: None)
    exposed = False
    monkeypatch.setattr(h, "surface_ready", lambda: exposed)
    h.sync_status()
    h._render()
    assert not probes and not h.frame_ready and h._prepare_task is None
    h.set_active(False)
    c.volume = replace(c.volume, modality_pixels=c.volume.modality_pixels.copy())
    exposed = True
    h.sync_status()
    h._render()
    assert not probes and h._prepare_task is None
    if close:
        h.dispose()
        h._render()
        assert not probes
        return
    h.set_active(True)
    h.sync_status()
    h._render()
    assert len(probes) == 1 and probes[0] is c.volume
    assert not h.frame_ready and not c.exportReady
    wait_until(lambda: h.data_ready)
    h._timer.stop()
    h._render()
    assert c.exportReady and h.frame_ready
    assert h.backend.volume is c.volume and len(probes) == 1


@pytest.mark.parametrize("failure", ["query", "second-layer", "no-capacity"])
def test_fusion_retries_capacity_on_same_host_before_preparing_new_snapshot(
        fusion_scene, headless_volume_interactor, monkeypatch, failure):
    from vtkmodules.vtkCommonCore import vtkOutputWindow
    from vtkmodules.util.numpy_support import vtk_to_numpy

    workspace, source, _, _ = fusion_scene
    source.openVolumeView()
    view = workspace.activeViewport
    # Distinct shapes require both proxy checks. An error on PET must not
    # leave behind the first layer's provisional capacity.
    pet = view.scene.pet_volume
    pet = replace(pet, geometry=replace(pet.geometry, columns=3),
                  modality_pixels=pet.modality_pixels[:, :, :3].copy())
    view.accept_snapshot(replace(view.scene, pet_volume=pet))
    view.ensureNativeView()
    h = view._host
    b = h.backend
    monkeypatch.setattr(h, "surface_ready", lambda: True)
    monkeypatch.setattr(b, "_PROBE_MIN_BYTES", 1)
    monkeypatch.setattr(b, "_initialize_graphics", Mock(side_effect=lambda: setattr(b, "_initialized", True)))
    monkeypatch.setattr(b, "render", Mock())
    monkeypatch.setattr(b, "preparation_request", Mock(wraps=b.preparation_request))
    output = vtkOutputWindow.GetInstance()
    failing = True

    def read_limit():
        if failing and failure == "query":
            return output.DisplayErrorText("capacity query failed")
        return 4

    def accepts(shape):
        if failing and failure == "no-capacity":
            return False
        if failing and shape == pet.modality_pixels.shape:
            output.DisplayErrorText("PET capacity failed")
            return True  # A reported error invalidates even a positive result.
        return max(shape) <= 3

    monkeypatch.setattr(b, "_read_texture_limit", Mock(side_effect=read_limit))
    monkeypatch.setattr(b, "_can_allocate_texture", accepts)
    h._active = True
    h.sync_status()
    for attempt in range(2):
        if attempt:
            view.retry()
        h._render()
        assert view.loadState == "error" and view.errorMessage
        if failure != "no-capacity":
            assert "capacity" in view.errorMessage
        assert not h.frame_ready and not view.exportReady
        b.preparation_request.assert_not_called()
        b.render.assert_not_called()
        assert b.texture_limit_for(pet) is None and b.texture_limit_for(view.volume) is None

    failing = False
    updated = replace(pet, modality_pixels=pet.modality_pixels + 10)
    source.snapshotCommitted.emit(replace(view.scene, pet_volume=updated))
    h._render()
    assert view._host is h and not view.exportReady
    assert b._read_texture_limit.call_count == 3
    b._initialize_graphics.assert_called_once()
    b.preparation_request.assert_called_once()
    wait_until(lambda: view.exportReady or view.loadState == "error")
    assert view.exportReady, view.errorMessage
    for port, grid in enumerate((view.volume, updated)):
        image = b.mapper.GetInputDataObject(port, 0)
        assert image.GetDimensions() == (3, 3, 3)
        scalars = vtk_to_numpy(image.GetPointData().GetScalars())
        np.testing.assert_array_equal(scalars[[0, -1]], grid.modality_pixels.ravel()[[0, -1]])


@pytest.fixture
def mask_host(host, monkeypatch):
    from voxplane.ui import volume_render_backend

    h, c = host
    monkeypatch.setattr(c, "_host", h)
    monkeypatch.setattr(volume_render_backend.VolumeRenderBackend, "_ASYNC_MASK_VOXELS", 1)
    h.sync_status()
    wait_until(lambda: h.data_ready)
    h._render()
    assert h.frame_ready and c.exportReady
    return h, c


@pytest.mark.parametrize("state", ["loading", "error"])
@pytest.mark.parametrize("drop_grid", [True, False])
def test_invalidating_volume_retires_capture_before_edit_notification(mask_host, state, drop_grid):
    host, view = mask_host
    notices = []
    view.editStateChanged.connect(lambda: notices.append((view.loadState, view.exportReady)))
    # Linked PET/CT and a visible MPR reference discard the grid before
    # notifying the host. A failed render can still have the original grid.
    if drop_grid:
        view.volume = None
    view._set_status(state, "render failed" if state == "error" else "")
    assert notices == [(state, False)]
    assert not host.frame_ready and not view.exportReady


def test_mask_worker_keeps_ui_free_and_only_enables_capture_after_draw(mask_host, monkeypatch):
    from voxplane.ui import volume_render_backend

    h, c = mask_host
    gui = get_ident()
    entered, release = Event(), Event()
    threads, bindings, ticks, notices = [], [], [], []
    prepare, install = volume_render_backend.prepare_edit_mask, h.backend.install_edit_mask

    def slow(*args):
        threads.append(get_ident())
        entered.set()
        assert get_ident() != gui and release.wait(5)
        return prepare(*args)

    def bind(*args):
        bindings.append(get_ident())
        assert not c.exportReady
        install(*args)

    monkeypatch.setattr(volume_render_backend, "prepare_edit_mask", slow)
    monkeypatch.setattr(h.backend, "install_edit_mask", bind)
    c.exportReadinessChanged.connect(lambda: notices.append(c.exportReady))
    mask = np.ones_like(c.volume.modality_pixels, dtype=bool)
    mask[:, 0] = False
    c.crop_mask = mask
    try:
        c._update_mask()
        assert c.editBusy and c.editMessage and not c.exportReady
        assert not h.frame_ready
        with pytest.raises(ValueError):
            c.snapshot_image()
        wait_until(entered.is_set)
        QTimer.singleShot(0, lambda: ticks.append(True))
        wait_until(lambda: bool(ticks))
        h._render()
        assert not bindings and not h.frame_ready
        release.set()
        wait_until(lambda: c.exportReady)
        assert not c.editBusy and not c.editMessage
        assert notices == [False, True] and bindings == [gui]
        assert len(threads) == 1 and threads[0] != gui
        assert h.backend._mask_source is mask
        assert h.backend.render.call_args.args[-1] is mask
        np.testing.assert_array_equal(h.backend._mask_pixels, np.uint8(255) * mask)
    finally:
        release.set()


@pytest.mark.parametrize("action", ["reset", "hide", "dispose", "replace", "reload"])
def test_cancelled_mask_cannot_install_after_source_change(mask_host, monkeypatch, action):
    from voxplane.ui import volume_render_backend

    h, c = mask_host
    entered, release, exited = Event(), Event(), Event()
    initial = np.zeros_like(c.volume.modality_pixels, dtype=bool)
    replacement = ~initial
    prepare = volume_render_backend.prepare_edit_mask
    install = Mock(wraps=h.backend.install_edit_mask)
    gui = get_ident()

    def slow(mask, *args):
        result = prepare(mask, *args)
        if mask is initial:
            entered.set()
            assert get_ident() != gui and release.wait(5)
            exited.set()
        return result

    monkeypatch.setattr(volume_render_backend, "prepare_edit_mask", slow)
    monkeypatch.setattr(h.backend, "install_edit_mask", install)
    try:
        c.crop_mask = initial
        c._update_mask()
        assert c.editBusy and not c.exportReady
        wait_until(entered.is_set)
        if action == "dispose":
            h.dispose()
        elif action == "hide":
            h.set_active(False)
        elif action == "replace":
            c.crop_mask = replacement
            c._update_mask()
        elif action == "reload":
            c.volume = replace(c.volume, modality_pixels=c.volume.modality_pixels.copy())
            h.sync_status()
            c.resetCrop()
        else:
            c.resetCrop()
        if action != "replace":
            assert not c.editBusy
        release.set()
        wait_until(exited.is_set)
        QTest.qWait(35)
        assert all(call.args[0] is not initial for call in install.call_args_list)
        if action == "dispose":
            assert not c.exportReady
            return
        if action == "hide":
            assert not c.exportReady
            h._active = True
            h.request_render()
        wait_until(lambda: c.exportReady)
        if action == "replace":
            assert h.backend._mask_source is replacement
        elif action == "hide":
            assert h.backend._mask_source is initial
        else:
            assert h.backend._mask_source is None
    finally:
        release.set()


def test_failed_mask_worker_does_not_export_old_frame_and_allows_retry(mask_host, monkeypatch):
    from voxplane.ui import volume_render_backend

    h, c = mask_host
    with monkeypatch.context() as blocked:
        blocked.setattr(volume_render_backend, "prepare_edit_mask", Mock(side_effect=MemoryError("mask")))
        c.crop_mask = np.zeros_like(c.volume.modality_pixels, dtype=bool)
        c._update_mask()
        assert not c.exportReady
        wait_until(lambda: c.loadState == "error")
        assert not c.editBusy and not h.frame_ready and not c.exportReady
        assert c.errorMessage and h.backend._mask_source is None
    c._set_status("ready")
    assert not c.exportReady
    wait_until(lambda: c.exportReady)
    assert h.backend._mask_source is c.crop_mask


def test_crop_calculation_itself_disables_capture_until_complete(mask_host):
    h, c = mask_host
    entered, release = Event(), Event()
    notices = []
    c.exportReadinessChanged.connect(lambda: notices.append(c.exportReady))
    mask = np.ones_like(c.volume.modality_pixels, dtype=bool)

    def crop():
        entered.set()
        assert release.wait(5)
        return mask

    try:
        c._start_edit("crop", crop)
        wait_until(entered.is_set)
        assert not c.exportReady and c.editBusy
        release.set()
        wait_until(lambda: c.exportReady)
        assert notices == [False, True] and h.backend._mask_source is mask
    finally:
        release.set()


@pytest.mark.parametrize("directions", [False, True])
def test_capture_rejects_deferred_draw_before_reading_old_buffer(mask_host, monkeypatch, directions):
    from vtkmodules import vtkRenderingCore

    h, c = mask_host
    captured = Mock(side_effect=AssertionError("read previous frame"))
    monkeypatch.setattr(vtkRenderingCore, "vtkWindowToImageFilter", captured)
    marker = Mock()
    marker.GetEnabled.return_value = True
    monkeypatch.setattr(h.backend, "marker", marker)
    h.backend.render.return_value = False
    with pytest.raises(ValueError):
        c.snapshot_image(directions=directions)
    captured.assert_not_called()
    if not directions:
        marker.SetEnabled.assert_called_with(True)
    assert not h.frame_ready and not c.exportReady
    h.backend.render.return_value = True
    wait_until(lambda: c.exportReady)
