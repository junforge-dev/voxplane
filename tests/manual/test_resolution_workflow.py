"""End-to-end numeric ROI and slice navigation checks on an anisotropic phantom."""
import math

import numpy as np
import pydicom
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest

from manual.smoke_water_qa import make_water_series
from test_dicom_tags import qt_app, wait_until
from test_pacs_qml import scene
from test_tag_qml import click, find, type_text
from voxplane.core.dicom_scanner import DicomFolderScanner


def resolution_series(folder):
    make_water_series(folder)
    y, x = np.indices((384, 512))
    dx, dy = (x - 259) * .13, (y - 185) * .2
    sigma = 1 / math.tan(math.radians(23)) / math.sqrt(8 * math.log(2))
    signals = [
        1550 * np.exp(-.5 * ((dx / .32) ** 2 + (dy / .37) ** 2)),
        np.where(abs(dy) < 3.6, 1000 * np.exp(-.5 * (dx / sigma) ** 2), 0),
        np.zeros_like(dx),
    ]
    frames = []
    paths = sorted(folder.glob('*.dcm'))
    for i, path in enumerate(paths):
        ds = pydicom.dcmread(path)
        ds.SeriesDescription = 'Synthetic CT resolution'
        ds.PixelSpacing = [.2, .13]
        ds.SliceThickness = 1
        ds.ImagePositionPatient = [-259 * .13, -185 * .2, i]
        ds.RescaleSlope, ds.RescaleType = 1, 'HU'
        ds.WindowCenter, ds.WindowWidth = 300, 1300
        frame = np.rint(70 + signals[i]).astype('<i2')
        ds.PixelData = (frame + 1024).tobytes()
        frames.append(frame)
        ds.save_as(path, enforce_file_format=True)
    return list(DicomFolderScanner().scan_files(paths, folder=folder))[-1], frames


def test_numeric_roi_metrics_and_frame_restore(scene, tmp_path):
    window, app, warnings = scene
    scan, frames = resolution_series(tmp_path)
    app.panelController.acceptPacsImport(scan)
    workspace = app.workspaceController
    wait_until(lambda: workspace.activeLoadState.status == 'ready' and workspace.activeViewport)
    view = workspace.activeViewport
    mtf, fwhm = view.mtfController, view.fwhmController

    def press(name):
        item = find(window, name)
        parent = item.parentItem()
        while parent:
            if parent.property('contentY') is not None:
                top = item.mapToItem(parent, QPointF()).y()
                if top < 0 or top + item.height() > parent.height():
                    end = parent.property('contentHeight') - parent.height()
                    position = max(0, min(parent.property('contentY') + top - 12, end))
                    parent.setProperty('contentY', position)
            parent = parent.parentItem()
        click(window, item)

    def verify(number):
        wait_until(lambda: view._frame_meta is not None and view._frame_meta.slice_index == number - 1
                   and not view.render_pending)
        np.testing.assert_array_equal(view._modality_pixel, frames[number - 1])
        assert find(window, 'sliceJumpButton').property('text') == str(number)

    def jump(number):
        press('sliceJumpButton')
        type_text(window, find(window, 'sliceNumberInput'), str(number))
        QTest.keyClick(window, Qt.Key_Return)
        verify(number)

    def measure(name, controller, number, width, height):
        press('serviceEntry-' + name)
        press('editAnalysisRoi')
        roi = dict(centerX=259, centerY=185, width=width, height=height)
        for field, value in roi.items():
            control = 'analysisRoi' + field[0].upper() + field[1:]
            type_text(window, find(window, control), str(value))
        QTest.keyClick(window, Qt.Key_Return)
        wait_until(lambda: controller.status in ('ready', 'error'), timeout=10000)
        snapshot = controller.stateSnapshot
        assert snapshot['status'] == 'ready'
        assert snapshot['sliceNumber'] == number and snapshot['frameToken']
        for field, value in roi.items():
            assert snapshot['roi'][field] == pytest.approx(value)
        metrics = find(window, 'mtfMetrics' if name == 'mtf' else 'rampMetrics')
        text = QAccessible.queryAccessibleInterface(metrics).text(QAccessible.Name)
        return snapshot, text

    verify(1)
    press('primaryTool-service')
    point, summary = measure('mtf', mtf, 1, 13, 13)
    assert 'MTF10' in summary and 'MTF50' in summary
    assert point['actualMethod'] == 'gaussian_equivalent'
    for axis, sigma in [('x', .32), ('y', .37)]:
        for percent in (10, 50):
            expected = math.sqrt(-math.log(percent / 100) / (2 * math.pi**2 * sigma**2))
            if point['frequencyUnit'] == 'lp/cm':
                expected *= 10
            value = point['result'][axis]['mtf' + str(percent)]
            assert value == pytest.approx(expected, rel=.001)
    assert not fwhm.currentResult
    jump(2)
    assert not mtf.currentResult
    ramp, summary = measure('fwhm', fwhm, 2, 14, 3)
    assert 'FWHM' in summary and '1.00 mm' in summary
    assert ramp['actualMethod'] == 'half_height' and ramp['frameToken'] != point['frameToken']
    assert ramp['result']['ramp']['thickness'] == pytest.approx(1, abs=.01)
    assert ramp['result']['ramp']['fwhm'] == pytest.approx(1 / math.tan(math.radians(23)), abs=.01)
    jump(3)
    assert not fwhm.currentResult and not mtf.currentResult
    for number, name, controller, other, expected in (
            (1, 'mtf', mtf, fwhm, point), (2, 'fwhm', fwhm, mtf, ramp)):
        jump(number)
        press('serviceEntry-' + name)
        wait_until(lambda: controller.status == 'ready')
        assert controller.stateSnapshot == expected and not other.currentResult
    assert not warnings, warnings
