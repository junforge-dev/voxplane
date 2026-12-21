"""Source and resolution notices in the native 3D surface, including screenshots."""
from math import ceil

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter
from vtkmodules.util.numpy_support import numpy_to_vtk
from vtkmodules.vtkCommonDataModel import vtkImageData
from vtkmodules.vtkRenderingCore import vtkActor2D, vtkImageMapper

from voxplane.i18n import message as _msg


def _dimensions(shape):
    return "×".join(str(n) for n in reversed(shape))


def _image(title, grids, width, height, scale, secondary=""):
    # Rasterize with the platform fonts. VTK's built-in fonts lack CJK glyphs.
    font = QFont()
    font.setPixelSize(max(10, round(13 * scale)))
    # Integer advances can round down by half a pixel. Qt would then elide
    # the last digits of a resolution even on a wide Retina viewport.
    metrics = QFontMetricsF(font)
    line_height = ceil(metrics.height())
    pad = round(7*scale)
    warnings = [title]
    if secondary and line_height * 2 + 2*pad <= height:
        warnings.append(secondary)
    lines = warnings.copy()
    for name, source, display in grids:
        line = f"{name} {_dimensions(source)} → {_dimensions(display)}".strip()
        if metrics.horizontalAdvance(line) + 2*pad <= width:
            lines.append(line)
    if len(lines)*line_height + 2*pad > height:
        lines = warnings
    w = min(width, ceil(max(metrics.horizontalAdvance(line) for line in lines))+2*pad)
    h = min(height, line_height*len(lines)+2*pad)
    image = QImage(w, h, QImage.Format_RGBA8888)
    image.fill(QColor("#142330"))
    painter = QPainter(image)
    painter.setFont(font)
    for i, line in enumerate(lines):
        painter.setPen(QColor("#ffdb95" if i < len(warnings) else "#e8f2fb"))
        # Never draw a partial dimension. Only the warning may need elision.
        if i < len(warnings) and metrics.horizontalAdvance(line) > w-2*pad:
            line = metrics.elidedText(line, Qt.ElideRight, max(1, w-2*pad))
        painter.drawText(pad, pad+ceil(metrics.ascent())+i*line_height, line)
    painter.end()
    pixels = np.frombuffer(image.constBits(), np.uint8).reshape(h, w, 4)
    data = vtkImageData()
    data.SetDimensions(w, h, 1)
    data.GetPointData().SetScalars(numpy_to_vtk(pixels[::-1].reshape(-1, 4), deep=True))
    return data


class PreviewLabel:
    def __init__(self, renderer):
        self.mapper = vtkImageMapper()
        self.mapper.SetColorWindow(255)
        self.mapper.SetColorLevel(127.5)
        self.actor = vtkActor2D()
        self.actor.SetMapper(self.mapper)
        self.actor.PickableOff()
        renderer.AddViewProp(self.actor)
        self._key = None

    def show(self, grids, width, height, scale, *, lossy=False):
        margin = round(10*scale)
        area = max(1, width-2*margin), max(1, height-2*margin)
        history = _msg("viewport.lossySource") if lossy else ""
        title = _msg("volume.reducedPreview") if grids else history
        key = (title, grids, *area, scale, history if grids else "")
        if key != self._key:
            self.mapper.SetInputData(_image(*key))
            self.actor.SetPosition(margin, margin)
            self._key = key
        self.actor.VisibilityOn()

    def hide(self):
        self.actor.VisibilityOff()
