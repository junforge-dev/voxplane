from __future__ import annotations

import os
from pathlib import Path
from PySide6.QtCore import Property, QObject, Signal, Slot, QCoreApplication, qVersion
from voxplane.ui.controller.settings_controller import SettingsController
from voxplane.ui.controller.series_export_controller import SeriesExportController

from voxplane.ui.controller.pacs_controller import PacsController
from voxplane.core.volume_manager import VolumeManager
from voxplane.model import DicomSeriesRecord
from voxplane.service.render_serivce import RenderService
from voxplane.ui.controller.panel_controller import  PanelController
from voxplane.ui.controller.workspace_controller import WorkspaceController
from voxplane.application.series_catalog import SeriesCatalog
from voxplane.i18n import message as _msg


def _configure_qml_gc(version: str) -> None:
    # QTBUG-152364: transferring a page between incremental GC steps can
    # lose a live object's QML properties. Finish each collection in one
    # pass on Qt 6.11. Set this before constructing the first QML engine.
    if version.startswith("6.11."):
        os.environ.setdefault("QV4_GC_TIMELIMIT", "0")


class AppController(QObject):
    statusMessageChanged = Signal()
    scanningChanged = Signal()
    summaryTextChanged = Signal()
    seriesItemsChanged = Signal()

    def __init__(self, image_provider, *, pacs_config_path=None, pacs_import_root=None, settings_path=None) -> None:
        super().__init__()
        _configure_qml_gc(qVersion())
        self._shutdown_started = False
        self._native_window_chrome = None
        self._native_window_chromes = {}
        self._file_drop_filter = None
        self._status_message = "Ready"
        self._image_provider = image_provider
        self._summary_text = "No DICOM folder loaded"
        self._series_items = []
        self._series_info: dict[str, DicomSeriesRecord] = {}
        self._series_catalog = SeriesCatalog()
        if settings_path is None and pacs_config_path is not None:
            settings_path = Path(pacs_config_path).with_name("display-settings.json")
        self._settings_controller = SettingsController(self, path=settings_path)
        from voxplane.ui.controller.shortcut_controller import ShortcutController
        self._shortcut_controller = ShortcutController(self._settings_controller, self)
        from voxplane.settings.dialog_locations import DialogLocations
        self._dialog_locations = DialogLocations(
            self._settings_controller._path.with_name("dialog-locations.json")
            if self._settings_controller._path else None)
        self._dialog_locations.activate()
        from voxplane.ui.controller.appearance_controller import AppearanceController
        from voxplane.ui.controller.language_controller import LanguageController
        self._appearance_controller = AppearanceController(self._settings_controller, self)
        language_root = Path(settings_path).parent / "languages" if settings_path else (False if settings_path is False else None)
        self._language_controller = LanguageController(self._settings_controller, self, root=language_root)
        self._language_controller.changed.connect(self._shortcut_controller.refreshLabels)
        self._workspace_controller = WorkspaceController(self._series_catalog,self._image_provider,parent= self)
        self._series_export_controller = SeriesExportController(
            self._series_catalog, self._settings_controller, self,
            image_provider=image_provider, workspace=self._workspace_controller)
        self._panel_controller = PanelController(parent=self, series_catalog=self._series_catalog, image_provider=image_provider,
            import_blocker=lambda: self._series_import_blocker("local"),
            favorite_path=(self._settings_controller._path.with_name("favorite-directories.json")
                           if self._settings_controller._path else None),
            recent_path=(self._settings_controller._path.with_name("recent-image-paths.json")
                         if self._settings_controller._path else None))
        from voxplane.ui.controller.window_manager import WindowManager
        self._window_manager = WindowManager(self, self._workspace_controller)
        self._export_controller = self._window_manager.mainWorkspace.exportController
        self._pacs_controller = PacsController(self, config_path=pacs_config_path, import_root=pacs_import_root,
            series_catalog=self._series_catalog, import_blocker=lambda: self._series_import_blocker("pacs"))
        self._panel_controller.seriesChanged.connect(self._workspace_controller.check_review_sources)
        self._pacs_controller.importStarted.connect(self._panel_controller.preparePacsImport)
        self._pacs_controller.imported.connect(self._panel_controller.acceptPacsImport)
        self._volume_manager = VolumeManager()
        self.render_service = RenderService(self._series_catalog, self._volume_manager, self)
        from voxplane.ui.controller.local_segmentation_controller import LocalSegmentationController
        self._local_segmentation_controller = LocalSegmentationController(
            self._settings_controller, self._series_catalog, self,
            cache=(False if settings_path is False else Path(settings_path).parent / "local-segmentation" if settings_path else None))
        from voxplane.ui.controller.ct_analysis_controller import CtAnalysisController
        self._ct_analysis_controller = CtAnalysisController(self._series_catalog, self._local_segmentation_controller, self,
            root=Path(settings_path).parent / "ai-tools" if settings_path else None)
        from voxplane.ui.controller.ct_batch_controller import CtBatchController
        self._ct_batch_controller = CtBatchController(self,
            root=Path(settings_path).parent / "ct-batches" if settings_path else None,
            tools_root=self._ct_analysis_controller.root)
        self._signal_connect()
        from voxplane.ui.file_drop_filter import NativeFileDropFilter
        self._file_drop_filter = NativeFileDropFilter(self)
        from voxplane.ui.controller.workspace_document_controller import WorkspaceDocumentController
        self._workspace_document_controller = WorkspaceDocumentController(self, settings_path=settings_path)
        self._ct_analysis_controller.resultsChanged.connect(self._workspace_document_controller.mark_dirty)
        from voxplane.ui.controller.workspace_results_controller import WorkspaceResultsController
        self._workspace_results = WorkspaceResultsController(self)
        self._workspace_results.batchRequested.connect(self._prepare_result_batch)
        from voxplane.ui.controller.update_controller import UpdateController
        self._update_controller = UpdateController(self._settings_controller, self,
            cache=Path(settings_path).parent / "updates" if settings_path else None)
        from voxplane.ui.controller.feedback_controller import FeedbackController
        self._feedback_controller = FeedbackController(self._settings_controller, self)
        # The workspace document event filter handles save/discard/cancel for all
        # windows before accepting this normal Qt quit request.
        self._update_controller.exitRequested.connect(QCoreApplication.quit)

    @Slot(object)
    def _prepare_result_batch(self, selected):
        from functools import partial
        from voxplane.ui.ct_batch_selection import write_selection

        batch = self._ct_batch_controller
        catalog = self._series_catalog.snapshot()
        batch.prepareSelection(partial(write_selection, batch.root, catalog, selected))

    def _series_import_blocker(self, source):
        document = getattr(self, "_workspace_document_controller", None)
        if document is not None and document.restoring:
            return _msg("import.waitForWorkspace")
        if source == "pacs" and self._panel_controller.scanning:
            return _msg("import.waitForLocal")
        pacs = getattr(self, "_pacs_controller", None)
        if source == "local" and pacs is not None and not pacs.localEnabled:
            return _msg("favorites.localDisabled")
        if source == "local" and pacs is not None and pacs.busy and pacs.operation == "import":
            return _msg("import.waitForPacs")
        return ""


    @Slot(QObject)
    def configureNativeWindow(self, window):
        from PySide6.QtQml import qmlEngine
        self._language_controller.attach_engine(qmlEngine(window))
        self._configure_native_window(window, custom_title=True)

    @Slot(QObject)
    def configureNativeDialogWindow(self, window):
        self._configure_native_window(window, custom_title=False)

    def _configure_native_window(self, window, *, custom_title):
        from PySide6.QtGui import QWindow
        from voxplane.infrastructure.native_window import NativeWindowChrome
        if isinstance(window, QWindow) and window not in self._native_window_chromes:
            chrome = NativeWindowChrome(window, window, custom_title=custom_title)
            self._native_window_chromes[window] = chrome
            window.destroyed.connect(lambda: self._native_window_chromes.pop(window, None))
            if custom_title and self._native_window_chrome is None:
                self._native_window_chrome = chrome

    def _signal_connect(self):
        #  监听切换series
        self._panel_controller.tabCreateRequested.connect(
            self._workspace_controller.activeWorkspace
        )
        self._panel_controller.fusionCreateRequested.connect(self._workspace_controller.createFusionTab)
        self._panel_controller.compareController.openRequested.connect(self._workspace_controller.createCompareTab)
        self._panel_controller.compareController.mprOpenRequested.connect(self._workspace_controller.createMprCompareTab)

        self._panel_controller.compareController.multiOpenRequested.connect(self._workspace_controller.createMultiCompareTab)
        # renderService接收渲染请求。
        self._workspace_controller.renderRequested.connect(
            self.render_service.submit
        )
        self._workspace_controller.renderCancelled.connect(self.render_service.cancel)
        # workspace接收渲染结果
        self.render_service.rendered.connect(
            self._workspace_controller.handleRenderResult
        )
        self.render_service.failed.connect(
            self._workspace_controller.handleRenderFailure
        )


    @Property(QObject, constant=True)
    def windowManager(self):
        return self._window_manager

    @Property(QObject, constant=True)
    def seriesExportController(self):
        return self._series_export_controller

    @Property(QObject, constant=True)
    def appearanceController(self):
        return self._appearance_controller

    @Property(QObject, constant=True)
    def languageController(self):
        return self._language_controller

    @Property(QObject, constant=True)
    def localSegmentationController(self):
        return self._local_segmentation_controller

    @Property(QObject, constant=True)
    def ctBatchController(self):
        return self._ct_batch_controller

    @Property(QObject, constant=True)
    def ctAnalysisController(self):
        return self._ct_analysis_controller

    @Property(QObject, constant=True)
    def feedbackController(self):
        return self._feedback_controller

    @Property(QObject, constant=True)
    def updateController(self):
        return self._update_controller

    @Property(QObject, constant=True)
    def shortcutController(self):
        return self._shortcut_controller

    @Property(QObject, constant=True)
    def settingsController(self):
        return self._settings_controller

    @Property(QObject, constant=True)
    def panelController(self) -> QObject:
        return self._panel_controller

    @Property(QObject, constant=True)
    def pacsController(self) -> QObject:
        return self._pacs_controller

    @Property(QObject, constant=True)
    def exportController(self):
        return self._export_controller

    @Property(QObject, constant=True)
    def workspaceResults(self):
        return self._workspace_results

    @Property(QObject, constant=True)
    def workspaceDocumentController(self):
        return self._workspace_document_controller

    @Slot()
    def shutdown(self) -> None:
        # Both Qt's aboutToQuit and the exception-safe exit path reach here.
        if self._shutdown_started:
            return
        self._shutdown_started = True
        self._ct_batch_controller.shutdown()
        self._ct_analysis_controller.shutdown()
        self._local_segmentation_controller.shutdown()
        self._shortcut_controller.cancelRecording()
        self._feedback_controller.shutdown()
        self._update_controller.shutdown()
        self._dialog_locations.deactivate()
        self._workspace_results.shutdown()
        self._workspace_document_controller.shutdown()
        self._series_export_controller.shutdown()
        self._window_manager.shutdown()
        self._pacs_controller.shutdown()
        self._panel_controller.shutdown()
        self._workspace_controller.shutdown()
        self.render_service.shutdown()
        self._panel_controller.cleanup_imports()
        self._workspace_document_controller.cleanup_imports()
        if self._file_drop_filter is not None:
            self._file_drop_filter.shutdown()
        self._language_controller.shutdown()

    @Property(QObject, constant=True)
    def workspaceController(self) -> QObject:
        return self._workspace_controller
