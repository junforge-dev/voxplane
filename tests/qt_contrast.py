"""Contrast in the sRGB palette and the painted Qt Quick scene."""
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor


def _relative_luminance(value):
    color = QColor(value)
    assert color.isValid(), value

    def linear(v):
        return v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4

    return .2126 * linear(color.redF()) + .7152 * linear(color.greenF()) + .0722 * linear(color.blueF())


def contrast(a, b):
    low, high = sorted((_relative_luminance(a), _relative_luminance(b)))
    return (high + .05) / (low + .05)


def edge_contrast(window, item):
    # QQuickRectangle exposes a default pen even when no border is painted.
    image = window.grabWindow()
    scale = image.devicePixelRatio()
    point = item.mapToScene(QPointF(0, item.height() / 2))
    x, y = round(point.x() * scale), round(point.y() * scale)
    fill = image.pixelColor(x + round(7 * scale), y)
    return max(contrast(image.pixelColor(x + dx, y), fill) for dx in range(round(5 * scale)))
