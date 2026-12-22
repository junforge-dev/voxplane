"""Recent paths are committed only after the existing local scan succeeds."""
from copy import copy
from functools import partial
from itertools import chain

from PySide6.QtCore import QObject, Property, QThreadPool, Signal, Slot

from voxplane.i18n import message as _msg
from voxplane.i18n.qt import translated_property
from voxplane.settings.favorite_directories import path_key
from voxplane.settings.recent_image_paths import RecentImagePathsStore, MAX_RECENT_PATHS


def _write_record(store, items, directory, completed):
    # The replacement is private to the writer until the atomic commit succeeds.
    # Don't propagate a filesystem exception containing patient paths to the UI.
    try:
        store.save(items, directory)
    except Exception:
        # An uncaught exception in a pool job would leave the import waiting
        # for a result which never arrives.
        store = None
    completed.emit(store)


class RecentImagePathsController(QObject):
    changed = Signal()
    messageChanged = Signal()
    recordFinished = Signal()
    _written = Signal(object)
    _i18n_message = Signal()

    def __init__(self, parent=None, path=None):
        super().__init__(parent)
        self._store = RecentImagePathsStore(path)
        self._message = ''
        self._recording = self._closing = False
        self._pool = QThreadPool(self)
        self._written.connect(self._record_written)

    @Property('QVariantList', notify=changed)
    def items(self):
        return list(self._store.items)

    @property
    def last_directory(self):
        return self._store.directory

    def directory_flag(self, path):
        return self._store.directory_flags.get(path)

    @translated_property(str, notify=_i18n_message, notify_name='_i18n_message', source_notify='messageChanged')
    def message(self):
        return self._message

    def _commit(self, items, directory, store=None):
        if self._closing or self._recording:
            return False
        if store is None:
            store = self._store
        try:
            store.save(items, directory)
        except (OSError, ValueError, RuntimeError):
            return self._notify(False)
        self._store = store
        return self._notify(True)

    def _notify(self, success):
        if not success:
            self._message = _msg('recent.saveFailed')
            self.messageChanged.emit()
            return False
        self._message = ''
        self.changed.emit()
        self.messageChanged.emit()
        return True

    @property
    def recording(self):
        return self._recording

    @property
    def save_error(self):
        """Message token for the import summary, independent of the current locale."""
        return self._message

    def record(self, paths, directory, *, directories):
        """Accept canonical scan inputs. A disk write finishes via recordFinished."""
        if self._closing or self._recording or not paths:
            return
        seen, items = set(), []
        store = copy(self._store)
        store.directory_flags = self._store.directory_flags.copy()
        for index, path in enumerate(chain(paths, self._store.items)):
            key = path_key(path)
            if key not in seen:
                seen.add(key)
                items.append(path)
                if index < len(paths):
                    store.directory_flags[path] = path in directories
                if len(items) == MAX_RECENT_PATHS:
                    break
        if store.path is None:
            self._commit(items, directory, store)
            return
        self._recording = True
        self._pool.start(partial(_write_record, store, items, directory, self._written))

    @Slot(object)
    def _record_written(self, store):
        if self._closing:
            return
        if store is not None:
            self._store = store
        self._notify(store is not None)
        self._recording = False
        self.recordFinished.emit()

    def shutdown(self):
        self._closing = True
        self._pool.waitForDone()
        self._recording = False

    @Slot(str, result=bool)
    def remove(self, path):
        items = self.items
        if path not in items:
            return False
        items.remove(path)
        return self._commit(items, self.last_directory)

    @Slot(result=bool)
    def clear(self):
        return self._commit([], '')
