"""Native QWidget content for the QML WindowContainer; never a second app window."""
from voxplane.i18n.messages import error_message
from voxplane.i18n import message as _msg
import logging
import sys
from time import monotonic

from PySide6.QtCore import QEvent, QTimer, Qt, Slot, QThreadPool
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget, QVBoxLayout, QStackedLayout
from shiboken6 import isValid
from vtkmodules.qt.QVTKRenderWindowInteractor import QVTKRenderWindowInteractor

from voxplane.ui.volume_render_backend import VolumeRenderBackend
from voxplane.ui.cursors import tool_cursor
from voxplane.ui.workers.volume_edit_task import VolumeEditTask
from voxplane.i18n.widgets import QLabel, QPushButton

logger = logging.getLogger(__name__)


class VolumeInteractor(QVTKRenderWindowInteractor):
    def __init__(self, host):
        # QVTK passes winId() to VTK as a native window pointer. Headless Qt
        # plugins provide a synthetic ID, which can crash vtkCocoaRenderWindow.
        platform = QGuiApplication.platformName()
        if platform in ("offscreen", "minimal"):
            raise RuntimeError(f"QT_QPA_PLATFORM={platform}")
        self.host = host
        self._drag_button = Qt.NoButton
        super().__init__(host)
        self.setAcceptDrops(True)

    def _getPixelRatio(self):
        # VTK's default follows the cursor's screen, which can differ from the
        # embedded window's screen on mixed-DPI desktops.
        return self.devicePixelRatioF()

    def event(self, event):
        if event.type() in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop):
            return self._handle_file_drop(event)
        if event.type() == QEvent.NativeGesture:
            kind = event.gestureType()
            if kind == Qt.ZoomNativeGesture:
                owner = self.host.controller._native_owner
                window = owner.window() if owner is not None else None
                if window is None or not window.property("shortcutPopupOpen"):
                    position = event.position()
                    self.host.controller.pinchZoom(1.0 + event.value(), position.x(), position.y(),
                                                   self.width(), self.height())
                event.accept()
                return True
            if kind in (Qt.BeginNativeGesture, Qt.EndNativeGesture):
                event.accept()
                return True
        handled = super().event(event)
        if (event.type() == QEvent.DevicePixelRatioChange and not self.host._disposed
                and getattr(self.host, "vtk_widget", None) is self):
            self.resizeEvent(None)
            self.host._update_cursor()
        return handled

    def _handle_file_drop(self, event):
        # A WindowContainer embeds a native widget above the QML drop area.
        # Handle just this interactor's events and follow its current window.
        event.ignore()
        controller = self.host.controller
        owner = controller._native_owner
        window = owner.window() if owner is not None and isValid(owner) else None
        manager = window.property("windowManager") if window is not None else None
        if (manager is None or self.host._disposed
                or not any(session.activeViewport is controller for session in manager.sessions.values())):
            return True
        panel = manager.app.panelController
        urls = event.mimeData().urls()
        if (not manager.app.pacsController.localEnabled or not event.possibleActions() & Qt.CopyAction
                or not panel.canImportUrls(urls)):
            return True
        if event.type() == QEvent.Drop:
            if not panel.importUrls(urls):
                return True
            manager.showMainWindow()
        event.setDropAction(Qt.CopyAction)
        event.accept()
        return True

    def paintEvent(self, event):
        # Rendering from the native paint callback can deadlock Cocoa when its
        # parent is a QQuickWindow. Render only from the host's coalescing timer.
        if sys.platform == "win32":
            self.host.native_paint()

    def resizeEvent(self, event):
        # winId() can synchronously resize the native widget before VTK has
        # created its interactor. Looking up a missing _Iren via VTK recurses.
        if self.host._disposed or "_Iren" not in self.__dict__:
            return
        super().resizeEvent(event)
        self.host.controller.viewport_resized()
        self.host.request_render()

    def mousePressEvent(self, event):
        if event.button() in (Qt.LeftButton, Qt.RightButton) and self._drag_button == Qt.NoButton:
            self._drag_button = event.button()
            self.setFocus(Qt.MouseFocusReason)
            p = event.position()
            self.host.controller.begin_drag((p.x(), p.y()), (self.width(), self.height()), event.button().value)
            self.host._update_cursor()
            event.accept()

    def mouseDoubleClickEvent(self, event):
        toggle = getattr(self.host.controller, "toggleMaximized", None)
        if event.button() == Qt.LeftButton and toggle is not None:
            self._drag_button = Qt.NoButton
            self.host.controller.cancel_drag()
            toggle()
            self.host._update_cursor()
            event.accept()
        else:
            self.mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_button != Qt.NoButton and event.buttons() & self._drag_button:
            p = event.position()
            self.host.controller.update_drag((p.x(), p.y()))
            event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag_button != Qt.NoButton and event.button() == self._drag_button:
            self._drag_button = Qt.NoButton
            p = event.position()
            self.host.controller.update_drag((p.x(), p.y()))
            self.host.controller.end_drag()
            self.host._update_cursor()
            event.accept()

    def wheelEvent(self, event):
        self.host.controller.wheel_zoom(event.angleDelta().y(), event.pixelDelta().y())
        event.accept()

    def keyPressEvent(self, event):
        QWidget.keyPressEvent(self, event)

    def keyReleaseEvent(self, event):
        QWidget.keyReleaseEvent(self, event)

    def focusOutEvent(self, event):
        # Focus loss must never commit an unfinished stroke. A crop already
        # dispatched on mouse release continues independently of keyboard focus.
        self._drag_button = Qt.NoButton
        # Windows may deliver this after controller destruction but before the
        # native child's deleteLater event has run.
        if not self.host._disposed:
            self.host.controller.cancel_drag()
            self.host._update_cursor()
        super().focusOutEvent(event)


