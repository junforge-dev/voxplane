"""Rendered overlays must remain readable after image transforms."""
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtTest import QTest
from test_measurement_qml import qt_app, viewport, _scene, _click_points, _mouse_drag, _visual_children
from test_pacs_qml import scene


def visible(view, name):
    return [i for i in _visual_children(view.rootObject())
            if i.isVisible() and i.objectName().startswith(name)]


def bounds(item):
    return QRectF(item.mapToScene(QPointF()), item.size())


def test_restored_water_qa_labels_leave_the_scale_readable(scene, tmp_path):
    from test_dicom_tags import wait_until
    from test_tag_qml import descendants, find

    window, app, warnings = scene
    window.resize(1440, 900)
    doc = app.workspaceDocumentController
    # Exercise live QA overlays on a calibrated copy. The untouched upgrade
    # fixture lacks ImageType and remains history-only in the upgrade tests.
    import shutil
    import pydicom
    root = shutil.copytree(Path(__file__).parent / "fixtures/upgrades/v2.5.0", tmp_path / "calibrated")
    for path in (root / "images").glob("*.dcm"):
        ds = pydicom.dcmread(path)
        ds.RescaleType = "HU"
        ds.save_as(path, enforce_file_format=True)
    source = root / "workspace.voxworkspace"
    assert doc.restore_from(source)
    wait_until(lambda: not doc.busy)
    assert not doc.isError, doc.message
    workspace = app.workspaceController
    tab = next(t for t in workspace._tab_dict.values() if t.tab_config.tab_type.value == "2d")
    workspace.activateTabId(tab.tab_config.tab_id)
    view = tab.activeViewport
    find(window, "waterQaVoiLabel-center")
    original = view.qaController.currentResult
    assert len(original["rois"]) == 5 and original["water_ct_hu"] == 7
    assert view._state.rotation_degrees == 90 and view.zoom == 1.5
    for action in ("before", "rotate:mirror-v"):
        if action != "before":
            view.applyTransformAction(action)
        QTest.qWait(80)
        scale = find(window, "imageScaleBar")
        ink = scale.property("inkRect").translated(scale.mapToScene(QPointF()))
        cards = [i.parentItem() for i in descendants(window.contentItem())
                 if i.isVisible() and i.objectName().startswith("waterQaVoiLabel-")]
        assert len(cards) == 5
        assert window.grabWindow().save(str(tmp_path / f"qa-ruler-{action.split(':')[-1]}.png"))
        for card in cards:
            assert not bounds(card).intersects(ink), (bounds(card), ink)
            assert bounds(card.parentItem()).contains(bounds(card))
        assert view.qaController.currentResult == original
    assert not warnings, warnings


def corner_ink(view):
    result = []
    for line in visible(view, 'cornerInformationLine'):
        if not line.property('text'):
            continue
        rect = bounds(line)
        width = min(rect.width(), line.property('implicitWidth'))
        if line.parentItem().parentItem().objectName().endswith('Right'):
            rect.setLeft(rect.right() - width)
        else:
            rect.setWidth(width)
        result.append(rect)
    assert result
    return result


def assert_clear(view, label):
    rect = bounds(label)
    assert QRectF(0, 0, view.width(), view.height()).contains(rect)
    assert not any(rect.intersects(r) for r in corner_ink(view)), (rect, corner_ink(view))


@pytest.mark.parametrize('expanded', [False, True])
@pytest.mark.parametrize('width', [1000, 480])
def test_zoomed_roi_avoids_metadata(viewport, expanded, width):
    view, c, pixels, warnings = viewport
    view.resize(width, 720)
    QTest.qWait(30)
    c._tool_controller.selectInteraction('measure:rect')
    _click_points(view, _scene(pixels, 30, 35), _scene(pixels, 95, 95))
    if not expanded:
        c.measurementController.clear_selection()
    original = c.measurementController.measurementItems[0]['points']
    c.apply_zoom(3)
    c.apply_pan(750, -550)
    QTest.qWait(60)
    label, = visible(view, 'roiMetricCard' if expanded else 'roiCompactLabel')
    assert_clear(view, label)
    assert c.measurementController.measurementItems[0]['points'] == original
    assert not warnings, warnings


