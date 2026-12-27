"""Asynchronous workspace persistence, UID-checked reopening and crash recovery."""
from voxplane.i18n.messages import error_message
from voxplane.i18n import message as _msg
from voxplane.i18n.qt import translated_property as _TextProperty
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import file_digest, sha256
import logging
from pathlib import Path
from threading import Event
import time
from uuid import uuid4
from weakref import WeakSet

from PySide6.QtCore import QObject, Property, Signal, Slot, QTimer, QStandardPaths, QCoreApplication, QEvent, QLockFile
from shiboken6 import isValid

from isotome_core.source_identity import file_revision
from voxplane import __version__
from voxplane.application.view_capabilities import can_reopen_stack
from voxplane.core.local_import import LocalImportStore, ImportCancelled
from voxplane.core.workspace_document import (
    FORMAT, VERSION, MAX_TABS, SourceDigests, source_manifest, read_document_version,
    validate_document, load_referenced_series, pending_source_revisions, verify_pending_sources)
from voxplane.core.workspace_state import atomic_write, dumps, loads, needs_background_decode, retained_tabs
from voxplane.model import TabType
from voxplane.ui.background import submit_job
from voxplane.ui.workspace_snapshot import tab_snapshot, apply_tab_snapshot, apply_fusion_source
from voxplane.ui.file_location import reveal_path
from voxplane.i18n.widgets import QFileDialog, QMessageBox


@dataclass(frozen=True, slots=True)
class _ResumeMissing:
    """One specific relocation offer, including the user's choice after a save."""
    pending: dict
    paths: tuple = ()


def _reserved_recovery_path(target, recovery):
    if target.name.casefold() != recovery.name.casefold():
        return False
    try:
        # resolve() alone does not normalize case on case-insensitive APFS.
        return target.parent.samefile(recovery.parent)
    except FileNotFoundError:
        # Save As can create a directory that does not exist yet.
        return target.parent.resolve() == recovery.parent.resolve()


def _file_identity(path):
    """atomic_write replaces the file, even if a new snapshot has the same size."""
    try:
        return file_revision(path)
    except FileNotFoundError:
        return None


class _RecoveryChanged(Exception):
    def __init__(self, current):
        super().__init__(_msg("workspace.recovery.changed"))
        self.current = current


def _check_recovery(path, expected):
    current = _file_identity(path)
    if current is None or current != expected:
        raise _RecoveryChanged(current)


@contextmanager
def _workspace_lock(path, *, recovery=True):
    # Serialize only the identity check and replacement, never the capture or
    # DICOM reads. Another viewer can be using this profile at the same time.
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(path) + ".lock")
    if not lock.tryLock(0):
        raise OSError(_msg("workspace.recovery.locked" if recovery else "workspace.save.locked"))
    try:
        yield
    finally:
        lock.unlock()


def _same_workspace(target, current):
    if not current:
        return False
    if target.resolve() == Path(current).resolve():
        return True
    try:
        return target.samefile(current)
    except FileNotFoundError:
        return False


def _save_manual_workspace(target, data, initial, expected_digest, digests):
    def check_destination():
        if _file_identity(target) != initial:
            raise ValueError(_msg("workspace.save.changed"))

    def validate():
        digests.verify_unchanged()
        check_destination()

    with _workspace_lock(target, recovery=False):
        check_destination()
        if expected_digest is not None:
            if initial is None:
                raise ValueError(_msg("workspace.save.changed"))
            with target.open("rb") as stream:
                if file_digest(stream, "sha256").digest() != expected_digest:
                    raise ValueError(_msg("workspace.save.changed"))
        atomic_write(target, data, before_replace=validate)
    return sha256(data).digest()


