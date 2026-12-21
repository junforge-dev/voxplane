"""Opening state only: ordinary slice/window updates keep the image interactive."""
from voxplane.application.view_capabilities import can_attempt_2d
from voxplane.model import TabType, TwoDViewType
from voxplane.i18n.messages import error_message
from voxplane.i18n import message as _msg
from voxplane.i18n.qt import translated_property as _TextProperty
from PySide6.QtCore import QObject, Property, Signal, Slot


class TabLoadingController(QObject):
    _i18n_errorMessage = Signal()
    _i18n_message = Signal()
    changed = Signal()
    recoveryChanged = Signal()

    def __init__(self, tab):
        super().__init__(tab)
        self._tried = set()
        self.changed.connect(self.recoveryChanged)
        self._expected = set(tab.viewports_by_id)
        self._completed = set()
        self._pending = {}
        self._closed = False
        self._snapshot_pending = False
        self._status = "loading"
        self._error = ""
        self._tag = tab.tagController
        self._volumes = [v for v in tab.viewports_by_id.values() if v.viewportType == "volume"]
        for viewport in self._volumes:
            viewport.loadStateChanged.connect(self.sync_volume)
        if self._tag is not None:
            self._tag.stateChanged.connect(self.sync_tag)

    @property
    def render_ready(self):
        return self._status == "ready"

    @Property(bool, notify=changed)
    def snapshotPending(self):
        return self._snapshot_pending

    def set_snapshot_pending(self, pending):
        # Loading the source can finish before the saved slice, layout and
        # camera have been applied. Only the latter can be presented as ready.
        if not self._closed and self._snapshot_pending != pending:
            self._snapshot_pending = pending
            self.changed.emit()

    @Property(bool, notify=changed)
    def loading(self):
        return self.status == "loading"

    @Property(str, notify=changed)
    def status(self):
        return "loading" if self._snapshot_pending and self.render_ready else self._status

    @_TextProperty(str, notify=_i18n_errorMessage, notify_name='_i18n_errorMessage', source_notify='changed')
    def errorMessage(self):
        return self._error

    @_TextProperty(str, notify=_i18n_message, notify_name='_i18n_message', source_notify='changed')
    def message(self):
        if self._error:
            return self._error
        if self._tag is not None:
            return _msg('text.0437')
        if self._completed and len(self._expected) > 1:
            return _msg('text.0438', value1=len(self._completed), value2=len(self._expected))
        return _msg('text.0439')

    @Slot()
    def finish(self):
        tab = self.parent()
        if hasattr(tab, "cprLoaded") and tab.hasError:
            self._status, self._error = "error", tab.message
        else:
            self._status, self._error = "ready", ""
        self._pending.clear()
        self.changed.emit()

    @Slot()
    def sync_volume(self):
        if self._closed:
            return
        for viewport in self._volumes:
            # Fusion volumes follow their source tab. They never receive
            # a separate VolumeLoadResult to complete a refreshed grid.
            linked = getattr(viewport, "isFusionVolume", False)
            if linked and viewport.loadState == "ready" and self._status != "ready":
                self.finish()
                return
            if viewport.loadState == "loading" and (self._status == "ready" or
                                                    (linked and self._status == "error")):
                self.restart()
            if viewport.loadState == "error":
                self._status, self._error = "error", viewport._error
                self.changed.emit()
                return

    def restart(self):
        self._status, self._error = "loading", ""
        self._completed.clear()
        self.changed.emit()

    @property
    def _workspace(self):
        # The workspace owns the tab and its loading controller. A strong
        # back-reference can defer their destruction into Qt's event loop.
        tab = self.parent()
        return tab.parent() if tab is not None else None

    def _failed_stack(self):
        if (self._closed or self._status != "error" or self._snapshot_pending
                or self._workspace is None or len(self._expected) != 1):
            return None
        tab = self.parent()
        view = tab.activeViewport
        if (tab.tab_config.tab_type == TabType.TWO_D and view is not None
                and view.viewportId in self._expected
                and view.viewport_config.viewport_type == TwoDViewType.STACK):
            return view
        return None

    @Property("QVariantMap", notify=recoveryChanged)
    def recovery(self):
        view = self._failed_stack()
        if view is None:
            return {}
        uid = view.viewport_config.series_uid
        series = self._workspace._series_catalog.get_series(uid)
        if series is None or not 0 <= view.sliceIndex < len(series.instances):
            return {}
        index = view.viewport_config.series_meta.clip_index
        clips = index.clips
        current = index.by_position[view.sliceIndex] if clips else view.sliceIndex
        choices = dict(isClip=bool(clips), failed=current + 1,
                       series=self._workspace.recovery_series(uid))
        if not can_attempt_2d(series):
            return choices
        # A clip is one acquisition. Offer its first source frame once. For
        # still images keep original stack positions, including restricted rows.
        count = len(clips) if clips else len(series.instances)
        for offset in range(1, count):
            number = (current + offset) % count
            target = clips[number].first if clips else number
            item = series.instances[target]
            if item.frame_identity in self._tried or (item.image_facts and item.image_facts.reason):
                continue
            choices.update(number=number + 1, target=target)
            break
        return choices

    @Slot(int)
    def openAlternateImage(self, target):
        # Reject stale actions after a merge, a tab switch or another click.
        if self.recovery.get("target") != target:
            return
        view = self.parent().activeViewport
        # Before the first successful decode the slider has no slice count.
        view.apply_slice_index(target)

    @Slot(str)
    def openAlternateSeries(self, uid):
        if any(row["uid"] == uid for row in self.recovery.get("series", ())):
            self._workspace.activeWorkspace(uid, "2d")

    @Slot(object)
    def observe_request(self, request):
        if not self._closed and self._status != "ready":
            self._pending[request.viewport_id] = request.request_id
            # A montage detail, stack refresh or recovery button can all
            # request a frame in the original failed 2D tab. Track the new
            # identity before notifying observers, even for cached renders.
            if request.viewport_id in self._expected and self._failed_stack() is not None:
                self.restart()

    def accept_result(self, result):
        if (self._closed or self._status != "loading"
                or self._pending.get(result.viewport_id) != result.response_id):
            return
        frames = getattr(result, "frames", (result,))
        self._completed.update(frame.viewport_id for frame in frames)
        if self._expected <= self._completed:
            self._status = "ready"
            self._tried.clear()
            self._pending.clear()
        self.changed.emit()

    def accept_failure(self, failure):
        if (not self._closed and self._status == "loading"
                and self._pending.get(failure.viewport_id) == failure.request_id):
            self._status = "error"
            self._error = error_message(failure.error) or _msg('text.0440')
            if (view := self._failed_stack()) is not None:
                series = self._workspace._series_catalog.get_series(view.viewport_config.series_uid)
                if series is not None and 0 <= view.sliceIndex < len(series.instances):
                    self._tried.add(series.instances[view.sliceIndex].frame_identity)
            self.changed.emit()

    @Slot()
    def sync_tag(self):
        if self._closed or self._status == "ready" or self._tag.loading:
            return
        self._error = self._tag._error
        self._status = "error" if self._error else "ready"
        self.changed.emit()

    def close(self):
        self._closed = True
        self._pending.clear()