def test_manual_label_keeps_saved_position_but_avoids_corners_when_zoomed(viewport):
    view, c, pixels, warnings = viewport
    c._tool_controller.selectInteraction('measure:rect')
    _click_points(view, _scene(pixels, 30, 35), _scene(pixels, 95, 95))
    card, = visible(view, 'roiMetricCard')
    start = card.mapToScene(QPointF(card.width()/2, card.height()/2)).toPoint()
    _mouse_drag(view, start, QPoint(150, 540))
    saved = dict(c.measurementController.measurementItems[0]['labelPosition'])
    initial = bounds(visible(view, 'roiMetricCard')[0])
    c.apply_zoom(3)
    QTest.qWait(60)
    assert_clear(view, visible(view, 'roiMetricCard')[0])
    assert c.measurementController.measurementItems[0]['labelPosition'] == saved
    c.apply_zoom(1)
    QTest.qWait(60)
    assert bounds(visible(view, 'roiMetricCard')[0]) == initial
    assert not warnings, warnings


def test_zoomed_annotation_avoids_patient_information(viewport):
    view, c, pixels, warnings = viewport
    c._tool_controller.activateTool('annotate')
    c.setAnnotationMode(True)
    c.textAnnotationController.setAnnotationText('Audit annotation')
    _click_points(view, _scene(pixels, 170, 60), _scene(pixels, 130, 90))
    original = c.textAnnotationController.annotationItems
    c.apply_zoom(3)
    c.apply_pan(750, -550)
    QTest.qWait(60)
    label, = visible(view, 'annotationLabel-')
    assert_clear(view, label)
    assert c.textAnnotationController.annotationItems == original
    assert not warnings, warnings


def test_curve_instruction_does_not_cover_scale(viewport):
    view, c, pixels, warnings = viewport
    c.setViewportSetting('scale-bar', True)
    c._tool_controller.selectInteraction('measure:curve')
    _click_points(view, _scene(pixels, 100, 110))
    instruction = c.measurementController.instruction
    assert instruction
    text, = [i for i in _visual_children(view.rootObject())
             if i.isVisible() and i.property('text') == instruction]
    scale, = visible(view, 'scaleBarLabel')
    assert not bounds(text).intersects(bounds(scale)), (bounds(text), bounds(scale))
    assert not warnings, warnings


def test_corner_fallback_does_not_stack_roi_labels(viewport):
    view, c, pixels, warnings = viewport
    c._tool_controller.selectInteraction('measure:rect')
    for a, b in [((30, 35), (60, 65)), ((110, 120), (140, 150))]:
        _click_points(view, _scene(pixels, *a), _scene(pixels, *b))
        c.measurementController.clear_selection()
    c.apply_zoom(3)
    c.apply_pan(-750, -550)
    QTest.qWait(60)
    first, second = visible(view, 'roiCompactLabel')
    assert_clear(view, first)
    assert_clear(view, second)
    assert not bounds(first).intersects(bounds(second))
    assert not warnings, warnings


def test_annotation_fallback_avoids_measurement_label(viewport):
    view, c, pixels, warnings = viewport
    c._tool_controller.selectInteraction('measure:rect')
    _click_points(view, _scene(pixels, 30, 35), _scene(pixels, 95, 95))
    c.measurementController.clear_selection()
    c._tool_controller.activateTool('annotate')
    c.setAnnotationMode(True)
    c.textAnnotationController.setAnnotationText('Audit annotation')
    _click_points(view, _scene(pixels, 170, 60), _scene(pixels, 130, 90))
    c.apply_zoom(3)
    c.apply_pan(750, -550)
    QTest.qWait(60)
    label, = visible(view, 'annotationLabel-')
    roi, = visible(view, 'roiCompactLabel')
    assert not bounds(label).intersects(bounds(roi))
    assert not warnings, warnings


def test_reserved_metadata_measures_literal_text(viewport):
    view, c, pixels, warnings = viewport
    corner, = visible(view, 'overlay-topRight')
    corner.setProperty('text', '<b>Audit patient</b>')
    QTest.qWait(30)
    line, = [i for i in _visual_children(corner)
             if i.objectName() == 'cornerInformationLine' and i.isVisible()]
    assert corner.property('inkWidth') == pytest.approx(min(line.width(), line.implicitWidth()))
    assert not warnings, warnings


