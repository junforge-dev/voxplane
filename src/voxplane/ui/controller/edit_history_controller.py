"""Bounded per-tab undo history of completed edits, never of render jobs."""
from dataclasses import dataclass

from PySide6.QtCore import QObject, Property, Signal, Slot, QTimer
from PySide6.QtGui import QKeySequence

from voxplane.core.volume_edit_storage import PackedEditMask, StoredEditMask
from voxplane.core.workspace_state import MAX_DOCUMENT_BYTES, dumps, loads
from voxplane.ui.workspace_snapshot import editable_state, edit_signature, apply_edits
from voxplane.i18n import message as _msg
from voxplane.i18n.messages import error_message
from voxplane.i18n.qt import translated_property


@dataclass(frozen=True)
class _VolumeSnapshot:
    data: bytes
    masks: tuple[tuple[str, str, StoredEditMask], ...]

    def __len__(self):
        return len(self.data) + sum(len(record.encoded) for _, _, record in self.masks)


def _snapshot(state):
    # The editable state is a fresh dictionary. Separate immutable compressed
    # layers from its JSON so Undo never unpacks them on the GUI thread.
    masks = []
    reserved = 0
    for key, view in state["views"].items():
        for name in ("crop", "bed"):
            mask = view.get(name)
            if isinstance(mask, PackedEditMask):
                masks.append((key, name, mask.stored))
                reserved += mask.nbytes
                view[name] = None
    if not masks:
        return dumps(state)
    data = dumps(state, reserved_mask_bytes=reserved)
    snapshot = _VolumeSnapshot(data, tuple(masks))
    if len(snapshot) > MAX_DOCUMENT_BYTES:
        raise ValueError(_msg('text.0126'))
    return snapshot


def _restore(snapshot):
    if isinstance(snapshot, _VolumeSnapshot):
        state = loads(snapshot.data)
        for key, name, stored in snapshot.masks:
            state["views"][key][name] = PackedEditMask(stored)
        return state
    return loads(snapshot)


class EditHistoryController(QObject):
    changed = Signal()
    _i18n_error = Signal()

    def __init__(self, tab):
        super().__init__(tab)
        self.tab = tab
        self._undo, self._redo = [], []
        self._error = ""
        self._current = self._signature = None
        self._restoring = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self.capture)
        self.reset()
        for view in tab.viewports_by_id.values():
            self.watch_view(view)
        voi = getattr(tab, "_voi_controller", None)
        if voi is not None:
            voi.editsChanged.connect(self.schedule)
        if hasattr(tab, "snapshotCommitted"):
            tab.snapshotCommitted.connect(self.schedule)

    def watch_view(self, view):
        for name, signal in (("_measure_controller", "measurementsChanged"),
                             ("_text_annotation_controller", "annotationsChanged"),
                             ("_qa_controller", "historyChanged")):
            owner = getattr(view, name, None)
            if owner is not None:
                getattr(owner, signal).connect(self.schedule)
        if hasattr(view, "maskChanged"):
            view.maskChanged.connect(self.schedule)

    @Property(bool, notify=changed)
    def canUndo(self):
        return not self._error and bool(self._undo)

    @translated_property(str, notify=_i18n_error, notify_name='_i18n_error', source_notify='changed')
    def error(self):
        return self._error

    @Property(str, constant=True)
    def undoShortcutText(self):
        return QKeySequence.keyBindings(QKeySequence.StandardKey.Undo)[0].toString(QKeySequence.SequenceFormat.NativeText)

    @Property(str, constant=True)
    def redoShortcutText(self):
        return QKeySequence.keyBindings(QKeySequence.StandardKey.Redo)[0].toString(QKeySequence.SequenceFormat.NativeText)

    @Property(bool, notify=changed)
    def canRedo(self):
        return not self._error and bool(self._redo)

    def reset(self):
        self._timer.stop()
        self._undo.clear()
        self._redo.clear()
        self._current = self._signature = None
        self.capture()
        self.changed.emit()

    # Keep these receivers in the class metaobject. Dynamic per-instance slots
    # leave QML property caches referring to transient PySide metaobjects when
    # tabs/engines are destroyed and another history controller is exposed.
    @Slot()
    @Slot(object)
    def schedule(self, *args):
        if not self._restoring:
            self._timer.start()

    def flush_pending(self) -> bool:
        """Record an edit awaiting the next event loop turn, without processing other events."""
        return not self._timer.isActive() or self.capture()

    @Slot()
    def capture(self):
        self._timer.stop()
        if (self._restoring or getattr(self.tab, "_registration_dragging", False)
                or getattr(self.tab, "registration_pending", False)
                or getattr(self.tab, "_edit_transaction_active", False)):
            return False
        try:
            state = editable_state(self.tab, history=True)
            signature = edit_signature(state)
            snapshot = _snapshot(state) if signature != self._signature else self._current
        except Exception as error:
            self._error = _msg('history.recordFailed', reason=error_message(error))
            self.changed.emit()
            return False
        if signature == self._signature:
            if self._error:
                self._error = ""
                self.changed.emit()
            return True
        if self._current is not None:
            self._undo.append(self._current)
        self._redo.clear()
        self._current, self._signature = snapshot, signature
        self._error = ""
        while len(self._undo) > 100 or sum(map(len, self._undo)) > 64 * 1024**2:
            self._undo.pop(0)
        self.changed.emit()
        return True

    def reindex_stack(self, change) -> set[str]:
        """Remap without adding an undo step and report views still referenced by marks."""
        referenced = set()
        if not self.capture():
            return referenced

        def remap(raw):
            record = _restore(raw)
            change.edits(record)
            # A deleted mark can still be restored. Its coordinates belong
            # to the original sampling grid, even if the live view is empty.
            referenced.update(key for key, view in record["views"].items()
                              if view.get("measurements") or view.get("annotations"))
            return _snapshot(record)

        self._undo = [remap(raw) for raw in self._undo]
        self._redo = [remap(raw) for raw in self._redo]
        self._current = remap(self._current)
        self._signature = edit_signature(_restore(self._current))
        return referenced

    def _apply(self, source, destination):
        if not self.capture():
            return
        if not source:
            return
        before, target = self._current, source[-1]
        self._restoring = True
        try:
            state = _restore(target)
            apply_edits(self.tab, state, previous_signature=self._signature)
            source.pop()
            destination.append(before)
            self._current, self._signature = target, edit_signature(state)
        finally:
            self._restoring = False
            self._timer.stop()
            self.changed.emit()

    @Slot()
    def undo(self):
        if self._native_editor("undo"):
            return
        self._apply(self._undo, self._redo)

    @Slot()
    def redo(self):
        if self._native_editor("redo"):
            return
        self._apply(self._redo, self._undo)

    @staticmethod
    def _native_editor(action):
        from PySide6.QtWidgets import QApplication, QLineEdit, QTextEdit, QPlainTextEdit
        editor = QApplication.focusWidget()
        if isinstance(editor, (QLineEdit, QTextEdit, QPlainTextEdit)):
            getattr(editor, action)()
            return True
        return QApplication.activeModalWidget() is not None

    def dispose(self):
        self._restoring = True
        self._timer.stop()
        # The tab owns its history. Break the Python back-reference on close
        # so the last viewer can release its committed records normally.
        self.tab = None
        self._undo.clear()
        self._redo.clear()
        self._current = self._signature = None
