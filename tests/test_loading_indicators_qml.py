"""Check painted frames, including transitions between unknown and known progress."""
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtQuick import QQuickView
from PySide6.QtTest import QTest
import pytest
from shiboken6 import delete

from test_measurement_qml import qt_app


@pytest.fixture
def indicator(qt_app):
    components = Path(__file__).resolve().parents[1] / "src/voxplane/qml/components"
    view = QQuickView()
    view.setResizeMode(QQuickView.SizeRootObjectToView)

    def show(name, width, height, properties):
        view.setInitialProperties(properties)
        view.setSource(QUrl.fromLocalFile(str(components / f"{name}.qml")))
        assert view.status() == QQuickView.Ready, view.errors()
        view.resize(width, height)
        view.show()
        QTest.qWait(80)
        return view, view.rootObject()

    yield show
    delete(view)


def test_progress_keeps_moving_after_resize_and_switches_to_actual_value(indicator):
    view, bar = indicator("AppProgressBar", 100, 6, {"value": 100, "to": 100})
    full = view.grabWindow()
    fill = full.pixelColor(full.width() // 2, full.height() // 2)
    bar.setProperty("indeterminate", True)
    QTest.qWait(100)
    view.resize(320, 6)
    # Cover more than one loop. The old animation held the same pixels for a second.
    reached_far_end = False
    for _ in range(7):
        frames = []
        for _ in range(5):
            QTest.qWait(60)
            image = view.grabWindow()
            assert not image.isNull()
            frames.append(image)
            y = image.height() // 2
            reached_far_end |= image.pixelColor(image.width() * 9 // 10, y) == fill
        assert any(frame != frames[0] for frame in frames[1:])
    assert reached_far_end
    bar.setProperty("indeterminate", False)
    bar.setProperty("value", 75)
    QTest.qWait(80)
    image = view.grabWindow()
    y = image.height() // 2
    assert image.pixelColor(image.width() // 4, y) == fill
    track = image.pixelColor(image.width() * 7 // 8, y)
    assert fill != track
    assert image.pixelColor(image.width() * 3 // 4 - 6, y) == fill
    assert image.pixelColor(image.width() * 3 // 4 + 6, y) == track
    QTest.qWait(100)
    assert image == view.grabWindow()
    bar.setProperty("value", 0)
    QTest.qWait(40)
    assert view.grabWindow().pixelColor(image.width() // 4, y) == track


def test_small_tab_spinner_animates_and_restarts(indicator):
    view, spinner = indicator("AppBusyIndicator", 14, 14, {"running": True})
    for _ in range(2):
        first = view.grabWindow()
        assert not first.isNull()
        QTest.qWait(65)
        assert first != view.grabWindow()
        spinner.setProperty("running", False)
        QTest.qWait(60)
        stopped = view.grabWindow()
        QTest.qWait(80)
        assert stopped == view.grabWindow()
        spinner.setProperty("running", True)
        QTest.qWait(60)
