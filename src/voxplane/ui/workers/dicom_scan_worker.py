from voxplane.i18n.messages import error_message
from voxplane.i18n import message as _msg
import logging
import time
from pathlib import Path
from stat import S_ISDIR
from threading import Event

from PySide6.QtCore import QObject, Slot, Signal, QThread

from isotome_core.errors import IsotomeValueError
from voxplane.application.series_catalog import ImportInputs
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.local_import import LocalImportStore, ImportCancelled, ImportErrorDetail
from voxplane.core.series_import import merge_import_snapshot

logger = logging.getLogger(__name__)


class DicomScanWorker(QObject):
    finished = Signal(object)
    failed = Signal(object)
    process = Signal(object)
    inputsResolved = Signal(object)
    status = Signal(object)
    progress = Signal(int, int, int, int)
    first_preview_interval = 0.12
    process_report_interval = 0.75

    def __init__(self, paths, store=None, *, base_series=None, excluded_recent_roots=()):
        super().__init__()
        self.paths = [paths] if isinstance(paths, (str, Path)) else list(paths)
        self.store = store or LocalImportStore()
        self._base_series = dict(base_series or {})
        self._phase_reference_series = dict(self._base_series)
        self._process_pending = Event()
        self._excluded_recent_roots = excluded_recent_roots
        self.recent_paths = []
        self.recent_directory = ''

    def acknowledge_process(self):
        self._process_pending.clear()

    def _merge_snapshot(self, result):
        # All sorting, duplicate merging and phase linking happen off the GUI thread.
        merged = merge_import_snapshot(result, self._base_series,
                                       phase_reference_series=self._phase_reference_series)
        self._phase_reference_series.update({s.series_instance_uid: s for s in merged.series})
        return merged

    def _inspect_inputs(self, cancelled):
        # Retain selection order for history. Reuse the root probes to guard
        # pending inputs without enumerating or statting the tree on save.
        selected, directories, identities = {}, set(), set()
        for item in self.paths:
            if cancelled():
                raise ImportCancelled()
            path = Path(item).expanduser().resolve()
            if path in selected:
                continue
            selected[path] = None
            try:
                info = path.stat()
            except OSError:
                continue  # The import store reports missing/inaccessible inputs.
            if info.st_ino:
                identities.add((info.st_dev, info.st_ino))
            if S_ISDIR(info.st_mode):
                directories.add(path)
        self.inputsResolved.emit(ImportInputs(frozenset(selected), frozenset(directories), frozenset(identities)))
        return selected, directories

    @Slot()
    def run(self):
        latest = None
        cancelled = QThread.currentThread().isInterruptionRequested
        try:
            # Resolve/probe inputs here, never on startup or the GUI thread.
            selected, directories = self._inspect_inputs(cancelled)
            excluded = [Path(root).resolve() for root in self._excluded_recent_roots]
            found = set()

            def image_found(path):
                # Once every selected source yielded an image the history is
                # complete. Avoid resolving every path again on large stacks.
                if len(found) == len(selected):
                    return
                source = self.store.source_for(path)
                private_roots = [*excluded, *([self.store._root] if self.store._root else [])]
                if any(source.is_relative_to(root) for root in private_roots):
                    return
                if source in selected:
                    found.add(source)
                found.update(parent for parent in source.parents if parent in directories)

            with self.store.staged_inputs(
                self.paths, cancelled=cancelled, progress=self.status.emit,
            ) as (files, retain):
                def retain_snapshot(snapshot):
                    if snapshot is not None:
                        retain(i.path for series in snapshot.series for group in (series, *series.phases)
                               for i in group.instances)

                self.status.emit(_msg('text.0546'))
                last_progress = 0.0
                last_preview = time.monotonic()
                preview_due = False
                interval = self.process_report_interval
                first_interval = min(interval, self.first_preview_interval) if not self._base_series else interval

                def report(processed, dicom, skipped):
                    nonlocal last_progress, preview_due
                    now = time.monotonic()
                    # Offer a useful first row early only in an empty workspace
                    # with most of the scan still ahead. The final snapshot is
                    # unconditional, so don't rebuild it on the last file.
                    early = latest is None and 2 * processed < len(files)
                    preview_due = (dicom > 0 and processed < len(files)
                                   and now - last_preview >= (first_interval if early else interval))
                    if now - last_progress >= 0.15 or processed == len(files):
                        last_progress = now
                        self.progress.emit(processed, len(files), dicom, skipped)

                existing_studies = {s.study_instance_uid for s in self._base_series.values()}
                deferred = None
                for result in DicomFolderScanner().scan_files(
                    files, folder=Path(self.paths[0]).parent, cancelled=cancelled,
                    snapshot_interval=first_interval,
                    can_publish=lambda: preview_due and deferred is None and not self._process_pending.is_set(),
                    progress=report,
                    image_found=image_found,
                ):
                    # Extending an existing study can affect an open reconstruction
                    # or its temporal peers. Only publish the validated final grid,
                    # never a prefix which a later slice might invalidate.
                    if deferred is not None or any(s.study_instance_uid in existing_studies for s in result.series):
                        deferred = result
                        continue
                    latest = self._merge_snapshot(result)
                    if not self._process_pending.is_set():
                        # At most one preview waits in the GUI event queue.
                        self._process_pending.set()
                        retain_snapshot(latest)
                        self.process.emit(latest)
                        last_preview = time.monotonic()
                if deferred is not None and not cancelled():
                    latest = self._merge_snapshot(deferred)
                retain_snapshot(latest)
            if not cancelled():
                accepted = [path for path in selected if path in found]
                self.recent_paths = [str(path) for path in accepted]
                if accepted:
                    first = accepted[0]
                    self.recent_directory = str(first if first in directories else first.parent)
            self.finished.emit(latest)
        except ImportCancelled:
            self.finished.emit(latest)
        except IsotomeValueError as error:
            self.failed.emit(error_message(error))
        except ImportErrorDetail as error:
            logger.exception("Local import rejected")
            self.failed.emit(error_message(error))
        except Exception:
            logger.exception("Local import failed")
            self.failed.emit(_msg('text.0547'))