class WorkspaceDocumentController(QObject):
    _i18n_message = Signal()
    _i18n_recoveryStatusText = Signal()
    _i18n_workspaceName = Signal()

    changed = Signal()
    completed = Signal(object)
    progress = Signal(object)
    restored = Signal()
    newWorkspaceCreated = Signal()
    recentWorkspacesChanged = Signal()

    def __init__(self, app, *, settings_path=None):
        super().__init__(app)
        self.app, self.workspace, self.panel = app, app.workspaceController, app.panelController
        self._path, self._message, self._error = "", "", False
        self._document_digest = None
        self._source_hashes = {}
        self._dirty = self._busy = self._closed = self._restoring = False
        self._edit_revision = 0
        self._reading_revision = None
        self._recovery_dirty = False
        self._pending = None
        self._load_queue = []
        self._reopening_key = None
        self._loading_tab = None
        self._cancel = Event()
        self._retired_imports = None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="workspace-files")
        self._wired = WeakSet()
        self._sidebar_layout = {"width": 300., "collapsed": False}
        self._close_after_save = False
        self._remember_exit_after_save = False
        self._close_prompt_active = False
        self._open_after_save = None
        self._new_after_save = False
        self._retained_source_manifests = {}
        self._quit_approved = False
        if QCoreApplication.instance() is not None:
            QCoreApplication.instance().installEventFilter(self)
        root = (Path(settings_path).parent if settings_path else
                Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)))
        self._recovery_path = root / "workspace-recovery.voxworkspace"
        from voxplane.infrastructure.recent_workspaces import RecentWorkspaces
        from .recent_workspace_checks import RecentWorkspaceChecks
        self._recent = RecentWorkspaces(root / "recent-workspaces.json" if settings_path is not False else None)
        self._recent_checks = RecentWorkspaceChecks(self)
        self._recent_checks.checked.connect(self._recent_checked)
        self._checking_recent = None
        self._autosave_supported = settings_path is not False
        self._autosave_enabled = self._autosave_supported and self.app.settingsController.section("workspace")["automaticRecovery"]
        self._previous_recovery = self._autosave_supported and self._recovery_path.is_file()
        # A second process can see a perfectly current snapshot between writes.
        # Keep the owner lock until cleanup. Age alone must never evict a reader
        # that has left a workspace open for a long time.
        self._recovery_owner = QLockFile(str(self._recovery_path) + ".owner.lock")
        self._recovery_owner.setStaleLockTime(0)
        if self._previous_recovery:
            if self._recovery_owner.tryLock(0):
                self._recovery_owner.unlock()
            elif self._recovery_owner.error() == QLockFile.LockFailedError:
                self._previous_recovery = False
        self._owns_recovery = False
        # An offer can outlive the process that created it. The owner lock
        # serializes writers but does not identify the copy shown on startup.
        self._recovery_identity = None
        if self._previous_recovery:
            try:
                self._recovery_identity = _file_identity(self._recovery_path)
            except OSError:
                # Keep the offer. An unverifiable file cannot be discarded.
                pass
        self._saving_recovery = False
        self._queued_manual_save = None
        self._recovery_error = ""
        self._last_recovery_at = ""
        self.completed.connect(self._accept)
        self.progress.connect(self._set_message)
        self.workspace.tabsChanged.connect(self._tabs_changed)
        self.workspace.activeTabChanged.connect(self._display_changed)
        self.panel.scanningChanged.connect(self.changed)
        self.app.pacsController.stateChanged.connect(self.changed)
        self.panel.seriesItemsChanged.connect(self.mark_dirty)
        self.panel.selectionChanged.connect(self.mark_dirty)
        self.panel.patientSearchChanged.connect(self.mark_dirty)
        self.app.settingsController.sectionChanged.connect(self._settings_changed)
        self.app.settingsController.sectionChanged.connect(self._recovery_setting_changed)
        self._autosave = QTimer(self)
        self._autosave.setInterval(30000)
        self._autosave.timeout.connect(self._save_recovery)
        if self._autosave_enabled:
            self._autosave.start()
        self._multiple_tabs = False
        self._restore_timer = QTimer(self)
        self._restore_timer.timeout.connect(self._advance_restore)
        self.workspace.loadingStatesChanged.connect(self._wake_restore)

    @Property(bool, notify=changed)
    def busy(self): return self._busy

    @Property(bool, notify=changed)
    def canSave(self):
        return (not self._closed and not self.panel.scanning
                and (not self._busy or (self._saving_recovery and self._queued_manual_save is None)))

    @Property(bool, notify=changed)
    def dirty(self): return self._dirty

    @Property(bool, notify=changed)
    def hasContent(self):
        # Layout initialization and utility tabs can mark the workspace dirty
        # without any image work to save. The registry includes detached tabs.
        has_retained_results = self.closedTabCount > len(self.workspace._session_only_closed)
        return bool(self.panel._scan_series_record or has_retained_results) or any(
            tab.tab_config.series_metas for tab in self.workspace._tab_dict.values())

    @Property(str, notify=changed)
    def path(self): return self._path

    @Property('QVariantList', notify=recentWorkspacesChanged)
    def recentWorkspaces(self): return self._recent.items

    @Slot()
    def refreshRecent(self):
        if not self._closed:
            for path in self._recent.paths:
                self._recent_checks.check(path)

    @Slot(str, result=bool)
    def removeRecent(self, path):
        try:
            removed = self._recent.remove(path)
        except (OSError, ValueError):
            return False
        if removed:
            self._recent_checks.forget(path)
            if self._checking_recent == path:
                self.cancel()
            self.recentWorkspacesChanged.emit()
        return removed

    @Slot(result=bool)
    def clearRecent(self):
        try:
            self._recent.clear()
        except (OSError, ValueError):
            self.app.settingsController._error(_msg('privacy.clearFailed'))
            return False
        self._recent_checks.clear()
        if self._checking_recent is not None:
            self.cancel()
        self.recentWorkspacesChanged.emit()
        return True

    def _remember_recent(self, path):
        self._recent.remember(path)
        self._recent_checks.forget(self._recent.paths[0])
        self.recentWorkspacesChanged.emit()

    @Slot(str, result=bool)
    def openRecent(self, path):
        if self._busy or self.panel.scanning or self._closed or self._close_prompt_active or path not in self._recent.paths:
            return False
        # An activation needs a fresh check. Preserve the original order:
        # verify the selected file before asking about unsaved edits.
        self._checking_recent = path
        self._busy = self._restoring = True
        self._message, self._error = _msg('text.0420'), False
        self._cancel.clear()
        self._recent_checks.check(path, fresh=True)
        self.changed.emit()
        return True

    @Slot(str, object)
    def _recent_checked(self, path, available):
        if self._closed:
            return
        if available is not None and self._recent.set_availability(path, available):
            self.recentWorkspacesChanged.emit()
        if self._checking_recent != path:
            return
        self._checking_recent = None
        self._busy = self._restoring = False
        self._message = ""
        if available is None:
            self._message, self._error = _msg('errors.workerStart'), True
        elif not available:
            self._message, self._error = _msg('home.workspaceMissing'), True
        elif not self.panel.scanning and path in self._recent.paths and self._confirm_replace(path):
            self.restore_from(path)
            return
        self.changed.emit()

    @_TextProperty(str, notify=_i18n_workspaceName, notify_name='_i18n_workspaceName', source_notify='changed')
    def workspaceName(self): return Path(self._path).stem if self._path else _msg('text.0401')

    @Property(str, constant=True)
    def recoveryPath(self): return str(self._recovery_path)

    @Property(bool, notify=changed)
    def recoveryDirectoryAvailable(self): return self._recovery_path.parent.is_dir()

    @Property(bool, notify=changed)
    def automaticRecovery(self): return self._autosave_enabled

    @Property(str, notify=changed)
    def recoveryState(self):
        if self._saving_recovery:
            return "saving"
        if self.recoveryAvailable:
            return "recoverable"
        if not self._autosave_enabled:
            return "disabled"
        if self._recovery_error:
            return "error"
        if not self.hasContent:
            return "idle"
        if self._recovery_dirty:
            return "pending"
        if self._last_recovery_at and self._owns_recovery:
            return "saved"
        return "idle"

    @_TextProperty(str, notify=_i18n_recoveryStatusText, notify_name='_i18n_recoveryStatusText', source_notify='changed')
    def recoveryStatusText(self):
        state = self.recoveryState
        if self._waiting_for_recovery_sources() and state in ("pending", "recoverable"):
            return _msg("workspace.recovery.waitingForSources")
        return {
            "saving": _msg('text.0402'),
            "recoverable": _msg('text.0403'),
            "disabled": _msg('text.0404'),
            "error": _msg('text.0405') + self._recovery_error,
            "idle": _msg('text.0406'),
            "pending": _msg('text.0407'),
            "saved": _msg('text.0408') + self._last_recovery_at,
        }[state]

    @Slot(str)
    def _settings_changed(self, section):
        if section not in ("workspace", "appearance"):
            self.mark_dirty()

    @Slot(str)
    def _recovery_setting_changed(self, section):
        if section != "workspace":
            return
        enabled = self._autosave_supported and self.app.settingsController.section("workspace")["automaticRecovery"]
        if enabled != self._autosave_enabled:
            self._autosave_enabled = enabled
            if enabled:
                self._recovery_dirty = True
                self._autosave.start()
            else:
                self._autosave.stop()
            self.changed.emit()

    @Slot(bool, result=bool)
    def setAutomaticRecovery(self, enabled):
        if self._busy or not self._autosave_supported:
            return False
        saved = self.app.settingsController.setValue("workspace", "automaticRecovery", enabled)
        if not saved:
            self._message, self._error = self.app.settingsController._message, True
            self.changed.emit()
        return saved

    @Slot()
    def copyRecoveryPath(self):
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText(str(self._recovery_path))

    @Slot(result=bool)
    def openRecoveryDirectory(self):
        if reveal_path(str(self._recovery_path.parent)):
            return True
        self._message, self._error = _msg('text.0409'), True
        self.changed.emit()
        return False

    @_TextProperty(str, notify=_i18n_message, notify_name='_i18n_message', source_notify='changed')
    def message(self): return self._message

    @Property(bool, notify=changed)
    def isError(self): return self._error

    @Property(bool, notify=changed)
    def restoring(self): return self._restoring

    @Property(bool, notify=changed)
    def cancelling(self): return self._restoring and self._cancel.is_set()

    @Property(bool, notify=changed)
    def deferWorkspacePage(self): return self._multiple_tabs

    @Property('QVariantMap', notify=changed)
    def sidebarLayout(self): return dict(self._sidebar_layout)

    @Slot(float, bool)
    def setSidebarLayout(self, width, collapsed):
        value = dict(width=max(200., min(350., width)), collapsed=collapsed)
        if value != self._sidebar_layout:
            self._sidebar_layout = value
            self.mark_dirty()

    @Property(bool, notify=changed)
    def hasMissingSources(self):
        return self._pending is not None and bool(self._pending["missing"])

    def _waiting_for_recovery_sources(self):
        return self.hasMissingSources and self._pending.get("recovery_source", False)

    @Property(bool, notify=changed)
    def recoveryAvailable(self):
        return self._previous_recovery and self._recovery_path.is_file()

    @Slot(object)
    def _set_message(self, message):
        if not self._closed:
            self._message = message
            self.changed.emit()

    @Slot()
    def mark_dirty(self, *args):
        # The UI is busy while checking a recent path or reading sources, but
        # the old tabs still own any edits completed during those operations.
        reading = self._checking_recent is not None or self._reading_revision is not None
        if not self._closed and (not self._restoring or reading):
            self._edit_revision += 1
            self._dirty = self._recovery_dirty = True
            self.changed.emit()

    @Slot()
    def _display_changed(self):
        # Controls are disabled during a load. Window activation after a dialog,
        # old render completions and cine frames are not new user edits.
        if not self._restoring:
            self.mark_dirty()

    @Slot()
    def _tabs_changed(self):
        for tab in self.workspace._tab_dict.values():
            if tab in self._wired:
                continue
            self._wired.add(tab)
            for name in ("settingsChanged", "phaseChanged", "fpsChanged", "snapshotCommitted", "viewLayoutChanged", "persistenceChanged"):
                signal = getattr(tab, name, None)
                if signal is not None:
                    signal.connect(self._display_changed)
            tools = [getattr(tab, "toolController", None)]
            tools.extend(group.toolController for group in getattr(tab, "groups", ()))
            layout = getattr(tab, "mprLayout", None)
            if layout is not None:
                tools.append(layout.volumeTools)
            for controller in tools:
                if controller is not None:
                    for name in ("activeToolChanged", "activePanelChanged", "activeInteractionChanged", "activeServiceChanged"):
                        getattr(controller, name).connect(self.mark_dirty)
            voi = getattr(tab, "_voi_controller", None)
            if voi is not None:
                voi.selectionChanged.connect(self.mark_dirty)
            history = getattr(tab, "_edit_history", None)
            if history is not None:
                history.changed.connect(self.mark_dirty)
            for view in tab.viewports_by_id.values():
                for name in ("transformChanged", "windowChanged", "windowLevelChanged",
                             "displayStateChanged", "stateChanged", "sliceIndexChanged", "displayCommand", "petDisplayChanged", "crosshairImagePositionChanged"):
                    signal = getattr(view, name, None)
                    if signal is not None:
                        signal.connect(self._display_changed)
        self.mark_dirty()

    def _flush_edits(self):
        # Completed edits are coalesced by a zero-delay undo timer. A save,
        # its completion or a close request can arrive before that timer.
        for tab in tuple(self.workspace._tab_dict.values()):
            history = getattr(tab, "_edit_history", None)
            if history is not None and not history.flush_pending():
                self.mark_dirty()

    def _capture(self, path):
        tabs = self.app.windowManager.ordered_tabs()
        sidebar = list(self.panel._scan_series_record)
        retained = {key: value for key, value in self.workspace._closed_tab_snapshots.items()
                    if key not in self.workspace._session_only_closed}
        catalog = self.app._series_catalog.snapshot()
        if any(getattr(view, "editBusy", False) for tab in tabs for view in tab.viewports_by_id.values()):
            raise ValueError(_msg('text.0410'))
        document = {"format": FORMAT, "version": VERSION, "applicationVersion": __version__,
                    "savedAt": datetime.now(timezone.utc).isoformat(),
                    "tabs": [tab_snapshot(tab) for tab in tabs],
                    "activeTab": next((i for i, tab in enumerate(tabs) if tab is self.workspace.activeTab), 0),
                    "sidebar": sidebar, "selected": list(self.panel._selected_series_uids),
                    "activeSeries": self.panel._active_series_uid,
                    "search": self.panel._patient_search, "collapsed": list(self.panel._collapsed_groups),
                    "layout": dict(self.app.settingsController.values["layout"]),
                    "sidebarLayout": dict(self._sidebar_layout)}
        if any(not missing.isdisjoint(catalog) for missing in self.workspace._unresolved_tabs.values()):
            # The manifest has only one slot per UID. An ordinary import must not
            # replace missing source signatures, even if an incoming UID matches.
            raise ValueError(_msg("results.changedSource"))
        manifests = dict(self._retained_source_manifests)
        # No live QObject crosses the worker boundary; source records and value
        # dataclasses are immutable, and source provenance gets its own index.
        resolver = LocalImportStore()
        resolver._archive_sources = dict(self.panel._import_store._archive_sources)

        def assemble():
            # Closed tabs can hold multiple compressed grids. Reconstruct
            # only the snapshot taken at Save, without blocking UI events.
            if len(document["tabs"]) + len(retained) > MAX_TABS:
                raise ValueError(_msg('workspace.tabLimit', limit=MAX_TABS))
            document["tabs"].extend(retained_tabs(retained))
            ids = set(sidebar)
            ids.update(uid for tab in document["tabs"] for uid in tab["series"])
            document["series"] = [dict(manifests[uid], sources=[
                dict(source, relative="") for source in manifests[uid]["sources"]])
                for uid in sorted(ids) if uid not in catalog and uid in manifests]
            return document, [catalog[uid] for uid in sorted(ids) if uid in catalog]

        return assemble, resolver, catalog.pending_sources, catalog.pending_evidence

    def _claim_recovery(self, *, allow_read_only=False):
        if self._recovery_owner.isLocked():
            return
        self._recovery_path.parent.mkdir(parents=True, exist_ok=True)
        if not self._recovery_owner.tryLock(0):
            if allow_read_only and self._recovery_owner.error() == QLockFile.PermissionError:
                # A readable backup is still useful. Never clean it up without a lock.
                return
            raise OSError(_msg("workspace.recovery.locked"))

    def _check_manual_destination(self, target):
        # Recovery can replace its own copy automatically and remove it at exit.
        if _reserved_recovery_path(target, self._recovery_path):
            raise ValueError(_msg("workspace.recovery.reserved"))
        if self.hasMissingSources and _same_workspace(target, self._pending["path"]):
            raise ValueError(_msg("workspace.save.pendingSource"))

    def save_to(self, path, *, recovery=False):
        if not self.canSave or (recovery and self._busy):
            return False
        self._flush_edits()
        try:
            target = Path(path)
            if not recovery:
                self._check_manual_destination(target)
            initial = None if recovery else _file_identity(target)
            expected_digest = self._document_digest if not recovery and _same_workspace(target, self._path) else None
            assemble, resolver, pending, evidence = self._capture(path)
            if recovery:
                self._claim_recovery()
        except (OSError, ValueError) as error:
            self._message, self._error = error_message(error), True
            if recovery:
                self._recovery_error = error_message(error)
                self._message = _msg('text.0405') + error_message(error)
            self.changed.emit()
            return False
        # A timer can fire inside the native file picker. Capture the edits and
        # destination identity now, even when a recovery write must finish first.
        queue = self._saving_recovery
        self._busy = True
        if not recovery:
            self._error = False
            self._message = _msg('text.0411')
            self._dirty = False
        else:
            self._saving_recovery = True
            if self._message.startswith(_msg('text.0412')):
                self._message, self._error = "", False
            self._recovery_error = ""
            self._recovery_dirty = False

        expected = self._recovery_identity if self._owns_recovery else None

        check_output = self.app._series_catalog.check_output_path

        def save(previous_hashes):
            digests = SourceDigests(previous_hashes)
            check_output(target)
            document, records = assemble()
            if pending:
                document["pendingSources"] = [list(item) for item in sorted(pending)]
            if evidence:
                document["pendingEvidence"] = [list(item) for item in sorted(evidence)]
            document["series"] += [source_manifest(record, resolver, path, digests=digests) for record in records]
            data = dumps(validate_document(document))
            saved = {"kind": "save", "path": str(path), "recovery": recovery}
            if recovery:
                with _workspace_lock(target):
                    current = _file_identity(target)
                    if current is not None and current != expected:
                        return {"kind": "other-recovery", "identity": current}

                    def validate_recovery():
                        digests.verify_unchanged()
                        if _file_identity(target) != current:
                            raise ValueError(_msg("workspace.recovery.locked"))

                    atomic_write(path, data, before_replace=validate_recovery)
                    saved["identity"] = _file_identity(target)
            else:
                saved["digest"] = _save_manual_workspace(target, data, initial, expected_digest, digests)
            saved["hashes"] = digests.by_revision
            return saved
        if queue:
            self._queued_manual_save = save
        self.changed.emit()
        if not queue:
            return self._submit_save(save)
        return True

    def _submit_save(self, save):
        # Reuse hashes from the just-completed recovery. The worker still
        # checks the scan revision of every source and verifies it at commit.
        previous = self._source_hashes
        return self._submit(lambda: save(previous), "save")

    def _submit(self, function, kind):
        def done(result):
            try:
                payload = result.result()
            except _RecoveryChanged as change:
                payload = {"kind": "recovery-changed", "identity": change.current}
            except ImportCancelled:
                # Archive preparation can report cancellation without a message.
                payload = {"kind": kind, "error": _msg("text.0421")}
            except Exception as error:
                payload = {"kind": kind, "error": error_message(error) or _msg('text.0413')}
            if self._closed:
                if payload.get("store") is not None:
                    payload["store"].cleanup()
            else:
                self.completed.emit(payload)
        return submit_job(self._executor, function, done) is not None

    @Property(bool, notify=changed)
    def saveConflict(self):
        return self._error and getattr(self._message, "key", "") == "workspace.save.changed"

    @Slot()
    def save(self):
        if self._path:
            return self.save_to(self._path)
        return self.saveAs()

    @Slot()
    def saveAs(self):
        path = self._choose_save_path()
        return bool(path) and self.save_to(path)

    def _choose_save_path(self):
        if not self.canSave:
            return None
        generation = self.app._series_catalog.workspace_generation
        try:
            path = QFileDialog.getSavePath(None, _msg('text.0414'), self._path or _msg('text.0415'),
                                           _msg('text.0416'), ".voxworkspace",
                                           check_destination=self._check_manual_destination)
        except (OSError, ValueError) as error:
            if isValid(self) and not self._closed and self.app._series_catalog.workspace_generation == generation:
                self._message, self._error = error_message(error), True
                self.changed.emit()
            return None
        if not path or not isValid(self) or self._closed:
            return None
        if self.app._series_catalog.workspace_generation != generation:
            if not self._busy:
                self._message, self._error = _msg("workspace.save.replaced"), True
                self.changed.emit()
            return None
        return path

    def _save_before_transition(self, *, new=False, open_path=None, close=False, remember=False):
        # A file picker runs a nested event loop. An unrelated save can finish
        # there, so arm the transition only once its destination is confirmed.
        target = self._path or self._choose_save_path()
        if not target or not self.canSave:
            return
        if isinstance(open_path, _ResumeMissing) and open_path.pending is not self._pending:
            return
        self._new_after_save = new
        self._open_after_save = open_path
        self._close_after_save = close
        self._remember_exit_after_save = remember
        if not self.save_to(target):
            self._cancel_save_actions()

    @Property(bool, notify=changed)
    def canCreateNew(self):
        return not (self._closed or self._busy or self._close_prompt_active
                    or self.panel.scanning or self.app.pacsController.busy)

    def _ask_new_workspace(self):
        from voxplane.ui.dialogs.workspace_exit_dialog import WorkspaceExitDialog
        dialog = WorkspaceExitDialog(self.app.appearanceController, new_workspace=True)
        try:
            return dialog.exec()
        finally:
            dialog.deleteLater()

    @contextmanager
    def _replace_prompt(self):
        # Native dialogs run a nested event loop. A recovery tick must not
        # acquire the workspace while the user decides whether to discard it.
        previous = self._close_prompt_active
        self._close_prompt_active = True
        self.changed.emit()
        try:
            yield
        finally:
            self._close_prompt_active = previous
            if isValid(self):
                self.changed.emit()

    @Slot(result=bool)
    def newWorkspace(self):
        if not self.canCreateNew:
            return False
        self._flush_edits()
        if self._dirty and self.hasContent:
            with self._replace_prompt():
                answer = self._ask_new_workspace()
            if answer == QMessageBox.Save:
                self._save_before_transition(new=True)
                return False
            if answer != QMessageBox.Discard:
                return False
        return self._start_new_workspace()

    def _remove_owned_recovery(self):
        if not self._owns_recovery:
            self._recovery_owner.unlock()
            return
        with _workspace_lock(self._recovery_path):
            current = _file_identity(self._recovery_path)
            if current is not None and current != self._recovery_identity:
                self._previous_recovery = True
                self._recovery_identity = current
            else:
                self._recovery_path.unlink(missing_ok=True)
                self._recovery_identity = None
            self._owns_recovery = False
        self._recovery_owner.unlock()

    def _replace_import_store(self, current):
        previous = self.panel._import_store
        self.panel._import_store = current
        # Never create a temporary directory for a folder-only session, or
        # remove a caller-owned directory. Only retire our own extractions.
        if previous is current or previous._temporary is None:
            return
        if self._retired_imports is None:
            from .retired_imports import RetiredImports
            self._retired_imports = RetiredImports(self)
        self._retired_imports.retire(previous)

    def _start_new_workspace(self):
        # Recheck after a modal prompt or asynchronous save: imports may have started.
        if not self.canCreateNew:
            return False
        try:
            self._remove_owned_recovery()
        except OSError as error:
            self._message, self._error = error_message(error), True
            self.changed.emit()
            return False
        self._busy = self._restoring = True
        try:
            self._restore_timer.stop()
            if self._pending is not None:
                self._pending["store"].cleanup()
            self._pending = None
            self._load_queue.clear()
            self._loading_tab = None
            self._cancel.clear()
            self.app.windowManager.discard_screenshot_previews()
            for tab_id in list(self.workspace._tab_dict):
                self.workspace._close_tab(tab_id)
            self.app.windowManager.restore_to_main()
            self._wired.clear()
            self.workspace._closed_tab_snapshots.clear()
            self.workspace._unresolved_tabs.clear()
            self.workspace._session_only_closed.clear()
            self._retained_source_manifests.clear()
            self._source_hashes = {}
            self._document_digest = None
            self.app.render_service.reset_workspace()
            self.app._series_catalog.replace(None)
            self.panel.reset_workspace_session()
            self._replace_import_store(LocalImportStore())
            self._path = ""
            self._message, self._error = _msg('workspace.new.ready'), False
            self._dirty = self._recovery_dirty = False
            self._owns_recovery = False
            self._last_recovery_at = self._recovery_error = ""
            self._new_after_save = self._close_after_save = False
            self._remember_exit_after_save = self._quit_approved = False
            self._open_after_save = None
        finally:
            self._busy = self._restoring = False
            self.changed.emit()
        self.newWorkspaceCreated.emit()
        return True

    def _confirm_replace(self, path):
        self._flush_edits()
        if not self._dirty or not self.hasContent:
            return True
        with self._replace_prompt():
            answer = QMessageBox.question(None, _msg('text.0417'), _msg('text.0418'),
                                          QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if answer == QMessageBox.Save:
            self._save_before_transition(open_path=path)
            return False
        return answer == QMessageBox.Discard

    @Slot()
    def open(self):
        if self._busy or self.panel.scanning:
            return
        with self._replace_prompt():
            path, _ = QFileDialog.getOpenFileName(None, _msg('text.0417'), self._path, _msg('text.0416'))
        if path and self._confirm_replace(path):
            self.restore_from(path)

    def restore_from(self, path, *, extra_paths=(), _resume=None):
        if self._busy or self.panel.scanning or self._closed:
            return False
        if self.app.pacsController.busy:
            self._message, self._error = _msg('text.0419'), True
            self.changed.emit()
            return False
        recovering = Path(path) == self._recovery_path
        identity = None
        if recovering:
            try:
                self._claim_recovery(allow_read_only=True)
                identity = (self._recovery_identity if self._previous_recovery or self._owns_recovery
                            else _file_identity(self._recovery_path))
            except OSError as error:
                if not self._owns_recovery:
                    self._recovery_owner.unlock()
                self._message, self._error = error_message(error), True
                self.changed.emit()
                return False
        self._flush_edits()
        self._reading_revision = self._edit_revision
        self._busy, self._error, self._restoring = True, False, True
        self._cancel.clear()
        extra_paths = tuple(extra_paths)
        self._message = _msg('text.0420')
        self.changed.emit()

        def load():
            source = Path(path)
            initial = identity if recovering else _file_identity(source)

            def require_original():
                if recovering:
                    _check_recovery(source, identity)
                elif initial != _file_identity(source):
                    raise ValueError(_msg("workspace.open.changed"))

            if recovering:
                require_original()
            if _resume is not None and not _resume.paths:
                pending = _resume.pending
                verify_pending_sources(path, pending["digest"], pending["revisions"], self._cancel.is_set)
                require_original()
                # Keep the pending extract alive on cancellation or a new edit.
                return dict(kind="load", verified_skip=True)
            store = LocalImportStore()
            try:
                if _resume is None:
                    document, digest = read_document_version(path)
                else:
                    document, digest = read_document_version(path, expected_digest=_resume.pending["digest"])
                if recovering:
                    require_original()
                digests = SourceDigests(cancelled=self._cancel.is_set)
                legacy_hashes = dict(_resume.pending["legacy_hashes"]) if _resume is not None else {}
                missing_groups = {}
                snapshot, missing = load_referenced_series(document, path, store, extra_paths=extra_paths, digests=digests,
                    cancelled=self._cancel.is_set, progress=self.progress.emit, missing_gap_groups=missing_groups,
                    legacy_hashes=legacy_hashes)
                if self._cancel.is_set():
                    raise ImportCancelled(_msg('text.0421'))
                # Reject incompatible stack views before _begin_restore
                # closes the user's current tabs and replaces the catalog.
                if snapshot:
                    available = {s.series_instance_uid: s for s in snapshot.series}
                    views = {(uid, tab["type"]) for tab in document["tabs"]
                             if "closedId" not in tab and all(u in available for u in tab["series"])
                             for uid in tab["series"]}
                    if any(not can_reopen_stack(available[uid], kind) for uid, kind in views):
                        raise ValueError(_msg("workspace.unsupportedStack"))
                # Check aliases on the worker. A pending crash copy must survive
                # even if opened through a different path in the file picker.
                recovery_source = recovering or (bool(missing) and _same_workspace(source, self._recovery_path))
                revisions = pending_source_revisions(snapshot, digests) if missing else None
                require_original()
                return dict(kind="load", document=document, snapshot=snapshot, missing=missing, missing_groups=missing_groups,
                            recovery_source=recovery_source, revisions=revisions, legacy_hashes=legacy_hashes,
                            store=store, path=str(path), identity=identity, extra_paths=extra_paths,
                            digest=digest, hashes=digests.by_revision)
            except BaseException:
                store.cleanup()
                raise
        return self._submit(load, "load")

    def _cancel_save_actions(self):
        self._close_after_save = self._remember_exit_after_save = False
        self._open_after_save = None
        self._new_after_save = False

    def _finish_recovery(self, payload):
        waiting, self._queued_manual_save = self._queued_manual_save, None
        self._saving_recovery = False
        self._busy = waiting is not None
        if "error" in payload:
            if not self._owns_recovery:
                self._recovery_owner.unlock()
            self._recovery_dirty = True
            self._recovery_error = payload["error"]
            if waiting is None:
                self._error = True
                self._message = _msg('text.0405') + payload["error"]
                self._cancel_save_actions()
        elif payload["kind"] == "other-recovery":
            self._owns_recovery = False
            self._recovery_identity = payload["identity"]
            self._recovery_owner.unlock()
            self._previous_recovery = self._recovery_dirty = True
        else:
            self._source_hashes = payload["hashes"]
            self._owns_recovery = Path(payload["path"]) == self._recovery_path
            self._recovery_identity = payload["identity"] if self._owns_recovery else None
            self._last_recovery_at = datetime.now().astimezone().strftime("%H:%M:%S")
            self._recovery_error = ""
        # Once queued, only the named save can approve a workspace change.
        if waiting is not None:
            self._submit_save(waiting)

    @Slot(object)
    def _accept(self, payload):
        if self._closed:
            if payload.get("store") is not None:
                payload["store"].cleanup()
            return
        if payload["kind"] == "reopen":
            self._accept_reopen(payload)
            return
        if self._reading_revision is not None:
            self._flush_edits()
            revision, self._reading_revision = self._reading_revision, None
            if (payload["kind"] == "load" and "error" not in payload
                    and not self._cancel.is_set() and revision != self._edit_revision):
                if payload.get("store") is not None:
                    payload["store"].cleanup()
                payload = {"kind": "load", "error": _msg("workspace.open.edited")}
        if payload["kind"] == "recovery-changed":
            self._reject_changed_recovery(payload["identity"])
            return
        if self._saving_recovery:
            self._finish_recovery(payload)
        elif "error" in payload:
            self._busy = self._restoring = False
            if not self._owns_recovery:
                self._recovery_owner.unlock()
            self._error, self._message = True, payload["error"]
            if payload["kind"] == "save":
                self._dirty = self._recovery_dirty = True
            self._cancel_save_actions()
        elif payload["kind"] == "save":
            self._flush_edits()
            self._busy = False
            self._source_hashes = payload["hashes"]
            self._message = _msg('text.0422')
            self._path = payload["path"]
            self._document_digest = payload["digest"]
            self._remember_recent(self._path)
            if self._dirty:
                self._cancel_save_actions()
                self._message = _msg('text.0423')
            if self._new_after_save and not self._dirty:
                self._new_after_save = False
                self._start_new_workspace()
            if self._close_after_save and not self._dirty:
                remember = self._remember_exit_after_save
                self._close_after_save = self._remember_exit_after_save = False
                if not remember or self._remember_exit_behavior("save"):
                    self._quit_approved = True
                    QCoreApplication.quit()
            if self._open_after_save and not self._dirty:
                target, self._open_after_save = self._open_after_save, None
                if isinstance(target, _ResumeMissing):
                    self._resume_missing(target)
                else:
                    self.restore_from(target)
        else:
            # A load can finish before cancellation, with its success signal
            # still queued. Do not replace the current workspace in that gap.
            if self._cancel.is_set():
                if payload.get("store") is not None:
                    payload["store"].cleanup()
                self._busy = self._restoring = False
                if not self._owns_recovery:
                    self._recovery_owner.unlock()
                self._message, self._error = _msg('text.0421'), True
                self.changed.emit()
                return
            if payload.get("verified_skip"):
                self._begin_restore()
                self.changed.emit()
                return
            if self._pending is not None:
                self._pending["store"].cleanup()
            self._pending = payload
            if payload["missing"]:
                if self._waiting_for_recovery_sources():
                    # The current session does not own a disposable copy until
                    # the entire saved workspace has been restored successfully.
                    self._owns_recovery = False
                    self._previous_recovery = True
                    if payload["identity"] is not None:
                        self._recovery_identity = payload["identity"]
                payload["edit_revision"] = self._edit_revision
                self._busy = self._restoring = False
                self._message = _msg('text.0424', value1=len(payload['missing']))
                self._error = True
            else:
                self._begin_restore()
        self.changed.emit()

    @Slot()
    def locateMissing(self):
        if not self.hasMissingSources or self._busy or self._closed or self._close_prompt_active:
            return
        from voxplane.ui.dialogs.local_import_dialog import select_import_paths
        pending = self._pending
        with self._replace_prompt():
            paths = select_import_paths()
        if paths and isValid(self):
            self._resume_missing(_ResumeMissing(pending, tuple(paths)))

    @Slot()
    def skipMissing(self):
        if self.hasMissingSources:
            self._resume_missing(_ResumeMissing(self._pending))

    def _resume_missing(self, action):
        pending = action.pending
        if self._busy or self._closed or self._close_prompt_active or pending is not self._pending:
            return
        if self.panel.scanning or self.app.pacsController.busy:
            self._message, self._error = (_msg("import.waitForLocal") if self.panel.scanning
                                          else _msg('text.0419')), True
            self.changed.emit()
            return
        if not action.paths and None in pending.get("missing_groups", {}).values():
            # An earlier v3 display UID cannot always recover the original series.
            self._message, self._error = _msg("workspace.relocateIncomplete"), True
            self.changed.emit()
            return
        # The original decision to replace the workspace only covered edits
        # up to that point. The user may have returned to the old tabs since.
        self._flush_edits()
        if pending["edit_revision"] != self._edit_revision and not self._confirm_replace(action):
            return
        if pending is not self._pending or not self.canCreateNew:
            return
        self.restore_from(pending["path"], extra_paths=pending["extra_paths"] + action.paths, _resume=action)

    def _begin_restore(self):
        payload = self._pending
        # Resolving a missing source may leave this offer open for minutes.
        # Check again before retiring any of the current workspace's tabs.
        if payload.get("identity") is not None:
            try:
                _check_recovery(self._recovery_path, payload["identity"])
            except _RecoveryChanged as change:
                self._reject_changed_recovery(change.current)
                return
            except OSError as error:
                payload["store"].cleanup()
                self._pending = None
                if not self._owns_recovery:
                    self._recovery_owner.unlock()
                self._busy = self._restoring = False
                self._message, self._error = error_message(error), True
                self.changed.emit()
                return
        self._busy = self._restoring = True
        self._error = False
        # Parsing and UID/geometry checks finish before existing tabs are closed.
        self.app.windowManager.discard_screenshot_previews()
        for tab_id in list(self.workspace._tab_dict):
            self.workspace._close_tab(tab_id)
        self.app.windowManager.restore_to_main()
        self._wired.clear()
        snapshot = payload["snapshot"]
        # A workspace replaces the complete registry, including records retained
        # for previously open or detached tabs. Incremental imports may merge
        # only against sources belonging to the newly restored workspace.
        self.app.render_service.reset_workspace()
        self.app._series_catalog.replace(snapshot, archives=payload["store"]._archive_sources.values())
        self._source_hashes = payload.get("hashes", {})
        self._replace_import_store(payload["store"])
        available = {s.series_instance_uid: s for s in snapshot.series} if snapshot else {}
        doc = payload["document"]
        self._retained_source_manifests = {record["uid"]: record for record in doc["series"]}
        for uid, group in payload.get("missing_groups", {}).items():
            if group and group[0]:
                # A verified sibling can upgrade a retained, older manifest.
                self._retained_source_manifests[uid] = dict(self._retained_source_manifests[uid],
                                                             unreadableGroup=list(group))
        self._sidebar_layout = doc.get("sidebarLayout", {"width": 300., "collapsed": False})
        for uid in self.panel._scan_series_record:
            self.panel._discard_thumbnail(uid)
        self.panel._scan_series_record = {uid: available[uid] for uid in doc.get("sidebar", []) if uid in available}
        self.panel._removed_series_uids.clear()
        self.panel._selected_series_uids = [uid for uid in doc.get("selected", []) if uid in self.panel._scan_series_record]
        self.panel._patient_search = doc.get("search", "")
        self.panel._collapsed_groups = set(doc.get("collapsed", []))
        active = doc.get("activeSeries", "")
        selected = self.panel._selected_series_uids
        self.panel._active_series_uid = active if active in selected else (selected[-1] if selected else "")
        self.panel._thumbnails.clear()
        self.panel.seriesItemsChanged.emit()
        self.panel.patientSearchChanged.emit()
        self.panel.selectionChanged.emit()
        self.panel._refresh_sidebar_model()
        self.panel._thumbnail_timer.start()
        for key, value in doc.get("layout", {}).items():
            self.app.settingsController.setValue("layout", key, value)
        self.workspace._session_only_closed.clear()
        self.workspace._closed_tab_snapshots.clear()
        self.workspace._unresolved_tabs.clear()
        for tab in doc["tabs"]:
            # A partial restore keeps committed results with their original references.
            missing = set(tab["series"]) - available.keys()
            edits = tab.get("edits", {})
            retained = (tab["type"] == "cpr" or tab.get("ctAnalysis") or edits.get("voi")
                        or any(g["edits"].get("voi") for g in tab.get("mprCompare", {}).get("groups", []))
                        or any(v.get("measurements") or v.get("annotations") for v in edits.get("views", {}).values()))
            if "closedId" in tab or (retained and missing):
                key = tab.get("closedId") or str(uuid4())
                self.workspace._closed_tab_snapshots[key] = dumps({k: v for k, v in tab.items() if k != "closedId"})
                if missing:
                    self.workspace._unresolved_tabs[key] = missing
        self._load_queue = [(index, tab) for index, tab in enumerate(doc["tabs"])
                            if "closedId" not in tab and all(uid in available for uid in tab["series"])]
        self._load_queue.sort(key=lambda item: 0 if "fusionSource" in item[1] else 1)
        self._multiple_tabs = len(self._load_queue) > 1
        self._restored_ids = {}
        self._loading_tab = None
        self._restore_timer.start()

    @Property(int, notify=changed)
    def closedTabCount(self):
        return len(self.workspace._closed_tab_snapshots)

    @Property(bool, notify=changed)
    def canReopenClosed(self):
        return self.canCreateNew and self.closedTabCount > 0

    @Slot(result=bool)
    def reopenLastClosed(self):
        if not self.canReopenClosed:
            return False
        return self.reopen_closed(next(reversed(self.workspace._closed_tab_snapshots)))

    def reopen_closed(self, key):
        if not self.canReopenClosed or key not in self.workspace._closed_tab_snapshots:
            return False
        if key in self.workspace._unresolved_tabs:
            # An ordinary import with the same UID cannot prove that an
            # unresolved tab belongs to this scan. Keep its snapshot intact.
            self._message, self._error = _msg("workspace.reopenMissingSource"), True
            self.changed.emit()
            return False
        data = self.workspace._closed_tab_snapshots[key]
        if needs_background_decode(data):
            catalog = self.app._series_catalog.snapshot()
            generation = self.app._series_catalog.workspace_generation
            self._busy = self._restoring = True
            self._error = False
            self._message = _msg('text.0420')
            self._cancel.clear()
            self.changed.emit()

            def read():
                record = loads(data)
                return dict(kind="reopen", key=key, data=data, record=record, generation=generation,
                            sources={uid: catalog.get(uid) for uid in record["series"]})

            return self._submit(read, "reopen")
        try:
            record = loads(data)
        except Exception as error:
            self._message, self._error = error_message(error), True
            self.changed.emit()
            return False
        return self._begin_reopen(key, record)

    def _accept_reopen(self, payload):
        self._busy = self._restoring = False
        catalog = self.app._series_catalog
        if self._cancel.is_set():
            self._message = _msg('text.0425')
        elif "error" in payload:
            self._message = payload["error"]
        elif (self.workspace._closed_tab_snapshots.get(payload["key"]) is not payload["data"]
              or catalog.workspace_generation != payload["generation"]
              or any(catalog.get_series(uid) is not source for uid, source in payload["sources"].items())):
            self._message = _msg("results.changedSource")
        else:
            if self._begin_reopen(payload["key"], payload["record"]):
                return
            self.restored.emit()
            return
        self._error = True
        self.changed.emit()
        self.restored.emit()

    def _begin_reopen(self, key, record):
        sources = [self.app._series_catalog.get_series(uid) for uid in record["series"]]
        if key in self.workspace._unresolved_tabs or any(s is None for s in sources):
            self._message, self._error = _msg("cpr.missingSource" if record["type"] == "cpr" else "text.0430"), True
            self.changed.emit()
            return False
        if any(not can_reopen_stack(s, record["type"]) for s in sources):
            self._message, self._error = _msg("workspace.unsupportedStack"), True
            self.changed.emit()
            return False
        if self._pending is not None:
            self._pending["store"].cleanup()
        self._reopening_key = key
        self._busy = self._restoring = True
        self._error = False
        self._cancel.clear()
        self._pending = dict(kind="reopen", document={"tabs": [record]}, missing=[],
                             path=self._path, store=LocalImportStore())
        self._load_queue = [(0, record)]
        self._loading_tab = None
        self._restored_ids = {}
        self._restore_timer.start()
        self.changed.emit()
        return True

    def _begin_tab_restore(self, index, record, tab, *, fusion_source=False):
        self._loading_tab = (index, record, tab, time.monotonic(), fusion_source, False)
        state = self.workspace._load_states.get(tab.tab_config.tab_id)
        if state is not None:
            state.set_snapshot_pending(True)

    @Slot()
    def _wake_restore(self):
        if self._loading_tab is not None and self._restore_timer.isActive():
            self._restore_timer.setInterval(0)

    @Slot()
    def _advance_restore(self):
        if self._closed:
            return
        # Yield between steps, without imposing a fixed delay on work
        # that can already progress. Only poll while a renderer is busy.
        self._restore_timer.setInterval(0)
        try:
            if self._cancel.is_set():
                self._finish_restore(_msg('text.0425'), error=True)
                return
            if self._loading_tab is not None:
                index, record, tab, started, is_source, applied = self._loading_tab
                state = self.workspace._load_states.get(tab.tab_config.tab_id)
                if state is not None and state.status == "error":
                    self._finish_restore(_msg('text.0426'), error=True)
                    return
                if (state is not None and not state.render_ready) or tab._active_mpr_requests:
                    self._restore_timer.setInterval(25)
                    if time.monotonic() - started > 180:
                        raise ValueError(_msg('text.0427'))
                    return
                if is_source:
                    if not applied and "fusionSource" in record:
                        state.restart()
                        apply_fusion_source(tab, record["fusionSource"])
                        self._loading_tab = (index, record, tab, started, True, True)
                        return
                    ct, pet = record["series"]
                    self.workspace.createFusionVolumeTab(tab, target_id=f"petct:{ct}:{pet}:volume")
                    volume_tab = self.workspace.activeTab
                    self.workspace._close_tab(tab.tab_config.tab_id)
                    self._begin_tab_restore(index, record, volume_tab)
                    return
                if not applied:
                    if state is not None and any(hasattr(v, "_frame_meta") for v in tab.viewports_by_id.values()):
                        state.restart()
                    notice = apply_tab_snapshot(tab, record)
                    if notice:
                        notices = self._pending.setdefault("restore_notices", [])
                        if notice not in notices:
                            notices.append(notice)
                    self._loading_tab = (index, record, tab, started, False, True)
                    return
                if getattr(tab, "_edit_history", None) is not None:
                    tab._edit_history.reset()
                if state is not None:
                    state.set_snapshot_pending(False)
                self._restored_ids[index] = tab.tab_config.tab_id
                self._loading_tab = None
                return
            if not self._load_queue:
                self._finish_restore(_msg('text.0428'))
                return
            index, record = self._load_queue.pop(0)
            kind, uids = record["type"], record["series"]
            self._message = _msg('text.0429', value1=index + 1, value2=len(self._pending['document']['tabs']))
            self.changed.emit()
            if kind in ("settings", "pacs", "manual"):
                {"settings": self.workspace.openSettings, "pacs": self.workspace.openPacs,
                 "manual": self.workspace.openManual}[kind]()
                self._restored_ids[index] = self.workspace.activeTabId
                return
            previous = self.workspace.activeTab
            fusion_volume = kind == "3d" and len(uids) == 2
            if kind == "comparempr":
                self.workspace.createMprCompareTab(*uids, new_session=True)
            elif kind == "compare2d":
                self.workspace.createMultiCompareTab(uids, new_session=True)
            elif kind == "petctfusion" or fusion_volume:
                self.workspace.createFusionTab(*uids, isolated=fusion_volume, new_session=True)
            else:
                self.workspace.createTab(uids[0], record["label"], kind,
                                         phase_identifiers=record.get("phaseIdentifiers"), new_session=True,
                                         restore_views=record.get("views"))
            tab = self.workspace.activeTab
            if tab is None or tab is previous:
                raise ValueError(_msg('text.0430'))
            self._begin_tab_restore(index, record, tab, fusion_source=fusion_volume)
        except Exception as error:
            self._finish_restore(_msg('text.0431', value1=error), error=True)

    def _finish_restore(self, message, *, error=False):
        if not error and self._pending.get("restore_notices"):
            message += " " + " ".join(self._pending["restore_notices"])
        if self._reopening_key is not None:
            self._restore_timer.stop()
            key, self._reopening_key = self._reopening_key, None
            if error:
                # The retained snapshot remains the authoritative copy on failure.
                if self._loading_tab is not None:
                    self.workspace._close_tab(self._loading_tab[2].tab_config.tab_id)
            else:
                self.workspace._closed_tab_snapshots.pop(key, None)
                if key in self.workspace._session_only_closed:
                    self.workspace._session_only_closed.remove(key)
            self._pending["store"].cleanup()
            self._pending = self._loading_tab = None
            self._load_queue.clear()
            self._busy = self._restoring = False
            self._message, self._error = message, error
            self.mark_dirty()
            self.restored.emit()
            return
        self._restore_timer.stop()
        loading, self._loading_tab = self._loading_tab, None
        payload = self._pending
        try:
            if loading is not None:
                key = loading[2].tab_config.tab_id
                state = self.workspace._load_states.get(key)
                # Keep completed views and tabs that explain a load error. A
                # half-applied snapshot must not look like a restored view.
                if error and (state is None or state.status != "error"):
                    self.workspace._close_tab(key)
                elif state is not None:
                    state.set_snapshot_pending(False)
            if payload is not None:
                ordered = [self._restored_ids[index] for index in sorted(self._restored_ids)]
                ordered.extend(key for key in self.workspace._tab_dict if key not in ordered)
                self.workspace._tab_dict = {key: self.workspace._tab_dict[key] for key in ordered
                                            if key in self.workspace._tab_dict}
                self.app.windowManager.restore_to_main()
                self.workspace.tabsChanged.emit()
                if payload["missing"]:
                    error = True
                    message += _msg('text.0432', value1=len(payload['missing']))
                active = (self._restored_ids.get(payload["document"].get("activeTab", 0))
                          or next(iter(self.workspace._tab_dict), ""))
                if active:
                    self.workspace.activateTabId(active)
                self._path = "" if error or Path(payload["path"]) == self._recovery_path else payload["path"]
                self._document_digest = payload.get("digest") if self._path else None
                if self._path:
                    self._remember_recent(self._path)
        except Exception as failure:
            error = True
            message = _msg('text.0431', value1=error_message(failure))
            self._path = ""
        finally:
            self._pending = None
            self._load_queue = []
            self._multiple_tabs = False
            if payload is not None and Path(payload["path"]) == self._recovery_path:
                # An interrupted restore may have only a subset of the saved
                # tabs. Keep the original available for retry, including after
                # autosave, a new workspace or an orderly shutdown.
                self._previous_recovery = error
                self._owns_recovery = not error and self._recovery_owner.isLocked()
                self._recovery_identity = payload["identity"]
            if not self._owns_recovery:
                self._recovery_owner.unlock()
            self._busy = False
            self._dirty = bool(error or not self._path)
            self._recovery_dirty = True  # Replace any older recovery snapshot.
            self._message, self._error = message, error
            try:
                self.changed.emit()
                self.restored.emit()
            finally:
                self._restoring = False
                self.changed.emit()

    @Slot()
    def cancel(self):
        if self._restoring and not self._cancel.is_set():
            self._cancel.set()
            if self._checking_recent is not None:
                self._recent_checks.forget(self._checking_recent)
                self._checking_recent = None
                self._busy = self._restoring = False
                self._message, self._error = _msg('text.0421'), True
            self.changed.emit()

    @Slot()
    def _save_recovery(self):
        if (self._autosave_enabled and not self.recoveryAvailable and self._recovery_dirty
                and not self._close_prompt_active and not self._quit_approved
                and not self._busy and not self._waiting_for_recovery_sources()
                and self.hasContent):
            if any(getattr(tab, "registration_pending", False) for tab in self.app.windowManager.ordered_tabs()):
                # Keep the previous recovery copy and retry on the next timer tick.
                return
            self._previous_recovery = False
            self.save_to(self._recovery_path, recovery=True)

    @Slot()
    def recover(self):
        if self.recoveryAvailable and self._confirm_replace(self._recovery_path):
            self.restore_from(self._recovery_path)

    def _reject_changed_recovery(self, current):
        if self._pending is not None and self._pending.get("identity") is not None:
            self._pending["store"].cleanup()
            self._pending = None
        self._busy = self._restoring = self._owns_recovery = False
        self._recovery_owner.unlock()
        self._recovery_identity = current
        self._previous_recovery = current is not None
        self._message, self._error = _msg("workspace.recovery.changed"), True
        self.changed.emit()

    @Slot()
    def discardRecovery(self):
        if not self._busy and self.recoveryAvailable:
            try:
                self._claim_recovery()
                with _workspace_lock(self._recovery_path):
                    _check_recovery(self._recovery_path, self._recovery_identity)
                    self._recovery_path.unlink()
            except _RecoveryChanged as change:
                self._reject_changed_recovery(change.current)
                return
            except OSError as error:
                self._recovery_owner.unlock()
                self._message, self._error = error_message(error), True
                self.changed.emit()
                return
            self._recovery_owner.unlock()
            self._previous_recovery = self._owns_recovery = False
            self._recovery_identity = None
            if self._waiting_for_recovery_sources():
                self._pending["store"].cleanup()
                self._pending = None
                self._message, self._error = "", False
            self._last_recovery_at = self._recovery_error = ""
            if getattr(self._message, "key", "") == "workspace.recovery.changed":
                self._message, self._error = "", False
            self._recovery_dirty = True
            self.changed.emit()

    def _ask_exit_behavior(self):
        from voxplane.ui.dialogs.workspace_exit_dialog import WorkspaceExitDialog
        dialog = WorkspaceExitDialog(self.app.appearanceController,
                                     workspace_name=Path(self._path).stem if self._path else "")
        try:
            answer = dialog.exec()
            return {QMessageBox.Save: "save", QMessageBox.Discard: "discard"}.get(answer, "cancel"), dialog.checkBox().isChecked()
        finally:
            dialog.deleteLater()

    def _remember_exit_behavior(self, behavior):
        saved = self.app.settingsController.setValue("workspace", "exitBehavior", behavior)
        if not saved:
            self._message, self._error = self.app.settingsController._message, True
            self.changed.emit()
        return saved

    @Slot(result=bool)
    def requestClose(self):
        if self._closed or self._quit_approved:
            return True
        if self._close_prompt_active:
            return False
        if self._busy:
            self._message = _msg('text.0436')
            self.changed.emit()
            return False
        self._flush_edits()
        if not self._dirty or not self.hasContent:
            self._quit_approved = True
            return True
        self._close_prompt_active = True
        try:
            behavior = self.app.settingsController.section("workspace")["exitBehavior"]
            remember = False
            if behavior == "ask":
                behavior, remember = self._ask_exit_behavior()
            if behavior == "save":
                self._save_before_transition(close=True, remember=remember)
                return False
            if behavior == "discard":
                self._quit_approved = not remember or self._remember_exit_behavior("discard")
                return self._quit_approved
            return False
        finally:
            self._close_prompt_active = False

    def eventFilter(self, watched, event):
        if watched is QCoreApplication.instance() and event.type() == QEvent.Quit:
            return not self.requestClose()
        return False

    def shutdown(self):
        self._closed = True
        self._recent_checks.clear()
        self._checking_recent = None
        self._reading_revision = None
        if QCoreApplication.instance() is not None:
            QCoreApplication.instance().removeEventFilter(self)
        self._cancel.set()
        self._autosave.stop()
        self._restore_timer.stop()
        if self._retired_imports is not None:
            self._retired_imports.stop()
        self._executor.shutdown(wait=True, cancel_futures=True)
        if self._pending is not None and self._pending["store"] is not self.panel._import_store:
            self._pending["store"].cleanup()
        try:
            self._remove_owned_recovery()
        except OSError:
            # Leave the copy for the next session and continue stopping workers.
            logging.getLogger(__name__).warning("Could not remove the recovery copy on exit")
        finally:
            self._recovery_owner.unlock()

    def cleanup_imports(self):
        if self._retired_imports is not None:
            self._retired_imports.cleanup()