def test_direction_reservation_survives_quarter_turns(qt_app):
    from PySide6.QtCore import QUrl
    from PySide6.QtQuick import QQuickView
    from shiboken6 import delete

    view = QQuickView()
    try:
        qml = Path(__file__).parents[1] / "src/voxplane/qml/sections/center/viewportArea/DirectionOverlay.qml"
        names = ["top", "right", "bottom", "left"]
        labels = ["A", "L", "P", "R"]
        view.setInitialProperties(dict(directionLabels=dict(zip(names, labels))))
        view.setSource(QUrl.fromLocalFile(str(qml)))
        assert view.status() == QQuickView.Ready, view.errors()
        view.resize(240, 400)
        view.show()
        overlay = view.rootObject()
        for axis in (labels, ["S", "LP", "I", "RA"]):
            widths = []
            for quarter in range(4):
                rotated = axis[quarter:] + axis[:quarter]
                overlay.setProperty("directionLabels", dict(zip(names, rotated)))
                QTest.qWait(20)
                widths.append(overlay.property("horizontalLabelWidth"))
                shown = {item.property("text"): item.implicitWidth() for item in overlay.childItems()}
                assert set(shown) == set(axis)
                assert widths[-1] >= max(shown[rotated[0]], shown[rotated[2]])
            assert max(widths) == min(widths)
    finally:
        view.hide()
        delete(view)


@pytest.mark.parametrize("width,font_size", [(184, 12), (234, 12), (328, 12), (184, 20)])
def test_three_column_mpr_keeps_technical_readings_in_their_corner(qt_app, width, font_size, tmp_path):
    from PySide6.QtCore import QUrl
    from PySide6.QtQuick import QQuickView
    from shiboken6 import delete

    view = QQuickView()
    warnings = []
    view.engine().warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.resize(width, 520)
    corners = dict(fontSize=font_size, topLeft=["viewPosition", "seriesDescription", "slice"],
                   topRight=["patientName"], bottomLeft=["sliceThickness", "window"],
                   bottomRight=["transform", "cursor"])
    info = dict(reformatted=True, viewPosition="Sagittal, R: 0.125mm", seriesDescription="CT" if font_size == 20 else "Synthetic CT",
                sliceIndex="128.5", sliceCount="256", sliceThickness="1.25",
                windowWidth="1600", windowCenter="130", patientName="Identity" * 20,
                transform="Rot: 270° · Flip: HV")
    def controller():
        return dict(overlayInfo=info, cursorController=dict(cursorInfo=dict(
                        x=64, y=12, label="CT", value=-1012, unit="HU")),
                    settingsController=dict(canvasPreferences=dict(corners=corners)))

    view.setInitialProperties(dict(viewportController=controller(), multiViewport=True))
    qml = Path(__file__).parents[1] / "src/voxplane/qml/sections/center/viewportArea/Overlay.qml"
    view.setSource(QUrl.fromLocalFile(str(qml)))
    try:
        assert view.status() == QQuickView.Ready, view.errors()
        view.show()

        def displayed(key):
            corner, = visible(view, "overlay-" + key)
            rows = [row for row in _visual_children(corner) if row.objectName() == 'cornerInformationLine']
            assert rows and len(rows) <= corner.property('rowLimit')
            assert all(not row.property("truncated") and row.property("lineCount") == 1
                       for row in rows), [(row.property("text"), row.property("truncated")) for row in rows]
            assert corner.height() < view.height() / 2 - 12
            return " ".join(" ".join(row.property("text") for row in rows).split())

        heights = []
        for index, position in [("128.5", "0.125"), ("9", "112.25")]:
            info.update(sliceIndex=index, viewPosition=f"Sagittal, R: {position}mm")
            view.rootObject().setProperty('viewportController', controller())
            QTest.qWait(40)
            top = displayed('topLeft')
            assert 'Sagittal' in top and f'R: {position}mm' in top and f'{index} / 256' in top
            bottom = displayed("bottomLeft")
            assert "Source" in bottom and "1.25 mm" in bottom and "WW: 1600 WL: 130" in bottom
            right = displayed("bottomRight")
            assert "Rot: 270°" in right and "Flip: HV" in right
            assert "X: 64 Y: 12" in right and "CT: -1012 HU" in right
            heights.append(tuple(c.height() for c in visible(view, 'overlay-')))
            assert view.grabWindow().save(str(tmp_path / f'column-{index}.png'))
        assert heights[0] == heights[1]
        # A moving pointer can cross a decimal boundary without changing the
        # area available for the readout. Its digits must keep the same size.
        samples = []
        for x, y, hu in [(9, 9, 0), (10, 12, -1), (99, 99, 40), (100, 120, -1023.5)]:
            live = controller()
            live["cursorController"]["cursorInfo"].update(x=x, y=y, value=hu)
            view.rootObject().setProperty("viewportController", live)
            QTest.qWait(35)
            reading = displayed("bottomRight")
            assert f"X: {x} Y: {y}" in reading and f"CT: {hu} HU" in reading
            samples.append(tuple(row.property("contentHeight") for row in visible(view, "cornerInformationLine")
                                 if row.property("text").startswith(("X: ", "CT: "))))
        assert len(samples[0]) == 2 and len(set(samples)) == 1, samples
        # A DICOM decimal string can fill all 16 characters. Neither rounding
        # nor an ellipsis may change a small window into a different reading.
        info.update(windowWidth="0.00123456789123", windowCenter="-0.0012345678912")
        view.rootObject().setProperty("viewportController", controller())
        QTest.qWait(40)
        bottom = displayed("bottomLeft")
        assert "Source" in bottom and "1.25 mm" in bottom
        assert "WW: 0.00123456789123 WL: -0.0012345678912" in bottom
        assert "CT: -1012 HU" in displayed("bottomRight")

        # MR timing, flip angle and diffusion units share that same corner.
        corners["bottomLeft"] = ["exposure", "sliceThickness", "window"]
        info.update(modality="MR", mrParameters="TR: 3000 ms · TE: 80 ms\n"
                    "TI: 1100 ms · FA: 90 °\nB0: 3 T · b: 1000 s/mm²")
        view.rootObject().setProperty("hideSensitiveInfo", True)
        view.rootObject().setProperty("viewportController", controller())
        QTest.qWait(40)
        bottom = displayed("bottomLeft").replace(" · ", " ")
        assert "TR: 3000 ms TE: 80 ms TI: 1100 ms FA: 90 ° B0: 3 T b: 1000 s/mm²" in bottom
        assert "1.25 mm" in bottom and "WW: 0.00123456789123 WL: -0.0012345678912" in bottom
        assert not visible(view, "overlay-topRight")
        view.rootObject().setProperty("technicalOnly", True)
        QTest.qWait(40)
        assert not visible(view, 'cornerInformationLine')
        # Phase context remains on a clean export even when identity is hidden.
        info.update(phaseNumber=3, phaseCount=10)
        view.rootObject().setProperty("viewportController", controller())
        QTest.qWait(40)
        assert displayed("topRight") == "Phase: 3 / 10"
        assert not warnings, warnings
    finally:
        view.hide()
        delete(view)


