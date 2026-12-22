"""Timing from a local drop to a verified Qt or VTK frame, one fresh process per route.

This probe accepts synthetic data only. See benchmark_study.py for the driver.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, sleep


def report_worker_pid():
    """Identify the interpreter doing the work, even behind a venv launcher."""
    if dest := os.environ.pop("VOXPLANE_BENCHMARK_PID_FILE", None):
        with open(dest, "x", encoding="ascii") as stream:
            print(os.getpid(), file=stream)


def preload_test_graphics():
    """Use the same explicit Windows CI OpenGL runtime as the Qt regression tests."""
    if sys.platform != "win32" or not (folder := os.environ.get("VOXPLANE_TEST_OPENGL_DIR")):
        return None
    import ctypes

    directory = Path(folder).resolve(strict=True)
    return os.add_dll_directory(str(directory)), ctypes.WinDLL(str(directory / "opengl32.dll"))


@contextmanager
def observe_preparation(store):
    """Time path expansion and archive extraction in the worker that performs them."""
    samples = []
    original = store.prepare
    previous = vars(store).get("prepare")

    def timed(*args, **kwargs):
        started = perf_counter()
        files = original(*args, **kwargs)
        samples.append((started, perf_counter()))
        return files

    store.prepare = timed
    try:
        yield samples
    finally:
        if previous is None:
            del store.prepare
        else:
            store.prepare = previous


def source_kind(path):
    if path.is_dir():
        return "folder"
    return "zip" if path.suffix.lower() == ".zip" else "dicom"


def observe_route(window):
    """Keep manual input out of a timed run and fail fast if the route changes."""
    from PySide6.QtCore import QObject, QEvent

    inputs = {
        QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick,
        QEvent.Wheel, QEvent.TouchBegin, QEvent.TouchEnd, QEvent.TouchUpdate,
        QEvent.KeyPress, QEvent.KeyRelease, QEvent.ShortcutOverride,
        QEvent.NativeGesture, QEvent.DragEnter, QEvent.Drop,
    }

    class RouteObserver(QObject):
        def __init__(self):
            super().__init__(window)
            self.planned = []
            self.requested = []
            self.blocked = 0

        def eventFilter(self, receiver, event):
            if event.type() not in inputs:
                return False
            self.blocked += 1
            event.accept()
            return True

        def expect(self, view):
            self.planned.append(view)

        def created(self, _uid, view):
            self.requested.append(view)

        def verify(self, active):
            if self.planned != self.requested or (active and active != self.planned[-1]):
                raise RuntimeError(
                    f"Unexpected view. Planned {self.planned}, requested {self.requested}, "
                    f"active {active}, ignored input count {self.blocked}"
                )

    observer = RouteObserver()
    window.installEventFilter(observer)
    return observer


def wait(condition, seconds=180):
    from PySide6.QtWidgets import QApplication
    deadline = perf_counter() + seconds
    while not condition():
        if perf_counter() > deadline:
            raise TimeoutError(condition)
        QApplication.processEvents()
        sleep(.0005)


def visible(item, name):
    if not item.isVisible():
        return None
    if item.objectName() == name:
        return item
    for child in item.childItems():
        found = visible(child, name)
        if found is not None:
            return found
    return None


def check_plane(image, canvas):
    from PySide6.QtCore import QPointF
    item = visible(canvas, "scalarDisplayShader")
    if item is None:
        item = visible(canvas, "scalarDisplayFallback")
    assert item and item.width() > 0 and item.height() > 0
    # The central block of the phantom is 112 on every plane. Avoid the crosshairs.
    levels = []
    for row, column in ((.41, .41), (.59, .59)):
        point = item.mapToScene(QPointF(item.width() * column, item.height() * row))
        point = (point * image.devicePixelRatio()).toPoint()
        assert image.rect().contains(point), point
        levels.extend(image.pixelColor(point).getRgb()[:3])
    assert all(abs(n - 112) <= 2 for n in levels), levels
    return levels


def check_mpr_grid(plane, count, shape, row_mm, column_mm, *, limit=4096):
    from math import isclose
    # Require the build's declared sampling limit as well as both physical ends.
    native_rows = 512 if plane == "axial" else count
    assert shape == (min(native_rows, limit), 512), (plane, count, shape)
    rows, columns = shape
    assert isclose((rows - 1) * row_mm, (native_rows - 1) * .75, abs_tol=1e-5), (shape, row_mm)
    assert isclose((columns - 1) * column_mm, 511 * .75, abs_tol=1e-5), (shape, column_mm)
    return dict(rows=rows, columns=columns, row_mm=row_mm, column_mm=column_mm)


def vtk_pixels(view, count):
    import numpy as np
    from PySide6.QtGui import QImage
    from vtkmodules.vtkRenderingCore import vtkWindowToImageFilter
    from vtkmodules.util.numpy_support import vtk_to_numpy
    host = view._host
    assert host.isVisible() and host.vtk_widget.isVisible() and host.surface_ready()
    assert view.volume is host.backend.volume
    backend = host.backend
    limit = (backend.texture_limit_for(view.volume) if hasattr(backend, "texture_limit_for")
             else backend._texture_limit)
    if backend._texture_limit is not None:
        assert 2 <= limit <= backend._texture_limit
        if limit < min(max(512, count), backend._texture_limit):
            # Validate the effective cap independently of the cache. An
            # arbitrary smaller preview is not a successful capacity check.
            assert backend._can_allocate_texture(tuple(min(n, limit) for n in (count, 512, 512)))
            assert not backend._can_allocate_texture(tuple(min(n, limit+1) for n in (count, 512, 512)))
    expected = tuple(min(n, limit) if limit else n for n in (512, 512, count))
    assert backend._image.GetDimensions() == expected
    assert backend._pixels.shape == expected[::-1]
    if expected != (512, 512, count):
        assert backend._preview_grids and backend._preview_overlay.actor.GetVisibility()
        # Read through the displayed lattice and its patient-space transform.
        steps = backend._image.GetSpacing()
        matrix = backend.actor.GetMatrix()
        for corner, source in ((np.zeros(3), np.zeros(3)),
                               (np.subtract(expected, 1), np.array([count-1, 511, 511]))):
            np.testing.assert_allclose(
                matrix.MultiplyPoint((*np.multiply(corner, steps), 1)),
                view.volume.geometry.voxel_to_patient @ [*source, 1], atol=1e-6,
            )
    else:
        assert not backend._preview_grids
    data = view.volume.modality_pixels
    assert data.shape == (count, 512, 512)
    assert np.all(data[:, 256, 256] == 112)
    # Read the completed frame without triggering the next render.
    capture = vtkWindowToImageFilter()
    capture.SetInput(host.backend.window)
    capture.SetInputBufferTypeToRGB()
    capture.ShouldRerenderOff()
    capture.ReadFrontBufferOn()
    capture.Update()
    image = capture.GetOutput()
    width, height, _ = image.GetDimensions()
    assert min(width, height) > 40
    rgb = vtk_to_numpy(image.GetPointData().GetScalars()).reshape(height, width, 3)
    pixels = np.ascontiguousarray(rgb[::-1])
    center = pixels[height//5:-height//5, width//5:-width//5]
    assert np.ptp(center) > 40 and np.mean(center.max(axis=2) > 30) > .01, (width, height, center.max())
    return QImage(pixels.data, width, height, pixels.strides[0], QImage.Format_RGB888).copy()


def verify_reference(root):
    from importlib.util import find_spec

    for name in ("voxplane", "isotome_core", "isotome_ai", "isotome_pacs"):
        folder = root / "voxplane" if name == "voxplane" else root / "isotome" / "packages" / name.replace("_", "-")
        origin = find_spec(name)
        if not origin or not origin.origin or not Path(origin.origin).resolve().is_relative_to(folder / "src"):
            raise RuntimeError(f"Reference process loaded the wrong {name}")


def run(root, source, count, route, shots, *, measure=None, reference=None):
    report_worker_pid()
    _test_graphics = preload_test_graphics()  # retain both handles for the entire run
    if reference is not None:
        verify_reference(reference)
    from importlib.resources import files
    from PySide6 import __version__ as qt_version
    from PySide6.QtCore import QUrl, QTimer, Qt
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtWidgets import QApplication
    from shiboken6 import delete
    from voxplane.ui.app_controller import AppController
    from voxplane.ui.dicom_image_provider import DicomImageProvider
    from voxplane.ui.svg_icon_provider import SvgIconProvider

    if sys.platform == "darwin" and os.environ.get("VOXPLANE_TEST_SCREEN"):
        QApplication.setAttribute(Qt.AA_PluginApplication)
    app = QApplication([])
    assert app.platformName() not in ("offscreen", "minimal")
    provider = DicomImageProvider()
    controller = AppController(provider, settings_path=root / "settings.json",
                               pacs_config_path=root / "pacs.json", pacs_import_root=root / "imports")
    controller.settingsController.setValue("updates", "enabled", False)
    manager = controller._volume_manager
    panel, workspace = controller.panelController, controller.workspaceController
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
    engine.addImageProvider("navigation", SvgIconProvider())
    engine.addImageProvider("dicom", provider)
    engine.rootContext().setContextProperty("appController", controller)
    controller.render_service.prepare_decoder()
    window = None
    timer = QTimer()
    timer.setTimerType(Qt.PreciseTimer)
    timer.setInterval(10)
    ticks = []
    timer.timeout.connect(lambda: ticks.append(perf_counter()))

    def start():
        ticks.clear()
        ticks.append(perf_counter())
        timer.start()
        return ticks[0]

    def stop(when):
        timer.stop()
        samples = [t for t in ticks if t < when] + [when]
        return round(1000 * max(b-a for a, b in zip(samples, samples[1:])), 3)

    def ms(seconds):
        return round(seconds * 1000, 3)

    try:
        target = os.environ.get("VOXPLANE_TEST_SCREEN")
        screen = next((s for s in app.screens() if s.name() == target), app.primaryScreen())
        area = screen.availableGeometry()
        width, height = min(1440, area.width()), min(900, area.height())
        center = area.center()
        engine.setInitialProperties(dict(x=center.x()-width//2, y=center.y()-height//2,
                                         width=width, height=height))
        engine.load(QUrl.fromLocalFile(str(files("voxplane").joinpath("qml/Main.qml"))))
        assert engine.rootObjects(), warnings
        window = engine.rootObjects()[0]
        if target and not area.contains(window.frameGeometry().center()):
            window.setScreen(screen)
            window.setFramePosition(center - (window.frameGeometry().center() - window.frameGeometry().topLeft()))
        guard = observe_route(window)
        panel.tabCreateRequested.connect(guard.created)
        window.resize(width, height)
        frames = []
        window.frameSwapped.connect(lambda: frames.append(perf_counter()))

        def frame():
            index = len(frames)
            window.update()
            wait(lambda: len(frames) > index)
            return frames[index]

        until = frame() + .40
        wait(lambda: perf_counter() >= until)
        if not window.isExposed():
            wait(window.isExposed, 5)
        assert app.screenAt(window.geometry().center()) == screen, (window.frameGeometry(), area)
        assert not workspace.tabs and manager.cache_bytes == 0
        result = dict(platform=app.platformName(), qt=qt_version, size=[window.width(), window.height()],
                      graphics_api=window.rendererInterface().graphicsApi().name,
                      dpr=window.devicePixelRatio(), route=route, slices=count,
                      source=source_kind(source))
        if route == "live":
            from benchmark_live_ct import measure as measure_live
            result.update(measure_live(controller, window, guard, frame, source, count))
            assert not warnings, warnings[:3]
            return result
        listed = []
        def mark_listed():
            if not listed and panel.seriesItems:
                listed.append(perf_counter())
        panel.seriesItemsChanged.connect(mark_listed)
        with observe_preparation(panel._import_store) as samples:
            dropped = start()
            assert panel.importUrls([QUrl.fromLocalFile(str(source))])
            wait(lambda: not panel.scanning)
            scanned = perf_counter()
        result["scan_gap_ms"] = stop(scanned)
        assert panel.activeSeriesUid and not panel.importError, panel.statusMessage
        uid = panel.activeSeriesUid
        if measure is None:
            assert len(controller._series_catalog.get_series(uid).instances) == count
        assert listed and dropped <= listed[0] <= scanned
        result.update(import_ms=ms(scanned-dropped), list_ms=ms(listed[0]-dropped))
        (before, after), = samples
        assert dropped <= before <= after <= scanned
        result.update(prepare_ms=ms(after-before), pre_scan_ms=ms(before-dropped),
                      catalogue_ms=ms(scanned-after))
        if measure is not None:
            result.update(measure(controller, window, guard, frame, frames, dropped))
            assert window.isExposed() and app.screenAt(window.geometry().center()) == screen
            assert not warnings, warnings[:3]
            result["ignored_inputs"] = guard.blocked
            return result
        result["steps"] = []
        volume = None
        for kind in route.split("-"):
            guard.expect(kind)
            cache = int(manager.cache_bytes)
            started = start()
            panel.openSeriesView(uid, kind)

            def ready():
                guard.verify(workspace.activeTabType)
                if workspace.activeTabType == kind and workspace.activeViewport is not None:
                    if workspace.activeViewport.loadState == "error":
                        raise RuntimeError(workspace.activeViewport.errorMessage)
                if workspace.activeTabType != kind or not workspace.activeLoadState:
                    return False
                if workspace.activeLoadState.status == "error":
                    raise RuntimeError(workspace.activeLoadState.errorMessage)
                if workspace.activeLoadState.status != "ready":
                    return False
                if kind == "3d":
                    return workspace.activeViewport.exportReady
                return all(v.loadState == "ready" and not v.render_pending
                           for v in workspace.activeTab.viewports_by_id.values())

            wait(ready)
            if kind == "3d":
                finished = perf_counter()
            else:
                finished = frame()
            step = dict(view=kind, ms=ms(finished-started), gap_ms=stop(finished),
                        cache_before_bytes=cache, cache_after_bytes=int(manager.cache_bytes))
            if not result["steps"]:
                step["from_drop_ms"] = ms(finished-dropped)
            view = workspace.activeViewport
            if kind == "3d":
                image = vtk_pixels(view, count)
                backend = view._host.backend
                step["mapper"] = backend.mapper.GetClassName()
                step["texture"] = backend._image.GetDimensions()
                step["device_limit"] = backend._texture_limit
                if hasattr(backend, "texture_limit_for"):
                    step["confirmed_edge"] = backend.texture_limit_for(view.volume)
                step["preview"] = bool(backend._preview_grids)
            else:
                image = window.grabWindow()
                if kind == "2d":
                    assert view.sliceCount == count and view.sliceIndex == view._frame_meta.slice_index == 0
                    assert view._modality_pixel[256, 256] == 112 and view._modality_pixel[0, 0] == 0
                    slider = visible(window.contentItem(), "sliceControl")
                    if count == 1:
                        assert slider is None
                    else:
                        assert slider and int(slider.property("value")) == 1
                    step["pixels"] = check_plane(image, window.contentItem())
                else:
                    planes = list(workspace.activeTab.viewports_by_id.values())
                    assert len(planes) == 3 and {v.viewportType for v in planes} == {"axial","sagittal","coronal"}
                    step["pixels"] = {}
                    step["grid"] = {}
                    for v in planes:
                        canvas = visible(window.contentItem(), "imageViewport-" + v.viewportId)
                        assert canvas is not None
                        height, width = v._modality_pixel.shape
                        spacing = v._frame_meta.geometry.pixel_spacing
                        from importlib.util import find_spec
                        # Earlier releases used the kernel's 1024 default.
                        limit = 4096 if find_spec("voxplane.core.mpr_sampling") else 1024
                        step["grid"][v.viewportType] = check_mpr_grid(
                            v.viewportType, count, (height, width), spacing.row, spacing.column, limit=limit
                        )
                        assert v._modality_pixel[height//2, width//2] == 112
                        step["pixels"][v.viewportType] = check_plane(image, canvas)
            if kind in ("mpr", "3d"):
                current = manager.get_volume(uid)
                assert current is not None and (volume is None or volume is current)
                assert current.modality_pixels.shape == (count, 512, 512)
                step["unit"] = current.pixel_value_meta.unit
                step["reused_volume"] = volume is current
                volume = current
            else:
                step["unit"] = view._frame_meta.pixel_value_meta.unit
            assert window.isExposed() and app.screenAt(window.geometry().center()) == screen
            step["image_px"] = [image.width(), image.height()]
            if shots:
                assert image.save(str(shots / (kind+".png")))
            result["steps"].append(step)
        guard.verify(workspace.activeTabType)
        result["ignored_inputs"] = guard.blocked
        result["observed_views"] = guard.requested
        assert not warnings, warnings[:3]
        return result
    finally:
        timer.stop()
        if window is not None:
            window.hide()
        controller.shutdown()
        delete(engine)
        delete(controller)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Pixel checks require assertions")
    with TemporaryDirectory(prefix="vox-study-") as profile:
        source, count, route, shots, *extra = sys.argv[1:]
        reference = Path(extra[0]).resolve() if extra else None
        print(json.dumps(run(Path(profile), Path(source), int(count), route, Path(shots) if shots else None,
                             reference=reference)), flush=True)