class VolumeViewportHost(QWidget):
    def __init__(self, controller, backend_factory=VolumeRenderBackend):
        super().__init__(None, Qt.FramelessWindowHint)
        self.controller = controller
        self._active = False
        self._disposed = False
        self._dirty = False
        self._interactive = False
        self._prepared_key = None
        self._presented_key = None
        self._export_ready = False
        self._preparing_key = None
        self._prepare_token = 0
        self._prepare_task = None
        self._mask_token = 0
        self._mask_task = None
        self._pending_mask = None
        self._exposed_windows = set()
        self._surface_wait_started = None
        self._rendering = False
        self._last_draw = 0.0
        self.setAttribute(Qt.WA_NativeWindow)
        # Mark an explicit initial size so QWidget.show() cannot replace the
        # container's geometry with a sizeHint when first attached.
        self.resize(640, 480)
        self._apply_theme()
        from voxplane.ui.controller import appearance_controller
        appearance = appearance_controller.current_appearance()
        if appearance is not None:
            appearance.changed.connect(self._apply_theme)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._render)
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(160)
        self._settle.timeout.connect(lambda: self.request_render(False))
        self.stack = QStackedLayout(self)
        self.stack.setContentsMargins(0, 0, 0, 0)
        self.status_page = QWidget(self)
        self.status_page.setObjectName("volumeStatusPage")
        status_layout = QVBoxLayout(self.status_page)
        status_layout.addStretch()
        self.message = QLabel(_msg('text.0008'), self.status_page)
        self.message.setWordWrap(True)
        self.message.setAlignment(Qt.AlignCenter)
        self.message.hide()
        self._feedback_pending = False
        self._feedback_timer = QTimer(self)
        self._feedback_timer.setSingleShot(True)
        self._feedback_timer.setInterval(300)
        self._feedback_timer.timeout.connect(
            lambda: self.message.setVisible(self._feedback_pending and not self._disposed))
        status_layout.addWidget(self.message)
        self.close_button = QPushButton(_msg('text.0897'), self.status_page)
        self.close_button.clicked.connect(controller.closeTab)
        status_layout.addWidget(self.close_button, alignment=Qt.AlignCenter)
        status_layout.addStretch()
        self.stack.addWidget(self.status_page)
        self.vtk_widget = VolumeInteractor(self)
        self.stack.addWidget(self.vtk_widget)
        self.backend = backend_factory(self.vtk_widget)
        self.winId()
        self.windowHandle().installEventFilter(self)
        self.vtk_widget.windowHandle().installEventFilter(self)
        controller.stateChanged.connect(self._state_changed)
        controller.displayStateChanged.connect(self._state_changed)
        controller.maskChanged.connect(self._mask_changed)
        controller.editStateChanged.connect(self._update_export_readiness)
        controller.selectionChanged.connect(self._selection_changed)
        controller.loadStateChanged.connect(self.sync_status)
        controller.activeInteractionChanged.connect(self._update_cursor)
        if hasattr(controller, "referenceChanged"):
            controller.referenceChanged.connect(self._reference_changed)
        self._update_cursor()

    def _apply_theme(self):
        from voxplane.ui.controller.appearance_controller import current_colors
        colors = current_colors()
        # Keep the native image surface dark; status chrome follows the app.
        self.setStyleSheet(
            "QWidget { background: %s; color: %s; }"
            "QWidget#volumeStatusPage, QWidget#volumeStatusPage QLabel { background: %s; color: %s; }"
            "QPushButton { padding: 8px 20px; background: %s; color: %s; border-radius: 4px; }"
            "QPushButton:hover { background: %s; }"
            "QPushButton:pressed { background: %s; }"
            "QPushButton:disabled { background: %s; color: %s; }"
            % tuple(colors[key] for key in (
                "intensityBlack", "overlayText", "panelBackground", "textPrimary",
                "controlBackground", "textPrimary", "controlHover", "controlPressed",
                "controlDisabled", "textDisabled")))

    def _reference_changed(self):
        if not self._disposed:
            self.request_render(True)

    def _update_cursor(self):
        interaction = (self.controller._drag[-1] if self.controller._drag is not None
                       else self.controller.activeInteraction)
        kind = {"pan": "pan", "zoom": "zoom", "window": "window",
                "volume:crop": "volume-crop", "volume:rotate": "rotate-3d"}.get(
                    interaction or "window")
        self.vtk_widget.setCursor(tool_cursor(kind, self.vtk_widget.devicePixelRatioF())
                                  if kind else Qt.ArrowCursor)

    def _selection_changed(self):
        if self._disposed:
            return
        self.backend.set_selection(self.controller.selection_points, self.controller._selection_size)
        self.request_render()

    def _state_changed(self):
        self.request_render(True)
        self._settle.start()

    def defer_presentation(self):
        """A direct capture can discover a texture change before the next timer."""
        self._presented_key = None
        self._update_export_readiness()
        self.request_render()

    def _cancel_mask(self):
        self._mask_token += 1
        if self._mask_task is not None:
            self._mask_task.cancel()
            self._mask_task = None
        self._pending_mask = None
        self.controller.set_mask_pending(False)

    def _mask_changed(self):
        if self._disposed:
            return
        if not self._active or not self.data_ready:
            self._presented_key = None
        self._cancel_mask()
        if self._active and self.data_ready:
            self._prepare_mask()
        self._state_changed()

    def _prepare_mask(self):
        if self._mask_task is not None:
            return True
        mask = self.controller.render_mask
        if mask is None:
            return False
        request = self.backend.mask_preparation_request(mask)
        if request is None:
            return False
        function, args = request
        self._mask_token += 1
        task = VolumeEditTask(self._mask_token, "mask", function, *args)
        task.signals.finished.connect(self._mask_finished, Qt.QueuedConnection)
        self._mask_task = task
        self._pending_mask = mask
        self._presented_key = None
        self.controller.set_mask_pending(True)
        if self._mask_task is task:
            QThreadPool.globalInstance().start(task)
        return True

    @Slot(int, str, object, object)
    def _mask_finished(self, token, kind, pixels, error):
        if self._disposed or token != self._mask_token or self._mask_task is None:
            return
        mask, self._pending_mask = self._pending_mask, None
        self._mask_task = None
        if not self.data_ready or not self._active or mask is not self.controller.render_mask:
            self.controller.set_mask_pending(False)
            self.sync_status()
            return
        if error:
            self.controller.render_failed(error)
            return
        try:
            # Bind to VTK only on the GUI thread. Keep capture disabled until
            # the native window has actually drawn this mask.
            self.backend.install_edit_mask(mask, pixels)
            self.request_render()
        except Exception as error:
            logger.exception("Could not install VTK mask")
            self.controller.render_failed(error_message(error))

    def set_active(self, active):
        if self._disposed:
            return
        self._active = active
        if active:
            # WindowContainer must attach the native window before QWidget.show().
            # Do not fetch parent() into Python: PySide can parent the returned
            # QQuickWindow wrapper to this child and invalidate it on disposal.
            if not self.windowHandle().isTopLevel():
                self.show()
                self.sync_status()
                self.request_render()
        else:
            self._cancel_mask()
            self._surface_wait_started = None
            self._set_wait_feedback(False)
            self._timer.stop()
            self._settle.stop()
            self.hide()
        self._update_export_readiness()

    def _update_export_readiness(self):
        ready = self.controller.exportReady
        if ready != self._export_ready:
            self._export_ready = ready
            self.controller.exportReadinessChanged.emit()

    def _set_wait_feedback(self, waiting):
        waiting = bool(waiting and self._active and not self._disposed)
        if waiting == self._feedback_pending:
            return
        self._feedback_pending = waiting
        self._feedback_timer.stop()
        self.message.hide()
        if waiting:
            self._feedback_timer.start()

    def _cancel_preparation(self):
        self._cancel_mask()
        self._prepare_token += 1
        if self._prepare_task is not None:
            self._prepare_task.cancel()
            self._prepare_task = None
        self._preparing_key = None

    def sync_status(self):
        if self._disposed:
            return
        self._update_export_readiness()
        if self.controller.loadState == "ready":
            key = self.backend.preparation_key(self.controller.volume)
            if key == self._prepared_key:
                if self._prepare_task is not None:
                    self._cancel_preparation()
                self._set_wait_feedback(False)
                self.stack.setCurrentWidget(self.vtk_widget)
                self.request_render()
                return
            if (self._prepared_key is None and self._active
                    and self.backend.needs_texture_probe(self.controller.volume)):
                # The actual device limit is available only on the exposed VTK
                # child. There are no previous pixels on this first attachment.
                if self._prepare_task is not None:
                    self._cancel_preparation()
                self.stack.setCurrentWidget(self.vtk_widget)
                self.request_render()
                return
            # During temporal playback retain the last completed 3D frame
            # while preparing the next phase. Showing the loading page for
            # every phase makes the native surface flash throughout playback.
            owner = getattr(self.controller, "_layout_owner", None)
            keep_frame = (owner is not None and owner.tab.temporalPlayback
                          and self._presented_key is not None)
            if not keep_frame:
                self.stack.setCurrentWidget(self.status_page)
            self.message.setText(_msg('text.0011'))
            self._set_wait_feedback(not keep_frame)
            self.close_button.setVisible(False)
            if not self._active or key == self._preparing_key:
                return
            self._cancel_preparation()
            self._preparing_key = key
            function, args = self.backend.preparation_request(self.controller.volume)
            task = VolumeEditTask(self._prepare_token, "prepare", function, *args)
            task.signals.finished.connect(self._preparation_finished, Qt.QueuedConnection)
            self._prepare_task = task
            QThreadPool.globalInstance().start(task)
        else:
            self._cancel_preparation()
            self.stack.setCurrentWidget(self.status_page)
            failed = self.controller.loadState == "error"
            self._set_wait_feedback(not failed)
            if failed:
                self.message.show()
            self.message.setText(_msg('text.0010')+self.controller.errorMessage
                                 if failed else _msg('text.0011'))
            self.close_button.setVisible(failed)

    @Slot(int, str, object, object)
    def _preparation_finished(self, token, kind, prepared, error):
        if self._disposed or token != self._prepare_token:
            return
        key, self._preparing_key = self._preparing_key, None
        self._prepare_task = None
        if (self.controller.loadState != "ready"
                or key != self.backend.preparation_key(self.controller.volume)):
            self.sync_status()
            return
        if error:
            self.controller.render_failed(error)
            return
        try:
            self.backend.set_volume(self.controller.volume, prepared)
            self.controller.cache_window_range(prepared)
            self._prepared_key = key
            self._set_wait_feedback(False)
            self.stack.setCurrentWidget(self.vtk_widget)
            self.request_render()
        except Exception as error:
            logger.exception("Could not prepare VTK volume")
            self.controller.render_failed(error_message(error))

    @property
    def data_ready(self):
        return (not self._disposed and self.controller.loadState == "ready"
                and self._prepared_key == self.backend.preparation_key(self.controller.volume))

    @property
    def frame_ready(self):
        """The current volume has reached the native render window, not just VTK."""
        return self.data_ready and self._presented_key == self._prepared_key

    def request_render(self, interactive=False):
        if self._disposed:
            return
        self._dirty = True
        self._interactive = interactive
        if self._active and not self._timer.isActive():
            self._timer.start()

    def native_paint(self):
        # Some Windows drivers discard the backing buffer while occluded.
        # Never draw inside WM_PAINT, and ignore immediate swap-generated paints.
        if not self._rendering and monotonic() - self._last_draw > .1:
            self.request_render()

    def _presentation_window_exposed(self):
        # On Windows the VTK child can cover its entire host. Qt then reports
        # the host as unexposed even while the child is visible on screen.
        owner = self.controller._native_owner
        if sys.platform == "win32" and owner is not None:
            # Read the QML boolean rather than taking a Python wrapper for the
            # owner's QQuickWindow across page destruction and reattachment.
            return bool(owner.property("presentationWindowVisible"))
        return self.windowHandle().isExposed()

    def surface_ready(self):
        child = self.vtk_widget.windowHandle()
        return (self._presentation_window_exposed() and child is not None
                and child.isExposed() and self.vtk_widget.isVisible()
                and self.vtk_widget.width() > 0 and self.vtk_widget.height() > 0)

    def sync_reference(self):
        """Use the current MPR frame and preferences for a queued draw or a direct capture."""
        owner = getattr(self.controller, "_layout_owner", None)
        if owner is not None:
            from voxplane.ui.mpr_reference_overlay import MprReferenceOverlay
            if not hasattr(self.backend, "mpr_reference"):
                self.backend.mpr_reference = MprReferenceOverlay(self.backend.renderer)
            settings = owner._tools.settingsController.values["crosshair"]
            self.backend.mpr_reference.configure_title(
                owner._tools.settingsController.values["corners"], owner.reference_title)
            self.backend.mpr_reference.update(self.controller.volume.geometry,
                owner.tab._target_mpr_state, owner.referenceMode,
                [settings[key + "Color"] for key in ("axial", "coronal", "sagittal")])

    def _render(self):
        if (self._disposed or not self._active or not self._dirty
                or self.controller.loadState != "ready"):
            return
        probe = self._prepared_key is None and self.backend.needs_texture_probe(self.controller.volume)
        if not probe and self._prepared_key != self.backend.preparation_key(self.controller.volume):
            self.sync_status()
            return
        if not self.surface_ready():
            # Native child creation/reparenting may lag behind QML polish.
            # Keep the pending frame, and bound retries on a visible parent.
            now = monotonic()
            if not self._presentation_window_exposed():
                self._surface_wait_started = None
                return  # the next expose resumes rendering after minimization
            if self._surface_wait_started is None:
                self._surface_wait_started = now
            if now - self._surface_wait_started >= 15:
                self.controller.render_failed(_msg('volume.surfaceUnavailable'))
            else:
                self._timer.start(100)
            return
        self._surface_wait_started = None
        self._timer.setInterval(16)
        self._dirty = False
        self._rendering = True
        try:
            if probe:
                self.backend.probe_texture_capacity(self.controller.volume)
                self.sync_status()
                return
            if self._prepare_mask():
                return
            self.sync_reference()
            drawn = self.backend.render(self.controller.state, self._interactive, self.controller.display_state,
                                        self.controller.render_mask)
            if drawn is False:
                self.sync_status()
                return
            self._presented_key = self._prepared_key
            self.controller.set_mask_pending(False)
            self._update_export_readiness()
        except Exception as error:
            logger.exception("VTK rendering failed")
            self.controller.render_failed(error_message(error))
        finally:
            self._rendering = False
            self._last_draw = monotonic()

    def eventFilter(self, watched, event):
        if not self._disposed and event.type() == QEvent.Expose:
            # Cocoa can emit Expose after every buffer swap. Scheduling a
            # render for every such event creates an endless redraw loop.
            # State/resize changes already request their own renders.
            if watched.isExposed():
                if watched not in self._exposed_windows:
                    self._exposed_windows.add(watched)
                    self.request_render()
            else:
                self._exposed_windows.discard(watched)
            self._update_export_readiness()
        return super().eventFilter(watched, event)

    def dispose(self):
        if self._disposed:
            return
        self._disposed = True
        self._set_wait_feedback(False)
        self._cancel_preparation()
        self._exposed_windows.clear()
        self._timer.stop()
        self._settle.stop()
        self.controller.stateChanged.disconnect(self._state_changed)
        self.controller.displayStateChanged.disconnect(self._state_changed)
        self.controller.maskChanged.disconnect(self._mask_changed)
        self.controller.editStateChanged.disconnect(self._update_export_readiness)
        self.controller.selectionChanged.disconnect(self._selection_changed)
        self.controller.loadStateChanged.disconnect(self.sync_status)
        self.controller.activeInteractionChanged.disconnect(self._update_cursor)
        if hasattr(self.controller, "referenceChanged"):
            self.controller.referenceChanged.disconnect(self._reference_changed)
        self.vtk_widget.DestroyTimer(None, None)
        self.backend.dispose()
        self.hide()
        self.deleteLater()
