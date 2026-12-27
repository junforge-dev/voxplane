from voxplane.i18n.messages import error_message
from voxplane.i18n import message as _msg
from voxplane.i18n.qt import translated_property as _TextProperty
from typing import Dict
from dataclasses import replace

from isotome_core.patient_identity import is_linkable_patient_id, is_linkable_uid
from voxplane.core.series_ownership import study_owner
from voxplane.core.local_import import LocalImportSource, LocalImportStore

from PySide6.QtCore import QObject, Signal, QThread, QTimer, Slot, Property, QUrl, QPointF
from PySide6.QtGui import QDesktopServices, QGuiApplication
from voxplane.ui.dialogs.local_import_dialog import select_import_paths
from voxplane.ui.stack_refresh import displayed_stack_revisions

from voxplane.model import DicomFolderScanSnapshot, DicomSeriesRecord
from voxplane.application.series_catalog import ImportInputs, SeriesCatalog
from voxplane.application.view_capabilities import (
    ScanPreview, can_attempt_2d, incomplete_series, original_only_reason,
)
from voxplane.ui.workers.dicom_scan_worker import (
    DicomScanWorker,
)

from voxplane.core.series_sidebar import build_sidebar_rows, mr_group_labels, series_sort_key
from voxplane.ui.controller.series_sidebar_model import SeriesSidebarModel
from voxplane.service.thumbnail_service import ThumbnailRequest, ThumbnailService
from voxplane.core.clip_index import thumbnail_instance


def _skipped_summary(snapshot):
    if snapshot is None or not snapshot.skipped_file_count:
        return ""
    unreadable = getattr(snapshot, "unreadable_file_count", 0)
    duplicates = snapshot.duplicate_file_count
    other = snapshot.skipped_file_count - duplicates - unreadable
    summary = ""
    if unreadable:
        summary += "\n" + _msg("import.unreadable", count=unreadable)
        series = getattr(snapshot, "series", ())
        if any(incomplete_series(s) for s in series):
            summary += "\n" + _msg("import.incompleteSeries")
        elif series:
            summary += "\n" + _msg("import.verifySliceCount")
    if duplicates:
        summary += "\n" + _msg("import.duplicates", count=duplicates)
    if other:
        summary += "\n" + _msg("import.unrecognized", count=other)
    return summary


def _fusion_owner(record):
    if not record.patient_id or record.patient_id_scope is None:
        return None
    return study_owner(record)[0]


def _fusion_series_error(record):
    from voxplane.core.pet_fusion import fusion_series_error
    reason = original_only_reason(record)
    return _msg(reason) if reason else fusion_series_error(record)


