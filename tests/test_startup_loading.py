"""Empty-workspace startup must not load optional native analysis stacks."""
import os
from pathlib import Path
import subprocess
import sys

from PySide6.QtCore import QObject, QMetaObject
from test_dicom_tags import qt_app, wait_until
from test_pacs_qml import scene


def test_startup_defers_dialogs_and_reuses_the_requested_one(scene):
    window, controller, warnings = scene
    names = ("workspaceDocumentDialog", "feedbackDialog", "applicationUpdateDialog",
             "exportDialog", "reportOptionsScroll", "qaBottomActions", "voiBottomActions",
             "compactToolReset")
    assert not [name for name in names if window.findChild(QObject, name)]
    controller.updateController.showDialog.emit()
    dialog = window.findChild(QObject, "applicationUpdateDialog")
    assert dialog and dialog.property("visible")
    assert not window.findChild(QObject, "reportOptionsScroll")
    QMetaObject.invokeMethod(dialog, "close")
    wait_until(lambda: not dialog.property("visible"))
    controller.updateController.showDialog.emit()
    assert dialog.property("visible")
    assert window.findChildren(QObject, "applicationUpdateDialog") == [dialog]
    assert not warnings, warnings


def test_shortcut_snapshot_follows_a_live_remap_without_mutating_old_rows(scene):
    window, app, warnings = scene
    shortcuts = app.shortcutController
    before = shortcuts.bindingSnapshot.toVariantList()
    assert before == shortcuts.bindings
    assert shortcuts.assign("reset", "F")
    after = shortcuts.bindingSnapshot.toVariantList()
    assert after == shortcuts.bindings and before != after
    assert next(row for row in after if row["action"] == "reset")["sequence"] == "F"
    assert window.property("shortcutCaptions").toVariantList() == after
    assert not warnings, warnings


def test_empty_workspace_does_not_initialize_vtk_or_dicom_report_stack():
    root = Path(__file__).resolve().parents[1]
    code = '''
import sys
import tempfile
from pathlib import Path
from PySide6.QtWidgets import QApplication
from voxplane.ui.app_controller import AppController
from voxplane.ui.dicom_image_provider import DicomImageProvider
app = QApplication([])
with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    controller = AppController(DicomImageProvider(), pacs_config_path=root / "pacs.json",
                               pacs_import_root=root / "imports")
    try:
        assert not any(m.startswith("vtkmodules.vtk") for m in sys.modules)
        assert "highdicom" not in sys.modules
        # The empty workspace has not requested a dataset or a decoder.
        assert not ({"pydicom", "gdcm", "_gdcm"} & sys.modules.keys())
        assert controller.workspaceController.tabs == []
        assert controller.exportController.dicomResults is not None
        import threading
        imports = []
        def record(event, args):
            if event == "import" and args[0] == "pydicom":
                imports.append(threading.get_ident())
        sys.addaudithook(record)
        controller.render_service.prepare_decoder()
    finally:
        controller.shutdown()
    assert imports and threading.get_ident() not in imports
    assert "pydicom.pixels" in sys.modules
    assert "highdicom" not in sys.modules
    assert controller.render_service._read_ahead.activeThreadCount() == 0
'''
    result = subprocess.run([sys.executable, "-c", code], cwd=root,
                            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
