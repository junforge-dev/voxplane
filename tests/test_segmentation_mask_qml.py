"""Rendered masks retain brush previews only within the current frame and segment."""
from pathlib import Path

import pytest

from PySide6.QtCore import QUrl, QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage
from PySide6.QtNetwork import QHostAddress, QTcpServer
from PySide6.QtQuick import QQuickView
from PySide6.QtTest import QTest
from test_dicom_tags import qt_app, wait_until


def _wait_for_rendered_mask(view, item, source, cut, foreground):
    def matches():
        nonlocal foreground
        image = view.grabWindow()
        pixel = image.pixelColor(4, 4)
        if foreground is not None:
            # The previous texture must stay visible until its replacement is ready.
            assert item.property('maskReady')
            assert pixel == foreground
        front = item.childItems()[item.property('front')]
        if not item.property('maskReady') or front.property('source') != source or pixel.red() == 0:
            return False
        # Row 12 crosses the entire growing or shrinking transparent square.
        y = int(12.5 * image.height() / 64)
        for x in range(12, 40):
            expected = QColor('black') if x < cut else pixel
            if image.pixelColor(int((x + 0.5) * image.width() / 64), y) != expected:
                return False
        foreground = pixel
        return True

    wait_until(matches)
    return foreground


@pytest.fixture
def mask_view(qt_app):
    view = QQuickView()
    view.setColor(QColor('black'))
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.resize(64, 64)
    path = Path(__file__).parents[1] / 'src/voxplane/qml/sections/center/viewportArea/SegmentationMaskImage.qml'
    view.setSource(QUrl.fromLocalFile(str(path.resolve())))
    assert view.status() == QQuickView.Ready
    view.show()
    assert QTest.qWaitForWindowExposed(view)
    yield view
    view.close()


def _png(image):
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    assert image.save(buffer, 'PNG')
    return buffer.data()


def test_mask_frames_do_not_clear_or_double_blend(mask_view):
    item = mask_view.rootObject()
    color = None
    for cut in list(range(12, 40)) + list(range(39, 11, -1)):
        mask = QImage(64, 64, QImage.Format_RGBA8888)
        mask.fill(QColor(255, 0, 255, 95))
        for y in range(12, cut):
            for x in range(12, cut):
                mask.setPixelColor(x, y, QColor(0, 0, 0, 0))
        source = QUrl('data:image/png;base64,' + bytes(_png(mask).toBase64()).decode())
        item.setProperty('mask', dict(id='brush', frame='frame-A', source=source.toString()))
        color = _wait_for_rendered_mask(mask_view, item, source, cut, color)


@pytest.mark.parametrize('key', ['frame', 'id'])
def test_mask_from_another_frame_or_segment_is_hidden_during_load(mask_view, key):
    item = mask_view.rootObject()
    mask = QImage(64, 64, QImage.Format_RGBA8888)
    mask.fill(QColor('magenta'))
    source = 'data:image/png;base64,' + bytes(_png(mask).toBase64()).decode()
    record = dict(frame='frame-A', id='target-A', source=source)
    item.setProperty('mask', record)
    wait_until(lambda: mask_view.grabWindow().pixelColor(4, 4) == QColor('magenta'))

    # Hold the replacement until we can inspect the intermediate rendered frame.
    server = QTcpServer()
    assert server.listen(QHostAddress.SpecialAddress.LocalHost)
    try:
        address = f'http://127.0.0.1:{server.serverPort()}/mask.png'
        item.setProperty('mask', {**record, key: 'B', 'source': address})
        wait_until(server.hasPendingConnections)
        client = server.nextPendingConnection()
        request_data = bytearray()
        def got_request():
            request_data.extend(bytes(client.readAll()))
            return b'\r\n\r\n' in request_data
        wait_until(got_request)
        assert mask_view.grabWindow().pixelColor(4, 4) == QColor('black')
        mask.fill(QColor('cyan'))
        png = bytes(_png(mask))
        client.write(b'HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nConnection: close\r\nContent-Length: '
                     + str(len(png)).encode() + b'\r\n\r\n' + png)
        client.flush()
        wait_until(lambda: client.bytesToWrite() == 0)
        client.disconnectFromHost()
        wait_until(lambda: mask_view.grabWindow().pixelColor(4, 4) == QColor('cyan'))
    finally:
        server.close()
