"""A reparenting window manager may announce the frame only after map."""
import pytest
from PySide6.QtCore import QCoreApplication, QMargins, QPoint
from PySide6.QtGui import QExposeEvent, QGuiApplication, QRegion, QWindow
from shiboken6 import delete

from test_dicom_tags import qt_app, wait_until
from voxplane.ui.window_geometry import WindowGeometry


class LateFrame(QWindow):
    margins = QMargins()

    def frameMargins(self):
        return self.margins

    def expose_frame(self):
        self.margins = QMargins(1, 20, 1, 5)
        QCoreApplication.sendEvent(self, QExposeEvent(QRegion(self.geometry())))


@pytest.mark.parametrize("detached", [False, True])
def test_xcb_fits_new_frame_once_without_constraining_later_moves(qt_app, monkeypatch, detached):
    monkeypatch.setattr(QGuiApplication, "platformName", lambda: "xcb")
    window = LateFrame()
    window.setProperty("detached", detached)
    geometry = WindowGeometry(window)
    try:
        desktop = geometry.client_area()
        window.setGeometry(desktop)
        qt_app.processEvents()
        window.expose_frame()
        wait_until(lambda: window.geometry() == geometry.client_area())
        assert window.property("availableWindowHeight") == desktop.height() - 25
        assert window.property("availableWindowWidth") == desktop.width() - 2
        position = desktop.topLeft() - QPoint(8, 0)
        window.setPosition(position)
        window.expose_frame()
        qt_app.processEvents()
        assert window.position() == position
    finally:
        geometry.shutdown()
        delete(window)


@pytest.mark.parametrize("platform", ["cocoa", "windows", "xcb"])
def test_late_frame_does_not_change_other_platforms_or_closed_windows(qt_app, monkeypatch, platform):
    monkeypatch.setattr(QGuiApplication, "platformName", lambda: platform)
    window = LateFrame()
    geometry = WindowGeometry(window)
    try:
        qt_app.processEvents()
        height = window.property("availableWindowHeight")
        if platform == "xcb":
            geometry.shutdown()
        window.expose_frame()
        qt_app.processEvents()
        assert window.property("availableWindowHeight") == height
    finally:
        geometry.shutdown()
        delete(window)
