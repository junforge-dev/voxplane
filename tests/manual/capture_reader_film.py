"""Record real 2D frames and linked oblique planes from the public MR test series.

Use the Thin-3D-T1 fixture described in docs/mr-test-data.md. Set
VOXPLANE_MR_SAMPLE_DIR, QT_QUICK_BACKEND=software, PYTHONPATH=src:tests and
QT_QPA_PLATFORM=offscreen:configfile=tests/qt-offscreen-desktop.json then run
.venv/bin/python -m pytest -q tests/manual/capture_reader_film.py
"""
from dataclasses import replace
from hashlib import sha256
import json
from math import cos, pi, radians
import os
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRectF
from PySide6.QtTest import QTest
from test_dicom_tags import qt_app, wait_until
from test_series_sidebar import sidebar_scene
from test_tag_qml import descendants, find
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.model import DicomFolderScanSnapshot, MprPlane, WindowLevel


def public_mprage(path):
    manifest = (path / "manifest.json").read_bytes()
    # Verified manifests of the same upstream ZIP, with original or numbered DICOM filenames.
    assert sha256(manifest).hexdigest() in {
        "0bdd9ef569f4c091a011a564b0010cf90faf6130a8c294ead102585604434f0c",
        "108980a46156362e2c1f98b5d7654d063967ef372d5cc95fd42d2f3047c5d2d4",
        "d9cc25bf3d51afcafebdc41eff27e98f557870537ac3b0f302889300e729145b",
    }
    files = []
    for entry in json.loads(manifest)["extracted"]:
        source = path / entry["path"]
        assert sha256(source.read_bytes()).hexdigest() == entry["sha256"]
        files.append(source)
    assert len(files) == 192
    scan = list(DicomFolderScanner().scan_files(files, folder=path))[-1]
    record, = scan.series
    assert record.modality == "MR"
    return replace(record, patient_name="MR Demo", patient_id="Demo", series_description="3D T1 · 1 mm",
                   study_description="Demo", study_date="", study_time="")


def test_capture_reader_film(sidebar_scene):
    window, app, _, warnings = sidebar_scene
    root = Path(os.environ["VOXPLANE_MR_SAMPLE_DIR"]) / "Thin-3D-T1"
    output = Path(os.getenv("VOXPLANE_CAPTURE_DIR", "build/reader-captures"))
    clips = output / "frames"
    clips.mkdir(parents=True, exist_ok=True)
    record = public_mprage(root)
    window.resize(1520, 940)
    panel = app.panelController
    panel.reset_workspace_session()
    snapshot = DicomFolderScanSnapshot(root, 192, 192, 0, [record])
    panel.update_series_session(snapshot)
    panel._update_series_record(snapshot)
    wait_until(lambda: len(panel._thumbnails) == 1)
    app.settingsController.setValue("appearance", "theme", "dark")
    for corner in ("topLeft", "topRight", "bottomLeft", "bottomRight"):
        assert app.settingsController.setValue("corners", corner, [])
    find(window, "sidebarContainer").setProperty("expandedWidth", 234)
    QTest.mouseMove(window, QPoint(2, 2))
    ws = app.workspaceController
    uid = record.series_instance_uid
    panel.selectSeries(uid)
    ws.createTab(uid, "MR · 3D T1", "2d")
    wait_until(lambda: ws.activeLoadState.status == "ready", 10000)
    view = ws.activeViewport
    assert view.sliceCount == 192
    QTest.qWait(450)
    assert record.instances[96].instance_number == 96
    assert view.current_window == WindowLevel(200, 454)

    def region():
        layers = [i for i in descendants(window.contentItem()) if i.objectName() == "viewportInteractionLayer"
                  and i.isVisible() and i.width() > 80]
        assert layers
        total = QRectF()
        for i in layers:
            pos = i.mapToScene(QPointF())
            total = total.united(QRectF(pos.x(), pos.y(), i.width(), i.height()))
        return total.adjusted(4, 4, -4, -4).toRect()

    def grab(bounds, name):
        QTest.qWait(35)
        image = window.grabWindow()
        assert image.width() == window.width() and image.rect().contains(bounds)
        assert image.copy(bounds).save(str(clips / name))

    bounds = region()
    print("2d", bounds, flush=True)
    for index in range(96):
        layer = 48 + index
        view.setSliceIndex(layer)
        wait_until(lambda: view._frame_meta.slice_index == layer and not view.render_pending)
        grab(bounds, f"mr-{index:03d}.png")

    ws.createTab(uid, "MR · 3D T1", "mpr")
    wait_until(lambda: ws.activeLoadState.status == "ready", 10000)
    tab = ws.activeTab
    tab.mprLayout.setLayout("left")
    tab.toolController.activateTool("mpr-layout")

    def settled():
        return (not tab._active_mpr_requests and not tab._dirty_mpr_viewport_ids
                and all(v.loadState == "ready" for v in tab.viewports_by_id.values()))

    wait_until(settled, 10000)
    assert len(tab.viewports_by_id) == 3
    assert all(v.current_window == WindowLevel(200, 454) for v in tab.viewports_by_id.values())
    QTest.qWait(500)
    bounds = region()
    print("mpr", bounds, flush=True)
    for locale in ("zh-CN", "en-US"):
        app.languageController.selectLanguage(locale)
        for theme in ("dark", "graphite", "light"):
            app.settingsController.setValue("appearance", "theme", theme)
            QTest.qWait(320)
            assert window.grabWindow().save(str(output / f"reader-{theme}-{locale}.png"))
        app.settingsController.setValue("appearance", "theme", "dark")
        sidebar, tools = find(window, "sidebarContainer"), find(window, "rightPanel")
        window.setProperty("viewportMaximized", True)
        wait_until(lambda: window.property("maximizedReadingArea") and settled(), 10000)
        QTest.qWait(500)
        assert not sidebar.isVisible() and not tools.isVisible()
        assert region().width() > bounds.width()
        assert window.grabWindow().save(str(output / f"focus-{locale}.png"))
        window.setProperty("viewportMaximized", False)
        wait_until(lambda: not window.property("maximizedReadingArea") and settled(), 10000)
    app.settingsController.setValue("appearance", "theme", "dark")
    QTest.qWait(300)
    angle = 0
    for index in range(120):
        target = radians(27 * (1 - cos(2*pi*index/119)) / 2)
        if index:
            tab._handle_crosshair_rotation_requested(MprPlane.AXIAL, target - angle)
        angle = target
        wait_until(settled, 10000)
        grab(bounds, f"mpr-{index:03d}.png")
    assert not warnings, warnings
