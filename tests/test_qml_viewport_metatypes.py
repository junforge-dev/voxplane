"""Replacing live viewports must keep their inherited interface visible to QML."""
import gc
from dataclasses import replace
from uuid import uuid4

from PySide6.QtQml import QQmlEngine, QJSValue
from shiboken6 import delete, getCppPointer

from voxplane.model import MprPlane, TwoDViewType
from voxplane.ui.controller.tab.two_d_tab_controller import PlaneViewportController
from voxplane.ui.controller.viewport.image_2d.stack_viewport_controller import StackViewportController
from test_compare_2d import comparison
from test_pet_fusion import paired_series
from test_dicom_tags import qt_app
from test_two_d_layout import open_scene


def test_replaced_viewports_keep_qml_properties_and_resize_slot(comparison):
    app, records = comparison
    tab, _ = open_scene(app, records)
    template = tab.activeViewport.viewport_config
    engine = QQmlEngine()
    try:
        for index in range(100):
            plane = index % 2 == 1
            controller = PlaneViewportController if plane else StackViewportController
            kind = MprPlane.AXIAL if plane else TwoDViewType.STACK
            view = controller(replace(template, viewport_id=str(uuid4()), viewport_type=kind),
                              tab.toolController, parent=tab)
            try:
                # QML caches type interfaces by metaobject address. A per-instance
                # dynamic type can reuse a deleted type's cached interface.
                assert getCppPointer(view.metaObject()) == getCppPointer(type(view).staticMetaObject), index
                roi = engine.newQObject(view.measurementController)
                assert not roi.property('measurementItems').isUndefined(), index
                annotations = engine.newQObject(view._text_annotation_controller)
                assert not annotations.property('annotationItems').isUndefined(), index
                wrapped = engine.newQObject(view)
                assert wrapped.property('viewportType').toString() == ('axial' if plane else 'stack'), index
                resize = wrapped.property('setViewportSize')
                assert resize.isCallable(), index
                result = resize.call([QJSValue(320), QJSValue(240)])
                assert not result.isError(), result.toString()
                assert (view._state.width, view._state.height) == (320, 240)
                assert wrapped.property('viewportId').toString() == view.viewportId, index
                assert not wrapped.property('overlayInfo').isUndefined(), index
                assert not wrapped.property('settingsController').isUndefined(), index
            finally:
                view.shutdown()
                delete(view)
                del view
            del wrapped, resize, result, roi, annotations
            gc.collect()
    finally:
        delete(engine)


def test_palette_signal_connections_keep_declared_pet_interfaces(qt_app, paired_series):
    from voxplane.core.pet_reconstruction import PetReconstructor
    from voxplane.core.volume_manager import VolumeManager
    from voxplane.ui.controller.workspace_controller import WorkspaceController
    from voxplane.ui.dicom_image_provider import DicomImageProvider

    catalog, ct, pet = paired_series
    workspace = WorkspaceController(catalog, DicomImageProvider())
    requests = []
    workspace.renderRequested.connect(requests.append)
    try:
        workspace.createTab(pet.series_instance_uid, "PT", "3d")
        pet_view = workspace.activeViewport
        workspace.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
        source = workspace.activeTab
        source.handleRenderResult(PetReconstructor(catalog, VolumeManager()).render(requests[-1]))
        source.openVolumeView()
        assert workspace.activeViewport.isFusionVolume
        for obj in (pet_view, workspace.activeViewport, source, *source.viewports_by_id.values()):
            meta = obj.metaObject()
            declared = type(obj).staticMetaObject
            extra = [bytes(meta.method(i).methodSignature()) for i in range(declared.methodCount(), meta.methodCount())]
            assert getCppPointer(meta) == getCppPointer(declared), (type(obj).__name__, extra)
    finally:
        workspace.shutdown()