def test_dense_mr_columns_keep_the_calibrated_scale(scene, tmp_path):
    from pydicom.dataset import Dataset
    from test_dicom_tags import wait_until
    from test_mr import write_mr_series
    from test_tag_qml import find, click
    from voxplane.model import DicomFolderScanSnapshot

    def parameters(ds, _):
        ds.InversionTime = 1100
        diffusion = Dataset()
        diffusion.DiffusionBValue = 1000
        ds.MRDiffusionSequence = [diffusion]
        ds.RescaleSlope = 0.000001
        ds.VOILUTFunction = "LINEAR_EXACT"
        ds.WindowWidth, ds.WindowCenter = "0.00123456789123", "-0.0012345678912"

    window, app, warnings = scene
    window.resize(1280, 720)
    for name, value in (("fontSize", 20), ("lineHeight", 1.8)):
        assert app.settingsController.setValue("corners", name, value)
    record = write_mr_series(tmp_path / "study", change=parameters)
    app.panelController.acceptPacsImport(DicomFolderScanSnapshot(tmp_path, 4, 4, 0, [record]))
    ws = app.workspaceController
    wait_until(lambda: ws.activeViewport is not None and bool(ws.activeViewport.imageSource))
    click(window, find(window, "openView-mpr"))
    wait_until(lambda: ws.activeTabType == "mpr" and ws.activeLoadState.status == "ready")
    tab = ws.activeTab
    tab.mprLayout.setLayout("columns")
    wait_until(lambda: all(v.exportReady for v in tab.viewports_by_id.values()))
    QTest.qWait(100)
    items = [i for i in _visual_children(window.contentItem()) if i.isVisible()]
    scales = [i for i in items if i.objectName() == "imageScaleBar"]
    assert len(scales) == 3 and all(s.property("lengthMm") > 0 for s in scales)
    corners = [i for i in items if i.objectName() == "overlay-bottomLeft"]
    assert len(corners) == 3
    for corner in corners:
        rows = [i for i in _visual_children(corner) if i.objectName() == "cornerInformationLine"]
        assert all(not row.property("truncated") for row in rows)
        reading = " ".join(" ".join(row.property("text") for row in rows).split())
        assert "b: 1000 s/mm²" in reading and "WW: 0.00123456789123 WL: -0.0012345678912" in reading
    assert not warnings, warnings


