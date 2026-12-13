"""A temporary review cursor owned by one stack, separate from editable annotations."""

from PySide6.QtCore import QObject, Property, Signal, Slot


class DocumentReviewController(QObject):
    changed = Signal()

    def __init__(self, view):
        super().__init__(view)
        self._items = ()
        self._index = 0
        for signal in (view.sliceChanged, view.imageSourceChanged, view.loadStateChanged,
                       view.renderRequested, view.viewportSettingsChanged):
            signal.connect(self._sync_frame)

    @Slot()
    def _sync_frame(self):
        if self._items:
            self.changed.emit()

    def open(self, items):
        self._items = items
        self._index = next((i for i, item in enumerate(items) if item.index == self.parent().sliceIndex), 0)
        self.locate()
        self.changed.emit()

    def check_sources(self, changed):
        # Adding a file can reorder the stack or make a previously unique SOP
        # reference ambiguous, even when the current frame has not reloaded.
        uid = self.parent().viewport_config.series_uid
        referenced = {item.sop_uid for item in self._items}
        if any(series.series_instance_uid == uid or
               any(image.sop_instance_uid in referenced for image in series.instances)
               for series in changed):
            self.clear()

    @Slot()
    def clear(self):
        self._items = ()
        self._index = 0
        self.changed.emit()

    @Slot(int)
    def step(self, delta):
        if 0 <= self._index + delta < self.count:
            self._index += delta
            self.locate()
            self.changed.emit()

    @Slot()
    def locate(self):
        if self._items:
            self.parent().setSliceIndex(self._items[self._index].index)

    @Property(int, notify=changed)
    def count(self):
        return len(self._items)

    @Property(int, notify=changed)
    def position(self):
        return self._index + 1 if self._items else 0

    @Property(int, notify=changed)
    def sliceNumber(self):
        return self._items[self._index].index + 1 if self._items else 0

    @Property(str, notify=changed)
    def kind(self):
        return self._items[0].kind if self._items else ""

    @Property(str, notify=changed)
    def label(self):
        if not self.onSource or self.parent().hideSensitiveInfo:
            return ""
        return self._items[self._index].display_label

    @Property(bool, notify=changed)
    def onSource(self):
        if not self._items:
            return False
        view = self.parent()
        frame = view._frame_meta
        item = self._items[self._index]
        if (view.loadState != "ready" or view.render_pending or not frame
                or item.index != frame.slice_index or view.sliceIndex != item.index):
            return False
        meta = frame.instance_meta
        return (item.sop_uid == meta.sop_instance_uid and meta.frame_index is None
                and item.columns == meta.columns and item.rows == meta.rows)

    @Property("QVariantList", notify=changed)
    def points(self):
        if not self.onSource:
            return []
        return [list(p) for p in self._items[self._index].points]
