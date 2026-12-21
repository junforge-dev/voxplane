"""End-to-end synthetic stack benchmark with actual Qt Quick frames.

QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software \
  .venv/bin/python tests/manual/benchmark_reader.py build/reader.json

Each sample starts an empty workspace and opens the only series immediately
after the import finishes. The clock starts at the drop handler (no file
chooser) and stops at a verified Qt frame. No human reaction time, QML
startup, physical screen latency or filesystem cold start is included.
"""
import argparse
import gc
from importlib.resources import files
import json
from pathlib import Path
import platform
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter, sleep
import zipfile

import numpy as np
import psutil
import pydicom
from PySide6 import __version__ as qt_version
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtWidgets import QApplication
from shiboken6 import delete

from benchmark_volume_assembly import generate_case
from voxplane.ui.app_controller import AppController
from voxplane.ui.dicom_image_provider import DicomImageProvider
from voxplane.ui.svg_icon_provider import SvgIconProvider


def value(index):
    # The center of each frame is flat, with different grayscale even after
    # windowing. A corner encodes an absolute index, including on long stacks.
    return 28 + (index * 53) % 196


def prepare(folder, count, size, kind):
    paths = generate_case(folder, "ct", count, size)
    marker = folder.parent / (folder.name + ".ready")
    if not marker.exists():
        for index, path in enumerate(paths):
            ds = pydicom.dcmread(path)
            ds.RescaleSlope, ds.RescaleIntercept = 1, 0
            ds.WindowCenter, ds.WindowWidth = 128, 256
            plane = ds.pixel_array.copy()
            plane[size//4:3*size//4, size//4:3*size//4] = value(index)
            plane[0, 0] = index
            ds.PixelData = plane.tobytes()
            if kind == "rle":
                ds.compress(pydicom.uid.RLELossless, generate_instance_uid=False)
            ds.save_as(path, enforce_file_format=True)
        marker.touch()
    if kind == "zip":
        archive = folder.with_suffix(".zip")
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as target:
            for path in paths:
                target.write(path, path.name)
        return archive
    return folder


def wait(condition, seconds=20):
    deadline = perf_counter() + seconds
    while not condition():
        if perf_counter() > deadline:
            raise TimeoutError(condition)
        QApplication.processEvents()
        sleep(.0005)


def find_item(item, name):
    if item.objectName() == name:
        return item
    for child in item.childItems():
        found = find_item(child, name)
        if found is not None:
            return found
    return None


def sample(root, source, count, rounds, screenshot, *, mpr=False):
    provider = DicomImageProvider()
    controller = AppController(provider, settings_path=root / "settings.json",
                               pacs_config_path=root / "pacs.json", pacs_import_root=root / "imports")
    panel, workspace = controller.panelController, controller.workspaceController
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
    engine.addImageProvider("navigation", SvgIconProvider())
    engine.addImageProvider("dicom", provider)
    engine.rootContext().setContextProperty("appController", controller)
    engine.load(QUrl.fromLocalFile(str(files("voxplane").joinpath("qml/Main.qml"))))
    assert engine.rootObjects(), warnings
    window = engine.rootObjects()[0]
    window.resize(1280, 800)
    frames = []
    window.frameSwapped.connect(lambda: frames.append(perf_counter()))
    window.update()
    wait(lambda: frames)
    seen = []
    panel.seriesItemsChanged.connect(lambda: seen.append(perf_counter()))

    def presented(index, *, opening=False, save=False):
        def accepted():
            view = workspace.activeViewport
            return (view is not None and view.loadState == "ready" and not view.render_pending
                    and view._frame_meta.slice_index == index and view.sliceIndex == index)

        wait(accepted)
        view = workspace.activeViewport
        assert view.sliceCount == count
        assert view._modality_pixel[0, 0] == index
        assert view._modality_pixel[count_row, count_row] == value(index)
        if opening:
            wait(lambda: find_item(window.contentItem(), "sliceControl") is not None)
        before = len(frames)
        window.update()
        wait(lambda: len(frames) > before)
        frame_time = frames[before]
        shader = find_item(window.contentItem(), "scalarDisplayShader")
        slider = find_item(window.contentItem(), "sliceControl")
        assert slider.isVisible() and int(slider.property("value")) == index + 1
        middle = shader.mapToScene(QPointF(shader.width() * .5, shader.height() * .5))
        image = window.grabWindow()
        if save:
            assert image.save(str(screenshot))
        color = image.pixelColor((middle * image.devicePixelRatio()).toPoint())
        assert max(abs(v - value(index)) for v in color.getRgb()[:3]) <= 2, (index, color, middle)
        return frame_time

    try:
        started = perf_counter()
        assert panel.importUrls([QUrl.fromLocalFile(str(source))])
        wait(lambda: not panel.scanning, 180)
        scanned = perf_counter()
        assert panel.activeSeriesUid and not panel.importError, panel.statusMessage
        uid = panel.activeSeriesUid
        count_row = controller._series_catalog.get_series(uid).rows // 2
        panel.openSeriesView(uid, "2d")
        first = presented(0, opening=True, save=True)
        view = workspace.activeViewport

        def check_readout(index):
            # A native hover can replace the synthetic pointer while Qt is
            # processing frames. Check what is actually under that pointer.
            info = view.cursorController.cursorInfo
            if info["inside"]:
                col, row = int(info["x"]), int(info["y"])
                assert float(info["value"]) == view._modality_pixel[row, col], (index, info)
            # Also verify the independent known marker, and leave a stationary
            # pointer for the next slice to resample.
            view.updateCursorPosition(1, 1, count_row, count_row, count_row, count_row, True, 0, 0)
            assert float(view.cursorController.cursorInfo["value"]) == value(index)

        check_readout(0)
        first_pass, times = [], []
        for cycle in range(4):
            for index in [*range(1, 9), *range(7, -1, -1)]:
                tick = perf_counter()
                view.handleWheel(-120 if index > view.sliceIndex else 120, 0, 0, 0, 0)
                ended = presented(index)
                check_readout(index)
                (times if cycle else first_pass).append((ended - tick) * 1000)
        tick = perf_counter()
        for index in [*range(1, 10), count - 1, *range(9, 2, -1)]:
            view.setSliceIndex(index)
        reversed_ms = (presented(3) - tick) * 1000
        check_readout(3)
        del view
        rss = []
        process = psutil.Process()
        for run in range(rounds):
            workspace.closeTab(workspace.activeTabId)
            wait(lambda: not controller.render_service._active and workspace.activeViewport is None)
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            QApplication.processEvents()
            gc.collect()
            rss.append(round(process.memory_info().rss / 2**20, 2))
            panel.openSeriesView(uid, "2d")
            presented(workspace.activeViewport.sliceIndex if workspace.activeViewport.sliceIndex >= 0 else 0,
                      opening=True)
        extra = {}
        if mpr:
            # Use a series already listed in the application, but with no
            # previous 3D assembly. Check all three planes in one Qt frame.
            started_mpr = perf_counter()
            panel.openSeriesView(uid, "mpr")
            wait(lambda: workspace.activeTabType == "mpr" and workspace.activeLoadState.status == "ready", 120)
            views = list(workspace.activeTab.viewports_by_id.values())
            assert {v.viewportType for v in views} == {"axial", "sagittal", "coronal"}
            assert all(v.loadState == "ready" and not v.render_pending for v in views)
            names = ["imageViewport-" + v.viewportId for v in views]
            wait(lambda: all(find_item(window.contentItem(), key) for key in names))
            before = len(frames)
            window.update()
            wait(lambda: len(frames) > before)
            extra["mpr_ms"] = (frames[before] - started_mpr) * 1000
            image = window.grabWindow()
            assert image.save(str(screenshot.with_name(screenshot.stem + "-mpr.png")))
            for view, name in zip(views, names):
                canvas = find_item(window.contentItem(), name)
                shader = find_item(canvas, "scalarDisplayShader")
                array = view._modality_pixel
                height, width = array.shape
                assert canvas.isVisible() and shader.width() > 0
                # Sample beside the crosshair to avoid its colored lines.
                def red(y):
                    point = shader.mapToScene(QPointF(shader.width() * .60, shader.height() * y))
                    return image.pixelColor((point * image.devicePixelRatio()).toPoint()).red()

                if view.viewportType == "axial":
                    center = (value(count//2) + value((count-1)//2)) / 2
                    assert array[height//2, width//2] == center and abs(red(.60) - center) <= 2
                else:
                    assert height == count
                    np.testing.assert_array_equal(array[:, width//2], [value(z) for z in reversed(range(count))])
                    # The vertical marker stripes must actually be visible,
                    # allowing for resampling to desktop or high-DPI pixels.
                    levels = [red(y) for y in np.linspace(.2, .8, 41)]
                    assert max(levels) - min(levels) > 30
        assert not warnings, warnings[:3]
        return dict(**extra, first_list_ms=(seen[0] - started) * 1000, import_ms=(scanned - started) * 1000,
                    open_ms=(first - scanned) * 1000, first_image_ms=(first - started) * 1000,
                    wheel_p95_ms=float(np.percentile(times, 95)), wheel_samples=len(times),
                    wheel_first_ms=first_pass[0], wheel_max_ms=max(times),
                    wheel_over_250=sum(t > 250 for t in times),
                    wheel_timings={"first_pass_ms": first_pass, "warm_ms": times},
                    burst_ms=reversed_ms, rss_mib=rss,
                    rss_growth_pct=(median(rss[-5:]) / median(rss[5:10]) - 1) * 100 if rounds >= 15 else None)
    finally:
        window.hide()
        controller.shutdown()
        delete(window)
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        delete(engine)
        delete(controller)
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--slices", type=int, default=1000)
    parser.add_argument("--size", type=int, default=512)
    parser.add_argument("--rounds", type=int, default=30)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--kind", choices=("ct", "rle", "zip"), default="ct")
    parser.add_argument("--mpr", action="store_true", help="Time opening all three CT planes after 2D")
    args = parser.parse_args()
    if not (12 <= args.slices <= 65535 and args.size >= 32 and args.rounds >= 0 and args.runs >= 1):
        parser.error("Use 12–65535 slices, at least 32 pixels, nonnegative rounds and at least one run")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    folder = Path("build/reader-synthetic").resolve() / f"{args.kind}-{args.slices}-{args.size}"
    source = prepare(folder, args.slices, args.size, args.kind)
    runs = []
    for i in range(args.runs):
        with TemporaryDirectory() as root:
            runs.append(sample(Path(root), source, args.slices, args.rounds if not i else 0,
                               args.output.with_suffix(".png"), mpr=args.mpr))
        print(runs[-1], flush=True)
    result = dict(platform=platform.platform(), python=platform.python_version(), qt=qt_version,
                  plugin=app.platformName(), kind=args.kind, slices=args.slices, size=args.size,
                  runs=runs, medians={k: median(r[k] for r in runs) for k in runs[0] if k.endswith("_ms")})
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(result["medians"])


if __name__ == "__main__":
    main()