def test_narrow_view_keeps_complete_window_values_and_avoids_scale(viewport, tmp_path):
    from voxplane.model import WindowLevel, WindowLevelChange
    view, controller, _, warnings = viewport
    controller.apply_window_level(WindowLevelChange(WindowLevel(-1234567, 87654321), False))
    controller.setViewportSetting('scale-bar', True)
    controller.settingsController.setValue('corners', 'bottomLeft',
        ['slice', 'sliceThickness', 'spacing', 'transform', 'window'])
    view.resize(216, 170)
    QTest.qWait(80)
    corner, = visible(view, 'overlay-bottomLeft')
    rows = [line for line in visible(view, 'cornerInformationLine')
            if line.parentItem().parentItem() is corner]
    window_rows = [line for line in rows if line.property('text').startswith(('WW:', 'WL:'))]
    assert [line.property('text') for line in window_rows] == ['WW: 87654321', 'WL: -1234567']
    assert all(not line.property('truncated') for line in window_rows)
    assert len(rows) <= corner.property('rowLimit')
    scale = next(item for item in _visual_children(view.rootObject()) if item.objectName() == 'imageScaleBar')
    assert scale.property('overlapsLabels') and not scale.isVisible(), (
        scale.property('inkRect'), scale.property('reservedRegions').toVariant(), scale.y())
    assert view.grabWindow().save(str(tmp_path / 'narrow-window.png'))
    view.resize(1000, 720)
    QTest.qWait(60)
    assert scale.isVisible() and not scale.property('overlapsLabels')
    assert not warnings, warnings


@pytest.mark.parametrize("background", ["#ffffff", "#000000"])
def test_scale_line_and_end_ticks_remain_visible_on_matching_pixels(qt_app, background):
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QColor
    from PySide6.QtQuick import QQuickView

    view = QQuickView()
    try:
        view.setColor(QColor(background))
        view.setInitialProperties(dict(width=400, pixelsPerMm=2.0, calibrated=True,
                                       options={"enabled": True, "lengthMm": 50, "color": background}))
        qml = Path(__file__).parents[1] / "src/voxplane/qml/sections/center/viewportArea/ScaleBar.qml"
        view.setSource(QUrl.fromLocalFile(str(qml)))
        view.resize(400, 48)
        view.show()
        QTest.qWait(100)
        bar = view.rootObject()
        assert bar is not None and bar.property("barPixels") == 100
        image = view.grabWindow()
        assert not image.isNull()
        scale = image.devicePixelRatio()
        line = round((bar.height() - 1) * scale)
        level = QColor(background).lightness()

        def contrast(x, y):
            return abs(image.pixelColor(x, y).lightness() - level)

        # Include the outline as well as the centre stroke. The labelled
        # physical span, including both end ticks, must not grow with it.
        origin, end = round(150 * scale), round(250 * scale)
        # At the ticks the foreground is vertical. Test their two side edges
        # separately from the edges above and below the horizontal span.
        for x in range(origin + round(scale), end - round(scale)):
            assert max(contrast(x, y) for y in range(line - round(2*scale), line + round(2*scale))) >= 80
        for x in (origin, end):
            assert max(contrast(i, line + round(3*scale)) for i in range(x - round(2*scale), x + round(2*scale))) >= 80
        for x in (origin - round(3*scale), end + round(3*scale)):
            assert contrast(x, line) == 0
    finally:
        view.close()