class PanelController(QObject):
    _i18n_fusionAnchor = Signal()
    _i18n_fusionCandidates = Signal()
    _i18n_fusionError = Signal()
    _i18n_fusionIdentityWarning = Signal()
    _i18n_seriesItems = Signal()
    _i18n_activeMrViewErrors = Signal()
    _i18n_sidebarItems = Signal()
    _i18n_statusMessage = Signal()


    statusMessageChanged = Signal()
    importTaskChanged = Signal()
    importActionRevisionChanged = Signal()
    imagesAlreadyListed = Signal()
    scanningChanged = Signal()
    seriesItemsChanged = Signal()
    sidebarItemsChanged = Signal()
    selectionChanged = Signal()
    viewSupportChanged = Signal()
    patientSearchChanged = Signal()
    # series_uid , tab_type
    tabCreateRequested = Signal(str, str)
    fusionCreateRequested = Signal(str, str)
    fusionDialogChanged = Signal()
    fusionConfirmationInvalidated = Signal()

    # parent=self 是 Qt 的对象所有权关系，不是业务上的“父子 Controller 调用关系”。
    def __init__(self, parent=None, series_catalog=None, *, image_provider=None, import_blocker=None,
                 favorite_path=None, recent_path=None, prepare_refresh=None) -> None:
        super().__init__(parent)
        self._import_blocker = import_blocker or (lambda: "")
        self._prepare_refresh = prepare_refresh
        self._refresh_error = ""
        from .favorite_directories_controller import FavoriteDirectoriesController
        self._favorite_directories = FavoriteDirectoriesController(self, favorite_path)
        from .recent_image_paths_controller import RecentImagePathsController
        self._recent_image_paths = RecentImagePathsController(self, recent_path)
        self._recent_image_paths.recordFinished.connect(self._finish_import)
        self._pending_import_result = None
        self._pacs_import_source_uids = None
        self.selectionChanged.connect(self.viewSupportChanged.emit)
        self._scan_thread: QThread | None = None
        self._scan_worker: DicomScanWorker | None = None
        self._scanning = False
        self._import_action_revision = 0
        self._status_message = ""
        self._import_error = False
        self._import_warning = False
        self._import_conflict = False
        self._import_task_open = False
        self._import_progress = -1.0
        self._import_outcome = 'review'
        self._import_restored_series = False
        self._last_import_paths = []
        self._last_import_directory = self._recent_image_paths.last_directory
        self._import_store = LocalImportStore()
        self._last_import_snapshot = None
        self._select_after_local_import = False
        self._scan_series_record: Dict[str, DicomSeriesRecord] = {}
        self._removed_series_uids: set[str] = set()
        self._local_import_restorable_uids: set[str] = set()
        self._series_catalog:SeriesCatalog = series_catalog
        self._active_series_uid = ""
        self._selected_series_uids = []
        self._fusion_anchor_uid = ""
        self._fusion_partner_uid = ""
        self._fusion_dialog_open = False
        self._fusion_error = ""
        self._fusion_show_all = False
        self._patient_search = ""
        self._collapsed_groups: set[str] = set()
        self._thumbnails: dict[str, str] = {}
        self._thumbnail_version = 0
        self._image_provider = image_provider
        self._closing = False
        from .compare_series_controller import CompareSeriesController
        self._compare_controller = CompareSeriesController(self)
        self._sidebar_model = SeriesSidebarModel(self)
        self._compact_sidebar_model = SeriesSidebarModel(self)
        self._thumbnail_service = ThumbnailService(self) if image_provider is not None else None
        self._thumbnail_timer = QTimer(self)
        self._thumbnail_timer.setSingleShot(True)
        self._thumbnail_timer.setInterval(150)
        self._thumbnail_timer.timeout.connect(self._request_thumbnails)
        if self._thumbnail_service is not None:
            self._thumbnail_service.finished.connect(self._accept_thumbnail)


    @Property(QObject, constant=True)
    def favoriteDirectories(self):
        return self._favorite_directories

    @Property(QObject, constant=True)
    def recentImagePaths(self):
        return self._recent_image_paths

    @Property(QObject, constant=True)
    def compareController(self):
        return self._compare_controller

    def _workspace_is_restoring(self):
        document = getattr(self.parent(), "workspaceDocumentController", None)
        return document is not None and document.restoring

    def _start_import(self, paths):
        if self._closing or self._scanning or not paths:
            return False
        if self._import_is_blocked(retry_paths=paths):
            return False
        if self._import_task_open:
            self.closeImportTask()
        self._last_import_snapshot = None
        self._refresh_error = ""
        self._import_outcome = 'review'
        self._import_restored_series = False
        self._last_import_paths = tuple(paths)
        self._select_after_local_import = not self._selected_series_uids
        self._import_progress = -1.0
        self._set_status(_msg('text.0472'))
        # Only sources actually read by this import may restore hidden items.
        self._local_import_restorable_uids = set(self._removed_series_uids)
        self._set_scanning(True)
        thread = QThread(self)
        pacs = getattr(self.parent(), '_pacs_controller', None)
        workspace = getattr(self.parent(), "workspaceController", None)
        worker = DicomScanWorker(self._last_import_paths, self._import_store,
            base_series=self._series_catalog.snapshot() if self._series_catalog else {},
            displayed_revisions=displayed_stack_revisions(workspace) if workspace is not None else (),
            excluded_recent_roots=([pacs._import_root] if pacs is not None else []))
        self.importTaskChanged.emit()

        self._scan_thread = thread
        self._scan_worker = worker

        worker.moveToThread(thread)
        self._wire_scan_thread(self._scan_thread, self._scan_worker)
        thread.start()
        return True

    def _import_is_blocked(self, *, retry_paths=()):
        reason = self._import_blocker()
        if not reason and self._workspace_is_restoring():
            reason = _msg("import.waitForWorkspace")
        if not reason:
            return False
        self._last_import_paths = tuple(retry_paths)
        self._last_import_snapshot = None
        self._import_progress = -1.0
        # A refused drop replaces the retry target without starting a scan.
        self._advance_import_action()
        self._set_status(reason, True)
        self._show_import_task()
        return True

    def _wire_scan_thread(self,thread: QThread | None, worker: QObject | None) -> None:
        if thread is None or worker is None:
            return

        thread.started.connect(worker.run)
        worker.finished.connect(self._handle_scan_finished)
        worker.failed.connect(self._handle_scan_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(self._clean_scan_thread)

        worker.process.connect(self._handle_scan_process)
        worker.inputsResolved.connect(self._handle_import_inputs)
        worker.status.connect(self._set_status)
        worker.progress.connect(self._handle_import_progress)

    @Slot(object)
    def _handle_import_inputs(self, inputs):
        if not self._scanning:
            return
        if self._scan_worker is not None:
            self._last_import_paths = self._scan_worker.paths
        if self._series_catalog is not None:
            self._series_catalog.import_inputs = inputs

    @Slot(object)
    def _handle_scan_process(self, result:DicomFolderScanSnapshot, *, final=False) -> None:
        if self._closing or result is None: return
        try:
            self._last_import_snapshot = result
            if self._scan_worker and not final:
                # The last progress and finished signals often share a snapshot.
                # Publish it just once, after the outcome is known.
                if self._import_progress >= 1:
                    return
                result = replace(result, series=[ScanPreview.from_record(s) for s in result.series])
            sources = self._scan_worker.recheck_sources if final and self._scan_worker else ()
            if self.update_series_session(result, recheck_sources=sources) is False:
                return
            requested = result.incoming_series_uids
            if requested is None:
                requested = {s.series_instance_uid for s in result.series}
            restored = requested & self._local_import_restorable_uids
            if restored:
                self._import_restored_series = True
            self._removed_series_uids.difference_update(restored)
            self._local_import_restorable_uids.difference_update(restored)
            visible = set(self._scan_series_record) | requested
            self._update_series_record(replace(result, series=[s for s in result.series
                                       if s.series_instance_uid in visible]))
        finally:
            if self._scan_worker:
                self._scan_worker.acknowledge_process()

    @Slot(int, int, int, int)
    def _handle_import_progress(self, processed, total, dicom, skipped):
        if self._closing or (self._scan_thread and self._scan_thread.isInterruptionRequested()):
            return
        self._import_progress = processed / total if total else 0.0
        self.importTaskChanged.emit()
        self._set_status(_msg('text.0473', value1=f'{processed:,}', value2=f'{total:,}', value3=f'{dicom:,}', value4=f'{skipped:,}'))

    @Property(bool, notify=importTaskChanged)
    def importTaskOpen(self): return self._import_task_open

    @Property(float, notify=importTaskChanged)
    def importProgress(self): return self._import_progress

    @Property(bool, notify=importTaskChanged)
    def importFinalizing(self): return self._pending_import_result is not None

    @Slot()
    def showImportDetails(self):
        # A delayed or queued click must not reopen the last completed task.
        if self._scanning:
            self._show_import_task()

    def _advance_import_action(self):
        self._import_action_revision += 1
        self.importActionRevisionChanged.emit()

    @Property(int, notify=importActionRevisionChanged)
    def importActionRevision(self):
        return self._import_action_revision

    @Slot(int)
    def triggerImportAction(self, pressed_revision):
        # A release can arrive after completion or even during a different scan.
        if self._closing or pressed_revision != self._import_action_revision:
            return
        if self._scanning:
            self.cancelImport()
        else:
            self.openImportDialog()

    def _show_import_task(self):
        if not self._closing and not self._import_task_open:
            self._import_task_open = True
            self.importTaskChanged.emit()

    @Slot()
    def closeImportTask(self):
        if not self._import_task_open:
            return
        self._import_task_open = False
        self.importTaskChanged.emit()

    @Slot()
    def retryImport(self):
        if not self._scanning and not self._import_conflict:
            if self._last_import_paths:
                # PACS can block a drop before its first inspection. An unseen
                # path may retry as one file, but recursion needs a fresh choice.
                self._start_import(tuple(
                    item if isinstance(item, LocalImportSource) else LocalImportSource(str(item), directory=False)
                    for item in self._last_import_paths
                ))
            else:
                self.openImportDialog()

    seriesChanged = Signal(object)

    def update_series_session(self, dicom_scan_snapshot:DicomFolderScanSnapshot, *, recheck_sources=()):
        changed = [s for s in dicom_scan_snapshot.series
                   if self._series_catalog.get_series(s.series_instance_uid) is not s]
        replacements = [(previous, series) for series in changed
                        if (previous := self._series_catalog.get_series(series.series_instance_uid)) is not None]
        self._refresh_error = ""
        try:
            if recheck_sources and self._prepare_refresh:
                apply = self._prepare_refresh(replacements, recheck_sources=recheck_sources)
            else:
                apply = self._prepare_refresh(replacements) if replacements and self._prepare_refresh else None
        except ValueError as exc:
            self._refresh_error = error_message(exc)
            return False
        self._series_catalog.update(dicom_scan_snapshot,
                                    archives=self._import_store.accepted_archives)
        if apply:
            apply()
        if changed:
            self.seriesChanged.emit(changed)
        return True


    def _retain_interrupted_preview(self, snapshot):
        if snapshot is None:
            return False
        previews = []
        for series in snapshot.series:
            existing = self._series_catalog.get_series(series.series_instance_uid)
            if existing is not None and not isinstance(existing, ScanPreview):
                continue
            preview = ScanPreview.from_record(series)
            # The number and identity of unseen files are unknown. A later
            # append cannot prove completeness from matching SOPs alone.
            gaps = tuple(sorted(set(preview.unreadable_instances) | {("", "")}))
            previews.append(replace(preview, unreadable_instances=gaps, phases=(), phase_source_keyword=None))
        if not previews:
            return False
        self._handle_scan_process(replace(snapshot, series=previews,
                                  incoming_series_uids=frozenset(s.series_instance_uid for s in previews)), final=True)
        return True

    def _restrict_rejected_previews(self, snapshot):
        # A later study can veto the entire final update. Keep only the
        # frames already published, including those used by open 2D tabs.
        if snapshot is None:
            return False
        previews = []
        for incoming in snapshot.series:
            current = self._series_catalog.get_series(incoming.series_instance_uid)
            if not isinstance(current, ScanPreview):
                continue
            gaps = {("", ""), *current.unreadable_instances, *incoming.unreadable_instances}
            evidence = {*current.unreadable_evidence, *incoming.unreadable_evidence}
            previews.append(replace(current, unreadable_instances=tuple(sorted(gaps)),
                                    unreadable_evidence=tuple(sorted(evidence)), phases=(), phase_source_keyword=None))
        if not previews:
            return False
        # Rejection already triggered source rechecks. Publish the restriction
        # alone, without importing pending sources from the rejected batch.
        update = DicomFolderScanSnapshot(snapshot.folder, 0, 0, 0, previews)
        if not self.update_series_session(update):
            return False
        self._update_series_record(update)
        return True

    @Slot(object)
    def _handle_scan_finished(self, result: DicomFolderScanSnapshot | None) -> None:
        if self._closing: return
        cancelled = self._scan_thread and self._scan_thread.isInterruptionRequested()
        interrupted = cancelled and self._retain_interrupted_preview(result or self._last_import_snapshot)
        if not cancelled and result is not None:
            self._handle_scan_process(result, final=True)
        final = self._last_import_snapshot
        if cancelled:
            self._set_status(_msg('text.0474') + ("\n" + _msg("import.unverifiedSeries") if interrupted else ""))
            if not self._import_restored_series and (final is None or final.dicom_file_count == final.existing_file_count):
                self._import_outcome = 'complete'
        elif self._refresh_error or (result is None and final is not None):
            # The last progress snapshot is never a successful final scan.
            conflict = self._refresh_error
            reason = conflict or _msg("text.0547")
            if self._restrict_rejected_previews(final):
                reason += "\n" + _msg("import.unverifiedSeries")
            self._refresh_error = conflict
            self._set_status(reason, True, conflict=bool(conflict))
        elif final is None or not final.dicom_file_count:
            affected = final is not None and any(incomplete_series(s) for s in final.series)
            self._set_status(_msg("import.existingGaps" if affected else "text.0475")
                             + _skipped_summary(final), True)
        else:
            if self._select_after_local_import and not self._selected_series_uids:
                requested = final.incoming_series_uids
                if requested is None:
                    requested = {s.series_instance_uid for s in final.series}
                first_uid = self._first_imported_series(requested)
                if first_uid:
                    self.selectSeries(first_uid)
            if not final.skipped_file_count and not final.existing_file_count:
                self._import_outcome = 'complete'
            elif (final.existing_file_count == final.dicom_file_count
                  and final.skipped_file_count == final.duplicate_file_count):
                self._import_outcome = 'complete' if self._import_restored_series else 'already-listed'
            if self._scan_worker and self._scan_worker.recent_paths:
                self._last_import_directory = self._scan_worker.recent_directory
                self._recent_image_paths.record(self._scan_worker.recent_paths, self._last_import_directory,
                                                directories=self._scan_worker.recent_directories)
            if self._recent_image_paths.recording:
                self._pending_import_result = final
                self.importTaskChanged.emit()
                self._set_status(_msg('recent.saving'))
            else:
                self._report_import(final)
        self._select_after_local_import = False

    def _report_import(self, final, *, history_error=''):
        if history_error:
            self._import_outcome = 'review'
        self._set_status(_msg('text.0476', value1=len(final.series), value2=final.dicom_file_count)
                         + (_msg('import.alreadyLoaded', count=final.existing_file_count) if final.existing_file_count else "")
                         + _skipped_summary(final)
                         + (' · ' + history_error if history_error else ''),
                         warning=bool(getattr(final, "unreadable_file_count", 0)))

    @Slot(object)
    def _handle_scan_failed(self, error) -> None:
        if not self._closing:
            reason = error_message(error)
            # Repeating the same merge cannot resolve an identity conflict.
            conflict = getattr(reason, "key", None) in {
                "import.changedVersion", "import.conflictingSeries", "results.changedSource",
            }
            # Retained previews already apply the worker's rechecks via the
            # final scan callback. Only the no-preview case needs a separate pass.
            if self._retain_interrupted_preview(self._last_import_snapshot):
                reason = reason + "\n" + _msg("import.unverifiedSeries")
            elif self._prepare_refresh and self._scan_worker and self._scan_worker.recheck_sources:
                apply = self._prepare_refresh((), recheck_sources=self._scan_worker.recheck_sources)
                apply()
            self._set_status(reason, True, conflict=conflict)

    @_TextProperty(str, notify=_i18n_statusMessage, notify_name='_i18n_statusMessage', source_notify='statusMessageChanged')
    def statusMessage(self): return self._status_message

    @Property(bool, notify=statusMessageChanged)
    def importError(self): return self._import_error

    @Property(bool, notify=statusMessageChanged)
    def importWarning(self): return self._import_warning

    @Property(bool, notify=statusMessageChanged)
    def importConflict(self): return self._import_conflict

    @Slot(object)
    def _set_status(self, message, error=False, *, conflict=False, warning=False):
        if self._closing: return
        self._import_conflict = conflict
        self._import_warning = warning
        self._status_message, self._import_error = message, error
        self.statusMessageChanged.emit()

    @Slot()
    def cancelImport(self):
        if self._scan_thread and not self.importFinalizing:
            self._set_status(_msg('text.0478'))
            self._scan_thread.requestInterruption()
            if self._scan_worker:
                self._scan_worker.resume_scan()

    @Slot("QVariantList", result=bool)
    def canImportUrls(self, urls):
        return bool(urls) and not self._closing and not self._scanning and not self._workspace_is_restoring() and all(
            QUrl(url).isLocalFile() and QUrl(url).toLocalFile() for url in urls)

    @Slot("QVariantList", result=bool)
    def importUrls(self, urls):
        if not self.canImportUrls(urls):
            if not self._closing and not self._scanning:
                self._import_is_blocked()
            return False
        return self._start_import([QUrl(url).toLocalFile() for url in urls])

    @Slot()
    def openImportDialog(self):
        if self._closing or self._scanning:
            return
        if self._import_is_blocked():
            return
        paths = select_import_paths(self._recent_image_paths.last_directory or self._last_import_directory,
                                    self._favorite_directories, self._recent_image_paths)
        if paths:
            self._start_import(paths)

    def cleanup_imports(self):
        self._import_store.cleanup()

    @Slot()
    def _clean_scan_thread(self) -> None:
        thread = self._scan_thread
        # finished is emitted before the worker's deferred deletion completes.
        # Keep its Python wrapper alive until the native thread has fully exited.
        if thread is not None:
            thread.wait()
            thread.deleteLater()
        self._scan_thread = None
        self._scan_worker = None
        self._finish_import()

    @Slot()
    def _finish_import(self):
        # History and thread cleanup can finish in either order. Keep reading
        # available but serialize new imports until both are complete.
        if self._scan_thread is not None or self._recent_image_paths.recording:
            return
        if self.importFinalizing:
            self._report_import(self._pending_import_result, history_error=self._recent_image_paths.save_error)
            self._pending_import_result = None
            self.importTaskChanged.emit()
        self._set_scanning(False)
        # Review partial imports even if the reader moved progress to the sidebar.
        if not self._closing:
            if self._import_outcome == 'review':
                self._show_import_task()
            else:
                self.closeImportTask()
                if self._import_outcome == 'already-listed':
                    self.imagesAlreadyListed.emit()

    def _set_scanning(self, scanning: bool) -> None:
        if self._scanning == scanning:
            return

        self._scanning = scanning
        if self._series_catalog is not None:
            self._series_catalog.import_inputs = ImportInputs() if scanning else None
        self._advance_import_action()
        self.scanningChanged.emit()
        if not scanning and not self._closing and self._thumbnail_service is not None:
            self._thumbnail_timer.start()

    def _update_series_record(self, process:DicomFolderScanSnapshot | None) -> None:
        if process is None or self._closing:
            return
        for each_series in process.series:
            if each_series.series_instance_uid in self._removed_series_uids:
                continue
            uid = each_series.series_instance_uid
            # A rescan can change the patient evidence without changing either
            # series UID or the visible warning. Thumbnails alone do not do so.
            if (self._fusion_dialog_open and uid in (self._fusion_anchor_uid, self._fusion_partner_uid)
                    and self._scan_series_record.get(uid) != each_series):
                self.fusionConfirmationInvalidated.emit()
            previous = self._scan_series_record.get(uid)
            if previous is not None and previous is not each_series and uid in self._thumbnails:
                # The new middle slice may be a different source. Retire the
                # previous pixels now, even if the next decode takes time or fails.
                if (not previous.instances or not each_series.instances
                        or ThumbnailRequest.from_scan(uid, thumbnail_instance(previous))
                        != ThumbnailRequest.from_scan(uid, thumbnail_instance(each_series))):
                    self._discard_thumbnail(uid)
            self._scan_series_record[uid] = each_series
        self.seriesItemsChanged.emit()
        self.viewSupportChanged.emit()
        self._refresh_sidebar_model()
        self.fusionDialogChanged.emit()
        if self._thumbnail_service is not None:
            self._thumbnail_timer.start()

    def _mr_labels(self):
        # Removing a row doesn't remove its source or close the corresponding
        # tab. The group index must refer to the same acquisition in both.
        if not any(r.modality.upper() == "MR" for r in self._scan_series_record.values()):
            return {}
        sources = self._series_catalog.snapshot() if self._series_catalog is not None else {}
        sources.update(self._scan_series_record)
        return mr_group_labels(sources.values())

    @Slot()
    def _refresh_sidebar_model(self):
        # Models keep message IDs; only their data() method localizes values.
        labels = self._mr_labels()
        rows = build_sidebar_rows(self._scan_series_record.values(), self._patient_search,
                                  self._collapsed_groups, self._thumbnails, mr_labels=labels)
        self._sidebar_model.update_rows(rows, self._patient_search)
        # The compact rail keeps the search scope but exposes series inside folded groups.
        if self._collapsed_groups and not self._patient_search.strip():
            rows = build_sidebar_rows(self._scan_series_record.values(), self._patient_search,
                                      set(), self._thumbnails, mr_labels=labels)
        self._compact_sidebar_model.update_rows(
            [row for row in rows if row["kind"] == "series"], self._patient_search)
        self.sidebarItemsChanged.emit()

    @Property(QObject, constant=True)
    def compactSidebarModel(self):
        return self._compact_sidebar_model

    @Property(QObject, constant=True)
    def sidebarModel(self):
        return self._sidebar_model

    @Property(bool, notify=seriesItemsChanged)
    def hasSeries(self):
        return bool(self._scan_series_record)

    @_TextProperty('QVariantList', notify=_i18n_sidebarItems, notify_name='_i18n_sidebarItems', source_notify='sidebarItemsChanged')
    def sidebarItems(self):
        return build_sidebar_rows(self._scan_series_record.values(), self._patient_search,
                                  self._collapsed_groups, self._thumbnails, mr_labels=self._mr_labels())

    @Property(str, notify=selectionChanged)
    def activeSeriesUid(self):
        return self._active_series_uid

    @Property(bool, notify=viewSupportChanged)
    def activeSeriesSupportsFourD(self) -> bool:
        return self.seriesSupportsFourD(self._active_series_uid)

    @Slot(str, result=bool)
    def seriesSupportsFourD(self, series_uid: str) -> bool:
        series = self._scan_series_record.get(series_uid)
        return bool(series is not None and series.supports_four_d and not original_only_reason(series))
    @Property(str, notify=viewSupportChanged)
    def activeSeriesModality(self) -> str:
        return self.seriesModality(self._active_series_uid)

    @Property("QStringList", notify=viewSupportChanged)
    def activeViewTypes(self):
        # A scan can add or remove eligible views without changing the selected UID.
        # The transient montage lock is bound separately to scanningChanged.
        return self._series_views(self._active_series_uid)

    @_TextProperty('QVariantMap', notify=_i18n_activeMrViewErrors, notify_name='_i18n_activeMrViewErrors', source_notify='viewSupportChanged')
    def activeMrViewErrors(self):
        return {view: self.seriesViewError(self._active_series_uid, view)
                for view in ('2d', 'montage', 'mpr', '3d', '4d', 'fusion')}

    @Slot(str, str, result=str)
    def seriesViewError(self, series_uid, view):
        from voxplane.core.mr import mr_view_error
        from voxplane.core.ct import ct_view_error
        from voxplane.i18n.messages import localize
        series = self._scan_series_record.get(series_uid)
        if series is not None:
            from voxplane.application.view_capabilities import view_capabilities
            caps = view_capabilities(series)
            if caps.presentation_only or not caps.permits(view):
                reason = caps.error(view)
                return str(localize(_msg(reason))) if reason else ""
        error = ct_view_error(series, view) or mr_view_error(series, view)
        if not error and view == "4d" and series is not None and not series.supports_four_d:
            error = _msg("playback.unsupported4D")
        return str(localize(error))

    @Slot(str, result=str)
    def seriesModality(self, series_uid: str) -> str:
        from voxplane.application.view_capabilities import view_capabilities
        series = self._scan_series_record.get(series_uid)
        return view_capabilities(series).modality.strip().upper() if series is not None else ""

    @Slot(str)
    def selectSeries(self, series_uid):
        if series_uid in self._scan_series_record:
            self._select_after_local_import = False
            self._active_series_uid = series_uid
            self._selected_series_uids = [series_uid]
            self.selectionChanged.emit()

    @Property('QVariantList', notify=selectionChanged)
    def selectedSeriesUids(self):
        return list(self._selected_series_uids)

    @Slot(str, bool)
    def selectSeriesWithModifiers(self, uid, additive):
        if not additive:
            self.selectSeries(uid)
        elif uid in self._scan_series_record:
            self._select_after_local_import = False
            if uid in self._selected_series_uids:
                self._selected_series_uids.remove(uid)
            else:
                self._selected_series_uids.append(uid)
            self._active_series_uid = self._selected_series_uids[-1] if self._selected_series_uids else ""
            self.selectionChanged.emit()

    @Slot(str)
    def selectContextSeries(self, uid):
        if uid in self._selected_series_uids:
            self._active_series_uid = uid
            self.selectionChanged.emit()
        elif not self._selected_series_uids:
            self.selectSeries(uid)

    @Property(bool, notify=fusionDialogChanged)
    def fusionDialogOpen(self):
        return self._fusion_dialog_open

    @_TextProperty(str, notify=_i18n_fusionError, notify_name='_i18n_fusionError', source_notify='fusionDialogChanged')
    def fusionError(self):
        return self._fusion_error

    @Property(str, notify=fusionDialogChanged)
    def fusionPartnerUid(self):
        return self._fusion_partner_uid

    @staticmethod
    def _same_patient(a, b):
        owner = _fusion_owner(a)
        return owner is not None and owner == _fusion_owner(b)

    @_TextProperty('QVariantMap', notify=_i18n_fusionAnchor, notify_name='_i18n_fusionAnchor', source_notify='fusionDialogChanged')
    def fusionAnchor(self):
        record = self._scan_series_record.get(self._fusion_anchor_uid)
        return self._fusion_record_item(record) if record else {}

    @Property(str, notify=fusionDialogChanged)
    def fusionTargetModality(self):
        return "CT" if self.seriesModality(self._fusion_anchor_uid) == "PT" else "PET"

    @Property(bool, notify=fusionDialogChanged)
    def fusionShowAllPatients(self):
        return self._fusion_show_all

    @Slot(bool)
    def setFusionShowAllPatients(self, enabled):
        self._fusion_show_all = bool(enabled)
        if self._fusion_partner_uid not in {r["seriesUid"] for r in self.fusionCandidates}:
            self._fusion_partner_uid = ""
        self._fusion_error = ""
        self.fusionDialogChanged.emit()

    def _fusion_record_item(self, record):
        return dict(seriesUid=record.series_instance_uid, patientName=record.patient_name,
                    patientId=record.patient_id, studyDate=record.study_date,
                    description=record.series_description or record.modality,
                    modality="PET" if record.modality.upper() == "PT" else record.modality,
                    count=record.dicom_file_count,
                    thumbnailUrl=self._thumbnails.get(record.series_instance_uid, ""),
                    error=_fusion_series_error(record))

    @Property(bool, notify=fusionDialogChanged)
    def fusionCanConfirm(self):
        a = self._scan_series_record.get(self._fusion_anchor_uid)
        b = self._scan_series_record.get(self._fusion_partner_uid)
        return bool(a and b and {a.modality.upper(), b.modality.upper()} == {"CT", "PT"}
                    and not _fusion_series_error(a) and not _fusion_series_error(b))

    @_TextProperty(str, notify=_i18n_fusionIdentityWarning, notify_name='_i18n_fusionIdentityWarning', source_notify='fusionDialogChanged')
    def fusionIdentityWarning(self):
        a = self._scan_series_record.get(self._fusion_anchor_uid)
        b = self._scan_series_record.get(self._fusion_partner_uid)
        if a is None or b is None:
            return ""
        if self._same_patient(a, b):
            if a.study_instance_uid and a.study_instance_uid == b.study_instance_uid:
                return ""
            return _msg('text.0479', value1=a.study_date or _msg('text.0257'), value2=b.study_date or _msg('text.0257'))
        if a.patient_id and a.patient_id == b.patient_id:
            if not is_linkable_patient_id(a.patient_id):
                return _msg("fusion.placeholderPatientId")
            if not is_linkable_uid(a.study_instance_uid) or not is_linkable_uid(b.study_instance_uid):
                return _msg("fusion.invalidStudy")
            if (a.study_instance_uid != b.study_instance_uid and a.patient_name == b.patient_name and
                    a.patient_id_issuer == b.patient_id_issuer and a.patient_id_scope == b.patient_id_scope and
                    a.patient_id_scope is not None):
                return _msg("fusion.localNumber")
            return _msg("fusion.unverifiedIssuer")
        return (_msg('text.0480', value1=a.patient_name, value2=a.patient_id or _msg('text.0481'), value3=b.patient_name, value4=b.patient_id or _msg('text.0481')))

    @Property('QVariantMap', notify=sidebarItemsChanged)
    def fusionThumbnails(self):
        # Update images independently of the candidates model: a late thumbnail
        # must not recreate delegates or move the user's scroll position.
        return dict(self._thumbnails)

    @_TextProperty('QVariantList', notify=_i18n_fusionCandidates, notify_name='_i18n_fusionCandidates', source_notify='fusionDialogChanged')
    def fusionCandidates(self):
        anchor = self._scan_series_record.get(self._fusion_anchor_uid)
        if anchor is None:
            return []
        target = "CT" if anchor.modality.upper() == "PT" else "PT"
        reference = anchor.frame_of_reference_uid if is_linkable_uid(anchor.frame_of_reference_uid) else ""
        # The visible order, filter and caption must all use the same check.
        # Keep the result only for this snapshot. A rescan can change ownership.
        owner = _fusion_owner(anchor)
        records = []
        for record in self._scan_series_record.values():
            if record.modality.upper() != target:
                continue
            same = (owner is not None and anchor.patient_id == record.patient_id
                    and owner == _fusion_owner(record))
            if same or self._fusion_show_all:
                records.append((record, same))

        def rank(pair):
            r, same = pair
            return (0 if same and r.study_instance_uid == anchor.study_instance_uid else 1 if same else 2,
                    0 if reference and reference == r.frame_of_reference_uid else 1,
                    r.study_date, r.series_description, r.series_instance_uid)

        items = []
        for record, same in sorted(records, key=rank):
            item = self._fusion_record_item(record)
            item["relationship"] = (_msg('text.0482') if same and anchor.study_instance_uid
                                    and anchor.study_instance_uid == record.study_instance_uid else
                                    _msg('text.0483') if same else _msg('text.0484'))
            item["spatialStatus"] = (_msg('text.0485') if reference and reference == record.frame_of_reference_uid
                                     else _msg('text.0486'))
            items.append(item)
        return items

    @Slot()
    @Slot(str)
    def requestFusionView(self, context_uid=None):
        if context_uid is not None and context_uid not in self._scan_series_record:
            return
        self._fusion_error = ""
        self._fusion_partner_uid = ""
        self._fusion_show_all = False
        selected = self._selected_series_uids or ([self._active_series_uid] if self._active_series_uid else [])
        # A context action outside the selection belongs to the clicked
        # study. Do not open a previously selected pair or change the selection.
        if context_uid is not None and context_uid not in selected:
            selected = [context_uid]
        self._fusion_anchor_uid = selected[0] if selected else ""
        self._fusion_dialog_open = True
        if len(selected) not in (1, 2):
            self._fusion_error = _msg('text.0487')
            self._fusion_anchor_uid = ""
        elif len(selected) == 2:
            self._fusion_partner_uid = selected[1]
            a = self._scan_series_record.get(selected[0])
            b = self._scan_series_record.get(selected[1])
            self._fusion_show_all = bool(a and b and not self._same_patient(a, b))
            self.confirmFusion(False)
        elif self.seriesModality(selected[0]) not in ("CT", "PT"):
            self._fusion_error = _msg('text.0488')
            self._fusion_anchor_uid = ""
        else:
            self._fusion_error = _fusion_series_error(self._scan_series_record[selected[0]])
            self._fusion_partner_uid = next((item["seriesUid"] for item in self.fusionCandidates
                                             if not item["error"]), "")
        self.fusionDialogChanged.emit()

    @Slot(str)
    def selectFusionPartner(self, uid):
        if uid not in {item["seriesUid"] for item in self.fusionCandidates if not item["error"]}:
            self._fusion_error = _msg('text.0489')
            self._fusion_partner_uid = ""
            self.fusionDialogChanged.emit()
            return
        self._fusion_partner_uid = uid
        self._fusion_error = ""
        self.fusionDialogChanged.emit()

    @Slot(bool)
    def confirmFusion(self, identity_confirmed):
        records = [self._scan_series_record.get(uid) for uid in (self._fusion_anchor_uid, self._fusion_partner_uid)]
        if any(r is None for r in records):
            self._fusion_error = _msg('text.0490')
        elif {r.modality.upper() for r in records} != {"CT", "PT"}:
            self._fusion_error = _msg('text.0491')
        else:
            self._fusion_error = next((error for r in records if (error := _fusion_series_error(r))), "")
            if not self._fusion_error and (not self.fusionIdentityWarning or identity_confirmed):
                ct = next(r for r in records if r.modality.upper() == "CT")
                pet = next(r for r in records if r.modality.upper() == "PT")
                if self._series_catalog.get_series(ct.series_instance_uid) and self._series_catalog.get_series(pet.series_instance_uid):
                    self._fusion_dialog_open = False
                    self.fusionCreateRequested.emit(ct.series_instance_uid, pet.series_instance_uid)
                else:
                    self._fusion_error = _msg('text.0492')
        self.fusionDialogChanged.emit()

    @Slot()
    def cancelFusion(self):
        self._fusion_dialog_open = False
        self._fusion_partner_uid = ""
        self.fusionDialogChanged.emit()

    @Property(str, notify=patientSearchChanged)
    def patientSearch(self):
        return self._patient_search

    @Slot(str)
    def setPatientSearch(self, value):
        if value != self._patient_search:
            self._patient_search = value
            self.patientSearchChanged.emit()
            self._refresh_sidebar_model()

    @Slot(str)
    def toggleGroup(self, key):
        if key in self._collapsed_groups:
            self._collapsed_groups.remove(key)
        else:
            self._collapsed_groups.add(key)
        self._refresh_sidebar_model()

    def _discard_thumbnail(self, uid):
        if self._thumbnail_service is not None:
            self._thumbnail_service.cancel(uid)
        self._thumbnails.pop(uid, None)
        if self._image_provider is not None:
            self._image_provider.remove_image("thumbnail-" + uid)

    @Slot()
    def _request_thumbnails(self):
        if self._closing or self._scanning or self._thumbnail_service is None:
            return
        for series in self._scan_series_record.values():
            if series.instances:
                instance = thumbnail_instance(series)
                self._thumbnail_service.submit(ThumbnailRequest.from_scan(series.series_instance_uid, instance))

    @Slot(object, object)
    def _accept_thumbnail(self, request, image):
        if self._closing or image.isNull():
            return
        series = self._scan_series_record.get(request.series_uid)
        if not series or not series.instances:
            return
        representative = thumbnail_instance(series)
        if (representative.path != request.path or representative.frame_index != request.frame_index
                or representative.source_revision != request.source_revision):
            return
        image_id = "thumbnail-" + request.series_uid
        self._image_provider.set_image(image_id, image)
        self._thumbnail_version += 1
        url = f"image://dicom/{image_id}/{self._thumbnail_version}"
        self._thumbnails[request.series_uid] = url
        self._sidebar_model.set_thumbnail(request.series_uid, url)
        self._compact_sidebar_model.set_thumbnail(request.series_uid, url)
        self.sidebarItemsChanged.emit()

    @Slot()
    def shutdown(self):
        self._closing = True
        self.closeImportTask()
        self._thumbnail_timer.stop()
        if self._thumbnail_service is not None:
            self._thumbnail_service.shutdown()
        if self._scan_thread is not None:
            self._scan_thread.requestInterruption()
            if self._scan_worker:
                self._scan_worker.resume_scan()
            self._scan_thread.quit()
            self._scan_thread.wait()
        self._recent_image_paths.shutdown()

    @Slot(object)
    def preparePacsImport(self, source_uids):
        self._pacs_import_source_uids = set(source_uids)
        # Explicit reimport can restore that source, but a removal made while
        # downloading must remain effective when the merged snapshot arrives.
        for uid in tuple(self._removed_series_uids):
            series = self._series_catalog.get_series(uid)
            if uid in self._pacs_import_source_uids or (series is not None and
                    any(i.series_instance_uid in self._pacs_import_source_uids for i in series.instances)):
                self._removed_series_uids.discard(uid)

    @Slot(object)
    def acceptPacsImport(self, snapshot: DicomFolderScanSnapshot):
        if self._closing:
            return
        sources, self._pacs_import_source_uids = self._pacs_import_source_uids, None
        requested = {s.series_instance_uid for s in snapshot.series if sources is None or
                     any(i.series_instance_uid in sources for i in s.instances)}
        if sources is None and snapshot.incoming_series_uids is not None:
            requested = snapshot.incoming_series_uids
        if self.update_series_session(snapshot) is False:
            self._last_import_paths = []
            self._advance_import_action()
            self._set_status(self._refresh_error, True, conflict=True)
            self._show_import_task()
            return self._refresh_error
        if sources is None:
            self._removed_series_uids.difference_update(requested)
        # Rebuilt phase peers update the catalog, but only already-visible or
        # explicitly requested sources belong in the sidebar.
        visible = set(self._scan_series_record) | requested
        self._update_series_record(replace(snapshot, series=[s for s in snapshot.series
                                    if s.series_instance_uid in visible]))
        self.setPatientSearch("")
        self._collapsed_groups.clear()
        self._refresh_sidebar_model()
        first_uid = self._first_imported_series(requested)
        if first_uid:
            if not self._selected_series_uids:
                self.selectSeries(first_uid)
            self.openSeriesView(first_uid, "2d")

    @classmethod
    def _same_study(cls, first, other):
        return (bool(first.study_instance_uid) and first.study_instance_uid == other.study_instance_uid
                and cls._same_patient(first, other))

    def _first_imported_series(self, requested):
        # The sidebar already sorts patients, studies and series. Folded groups
        # are still available on the compact rail; both models honor search.
        for model in (self._sidebar_model, self._compact_sidebar_model):
            first = None
            for index in range(model.rowCount()):
                uid = model.keyAt(index)
                if uid not in requested:
                    continue
                series = self._scan_series_record[uid]
                if first is None:
                    first = series
                    if len(requested) == 1 or can_attempt_2d(first):
                        return uid
                elif self._same_study(first, series) and can_attempt_2d(series):
                    return uid
            if first is not None:
                return first.series_instance_uid
        return ""

    def same_study_alternatives(self, uid, excluded):
        source = self._series_catalog.get_series(uid)
        if source is None:
            return []
        candidates = (s for key, s in self._scan_series_record.items()
                      if key != uid and key not in excluded and self._same_study(source, s)
                      and can_attempt_2d(s))
        return [dict(uid=s.series_instance_uid, modality=self.seriesModality(s.series_instance_uid),
                     number=s.series_number) for s in sorted(candidates, key=series_sort_key)]

    @_TextProperty('QVariantList', notify=_i18n_seriesItems, notify_name='_i18n_seriesItems', source_notify='seriesItemsChanged')
    def seriesItems(self):
       return [{
            "patientName": summary.patient_name,
            "seriesInstanceUid": summary.series_instance_uid,
            "dicomFileCount": len({i.path for i in summary.instances}),
            "modality": summary.modality,
            "supports4D": summary.supports_four_d and not original_only_reason(summary),
        } for series_id,summary  in self._scan_series_record.items()]

    @Property(bool, notify=scanningChanged)
    def scanning(self) -> bool:
        return self._scanning


    @Slot(QObject, QPointF, result=bool)
    def dragOverOtherWindow(self, source_window, global_position):
        target = QGuiApplication.topLevelAt(global_position.toPoint())
        return target is not None and target != source_window

    @Slot(str)
    def startSeriesDrag(self, uid):
        if self._series_catalog.get_series(uid) is None:
            return
        from PySide6.QtCore import QMimeData, Qt
        from PySide6.QtGui import QDrag, QPixmap, QPainter, QColor
        mime = QMimeData()
        mime.setData("application/x-voxplane-series", uid.encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        from voxplane.ui.controller.appearance_controller import current_colors
        colors = current_colors()
        preview = QPixmap(48, 48)
        preview.fill(QColor(colors["selectionBackground"]))
        painter = QPainter(preview)
        painter.setPen(QColor(colors["primaryColor"]))
        painter.drawRect(3, 3, 41, 41)
        painter.drawText(preview.rect(), Qt.AlignCenter, "2D")
        painter.end()
        drag.setPixmap(preview)
        drag.exec(Qt.CopyAction)

    @Slot(str, str, result=bool)
    def canOpenSeriesView(self, series_uid: str, tab_type: str) -> bool:
        return (tab_type != 'montage' or not self._scanning) and tab_type in self._series_views(series_uid)

    def _series_views(self, series_uid):
        if series_uid not in self._scan_series_record:
            return []
        series = self._series_catalog.get_series(series_uid)
        if series is None:
            return []
        from voxplane.application.view_capabilities import view_capabilities
        caps = view_capabilities(series)
        modality = caps.modality.strip().upper()
        views = ["2d", "tag"]  # 2D can also open an error tab or redirect to tags.
        views.extend(v for v in ("mpr", "3d") if caps.permits(v))
        if modality != "PT" and caps.permits("montage"):
            views.append("montage")
        if modality in ("CT", "MR") and caps.permits("cpr"):
            views.append("cpr")
        if modality != "PT" and caps.permits("4d") and series.supports_four_d:
            views.append("4d")
        return views

    @Slot(str, str)
    def openSeriesView(self, active_series_uid: str, tab_type: str):
        if not self.canOpenSeriesView(active_series_uid, tab_type):
            return
        from voxplane.application.view_capabilities import view_capabilities
        if tab_type == "2d" and not view_capabilities(self._series_catalog.get_series(active_series_uid)).permits_tab("2d"):
            tab_type = "tag"
        resume = None
        if self._scanning and not self._import_error:
            # Opening a view is an explicit request to read while import runs.
            # Keep progress and cancellation in the sidebar, clear of the image.
            self.closeImportTask()
            if tab_type == "2d" and self._scan_worker:
                resume = self._scan_worker.prioritize_first_view()
        try:
            self.tabCreateRequested.emit(active_series_uid, tab_type)
        finally:
            # Give the queued workspace Loader one event turn. Only the
            # thread-safe event needs to survive until this callback.
            if resume is not None:
                QTimer.singleShot(0, resume.set)

    @Slot(str, result=bool)
    def openSeriesDirectory(self, series_uid: str) -> bool:
        series = self._scan_series_record.get(series_uid)
        source = series.first_file if series is not None else None
        if source is None:
            return False
        directory = source.parent
        if not directory.is_dir():
            return False
        return QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))

    @Slot(str)
    def removeSeries(self, series_uid: str) -> None:
        self._remove_series([series_uid])

    @Slot()
    def removeSelectedSeries(self) -> None:
        if not self._scanning:
            self._remove_series(self._selected_series_uids)

    @Slot()
    def clearSeries(self) -> None:
        if self._scanning:
            return
        search_changed = bool(self._patient_search)
        self._patient_search = ""
        self._collapsed_groups.clear()
        if search_changed:
            self.patientSearchChanged.emit()
        self._remove_series(list(self._scan_series_record))
        if not self._scan_series_record:
            self._refresh_sidebar_model()

    def reset_workspace_session(self):
        """Clear image-session state once replacement has been confirmed."""
        self.clearSeries()
        self.cancelFusion()
        self._compare_controller.cancel()
        self._removed_series_uids.clear()
        self._local_import_restorable_uids.clear()
        self._pacs_import_source_uids = None
        self._last_import_snapshot = None
        self._last_import_paths = []
        self._import_task_open = False
        self._import_progress = -1.0
        self._advance_import_action()
        self._set_status("")
        self.importTaskChanged.emit()

    def _remove_series(self, series_uids) -> None:
        removed = set(series_uids).intersection(self._scan_series_record)
        if not removed:
            return
        self._removed_series_uids.update(removed)
        self._local_import_restorable_uids.difference_update(removed)
        self._thumbnail_timer.stop()
        for uid in removed:
            del self._scan_series_record[uid]
            self._discard_thumbnail(uid)

        self._selected_series_uids = [uid for uid in self._selected_series_uids if uid not in removed]
        if self._active_series_uid in removed:
            self._active_series_uid = self._selected_series_uids[-1] if self._selected_series_uids else ""
        if self._fusion_anchor_uid in removed or self._fusion_partner_uid in removed:
            self._fusion_dialog_open = False
            self._fusion_anchor_uid = self._fusion_partner_uid = ""
            self._fusion_error = ""
        self.selectionChanged.emit()
        self.fusionDialogChanged.emit()
        self.seriesItemsChanged.emit()
        self._refresh_sidebar_model()
        if self._thumbnail_service is not None and not self._scanning and self._scan_series_record:
            self._thumbnail_timer.start()
