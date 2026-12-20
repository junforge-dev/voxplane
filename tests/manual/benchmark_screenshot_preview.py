"""Measure an anonymous preview with a fixed raster in a fresh process.

QT_QPA_PLATFORM=offscreen python tests/manual/benchmark_screenshot_preview.py png 4096

Includes sanitization, scaling, encoding and QML image loading. Excludes the
viewport grab, GPU presentation, file dialog and disk write. Use identical
Qt versions and compare the encoded file hashes across builds.
"""
import argparse
from hashlib import sha256
import inspect
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, sleep
from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import QObject, QTimer, Qt, QUrl
from PySide6.QtGui import QImage
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtWidgets import QApplication
from shiboken6 import delete

from voxplane.settings.screenshot_presets import validate_options
from voxplane.ui.controller.export_controller import ExportController
from voxplane.ui.dicom_image_provider import DicomImageProvider


def sample():
    y, x = np.ogrid[:768, :1024]
    r = ((x - 512) / 410) ** 2 + ((y - 384) / 341) ** 2
    noise = np.random.default_rng(93761).integers(-28, 29, size=r.shape)
    pixels = np.where(r < 1, 172 + noise, 7).astype(np.uint8)
    pixels[(r < .7) & (r > .61)] = 241
    image = QImage(pixels.data, 1024, 768, 1024, QImage.Format_Grayscale8).copy()
    image.setText("PatientName", "Synthetic")
    image.setDevicePixelRatio(2)
    return image


def peak_mib():
    if sys.platform == "win32":
        import psutil
        return psutil.Process().memory_info().peak_wset / 2**20
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (2**20 if sys.platform == "darwin" else 1024)


def measure(app, fmt, edge, path):
    provider = DicomImageProvider()
    workspace = SimpleNamespace(activeViewport=QObject(), activeTab=None)
    # Older builds supplied a data URL and had no image provider argument.
    args = {"image_provider": provider} if "image_provider" in inspect.signature(ExportController).parameters else {}
    export = ExportController(workspace, None, **args)
    engine = QQmlApplicationEngine()
    engine.addImageProvider("dicom", provider)
    preview = export.screenshotPreview
    engine.rootContext().setContextProperty("preview", preview)
    engine.loadData(b'''import QtQuick
        Image {
            width: 960
            height: 720
            cache: false
            fillMode: Image.PreserveAspectFit
            source: preview?.source ?? ""
            readonly property bool ready: status === Image.Ready
        }''', QUrl())
    item, = engine.rootObjects()
    timer = QTimer()
    timer.setTimerType(Qt.PreciseTimer)
    ticks = []
    timer.timeout.connect(lambda: ticks.append(perf_counter()))
    try:
        image = sample()
        export._screenshot_options = validate_options(dict(format=fmt, size="longEdge", longEdge=edge))
        export._preview_capture = True
        export._png_context = (workspace.activeViewport, item, 1, str(path))
        export._png_revision = export._capture_revision(workspace.activeViewport)
        export._start("")
        app.processEvents()
        before = peak_mib()
        timer.start(5)
        ticks.append(perf_counter())
        export._save_png(image, str(path))
        while export.busy or not item.property("ready"):
            assert not export.isError, export.message
            assert perf_counter() - ticks[0] < 45, "Preview did not become ready"
            app.processEvents()
            sleep(.001)
        ticks.append(perf_counter())
        timer.stop()
        peak = peak_mib()
        assert preview.ready and preview.save_to(path)
        data = path.read_bytes()
        assert preview._data == data
        saved = QImage.fromData(data)
        assert saved.width() == edge and saved.height() == edge * 3 // 4
        assert "PatientName" not in saved.textKeys()
        assert saved.pixelColor(0, 0).red() <= 12 and saved.pixelColor(edge//2, edge//3).red() >= 110
        return dict(format=fmt, edge=edge, bytes=len(data), sha256=sha256(data).hexdigest(),
                    elapsed_ms=round(1000 * (ticks[-1] - ticks[0]), 3),
                    max_main_gap_ms=round(1000 * max(b - a for a, b in zip(ticks, ticks[1:])), 3),
                    peak_before_mib=round(before, 3), peak_mib=round(peak, 3))
    finally:
        timer.stop()
        preview.clear()
        export.shutdown()
        delete(engine)
        delete(export)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("format", choices=("png", "jpeg"))
    parser.add_argument("edge", type=int, choices=(1024, 2048, 4096, 8192))
    options = parser.parse_args()
    app = QApplication([])
    with TemporaryDirectory() as directory:
        print(json.dumps(measure(app, options.format, options.edge, Path(directory) / "preview")))
